"""Shared test doubles and helpers for Group S (`pytests/sandbox/`)."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from stackhand.eval.stand_provision import (
    FORBIDDEN_STAND_IPS,
    StandTopology,
    load_stand_topology,
)
from stackhand.handles import (
    CommandResult,
    DirEntry,
    PathStat,
    TransportFailure,
)
from stackhand.sandbox.guardrails import (
    DEFAULT_BASTION_IPS,
    FORBIDDEN_MUTABLE_HOSTS,
)
from stackhand.sandbox.jobs import ApplyResult, StepCallback, utc_now_iso
from stackhand.sandbox.models import ApplyStepEvent, ConnectionMode, SandboxDesiredState
from stackhand.sandbox.remote_mutator import RemoteExecResult


def parse_sse_frames(raw_text: str) -> list[dict[str, Any]]:
    """Parse SSE text response into structured frame dicts (``id``, ``event``, ``data``)."""
    frames: list[dict[str, Any]] = []
    for block in raw_text.strip().split("\n\n"):
        if not block.strip() or block.strip().startswith(":"):
            continue
        frame: dict[str, Any] = {}
        for line in block.splitlines():
            if line.startswith("id: "):
                frame["id"] = line[4:].strip()
            elif line.startswith("event: "):
                frame["event"] = line[7:].strip()
            elif line.startswith("data: "):
                frame["data"] = json.loads(line[6:])
        if frame:
            frames.append(frame)
    return frames


class InMemoryHostSession:
    """Minimal read-only HostSession double serving an in-memory ``{path: bytes}`` file map."""

    def __init__(self, files: dict[str, bytes]) -> None:
        self._files = files

    async def stat_path(self, path: str, *, follow_symlinks: bool = True) -> PathStat:
        del follow_symlinks
        data = self._files.get(path)
        if data is None:
            return PathStat(exists=False, kind=None, size_bytes=None, mtime=None, mode=None)
        return PathStat(exists=True, kind="file", size_bytes=len(data), mtime=None, mode=0o644)

    async def read_file(self, path: str, *, max_bytes: int | None = None) -> bytes:
        data = self._files.get(path)
        if data is None:
            raise TransportFailure("source-missing", f"missing {path}", "check path")
        return data[:max_bytes] if max_bytes is not None else data

    async def list_dir(self, path: str) -> list[DirEntry]:
        raise TransportFailure("source-missing", f"no dir {path}", "check path")

    async def run_fixed(self, argv: tuple[str, ...]) -> CommandResult:
        return CommandResult(argv=argv, exit_status=127, stdout="", stderr="unused")


class InMemoryHostReader:
    """HostReader double opening ``InMemoryHostSession`` instances over a fixed file map."""

    def __init__(self, files: dict[str, bytes]) -> None:
        self._files = files

    @asynccontextmanager
    async def open_session(self, timeout_s: float = 30.0) -> AsyncIterator[InMemoryHostSession]:
        del timeout_s
        yield InMemoryHostSession(self._files)


class RecordingSSHRunner:
    """In-memory ``RemoteCommandRunner`` double recording every root Python SSH invocation."""

    def __init__(
        self,
        *,
        exit_status: int = 0,
        stdout: str | None = None,
        stderr: str = "",
        event_log: list[str] | None = None,
    ) -> None:
        self.calls: list[dict[str, Any]] = []
        self._exit_status = exit_status
        self._stdout = stdout
        self._stderr = stderr
        self._event_log = event_log

    async def run_root_python(
        self,
        *,
        host_name: str,
        ip: str,
        script_source: str,
        timeout_s: float = 60.0,
    ) -> RemoteExecResult:
        self.calls.append(
            {
                "host_name": host_name,
                "ip": ip,
                "script_source": script_source,
                "timeout_s": timeout_s,
            }
        )
        if self._event_log is not None:
            self._event_log.append(f"ssh:{host_name}")
        rendered_stdout = (
            self._stdout
            if self._stdout is not None
            else json.dumps({"ok": True, "host": host_name})
        )
        return RemoteExecResult(
            exit_status=self._exit_status,
            stdout=rendered_stdout,
            stderr=self._stderr,
        )


class GatedApplyBackend:
    """``ApplyBackend`` test double that pauses mid-apply on an ``asyncio.Event`` for 409 lock tests."""

    def __init__(self, *, dry_run: bool = True) -> None:
        self._dry_run = dry_run
        self.started = asyncio.Event()
        self.release = asyncio.Event()

    @property
    def is_dry_run(self) -> bool:
        return self._dry_run

    async def precheck(self, state: SandboxDesiredState) -> None:
        del state

    async def apply(
        self,
        state: SandboxDesiredState,
        *,
        job_id: str,
        emit: StepCallback,
    ) -> ApplyResult:
        await emit(
            ApplyStepEvent(
                seq=1,
                job_id=job_id,
                step="step0_quiesce",
                status="running",
                message="Ожидание разрешения шага в тесте.",
                timestamp=utc_now_iso(),
                progress_pct=20,
            )
        )
        self.started.set()
        await self.release.wait()
        await emit(
            ApplyStepEvent(
                seq=2,
                job_id=job_id,
                step="done",
                status="completed",
                message="Завершено.",
                timestamp=utc_now_iso(),
                progress_pct=100,
            )
        )
        live = sum(1 for s in state.servers if s.host_kind == "live_vps")
        auth = sum(1 for s in state.servers if s.authorized_in_stackhand)
        return ApplyResult(
            succeeded=True,
            applied_vps_count=live,
            total_vps_count=live,
            authorized_count=auth,
            unauthorized_count=len(state.servers) - auth,
            errors=[],
            summary_message="Gated apply complete",
        )

    async def restore_stand_i(
        self,
        connection_mode: ConnectionMode,
        *,
        job_id: str,
        emit: StepCallback,
    ) -> ApplyResult:
        del connection_mode
        await emit(
            ApplyStepEvent(
                seq=1,
                job_id=job_id,
                step="done",
                status="completed",
                message="ok",
                timestamp=utc_now_iso(),
                progress_pct=100,
            )
        )
        return ApplyResult(True, 5, 5, 0, 5, [], "restored")


def forbidden_host_tokens(topology: StandTopology | None = None) -> frozenset[str]:
    """Return all forbidden host names and IP strings (``clean-probe`` & ``bastion-svc``)."""
    topo = topology if topology is not None else load_stand_topology()
    bastion = topo.get_host("bastion-svc")
    return frozenset(
        set(FORBIDDEN_MUTABLE_HOSTS)
        | set(FORBIDDEN_STAND_IPS)
        | set(DEFAULT_BASTION_IPS)
        | {bastion.public_ip, bastion.vpc_ip, bastion.stand_ip}
    )


__all__ = [
    "GatedApplyBackend",
    "InMemoryHostReader",
    "InMemoryHostSession",
    "RecordingSSHRunner",
    "forbidden_host_tokens",
    "parse_sse_frames",
]
