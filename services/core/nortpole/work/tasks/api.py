"""Reviewed-task endpoints. Each person sees and changes only their own tasks.

Every write names the task version it was based on; a stale version is refused
with a conflict, so a second click or an old tab cannot start a task twice or
overwrite newer edits.
"""

from __future__ import annotations

import datetime
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from nortpole.auth.permissions import require_permission
from nortpole.configs.constants import NotificationType
from nortpole.db.engine.sql_engine import get_session
from nortpole.db.enums import Permission
from nortpole.db.models import User
from nortpole.db.notification import create_notification
from nortpole.error_handling.error_codes import NortPoleErrorCode
from nortpole.error_handling.exceptions import NortPoleError
from nortpole.governance.route_policy.audit import record_audit
from nortpole.work.model_use import counted_for, refuse_over_limit
from nortpole.work.tasks import checker, checking, repair
from nortpole.work.tasks.models import NortPoleTask
from nortpole.work.tasks.claims import (
    KEEP,
    REMOVE,
    carry_decisions,
    open_unsupported,
    split_claims,
    unknown_citations,
    visible_text,
)
from nortpole.work.tasks.export import draft_fingerprint, recheck_sources, to_markdown
from nortpole.work.tasks.planner import PlanError, PlanResult, draft_plan
from nortpole.work.tasks.states import EDITABLE, InvalidTransition, TaskAction, TaskState, next_state
from nortpole.work.workflow_schedules.notifications import notify_scheduled_task_result
from nortpole.utils.audit import AuditAction, AuditOutcome
from nortpole.utils.logger import setup_logger
from shared_configs.contextvars import CURRENT_TENANT_ID_CONTEXTVAR

logger = setup_logger()
router = APIRouter(prefix="/tasks")

MAX_TITLE = 200
MAX_TEXT = 8000
PLAN_CRASHED = "The plan could not be drafted. Try again in a moment."


class TaskView(BaseModel):
    id: UUID
    title: str
    request: str
    desired_output: str
    state: TaskState
    version: int
    plan: list[str] | None
    plan_route: str | None
    plan_error: str | None
    revision_note: str | None
    created_at: datetime.datetime
    updated_at: datetime.datetime
    started_at: datetime.datetime | None
    draft_text: str | None = None
    draft_sources: list[dict] | None = None
    draft_route: str | None = None
    run_error: str | None = None
    run_step: str | None = None  # while working: planning, searching, drafting or checking; empty while it waits to start
    drafted_at: datetime.datetime | None = None
    draft_hash: str | None = None
    draft_claims: list[dict] | None = None
    # Disagreeing sources, corrections, and how the check went. Each claim carries its own result as `check`.
    draft_check: dict | None = None
    draft_version: int | None = None
    draft_versions: list[dict] | None = None
    # Whether sentences can be sent back to be rewritten: an administrator can turn that off, and it needs a source.
    can_repair: bool = False
    approved_hash: str | None = None
    approved_at: datetime.datetime | None = None
    exported_at: datetime.datetime | None = None
    # True when the owner can no longer open a source the draft was written from: the
    # draft text, claims, sources and versions are then not returned until it is redrafted.
    withheld: bool = False
    withheld_message: str | None = None
    schedule_id: UUID | None = None
    schedule_name: str | None = None  # filled in by the list, for Inbox
    pack_id: str | None = None
    pack_version: str | None = None
    pack_template: str | None = None
    # Results of the pack's review rules on the current draft (empty without rules).
    rule_results: list[dict] = []


