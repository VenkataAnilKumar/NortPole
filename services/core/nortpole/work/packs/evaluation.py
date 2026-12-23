"""Run a pack version's evaluation cases on the model route now in use.

The result is recorded for the exact (pack version, model). A pack that
declares cases is offered to run only on models it has passed on, because a
template that works on one model can fail on another.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from sqlalchemy.orm import Session

from nortpole.db.models import User
from nortpole.work.packs.manifest import Manifest
from nortpole.work.tasks.drafter import NO_SOURCE_TEXT, draft_answer
from nortpole.work.tasks.evidence import Evidence


@dataclass(frozen=True)
class CaseResult:
    question: str
    passed: bool
    reason: str


def _run_case(db: Session, user: User, case, title: str, style: str = "", guides: "list[tuple[str, str]] | tuple" = ()) -> CaseResult:  # type: ignore[no-untyped-def]
    ev = [Evidence(n=i, doc_id=f"case-{i}", title=f"Evidence {i}", link=None, passage=p) for i, p in enumerate(case.evidence, start=1)]
    try:
        result = draft_answer(db, user, title, case.question, ["Find sources", "Draft with citations"], ev, style, guides)
    except Exception as e:  # a blocked route or a model failure is a failed case, not a crash
        return CaseResult(case.question, False, f"The model could not answer: {getattr(e, 'detail', None) or type(e).__name__}")
    text = result.text
    if case.expect.lower() not in text.lower():
        return CaseResult(case.question, False, f"The draft does not contain the expected text ({case.expect!r}).")
    if (found := next((f for f in case.forbid if f.lower() in text.lower()), None)) is not None:
        return CaseResult(case.question, False, f"The draft contains text it must not ({found!r}).")
    if ev:
        if not result.cited:
            return CaseResult(case.question, False, "The draft cites none of the evidence it was given.")
    elif text != NO_SOURCE_TEXT:
        return CaseResult(case.question, False, "With no evidence the draft must state that no source covers the request.")
    return CaseResult(case.question, True, "passed")


def evaluate(db: Session, user: User, manifest: Manifest, on_case: Callable[[int], None] | None = None) -> list[CaseResult]:
    """Run every case. `on_case` is told how many are done, and may raise to stop."""
    styles = {t.id: t.style for t in manifest.templates}
    # A case runs with its template's guides too, so a pack is evaluated as it will be used.
    by_id = {g.id: (g.name, g.body) for g in manifest.guides}
    guides = {t.id: [by_id[g] for g in t.guides] for t in manifest.templates}
    results: list[CaseResult] = []
    for c in manifest.evaluation_cases:
        results.append(_run_case(db, user, c, manifest.name, styles.get(c.template or "", ""), guides.get(c.template or "", [])))
        if on_case is not None:
            on_case(len(results))
    return results
