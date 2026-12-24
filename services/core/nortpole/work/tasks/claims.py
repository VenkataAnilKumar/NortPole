"""Claims in a draft: one per sentence, bullet or table row, supported when it
cites a source the run had, unsupported otherwise. The owner must keep or remove
every unsupported claim before the draft can be approved; a kept one is labelled
unsupported in the export.

Every line is split on its own, so one citation never covers a whole list. When
in doubt the split is made: an extra decision for the owner is safer than an
uncited statement hidden behind a neighbour's citation. Headings and layout
(rules, table separators) are kept as items without a decision.

Each item stores `sep`, the exact text before it (line breaks, indentation, the
bullet or number), so the draft can be put back together without changing it."""

from __future__ import annotations

import re
from typing import Any

_CITE = re.compile(r"\[(\d{1,2})\]")
# What may stand before the first sentence of a line: indentation, quote marks, a bullet or a number, a checkbox.
_MARKER = re.compile(r"\s*(?:>\s*)*(?:(?:[-*+•–]|\d{1,3}[.)])\s+)?(?:\[[ xX]\]\s+)?")
# A sentence end, with closing quotes or emphasis and any citations that follow it.
_END = re.compile(r"(?:[.!?…]+[\"'”’»)*_]*(?:\s*\[\d{1,2}\])*(?=\s)|[。！？]+[”’」』）]*(?:\s*\[\d{1,2}\])*)")
_ABBREVIATION = re.compile(r"(?:^|[\s(\"'])(?:e\.g|i\.e|cf|vs|approx|dr|mr|mrs|ms|prof|z\.\s?b|d\.\s?h|bzw|ca)\.$", re.IGNORECASE)
_NUMBERED = re.compile(r"(?:^|[\s(\"'])(?:no|nr|art|sec|fig|para|pp?)\.$", re.IGNORECASE)
# Before a small letter, a full stop after one of these does not end the sentence: a single letter, letters with full stops
# between them ("p.m."), or a common short form. Before a capital they can end one.
_SHORT_FORM = re.compile(
    r"(?:^|[\W\d_])(?:[^\W\d_]|[^\W\d_]{1,3}(?:\.[^\W\d_]{1,3})+|approx|incl|excl|inkl|exkl|zzgl|abzgl|ggf|evtl|vgl|usw|bzw|etc|inc|ltd|co|corp|"
    r"dept|est|ext|tel|avg|resp|max|min|vol|ed|st|no|nr|art|sec|fig|para|pp|env|ej|jan|feb|mar|apr|jun|jul|aug|sept?|oct|nov|dec|"
    r"mon|tues?|wed|thurs?|fri|sat|sun)\.$", re.IGNORECASE)
_AFTER_END = re.compile(r"[\"'”’»)*_\s]*(?:\s*\[\d{1,2}\])*$")
# With or without a section number: "2.", "2)" or "2.1", which a figure such as "2.5 percent" is not.
_HASH_HEADING = re.compile(r"#{1,6}\s+(?=\S)(?:\d{1,3}[.)]\s+|\d{1,3}(?:\.\d{1,3})+\.?\s+(?=[^\W\d_a-zß-öø-ÿ]))?(.*)")
_YEAR = re.compile(r"\b(?:19|20)\d\d\b")
_BOLD_HEADING = re.compile(r"\*\*[^*\d]+\*\*:?")
_TABLE_RULE = re.compile(r"\s*\|?\s*:?-+:?\s*(?:\|\s*:?-+:?\s*)*\|?\s*")
_MAX_BOLD_HEADING_WORDS = 6
_MAX_HASH_HEADING_WORDS = 8

KEEP = "keep"
REMOVE = "remove"


def _sentences(line: str) -> list[tuple[int, int]]:
    """Start and end of each sentence in one line, without the space between them."""
    spans: list[tuple[int, int]] = []
    start = 0
    for m in _END.finditer(line):
        rest = line[m.end():].lstrip()
        if not rest or (rest[0].islower() and _goes_on(line[start:m.end()])):
            continue
        before = line[max(start, m.end() - 12):m.end()]  # longer than any abbreviation
        if _ABBREVIATION.search(before) or (rest[0].isdigit() and _NUMBERED.search(before)):
            continue
        spans.append((start, m.end()))
        start = len(line) - len(rest)
    if line[start:].strip():
        spans.append((start, start + len(line[start:].rstrip())))
    return spans


def _goes_on(sentence: str) -> bool:
    """Whether a small letter after this full stop continues the sentence. A name such as iPhone can start a new one."""
    words = _AFTER_END.sub("", sentence)
    return words.endswith(("…", "..")) or _SHORT_FORM.search(words) is not None


def _is_heading(text: str, next_line: str) -> bool:
    if _CITE.search(text):
        return False
    if text.startswith("|"):
        return "-" in next_line and _TABLE_RULE.fullmatch(next_line) is not None
    if text.rstrip("*_ ").endswith((".", "!", "?", "。", "！", "？")):
        return False  # a statement, whatever it is dressed as
    if heading := _HASH_HEADING.match(text):
        # A figure or a long line says something. A section number and a year do not.
        words = _YEAR.sub("", heading.group(1))
        return not any(ch.isdigit() for ch in words) and len(words.split()) <= _MAX_HASH_HEADING_WORDS
    return _BOLD_HEADING.fullmatch(text) is not None and len(text.split()) <= _MAX_BOLD_HEADING_WORDS


