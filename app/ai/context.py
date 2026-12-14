import json
from datetime import datetime

from app.ai.messages import ChatMessage, SystemMessage, UserMessage
from app.ai.normalization import EnglishRequest
from app.ai.prompts import BASE_PROMPT
from app.services.contracts import IncomingContext, PendingOperation
from app.services.transactions import LOCAL_TIMEZONE


def build_context(
    incoming: IncomingContext,
    now: datetime,
    active: PendingOperation | None,
    language: str,
    normalized: EnglishRequest | None = None,
) -> list[ChatMessage]:
    metadata = {
        "request_local_datetime": now.astimezone(LOCAL_TIMEZONE).isoformat(),
        "timezone": "Europe/Podgorica",
        "currency": "EUR",
        "preferred_language": language,
        "original_message_language": normalized.language if normalized else language,
        "active_edit": {
            "operation_id": active.id,
            "version": active.version,
            "expires_at": active.expires_at.isoformat(),
            "payload": active.payload.model_dump(mode="json"),
        }
        if active
        else None,
    }
    messages: list[ChatMessage] = [
        SystemMessage(content=BASE_PROMPT + "\nRequest context:\n" + json.dumps(metadata))
    ]
    messages.append(
        UserMessage(
            content=json.dumps(
                {
                    "reference_history": [
                        {"role": message.role, "content": message.content}
                        for message in incoming.history
                        if message.role in {"user", "assistant"}
                    ],
                    "current_request": {
                        "original": incoming.current.content,
                        "english_interpretation_aid": normalized.english_text
                        if normalized
                        else None,
                    },
                },
                ensure_ascii=False,
            )
        )
    )
    return messages
