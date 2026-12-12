from zoneinfo import ZoneInfo

import pytest
from pydantic import ValidationError

from app.config import CloudflareSettings, Settings


@pytest.fixture(autouse=True)
def isolated_environment(monkeypatch):
    for field in Settings.model_fields:
        monkeypatch.delenv(field.upper(), raising=False)


def settings(**overrides):
    values = {
        "cloudflare_account_id": "a" * 32,
        "cloudflare_api_key": "synthetic-api-key",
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
    assert result.cloudflare_model == "@cf/zai-org/glm-4.7-flash"
    assert result.cloudflare_base_url == (
        "https://api.cloudflare.com/client/v4/accounts/" + "a" * 32 + "/ai/v1"
    )
    assert result.cloudflare_enable_thinking is True
    assert result.cloudflare_temperature == 0.6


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
        {"cloudflare_enable_thinking": "invalid"},
        {"cloudflare_temperature": -0.1},
        {"cloudflare_temperature": float("inf")},
        {"cloudflare_account_id": "a" * 32, "cloudflare_api_key": "   "},
        {"cloudflare_model": " "},
        {"cloudflare_model": " @cf/zai-org/glm-4.7-flash"},
        {"cloudflare_account_id": "../another/account"},
        {"cloudflare_account_id": "invalid"},
        {"cloudflare_account_id": "a" * 31},
        {"cloudflare_account_id": "g" * 32},
        {"cloudflare_temperature": 2.1},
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
    assert "a" * 32 not in repr(result)


def test_validation_error_string_hides_input():
    with pytest.raises(ValidationError) as error:
        Settings(
            _env_file=None,
            cloudflare_account_id="a" * 32,
            cloudflare_api_key="synthetic-api-key",
            telegram_bot_token="sensitive-invalid-token",
            telegram_chat_id=12345,
        )
    assert "sensitive-invalid-token" not in str(error.value)


def test_smoke_settings_require_no_telegram(tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text(
        "CLOUDFLARE_API_KEY=synthetic-api-key\nCLOUDFLARE_ACCOUNT_ID="
        + "a" * 32
        + "\nTELEGRAM_BOT_TOKEN=\n",
        encoding="utf-8",
    )
    result = CloudflareSettings(_env_file=env_file)
    assert result.cloudflare_model == "@cf/zai-org/glm-4.7-flash"


def test_environment_overrides_dotenv(monkeypatch, tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text(
        "CLOUDFLARE_API_KEY=from-file\nCLOUDFLARE_ACCOUNT_ID=" + "a" * 32, encoding="utf-8"
    )
    monkeypatch.setenv("CLOUDFLARE_API_KEY", "from-environment")
    assert (
        CloudflareSettings(_env_file=env_file).cloudflare_api_key.get_secret_value()
        == "from-environment"
    )


def test_mistral_key_cannot_be_used_as_cloudflare_credentials(monkeypatch):
    monkeypatch.setenv("MISTRAL_API_KEY", "old-provider-secret")
    with pytest.raises(ValidationError):
        CloudflareSettings(_env_file=None)


@pytest.mark.parametrize("enabled", [True, False])
def test_documented_thinking_control(enabled):
    assert settings(cloudflare_enable_thinking=enabled).cloudflare_enable_thinking is enabled


def test_account_endpoint_cannot_be_replaced_with_untrusted_base_url(monkeypatch):
    monkeypatch.setenv("CLOUDFLARE_BASE_URL", "https://untrusted.example/v1")
    assert settings().cloudflare_base_url.startswith("https://api.cloudflare.com/")


def test_nararouter_credentials_do_not_replace_cloudflare_credentials(monkeypatch):
    monkeypatch.setenv("NARAROUTER_API_KEY", "old-provider-secret")
    monkeypatch.setenv("NARAROUTER_MODEL", "deepseek-v4-pro")
    with pytest.raises(ValidationError):
        CloudflareSettings(_env_file=None)


@pytest.mark.parametrize("missing", ["cloudflare_api_key", "cloudflare_account_id"])
def test_cloudflare_requires_both_account_and_bearer_token(missing):
    values = {"cloudflare_account_id": "a" * 32, "cloudflare_api_key": "synthetic"}
    del values[missing]
    with pytest.raises(ValidationError):
        CloudflareSettings(_env_file=None, **values)
