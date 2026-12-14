import inspect
import json
from contextlib import asynccontextmanager

import httpx

from app.ai.agent import FinanceAgent
from app.ai.client import CloudflareClient
from app.config import CloudflareSettings


def tool(name, arguments, call_id="call00001"):
    return {
        "id": call_id,
        "type": "function",
        "function": {"name": name, "arguments": json.dumps(arguments)},
    }


def calls(*items):
    return {"role": "assistant", "content": None, "tool_calls": list(items)}


def final(kind="proposal", reply="Please confirm the proposal.", language="en", evidence=()):
    return {
        "role": "assistant",
        "content": json.dumps(
            {"answer_kind": kind, "reply": reply, "language": language, "evidence": list(evidence)}
        ),
    }


def proposed(amount=80000, type="income", description="Salary", day=None, **extra):
    result = {
        "type": type,
        "amount_cents": amount,
        "description": description,
        "category": "essentials_living" if type == "expense" else None,
        **extra,
    }
    if day:
        result["transaction_date"] = day
    return result


class ScriptedCloudflare:
    def __init__(self, responses, normalizations=None):
        self.responses = list(responses)
        self.requests = []
        self.normalizations = list(normalizations or [])
        self.normalization_requests = []

    async def handle(self, request):
        assert (
            str(request.url)
            == "https://api.cloudflare.com/client/v4/accounts/aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa/ai/v1/chat/completions"
        )
        assert request.headers["Authorization"] == "Bearer synthetic-api-key"
        payload = json.loads(request.content)
        normalizing = (
            payload.get("response_format", {}).get("json_schema", {}).get("name")
            == "EnglishRequest"
        )
        if normalizing:
            self.normalization_requests.append(payload)
            original = json.loads(payload["messages"][-1]["content"])
            result = (
                self.normalizations.pop(0)
                if self.normalizations
                else {
                    "role": "assistant",
                    "content": json.dumps(
                        {"english_text": original["original_request"], "language": "en"}
                    ),
                }
            )
        else:
            self.requests.append(payload)
            if not self.responses:
                raise AssertionError("Unscripted Cloudflare request")
            result = self.responses.pop(0)
        if callable(result):
            result = result(payload)
            if inspect.isawaitable(result):
                result = await result
        if isinstance(result, Exception):
            raise result
        if isinstance(result, int):
            return httpx.Response(
                result,
                json={"error": {"type": "synthetic_error", "message": "Synthetic API error"}},
            )
        return httpx.Response(
            200,
            json={
                "id": "synthetic",
                "object": "chat.completion",
                "model": "@cf/zai-org/glm-4.7-flash",
                "created": 0,
                "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
                "choices": [
                    {
                        "index": 0,
                        "finish_reason": "tool_calls" if result.get("tool_calls") else "stop",
                        "message": result,
                    }
                ],
            },
        )


@asynccontextmanager
async def agent_for(financial, responses, *, normalizations=None, **overrides):
    script = ScriptedCloudflare(responses, normalizations)
    values = {
        "cloudflare_account_id": "a" * 32,
        "cloudflare_api_key": "synthetic-api-key",
        **overrides,
    }
    settings = CloudflareSettings(_env_file=None, **values)
    async with httpx.AsyncClient(transport=httpx.MockTransport(script.handle)) as http:
        wrapper = CloudflareClient(settings, http)
        try:
            yield FinanceAgent(wrapper, financial), script
        finally:
            await wrapper.close()
