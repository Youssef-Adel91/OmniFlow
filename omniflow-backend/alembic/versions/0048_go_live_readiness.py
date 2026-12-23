"""Go-live readiness: when an office switched its bot on, and which legal version it accepted. Existing offices are treated as already live.

Revision ID: 0048_go_live_readiness
Revises: 0047_media_pipeline
"""
import sqlalchemy as sa
from alembic import op

revision = "0048_go_live_readiness"
down_revision = "0047_media_pipeline"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("tenants", sa.Column("bot_activated_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("tenants", sa.Column("legal_accepted_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("tenants", sa.Column("legal_accepted_version", sa.String(40), nullable=True))
    op.add_column("tenants", sa.Column("legal_accepted_by", sa.String(255), nullable=True))
    op.execute("UPDATE tenants SET bot_activated_at = now()")      # nobody already running is silenced by this release


def downgrade() -> None:
    for c in ("legal_accepted_by", "legal_accepted_version", "legal_accepted_at", "bot_activated_at"):
        op.drop_column("tenants", c)
