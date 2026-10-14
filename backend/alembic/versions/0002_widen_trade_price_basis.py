"""Widen trades.price_basis (descriptions such as "synthetic DEMO close of 2024-12-31 + 5 bps slippage"
exceeded 40 characters; SQLite ignored the limit, PostgreSQL rejected the insert).

Revision ID: 0002
Revises: 0001
"""

import sqlalchemy as sa

from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("trades") as batch:
        batch.alter_column("price_basis", existing_type=sa.String(length=40), type_=sa.String(length=160),
                           existing_nullable=False)


def downgrade() -> None:
    # Shorten longer descriptions first so the narrower column can hold existing rows.
    op.execute("UPDATE trades SET price_basis = SUBSTR(price_basis, 1, 40) WHERE LENGTH(price_basis) > 40")
    with op.batch_alter_table("trades") as batch:
        batch.alter_column("price_basis", existing_type=sa.String(length=160), type_=sa.String(length=40),
                           existing_nullable=False)
