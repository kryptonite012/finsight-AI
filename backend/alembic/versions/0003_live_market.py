"""Live market data: exchange master data on symbols, a latest-quote table, and LIMIT / stop-loss paper orders.

Revision ID: 0003
Revises: 0002
"""

import sqlalchemy as sa

import app.db.base
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("symbols") as batch:
        batch.add_column(sa.Column("isin", sa.String(length=12), nullable=True))
        batch.add_column(sa.Column("bse_code", sa.String(length=12), nullable=True))
        batch.add_column(sa.Column("series", sa.String(length=10), nullable=False, server_default=""))
        batch.add_column(sa.Column("listed_on", sa.JSON(), nullable=False, server_default="[]"))
        batch.add_column(sa.Column("news_checked_at", app.db.base.UTCDateTime(timezone=True), nullable=True))
        batch.add_column(sa.Column("history_checked_at", app.db.base.UTCDateTime(timezone=True), nullable=True))
        batch.create_index(batch.f("ix_symbols_isin"), ["isin"], unique=False)

    op.create_table(
        "live_quotes",
        sa.Column("symbol_id", sa.Integer(), nullable=False),
        sa.Column("price", sa.Float(), nullable=False),
        sa.Column("open", sa.Float(), nullable=True),
        sa.Column("high", sa.Float(), nullable=True),
        sa.Column("low", sa.Float(), nullable=True),
        sa.Column("prev_close", sa.Float(), nullable=True),
        sa.Column("change", sa.Float(), nullable=True),
        sa.Column("change_pct", sa.Float(), nullable=True),
        sa.Column("volume", sa.Float(), nullable=True),
        sa.Column("value_traded", sa.Float(), nullable=True),
        sa.Column("week52_high", sa.Float(), nullable=True),
        sa.Column("week52_low", sa.Float(), nullable=True),
        sa.Column("as_of", app.db.base.UTCDateTime(timezone=True), nullable=False),
        sa.Column("retrieved_at", app.db.base.UTCDateTime(timezone=True), nullable=False),
        sa.Column("source", sa.String(length=40), nullable=False),
        sa.Column("kind", sa.String(length=10), nullable=False),
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.ForeignKeyConstraint(["symbol_id"], ["symbols.id"], name=op.f("fk_live_quotes_symbol_id_symbols"), ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_live_quotes")),
        sa.UniqueConstraint("symbol_id", name=op.f("uq_live_quotes_symbol_id")),
    )
    op.create_index("ix_live_quotes_change_pct", "live_quotes", ["change_pct"], unique=False)

    with op.batch_alter_table("simulated_orders") as batch:
        batch.add_column(sa.Column("limit_price", sa.Float(), nullable=True))
        batch.add_column(sa.Column("trigger_price", sa.Float(), nullable=True))
        batch.add_column(sa.Column("closed_at", app.db.base.UTCDateTime(timezone=True), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("simulated_orders") as batch:
        batch.drop_column("closed_at")
        batch.drop_column("trigger_price")
        batch.drop_column("limit_price")
    op.drop_index("ix_live_quotes_change_pct", table_name="live_quotes")
    op.drop_table("live_quotes")
    with op.batch_alter_table("symbols") as batch:
        batch.drop_index(batch.f("ix_symbols_isin"))
        for c in ("history_checked_at", "news_checked_at", "listed_on", "series", "bse_code", "isin"):
            batch.drop_column(c)
