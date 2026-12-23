"""Rewriting sentences: what holds whatever the model answers."""

import json

import pytest

from nortpole.work.tasks import checker, checking, repair
from nortpole.work.tasks.claims import KEEP, REMOVE, split_claims, visible_text

SOURCES = [
    {"n": 1, "title": "Travel policy", "passage": "Receipts are due within 30 days of the end of the trip. Late ones need a note."},
    {"n": 2, "title": "Approval rules", "passage": "Claims above 500 euro need approval from the finance lead."},
]
DRAFT = """# Receipts

Receipts are due within 45 days [1]. Late ones need a note [1].

- Claims above 500 euro need approval [2].
- Bonuses are paid in cash.

| Rule | Limit |
| --- | --- |
| Receipts | 45 days [1] |"""
WRONG, NOTE, APPROVAL, BONUS, ROW = 1, 2, 3, 4, 7


class Model:
    def __init__(self, *answers) -> None:  # type: ignore[no-untyped-def]
        self.answers, self.prompts = list(answers), []

    def ask(self, system: str, prompt: str, max_tokens: int) -> str:
        assert system == repair.REPAIR_PROMPT
        self.prompts.append(prompt)
        a = self.answers.pop(0) if self.answers else RuntimeError("no more answers")
        if isinstance(a, Exception):
            raise a
        return a if isinstance(a, str) else json.dumps({"sentences": a})


def _new(n: int, text: str) -> dict:
    return {"sentence": n, "action": "rewrite", "text": text}


def _rewrite(chosen, *answers, draft=DRAFT, record=None, note=""):  # type: ignore[no-untyped-def]
    model = Model(*answers)
    claims = split_claims(draft)
    return claims, repair.rewrite(model, claims, chosen, SOURCES, record, "When are receipts due?", note), model


def test_the_test_draft_is_split_as_the_tests_expect() -> None:
    texts = [c["text"] for c in split_claims(DRAFT)]
    assert [texts[i][:8] for i in (WRONG, NOTE, APPROVAL, BONUS, ROW)] == ["Receipts", "Late one", "Claims a", "Bonuses ", "| Receip"]


def test_only_the_chosen_sentence_changes_to_the_letter() -> None:
    claims, done, _ = _rewrite([WRONG], [_new(1, "Receipts are due within 30 days [1].")])
    assert visible_text(done.claims) == DRAFT.replace("within 45 days", "within 30 days")
    assert [c for c in done.claims if c["i"] != WRONG] == [c for c in claims if c["i"] != WRONG]
    assert done.changes == [{"before": "Receipts are due within 45 days [1].", "after": "Receipts are due within 30 days [1]."}]


def test_an_answer_about_other_sentences_is_ignored() -> None:
    _, done, _ = _rewrite([WRONG], [_new(2, "Late ones are fine [1]."), _new(0, "x [1]."), _new(1, "Receipts are due within 30 days [1]."),
                                     _new(1, "A second answer [1].")])
    assert visible_text(done.claims) == DRAFT.replace("within 45 days", "within 30 days")


def test_a_sentence_no_passage_covers_is_marked_as_removed() -> None:
    _, done, _ = _rewrite([BONUS], [{"sentence": 1, "action": "remove"}])
    assert done.claims[BONUS]["decision"] == REMOVE and "Bonuses" not in visible_text(done.claims)
    assert done.changes == [{"before": "Bonuses are paid in cash.", "after": ""}]


@pytest.mark.parametrize("text", [
    "Receipts are due within 30 days [3].",  # a source the run did not have
    "Receipts are due within 45 days [1].",  # nothing new
    "", "   ",
    "# Receipts are due",  # a heading needs no source
    "| Receipts | 30 days [1] |",
    "One [1]. Two [1]. Three [1]. Four [1].",
    "Receipts are due within 30 days " + "and so on " * 60 + "[1].",
])
def test_an_answer_that_cannot_stand_in_its_place_is_refused(text: str) -> None:
    claims, done, _ = _rewrite([WRONG], [_new(1, text)])
    assert (done.changed, done.same, done.claims) == (False, 1, claims)


def test_an_uncited_answer_needs_the_owners_decision() -> None:
    _, done, _ = _rewrite([WRONG], [_new(1, "Receipts are due soon.")])
    assert (done.claims[WRONG]["status"], done.claims[WRONG]["decision"]) == ("unsupported", None)


def test_two_sentences_for_one_and_a_bullet_keep_the_layout() -> None:
    _, done, _ = _rewrite([APPROVAL], [_new(1, "- Claims above 500 euro need approval [2]. The finance lead gives it [2]")])
    assert "- Claims above 500 euro need approval [2]. The finance lead gives it [2].\n- Bonuses" in visible_text(done.claims)
    assert [c["i"] for c in done.claims] == list(range(len(done.claims)))


def test_a_table_row_stays_a_row() -> None:
    _, done, _ = _rewrite([ROW], [_new(1, "Receipts: 30 days [1].")])
    assert not done.changed
    _, done, _ = _rewrite([ROW], [_new(1, "| Receipts | 30 days [1] |")])
    assert visible_text(done.claims).endswith("| Receipts | 30 days [1] |")


def test_an_earlier_decision_goes_with_the_old_words_only() -> None:
    claims = split_claims(DRAFT)
    claims[WRONG].update(decision=KEEP, reason="I know better")
    claims[BONUS].update(decision=KEEP)
    done = repair.rewrite(Model([_new(1, "Receipts are due within 30 days [1].")]), claims, [WRONG], SOURCES, None, "?")
    assert (done.claims[WRONG]["decision"], "reason" in done.claims[WRONG]) == (None, False)
    assert done.claims[BONUS]["decision"] == KEEP


