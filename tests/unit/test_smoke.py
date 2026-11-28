import asyncio
import json

import httpx
import pytest
from mistralai.client import Mistral
from mistralai.client.errors import SDKError
from pydantic import ValidationError

from app.ai.smoke import VERIFICATION_CODE, SmokeVerificationError, verify_function_calling
from app.config import MistralSettings


def response(message):
    return {
        "id": "synthetic-response",
        "object": "chat.completion",
        "model": "zai-glm-5-3-flash",
        "created": 0,
        "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
        "choices": [{"index": 0, "finish_reason": "stop", "message": message}],
    }


def function_call(name="lookup_demo_record", arguments='{"record_id":"phase0"}'):
    return {
        "role": "assistant",
        "content": None,
        "tool_calls": [
            {
                "id": "call12345",
                "type": "function",
                "function": {"name": name, "arguments": arguments},
            }
        ],
    }


async def exercise(first=None, final=None, status_code=200, deadline_seconds=30, delay=0):
    requests = []

    async def handler(request):
        requests.append(json.loads(request.content))
        if delay:
            await asyncio.sleep(delay)
        if status_code != 200:
            return httpx.Response(status_code, json={"message": "synthetic API failure"})
        message = (
            (first if first is not None else function_call())
            if len(requests) == 1
            else (
                final if final is not None else {"role": "assistant", "content": VERIFICATION_CODE}
            )
        )
        return httpx.Response(200, json=response(message))

    settings = MistralSettings(
        _env_file=None, mistral_api_key="synthetic", ai_request_timeout_seconds=deadline_seconds
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        async with Mistral(api_key="synthetic", async_client=http) as client:
            await verify_function_calling(client, settings)
    return requests


async def test_native_round_trip_uses_sdk_and_links_tool_result():
    requests = await exercise()
    assert len(requests) == 2
    assert requests[0]["model"] == "zai-glm-5-3-flash"
    assert all(request["reasoning_effort"] == "high" for request in requests)
    assert all(request["temperature"] == 0.6 for request in requests)
    assert requests[0]["tools"][0]["function"]["parameters"]["additionalProperties"] is False
    tool_message = requests[1]["messages"][-1]
    assert tool_message["tool_call_id"] == "call12345"
    assert json.loads(tool_message["content"])["verification_code"] == VERIFICATION_CODE


@pytest.mark.parametrize(
    "message",
    [
        {"role": "assistant", "content": "No tool used"},
        function_call(name="execute_sql"),
    ],
)
async def test_missing_or_unapproved_call_rejected(message):
    with pytest.raises(SmokeVerificationError):
        await exercise(first=message)


@pytest.mark.parametrize("arguments", ['{"record_id":"wrong"}', '{"record_id":"phase0","sql":"x"}'])
async def test_arguments_strictly_validated(arguments):
    with pytest.raises(ValidationError):
        await exercise(first=function_call(arguments=arguments))


async def test_final_answer_must_use_tool_result():
    with pytest.raises(SmokeVerificationError):
        await exercise(final={"role": "assistant", "content": "Invented result"})


async def test_timeout_is_bounded():
    with pytest.raises(TimeoutError):
        await exercise(deadline_seconds=0.01, delay=0.1)


async def test_api_failure_is_not_success():
    with pytest.raises(SDKError):
        await exercise(status_code=401)
