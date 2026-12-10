"""The Starter / Pro / Business prices are placeholders until the owner decides them.

0028 inserted them with is_placeholder = false, which would let production take payment at numbers nobody approved (billing refuses placeholder
plans in production). They go back to is_placeholder = true; `python -m src.shared.services.billing.plan_seed finalize` flips them once the real
prices are in plans_config.json. No price, limit or subscription is touched.

Revision ID: 0039_plans_placeholder
Revises: 0038_msg_tenant_unique
"""
from alembic import op

revision = "0039_plans_placeholder"
down_revision = "0038_msg_tenant_unique"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("UPDATE plans SET is_placeholder = true WHERE code IN ('starter', 'pro', 'business')")


def downgrade() -> None:
    op.execute("UPDATE plans SET is_placeholder = false WHERE code IN ('starter', 'pro', 'business')")
