"""Office-level privacy preferences (conversation/media retention, consent notice text).

Revision ID: 0050_privacy_prefs
Revises: 0049_handoff_deliveries
"""
import sqlalchemy as sa
from alembic import op

revision = "0050_privacy_prefs"
down_revision = "0049_handoff_deliveries"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("tenant_preferences", sa.Column("privacy", sa.dialects.postgresql.JSONB(), nullable=False, server_default="{}"))


def downgrade() -> None:
    op.drop_column("tenant_preferences", "privacy")