def split_claims(text: str) -> list[dict[str, Any]]:
    text = text.strip()
    out: list[dict[str, Any]] = []
    done = 0  # everything before this position is already in an item

    def add(start: int, end: int, status: str | None = None) -> None:
        nonlocal done
        part = text[start:end]
        cites = sorted({int(n) for n in _CITE.findall(part)}) if status is None else []
        out.append({"i": len(out), "text": part, "sep": text[done:start], "cites": cites,
                    "status": status or ("supported" if cites else "unsupported"), "decision": None})
        done = end

    lines = list(re.finditer(r"[^\n]+", text))
    for k, m in enumerate(lines):
        line = m.group().rstrip()
        if not line.strip():
            continue
        indent = len(line) - len(line.lstrip())
        following = lines[k + 1].group() if k + 1 < len(lines) else ""
        if not any(ch.isalnum() for ch in line):
            add(m.start() + indent, m.start() + len(line), "layout")
        elif _is_heading(line[indent:], following):
            add(m.start() + indent, m.start() + len(line), "heading")
        elif line[indent] == "|":
            add(m.start() + indent, m.start() + len(line))
        else:
            marker = _MARKER.match(line)
            offset = marker.end() if marker else 0
            if not line[offset:].strip():
                offset = indent
            for start, end in _sentences(line[offset:]):
                add(m.start() + offset + start, m.start() + offset + end)
    return out


def open_unsupported(claims: list[dict[str, Any]] | None) -> int:
    return sum(1 for c in (claims or []) if c["status"] == "unsupported" and c.get("decision") is None)


def _labelled(text: str, label: str) -> str:
    label = f" _({label})_"
    if text.startswith("|") and text.endswith("|") and len(text) > 1:
        return f"{text[:-1].rstrip()}{label} |"  # inside the last cell, or a table would drop it
    return text + label


def visible_text(claims: list[dict[str, Any]] | None, label_unsupported: bool = False) -> str:
    """The draft without removed claims. Everything else keeps its layout."""
    out = ""
    held: str | None = None  # what stood before a removed claim, for a sentence left on the same line
    for c in claims or []:
        sep = c.get("sep", " ")  # drafts saved before `sep` existed were one line
        if held is not None and "\n" not in sep:
            sep = held
        if c.get("decision") == REMOVE:
            held = sep
            continue
        held = None
        t = c["text"]
        if label_unsupported and c["status"] == "unsupported":
            t = _labelled(t, "unsupported")
        elif label_unsupported and c.get("decision") == KEEP:
            t = _labelled(t, f"kept by the reviewer: {c.get('reason')}")
        out += sep + t
    return out.strip()


def carry_decisions(new: list[dict[str, Any]], old: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    """Keep what the owner decided to keep, for sentences whose text is unchanged; any new or edited sentence needs a
    fresh decision. A removal is never carried: the owner did not see that sentence in the text they saved, so the same
    words in it are another sentence, or are back on purpose."""
    decided = {c["text"] for c in (old or []) if c["status"] == "unsupported" and c.get("decision") == KEEP}
    for c in new:
        if c["status"] == "unsupported" and c["text"] in decided:
            c["decision"] = KEEP
    kept = {c["text"]: c["reason"] for c in (old or []) if c["status"] == "supported" and c.get("decision") == KEEP}
    for c in new:
        if c["status"] == "supported" and c["text"] in kept:
            c["decision"], c["reason"] = KEEP, kept[c["text"]]
    return new


def unknown_citations(text: str, valid: set[int]) -> list[int]:
    return sorted({int(n) for n in _CITE.findall(text)} - valid)


MAX_PARTS = 3  # sentences that one rewritten sentence may become


def split_replacement(text: str, old: str, valid: set[int]) -> list[dict[str, Any]] | None:
    """A model's new wording for the sentence `old`, as claims. None when it cannot stand in its place: it is empty, unchanged,
    much longer, cites a source the run did not have, or would turn into a heading or break a table."""
    text = " ".join(text.split())
    if old.startswith("|"):
        if not (text.startswith("|") and text.endswith("|") and text.count("|") == old.count("|")):
            return None
    else:
        if marker := _MARKER.match(text):
            text = text[marker.end():]  # the bullet or number is kept apart from the sentence
        if text and _ends(old) and not _ends(text):
            text += "."  # or it would run into the next sentence
    if not text or text == old or text.startswith("#") or len(text) > max(400, 3 * len(old)) or unknown_citations(text, valid):
        return None
    parts = split_claims(text)
    if len(parts) > MAX_PARTS or any(p["status"] not in ("supported", "unsupported") for p in parts):
        return None
    return parts if old.startswith("|") or not text.startswith("|") else None


def _ends(text: str) -> bool:
    return any(m.end() == len(text) for m in _END.finditer(text + " ")) or text.endswith((".", "!", "?", "…", "。", "！", "？"))


def put_in_place(claims: list[dict[str, Any]], new: dict[int, list[dict[str, Any]]]) -> list[dict[str, Any]]:
    """The claims with some replaced, by index; an empty replacement marks the claim as removed. Every other claim, its layout
    and its decision stay as they are. A replaced sentence has no decision yet."""
    out: list[dict[str, Any]] = []
    for c in claims:
        parts = new.get(c["i"])
        if parts is None:
            out.append(dict(c))
        elif not parts:
            out.append({**{k: v for k, v in c.items() if k != "reason"}, "decision": REMOVE})
        else:
            out += [{**parts[0], "sep": c.get("sep", " ")}, *parts[1:]]
    return [{**c, "i": i} for i, c in enumerate(out)]
