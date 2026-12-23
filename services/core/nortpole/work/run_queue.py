"""Runs long work outside the web request: plans, task runs, claim checks and pack evaluations.

The saved row is the job, so nothing can be lost between a click and its run, and one
mechanism serves every setup, with or without background workers. Each API process
starts a few threads, one of them only for plans: a person waits for a plan at the
screen, and long runs must not hold it up. A thread claims the oldest waiting row with one conditional
update, so two threads or two servers never run the same job.

While a job runs, a timer renews its heartbeat, also during a slow model call. A job
whose heartbeat stops (the server died) is marked failed by any server and can be
started again. Every write names the attempt it belongs to: the result of a stopped or
replaced attempt matches no row and is dropped.
"""

from __future__ import annotations

import os
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any, Protocol

from sqlalchemy.orm import Session

from nortpole.utils.logger import setup_logger
from shared_configs.contextvars import CURRENT_TENANT_ID_CONTEXTVAR

logger = setup_logger()

BEAT_SECONDS = 15.0
STALE_SECONDS = 180.0  # twelve missed beats
POLL_SECONDS = 5.0  # a click wakes this process at once; polling finds what another process queued
RECOVER_SECONDS = 30.0
PLAN = "plan"  # the kind that has a thread of its own


@dataclass(frozen=True)
class Job:
    id: Any
    attempt: int


class JobKind(Protocol):
    name: str
    # How many of this kind may run at once in one process; None for no limit of its own.
    slots: threading.Semaphore | None

    def claim(self) -> Job | None: ...
    def beat(self, job: Job) -> bool:
        """Renew the heartbeat. False when this attempt is no longer the current one."""
        ...

    def execute(self, job: Job, stopped: Callable[[], bool]) -> None: ...
    def interrupt(self, job: Job) -> None:
        """This process is shutting down: record that the job did not finish."""
        ...

    def recover(self) -> int:
        """Fail jobs whose server died. Returns how many."""
        ...


def threads_configured() -> int:
    """How many runs one API process works on at once, besides one plan. 0 is the administrator's off switch: runs then wait."""
    try:
        return max(0, int(os.environ.get("NORTPOLE_RUN_THREADS", "2")))
    except ValueError:
        return 2


def _kinds() -> list[JobKind]:
    from nortpole.work.packs.evaluation_runs import EVALUATION_RUNS
    from nortpole.work.tasks.execution import CHECK_RUNS, PLAN_RUNS, TASK_RUNS

    # Checks before new runs: their draft is already on the owner's screen.
    return [PLAN_RUNS, CHECK_RUNS, TASK_RUNS, EVALUATION_RUNS]


def _plan_kinds() -> list[JobKind]:
    return [kind for kind in _kinds() if kind.name == PLAN]


_wake = threading.Condition()
_queued = 0  # counts wake-ups, so one that comes while a thread is looking is not missed
_stopping = threading.Event()
_threads: list[threading.Thread] = []
_active: dict[int, tuple[JobKind, Job, str]] = {}
_active_lock = threading.Lock()


def release_connection(db: Session | None) -> None:
    """Give the database connection back before a slow model call, so waiting runs cannot use up the pool. The session
    stays usable: it takes a connection again when it next needs one."""
    if db is not None:
        db.commit()


def wake() -> None:
    """Something was queued: look now instead of at the next poll."""
    global _queued
    with _wake:
        _queued += 1
        _wake.notify_all()


@contextmanager
def beating(kind: JobKind, job: Job, tenant_id: str) -> Iterator[Callable[[], bool]]:
    done = threading.Event()
    lost = threading.Event()

    def loop() -> None:
        CURRENT_TENANT_ID_CONTEXTVAR.set(tenant_id)
        while not done.wait(BEAT_SECONDS):
            try:
                if not kind.beat(job):
                    lost.set()
                    return
            except Exception:
                logger.exception("heartbeat failed kind=%s id=%s", kind.name, job.id)

    t = threading.Thread(target=loop, daemon=True, name=f"run-heartbeat-{kind.name}")
    t.start()
    try:
        yield lost.is_set
    finally:
        done.set()
        t.join(timeout=5)


def run_one(tenant_id: str, plans_only: bool = False) -> bool:
    """Claim and run one waiting job. False when there is nothing to do."""
    for kind in _plan_kinds() if plans_only else _kinds():
        if kind.slots is not None and not kind.slots.acquire(blocking=False):
            continue
        try:
            job = kind.claim()
            if job is None:
                continue
            key = threading.get_ident()
            with _active_lock:
                _active[key] = (kind, job, tenant_id)
            try:
                with beating(kind, job, tenant_id) as stopped:
                    kind.execute(job, stopped)
            finally:
                with _active_lock:
                    _active.pop(key, None)
            return True
        finally:
            if kind.slots is not None:
                kind.slots.release()
    return False


def recover() -> int:
    failed = 0
    for kind in _kinds():
        try:
            failed += kind.recover()
        except Exception:
            logger.exception("run recovery failed kind=%s", kind.name)
    return failed


def _tenants() -> list[str]:
    from nortpole.db.engine.tenant_utils import get_all_tenant_ids

    return get_all_tenant_ids()


def _loop(plans_only: bool = False) -> None:
    while not _stopping.is_set():
        worked = False
        seen = _queued
        try:
            for tenant_id in _tenants():
                CURRENT_TENANT_ID_CONTEXTVAR.set(tenant_id)
                worked = run_one(tenant_id, plans_only) or worked
                if _stopping.is_set():
                    return
        except Exception:
            # A database that is briefly away must not end the thread, nor be asked again without a pause.
            logger.exception("run queue: unexpected error")
            worked = False
        if not worked:
            with _wake:
                _wake.wait_for(lambda: _queued != seen or _stopping.is_set(), timeout=POLL_SECONDS)


def _recovery_loop() -> None:
    """Recovery has its own thread, so it still runs while every other thread is busy."""
    while not _stopping.wait(RECOVER_SECONDS):
        try:
            for tenant_id in _tenants():
                CURRENT_TENANT_ID_CONTEXTVAR.set(tenant_id)
                recover()
        except Exception:
            logger.exception("run queue: recovery failed")


def start() -> None:
    n = threads_configured()
    if n == 0:
        logger.warning("NORTPOLE_RUN_THREADS is 0: this process will not draft plans, run tasks or evaluate packs")
        return
    _stopping.clear()
    targets = [threading.Thread(target=_loop, daemon=True, name=f"run-queue-{i}") for i in range(n)]
    targets.append(threading.Thread(target=_loop, args=(True,), daemon=True, name="run-queue-plans"))
    targets.append(threading.Thread(target=_recovery_loop, daemon=True, name="run-queue-recovery"))
    for t in targets:
        t.start()
    _threads.extend(targets)
    logger.info("run queue started with %d thread(s)", n)


def stop() -> None:
    """Stop taking work. A job still running cannot finish, so say so now instead of after the heartbeat runs out."""
    _stopping.set()
    with _wake:
        _wake.notify_all()
    with _active_lock:
        active = list(_active.values())
    for kind, job, tenant_id in active:
        try:
            CURRENT_TENANT_ID_CONTEXTVAR.set(tenant_id)
            kind.interrupt(job)
        except Exception:
            logger.exception("could not record an interrupted run kind=%s id=%s", kind.name, job.id)
    for t in _threads:
        t.join(timeout=2)
    _threads.clear()
