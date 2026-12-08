"""Validated OpenAI-compatible messages at the NaraRouter transport boundary."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class WireModel(BaseModel):
    model_config = ConfigDict(strict=True, extra="ignore", hide_input_in_errors=True)


class FunctionCall(WireModel):
    name: str = Field(min_length=1)
    arguments: str


class ToolCall(WireModel):
    id: str = Field(min_length=1)
    type: Literal["function"]
    function: FunctionCall


class AssistantMessage(WireModel):
    role: Literal["assistant"] = "assistant"
    content: str | None = None
    tool_calls: list[ToolCall] | None = None
    # Preserve reasoning on active tool turns without treating it as a visible answer.
    reasoning_content: str | None = None


class SystemMessage(WireModel):
    role: Literal["system"] = "system"
    content: str


class UserMessage(WireModel):
    role: Literal["user"] = "user"
    content: str


class ToolMessage(WireModel):
    role: Literal["tool"] = "tool"
    tool_call_id: str
    content: str


ChatMessage = AssistantMessage | SystemMessage | UserMessage | ToolMessage


class Choice(WireModel):
    message: AssistantMessage
    finish_reason: Literal["stop", "tool_calls", "length", "content_filter"]


class ChatResponse(WireModel):
    choices: list[Choice] = Field(min_length=1, max_length=1)