class TaskDraft(BaseModel):
    title: str
    request: str
    desired_output: str = ""

    @field_validator("title")
    @classmethod
    def _title(cls, v: str) -> str:
        v = " ".join(v.split())
        if not v:
            raise ValueError("A task needs a title.")
        if len(v) > MAX_TITLE:
            raise ValueError(f"A title can be at most {MAX_TITLE} characters.")
        return v

    @field_validator("request")
    @classmethod
    def _request(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("Describe what the task should do.")
        if len(v) > MAX_TEXT:
            raise ValueError(f"A request can be at most {MAX_TEXT} characters.")
        return v

    @field_validator("desired_output")
    @classmethod
    def _out(cls, v: str) -> str:
        if len(v) > MAX_TEXT:
            raise ValueError(f"The desired output can be at most {MAX_TEXT} characters.")
        return v.strip()


class TaskEdit(TaskDraft):
    version: int


class VersionOnly(BaseModel):
    version: int


class Revise(BaseModel):
    version: int
    note: str = ""


WITHHELD_FIELDS = ("draft_text", "draft_claims", "draft_check", "draft_sources", "draft_versions", "draft_hash")


def _withheld_count(t: NortPoleTask) -> int:
    """How many of the draft's sources the owner can no longer open (0 when none, or
    when the task has no draft). Checked from the database on every view and in every
    state: a draft stays stored after the task is sent back, cancelled or run again."""
    from sqlalchemy.orm import object_session

    if not t.draft_sources:
        return 0
    db = object_session(t)
    owner = db.get(User, t.owner_id) if db is not None else None
    if db is None or owner is None:
        return 0
    return recheck_sources(db, owner, t.draft_sources).withheld


def _open_check(t: NortPoleTask) -> dict | None:
    """The check without left-out passages that the owner can no longer open. Looked up on every view, like the sources."""
    from sqlalchemy.orm import object_session

    if not (left := checking.left_out(t.draft_check)):
        return t.draft_check
    db = object_session(t)
    owner = db.get(User, t.owner_id) if db is not None else None
    open_ids = recheck_sources(db, owner, left).open_doc_ids if db is not None and owner is not None else []
    return checking.without_closed(t.draft_check, open_ids)


def _view(t: NortPoleTask) -> TaskView:
    data = t.as_dict()
    if (n := _withheld_count(t)):
        for f in WITHHELD_FIELDS:
            data[f] = None
        data["withheld"] = True
        data["withheld_message"] = (
            f"You can no longer open {n} source(s) this draft was written from, so the draft is hidden. "
            "Ask for access again, or revise the task and run it again."
        )
    else:
        data["draft_claims"] = claims = checking.with_results(t.draft_claims, t.draft_sources, t.draft_check)
        data["draft_check"] = checking.public(_open_check(t))
        data["can_repair"] = t.state == TaskState.DRAFT_READY.value and bool(t.draft_sources) and repair.enabled()
        if t.review_rules and t.state in (TaskState.DRAFT_READY.value, TaskState.APPROVED.value):
            from nortpole.work.packs.review_rules import evaluate

            data["rule_results"] = evaluate(t.review_rules, t.draft_text, t.draft_sources, claims)
    data.pop("review_rules", None)
    return TaskView.model_validate(data)


def _refuse_if_withheld(t: NortPoleTask) -> None:
    if _withheld_count(t):
        raise NortPoleError(
            NortPoleErrorCode.INSUFFICIENT_PERMISSIONS,
            "You can no longer open a source this draft was written from, so it cannot be changed, approved or sent.",
        )


def _own(db: Session, task_id: UUID, user: User) -> NortPoleTask:
    task = db.scalar(select(NortPoleTask).where(NortPoleTask.id == task_id, NortPoleTask.owner_id == user.id))
    if task is None:
        # Same answer for "missing" and "someone else's", so existence is not revealed.
        raise NortPoleError(NortPoleErrorCode.NOT_FOUND, "Task not found.")
    return task


CHANGED = "This draft changed in the meantime, so nothing was saved. Look at it as it is now, then try again."

_REVIEW_DECISIONS = {
    (TaskState.PLAN_REVIEW, TaskAction.ACCEPT): "Plan accepted",
    (TaskState.PLAN_REVIEW, TaskAction.REVISE): "Plan sent back to edit",
    (TaskState.PLAN_REVIEW, TaskAction.CANCEL): "Plan cancelled",
    (TaskState.DRAFT_READY, TaskAction.APPROVE): "Draft approved",
    (TaskState.DRAFT_READY, TaskAction.REVISE): "Draft sent back to edit",
    (TaskState.DRAFT_READY, TaskAction.CANCEL): "Draft cancelled",
}


def _move(db: Session, task_id: UUID, user: User, version: int, action: TaskAction, **values: object) -> NortPoleTask:
    """Apply one state move as a single conditional update on (owner, state,
    version). Exactly one of two racing requests can win."""
    task = _own(db, task_id, user)
    previous_state = TaskState(task.state)
    try:
        new_state = next_state(previous_state, action)
    except InvalidTransition as e:
        raise NortPoleError(NortPoleErrorCode.CONFLICT, str(e)) from e
    if task.version != version:
        raise NortPoleError(NortPoleErrorCode.CONFLICT, CHANGED)
    result = db.execute(
        update(NortPoleTask)
        .where(
            NortPoleTask.id == task_id,
            NortPoleTask.owner_id == user.id,
            NortPoleTask.state == task.state,
            NortPoleTask.version == version,
        )
        .values(state=new_state.value, version=NortPoleTask.version + 1, updated_at=func.now(), **values)
        .execution_options(synchronize_session=False)
    )
    if result.rowcount != 1:
        db.rollback()
        raise NortPoleError(NortPoleErrorCode.CONFLICT, CHANGED)
    decision = _REVIEW_DECISIONS.get((previous_state, action))
    if decision:
        create_notification(
            user_id=user.id,
            notif_type=NotificationType.WORKFLOW_DECISION_RECORDED,
            db_session=db,
            title=f"{decision} · {task.title}",
            description=f"Reviewed task version {version}.",
            additional_data={
                "task_id": str(task.id),
                "task_version": version,
                "decision": action.value,
            },
            autocommit=False,
            refresh_existing=False,
        )
    db.commit()
    db.expire_all()
    task = _own(db, task_id, user)
    first_check = action in {TaskAction.CHECK_DONE, TaskAction.CHECK_STOP} and not checking.is_repeat(task.draft_check)
    if action in {TaskAction.RUN_FAILED, TaskAction.DRAFT_DONE} or first_check:
        notify_scheduled_task_result(db, task)
    return task


def _audit(user: User, action: AuditAction, task: NortPoleTask, summary: str, outcome: AuditOutcome = AuditOutcome.SUCCESS,
           details: dict | None = None) -> None:
    # Title and request text stay out of the audit record.
    record_audit(action, outcome, actor=user, summary=summary, details=details, resource_type="task", resource_id=str(task.id))


@router.get("")
def list_tasks(
    user: User = Depends(require_permission(Permission.BASIC_ACCESS)),
    db_session: Session = Depends(get_session),
    waiting_only: bool = False,
) -> list[TaskView]:
    query = (
        select(NortPoleTask)
        .where(NortPoleTask.owner_id == user.id)
        .order_by(NortPoleTask.updated_at.desc())
    )
    if waiting_only:
        query = query.where(
            NortPoleTask.state.in_((TaskState.PLAN_REVIEW.value, TaskState.DRAFT_READY.value))
        )
    else:
        query = query.limit(200)
    rows = list(db_session.scalars(query))
    views = [_view(t) for t in rows]
    ids = {t.schedule_id for t in rows if t.schedule_id is not None}
    if ids:
        from nortpole.work.workflow_schedules.models import NortPoleWorkflowSchedule
        names = dict(db_session.execute(select(NortPoleWorkflowSchedule.id, NortPoleWorkflowSchedule.name)
                                        .where(NortPoleWorkflowSchedule.id.in_(ids))).all())
        for v in views:
            if v.schedule_id is not None:
                v.schedule_name = names.get(v.schedule_id)
    return views


@router.get("/{task_id}")
def get_task(
    task_id: UUID,
    user: User = Depends(require_permission(Permission.BASIC_ACCESS)),
    db_session: Session = Depends(get_session),
) -> TaskView:
    return _view(_own(db_session, task_id, user))


@router.post("")
def create_draft(
    body: TaskDraft,
    user: User = Depends(require_permission(Permission.BASIC_ACCESS)),
    db_session: Session = Depends(get_session),
) -> TaskView:
    """Saving a draft creates no work."""
    task = NortPoleTask(
        owner_id=user.id, title=body.title, request=body.request, desired_output=body.desired_output,
        state=TaskState.DRAFT.value, version=1,
    )
    db_session.add(task)
    db_session.commit()
    return _view(task)


@router.patch("/{task_id}")
def edit_draft(
    task_id: UUID,
    body: TaskEdit,
    user: User = Depends(require_permission(Permission.BASIC_ACCESS)),
    db_session: Session = Depends(get_session),
) -> TaskView:
    task = _own(db_session, task_id, user)
    if TaskState(task.state) not in EDITABLE:
        raise NortPoleError(NortPoleErrorCode.CONFLICT, "Only a draft can be edited.")
    result = db_session.execute(
        update(NortPoleTask)
        .where(NortPoleTask.id == task_id, NortPoleTask.owner_id == user.id,
               NortPoleTask.state == TaskState.DRAFT.value, NortPoleTask.version == body.version)
        .values(title=body.title, request=body.request, desired_output=body.desired_output,
                version=NortPoleTask.version + 1, updated_at=func.now())
        .execution_options(synchronize_session=False)
    )
    if result.rowcount != 1:
        db_session.rollback()
        raise NortPoleError(NortPoleErrorCode.CONFLICT, CHANGED)
    db_session.commit()
    db_session.expire_all()
    return _view(_own(db_session, task_id, user))


def _enforce_pack_requirements(db: Session, task: NortPoleTask, user: User) -> None:
    """A task started from a pack runs only where that exact pack version says it
    may: the workspace's data class and the model route in use must both be
    listed. A pack from a signer revoked since is refused."""
    if not task.pack_id:
        return
    from nortpole.work.packs.models import NortPolePackSigner, NortPolePackVersion
    from nortpole.governance.route_policy.enforce import default_route_kind
    from nortpole.governance.route_policy.policy import load_policy

    v = db.scalar(select(NortPolePackVersion).where(
        NortPolePackVersion.pack_id == task.pack_id, NortPolePackVersion.version == task.pack_version))
    signer = db.get(NortPolePackSigner, v.signer_key_id) if v else None
    if v is None or signer is None or signer.revoked:
        raise NortPoleError(NortPoleErrorCode.CONFLICT, "The pack this task started from is no longer trusted, so it cannot run.")
    req = v.manifest["requires"]
    data_class = load_policy().default_data_class
    kind = default_route_kind(db)
    problem = None
    if data_class not in req["data_classes"]:
        problem = f"this workspace's data class ({data_class}) is not one the pack supports"
    elif kind is None or kind not in req["route_kinds"]:
        problem = f"the model route in use ({kind or 'none'}) is not one the pack supports ({', '.join(req['route_kinds'])})"
    if problem is None:
        from nortpole.work.packs.api import passed_on_current_model

        ok, why = passed_on_current_model(db, task.pack_id, task.pack_version or "", v.manifest)
        if not ok:
            problem = f"the pack has not passed its evaluation on the model in use ({why})"
    if problem:
        record_audit(AuditAction.ROUTE_BLOCKED, AuditOutcome.DENIED, actor=user,
                     summary=f"Pack {task.pack_id} {task.pack_version} cannot run: {problem}", resource_type="task", resource_id=str(task.id))
        raise NortPoleError(NortPoleErrorCode.POLICY_BLOCKED, f"This pack cannot run here: {problem}.")


@router.post("/{task_id}/start")
def start_task(
    task_id: UUID,
    body: VersionOnly,
    user: User = Depends(require_permission(Permission.BASIC_ACCESS)),
    db_session: Session = Depends(get_session),
) -> TaskView:
    """The explicit start. Moves the draft to `planning` atomically (a duplicate start is refused) and returns at
    once. The plan is drafted in the background (`work/tasks/execution.py`); read the task again for the result."""
    from nortpole.work import run_queue

    refuse_over_limit(db_session, user)
    task = _start(db_session, task_id, user, body.version, "Started a task", run_step=None, run_heartbeat_at=None)
    run_queue.wake()
    return _view(task)


def _start(db: Session, task_id: UUID, user: User, version: int, summary: str, **values: object) -> NortPoleTask:
    _enforce_pack_requirements(db, _own(db, task_id, user), user)
    task = _move(db, task_id, user, version, TaskAction.START,
                 started_at=func.now(), plan=None, plan_error=None, plan_route=None, run_cancelled_at=None, **values)
    _audit(user, AuditAction.TASK_START, task, summary)
    return task


def plan_scheduled_task(db_session: Session, task_id: UUID, user: User, version: int) -> "tuple[NortPoleTask, PlanResult | None]":
    """Start a draft and draft its plan here, for a schedule: its worker records the outcome of the run. The
    heartbeat keeps the run queue from taking the plan too, and lets any server fail it if this worker dies."""
    from nortpole.work import run_queue
    from nortpole.work.tasks.execution import PLAN_RUNS, PLANNING

    task = _start(db_session, task_id, user, version, "Started a task (scheduled run)", run_step=PLANNING, run_heartbeat_at=func.now())
    job = run_queue.Job(id=task.id, attempt=task.version)
    with run_queue.beating(PLAN_RUNS, job, CURRENT_TENANT_ID_CONTEXTVAR.get()), counted_for(user, "scheduled_task_plan"):
        return write_plan(db_session, task, user)


def write_plan(db_session: Session, task: NortPoleTask, user: User) -> "tuple[NortPoleTask, PlanResult | None]":
    """Draft the plan of a task in `planning`, as its owner, and save it. Start and schedules share this, so both plan
    the same way. Returns the task and, when a plan was made, the planner's result (with its token counts). If the
    task was cancelled or given up meanwhile, the plan is dropped and the task is returned as it is now."""
    task_id, version = task.id, task.version
    result: PlanResult | None = None
    try:
        from nortpole.work.packs.agents import agent_for
        from nortpole.work.packs.guidance import guides_for
        agent = agent_for(db_session, task.pack_id, task.pack_version, task.pack_template)
        if agent is not None:
            from nortpole.work.tasks.planner import draft_agent_plan
            result = draft_agent_plan(db_session, user, task.title, task.request, task.desired_output, agent)
        else:
            guides = guides_for(db_session, task.pack_id, task.pack_version, task.pack_template)
            result = draft_plan(db_session, user, task.title, task.request, task.desired_output, guides)
        action, values = TaskAction.PLAN_READY, {"plan": result.steps, "plan_route": result.route_kind}
    except PlanError as e:
        action, values = TaskAction.PLAN_FAILED, {"plan_error": str(e)}
    except NortPoleError as e:
        # A policy block keeps its own audit record; tell the owner plainly.
        action, values = TaskAction.PLAN_FAILED, {"plan_error": e.detail}
    except Exception:
        logger.exception("task planning failed task_id=%s", task_id)
        action, values = TaskAction.PLAN_FAILED, {"plan_error": PLAN_CRASHED}
    if action is TaskAction.PLAN_FAILED:
        db_session.rollback()  # the failure may have left the session unusable
    try:
        return _move(db_session, task_id, user, version, action, run_step=None, **values), result
    except NortPoleError as e:
        if e.error_code is not NortPoleErrorCode.CONFLICT:
            raise
        db_session.rollback()
        logger.info("dropped the plan of a task that was cancelled or given up task_id=%s", task_id)
        return _own(db_session, task_id, user), None


@router.post("/{task_id}/plan/accept")
def accept_plan(
    task_id: UUID, body: VersionOnly,
    user: User = Depends(require_permission(Permission.BASIC_ACCESS)),
    db_session: Session = Depends(get_session),
) -> TaskView:
    task = _move(db_session, task_id, user, body.version, TaskAction.ACCEPT)
    _audit(user, AuditAction.TASK_PLAN_ACCEPT, task, f"Accepted a plan of {len(task.plan or [])} step(s)")
    return _view(task)


@router.post("/{task_id}/plan/revise")
def revise_plan(
    task_id: UUID, body: Revise,
    user: User = Depends(require_permission(Permission.BASIC_ACCESS)),
    db_session: Session = Depends(get_session),
) -> TaskView:
    """Back to an editable draft; the owner edits and starts again."""
    return _view(_move(db_session, task_id, user, body.version, TaskAction.REVISE,
                       revision_note=body.note.strip()[:MAX_TEXT] or None))


@router.post("/{task_id}/cancel")
def cancel_task(
    task_id: UUID, body: VersionOnly,
    user: User = Depends(require_permission(Permission.BASIC_ACCESS)),
    db_session: Session = Depends(get_session),
) -> TaskView:
    """Cancel a task, or only its run: then the accepted plan stays and can be run again. A plan or run in progress stops at
    its next step; a model call already sent may finish, but its result is dropped."""
    state = TaskState(_own(db_session, task_id, user).state)
    running = state is TaskState.RUNNING
    task = _move(db_session, task_id, user, body.version, TaskAction.RUN_STOP if running else TaskAction.CANCEL,
                 **({"run_step": None, "run_cancelled_at": func.now()} if running or state is TaskState.PLANNING else {}))
    _audit(user, AuditAction.TASK_CANCEL, task, "Cancelled a task run" if running else "Cancelled a task")
    return _view(task)


@router.post("/{task_id}/run")
def run_task(
    task_id: UUID,
    body: VersionOnly,
    user: User = Depends(require_permission(Permission.BASIC_ACCESS)),
    db_session: Session = Depends(get_session),
) -> TaskView:
    """Queue an accepted plan (or retry a failed run) and return at once, with the task `running`. The run happens in
    the background, as the owner (`work/tasks/execution.py`); read the task again for its progress and result. The
    move to running is atomic, so the same run cannot start twice."""
    from nortpole.work import run_queue

    _enforce_pack_requirements(db_session, _own(db_session, task_id, user), user)
    refuse_over_limit(db_session, user)
    task = _move(db_session, task_id, user, body.version, TaskAction.RUN,
                 run_error=None, run_step=None, run_heartbeat_at=None, run_cancelled_at=None)
    _audit(user, AuditAction.TASK_RUN, task, "Started a task run")
    run_queue.wake()
    return _view(task)


class Approve(BaseModel):
    version: int
    # The fingerprint of the draft the owner looked at. A different draft is refused.
    draft_hash: str


class ExportResult(BaseModel):
    task: TaskView
    filename: str
    markdown: str


@router.post("/{task_id}/approve")
def approve_draft(
    task_id: UUID, body: Approve,
    user: User = Depends(require_permission(Permission.BASIC_ACCESS)),
    db_session: Session = Depends(get_session),
) -> TaskView:
    """Approve one exact draft. The approval names the draft's fingerprint, so
    a draft that changed since the owner read it cannot be approved by mistake."""
    task = _own(db_session, task_id, user)
    _refuse_if_withheld(task)
    if (pending := open_unsupported(task.draft_claims)):
        raise NortPoleError(
            NortPoleErrorCode.CONFLICT,
            f"Decide on {pending} unsupported claim(s) first: keep each one as unsupported, or remove it.",
        )
    if not task.draft_hash or task.draft_hash != body.draft_hash:
        raise NortPoleError(NortPoleErrorCode.CONFLICT, "The draft changed since you read it. Reload and review it again.")
    if task.review_rules:
        from nortpole.work.packs.review_rules import blocking_failures, evaluate

        checked = checking.with_results(task.draft_claims, task.draft_sources, task.draft_check)
        failed = blocking_failures(evaluate(task.review_rules, task.draft_text, task.draft_sources, checked))
        if failed:
            _audit(user, AuditAction.TASK_APPROVE, task, f"Approval refused: {len(failed)} pack review rule(s) not met", AuditOutcome.DENIED)
            raise NortPoleError(NortPoleErrorCode.CONFLICT,
                                "The pack's review rules are not met: " + "; ".join(f["message"] for f in failed))
    task = _move(db_session, task_id, user, body.version, TaskAction.APPROVE,
                 approved_hash=body.draft_hash, approved_at=func.now())
    _audit(user, AuditAction.TASK_APPROVE, task, f"Approved draft {body.draft_hash[:12]}",
           details={"claims": checking.counts(task.draft_claims, task.draft_sources, task.draft_check)})
    return _view(task)


@router.post("/{task_id}/export")
def export_draft(
    task_id: UUID, body: VersionOnly,
    user: User = Depends(require_permission(Permission.BASIC_ACCESS)),
    db_session: Session = Depends(get_session),
) -> ExportResult:
    """Export the approved draft as Markdown, after re-checking access to every
    source it was written from. Withheld if any is no longer open to the owner."""
    task = _own(db_session, task_id, user)
    if TaskState(task.state) is not TaskState.APPROVED or task.version != body.version:
        raise NortPoleError(NortPoleErrorCode.CONFLICT, "Only the approved draft you are looking at can be exported.")
    if task.approved_hash != draft_fingerprint(task.draft_text or "", task.draft_sources, task.draft_claims):
        raise NortPoleError(NortPoleErrorCode.CONFLICT, "The draft no longer matches what was approved.")
    check = recheck_sources(db_session, user, task.draft_sources)
    if check.withheld:
        _audit(user, AuditAction.TASK_EXPORT, task,
               f"Export withheld: {check.withheld} source(s) no longer open", AuditOutcome.DENIED)
        raise NortPoleError(
            NortPoleErrorCode.INSUFFICIENT_PERMISSIONS,
            f"Export withheld: you can no longer open {check.withheld} of the sources this draft was written from. "
            "Redraft the task or ask for access again.",
        )
    db_session.execute(
        update(NortPoleTask).where(NortPoleTask.id == task_id).values(exported_at=func.now())
        .execution_options(synchronize_session=False)
    )
    db_session.commit()
    db_session.expire_all()
    task = _own(db_session, task_id, user)
    _audit(user, AuditAction.TASK_EXPORT, task, "Exported an approved draft")
    safe = "".join(ch if ch.isalnum() or ch in "-_ " else "" for ch in task.title).strip().replace(" ", "-")[:60] or "task"
    return ExportResult(task=_view(task), filename=f"{safe}.md",
                        markdown=to_markdown(
                            task.title,
                            visible_text(task.draft_claims, label_unsupported=True) if task.draft_claims else (task.draft_text or ""),
                            task.draft_sources,
                        ))


MAX_REASON = 300


class ClaimDecision(BaseModel):
    version: int
    # None takes an earlier decision back.
    decision: str | None
    # Why a sentence stays although the check did not confirm it. Shown in the export.
    reason: str = ""

    @field_validator("reason")
    @classmethod
    def _r(cls, v: str) -> str:
        v = " ".join(v.split()).replace("|", "/")  # one line, and no table cell of its own
        if len(v) > MAX_REASON:
            raise ValueError(f"A reason can be at most {MAX_REASON} characters.")
        return v

    @field_validator("decision")
    @classmethod
    def _d(cls, v: str | None) -> str | None:
        if v not in (KEEP, REMOVE, None):
            raise ValueError("Choose keep or remove.")
        return v


@router.post("/{task_id}/claims/{claim_index}")
def decide_claim(
    task_id: UUID, claim_index: int, body: ClaimDecision,
    user: User = Depends(require_permission(Permission.BASIC_ACCESS)),
    db_session: Session = Depends(get_session),
) -> TaskView:
    """Keep or remove a claim that has no source, or that the check did not confirm, or take that decision back.
    Kept ones are labelled in the export; one that cites a source is kept only with a
    written reason. Either way the draft's fingerprint changes."""
    task = _own(db_session, task_id, user)
    _refuse_if_withheld(task)
    if TaskState(task.state) is not TaskState.DRAFT_READY:
        raise NortPoleError(NortPoleErrorCode.CONFLICT, "Claims can only be reviewed on a draft that is ready.")
    claims = [dict(c) for c in (task.draft_claims or [])]
    target = next((c for c in claims if c["i"] == claim_index), None)
    if target is None:
        raise NortPoleError(NortPoleErrorCode.NOT_FOUND, "Claim not found.")
    sources = [dict(x) for x in (task.draft_sources or [])]
    if target["status"] == "supported":
        if checking.result_of(target, sources, task.draft_check)["result"] == checker.SUPPORTED:
            raise NortPoleError(NortPoleErrorCode.INVALID_INPUT, "The check found this claim in its source, so it needs no decision.")
        if body.decision == KEEP and not body.reason:
            raise NortPoleError(NortPoleErrorCode.INVALID_INPUT, "Write why this claim can stay.")
        target["reason"] = body.reason if body.decision == KEEP else None
    elif target["status"] != "unsupported":
        raise NortPoleError(NortPoleErrorCode.INVALID_INPUT, "Only claims need a decision.")
    target["decision"] = body.decision
    _mark_cited(sources, claims)
    text_now = visible_text(claims)
    result = db_session.execute(
        update(NortPoleTask)
        .where(NortPoleTask.id == task_id, NortPoleTask.owner_id == user.id,
               NortPoleTask.state == TaskState.DRAFT_READY.value, NortPoleTask.version == body.version)
        .values(draft_claims=claims, draft_text=text_now, draft_sources=sources,
                draft_hash=draft_fingerprint(text_now, sources, claims),
                version=NortPoleTask.version + 1, updated_at=func.now())
        .execution_options(synchronize_session=False)
    )
    if result.rowcount != 1:
        db_session.rollback()
        raise NortPoleError(NortPoleErrorCode.CONFLICT, CHANGED)
    db_session.commit()
    db_session.expire_all()
    return _view(_own(db_session, task_id, user))


def _mark_cited(sources: list[dict], claims: list[dict]) -> None:
    """A source counts as cited only while a sentence that is still in the draft cites it."""
    cited = {n for c in claims if c.get("decision") != REMOVE for n in c["cites"]}
    for s in sources:
        s["cited"] = int(s["n"]) in cited


@router.post("/{task_id}/check")
def check_draft_claims(
    task_id: UUID, body: VersionOnly,
    user: User = Depends(require_permission(Permission.BASIC_ACCESS)),
    db_session: Session = Depends(get_session),
) -> TaskView:
    """Check the sentences that have no result yet: edited ones, and those an earlier check did not get to. Returns
    at once; the check runs in the background and the draft goes back to its owner, whatever the outcome."""
    from nortpole.work import run_queue

    task = _own(db_session, task_id, user)
    _refuse_if_withheld(task)
    if checker.mode() == "off":
        raise NortPoleError(NortPoleErrorCode.CONFLICT, "An administrator turned off checking claims.")
    if TaskState(task.state) is TaskState.DRAFT_READY and not checking.missing(task.draft_claims, task.draft_sources, task.draft_check):
        raise NortPoleError(NortPoleErrorCode.CONFLICT, "Everything in this draft is already checked.")
    if checker.mode() == "full":  # what code checks costs nothing
        refuse_over_limit(db_session, user)
    task = _move(db_session, task_id, user, body.version, TaskAction.CHECK, run_step=None, run_heartbeat_at=None,
                 draft_check=checking.repeat(task.draft_check))
    run_queue.wake()
    return _view(task)


@router.post("/{task_id}/check/stop")
def stop_draft_check(
    task_id: UUID, body: VersionOnly,
    user: User = Depends(require_permission(Permission.BASIC_ACCESS)),
    db_session: Session = Depends(get_session),
) -> TaskView:
    """Stop checking and go on with the draft. Results found so far stay; the rest is not checked. Sentences that were sent
    back stay as they were."""
    values: dict[str, Any] = {}
    record = _own(db_session, task_id, user).draft_check
    if repair.waiting(record):
        values["draft_check"] = {**(record or {}), "repair": {"status": "stopped"}}
    return _view(_move(db_session, task_id, user, body.version, TaskAction.CHECK_STOP, run_step=None, **values))


class RepairRequest(BaseModel):
    version: int
    claims: list[int] = Field(min_length=1, max_length=repair.MAX_SENTENCES)
    # What the owner wants, in their words. It reaches the model as a wish, below the rules about sources.
    note: str = Field(default="", max_length=repair.MAX_NOTE)


@router.post("/{task_id}/repair")
def repair_draft(
    task_id: UUID, body: RepairRequest,
    user: User = Depends(require_permission(Permission.BASIC_ACCESS)),
    db_session: Session = Depends(get_session),
) -> TaskView:
    """Send sentences back to be rewritten from the sources of this run. Returns at once. In the background only these
    sentences are replaced or marked as removed, the new ones are checked, and the result is saved as a new version. If it
    fails or is stopped, the draft stays as it is."""
    from nortpole.work import run_queue

    task = _own(db_session, task_id, user)
    _refuse_if_withheld(task)
    if not repair.enabled():
        raise NortPoleError(NortPoleErrorCode.CONFLICT, "An administrator turned off rewriting sentences.")
    if not task.draft_sources:
        raise NortPoleError(NortPoleErrorCode.CONFLICT, "This draft has no source to rewrite a sentence from.")
    can = {c["i"] for c in (task.draft_claims or []) if repair.can_repair(c)}
    # An outdated page names other sentences: that is refused below, as a change since it was opened.
    if task.version == body.version and not set(body.claims) <= can:
        raise NortPoleError(NortPoleErrorCode.INVALID_INPUT, "Choose sentences that are still in the draft.")
    refuse_over_limit(db_session, user)
    record = {**checking.repeat(task.draft_check),
              "repair": {"status": "waiting", "claims": sorted(set(body.claims)), "note": " ".join(body.note.split())}}
    task = _move(db_session, task_id, user, body.version, TaskAction.CHECK, run_step=None, run_heartbeat_at=None, draft_check=record)
    run_queue.wake()
    return _view(task)


class Restore(BaseModel):
    version: int
    draft_version: int


@router.post("/{task_id}/draft/restore")
def restore_draft_version(
    task_id: UUID, body: Restore,
    user: User = Depends(require_permission(Permission.BASIC_ACCESS)),
    db_session: Session = Depends(get_session),
) -> TaskView:
    """Go back to an earlier version of the draft. It becomes a new version, so nothing is lost and a new approval is needed."""
    task = _own(db_session, task_id, user)
    _refuse_if_withheld(task)
    if TaskState(task.state) is not TaskState.DRAFT_READY:
        raise NortPoleError(NortPoleErrorCode.CONFLICT, "Only a draft that is ready can be changed.")
    old = next((x for x in (task.draft_versions or []) if x["v"] == body.draft_version), None)
    if old is None:
        raise NortPoleError(NortPoleErrorCode.NOT_FOUND, "There is no such version of this draft.")
    claims = carry_decisions(split_claims(old["text"]), task.draft_claims)
    if visible_text(claims) == task.draft_text:
        raise NortPoleError(NortPoleErrorCode.CONFLICT, "The draft already reads like this version.")
    return _save_version(db_session, task_id, user, body.version, new_version(task, claims, "restored", restored=body.draft_version))


MAX_DRAFT = 20000


class DraftEdit(BaseModel):
    version: int
    text: str

    @field_validator("text")
    @classmethod
    def _t(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("The draft cannot be empty.")
        if len(v) > MAX_DRAFT:
            raise ValueError(f"A draft can be at most {MAX_DRAFT} characters.")
        return v


@router.put("/{task_id}/draft")
def edit_ready_draft(
    task_id: UUID, body: DraftEdit,
    user: User = Depends(require_permission(Permission.BASIC_ACCESS)),
    db_session: Session = Depends(get_session),
) -> TaskView:
    """Save an edited draft as a new version. Citations may name only sources
    this run had; claims are re-checked, and only the decision to keep a
    sentence carries over, while its text is unchanged. Any earlier approval no longer applies, because the
    fingerprint changes."""
    task = _own(db_session, task_id, user)
    _refuse_if_withheld(task)
    if TaskState(task.state) is not TaskState.DRAFT_READY:
        raise NortPoleError(NortPoleErrorCode.CONFLICT, "Only a draft that is ready can be edited.")
    sources = [dict(x) for x in (task.draft_sources or [])]
    valid = {int(x["n"]) for x in sources}
    if bad := unknown_citations(body.text, valid):
        raise NortPoleError(
            NortPoleErrorCode.INVALID_INPUT,
            "These citations do not match a source of this run: " + ", ".join(f"[{n}]" for n in bad),
        )
    claims = carry_decisions(split_claims(body.text), task.draft_claims)
    return _save_version(db_session, task_id, user, body.version, new_version(task, claims, "owner", text=body.text))


def new_version(task: NortPoleTask, claims: list[dict], by: str, *, text: str | None = None, **about: Any) -> dict[str, Any]:
    """The values that make `claims` the next version of the draft. The fingerprint changes, so no earlier approval covers it.

    Without `text`, the version it replaces is first added to the history as it stands, if the owner's decisions changed it
    since it was saved. So the owner can go back to exactly what was there."""
    sources = [dict(x) for x in (task.draft_sources or [])]
    _mark_cited(sources, claims)
    text_now = visible_text(claims)
    fp = draft_fingerprint(text_now, sources, claims)
    now = datetime.datetime.now(datetime.timezone.utc).isoformat()
    history, v = list(task.draft_versions or []), task.draft_version or 1
    if text is None and (not history or history[-1]["text"] != task.draft_text):
        v += 1
        history.append({"v": v, "by": "owner", "text": task.draft_text, "hash": task.draft_hash, "at": now})
    history.append({"v": v + 1, "by": by, "text": text_now if text is None else text, "hash": fp, "at": now, **about})
    return {"draft_text": text_now, "draft_claims": claims, "draft_sources": sources, "draft_hash": fp,
            "draft_version": v + 1, "draft_versions": history}


def _save_version(db_session: Session, task_id: UUID, user: User, version: int, values: dict[str, Any]) -> TaskView:
    """Save a version that the owner made. How an earlier rewrite ended is no longer about this text."""
    record = _own(db_session, task_id, user).draft_check
    if record and record.get("repair"):
        values = {**values, "draft_check": {**record, "repair": None}}
    result = db_session.execute(
        update(NortPoleTask)
        .where(NortPoleTask.id == task_id, NortPoleTask.owner_id == user.id,
               NortPoleTask.state == TaskState.DRAFT_READY.value, NortPoleTask.version == version)
        .values(**values, version=NortPoleTask.version + 1, updated_at=func.now())
        .execution_options(synchronize_session=False)
    )
    if result.rowcount != 1:
        db_session.rollback()
        raise NortPoleError(NortPoleErrorCode.CONFLICT, CHANGED)
    db_session.commit()
    db_session.expire_all()
    return _view(_own(db_session, task_id, user))