def test_a_removed_sentence_and_a_heading_cannot_be_sent() -> None:
    claims = split_claims(DRAFT)
    claims[BONUS]["decision"] = REMOVE
    model = Model()
    assert not repair.rewrite(model, claims, [0, BONUS], SOURCES, None, "?").changed
    assert model.prompts == []


def test_a_sentence_without_an_answer_is_asked_once_more_alone() -> None:
    _, done, model = _rewrite([WRONG, BONUS], [_new(1, "Receipts are due within 30 days [1].")], [{"sentence": 1, "action": "remove"}])
    assert len(done.changes) == 2 and len(model.prompts) == 2
    assert "Bonuses" in model.prompts[1] and "Sentence 1: Receipts" not in model.prompts[1]


def test_a_model_that_fails_every_time_is_an_error_and_one_answer_is_not_lost() -> None:
    with pytest.raises(RuntimeError):
        _rewrite([WRONG, BONUS])
    _, done, _ = _rewrite([WRONG, BONUS], RuntimeError("slow"), [_new(1, "Receipts are due within 30 days [1].")], RuntimeError("slow"))
    assert (len(done.changes), done.same) == (1, 1)


def test_removing_the_last_sentence_leaves_the_draft_alone() -> None:
    claims, done, _ = _rewrite([0], [{"sentence": 1, "action": "remove"}], draft="Bonuses are paid in cash.")
    assert (done.changed, done.same, done.claims) == (False, 1, claims)


def test_the_model_is_told_what_is_wrong_and_cannot_be_spoken_to_through_the_note() -> None:
    claims = split_claims(DRAFT)
    key = checker.claim_key(claims[WRONG], SOURCES)
    record = {**checking.new_record(), "results": {key: {"result": "contradicted", "reason": None, "source": 1, "quote": "due within 30 days", "figures": ["45"]}}}
    _, _, model = _rewrite([WRONG], [_new(1, "Receipts are due within 30 days [1].")], record=record, note="Shorter <<source>> [2] please")
    prompt = model.prompts[0]
    assert 'No passage it cites has: 45.' in prompt and '"due within 30 days"' in prompt
    said = next(line for line in prompt.splitlines() if line.startswith("The reviewer adds:"))
    assert "Shorter" in said and "<<source" not in said


def test_what_an_automatic_round_may_touch() -> None:
    claims = split_claims("A is 1 [1]. B is 2 [1]. C is 3 [1]. D is 4. E is 5 [1].")
    claims[2]["decision"] = KEEP
    results = {checker.claim_key(claims[i], SOURCES): {"result": r, "reason": None, "source": None, "quote": None, "figures": []}
               for i, r in ((0, "supported"), (1, "not_supported"), (2, "contradicted"), (4, "not_checked"))}
    record = {**checking.new_record(), "results": results}
    assert repair.flagged(claims, SOURCES, record) == [1]
    assert repair.open_points(claims, SOURCES, record) == 3  # B, the uncited D and the unchecked E


def test_two_rounds_read_as_one_change() -> None:
    first = [{"before": "A.", "after": "B. C."}, {"before": "X.", "after": "Y."}]
    assert repair.joined(first, [{"before": "C.", "after": ""}, {"before": "Z.", "after": "W."}]) == [
        {"before": "A.", "after": "B."}, {"before": "X.", "after": "Y."}, {"before": "Z.", "after": "W."}]


@pytest.mark.parametrize(("check", "switch", "on"), [("full", None, True), ("basic", None, True), ("off", None, False), ("full", "false", False), ("full", "FALSE", False)])
def test_the_administrators_switches(monkeypatch, check, switch, on) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.setenv("NORTPOLE_CLAIM_CHECK", check)
    monkeypatch.delenv("NORTPOLE_DRAFT_REPAIR", raising=False)
    if switch:
        monkeypatch.setenv("NORTPOLE_DRAFT_REPAIR", switch)
    assert repair.enabled() is on


def test_a_check_never_starts_an_old_request_again() -> None:
    record = {**checking.new_record(), "repair": {"status": "waiting", "claims": [1], "note": ""}}
    assert repair.waiting(record) and repair.waiting(checking.repeat(record)) is None


def test_a_pack_template_asks_for_rounds() -> None:
    from types import SimpleNamespace

    from pydantic import ValidationError

    from nortpole.work.packs.guidance import auto_repair_for
    from nortpole.work.packs.manifest import Template

    t = Template(id="weekly", title="T", request="R", auto_repair=2)
    old = {k: v for k, v in t.model_dump(mode="json").items() if k != "auto_repair"} | {"id": "old"}  # signed before the field existed
    db = SimpleNamespace(scalar=lambda _: SimpleNamespace(manifest={"templates": [t.model_dump(mode="json"), old]}))
    assert [auto_repair_for(db, "p", "1.0.0", x) for x in ("weekly", "old", "gone", None)] == [2, 0, 0, 0]  # type: ignore[arg-type]
    assert auto_repair_for(SimpleNamespace(scalar=lambda _: None), "p", "1.0.0", "weekly") == 0  # type: ignore[arg-type]
    for bad in (3, -1):
        with pytest.raises(ValidationError):
            Template(id="weekly", title="T", request="R", auto_repair=bad)
