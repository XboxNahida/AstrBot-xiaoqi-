"""Exercise complexity routing, ordinary tools, promotion and real fallback loops."""

import asyncio
import json
import unittest
from dataclasses import replace
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from astrbot.core.agent.message import Message
from astrbot.core.agent.runners.tool_loop_agent_runner import ToolLoopAgentRunner
from astrbot.core.agent.tool import FunctionTool, ToolSet
from astrbot.core.provider import Provider
from astrbot.core.provider.entities import LLMResponse, ProviderRequest
from astrbot_plugin_private_companion.capability_hub import (
    CapabilityDecision,
    build_capability_context,
    parse_model_capability_decision,
)
from astrbot_plugin_private_companion.conversation_route import (
    configure_conversation_request,
)
from astrbot_plugin_private_companion.simple_chat import (
    bind_simple_chat_runner,
    prepare_simple_chat_tools,
)


def provider(identity, calls=None, error=False):
    item = MagicMock(spec=Provider)
    item.provider_config = {"id": identity, "model": identity, "enable": True}
    item.get_model.return_value = identity

    async def text_chat(**kwargs):
        if calls is not None:
            calls.append((identity, kwargs.get("func_tool")))
        if error:
            raise ConnectionError("mock unavailable")
        return LLMResponse(role="assistant", completion_text="ok")

    item.text_chat = AsyncMock(side_effect=text_chat)
    return item


