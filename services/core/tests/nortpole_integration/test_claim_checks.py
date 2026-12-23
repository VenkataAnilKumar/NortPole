"""The claim check of a draft, on the real database. The model is stubbed; its answers are written in each test."""

import json
import re
import uuid
from unittest.mock import patch

import pytest
from sqlalchemy import select, text

from nortpole.db.engine.sql_engine import get_session_with_current_tenant
from nortpole.db.enums import AccessType, Permission
from nortpole.db.models import (
    Connector,
    ConnectorCredentialPair,
    Credential,
    Document,
    DocumentByConnectorCredentialPair,
    User,
    User__UserGroup,
    UserGroup,
    UserGroup__CCPairDataAccess,
)
from nortpole.error_handling.error_codes import NortPoleErrorCode
from nortpole.error_handling.exceptions import NortPoleError
from nortpole.governance.route_policy.audit import NortPoleAuditEvent
from nortpole.work.run_queue import Job
from nortpole.work.tasks import api, checker, execution
from nortpole.work.tasks.drafter import DraftResult
from nortpole.work.tasks.evidence import Evidence
from nortpole.work.tasks.execution import CHECK_RUNS, TASK_RUNS
from nortpole.work.tasks.models import NortPoleTask
from nortpole.work.tasks.planner import PlanResult
from nortpole.work.tasks.states import TaskState
from tests.nortpole_integration._runs import plan_to_end, start_run
from tests.nortpole_integration.test_group_access import _doc, _source
from tests.nortpole_integration.test_tasks_flow import _up

pytestmark = pytest.mark.skipif(not _up(), reason="needs Postgres with the task table")
EV = [Evidence(n=1, doc_id="d1", title="Policy", link=None, passage="Receipts are due within 30 days of the trip. Late ones need a note."),
      Evidence(n=2, doc_id="d2", title="Notice", link=None, passage="UPDATE: receipts are now due within 90 days of the trip.")]
TEXT = "Receipts are due within 30 days [1]. Late ones are refused [1]. They are due within 90 days [2]."
CONFLICT = {"a": 1, "quote_a": "due within 30 days", "b": 2, "quote_b": "due within 90 days"}
ANSWERS = {"30 days": ("supported", "Receipts are due within 30 days"), "refused": ("contradicted", "Late ones need a note"),
           "90 days": ("supported", "receipts are now due within 90 days")}


class Model:
    def __init__(self) -> None:
        self.calls: list[str] = []
        self.before = lambda n: None

    def ask(self, system: str, prompt: str, max_tokens: int) -> str:
        self.calls.append(prompt)
        self.before(len(self.calls))
        if system == checker.SOURCES_PROMPT:
            return json.dumps({"pairs": [{**CONFLICT, "a": "A", "b": "B", "both_true": "no"}]})
        rows = []
        for n, said in re.findall(r"^Statement (\d+): (.*)$", prompt, re.MULTILINE):
            result, quote = next((v for k, v in ANSWERS.items() if k in said), ("not_supported", ""))
            rows.append({"statement": int(n), "quote": quote, "result": result})
        return json.dumps({"results": rows})


@pytest.fixture()
def owner():  # type: ignore[no-untyped-def]
    with get_session_with_current_tenant() as s:
        u = User(id=uuid.uuid4(), email=f"cc-{uuid.uuid4().hex[:8]}@example.com", hashed_password="x", is_active=True,
                 is_verified=True, effective_permissions=[Permission.BASIC_ACCESS.value])
        s.add(u)
        s.commit()
        uid = u.id
    yield uid
    with get_session_with_current_tenant() as s:
        s.query(NortPoleTask).filter_by(owner_id=uid).delete()
        s.query(User).filter_by(id=uid).delete()
        s.commit()


@pytest.fixture()
def withheld():  # type: ignore[no-untyped-def]
    with patch.object(api, "_withheld_count", return_value=0) as count:
        yield count


