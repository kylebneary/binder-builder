"""TCGplayer's set code on set

Nullable and not backfilled: `bb ingest prices` fills it from tcgcsv's group list. Until then the
shopping-list export falls back to `ptcgo_code`.

Revision ID: f5c9d3b0e2a4
Revises: e4b7c2a9d1f3
"""
import sqlalchemy as sa
from alembic import op

revision = "f5c9d3b0e2a4"
down_revision = "e4b7c2a9d1f3"
branch_labels = None
depends_on = None


# Plain ALTERs, not batch mode: batch recreates the table on SQLite, and dropping "set" would
# cascade into every card.
def upgrade() -> None:
    op.add_column("set", sa.Column("tcgplayer_set_code", sa.String(32), nullable=True))


def downgrade() -> None:
    op.drop_column("set", "tcgplayer_set_code")
