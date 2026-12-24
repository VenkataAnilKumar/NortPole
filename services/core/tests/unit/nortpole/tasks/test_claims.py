import pytest

from nortpole.work.tasks.claims import carry_decisions, open_unsupported, split_claims, visible_text


def test_sentences_with_citations_are_supported() -> None:
    claims = split_claims("Receipts are due in 30 days [1]. Flights are economy. The office opens at 08:00 [2].")
    assert [(c["status"], c["cites"]) for c in claims] == [("supported", [1]), ("unsupported", []), ("supported", [2])]
    assert open_unsupported(claims) == 1


def test_decisions_shape_the_visible_text() -> None:
    claims = split_claims("A is true [1]. B is a guess. C is another guess.")
    claims[1]["decision"] = "keep"
    claims[2]["decision"] = "remove"
    assert open_unsupported(claims) == 0
    assert visible_text(claims) == "A is true [1]. B is a guess."
    assert visible_text(claims, label_unsupported=True) == "A is true [1]. B is a guess. _(unsupported)_"


def test_decimal_numbers_do_not_split_sentences() -> None:
    assert len(split_claims("The limit is 1.5 days [1]. Next.")) == 2


def test_decisions_carry_only_to_unchanged_unsupported_sentences() -> None:
    old = split_claims("A is true [1]. B is a guess. C is a guess.")
    old[1]["decision"] = "keep"
    old[2]["decision"] = "remove"
    new = carry_decisions(split_claims("A is true [1]. B is a guess. C is now a different guess."), old)
    assert [c.get("decision") for c in new] == [None, "keep", None]


def test_unknown_citations_are_listed() -> None:
    from nortpole.work.tasks.claims import unknown_citations

    assert unknown_citations("x [1] y [3] z [9]", {1, 2, 3}) == [9]


def _texts(text: str) -> list[tuple[str, str]]:
    return [(c["text"], c["status"]) for c in split_claims(text)]


def test_each_bullet_is_its_own_claim() -> None:
    draft = "- Receipts are due in 30 days [1]\n- The CEO approved a 10,000 euro bonus\n* Meals are capped [2]\n1. Taxis need approval"
    assert _texts(draft) == [
        ("Receipts are due in 30 days [1]", "supported"),
        ("The CEO approved a 10,000 euro bonus", "unsupported"),
        ("Meals are capped [2]", "supported"),
        ("Taxis need approval", "unsupported"),
    ]


def test_lines_and_paragraphs_without_a_full_stop_are_separate() -> None:
    assert [s for _, s in _texts("Meals: 40 euros\nTaxis: with approval [1]\n\nFlights: economy")] == ["unsupported", "supported", "unsupported"]


def test_table_rows_are_claims_and_the_header_is_not() -> None:
    draft = "| Item | Limit |\n| --- | --- |\n| Meals | 40 euros [1] |\n| Hotels | 900 euros |"
    assert [s for _, s in _texts(draft)] == ["heading", "layout", "supported", "unsupported"]
    claims = split_claims(draft)
    claims[3]["decision"] = "keep"
    assert visible_text(claims, label_unsupported=True).endswith("| Hotels | 900 euros _(unsupported)_ |"), "the label stays inside the table"


def test_headings_are_shown_but_need_no_decision() -> None:
    claims = split_claims("## Travel rules 2026\n\nReceipts are due in 30 days [1].\n\n**Summary**\n\n---")
    assert [c["status"] for c in claims] == ["heading", "supported", "heading", "layout"]
    assert open_unsupported(claims) == 0


@pytest.mark.parametrize("line", ["# Bonuses are approved.", "**Meals are capped at 40 euros**", "**The board has already approved every bonus**"])
def test_a_statement_dressed_as_a_heading_is_still_a_claim(line: str) -> None:
    assert [s for _, s in _texts(line)] == ["unsupported"]


@pytest.mark.parametrize(("text", "expected"), [
    ("Receipts are due in 30 days. [1] Meals are capped.", [("Receipts are due in 30 days. [1]", "supported"), ("Meals are capped.", "unsupported")]),
    ("Meals are capped [1]. 40 euros is the limit.", [("Meals are capped [1].", "supported"), ("40 euros is the limit.", "unsupported")]),
    ("Belege sind fällig [1]. Änderungen gelten sofort.", [("Belege sind fällig [1].", "supported"), ("Änderungen gelten sofort.", "unsupported")]),
    ("収据は30日以内です[1]。食事は40ユーロです。", [("収据は30日以内です[1]。", "supported"), ("食事は40ユーロです。", "unsupported")]),
    ("**Meals are capped [1].** Hotels are not.", [("**Meals are capped [1].**", "supported"), ("Hotels are not.", "unsupported")]),
])
def test_sentence_ends(text: str, expected: list[tuple[str, str]]) -> None:
    assert _texts(text) == expected


@pytest.mark.parametrize("text", ["Use a card, e.g. Visa, for travel [1].", "See Art. 5 and No. 12 of the policy [1].", "Dr. Smith signs it [1]."])
def test_abbreviations_do_not_split_a_sentence(text: str) -> None:
    assert _texts(text) == [(text, "supported")]


