"""Sending sentences of a draft back, on the real database. The model is stubbed."""

import json
import re
from unittest.mock import patch

import pytest

from nortpole.db.engine.sql_engine import get_session_with_current_tenant
from nortpole.error_handling.error_codes import NortPoleErrorCode
from nortpole.error_handling.exceptions import NortPoleError
from nortpole.work.run_queue import Job
from nortpole.work.tasks import api, checker, execution, repair
from nortpole.work.tasks.execution import CHECK_RUNS
from nortpole.work.tasks.models import NortPoleTask
from nortpole.work.tasks.states import TaskState
from tests.nortpole_integration import test_claim_checks
from tests.nortpole_integration.test_claim_checks import TEXT, Model, _check, _get, _refused, _results, _up, _v, _written, owner, withheld  # noqa: F401
from tests.nortpole_integration.test_claim_checks import model as checker_model  # noqa: F401

pytestmark = pytest.mark.skipif(not _up(), reason="needs Postgres with the task table")
BAD, GOOD = "Late ones are refused [1].", "Late ones need a note [1]."
FIXED = TEXT.replace(BAD, GOOD)


class Both(Model):
    """The checker's stub, which also rewrites. `new` maps words of a sentence to its new text; an empty text removes it."""

    def __init__(self) -> None:
        super().__init__()
        self.new = {"refused": GOOD}
        self.repairs: list[str] = []

    def ask(self, system: str, prompt: str, max_tokens: int) -> str:
        if system != repair.REPAIR_PROMPT:
            return super().ask(system, prompt, max_tokens)
        self.repairs.append(prompt)
        self.before(len(self.repairs))
        rows = []
        for n, said in re.findall(r"^Sentence (\d+): (.*)$", prompt, re.MULTILINE):
            text = next((v for k, v in self.new.items() if k in said), None)
            if text is not None:
                rows.append({"sentence": int(n), "action": "rewrite" if text else "remove", "text": text})
        return json.dumps({"sentences": rows})


@pytest.fixture(autouse=True)
def model(checker_model, monkeypatch):  # type: ignore[no-untyped-def]  # noqa: ARG001, F811
    monkeypatch.delenv("NORTPOLE_DRAFT_REPAIR", raising=False)
    m = Both()
    with patch.object(checker, "open_model", return_value=(m, "local", "stub-model")), \
         patch.dict(test_claim_checks.ANSWERS, {"need a note": ("supported", "Late ones need a note")}):
        yield m


def _ready(s, uid):  # type: ignore[no-untyped-def]
    u, t = _written(s, uid)
    t = _check(s, u, t)
    assert t.state is TaskState.DRAFT_READY and _results(t) == ["supported", "contradicted", "supported"]
    return u, t


def _send(s, u, t, claims=(1,), note=""):  # type: ignore[no-untyped-def]
    t = api.repair_draft(t.id, api.RepairRequest(version=t.version, claims=list(claims), note=note), user=u, db_session=s)
    s.commit()
    return t


def test_one_sentence_is_rewritten_checked_and_saved_as_a_version(owner, model) -> None:  # type: ignore[no-untyped-def]  # noqa: F811
    with get_session_with_current_tenant() as s:
        u, t = _ready(s, owner)
        before = t
        t = _send(s, u, t, note="Say what they need")
        assert (t.state, t.draft_text, t.draft_check["repair"]["status"]) == (TaskState.REWORKING, TEXT, "waiting")
        checks = len(model.calls)
        t = _check(s, u, t)
        assert (t.state, t.draft_text, t.draft_version) == (TaskState.DRAFT_READY, FIXED, 2)
        assert _results(t) == ["supported"] * 3 and t.draft_hash != before.draft_hash
        assert len(model.calls) == checks + 1 and "Statement 2" not in model.calls[-1], "only the new sentence is checked"
        assert "Say what they need" in model.repairs[0]
        last = t.draft_versions[-1]
        assert (last["by"], last["text"], last["asked"]) == ("repair", FIXED, True)
        assert last["changes"] == [{"before": BAD, "after": GOOD}]
        assert t.draft_check["repair"] == {"status": "done", "same": 0}
        _refused(lambda: api.approve_draft(t.id, api.Approve(version=t.version, draft_hash=before.draft_hash), user=u, db_session=s))


