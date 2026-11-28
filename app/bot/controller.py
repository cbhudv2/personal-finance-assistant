"""Telegram boundary: authenticate upstream, acknowledge, validate, then commit."""

import asyncio
import logging
from datetime import timedelta

from aiogram import Bot
from aiogram.exceptions import (
    TelegramAPIError,
    TelegramBadRequest,
    TelegramNetworkError,
    TelegramRetryAfter,
)
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, Message, Update

from app.bot.formatters import (
    balance_text,
    catalog,
    confirmation_parts,
    draft_text,
    split_text,
    summary_text,
)
from app.bot.keyboards import confirmation_keyboard, parse_action
from app.bot.rich_text import FormattedPart, format_reply
from app.domain.enums import OperationStatus
from app.domain.exceptions import FinanceError
from app.services.confirmations import ConfirmationService
from app.services.contracts import PendingOperation
from app.services.conversations import ConversationService
from app.services.interpretation import AIUnavailableError, MessageInterpreter
from app.services.reports import summarize

logger = logging.getLogger(__name__)


class TelegramController:
    def __init__(
        self,
        bot: Bot,
        chat_id: int,
        financial: ConfirmationService,
        interpreter: MessageInterpreter | None = None,
    ) -> None:
        self.bot, self.chat_id, self.financial = bot, chat_id, financial
        self.conversations = ConversationService(financial)
        self.interaction_lock = asyncio.Lock()
        self.cleanup: dict[str, PendingOperation] = {}
        self.pending_retry: set[str] = set()
        self.interpreter = interpreter
        self.natural_lock = asyncio.Lock()

    async def send(self, content: str, *, formatted: bool = False) -> list[Message]:
        messages = []
        parts = (
            format_reply(content)
            if formatted
            else [FormattedPart(part, []) for part in split_text(content, units=4000)]
        )
        for part in parts:
            message = await self.bot.send_message(
                self.chat_id, part.text, entities=part.entities or None, parse_mode=None
            )
            await self.conversations.assistant(part.text, message.message_id)
            messages.append(message)
        return messages

    async def _edit(
        self, message_id: int, content: str, keyboard: InlineKeyboardMarkup | None = None
    ) -> bool:
        # Editing the same message is retry-safe even after an ambiguous network failure.
        for attempt in range(3):
            try:
                await self.bot.edit_message_text(
                    content,
                    chat_id=self.chat_id,
                    message_id=message_id,
                    reply_markup=keyboard,
                    parse_mode=None,
                )
                await self.conversations.assistant(content, message_id)
                return True
            except TelegramBadRequest as error:
                if "message is not modified" in error.message.lower():
                    return True
                logger.warning(
                    "telegram_delivery_failed", extra={"error_class": type(error).__name__}
                )
                return False
            except (TelegramNetworkError, TelegramRetryAfter) as error:
                delay = (
                    error.retry_after
                    if isinstance(error, TelegramRetryAfter)
                    else 0.1 * (attempt + 1)
                )
                if attempt == 2 or delay > 1:
                    logger.warning(
                        "telegram_delivery_failed", extra={"error_class": type(error).__name__}
                    )
                    return False
                await asyncio.sleep(delay)
            except TelegramAPIError as error:
                logger.warning(
                    "telegram_delivery_failed", extra={"error_class": type(error).__name__}
                )
                return False
        return False

    async def publish_pending(self, operation_id: str) -> PendingOperation:
        """Bridge for backend preparation/Phase 3: send review text before enabling buttons."""
        async with self.interaction_lock:
            await self.financial.expire_pending()
            return await self._render_pending(operation_id)

    async def _render_pending(self, operation_id: str, note: str = "") -> PendingOperation:
        language = await self.conversations.language()
        view = await self.financial.view(operation_id)
        operation = view.operation
        if operation.status != OperationStatus.PENDING:
            await self._terminal(operation)
            return operation
        parts = confirmation_parts(view, language)
        if note:
            parts[-1] = note + "\n" + parts[-1]
        for part in parts[:-1]:
            await self.send(part)
        if operation.message_id is None:
            message = (await self.send(parts[-1]))[-1]
            operation = await self.financial.attach_message(
                operation.id, operation.version, message.message_id
            )
        assert operation.message_id is not None
        if await self._edit(
            operation.message_id, parts[-1], confirmation_keyboard(operation, language)
        ):
            await self.financial.mark_presented(
                operation.id, operation.version, operation.message_id
            )
            operation = await self.financial.get_operation(operation.id)
            self.pending_retry.discard(operation.id)
        else:
            self.pending_retry.add(operation.id)
        return operation

    async def _terminal(self, operation: PendingOperation, outcome: str | None = None) -> bool:
        language = await self.conversations.language()
        key = outcome or (
            "confirmed" if operation.status == OperationStatus.CONFIRMED else operation.status.value
        )
        if operation.message_id is None:
            return True
        success = await self._edit(operation.message_id, catalog(language)[key])
        if success:
            await self.financial.mark_terminal_presented(operation.id, operation.message_id)
            self.pending_retry.discard(operation.id)
            self.cleanup.pop(operation.id, None)
        else:
            self.cleanup[operation.id] = operation
        return success

    async def recover(self) -> None:
        await self.financial.expire_pending()
        self.cleanup.update({op.id: op for op in await self.financial.terminal_messages()})
        self.pending_retry.update(op.id for op in await self.financial.pending_messages())
        await self.sweep()

    async def sweep(self) -> None:
        async with self.interaction_lock:
            self.cleanup.update({op.id: op for op in await self.financial.expire_pending()})
            for operation in tuple(self.cleanup.values()):
                await self._terminal(operation)
            for operation_id in tuple(self.pending_retry):
                try:
                    await self._render_pending(operation_id)
                except FinanceError as error:
                    logger.warning(
                        "telegram_request_failed", extra={"error_class": type(error).__name__}
                    )
                    self.pending_retry.discard(operation_id)

    async def _command(self, command: str, language: str) -> str:
        text = catalog(language)
        if command in {"start", "help"}:
            return text["help_live"] if command == "help" and self.interpreter else text[command]
        snapshot = await self.financial.snapshot()
        if command == "balance":
            return balance_text(snapshot.balances, language)
        if command == "today":
            rows = [f"{text['today']}: {snapshot.today}"]
            rows.extend(
                f"ID {item.id}\n{draft_text(item.draft, language)}"
                for item in snapshot.transactions
                if item.draft.transaction_date == snapshot.today
            )
            if len(rows) == 1:
                rows.append(text["empty"])
            return "\n\n".join(rows)
        start = (
            snapshot.today - timedelta(days=snapshot.today.weekday())
            if command == "week"
            else snapshot.today.replace(day=1)
        )
        return summary_text(
            summarize(snapshot.transactions, start, snapshot.today),
            language,
            weekly=command == "week",
        )

    async def handle_message(self, message: Message, event_update: Update) -> None:
        command = (
            message.text.split(maxsplit=1)[0].split("@")[0]
            if message.text and message.text.strip()
            else ""
        )
        if (
            self.interpreter is not None
            and message.text is not None
            and command not in {"/start", "/help", "/balance", "/today", "/week", "/month"}
        ):
            await self._natural_message(message, event_update)
            return
        async with self.interaction_lock:
            language = await self.conversations.language()
            text = catalog(language)
            content = message.text or "[Unsupported non-text message]"
            try:
                if not await self.conversations.receive(
                    event_update.update_id, message.message_id, content
                ):
                    return
                if message.text is None:
                    response = text["unsupported"]
                else:
                    command = (
                        message.text.split(maxsplit=1)[0].split("@")[0]
                        if message.text.strip()
                        else ""
                    )
                    if command in {"/start", "/help", "/balance", "/today", "/week", "/month"}:
                        response = await self._command(command[1:], language)
                    else:
                        response = (
                            text["editing"]
                            if await self.financial.active_edit()
                            else text["unavailable"]
                        )
                await self.send(response)
            except Exception as error:
                await self._failure(error, language)

    async def _natural_message(self, message: Message, event_update: Update) -> None:
        assert self.interpreter is not None and message.text is not None
        async with self.natural_lock:
            try:
                result = await self.interpreter.respond(
                    event_update.update_id, message.message_id, message.text
                )
                if result.operation_id:
                    operation = await self.financial.get_operation(result.operation_id)
                    if not result.duplicate or operation.presented_version != operation.version:
                        await self.publish_pending(result.operation_id)
                elif result.reply:
                    await self.send(result.reply, formatted=True)
            except Exception as error:
                await self._failure(error, await self.conversations.language())

    async def _failure(self, error: Exception, language: str) -> None:
        logger.error("telegram_request_failed", extra={"error_class": type(error).__name__})
        try:
            key = error.code if isinstance(error, FinanceError) else "request_failed"
            text = catalog(language)
            if isinstance(error, AIUnavailableError) and error.provider_status is not None:
                await self.send(text["ai_provider_failure"].format(status=error.provider_status))
            else:
                await self.send(text.get(key, text["request_failed"]))
        except Exception as delivery_error:
            logger.error(
                "telegram_delivery_failed", extra={"error_class": type(delivery_error).__name__}
            )

    async def handle_callback(self, callback: CallbackQuery, event_update: Update) -> None:
        try:
            await self.bot.answer_callback_query(callback.id)
        except TelegramAPIError as error:
            logger.warning("telegram_delivery_failed", extra={"error_class": type(error).__name__})
        if not isinstance(callback.message, Message):
            return
        async with self.interaction_lock:
            language = await self.conversations.language()
            text = catalog(language)
            action = parse_action(callback.data)
            record_outcome = True
            try:
                if await self.conversations.processed(event_update.update_id):
                    return
                if action is None:
                    await self.send(text["invalid_button"])
                    return
                operation = await self.financial.get_operation(action.operation_id)
                if operation.message_id != callback.message.message_id:
                    await self.send(text["invalid_button"])
                    return
                await self.financial.expire_pending()
                operation = await self.financial.get_operation(action.operation_id)
                if operation.status != OperationStatus.PENDING:
                    await self._terminal(
                        operation,
                        "already_confirmed"
                        if operation.status == OperationStatus.CONFIRMED
                        else None,
                    )
                    return
                if action.version != operation.version:
                    await self._render_pending(operation.id, text["stale"])
                    return
                if action.action in {"confirm", "savings"}:
                    outcome = await self.financial.confirm(
                        operation.id,
                        action.version,
                        authorize_savings=action.action == "savings",
                        message_id=callback.message.message_id,
                    )
                    if outcome.status in {"stale", "refreshed"}:
                        await self._render_pending(operation.id, text[outcome.status])
                    else:
                        await self._terminal(outcome.operation, outcome.status)
                elif action.action == "cancel":
                    cancelled = await self.financial.cancel(
                        operation.id, action.version, message_id=callback.message.message_id
                    )
                    if cancelled.status == OperationStatus.PENDING:
                        await self._render_pending(operation.id, text["stale"])
                    else:
                        await self._terminal(cancelled)
                elif action.action == "edit":
                    await self.financial.begin_edit(
                        operation.id, action.version, callback.message.message_id
                    )
                    await self.send(text["editing_live"] if self.interpreter else text["editing"])
                elif action.action == "forecast":
                    assert action.index is not None
                    await self.financial.toggle_forecast(
                        operation.id, action.version, action.index, callback.message.message_id
                    )
                    await self._render_pending(operation.id)
            except asyncio.CancelledError:
                record_outcome = False
                raise
            except Exception as error:
                await self._failure(error, language)
            finally:
                # Record callback processing after its idempotent state transition.
                # A process crash before the commit must leave the update retryable.
                if record_outcome:
                    await self.conversations.finish_update(event_update.update_id)
