"""Bounded native function-calling orchestration with no financial commit tool."""

import asyncio
import json
import logging
from time import monotonic

import httpx
from pydantic import ValidationError

from app.ai.client import CloudflareClient
from app.ai.context import build_context
from app.ai.messages import AssistantMessage, ChatMessage, SystemMessage, ToolMessage
from app.ai.normalization import EnglishRequest
from app.ai.schemas import FinalReply
from app.ai.tools import ToolSession, encode_json
from app.services.confirmations import ConfirmationService
from app.services.conversations import ConversationService
from app.services.interpretation import AIProtocolError, AIUnavailableError, InterpretationResult
from app.services.transactions import LOCAL_TIMEZONE

logger = logging.getLogger(__name__)


class FinanceAgent:
    def __init__(self, client: CloudflareClient, financial: ConfirmationService) -> None:
        self.client, self.financial = client, financial
        self.conversations = ConversationService(financial)

    @staticmethod
    def _text(message: AssistantMessage) -> str:
        return message.content or ""

    async def _final_reply(
        self,
        assistant: AssistantMessage,
        messages: list[ChatMessage],
        retries: list[int],
        evidence: set[str],
        proposal_ready: bool,
    ) -> FinalReply:
        try:
            text = self._text(assistant).strip()
            if text.startswith(("```json\n", "```\n")) and text.endswith("```"):
                text = text.split("\n", 1)[1][:-3].strip()
            reply = FinalReply.model_validate_json(text)
        except ValidationError:
            reply = None
        if reply is not None and (
            reply.answer_kind != "answer" or reply.evidence and set(reply.evidence) <= evidence
        ):
            return reply
        # One tools-disabled repair handles malformed JSON and incorrect/missing
        # evidence references. The caller still enforces grounding after repair.
        messages.append(assistant)
        messages.append(
            SystemMessage(
                content=(
                    "Convert your previous final reply into ONLY the following JSON schema. "
                    "Do not add proposals or change the user's intent. A request for missing "
                    "information is clarification, not proposal. Financial answers require "
                    "evidence containing the actual native call IDs, never function names. "
                    "Use only these successful current read-tool IDs: "
                    + json.dumps(sorted(evidence))
                    + ". Valid staged mutation available: "
                    + str(proposal_ready).lower()
                    + ". If all requested changes are staged, use proposal; proposals do not "
                    "require read evidence. Never discard a complete staged expense merely "
                    "because it has no read-tool evidence. If anything requested remains "
                    "missing, use clarification, never a partial proposal. "
                    "Do not invent financial facts. With no read evidence or complete proposal, "
                    "use clarification "
                    "to request missing information, or help for nonfinancial guidance/greetings. "
                    "Language must be a language code, e.g. en or sr. Schema: "
                    + json.dumps(FinalReply.model_json_schema())
                )
            )
        )
        formatted = await self._complete(messages, retries, final_only=True)
        if formatted.tool_calls:
            raise AIProtocolError("Unexpected tool calls in the final formatting turn.") from None
        return FinalReply.model_validate_json(self._text(formatted))

    async def _complete(
        self,
        messages: list[ChatMessage],
        retries: list[int],
        *,
        final_only: bool,
        normalization: tuple[str, str] | None = None,
    ) -> AssistantMessage:
        while True:
            try:
                if normalization is not None:
                    return await self.client.normalize(*normalization)
                return await self.client.complete(messages, final_only=final_only)
            except (httpx.RequestError, httpx.HTTPStatusError) as error:
                transient = isinstance(error, httpx.RequestError) or error.response.status_code in {
                    408,
                    429,
                    500,
                    502,
                    503,
                    504,
                }
                if not transient or retries[0] >= self.client.settings.ai_max_retries:
                    raise AIUnavailableError(
                        "The language service is unavailable.",
                        provider_status=error.response.status_code
                        if isinstance(error, httpx.HTTPStatusError)
                        else None,
                        provider_error_class=type(error).__name__,
                    ) from None
                retries[0] += 1
                await asyncio.sleep(0.1 * retries[0])

    async def respond(self, update_id: int, message_id: int, content: str) -> InterpretationResult:
        started = monotonic()
        try:
            async with asyncio.timeout(self.client.settings.ai_request_timeout_seconds):
                return await self._respond(update_id, message_id, content)
        except TimeoutError:
            logger.warning("ai_request_failed", extra={"error_class": "TimeoutError"})
            raise AIUnavailableError("The language request timed out.") from None
        except ValidationError:
            logger.warning("ai_request_failed", extra={"error_class": "ValidationError"})
            raise AIProtocolError("The language service returned an invalid reply.") from None
        except Exception as error:
            metadata: dict[str, str | int] = {"error_class": type(error).__name__}
            if isinstance(error, AIUnavailableError):
                metadata["error_class"] = error.provider_error_class or type(error).__name__
                if error.provider_status is not None:
                    metadata["status"] = error.provider_status
            logger.warning("ai_request_failed", extra=metadata)
            raise
        finally:
            logger.info(
                "ai_request_completed", extra={"duration_ms": int((monotonic() - started) * 1000)}
            )

    async def _respond(self, update_id: int, message_id: int, content: str) -> InterpretationResult:
        incoming = await self.conversations.begin_ai(update_id, message_id, content)
        if incoming.processed:
            return InterpretationResult(operation_id=incoming.operation_id, duplicate=True)
        active = await self.financial.active_edit()
        now = self.financial._now()
        language = await self.conversations.language()
        retries = [0]
        translated = await self._complete(
            [], retries, final_only=True, normalization=(content, language)
        )
        if translated.tool_calls:
            raise AIProtocolError("Normalization must not request tools.")
        try:
            normalized = EnglishRequest.model_validate_json(self._text(translated))
            if not normalized.preserves_literals(content):
                raise ValueError("Normalization changed request literals")
        except (ValidationError, ValueError):
            normalized = None
            logger.warning(
                "ai_normalization_rejected", extra={"error_class": "InvalidNormalization"}
            )
        messages = build_context(incoming, now, active, language, normalized)
        tools = ToolSession(self.financial, now.astimezone(LOCAL_TIMEZONE).date(), active)
        cache: dict[str, tuple[str, str, str]] = {}
        max_rounds = self.client.settings.ai_max_tool_rounds
        for round_index in range(max_rounds + 1):
            assistant = await self._complete(
                messages, retries, final_only=round_index == max_rounds
            )
            calls = assistant.tool_calls or []
            if not calls:
                reply = await self._final_reply(
                    assistant,
                    messages,
                    retries,
                    tools.read_evidence,
                    tools.payload() is not None and not tools.aborted,
                )
                if reply.answer_kind == "answer" and (
                    not reply.evidence or not set(reply.evidence) <= tools.read_evidence
                ):
                    raise AIProtocolError(
                        "A financial answer requires current authoritative evidence."
                    )
                payload = tools.payload()
                if reply.answer_kind == "proposal":
                    if payload is None or tools.aborted:
                        raise AIProtocolError(
                            "An incomplete batch cannot become a pending operation."
                        )
                    operation = await self.financial.finalize_ai(
                        payload, update_id, reply.language, tools.revision
                    )
                    return InterpretationResult(operation_id=operation.id)
                await self.conversations.complete_ai(update_id, reply.language)
                return InterpretationResult(reply=reply.reply)
            if round_index == max_rounds or len(calls) > 20:
                raise AIProtocolError("The tool execution budget was exceeded.")
            messages.append(assistant)
            for call in calls:
                if not call.id or call.id == "null":
                    raise AIProtocolError("Missing native tool call identifier.")
                args = call.function.arguments
                canonical = args if isinstance(args, str) else encode_json(args)
                cached = cache.get(call.id)
                if cached:
                    if cached[:2] != (call.function.name, canonical):
                        raise AIProtocolError(
                            "A tool identifier was reused with different arguments."
                        )
                    result = cached[2]
                else:
                    result = await tools.execute(call.id, call.function.name, args)
                    cache[call.id] = (call.function.name, canonical, result)
                messages.append(ToolMessage(tool_call_id=call.id, content=result))
        raise AIProtocolError("The tool execution budget was exceeded.")
