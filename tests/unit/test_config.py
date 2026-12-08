from zoneinfo import ZoneInfo

import pytest
from pydantic import ValidationError

from app.config import NaraRouterSettings, Settings


@pytest.fixture(autouse=True)
def isolated_environment(monkeypatch):
    for field in Settings.model_fields:
        monkeypatch.delenv(field.upper(), raising=False)


def settings(**overrides):
    values = {
        "nararouter_api_key": "synthetic-api-key",
        "telegram_bot_token": "12345:synthetic-bot-token",
        "telegram_chat_id": 12345,
    }
    values.update(overrides)
    return Settings(_env_file=None, **values)


def test_defaults_and_timezone():
    result = settings()
    assert result.currency == "EUR"
    assert result.timezone == "Europe/Podgorica"
    assert ZoneInfo(result.timezone).key == result.timezone
    assert result.chat_history_limit == 15
    assert result.pending_operation_ttl_hours == 24
    assert result.forecast_exclusion_threshold_cents == 15000
    assert result.ai_max_tool_rounds == 5
    assert result.nararouter_model == "glm-5.3-flash-abliterated"
    assert result.nararouter_base_url == "https://router.bynara.id/v1"
    assert result.nararouter_reasoning_effort == "high"
    assert result.nararouter_temperature == 0.6


@pytest.mark.parametrize(
    "overrides",
    [
        {"currency": "USD"},
        {"timezone": "UTC"},
        {"database_url": "postgresql://localhost/finance"},
        {"telegram_chat_id": -1},
        {"ai_request_timeout_seconds": 0},
        {"ai_request_timeout_seconds": float("inf")},
        {"ai_max_tool_rounds": 6},
        {"ai_max_retries": -1},
        {"pending_operation_ttl_hours": 48},
        {"nararouter_reasoning_effort": "invalid"},
        {"nararouter_temperature": -0.1},
        {"nararouter_temperature": float("inf")},
        {"nararouter_api_key": "   "},
        {"nararouter_model": " "},
        {"nararouter_model": " glm-5.3-flash-abliterated"},
        {"nararouter_base_url": "http://router.bynara.id/v1"},
        {"nararouter_base_url": "https://router.bynara.id/v1/chat/completions"},
        {"nararouter_base_url": "https://user:secret@router.bynara.id/v1"},
        {"nararouter_base_url": "https://router.bynara.id/v1?api_key=secret"},
    ],
)
def test_invalid_configuration(overrides):
    with pytest.raises(ValidationError):
        settings(**overrides)


def test_required_settings_and_secret_representations():
    with pytest.raises(ValidationError):
        Settings(_env_file=None)
    result = settings()
    assert "synthetic-api-key" not in repr(result)
    assert "synthetic-bot-token" not in repr(result)


def test_validation_error_string_hides_input():
    with pytest.raises(ValidationError) as error:
        Settings(
            _env_file=None,
            nararouter_api_key="synthetic-api-key",
            telegram_bot_token="sensitive-invalid-token",
            telegram_chat_id=12345,
        )
    assert "sensitive-invalid-token" not in str(error.value)


def test_smoke_settings_require_no_telegram(tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text(
        "NARAROUTER_API_KEY=synthetic-api-key\nTELEGRAM_BOT_TOKEN=\n", encoding="utf-8"
    )
    result = NaraRouterSettings(_env_file=env_file)
    assert result.nararouter_model == "glm-5.3-flash-abliterated"


def test_environment_overrides_dotenv(monkeypatch, tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text("NARAROUTER_API_KEY=from-file", encoding="utf-8")
    monkeypatch.setenv("NARAROUTER_API_KEY", "from-environment")
    assert (
        NaraRouterSettings(_env_file=env_file).nararouter_api_key.get_secret_value()
        == "from-environment"
    )


def test_mistral_key_cannot_be_used_as_nararouter_credentials(monkeypatch):
    monkeypatch.setenv("MISTRAL_API_KEY", "old-provider-secret")
    with pytest.raises(ValidationError):
        NaraRouterSettings(_env_file=None)


@pytest.mark.parametrize(
    "effort", ["none", "minimal", "low", "medium", "high", "xhigh", "max", "ultra"]
)
def test_documented_reasoning_levels(effort):
    assert settings(nararouter_reasoning_effort=effort).nararouter_reasoning_effort == effort
