"""Validated configuration; constructing settings never creates clients or databases."""

from pathlib import Path
from typing import Literal
from zoneinfo import ZoneInfo

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.runtime_health import DEFAULT_PATH


class CloudflareSettings(BaseSettings):
    """Standalone API verification does not require Telegram credentials."""

    model_config = SettingsConfigDict(
        env_file=".env", env_file_encoding="utf-8", extra="ignore", hide_input_in_errors=True
    )

    cloudflare_api_key: SecretStr = Field(min_length=1)
    cloudflare_account_id: str = Field(pattern=r"^[a-fA-F0-9]{32}$", repr=False)
    cloudflare_model: str = Field(default="@cf/zai-org/glm-4.7-flash", min_length=1)
    cloudflare_enable_thinking: bool = True
    cloudflare_temperature: float = Field(default=0.6, ge=0, le=2, allow_inf_nan=False)
    ai_request_timeout_seconds: float = Field(default=30, gt=0, allow_inf_nan=False)
    ai_max_tool_rounds: int = Field(default=5, ge=1, le=5)
    ai_max_retries: int = Field(default=2, ge=0, le=2)

    @field_validator("cloudflare_api_key")
    @classmethod
    def nonblank_api_key(cls, value: SecretStr) -> SecretStr:
        if not value.get_secret_value().strip():
            raise ValueError("Cloudflare API key must not be blank")
        return value

    @property
    def cloudflare_base_url(self) -> str:
        return (
            "https://api.cloudflare.com/client/v4/accounts/" + self.cloudflare_account_id + "/ai/v1"
        )

    @field_validator("cloudflare_model")
    @classmethod
    def nonblank_model(cls, value: str) -> str:
        if not value.strip() or value != value.strip():
            raise ValueError(
                "Cloudflare model must be a nonblank alias without surrounding whitespace"
            )
        return value


class Settings(CloudflareSettings):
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
