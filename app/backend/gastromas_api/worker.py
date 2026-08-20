"""Recoverable background execution for persisted analysis jobs."""

from __future__ import annotations

import math
import re
import threading
from time import monotonic
from uuid import uuid4

from pydantic import ValidationError

from .agent.diagnosis import AgentRuntimeDiagnosisAdapter
from .agent.runtime import AgentRunError, AgentRuntime, AnalysisResult
from .contracts import AnalysisErrorCode
from .repository import JobRecord, RepositoryStateError
from .service import CaseService


_RUNTIME_FAILURE_CODES = frozenset(
    {
        "RAG_UNAVAILABLE",
        "MODEL_PROVIDER_UNAVAILABLE",
        "MODEL_PROVIDER_NOT_CONFIGURED",
        "MODEL_REQUEST_REJECTED",
        "MODEL_RESPONSE_INVALID",
    }
)
_LOST_LEASE_CODES = frozenset(
    {"WORKER_LEASE_INVALID", "WORKER_LEASE_EXPIRED"}
)
_WORKER_BASE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:@-]{0,192}\Z")
_REPOSITORY_UNAVAILABLE = "WORKER_REPOSITORY_UNAVAILABLE"
_START_FAILED = "WORKER_START_FAILED"
_THREAD_UNAVAILABLE = "WORKER_THREAD_UNAVAILABLE"
_REAPER_COMPONENT = "reaper"
_START_COMPONENT = "start"


class WorkerError(RuntimeError):
    """Stable non-leaking failure from the worker lifecycle or repository path."""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


class _LeaseLost(RuntimeError):
    """Private control flow that carries no persisted or logged content."""


class _LaunchGate:
    """One-shot generation gate that cannot be revived by a later start."""

    def __init__(self) -> None:
        self._released = threading.Event()
        self._aborted = threading.Event()

    @property
    def is_aborted(self) -> bool:
        return self._aborted.is_set()

    def wait(self) -> None:
        self._released.wait()

    def release(self) -> None:
        self._released.set()

    def abort(self) -> None:
        self._aborted.set()
        self._released.set()


