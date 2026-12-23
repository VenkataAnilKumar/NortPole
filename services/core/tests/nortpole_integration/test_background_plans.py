"""Plans drafted outside the web request, on the real database, with the model stubbed."""

from unittest.mock import patch

import pytest
from sqlalchemy import text

from nortpole.db.engine.sql_engine import SqlEngine, get_session_with_current_tenant
from nortpole.db.models import User
from nortpole.error_handling.exceptions import NortPoleError
from nortpole.work import run_queue
from nortpole.work.tasks import api, execution, planner
from nortpole.work.tasks.execution import PLAN_RUNS
from nortpole.work.tasks.models import NortPoleTask
from nortpole.work.tasks.planner import PlanResult
from nortpole.work.tasks.states import TaskState
from nortpole.work.workflow_schedules import recovery, runner
from nortpole.work.workflow_schedules.models import NortPoleWorkflowRun, NortPoleWorkflowSchedule
from tests.nortpole_integration._runs import start_plan
from tests.nortpole_integration.test_background_runs import _cancel, _get, _stale, owner  # noqa: F401
from tests.nortpole_integration.test_tasks_flow import _up
from tests.nortpole_integration.test_workflow_schedules import NOW, _due, _new, world  # noqa: F401

pytestmark = pytest.mark.skipif(not _up(), reason="needs Postgres with the task table")
PLAN = PlanResult(["Find", "Draft"], "local")


@pytest.fixture(autouse=True)
def model():  # type: ignore[no-untyped-def]
    with patch.object(api, "draft_plan", return_value=PLAN) as m:
        yield m


def _started(uid):  # type: ignore[no-untyped-def]
    with get_session_with_current_tenant() as s:
        u = s.get(User, uid)
        return start_plan(s, u, api.create_draft(api.TaskDraft(title="Receipts", request="When?"), user=u, db_session=s))


def _lose_and_recover(tid) -> None:  # type: ignore[no-untyped-def]
    _stale("nortpole_task", "run_heartbeat_at", "id", tid)
    assert PLAN_RUNS.recover() == 1


def _fire(s, sid):  # type: ignore[no-untyped-def]
    _due(s, sid)
    run_id = next(r for r in runner.claim_due(s, NOW) if s.get(NortPoleWorkflowRun, r).schedule_id == sid)
    return runner.fire_one(s, sid, run_id=run_id)


def test_start_only_queues_and_the_queue_drafts_the_plan(owner, model) -> None:  # type: ignore[no-untyped-def]  # noqa: F811
    t = _started(owner)
    assert (t.state, t.run_step, t.plan) == (TaskState.PLANNING, None, None)
    model.assert_not_called()
    assert run_queue.run_one("public", plans_only=True)
    done = _get(t.id)
    assert (done.state, done.run_step, done.plan, done.plan_route) == ("plan_review", None, PLAN.steps, "local")
    assert not run_queue.run_one("public")


def test_a_second_start_while_planning_is_refused(owner) -> None:  # type: ignore[no-untyped-def]  # noqa: F811
    t = _started(owner)
    with get_session_with_current_tenant() as s, pytest.raises(NortPoleError):
        api.start_task(t.id, api.VersionOnly(version=t.version), user=s.get(User, owner), db_session=s)


def test_a_plan_whose_server_died_fails_and_can_be_started_again(owner) -> None:  # type: ignore[no-untyped-def]  # noqa: F811
    t = _started(owner)
    assert PLAN_RUNS.claim() is not None
    assert PLAN_RUNS.recover() == 0, "a plan with a fresh heartbeat is alive"
    _lose_and_recover(t.id)
    failed = _get(t.id)
    assert (failed.state, failed.plan_error, failed.run_step) == ("plan_failed", execution.PLAN_INTERRUPTED, None)
    with get_session_with_current_tenant() as s:
        u = s.get(User, owner)
        back = api.revise_plan(t.id, api.Revise(version=failed.version), user=u, db_session=s)
        start_plan(s, u, back)
    # The old heartbeat must not follow the new start: it would be taken for a dead one, or never be claimed.
    assert PLAN_RUNS.recover() == 0
    assert run_queue.run_one("public") and _get(t.id).state == "plan_review"


def test_a_waiting_plan_survives_a_restart_and_a_stopping_server_fails_its_own(owner) -> None:  # type: ignore[no-untyped-def]  # noqa: F811
    t = _started(owner)
    assert PLAN_RUNS.recover() == 0 and _get(t.id).state == "planning"
    job = PLAN_RUNS.claim()
    PLAN_RUNS.interrupt(job)
    assert _get(t.id).state == "plan_failed"


def test_a_plan_that_comes_after_cancelling_is_dropped(owner, model) -> None:  # type: ignore[no-untyped-def]  # noqa: F811
    t = _started(owner)
    model.side_effect = lambda *a, **k: (_cancel(owner, t.id), PLAN)[1]
    assert run_queue.run_one("public")
    after = _get(t.id)
    assert (after.state, after.plan, after.run_step) == ("cancelled", None, None)


