"""Drop an unused index on chat_session

c4d9a7e15b83 first built ix_chat_session_persona_id_time_created. The count it was meant for reads every agent's recent
chats at once, at most once an hour, and does not use it, so it only made each new chat slower to save. Databases that
upgraded after c4d9a7e15b83 was corrected never had it.

chat_session is hot, so the index is dropped CONCURRENTLY, on a connection of its own: see f57f35403f6c for why.

Revision ID: e3a6c5d18f27
Revises: d7f2b4c81a96
Create Date: 2026-12-24
"""

import sqlalchemy as sa
from alembic import op

revision = "e3a6c5d18f27"
down_revision = "d7f2b4c81a96"
branch_labels = None
depends_on = None

INDEX_NAME = "ix_chat_session_persona_id_time_created"


def upgrade() -> None:
    bind = op.get_bind()
    schema = bind.execute(sa.text("SELECT current_schema()")).scalar_one()
    bind.commit()
    with bind.engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
        conn.exec_driver_sql(f'DROP INDEX CONCURRENTLY IF EXISTS "{schema}"."{INDEX_NAME}"')


def downgrade() -> None:
    """The index is not needed at any revision."""
