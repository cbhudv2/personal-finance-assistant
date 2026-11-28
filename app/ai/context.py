import json
from datetime import datetime

from mistralai.client.models import AssistantMessage, SystemMessage, UserMessage
from mistralai.client.models.chatcompletionrequest import ChatCompletionRequestMessage

from app.ai.prompts import BASE_PROMPT
from app.services.contracts import IncomingContext, PendingOperation
from app.services.transactions import LOCAL_TIMEZONE


def build_context(
    incoming: IncomingContext, now: datetime, active: PendingOperation | None, language: str
) -> list[ChatCompletionRequestMessage]:
    metadata = {
        "request_local_datetime": now.astimezone(LOCAL_TIMEZONE).isoformat(),
        "timezone": "Europe/Podgorica",
        "currency": "EUR",
        "preferred_language": language,
        "active_edit": {
            "operation_id": active.id,
            "version": active.version,
            "expires_at": active.expires_at.isoformat(),
            "payload": active.payload.model_dump(mode="json"),
        }
        if active
        else None,
    }
    messages: list[ChatCompletionRequestMessage] = [
        SystemMessage(content=BASE_PROMPT + "\nRequest context:\n" + json.dumps(metadata))
    ]
    for message in incoming.history:
        if message.role == "user":
            messages.append(UserMessage(content=message.content))
        elif message.role == "assistant":
            messages.append(AssistantMessage(content=message.content))
    messages.append(UserMessage(content=incoming.current.content))
    return messages
