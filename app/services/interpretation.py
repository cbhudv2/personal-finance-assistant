"""Transport-independent natural-language entry point implemented by the AI adapter."""

from dataclasses import dataclass
from typing import Protocol

from app.domain.exceptions import FinanceError


class AIUnavailableError(FinanceError):
    code = "ai_unavailable"


class AIProtocolError(AIUnavailableError):
    pass


@dataclass(frozen=True)
class InterpretationResult:
    reply: str | None = None
    operation_id: str | None = None
    duplicate: bool = False


class MessageInterpreter(Protocol):
    async def respond(
        self, update_id: int, message_id: int, content: str
    ) -> InterpretationResult: ...
