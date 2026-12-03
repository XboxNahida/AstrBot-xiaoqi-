"""Polish each outgoing message independently at the delivery boundary."""

from __future__ import annotations

import asyncio
import json
import re
import time
from typing import Any

from astrbot.api import logger
from astrbot.api.message_components import Plain

from .helpers import _strip_persisted_chat_control_tags


def _parse_polish_payload(completion: str) -> tuple[Any, str]:
    """Decode complete JSON without guessing missing text or changing prose.

    Args:
        completion: Raw response from the polishing provider.

    Returns:
        The decoded payload and the local recovery mode used.

    Raises:
        json.JSONDecodeError: No single complete payload can be recovered.
    """
    payload = completion.lstrip("\ufeff").strip()
    fenced = re.fullmatch(r"```(?:json)?\s*(.*?)\s*```", payload, flags=re.IGNORECASE | re.DOTALL)
    payload = fenced.group(1) if fenced else payload
    try:
        return json.loads(payload), "strict"
    except json.JSONDecodeError:
        # Remove trailing commas only outside strings; preserve literal code and paths.
        normalized = []
        in_string = escaped = False
        for index, char in enumerate(payload):
            if in_string:
                if escaped:
                    escaped = False
                elif char == "\\":
                    escaped = True
                elif char == '"':
                    in_string = False
            elif char == '"':
                in_string = True
            elif char == ",":
                following = index + 1
                while following < len(payload) and payload[following].isspace():
                    following += 1
                if following < len(payload) and payload[following] in "]}":
                    continue
            normalized.append(char)
        payload = "".join(normalized)
        decoder = json.JSONDecoder(strict=False)
        try:
            return decoder.decode(payload), "normalized"
        except json.JSONDecodeError:
            # Accept one complete object surrounded by commentary, never multiple choices.
            start = payload.find("{")
            if start < 0 or any(char in payload[:start] for char in "[]}"):
                raise
            parsed, end = decoder.raw_decode(payload, start)
            if any(char in payload[end:] for char in "{}[]"):
                raise
            return parsed, "wrapped"


