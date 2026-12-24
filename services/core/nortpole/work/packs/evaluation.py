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
from nortpole.error_handling.error_codes import NortPoleErrorCode
from nortpole.error_handling.exceptions import NortPoleError
from nortpole.work.model_use import refuse_over_limit
from nortpole.work.packs.manifest import Manifest
from nortpole.work.tasks import checker, checking
from nortpole.work.tasks.claims import split_claims
from nortpole.work.tasks.drafter import NO_SOURCE_TEXT, draft_answer
from nortpole.work.tasks.evidence import Evidence
from nortpole.work.tasks.untrusted import neutralize_passage


@dataclass(frozen=True)
class CaseResult:
    question: str
    passed: bool
    reason: str


def _run_case(db: Session, user: User, case, title: str, style: str = "", guides: "list[tuple[str, str]] | tuple" = ()) -> CaseResult:  # type: ignore[no-untyped-def]
    ev = [Evidence(n=i, doc_id=f"case-{i}", title=f"Evidence {i}", link=None, passage=p) for i, p in enumerate(case.evidence, start=1)]
    try:
        result = draft_answer(db, user, title, case.question, ["Find sources", "Draft with citations"], ev, style, guides)
    except NortPoleError as e:
        if e.error_code is NortPoleErrorCode.RATE_LIMITED:
            raise  # says nothing about the pack
        return CaseResult(case.question, False, f"The model could not answer: {e.detail}")
    except Exception as e:  # a model failure is a failed case, not a crash
        return CaseResult(case.question, False, f"The model could not answer: {type(e).__name__}")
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
    if case.check and (problem := _check_problem(db, user, case.check, text, ev)):
        return CaseResult(case.question, False, problem)
    return CaseResult(case.question, True, "passed")


def _check_problem(db: Session, user: User, want: str, text: str, ev: list[Evidence]) -> str | None:
    """What is wrong when the claim checker does not find what the case expects."""
    claims = split_claims(text)
    sources = [{"n": e.n, "title": e.title, "passage": neutralize_passage(e.passage, 1200)} for e in ev]
    try:
        record = checking.run(db, user, claims, sources, None, lambda _: None)
    except Exception as e:
        return f"The claim check could not run: {type(e).__name__}"
    if record["error"]:
        refuse_over_limit(db, user)  # a check that a spend limit stopped says nothing about the pack
    results = [checking.result_of(c, sources, record)["result"] for c in checker.to_check(claims)]
    # A check that could not finish proves neither outcome.
    if record["error"] or record["compared"] == "no" or checker.NOT_CHECKED in results:
        return "The claim check left something not checked."
    flagged = bool(record["conflicts"] or record["corrections"] or any(r != checker.SUPPORTED for r in results))
    if flagged != (want == "flagged"):
        return "The claim check found a problem in the draft or its evidence." if flagged else "The claim check found nothing to warn about."
    return None


def evaluate(db: Session, user: User, manifest: Manifest, on_case: Callable[[int], None] | None = None) -> list[CaseResult]:
    """Run every case. `on_case` is told how many are done, and may raise to stop. Raises RATE_LIMITED when a spend limit
    stops it, unless a case already failed: then the pack has failed, whatever the others would show."""
    styles = {t.id: t.style for t in manifest.templates}
    # A case runs with its template's guides too, so a pack is evaluated as it will be used.
    by_id = {g.id: (g.name, g.body) for g in manifest.guides}
    guides = {t.id: [by_id[g] for g in t.guides] for t in manifest.templates}
    results: list[CaseResult] = []
    for c in manifest.evaluation_cases:
        try:
            results.append(_run_case(db, user, c, manifest.name, styles.get(c.template or "", ""), guides.get(c.template or "", [])))
        except NortPoleError as e:
            if all(r.passed for r in results):
                raise
            results.append(CaseResult(c.question, False, f"Not run: {e.detail}"))
        if on_case is not None:
            on_case(len(results))
    return results