class AnalysisWorker:
    """Execute persisted analysis jobs without fabricating fallback results."""

    def __init__(
        self,
        service: CaseService,
        runtime: AgentRuntime,
        *,
        worker_id: str | None = None,
        concurrency: int = 2,
        lease_seconds: int = 180,
        heartbeat_seconds: float = 30.0,
        poll_seconds: float = 0.5,
        recovery_seconds: float = 5.0,
        max_recovery_attempts: int = 3,
    ) -> None:
        if type(concurrency) is not int or not 1 <= concurrency <= 8:
            raise ValueError("concurrency must be an integer from 1 to 8")
        if type(lease_seconds) is not int or not 1 <= lease_seconds <= 3_600:
            raise ValueError("lease_seconds must be an integer from 1 to 3600")
        heartbeat = self._positive_number(
            heartbeat_seconds,
            name="heartbeat_seconds",
        )
        if heartbeat >= lease_seconds or heartbeat > lease_seconds / 3:
            raise ValueError("heartbeat_seconds must not exceed one third of the lease")
        poll = self._positive_number(poll_seconds, name="poll_seconds")
        recovery = self._positive_number(
            recovery_seconds,
            name="recovery_seconds",
        )
        if (
            type(max_recovery_attempts) is not int
            or not 1 <= max_recovery_attempts <= 20
        ):
            raise ValueError("max_recovery_attempts must be an integer from 1 to 20")
        if worker_id is None:
            base_worker_id = f"analysis-worker-{uuid4().hex}"
        elif not isinstance(worker_id, str) or _WORKER_BASE.fullmatch(worker_id) is None:
            raise ValueError("worker_id must be a safe opaque audit token")
        else:
            base_worker_id = worker_id

        self.service = service
        self.runtime = runtime
        # Decision A: the worker drives a DiagnosisAgent. Legacy callers and
        # tests may pass a concrete ``AgentRuntime``; wrap it with the adapter
        # so the seam is uniform without changing call sites.
        if hasattr(runtime, "diagnose"):
            self._diagnosis_agent = runtime  # type: ignore[assignment]
        else:
            self._diagnosis_agent = AgentRuntimeDiagnosisAdapter(runtime)
        self._worker_count = concurrency
        self.lease_seconds = lease_seconds
        self.heartbeat_seconds = heartbeat
        self.poll_seconds = poll
        self.recovery_seconds = recovery
        self.max_recovery_attempts = max_recovery_attempts
        self._worker_ids = tuple(
            f"{base_worker_id}.slot-{slot}" for slot in range(concurrency)
        )
        self._slot_locks = tuple(threading.Lock() for _ in range(concurrency))
        self._claim_gate = threading.Lock()
        self._stop_lock = threading.Lock()
        self._lifecycle_lock = threading.RLock()
        self._stop_event = threading.Event()
        self._wake_event = threading.Event()
        self._threads: list[threading.Thread] = []
        self._unresolved_threads: set[threading.Thread] = set()
        self._component_faults: dict[str, str] = {}
        self._running = False
        self._stopping = False
        self._accepting_claims = True

    @staticmethod
    def _positive_number(value: object, *, name: str) -> float:
        if (
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            or not math.isfinite(float(value))
            or float(value) <= 0
        ):
            raise ValueError(f"{name} must be a positive finite number")
        return float(value)

    @property
    def worker_count(self) -> int:
        """Return the configured runner count without exposing thread objects."""

        with self._lifecycle_lock:
            return self._worker_count

    @property
    def is_running(self) -> bool:
        """Return whether the worker lifecycle has started and not completed stop."""

        with self._lifecycle_lock:
            return self._running

    @property
    def is_healthy(self) -> bool:
        """Return a non-sensitive liveness snapshot for runners and the reaper."""

        with self._lifecycle_lock:
            return (
                self._running
                and not self._stopping
                and self._thread_topology_is_live_locked()
                and not self._unresolved_threads_are_alive_locked()
                and not self._component_faults
            )

    @property
    def health_error(self) -> str | None:
        """Return one stable health code without exposing causes or internals."""

        with self._lifecycle_lock:
            if self._component_faults:
                codes = set(self._component_faults.values())
                for code in (
                    _REPOSITORY_UNAVAILABLE,
                    _START_FAILED,
                    _THREAD_UNAVAILABLE,
                ):
                    if code in codes:
                        return code
                component = sorted(self._component_faults)[0]
                return self._component_faults[component]
            if self._unresolved_threads_are_alive_locked():
                return _THREAD_UNAVAILABLE
            if self._running and not self._thread_topology_is_live_locked():
                return _THREAD_UNAVAILABLE
            return None

    def _thread_topology_is_live_locked(self) -> bool:
        return (
            len(self._threads) == self._worker_count + 1
            and all(thread.is_alive() for thread in self._threads)
        )

    def _unresolved_threads_are_alive_locked(self) -> bool:
        self._unresolved_threads = {
            thread for thread in self._unresolved_threads if thread.is_alive()
        }
        return bool(self._unresolved_threads)

    def _track_unresolved_thread(self, thread: threading.Thread) -> None:
        with self._lifecycle_lock:
            if thread.is_alive():
                self._unresolved_threads.add(thread)

    @staticmethod
    def _runner_component(slot: int) -> str:
        return f"runner:{slot}"

    @staticmethod
    def _finish_component(slot: int) -> str:
        return f"finish:{slot}"

    @staticmethod
    def _fail_component(slot: int) -> str:
        return f"fail:{slot}"

    @staticmethod
    def _heartbeat_start_component(slot: int) -> str:
        return f"heartbeat-start:{slot}"

    @staticmethod
    def _heartbeat_join_component(slot: int) -> str:
        return f"heartbeat-join:{slot}"

    @staticmethod
    def _heartbeat_renew_component(slot: int) -> str:
        return f"heartbeat-renew:{slot}"

    @staticmethod
    def _progress_component(slot: int) -> str:
        return f"progress:{slot}"

    def _set_component_fault(self, component: str, code: str) -> None:
        with self._lifecycle_lock:
            self._component_faults[component] = code

    def _clear_component_fault(self, component: str) -> None:
        with self._lifecycle_lock:
            self._component_faults.pop(component, None)

    def _reset_stopped_locked(self) -> None:
        self._stop_event.set()
        self._wake_event.set()
        self._threads = []
        self._running = False
        self._stopping = False
        self._accepting_claims = False

    def start(self) -> None:
        """Recover expired leases and start the bounded runner/reaper pool."""

        start_error: WorkerError | None = None
        with self._lifecycle_lock:
            if self._running or self._stopping:
                return
            self._stop_event.clear()
            self._wake_event.clear()
            self._accepting_claims = False
            try:
                recovered = self._recover_expired()
            except WorkerError as exc:
                start_error = exc
                self._reset_stopped_locked()
            if start_error is None:
                launch = _LaunchGate()
                runners = [
                    threading.Thread(
                        target=self._launch_runner,
                        args=(launch, slot),
                        name=f"gastromas-analysis-{slot}",
                        daemon=True,
                    )
                    for slot in range(self._worker_count)
                ]
                reaper = threading.Thread(
                    target=self._launch_reaper,
                    args=(launch,),
                    name="gastromas-analysis-reaper",
                    daemon=True,
                )
                threads = [*runners, reaper]
                started: list[threading.Thread] = []
                thread_start_failed = False
                for thread in threads:
                    try:
                        thread.start()
                    except Exception:
                        thread_start_failed = True
                        if thread.ident is not None:
                            started.append(thread)
                        break
                    else:
                        started.append(thread)
                if thread_start_failed:
                    self._stop_event.set()
                    self._wake_event.set()
                    launch.abort()
                    for thread in started:
                        try:
                            thread.join()
                        except Exception:
                            self._track_unresolved_thread(thread)
                    self._set_component_fault(
                        _START_COMPONENT,
                        _START_FAILED,
                    )
                    self._reset_stopped_locked()
                    start_error = WorkerError(_START_FAILED)
                else:
                    self._threads = threads
                    self._running = True
                    self._stopping = False
                    self._accepting_claims = True
                    self._clear_component_fault(_START_COMPONENT)
                    launch.release()
                    if recovered:
                        self._wake_event.set()
        if start_error is not None:
            raise start_error

    def _launch_runner(self, launch: _LaunchGate, slot: int) -> None:
        launch.wait()
        if not launch.is_aborted and not self._stop_event.is_set():
            self._runner_loop(slot)

    def _launch_reaper(self, launch: _LaunchGate) -> None:
        launch.wait()
        if not launch.is_aborted and not self._stop_event.is_set():
            self._reaper_loop()

    def stop(self, *, timeout_seconds: float | None = None) -> bool:
        """Stop safely; report timeout while preserving live runtime dependencies."""

        if timeout_seconds is None:
            deadline = None
        else:
            timeout = self._positive_number(
                timeout_seconds,
                name="timeout_seconds",
            )
            deadline = monotonic() + timeout

        with self._stop_lock:
            current = threading.current_thread()
            with self._claim_gate:
                with self._lifecycle_lock:
                    self._accepting_claims = False
                    self._stop_event.set()
                    self._wake_event.set()
                    threads = tuple(self._threads)
                    if not threads:
                        self._running = False
                        self._stopping = False
                        return True
                    self._stopping = True
            for thread in threads:
                if thread is not current:
                    remaining = None if deadline is None else max(0.0, deadline - monotonic())
                    thread.join(remaining)
            with self._lifecycle_lock:
                stopped = all(not thread.is_alive() for thread in threads)
                if stopped:
                    self._threads = []
                    self._running = False
                    self._stopping = False
                    self._clear_component_fault("shutdown")
                    return True
                for thread in threads:
                    if thread is not current and thread.is_alive():
                        self._unresolved_threads.add(thread)
                self._component_faults["shutdown"] = _THREAD_UNAVAILABLE
                return False

    def wake(self) -> None:
        """Wake idle runners after a submit, retry, or successful recovery."""

        self._wake_event.set()

    def run_once(self, *, slot: int = 0) -> bool:
        """Claim and execute at most one job for a configured runner slot."""

        if type(slot) is not int or not 0 <= slot < self._worker_count:
            raise ValueError("slot is outside the configured worker pool")
        with self._slot_locks[slot]:
            with self._claim_gate:
                if not self._may_claim():
                    return False
                claim_failed = False
                job: JobRecord | None = None
                try:
                    job = self.service.repository.claim_next_job(
                        self._worker_ids[slot],
                        lease_seconds=self.lease_seconds,
                    )
                except Exception:
                    claim_failed = True
                if claim_failed:
                    self._set_component_fault(
                        self._runner_component(slot),
                        _REPOSITORY_UNAVAILABLE,
                    )
                    raise WorkerError(_REPOSITORY_UNAVAILABLE)
                self._clear_component_fault(self._runner_component(slot))
            if job is None:
                return False
            self._execute_claim(job, slot)
            return True

    def _may_claim(self) -> bool:
        with self._lifecycle_lock:
            return self._accepting_claims and not self._stop_event.is_set()

    def _runner_loop(self, slot: int) -> None:
        while not self._stop_event.is_set():
            self._wake_event.clear()
            try:
                worked = self.run_once(slot=slot)
            except WorkerError:
                worked = False
            except Exception:
                self._set_component_fault(
                    self._runner_component(slot),
                    _REPOSITORY_UNAVAILABLE,
                )
                worked = False
            if worked:
                continue
            if self._stop_event.is_set():
                return
            self._wake_event.wait(self.poll_seconds)

    def _reaper_loop(self) -> None:
        while not self._stop_event.wait(self.recovery_seconds):
            try:
                recovered = self._recover_expired()
            except WorkerError:
                continue
            if recovered:
                self._wake_event.set()

    def _recover_expired(self) -> int:
        failed = False
        recovered = 0
        try:
            recovered = self.service.repository.recover_running_jobs(
                max_attempts=self.max_recovery_attempts
            )
        except Exception:
            failed = True
        if failed:
            self._set_component_fault(
                _REAPER_COMPONENT,
                _REPOSITORY_UNAVAILABLE,
            )
            raise WorkerError(_REPOSITORY_UNAVAILABLE)
        self._clear_component_fault(_REAPER_COMPONENT)
        return recovered

    def _execute_claim(self, job: JobRecord, slot: int) -> None:
        owner = job.claimed_by
        claim_token = job.claim_token
        if owner is None or claim_token is None:
            return

        claim_done = threading.Event()
        lease_lost = threading.Event()
        heartbeat = threading.Thread(
            target=self._heartbeat_loop,
            args=(job.id, owner, claim_token, slot, claim_done, lease_lost),
            name="gastromas-analysis-heartbeat",
            daemon=True,
        )
        heartbeat_start_failed = False
        try:
            heartbeat.start()
        except Exception:
            heartbeat_start_failed = True
        if heartbeat_start_failed:
            self._set_component_fault(
                self._heartbeat_start_component(slot),
                _THREAD_UNAVAILABLE,
            )
            if heartbeat.ident is not None:
                claim_done.set()
                try:
                    heartbeat.join()
                except Exception:
                    self._set_component_fault(
                        self._heartbeat_join_component(slot),
                        _THREAD_UNAVAILABLE,
                    )
                    self._track_unresolved_thread(heartbeat)
                else:
                    self._clear_component_fault(
                        self._heartbeat_join_component(slot)
                    )
            persistence = self._fail_after_heartbeat_start_failure(
                job,
                owner,
                claim_token,
                slot,
            )
            if persistence == "failed":
                raise WorkerError(_REPOSITORY_UNAVAILABLE)
            raise WorkerError(_THREAD_UNAVAILABLE)
        self._clear_component_fault(self._heartbeat_start_component(slot))
        claim_error: WorkerError | None = None
        heartbeat_join_failed = False
        try:
            try:
                self._run_claim(job, owner, claim_token, slot, lease_lost)
            except WorkerError as exc:
                claim_error = exc
        finally:
            claim_done.set()
            try:
                heartbeat.join()
            except Exception:
                heartbeat_join_failed = True
                self._set_component_fault(
                    self._heartbeat_join_component(slot),
                    _THREAD_UNAVAILABLE,
                )
                self._track_unresolved_thread(heartbeat)
            else:
                self._clear_component_fault(
                    self._heartbeat_join_component(slot)
                )
        if claim_error is not None:
            raise claim_error
        if heartbeat_join_failed:
            raise WorkerError(_THREAD_UNAVAILABLE)

    def _fail_after_heartbeat_start_failure(
        self,
        job: JobRecord,
        owner: str,
        claim_token: str,
        slot: int,
    ) -> str:
        state_code: str | None = None
        persistence_failed = False
        try:
            self.service.repository.fail_job(
                job.id,
                "ANALYSIS_FAILED",
                worker_id=owner,
                claim_token=claim_token,
            )
        except RepositoryStateError as exc:
            state_code = exc.code
        except Exception:
            persistence_failed = True
        if state_code in _LOST_LEASE_CODES:
            return "lost"
        if state_code is not None or persistence_failed:
            self._set_component_fault(
                self._fail_component(slot),
                _REPOSITORY_UNAVAILABLE,
            )
            return "failed"
        self._clear_component_fault(self._fail_component(slot))
        return "persisted"

    def _run_claim(
        self,
        job: JobRecord,
        owner: str,
        claim_token: str,
        slot: int,
        lease_lost: threading.Event,
    ) -> None:
        failure_code: AnalysisErrorCode | None = None
        finalizing_persisted = False
        terminal_committed = False

        def persist_progress(stage: str, percent: int) -> None:
            nonlocal finalizing_persisted
            if lease_lost.is_set():
                raise _LeaseLost from None
            state_code: str | None = None
            repository_failed = False
            try:
                self.service.repository.update_job_progress(
                    job.id,
                    stage,  # type: ignore[arg-type]
                    percent,
                    worker_id=owner,
                    claim_token=claim_token,
                )
            except RepositoryStateError as exc:
                state_code = exc.code
            except Exception:
                repository_failed = True
            if state_code in _LOST_LEASE_CODES:
                lease_lost.set()
                raise _LeaseLost from None
            if state_code is not None:
                raise RepositoryStateError(state_code)
            if repository_failed:
                self._set_component_fault(
                    self._progress_component(slot),
                    _REPOSITORY_UNAVAILABLE,
                )
                raise WorkerError(_REPOSITORY_UNAVAILABLE)
            self._clear_component_fault(self._progress_component(slot))
            if stage == "finalizing" and percent == 95:
                finalizing_persisted = True

        try:
            agent_case = self.service.agent_case(job.case_id)
            raw_result = self._diagnosis_agent.diagnose(
                agent_case, persist_progress
            )
            if lease_lost.is_set():
                raise _LeaseLost from None
            try:
                result = AnalysisResult.model_validate(raw_result)
            except ValidationError:
                result = None
            raw_result = None
            if result is None or not finalizing_persisted:
                failure_code = "ANALYSIS_FAILED"
            else:
                finish_state_code: str | None = None
                finish_failed = False
                try:
                    self.service.repository.finish_job(
                        job.id,
                        result,
                        worker_id=owner,
                        claim_token=claim_token,
                    )
                except RepositoryStateError as exc:
                    finish_state_code = exc.code
                except Exception:
                    finish_failed = True
                if finish_state_code in _LOST_LEASE_CODES:
                    lease_lost.set()
                elif finish_state_code is not None:
                    failure_code = "ANALYSIS_FAILED"
                elif finish_failed:
                    self._set_component_fault(
                        self._finish_component(slot),
                        _REPOSITORY_UNAVAILABLE,
                    )
                    raise WorkerError(_REPOSITORY_UNAVAILABLE)
                else:
                    self._clear_component_fault(self._finish_component(slot))
                    terminal_committed = True
        except _LeaseLost:
            lease_lost.set()
        except WorkerError:
            raise
        except AgentRunError as exc:
            code = exc.code if isinstance(exc.code, str) else None
            failure_code = (
                code if code in _RUNTIME_FAILURE_CODES else "ANALYSIS_FAILED"
            )
        except Exception:
            failure_code = "ANALYSIS_FAILED"

        if (
            failure_code is not None
            and not terminal_committed
            and not lease_lost.is_set()
        ):
            fail_state_code: str | None = None
            fail_failed = False
            try:
                self.service.repository.fail_job(
                    job.id,
                    failure_code,
                    worker_id=owner,
                    claim_token=claim_token,
                )
            except RepositoryStateError as exc:
                fail_state_code = exc.code
            except Exception:
                fail_failed = True
            if fail_state_code in _LOST_LEASE_CODES:
                lease_lost.set()
            elif fail_state_code is not None or fail_failed:
                self._set_component_fault(
                    self._fail_component(slot),
                    _REPOSITORY_UNAVAILABLE,
                )
                raise WorkerError(_REPOSITORY_UNAVAILABLE)
            else:
                self._clear_component_fault(self._fail_component(slot))

    def _heartbeat_loop(
        self,
        job_id: str,
        owner: str,
        claim_token: str,
        slot: int,
        claim_done: threading.Event,
        lease_lost: threading.Event,
    ) -> None:
        while not claim_done.wait(self.heartbeat_seconds):
            state_code: str | None = None
            repository_failed = False
            try:
                self.service.repository.renew_job_lease(
                    job_id,
                    worker_id=owner,
                    claim_token=claim_token,
                    lease_seconds=self.lease_seconds,
                )
            except RepositoryStateError as exc:
                state_code = exc.code
            except Exception:
                repository_failed = True
            if state_code in _LOST_LEASE_CODES:
                lease_lost.set()
                return
            if state_code is not None or repository_failed:
                self._set_component_fault(
                    self._heartbeat_renew_component(slot),
                    _REPOSITORY_UNAVAILABLE,
                )
                lease_lost.set()
                return
            self._clear_component_fault(self._heartbeat_renew_component(slot))
