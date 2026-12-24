"""Model calls made outside a chat count for the person they are made for and stop at the limits an administrator set.

The limits, the usage records and the jobs are real; only the provider is a stub."""

import json
import re
import uuid
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from nortpole.configs.constants import TokenRateLimitAction, TokenRateLimitPeriod, TokenRateLimitScope
from nortpole.db.engine.sql_engine import get_session_with_current_tenant
from nortpole.db.models import TokenRateLimit, User, UserUsage
from nortpole.db.user_usage import get_usage_bucket_start
from nortpole.error_handling.error_codes import NortPoleErrorCode
from nortpole.server.query_and_chat.token_limit import invalidate_any_rate_limit_exists_cache
from nortpole.tracing.flows import LLMFlow
from nortpole.tracing.framework import set_trace_processors
from nortpole.tracing.framework.traces import TraceContentMode
from nortpole.tracing.llm_utils import traced_llm_call
from nortpole.tracing.processors.user_usage_processor import UserUsageTracingProcessor
from nortpole.work.packs.agents import AgentRun
from nortpole.work.packs.evaluation_runs import EVALUATION_RUNS
from nortpole.work.packs.models import NortPolePackEvaluation, NortPolePackSigner
from nortpole.work.tasks import api, checker, drafter, execution, planner, relevance
from nortpole.work.tasks.execution import CHECK_RUNS, PLAN_RUNS, TASK_RUNS
from nortpole.work.tasks.models import NortPoleTask
from nortpole.work.tasks.states import TaskState
from nortpole.work.workflow_schedules import runner
from nortpole.work.workflow_schedules.models import NortPoleWorkflowRun
from shared_configs.contextvars import CURRENT_USER_ID_CONTEXTVAR
from tests.nortpole_integration._runs import start_plan, start_run
from tests.nortpole_integration.test_background_runs import _eval_view, _evaluation
from tests.nortpole_integration.test_claim_checks import EV, TEXT, _get, _refused, _v, owner, withheld  # noqa: F401
from tests.nortpole_integration.test_packs import PACK_ID, _case, _install_active, evaluator, signer  # noqa: F401
from tests.nortpole_integration.test_tasks_flow import _up
from tests.nortpole_integration.test_workflow_schedules import NOW, _due, _new, world  # noqa: F401

pytestmark = pytest.mark.skipif(not _up(), reason="needs Postgres with the task table")
OVER = "You've reached the usage budget for your organization."


class Provider:
    """Answers every kind of call and records it as the real clients do."""

    config = SimpleNamespace(model_configuration_id=None, model_name="stub-model")

    def __init__(self) -> None:
        self.calls: list[str] = []
        self.modes: set[TraceContentMode] = set()
        self.draft = TEXT
        self.after = lambda: None

    def invoke(self, request, context):  # type: ignore[no-untyped-def]  # noqa: ARG002
        system, prompt = request.system_prompt, request.messages[0].content
        if system.startswith(planner.PLAN_SYSTEM_PROMPT):
            kind, text = "plan", "1. Find the rules.\n2. Draft the answer."
        elif system == relevance.JUDGE_SYSTEM_PROMPT:
            kind, text = "judge", "yes"
        elif system == checker.SOURCES_PROMPT:
            kind, text = "sources", json.dumps({"pairs": [{"a": "A", "b": "B", "quote_a": "", "quote_b": "", "both_true": "yes"}]})
        elif system == checker.CLAIMS_PROMPT:
            kind, text = "claims", json.dumps({"results": [{"statement": int(n), "quote": "", "result": "not_supported"}
                                                           for n in re.findall(r"^Statement (\d+)", prompt, re.MULTILINE)]})
        elif system.startswith(drafter.DRAFT_SYSTEM_PROMPT):
            kind, text = "draft", self.draft
        else:
            kind, text = "repair", "{}"
        self.calls.append(kind)
        with traced_llm_call(LLMFlow.CHAT_RESPONSE, model="stub-model", provider="stub") as span:
            self.modes.add(span.content_mode)
            span.span_data.usage = {"input_tokens": 10, "output_tokens": 1}
        self.after()
        return SimpleNamespace(text=text, usage=None)


@pytest.fixture(autouse=True)
def provider(withheld, monkeypatch):  # type: ignore[no-untyped-def]  # noqa: ARG001, F811
    monkeypatch.delenv("NORTPOLE_CLAIM_CHECK", raising=False)
    p = Provider()
    for module in (planner, relevance, drafter, checker):
        monkeypatch.setattr(module, "get_default_llm", lambda: p)
        monkeypatch.setattr(module, "enforce_route", lambda *_, **__: SimpleNamespace(kind="local"))
    monkeypatch.setattr(execution, "gather_evidence", lambda *_: EV)
    yield p


