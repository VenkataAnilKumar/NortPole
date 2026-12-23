"""Runs an accepted plan in the background: gather evidence as the owner, then draft a cited answer.

The task row is the job (see `work/run_queue.py`). A run belongs to the task version its start
created. Cancelling and recovering raise that version, so a result that comes late changes nothing.
No database connection is held while a model call waits.
"""

from __future__ import annotations

import datetime
import threading
from collections.abc import Callable
from typing import Any
from uuid import UUID

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from nortpole.auth.permissions import has_global_permission
from nortpole.db.engine.sql_engine import get_session_with_current_tenant
from nortpole.db.enums import Permission
from nortpole.db.models import User
from nortpole.error_handling.error_codes import NortPoleErrorCode
from nortpole.error_handling.exceptions import NortPoleError
from nortpole.governance.route_policy.audit import record_audit
from nortpole.utils.audit import AuditAction, AuditOutcome
from nortpole.utils.logger import setup_logger
from nortpole.work.run_queue import STALE_SECONDS, Job
from nortpole.work.tasks.api import _enforce_pack_requirements, _move
from nortpole.work.tasks.claims import split_claims
from nortpole.work.tasks.drafter import draft_answer
from nortpole.work.tasks.evidence import gather_evidence, gather_trigger_evidence
from nortpole.work.tasks.export import draft_fingerprint
from nortpole.work.tasks.models import NortPoleTask
from nortpole.work.tasks.relevance import filter_relevant
from nortpole.work.tasks.states import TaskAction, TaskState
from nortpole.work.tasks.untrusted import looks_like_instructions, neutralize_passage

logger = setup_logger()

SEARCHING = "searching"
DRAFTING = "drafting"
INTERRUPTED = "The run was interrupted before a draft was ready. Try again."
NOT_ALLOWED = "This run did not start, because your account may no longer run tasks."


class _Replaced(Exception):
    """The run was cancelled or recovered: stop, and write nothing."""


def _current(job: Job) -> tuple[Any, ...]:
    return (NortPoleTask.id == job.id, NortPoleTask.version == job.attempt, NortPoleTask.state == TaskState.RUNNING.value)


def _touch(db: Session, job: Job, **values: Any) -> bool:
    """Renew the heartbeat of the current attempt. The version and `updated_at` stay: nothing the owner sees changed."""
    result = db.execute(
        update(NortPoleTask).where(*_current(job))
        .values(run_heartbeat_at=func.now(), updated_at=NortPoleTask.updated_at, **values)
        .execution_options(synchronize_session=False)
    )
    db.commit()
    return result.rowcount == 1  # type: ignore[attr-defined]


def _step(db: Session, job: Job, step: str) -> None:
    if not _touch(db, job, run_step=step):
        raise _Replaced


def _finish(db: Session, job: Job, user: User, action: TaskAction, **values: Any) -> None:
    try:
        _move(db, job.id, user, job.attempt, action, run_step=None, **values)
    except NortPoleError as e:
        if e.error_code not in (NortPoleErrorCode.CONFLICT, NortPoleErrorCode.NOT_FOUND):
            raise
        logger.info("dropped the result of a task run that was cancelled or replaced task_id=%s", job.id)


def _draft(db: Session, job: Job, task: NortPoleTask, user: User) -> dict[str, Any]:
    """The run itself. Returns the values that make the draft."""
    from nortpole.work.packs.agents import agent_for, planned_searches, run_searches
    from nortpole.work.packs.guidance import guides_for, style_for

    agent = agent_for(db, task.pack_id, task.pack_version, task.pack_template)
    if task.knowledge_trigger is not None:
        evidence = gather_trigger_evidence(db, user, task.knowledge_trigger)
        guides = guides_for(db, task.pack_id, task.pack_version, task.pack_template)
    elif agent is not None:
        # Plan-then-execute: run exactly the accepted search steps, as the owner, in code. The model is not asked
        # what to do next; nothing it reads can add a step.
        queries = planned_searches(task.plan, agent)
        if not queries:
            raise NortPoleError(NortPoleErrorCode.CONFLICT, "The accepted plan has no search the agent may run. Revise and start again.")
        found = run_searches(db, user, queries)
        evidence = filter_relevant(db, user, task.request, found)
        guides = list(agent.guides) + [(f"Agent instructions ({agent.name})", agent.instructions)]
        # Counts only: the queries come from the owner's request, so they stay out of the audit record.
        record_audit(AuditAction.AGENT_RUN, AuditOutcome.SUCCESS, actor=user,
                     summary=f"Agent {agent.name} ran {len(queries)} search(es) for the owner and found {len(found)} source(s)",
                     details={"agent": agent.id, "pack": agent.pack_id, "version": agent.version, "searches": len(queries),
                              "sources_found": len(found), "sources_kept": len(evidence)},
                     resource_type="task", resource_id=str(task.id))
    else:
        question = f"{task.title}\n{task.request}"
        evidence = filter_relevant(db, user, task.request, gather_evidence(db, user, question))
        guides = guides_for(db, task.pack_id, task.pack_version, task.pack_template)
    style = style_for(db, task.pack_id, task.pack_version, task.pack_template)
    _step(db, job, DRAFTING)
    result = draft_answer(db, user, task.title, task.request, task.plan or [], evidence, style, guides)

    if not evidence:
        # The fixed "no source" message is the system's notice, not a claim the owner must rule on.
        claims = [{"i": 0, "text": result.text, "cites": [], "status": "notice", "decision": None}]
    else:
        claims = split_claims(result.text)
    sources = [
        {"n": e.n, "doc_id": e.doc_id, "title": e.title, "link": e.link, "cited": e.n in result.cited,
         # The passage as the model saw it, so a reviewer can check a claim against it.
         "passage": neutralize_passage(e.passage, 1200),
         "flagged": looks_like_instructions(e.passage)}
        for e in evidence
    ]
    if result.removed_citations:
        logger.info("task run removed %s citation(s) to sources not provided task_id=%s", result.removed_citations, job.id)
    fingerprint = draft_fingerprint(result.text, sources, claims)
    return dict(
        draft_text=result.text, draft_sources=sources, draft_route=result.route_kind, drafted_at=func.now(),
        draft_claims=claims, draft_hash=fingerprint, draft_version=1,
        draft_versions=[{"v": 1, "by": "model", "text": result.text, "hash": fingerprint,
                         "at": datetime.datetime.now(datetime.timezone.utc).isoformat()}],
        approved_hash=None, approved_at=None,
    )


