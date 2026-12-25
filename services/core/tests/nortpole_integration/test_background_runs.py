"""Task runs and pack evaluations outside the web request, on the real database.

Models are stubbed. The tests drive the queue by hand, so they also hold when no API server runs."""

import threading
import uuid
from unittest.mock import patch

import pytest
from sqlalchemy import text

from nortpole.db.engine.sql_engine import SqlEngine, get_session_with_current_tenant
from nortpole.db.enums import Permission
from nortpole.db.models import User
from nortpole.error_handling.exceptions import NortPoleError
from nortpole.work import run_queue
from nortpole.work.packs import api as packs
from nortpole.work.packs.evaluation import CaseResult
from nortpole.work.packs.evaluation_runs import EVALUATION_RUNS
from nortpole.work.packs.models import NortPolePackEvaluationRun
from nortpole.work.run_queue import Job
from nortpole.work.tasks import api, execution
from nortpole.work.tasks.drafter import DraftResult
from nortpole.work.tasks.evidence import Evidence
from nortpole.work.tasks.execution import TASK_RUNS
from nortpole.work.tasks.models import NortPoleTask
from nortpole.work.tasks.planner import PlanResult
from nortpole.work.tasks.states import TaskState
from nortpole.work.workflow_schedules.models import NortPoleWorkflowSchedule
from tests.nortpole_integration._runs import plan_to_end, run_to_end, start_run
from tests.nortpole_integration.test_packs import PACK_ID, _case, _install_active, evaluator, signer  # noqa: F401
from tests.nortpole_integration.test_tasks_flow import _up
from tests.nortpole_integration.test_workflow_schedules import _fire, _new, world  # noqa: F401

pytestmark = pytest.mark.skipif(not _up(), reason="needs Postgres with the task table")
EV = [Evidence(n=1, doc_id="d1", title="Policy", link=None, passage="Due in 30 days.")]
DRAFT = DraftResult("Due in 30 days [1].", [1], 0, "local")


@pytest.fixture()
def owner():  # type: ignore[no-untyped-def]
    with get_session_with_current_tenant() as s:
        # A run left waiting by something else would be claimed first.
        assert s.query(NortPoleTask).filter_by(state="running").count() == 0, "another run is waiting in this database"
        u = User(id=uuid.uuid4(), email=f"bg-{uuid.uuid4().hex[:8]}@example.com", hashed_password="x", is_active=True,
                 is_verified=True, effective_permissions=[Permission.BASIC_ACCESS.value])
        s.add(u)
        s.commit()
        uid = u.id
    yield uid
    with get_session_with_current_tenant() as s:
        s.query(NortPoleTask).filter_by(owner_id=uid).delete()
        s.query(User).filter_by(id=uid).delete()
        s.commit()


@pytest.fixture(autouse=True)
def _stubs(monkeypatch):  # type: ignore[no-untyped-def]
    monkeypatch.setenv("NORTPOLE_CLAIM_CHECK", "off")  # checks have their own tests: test_claim_checks.py
    with patch.object(api, "_withheld_count", return_value=0), patch.object(execution, "gather_evidence", return_value=EV), \
         patch.object(execution, "filter_relevant", side_effect=lambda *a: a[-1]), \
         patch.object(execution, "draft_answer", return_value=DRAFT) as draft:
        yield draft


def _accepted(s, uid):  # type: ignore[no-untyped-def]
    u = s.get(User, uid)
    t = api.create_draft(api.TaskDraft(title="Receipts", request="When?"), user=u, db_session=s)
    with patch.object(api, "draft_plan", return_value=PlanResult(["Find", "Draft"], "local")):
        t = plan_to_end(s, u, t)
    return u, api.accept_plan(t.id, api.VersionOnly(version=t.version), user=u, db_session=s)


def _started(uid):  # type: ignore[no-untyped-def]
    with get_session_with_current_tenant() as s:
        u, t = _accepted(s, uid)
        return start_run(s, u, t)


def _get(tid):  # type: ignore[no-untyped-def]
    with get_session_with_current_tenant() as s:
        t = s.get(NortPoleTask, tid)
        s.expunge(t)
        return t


def _cancel(uid, tid):  # type: ignore[no-untyped-def]
    with get_session_with_current_tenant() as s:
        t = s.get(NortPoleTask, tid)
        return api.cancel_task(tid, api.VersionOnly(version=t.version), user=s.get(User, uid), db_session=s)


