"""Persistence schema. Monetary columns are constrained even for non-ORM writes."""

from datetime import date, datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class TransactionRow(Base):
    __tablename__ = "transactions"
    __table_args__ = (
        CheckConstraint("type IN ('income', 'expense')", name="ck_transaction_type"),
        CheckConstraint("typeof(amount_cents) = 'integer' AND amount_cents > 0", name="ck_amount"),
        CheckConstraint("length(trim(description)) > 0", name="ck_description"),
        CheckConstraint(
            "(type = 'income' AND category IS NULL) OR "
            "(type = 'expense' AND category IS NOT NULL AND category IN "
            "('fixed_bills', 'essentials_living', 'lifestyle_misc'))",
            name="ck_category",
        ),
        CheckConstraint(
            "typeof(savings_authorized_cents) = 'integer' AND savings_authorized_cents >= 0 "
            "AND savings_authorized_cents <= amount_cents "
            "AND (type = 'expense' OR savings_authorized_cents = 0)",
            name="ck_savings_authorization",
        ),
        CheckConstraint(
            "exclude_from_forecast IN (0, 1) AND (exclude_from_forecast = 0 OR "
            "(type = 'expense' AND amount_cents > 15000))",
            name="ck_forecast_exclusion",
        ),
        CheckConstraint(
            "typeof(version) = 'integer' AND version >= 1", name="ck_transaction_version"
        ),
        Index("ix_transactions_date", "transaction_date"),
        Index("ix_transactions_type_date", "type", "transaction_date"),
        Index("ix_transactions_category_date", "category", "transaction_date"),
        {"sqlite_autoincrement": True},
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    type: Mapped[str] = mapped_column(String, nullable=False)
    amount_cents: Mapped[int] = mapped_column(Integer, nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    category: Mapped[str | None] = mapped_column(String)
    transaction_date: Mapped[date] = mapped_column(Date, nullable=False)
    exclude_from_forecast: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="0")
    savings_authorized_cents: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default="0"
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False, server_default="1")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class PendingOperationRow(Base):
    __tablename__ = "pending_operations"
    __table_args__ = (
        CheckConstraint(
            "operation_type IN ('create', 'update', 'delete')", name="ck_operation_type"
        ),
        CheckConstraint(
            "status IN ('pending', 'confirmed', 'cancelled', 'expired')", name="ck_operation_status"
        ),
        CheckConstraint(
            "typeof(version) = 'integer' AND version >= 1", name="ck_operation_version"
        ),
        CheckConstraint("json_valid(payload_json)", name="ck_operation_payload"),
        CheckConstraint("json_valid(funding_preview_json)", name="ck_operation_preview"),
        UniqueConstraint("source_update_id", name="uq_operation_source_update"),
    )
    id: Mapped[str] = mapped_column(String, primary_key=True)
    operation_type: Mapped[str] = mapped_column(String, nullable=False)
    payload_json: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String, nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False, server_default="1")
    message_id: Mapped[int | None] = mapped_column(Integer)
    source_update_id: Mapped[int | None] = mapped_column(Integer)
    funding_preview_json: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    presented_version: Mapped[int | None] = mapped_column(Integer)


class MonthlyClosingRow(Base):
    __tablename__ = "monthly_closings"
    __table_args__ = (
        CheckConstraint(
            "month GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]' "
            "AND substr(month, 6, 2) BETWEEN '01' AND '12'",
            name="ck_closing_month",
        ),
        CheckConstraint(
            "typeof(transferred_cents) = 'integer' AND typeof(opening_savings_cents) = 'integer' "
            "AND typeof(closing_savings_cents) = 'integer' "
            "AND transferred_cents >= 0 AND opening_savings_cents >= 0 AND "
            "closing_savings_cents = opening_savings_cents + transferred_cents",
            name="ck_closing_amounts",
        ),
    )
    month: Mapped[str] = mapped_column(String, primary_key=True)
    transferred_cents: Mapped[int] = mapped_column(Integer, nullable=False)
    opening_savings_cents: Mapped[int] = mapped_column(Integer, nullable=False)
    closing_savings_cents: Mapped[int] = mapped_column(Integer, nullable=False)
    closed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class ChatMessageRow(Base):
    __tablename__ = "chat_messages"
    __table_args__ = (
        CheckConstraint("role IN ('user', 'assistant')", name="ck_chat_role"),
        Index("uq_chat_source_update", "source_update_id", unique=True),
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    telegram_message_id: Mapped[int | None] = mapped_column(Integer)
    role: Mapped[str] = mapped_column(String, nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    language: Mapped[str | None] = mapped_column(String)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    source_update_id: Mapped[int | None] = mapped_column(Integer)


class ScheduledJobRow(Base):
    __tablename__ = "scheduled_jobs"
    __table_args__ = (UniqueConstraint("job_type", "period_key", name="uq_job_period"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    job_type: Mapped[str] = mapped_column(String, nullable=False)
    period_key: Mapped[str] = mapped_column(String, nullable=False)
    status: Mapped[str] = mapped_column(String, nullable=False)
    executed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    notified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    payload_json: Mapped[str | None] = mapped_column(Text)
    delivery_cursor: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")


class ProcessedUpdateRow(Base):
    __tablename__ = "processed_updates"
    update_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
    processed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    operation_id: Mapped[str | None] = mapped_column(String)


class AppSettingRow(Base):
    __tablename__ = "app_settings"
    key: Mapped[str] = mapped_column(String, primary_key=True)
    value: Mapped[str] = mapped_column(Text, nullable=False)
