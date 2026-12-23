"""Start a plan, a run or an evaluation and carry it out here, as the background runner would."""

import os
from unittest.mock import patch

from nortpole.db.enums import Permission
from nortpole.work.run_queue import Job
from nortpole.work.tasks import api
from nortpole.work.tasks.execution import CHECK_RUNS, PLAN_RUNS, TASK_RUNS
from nortpole.work.tasks.states import TaskState


def _allow(s, user) -> None:  # type: ignore[no-untyped-def]
    """The runner checks the owner's stored permission, which these made-up accounts lack."""
    if not user.effective_permissions:
        user.effective_permissions = [Permission.BASIC_ACCESS.value]
        s.commit()


def start_plan(s, user, task):  # type: ignore[no-untyped-def]
    """Press Start."""
    _allow(s, user)
    t = api.start_task(task.id, api.VersionOnly(version=task.version), user=user, db_session=s)
    assert t.state is TaskState.PLANNING and t.plan is None, "starting returns at once"
    s.commit()  # give the connection back: the tests allow two, and the plan needs them
    return t


def plan_to_end(s, user, task):  # type: ignore[no-untyped-def]
    t = start_plan(s, user, task)
    PLAN_RUNS.execute(Job(t.id, t.version), lambda: False)
    s.expire_all()
    return api.get_task(t.id, user=user, db_session=s)


def start_run(s, user, task):  # type: ignore[no-untyped-def]
    """Press Run."""
    _allow(s, user)
    t = api.run_task(task.id, api.VersionOnly(version=task.version), user=user, db_session=s)
    assert t.state is TaskState.RUNNING, "starting returns at once"
    s.commit()  # give the connection back: the tests allow two, and the run needs them
    return t


def run_to_end(s, user, task):  # type: ignore[no-untyped-def]
    """The run and the check of its claims, without the checker's model."""
    t = start_run(s, user, task)
    with patch.dict(os.environ, {"NORTPOLE_CLAIM_CHECK": "basic"}):
        TASK_RUNS.execute(Job(t.id, t.version), lambda: False)
        s.expire_all()
        t = api.get_task(t.id, user=user, db_session=s)
        if t.state is TaskState.REWORKING:
            s.commit()
            CHECK_RUNS.execute(Job(t.id, t.version), lambda: False)
            s.expire_all()
    return api.get_task(t.id, user=user, db_session=s)


def evaluate_to_end(s, admin, pack_id, version):  # type: ignore[no-untyped-def]
    from nortpole.work.packs import api as packs
    from nortpole.work.packs.evaluation_runs import EVALUATION_RUNS

    packs.evaluate_version(pack_id, version, user=admin, db_session=s)
    s.commit()
    job = EVALUATION_RUNS.claim()
    assert job is not None
    EVALUATION_RUNS.execute(job, lambda: False)
    s.expire_all()
    return next(v for v in packs.list_versions(_=admin, db_session=s) if (v.pack_id, v.version) == (pack_id, version))