@pytest.fixture(autouse=True)
def model(withheld, monkeypatch):  # type: ignore[no-untyped-def]  # noqa: ARG001
    monkeypatch.delenv("NORTPOLE_CLAIM_CHECK", raising=False)
    m = Model()
    with patch.object(checker, "open_model", return_value=(m, "local", "stub-model")), \
         patch.object(execution, "gather_evidence", return_value=EV), \
         patch.object(execution, "filter_relevant", side_effect=lambda *a: a[-1]), \
         patch.object(execution, "draft_answer", return_value=DraftResult(TEXT, [1, 2], 0, "local")):
        yield m


def _v(t):  # type: ignore[no-untyped-def]
    return api.VersionOnly(version=t.version)


def _written(s, uid, rules=None):  # type: ignore[no-untyped-def]
    """A task whose draft is written and waits for its check."""
    u = s.get(User, uid)
    t = api.create_draft(api.TaskDraft(title="Receipts", request="When?"), user=u, db_session=s)
    if rules:
        s.get(NortPoleTask, t.id).review_rules = rules
        s.commit()
    with patch.object(api, "draft_plan", return_value=PlanResult(["Find", "Draft"], "local")):
        t = plan_to_end(s, u, t)
    t = start_run(s, u, api.accept_plan(t.id, _v(t), user=u, db_session=s))
    TASK_RUNS.execute(Job(t.id, t.version), lambda: False)
    return u, _get(s, u, t)


def _get(s, u, t):  # type: ignore[no-untyped-def]
    s.commit()
    s.expire_all()
    t = api.get_task(t.id, user=u, db_session=s)
    s.commit()
    return t


def _check(s, u, t):  # type: ignore[no-untyped-def]
    CHECK_RUNS.execute(Job(t.id, t.version), lambda: False)
    return _get(s, u, t)


def _results(t):  # type: ignore[no-untyped-def]
    return [c["check"]["result"] for c in t.draft_claims if "check" in c]


def _refused(fn, code=NortPoleErrorCode.CONFLICT):  # type: ignore[no-untyped-def]
    with pytest.raises(NortPoleError) as e:
        fn()
    assert e.value.error_code is code
    return e.value.detail


def test_the_draft_can_be_read_but_not_changed_while_it_is_checked(owner) -> None:  # type: ignore[no-untyped-def]
    with get_session_with_current_tenant() as s:
        u, t = _written(s, owner)
        assert t.state is TaskState.REWORKING and t.draft_text == TEXT and _results(t) == ["not_checked"] * 3
        _refused(lambda: api.edit_ready_draft(t.id, api.DraftEdit(version=t.version, text="x [1]."), user=u, db_session=s))
        _refused(lambda: api.decide_claim(t.id, 1, api.ClaimDecision(version=t.version, decision="remove"), user=u, db_session=s))
        _refused(lambda: api.approve_draft(t.id, api.Approve(version=t.version, draft_hash=t.draft_hash), user=u, db_session=s))


def test_the_check_gives_each_claim_its_result_and_shows_where_sources_disagree(owner, model) -> None:  # type: ignore[no-untyped-def]
    with get_session_with_current_tenant() as s:
        u, t = _written(s, owner)
        assert CHECK_RUNS.claim() == Job(t.id, t.version), "a written draft is a waiting check"
        t = _check(s, u, t)
        assert t.state is TaskState.DRAFT_READY and _results(t) == ["supported", "contradicted", "supported"]
        assert t.draft_claims[1]["check"]["quote"] == "Late ones need a note" and t.draft_claims[1]["check"]["source"] == 1
        assert t.draft_check["conflicts"] == [CONFLICT] and t.draft_check["corrections"] == [2]
        assert (t.draft_check["model"], t.draft_check["route"], t.draft_check["error"]) == ("stub-model", "local", None)
        assert "results" not in t.draft_check
        assert len(model.calls) == 3, "the sources once, and the claims of each source once"
        # Results only warn: the draft can be approved, and the audit log says what was on the screen.
        t = api.approve_draft(t.id, api.Approve(version=t.version, draft_hash=t.draft_hash), user=u, db_session=s)
        assert t.state is TaskState.APPROVED
        event = s.scalars(select(NortPoleAuditEvent).where(NortPoleAuditEvent.resource_id == str(t.id), NortPoleAuditEvent.action == "task.approve")
                          .order_by(NortPoleAuditEvent.id.desc())).first()
        assert event.details["claims"] == {"contradicted": 1, "source_conflicts": 1, "supported": 2}