@pytest.fixture()
def counted():  # type: ignore[no-untyped-def]
    """Calls recorded for a person since the last look."""
    recorder = UserUsageTracingProcessor(flush_interval_seconds=0.05)
    set_trace_processors([recorder])

    def look(uid) -> int:  # type: ignore[no-untyped-def]
        recorder.force_flush()
        with get_session_with_current_tenant() as s:
            total = sum(r.input_tokens for r in s.query(UserUsage).filter_by(user_id=uid, model="stub-model"))
            s.query(UserUsage).filter_by(model="stub-model").delete()
            s.commit()
        return total // 10

    yield look
    set_trace_processors([])
    recorder.shutdown()


@pytest.fixture()
def limit():  # type: ignore[no-untyped-def]
    """`limit()` uses up the workspace's limit; `limit(False)` takes the limit away."""
    model = f"limit-{uuid.uuid4().hex[:8]}"

    def use_up(on: bool = True) -> None:
        with get_session_with_current_tenant() as s:
            s.query(TokenRateLimit).filter_by(id=added.pop()).delete() if added else None
            s.query(UserUsage).filter_by(model=model).delete()
            if on:
                row = TokenRateLimit(token_budget=1, period=TokenRateLimitPeriod.MONTHLY, scope=TokenRateLimitScope.GLOBAL,
                                     action=TokenRateLimitAction.BLOCK)
                uid = s.query(User.id).first()[0]
                s.add_all([row, UserUsage(user_id=uid, model=model, flow="chat_response", provider="stub", cost_cents=0, output_tokens=0,
                                          input_tokens=10**9, window_start=get_usage_bucket_start(datetime.now(timezone.utc)))])
                s.flush()
                added.append(row.id)
            s.commit()
        invalidate_any_rate_limit_exists_cache()

    added: list[int] = []
    yield use_up
    use_up(False)


def _planned(s, uid):  # type: ignore[no-untyped-def]
    u = s.get(User, uid)
    return u, start_plan(s, u, api.create_draft(api.TaskDraft(title="Receipts", request="When?"), user=u, db_session=s))


def _do(kind, s, u, t):  # type: ignore[no-untyped-def]
    s.commit()
    kind.execute(execution.Job(t.id, t.version), lambda: False)
    return _get(s, u, t)


def _accept(s, u, t):  # type: ignore[no-untyped-def]
    return start_run(s, u, api.accept_plan(t.id, _v(t), user=u, db_session=s))


def _drafted(s, uid):  # type: ignore[no-untyped-def]
    """A task whose draft waits for its check."""
    u, t = _planned(s, uid)
    return u, _do(TASK_RUNS, s, u, _accept(s, u, _do(PLAN_RUNS, s, u, t)))


def test_every_call_is_counted_for_the_owner(owner, provider, counted) -> None:  # type: ignore[no-untyped-def]  # noqa: F811
    with get_session_with_current_tenant() as s:
        u, t = _planned(s, owner)
        t = _do(PLAN_RUNS, s, u, t)
        assert (provider.calls, counted(owner)) == (["plan"], 1)
        t = _do(TASK_RUNS, s, u, _accept(s, u, t))
        assert (provider.calls[1:], counted(owner)) == (["judge", "judge", "draft"], 3)
        provider.calls.clear()
        t = _do(CHECK_RUNS, s, u, t)
        assert set(provider.calls) == {"sources", "claims"} and counted(owner) == len(provider.calls)
        provider.calls.clear()
        _do(CHECK_RUNS, s, u, api.repair_draft(t.id, api.RepairRequest(version=t.version, claims=[1]), user=u, db_session=s))
        assert set(provider.calls) == {"repair"} and counted(owner) == len(provider.calls)
    assert provider.modes == {TraceContentMode.METADATA_ONLY}, "a trace holds amounts, not passages from documents"
    assert CURRENT_USER_ID_CONTEXTVAR.get() is None, "the thread's next job is not counted for this person"


def test_a_scheduled_plan_is_counted_for_its_owner_and_stops_at_a_limit(world, provider, counted, limit) -> None:  # type: ignore[no-untyped-def]  # noqa: F811
    with get_session_with_current_tenant() as s:
        ann = s.get(User, world["ann"])
        v = _new(s, ann)

        def fire():  # type: ignore[no-untyped-def]
            _due(s, v.id)
            run_id = next(r for r in runner.claim_due(s, NOW) if s.get(NortPoleWorkflowRun, r).schedule_id == v.id)
            return runner.fire_one(s, v.id, run_id=run_id)

        assert fire().outcome == "plan_ready"
        assert (provider.calls, counted(world["ann"])) == (["plan"], 1)
        limit()
        fired = fire()
        assert fired.outcome != "plan_ready" and provider.calls == ["plan"]
        assert s.get(NortPoleTask, fired.task_id).plan_error == OVER