class TaskRuns:
    name = "task"
    slots: threading.Semaphore | None = None  # as many as there are threads

    def claim(self) -> Job | None:
        """Take the run that has waited longest. An empty heartbeat means nobody has it."""
        waiting = (NortPoleTask.state == TaskState.RUNNING.value, NortPoleTask.run_heartbeat_at.is_(None))
        with get_session_with_current_tenant() as db:
            row = db.execute(
                update(NortPoleTask)
                .where(NortPoleTask.id == select(NortPoleTask.id).where(*waiting).order_by(NortPoleTask.updated_at)
                       .limit(1).with_for_update(skip_locked=True).scalar_subquery(), *waiting)
                .values(run_heartbeat_at=func.now(), run_step=SEARCHING, updated_at=NortPoleTask.updated_at)
                .returning(NortPoleTask.id, NortPoleTask.version)
                .execution_options(synchronize_session=False)
            ).first()
            db.commit()
        return Job(id=row[0], attempt=row[1]) if row else None

    def beat(self, job: Job) -> bool:
        with get_session_with_current_tenant() as db:
            return _touch(db, job)

    def execute(self, job: Job, stopped: Callable[[], bool]) -> None:  # noqa: ARG002  (each step checks the row itself)
        with get_session_with_current_tenant() as db:
            task = db.get(NortPoleTask, job.id)
            if task is None or task.version != job.attempt or task.state != TaskState.RUNNING.value:
                return
            user = db.get(User, task.owner_id)
            if user is None:
                return  # the account was deleted, and its tasks with it
            # The owner's rights now, not when they clicked: the run may have waited.
            if not user.is_active or not has_global_permission(user, Permission.BASIC_ACCESS):
                _finish(db, job, user, TaskAction.RUN_FAILED, run_error=NOT_ALLOWED)
                return
            try:
                _enforce_pack_requirements(db, task, user)
                values = _draft(db, job, task, user)
            except _Replaced:
                logger.info("stopped a task run that was cancelled or replaced task_id=%s", job.id)
                return
            except NortPoleError as e:
                db.rollback()
                _finish(db, job, user, TaskAction.RUN_FAILED, run_error=e.detail)
                return
            except Exception:
                logger.exception("task run failed task_id=%s", job.id)
                db.rollback()
                _finish(db, job, user, TaskAction.RUN_FAILED,
                        run_error="The run stopped before a draft was ready. Try again in a moment.")
                return
            _finish(db, job, user, TaskAction.DRAFT_DONE, **values)

    def _fail(self, db: Session, task_id: UUID, attempt: int) -> None:
        task = db.get(NortPoleTask, task_id)
        user = db.get(User, task.owner_id) if task is not None else None
        if user is not None:
            _finish(db, Job(id=task_id, attempt=attempt), user, TaskAction.RUN_FAILED, run_error=INTERRUPTED)

    def interrupt(self, job: Job) -> None:
        with get_session_with_current_tenant() as db:
            self._fail(db, job.id, job.attempt)

    def recover(self) -> int:
        with get_session_with_current_tenant() as db:
            dead = db.execute(select(NortPoleTask.id, NortPoleTask.version).where(
                NortPoleTask.state == TaskState.RUNNING.value,
                NortPoleTask.run_heartbeat_at < func.now() - datetime.timedelta(seconds=STALE_SECONDS),
            )).all()
            for task_id, version in dead:
                logger.warning("task run lost its server task_id=%s", task_id)
                self._fail(db, task_id, version)
        return len(dead)


TASK_RUNS = TaskRuns()
