"""messages.platform_message_id is unique PER TENANT, not per platform.

A platform message id (wamid / mid / comment id) was unique across the whole `messages` table, so the same id arriving for two different offices
(a shared test number, a replayed webhook, the same Facebook comment on two connected pages) made the second insert a "duplicate" and dropped a
real inbound message. The rule becomes UNIQUE (tenant_id, platform_message_id).

`messages` had no tenant_id (isolation goes through the conversation), so the column is added, back-filled from the conversation, and kept filled
by a BEFORE INSERT trigger: no insert site changes, and a row whose tenant_id disagrees with its conversation is rejected. The duplicate check runs
FIRST and aborts with the offending ids before anything is altered. NULL platform ids stay unlimited, as before.

Revision ID: 0038_msg_tenant_unique
Revises: 0037_channel_requests
"""
import sqlalchemy as sa
from alembic import op

revision = "0038_msg_tenant_unique"
down_revision = "0037_channel_requests"
branch_labels = None
depends_on = None

_SYSTEM = "00000000-0000-0000-0000-000000000000"
_NEW_UQ = "uq_messages_tenant_platform_message_id"
_OLD_UQ = "messages_platform_message_id_key"

_FN = """
CREATE OR REPLACE FUNCTION messages_set_tenant_id() RETURNS trigger AS $$
DECLARE conv_tenant uuid;
BEGIN
    SELECT tenant_id INTO conv_tenant FROM conversations WHERE conversation_id = NEW.conversation_id;
    IF NEW.tenant_id IS NULL THEN
        NEW.tenant_id := conv_tenant;
    ELSIF conv_tenant IS NOT NULL AND NEW.tenant_id <> conv_tenant THEN
        RAISE EXCEPTION 'messages.tenant_id does not match the conversation''s tenant';
    END IF;
    RETURN NEW;
END $$ LANGUAGE plpgsql
"""


def _system_scope() -> None:
    # RLS-safe: the system sentinel unlocks every row, so the checks below see the whole table whoever owns the migration.
    op.execute(sa.text("SELECT set_config('app.current_tenant_id', :t, true)").bindparams(t=_SYSTEM))


def _fail_on_duplicates(sql: str, what: str) -> None:
    rows = op.get_bind().execute(sa.text(sql)).fetchall()
    if rows:
        sample = ", ".join(f"{r[0]} (x{r[1]})" for r in rows)
        raise RuntimeError(f"Migration stopped before any change: {what}. First offenders: {sample}. Resolve them (nothing is deleted automatically) and re-run.")


def _unique_constraints_on(columns: list[str]) -> list[str]:
    q = sa.text("""
        SELECT con.conname FROM pg_constraint con
        WHERE con.conrelid = 'messages'::regclass AND con.contype = 'u'
          AND (SELECT array_agg(att.attname::text ORDER BY att.attname) FROM unnest(con.conkey) k JOIN pg_attribute att
               ON att.attrelid = con.conrelid AND att.attnum = k) = CAST(:cols AS text[])""")
    return [r[0] for r in op.get_bind().execute(q, {"cols": sorted(columns)}).fetchall()]


def upgrade() -> None:
    _system_scope()
    _fail_on_duplicates(
        """SELECT m.platform_message_id, count(*) FROM messages m JOIN conversations c ON c.conversation_id = m.conversation_id
           WHERE m.platform_message_id IS NOT NULL GROUP BY c.tenant_id, m.platform_message_id HAVING count(*) > 1 LIMIT 5""",
        "the same platform_message_id is stored twice inside one tenant")

    op.add_column("messages", sa.Column("tenant_id", sa.dialects.postgresql.UUID(as_uuid=True), nullable=True))
    op.execute("UPDATE messages m SET tenant_id = c.tenant_id FROM conversations c WHERE c.conversation_id = m.conversation_id AND m.tenant_id IS NULL")
    left = op.get_bind().execute(sa.text("SELECT count(*) FROM messages WHERE tenant_id IS NULL")).scalar()
    if left:
        raise RuntimeError(f"Migration stopped: {left} messages could not be matched to a conversation's tenant.")
    op.alter_column("messages", "tenant_id", nullable=False)
    op.create_foreign_key("fk_messages_tenant", "messages", "tenants", ["tenant_id"], ["tenant_id"], ondelete="CASCADE")
    op.execute(_FN)
    op.execute("CREATE TRIGGER trg_messages_set_tenant_id BEFORE INSERT ON messages FOR EACH ROW EXECUTE FUNCTION messages_set_tenant_id()")

    for name in _unique_constraints_on(["platform_message_id"]):
        op.drop_constraint(name, "messages", type_="unique")
    op.create_unique_constraint(_NEW_UQ, "messages", ["tenant_id", "platform_message_id"])

    # messages now carries its own tenant column, so it gets the same two policies as every other tenant table
    # (the older conversation-based policy stays; permissive policies are OR-ed and it is just as strict).
    for name in ("tenant_isolation_policy", "system_bypass_policy"):
        op.execute(f"DROP POLICY IF EXISTS {name} ON messages")
    op.execute("CREATE POLICY tenant_isolation_policy ON messages USING (tenant_id = current_setting('app.current_tenant_id', true)::uuid)")
    op.execute("CREATE POLICY system_bypass_policy ON messages AS PERMISSIVE FOR ALL "
               "USING (current_setting('app.current_tenant_id', true)::uuid = '00000000-0000-0000-0000-000000000000'::uuid)")


def downgrade() -> None:
    _system_scope()
    _fail_on_duplicates(
        "SELECT platform_message_id, count(*) FROM messages WHERE platform_message_id IS NOT NULL GROUP BY platform_message_id HAVING count(*) > 1 LIMIT 5",
        "the same platform_message_id exists in more than one tenant, so the old platform-wide unique rule cannot be restored")
    op.execute("DROP POLICY IF EXISTS tenant_isolation_policy ON messages")
    op.execute("DROP POLICY IF EXISTS system_bypass_policy ON messages")
    op.drop_constraint(_NEW_UQ, "messages", type_="unique")
    op.create_unique_constraint(_OLD_UQ, "messages", ["platform_message_id"])
    op.execute("DROP TRIGGER IF EXISTS trg_messages_set_tenant_id ON messages")
    op.execute("DROP FUNCTION IF EXISTS messages_set_tenant_id()")
    op.drop_constraint("fk_messages_tenant", "messages", type_="foreignkey")
    op.drop_column("messages", "tenant_id")
