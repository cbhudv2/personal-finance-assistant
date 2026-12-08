"""Validated configuration; constructing settings never creates clients or databases."""

from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.runtime_health import DEFAULT_PATH


class NaraRouterSettings(BaseSettings):
    """Standalone API verification does not require Telegram credentials."""

    model_config = SettingsConfigDict(
        env_file=".env", env_file_encoding="utf-8", extra="ignore", hide_input_in_errors=True
    )

    nararouter_api_key: SecretStr = Field(min_length=1)
    nararouter_base_url: str = "https://router.bynara.id/v1"
    nararouter_model: str = Field(default="glm-5.3-flash-abliterated", min_length=1)
    nararouter_reasoning_effort: Literal[
        "none", "minimal", "low", "medium", "high", "xhigh", "max", "ultra"
    ] = "high"
    nararouter_temperature: float = Field(default=0.6, ge=0, allow_inf_nan=False)
    ai_request_timeout_seconds: float = Field(default=30, gt=0, allow_inf_nan=False)
    ai_max_tool_rounds: int = Field(default=5, ge=1, le=5)
    ai_max_retries: int = Field(default=2, ge=0, le=2)

    @field_validator("nararouter_api_key")
    @classmethod
    def nonblank_api_key(cls, value: SecretStr) -> SecretStr:
        if not value.get_secret_value().strip():
            raise ValueError("NaraRouter API key must not be blank")
        return value

    @field_validator("nararouter_base_url")
    @classmethod
    def valid_base_url(cls, value: str) -> str:
        parsed = urlsplit(value)
        if (
            parsed.scheme != "https"
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
            or parsed.query
            or parsed.fragment
            or parsed.path.rstrip("/") != "/v1"
        ):
            raise ValueError(
                "NaraRouter base URL must be an HTTPS /v1 endpoint without credentials"
            )
        return value.rstrip("/")

    @field_validator("nararouter_model")
    @classmethod
    def nonblank_model(cls, value: str) -> str:
        if not value.strip() or value != value.strip():
            raise ValueError(
                "NaraRouter model must be a nonblank alias without surrounding whitespace"
            )
        return value


class Settings(NaraRouterSettings):
    telegram_bot_token: SecretStr = Field(min_length=1)
    telegram_chat_id: int = Field(gt=0)
    database_url: str = "sqlite+aiosqlite:////data/finance.db"
    app_env: Literal["development", "test", "production"] = "production"
    timezone: Literal["Europe/Podgorica"] = "Europe/Podgorica"
    currency: Literal["EUR"] = "EUR"
    chat_history_limit: Literal[15] = 15
    default_language: str = Field(default="en", min_length=1)
    forecast_months: Literal[3] = 3
    forecast_exclusion_threshold_cents: Literal[15000] = 15000
    pending_operation_ttl_hours: Literal[24] = 24
    monthly_closing_hour: Literal[0] = 0
    monthly_report_hour: Literal[9] = 9
    weekly_report_hour: Literal[18] = 18
    daily_reminder_hour: Literal[21] = 21
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    health_state_path: Path = DEFAULT_PATH

    @field_validator("telegram_bot_token")
    @classmethod
    def valid_bot_token(cls, value: SecretStr) -> SecretStr:
        prefix, separator, suffix = value.get_secret_value().partition(":")
        if not separator or not prefix.isdecimal() or not suffix.strip():
            raise ValueError("Invalid Telegram bot token format")
        return value

    @field_validator("database_url")
    @classmethod
    def sqlite_only(cls, value: str) -> str:
        if not value.startswith("sqlite+aiosqlite:///") or not value.removeprefix(
            "sqlite+aiosqlite:///"
        ):
            raise ValueError("A sqlite+aiosqlite database URL is required")
        return value

    @field_validator("timezone")
    @classmethod
    def timezone_available(cls, value: Literal["Europe/Podgorica"]) -> Literal["Europe/Podgorica"]:
        ZoneInfo(value)
        return value
