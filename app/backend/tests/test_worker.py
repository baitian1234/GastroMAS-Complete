from __future__ import annotations

import importlib
import importlib.util
import re
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

import gastromas_api.repository as repository_module
from gastromas_api.agent.runtime import AgentCase, AgentRunError, AnalysisResult
from gastromas_api.repository import Repository, RepositoryStateError
from gastromas_api.service import CaseService
from gastromas_api.worker import AnalysisWorker, WorkerError
from test_case_service import analysis_fixture


PROGRESS_PATH = (
    ("retrieving", 10),
    ("evidence", 25),
    ("mechanism", 50),
    ("diagnosis", 72),
    ("critic", 90),
    ("finalizing", 95),
)
VALID_ANSWERS = {
    "chief_complaint": "腹痛两天，手机号13800138000",
    "duration": "d1_3",
    "red_flags": ["none"],
    "medication": "none",
    "age": 42,
    "sex": "unknown",
}


def submitted(service: CaseService, suffix: str = "001"):
    case = service.create_case("web", f"create-worker-{suffix}")
    saved = service.save_answers(case.id, VALID_ANSWERS, case.revision)
    return service.submit(
        case.id,
        f"submit-worker-{suffix}",
        expected_revision=saved.revision,
    )


def wait_until(predicate: Callable[[], bool], timeout: float = 2.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.01)
    assert predicate()


def new_analysis_threads(prior_threads: set[int]) -> list[threading.Thread]:
    return [
        thread
        for thread in threading.enumerate()
        if id(thread) not in prior_threads
        and thread.name.startswith("gastromas-analysis")
    ]


class FakeRuntime:
    def __init__(
        self,
        *,
        review: bool = False,
        progress_path: tuple[tuple[str, int], ...] = PROGRESS_PATH,
    ) -> None:
        self.review = review
        self.progress_path = progress_path
        self.calls: list[AgentCase] = []

    def run(
        self,
        case: AgentCase,
        progress: Callable[[str, int], None],
    ) -> AnalysisResult:
        self.calls.append(case)
        for stage, percent in self.progress_path:
            progress(stage, percent)
        return analysis_fixture(case.case_id, review=self.review)


class RaisingRuntime:
    def __init__(self, error: Exception) -> None:
        self.error = error
        self.calls: list[AgentCase] = []

    def run(
        self,
        case: AgentCase,
        progress: Callable[[str, int], None],
    ) -> AnalysisResult:
        self.calls.append(case)
        progress("retrieving", 10)
        raise self.error


class InvalidResultRuntime(FakeRuntime):
    def run(self, case: AgentCase, progress: Callable[[str, int], None]) -> object:
        self.calls.append(case)
        for stage, percent in self.progress_path:
            progress(stage, percent)
        return {"case_id": case.case_id, "raw_response": "SENSITIVE_MODEL_OUTPUT"}


class BlockingRuntime(FakeRuntime):
    def __init__(self, *, review: bool = False) -> None:
        super().__init__(review=review)
        self.entered = threading.Event()
        self.release = threading.Event()

    def run(
        self,
        case: AgentCase,
        progress: Callable[[str, int], None],
    ) -> AnalysisResult:
        self.calls.append(case)
        progress("retrieving", 10)
        self.entered.set()
        assert self.release.wait(3)
        for stage, percent in PROGRESS_PATH[1:]:
            progress(stage, percent)
        return analysis_fixture(case.case_id, review=self.review)


def test_analysis_worker_module_and_public_class_exist() -> None:
    assert importlib.util.find_spec("gastromas_api.worker") is not None
    module = importlib.import_module("gastromas_api.worker")
    assert hasattr(module, "AnalysisWorker")
    assert hasattr(module, "WorkerError")


@pytest.mark.parametrize(
    "kwargs",
    [
        {"concurrency": True},
        {"concurrency": 0},
        {"concurrency": 9},
        {"lease_seconds": True},
        {"lease_seconds": 0},
        {"lease_seconds": 3601},
        {"heartbeat_seconds": 0},
        {"heartbeat_seconds": 1.0, "lease_seconds": 2},
        {"poll_seconds": 0},
        {"recovery_seconds": 0},
        {"max_recovery_attempts": 0},
        {"max_recovery_attempts": 21},
    ],
)
def test_constructor_rejects_unsafe_worker_controls(
    tmp_path: Path,
    kwargs: dict[str, object],
) -> None:
    service = CaseService(Repository(tmp_path / "db.sqlite3"))

    with pytest.raises((TypeError, ValueError)):
        AnalysisWorker(service, FakeRuntime(), **kwargs)


def test_empty_queue_returns_false_without_invoking_runtime(tmp_path: Path) -> None:
    runtime = FakeRuntime()
    worker = AnalysisWorker(
        CaseService(Repository(tmp_path / "db.sqlite3")),
        runtime,
    )

    assert worker.run_once() is False
    assert runtime.calls == []


def test_health_snapshot_is_read_only_across_start_and_stop(tmp_path: Path) -> None:
    worker = AnalysisWorker(
        CaseService(Repository(tmp_path / "db.sqlite3")),
        FakeRuntime(),
        concurrency=2,
    )

    assert worker.worker_count == 2
    assert worker.is_running is False
    assert worker.is_healthy is False


def test_stop_timeout_uses_one_deadline_and_requires_a_later_clean_stop(
    tmp_path: Path,
) -> None:
    service = CaseService(Repository(tmp_path / "db.sqlite3"))
    runtime = BlockingRuntime()
    submitted(service, "timeout-1")
    submitted(service, "timeout-2")
    worker = AnalysisWorker(
        service,
        runtime,
        concurrency=2,
        poll_seconds=0.01,
        recovery_seconds=0.1,
        heartbeat_seconds=0.1,
        lease_seconds=3,
    )
    worker.start()
    wait_until(lambda: len(runtime.calls) == 2)

    started = time.monotonic()
    assert worker.stop(timeout_seconds=0.05) is False
    elapsed = time.monotonic() - started

    assert elapsed < 0.15
    assert worker.is_healthy is False
    assert worker.health_error == "WORKER_THREAD_UNAVAILABLE"
    runtime.release.set()
    assert worker.stop(timeout_seconds=2.0) is True
    assert worker.is_running is False


def test_stop_called_from_runner_never_reports_safe_provider_shutdown(
    tmp_path: Path,
) -> None:
    service = CaseService(Repository(tmp_path / "db.sqlite3"))
    submitted(service, "self-stop")

    class SelfStoppingRuntime(FakeRuntime):
        worker: AnalysisWorker | None = None
        stop_result: bool | None = None

        def run(
            self,
            case: AgentCase,
            progress: Callable[[str, int], None],
        ) -> AnalysisResult:
            assert self.worker is not None
            self.calls.append(case)
            progress("retrieving", 10)
            self.stop_result = self.worker.stop(timeout_seconds=0.05)
            for stage, percent in PROGRESS_PATH[1:]:
                progress(stage, percent)
            return analysis_fixture(case.case_id)

    runtime = SelfStoppingRuntime()
    worker = AnalysisWorker(
        service,
        runtime,
        concurrency=1,
        poll_seconds=0.01,
        recovery_seconds=0.1,
        heartbeat_seconds=0.1,
        lease_seconds=3,
    )
    runtime.worker = worker
    worker.start()
    wait_until(lambda: runtime.stop_result is not None)

    assert runtime.stop_result is False
    assert worker.stop(timeout_seconds=2.0) is True
    with pytest.raises(AttributeError):
        worker.worker_count = 7
    with pytest.raises(AttributeError):
        worker.health_error = "SENSITIVE"

    worker.start()
    assert worker.is_running is True
    assert worker.is_healthy is True
    worker.stop()

    assert worker.is_running is False
    assert worker.is_healthy is False