async def polish_final_reply(plugin: Any, event: Any, *, outbound: Any = None) -> None:
    """Replace only validated text components with one persona-aware model call.

    Args:
        plugin: Companion instance bound to the event's current persona.
        event: Event containing the current chat context.
        outbound: One actual outgoing message after segmentation, if supplied.
    """
    if plugin is None or not plugin.enabled or not getattr(plugin, "enable_final_reply_polish", False):
        return
    provider = str(getattr(plugin, "final_reply_polish_provider_id", "") or "").strip()
    if not provider:
        return
    result = outbound if outbound is not None else event.get_result()
    if result is None or getattr(result, "_companion_final_polish_attempted", False):
        return
    chain = list(result.chain or [])
    if outbound is None and not result.is_llm_result():
        allows_plain = getattr(plugin, "_private_plain_result_allows_segmenting", None)
        if not callable(allows_plain) or not allows_plain(event, chain):
            return
    if outbound is None and callable(getattr(event, "is_stopped", None)) and event.is_stopped():
        return
    pieces = [component for component in chain if isinstance(component, Plain)]
    texts = [str(component.text or "") for component in pieces]
    if not any(text.strip() for text in texts):
        return
    if all(getattr(component, "_companion_final_polish_attempted_text", None) == text for component, text in zip(pieces, texts)):
        return
    setattr(result, "_companion_final_polish_attempted", True)
    setattr(event, "_companion_final_polish_status", "pending")
    logger.info("Final reply polish started: provider=%s pieces=%s", provider, len(texts))
    started = time.monotonic()
    attempt_started = started
    response = None
    completion = ""
    error = ""
    failure_code = ""
    prompt = ""
    system = ""
    try:
        persona = await plugin._refresh_default_persona_prompt(event.unified_msg_origin)
        if not str(persona or "").strip():
            error = "missing_persona"
            failure_code = "NO_PERSONA"
            logger.warning("Final reply polish kept original text: missing_persona")
            return
        system = (
            "你就是下方人格中的角色。保留原话的意思，用你自己的口吻重新说一遍。"
            "原话仅提供要表达的意思；措辞、句式、语气、节奏、自称和称呼都按当前人格重新组织，"
            "自然表达出这个角色的性格，不受原话表达风格约束。"
            "保留原有事实、结论、意图、承诺和不确定性，不添加新信息或回答新问题。"
            "同时保留原话的大致内容、主要信息点和必要细节，包括解释、理由、步骤、例子和提醒；"
            "可以调整表达顺序与句式，但不要把润色变成摘要，不要大幅删减、遗漏要点或把多项内容压成一句概括。"
            "篇幅与信息量应与原话大体相当，仅适度去除重复和赘述。"
            "数字、链接、代码、路径、引用内容、格式标签和内部控制标记保持准确完整；无需调用工具。"
            "输入texts按原顺序对应消息中的文本片段；不得合并、删除或重排片段。"
            '只输出JSON对象 {"texts":["润色后的片段"]}，数量必须一致，不要解释或思考过程。'
            "\n\n【当前人格】\n" + str(persona)
        )
        prompt = json.dumps(
            {"用户本轮消息": str(getattr(event, "message_str", "") or ""), "texts": texts},
            ensure_ascii=False,
        )
        overrides = getattr(plugin, "model_timeout_overrides", {})
        timeout = float(overrides.get("FINAL_REPLY_POLISH_PROVIDER_ID", 30) or 30)
        for attempt in range(2):
            response = None
            completion = ""
            attempt_started = time.monotonic()
            try:
                response = await asyncio.wait_for(
                    plugin.context.llm_generate(
                        chat_provider_id=provider,
                        system_prompt=system,
                        prompt=prompt,
                        max_tokens=max(1024, min(32768, sum(map(len, texts)) * 2)),
                        timeout=timeout,
                        request_max_retries=1,
                    ),
                    timeout=timeout,
                )
                completion = str(getattr(response, "completion_text", "") or "").strip()
                if getattr(response, "role", "") == "err":
                    raise ValueError("provider_error")
                parsed, parse_mode = _parse_polish_payload(completion)
                rewritten = parsed.get("texts") if isinstance(parsed, dict) else None
                if not isinstance(rewritten, list) or len(rewritten) != len(texts):
                    raise ValueError("invalid_text_count")
                rewritten = [_strip_persisted_chat_control_tags(text).strip() if isinstance(text, str) else text for text in rewritten]
                if any(not isinstance(text, str) or (old.strip() and not text.strip()) for old, text in zip(texts, rewritten)):
                    raise ValueError("invalid_text")
                break
            except Exception as exc:
                if attempt == 1:
                    raise
                logger.warning("Final reply polish first attempt failed; retrying once: error=%s provider=%s pieces=%s response_chars=%s", type(exc).__name__, provider, len(texts), len(completion))
                recorder = getattr(plugin, "_record_llm_usage", None)
                try:
                    if callable(recorder):
                        recorder(
                            provider_id=provider, task="final_reply_polish",
                            prompt=system + "\n" + prompt, completion=completion,
                            elapsed_ms=int((time.monotonic() - attempt_started) * 1000),
                            success=False, error=type(exc).__name__, resp=response,
                        )
                except Exception:
                    logger.warning("Final reply polish usage recording failed")
                if ((outbound is None and event.get_result() is not result)
                        or list(result.chain or []) != chain
                        or any(component.text != old for component, old in zip(pieces, texts))):
                    # Do not retry a delivery that another handler has already replaced.
                    response = None
                    completion = ""
                    return
        if (outbound is None and event.get_result() is not result) or list(result.chain or []) != chain:
            error = "result_replaced"
            return
        if any(component.text != old for component, old in zip(pieces, texts)):
            error = "result_changed"
            return
        for component, text in zip(pieces, rewritten):
            component.text = text
        setattr(event, "_companion_final_polish_status", "applied")
        if parse_mode != "strict":
            logger.info("Final reply polish format recovered locally: mode=%s provider=%s", parse_mode, provider)
        logger.info("Final reply polish completed: provider=%s pieces=%s", provider, len(texts))
    except Exception as exc:
        error = type(exc).__name__
        status = getattr(exc, "status_code", None) or getattr(exc, "code", None) or getattr(getattr(exc, "response", None), "status_code", None)
        if re.fullmatch(r"[45]\d{2}", str(status or "")):
            failure_code = str(status)
        elif isinstance(exc, TimeoutError) or "timeout" in error.lower():
            failure_code = "TIMEOUT"
        elif isinstance(exc, ConnectionError) or "connection" in error.lower():
            failure_code = "CONNECTION_ERROR"
        elif isinstance(exc, json.JSONDecodeError):
            failure_code = "INVALID_JSON"
            logger.warning("Final reply polish JSON rejected: reason=%s line=%s column=%s", exc.msg, exc.lineno, exc.colno)
        elif isinstance(exc, ValueError) and str(exc) in {"invalid_text_count", "invalid_text"}:
            failure_code = "INVALID_RESPONSE"
        else:
            # Extract only a status code; never expose raw provider errors or credentials.
            detail = completion if str(exc) == "provider_error" else str(exc)
            match = re.search(r"(?i)(?:\bHTTP(?:/\d(?:\.\d)?)?\s*|(?:status(?:_code)?|code|error)\s*[:=]?\s*)([45]\d{2})\b|^\s*([45]\d{2})\b", detail)
            failure_code = next(group for group in match.groups() if group) if match else "UPSTREAM_ERROR"
        logger.warning("Final reply polish kept original text: %s provider=%s pieces=%s response_chars=%s", error, provider, len(texts), len(completion))
    finally:
        if failure_code and (outbound is not None or event.get_result() is result) and list(result.chain or []) == chain:
            if all(component.text == old for component, old in zip(pieces, texts)):
                last_text = next(component for component in reversed(pieces) if component.text.strip())
                last_text.text = last_text.text.rstrip() + f"（润色模型调用失败：{failure_code}）"
        for component in pieces:
            object.__setattr__(component, "_companion_final_polish_attempted_text", component.text)
        if error:
            setattr(event, "_companion_final_polish_status", "fallback:" + error)
        recorder = getattr(plugin, "_record_llm_usage", None)
        if response is not None or error:
            try:
                if callable(recorder):
                    recorder(
                        provider_id=provider, task="final_reply_polish",
                        prompt=system + "\n" + prompt, completion=completion,
                        elapsed_ms=int((time.monotonic() - attempt_started) * 1000),
                        success=not bool(error), error=error, resp=response,
                    )
            except Exception:
                logger.warning("Final reply polish usage recording failed")


