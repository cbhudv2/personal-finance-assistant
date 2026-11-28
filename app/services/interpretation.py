"""Transport-independent natural-language entry point implemented by the AI adapter."""

from dataclasses import dataclass
from typing import Protocol

from app.domain.exceptions import FinanceError


class AIUnavailableError(FinanceError):
    code = "ai_unavailable"

    def __init__(
        self,
        message: str,
        *,
        provider_status: int | None = None,
        provider_error_class: str | None = None,
    ) -> None:
        super().__init__(message)
        self.provider_status = provider_status
        self.provider_error_class = provider_error_class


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
