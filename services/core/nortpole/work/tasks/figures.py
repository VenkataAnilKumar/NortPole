"""Find the numbers, dates and amounts of a sentence that none of its sources contain. Code only, no model.

Each figure is read in every way it could be meant ("1.200" is 1.2 or 1200; "03/04/2026" is March or
April), and it counts as found when any reading matches any reading of a figure in the sources. A
missed problem is possible that way, a false alarm less so. Units are not compared: "5%" matches "5 euro".
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from decimal import Decimal

_CITATION = re.compile(r"\[\d{1,2}\]")
_MONTHS = ("january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december")
_MONTH = "|".join(rf"{m[:3]}(?:{m[3:]})?" if len(m) > 3 else m for m in _MONTHS)
_DATES = (
    ("ymd", re.compile(r"\b(\d{4})-(\d{1,2})-(\d{1,2})\b")),
    ("dMy", re.compile(rf"\b(\d{{1,2}})(?:st|nd|rd|th)?\.?\s+(?:of\s+)?({_MONTH})\.?,?\s+(\d{{4}})\b", re.IGNORECASE)),
    ("Mdy", re.compile(rf"\b({_MONTH})\.?\s+(\d{{1,2}})(?:st|nd|rd|th)?,?\s+(\d{{4}})\b", re.IGNORECASE)),
    ("xxy", re.compile(r"\b(\d{1,2})[./-](\d{1,2})[./-](\d{4})\b")),
)
_NUMBER = re.compile(r"(?<!\d)\d{1,3}(?:[.,'’\u00a0\u202f ]\d{3})+(?:[.,]\d+)?(?!\d)|\d+(?:[.,:]\d+)*")
_SCALE = re.compile(r"\s?(k|thousand|mn?|mio|million|bn|billion)\b", re.IGNORECASE)
_SCALES = {"k": 3, "thousand": 3, "m": 6, "mn": 6, "mio": 6, "million": 6, "bn": 9, "billion": 9}
_ONES = ("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen "
         "eighteen nineteen").split()
_TENS = "twenty thirty forty fifty sixty seventy eighty ninety".split()
_WORDS = {**{w: i for i, w in enumerate(_ONES)}, **{w: 10 * i for i, w in enumerate(_TENS, start=2)}}
_WORD = re.compile(rf"\b(?:({'|'.join(_TENS)})[- ])?({'|'.join(_WORDS)})\b", re.IGNORECASE)

Reading = Decimal | tuple[int, int, int] | str


def _number(token: str) -> set[Reading]:
    if ":" in token:
        return {token.lstrip("0") or token}  # a time, or a ratio
    out: set[Reading] = set()
    digits = re.sub(r"['’\u00a0\u202f ]", "", token)
    if re.fullmatch(r"\d+(?:[.,]\d{3})*", digits):
        out.add(Decimal(re.sub(r"[.,]", "", digits)))
    if m := re.fullmatch(r"([\d.,]*?)[.,](\d+)", digits):
        out.add(Decimal(f"{re.sub(r'[.,]', '', m[1]) or '0'}.{m[2]}"))
    return out or {token}


def _figures(text: str) -> list[tuple[str, set[Reading]]]:
    text = _CITATION.sub(" ", text)
    found: list[tuple[str, set[Reading]]] = []

    def date(order: str, m: re.Match[str]) -> str:
        a, b, c = m.groups()

        def month(name: str) -> int:
            return next(i for i, full in enumerate(_MONTHS, start=1) if full.startswith(name.lower()[:3]))

        readings: set[Reading] = {
            "ymd": lambda: {(int(a), int(b), int(c))}, "dMy": lambda: {(int(c), month(b), int(a))},
            "Mdy": lambda: {(int(c), month(a), int(b))}, "xxy": lambda: {(int(c), int(b), int(a)), (int(c), int(a), int(b))},
        }[order]()
        found.append((m.group(0), readings))
        return " "

    for order, pattern in _DATES:
        text = pattern.sub(lambda m, order=order: date(order, m), text)  # type: ignore[misc]
    for m in _NUMBER.finditer(text):
        readings = _number(m.group(0))
        if scale := _SCALE.match(text, m.end()):
            by = Decimal(10) ** _SCALES[scale[1].lower()]
            scaled: set[Reading] = {r * by for r in readings if isinstance(r, Decimal)}
            # "5 m" may be metres, so a short unit adds a reading instead of replacing it.
            readings = readings | scaled if len(scale[1]) == 1 else scaled
        found.append((m.group(0) + (scale[0] if scale else ""), readings))
    return found


def missing_figures(sentence: str, sources: Iterable[str]) -> list[str]:
    """The figures written in digits in `sentence` that appear in none of `sources`, as written."""
    known: set[Reading] = set()
    for source in sources:
        for _, readings in _figures(source):
            known |= readings
            # The parts of a full date, so "in 2026" or "on 3 March" is found in "3 March 2026".
            known |= {Decimal(part) for r in readings if isinstance(r, tuple) for part in r}
        known |= {Decimal((_WORDS[m[1].lower()] if m[1] else 0) + _WORDS[m[2].lower()]) for m in _WORD.finditer(source)}
    return list(dict.fromkeys(text for text, readings in _figures(sentence) if not readings & known))