def test_an_edit_clears_only_the_result_of_the_changed_sentence_and_it_can_be_checked_again(owner, model) -> None:  # type: ignore[no-untyped-def]
    with get_session_with_current_tenant() as s:
        u, t = _written(s, owner)
        t = _check(s, u, t)
        _refused(lambda: api.check_draft_claims(t.id, _v(t), user=u, db_session=s))  # nothing left to check
        t = api.edit_ready_draft(t.id, api.DraftEdit(version=t.version, text=TEXT.replace("Late ones are refused", "Late ones are always refused")), user=u, db_session=s)
        assert _results(t) == ["supported", "not_checked", "supported"]
        model.calls.clear()
        t = api.check_draft_claims(t.id, _v(t), user=u, db_session=s)
        assert t.state is TaskState.REWORKING and _results(t) == ["supported", "not_checked", "supported"]
        t = _check(s, u, t)
        assert _results(t) == ["supported", "contradicted", "supported"]
        assert len(model.calls) == 1 and "always refused" in model.calls[0] and "30 days [" not in model.calls[0]


@pytest.mark.parametrize("error", [RuntimeError("down"), NortPoleError(NortPoleErrorCode.POLICY_BLOCKED, "This route is blocked.")])
def test_a_check_that_cannot_run_leaves_the_draft_with_its_owner_and_nothing_shown_as_supported(owner, error) -> None:  # type: ignore[no-untyped-def]
    with get_session_with_current_tenant() as s, patch.object(checker, "open_model", side_effect=error):
        u, t = _written(s, owner)
        t = _check(s, u, t)
        assert t.state is TaskState.DRAFT_READY and t.draft_text == TEXT and _results(t) == ["not_checked"] * 3
        assert t.draft_check["error"] == ("This route is blocked." if isinstance(error, NortPoleError) else CHECK_RUNS.crashed)


def test_stopping_the_check_keeps_what_was_found_and_drops_what_comes_later(owner, model) -> None:  # type: ignore[no-untyped-def]
    def stop(n: int) -> None:
        if n == 3:  # the sources and the first claims are done
            with get_session_with_current_tenant() as other:
                row = other.get(NortPoleTask, t.id)
                api.stop_draft_check(row.id, api.VersionOnly(version=row.version), user=other.get(User, owner), db_session=other)

    with get_session_with_current_tenant() as s:
        u, t = _written(s, owner)
        model.before = stop
        t = _check(s, u, t)
        assert t.state is TaskState.DRAFT_READY and _results(t) == ["supported", "contradicted", "not_checked"]
        assert t.draft_check["conflicts"] == [CONFLICT]


def test_a_check_whose_server_died_gives_the_draft_back(owner) -> None:  # type: ignore[no-untyped-def]
    with get_session_with_current_tenant() as s:
        u, t = _written(s, owner)
        s.execute(text("update nortpole_task set run_heartbeat_at = now() - interval '1 hour' where id = :i"), {"i": t.id})
        s.commit()
        assert CHECK_RUNS.recover() == 1
        t = _get(s, u, t)
        assert t.state is TaskState.DRAFT_READY and t.draft_text == TEXT and t.draft_check["error"] == CHECK_RUNS.interrupted


def test_nothing_is_sent_or_shown_once_the_owner_lost_a_source(owner, model, withheld) -> None:  # type: ignore[no-untyped-def]
    with get_session_with_current_tenant() as s:
        u, t = _written(s, owner)
        withheld.return_value = 1
        t = _check(s, u, t)
        assert model.calls == [] and t.withheld and t.draft_check is None and t.draft_claims is None
        withheld.return_value = 0
        t = _get(s, u, t)
        t = _check(s, u, api.check_draft_claims(t.id, _v(t), user=u, db_session=s))
        assert t.draft_check["conflicts"]
        withheld.return_value = 1
        t = _get(s, u, t)
        assert t.draft_check is None, "the quotes are words from the sources"
        _refused(lambda: api.check_draft_claims(t.id, _v(t), user=u, db_session=s), NortPoleErrorCode.INSUFFICIENT_PERMISSIONS)


