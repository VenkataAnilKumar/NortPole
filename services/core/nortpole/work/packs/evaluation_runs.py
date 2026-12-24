"""Runs a pack version's evaluation cases in the background.

The job has its own row, apart from the recorded result: an earlier result stays in force until
the new one is complete, and an unfinished evaluation is never read as passed.
"""

from __future__ import annotations

import datetime
import threading
from collections.abc import Callable
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from nortpole.auth.permissions import has_global_permission
from nortpole.db.engine.sql_engine import get_session_with_current_tenant
from nortpole.db.enums import Permission
from nortpole.db.models import User
from nortpole.error_handling.exceptions import NortPoleError
from nortpole.governance.route_policy.audit import record_audit
from nortpole.governance.route_policy.enforce import check_route
from nortpole.utils.audit import AuditAction, AuditOutcome
from nortpole.utils.logger import setup_logger
from nortpole.work.model_use import check_limits, counted_for
from nortpole.work.packs.evaluation import CaseResult, evaluate
from nortpole.work.packs.manifest import Manifest
from nortpole.work.packs.models import NortPolePackEvaluation, NortPolePackEvaluationRun, NortPolePackVersion
from nortpole.work.run_queue import STALE_SECONDS, Job

logger = setup_logger()

QUEUED = "queued"
RUNNING = "running"
DONE = "done"
FAILED = "failed"
INTERRUPTED = "The evaluation was interrupted. Start it again."


class _Replaced(Exception):
    pass


def queue(db: Session, user: User, pack_id: str, version: str, model_id: int, model_name: str, cases: int) -> bool:
    """Ask for an evaluation on this model. False when one is already waiting or running."""
    values: dict[str, Any] = dict(model_name=model_name, requested_by=user.id, state=QUEUED, cases_done=0, cases_total=cases,
                                  error=None, heartbeat_at=None)
    Run = NortPolePackEvaluationRun
    row = db.execute(
        insert(Run).values(pack_id=pack_id, version=version, model_configuration_id=model_id, **values)
        .on_conflict_do_update(constraint="uq_nortpole_pack_eval_run",
                               set_={**values, "attempt": Run.attempt + 1, "requested_at": func.now()},
                               where=Run.state.in_((DONE, FAILED)))
        .returning(Run.row_id)
    ).first()
    db.commit()
    return row is not None


def _set(db: Session, job: Job, **values: Any) -> bool:
    result = db.execute(
        update(NortPolePackEvaluationRun)
        .where(NortPolePackEvaluationRun.row_id == job.id, NortPolePackEvaluationRun.attempt == job.attempt,
               NortPolePackEvaluationRun.state == RUNNING)
        .values(heartbeat_at=func.now(), **values).execution_options(synchronize_session=False)
    )
    return result.rowcount == 1  # type: ignore[attr-defined]


def _record(db: Session, run: NortPolePackEvaluationRun, kind: str, results: list[CaseResult]) -> tuple[bool, int]:
    passed, count = all(r.passed for r in results), sum(r.passed for r in results)
    values = dict(
        model_name=run.model_name, route_kind=kind, passed=passed, cases_total=len(results), cases_passed=count,
        details=[{"question": r.question, "passed": r.passed, "reason": r.reason} for r in results], run_at=func.now(),
    )
    db.execute(
        insert(NortPolePackEvaluation)
        .values(pack_id=run.pack_id, version=run.version, model_configuration_id=run.model_configuration_id, **values)
        .on_conflict_do_update(constraint="uq_nortpole_pack_eval", set_=values)
    )
    return passed, count


