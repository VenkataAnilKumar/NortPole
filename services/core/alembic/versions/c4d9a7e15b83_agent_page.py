"""The agent page

Adds an optional note to a published version. It first also built an index on chat_session, which blocked chats while it
was built and which no query used; e3a6c5d18f27 removes it where that happened.

Revision ID: c4d9a7e15b83
Revises: b8e3f1a62d57
Create Date: 2026-12-24
"""

import sqlalchemy as sa
from alembic import op

revision = "c4d9a7e15b83"
down_revision = "b8e3f1a62d57"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("agent_release", sa.Column("change_note", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("agent_release", "change_note")