def test_a_lost_attempt_does_not_touch_the_next_start(owner, model) -> None:  # type: ignore[no-untyped-def]  # noqa: F811
    t = _started(owner)

    def late(db, *a, **k):  # type: ignore[no-untyped-def]
        db.commit()  # the tests allow two connections, and the new start needs both
        _lose_and_recover(t.id)
        with get_session_with_current_tenant() as s:
            u = s.get(User, owner)
            start_plan(s, u, api.revise_plan(t.id, api.Revise(version=_get(t.id).version), user=u, db_session=s))
        return PlanResult(["Late"], "local")

    model.side_effect = late
    assert run_queue.run_one("public")
    again = _get(t.id)
    assert (again.state, again.plan, again.run_heartbeat_at) == ("planning", None, None), "the new start still waits its turn"


def test_the_owners_access_is_checked_when_the_plan_starts(owner, model) -> None:  # type: ignore[no-untyped-def]  # noqa: F811
    t = _started(owner)
    with get_session_with_current_tenant() as s:
        s.get(User, owner).is_active = False
        s.commit()
    assert run_queue.run_one("public")
    model.assert_not_called()
    assert (_get(t.id).state, _get(t.id).plan_error) == ("plan_failed", execution.NOT_ALLOWED)


def test_an_unexpected_error_fails_the_plan(owner, model) -> None:  # type: ignore[no-untyped-def]  # noqa: F811
    def broken(db, *a, **k):  # type: ignore[no-untyped-def]
        db.execute(text("select no_such_column"))

    t = _started(owner)
    model.side_effect = broken
    assert run_queue.run_one("public")
    assert (_get(t.id).state, _get(t.id).plan_error) == ("plan_failed", api.PLAN_CRASHED)


def test_no_connection_is_held_while_the_model_answers(owner) -> None:  # type: ignore[no-untyped-def]  # noqa: F811
    held: list[int] = []

    class LLM:
        class config:  # noqa: N801
            model_configuration_id = 1

        def invoke(self, *a, **k):  # type: ignore[no-untyped-def]
            held.append(SqlEngine.get_engine().pool.checkedout())
            return type("R", (), {"text": "1. Find\n2. Draft", "usage": None})()

    t = _started(owner)
    with patch.object(api, "draft_plan", planner.draft_plan), patch.object(planner, "get_default_llm", return_value=LLM()), \
         patch.object(planner, "enforce_route", return_value=type("D", (), {"kind": "local"})()):
        assert run_queue.run_one("public")
    assert _get(t.id).state == "plan_review" and held == [0]


def test_a_schedule_drafts_its_plan_itself(world, model) -> None:  # type: ignore[no-untyped-def]  # noqa: F811
    seen: list[object] = []

    def during(db, *a, **k):  # type: ignore[no-untyped-def]
        db.commit()
        seen.append(PLAN_RUNS.claim())
        return PLAN

    model.side_effect = during
    with get_session_with_current_tenant() as s:
        assert _fire(s, _new(s, s.get(User, world["ann"])).id).outcome == "plan_ready"
    assert seen == [None], "the queue must not draft it a second time"


def test_cancelling_a_scheduled_plan_keeps_the_task_and_is_not_a_failure(world, model) -> None:  # type: ignore[no-untyped-def]  # noqa: F811
    def cancelled(db, *a, **k):  # type: ignore[no-untyped-def]
        db.commit()
        with get_session_with_current_tenant() as s:
            tid = s.query(NortPoleTask).filter_by(owner_id=world["ann"], state="planning").one().id
        _cancel(world["ann"], tid)
        return PLAN

    with get_session_with_current_tenant() as s:
        schedule = s.get(NortPoleWorkflowSchedule, _new(s, s.get(User, world["ann"])).id)
        model.side_effect = cancelled
        run = _fire(s, schedule.id)
        assert run.outcome == "skipped" and "You cancelled" in run.reason
        task = s.get(NortPoleTask, run.task_id)
        assert task.state == "cancelled" and task.plan is None
        s.refresh(schedule)
        assert schedule.skip_streak == 0
        model.side_effect = None
        assert _fire(s, schedule.id).outcome == "plan_ready"
        s.refresh(schedule)
        assert schedule.unaccepted_streak == 0, "nobody turned a plan down"


def test_a_schedules_plan_whose_worker_died_is_recovered(world, model) -> None:  # type: ignore[no-untyped-def]  # noqa: F811
    """The worker is gone, so any server fails the plan, and the schedule's history can tell what happened."""
    def die(db, *a, **k):  # type: ignore[no-untyped-def]
        raise SystemExit

    model.side_effect = die
    with get_session_with_current_tenant() as s:
        sid = _new(s, s.get(User, world["ann"])).id
        with pytest.raises(SystemExit):
            _fire(s, sid)
    with get_session_with_current_tenant() as s:
        task = s.query(NortPoleTask).filter_by(schedule_id=sid).one()
        assert task.state == "planning" and task.run_heartbeat_at is not None
        tid = task.id
    _lose_and_recover(tid)
    with get_session_with_current_tenant() as s:
        run = s.query(NortPoleWorkflowRun).filter_by(schedule_id=sid).one()
        assert recovery.saved_outcome(s, s.get(NortPoleWorkflowSchedule, sid), run) == ("plan_failed", execution.PLAN_INTERRUPTED)


def test_a_database_error_in_a_scheduled_plan_is_recorded_as_a_failed_plan(world, model) -> None:  # type: ignore[no-untyped-def]  # noqa: F811
    model.side_effect = lambda db, *a, **k: db.execute(text("select no_such_column"))
    with get_session_with_current_tenant() as s:
        run = _fire(s, _new(s, s.get(User, world["ann"])).id)
        assert (run.outcome, run.reason) == ("plan_failed", api.PLAN_CRASHED)
