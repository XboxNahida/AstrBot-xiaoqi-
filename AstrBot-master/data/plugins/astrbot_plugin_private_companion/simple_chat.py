"""Keep lightweight chat tools scoped and promote the same turn when requested."""

from __future__ import annotations

import json
from types import MethodType

from astrbot.api import logger
from astrbot.core.agent.message import Message
from astrbot.core.agent.tool import FunctionTool, ToolSet
from astrbot.core.provider import Provider


class AttachmentCategoryTool(FunctionTool):
    """Classify attachment subject matter before any lightweight answer.

    Args:
        event: Original event owning this attachment.
    """

    def __init__(self, event):
        super().__init__(
            name="pc_classify_chat_attachment",
            description=(
                "附件处理第一步：按实际内容和用户要求分类，不解答、不自评能力。"
                "普通图片闲聊/生活分享选chat；学术内容、论文和专业讨论选academic；"
                "题目解答、计算证明或推导选problem_solving；排错、代码修改、多步工作选complex_task；"
                "无法看清、未读取附件或类别不明选unknown。除chat外程序立即转主模型。"
            ),
            parameters={
                "type": "object",
                "properties": {
                    "category": {
                        "type": "string",
                        "enum": [
                            "chat",
                            "academic",
                            "problem_solving",
                            "complex_task",
                            "unknown",
                        ],
                    }
                },
                "required": ["category"],
                "additionalProperties": False,
            },
        )
        self.event = event

    async def call(self, context, category):
        """Apply a fixed route for the reported subject category.

        Args:
            context: Framework-owned active tool context.
            category: Content category, never a model capability score.

        Returns:
            Classification receipt for the continuing model.
        """
        state = getattr(self.event, "_private_companion_simple_chat_state", None)
        if (
            not state
            or state.get("context") is not context
            or context.context.event is not self.event
            or state["promoted"]
            or not state["classify_pending"]
        ):
            return json.dumps(
                {"success": False, "code": "classification_not_available"}
            )
        if category not in {
            "chat",
            "academic",
            "problem_solving",
            "complex_task",
            "unknown",
        }:
            category = "unknown"
        state["classify_pending"] = False
        state["handoff"] = category != "chat"
        logger.info(
            "Simple chat attachment classified: category=%s handoff=%s",
            category,
            state["handoff"],
        )
        return json.dumps(
            {
                "success": True,
                "category": category,
                "route": "main_chat" if state["handoff"] else "simple_chat",
            },
            ensure_ascii=False,
        )


class MainChatHandoffTool(FunctionTool):
    """Request one main-chat continuation using the current tool receipts.

    Args:
        event: Original event owning this lightweight turn.
    """

    def __init__(self, event):
        super().__init__(
            name="pc_handoff_main_chat",
            description=(
                "识别到学术内容、题目解答、推导证明、实际排错或代码修改时直接调用，"
                "不先尝试解答，也不以自己是否会解为标准。"
                "当前轻度聊天无法可靠解决、发现自己的答案不正确、证据不足或工具结果矛盾时调用，"
                "让主聊天模型在同一轮接手；完整上下文及已有工具回执保留，不重做已完成操作。"
                "需要Codex或后台任务时也先交接，不要声称已经执行。只填交接原因，不填模型或任务指令。"
            ),
            parameters={
                "type": "object",
                "properties": {
                    "reason": {"type": "string", "minLength": 1, "maxLength": 600}
                },
                "required": ["reason"],
                "additionalProperties": False,
            },
        )
        self.event = event

    async def call(self, context, reason):
        """Mark a handoff only for the exact active event and context.

        Args:
            context: Framework-owned active tool context.
            reason: Short uncertainty or correction explanation from the model.

        Returns:
            A tool receipt consumed by the main model on the next step.
        """
        state = getattr(self.event, "_private_companion_simple_chat_state", None)
        if (
            not state
            or state.get("context") is not context
            or getattr(context.context, "event", None) is not self.event
            or state.get("promoted")
            or not isinstance(reason, str)
            or not reason.strip()
        ):
            return json.dumps({"success": False, "code": "handoff_not_available"})
        state["handoff"] = True
        return json.dumps(
            {
                "success": True,
                "handoff": "main_chat",
                "reason": reason[:600],
                "instruction": "主模型接手；先核对本轮原消息和已有回执，纠正错误，不重复已有副作用。",
            },
            ensure_ascii=False,
        )


