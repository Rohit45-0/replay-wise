"""Persist each Gmail mailbox's activation checkpoint."""
from alembic import op
import sqlalchemy as sa

revision = "0002_gmail"
down_revision = "0001_pilot"


def upgrade():
    op.add_column("accounts", sa.Column("gmail_history_id", sa.String(40), nullable=True))


def downgrade():
    op.drop_column("accounts", "gmail_history_id")
