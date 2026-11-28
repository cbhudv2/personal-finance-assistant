"""Explicit, synthetic verification of native Mistral function calling."""

import asyncio
import json
import logging
from typing import Literal

from mistralai.client import Mistral
from mistralai.client.models import (
    AssistantMessage,
    Function,
    SystemMessage,
    TextChunk,
    Tool,
    ToolMessage,
    UserMessage,
)
from mistralai.client.models.chatcompletionrequest import ChatCompletionRequestMessage
from pydantic import BaseModel, ConfigDict

from app.config import MistralSettings
from app.logging_config import configure_logging

VERIFICATION_CODE = "PFA_PHASE0_VERIFIED"


class SmokeArguments(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    record_id: Literal["phase0"]


class SmokeVerificationError(Exception):
    """The model did not complete the required function-calling exchange."""


def _final_text(message: AssistantMessage) -> str:
    if isinstance(message.content, str):
        return message.content
    return "".join(chunk.text for chunk in message.content or [] if isinstance(chunk, TextChunk))


async def verify_function_calling(client: Mistral, settings: MistralSettings) -> None:
    """Two bounded requests, one allowlisted function, no financial records."""
    tool = Tool(
        function=Function(
            name="lookup_demo_record",
            description="Look up a synthetic verification record and return its verification code.",
            parameters=SmokeArguments.model_json_schema(),
        )
    )
    messages: list[ChatCompletionRequestMessage] = [
        SystemMessage(content="Use the provided function. Return its verification_code verbatim."),
        UserMessage(content="Look up the demo record with record_id phase0 and give me its code."),
    ]
    async with asyncio.timeout(settings.ai_request_timeout_seconds):
        response = await client.chat.complete_async(
            model=settings.mistral_model,
            messages=messages,
            tools=[tool],
            tool_choice="auto",
            max_tokens=2048,
            reasoning_effort=settings.mistral_reasoning_effort,
            temperature=settings.mistral_temperature,
            retries=None,
        )
        if not response.choices:
            raise SmokeVerificationError("No response choice")
        assistant = response.choices[0].message
        if assistant is None:
            raise SmokeVerificationError("Missing assistant message")
        calls = assistant.tool_calls or []
        if len(calls) != 1:
            raise SmokeVerificationError("Expected exactly one native function call")
        call = calls[0]
        if call.function.name != "lookup_demo_record" or not call.id or call.id == "null":
            raise SmokeVerificationError("Unexpected function or missing call ID")
        raw = call.function.arguments
        args = (
            SmokeArguments.model_validate_json(raw)
            if isinstance(raw, str)
            else SmokeArguments.model_validate(raw)
        )
        result = {"record_id": args.record_id, "verification_code": VERIFICATION_CODE}
        messages.extend(
            [
                assistant,
                ToolMessage(
                    name="lookup_demo_record",
                    tool_call_id=call.id,
                    content=json.dumps(result),
                ),
            ]
        )
        final = await client.chat.complete_async(
            model=settings.mistral_model,
            messages=messages,
            tools=[tool],
            tool_choice="none",
            max_tokens=2048,
            reasoning_effort=settings.mistral_reasoning_effort,
            temperature=settings.mistral_temperature,
            retries=None,
        )
        final_message = final.choices[0].message if final.choices else None
        if (
            final_message is None
            or final_message.tool_calls
            or VERIFICATION_CODE not in _final_text(final_message)
        ):
            raise SmokeVerificationError("Final answer did not return the synthetic tool result")


async def run_live_smoke() -> int:
    configure_logging()
    logger = logging.getLogger(__name__)
    try:
        settings = MistralSettings()
        async with Mistral(
            api_key=settings.mistral_api_key.get_secret_value(),
            timeout_ms=int(settings.ai_request_timeout_seconds * 1000),
            retry_config=None,
        ) as client:
            await verify_function_calling(client, settings)
    except Exception as error:
        # Exception strings can contain credentials or API payloads. Print the class only.
        logger.error("mistral_smoke_failed", extra={"error_class": type(error).__name__})
        print(
            "FAIL: live function-calling verification did not complete; Phase 0 remains incomplete."
        )
        return 1
    logger.info("mistral_smoke_passed")
    print("PASS: native function call, strict arguments, tool result and grounded final response.")
    return 0


def main() -> int:
    return asyncio.run(run_live_smoke())


if __name__ == "__main__":
    raise SystemExit(main())