def test_nothing_is_queued_over_a_limit(owner, limit, monkeypatch) -> None:  # type: ignore[no-untyped-def]  # noqa: F811
    code = NortPoleErrorCode.RATE_LIMITED
    with get_session_with_current_tenant() as s:
        u = s.get(User, owner)
        t = api.create_draft(api.TaskDraft(title="Receipts", request="When?"), user=u, db_session=s)
        limit()
        assert _refused(lambda: api.start_task(t.id, _v(t), user=u, db_session=s), code) == OVER
        limit(False)
        t = api.accept_plan(t.id, _v(t := _do(PLAN_RUNS, s, u, start_plan(s, u, t))), user=u, db_session=s)
        limit()
        _refused(lambda: api.run_task(t.id, _v(t), user=u, db_session=s), code)
        limit(False)
        t = _do(TASK_RUNS, s, u, start_run(s, u, t))
        t = api.stop_draft_check(t.id, _v(t), user=u, db_session=s)
        limit()
        _refused(lambda: api.check_draft_claims(t.id, _v(t), user=u, db_session=s), code)
        _refused(lambda: api.repair_draft(t.id, api.RepairRequest(version=t.version, claims=[1]), user=u, db_session=s), code)
        assert _get(s, u, t).version == t.version
        monkeypatch.setenv("NORTPOLE_CLAIM_CHECK", "basic")  # no model is asked, so there is nothing to limit
        assert api.check_draft_claims(t.id, _v(t), user=u, db_session=s).state is TaskState.REWORKING


def test_waiting_work_stops_when_the_limit_is_reached_first(owner, provider, limit) -> None:  # type: ignore[no-untyped-def]  # noqa: F811
    with get_session_with_current_tenant() as s:
        u, t = _planned(s, owner)
        limit()
        t = _do(PLAN_RUNS, s, u, t)
        assert (t.state, t.plan_error, provider.calls) == (TaskState.PLAN_FAILED, OVER, [])
        limit(False)
        t = api.revise_plan(t.id, api.Revise(version=t.version, note=""), user=u, db_session=s)
        t = _accept(s, u, _do(PLAN_RUNS, s, u, start_plan(s, u, t)))
        limit()
        t = _do(TASK_RUNS, s, u, t)
        assert (t.state, t.run_error, provider.calls) == (TaskState.RUN_FAILED, OVER, ["plan"])
        # Also when it is reached between two steps of one run.
        limit(False)
        t = start_run(s, u, t)
        provider.calls.clear()
        with patch.object(execution, "filter_relevant", side_effect=lambda *a: limit() or a[-1]):
            t = _do(TASK_RUNS, s, u, t)
        assert (t.state, t.run_error, provider.calls) == (TaskState.RUN_FAILED, OVER, [])


def test_the_plan_of_a_pack_agent_stops_at_a_limit_too(owner, provider, limit) -> None:  # type: ignore[no-untyped-def]  # noqa: F811
    agent = AgentRun("p", "1.0.0", "a", "Agent", "Search first.", (), 2, ())
    limit()
    with get_session_with_current_tenant() as s:
        _refused(lambda: planner.draft_agent_plan(s, s.get(User, owner), "t", "r", "", agent), NortPoleErrorCode.RATE_LIMITED)
    assert provider.calls == []


def test_a_check_and_a_rewrite_leave_the_draft_and_give_the_reason(owner, provider, limit) -> None:  # type: ignore[no-untyped-def]  # noqa: F811
    with get_session_with_current_tenant() as s:
        u, t = _drafted(s, owner)
        provider.calls.clear()
        limit()
        t = _do(CHECK_RUNS, s, u, t)
        assert t.state is TaskState.DRAFT_READY and t.draft_check["error"] == OVER and t.draft_text == TEXT
        assert {c["check"]["result"] for c in t.draft_claims} <= {"not_checked", "not_supported"}  # code still compares figures
        limit(False)
        t = api.repair_draft(t.id, api.RepairRequest(version=t.version, claims=[1]), user=u, db_session=s)
        limit()
        t = _do(CHECK_RUNS, s, u, t)
        assert t.state is TaskState.DRAFT_READY and t.draft_check["repair"] == {"status": "failed", "message": OVER}
        assert t.draft_text == TEXT and provider.calls == []


