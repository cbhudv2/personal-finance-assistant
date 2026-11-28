from collections.abc import Awaitable, Callable
from typing import Any

from aiogram import BaseMiddleware
from aiogram.types import Message, TelegramObject, Update


def authorized(update: Update, chat_id: int) -> bool:
    message = update.message
    sender = message.from_user if message else None
    if update.callback_query:
        callback = update.callback_query
        if not isinstance(callback.message, Message):
            return False
        message, sender = callback.message, callback.from_user
    return bool(
        message is not None
        and message.chat.type == "private"
        and message.chat.id == chat_id
        and sender is not None
        and sender.id == chat_id
        and not sender.is_bot
    )


class AuthorizationMiddleware(BaseMiddleware):
    def __init__(self, chat_id: int) -> None:
        self.chat_id = chat_id

    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        if not isinstance(event, Update) or not authorized(event, self.chat_id):
            return None
        return await handler(event, data)
