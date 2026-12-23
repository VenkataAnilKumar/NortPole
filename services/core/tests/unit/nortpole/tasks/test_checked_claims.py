"""What the claim check changes around a draft: decisions with a reason, the fingerprint, the pack rule and pack evaluation."""

import hashlib
import json
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from nortpole.error_handling.error_codes import NortPoleErrorCode
from nortpole.error_handling.exceptions import NortPoleError
from nortpole.work.packs import evaluation
from nortpole.work.packs.review_rules import evaluate
from nortpole.work.tasks import checker, checking
from nortpole.work.tasks.claims import carry_decisions, split_claims, visible_text
from nortpole.work.tasks.drafter import DraftResult
from nortpole.work.tasks.export import draft_fingerprint

SOURCES = [{"n": 1, "doc_id": "d1", "title": "T", "passage": "Receipts are due within 30 days."}]


def _kept(text: str, reason: str) -> list[dict]:
    claims = split_claims(text)
    claims[0].update(decision="keep", reason=reason)
    return claims


def test_the_reason_is_part_of_what_is_approved_and_old_approvals_still_match() -> None:
    text = "Due in a month [1]."
    assert draft_fingerprint(text, SOURCES, _kept(text, "a")) != draft_fingerprint(text, SOURCES, _kept(text, "b"))
    old = json.dumps({"text": text, "sources": [[1, "d1"]], "decisions": [[0, None]]}, sort_keys=True, separators=(",", ":"))
    assert draft_fingerprint(text, SOURCES, split_claims(text)) == hashlib.sha256(old.encode()).hexdigest()


def test_a_kept_claim_is_labelled_with_the_reason_only_in_the_export() -> None:
    claims = _kept("Due in a month [1].", "Agreed")
    assert visible_text(claims) == "Due in a month [1]."
    assert visible_text(claims, label_unsupported=True) == "Due in a month [1]. _(kept by the reviewer: Agreed)_"


def test_a_reason_stays_only_with_the_unchanged_sentence() -> None:
    old = _kept("Due in a month [1].", "Agreed")
    assert carry_decisions(split_claims("Due in a month [1]."), old)[0]["reason"] == "Agreed"
    assert carry_decisions(split_claims("Due in a year [1]."), old)[0]["decision"] is None


def test_the_pack_rule_counts_a_claim_without_a_result_as_not_checked() -> None:
    claims = split_claims("Due in 30 days [1]. A fact.")
    rule = [{"kind": "claims_checked", "severity": "block", "message": "m"}]
    assert not evaluate(rule, "", SOURCES, claims)[0]["passed"], "no result at all"
    record = checking.new_record()
    assert not evaluate(rule, "", SOURCES, checking.with_results(claims, SOURCES, record))[0]["passed"]
    record["results"] = {checker.claim_key(claims[0], SOURCES): {"result": "supported"}}
    assert evaluate(rule, "", SOURCES, checking.with_results(claims, SOURCES, record))[0]["passed"]


