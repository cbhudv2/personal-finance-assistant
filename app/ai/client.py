"""NaraRouter Chat Completions; retries belong to the agent's overall request budget."""

from typing import Any

import httpx
from pydantic import ValidationError

from app.ai.messages import AssistantMessage, ChatMessage, ChatResponse
from app.ai.prompts import TOOL_DESCRIPTIONS
from app.ai.schemas import ARGUMENT_SCHEMAS
from app.config import NaraRouterSettings
from app.services.interpretation import AIProtocolError


def native_tools() -> list[dict[str, Any]]:
    return [
        {
            "type": "function",
            "function": {
                "name": name,
                "description": TOOL_DESCRIPTIONS[name],
                "parameters": schema.model_json_schema(),
            },
        }
        for name, schema in ARGUMENT_SCHEMAS.items()
    ]


class NaraRouterClient:
    def __init__(self, settings: NaraRouterSettings, http: httpx.AsyncClient | None = None) -> None:
        self.settings = settings
        self.http = http if http is not None else httpx.AsyncClient()

    async def chat(
        self,
        messages: list[ChatMessage],
        *,
        tools: list[dict[str, Any]],
        final_only: bool = False,
        json_response: bool = False,
    ) -> AssistantMessage:
        payload: dict[str, Any] = {
            "model": self.settings.nararouter_model,
            "messages": [message.model_dump(exclude_none=True) for message in messages],
            "tools": tools,
            "tool_choice": "none" if final_only else "auto",
            "parallel_tool_calls": False,
            "reasoning_effort": self.settings.nararouter_reasoning_effort,
            "temperature": self.settings.nararouter_temperature,
            "max_tokens": 8192,
            "stream": False,
        }
        if json_response:
            payload["response_format"] = {"type": "json_object"}
        response = await self.http.post(
            self.settings.nararouter_base_url + "/chat/completions",
            headers={
                "Authorization": "Bearer " + self.settings.nararouter_api_key.get_secret_value()
            },
            json=payload,
            timeout=self.settings.ai_request_timeout_seconds,
            follow_redirects=False,
        )
        response.raise_for_status()
        try:
            choice = ChatResponse.model_validate_json(response.content).choices[0]
        except ValidationError:
            raise AIProtocolError("The language service returned an invalid response.") from None
        if choice.finish_reason not in {"stop", "tool_calls"} or (
            not choice.message.content and not choice.message.tool_calls
        ):
            raise AIProtocolError("Incomplete model response.")
        return choice.message

    async def complete(
        self, messages: list[ChatMessage], *, final_only: bool = False
    ) -> AssistantMessage:
        return await self.chat(
            messages, tools=native_tools(), final_only=final_only, json_response=final_only
        )

    async def close(self) -> None:
        await self.http.aclose()
