"""Run tasks and pack evaluations outside the web request.

A running task whose heartbeat is empty is waiting to be picked up, so tasks left in
"running" by a server that stopped under the old code are failed here: they would
otherwise start by themselves after the upgrade.
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "e3a7c5d91b04"
down_revision = "d9168efa402b"
branch_labels = None
depends_on = None

INTERRUPTED = "The run was interrupted before a draft was ready. Try again."


def upgrade() -> None:
    op.add_column("nortpole_task", sa.Column("run_step", sa.String(20), nullable=True))
    op.add_column("nortpole_task", sa.Column("run_heartbeat_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("nortpole_task", sa.Column("run_cancelled_at", sa.DateTime(timezone=True), nullable=True))
    op.execute(
        sa.text("update nortpole_task set state = 'run_failed', run_error = :m, version = version + 1 where state = 'running'")
        .bindparams(m=INTERRUPTED)
    )
    op.create_index("ix_nortpole_task_running", "nortpole_task", ["updated_at"], postgresql_where=sa.text("state = 'running'"))
    op.create_table(
        "nortpole_pack_eval_run",
        sa.Column("row_id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("pack_id", sa.String(64), nullable=False),
        sa.Column("version", sa.String(20), nullable=False),
        sa.Column("model_configuration_id", sa.Integer(), nullable=False),
        sa.Column("model_name", sa.String(), nullable=False),
        sa.Column("requested_by", postgresql.UUID(as_uuid=True), sa.ForeignKey("user.id", ondelete="SET NULL"), nullable=True),
        sa.Column("state", sa.String(20), nullable=False),
        sa.Column("attempt", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("cases_done", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("cases_total", sa.Integer(), nullable=False),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("heartbeat_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("requested_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("pack_id", "version", "model_configuration_id", name="uq_nortpole_pack_eval_run"),
    )


def downgrade() -> None:
    # The old code cannot pick a running task up again, so none may be left in that state.
    op.execute(
        sa.text("update nortpole_task set state = 'run_failed', run_error = :m, version = version + 1 where state = 'running'")
        .bindparams(m=INTERRUPTED)
    )
    op.drop_table("nortpole_pack_eval_run")
    op.drop_index("ix_nortpole_task_running", table_name="nortpole_task")
    op.drop_column("nortpole_task", "run_cancelled_at")
    op.drop_column("nortpole_task", "run_heartbeat_at")
    op.drop_column("nortpole_task", "run_step")
