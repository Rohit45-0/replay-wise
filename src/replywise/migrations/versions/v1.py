"""Initial commercial schema (empty database)."""
from alembic import op
import sqlalchemy as sa

revision = "0001_pilot"
down_revision = None


def upgrade():
    op.create_table('workspaces',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('name', sa.String(length=120), nullable=False),
    sa.Column('owner_email', sa.String(length=320), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('owner_email')
    )
    op.create_table('accounts',
    sa.Column('workspace_id', sa.Uuid(), nullable=False),
    sa.Column('subject', sa.String(length=128), nullable=False),
    sa.Column('username', sa.String(length=320), nullable=False),
    sa.Column('trial_until', sa.BigInteger(), nullable=False),
    sa.Column('stripe_customer', sa.String(length=128), nullable=True),
    sa.Column('paid_until', sa.BigInteger(), nullable=False),
    sa.Column('mailbox_key', sa.String(length=160), nullable=True),
    sa.Column('mailbox_email', sa.String(length=320), nullable=False),
    sa.Column('token_cache', sa.Text(), nullable=False),
    sa.Column('active', sa.Boolean(), nullable=False),
    sa.Column('cursor', sa.BigInteger(), nullable=False),
    sa.Column('window_end', sa.BigInteger(), nullable=False),
    sa.Column('next_page', sa.Text(), nullable=False),
    sa.Column('since', sa.BigInteger(), nullable=False),
    sa.Column('last_poll', sa.BigInteger(), nullable=False),
    sa.Column('daily_limit', sa.Integer(), nullable=False),
    sa.Column('exclusions', sa.Text(), nullable=False),
    sa.Column('start_hour', sa.Integer(), nullable=False),
    sa.Column('end_hour', sa.Integer(), nullable=False),
    sa.Column('error', sa.String(length=160), nullable=False),
    sa.ForeignKeyConstraint(['workspace_id'], ['workspaces.id'], ),
    sa.PrimaryKeyConstraint('workspace_id'),
    sa.UniqueConstraint('mailbox_key'),
    sa.UniqueConstraint('stripe_customer'),
    sa.UniqueConstraint('subject')
    )
    op.create_table('mailbox_connections',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('workspace_id', sa.Uuid(), nullable=False),
    sa.Column('provider', sa.Enum('outlook', 'gmail', name='mailprovider'), nullable=False),
    sa.Column('mailbox_email', sa.String(length=320), nullable=False),
    sa.Column('authorization_state', sa.Enum('pending', 'connected', 'revoked', name='authorizationstate'), nullable=False),
    sa.Column('monitoring_state', sa.Enum('inactive', 'active', 'paused', name='monitoringstate'), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    sa.ForeignKeyConstraint(['workspace_id'], ['workspaces.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('mailbox_email')
    )
    op.create_table('workspace_preferences',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('workspace_id', sa.Uuid(), nullable=False),
    sa.Column('reply_tone', sa.String(length=60), nullable=False),
    sa.Column('signature', sa.Text(), nullable=False),
    sa.Column('automatic_drafts_enabled', sa.Boolean(), nullable=False),
    sa.Column('hold_high_risk_messages', sa.Boolean(), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    sa.ForeignKeyConstraint(['workspace_id'], ['workspaces.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('workspace_id')
    )
    op.create_table('approved_sources',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('workspace_id', sa.Uuid(), nullable=False),
    sa.Column('recipient', sa.String(length=320), nullable=False),
    sa.Column('title', sa.String(length=100), nullable=False),
    sa.Column('content', sa.Text(), nullable=False),
    sa.ForeignKeyConstraint(['workspace_id'], ['accounts.workspace_id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_approved_sources_workspace_id'), 'approved_sources', ['workspace_id'], unique=False)
    op.create_table('audit_events',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('workspace_id', sa.Uuid(), nullable=False),
    sa.Column('kind', sa.String(length=120), nullable=False),
    sa.Column('at', sa.BigInteger(), nullable=False),
    sa.ForeignKeyConstraint(['workspace_id'], ['accounts.workspace_id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_audit_events_workspace_id'), 'audit_events', ['workspace_id'], unique=False)
    op.create_table('logins',
    sa.Column('digest', sa.String(length=64), nullable=False),
    sa.Column('workspace_id', sa.Uuid(), nullable=False),
    sa.Column('expires', sa.BigInteger(), nullable=False),
    sa.Column('flow', sa.Text(), nullable=False),
    sa.Column('flow_until', sa.BigInteger(), nullable=False),
    sa.ForeignKeyConstraint(['workspace_id'], ['accounts.workspace_id'], ),
    sa.PrimaryKeyConstraint('digest')
    )
    op.create_index(op.f('ix_logins_workspace_id'), 'logins', ['workspace_id'], unique=False)
    op.create_table('mail_jobs',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('workspace_id', sa.Uuid(), nullable=False),
    sa.Column('mailbox_key', sa.String(length=160), nullable=False),
    sa.Column('message_id', sa.String(length=600), nullable=False),
    sa.Column('received', sa.BigInteger(), nullable=False),
    sa.Column('state', sa.String(length=24), nullable=False),
    sa.Column('reason', sa.String(length=160), nullable=False),
    sa.Column('title', sa.Text(), nullable=False),
    sa.Column('source_ids', sa.Text(), nullable=False),
    sa.Column('draft_id', sa.String(length=600), nullable=False),
    sa.Column('model_at', sa.BigInteger(), nullable=False),
    sa.ForeignKeyConstraint(['workspace_id'], ['accounts.workspace_id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('workspace_id', 'mailbox_key', 'message_id')
    )
    op.create_index(op.f('ix_mail_jobs_state'), 'mail_jobs', ['state'], unique=False)
    op.create_index(op.f('ix_mail_jobs_workspace_id'), 'mail_jobs', ['workspace_id'], unique=False)


def downgrade():
    raise RuntimeError("Restore a verified snapshot to roll back a destructive schema change.")