class SimpleChatTests(unittest.IsolatedAsyncioTestCase):
    def fixture(
        self,
        *,
        simple="light",
        complexity="simple",
        main_error=False,
        light_error=False,
        backup="backup",
    ):
        calls = []
        providers = {
            name: provider(
                name,
                calls,
                error=(name == "light" and light_error)
                or (name == "main" and main_error),
            )
            for name in ("light", "main", "backup")
        }
        plugin = SimpleNamespace(
            enabled=True,
            enable_conversation_model_routing=True,
            conversation_simple_chat_provider_id=simple,
            conversation_chat_provider_id="main",
            conversation_chat_fallback_provider_id=backup,
            context=SimpleNamespace(get_provider_by_id=providers.get),
        )
        event = SimpleNamespace(
            unified_msg_origin="bot:FriendMessage:user",
            _private_companion_capability_decision=CapabilityDecision(
                True, "text", "neutral", (), False, "clear", chat_complexity=complexity
            ),
        )
        req = ProviderRequest(
            prompt="你好", system_prompt="人格", provider_request_settings={}
        )
        configure_conversation_request(plugin, event, req)
        req.func_tool = ToolSet()
        for name in (
            "web_search_tavily",
            "pc_read_chat_history",
            "pc_codex_dialogue",
            "pc_submit_task_intent",
            "pc_manage_tasks",
            "pc_task_run_command",
        ):
            req.func_tool.add_tool(
                FunctionTool(
                    name=name,
                    description=name,
                    parameters={"type": "object", "properties": {}},
                )
            )
        prepare_simple_chat_tools(event, req)
        return plugin, event, req, providers, calls

    def runner(self, plugin, event, req, providers):
        runner = object.__new__(ToolLoopAgentRunner)
        runner.req, runner.provider = req, providers[req.provider_id]
        runner.fallback_providers = [providers[p] for p in req.fallback_provider_ids]
        runner.run_context = SimpleNamespace(
            context=SimpleNamespace(event=event),
            messages=[Message(role="user", content="你好")],
        )
        runner._is_task_request = False
        runner.streaming = False
        runner._pending_required_tools = set(req.required_tool_names)
        runner._aborted = False
        runner._abort_signal = asyncio.Event()
        runner.request_max_retries = 1
        runner._fallback_from_provider_id = ""
        runner._sanitize_contexts_for_provider = lambda msgs: [
            m.model_dump() for m in msgs
        ]
        with patch(
            "astrbot.core.pipeline.process_stage.follow_up._ACTIVE_AGENT_RUNNERS",
            {event.unified_msg_origin: runner},
        ):
            bind_simple_chat_runner(plugin, event, runner.run_context)
        return runner

    def test_empty_simple_and_normal_keep_main(self):
        for kwargs in ({"simple": ""}, {"complexity": "normal"}):
            _, event, req, _, _ = self.fixture(**kwargs)
            self.assertEqual(
                ("main", ["backup"]), (req.provider_id, req.fallback_provider_ids)
            )
            self.assertFalse(
                getattr(event, "_private_companion_simple_chat_state", None)
            )

    def test_light_uses_order_and_ordinary_tools_only(self):
        _, _, req, _, _ = self.fixture()
        self.assertEqual(
            ("light", ["main", "backup"]), (req.provider_id, req.fallback_provider_ids)
        )
        self.assertIn("pc_read_chat_history", req.func_tool.names())
        self.assertIn("web_search_tavily", req.func_tool.names())
        for blocked in (
            "pc_codex_dialogue",
            "pc_submit_task_intent",
            "pc_manage_tasks",
            "pc_task_run_command",
        ):
            self.assertNotIn(blocked, req.func_tool.names())
        self.assertIn("pc_handoff_main_chat", req.func_tool.names())

    def test_complexity_defaults_and_attachments_allowed(self):
        context = build_capability_context(
            scope="private:u",
            current_text="看看",
            sender_id="u",
            sender_name="u",
            recent_messages=[],
            available_capabilities=[],
            now=datetime.now(),
        )
        raw = json.dumps({"reply": True, "actions": [], "chat_complexity": "simple"})
        self.assertEqual(
            "simple",
            parse_model_capability_decision(
                raw, available_capabilities=[], context=context
            ).chat_complexity,
        )
        for changed in (
            replace(context, has_current_image=True),
            replace(context, has_current_file=True),
        ):
            self.assertEqual(
                "simple",
                parse_model_capability_decision(
                    raw, available_capabilities=[], context=changed
                ).chat_complexity,
            )
        self.assertEqual(
            "simple",
            parse_model_capability_decision(
                '{"reply":true}', available_capabilities=[], context=context
            ).chat_complexity,
        )
        self.assertEqual(
            "normal",
            parse_model_capability_decision(
                '{"reply":true,"chat_complexity":"normal"}',
                available_capabilities=[],
                context=context,
            ).chat_complexity,
        )

    async def test_same_turn_handoff_retains_receipts_and_does_not_call_light_again(
        self,
    ):
        plugin, event, req, providers, calls = self.fixture()
        runner = self.runner(plugin, event, req, providers)
        await anext(runner._iter_llm_responses_with_fallback())
        receipt = Message(
            role="tool", content="already delivered", tool_call_id="saved"
        )
        runner.run_context.messages.append(receipt)
        tool = req.func_tool.get_tool("pc_handoff_main_chat")
        result = json.loads(await tool.call(runner.run_context, "发现答案不正确"))
        self.assertTrue(result["success"])
        for _ in range(2):
            self.assertEqual(
                "ok",
                (
                    await anext(runner._iter_llm_responses_with_fallback())
                ).completion_text,
            )
        self.assertEqual(["light", "main", "main"], [c[0] for c in calls])
        self.assertIs(receipt, runner.run_context.messages[1])
        self.assertIn("pc_codex_dialogue", req.func_tool.names())
        self.assertFalse(
            json.loads(await tool.call(runner.run_context, "again"))["success"]
        )

    async def test_real_runner_failure_order_and_tool_restoration(self):
        plugin, event, req, providers, calls = self.fixture(
            light_error=True, main_error=True
        )
        runner = self.runner(plugin, event, req, providers)
        result = [r async for r in runner._iter_llm_responses_with_fallback()]
        self.assertEqual("ok", result[-1].completion_text)
        self.assertEqual(
            ["light", "light", "main", "main", "backup"], [c[0] for c in calls]
        )
        self.assertNotIn("pc_codex_dialogue", calls[0][1].names())
        self.assertIn("pc_codex_dialogue", calls[2][1].names())
        self.assertEqual([], runner.fallback_providers)

    async def test_foreign_context_cannot_handoff(self):
        plugin, event, req, providers, _ = self.fixture()
        self.runner(plugin, event, req, providers)
        other = SimpleNamespace(context=SimpleNamespace(event=event))
        result = json.loads(
            await req.func_tool.get_tool("pc_handoff_main_chat").call(other, "reason")
        )
        self.assertFalse(result["success"])
        self.assertFalse(event._private_companion_simple_chat_state["handoff"])

    async def test_shared_backup_does_not_skip_light_or_repeat_failed_light(self):
        plugin, event, req, providers, calls = self.fixture(
            backup="light", light_error=True
        )
        self.assertEqual(
            ("light", ["main"]), (req.provider_id, req.fallback_provider_ids)
        )
        runner = self.runner(plugin, event, req, providers)
        result = [r async for r in runner._iter_llm_responses_with_fallback()]
        self.assertEqual("ok", result[-1].completion_text)
        self.assertEqual(["light", "light", "main"], [c[0] for c in calls])
        self.assertEqual([], runner.fallback_providers)
        self.assertIn("pc_codex_dialogue", req.func_tool.names())

    async def test_shared_backup_handoff_keeps_backup_role_and_its_policy(self):
        plugin, event, req, providers, calls = self.fixture(
            backup="light", main_error=True
        )
        plugin.model_timeout_overrides = {"CONVERSATION_CHAT_FALLBACK_PROVIDER_ID": 17}
        plugin.model_request_attempt_overrides = {
            "CONVERSATION_CHAT_FALLBACK_PROVIDER_ID": 1
        }
        runner = self.runner(plugin, event, req, providers)
        await anext(runner._iter_llm_responses_with_fallback())
        tool = req.func_tool.get_tool("pc_handoff_main_chat")
        self.assertTrue(
            json.loads(await tool.call(runner.run_context, "识别为推导题直接转主"))[
                "success"
            ]
        )
        result = [r async for r in runner._iter_llm_responses_with_fallback()]
        self.assertEqual("ok", result[-1].completion_text)
        self.assertEqual(["light", "main", "main", "light"], [c[0] for c in calls])
        self.assertNotIn("pc_codex_dialogue", calls[0][1].names())
        self.assertIn("pc_codex_dialogue", calls[-1][1].names())
        self.assertEqual(
            {"timeout": 17, "max_attempts": 1}, req.provider_request_settings["light"]
        )
        self.assertFalse(req.func_tool.get_tool("pc_handoff_main_chat"))
        self.assertEqual([], runner.fallback_providers)
        await anext(runner._iter_llm_responses_with_fallback())
        self.assertEqual("light", calls[-1][0])
        self.assertIn("pc_codex_dialogue", req.func_tool.names())

    def test_shared_backup_policy_does_not_override_light_policy(self):
        plugin, event, req, _, _ = self.fixture(backup="light")
        plugin.model_timeout_overrides = {
            "CONVERSATION_SIMPLE_CHAT_PROVIDER_ID": 9,
            "CONVERSATION_CHAT_FALLBACK_PROVIDER_ID": 17,
        }
        plugin.model_request_attempt_overrides = {
            "CONVERSATION_SIMPLE_CHAT_PROVIDER_ID": 3,
            "CONVERSATION_CHAT_FALLBACK_PROVIDER_ID": 1,
        }
        configure_conversation_request(plugin, event, req)
        self.assertEqual(
            {"timeout": 9, "max_attempts": 3}, req.provider_request_settings["light"]
        )

    def test_same_main_remains_main_and_explicit_complexity_stays_main(self):
        for kwargs in ({"simple": "main"}, {"backup": "light", "complexity": "normal"}):
            _, event, req, _, _ = self.fixture(**kwargs)
            self.assertEqual("main", req.provider_id)
            self.assertFalse(
                getattr(event, "_private_companion_simple_chat_state", None)
            )

    def test_decision_without_complexity_prefers_light_with_shared_backup(self):
        plugin, event, req, _, _ = self.fixture(backup="light")
        event._private_companion_capability_decision = CapabilityDecision(
            True, "text", "neutral", (), False, "clear"
        )
        configure_conversation_request(plugin, event, req)
        self.assertEqual(
            ("light", ["main"]), (req.provider_id, req.fallback_provider_ids)
        )

    async def test_attachment_category_forces_main_without_capability_self_rating(self):
        for category in (
            "academic",
            "problem_solving",
            "complex_task",
            "unknown",
            "chat",
        ):
            plugin, event, req, providers, calls = self.fixture()
            req.image_urls = ["https://example.invalid/problem.png"]
            original_tools = event._private_companion_simple_chat_state["all_tools"]
            req.func_tool = original_tools
            prepare_simple_chat_tools(event, req)
            runner = self.runner(plugin, event, req, providers)
            self.assertEqual(["pc_classify_chat_attachment"], req.func_tool.names())
            original_messages = runner.run_context.messages
            result = json.loads(
                await req.func_tool.get_tool("pc_classify_chat_attachment").call(
                    runner.run_context, category
                )
            )
            self.assertEqual(
                "simple_chat" if category == "chat" else "main_chat", result["route"]
            )
            runner._pending_required_tools.clear()
            await anext(runner._iter_llm_responses_with_fallback())
            self.assertEqual("light" if category == "chat" else "main", calls[-1][0])
            self.assertIs(original_messages, runner.run_context.messages)
            self.assertEqual(["https://example.invalid/problem.png"], req.image_urls)

    async def test_ignored_attachment_classification_falls_back_without_draft(self):
        plugin, event, req, providers, calls = self.fixture()
        req.image_urls = ["https://example.invalid/input.png"]
        req.func_tool = event._private_companion_simple_chat_state["all_tools"]
        prepare_simple_chat_tools(event, req)
        runner = self.runner(plugin, event, req, providers)
        providers["light"].text_chat = AsyncMock(
            return_value=LLMResponse(role="assistant", completion_text="不要发送的试答")
        )
        responses = [r async for r in runner._iter_llm_responses_with_fallback()]
        self.assertEqual(["ok"], [r.completion_text for r in responses])
        self.assertEqual("main", calls[-1][0])
        self.assertFalse(runner._pending_required_tools)

    async def test_attachment_classification_strips_text_and_keeps_tool_call(self):
        plugin, event, req, providers, _ = self.fixture()
        req.image_urls = ["https://example.invalid/input.png"]
        req.func_tool = event._private_companion_simple_chat_state["all_tools"]
        prepare_simple_chat_tools(event, req)
        runner = self.runner(plugin, event, req, providers)
        providers["light"].text_chat = AsyncMock(
            return_value=LLMResponse(
                role="assistant",
                completion_text="不应发送的答案",
                tools_call_name=["pc_classify_chat_attachment"],
                tools_call_args=[{"category": "problem_solving"}],
                tools_call_ids=["category-1"],
            )
        )
        result = [r async for r in runner._iter_llm_responses_with_fallback()]
        self.assertEqual("", result[0].completion_text)
        self.assertEqual(["pc_classify_chat_attachment"], result[0].tools_call_name)
        self.assertFalse(runner._pending_required_tools)

    async def test_streamed_classification_draft_is_hidden_and_can_fallback(self):
        plugin, event, req, providers, _ = self.fixture()
        req.image_urls = ["https://example.invalid/input.png"]
        req.func_tool = event._private_companion_simple_chat_state["all_tools"]
        prepare_simple_chat_tools(event, req)
        runner = self.runner(plugin, event, req, providers)
        runner.streaming = True

        async def stream(**kwargs):
            yield LLMResponse(
                role="assistant",
                completion_text="不能发送的流式试答",
                reasoning_content="不能发送的推理",
                is_chunk=True,
            )
            yield LLMResponse(role="assistant", completion_text="不能发送的最终试答")

        async def main_stream(**kwargs):
            yield LLMResponse(role="assistant", completion_text="主模型最终回答")

        providers["light"].text_chat_stream = stream
        providers["main"].text_chat_stream = main_stream
        result = [r async for r in runner._iter_llm_responses_with_fallback()]
        self.assertEqual(["主模型最终回答"], [r.completion_text for r in result])
        self.assertEqual("main", runner.provider.provider_config["id"])


if __name__ == "__main__":
    unittest.main()