def test_an_answer_that_is_not_usable_leaves_the_draft_and_says_so(owner, model) -> None:  # type: ignore[no-untyped-def]  # noqa: F811
    model.new = {"refused": "Late ones need a note [7]."}
    with get_session_with_current_tenant() as s:
        u, t = _ready(s, owner)
        old = t
        t = _check(s, u, _send(s, u, t))
        assert (t.draft_text, t.draft_hash, t.draft_version) == (TEXT, old.draft_hash, old.draft_version)
        assert t.draft_check["repair"] == {"status": "done", "same": 1}
        t = api.edit_ready_draft(t.id, api.DraftEdit(version=t.version, text=TEXT + " More [1]."), user=u, db_session=s)
        assert t.draft_check["repair"] is None, "that was about the text before the edit"
        assert _results(t)[:3] == ["supported", "contradicted", "supported"]


def test_a_repair_that_fails_leaves_the_draft_as_it_was(owner, model) -> None:  # type: ignore[no-untyped-def]  # noqa: F811
    def fail(_):  # type: ignore[no-untyped-def]
        raise TimeoutError("model")

    with get_session_with_current_tenant() as s:
        u, t = _ready(s, owner)
        old = t
        model.before = fail
        t = _check(s, u, _send(s, u, t))
        assert (t.state, t.draft_claims, t.draft_hash, t.draft_versions) == (TaskState.DRAFT_READY, old.draft_claims, old.draft_hash, old.draft_versions)
        assert t.draft_check["repair"] == {"status": "failed", "message": execution.REPAIR_FAILED} and t.draft_check["error"] is None


def test_a_failure_after_the_rewrite_saves_nothing_of_it(owner) -> None:  # type: ignore[no-untyped-def]  # noqa: F811
    with get_session_with_current_tenant() as s:
        u, t = _ready(s, owner)
        old = t
        t = _send(s, u, t)
        with patch.object(execution.checking, "run", side_effect=RuntimeError("crash")):
            t = _check(s, u, t)
        assert (t.draft_text, t.draft_versions, t.draft_check["repair"]["status"]) == (TEXT, old.draft_versions, "failed")


def test_stopping_drops_the_result(owner, model) -> None:  # type: ignore[no-untyped-def]  # noqa: F811
    with get_session_with_current_tenant() as s:
        u, t = _ready(s, owner)
        t = _send(s, u, t)

        def stop(_):  # type: ignore[no-untyped-def]
            with get_session_with_current_tenant() as other:
                api.stop_draft_check(t.id, _v(t), user=other.get(type(u), owner), db_session=other)

        model.before = stop
        t = _check(s, u, t)
        assert (t.state, t.draft_text, t.draft_check["repair"]) == (TaskState.DRAFT_READY, TEXT, {"status": "stopped"})
        # Asking for a check afterwards is not a repair.
        model.before = lambda n: None
        t = api.edit_ready_draft(t.id, api.DraftEdit(version=t.version, text=TEXT + " One more [1]."), user=u, db_session=s)
        s.commit()
        sent = len(model.repairs)
        t = _check(s, u, api.check_draft_claims(t.id, _v(t), user=u, db_session=s))
        assert len(model.repairs) == sent and t.draft_text.endswith("One more [1].") and t.draft_check["repair"] is None


def test_a_dead_server_leaves_the_draft_and_the_request_is_told_as_failed(owner) -> None:  # type: ignore[no-untyped-def]  # noqa: F811
    with get_session_with_current_tenant() as s:
        u, t = _ready(s, owner)
        t = _send(s, u, t)
        CHECK_RUNS.interrupt(Job(t.id, t.version))
        t = _get(s, u, t)
        assert (t.state, t.draft_text, t.draft_check["repair"]["status"]) == (TaskState.DRAFT_READY, TEXT, "failed")


def test_what_cannot_be_sent(owner, monkeypatch, withheld) -> None:  # type: ignore[no-untyped-def]  # noqa: F811
    with get_session_with_current_tenant() as s:
        u, t = _ready(s, owner)
        _refused(lambda: _send(s, u, t, [9]), NortPoleErrorCode.INVALID_INPUT)
        with pytest.raises(ValueError):
            api.RepairRequest(version=1, claims=[])
        with pytest.raises(ValueError):
            api.RepairRequest(version=1, claims=list(range(repair.MAX_SENTENCES + 1)))
        monkeypatch.setenv("NORTPOLE_DRAFT_REPAIR", "false")
        _refused(lambda: _send(s, u, t))
        monkeypatch.delenv("NORTPOLE_DRAFT_REPAIR")
        withheld.return_value = 1
        _refused(lambda: _send(s, u, t), NortPoleErrorCode.INSUFFICIENT_PERMISSIONS)
        _refused(lambda: api.restore_draft_version(t.id, api.Restore(version=t.version, draft_version=1), user=u, db_session=s),
                 NortPoleErrorCode.INSUFFICIENT_PERMISSIONS)


