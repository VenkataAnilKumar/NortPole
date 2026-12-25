"""Task states and the moves between them. Pure; no database."""

from enum import Enum


class TaskState(str, Enum):
    DRAFT = "draft"  # editable; nothing runs
    PLANNING = "planning"  # started: waiting for a free runner, then a plan is being drafted
    PLAN_REVIEW = "plan_review"  # the owner reviews the proposed plan
    PLAN_ACCEPTED = "plan_accepted"  # the owner accepted; the run comes next
    PLAN_FAILED = "plan_failed"  # no plan could be made; can be edited and restarted
    RUNNING = "running"  # waiting for a free runner, then gathering evidence and drafting
    REWORKING = "reworking"  # a draft exists and can be read; its claims are being checked, so it cannot be changed or approved
    DRAFT_READY = "draft_ready"  # a cited draft waits for the owner
    RUN_FAILED = "run_failed"  # the run stopped; can be retried
    APPROVED = "approved"  # the owner approved one exact draft; export is separate
    CANCELLED = "cancelled"
    SUPERSEDED = "superseded"  # a scheduled run's plan, replaced by the next run before it was accepted


class TaskAction(str, Enum):
    START = "start"
    PLAN_READY = "plan_ready"
    PLAN_FAILED = "plan_failed"
    ACCEPT = "accept"
    REVISE = "revise"
    CANCEL = "cancel"
    RUN = "run"
    DRAFT_DONE = "draft_done"  # nothing to check: straight to the owner
    DRAFT_WRITTEN = "draft_written"  # the check comes next
    CHECK = "check"  # the owner asks for the missing results
    CHECK_DONE = "check_done"  # also when the check failed: what is missing shows as not checked
    CHECK_STOP = "check_stop"
    RUN_FAILED = "run_failed"
    RUN_STOP = "run_stop"  # the owner cancels a run: the accepted plan stays
    APPROVE = "approve"
    SUPERSEDE = "supersede"


ALLOWED: dict[tuple[TaskState, TaskAction], TaskState] = {
    (TaskState.DRAFT, TaskAction.START): TaskState.PLANNING,
    (TaskState.DRAFT, TaskAction.CANCEL): TaskState.CANCELLED,
    (TaskState.PLANNING, TaskAction.PLAN_READY): TaskState.PLAN_REVIEW,
    (TaskState.PLANNING, TaskAction.PLAN_FAILED): TaskState.PLAN_FAILED,
    (TaskState.PLANNING, TaskAction.CANCEL): TaskState.CANCELLED,
    (TaskState.PLAN_REVIEW, TaskAction.ACCEPT): TaskState.PLAN_ACCEPTED,
    (TaskState.PLAN_REVIEW, TaskAction.REVISE): TaskState.DRAFT,
    (TaskState.PLAN_REVIEW, TaskAction.CANCEL): TaskState.CANCELLED,
    (TaskState.PLAN_REVIEW, TaskAction.SUPERSEDE): TaskState.SUPERSEDED,
    (TaskState.PLAN_FAILED, TaskAction.REVISE): TaskState.DRAFT,
    (TaskState.PLAN_FAILED, TaskAction.CANCEL): TaskState.CANCELLED,
    (TaskState.PLAN_ACCEPTED, TaskAction.RUN): TaskState.RUNNING,
    (TaskState.PLAN_ACCEPTED, TaskAction.CANCEL): TaskState.CANCELLED,
    (TaskState.RUNNING, TaskAction.DRAFT_DONE): TaskState.DRAFT_READY,
    (TaskState.RUNNING, TaskAction.DRAFT_WRITTEN): TaskState.REWORKING,
    (TaskState.REWORKING, TaskAction.CHECK_DONE): TaskState.DRAFT_READY,
    (TaskState.REWORKING, TaskAction.CHECK_STOP): TaskState.DRAFT_READY,
    (TaskState.DRAFT_READY, TaskAction.CHECK): TaskState.REWORKING,
    (TaskState.RUNNING, TaskAction.RUN_FAILED): TaskState.RUN_FAILED,
    (TaskState.RUNNING, TaskAction.RUN_STOP): TaskState.PLAN_ACCEPTED,
    (TaskState.RUN_FAILED, TaskAction.RUN): TaskState.RUNNING,
    (TaskState.RUN_FAILED, TaskAction.CANCEL): TaskState.CANCELLED,
    (TaskState.DRAFT_READY, TaskAction.CANCEL): TaskState.CANCELLED,
    (TaskState.DRAFT_READY, TaskAction.APPROVE): TaskState.APPROVED,
    (TaskState.DRAFT_READY, TaskAction.REVISE): TaskState.DRAFT,
}

EDITABLE = frozenset({TaskState.DRAFT})


class InvalidTransition(Exception):
    def __init__(self, state: TaskState, action: TaskAction) -> None:
        super().__init__(f"A task that is {state.value.replace('_', ' ')} cannot {action.value.replace('_', ' ')}.")
        self.state = state
        self.action = action


def next_state(state: TaskState, action: TaskAction) -> TaskState:
    try:
        return ALLOWED[(state, action)]
    except KeyError:
        raise InvalidTransition(state, action) from None