def _stale(table: str, column: str, key: str, value) -> None:  # type: ignore[no-untyped-def]
    with get_session_with_current_tenant() as s:
        s.execute(text(f"update {table} set {column} = now() - interval '{int(run_queue.STALE_SECONDS) + 5} seconds' where {key} = :v"), {"v": value})
        s.commit()


def test_starting_only_queues_and_the_queue_finishes_it(owner, _stubs) -> None:  # type: ignore[no-untyped-def]
    t = _started(owner)
    assert (t.state, t.run_step, t.draft_text) == (TaskState.RUNNING, None, None)
    _stubs.assert_not_called()
    assert run_queue.run_one("public")
    done = _get(t.id)
    assert (done.state, done.run_step, done.draft_text) == ("draft_ready", None, DRAFT.text)
    assert not run_queue.run_one("public"), "nothing is left to do"


def test_one_run_is_claimed_once_by_many_servers(owner) -> None:  # type: ignore[no-untyped-def]
    t = _started(owner)
    got, gate = [], threading.Barrier(2)

    def claim() -> None:
        gate.wait()
        got.append(TASK_RUNS.claim())

    threads = [threading.Thread(target=claim) for _ in range(2)]
    [x.start() for x in threads]
    [x.join(20) for x in threads]
    assert sorted(got, key=lambda j: j is None) == [Job(t.id, t.version), None]


def test_a_second_start_is_refused(owner) -> None:  # type: ignore[no-untyped-def]
    t = _started(owner)
    with get_session_with_current_tenant() as s, pytest.raises(NortPoleError):
        api.run_task(t.id, api.VersionOnly(version=t.version), user=s.get(User, owner), db_session=s)


def test_a_result_that_comes_after_cancelling_is_dropped(owner, _stubs) -> None:  # type: ignore[no-untyped-def]
    t = _started(owner)
    _stubs.side_effect = lambda *a, **k: (_cancel(owner, t.id), DRAFT)[1]  # cancelled while the model is answering
    assert run_queue.run_one("public")
    after = _get(t.id)
    assert after.state == "plan_accepted" and after.draft_text is None and after.run_cancelled_at is not None


def test_a_run_cancelled_while_searching_asks_no_model_for_a_draft(owner, _stubs) -> None:  # type: ignore[no-untyped-def]
    t = _started(owner)
    with patch.object(execution, "gather_evidence", side_effect=lambda *a: (_cancel(owner, t.id), EV)[1]):
        assert run_queue.run_one("public")
    _stubs.assert_not_called()
    assert _get(t.id).state == "plan_accepted"


def test_a_stopped_run_can_run_again_and_the_old_one_writes_nothing(owner, _stubs) -> None:  # type: ignore[no-untyped-def]
    t = _started(owner)
    old = TASK_RUNS.claim()
    stopped = _cancel(owner, t.id)
    assert stopped.state is TaskState.PLAN_ACCEPTED and stopped.plan == t.plan
    with get_session_with_current_tenant() as s:
        again = api.run_task(t.id, api.VersionOnly(version=stopped.version), user=s.get(User, owner), db_session=s)
    assert again.state is TaskState.RUNNING
    TASK_RUNS.execute(old, lambda: False)
    _stubs.assert_not_called()
    assert _get(t.id).state == "running"
    assert run_queue.run_one("public")
    assert _get(t.id).state == "draft_ready"


@pytest.mark.parametrize("change", [{"is_active": False}, {"effective_permissions": []}])
def test_a_waiting_run_does_not_start_once_the_owner_may_not(owner, change, _stubs) -> None:  # type: ignore[no-untyped-def]
    t = _started(owner)
    with get_session_with_current_tenant() as s:
        s.query(User).filter_by(id=owner).update(change)
        s.commit()
    assert run_queue.run_one("public")
    _stubs.assert_not_called()
    after = _get(t.id)
    assert after.state == "run_failed" and "may no longer run" in after.run_error


def test_a_run_whose_server_died_fails_and_can_be_retried(owner) -> None:  # type: ignore[no-untyped-def]
    t = _started(owner)
    assert TASK_RUNS.recover() == 0, "a run that only waits is not dead"
    old = TASK_RUNS.claim()
    assert TASK_RUNS.recover() == 0, "a run with a fresh heartbeat is not dead"
    _stale("nortpole_task", "run_heartbeat_at", "id", t.id)
    assert TASK_RUNS.recover() == 1 and TASK_RUNS.recover() == 0
    failed = _get(t.id)
    assert failed.state == "run_failed" and "interrupted" in failed.run_error
    assert not TASK_RUNS.beat(old), "the lost attempt learns that it was replaced"
    TASK_RUNS.execute(old, lambda: False)
    assert _get(t.id).state == "run_failed", "and cannot write any more"
    with get_session_with_current_tenant() as s:
        assert run_to_end(s, s.get(User, owner), failed).state is TaskState.DRAFT_READY