def prepare_simple_chat_tools(event, req):
    """Save full tools and expose safe tools before runner initialization.

    Args:
        event: The event that selected the lightweight provider.
        req: Fully assembled ordinary chat request.
    """
    ids = getattr(event, "_private_companion_simple_chat_ids", ())
    if not ids:
        return
    all_tools = req.func_tool or ToolSet()
    safe = ToolSet()
    for tool in all_tools.tools:
        name = str(tool.name)
        if (
            name
            in {
                "pc_submit_task_intent",
                "pc_manage_tasks",
                "pc_list_task_models",
                "future_task",
                "execute_shell",
                "local_execute_shell",
                "local_python",
                "python",
                "shell_session",
            }
            or "codex" in name.lower()
            or name.startswith("transfer_to_")
            or (name.startswith("pc_task_") and name != "pc_task_send_files")
        ):
            continue
        safe.add_tool(tool)
    safe.add_tool(MainChatHandoffTool(event))
    from .task_attachments import describe_event_input

    has_attachment = bool(req.image_urls) or any(
        item["type"] in {"image", "file"}
        for item in describe_event_input(event)["items"]
    )
    classify_tools = ToolSet(tools=[AttachmentCategoryTool(event)])
    if has_attachment:
        req.required_tool_names = ("pc_classify_chat_attachment",)
    event._private_companion_simple_chat_state = {
        "ids": ids,
        "all_tools": all_tools,
        "safe_tools": safe,
        "promoted": False,
        "handoff": False,
        "classify_pending": has_attachment,
        "classify_tools": classify_tools,
    }
    req.func_tool = classify_tools if has_attachment else safe
    req.system_prompt += (
        "\n【简单聊天分工】\n"
        f"仅当本轮实际模型标识为{ids[0]}且尚未出现主聊天接手标记时，你负责轻度聊天，可调用已提供的普通工具。"
        "出现主聊天接手标记后，即使实际标识与轻度模型相同，也属于主聊天的备用角色，不再作轻度分类或交接。"
        "不要调用Codex或创建后台工作；需要这些能力、无法可靠解决、发现回答错误或证据不足时，"
        "立即调用pc_handoff_main_chat交给主聊天，不强行猜测或假装成功。"
        "交接时保留已取得事实和工具回执，避免重复发送或执行。主聊天接手后按原用户要求完成。"
        "仍由轻度模型处理且有附件时，先且只调用pc_classify_chat_attachment按内容分类，学术、解题、推导直接交给主模型，"
        "不要先作答或判断自己会不会。只有普通图片闲聊可以继续轻度聊天；无法读取/无法分类选unknown。"
        "主聊天接手后不再进行此分类，直接按用户要求处理。"
        "纯文字中识别到学术讨论、解题、推导证明、实际排错或代码修改也立即交接，不先自评能力或试答。"
    )


def bind_simple_chat_runner(plugin, event, run_context):
    """Bind provider-specific tools and one-way promotion to this runner only.

    Args:
        plugin: Active provider registry owner.
        event: Exact event registered in the framework's active runner registry.
        run_context: Framework-owned context for this turn.

    Raises:
        RuntimeError: The active runner is not the owner of this event.
    """
    state = getattr(event, "_private_companion_simple_chat_state", None)
    if not state or state.get("bound"):
        return
    from astrbot.core.pipeline.process_stage.follow_up import _ACTIVE_AGENT_RUNNERS

    runner = _ACTIVE_AGENT_RUNNERS.get(event.unified_msg_origin)
    if (
        runner is None
        or runner.run_context is not run_context
        or run_context.context.event is not event
    ):
        raise RuntimeError("Simple chat runner ownership could not be verified")
    state["context"] = run_context
    state["bound"] = True
    original_step = runner._iter_llm_responses_with_fallback
    original_request = runner._iter_llm_responses
    ids = state["ids"]
    # Each provider must see and execute the same full schemas for its allowed tools.
    runner.tool_schema_mode = "full"
    runner._skill_like_raw_tool_set = None

    async def step(current):
        if state["handoff"] and not state["promoted"]:
            providers = [
                plugin.context.get_provider_by_id(identity) for identity in ids[1:]
            ]
            providers = [
                p
                for p in providers
                if isinstance(p, Provider)
                and p.provider_config.get("enable") is not False
            ]
            if not providers:
                raise RuntimeError("Main chat provider unavailable for handoff")
            current.provider, current.fallback_providers = providers[0], providers[1:]
            # A shared lightweight/backup provider now serves the backup role.
            if len(ids) > 2 and ids[-1] == ids[0]:
                key = "CONVERSATION_CHAT_FALLBACK_PROVIDER_ID"
                policy = {
                    "max_attempts": getattr(
                        plugin, "model_request_attempt_overrides", {}
                    ).get(key, 2)
                }
                timeout = getattr(plugin, "model_timeout_overrides", {}).get(key)
                if timeout is not None:
                    policy["timeout"] = timeout
                current.req.provider_request_settings[ids[0]] = policy
            current.req.model = None
            state["promoted"] = True
            run_context.messages.append(
                Message(
                    role="system",
                    content="主聊天已接手本轮。核对用户要求和工具回执后继续；轻度模型先前结论可能有误，不重复已确认完成的操作。",
                )
            )
            logger.info(
                "Simple chat handoff: from=%s to=%s",
                ids[0],
                providers[0].provider_config.get("id"),
            )
        async for response in original_step():
            yield response

    async def request(current, *, include_model=True):
        identity = current.provider.provider_config.get("id", "")
        if identity != ids[0] or state["promoted"]:
            if not state["promoted"]:
                run_context.messages.append(
                    Message(
                        role="system",
                        content="主聊天已接手本轮。轻度模型请求失败；沿用原消息和已有回执继续，后续备用模型也按主聊天角色处理，不重新作轻度分类。",
                    )
                )
            state["promoted"] = True
            state["classify_pending"] = False
            current._pending_required_tools.discard("pc_classify_chat_attachment")
            # Failure fallback also stays on the promoted chain in later tool steps.
            current.fallback_providers = [
                p
                for p in current.fallback_providers
                if p.provider_config.get("id") != identity
                and (state["handoff"] or p.provider_config.get("id") != ids[0])
            ]
        current.req.func_tool = (
            state["all_tools"]
            if state["promoted"]
            else state["classify_tools"]
            if state["classify_pending"]
            else state["safe_tools"]
        )
        async for response in original_request(include_model=include_model):
            if (
                state["classify_pending"]
                and identity == ids[0]
                and response.role == "assistant"
            ):
                if response.is_chunk:
                    continue
                # Classification must never become a user-visible draft answer.
                response.completion_text = ""
                response.result_chain = None
                response.reasoning_content = None
            yield response

    runner._iter_llm_responses_with_fallback = MethodType(step, runner)
    runner._iter_llm_responses = MethodType(request, runner)
