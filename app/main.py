"""Single-process Telegram runtime with bounded NaraRouter interpretation."""

import asyncio
import logging
from contextlib import suppress
from datetime import UTC, datetime

from aiogram import Bot
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.exceptions import TelegramNetworkError
from aiogram.types import BotCommand
from pydantic import ValidationError

from app.ai.agent import FinanceAgent
from app.ai.client import NaraRouterClient
from app.bot.controller import TelegramController
from app.bot.router import create_dispatcher
from app.config import Settings
from app.database.connection import Database
from app.logging_config import configure_logging
from app.runtime_health import RuntimeHealth
from app.scheduler.setup import SchedulerRuntime
from app.services.automation import AutomationService
from app.services.confirmations import ConfirmationService

logger = logging.getLogger(__name__)
COMMANDS = [
    BotCommand(command=command, description=description)
    for command, description in (
        ("start", "Introduce the assistant"),
        ("balance", "Available, savings and total"),
        ("today", "Today's transactions"),
        ("week", "Current week spending"),
        ("month", "Current month summary"),
        ("help", "Help"),
    )
]


async def expiry_loop(controller: TelegramController) -> None:
    while True:
        await asyncio.sleep(60)
        try:
            await controller.sweep()
        except Exception as error:
            logger.error("telegram_request_failed", extra={"error_class": type(error).__name__})


async def register_commands(bot: Bot) -> None:
    for attempt in range(3):
        try:
            await bot.set_my_commands(COMMANDS)
            return
        except TelegramNetworkError:
            if attempt == 2:
                raise
            await asyncio.sleep(0.1 * (attempt + 1))


async def run(settings: Settings) -> None:
    health = RuntimeHealth(settings.health_state_path)
    health.clear()
    database = Database(settings.database_url)
    bot = Bot(settings.telegram_bot_token.get_secret_value(), session=AiohttpSession(timeout=10))
    expiry_task: asyncio.Task[None] | None = None
    ai_client: NaraRouterClient | None = None
    scheduler: SchedulerRuntime | None = None
    heartbeat_task: asyncio.Task[None] | None = None
    try:
        financial = ConfirmationService(
            database.transaction,
            database.financial_lock,
            default_language=settings.default_language,
        )
        await financial.reconstruct()
        async with database.transaction() as repo:
            await repo.set_setting("last_startup_at", datetime.now(UTC).isoformat())
        ai_client = NaraRouterClient(settings)
        controller = TelegramController(
            bot, settings.telegram_chat_id, financial, FinanceAgent(ai_client, financial)
        )
        await controller.recover()

        async def send_notification(part: str) -> None:
            await controller.send(part)

        automation = AutomationService(financial, send_notification)
        await automation.recover()
        scheduler = SchedulerRuntime(automation)
        scheduler.start()
        await register_commands(bot)
        dispatcher = create_dispatcher(controller)
        dispatcher.startup.register(health.mark_ready)
        heartbeat_task = asyncio.create_task(health.heartbeat())
        expiry_task = asyncio.create_task(expiry_loop(controller))
        logger.info("application_started")
        await dispatcher.start_polling(
            bot,
            allowed_updates=["message", "callback_query"],
            tasks_concurrency_limit=16,
            tasks_shutdown_timeout=20,
            close_bot_session=False,
        )
    finally:
        with suppress(OSError):
            health.clear()
        if heartbeat_task is not None:
            heartbeat_task.cancel()
            with suppress(asyncio.CancelledError, OSError):
                await heartbeat_task
        if scheduler is not None:
            await scheduler.close()
        if expiry_task is not None:
            expiry_task.cancel()
            with suppress(asyncio.CancelledError):
                await expiry_task
        try:
            if ai_client is not None:
                await ai_client.close()
        finally:
            try:
                await bot.session.close()
            finally:
                await database.close()
        logger.info("application_shutdown")


def main() -> int:
    configure_logging()
    try:
        settings = Settings()
        configure_logging(settings.log_level)
        asyncio.run(run(settings))
    except KeyboardInterrupt:
        return 0
    except (ValidationError, ValueError):
        print("Configuration invalid; check required settings in .env.example.")
        return 1
    except Exception as error:
        logging.getLogger(__name__).error(
            "telegram_request_failed", extra={"error_class": type(error).__name__}
        )
        print("Startup failed. Check configuration, migration status and Telegram connectivity.")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
