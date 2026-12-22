"""Durable inbox for inbound customer messages (written before the webhook answers 200). Tenant RLS + system bypass.

Revision ID: 0051_inbound_events
Revises: 0050_privacy_prefs
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0051_inbound_events"
down_revision = "0050_privacy_prefs"
branch_labels = None
depends_on = None
_GUC = "app.current_tenant_id"
_SYSTEM = "00000000-0000-0000-0000-000000000000"


def upgrade() -> None:
    op.create_table(
        "inbound_events",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("tenants.tenant_id", ondelete="CASCADE"), nullable=False),
        sa.Column("channel", sa.String(16), nullable=False),
        sa.Column("connection_key", sa.String(128), nullable=False),
        sa.Column("provider_message_id", sa.String(256), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("payload_sha256", sa.String(64), nullable=False),
        sa.Column("payload", postgresql.JSONB),
        sa.Column("state", postgresql.JSONB),
        sa.Column("sender_ref", sa.String(128)),
        sa.Column("status", sa.String(12), nullable=False, server_default="received"),
        sa.Column("attempts", sa.Integer, nullable=False, server_default="0"),
        sa.Column("last_error", sa.String(80)),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("processed_at", sa.DateTime(timezone=True)),
        sa.UniqueConstraint("channel", "connection_key", "provider_message_id", name="uq_inbound_events_provider"),
        sa.CheckConstraint("status IN ('received','processing','done','dead')", name="ck_inbound_events_status"),
    )
    op.create_index("ix_inbound_events_status", "inbound_events", ["status", "updated_at"])
    op.create_index("ix_inbound_events_tenant_sender", "inbound_events", ["tenant_id", "sender_ref"])
    op.execute("ALTER TABLE inbound_events ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE inbound_events FORCE ROW LEVEL SECURITY")
    op.execute(f"""CREATE POLICY tenant_isolation_policy ON inbound_events
        USING (tenant_id = current_setting('{_GUC}', true)::uuid) WITH CHECK (tenant_id = current_setting('{_GUC}', true)::uuid)""")
    op.execute(f"""CREATE POLICY system_bypass_policy ON inbound_events AS PERMISSIVE FOR ALL
        USING (current_setting('{_GUC}', true)::uuid = '{_SYSTEM}'::uuid)""")


def downgrade() -> None:
    op.drop_table("inbound_events")
