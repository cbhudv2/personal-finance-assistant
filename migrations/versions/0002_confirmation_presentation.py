"""Bind callback consent to a durably presented operation version."""

import sqlalchemy as sa
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("pending_operations", sa.Column("presented_version", sa.Integer(), nullable=True))


def downgrade() -> None:
    raise RuntimeError("Downgrade is disabled to preserve confirmation authorization state.")
