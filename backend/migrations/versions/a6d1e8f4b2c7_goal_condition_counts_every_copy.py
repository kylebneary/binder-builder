"""existing goals count copies in any condition

`goal.target_condition` was stored but never read, so every goal counted every copy as owned.
It is read now. Every existing goal says "NM" only because that was the default, so set them to
"DMG", which counts everything, and no goal's need list changes.

Revision ID: a6d1e8f4b2c7
Revises: f5c9d3b0e2a4
"""
from alembic import op

revision = "a6d1e8f4b2c7"
down_revision = "f5c9d3b0e2a4"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("UPDATE goal SET target_condition = 'DMG'")


def downgrade() -> None:
    op.execute("UPDATE goal SET target_condition = 'NM'")
