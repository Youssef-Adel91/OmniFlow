"""Voice notes / images: messages.transcribed, per-office media usage counters, the `media` preferences section.

Revision ID: 0047_media_pipeline
Revises: 0046_sms_connections
"""
import sqlalchemy as sa
from alembic import op

revision = "0047_media_pipeline"
down_revision = "0046_sms_connections"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("messages", sa.Column("transcribed", sa.Boolean(), nullable=False, server_default=sa.text("false")))
    op.add_column("usage_counters", sa.Column("media_seconds", sa.Integer(), nullable=False, server_default="0"))
    op.add_column("usage_counters", sa.Column("image_calls", sa.Integer(), nullable=False, server_default="0"))
    op.add_column("tenant_preferences", sa.Column("media", sa.dialects.postgresql.JSONB(), nullable=False, server_default="{}"))


def downgrade() -> None:
    op.drop_column("tenant_preferences", "media")
    op.drop_column("usage_counters", "image_calls")
    op.drop_column("usage_counters", "media_seconds")
    op.drop_column("messages", "transcribed")
