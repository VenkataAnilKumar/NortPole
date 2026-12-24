"""The agent catalog

Lets a label be a category, and records when an agent was last changed. Agents that exist today have no date until they
are next saved.

Revision ID: d7f2b4c81a96
Revises: c4d9a7e15b83
Create Date: 2026-12-24
"""

import sqlalchemy as sa
from alembic import op

revision = "d7f2b4c81a96"
down_revision = "c4d9a7e15b83"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("persona_label", sa.Column("is_category", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.add_column("persona", sa.Column("content_updated_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column("persona", "content_updated_at")
    op.drop_column("persona_label", "is_category")
