"""what a card evolves from

Nullable and not backfilled: `bb ingest cards` fills it. Until then binder layouts grouped by
evolution line fall back to species.

Revision ID: b3f7c5a90d18
Revises: a6d1e8f4b2c7
"""
import sqlalchemy as sa
from alembic import op

revision = "b3f7c5a90d18"
down_revision = "a6d1e8f4b2c7"
branch_labels = None
depends_on = None


# Plain ALTERs, not batch mode: batch recreates the table on SQLite, and dropping card would
# cascade into every printing.
def upgrade() -> None:
    op.add_column("card", sa.Column("evolves_from", sa.String(128), nullable=True))


def downgrade() -> None:
    op.drop_column("card", "evolves_from")
