"""Durable, encrypted inquiries from the enterprise pilot form."""
from alembic import op
import sqlalchemy as sa

revision = "0003_enterprise"
down_revision = "0002_gmail"


def upgrade():
    op.create_table("enterprise_inquiries",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("email_digest", sa.String(64), nullable=False),
        sa.Column("details", sa.Text(), nullable=False),
        sa.Column("created_at", sa.BigInteger(), nullable=False))
    op.create_index("ix_enterprise_inquiries_email_digest", "enterprise_inquiries", ["email_digest"])


def downgrade():
    raise RuntimeError("Restore a verified snapshot to roll back a destructive schema change.")
