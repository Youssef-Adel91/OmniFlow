"""X account per office: encrypted OAuth tokens, DM poll watermark, hard monthly cost cap; tenant RLS + system bypass.

Revision ID: 0045_x_connections
Revises: 0044_tiktok_connections
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0045_x_connections"
down_revision = "0044_tiktok_connections"
branch_labels = None
depends_on = None

_GUC = "app.current_tenant_id"
_SYSTEM = "00000000-0000-0000-0000-000000000000"


def upgrade() -> None:
    op.create_table(
        "x_connections",
        sa.Column("connection_id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("tenants.tenant_id", ondelete="CASCADE"), nullable=False, unique=True),
        sa.Column("account_id", sa.String(128), nullable=False, unique=True),
        sa.Column("account_name", sa.String(200)),
        sa.Column("refresh_token_enc", sa.Text, nullable=False),
        sa.Column("access_token_enc", sa.Text),
        sa.Column("access_expires_at", sa.DateTime(timezone=True)),
        sa.Column("status", sa.String(20), nullable=False, server_default="active"),
        sa.Column("since_id", sa.String(32)),
        sa.Column("monthly_cap_halalas", sa.Integer, nullable=False, server_default="2000"),
        sa.Column("spent_halalas", sa.Integer, nullable=False, server_default="0"),
        sa.Column("spent_month", sa.String(7)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.CheckConstraint("status IN ('active','needs_renewal')", name="ck_x_connections_status"),
        sa.CheckConstraint("monthly_cap_halalas >= 0 AND spent_halalas >= 0", name="ck_x_connections_cap"),
    )
    op.execute("ALTER TABLE x_connections ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE x_connections FORCE ROW LEVEL SECURITY")
    op.execute(f"""CREATE POLICY tenant_isolation_policy ON x_connections
        USING (tenant_id = current_setting('{_GUC}', true)::uuid) WITH CHECK (tenant_id = current_setting('{_GUC}', true)::uuid)""")
    op.execute(f"""CREATE POLICY system_bypass_policy ON x_connections AS PERMISSIVE FOR ALL
        USING (current_setting('{_GUC}', true)::uuid = '{_SYSTEM}'::uuid)""")


def downgrade() -> None:
    op.drop_table("x_connections")
