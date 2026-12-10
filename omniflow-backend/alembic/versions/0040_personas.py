"""Bot personas (Starter / Pro / Signature "Ahmed" / Custom): `personas`, `tenants.persona_id`, `plans.persona_tier` + `plans.max_personas`.

A persona changes only HOW the assistant speaks (style guide + few-shot examples); facts, prices and listings always come from the office's own data.
`personas.owner_tenant_id` NULL = a shared platform persona (the "Ahmed" signature voice); otherwise it belongs to one office (a custom persona), and a custom persona
that represents a real person cannot be used before `consent_confirmed_at` is filled in by OmniFlow staff.

RLS: an office reads the shared personas and its own, writes only its own; the system role sees everything.

Revision ID: 0040_personas
Revises: 0039_plans_placeholder
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0040_personas"
down_revision = "0039_plans_placeholder"
branch_labels = None
depends_on = None

_GUC = "app.current_tenant_id"
_SYSTEM = "00000000-0000-0000-0000-000000000000"


def upgrade() -> None:
    uuid_ = postgresql.UUID(as_uuid=True)
    now = sa.text("now()")
    op.create_table(
        "personas",
        sa.Column("persona_id", uuid_, primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("key", sa.String(60), nullable=False),
        sa.Column("kind", sa.String(12), nullable=False),
        sa.Column("display_name", sa.String(120), nullable=False),
        sa.Column("style_guide", sa.Text, nullable=False),
        sa.Column("few_shot_examples", postgresql.JSONB, nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("owner_tenant_id", uuid_, sa.ForeignKey("tenants.tenant_id", ondelete="CASCADE"), nullable=True),
        sa.Column("consent_confirmed_at", sa.DateTime(timezone=True)),
        sa.Column("consent_note", sa.String(500)),
        sa.Column("consent_confirmed_by", sa.String(255)),
        sa.Column("is_active", sa.Boolean, nullable=False, server_default=sa.text("true")),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=now, nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=now, nullable=False),
        sa.CheckConstraint("kind IN ('signature','custom')", name="ck_personas_kind"),
        sa.CheckConstraint("(kind = 'signature') = (owner_tenant_id IS NULL)", name="ck_personas_owner_matches_kind"),
    )
    op.create_index("uq_personas_shared_key", "personas", ["key"], unique=True, postgresql_where=sa.text("owner_tenant_id IS NULL"))
    op.create_index("uq_personas_owner_key", "personas", ["owner_tenant_id", "key"], unique=True, postgresql_where=sa.text("owner_tenant_id IS NOT NULL"))

    op.execute("ALTER TABLE personas ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE personas FORCE ROW LEVEL SECURITY")
    op.execute(f"""CREATE POLICY persona_read_policy ON personas FOR SELECT
        USING (owner_tenant_id IS NULL OR owner_tenant_id = current_setting('{_GUC}', true)::uuid)""")
    op.execute(f"""CREATE POLICY persona_write_policy ON personas FOR ALL
        USING (owner_tenant_id = current_setting('{_GUC}', true)::uuid) WITH CHECK (owner_tenant_id = current_setting('{_GUC}', true)::uuid)""")
    op.execute(f"""CREATE POLICY system_bypass_policy ON personas AS PERMISSIVE FOR ALL
        USING (current_setting('{_GUC}', true)::uuid = '{_SYSTEM}'::uuid)""")

    op.add_column("tenants", sa.Column("persona_id", uuid_, sa.ForeignKey("personas.persona_id", ondelete="SET NULL"), nullable=True,
                                       comment="NULL = the standard professional style"))
    op.add_column("plans", sa.Column("persona_tier", sa.String(12), nullable=False, server_default="standard"))
    op.add_column("plans", sa.Column("max_personas", sa.Integer, nullable=False, server_default="1"))
    op.create_check_constraint("ck_plans_persona_tier", "plans", "persona_tier IN ('standard','signature','custom')")


def downgrade() -> None:
    op.drop_constraint("ck_plans_persona_tier", "plans", type_="check")
    op.drop_column("plans", "max_personas")
    op.drop_column("plans", "persona_tier")
    op.drop_column("tenants", "persona_id")
    op.drop_table("personas")
