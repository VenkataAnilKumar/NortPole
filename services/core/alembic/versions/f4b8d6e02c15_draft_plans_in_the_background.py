"""Draft plans outside the web request.

A planning task whose heartbeat is empty is waiting to be picked up. Tasks left in "planning"
by a server that stopped under the old code had no way out; they are failed here, so their
owner can revise and start them, and none of them starts by itself after the upgrade.
"""

import sqlalchemy as sa
from alembic import op

revision = "f4b8d6e02c15"
down_revision = "e3a7c5d91b04"
branch_labels = None
depends_on = None

INTERRUPTED = "Planning was interrupted before the plan was ready. Choose Revise, then start again."


def _fail_unfinished_plans() -> None:
    op.execute(
        sa.text(
            "update nortpole_task set state = 'plan_failed', plan_error = :m, run_step = null, version = version + 1 where state = 'planning'"
        ).bindparams(m=INTERRUPTED)
    )


def upgrade() -> None:
    _fail_unfinished_plans()
    op.create_index("ix_nortpole_task_planning", "nortpole_task", ["updated_at"], postgresql_where=sa.text("state = 'planning'"))


def downgrade() -> None:
    # The old code cannot pick a planning task up again, so none may be left in that state.
    op.drop_index("ix_nortpole_task_planning", table_name="nortpole_task")
    _fail_unfinished_plans()
