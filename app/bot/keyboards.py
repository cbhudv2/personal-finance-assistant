import re
from dataclasses import dataclass
from typing import Literal

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from app.bot.formatters import catalog
from app.domain.enums import TransactionType
from app.services.contracts import PendingOperation

Action = Literal["confirm", "savings", "edit", "cancel", "forecast"]
PATTERN = re.compile(
    r"(confirm|savings|edit|cancel|forecast):([a-f0-9]{20}):([1-9][0-9]{0,9})(?::([0-9]{1,9}))?"
)


@dataclass(frozen=True)
class ButtonAction:
    action: Action
    operation_id: str
    version: int
    index: int | None = None

    def encode(self) -> str:
        value = f"{self.action}:{self.operation_id}:{self.version}"
        if self.index is not None:
            value += f":{self.index}"
        if len(value.encode("utf-8")) > 64:
            raise ValueError("Callback data exceeds Telegram's limit")
        return value


def parse_action(value: str | None) -> ButtonAction | None:
    if value is None or len(value.encode("utf-8")) > 64:
        return None
    match = PATTERN.fullmatch(value)
    if match is None or (match[1] == "forecast") != (match[4] is not None):
        return None
    from typing import cast

    return ButtonAction(
        cast(Action, match[1]), match[2], int(match[3]), int(match[4]) if match[4] else None
    )


def confirmation_keyboard(operation: PendingOperation, language: str) -> InlineKeyboardMarkup:
    text = catalog(language)
    savings = bool(operation.preview.effects.authorizations)
    action: Action = "savings" if savings else "confirm"

    def button(label: str, action: Action, index: int | None = None) -> InlineKeyboardButton:
        return InlineKeyboardButton(
            text=label,
            callback_data=ButtonAction(action, operation.id, operation.version, index).encode(),
        )

    rows = [
        [button(text["savings_button" if savings else "confirm"], action)],
        [button(text["edit"], "edit"), button(text["cancel"], "cancel")],
    ]
    for index, change in enumerate(operation.payload.changes):
        draft = change.draft
        if draft and draft.type == TransactionType.EXPENSE and draft.amount_cents > 15000:
            mark = "☑" if draft.exclude_from_forecast else "☐"
            rows.append([button(f"{mark} #{index + 1} {text['forecast']}", "forecast", index)])
    return InlineKeyboardMarkup(inline_keyboard=rows)
