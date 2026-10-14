"""Source reputation events for the Beta-posterior source reputation (research paper, Equation 10).

Revision ID: 0004
Revises: 0003
"""

import sqlalchemy as sa

import app.db.base
from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "source_reputation_events",
        sa.Column("article_id", sa.Integer(), nullable=False),
        sa.Column("source", sa.String(length=200), nullable=False),
        sa.Column("outcome", sa.String(length=10), nullable=False),
        sa.Column("origin", sa.String(length=20), nullable=False),
        sa.Column("at", app.db.base.UTCDateTime(timezone=True), nullable=False),
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.ForeignKeyConstraint(["article_id"], ["news_articles.id"], name=op.f("fk_source_reputation_events_article_id_news_articles"),
                                ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_source_reputation_events")),
        sa.UniqueConstraint("article_id", name=op.f("uq_source_reputation_events_article_id")),
    )
    op.create_index("ix_srcrep_source_at", "source_reputation_events", ["source", "at"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_srcrep_source_at", table_name="source_reputation_events")
    op.drop_table("source_reputation_events")
