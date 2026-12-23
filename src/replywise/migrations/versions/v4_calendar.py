"""Separate Calendar grant and durable, single-attempt event proposals."""
from alembic import op
import sqlalchemy as sa

revision = "0004_calendar"
down_revision = "0003_enterprise"


def upgrade():
    op.add_column("accounts", sa.Column("calendar_token_cache", sa.Text(), nullable=False, server_default=""))
    op.add_column("accounts", sa.Column("calendar_timezone", sa.String(80), nullable=False, server_default="UTC"))
    op.create_table("calendar_proposals",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("workspace_id", sa.Uuid(), sa.ForeignKey("accounts.workspace_id"), nullable=False),
        sa.Column("details", sa.Text(), nullable=False),
        sa.Column("state", sa.String(24), nullable=False),
        sa.Column("created_at", sa.BigInteger(), nullable=False))
    op.create_index("ix_calendar_proposals_workspace_id", "calendar_proposals", ["workspace_id"])


def downgrade():
    raise RuntimeError("Restore a verified snapshot to roll back a destructive schema change.")
