"""Explicit minimal model probes; no finance database, Telegram, retries or raw API logs."""

import asyncio
import json
import re
from decimal import Decimal, InvalidOperation
from typing import Any
from urllib.parse import urlsplit

import httpx
from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class NaraRouterSettings(BaseSettings):
    """Legacy diagnostic credentials, independent of the application provider."""

    model_config = SettingsConfigDict(
        env_file=".env", env_file_encoding="utf-8", extra="ignore", hide_input_in_errors=True
    )
    nararouter_api_key: SecretStr
    nararouter_base_url: str = "https://router.bynara.id/v1"


MODELS = ("auto/bynara", "deepseek-v4.1-flash", "deepseek-v4-flash", "deepseek-v4-pro")


def number(value: Any) -> Decimal | None:
    if isinstance(value, bool) or not isinstance(value, str | int | float):
        return None
    try:
        result = Decimal(str(value))
    except InvalidOperation:
        return None
    return result if result.is_finite() and result >= 0 else None


async def balance(client: httpx.AsyncClient, root: str, headers: dict[str, str]) -> Decimal | None:
    """The documented MCP get_balance tool is a free read; missing metadata is unknown."""
    try:
        response = await client.post(
            root + "/mcp",
            headers={**headers, "Accept": "application/json, text/event-stream"},
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {"name": "get_balance", "arguments": {}},
            },
        )
        response.raise_for_status()
        result = response.json()["result"]
        if result.get("isError"):
            return None
        structured = result.get("structuredContent")
        if isinstance(structured, dict):
            return number(structured.get("total", structured.get("balance")))
        for item in result.get("content", []):
            if item.get("type") == "text":
                body = json.loads(item["text"])
                if isinstance(body, dict):
                    return number(body.get("total", body.get("balance")))
    except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError):
        pass
    return None


async def pricing(
    client: httpx.AsyncClient, settings: NaraRouterSettings
) -> dict[str, dict[str, str | bool]]:
    """Published PAYG rates are distinct from account-specific free entitlements."""
    url = urlsplit(settings.nararouter_base_url)
    try:
        response = await client.get(f"{url.scheme}://{url.netloc}/api/pricing")
        response.raise_for_status()
        entries = response.json()["data"]
        result: dict[str, dict[str, str | bool]] = {}
        for entry in entries:
            alias = entry.get("alias")
            if alias not in MODELS:
                continue
            rates: dict[str, str | bool] = {}
            for field in ("payg_enabled", "free_for_paid"):
                if type(entry.get(field)) is bool:
                    rates[field] = entry[field]
            for field in ("input_credit_per_1k", "output_credit_per_1k"):
                value = number(entry.get(field))
                if value is not None:
                    rates[field] = str(value)
            result[alias] = rates
        return result
    except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError):
        return {}


async def probe(
    client: httpx.AsyncClient, settings: NaraRouterSettings, model: str
) -> dict[str, str | int | None]:
    headers = {"Authorization": "Bearer " + settings.nararouter_api_key.get_secret_value()}
    url = urlsplit(settings.nararouter_base_url)
    root = f"{url.scheme}://{url.netloc}"
    before = await balance(client, root, headers)
    result: dict[str, str | int | None] = {"model": model, "http_status": None}
    try:
        response = await client.post(
            settings.nararouter_base_url + "/chat/completions",
            headers=headers,
            json={
                "model": model,
                "messages": [{"role": "user", "content": "Hello"}],
            },
        )
        result["http_status"] = response.status_code
        if response.status_code == 402:
            result["billing"] = "credits_required"
        elif not response.is_success:
            result["billing"] = "unknown_request_rejected"
        else:
            result["billing"] = "unknown"
        try:
            body = response.json()
        except ValueError:
            result["response"] = "invalid_json"
        else:
            if not isinstance(body, dict):
                result["response"] = "invalid_json_shape"
            elif response.is_success:
                choices = body.get("choices")
                choice = (
                    choices[0]
                    if isinstance(choices, list)
                    and len(choices) == 1
                    and isinstance(choices[0], dict)
                    and isinstance(choices[0].get("message"), dict)
                    else {}
                )
                result["response"] = (
                    "ok"
                    if choice.get("finish_reason") == "stop"
                    and isinstance(choice.get("message", {}).get("content"), str)
                    and bool(choice.get("message", {}).get("content"))
                    else "empty_truncated_or_invalid"
                )
                usage = body.get("usage")
                if isinstance(usage, dict):
                    for field in ("prompt_tokens", "completion_tokens"):
                        value = usage.get(field)
                        if type(value) is int and value >= 0:
                            result[field] = value
                    cost = number(usage.get("cost"))
                    if cost is not None:
                        result["reported_cost"] = str(cost)
                        result["billing"] = (
                            "reported_zero_cost_for_this_request" if cost == 0 else "reported_paid"
                        )
            else:
                error = body.get("error")
                code = error.get("type") if isinstance(error, dict) else None
                if isinstance(code, str) and re.fullmatch(r"[A-Za-z_]{1,60}", code):
                    result["error_type"] = code
    except httpx.HTTPError as error:
        result["response"] = type(error).__name__
        result["billing"] = "unknown_connection_failed"
    after = await balance(client, root, headers)
    if before is not None and after is not None:
        # Pollers/other clients or delayed settlement may affect account deltas.
        result["account_balance_delta_rp"] = str(after - before)
    return result


async def run() -> int:
    try:
        settings = NaraRouterSettings()
    except ValueError:
        print("Configure NARAROUTER_API_KEY in the ignored .env before running this script.")
        return 1
    print("One request per model using the documented model/messages Hello body; no retries.")
    print("Success/unchanged balance is not proof of free access. Billing may settle later.")
    failed = False
    async with httpx.AsyncClient(timeout=20, follow_redirects=False) as client:
        rates = await pricing(client, settings)
        for model in MODELS:
            result = await probe(client, settings, model)
            print(json.dumps({**result, "published_pricing": rates.get(model)}), flush=True)
            failed |= result.get("response") != "ok"
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(asyncio.run(run()))
