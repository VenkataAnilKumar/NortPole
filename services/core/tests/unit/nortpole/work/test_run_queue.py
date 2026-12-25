"""The background runner's own rules, without a database."""

import threading
import time
from unittest.mock import patch

import pytest

from nortpole.work import run_queue
from nortpole.work.run_queue import Job
from nortpole.work.tasks.states import TaskAction, TaskState, next_state


class Kind:
    """Jobs from a list, in place of a table."""

    def __init__(self, jobs=(), slots=None, run=None, name="fake") -> None:  # type: ignore[no-untyped-def]
        self.name = name
        self.jobs, self.slots, self.run = list(jobs), slots, run
        self.done: list[int] = []
        self.interrupted: list[int] = []
        self.beats = 0
        self.alive = True

    def claim(self):  # type: ignore[no-untyped-def]
        return Job(self.jobs.pop(0), 1) if self.jobs else None

    def beat(self, job) -> bool:  # type: ignore[no-untyped-def]
        self.beats += 1
        return self.alive

    def execute(self, job, stopped) -> None:  # type: ignore[no-untyped-def]
        if self.run:
            self.run(job, stopped)
        self.done.append(job.id)

    def interrupt(self, job) -> None:  # type: ignore[no-untyped-def]
        self.interrupted.append(job.id)

    def recover(self) -> int:
        return 0


def _until(check) -> bool:  # type: ignore[no-untyped-def]
    end = time.monotonic() + 5
    while time.monotonic() < end:
        if check():
            return True
        time.sleep(0.01)
    return False


@pytest.fixture()
def running():  # type: ignore[no-untyped-def]
    """Start the real threads on fake kinds."""
    patches = []

    def go(*kinds, threads=1):  # type: ignore[no-untyped-def]
        for p in (patch.object(run_queue, "_kinds", return_value=list(kinds)), patch.object(run_queue, "_tenants", return_value=["public"]),
                  patch.object(run_queue, "threads_configured", return_value=threads)):
            p.start()
            patches.append(p)
        run_queue.start()

    yield go
    run_queue.stop()
    for p in patches:
        p.stop()


def test_a_click_starts_the_run_without_waiting_for_the_next_poll(running) -> None:  # type: ignore[no-untyped-def]
    kind = Kind()
    with patch.object(run_queue, "POLL_SECONDS", 60):
        running(kind)
        time.sleep(0.1)
        kind.jobs.append(7)
        run_queue.wake()
        assert _until(lambda: kind.done == [7])


def test_a_click_while_a_thread_is_looking_is_not_missed(running) -> None:  # type: ignore[no-untyped-def]
    kind = Kind()
    empty_look, queued = threading.Event(), threading.Event()
    real = kind.claim

    def claim():  # type: ignore[no-untyped-def]
        job = real()
        if job is None and not queued.is_set():
            empty_look.set()  # it saw nothing; the click comes before it goes to sleep
            queued.wait(5)
        return job

    kind.claim = claim  # type: ignore[method-assign]
    with patch.object(run_queue, "POLL_SECONDS", 60):
        running(kind)
        assert empty_look.wait(5)
        kind.jobs.append(8)
        run_queue.wake()
        queued.set()
        assert _until(lambda: kind.done == [8])


def test_a_job_that_crashes_does_not_end_the_thread(running) -> None:  # type: ignore[no-untyped-def]
    def run(job, stopped) -> None:  # type: ignore[no-untyped-def]
        if job.id == 1:
            raise RuntimeError("boom")

    kind = Kind([1, 2], run=run)
    with patch.object(run_queue, "POLL_SECONDS", 0.05):
        running(kind)
        assert _until(lambda: kind.done == [2])


def test_an_evaluation_leaves_a_thread_for_tasks(running) -> None:  # type: ignore[no-untyped-def]
    hold = threading.Event()
    evaluations = Kind([1, 2], slots=threading.Semaphore(1), run=lambda *_: hold.wait(5))
    tasks = Kind()
    with patch.object(run_queue, "POLL_SECONDS", 0.05):
        running(tasks, evaluations, threads=2)
        assert _until(lambda: evaluations.jobs == [2])
        tasks.jobs.append(3)
        run_queue.wake()
        try:
            assert _until(lambda: tasks.done == [3]) and evaluations.jobs == [2]
        finally:
            hold.set()
        assert _until(lambda: sorted(evaluations.done) == [1, 2]), "the second one follows"


def test_long_runs_do_not_hold_up_a_plan(running) -> None:  # type: ignore[no-untyped-def]
    hold = threading.Event()
    runs, plans = Kind([1, 2], run=lambda *_: hold.wait(5)), Kind(name=run_queue.PLAN)
    with patch.object(run_queue, "POLL_SECONDS", 60):
        running(plans, runs, threads=2)
        assert _until(lambda: not runs.jobs)
        plans.jobs.append(3)
        run_queue.wake()
        try:
            assert _until(lambda: plans.done == [3]) and runs.done == []
        finally:
            hold.set()


def test_the_heartbeat_continues_during_a_slow_call_and_tells_when_the_job_is_lost() -> None:
    seen: list[bool] = []

    def run(job, stopped) -> None:  # type: ignore[no-untyped-def]
        assert _until(lambda: kind.beats >= 2)
        seen.append(stopped())
        kind.alive = False
        assert _until(stopped)
        seen.append(stopped())

    kind = Kind([1], run=run)
    with patch.object(run_queue, "_kinds", return_value=[kind]), patch.object(run_queue, "BEAT_SECONDS", 0.02):
        assert run_queue.run_one("public")
    assert seen == [False, True]


def test_stopping_reports_the_unfinished_job(running) -> None:  # type: ignore[no-untyped-def]
    started, hold = threading.Event(), threading.Event()
    kind = Kind([5], run=lambda *_: (started.set(), hold.wait(5)))
    running(kind)
    assert started.wait(5)
    run_queue.stop()
    hold.set()
    assert kind.interrupted == [5]


@pytest.mark.parametrize(("value", "threads"), [(None, 2), ("0", 0), ("5", 5), ("-1", 0), ("many", 2)])
def test_threads_setting(monkeypatch, value, threads) -> None:  # type: ignore[no-untyped-def]
    if value is None:
        monkeypatch.delenv("NORTPOLE_RUN_THREADS", raising=False)
    else:
        monkeypatch.setenv("NORTPOLE_RUN_THREADS", value)
    assert run_queue.threads_configured() == threads


def test_a_dead_server_is_told_from_a_slow_model() -> None:
    assert run_queue.STALE_SECONDS >= 10 * run_queue.BEAT_SECONDS


def test_a_plan_being_drafted_can_only_be_cancelled_by_its_owner() -> None:
    assert next_state(TaskState.PLANNING, TaskAction.CANCEL) is TaskState.CANCELLED
    for action in (TaskAction.START, TaskAction.REVISE, TaskAction.ACCEPT, TaskAction.RUN):
        with pytest.raises(Exception, match="cannot"):
            next_state(TaskState.PLANNING, action)


def test_a_running_task_can_be_stopped_but_not_edited_ended_or_started_again() -> None:
    assert next_state(TaskState.RUNNING, TaskAction.RUN_STOP) is TaskState.PLAN_ACCEPTED
    for action in (TaskAction.CANCEL, TaskAction.RUN, TaskAction.REVISE, TaskAction.APPROVE, TaskAction.START):
        with pytest.raises(Exception, match="cannot"):
            next_state(TaskState.RUNNING, action)
