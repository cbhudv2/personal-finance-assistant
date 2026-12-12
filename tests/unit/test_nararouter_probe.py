import json
from decimal import Decimal

import httpx
import pytest

from scripts.probe_nararouter_models import (
    MODELS,
    NaraRouterSettings,
    balance,
    number,
    pricing,
    probe,
)


@pytest.mark.parametrize(
    ("value", "expected"),
    [(None, None), (True, None), ("NaN", None), ("Infinity", None), (-1, None), (0, Decimal(0))],
)
def test_invalid_cost_is_not_misclassified_as_free(value, expected):
    assert number(value) == expected


@pytest.mark.parametrize("model", MODELS)
@pytest.mark.parametrize("cost", [None, 0, "0.01"])
async def test_success_reports_cost_evidence_without_assuming_free(model, cost):
    requests = []

    def handle(request):
        assert request.headers["Authorization"] == "Bearer synthetic-private-key"
        payload = json.loads(request.content)
        requests.append((request.url.path, payload))
        if request.url.path == "/mcp":
            return httpx.Response(
                200,
                json={"result": {"content": [{"type": "text", "text": '{"total":"100"}'}]}},
            )
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": "OK"}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 5, "completion_tokens": 1, "cost": cost},
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        result = await probe(
            client,
            NaraRouterSettings(_env_file=None, nararouter_api_key="synthetic-private-key"),
            model,
        )
    assert result["response"] == "ok" and result["http_status"] == 200
    assert result["billing"] == (
        "unknown"
        if cost is None
        else "reported_zero_cost_for_this_request"
        if cost == 0
        else "reported_paid"
    )
    assert result["account_balance_delta_rp"] == "0"
    assert len(requests) == 3
    request = requests[1][1]
    assert request == {"model": model, "messages": [{"role": "user", "content": "Hello"}]}
    assert "synthetic-private-key" not in json.dumps(result)


@pytest.mark.parametrize("status", [400, 401, 402, 403, 404, 429, 500, 503])
async def test_failures_are_not_retried_and_do_not_echo_provider_messages(status):
    requests = []

    def handle(request):
        requests.append(request)
        return httpx.Response(
            status,
            json={"error": {"type": "synthetic_error", "message": "Private API key or payload"}},
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        result = await probe(
            client, NaraRouterSettings(_env_file=None, nararouter_api_key="test"), MODELS[0]
        )
    assert result["http_status"] == status
    assert result["billing"] == (
        "credits_required" if status == 402 else "unknown_request_rejected"
    )
    assert len([request for request in requests if request.url.path.endswith("/completions")]) == 1
    assert "Private" not in json.dumps(result)


async def test_connection_failure_does_not_claim_paid_or_free_or_echo_exception():
    def handle(request):
        raise httpx.ConnectError("Private credential in upstream error")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        result = await probe(
            client, NaraRouterSettings(_env_file=None, nararouter_api_key="test"), MODELS[0]
        )
    assert result["billing"] == "unknown_connection_failed"
    assert result["http_status"] is None
    assert "Private" not in json.dumps(result)


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"choices": None},
        {"choices": []},
        {"choices": [{"message": None}]},
        {"choices": [{"message": {"content": None}, "finish_reason": "length"}]},
    ],
)
async def test_malformed_success_is_not_reported_as_working(body):
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda request: httpx.Response(200, json=body))
    ) as client:
        result = await probe(
            client, NaraRouterSettings(_env_file=None, nararouter_api_key="test"), MODELS[0]
        )
    assert result["response"] == "empty_truncated_or_invalid"
    assert result["billing"] == "unknown"


@pytest.mark.parametrize(
    "result",
    [
        {"structuredContent": {"total": "12.5"}},
        {"content": [{"type": "text", "text": '{"total":"12.5"}'}]},
        {"structuredContent": {"balance": "12.5"}},
        {"content": [{"type": "text", "text": '{"balance":"12.5"}'}]},
    ],
)
async def test_documented_balance_metadata_handles_mcp_shapes(result):
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda request: httpx.Response(200, json={"result": result}))
    ) as client:
        assert await balance(client, "https://router.bynara.id", {}) == Decimal("12.5")


async def test_published_prices_do_not_assert_account_free_entitlement():
    def handle(request):
        assert str(request.url) == "https://router.bynara.id/api/pricing"
        assert "Authorization" not in request.headers
        return httpx.Response(
            200,
            json={
                "data": [
                    {
                        "alias": "deepseek-v4-pro",
                        "payg_enabled": True,
                        "free_for_paid": False,
                        "input_credit_per_1k": 5.9,
                        "output_credit_per_1k": 17.7,
                    },
                    {"alias": "unrequested-model"},
                ]
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        rates = await pricing(client, NaraRouterSettings(_env_file=None, nararouter_api_key="test"))
    assert rates == {
        "deepseek-v4-pro": {
            "payg_enabled": True,
            "free_for_paid": False,
            "input_credit_per_1k": "5.9",
            "output_credit_per_1k": "17.7",
        }
    }


@pytest.mark.parametrize("body", [{}, {"data": None}, {"data": [None]}])
async def test_missing_or_invalid_pricing_is_unknown(body):
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda request: httpx.Response(200, json=body))
    ) as client:
        assert not await pricing(
            client, NaraRouterSettings(_env_file=None, nararouter_api_key="test")
        )
