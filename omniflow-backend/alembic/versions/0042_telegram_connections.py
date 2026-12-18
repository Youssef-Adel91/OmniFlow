"""Telegram bot per office: encrypted bot token + webhook secret, tenant RLS; allow 'telegram' in channel connection requests.

Revision ID: 0042_telegram_connections
Revises: 0041_consultation_pack
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0042_telegram_connections"
down_revision = "0041_consultation_pack"
branch_labels = None
depends_on = None

_GUC = "app.current_tenant_id"
_SYSTEM = "00000000-0000-0000-0000-000000000000"


def upgrade() -> None:
    op.create_table(
        "telegram_connections",
        sa.Column("connection_id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("tenants.tenant_id", ondelete="CASCADE"), nullable=False, unique=True),
        sa.Column("bot_token_enc", sa.Text, nullable=False),
        sa.Column("webhook_secret_enc", sa.Text, nullable=False),
        sa.Column("bot_id", sa.String(32)),
        sa.Column("bot_username", sa.String(64)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    )
    op.execute("ALTER TABLE telegram_connections ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE telegram_connections FORCE ROW LEVEL SECURITY")
    op.execute(f"""CREATE POLICY tenant_isolation_policy ON telegram_connections
        USING (tenant_id = current_setting('{_GUC}', true)::uuid) WITH CHECK (tenant_id = current_setting('{_GUC}', true)::uuid)""")
    op.execute(f"""CREATE POLICY system_bypass_policy ON telegram_connections AS PERMISSIVE FOR ALL
        USING (current_setting('{_GUC}', true)::uuid = '{_SYSTEM}'::uuid)""")
    op.drop_constraint("ck_channel_requests_channel", "channel_connection_requests", type_="check")
    op.create_check_constraint("ck_channel_requests_channel", "channel_connection_requests", "channel IN ('whatsapp','instagram','messenger','telegram')")


def downgrade() -> None:
    op.execute("DELETE FROM channel_connection_requests WHERE channel = 'telegram'")
    op.drop_constraint("ck_channel_requests_channel", "channel_connection_requests", type_="check")
    op.create_check_constraint("ck_channel_requests_channel", "channel_connection_requests", "channel IN ('whatsapp','instagram','messenger')")
    op.drop_table("telegram_connections")