async def polish_outbound_message(plugin: Any, event: Any, message: Any) -> bool:
    """Polish one delivery without waiting for the rest of the task.

    Args:
        plugin: Companion instance owning the outgoing message.
        event: Source event or a target-session context for proactive delivery.
        message: The exact message object about to reach the platform.

    Returns:
        Whether the resulting message may proceed to the existing sender.
    """
    if not getattr(plugin, "enable_final_reply_polish", False):
        return True
    if not any(isinstance(comp, Plain) and comp.text.strip() for comp in getattr(message, "chain", []) or []):
        return True
    activate = getattr(plugin, "_activate_persona_for_event_context", None)
    deactivate = getattr(plugin, "_deactivate_persona_for_event", None)
    token = None
    try:
        if callable(activate):
            token, _ = await activate(event)
        command_reason = getattr(plugin, "_tts_functional_command_reason", None)
        if callable(command_reason) and command_reason(event):
            return True
        # The model must not see delivery metadata as part of the message prose.
        cleaned_chain = []
        for component in message.chain:
            if isinstance(component, Plain):
                component.text = _strip_persisted_chat_control_tags(component.text).strip()
                if not component.text.strip():
                    continue
            cleaned_chain.append(component)
        message.chain = cleaned_chain
        if not message.chain:
            return False
        await polish_final_reply(plugin, event, outbound=message)
        redactor = getattr(plugin, "_redact_outbound_chain_secrets", None)
        if callable(redactor):
            message.chain, _ = redactor(message.chain)
        checker = getattr(plugin, "_forbidden_recall_hit", None)
        text = "\n".join(comp.text for comp in message.chain if isinstance(comp, Plain))
        if callable(checker) and checker(text):
            logger.warning("Final reply polish blocked by outbound content guard")
            return False
        return True
    except Exception as exc:
        logger.warning("Final reply polish delivery setup kept original message: %s", type(exc).__name__)
        return True
    finally:
        if callable(deactivate):
            deactivate(token)
