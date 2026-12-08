"""Explicit, synthetic verification of NaraRouter native function calling."""

import asyncio
import json
import logging
from typing import Literal

from pydantic import BaseModel, ConfigDict

from app.ai.client import NaraRouterClient
from app.ai.messages import ChatMessage, SystemMessage, ToolMessage, UserMessage
from app.config import NaraRouterSettings
from app.logging_config import configure_logging

VERIFICATION_CODE = "PFA_PHASE0_VERIFIED"


class SmokeArguments(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    record_id: Literal["phase0"]


class SmokeVerificationError(Exception):
    """The model did not complete the required function-calling exchange."""


async def verify_function_calling(client: NaraRouterClient) -> None:
    """Two bounded requests, one allowlisted function, no financial records."""
    tool = {
        "type": "function",
        "function": {
            "name": "lookup_demo_record",
            "description": "Look up a synthetic record and return its verification code.",
            "parameters": SmokeArguments.model_json_schema(),
        },
    }
    messages: list[ChatMessage] = [
        SystemMessage(content="Use the provided function. Return its verification_code verbatim."),
        UserMessage(content="Look up the demo record with record_id phase0 and give me its code."),
    ]
    async with asyncio.timeout(client.settings.ai_request_timeout_seconds):
        assistant = await client.chat(messages, tools=[tool])
        calls = assistant.tool_calls or []
        if len(calls) != 1:
            raise SmokeVerificationError("Expected exactly one native function call")
        call = calls[0]
        if call.function.name != "lookup_demo_record" or call.id == "null":
            raise SmokeVerificationError("Unexpected function or missing call ID")
        args = SmokeArguments.model_validate_json(call.function.arguments)
        result = {"record_id": args.record_id, "verification_code": VERIFICATION_CODE}
        messages.extend(
            [
                assistant,
                ToolMessage(
                    tool_call_id=call.id,
                    content=json.dumps(result),
                ),
            ]
        )
        final = await client.chat(messages, tools=[tool], final_only=True)
        if final.tool_calls or VERIFICATION_CODE not in (final.content or ""):
            raise SmokeVerificationError("Final answer did not return the synthetic tool result")


async def run_live_smoke() -> int:
    configure_logging()
    logger = logging.getLogger(__name__)
    client: NaraRouterClient | None = None
    try:
        client = NaraRouterClient(NaraRouterSettings())
        await verify_function_calling(client)
    except Exception as error:
        # Exception strings can contain credentials or API payloads. Print the class only.
        logger.error("nararouter_smoke_failed", extra={"error_class": type(error).__name__})
        print("FAIL: live NaraRouter function-calling verification did not complete.")
        return 1
    finally:
        if client is not None:
            await client.close()
    logger.info("nararouter_smoke_passed")
    print("PASS: native function call, strict arguments, tool result and grounded final response.")
    return 0


def main() -> int:
    return asyncio.run(run_live_smoke())


if __name__ == "__main__":
    raise SystemExit(main())