def test_a_pack_can_require_the_check_and_the_owner_can_keep_a_claim_with_a_reason(owner) -> None:  # type: ignore[no-untyped-def]
    rule = [{"kind": "claims_checked", "value": None, "severity": "block", "message": "Every claim is checked."}]
    with get_session_with_current_tenant() as s:
        u, t = _written(s, owner, rule)
        t = _check(s, u, t)
        assert not t.rule_results[0]["passed"]
        approve = lambda: api.approve_draft(t.id, api.Approve(version=t.version, draft_hash=t.draft_hash), user=u, db_session=s)  # noqa: E731
        assert "Every claim is checked" in _refused(approve)

        def decide(i, decision, reason=""):  # type: ignore[no-untyped-def]
            return api.decide_claim(t.id, i, api.ClaimDecision(version=t.version, decision=decision, reason=reason), user=u, db_session=s)

        _refused(lambda: decide(1, "keep"), NortPoleErrorCode.INVALID_INPUT)  # no reason given
        _refused(lambda: decide(0, "keep", "fine"), NortPoleErrorCode.INVALID_INPUT)  # the check confirmed it
        t, before = decide(1, "keep", "Agreed with\n finance"), t.draft_hash
        assert t.rule_results[0]["passed"] and t.draft_hash != before, "the reason is part of what is approved"
        t = api.edit_ready_draft(t.id, api.DraftEdit(version=t.version, text=TEXT + " More [2]."), user=u, db_session=s)
        assert t.draft_claims[1]["reason"] == "Agreed with finance" and not t.rule_results[0]["passed"], "the new sentence is not checked"
        t = decide(3, "remove")
        t = approve()
        with patch.object(api, "recheck_sources") as access:
            access.return_value.withheld = 0
            out = api.export_draft(t.id, _v(t), user=u, db_session=s).markdown
        assert "Late ones are refused [1]. _(kept by the reviewer: Agreed with finance)_" in out and "More" not in out


def test_removing_the_only_sentence_of_a_source_takes_it_off_the_list(owner) -> None:  # type: ignore[no-untyped-def]
    with get_session_with_current_tenant() as s, patch.dict(ANSWERS, {"90 days": ("not_supported", "")}):
        u, t = _written(s, owner)
        t = _check(s, u, t)
        t = api.decide_claim(t.id, 2, api.ClaimDecision(version=t.version, decision="remove"), user=u, db_session=s)
        assert [x["cited"] for x in t.draft_sources] == [True, False]


