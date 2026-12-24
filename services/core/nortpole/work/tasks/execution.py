"""Drafts plans, runs accepted ones and checks the claims of drafts in the background, as the owner. A run gathers evidence, then
drafts a cited answer; the check is a job of its own, so the draft can be read while it runs.

The task row is the job (see `work/run_queue.py`): `planning` is a plan, `running` a run, `reworking` a check. Each belongs to the task version its start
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
from nortpole.work.model_use import counted_for
from nortpole.work.packs.guidance import auto_repair_for
from nortpole.work.run_queue import PLAN, STALE_SECONDS, Job
from nortpole.work.tasks.api import PLAN_CRASHED, _enforce_pack_requirements, _move, _refuse_if_withheld, new_version, write_plan
from nortpole.work.tasks import checker, checking, repair
from nortpole.work.tasks.claims import split_claims
from nortpole.work.tasks.drafter import draft_answer
from nortpole.work.tasks.evidence import Evidence, gather_evidence, gather_trigger_evidence
from nortpole.work.tasks.export import draft_fingerprint, recheck_sources
from nortpole.work.tasks.models import NortPoleTask
from nortpole.work.tasks.relevance import filter_relevant
from nortpole.work.tasks.states import TaskAction, TaskState
from nortpole.work.tasks.untrusted import looks_like_instructions, neutralize_passage

logger = setup_logger()

PLANNING = "planning"
SEARCHING = "searching"
DRAFTING = "drafting"
CHECKING = "checking"
REPAIRING = "repairing"
INTERRUPTED = "The run was interrupted before a draft was ready. Try again."
PLAN_INTERRUPTED = "Planning was interrupted before the plan was ready. Choose Revise, then start again."
NOT_ALLOWED = "This did not start, because your account may no longer run tasks."


class _Replaced(Exception):
    """The run was cancelled or recovered: stop, and write nothing."""


def _current(job: Job, state: TaskState) -> tuple[Any, ...]:
    return (NortPoleTask.id == job.id, NortPoleTask.version == job.attempt, NortPoleTask.state == state.value)


def _touch(db: Session, job: Job, state: TaskState = TaskState.RUNNING, **values: Any) -> bool:
    """Renew the heartbeat of the current attempt. The version and `updated_at` stay: nothing the owner sees changed."""
    result = db.execute(
        update(NortPoleTask).where(*_current(job, state))
        .values(run_heartbeat_at=func.now(), updated_at=NortPoleTask.updated_at, **values)
        .execution_options(synchronize_session=False)
    )
    db.commit()
    return result.rowcount == 1  # type: ignore[attr-defined]


def _step(db: Session, job: Job, step: str, state: TaskState = TaskState.RUNNING) -> None:
    if not _touch(db, job, state, run_step=step):
        raise _Replaced


def _finish(db: Session, job: Job, user: User, action: TaskAction, **values: Any) -> None:
    try:
        _move(db, job.id, user, job.attempt, action, run_step=None, **values)
    except NortPoleError as e:
        if e.error_code not in (NortPoleErrorCode.CONFLICT, NortPoleErrorCode.NOT_FOUND):
            raise
        logger.info("dropped the result of a plan or run that was cancelled or replaced task_id=%s", job.id)


def _stored(e: Evidence, n: int) -> dict[str, Any]:
    """A source as kept with the draft, with the passage as the model saw it, so a reviewer can check a claim against it."""
    return {"n": n, "doc_id": e.doc_id, "title": e.title, "link": e.link, "passage": neutralize_passage(e.passage, 1200),
            "flagged": looks_like_instructions(e.passage)}


def _draft(db: Session, job: Job, task: NortPoleTask, user: User) -> dict[str, Any]:
    """The run itself. Returns the values that make the draft."""
    from nortpole.work.packs.agents import agent_for, planned_searches, run_searches
    from nortpole.work.packs.guidance import guides_for, style_for

    agent = agent_for(db, task.pack_id, task.pack_version, task.pack_template)
    found: list[Evidence] = []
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
        found = gather_evidence(db, user, question)
        evidence = filter_relevant(db, user, task.request, found)
        guides = guides_for(db, task.pack_id, task.pack_version, task.pack_template)
    style = style_for(db, task.pack_id, task.pack_version, task.pack_template)
    _step(db, job, DRAFTING)
    result = draft_answer(db, user, task.title, task.request, task.plan or [], evidence, style, guides)

    if not evidence:
        # The fixed "no source" message is the system's notice, not a claim the owner must rule on.
        claims = [{"i": 0, "text": result.text, "cites": [], "status": "notice", "decision": None}]
    else:
        claims = split_claims(result.text)
    sources = [{**_stored(e, e.n), "cited": e.n in result.cited} for e in evidence]
    # Kept for the check only: a passage left out as not relevant may contradict one that was used.
    kept = {e.doc_id for e in evidence}
    left_out = [_stored(e, n) for n, e in enumerate((e for e in found if e.doc_id not in kept), start=len(evidence) + 1)]
    checked = checker.mode() != "off" and bool(sources)
    if result.removed_citations:
        logger.info("task run removed %s citation(s) to sources not provided task_id=%s", result.removed_citations, job.id)
    fingerprint = draft_fingerprint(result.text, sources, claims)
    return dict(
        draft_text=result.text, draft_sources=sources, draft_route=result.route_kind, drafted_at=func.now(),
        draft_claims=claims, draft_hash=fingerprint, draft_version=1,
        draft_versions=[{"v": 1, "by": "model", "text": result.text, "hash": fingerprint,
                         "at": datetime.datetime.now(datetime.timezone.utc).isoformat()}],
        draft_check=checking.new_record(left_out) if checked else None, approved_hash=None, approved_at=None,
    )


class _TaskJobs:
    """Tasks in one state, as jobs. What differs between plans and runs is what the job does and how its failure is told."""

    name: str
    slots: threading.Semaphore | None = None  # as many as there are threads
    state: TaskState
    first_step: str
    failed: TaskAction
    error_field: str
    interrupted: str
    crashed: str

    def _work(self, db: Session, job: Job, task: NortPoleTask, user: User) -> None:
        raise NotImplementedError

    def claim(self) -> Job | None:
        """Take the task that has waited longest. An empty heartbeat means nobody has it."""
        waiting = (NortPoleTask.state == self.state.value, NortPoleTask.run_heartbeat_at.is_(None))
        with get_session_with_current_tenant() as db:
            row = db.execute(
                update(NortPoleTask)
                .where(NortPoleTask.id == select(NortPoleTask.id).where(*waiting).order_by(NortPoleTask.updated_at)
                       .limit(1).with_for_update(skip_locked=True).scalar_subquery(), *waiting)
                .values(run_heartbeat_at=func.now(), run_step=self.first_step, updated_at=NortPoleTask.updated_at)
                .returning(NortPoleTask.id, NortPoleTask.version)
                .execution_options(synchronize_session=False)
            ).first()
            db.commit()
        return Job(id=row[0], attempt=row[1]) if row else None

    def beat(self, job: Job) -> bool:
        with get_session_with_current_tenant() as db:
            return _touch(db, job, self.state)

    def execute(self, job: Job, stopped: Callable[[], bool]) -> None:  # noqa: ARG002  (each step checks the row itself)
        with get_session_with_current_tenant() as db:
            task = db.get(NortPoleTask, job.id)
            if task is None or task.version != job.attempt or task.state != self.state.value:
                return
            user = db.get(User, task.owner_id)
            if user is None:
                return  # the account was deleted, and its tasks with it
            # The owner's rights now, not when they clicked: the job may have waited.
            if not user.is_active or not has_global_permission(user, Permission.BASIC_ACCESS):
                self._fail(db, job, user, NOT_ALLOWED)
                return
            try:
                _enforce_pack_requirements(db, task, user)
                with counted_for(user, f"task_{self.name}"):
                    self._work(db, job, task, user)
            except _Replaced:
                logger.info("stopped a task run that was cancelled or replaced task_id=%s", job.id)
            except NortPoleError as e:
                db.rollback()
                self._fail(db, job, user, e.detail)
            except Exception:
                logger.exception("task %s failed task_id=%s", self.name, job.id)
                db.rollback()
                self._fail(db, job, user, self.crashed)

    def _fail(self, db: Session, job: Job, user: User, message: str) -> None:
        _finish(db, job, user, self.failed, **{self.error_field: message})

    def _give_up(self, db: Session, job: Job) -> None:
        task = db.get(NortPoleTask, job.id)
        user = db.get(User, task.owner_id) if task is not None else None
        if user is not None:
            self._fail(db, job, user, self.interrupted)

    def interrupt(self, job: Job) -> None:
        with get_session_with_current_tenant() as db:
            self._give_up(db, job)

    def recover(self) -> int:
        with get_session_with_current_tenant() as db:
            dead = db.execute(select(NortPoleTask.id, NortPoleTask.version).where(
                NortPoleTask.state == self.state.value,
                NortPoleTask.run_heartbeat_at < func.now() - datetime.timedelta(seconds=STALE_SECONDS),
            )).all()
            for task_id, version in dead:
                logger.warning("task %s lost its server task_id=%s", self.name, task_id)
                self._give_up(db, Job(id=task_id, attempt=version))
        return len(dead)


class PlanRuns(_TaskJobs):
    name = PLAN
    state = TaskState.PLANNING
    first_step = PLANNING
    failed = TaskAction.PLAN_FAILED
    error_field = "plan_error"
    interrupted = PLAN_INTERRUPTED
    crashed = PLAN_CRASHED

    def _work(self, db: Session, job: Job, task: NortPoleTask, user: User) -> None:  # noqa: ARG002
        write_plan(db, task, user)


class TaskRuns(_TaskJobs):
    name = "run"
    state = TaskState.RUNNING
    first_step = SEARCHING
    failed = TaskAction.RUN_FAILED
    error_field = "run_error"
    interrupted = INTERRUPTED
    crashed = "The run stopped before a draft was ready. Try again in a moment."

    def _work(self, db: Session, job: Job, task: NortPoleTask, user: User) -> None:
        values = _draft(db, job, task, user)
        if values["draft_check"]:
            # An empty heartbeat queues the check; this thread or another takes it next.
            _finish(db, job, user, TaskAction.DRAFT_WRITTEN, run_heartbeat_at=None, **values)
        else:
            _finish(db, job, user, TaskAction.DRAFT_DONE, **values)


REPAIR_FAILED = "The rewrite stopped before it was done, so the draft is unchanged. You can send the sentences back again."


class CheckRuns(_TaskJobs):
    """Work on a draft that exists: check it, and first rewrite the sentences the owner sent back. If it fails, the draft goes
    back to its owner as it was, who is told what was not done."""

    name = "check"
    state = TaskState.REWORKING
    first_step = CHECKING
    failed = TaskAction.CHECK_DONE
    error_field = "error"
    interrupted = "The check was interrupted, so some sentences are not checked. You can check again."
    crashed = "The check stopped, so some sentences are not checked. You can check again."

    def _work(self, db: Session, job: Job, task: NortPoleTask, user: User) -> None:
        # The check can come long after the draft: nothing is sent if the owner has lost a source since.
        _refuse_if_withheld(task)

        def save(record: dict[str, Any]) -> None:
            """Keep what is known so far, and stop if the owner stopped the check."""
            if not _touch(db, job, self.state, draft_check=record):
                raise _Replaced

        # A left-out passage that the owner has lost since is dropped for good: it is neither sent nor shown again.
        known = checking.without_closed(task.draft_check, recheck_sources(db, user, checking.left_out(task.draft_check)).open_doc_ids)
        claims, sources, request = task.draft_claims or [], task.draft_sources or [], task.request
        if asked := repair.waiting(known):
            _step(db, job, REPAIRING, self.state)
            done = repair.rewrite_for(db, user, claims, asked["claims"], sources, known, request, asked["note"])
            if done.changed:
                _step(db, job, CHECKING, self.state)
                known = checking.run(db, user, done.claims, sources, known, save)
            # Until here the request is still waiting in what is saved, so a crash cannot pass for a finished rewrite.
            record = {**(known or {}), "repair": {"status": "done", "same": done.same}}
        else:
            rounds = 0 if checking.is_repeat(known) or not repair.enabled() else auto_repair_for(db, task.pack_id, task.pack_version, task.pack_template)
            record = checking.run(db, user, claims, sources, known, save)
            done, record = self._rounds(db, job, user, claims, sources, record, request, rounds, save)
        values: dict[str, Any] = {}
        if done.changed:
            # The draft and its check are saved together, or not at all.
            values = new_version(task, done.claims, "repair", changes=done.changes, asked=bool(asked))
        _finish(db, job, user, TaskAction.CHECK_DONE, draft_check=record, **values)

    def _rounds(self, db: Session, job: Job, user: User, claims: repair.Claims, sources: repair.Claims, record: checking.Record,
                request: str, rounds: int, save: Callable[[checking.Record], None]) -> tuple[repair.Repaired, checking.Record]:
        """Rewrite what the check found wrong, for a pack that asks for it. Only right after a run, when no sentence is the
        owner's. A round that does not help is dropped and ends it, and so does one that fails: the draft is fine without."""
        best = repair.Repaired(claims)
        for _ in range(min(rounds, repair.MAX_ROUNDS)):
            wrong = repair.flagged(best.claims, sources, record)
            if not wrong:
                break
            try:
                _step(db, job, REPAIRING, self.state)
                done = repair.rewrite_for(db, user, best.claims, wrong, sources, record, request)
                if not done.changed:
                    break
                _step(db, job, CHECKING, self.state)
                checked = checking.run(db, user, done.claims, sources, record, save)
            except _Replaced:
                raise
            except Exception:
                logger.exception("an automatic rewrite failed task_id=%s", job.id)
                db.rollback()
                break
            if repair.open_points(done.claims, sources, checked) >= repair.open_points(best.claims, sources, record):
                break
            best, record = repair.Repaired(done.claims, repair.joined(best.changes, done.changes)), checked
        return best, record

    def _fail(self, db: Session, job: Job, user: User, message: str) -> None:
        db.expire_all()
        task = db.get(NortPoleTask, job.id)
        record = {**checking.new_record(), **((task.draft_check if task is not None else None) or {})}
        if repair.waiting(record):
            record["repair"] = {"status": "failed", "message": REPAIR_FAILED if message in (self.interrupted, self.crashed) else message}
        else:
            record["error"] = message
        _finish(db, job, user, self.failed, draft_check=record)


PLAN_RUNS = PlanRuns()
TASK_RUNS = TaskRuns()
CHECK_RUNS = CheckRuns()
