import pytest
from pydantic import ValidationError

from app.bot.formatters import catalog, money, split_text
from app.bot.keyboards import ButtonAction, parse_action
from app.services.contracts import DraftPatch


@pytest.mark.parametrize("language", ["me", "sr", "sr-Latn", "cnr"])
def test_initial_locales_have_identical_keys(language):
    assert catalog(language) == catalog("me")
    assert catalog("me").keys() == catalog("en").keys()
    assert catalog("en")["confirm"] != catalog("me")["confirm"]
    assert catalog("unsupported-language") == catalog("en")


def test_money_formatting_never_uses_floating_point():
    assert money(2**63 - 1) == "€92233720368547758.07"
    assert money(-101) == "-€1.01"


def test_message_splitting_preserves_unicode_without_exceeding_limit():
    original = "€😀" * 5000
    parts = split_text(original)
    assert "".join(parts) == original
    assert all(len(part.encode("utf-16-le")) // 2 <= 3500 for part in parts)


@pytest.mark.parametrize(
    "action,index",
    [
        ("confirm", None),
        ("savings", None),
        ("edit", None),
        ("cancel", None),
        ("forecast", 999999999),
    ],
)
def test_callback_identifiers_round_trip_within_telegram_limit(action, index):
    value = ButtonAction(action, "a" * 20, 9999999999, index)
    assert len(value.encode().encode("utf-8")) <= 64
    assert parse_action(value.encode()) == value


@pytest.mark.parametrize(
    "value",
    [
        None,
        "",
        "confirm:x:1",
        "confirm:" + "a" * 20 + ":0",
        "confirm:" + "a" * 20 + ":1:0",
        "forecast:" + "a" * 20 + ":1",
        "sql:drop",
        "a" * 65,
    ],
)
def test_malformed_callbacks_rejected(value):
    assert parse_action(value) is None


@pytest.mark.parametrize(
    "values",
    [
        {"transaction_index": 0},
        {"transaction_index": 0, "amount_cents": None},
        {"transaction_index": 0, "amount_cents": True},
        {"transaction_index": 0, "exclude_from_forecast": True},
        {"transaction_index": -1, "amount_cents": 100},
    ],
)
def test_pending_edits_reject_missing_fields_and_ai_forecast_control(values):
    with pytest.raises(ValidationError):
        DraftPatch(**values)
