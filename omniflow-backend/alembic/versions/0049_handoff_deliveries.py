"""Handoff deliveries: every staff notification for a handoff, with retries, acknowledgement and a one-time reminder. Tenant RLS + system bypass.

Revision ID: 0049_handoff_deliveries
Revises: 0048_go_live_readiness
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0049_handoff_deliveries"
down_revision = "0048_go_live_readiness"
branch_labels = None
depends_on = None
_GUC = "app.current_tenant_id"
_SYSTEM = "00000000-0000-0000-0000-000000000000"


def upgrade() -> None:
    op.create_table(
        "handoff_deliveries",
        sa.Column("delivery_id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("tenants.tenant_id", ondelete="CASCADE"), nullable=False),
        sa.Column("conversation_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("conversations.conversation_id", ondelete="CASCADE"), nullable=False),
        sa.Column("channel", sa.String(12), nullable=False),
        sa.Column("destination", sa.String(254), nullable=False),
        sa.Column("summary", sa.Text, nullable=False, server_default=""),
        sa.Column("status", sa.String(10), nullable=False, server_default="pending"),
        sa.Column("attempts", sa.Integer, nullable=False, server_default="0"),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("last_error", sa.String(60)),
        sa.Column("sent_at", sa.DateTime(timezone=True)),
        sa.Column("acknowledged_at", sa.DateTime(timezone=True)),
        sa.Column("reminder_sent_at", sa.DateTime(timezone=True)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.CheckConstraint("status IN ('pending','sent','failed','acked')", name="ck_handoff_deliveries_status"),
        sa.CheckConstraint("channel IN ('whatsapp','telegram','email')", name="ck_handoff_deliveries_channel"),
    )
    op.create_index("ix_handoff_deliveries_due", "handoff_deliveries", ["status", "next_attempt_at"])
    op.create_index("ix_handoff_deliveries_conversation", "handoff_deliveries", ["conversation_id"])
    op.execute("ALTER TABLE handoff_deliveries ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE handoff_deliveries FORCE ROW LEVEL SECURITY")
    op.execute(f"""CREATE POLICY tenant_isolation_policy ON handoff_deliveries
        USING (tenant_id = current_setting('{_GUC}', true)::uuid) WITH CHECK (tenant_id = current_setting('{_GUC}', true)::uuid)""")
    op.execute(f"""CREATE POLICY system_bypass_policy ON handoff_deliveries AS PERMISSIVE FOR ALL
        USING (current_setting('{_GUC}', true)::uuid = '{_SYSTEM}'::uuid)""")


def downgrade() -> None:
    op.drop_table("handoff_deliveries")