def test_an_answer_of_no_still_ends_the_sentence() -> None:
    assert len(split_claims("The answer is no. The limit is 40 euros [1].")) == 2


LAYOUT = "# Rules\n\n- A is 1 [1]\n- B is 2. C is 3 [2].\n   - D is nested\n\n| x | y |\n|---|---|\n| p | q [1] |\n\nLast one.  \nEnd [2]."


@pytest.mark.parametrize("text", [LAYOUT, LAYOUT.replace("\n", "\r\n"), "One [1].  Two [2].", "", "- ", "```\ncode\n```"])
def test_unchanged_text_keeps_its_exact_layout(text: str) -> None:
    assert visible_text(split_claims(text)) == text.strip()


def test_removing_a_claim_keeps_the_layout_of_the_rest() -> None:
    claims = split_claims("Intro [1].\n\n- A is 1. A is also 2 [1].\n- B is a guess\n- C is 3 [2]")
    for c in claims:
        if c["text"] in ("A is 1.", "B is a guess"):
            c["decision"] = "remove"
    assert visible_text(claims) == "Intro [1].\n\n- A is also 2 [1].\n- C is 3 [2]"


def test_removing_the_first_claim_leaves_no_blank_start() -> None:
    claims = split_claims("A is a guess\n\n- B is 1 [1]")
    claims[0]["decision"] = "remove"
    assert visible_text(claims) == "- B is 1 [1]"


def test_a_draft_saved_before_layout_was_stored_reads_as_before() -> None:
    old = [{"i": 0, "text": "A [1].", "cites": [1], "status": "supported", "decision": None},
           {"i": 1, "text": "B.", "cites": [], "status": "unsupported", "decision": "remove"},
           {"i": 2, "text": "C.", "cites": [], "status": "unsupported", "decision": "keep"}]
    assert visible_text(old) == "A [1]. C."
    assert visible_text(old, label_unsupported=True) == "A [1]. C. _(unsupported)_"


def test_an_edit_never_removes_a_sentence_by_an_earlier_decision() -> None:
    """The same words twice, one kept and one removed: the text the owner saves holds the kept one."""
    old = split_claims("Fees apply. Costs are 5 [1]. Fees apply.")
    old[0]["decision"], old[2]["decision"] = "keep", "remove"
    edited = visible_text(old) + " New words [1]."
    assert visible_text(carry_decisions(split_claims(edited), old)) == edited == "Fees apply. Costs are 5 [1]. New words [1]."
    # A removed sentence that the owner types again is back, and needs a new decision.
    old = split_claims("Costs are 5 [1]. Fees apply.")
    old[1]["decision"] = "remove"
    new = carry_decisions(split_claims("Costs are 5 [1]. Fees apply."), old)
    assert [c["decision"] for c in new] == [None, None] and open_unsupported(new) == 1


@pytest.mark.parametrize(("text", "statuses"), [
    ("Refunds take 5 days [1]. iPhones are excluded from this.", ["supported", "unsupported"]),
    ("Refunds take 5 days [1]. all other items are excluded.", ["supported", "unsupported"]),
    ("Refunds take 5 days. [1] all other items are excluded.", ["supported", "unsupported"]),
    ("**Refunds take 5 days [1].** all other items are excluded.", ["supported", "unsupported"]),
    ("Refunds are free. iPhones are excluded [1].", ["unsupported", "supported"]),
    ("It takes approx. five days [1].", ["supported"]),
    ("Everyone gets a full refund. ebay orders need a receipt [1].", ["unsupported", "supported"]),
    ("Is it free? ebay says so [1].", ["unsupported", "supported"]),
    ("The fee is charged by Acme Inc. [1] under the contract.", ["supported"]),
    ("Open until 3 p.m. [1] on weekdays.", ["supported"]),
    ("Open until 3 p.m. [1] The desk is closed on Sunday.", ["supported", "unsupported"]),
    ("Bring pens, paper, etc. [1] and a pass.", ["supported"]),
    ("Bring pens (paper, etc.) and a pass [1].", ["supported"]),
    ("Bring pens, paper, etc. The desk is closed [1].", ["unsupported", "supported"]),
    ("Kosten usw. werden erstattet [1].", ["supported"]),
    ("Wait... then ask [1].", ["supported"]),
    ("Pay the fee incl. taxes within 5 days [1].", ["supported"]),
])
def test_a_small_first_letter_does_not_hide_a_statement(text: str, statuses: list[str]) -> None:
    assert [c["status"] for c in split_claims(text)] == statuses
    assert visible_text(split_claims(text)) == text


@pytest.mark.parametrize(("line", "status"), [
    ("## Meals are capped at 40 euros", "unsupported"),
    ("## 40 euros is the limit", "unsupported"), ("## 2.5 percent for everyone", "unsupported"),
    ("### Every employee may claim travel costs without asking a manager first", "unsupported"),
    ("## 2. Travel rules", "heading"), ("### 2.1 Travel rules", "heading"), ("## Travel rules 2026", "heading"), ("## Regeln für Reisen ins Ausland", "heading"),
])
def test_a_hash_heading_that_says_something_is_a_claim(line: str, status: str) -> None:
    assert [s for _, s in _texts(line)] == [status]