def test_a_blocked_route_still_leaves_the_figure_check(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.delenv("NORTPOLE_CLAIM_CHECK", raising=False)
    claims = split_claims("Due in 45 days [1]. Due in 30 days [1].")
    with patch.object(checker, "open_model", side_effect=NortPoleError(NortPoleErrorCode.POLICY_BLOCKED, "blocked")):
        record = checking.run(None, None, claims, SOURCES, None, lambda _: None)  # type: ignore[arg-type]
    assert record["error"] == "blocked"
    assert [checking.result_of(c, SOURCES, record)["result"] for c in claims] == ["not_supported", "not_checked"]


@pytest.mark.parametrize(("tries", "compared", "found"), [
    ([RuntimeError(), ([{"a": 1, "b": 2}], True)], "yes", 1),
    ([([{"a": 1, "b": 2}], False), ([], True)], "yes", 1),  # what the first try found stays
    ([([], False), RuntimeError()], "no", 0),
])
def test_the_comparison_of_sources_gets_one_more_try(monkeypatch, tries, compared, found) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.delenv("NORTPOLE_CLAIM_CHECK", raising=False)
    two = [*SOURCES, {**SOURCES[0], "n": 2}]
    with patch.object(checker, "open_model", return_value=(object(), "local", "m")), patch.object(checker, "compare_sources", side_effect=tries) as ask:
        record = checking.run(None, None, [], two, None, lambda _: None)  # type: ignore[arg-type]
    assert (record["compared"], len(record["conflicts"]), ask.call_count) == (compared, found, 2)


def test_without_a_model_a_second_check_is_offered_only_for_new_sentences(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.setenv("NORTPOLE_CLAIM_CHECK", "basic")
    claims = split_claims("Due in 30 days [1].")
    assert checking.missing(claims, SOURCES, None)
    record = checking.run(None, None, claims, SOURCES, None, lambda _: None)  # type: ignore[arg-type]
    assert not checking.missing(claims, SOURCES, record)
    assert checking.missing(split_claims("Due in 30 days, as before [1]."), SOURCES, record)


@pytest.mark.parametrize(("want", "result", "conflicts", "passed"), [
    ("clean", "supported", [], True), ("clean", "contradicted", [], False), ("clean", "supported", [{}], False),
    ("flagged", "supported", [{}], True), ("flagged", "not_supported", [], True), ("flagged", "supported", [], False),
    ("flagged", "not_checked", [], False), ("clean", "not_checked", [], False),
])
def test_a_pack_case_can_state_what_the_check_must_find(want, result, conflicts, passed) -> None:  # type: ignore[no-untyped-def]
    case = SimpleNamespace(question="q", expect="30 days", forbid=[], evidence=["Due in 30 days.", "Other."], check=want)

    def run(db, user, claims, sources, record, save):  # type: ignore[no-untyped-def]
        return {**checking.new_record(), "compared": "yes", "conflicts": conflicts,
                "results": {checker.claim_key(c, sources): {"result": result} for c in claims}}

    with patch.object(evaluation, "draft_answer", return_value=DraftResult("Due in 30 days [1].", [1], 0, "local")), \
         patch.object(checking, "run", side_effect=run):
        assert evaluation._run_case(None, None, case, "t").passed is passed  # type: ignore[arg-type]


LEFT = [{**SOURCES[0], "n": 2, "doc_id": "left-a"}, {**SOURCES[0], "n": 3, "doc_id": "left-b"}]


def _compared(monkeypatch, answers, sources=SOURCES, left=LEFT):  # type: ignore[no-untyped-def]
    monkeypatch.delenv("NORTPOLE_CLAIM_CHECK", raising=False)
    with patch.object(checker, "open_model", return_value=(object(), "local", "m")), patch.object(checker, "compare_sources", side_effect=answers) as ask:
        record = checking.run(None, None, [], sources, checking.new_record(left), lambda _: None)  # type: ignore[arg-type]
    return record, [c.args[2] and c.args[2]["n"] for c in ask.call_args_list]


def test_a_single_source_is_compared_with_what_was_left_out(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    assert checking.missing([], SOURCES, checking.new_record(LEFT)) and not checking.missing([], SOURCES, checking.new_record())
    record, asked = _compared(monkeypatch, [([{"a": 1, "b": 2}], True), ([], True)])
    assert (record["compared"], record["conflicts"], asked) == ("yes", [{"a": 1, "b": 2}], [2, 3])
    assert not checking.missing([], SOURCES, record)


def test_only_the_comparison_without_an_answer_is_tried_again(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    two = [SOURCES[0], {**SOURCES[0], "n": 9}]
    record, asked = _compared(monkeypatch, [([], True), RuntimeError(), ([], True), ([], True)], two)
    assert (record["compared"], asked) == ("yes", [None, 2, 3, 2])


def test_a_model_that_is_down_is_not_asked_about_every_passage(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    record, asked = _compared(monkeypatch, RuntimeError(), left=[{**LEFT[0], "n": n} for n in range(2, 7)])
    assert (record["compared"], len(asked)) == ("no", 2)


def test_a_left_out_passage_that_was_closed_takes_its_words_with_it() -> None:
    record = {**checking.new_record(LEFT), "corrections": [1, 2], "conflicts": [{"a": 1, "b": 2}, {"a": 3, "b": 1}]}
    seen = checking.without_closed(record, ["left-b"])
    assert seen and [s["n"] for s in seen["left_out"]] == [3]
    assert (seen["corrections"], seen["conflicts"]) == ([1], [{"a": 3, "b": 1}])
    assert checking.without_closed(record, ["left-a", "left-b"]) == record and checking.without_closed(None, []) is None
