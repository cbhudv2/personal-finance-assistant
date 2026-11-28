"""Shared deterministic templates and formatting; independent of transports."""

import json
from decimal import ROUND_HALF_UP, Decimal
from functools import lru_cache
from pathlib import Path


@lru_cache(maxsize=2)
def catalog(language: str) -> dict[str, str]:
    locale = "me" if language.lower().split("-")[0] in {"me", "sr", "cnr"} else "en"
    values: dict[str, str] = json.loads(
        (Path(__file__).resolve().parent / "locales" / f"{locale}.json").read_text(encoding="utf-8")
    )
    return values


def money(cents: int) -> str:
    return f"{'-' if cents < 0 else ''}€{abs(cents) // 100}.{abs(cents) % 100:02d}"


def percentage(value: Decimal | None) -> str:
    return "—" if value is None else f"{value.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)}%"


def split_text(text: str, *, units: int = 3500) -> list[str]:
    parts: list[str] = []
    chunk: list[str] = []
    size = 0
    for character in text:
        width = 2 if ord(character) > 0xFFFF else 1
        if size + width > units:
            parts.append("".join(chunk))
            chunk, size = [], 0
        chunk.append(character)
        size += width
    if chunk:
        parts.append("".join(chunk))
    return parts or [""]