def test_nothing_is_sent_when_access_is_lost_while_it_waits(owner, model, withheld) -> None:  # type: ignore[no-untyped-def]  # noqa: F811
    with get_session_with_current_tenant() as s:
        u, t = _ready(s, owner)
        t = _send(s, u, t)
        withheld.return_value = 1
        CHECK_RUNS.execute(Job(t.id, t.version), lambda: False)
        withheld.return_value = 0
        t = _get(s, u, t)
        assert model.repairs == [] and (t.draft_text, t.draft_check["repair"]["status"]) == (TEXT, "failed")


def test_of_two_changes_at_the_same_time_only_the_first_counts(owner) -> None:  # type: ignore[no-untyped-def]  # noqa: F811
    with get_session_with_current_tenant() as s:
        u, t = _ready(s, owner)
        sent = _send(s, u, t)
        for other in (
            lambda: _send(s, u, t),
            lambda: api.edit_ready_draft(t.id, api.DraftEdit(version=t.version, text="Mine [1]."), user=u, db_session=s),
            lambda: api.edit_ready_draft(t.id, api.DraftEdit(version=sent.version, text="Mine [1]."), user=u, db_session=s),
            lambda: api.approve_draft(t.id, api.Approve(version=t.version, draft_hash=t.draft_hash), user=u, db_session=s),
            lambda: api.approve_draft(t.id, api.Approve(version=sent.version, draft_hash=t.draft_hash), user=u, db_session=s),
            lambda: api.restore_draft_version(t.id, api.Restore(version=sent.version, draft_version=1), user=u, db_session=s),
        ):
            _refused(other)
        # The other way round: the edit came first.
        t = _check(s, u, sent)
        api.edit_ready_draft(t.id, api.DraftEdit(version=t.version, text="Mine [1]."), user=u, db_session=s)
        _refused(lambda: _send(s, u, t))


def test_going_back_brings_the_exact_draft_with_its_decisions_and_results(owner) -> None:  # type: ignore[no-untyped-def]  # noqa: F811
    with get_session_with_current_tenant() as s:
        u, t = _ready(s, owner)
        # The owner removed a sentence first: that text is in no version yet.
        t = api.decide_claim(t.id, 2, api.ClaimDecision(version=t.version, decision="keep", reason="It is new"), user=u, db_session=s) \
            if t.draft_claims[2]["check"]["result"] != "supported" else t
        t = api.decide_claim(t.id, 1, api.ClaimDecision(version=t.version, decision="remove"), user=u, db_session=s)
        cut = t.draft_text
        assert BAD not in cut
        t = api.decide_claim(t.id, 1, api.ClaimDecision(version=t.version, decision="keep", reason="I know"), user=u, db_session=s)
        s.commit()
        t = _check(s, u, _send(s, u, t))
        assert t.draft_text == FIXED
        t = api.restore_draft_version(t.id, api.Restore(version=t.version, draft_version=1), user=u, db_session=s)
        assert (t.draft_text, t.draft_version) == (TEXT, 3)
        assert (t.draft_versions[-1]["by"], t.draft_versions[-1]["restored"]) == ("restored", 1)
        assert _results(t) == ["supported", "contradicted", "supported"], "known results are not thrown away"
        assert t.draft_claims[1]["decision"] is None, "the decision was on a sentence that a repair replaced"
        _refused(lambda: api.restore_draft_version(t.id, api.Restore(version=t.version, draft_version=1), user=u, db_session=s))
        _refused(lambda: api.restore_draft_version(t.id, api.Restore(version=t.version, draft_version=9), user=u, db_session=s), NortPoleErrorCode.NOT_FOUND)


def test_a_draft_with_removed_sentences_is_kept_before_a_repair(owner) -> None:  # type: ignore[no-untyped-def]  # noqa: F811
    with get_session_with_current_tenant() as s:
        u, t = _written(s, owner)
        t = _check(s, u, t)
        t = api.edit_ready_draft(t.id, api.DraftEdit(version=t.version, text=TEXT + " Nobody said this."), user=u, db_session=s)
        t = api.decide_claim(t.id, 3, api.ClaimDecision(version=t.version, decision="remove"), user=u, db_session=s)
        s.commit()
        t = _check(s, u, _send(s, u, t))
        assert [(v["v"], v["by"], v["text"]) for v in t.draft_versions][-2:] == [(3, "owner", TEXT), (4, "repair", FIXED)]


