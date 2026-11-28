"""Conversational persistence and technical update deduplication."""

from app.services.contracts import ChatEntry, IncomingContext
from app.services.transactions import FinancialService


class ConversationService:
    def __init__(self, financial: FinancialService) -> None:
        self.financial = financial

    async def language(self) -> str:
        async with self.financial.write_lock, self.financial.unit_of_work() as repo:
            return await repo.setting("preferred_language") or "en"

    async def receive(self, update_id: int, message_id: int | None, content: str) -> bool:
        async with self.financial.write_lock, self.financial.unit_of_work() as repo:
            if await repo.update_processed(update_id):
                return False
            language = await repo.setting("preferred_language") or "en"
            await repo.add_chat_message(
                "user", content, language, message_id, self.financial._now()
            )
            await repo.mark_update_processed(update_id, self.financial._now())
            return True

    async def processed(self, update_id: int) -> bool:
        async with self.financial.write_lock, self.financial.unit_of_work() as repo:
            return await repo.update_processed(update_id)

    async def finish_update(self, update_id: int) -> None:
        async with self.financial.write_lock, self.financial.unit_of_work() as repo:
            if not await repo.update_processed(update_id):
                await repo.mark_update_processed(update_id, self.financial._now())

    async def assistant(self, content: str, message_id: int | None) -> None:
        async with self.financial.write_lock, self.financial.unit_of_work() as repo:
            language = await repo.setting("preferred_language") or "en"
            await repo.add_chat_message(
                "assistant", content, language, message_id, self.financial._now()
            )

    async def begin_ai(self, update_id: int, message_id: int, content: str) -> IncomingContext:
        async with self.financial.write_lock, self.financial.unit_of_work() as repo:
            current = await repo.chat_for_update(update_id)
            if current is None:
                language = await repo.setting("preferred_language") or "en"
                row_id = await repo.add_chat_message(
                    "user", content, language, message_id, self.financial._now(), update_id
                )
                current = ChatEntry(row_id, "user", content, language, message_id)
            return IncomingContext(
                current,
                await repo.chat_history(current.id, 15),
                await repo.update_processed(update_id),
                await repo.processed_operation(update_id),
            )

    async def complete_ai(self, update_id: int, language: str) -> None:
        async with self.financial.write_lock, self.financial.unit_of_work() as repo:
            if not await repo.update_processed(update_id):
                await repo.mark_update_processed(update_id, self.financial._now())
            await repo.set_setting("preferred_language", language)
            await repo.set_chat_language(update_id, language)