class EvaluationRuns:
    name = "pack evaluation"
    # One at a time in each process, so an evaluation leaves a thread for people's tasks.
    slots: threading.Semaphore | None = threading.Semaphore(1)

    def claim(self) -> Job | None:
        Run = NortPolePackEvaluationRun
        with get_session_with_current_tenant() as db:
            row = db.execute(
                update(Run)
                .where(Run.row_id == select(Run.row_id).where(Run.state == QUEUED).order_by(Run.requested_at).limit(1)
                       .with_for_update(skip_locked=True).scalar_subquery(), Run.state == QUEUED)
                .values(state=RUNNING, heartbeat_at=func.now()).returning(Run.row_id, Run.attempt)
                .execution_options(synchronize_session=False)
            ).first()
            db.commit()
        return Job(id=row[0], attempt=row[1]) if row else None

    def beat(self, job: Job) -> bool:
        with get_session_with_current_tenant() as db:
            ok = _set(db, job)
            db.commit()
            return ok

    def _fail(self, db: Session, job: Job, error: str) -> None:
        db.rollback()
        _set(db, job, state=FAILED, error=error)
        db.commit()

    def execute(self, job: Job, stopped: Callable[[], bool]) -> None:
        from nortpole.work.packs.api import current_model

        with get_session_with_current_tenant() as db:
            run = db.get(NortPolePackEvaluationRun, job.id)
            if run is None or run.attempt != job.attempt or run.state != RUNNING:
                return
            user = db.get(User, run.requested_by) if run.requested_by else None
            if user is None or not user.is_active or not has_global_permission(user, Permission.MANAGE_CONNECTORS):
                self._fail(db, job, "The administrator who asked for this evaluation may no longer run it.")
                return
            pack = db.scalar(select(NortPolePackVersion).where(
                NortPolePackVersion.pack_id == run.pack_id, NortPolePackVersion.version == run.version))
            if pack is None:
                self._fail(db, job, "This pack version is no longer installed.")
                return

            def model_changed() -> bool:
                # The cases run on the default model, so the result may be recorded for that model only.
                model = current_model(db)
                return model is None or model.id != run.model_configuration_id

            def on_case(done: int) -> None:
                if stopped() or not _set(db, job, cases_done=done):
                    db.rollback()
                    raise _Replaced
                db.commit()

            changed = f"The default model changed, so this is not a result for {run.model_name}. Evaluate again."
            try:
                if model_changed():
                    self._fail(db, job, changed)
                    return
                kind = check_route(db, run.model_configuration_id).kind
                with counted_for(user, "pack_evaluation"):
                    results = evaluate(db, user, Manifest.model_validate(pack.manifest), on_case)
                if not all(r.passed for r in results):
                    # A case that a spend limit stopped says nothing about the pack, and must not replace its last result.
                    db.commit()
                    check_limits(user, run.model_configuration_id)
                if model_changed():
                    self._fail(db, job, changed)
                    return
                # The result and the end of the job are saved together, or not at all.
                if not _set(db, job, state=DONE, cases_done=len(results)):
                    raise _Replaced
                passed, count = _record(db, run, kind, results)
                db.commit()
            except _Replaced:
                db.rollback()
                logger.info("stopped a pack evaluation that was replaced id=%s", job.id)
                return
            except NortPoleError as e:
                self._fail(db, job, e.detail)
                return
            except Exception:
                logger.exception("pack evaluation failed id=%s", job.id)
                self._fail(db, job, "The evaluation could not finish. Try again in a moment.")
                return
            record_audit(
                AuditAction.PACK_EVALUATE, AuditOutcome.SUCCESS if passed else AuditOutcome.FAILURE, actor=user,
                summary=f"Evaluated {run.pack_id} {run.version} on {run.model_name} ({kind}): "
                        f"{'passed' if passed else 'failed'}, {count} of {len(results)} cases",
                resource_type="pack", resource_id=run.pack_id,
            )

    def interrupt(self, job: Job) -> None:
        with get_session_with_current_tenant() as db:
            self._fail(db, job, INTERRUPTED)

    def recover(self) -> int:
        Run = NortPolePackEvaluationRun
        with get_session_with_current_tenant() as db:
            result = db.execute(
                update(Run).where(Run.state == RUNNING, Run.heartbeat_at < func.now() - datetime.timedelta(seconds=STALE_SECONDS))
                .values(state=FAILED, error=INTERRUPTED).execution_options(synchronize_session=False)
            )
            db.commit()
            return result.rowcount  # type: ignore[attr-defined]


EVALUATION_RUNS = EvaluationRuns()