def test_an_evaluation_is_counted_and_a_limit_does_not_replace_its_result(signer, evaluator, provider, counted, limit) -> None:  # type: ignore[no-untyped-def]  # noqa: F811
    from nortpole.work.packs import api as packs

    provider.draft = "Within 30 days [1]."
    with get_session_with_current_tenant() as s:
        admin = s.get(User, evaluator)
        _evaluation(s, *signer, admin)
        EVALUATION_RUNS.execute(EVALUATION_RUNS.claim(), lambda: False)
        assert _eval_view(s, admin).evaluations[0].passed and counted(evaluator) == len(provider.calls) == 2
        packs.evaluate_version(PACK_ID, "1.0.0", user=admin, db_session=s)
        s.commit()
        limit()
        EVALUATION_RUNS.execute(EVALUATION_RUNS.claim(), lambda: False)
        v = _eval_view(s, admin)
        assert v.evaluations[0].passed and v.evaluation_runs[0].error == OVER and len(provider.calls) == 2
        _refused(lambda: packs.evaluate_version(PACK_ID, "1.0.0", user=admin, db_session=s), NortPoleErrorCode.RATE_LIMITED)


def _again(s, admin):  # type: ignore[no-untyped-def]
    from nortpole.work.packs import api as packs

    packs.evaluate_version(PACK_ID, "1.0.0", user=admin, db_session=s)
    s.commit()
    EVALUATION_RUNS.execute(EVALUATION_RUNS.claim(), lambda: False)
    return _eval_view(s, admin)


@pytest.mark.parametrize("after", [1, 2])
def test_a_real_failure_counts_although_a_limit_is_reached(signer, evaluator, provider, limit, after) -> None:  # type: ignore[no-untyped-def]  # noqa: F811
    """`after` calls of two: the limit stops the second case, or comes after the last one."""
    provider.draft = "Within 30 days [1]."
    with get_session_with_current_tenant() as s:
        admin = s.get(User, evaluator)
        _evaluation(s, *signer, admin)
        EVALUATION_RUNS.execute(EVALUATION_RUNS.claim(), lambda: False)
        assert _eval_view(s, admin).evaluations[0].passed
        provider.draft = "Within 90 days [1]."
        provider.calls.clear()
        provider.after = lambda: limit() if len(provider.calls) == after else None
        v = _again(s, admin)
        assert not v.evaluations[0].passed and v.evaluation_runs == [] and len(provider.calls) == after
        assert ["Not run" in d["reason"] for d in s.query(NortPolePackEvaluation).filter_by(pack_id=PACK_ID).one().details] == [False, after == 1]


def test_a_limit_that_stops_only_the_claim_check_of_a_case_keeps_the_result(signer, evaluator, provider, limit) -> None:  # type: ignore[no-untyped-def]  # noqa: F811
    provider.draft = "Within 30 days [1]."
    with get_session_with_current_tenant() as s:
        admin = s.get(User, evaluator)
        case = {**_case("How many days?", "30 days", ["Due within 30 days."]), "check": "flagged"}
        _install_active(s, *signer, "1.0.0", evaluation_cases=[case])
        assert _again(s, admin).evaluations[0].passed
        provider.calls.clear()
        provider.after = lambda: limit()
        v = _again(s, admin)
        assert v.evaluations[0].passed and v.evaluation_runs[0].error == OVER and provider.calls == ["draft"]


def test_waiting_work_does_not_start_once_the_signer_is_revoked(owner, provider, signer) -> None:  # type: ignore[no-untyped-def]  # noqa: F811
    """The pack's requirements are checked at the click and again when the job starts: it may have waited."""
    key, key_id = signer

    def trust(on: bool) -> None:
        with get_session_with_current_tenant() as other:
            other.get(NortPolePackSigner, key_id).revoked = not on
            other.commit()

    with get_session_with_current_tenant() as s:
        _install_active(s, key, key_id, "1.0.0")
        u = s.get(User, owner)
        t = api.create_draft(api.TaskDraft(title="Receipts", request="When?"), user=u, db_session=s)
        row = s.get(NortPoleTask, t.id)
        row.pack_id, row.pack_version, row.pack_template = PACK_ID, "1.0.0", "receipt-rules"
        s.commit()

        def refused(kind, t):  # type: ignore[no-untyped-def]
            provider.calls.clear()
            s.commit()
            trust(False)
            t = _do(kind, s, u, t)
            trust(True)
            assert provider.calls == []
            return t

        t = refused(PLAN_RUNS, start_plan(s, u, t))
        assert t.state is TaskState.PLAN_FAILED and "no longer trusted" in t.plan_error
        t = api.revise_plan(t.id, api.Revise(version=t.version, note=""), user=u, db_session=s)
        t = refused(TASK_RUNS, _accept(s, u, _do(PLAN_RUNS, s, u, start_plan(s, u, t))))
        assert t.state is TaskState.RUN_FAILED and "no longer trusted" in t.run_error
        t = refused(CHECK_RUNS, _do(TASK_RUNS, s, u, start_run(s, u, t)))
        assert t.state is TaskState.DRAFT_READY and "no longer trusted" in t.draft_check["error"]
