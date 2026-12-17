"""Signature Ahmed consultation pack: approved replies, search references, per-office settings, lesson candidates.

Everything the client spec leaves unknown is an empty column here (handoff destination / channel, voice sample and consent, client channel, further approved
replies, references). Nothing is seeded by the migration: the one approved reply is added per office by staff. All four tables are tenant RLS.

Revision ID: 0041_consultation_pack
Revises: 0040_personas
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0041_consultation_pack"
down_revision = "0040_personas"
branch_labels = None
depends_on = None

_GUC = "app.current_tenant_id"
_SYSTEM = "00000000-0000-0000-0000-000000000000"
_TABLES = ("approved_replies", "consultation_references", "consultation_settings", "consultation_lessons")


def _uuid_pk(name):
    return sa.Column(name, postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()"))


def _tenant():
    return sa.Column("tenant_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("tenants.tenant_id", ondelete="CASCADE"), nullable=False, index=True)


def _ts(name, **kw):
    return sa.Column(name, sa.DateTime(timezone=True), **kw)


def _text(name):
    return sa.Column(name, sa.String(500), nullable=False, server_default="")


def upgrade() -> None:
    uuid_ = postgresql.UUID(as_uuid=True)
    now = sa.text("now()")
    op.create_table(
        "approved_replies", _uuid_pk("reply_id"), _tenant(),
        sa.Column("persona_id", uuid_, sa.ForeignKey("personas.persona_id", ondelete="CASCADE"), nullable=False),
        sa.Column("reply_key", uuid_, nullable=False), sa.Column("version", sa.Integer, nullable=False),
        sa.Column("topic", sa.String(80), nullable=False), sa.Column("stage", sa.String(16), nullable=False),
        sa.Column("title", sa.String(200), nullable=False), sa.Column("text_ar", sa.Text, nullable=False),
        sa.Column("professional_name", sa.String(120)), _ts("approved_at"), sa.Column("approved_by", sa.String(255)),
        sa.Column("status", sa.String(10), nullable=False, server_default="draft"), sa.Column("notes", sa.Text),
        _ts("created_at", nullable=False, server_default=now),
        sa.UniqueConstraint("tenant_id", "reply_key", "version", name="uq_approved_replies_version"),
        sa.CheckConstraint("status IN ('draft','approved','retired')", name="ck_approved_replies_status"),
        sa.CheckConstraint("stage IN ('first_contact','answer')", name="ck_approved_replies_stage"),
    )
    required = ("bank_name", "insurer_name", "document_type", "information_source")
    op.create_table(
        "consultation_references", _uuid_pk("reference_id"), _tenant(),
        *[sa.Column(c, sa.String(500), nullable=False) for c in required],
        sa.Column("verified_at", sa.Date, nullable=False), sa.Column("added_by", sa.String(255), nullable=False),
        _ts("created_at", nullable=False, server_default=now),
        *[sa.CheckConstraint(f"btrim({c}) <> ''", name=f"ck_consultation_references_{c}") for c in required],
    )
    op.create_table(
        "consultation_settings",
        sa.Column("tenant_id", uuid_, sa.ForeignKey("tenants.tenant_id", ondelete="CASCADE"), primary_key=True),
        _text("handoff_destination"), _text("handoff_channel"), _text("handoff_email"), _text("client_channel"), _text("voice_sample_url"), _text("voice_consent_note"),
        _text("style_source_note"), _ts("style_approved_at"), sa.Column("style_approved_by", sa.String(255)),
    )
    op.create_table(
        "consultation_lessons", _uuid_pk("lesson_id"), _tenant(),
        sa.Column("conversation_id", uuid_, sa.ForeignKey("conversations.conversation_id", ondelete="CASCADE"), nullable=False),
        sa.Column("package", postgresql.JSONB, nullable=False), sa.Column("human_reply", sa.Text),
        sa.Column("status", sa.String(10), nullable=False, server_default="pending"), sa.Column("reviewed_by", sa.String(255)), _ts("reviewed_at"),
        sa.Column("reply_id", uuid_, sa.ForeignKey("approved_replies.reply_id", ondelete="SET NULL")),
        _ts("created_at", nullable=False, server_default=now),
        sa.CheckConstraint("status IN ('pending','approved','rejected')", name="ck_consultation_lessons_status"),
    )
    for t in _TABLES:
        op.execute(f"ALTER TABLE {t} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {t} FORCE ROW LEVEL SECURITY")
        op.execute(f"""CREATE POLICY tenant_isolation_policy ON {t}
            USING (tenant_id = current_setting('{_GUC}', true)::uuid) WITH CHECK (tenant_id = current_setting('{_GUC}', true)::uuid)""")
        op.execute(f"""CREATE POLICY system_bypass_policy ON {t} AS PERMISSIVE FOR ALL
            USING (current_setting('{_GUC}', true)::uuid = '{_SYSTEM}'::uuid)""")

    op.add_column("conversations", sa.Column("consultation", postgresql.JSONB, comment="Consultation pack: case in progress and last handoff package"))
    op.add_column("personas", sa.Column("unapproved_style", sa.Boolean, nullable=False, server_default=sa.text("false")))
    op.execute("UPDATE personas SET unapproved_style = true WHERE key = 'ahmed-alsayegh' AND owner_tenant_id IS NULL")


def downgrade() -> None:
    op.drop_column("personas", "unapproved_style")
    op.drop_column("conversations", "consultation")
    for t in reversed(_TABLES):
        op.drop_table(t)
