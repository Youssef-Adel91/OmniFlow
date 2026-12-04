"""Channel connection requests ("اطلب الربط") + display names of a connected Facebook Page / Instagram account.

Offices that cannot self-link a channel yet (Meta has not reviewed the app) ask OmniFlow staff to do it. `channel_connection_requests` keeps those
requests (one OPEN request per office and channel); `tenants.facebook_page_name` / `instagram_username` are saved when a Page is connected so the
channel card can say WHICH page/account is linked without calling Graph on every page load.

Revision ID: 0037_channel_requests
Revises: 0036_sales_pipeline
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0037_channel_requests"
down_revision = "0036_sales_pipeline"
branch_labels = None
depends_on = None

_GUC = "app.current_tenant_id"
_SYSTEM = "00000000-0000-0000-0000-000000000000"
_TABLE = "channel_connection_requests"


def upgrade() -> None:
    uuid_ = postgresql.UUID(as_uuid=True)
    now = sa.text("now()")

    op.add_column("tenants", sa.Column("facebook_page_name", sa.String(200), nullable=True))
    op.add_column("tenants", sa.Column("instagram_username", sa.String(100), nullable=True))

    op.create_table(
        _TABLE,
        sa.Column("request_id", uuid_, primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("tenant_id", uuid_, sa.ForeignKey("tenants.tenant_id", ondelete="CASCADE"), nullable=False),
        sa.Column("channel", sa.String(12), nullable=False),
        sa.Column("status", sa.String(12), nullable=False, server_default="pending"),
        sa.Column("contact_phone", sa.String(30), nullable=False),
        sa.Column("display_name", sa.String(120), nullable=False),
        sa.Column("preferred_time", sa.String(120), nullable=False),
        sa.Column("notes", sa.String(500)),
        sa.Column("requested_by_user_id", uuid_),
        sa.Column("requested_by_email", sa.String(255)),
        sa.Column("admin_note", sa.String(500)),
        sa.Column("handled_by_email", sa.String(255)),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=now, nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=now, nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint("channel IN ('whatsapp','instagram','messenger')", name="ck_channel_requests_channel"),
        sa.CheckConstraint("status IN ('pending','completed','rejected','cancelled')", name="ck_channel_requests_status"),
    )
    op.create_index("ix_channel_requests_tenant", _TABLE, ["tenant_id", "created_at"])
    op.create_index("ix_channel_requests_status", _TABLE, ["status", "created_at"])
    op.execute(f"CREATE UNIQUE INDEX uq_channel_requests_one_open ON {_TABLE} (tenant_id, channel) WHERE status = 'pending'")

    op.execute(f"ALTER TABLE {_TABLE} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE {_TABLE} FORCE ROW LEVEL SECURITY")
    op.execute(f"""CREATE POLICY tenant_isolation_policy ON {_TABLE}
        USING (tenant_id = current_setting('{_GUC}', true)::uuid) WITH CHECK (tenant_id = current_setting('{_GUC}', true)::uuid);""")
    op.execute(f"""CREATE POLICY system_bypass_policy ON {_TABLE} AS PERMISSIVE FOR ALL
        USING (current_setting('{_GUC}', true)::uuid = '{_SYSTEM}'::uuid);""")


def downgrade() -> None:
    op.drop_table(_TABLE)
    op.drop_column("tenants", "instagram_username")
    op.drop_column("tenants", "facebook_page_name")
