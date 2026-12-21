"""S04–S06. Production ``LiveApplyBackend`` orchestrating Step-0 quiesce, batched VPS SSH mutators, and Stackhand sync."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx

from stackhand.app.journal import scrub_secret_text
from stackhand.eval.stand_provision import (
    DEFAULT_EVAL_SEED_KEY_PATH,
    DEFAULT_EVALBOT_KEY_PATH,
    DEFAULT_KNOWN_HOSTS_PATH,
    StandTopology,
    load_stand_topology,
)
from stackhand.sandbox.guardrails import ALLOWED_LIVE_VPS_HOSTS
from stackhand.sandbox.history_builder import (
    build_host_history_bundle,
    sync_backup_path_with_passport,
)
from stackhand.sandbox.jobs import ApplyResult, StepCallback, utc_now_iso
from stackhand.sandbox.models import (
    ApplyStepEvent,
    ApplyStepStatus,
    ConnectionMode,
    SandboxDesiredState,
    ServerSandboxConfig,
)
from stackhand.sandbox.remote_mutator import (
    HostMutationResult,
    RemoteCommandRunner,
    RemoteMutator,
)
from stackhand.sandbox.stackhand_sync import StackhandSyncClient
from stackhand.sandbox.status import DEFAULT_STACKHAND_URL

_MOSCOW_TZ = ZoneInfo("Europe/Moscow")
ALL_LIVE_RESTORE_HOSTS: tuple[str, ...] = ALLOWED_LIVE_VPS_HOSTS


def _format_msk_hhmm(dt_utc: datetime) -> str:
    return dt_utc.astimezone(_MOSCOW_TZ).strftime("%H:%M MSK")


class LiveApplyBackend:
    """Real apply backend executing Step-0 -> concurrent VPS SSH mutators -> Step-2 Stackhand sync."""

    def __init__(
        self,
        *,
        stackhand_url: str = DEFAULT_STACKHAND_URL,
        stackhand_db: Path | str | None = None,
        topology: StandTopology | None = None,
        topology_path: Path | str | None = None,
        evalbot_key_path: Path | str = DEFAULT_EVALBOT_KEY_PATH,
        eval_seed_key_path: Path | str = DEFAULT_EVAL_SEED_KEY_PATH,
        known_hosts_path: Path | str = DEFAULT_KNOWN_HOSTS_PATH,
        mutator: RemoteMutator | None = None,
        runner: RemoteCommandRunner | None = None,
        sync_client: StackhandSyncClient | None = None,
        http_client: httpx.AsyncClient | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        clock: Callable[[], datetime] | None = None,
        host_timeout_s: float = 60.0,
    ) -> None:
        self._topology = topology
        self._topology_path = Path(topology_path) if topology_path is not None else None
        self._clock: Callable[[], datetime] = clock if clock is not None else (lambda: datetime.now(UTC))
        self.mutator: RemoteMutator = (
            mutator
            if mutator is not None
            else RemoteMutator(
                runner=runner,
                eval_seed_key_path=eval_seed_key_path,
                known_hosts_path=known_hosts_path,
                topology=topology,
                topology_path=topology_path,
                timeout_s=host_timeout_s,
            )
        )
        self.sync_client: StackhandSyncClient = (
            sync_client
            if sync_client is not None
            else StackhandSyncClient(
                stackhand_url=stackhand_url,
                stackhand_db=stackhand_db,
                evalbot_key_path=evalbot_key_path,
                known_hosts_path=known_hosts_path,
                http_client=http_client,
                transport=transport,
            )
        )

    @property
    def is_dry_run(self) -> bool:
        return False

    async def precheck(self, state: SandboxDesiredState) -> None:
        """Step-0 precheck BEFORE starting a background job or opening any SSH connection."""
        del state
        await self.sync_client.quiesce_stackhand_before_apply()

    async def apply(
        self,
        state: SandboxDesiredState,
        *,
        job_id: str,
        emit: StepCallback,
    ) -> ApplyResult:
        """Apply declarative stand state across live VPSes concurrently and sync Stackhand atomically."""
        apply_started_at = self._clock().astimezone(UTC)

        # Synchronize backup paths into server passports (respecting sync_backup_path_with_passport flag).
        synced_servers: list[ServerSandboxConfig] = [
            sync_backup_path_with_passport(srv) for srv in state.servers
        ]
        live_hosts = [srv for srv in synced_servers if srv.host_kind == "live_vps"]
        authorized_count = sum(1 for srv in synced_servers if srv.authorized_in_stackhand)
        unauthorized_count = len(synced_servers) - authorized_count

        total_milestones = 2 + len(live_hosts) + 1
        completed_milestones = 0
        seq = 0
        emit_lock = asyncio.Lock()

        async def _emit(
            step: str,
            status: ApplyStepStatus,
            message: str,
            *,
            target: str | None = None,
            advance: bool = False,
        ) -> None:
            nonlocal seq, completed_milestones
            async with emit_lock:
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
                        message=scrub_secret_text(message),
                        timestamp=utc_now_iso(),
                        progress_pct=pct,
                    )
                )

        # Step 0: Guard protected_install & quiesce active Stackhand session BEFORE any SSH mutation.
        await _emit(
            "step0_quiesce",
            "running",
            "Шаг 0: проверка состояния Stackhand и остановка активной сессии до SSH-мутаций.",
        )
        quiesce = await self.sync_client.quiesce_stackhand_before_apply()
        await _emit("step0_quiesce", "completed", quiesce.detail, advance=True)

        # Step 1: Concurrent batched SSH mutation across all live_vps hosts (isolating per-host errors).
        errors: list[str] = []

        async def _mutate_one(srv: ServerSandboxConfig) -> HostMutationResult:
            await _emit(
                f"vps:{srv.host_name}",
                "running",
                (
                    f"Настройка VPS {srv.host_name} ({srv.ip}), "
                    f"режим логгера: {srv.history_state.logger_mode}."
                ),
                target=srv.host_name,
            )
            bundle = build_host_history_bundle(srv, apply_started_at)
            outcome = await self.mutator.apply_host(
                srv,
                apply_started_at=apply_started_at,
                history_bundle=bundle,
            )
            await _emit(
                f"vps:{srv.host_name}",
                "completed" if outcome.ok else "failed",
                outcome.summary,
                target=srv.host_name,
                advance=True,
            )
            return outcome

        host_results: list[HostMutationResult] = []
        if live_hosts:
            host_results = list(await asyncio.gather(*(_mutate_one(srv) for srv in live_hosts)))
        applied_vps_count = sum(1 for r in host_results if r.ok)
        for res in host_results:
            if not res.ok:
                errors.append(f"{res.host_name}: {res.error or res.summary}")

        # Step 2: Atomic Stackhand synchronization (HTTP /internal/sandbox/reset or offline-only SQLite).
        await _emit(
            "stackhand_sync",
            "running",
            (
                f"Синхронизация Stackhand: авторизовано {authorized_count}, "
                f"неизвестно {unauthorized_count}."
            ),
        )
        sync_ok = False
        try:
            sync_outcome = await self.sync_client.sync_stackhand_servers(
                synced_servers,
                apply_started_at=apply_started_at,
            )
            sync_ok = True
            await _emit("stackhand_sync", "completed", sync_outcome.detail, advance=True)
        except Exception as exc:  # noqa: BLE001 — capture clean error without losing partial VPS report
            err_text = scrub_secret_text(f"stackhand_sync: {type(exc).__name__}: {exc}")
            errors.append(err_text)
            await _emit("stackhand_sync", "failed", err_text, advance=True)

        all_ok = sync_ok and (applied_vps_count == len(live_hosts))
        msk_time = _format_msk_hhmm(apply_started_at)
        if all_ok:
            summary = (
                f"Применено в {msk_time} · {applied_vps_count}/{len(live_hosts)} VPS · "
                f"авторизовано {authorized_count}, неизвестно {unauthorized_count} · "
                'актуально для вопросов "за последний час / сутки / неделю".'
            )
        else:
            summary = (
                f"Применение стенда {state.stand_id} завершено с ошибками ({msk_time}): "
                f"{applied_vps_count}/{len(live_hosts)} VPS, ошибок: {len(errors)}."
            )

        await _emit("done", "completed" if all_ok else "failed", summary, advance=True)

        return ApplyResult(
            succeeded=all_ok,
            applied_vps_count=applied_vps_count,
            total_vps_count=len(live_hosts),
            authorized_count=authorized_count,
            unauthorized_count=unauthorized_count,
            errors=errors,
            summary_message=summary,
        )

    async def restore_stand_i(
        self,
        connection_mode: ConnectionMode,
        *,
        job_id: str,
        emit: StepCallback,
    ) -> ApplyResult:
        """Restore all 5 allowed live VPSes to clean Stand I (full ``telegraf`` purge) and wipe Stackhand DB."""
        apply_started_at = self._clock().astimezone(UTC)
        topo = (
            self._topology
            if self._topology is not None
            else load_stand_topology(path=self._topology_path)
        )
        targets: list[tuple[str, str]] = []
        for hname in ALL_LIVE_RESTORE_HOSTS:
            spec = topo.get_host(hname)
            ip = spec.public_ip if connection_mode == "public" else spec.stand_ip
            targets.append((hname, ip))

        total_milestones = 2 + len(targets) + 1
        completed_milestones = 0
        seq = 0
        emit_lock = asyncio.Lock()

        async def _emit(
            step: str,
            status: ApplyStepStatus,
            message: str,
            *,
            target: str | None = None,
            advance: bool = False,
        ) -> None:
            nonlocal seq, completed_milestones
            async with emit_lock:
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
                        message=scrub_secret_text(message),
                        timestamp=utc_now_iso(),
                        progress_pct=pct,
                    )
                )

        # Step 0: Guard protected_install & quiesce active session BEFORE any SSH.
        await _emit(
            "step0_quiesce",
            "running",
            "Шаг 0: проверка блокировок Stackhand перед откатом в чистый Stand I.",
        )
        quiesce = await self.sync_client.quiesce_stackhand_before_apply()
        await _emit("step0_quiesce", "completed", quiesce.detail, advance=True)

        # Step 1: Concurrent Stand I cleanup + telegraf purge across all 5 live VPSes.
        errors: list[str] = []

        async def _restore_one(hname: str, ip: str) -> HostMutationResult:
            await _emit(
                f"vps:{hname}",
                "running",
                f"Откат {hname} ({ip}) в чистый Stand I и удаление telegraf.",
                target=hname,
            )
            outcome = await self.mutator.restore_host_stand_i(host_name=hname, ip=ip)
            await _emit(
                f"vps:{hname}",
                "completed" if outcome.ok else "failed",
                outcome.summary,
                target=hname,
                advance=True,
            )
            return outcome

        host_results = list(await asyncio.gather(*(_restore_one(h, ip) for h, ip in targets)))
        restored_count = sum(1 for r in host_results if r.ok)
        for res in host_results:
            if not res.ok:
                errors.append(f"{res.host_name}: {res.error or res.summary}")

        # Step 2: Wipe Stackhand DB to 0 authorized servers.
        await _emit(
            "stackhand_sync",
            "running",
            "Сброс БД Stackhand в чистый Stand I (0 авторизованных серверов).",
        )
        sync_ok = False
        try:
            sync_outcome = await self.sync_client.sync_stackhand_servers(
                [],
                apply_started_at=apply_started_at,
            )
            sync_ok = True
            await _emit("stackhand_sync", "completed", sync_outcome.detail, advance=True)
        except Exception as exc:  # noqa: BLE001
            err_text = scrub_secret_text(f"stackhand_sync: {type(exc).__name__}: {exc}")
            errors.append(err_text)
            await _emit("stackhand_sync", "failed", err_text, advance=True)

        all_ok = sync_ok and (restored_count == len(targets))
        msk_time = _format_msk_hhmm(apply_started_at)
        if all_ok:
            summary = (
                f"Стенд возвращён в чистый Stand I ({msk_time}): "
                f"{restored_count}/{len(targets)} VPS очищены (telegraf удалён), авторизовано 0 серверов."
            )
        else:
            summary = (
                f"Откат в Stand I завершён с ошибками ({msk_time}): "
                f"{restored_count}/{len(targets)} VPS, ошибок: {len(errors)}."
            )

        await _emit("done", "completed" if all_ok else "failed", summary, advance=True)

        return ApplyResult(
            succeeded=all_ok,
            applied_vps_count=restored_count,
            total_vps_count=len(targets),
            authorized_count=0,
            unauthorized_count=len(targets),
            errors=errors,
            summary_message=summary,
        )


__all__ = [
    "ALL_LIVE_RESTORE_HOSTS",
    "LiveApplyBackend",
]
