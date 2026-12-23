"""Check the claims of a draft against its sources.

Adds the column that holds the results and a partial index for the queue. Drafts written before
have no results and show their claims as not checked.
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "a7d2c9e41f38"
down_revision = "f4b8d6e02c15"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("nortpole_task", sa.Column("draft_check", postgresql.JSONB(), nullable=True))
    op.create_index("ix_nortpole_task_reworking", "nortpole_task", ["updated_at"], postgresql_where=sa.text("state = 'reworking'"))


def downgrade() -> None:
    # The old code does not know the state; the draft itself is complete. It would also refuse a reason it cannot
    # verify, so an approval given with one has to be given again.
    op.drop_index("ix_nortpole_task_reworking", table_name="nortpole_task")
    op.execute(sa.text("update nortpole_task set state = 'draft_ready', run_step = null, version = version + 1 where state = 'reworking'"))
    op.drop_column("nortpole_task", "draft_check")
