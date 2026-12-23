import pytest

from nortpole.work.tasks.figures import missing_figures


@pytest.mark.parametrize(("sentence", "source"), [
    ("Due in 30 days [1].", "within thirty days"),
    ("Due in twenty-five days.", "25 days"),  # only figures written in digits are checked
    ("Due in 25 days.", "twenty-five days"),
    ("At most 1,200 euro.", "EUR 1.200"),
    ("At most 1 200 000 euro.", "1.200.000"),
    ("At most 1.5 million euro.", "1,500,000 euro"),
    ("At most 2k euro.", "2000 euro"),
    ("The rate is 2.5%.", "2,5 percent"),
    ("On 3 March 2026.", "2026-03-03"),
    ("On March 4, 2026.", "03/04/2026"),
    ("On 30 Sept 2026.", "30.09.2026"),
    ("In 2026.", "1 May 2026"),
    ("Opens at 08:00.", "opens at 8:00"),
    ("See section 4.2.1.", "section 4.2.1"),
    ("In 2026 300 people came.", "300 people in 2026"),
    ("Something else [12].", "no figures here"),  # a citation is not a figure
])
def test_a_figure_the_source_has_is_not_flagged(sentence: str, source: str) -> None:
    assert missing_figures(sentence, [source]) == []


@pytest.mark.parametrize(("sentence", "source", "missing"), [
    ("Due in 45 days [1].", "within 30 days", ["45"]),
    ("In total 700 euro.", "500 euro and 200 euro", ["700"]),  # worked out by the draft: the reviewer checks it
    ("On 3 March 2026.", "2026-03-13", ["3 March 2026"]),
    ("Opens at 09:00.", "opens at 08:00", ["09:00"]),
    ("At most 1.5 million euro.", "1,500 euro", ["1.5 million"]),
    ("10 to 20 days.", "10 days", ["20"]),
])
def test_a_figure_no_source_has_is_named_as_written(sentence: str, source: str, missing: list[str]) -> None:
    assert missing_figures(sentence, [source]) == missing


def test_any_of_the_cited_sources_may_hold_the_figure() -> None:
    assert missing_figures("30 days and 500 euro [1][2].", ["30 days", "500 euro"]) == []
