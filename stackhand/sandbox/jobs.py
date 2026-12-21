"""S03. Injectable ApplyBackend interface, DryRunApplyBackend, and single-active-job JobManager."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Protocol, runtime_checkable
from uuid import uuid4

from stackhand.app.journal import scrub_secret_text
from stackhand.sandbox.guardrails import ALLOWED_LIVE_VPS_HOSTS, SandboxError
from stackhand.sandbox.models import (
    AppliedStateSnapshot,
    ApplyJobState,
    ApplyStepEvent,
    ApplyStepStatus,
    ConnectionMode,
    SandboxDesiredState,
    StandId,
)

StepCallback = Callable[[ApplyStepEvent], Awaitable[None]]


def utc_now_iso() -> str:
    """Return canonical UTC ISO-8601 timestamp string."""
    return datetime.now(tz=UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


class ApplyConflictError(SandboxError):
    """Raised when an apply cannot start due to an active apply job or protected install (HTTP 409)."""


@dataclass(frozen=True)
class ApplyResult:
    """Final structured outcome returned by an ``ApplyBackend.apply`` execution."""

    succeeded: bool
    applied_vps_count: int
    total_vps_count: int
    authorized_count: int
    unauthorized_count: int
    errors: list[str] = field(default_factory=list)
    summary_message: str = ""


@runtime_checkable
class ApplyBackend(Protocol):
    """Injectable apply backend protocol (DryRunApplyBackend in S-P1, LiveApplyBackend in S-P2)."""

    @property
    def is_dry_run(self) -> bool:
        """Whether this backend simulates apply without modifying VPSes or Stackhand DB."""
        ...

    async def precheck(self, state: SandboxDesiredState) -> None:
        """Optional pre-start check (e.g., Step-0 protected_install check -> raise ApplyConflictError)."""
        ...

    async def apply(
        self,
        state: SandboxDesiredState,
        *,
        job_id: str,
        emit: StepCallback,
    ) -> ApplyResult:
        """Execute desired stand state application, emitting step progress events via ``emit``."""
        ...

    async def restore_stand_i(
        self,
        connection_mode: ConnectionMode,
        *,
        job_id: str,
        emit: StepCallback,
    ) -> ApplyResult:
        """Restore all allowed live VPSes to clean Stand I and wipe Stackhand DB."""
        ...


class DryRunApplyBackend:
    """Side-effect-free simulated apply backend (default in S-P1 and CLI ``--dry-run``)."""

    def __init__(self, *, step_delay_s: float = 0.0) -> None:
        self.step_delay_s = max(0.0, float(step_delay_s))

    @property
    def is_dry_run(self) -> bool:
        return True

    async def precheck(self, state: SandboxDesiredState) -> None:
        del state

    async def apply(
        self,
        state: SandboxDesiredState,
        *,
        job_id: str,
        emit: StepCallback,
    ) -> ApplyResult:
        live_hosts = [srv for srv in state.servers if srv.host_kind == "live_vps"]
        authorized_count = sum(1 for srv in state.servers if srv.authorized_in_stackhand)
        unauthorized_count = len(state.servers) - authorized_count

        # Total milestones: Step 0 + each live VPS + Stackhand sync + Done
        total_milestones = 2 + len(live_hosts) + 1
        completed_milestones = 0
        seq = 0

        async def _emit(
            step: str,
            status: ApplyStepStatus,
            message: str,
            *,
            target: str | None = None,
            advance: bool = False,
        ) -> None:
            nonlocal seq, completed_milestones
            seq += 1
            if advance:
                completed_milestones += 1
            pct = min(100, round((completed_milestones / total_milestones) * 100))
            await emit(
                ApplyStepEvent(
                    seq=seq,
                    job_id=job_id,
                    step=step,
                    target=target,
                    status=status,
                    message=message,
                    timestamp=utc_now_iso(),
                    progress_pct=pct,
                )
            )
            if self.step_delay_s > 0:
                await asyncio.sleep(self.step_delay_s)

        await _emit(
            "step0_quiesce",
            "running",
            "Шаг 0 (dry-run): проверка состояния Stackhand и активных сессий.",
        )
        await _emit(
            "step0_quiesce",
            "completed",
            "Шаг 0 (dry-run): блокировок установки не обнаружено.",
            advance=True,
        )

        for host in live_hosts:
            await _emit(
                f"vps:{host.host_name}",
                "running",
                (
                    f"Симуляция настройки VPS {host.host_name} ({host.ip}), "
                    f"режим логгера: {host.history_state.logger_mode}."
                ),
                target=host.host_name,
            )
            await _emit(
                f"vps:{host.host_name}",
                "completed",
                f"VPS {host.host_name} ({host.ip}) провалидирован в режиме dry-run (без SSH-мутаций).",
                target=host.host_name,
                advance=True,
            )

        await _emit(
            "stackhand_sync",
            "running",
            (
                f"Симуляция синхронизации Stackhand: авторизовано {authorized_count}, "
                f"неизвестно {unauthorized_count}."
            ),
        )
        await _emit(
            "stackhand_sync",
            "completed",
            (
                f"Синхронизация Stackhand (dry-run) завершена: авторизовано {authorized_count}, "
                f"неизвестно {unauthorized_count} (БД не изменялась)."
            ),
            advance=True,
        )

        summary = (
            f"Dry-run стенда {state.stand_id} завершён: {len(live_hosts)}/{len(live_hosts)} VPS · "
            f"авторизовано {authorized_count}, неизвестно {unauthorized_count} (без изменений на VPS и в БД)."
        )
        await _emit("done", "completed", summary, advance=True)

        return ApplyResult(
            succeeded=True,
            applied_vps_count=len(live_hosts),
            total_vps_count=len(live_hosts),
            authorized_count=authorized_count,
            unauthorized_count=unauthorized_count,
            errors=[],
            summary_message=summary,
        )

    async def restore_stand_i(
        self,
        connection_mode: ConnectionMode,
        *,
        job_id: str,
        emit: StepCallback,
    ) -> ApplyResult:
        """Simulate Stand I cleanup & telegraf purge across all 5 allowed live VPSes in dry-run mode."""
        restore_hosts = sorted(ALLOWED_LIVE_VPS_HOSTS)
        total_milestones = 2 + len(restore_hosts) + 1
        completed_milestones = 0
        seq = 0

        async def _emit(
            step: str,
            status: ApplyStepStatus,
            message: str,
            *,
            target: str | None = None,
            advance: bool = False,
        ) -> None:
            nonlocal seq, completed_milestones
            seq += 1
            if advance:
                completed_milestones += 1
            pct = min(100, round((completed_milestones / total_milestones) * 100))
            await emit(
                ApplyStepEvent(
                    seq=seq,
                    job_id=job_id,
                    step=step,
                    target=target,
                    status=status,
                    message=message,
                    timestamp=utc_now_iso(),
                    progress_pct=pct,
                )
            )
            if self.step_delay_s > 0:
                await asyncio.sleep(self.step_delay_s)

        await _emit(
            "step0_quiesce",
            "running",
            "Шаг 0 (dry-run): проверка блокировок Stackhand перед откатом в Stand I.",
        )
        await _emit(
            "step0_quiesce",
            "completed",
            "Шаг 0 (dry-run): блокировок установки не обнаружено.",
            advance=True,
        )
        for hname in restore_hosts:
            await _emit(
                f"vps:{hname}",
                "running",
                f"Симуляция отката {hname} ({connection_mode}) в Stand I и удаления telegraf.",
                target=hname,
            )
            await _emit(
                f"vps:{hname}",
                "completed",
                f"VPS {hname} провалидирован для отката в Stand I (dry-run, без SSH).",
                target=hname,
                advance=True,
            )
        await _emit(
            "stackhand_sync",
            "running",
            "Симуляция сброса БД Stackhand в чистый Stand I (0 серверов).",
        )
        await _emit(
            "stackhand_sync",
            "completed",
            "Сброс БД Stackhand в Stand I (dry-run) завершён (БД не изменялась).",
            advance=True,
        )
        summary = (
            f"Dry-run отката в Stand I завершён: {len(restore_hosts)}/{len(restore_hosts)} VPS · "
            "авторизовано 0 серверов (без изменений на VPS и в БД)."
        )
        await _emit("done", "completed", summary, advance=True)
        return ApplyResult(
            succeeded=True,
            applied_vps_count=len(restore_hosts),
            total_vps_count=len(restore_hosts),
            authorized_count=0,
            unauthorized_count=len(restore_hosts),
            errors=[],
            summary_message=summary,
        )


class JobManager:
    """Manages async apply jobs, single-flight locking (409), SSE pub/sub, and Applied state."""

    def __init__(self, backend: ApplyBackend) -> None:
        self._backend = backend
        self._lock = asyncio.Lock()
        self._jobs: dict[str, ApplyJobState] = {}
        self._active_job_id: str | None = None
        self._subscribers: dict[str, list[asyncio.Queue[ApplyStepEvent | None]]] = {}
        self._tasks: dict[str, asyncio.Task[None]] = {}
        self._applied_stand: StandId | None = None
        self._applied_at: str | None = None
        self._applied_state: SandboxDesiredState | None = None

    @property
    def backend(self) -> ApplyBackend:
        return self._backend

    def get_job(self, job_id: str) -> ApplyJobState | None:
        job = self._jobs.get(job_id)
        return job.model_copy(deep=True) if job is not None else None

    def get_state_snapshot(self) -> AppliedStateSnapshot:
        active_job: ApplyJobState | None = None
        if self._active_job_id is not None:
            raw_active = self._jobs.get(self._active_job_id)
            if raw_active is not None:
                active_job = raw_active.model_copy(deep=True)
        return AppliedStateSnapshot(
            applied_stand=self._applied_stand,
            applied_at=self._applied_at,
            applied_state=(
                self._applied_state.model_copy(deep=True) if self._applied_state is not None else None
            ),
            active_job=active_job,
        )

    async def start_apply(self, state: SandboxDesiredState) -> ApplyJobState:
        """Start an async apply job, rejecting concurrent applies with ``ApplyConflictError``."""
        async with self._lock:
            if self._active_job_id is not None:
                active = self._jobs.get(self._active_job_id)
                if active is not None and active.status in ("pending", "running"):
                    raise ApplyConflictError(
                        f"Применение стенда уже выполняется (задача {self._active_job_id}). "
                        "Дождитесь завершения перед новым запуском."
                    )

            # Run backend precheck (e.g., Step-0 protected_install check in S-P2) before creating job.
            await self._backend.precheck(state)

            job_id = f"job-{uuid4().hex[:12]}"
            live_count = sum(1 for s in state.servers if s.host_kind == "live_vps")
            auth_count = sum(1 for s in state.servers if s.authorized_in_stackhand)
            job = ApplyJobState(
                job_id=job_id,
                stand_id=state.stand_id,
                connection_mode=state.connection_mode,
                dry_run=self._backend.is_dry_run,
                status="running",
                started_at=utc_now_iso(),
                applied_vps_count=0,
                total_vps_count=live_count,
                authorized_count=auth_count,
                unauthorized_count=len(state.servers) - auth_count,
                steps=[],
                errors=[],
            )
            self._jobs[job_id] = job
            self._subscribers[job_id] = []
            self._active_job_id = job_id

            state_copy = state.model_copy(deep=True)
            task = asyncio.create_task(
                self._run_job(job_id, state_copy, is_restore=False),
                name=f"sandbox-apply-{job_id}",
            )
            self._tasks[job_id] = task
            return job.model_copy(deep=True)

    async def start_restore_stand_i(self, stand_i_state: SandboxDesiredState) -> ApplyJobState:
        """Start an async Stand I restore job obeying Step-0 precheck and single-active-job 409 lock."""
        async with self._lock:
            if self._active_job_id is not None:
                active = self._jobs.get(self._active_job_id)
                if active is not None and active.status in ("pending", "running"):
                    raise ApplyConflictError(
                        f"Операция со стендом уже выполняется (задача {self._active_job_id}). "
                        "Дождитесь завершения перед запуском отката в Stand I."
                    )

            await self._backend.precheck(stand_i_state)

            job_id = f"job-{uuid4().hex[:12]}"
            total_vps = len(ALLOWED_LIVE_VPS_HOSTS)
            job = ApplyJobState(
                job_id=job_id,
                stand_id="I",
                connection_mode=stand_i_state.connection_mode,
                dry_run=self._backend.is_dry_run,
                status="running",
                started_at=utc_now_iso(),
                applied_vps_count=0,
                total_vps_count=total_vps,
                authorized_count=0,
                unauthorized_count=len(stand_i_state.servers),
                steps=[],
                errors=[],
            )
            self._jobs[job_id] = job
            self._subscribers[job_id] = []
            self._active_job_id = job_id

            state_copy = stand_i_state.model_copy(deep=True)
            task = asyncio.create_task(
                self._run_job(job_id, state_copy, is_restore=True),
                name=f"sandbox-restore-{job_id}",
            )
            self._tasks[job_id] = task
            return job.model_copy(deep=True)

    async def _publish_event(self, job_id: str, event: ApplyStepEvent) -> None:
        sanitized = event.model_copy(update={"message": scrub_secret_text(event.message)})
        job = self._jobs[job_id]
        job.steps.append(sanitized)
        for queue in list(self._subscribers.get(job_id, ())):
            queue.put_nowait(sanitized)

    async def _run_job(
        self,
        job_id: str,
        state: SandboxDesiredState,
        *,
        is_restore: bool = False,
    ) -> None:
        job = self._jobs[job_id]
        try:
            if is_restore:
                result: ApplyResult = await self._backend.restore_stand_i(
                    state.connection_mode,
                    job_id=job_id,
                    emit=lambda ev: self._publish_event(job_id, ev),
                )
            else:
                result = await self._backend.apply(
                    state,
                    job_id=job_id,
                    emit=lambda ev: self._publish_event(job_id, ev),
                )
            finished_at = utc_now_iso()
            job.finished_at = finished_at
            job.applied_vps_count = result.applied_vps_count
            job.total_vps_count = result.total_vps_count
            job.authorized_count = result.authorized_count
            job.unauthorized_count = result.unauthorized_count
            job.errors = [scrub_secret_text(err) for err in result.errors]
            job.summary_message = scrub_secret_text(result.summary_message)
            if result.succeeded:
                job.status = "completed"
                self._applied_stand = state.stand_id
                self._applied_at = finished_at
                self._applied_state = state.model_copy(deep=True)
            else:
                job.status = "failed"
        except asyncio.CancelledError:
            job.status = "failed"
            job.finished_at = utc_now_iso()
            job.errors.append("Задача применения была отменена.")
            raise
        except Exception as exc:  # noqa: BLE001
            err_msg = scrub_secret_text(f"{type(exc).__name__}: {exc}")
            job.status = "failed"
            job.finished_at = utc_now_iso()
            job.errors.append(err_msg)
            job.summary_message = f"Ошибка применения стенда {state.stand_id}: {err_msg}"
            next_seq = (job.steps[-1].seq + 1) if job.steps else 1
            await self._publish_event(
                job_id,
                ApplyStepEvent(
                    seq=next_seq,
                    job_id=job_id,
                    step="error",
                    status="failed",
                    message=job.summary_message,
                    timestamp=job.finished_at,
                    progress_pct=100,
                ),
            )
        finally:
            if self._active_job_id == job_id:
                self._active_job_id = None
            for queue in list(self._subscribers.get(job_id, ())):
                queue.put_nowait(None)
            self._tasks.pop(job_id, None)

    def subscribe(
        self,
        job_id: str,
    ) -> tuple[list[ApplyStepEvent], asyncio.Queue[ApplyStepEvent | None] | None]:
        """Return ``(backlog, live_queue)`` for SSE subscribers; ``live_queue`` is None if terminal."""
        job = self._jobs.get(job_id)
        if job is None:
            raise KeyError(job_id)
        backlog = [ev.model_copy(deep=True) for ev in job.steps]
        if job.status in ("completed", "failed"):
            return backlog, None
        queue: asyncio.Queue[ApplyStepEvent | None] = asyncio.Queue()
        self._subscribers.setdefault(job_id, []).append(queue)
        return backlog, queue

    def unsubscribe(self, job_id: str, queue: asyncio.Queue[ApplyStepEvent | None]) -> None:
        subs = self._subscribers.get(job_id)
        if subs is not None and queue in subs:
            subs.remove(queue)

    async def wait_for_job(self, job_id: str, timeout_s: float = 10.0) -> ApplyJobState:
        """Await completion of a background job (primarily for tests and graceful shutdown)."""
        task = self._tasks.get(job_id)
        if task is not None:
            await asyncio.wait_for(asyncio.shield(task), timeout=timeout_s)
        job = self.get_job(job_id)
        if job is None:
            raise KeyError(job_id)
        return job

    async def shutdown(self) -> None:
        """Cancel any active background apply tasks on FastAPI shutdown."""
        pending = list(self._tasks.values())
        for task in pending:
            task.cancel()
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)
        self._tasks.clear()
        self._active_job_id = None


__all__ = [
    "ApplyBackend",
    "ApplyConflictError",
    "ApplyResult",
    "DryRunApplyBackend",
    "JobManager",
    "StepCallback",
    "utc_now_iso",
]
