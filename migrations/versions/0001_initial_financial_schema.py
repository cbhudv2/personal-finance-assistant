"""initial financial schema

Revision ID: 0001
Revises:
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "app_settings",
        sa.Column("key", sa.String(), nullable=False),
        sa.Column("value", sa.Text(), nullable=False),
        sa.PrimaryKeyConstraint("key"),
    )
    op.create_table(
        "chat_messages",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("telegram_message_id", sa.Integer(), nullable=True),
        sa.Column("role", sa.String(), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("language", sa.String(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("role IN ('user', 'assistant')", name="ck_chat_role"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_table(
        "monthly_closings",
        sa.Column("month", sa.String(), nullable=False),
        sa.Column("transferred_cents", sa.Integer(), nullable=False),
        sa.Column("opening_savings_cents", sa.Integer(), nullable=False),
        sa.Column("closing_savings_cents", sa.Integer(), nullable=False),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "month GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]' "
            "AND substr(month, 6, 2) BETWEEN '01' AND '12'",
            name="ck_closing_month",
        ),
        sa.CheckConstraint(
            "typeof(transferred_cents) = 'integer' AND typeof(opening_savings_cents) = 'integer' "
            "AND typeof(closing_savings_cents) = 'integer' "
            "AND transferred_cents >= 0 AND opening_savings_cents >= 0 AND "
            "closing_savings_cents = opening_savings_cents + transferred_cents",
            name="ck_closing_amounts",
        ),
        sa.PrimaryKeyConstraint("month"),
    )
    op.create_table(
        "pending_operations",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("operation_type", sa.String(), nullable=False),
        sa.Column("payload_json", sa.Text(), nullable=False),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("version", sa.Integer(), server_default="1", nullable=False),
        sa.Column("message_id", sa.Integer(), nullable=True),
        sa.Column("source_update_id", sa.Integer(), nullable=True),
        sa.Column("funding_preview_json", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "operation_type IN ('create', 'update', 'delete')", name="ck_operation_type"
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'confirmed', 'cancelled', 'expired')", name="ck_operation_status"
        ),
        sa.CheckConstraint("json_valid(funding_preview_json)", name="ck_operation_preview"),
        sa.CheckConstraint("json_valid(payload_json)", name="ck_operation_payload"),
        sa.CheckConstraint(
            "typeof(version) = 'integer' AND version >= 1", name="ck_operation_version"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("source_update_id", name="uq_operation_source_update"),
    )
    op.create_table(
        "processed_updates",
        sa.Column("update_id", sa.Integer(), autoincrement=False, nullable=False),
        sa.Column("processed_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("update_id"),
    )
    op.create_table(
        "scheduled_jobs",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("job_type", sa.String(), nullable=False),
        sa.Column("period_key", sa.String(), nullable=False),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("executed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("notified_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("job_type", "period_key", name="uq_job_period"),
    )
    op.create_table(
        "transactions",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("type", sa.String(), nullable=False),
        sa.Column("amount_cents", sa.Integer(), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("category", sa.String(), nullable=True),
        sa.Column("transaction_date", sa.Date(), nullable=False),
        sa.Column("exclude_from_forecast", sa.Boolean(), server_default="0", nullable=False),
        sa.Column("savings_authorized_cents", sa.Integer(), server_default="0", nullable=False),
        sa.Column("version", sa.Integer(), server_default="1", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "(type = 'income' AND category IS NULL) OR "
            "(type = 'expense' AND category IS NOT NULL AND category IN "
            "('fixed_bills', 'essentials_living', 'lifestyle_misc'))",
            name="ck_category",
        ),
        sa.CheckConstraint(
            "exclude_from_forecast IN (0, 1) AND (exclude_from_forecast = 0 OR "
            "(type = 'expense' AND amount_cents > 15000))",
            name="ck_forecast_exclusion",
        ),
        sa.CheckConstraint("type IN ('income', 'expense')", name="ck_transaction_type"),
        sa.CheckConstraint(
            "typeof(amount_cents) = 'integer' AND amount_cents > 0", name="ck_amount"
        ),
        sa.CheckConstraint(
            "typeof(savings_authorized_cents) = 'integer' AND savings_authorized_cents >= 0 "
            "AND savings_authorized_cents <= amount_cents "
            "AND (type = 'expense' OR savings_authorized_cents = 0)",
            name="ck_savings_authorization",
        ),
        sa.CheckConstraint(
            "typeof(version) = 'integer' AND version >= 1", name="ck_transaction_version"
        ),
        sa.CheckConstraint("length(trim(description)) > 0", name="ck_description"),
        sa.PrimaryKeyConstraint("id"),
        sqlite_autoincrement=True,
    )
    op.create_index(
        "ix_transactions_category_date",
        "transactions",
        ["category", "transaction_date"],
        unique=False,
    )
    op.create_index("ix_transactions_date", "transactions", ["transaction_date"], unique=False)
    op.create_index(
        "ix_transactions_type_date", "transactions", ["type", "transaction_date"], unique=False
    )


def downgrade() -> None:
    raise RuntimeError("Initial schema downgrade is disabled to preserve financial history.")
