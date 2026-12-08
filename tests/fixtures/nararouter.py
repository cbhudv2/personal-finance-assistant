import inspect
import json
from contextlib import asynccontextmanager

import httpx

from app.ai.agent import FinanceAgent
from app.ai.client import NaraRouterClient
from app.config import NaraRouterSettings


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


class ScriptedNaraRouter:
    def __init__(self, responses):
        self.responses = list(responses)
        self.requests = []

    async def handle(self, request):
        assert str(request.url) == "https://router.bynara.id/v1/chat/completions"
        assert request.headers["Authorization"] == "Bearer synthetic-api-key"
        self.requests.append(json.loads(request.content))
        if not self.responses:
            raise AssertionError("Unscripted NaraRouter request")
        result = self.responses.pop(0)
        if callable(result):
            result = result(self.requests[-1])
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
                "model": "glm-5.3-flash-abliterated",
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
async def agent_for(financial, responses, **overrides):
    script = ScriptedNaraRouter(responses)
    values = {"nararouter_api_key": "synthetic-api-key", **overrides}
    settings = NaraRouterSettings(_env_file=None, **values)
    async with httpx.AsyncClient(transport=httpx.MockTransport(script.handle)) as http:
        wrapper = NaraRouterClient(settings, http)
        try:
            yield FinanceAgent(wrapper, financial), script
        finally:
            await wrapper.close()