def test_direct_claim_error_is_stable_distinct_from_empty_and_recovers(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    service = CaseService(Repository(tmp_path / "db.sqlite3"))
    runtime = FakeRuntime()
    worker = AnalysisWorker(service, runtime)
    original_claim = service.repository.claim_next_job

    def unavailable_claim(worker_id: str, *, lease_seconds: int):
        raise RuntimeError("SENSITIVE_CLAIM_EXCEPTION")

    monkeypatch.setattr(service.repository, "claim_next_job", unavailable_claim)
    with pytest.raises(WorkerError) as exc_info:
        worker.run_once()

    assert exc_info.value.code == "WORKER_REPOSITORY_UNAVAILABLE"
    assert str(exc_info.value) == "WORKER_REPOSITORY_UNAVAILABLE"
    assert exc_info.value.__cause__ is None
    assert exc_info.value.__context__ is None
    assert worker.health_error == "WORKER_REPOSITORY_UNAVAILABLE"
    assert "SENSITIVE_CLAIM_EXCEPTION" not in caplog.text + str(exc_info.value)

    monkeypatch.setattr(service.repository, "claim_next_job", original_claim)
    assert worker.run_once() is False
    assert worker.health_error is None
    assert runtime.calls == []


def test_background_runner_claim_fault_is_unhealthy_until_that_runner_recovers(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    service = CaseService(Repository(tmp_path / "db.sqlite3"))
    original_claim = service.repository.claim_next_job

    def unavailable_claim(worker_id: str, *, lease_seconds: int):
        raise RuntimeError("SENSITIVE_BACKGROUND_CLAIM")

    monkeypatch.setattr(service.repository, "claim_next_job", unavailable_claim)
    worker = AnalysisWorker(
        service,
        FakeRuntime(),
        concurrency=1,
        poll_seconds=0.02,
    )
    worker.start()
    try:
        wait_until(
            lambda: worker.health_error == "WORKER_REPOSITORY_UNAVAILABLE",
            timeout=0.75,
        )
        assert worker.is_running is True
        assert worker.is_healthy is False
        assert "SENSITIVE_BACKGROUND_CLAIM" not in caplog.text

        monkeypatch.setattr(service.repository, "claim_next_job", original_claim)
        worker.wake()
        wait_until(lambda: worker.is_healthy is True, timeout=0.75)
        assert worker.health_error is None
    finally:
        worker.stop()


def test_reaper_fault_is_not_cleared_by_successful_runner_operations(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    service = CaseService(Repository(tmp_path / "db.sqlite3"))
    worker = AnalysisWorker(
        service,
        FakeRuntime(),
        concurrency=1,
        poll_seconds=0.01,
        recovery_seconds=0.02,
    )
    original_recover = service.repository.recover_running_jobs
    worker.start()

    def unavailable_recover(*, max_attempts: int) -> int:
        raise RuntimeError("SENSITIVE_REAPER_EXCEPTION")

    try:
        monkeypatch.setattr(
            service.repository,
            "recover_running_jobs",
            unavailable_recover,
        )
        wait_until(
            lambda: worker.health_error == "WORKER_REPOSITORY_UNAVAILABLE",
            timeout=0.75,
        )
        assert worker.is_healthy is False
        time.sleep(0.05)
        assert worker.health_error == "WORKER_REPOSITORY_UNAVAILABLE"
        assert "SENSITIVE_REAPER_EXCEPTION" not in caplog.text

        monkeypatch.setattr(
            service.repository,
            "recover_running_jobs",
            original_recover,
        )
        wait_until(lambda: worker.is_healthy is True, timeout=0.75)
        assert worker.health_error is None
    finally:
        worker.stop()


def test_startup_recovery_failure_is_atomic_stable_and_restartable(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service = CaseService(Repository(tmp_path / "db.sqlite3"))
    worker = AnalysisWorker(service, FakeRuntime(), concurrency=1)
    original_recover = service.repository.recover_running_jobs

    def unavailable_recover(*, max_attempts: int) -> int:
        raise RuntimeError("SENSITIVE_STARTUP_RECOVERY")

    monkeypatch.setattr(
        service.repository,
        "recover_running_jobs",
        unavailable_recover,
    )
    with pytest.raises(WorkerError) as exc_info:
        try:
            worker.start()
        finally:
            if worker.is_running:
                worker.stop()

    assert exc_info.value.code == "WORKER_REPOSITORY_UNAVAILABLE"
    assert str(exc_info.value) == "WORKER_REPOSITORY_UNAVAILABLE"
    assert exc_info.value.__cause__ is None
    assert exc_info.value.__context__ is None
    assert worker.is_running is False
    assert worker.is_healthy is False
    assert worker.health_error == "WORKER_REPOSITORY_UNAVAILABLE"
    worker.stop()
    worker.stop()

    monkeypatch.setattr(
        service.repository,
        "recover_running_jobs",
        original_recover,
    )
    worker.start()
    assert worker.is_running is True
    assert worker.is_healthy is True
    assert worker.health_error is None
    worker.stop()


def test_terminal_failure_persistence_fault_stays_unhealthy_until_terminal_success(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    service = CaseService(Repository(tmp_path / "db.sqlite3"))
    first = submitted(service, "terminal-first")
    runtime = RaisingRuntime(AgentRunError("RAG_UNAVAILABLE"))
    worker = AnalysisWorker(
        service,
        runtime,
        concurrency=1,
        lease_seconds=2,
        heartbeat_seconds=0.05,
        poll_seconds=0.02,
    )
    original_fail = service.repository.fail_job

    def unavailable_fail(job_id: str, error: str, **owner: str):
        raise RuntimeError("SENSITIVE_TERMINAL_PERSISTENCE")

    monkeypatch.setattr(service.repository, "fail_job", unavailable_fail)
    worker.start()
    try:
        wait_until(lambda: len(runtime.calls) == 1)
        wait_until(
            lambda: worker.health_error == "WORKER_REPOSITORY_UNAVAILABLE",
            timeout=0.75,
        )
        assert worker.is_running is True
        assert worker.is_healthy is False
        assert service.repository.get_job(first.job.id).status == "running"
        time.sleep(0.05)
        assert worker.is_healthy is False
        assert "SENSITIVE_TERMINAL_PERSISTENCE" not in caplog.text
    finally:
        worker.stop()

    second = submitted(service, "terminal-second")
    monkeypatch.setattr(service.repository, "fail_job", original_fail)
    worker.start()
    try:
        worker.wake()
        wait_until(
            lambda: service.repository.get_job(second.job.id).status == "failed"
        )
        wait_until(lambda: worker.is_healthy is True)
        assert worker.health_error is None
    finally:
        worker.stop()


def test_fail_persistence_fault_survives_finish_until_later_fail_succeeds(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service = CaseService(Repository(tmp_path / "db.sqlite3"))
    first = submitted(service, "fail-component-first")

    class FailFinishFailRuntime(FakeRuntime):
        def run(self, case: AgentCase, progress: Callable[[str, int], None]):
            index = len(self.calls)
            self.calls.append(case)
            if index in {0, 2}:
                progress("retrieving", 10)
                raise AgentRunError("RAG_UNAVAILABLE")
            for stage, percent in PROGRESS_PATH:
                progress(stage, percent)
            return analysis_fixture(case.case_id)

    runtime = FailFinishFailRuntime()
    worker = AnalysisWorker(service, runtime, concurrency=1)
    original_fail = service.repository.fail_job
    fail_calls = 0

    def fail_once(job_id: str, error: str, **owner: str):
        nonlocal fail_calls
        fail_calls += 1
        if fail_calls == 1:
            raise RuntimeError("SENSITIVE_FIRST_FAIL_PERSISTENCE")
        return original_fail(job_id, error, **owner)

    monkeypatch.setattr(service.repository, "fail_job", fail_once)
    with pytest.raises(WorkerError):
        worker.run_once()
    assert service.repository.get_job(first.job.id).status == "running"
    assert worker.health_error == "WORKER_REPOSITORY_UNAVAILABLE"

    second = submitted(service, "fail-component-second")
    assert worker.run_once() is True
    assert service.repository.get_job(second.job.id).status == "succeeded"
    assert worker.health_error == "WORKER_REPOSITORY_UNAVAILABLE"

    third = submitted(service, "fail-component-third")
    assert worker.run_once() is True
    assert service.repository.get_job(third.job.id).status == "failed"
    assert worker.health_error is None


@pytest.mark.parametrize("thread_kind", ["runner", "reaper"])
def test_health_snapshot_detects_an_unexpected_thread_exit(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    thread_kind: str,
) -> None:
    worker = AnalysisWorker(
        CaseService(Repository(tmp_path / "db.sqlite3")),
        FakeRuntime(),
        concurrency=1,
    )
    thread_exited = threading.Event()

    def exit_runner(slot: int) -> None:
        thread_exited.set()

    def exit_reaper() -> None:
        thread_exited.set()

    monkeypatch.setattr(
        worker,
        "_runner_loop" if thread_kind == "runner" else "_reaper_loop",
        exit_runner if thread_kind == "runner" else exit_reaper,
    )
    worker.start()
    assert thread_exited.wait(1)
    wait_until(lambda: worker.is_healthy is False)

    assert worker.is_running is True
    assert worker.worker_count == 1
    worker.stop()
    assert worker.is_running is False


def test_concurrent_start_and_stop_calls_remain_idempotent(tmp_path: Path) -> None:
    worker = AnalysisWorker(
        CaseService(Repository(tmp_path / "db.sqlite3")),
        FakeRuntime(),
        concurrency=2,
    )

    for _ in range(3):
        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(lambda _: worker.start(), range(4)))
        assert worker.is_running is True
        assert worker.is_healthy is True

        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(lambda _: worker.stop(), range(4)))
        assert worker.is_running is False
        assert worker.is_healthy is False


@pytest.mark.parametrize(
    ("fail_on", "failure_mode"),
    [(1, "before"), (2, "before"), (3, "before"), (2, "after")],
)
def test_partial_thread_start_failure_rolls_back_and_can_restart(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    fail_on: int,
    failure_mode: str,
) -> None:
    worker = AnalysisWorker(
        CaseService(Repository(tmp_path / "db.sqlite3")),
        FakeRuntime(),
        concurrency=2,
        poll_seconds=0.02,
    )
    original_start = threading.Thread.start
    start_calls = 0
    prior_threads = {id(thread) for thread in threading.enumerate()}

    def partial_start(thread: threading.Thread) -> None:
        nonlocal start_calls
        start_calls += 1
        if start_calls == fail_on and failure_mode == "before":
            raise RuntimeError("SENSITIVE_THREAD_START_FAILURE")
        original_start(thread)
        if start_calls == fail_on and failure_mode == "after":
            raise RuntimeError("SENSITIVE_THREAD_START_FAILURE")

    monkeypatch.setattr(threading.Thread, "start", partial_start)
    leaked_before_cleanup = True
    try:
        with pytest.raises(WorkerError) as exc_info:
            worker.start()
        wait_until(
            lambda: not any(
                thread.is_alive()
                for thread in new_analysis_threads(prior_threads)
            )
        )
        leaked_before_cleanup = any(
            thread.is_alive()
            for thread in new_analysis_threads(prior_threads)
        )
    finally:
        monkeypatch.setattr(threading.Thread, "start", original_start)
        remaining = new_analysis_threads(prior_threads)
        if any(thread.is_alive() for thread in remaining):
            worker._stop_event.set()
            worker._wake_event.set()
            for thread in remaining:
                if thread.ident is not None:
                    thread.join(timeout=1)

    assert exc_info.value.code == "WORKER_START_FAILED"
    assert str(exc_info.value) == "WORKER_START_FAILED"
    assert exc_info.value.__cause__ is None
    assert exc_info.value.__context__ is None
    assert worker.is_running is False
    assert worker.is_healthy is False
    assert worker.health_error == "WORKER_START_FAILED"
    assert worker.run_once() is False
    assert "SENSITIVE_THREAD_START_FAILURE" not in caplog.text + str(exc_info.value)
    assert leaked_before_cleanup is False

    worker.stop()
    worker.stop()
    worker.start()
    assert worker.is_running is True
    assert worker.is_healthy is True
    assert worker.health_error is None
    worker.stop()


def test_partial_start_join_error_is_replaced_by_stable_start_failure(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    worker = AnalysisWorker(
        CaseService(Repository(tmp_path / "db.sqlite3")),
        FakeRuntime(),
        concurrency=2,
        poll_seconds=0.02,
    )
    original_start = threading.Thread.start
    original_join = threading.Thread.join
    start_calls = 0
    prior_threads = {id(thread) for thread in threading.enumerate()}

    def partial_start(thread: threading.Thread) -> None:
        nonlocal start_calls
        start_calls += 1
        if start_calls == 2:
            raise RuntimeError("SENSITIVE_PARTIAL_START")
        original_start(thread)

    def unavailable_join(
        thread: threading.Thread,
        timeout: float | None = None,
    ) -> None:
        raise RuntimeError("SENSITIVE_PARTIAL_JOIN")

    monkeypatch.setattr(threading.Thread, "start", partial_start)
    monkeypatch.setattr(threading.Thread, "join", unavailable_join)
    leaked_before_cleanup = True
    try:
        with pytest.raises(WorkerError) as exc_info:
            worker.start()
        wait_until(
            lambda: not any(
                thread.is_alive()
                for thread in new_analysis_threads(prior_threads)
            )
        )
        leaked_before_cleanup = any(
            thread.is_alive()
            for thread in new_analysis_threads(prior_threads)
        )
    finally:
        monkeypatch.setattr(threading.Thread, "start", original_start)
        monkeypatch.setattr(threading.Thread, "join", original_join)
        remaining = new_analysis_threads(prior_threads)
        if any(thread.is_alive() for thread in remaining):
            worker._stop_event.set()
            worker._wake_event.set()
            for thread in remaining:
                if thread.ident is not None:
                    original_join(thread, timeout=1)

    assert exc_info.value.code == "WORKER_START_FAILED"
    assert exc_info.value.__cause__ is None
    assert exc_info.value.__context__ is None
    assert worker.is_running is False
    assert worker.is_healthy is False
    assert worker.health_error == "WORKER_START_FAILED"
    assert leaked_before_cleanup is False
    combined = caplog.text + str(exc_info.value)
    assert "SENSITIVE_PARTIAL_START" not in combined
    assert "SENSITIVE_PARTIAL_JOIN" not in combined

    worker.stop()
    worker.start()
    assert worker.is_healthy is True
    worker.stop()


def test_failed_start_generation_cannot_rejoin_after_immediate_restart(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    worker = AnalysisWorker(
        CaseService(Repository(tmp_path / "db.sqlite3")),
        FakeRuntime(),
        concurrency=1,
        poll_seconds=0.02,
    )
    original_start = threading.Thread.start
    original_join = threading.Thread.join
    old_ready = threading.Event()
    release_old = threading.Event()
    old_entered_runner = threading.Event()
    old_thread: threading.Thread | None = None
    start_calls = 0

    def delayed_old_runner(launch: object, slot: int) -> None:
        launch.wait()  # type: ignore[attr-defined]
        old_ready.set()
        assert release_old.wait(3)
        generation_aborted = bool(
            getattr(launch, "is_aborted", False)
        )
        if not generation_aborted and not worker._stop_event.is_set():
            old_entered_runner.set()
            worker._runner_loop(slot)

    def partial_start(thread: threading.Thread) -> None:
        nonlocal old_thread, start_calls
        start_calls += 1
        if start_calls == 1:
            old_thread = thread
        if start_calls == 2:
            raise RuntimeError("SENSITIVE_GENERATION_START")
        original_start(thread)

    def failed_generation_join(
        thread: threading.Thread,
        timeout: float | None = None,
    ) -> None:
        if thread is old_thread:
            raise RuntimeError("SENSITIVE_GENERATION_JOIN")
        original_join(thread, timeout=timeout)

    monkeypatch.setattr(worker, "_launch_runner", delayed_old_runner)
    monkeypatch.setattr(threading.Thread, "start", partial_start)
    monkeypatch.setattr(threading.Thread, "join", failed_generation_join)
    try:
        with pytest.raises(WorkerError) as exc_info:
            worker.start()
        assert exc_info.value.code == "WORKER_START_FAILED"
        assert old_ready.wait(1)

        monkeypatch.setattr(
            worker,
            "_launch_runner",
            AnalysisWorker._launch_runner.__get__(worker),
        )
        worker.start()
        assert worker.is_running is True
        assert worker.is_healthy is False
        assert worker.health_error == "WORKER_THREAD_UNAVAILABLE"

        release_old.set()
        assert old_thread is not None
        wait_until(lambda: not old_thread.is_alive())
        wait_until(lambda: worker.is_healthy is True)
        live = [
            thread
            for thread in threading.enumerate()
            if thread.name.startswith("gastromas-analysis")
            and thread.is_alive()
        ]
        assert old_entered_runner.is_set() is False
        assert len(live) == worker.worker_count + 1
    finally:
        release_old.set()
        monkeypatch.setattr(threading.Thread, "start", original_start)
        monkeypatch.setattr(threading.Thread, "join", original_join)
        worker.stop()
        if old_thread is not None and old_thread.is_alive():
            original_join(old_thread, timeout=1)


def test_progress_fault_survives_empty_claim_until_progress_itself_recovers(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service = CaseService(Repository(tmp_path / "db.sqlite3"))
    first = submitted(service, "progress-fault-first")
    runtime = FakeRuntime()
    worker = AnalysisWorker(service, runtime, concurrency=1)
    original_progress = service.repository.update_job_progress

    def unavailable_progress(*args: object, **kwargs: object):
        raise RuntimeError("SENSITIVE_PROGRESS_PERSISTENCE")

    monkeypatch.setattr(
        service.repository,
        "update_job_progress",
        unavailable_progress,
    )
    with pytest.raises(WorkerError) as exc_info:
        worker.run_once()
    assert exc_info.value.code == "WORKER_REPOSITORY_UNAVAILABLE"
    assert service.repository.get_job(first.job.id).status == "running"
    assert worker.health_error == "WORKER_REPOSITORY_UNAVAILABLE"

    monkeypatch.setattr(
        service.repository,
        "update_job_progress",
        original_progress,
    )
    assert worker.run_once() is False
    assert worker.health_error == "WORKER_REPOSITORY_UNAVAILABLE"

    second = submitted(service, "progress-fault-second")
    assert worker.run_once() is True
    assert service.repository.get_job(second.job.id).status == "succeeded"
    assert worker.health_error is None


def test_renew_fault_survives_empty_claim_until_renew_itself_recovers(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service = CaseService(Repository(tmp_path / "db.sqlite3"))
    first = submitted(service, "renew-fault-first")

    class SequencedBlockingRuntime(FakeRuntime):
        def __init__(self) -> None:
            super().__init__()
            self.entered = [threading.Event(), threading.Event()]
            self.releases = [threading.Event(), threading.Event()]

        def run(self, case: AgentCase, progress: Callable[[str, int], None]):
            index = len(self.calls)
            self.calls.append(case)
            progress("retrieving", 10)
            self.entered[index].set()
            assert self.releases[index].wait(3)
            for stage, percent in PROGRESS_PATH[1:]:
                progress(stage, percent)
            return analysis_fixture(case.case_id)

    runtime = SequencedBlockingRuntime()
    worker = AnalysisWorker(
        service,
        runtime,
        concurrency=1,
        lease_seconds=2,
        heartbeat_seconds=0.05,
    )
    original_renew = service.repository.renew_job_lease
    renewal_failed = threading.Event()

    def unavailable_renew(job_id: str, **owner: object):
        renewal_failed.set()
        raise RuntimeError("SENSITIVE_RENEW_PERSISTENCE")

    monkeypatch.setattr(service.repository, "renew_job_lease", unavailable_renew)
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(worker.run_once)
        assert runtime.entered[0].wait(1)
        assert renewal_failed.wait(1)
        runtime.releases[0].set()
        assert future.result(timeout=2) is True

    assert service.repository.get_job(first.job.id).status == "running"
    assert worker.health_error == "WORKER_REPOSITORY_UNAVAILABLE"
    assert worker.run_once() is False
    assert worker.health_error == "WORKER_REPOSITORY_UNAVAILABLE"

    renewal_succeeded = threading.Event()

    def available_renew(job_id: str, **owner: object):
        result = original_renew(job_id, **owner)
        renewal_succeeded.set()
        return result

    monkeypatch.setattr(service.repository, "renew_job_lease", available_renew)
    second = submitted(service, "renew-fault-second")
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(worker.run_once)
        assert runtime.entered[1].wait(1)
        assert renewal_succeeded.wait(1)
        runtime.releases[1].set()
        assert future.result(timeout=2) is True

    assert service.repository.get_job(second.job.id).status == "succeeded"
    assert worker.health_error is None


def test_success_persists_exact_progress_and_review_transition(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service = CaseService(Repository(tmp_path / "db.sqlite3"))
    queued = submitted(service)
    runtime = FakeRuntime(review=True)
    observed: list[tuple[str, int]] = []
    original = service.repository.update_job_progress

    def record_progress(job_id: str, stage: str, progress: int, **owner: str):
        observed.append((stage, progress))
        return original(job_id, stage, progress, **owner)

    monkeypatch.setattr(service.repository, "update_job_progress", record_progress)
    worker = AnalysisWorker(service, runtime)

    assert worker.run_once() is True
    assert observed == list(PROGRESS_PATH)
    assert len(runtime.calls) == 1
    assert "13800138000" not in runtime.calls[0].case_text
    assert "[手机号已隐藏]" in runtime.calls[0].case_text
    assert service.repository.get_job(queued.job.id).status == "succeeded"
    assert service.repository.get_analysis(queued.case.id) is not None
    assert service.get_case(queued.case.id).status == "needs_clinician_review"


def test_runtime_without_persisted_finalizing_cannot_commit_analysis(
    tmp_path: Path,
) -> None:
    service = CaseService(Repository(tmp_path / "db.sqlite3"))
    queued = submitted(service)
    runtime = FakeRuntime(progress_path=PROGRESS_PATH[:-1])

    assert AnalysisWorker(service, runtime).run_once() is True

    job = service.repository.get_job(queued.job.id)
    assert job.status == "failed"
    assert job.error == "ANALYSIS_FAILED"
    assert service.repository.get_analysis(queued.case.id) is None


@pytest.mark.parametrize(
    "code",
    [
        "RAG_UNAVAILABLE",
        "MODEL_PROVIDER_UNAVAILABLE",
        "MODEL_PROVIDER_NOT_CONFIGURED",
        "MODEL_REQUEST_REJECTED",
        "MODEL_RESPONSE_INVALID",
    ],
)
def test_stable_agent_error_is_persisted_without_fake_analysis(
    tmp_path: Path,
    code: str,
) -> None:
    service = CaseService(Repository(tmp_path / "db.sqlite3"))
    queued = submitted(service)
    runtime = RaisingRuntime(AgentRunError(code))

    assert AnalysisWorker(service, runtime).run_once() is True

    job = service.repository.get_job(queued.job.id)
    assert job.status == "failed"
    assert job.error == code
    assert service.repository.get_analysis(queued.case.id) is None
    assert len(runtime.calls) == 1


@pytest.mark.parametrize(
    "runtime",
    [
        RaisingRuntime(AgentRunError("SENSITIVE_UNKNOWN_CODE")),
        RaisingRuntime(RuntimeError("SENSITIVE_EXCEPTION_TEXT")),
        InvalidResultRuntime(),
    ],
)
def test_unknown_exception_and_invalid_result_fail_closed_without_leakage(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
    runtime: object,
) -> None:
    service = CaseService(Repository(tmp_path / "db.sqlite3"))
    queued = submitted(service)

    assert AnalysisWorker(service, runtime).run_once() is True

    job = service.repository.get_job(queued.job.id)
    assert job.status == "failed"
    assert job.error == "ANALYSIS_FAILED"
    assert service.repository.get_analysis(queued.case.id) is None
    with service.repository.connect() as connection:
        persisted = "\n".join(connection.iterdump())
    combined = persisted + caplog.text
    assert "SENSITIVE_UNKNOWN_CODE" not in combined
    assert "SENSITIVE_EXCEPTION_TEXT" not in combined
    assert "SENSITIVE_MODEL_OUTPUT" not in combined


def test_blocking_runtime_renews_exact_claim_owner_and_token(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service = CaseService(Repository(tmp_path / "db.sqlite3"))
    queued = submitted(service)
    runtime = BlockingRuntime()
    renewed = threading.Event()
    calls: list[tuple[str, str, str, int]] = []
    original = service.repository.renew_job_lease

    def record_renew(job_id: str, **kwargs: object):
        calls.append(
            (
                job_id,
                str(kwargs["worker_id"]),
                str(kwargs["claim_token"]),
                int(kwargs["lease_seconds"]),
            )
        )
        result = original(job_id, **kwargs)
        renewed.set()
        return result

    monkeypatch.setattr(service.repository, "renew_job_lease", record_renew)
    worker = AnalysisWorker(
        service,
        runtime,
        lease_seconds=2,
        heartbeat_seconds=0.05,
    )
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(worker.run_once)
        assert runtime.entered.wait(1)
        running = service.repository.get_job(queued.job.id)
        assert running.claimed_by is not None and running.claim_token is not None
        assert renewed.wait(1)
        runtime.release.set()
        assert future.result(timeout=2) is True

    assert calls
    assert all(
        call == (queued.job.id, running.claimed_by, running.claim_token, 2)
        for call in calls
    )
    assert service.repository.get_job(queued.job.id).status == "succeeded"


def test_direct_heartbeat_start_failure_fails_claim_with_exact_owner_then_recovers(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    service = CaseService(Repository(tmp_path / "db.sqlite3"))
    first = submitted(service, "heartbeat-start-first")
    runtime = FakeRuntime()
    worker = AnalysisWorker(service, runtime, concurrency=1)
    original_thread_start = threading.Thread.start
    original_claim = service.repository.claim_next_job
    original_fail = service.repository.fail_job
    claims = []
    failure_calls: list[tuple[str, str, str, str]] = []

    def capture_claim(worker_id: str, *, lease_seconds: int):
        job = original_claim(worker_id, lease_seconds=lease_seconds)
        if job is not None:
            claims.append(job)
        return job

    def capture_fail(job_id: str, error: str, **owner: str):
        failure_calls.append(
            (job_id, error, owner["worker_id"], owner["claim_token"])
        )
        return original_fail(job_id, error, **owner)

    def fail_heartbeat_start(thread: threading.Thread) -> None:
        if thread.name == "gastromas-analysis-heartbeat":
            raise RuntimeError("SENSITIVE_HEARTBEAT_START")
        original_thread_start(thread)

    monkeypatch.setattr(service.repository, "claim_next_job", capture_claim)
    monkeypatch.setattr(service.repository, "fail_job", capture_fail)
    monkeypatch.setattr(threading.Thread, "start", fail_heartbeat_start)
    with pytest.raises(WorkerError) as exc_info:
        worker.run_once()

    assert exc_info.value.code == "WORKER_THREAD_UNAVAILABLE"
    assert str(exc_info.value) == "WORKER_THREAD_UNAVAILABLE"
    assert exc_info.value.__cause__ is None
    assert exc_info.value.__context__ is None
    assert runtime.calls == []
    assert len(claims) == 1
    claimed = claims[0]
    assert claimed.claimed_by is not None and claimed.claim_token is not None
    assert failure_calls == [
        (
            claimed.id,
            "ANALYSIS_FAILED",
            claimed.claimed_by,
            claimed.claim_token,
        )
    ]
    assert service.repository.get_job(first.job.id).status == "failed"
    assert service.repository.get_job(first.job.id).error == "ANALYSIS_FAILED"
    assert service.repository.get_analysis(first.case.id) is None
    assert worker.health_error == "WORKER_THREAD_UNAVAILABLE"
    assert "SENSITIVE_HEARTBEAT_START" not in caplog.text + str(exc_info.value)

    monkeypatch.setattr(threading.Thread, "start", original_thread_start)
    second = submitted(service, "heartbeat-start-second")
    assert worker.run_once() is True
    assert service.repository.get_job(second.job.id).status == "succeeded"
    assert worker.health_error is None
    assert len(runtime.calls) == 1


def test_heartbeat_start_and_terminal_failure_expose_only_repository_fault(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    service = CaseService(Repository(tmp_path / "db.sqlite3"))
    queued = submitted(service, "heartbeat-start-terminal-fail")
    runtime = FakeRuntime()
    worker = AnalysisWorker(service, runtime, concurrency=1)
    original_thread_start = threading.Thread.start

    def fail_heartbeat_start(thread: threading.Thread) -> None:
        if thread.name == "gastromas-analysis-heartbeat":
            raise RuntimeError("SENSITIVE_HEARTBEAT_START_TWO")
        original_thread_start(thread)

    def fail_terminal(job_id: str, error: str, **owner: str):
        raise RuntimeError("SENSITIVE_HEARTBEAT_TERMINAL_FAIL")

    monkeypatch.setattr(threading.Thread, "start", fail_heartbeat_start)
    monkeypatch.setattr(service.repository, "fail_job", fail_terminal)
    with pytest.raises(WorkerError) as exc_info:
        worker.run_once()

    assert exc_info.value.code == "WORKER_REPOSITORY_UNAVAILABLE"
    assert str(exc_info.value) == "WORKER_REPOSITORY_UNAVAILABLE"
    assert exc_info.value.__cause__ is None
    assert exc_info.value.__context__ is None
    assert runtime.calls == []
    assert service.repository.get_job(queued.job.id).status == "running"
    assert service.repository.get_analysis(queued.case.id) is None
    assert worker.health_error == "WORKER_REPOSITORY_UNAVAILABLE"
    combined = caplog.text + str(exc_info.value) + str(worker.health_error)
    assert "SENSITIVE_HEARTBEAT_START_TWO" not in combined
    assert "SENSITIVE_HEARTBEAT_TERMINAL_FAIL" not in combined


@pytest.mark.parametrize(
    "lost_code",
    ["WORKER_LEASE_INVALID", "WORKER_LEASE_EXPIRED"],
)
def test_heartbeat_start_failure_with_lost_lease_keeps_only_thread_fault(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    lost_code: str,
) -> None:
    service = CaseService(Repository(tmp_path / "db.sqlite3"))
    submitted(service, f"heartbeat-start-{lost_code.lower()}")
    runtime = FakeRuntime()
    worker = AnalysisWorker(service, runtime, concurrency=1)
    original_thread_start = threading.Thread.start

    def fail_heartbeat_start(thread: threading.Thread) -> None:
        if thread.name == "gastromas-analysis-heartbeat":
            raise RuntimeError("SENSITIVE_HEARTBEAT_START_LOST")
        original_thread_start(thread)

    def lose_before_terminal_write(job_id: str, error: str, **owner: str):
        raise RepositoryStateError(lost_code)

    monkeypatch.setattr(threading.Thread, "start", fail_heartbeat_start)
    monkeypatch.setattr(
        service.repository,
        "fail_job",
        lose_before_terminal_write,
    )
    with pytest.raises(WorkerError) as exc_info:
        worker.run_once()

    assert exc_info.value.code == "WORKER_THREAD_UNAVAILABLE"
    assert exc_info.value.__cause__ is None
    assert exc_info.value.__context__ is None
    assert runtime.calls == []
    assert worker.health_error == "WORKER_THREAD_UNAVAILABLE"


def test_background_heartbeat_start_fault_is_unhealthy_until_next_heartbeat(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service = CaseService(Repository(tmp_path / "db.sqlite3"))
    first = submitted(service, "background-heartbeat-first")
    runtime = FakeRuntime()
    worker = AnalysisWorker(
        service,
        runtime,
        concurrency=1,
        poll_seconds=0.02,
    )
    original_thread_start = threading.Thread.start

    def fail_heartbeat_start(thread: threading.Thread) -> None:
        if thread.name == "gastromas-analysis-heartbeat":
            raise RuntimeError("SENSITIVE_BACKGROUND_HEARTBEAT_START")
        original_thread_start(thread)

    monkeypatch.setattr(threading.Thread, "start", fail_heartbeat_start)
    worker.start()
    try:
        wait_until(
            lambda: service.repository.get_job(first.job.id).status == "failed"
        )
        wait_until(
            lambda: worker.health_error == "WORKER_THREAD_UNAVAILABLE"
        )
        assert runtime.calls == []
        assert worker.is_running is True
        assert worker.is_healthy is False

        monkeypatch.setattr(threading.Thread, "start", original_thread_start)
        second = submitted(service, "background-heartbeat-second")
        worker.wake()
        wait_until(
            lambda: service.repository.get_job(second.job.id).status == "succeeded"
        )
        wait_until(lambda: worker.is_healthy is True)
        assert worker.health_error is None
        assert len(runtime.calls) == 1
    finally:
        worker.stop()


def test_after_start_heartbeat_failure_is_unhealthy_before_blocked_join_returns(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service = CaseService(Repository(tmp_path / "db.sqlite3"))
    queued = submitted(service, "heartbeat-after-start-blocked")
    runtime = FakeRuntime()
    worker = AnalysisWorker(
        service,
        runtime,
        concurrency=1,
        lease_seconds=2,
        heartbeat_seconds=0.01,
        poll_seconds=0.02,
    )
    original_thread_start = threading.Thread.start
    original_renew = service.repository.renew_job_lease
    renew_entered = threading.Event()
    release_renew = threading.Event()

    def blocking_renew(job_id: str, **owner: object):
        renew_entered.set()
        assert release_renew.wait(3)
        return original_renew(job_id, **owner)

    def fail_after_heartbeat_start(thread: threading.Thread) -> None:
        original_thread_start(thread)
        if thread.name == "gastromas-analysis-heartbeat":
            assert renew_entered.wait(1)
            raise RuntimeError("SENSITIVE_AFTER_START_HEARTBEAT")

    monkeypatch.setattr(service.repository, "renew_job_lease", blocking_renew)
    monkeypatch.setattr(threading.Thread, "start", fail_after_heartbeat_start)
    worker.start()
    try:
        assert renew_entered.wait(1)
        wait_until(
            lambda: worker.health_error == "WORKER_THREAD_UNAVAILABLE",
            timeout=0.5,
        )
        assert worker.is_running is True
        assert worker.is_healthy is False
        assert runtime.calls == []
    finally:
        release_renew.set()
        worker.stop()

    assert service.repository.get_job(queued.job.id).status == "failed"


def test_heartbeat_after_start_join_error_still_uses_stable_worker_error(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    service = CaseService(Repository(tmp_path / "db.sqlite3"))
    queued = submitted(service, "heartbeat-after-start-join")
    runtime = FakeRuntime()
    worker = AnalysisWorker(
        service,
        runtime,
        concurrency=1,
        lease_seconds=2,
        heartbeat_seconds=0.01,
    )
    original_thread_start = threading.Thread.start
    original_join = threading.Thread.join
    prior_threads = {id(thread) for thread in threading.enumerate()}

    def fail_after_heartbeat_start(thread: threading.Thread) -> None:
        original_thread_start(thread)
        if thread.name == "gastromas-analysis-heartbeat":
            raise RuntimeError("SENSITIVE_HEARTBEAT_AFTER_START")

    def fail_heartbeat_join(
        thread: threading.Thread,
        timeout: float | None = None,
    ) -> None:
        if thread.name == "gastromas-analysis-heartbeat":
            raise RuntimeError("SENSITIVE_HEARTBEAT_JOIN")
        original_join(thread, timeout=timeout)

    monkeypatch.setattr(threading.Thread, "start", fail_after_heartbeat_start)
    monkeypatch.setattr(threading.Thread, "join", fail_heartbeat_join)
    try:
        with pytest.raises(WorkerError) as exc_info:
            worker.run_once()
    finally:
        monkeypatch.setattr(threading.Thread, "start", original_thread_start)
        monkeypatch.setattr(threading.Thread, "join", original_join)
        for thread in new_analysis_threads(prior_threads):
            if thread.ident is not None:
                original_join(thread, timeout=1)

    assert exc_info.value.code == "WORKER_THREAD_UNAVAILABLE"
    assert exc_info.value.__cause__ is None
    assert exc_info.value.__context__ is None
    assert runtime.calls == []
    assert service.repository.get_job(queued.job.id).status == "failed"
    assert worker.health_error == "WORKER_THREAD_UNAVAILABLE"
    combined = caplog.text + str(exc_info.value)
    assert "SENSITIVE_HEARTBEAT_AFTER_START" not in combined
    assert "SENSITIVE_HEARTBEAT_JOIN" not in combined


def test_unresolved_failed_heartbeat_cannot_be_hidden_by_next_claim(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service = CaseService(Repository(tmp_path / "db.sqlite3"))
    first = submitted(service, "heartbeat-old-generation")
    second = submitted(service, "heartbeat-new-generation")
    runtime = BlockingRuntime()
    worker = AnalysisWorker(
        service,
        runtime,
        concurrency=1,
        lease_seconds=2,
        heartbeat_seconds=0.01,
        poll_seconds=0.01,
    )
    original_start = threading.Thread.start
    original_join = threading.Thread.join
    original_renew = service.repository.renew_job_lease
    old_renew_entered = threading.Event()
    release_old_renew = threading.Event()
    failed_heartbeat: threading.Thread | None = None
    heartbeat_starts = 0

    def block_old_renew(job_id: str, **owner: object):
        if job_id == first.job.id:
            old_renew_entered.set()
            assert release_old_renew.wait(3)
        return original_renew(job_id, **owner)

    def fail_first_heartbeat_after_start(thread: threading.Thread) -> None:
        nonlocal failed_heartbeat, heartbeat_starts
        if thread.name == "gastromas-analysis-heartbeat":
            heartbeat_starts += 1
            original_start(thread)
            if heartbeat_starts == 1:
                failed_heartbeat = thread
                assert old_renew_entered.wait(1)
                raise RuntimeError("SENSITIVE_OLD_HEARTBEAT_START")
            return
        original_start(thread)

    def fail_old_heartbeat_join(
        thread: threading.Thread,
        timeout: float | None = None,
    ) -> None:
        if thread is failed_heartbeat:
            raise RuntimeError("SENSITIVE_OLD_HEARTBEAT_JOIN")
        original_join(thread, timeout=timeout)

    monkeypatch.setattr(
        service.repository,
        "renew_job_lease",
        block_old_renew,
    )
    monkeypatch.setattr(
        threading.Thread,
        "start",
        fail_first_heartbeat_after_start,
    )
    monkeypatch.setattr(
        threading.Thread,
        "join",
        fail_old_heartbeat_join,
    )
    worker.start()
    try:
        assert old_renew_entered.wait(1)
        assert runtime.entered.wait(1)
        assert service.repository.get_job(first.job.id).status == "failed"
        assert service.repository.get_job(second.job.id).status == "running"
        assert failed_heartbeat is not None
        live_heartbeats = [
            thread
            for thread in threading.enumerate()
            if thread.name == "gastromas-analysis-heartbeat"
            and thread.is_alive()
        ]
        assert len(live_heartbeats) == 2
        assert worker.is_healthy is False
        assert worker.health_error == "WORKER_THREAD_UNAVAILABLE"

        release_old_renew.set()
        wait_until(lambda: not failed_heartbeat.is_alive())
        assert worker.is_healthy is False
        assert worker.health_error == "WORKER_THREAD_UNAVAILABLE"

        runtime.release.set()
        wait_until(
            lambda: service.repository.get_job(second.job.id).status
            == "succeeded"
        )
        wait_until(lambda: worker.is_healthy is True)
        assert worker.health_error is None
    finally:
        release_old_renew.set()
        runtime.release.set()
        worker.stop()

    assert service.repository.get_job(second.job.id).status == "succeeded"


def test_heartbeat_cleanup_join_error_does_not_override_first_stable_error(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    service = CaseService(Repository(tmp_path / "db.sqlite3"))
    submitted(service, "heartbeat-cleanup-first-error")
    runtime = RaisingRuntime(AgentRunError("RAG_UNAVAILABLE"))
    worker = AnalysisWorker(
        service,
        runtime,
        concurrency=1,
        lease_seconds=2,
        heartbeat_seconds=0.05,
    )
    original_join = threading.Thread.join
    prior_threads = {id(thread) for thread in threading.enumerate()}

    def unavailable_fail(job_id: str, error: str, **owner: str):
        raise RuntimeError("SENSITIVE_PRIMARY_REPOSITORY_ERROR")

    def unavailable_heartbeat_join(
        thread: threading.Thread,
        timeout: float | None = None,
    ) -> None:
        if thread.name == "gastromas-analysis-heartbeat":
            raise RuntimeError("SENSITIVE_SECONDARY_JOIN_ERROR")
        original_join(thread, timeout=timeout)

    monkeypatch.setattr(service.repository, "fail_job", unavailable_fail)
    monkeypatch.setattr(threading.Thread, "join", unavailable_heartbeat_join)
    try:
        with pytest.raises(WorkerError) as exc_info:
            worker.run_once()
    finally:
        monkeypatch.setattr(threading.Thread, "join", original_join)
        for thread in new_analysis_threads(prior_threads):
            if thread.ident is not None:
                original_join(thread, timeout=1)

    assert exc_info.value.code == "WORKER_REPOSITORY_UNAVAILABLE"
    assert exc_info.value.__cause__ is None
    assert exc_info.value.__context__ is None
    assert worker.health_error == "WORKER_REPOSITORY_UNAVAILABLE"
    combined = caplog.text + str(exc_info.value)
    assert "SENSITIVE_PRIMARY_REPOSITORY_ERROR" not in combined
    assert "SENSITIVE_SECONDARY_JOIN_ERROR" not in combined


def test_heartbeat_cleanup_join_error_after_success_is_stable_thread_fault(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    service = CaseService(Repository(tmp_path / "db.sqlite3"))
    queued = submitted(service, "heartbeat-cleanup-success")
    worker = AnalysisWorker(
        service,
        FakeRuntime(),
        concurrency=1,
        lease_seconds=2,
        heartbeat_seconds=0.05,
    )
    original_join = threading.Thread.join
    prior_threads = {id(thread) for thread in threading.enumerate()}

    def unavailable_heartbeat_join(
        thread: threading.Thread,
        timeout: float | None = None,
    ) -> None:
        if thread.name == "gastromas-analysis-heartbeat":
            raise RuntimeError("SENSITIVE_SUCCESS_JOIN_ERROR")
        original_join(thread, timeout=timeout)

    monkeypatch.setattr(threading.Thread, "join", unavailable_heartbeat_join)
    try:
        with pytest.raises(WorkerError) as exc_info:
            worker.run_once()
    finally:
        monkeypatch.setattr(threading.Thread, "join", original_join)
        for thread in new_analysis_threads(prior_threads):
            if thread.ident is not None:
                original_join(thread, timeout=1)

    assert exc_info.value.code == "WORKER_THREAD_UNAVAILABLE"
    assert exc_info.value.__cause__ is None
    assert exc_info.value.__context__ is None
    assert service.repository.get_job(queued.job.id).status == "succeeded"
    assert worker.health_error == "WORKER_THREAD_UNAVAILABLE"
    assert "SENSITIVE_SUCCESS_JOIN_ERROR" not in (
        caplog.text + str(exc_info.value)
    )


def test_heartbeat_join_fault_requires_a_later_successful_join_to_clear(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service = CaseService(Repository(tmp_path / "db.sqlite3"))
    first = submitted(service, "heartbeat-join-first")
    second = submitted(service, "heartbeat-join-second")

    class SuccessThenBlockingRuntime(FakeRuntime):
        def __init__(self) -> None:
            super().__init__()
            self.second_entered = threading.Event()
            self.release_second = threading.Event()

        def run(
            self,
            case: AgentCase,
            progress: Callable[[str, int], None],
        ) -> AnalysisResult:
            index = len(self.calls)
            self.calls.append(case)
            progress("retrieving", 10)
            if index == 1:
                self.second_entered.set()
                assert self.release_second.wait(3)
            for stage, percent in PROGRESS_PATH[1:]:
                progress(stage, percent)
            return analysis_fixture(case.case_id)

    runtime = SuccessThenBlockingRuntime()
    worker = AnalysisWorker(
        service,
        runtime,
        concurrency=1,
        lease_seconds=2,
        heartbeat_seconds=0.05,
        poll_seconds=0.01,
    )
    original_join = threading.Thread.join
    fail_heartbeat_join = True

    def fail_after_heartbeat_is_dead(
        thread: threading.Thread,
        timeout: float | None = None,
    ) -> None:
        original_join(thread, timeout=timeout)
        if thread.name == "gastromas-analysis-heartbeat" and fail_heartbeat_join:
            raise RuntimeError("SENSITIVE_PERSISTENT_HEARTBEAT_JOIN")

    monkeypatch.setattr(
        threading.Thread,
        "join",
        fail_after_heartbeat_is_dead,
    )
    worker.start()
    try:
        assert runtime.second_entered.wait(1)
        assert service.repository.get_job(first.job.id).status == "succeeded"
        assert service.repository.get_job(second.job.id).status == "running"
        assert worker.is_running is True
        assert worker.is_healthy is False
        assert worker.health_error == "WORKER_THREAD_UNAVAILABLE"

        fail_heartbeat_join = False
        runtime.release_second.set()
        wait_until(
            lambda: service.repository.get_job(second.job.id).status
            == "succeeded"
        )
        wait_until(lambda: worker.is_healthy is True)
        assert worker.health_error is None
    finally:
        fail_heartbeat_join = False
        runtime.release_second.set()
        worker.stop()


def test_lost_lease_drops_old_result_and_only_later_claimant_commits(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service = CaseService(Repository(tmp_path / "db.sqlite3"))
    queued = submitted(service)
    old_runtime = BlockingRuntime(review=True)
    renewal_failed = threading.Event()
    original_renew = service.repository.renew_job_lease

    def lose_renewal(job_id: str, **kwargs: object):
        renewal_failed.set()
        raise RepositoryStateError("WORKER_LEASE_INVALID")

    monkeypatch.setattr(service.repository, "renew_job_lease", lose_renewal)
    old_worker = AnalysisWorker(
        service,
        old_runtime,
        worker_id="old-owner",
        lease_seconds=1,
        heartbeat_seconds=0.05,
    )
    with ThreadPoolExecutor(max_workers=1) as pool:
        old_future = pool.submit(old_worker.run_once)
        assert old_runtime.entered.wait(1)
        assert renewal_failed.wait(1)
        time.sleep(1.05)
        assert service.repository.recover_running_jobs(max_attempts=3) == 1

        monkeypatch.setattr(service.repository, "renew_job_lease", original_renew)
        new_runtime = FakeRuntime(review=False)
        new_worker = AnalysisWorker(
            service,
            new_runtime,
            worker_id="new-owner",
            lease_seconds=2,
            heartbeat_seconds=0.1,
        )
        assert new_worker.run_once() is True
        old_runtime.release.set()
        assert old_future.result(timeout=2) is True

    job = service.repository.get_job(queued.job.id)
    assert job.status == "succeeded"
    assert job.attempt_count == 2
    assert job.claimed_by is not None and "new-owner" in job.claimed_by
    assert service.get_case(queued.case.id).status == "waiting"
    assert len(old_runtime.calls) == 1
    assert len(new_runtime.calls) == 1
    completed = [
        event
        for event in service.repository.list_audit_events(queued.case.id)
        if event.action == "analysis_completed"
    ]
    assert len(completed) == 1
    assert completed[0].actor == job.claimed_by


def test_finish_heartbeat_race_preserves_committed_success(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service = CaseService(Repository(tmp_path / "db.sqlite3"))
    queued = submitted(service)
    runtime = FakeRuntime()
    finish_committed = threading.Event()
    heartbeat_saw_commit = threading.Event()
    original_finish = service.repository.finish_job
    original_renew = service.repository.renew_job_lease

    def finish_then_wait(job_id: str, analysis: AnalysisResult, **owner: str):
        case = original_finish(job_id, analysis, **owner)
        finish_committed.set()
        assert heartbeat_saw_commit.wait(1)
        return case

    def renew_during_finish(job_id: str, **owner: object):
        try:
            return original_renew(job_id, **owner)
        except RepositoryStateError:
            if finish_committed.is_set():
                heartbeat_saw_commit.set()
            raise

    monkeypatch.setattr(service.repository, "finish_job", finish_then_wait)
    monkeypatch.setattr(service.repository, "renew_job_lease", renew_during_finish)
    worker = AnalysisWorker(
        service,
        runtime,
        lease_seconds=1,
        heartbeat_seconds=0.01,
    )

    assert worker.run_once() is True
    assert heartbeat_saw_commit.is_set()
    assert service.repository.get_job(queued.job.id).status == "succeeded"
    assert service.repository.get_analysis(queued.case.id) is not None


def test_startup_and_periodic_reaper_only_recover_expired_current_work(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service = CaseService(Repository(tmp_path / "db.sqlite3"))
    exhausted = submitted(service, "exhausted")
    requeued = submitted(service, "requeued")
    live = submitted(service, "live")
    with service.repository.transaction() as connection:
        connection.execute(
            "UPDATE analysis_jobs SET max_attempts = 1 WHERE id = ?",
            (exhausted.job.id,),
        )
    clock = [datetime.now(UTC) + timedelta(seconds=1)]
    monkeypatch.setattr(repository_module, "_now", lambda: clock[0])
    first = service.repository.claim_next_job("legacy-a", lease_seconds=1)
    second = service.repository.claim_next_job("legacy-b", lease_seconds=1)
    third = service.repository.claim_next_job("legacy-c", lease_seconds=100)
    assert [first.id, second.id, third.id] == [
        exhausted.job.id,
        requeued.job.id,
        live.job.id,
    ]
    clock[0] += timedelta(seconds=2)

    recover_calls: list[int] = []
    original_recover = service.repository.recover_running_jobs

    def record_recover(*, max_attempts: int) -> int:
        recover_calls.append(max_attempts)
        return original_recover(max_attempts=max_attempts)

    monkeypatch.setattr(service.repository, "recover_running_jobs", record_recover)
    runtime = BlockingRuntime()
    worker = AnalysisWorker(
        service,
        runtime,
        concurrency=1,
        lease_seconds=10,
        heartbeat_seconds=0.1,
        recovery_seconds=0.03,
        max_recovery_attempts=2,
    )
    worker.start()
    assert runtime.entered.wait(1)
    wait_until(lambda: len(recover_calls) >= 2)

    exhausted_job = service.repository.get_job(exhausted.job.id)
    requeued_job = service.repository.get_job(requeued.job.id)
    live_job = service.repository.get_job(live.job.id)
    assert exhausted_job.status == "failed"
    assert exhausted_job.error == "ANALYSIS_FAILED"
    assert exhausted_job.attempt_count == 1
    assert requeued_job.status == "running"
    assert requeued_job.attempt_count == 2
    assert live_job.status == "running"
    assert live_job.claimed_by == "legacy-c"
    assert live_job.attempt_count == 1
    assert recover_calls[0] == 2
    assert all(value == 2 for value in recover_calls)

    runtime.release.set()
    worker.stop()
    assert service.repository.get_job(requeued.job.id).status == "succeeded"
    assert service.repository.get_job(live.job.id).status == "running"
    assert [case.case_id for case in runtime.calls] == [requeued.case.id]


def test_concurrent_run_once_claims_one_queued_job_once(tmp_path: Path) -> None:
    service = CaseService(Repository(tmp_path / "db.sqlite3"))
    queued = submitted(service)
    runtime = FakeRuntime()
    worker = AnalysisWorker(service, runtime, concurrency=2)

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda slot: worker.run_once(slot=slot), (0, 1)))

    assert sorted(results) == [False, True]
    assert len(runtime.calls) == 1
    assert service.repository.get_job(queued.job.id).status == "succeeded"


def test_runner_pool_never_exceeds_configured_concurrency_and_ids_are_distinct(
    tmp_path: Path,
) -> None:
    service = CaseService(Repository(tmp_path / "db.sqlite3"))
    queued = [submitted(service, str(index)) for index in range(4)]

    class PoolRuntime(FakeRuntime):
        def __init__(self) -> None:
            super().__init__()
            self.lock = threading.Lock()
            self.active = 0
            self.max_active = 0
            self.two_entered = threading.Event()
            self.release = threading.Event()

        def run(self, case: AgentCase, progress: Callable[[str, int], None]):
            self.calls.append(case)
            progress("retrieving", 10)
            with self.lock:
                self.active += 1
                self.max_active = max(self.max_active, self.active)
                if self.active == 2:
                    self.two_entered.set()
            assert self.release.wait(3)
            try:
                for stage, percent in PROGRESS_PATH[1:]:
                    progress(stage, percent)
                return analysis_fixture(case.case_id)
            finally:
                with self.lock:
                    self.active -= 1

    runtime = PoolRuntime()
    worker = AnalysisWorker(
        service,
        runtime,
        worker_id="pool-base",
        concurrency=2,
        lease_seconds=2,
        heartbeat_seconds=0.05,
    )
    worker.start()
    assert runtime.two_entered.wait(1)
    assert runtime.max_active == 2
    runtime.release.set()
    wait_until(
        lambda: all(
            service.repository.get_job(item.job.id).status == "succeeded"
            for item in queued
        ),
        timeout=3,
    )
    worker.stop()

    assert runtime.max_active == 2
    assert len(runtime.calls) == 4
    claim_actors = {
        event.actor
        for item in queued
        for event in service.repository.list_audit_events(item.case.id)
        if event.action == "analysis_claimed"
    }
    assert len(claim_actors) == 2
    assert all(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:@-]{0,199}", actor) for actor in claim_actors)


def test_wake_avoids_waiting_for_long_poll_interval(tmp_path: Path) -> None:
    service = CaseService(Repository(tmp_path / "db.sqlite3"))
    runtime = FakeRuntime()
    worker = AnalysisWorker(service, runtime, concurrency=1, poll_seconds=5)
    worker.start()
    queued = submitted(service)

    started = time.monotonic()
    worker.wake()
    wait_until(lambda: len(runtime.calls) == 1, timeout=0.75)
    elapsed = time.monotonic() - started
    wait_until(lambda: service.repository.get_job(queued.job.id).status == "succeeded")
    worker.stop()

    assert elapsed < 0.75


def test_start_stop_restart_are_idempotent_and_stop_keeps_heartbeat_but_no_new_claim(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service = CaseService(Repository(tmp_path / "db.sqlite3"))
    first = submitted(service, "first")
    second = submitted(service, "second")

    class FirstCallBlocks(FakeRuntime):
        def __init__(self) -> None:
            super().__init__()
            self.first_entered = threading.Event()
            self.release_first = threading.Event()

        def run(self, case: AgentCase, progress: Callable[[str, int], None]):
            self.calls.append(case)
            progress("retrieving", 10)
            if len(self.calls) == 1:
                self.first_entered.set()
                assert self.release_first.wait(3)
            for stage, percent in PROGRESS_PATH[1:]:
                progress(stage, percent)
            return analysis_fixture(case.case_id)

    runtime = FirstCallBlocks()
    heartbeat_after_stop = threading.Event()
    stop_started = threading.Event()
    original_renew = service.repository.renew_job_lease

    def observe_renew(job_id: str, **owner: object):
        if stop_started.is_set():
            heartbeat_after_stop.set()
        return original_renew(job_id, **owner)

    monkeypatch.setattr(service.repository, "renew_job_lease", observe_renew)
    worker = AnalysisWorker(
        service,
        runtime,
        concurrency=1,
        lease_seconds=2,
        heartbeat_seconds=0.05,
        poll_seconds=1,
    )
    worker.start()
    worker.start()
    assert runtime.first_entered.wait(1)
    assert len(runtime.calls) == 1
    assert service.repository.get_job(second.job.id).status == "queued"

    stop_started.set()
    stop_thread = threading.Thread(target=worker.stop)
    stop_thread.start()
    assert heartbeat_after_stop.wait(1)
    assert stop_thread.is_alive()
    assert worker.is_running is True
    assert worker.is_healthy is False
    runtime.release_first.set()
    stop_thread.join(2)
    assert not stop_thread.is_alive()
    worker.stop()

    assert service.repository.get_job(first.job.id).status == "succeeded"
    assert service.repository.get_job(second.job.id).status == "queued"
    assert len(runtime.calls) == 1

    worker.start()
    worker.start()
    worker.wake()
    wait_until(lambda: service.repository.get_job(second.job.id).status == "succeeded")
    worker.stop()
    assert len(runtime.calls) == 2


def test_intermediate_runtime_payload_and_claim_token_are_not_persisted_or_logged(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    service = CaseService(Repository(tmp_path / "db.sqlite3"))
    submitted_case = submitted(service)
    captured_token: list[str] = []
    original_claim = service.repository.claim_next_job

    def capture_claim(worker_id: str, *, lease_seconds: int):
        job = original_claim(worker_id, lease_seconds=lease_seconds)
        if job is not None and job.claim_token is not None:
            captured_token.append(job.claim_token)
        return job

    monkeypatch.setattr(service.repository, "claim_next_job", capture_claim)

    class SensitiveIntermediateRuntime(FakeRuntime):
        intermediate_output = "SENSITIVE_INTERMEDIATE_STAGE_OUTPUT"

    runtime = SensitiveIntermediateRuntime()
    assert AnalysisWorker(service, runtime).run_once() is True
    with service.repository.connect() as connection:
        persisted = "\n".join(connection.iterdump())

    assert service.repository.get_job(submitted_case.job.id).status == "succeeded"
    assert "SENSITIVE_INTERMEDIATE_STAGE_OUTPUT" not in persisted + caplog.text
    assert captured_token
    assert captured_token[0] not in persisted + caplog.text
    assert len(runtime.calls) == 1


@pytest.mark.parametrize(
    ("route", "expected_department"),
    [
        ("胸外科", "thoracic_surgery"),
        ("小儿科", "pediatrics"),
        ("发育行为儿科", "developmental_behavioral_pediatrics"),
        ("新生儿外科", "neonatal_surgery"),
        ("皮肤科", "dermatology"),
        ("pediatrics", "general_medicine"),
        ("小儿外科专家门诊", "general_medicine"),
    ],
)
def test_worker_assignment_consumes_exact_canonical_department_resolution(
    tmp_path: Path,
    route: str,
    expected_department: str,
) -> None:
    service = CaseService(Repository(tmp_path / "routing.sqlite3"))
    service.repository.create_doctor_account(
        username="exact_doctor",
        username_normalized="exact_doctor",
        password_hash="scrypt$exact",
        display_name="精确科室医生",
        phone="13700000001",
        license_number="ROUTE-EXACT",
        department_code=expected_department,
        title="主治医师",
        specialties=(),
        bio="",
        verification_status="approved",
        accepting_cases=True,
        max_active_cases=8,
    )
    submitted_case = submitted(service, "route")

    class RouteRuntime(FakeRuntime):
        def run(
            self,
            case: AgentCase,
            progress: Callable[[str, int], None],
        ) -> AnalysisResult:
            result = super().run(case, progress)
            decisions = result.decisions.model_copy(
                update={"triage_departments": [route]}
            )
            return result.model_copy(update={"decisions": decisions})

    assert AnalysisWorker(service, RouteRuntime()).run_once() is True
    assignment = service.repository.get_active_assignment(submitted_case.case.id)

    assert assignment is not None
    assert assignment.department_code == expected_department