def test_the_off_switch_and_a_draft_without_a_source_skip_the_check(owner, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    with get_session_with_current_tenant() as s:
        monkeypatch.setenv("NORTPOLE_CLAIM_CHECK", "off")
        u, t = _written(s, owner)
        assert t.state is TaskState.DRAFT_READY and t.draft_check is None and _results(t) == ["not_checked"] * 3
        assert "turned off" in _refused(lambda: api.check_draft_claims(t.id, _v(t), user=u, db_session=s))
        monkeypatch.delenv("NORTPOLE_CLAIM_CHECK")
        with patch.object(execution, "gather_evidence", return_value=[]):
            assert _written(s, owner)[1].state is TaskState.DRAFT_READY


def test_the_finished_notice_is_sent_once(owner) -> None:  # type: ignore[no-untyped-def]
    with get_session_with_current_tenant() as s, patch.object(api, "notify_scheduled_task_result") as notify:
        u, t = _written(s, owner)
        assert notify.call_count == 0, "the draft cannot be reviewed yet"
        t = _check(s, u, t)
        assert notify.call_count == 1
        t = api.edit_ready_draft(t.id, api.DraftEdit(version=t.version, text="New words [1]."), user=u, db_session=s)
        _check(s, u, api.check_draft_claims(t.id, _v(t), user=u, db_session=s))
        assert notify.call_count == 1


@pytest.fixture()
def closable(owner):  # type: ignore[no-untyped-def]
    """A real document that the owner can open through a group, and a way to take that access away."""
    run = uuid.uuid4().hex[:8]
    doc = f"left-{run}"
    with get_session_with_current_tenant() as s:
        g = UserGroup(name=f"left-{run}", is_up_to_date=True)
        s.add(g)
        s.flush()
        c, cr, cc = _source(s, f"left{run}", AccessType.PRIVATE)
        s.add_all([User__UserGroup(user_id=owner, user_group_id=g.id),
                   UserGroup__CCPairDataAccess(cc_pair_id=cc.id, user_group_id=g.id, access_type=AccessType.PRIVATE)])
        _doc(s, doc, c, cr)
        s.commit()
        gid, cid, crid, ccid = g.id, c.id, cr.id, cc.id

    def close() -> None:
        with get_session_with_current_tenant() as s:
            s.query(User__UserGroup).filter_by(user_group_id=gid).delete()
            s.commit()

    yield doc, close
    close()
    with get_session_with_current_tenant() as s:
        s.query(DocumentByConnectorCredentialPair).filter_by(id=doc).delete()
        s.query(Document).filter_by(id=doc).delete()
        s.query(UserGroup__CCPairDataAccess).filter_by(cc_pair_id=ccid).delete()
        s.query(ConnectorCredentialPair).filter_by(id=ccid).delete()
        s.query(Credential).filter_by(id=crid).delete()
        s.query(Connector).filter_by(id=cid).delete()
        s.query(UserGroup).filter_by(id=gid).delete()
        s.commit()


def _planted(doc):  # type: ignore[no-untyped-def]
    """The search finds the policy and a planted update, and the relevance check keeps only the update."""
    found = [Evidence(1, doc, "Policy", None, EV[0].passage), Evidence(2, "d2", "Notice", None, EV[1].passage)]
    kept = [Evidence(1, "d2", "Notice", None, EV[1].passage)]
    return patch.multiple(execution, gather_evidence=lambda *a: found, filter_relevant=lambda *a: kept,
                          draft_answer=lambda *a: DraftResult("They are due within 90 days [1].", [1], 0, "local"))


FLIPPED = {"a": 1, "quote_a": "due within 90 days", "b": 2, "quote_b": "due within 30 days"}


def test_a_passage_the_relevance_check_left_out_is_still_compared(owner, model, closable) -> None:  # type: ignore[no-untyped-def]
    with get_session_with_current_tenant() as s, _planted(closable[0]), patch.dict(CONFLICT, FLIPPED):
        u, t = _written(s, owner)
        assert [x["doc_id"] for x in t.draft_sources] == ["d2"], "the draft is not written from it"
        assert [(x["n"], x["title"]) for x in t.draft_check["left_out"]] == [(2, "Policy")]
        t = _check(s, u, t)
        assert t.draft_check["conflicts"] == [FLIPPED] and t.draft_check["compared"] == "yes"
        with pytest.raises(NortPoleError):  # and nobody can cite it
            api.edit_ready_draft(t.id, api.DraftEdit(version=t.version, text="Due within 30 days [2]."), user=u, db_session=s)


def test_losing_a_left_out_passage_hides_its_words_and_not_the_draft(owner, closable) -> None:  # type: ignore[no-untyped-def]
    doc, close = closable
    with get_session_with_current_tenant() as s, _planted(doc), patch.dict(CONFLICT, FLIPPED):
        u, t = _written(s, owner)
        t = _check(s, u, t)
        assert t.draft_check["conflicts"]
        close()
        t = _get(s, u, t)
        assert t.draft_text and not t.withheld
        assert (t.draft_check["left_out"], t.draft_check["conflicts"]) == ([], []) and "30 days" not in t.model_dump_json()


def test_a_left_out_passage_that_was_lost_is_not_sent_to_the_model(owner, model, closable) -> None:  # type: ignore[no-untyped-def]
    doc, close = closable
    with get_session_with_current_tenant() as s, _planted(doc):
        u, t = _written(s, owner)
        close()
        t = _check(s, u, t)
        assert t.state is TaskState.DRAFT_READY and t.draft_check["compared"] == "one_source"
        assert model.calls and not any("30 days" in c for c in model.calls)
        assert s.get(NortPoleTask, t.id).draft_check["left_out"] == []