def test_a_lost_attempt_that_wakes_up_does_not_touch_the_retry(owner, _stubs) -> None:  # type: ignore[no-untyped-def]
    t = _started(owner)
    old = TASK_RUNS.claim()

    def gather(db, *a):  # type: ignore[no-untyped-def]
        db.commit()  # the tests allow two connections, and the retry needs both
        # While the old attempt is searching, its run is given up and the owner starts it again.
        _stale("nortpole_task", "run_heartbeat_at", "id", t.id)
        assert TASK_RUNS.recover() == 1
        with get_session_with_current_tenant() as s:
            start_run(s, s.get(User, owner), _get(t.id))
        return EV

    with patch.object(execution, "gather_evidence", side_effect=gather), patch.object(run_queue, "wake"):
        TASK_RUNS.execute(old, lambda: False)
    _stubs.assert_not_called()
    assert not TASK_RUNS.beat(old)
    retry = _get(t.id)
    assert (retry.state, retry.run_step, retry.run_heartbeat_at) == ("running", None, None), "the retry still waits its turn"
    assert run_queue.run_one("public") and _get(t.id).state == "draft_ready"


def test_a_heartbeat_changes_nothing_the_owner_sees(owner) -> None:  # type: ignore[no-untyped-def]
    t = _started(owner)
    job = TASK_RUNS.claim()
    before = _get(t.id)
    assert TASK_RUNS.beat(job)
    after = _get(t.id)
    assert (after.version, after.updated_at) == (before.version, before.updated_at) and after.run_heartbeat_at > before.run_heartbeat_at


def test_stopping_the_server_fails_its_run_at_once(owner, _stubs) -> None:  # type: ignore[no-untyped-def]
    t = _started(owner)
    drafting, release = threading.Event(), threading.Event()

    def slow(*a, **k):  # type: ignore[no-untyped-def]
        drafting.set()
        release.wait(30)
        return DRAFT

    _stubs.side_effect = slow
    with patch.object(run_queue, "threads_configured", return_value=1):
        run_queue.start()
    try:
        assert drafting.wait(20)
        run_queue.stop()
        assert _get(t.id).state == "run_failed"
    finally:
        release.set()
        run_queue.stop()


def test_no_connection_is_held_while_the_model_answers(owner) -> None:  # type: ignore[no-untyped-def]
    from nortpole.work.tasks import drafter

    t = _started(owner)
    held: list[int] = []

    class Model:
        config = type("C", (), {"model_configuration_id": None})()

        def invoke(self, *a, **k):  # type: ignore[no-untyped-def]
            held.append(SqlEngine.get_engine().pool.checkedout())
            return type("R", (), {"text": DRAFT.text})()

    with patch.object(execution, "draft_answer", drafter.draft_answer), patch.object(drafter, "get_default_llm", Model), \
         patch.object(drafter, "enforce_route", lambda db, *a, **k: (db.execute(text("select 1")), type("D", (), {"kind": "local"})())[1]):
        TASK_RUNS.execute(Job(t.id, t.version), lambda: False)
    assert held == [0] and _get(t.id).state == "draft_ready"


def test_stopping_runs_is_not_refusing_the_schedules_plan(world) -> None:  # type: ignore[no-untyped-def]  # noqa: F811
    with get_session_with_current_tenant() as s:
        ann = s.get(User, world["ann"])
        v = _new(s, ann)
        for _ in range(4):
            fired = _fire(s, v.id)
            assert fired.outcome == "plan_ready"
            t = api.accept_plan(fired.task_id, api.VersionOnly(version=s.get(NortPoleTask, fired.task_id).version), user=ann, db_session=s)
            t = start_run(s, ann, t)
            assert api.cancel_task(t.id, api.VersionOnly(version=t.version), user=ann, db_session=s).state is TaskState.PLAN_ACCEPTED
        sched = s.get(NortPoleWorkflowSchedule, v.id)
        assert (sched.state, sched.unaccepted_streak) == ("active", 0)


