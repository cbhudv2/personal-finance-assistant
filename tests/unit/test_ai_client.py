import json

import httpx
import pytest

from app.ai.client import CloudflareClient
from app.ai.messages import SystemMessage, UserMessage
from app.config import CloudflareSettings
from app.services.interpretation import AIProtocolError


def completion(message=None, finish_reason="stop"):
    return {
        "choices": [
            {
                "message": message or {"role": "assistant", "content": "Synthetic answer"},
                "finish_reason": finish_reason,
            }
        ]
    }


async def test_chat_sends_authenticated_openai_request_and_final_json_controls():
    requests = []

    def handle(request):
        assert request.method == "POST"
        assert (
            str(request.url)
            == "https://api.cloudflare.com/client/v4/accounts/aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa/ai/v1/chat/completions"
        )
        assert request.headers["Authorization"] == "Bearer synthetic-key"
        assert request.headers["Content-Type"] == "application/json"
        requests.append(json.loads(request.content))
        return httpx.Response(200, json=completion())

    settings = CloudflareSettings(
        _env_file=None,
        cloudflare_account_id="a" * 32,
        cloudflare_api_key="synthetic-key",
        cloudflare_model="synthetic-model-override",
        cloudflare_enable_thinking=False,
        cloudflare_temperature=0.2,
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as http:
        client = CloudflareClient(settings, http)
        messages = [SystemMessage(content="Synthetic prompt"), UserMessage(content="Hello")]
        await client.complete(messages)
        await client.complete(messages, final_only=True)
    assert all(request["model"] == "synthetic-model-override" for request in requests)
    assert all(
        request["chat_template_kwargs"] == {"enable_thinking": False, "clear_thinking": False}
        for request in requests
    )
    assert all("reasoning_effort" not in request for request in requests)
    assert all(request["max_completion_tokens"] == 8192 for request in requests)
    assert all("max_tokens" not in request for request in requests)
    assert all(request["temperature"] == 0.2 for request in requests)
    assert all(request["stream"] is False for request in requests)
    assert all(request["parallel_tool_calls"] is False for request in requests)
    assert requests[0]["tool_choice"] == "auto" and "response_format" not in requests[0]
    assert requests[1]["tool_choice"] == "none"
    assert requests[1]["response_format"]["type"] == "json_schema"
    assert requests[1]["response_format"]["json_schema"]["name"] == "FinalReply"
    assert requests[1]["response_format"]["json_schema"]["strict"] is True
    assert all("confirm" not in tool["function"]["name"] for tool in requests[0]["tools"])
    assert "synthetic-key" not in json.dumps(requests)


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"success": False, "errors": [{"code": 10000, "message": "Private Cloudflare error"}]},
        {"choices": []},
        {"choices": [{"finish_reason": "stop", "message": None}]},
        completion(finish_reason="length"),
        completion(finish_reason="content_filter"),
        completion({"role": "user", "content": "Untrusted role"}),
        completion({"role": "assistant", "content": None}),
        completion({"role": "assistant", "content": None, "reasoning_content": "No final answer"}),
        completion(
            {
                "role": "assistant",
                "tool_calls": [
                    {"id": "id1", "type": "function", "function": {"name": "get_balance"}}
                ],
            }
        ),
        completion({"role": "assistant", "tool_calls": [{"type": "function"}]}),
    ],
)
async def test_malformed_or_incomplete_responses_fail_closed(payload):
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda request: httpx.Response(200, json=payload))
    ) as http:
        client = CloudflareClient(
            CloudflareSettings(
                _env_file=None, cloudflare_account_id="a" * 32, cloudflare_api_key="test"
            ),
            http,
        )
        with pytest.raises(AIProtocolError):
            await client.complete([UserMessage(content="Synthetic")])


async def test_non_json_provider_response_is_safe_protocol_failure():
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(
            lambda request: httpx.Response(200, text="Private upstream body")
        )
    ) as http:
        client = CloudflareClient(
            CloudflareSettings(
                _env_file=None, cloudflare_account_id="a" * 32, cloudflare_api_key="test"
            ),
            http,
        )
        with pytest.raises(AIProtocolError) as caught:
            await client.complete([UserMessage(content="Synthetic")])
    assert "Private upstream body" not in str(caught.value)


async def test_redirect_is_not_followed_with_api_credentials():
    requests = []

    def handle(request):
        requests.append(request)
        return httpx.Response(307, headers={"Location": "https://unexpected.example/chat"})

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handle), follow_redirects=True
    ) as http:
        client = CloudflareClient(
            CloudflareSettings(
                _env_file=None, cloudflare_account_id="a" * 32, cloudflare_api_key="test"
            ),
            http,
        )
        with pytest.raises(httpx.HTTPStatusError):
            await client.complete([UserMessage(content="Synthetic")])
    assert len(requests) == 1


async def test_client_closes_http_transport():
    http = httpx.AsyncClient(transport=httpx.MockTransport(lambda request: httpx.Response(500)))
    client = CloudflareClient(
        CloudflareSettings(
            _env_file=None, cloudflare_account_id="a" * 32, cloudflare_api_key="test"
        ),
        http,
    )
    await client.close()
    assert http.is_closed
