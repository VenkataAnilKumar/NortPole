"""The agent page

Adds an optional note to a published version, and the index that counts an agent's recent chats.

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
    op.create_index("ix_chat_session_persona_id_time_created", "chat_session", ["persona_id", "time_created"])


def downgrade() -> None:
    op.drop_index("ix_chat_session_persona_id_time_created", table_name="chat_session")
    op.drop_column("agent_release", "change_note")
