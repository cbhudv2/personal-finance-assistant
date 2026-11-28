from dataclasses import dataclass
from datetime import UTC, datetime

from aiogram import Bot
from aiogram.client.session.base import BaseSession
from aiogram.exceptions import TelegramNetworkError
from aiogram.methods import AnswerCallbackQuery, EditMessageText, GetMe, SendMessage, SetMyCommands
from aiogram.types import CallbackQuery, Chat, Message, Update, User

from app.bot.controller import TelegramController
from app.bot.keyboards import ButtonAction
from app.bot.router import create_dispatcher

OWNER = 12345
BOT_ID = 123456


class TelegramSession(BaseSession):
    def __init__(self):
        super().__init__()
        self.calls = []
        self.messages = {}
        self.next_id = 100
        self.fail_edits = 0
        self.fail_sends = 0
        self.closed = False

    async def close(self):
        self.closed = True

    async def make_request(self, bot, method, timeout=None):  # noqa: ASYNC109 -- aiogram interface
        self.calls.append(method)
        if isinstance(method, (SendMessage, EditMessageText)):
            if isinstance(method, EditMessageText):
                if self.fail_edits:
                    self.fail_edits -= 1
                    raise TelegramNetworkError(method, "synthetic failure")
                message_id = method.message_id
            else:
                if self.fail_sends:
                    self.fail_sends -= 1
                    raise TelegramNetworkError(method, "synthetic failure")
                message_id = self.next_id
                self.next_id += 1
            message = Message(
                message_id=message_id,
                date=datetime.now(UTC),
                chat=Chat(id=method.chat_id, type="private"),
                from_user=User(id=BOT_ID, is_bot=True, first_name="Bot"),
                text=method.text,
                entities=method.entities,
                reply_markup=method.reply_markup,
            )
            self.messages[message_id] = message
            return message
        if isinstance(method, (AnswerCallbackQuery, SetMyCommands)):
            return True
        if isinstance(method, GetMe):
            return User(id=BOT_ID, is_bot=True, first_name="Bot", username="synthetic_bot")
        raise AssertionError(f"Unexpected Telegram API method: {type(method).__name__}")

    async def stream_content(
        self,
        url,
        headers=None,
        timeout=30,  # noqa: ASYNC109 -- required aiogram interface
        chunk_size=65536,
        raise_for_status=True,
    ):
        raise AssertionError("Downloads are not supported")
        yield b""


@dataclass
class TelegramHarness:
    controller: TelegramController
    session: TelegramSession
    bot: Bot
    dispatcher: object

    async def message(self, text, update_id=1, *, user=OWNER, chat=OWNER, chat_type="private"):
        message = Message(
            message_id=update_id + 1000,
            date=datetime.now(UTC),
            chat=Chat(id=chat, type=chat_type),
            from_user=User(id=user, is_bot=False, first_name="User"),
            text=text,
        )
        await self.dispatcher.feed_update(self.bot, Update(update_id=update_id, message=message))

    async def click(
        self,
        operation,
        action="confirm",
        *,
        update_id=100,
        version=None,
        index=None,
        user=OWNER,
        message_id=None,
        chat=None,
        data=None,
    ):
        message = self.session.messages[message_id or operation.message_id]
        if chat is not None:
            message = message.model_copy(update={"chat": Chat(id=chat, type="private")})
        payload = (
            data or ButtonAction(action, operation.id, version or operation.version, index).encode()
        )
        callback = CallbackQuery(
            id=f"callback-{update_id}",
            from_user=User(id=user, is_bot=False, first_name="User"),
            message=message,
            chat_instance="synthetic",
            data=payload,
        )
        await self.dispatcher.feed_update(
            self.bot, Update(update_id=update_id, callback_query=callback)
        )


def harness(financial):
    session = TelegramSession()
    bot = Bot(f"{BOT_ID}:synthetic-token", session=session)
    controller = TelegramController(bot, OWNER, financial)
    return TelegramHarness(controller, session, bot, create_dispatcher(controller))