def _auto(s, uid, rounds):  # type: ignore[no-untyped-def]
    u, t = _written(s, uid)
    with patch.object(execution, "auto_repair_for", return_value=rounds):
        return u, _check(s, u, t)


def test_automatic_rounds_are_off_unless_the_pack_asks(owner, model) -> None:  # type: ignore[no-untyped-def]  # noqa: F811
    with get_session_with_current_tenant() as s:
        _, t = _auto(s, owner, 0)
        assert model.repairs == [] and t.draft_text == TEXT


def test_an_automatic_round_fixes_what_the_check_found_and_stops(owner, model) -> None:  # type: ignore[no-untyped-def]  # noqa: F811
    with get_session_with_current_tenant() as s:
        _, t = _auto(s, owner, 2)
        assert (t.draft_text, len(model.repairs), t.draft_versions[-1]["asked"]) == (FIXED, 1, False)
        assert t.draft_versions[0]["text"] == TEXT, "what the model wrote first is still there"


def test_a_round_that_does_not_help_is_dropped(owner, model) -> None:  # type: ignore[no-untyped-def]  # noqa: F811
    model.new = {"refused": "Late ones are never refused [1]."}
    with get_session_with_current_tenant() as s:
        _, t = _auto(s, owner, 2)
        assert (t.draft_text, len(model.repairs), len(t.draft_versions)) == (TEXT, 1, 1)
        assert _results(t) == ["supported", "contradicted", "supported"]


def test_there_are_at_most_two_rounds(owner, model) -> None:  # type: ignore[no-untyped-def]  # noqa: F811
    model.new = {"a bit": "Late ones are refused a lot [1].", "refused": "Late ones are refused a bit [1]."}
    with get_session_with_current_tenant() as s, patch.object(repair, "open_points", side_effect=lambda *a: next(points)):
        # Each round counts the new draft first, then the old one, so the first value must be the lower one.
        points = iter([1, 2, 1, 2, 1, 2])
        _, t = _auto(s, owner, 9)
        assert len(model.repairs) == repair.MAX_ROUNDS
        assert t.draft_versions[-1]["changes"] == [{"before": BAD, "after": "Late ones are refused a lot [1]."}]


def test_an_automatic_round_that_fails_keeps_the_checked_draft(owner, model) -> None:  # type: ignore[no-untyped-def]  # noqa: F811
    def fail(_):  # type: ignore[no-untyped-def]
        if model.repairs:
            raise TimeoutError("model")

    model.before = fail
    with get_session_with_current_tenant() as s:
        _, t = _auto(s, owner, 2)
        assert (t.state, t.draft_text, t.draft_check["error"]) == (TaskState.DRAFT_READY, TEXT, None)
        assert _results(t) == ["supported", "contradicted", "supported"]


def test_the_route_policy_can_refuse(owner) -> None:  # type: ignore[no-untyped-def]  # noqa: F811
    with get_session_with_current_tenant() as s:
        u, t = _ready(s, owner)
        t = _send(s, u, t)
        with patch.object(checker, "open_model", side_effect=NortPoleError(NortPoleErrorCode.POLICY_BLOCKED, "Not on this route.")) as asked:
            t = _check(s, u, t)
        assert asked.call_args.args[2] == "task_repair"
        assert (t.draft_text, t.draft_check["repair"]) == (TEXT, {"status": "failed", "message": "Not on this route."})


def test_going_back_brings_back_a_sentence_that_was_removed(owner, model) -> None:  # type: ignore[no-untyped-def]  # noqa: F811
    model.new = {"Nobody": ""}
    with get_session_with_current_tenant() as s:
        u, t = _ready(s, owner)
        t = api.edit_ready_draft(t.id, api.DraftEdit(version=t.version, text=TEXT + " Nobody said this."), user=u, db_session=s)
        s.commit()
        t = _check(s, u, _send(s, u, t, [3]))
        assert (t.draft_text, t.draft_claims[3]["decision"]) == (TEXT, "remove")
        assert t.draft_versions[-1]["changes"] == [{"before": "Nobody said this.", "after": ""}]
        t = api.restore_draft_version(t.id, api.Restore(version=t.version, draft_version=2), user=u, db_session=s)
        assert t.draft_text.endswith("Nobody said this.") and t.draft_claims[3]["decision"] is None
