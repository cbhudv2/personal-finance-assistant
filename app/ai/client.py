"""Cloudflare Chat Completions; retries belong to the agent's overall request budget."""

import json
from typing import Any

import httpx
from pydantic import BaseModel, ValidationError

from app.ai.messages import AssistantMessage, ChatMessage, ChatResponse, SystemMessage, UserMessage
from app.ai.normalization import NORMALIZATION_PROMPT, EnglishRequest
from app.ai.prompts import TOOL_DESCRIPTIONS
from app.ai.schemas import ARGUMENT_SCHEMAS, FinalReply
from app.config import CloudflareSettings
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


class CloudflareClient:
    def __init__(self, settings: CloudflareSettings, http: httpx.AsyncClient | None = None) -> None:
        self.settings = settings
        self.http = http if http is not None else httpx.AsyncClient()

    async def chat(
        self,
        messages: list[ChatMessage],
        *,
        tools: list[dict[str, Any]],
        final_only: bool = False,
        json_response: bool = False,
        response_schema: type[BaseModel] | None = None,
        enable_thinking: bool | None = None,
        max_completion_tokens: int = 8192,
    ) -> AssistantMessage:
        payload: dict[str, Any] = {
            "model": self.settings.cloudflare_model,
            "messages": [message.model_dump(exclude_none=True) for message in messages],
            "tools": tools,
            "tool_choice": "none" if final_only else "auto",
            "parallel_tool_calls": False,
            "chat_template_kwargs": {
                "enable_thinking": self.settings.cloudflare_enable_thinking
                if enable_thinking is None
                else enable_thinking,
                "clear_thinking": False,
            },
            "temperature": self.settings.cloudflare_temperature,
            "max_completion_tokens": max_completion_tokens,
            "stream": False,
        }
        if not tools:
            del payload["tools"]
            payload["tool_choice"] = "none"
        if response_schema is not None:
            schema = response_schema.model_json_schema()
            schema["required"] = list(schema["properties"])
            payload["response_format"] = {
                "type": "json_schema",
                "json_schema": {"name": response_schema.__name__, "schema": schema, "strict": True},
            }
        elif json_response:
            payload["response_format"] = {"type": "json_object"}
        response = await self.http.post(
            self.settings.cloudflare_base_url + "/chat/completions",
            headers={
                "Authorization": "Bearer " + self.settings.cloudflare_api_key.get_secret_value()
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
            messages,
            tools=native_tools(),
            final_only=final_only,
            response_schema=FinalReply if final_only else None,
            enable_thinking=False if final_only else None,
        )

    async def normalize(self, content: str, language: str) -> AssistantMessage:
        return await self.chat(
            [
                SystemMessage(content=NORMALIZATION_PROMPT),
                UserMessage(
                    content=json.dumps(
                        {"preferred_language": language, "original_request": content},
                        ensure_ascii=False,
                    )
                ),
            ],
            tools=[],
            final_only=True,
            response_schema=EnglishRequest,
            enable_thinking=False,
            max_completion_tokens=2048,
        )

    async def close(self) -> None:
        await self.http.aclose()
