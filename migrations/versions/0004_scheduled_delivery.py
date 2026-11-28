"""Persist deterministic notification payloads and delivery progress."""

import sqlalchemy as sa
from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("scheduled_jobs", sa.Column("payload_json", sa.Text(), nullable=True))
    op.add_column(
        "scheduled_jobs",
        sa.Column("delivery_cursor", sa.Integer(), nullable=False, server_default="0"),
    )


def downgrade() -> None:
    raise RuntimeError("Downgrade is disabled to preserve scheduled delivery state.")
