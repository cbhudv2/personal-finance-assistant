"""Official SDK wrapper, with SDK retries disabled in favor of the request budget."""

from mistralai.client import Mistral
from mistralai.client.models import AssistantMessage, Function, ResponseFormat, Tool
from mistralai.client.models.chatcompletionrequest import ChatCompletionRequestMessage

from app.ai.prompts import TOOL_DESCRIPTIONS
from app.ai.schemas import ARGUMENT_SCHEMAS
from app.config import MistralSettings
from app.services.interpretation import AIProtocolError


def native_tools() -> list[Tool]:
    return [
        Tool(
            function=Function(
                name=name,
                description=TOOL_DESCRIPTIONS[name],
                parameters=schema.model_json_schema(),
            )
        )
        for name, schema in ARGUMENT_SCHEMAS.items()
    ]


class MistralClient:
    def __init__(self, settings: MistralSettings, sdk: Mistral | None = None) -> None:
        self.settings = settings
        self.sdk = sdk or Mistral(
            api_key=settings.mistral_api_key.get_secret_value(),
            timeout_ms=int(settings.ai_request_timeout_seconds * 1000),
            retry_config=None,
        )

    async def complete(
        self, messages: list[ChatCompletionRequestMessage], *, final_only: bool = False
    ) -> AssistantMessage:
        response = await self.sdk.chat.complete_async(
            model=self.settings.mistral_model,
            messages=messages,
            tools=native_tools(),
            tool_choice="none" if final_only else "auto",
            parallel_tool_calls=False,
            response_format=ResponseFormat(type="json_object") if final_only else None,
            reasoning_effort=self.settings.mistral_reasoning_effort,
            temperature=self.settings.mistral_temperature,
            max_tokens=8192,
            retries=None,
        )
        if (
            not response.choices
            or response.choices[0].message is None
            or response.choices[0].finish_reason == "length"
        ):
            raise AIProtocolError("Incomplete model response.")
        return response.choices[0].message

    async def close(self) -> None:
        # Generated SDK context managers close its owned async and sync clients.
        async with self.sdk:
            pass
        with self.sdk:
            pass