def _evaluation(s, key, key_id, admin):  # type: ignore[no-untyped-def]
    _install_active(s, key, key_id, "1.0.0", evaluation_cases=[_case("How many days?", "30 days", ["Due within 30 days."])] * 2)
    v = packs.evaluate_version(PACK_ID, "1.0.0", user=admin, db_session=s)
    s.commit()
    return v


def _eval_view(s, admin):  # type: ignore[no-untyped-def]
    s.expire_all()
    return next(v for v in packs.list_versions(_=admin, db_session=s) if v.pack_id == PACK_ID)


def test_an_evaluation_waits_runs_and_an_older_pass_stands_until_it_ends(signer, evaluator) -> None:  # type: ignore[no-untyped-def]  # noqa: F811
    with get_session_with_current_tenant() as s:
        admin = s.get(User, evaluator)
        v = _evaluation(s, *signer, admin)
        assert v.evaluations == [] and [(r.state, r.cases_done, r.cases_total) for r in v.evaluation_runs] == [("queued", 0, 2)]
        with pytest.raises(NortPoleError) as err:
            packs.evaluate_version(PACK_ID, "1.0.0", user=admin, db_session=s)
        assert "already being evaluated" in err.value.detail
        s.commit()
        with patch("nortpole.work.packs.evaluation._run_case", return_value=CaseResult("q", True, "passed")):
            assert run_queue.run_one("public")
        v = _eval_view(s, admin)
        assert v.evaluations[0].passed and v.evaluations[0].cases_passed == 2 and v.evaluation_runs == []

        packs.evaluate_version(PACK_ID, "1.0.0", user=admin, db_session=s)
        s.commit()
        seen = []

        def case(*a, **k):  # type: ignore[no-untyped-def]
            with get_session_with_current_tenant() as other:
                seen.append(packs.passed_on_current_model(other, PACK_ID, "1.0.0", {"evaluation_cases": [1]})[0])
            return CaseResult("q", False, "wrong")

        s.commit()
        with patch("nortpole.work.packs.evaluation._run_case", side_effect=case):
            job = EVALUATION_RUNS.claim()
            EVALUATION_RUNS.execute(job, lambda: False)
        v = _eval_view(s, admin)
        assert seen == [True, True] and not v.evaluations[0].passed and len(v.evaluations) == 1


def test_an_evaluation_that_lost_its_server_or_its_model_records_no_result(signer, evaluator) -> None:  # type: ignore[no-untyped-def]  # noqa: F811
    with get_session_with_current_tenant() as s:
        admin = s.get(User, evaluator)
        _evaluation(s, *signer, admin)
        lost = EVALUATION_RUNS.claim()
        _stale("nortpole_pack_eval_run", "heartbeat_at", "row_id", lost.id)
        assert EVALUATION_RUNS.recover() == 1
        v = _eval_view(s, admin)
        assert v.evaluations == [] and v.evaluation_runs[0].state == "failed" and "interrupted" in v.evaluation_runs[0].error

        packs.evaluate_version(PACK_ID, "1.0.0", user=admin, db_session=s)
        s.commit()
        job = EVALUATION_RUNS.claim()
        assert job.attempt == lost.attempt + 1 and not EVALUATION_RUNS.beat(lost)
        other = type("M", (), {"id": -5, "name": "other"})()
        with patch("nortpole.work.packs.evaluation._run_case", return_value=CaseResult("q", True, "passed")), \
             patch.object(packs, "current_model", side_effect=[packs.current_model(s), other]):
            s.commit()
            EVALUATION_RUNS.execute(job, lambda: False)
        v = _eval_view(s, admin)
        assert v.evaluations == [] and "default model changed" in v.evaluation_runs[0].error
        assert s.query(NortPolePackEvaluationRun).filter_by(pack_id=PACK_ID).count() == 1


def test_an_evaluation_needs_an_administrator_who_still_is_one(signer, evaluator) -> None:  # type: ignore[no-untyped-def]  # noqa: F811
    with get_session_with_current_tenant() as s:
        admin = s.get(User, evaluator)
        _evaluation(s, *signer, admin)
        admin.effective_permissions = [Permission.BASIC_ACCESS.value]
        s.commit()
        with patch("nortpole.work.packs.evaluation._run_case", side_effect=AssertionError("must not run")):
            assert run_queue.run_one("public")
        s.expire_all()
        row = s.query(NortPolePackEvaluationRun).filter_by(pack_id=PACK_ID).one()
        assert row.state == "failed" and "may no longer" in row.error
