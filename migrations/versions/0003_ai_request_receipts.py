"""Idempotent incoming AI context and operation receipts; additive only."""

import sqlalchemy as sa
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("chat_messages", sa.Column("source_update_id", sa.Integer(), nullable=True))
    op.create_index("uq_chat_source_update", "chat_messages", ["source_update_id"], unique=True)
    op.add_column("processed_updates", sa.Column("operation_id", sa.String(), nullable=True))


def downgrade() -> None:
    raise RuntimeError("Downgrade is disabled to preserve AI request receipts and history.")
