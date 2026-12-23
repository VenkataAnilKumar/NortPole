"""The check of one draft: what is stored, what is still missing, and what the owner is shown.

Stored on the task as `draft_check`:
  results      {claim key: result}; the key names a sentence and the passages it cites, so an edited one has no result
  conflicts    [{"a", "quote_a", "b", "quote_b"}], where two sources disagree
  compared     whether every pair of sources was compared: "yes", "no", or "one_source" when there was nothing to compare
  corrections  numbers of the sources that call themselves an update or correction
  model, route, at, error, repeat
"""

from __future__ import annotations

import datetime
from collections import Counter
from collections.abc import Callable
from typing import Any

from sqlalchemy.orm import Session

from nortpole.db.models import User
from nortpole.error_handling.exceptions import NortPoleError
from nortpole.utils.logger import setup_logger
from nortpole.work.tasks import checker
from nortpole.work.tasks.claims import KEEP

logger = setup_logger()
Claims = list[dict[str, Any]] | None
Record = dict[str, Any]

_NOT_RUN = {"result": checker.NOT_CHECKED, "reason": "not_run", "source": None, "quote": None, "figures": []}


def new_record() -> Record:
    return {"results": {}, "conflicts": [], "compared": "no", "corrections": [], "model": None, "route": None, "at": None, "error": None, "repeat": False}


def repeat(record: Record | None) -> Record:
    """The record to start from when the owner asks again: what is known stays."""
    return {**new_record(), **(record or {}), "error": None, "repeat": True}


def is_repeat(record: Record | None) -> bool:
    return bool((record or {}).get("repeat"))


def result_of(claim: dict[str, Any], sources: Claims, record: Record | None) -> dict[str, Any]:
    return (record or {}).get("results", {}).get(checker.claim_key(claim, sources or [])) or _NOT_RUN


def with_results(claims: Claims, sources: Claims, record: Record | None) -> Claims:
    """The claims, each cited one with its result. Never absent, so what was not checked cannot pass for checked."""
    return claims and [{**c, "check": result_of(c, sources, record)} if c["status"] == "supported" else c for c in claims]


def public(record: Record | None) -> Record | None:
    return record and {k: v for k, v in record.items() if k not in ("results", "repeat")}


def counts(claims: Claims, sources: Claims, record: Record | None) -> dict[str, int]:
    """For the audit log: how many sentences the owner saw with each result. No text."""
    n = Counter(c["check"]["result"] for c in checker.to_check(with_results(claims, sources, record)))
    n["kept_with_reason"] = sum(1 for c in claims or [] if c["status"] == "supported" and c.get("decision") == KEEP)
    n["no_source"] = sum(1 for c in claims or [] if c["status"] == "unsupported" and c.get("decision") == KEEP)
    n["source_conflicts"] = len((record or {}).get("conflicts", []))
    return {k: v for k, v in sorted(n.items()) if v}


def _open_claims(claims: Claims, sources: Claims, record: Record | None) -> list[dict[str, Any]]:
    return [c for c in checker.to_check(claims) if c.get("decision") is None
            and result_of(c, sources, record)["result"] == checker.NOT_CHECKED]


def missing(claims: Claims, sources: Claims, record: Record | None) -> bool:
    """Whether another check could find out more."""
    if checker.mode() != "full":  # without a model, one look at a sentence is all there is
        return any(result_of(c, sources, record) is _NOT_RUN for c in _open_claims(claims, sources, record))
    return bool(_open_claims(claims, sources, record)) or (len(sources or []) > 1 and (record or {}).get("compared") != "yes")


def run(db: Session, user: User, claims: Claims, sources: Claims, record: Record | None, save: Callable[[Record], None]) -> Record:
    """Fill in what is missing. `save` is called before each model call with what is known so far, and may raise to stop."""
    sources = sources or []
    record = {**new_record(), **(record or {}), "error": None}
    record["corrections"] = [s["n"] for s in sources if checker.calls_itself_a_correction(s)]
    todo = _open_claims(claims, sources, record)
    model = None
    if checker.mode() == "full" and missing(claims, sources, record):
        try:
            model, record["route"], record["model"] = checker.open_model(db, user)
        except NortPoleError as e:  # the route policy said no: what code can check is still checked
            record["error"] = e.detail

    if len(sources) < 2:
        record["compared"] = "one_source"
    elif model is not None and record["compared"] != "yes":
        for _ in range(2):  # like a claim, a comparison without a usable answer gets a second and last try
            save(record)
            try:
                found, complete = checker.compare_sources(model, sources)
            except Exception as e:
                logger.warning("claim check: the sources could not be compared (%s)", type(e).__name__)
                continue
            # A later try adds to what an earlier one found; it never takes a warning away.
            known = {(c["a"], c["b"]) for c in found}
            record["conflicts"] = found + [c for c in record["conflicts"] if (c["a"], c["b"]) not in known]
            if complete:
                record["compared"] = "yes"
                break
            logger.warning("claim check: not every pair of sources got a usable answer")

    def add(results: dict[str, dict[str, Any]]) -> None:
        record["results"] = {**record["results"], **results}
        save(record)

    record["results"] = {**record["results"], **checker.check_claims(model, todo, sources, add)}
    record["at"] = datetime.datetime.now(datetime.timezone.utc).isoformat()
    return record
