"""S-P2-T11. Live ``CP-S1`` smoke verification helper across the 5 allowed stand VPSes.

Designed for Root's live ``CP-S1`` checkpoint after ``S-P2`` merges:
- Strictly enforces ``clean-probe`` and ``bastion-svc`` exclusion guardrails before any SSH.
- Verifies ``wg-stand`` interface & peer state remain untouched before and after ``LiveApplyBackend``.
- Executes ``LiveApplyBackend.apply(...)`` and verifies readback using real Group H ``HandleExecutor``.
- Never touches live VPSes when imported or unit-tested with injected collaborators.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import asyncssh

from stackhand.eval.stand_provision import (
    DEFAULT_EVALBOT_KEY_PATH,
    DEFAULT_KNOWN_HOSTS_PATH,
    STAND_WG_INTERFACE,
    StandTopology,
    load_stand_topology,
)
from stackhand.handles import (
    Connection,
    HandleExecutor,
    HandleResult,
    HostReader,
    HostRuntimeContext,
    Observation,
    Window,
)
from stackhand.sandbox.engine import LiveApplyBackend
from stackhand.sandbox.jobs import ApplyResult
from stackhand.sandbox.models import (
    ALLOWED_LIVE_VPS_HOSTS,
    ApplyStepEvent,
    ConnectionMode,
    SandboxDesiredState,
)
from stackhand.sandbox.presets import build_stand_defaults
from stackhand.sandbox.remote_mutator import assert_allowed_live_target

WgStateProbe = Callable[[str, str], Awaitable[str]]


@dataclass(frozen=True)
class WgStandCheckResult:
    """Comparison of ``wg-stand`` interface state before and after sandbox apply."""

    host_name: str
    intact: bool
    before_summary: str
    after_summary: str
    reason: str = ""


@dataclass(frozen=True)
class HandleReadbackSpec:
    """One Group H handle verification call to run against a target VPS after apply."""

    host_name: str
    handle_name: str
    arguments: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class CpS1SmokePlan:
    """Complete live ``CP-S1`` smoke plan: desired state + readback checks across allowed VPSes."""

    desired_state: SandboxDesiredState
    target_hosts: tuple[str, ...]
    readbacks: tuple[HandleReadbackSpec, ...]


@dataclass(frozen=True)
class CpS1SmokeReport:
    """Structured summary produced by ``run_cp_s1_smoke``."""

    ok: bool
    apply_result: ApplyResult
    wg_checks: tuple[WgStandCheckResult, ...]
    readback_outcomes: dict[str, str]
    errors: tuple[str, ...]


def assert_smoke_targets_safe(
    host_names: Sequence[str],
    *,
    topology: StandTopology | None = None,
    topology_path: Path | str | None = None,
) -> tuple[str, ...]:
    """Validate that every smoke target is in ``ALLOWED_LIVE_VPS_HOSTS`` (rejects ``clean-probe``/``bastion-svc``)."""
    checked: list[str] = []
    for name in host_names:
        ips: list[str | None] = []
        if topology is not None and name in topology.hosts:
            spec = topology.get_host(name)
            ips.extend([spec.public_ip, spec.vpc_ip, spec.stand_ip])
        assert_allowed_live_target(
            name,
            *ips,
            topology=topology,
            topology_path=topology_path,
        )
        if name not in checked:
            checked.append(name)
    return tuple(checked)


def check_wg_stand_intact(
    *,
    host_name: str,
    before_wg_output: str,
    after_wg_output: str,
) -> WgStandCheckResult:
    """Verify that ``wg-stand`` interface address/peers were not modified by sandbox mutations."""
    before_norm = _normalize_wg_snapshot(before_wg_output)
    after_norm = _normalize_wg_snapshot(after_wg_output)
    if not before_norm:
        return WgStandCheckResult(
            host_name=host_name,
            intact=False,
            before_summary=before_norm,
            after_summary=after_norm,
            reason=f"Интерфейс {STAND_WG_INTERFACE} не обнаружен до применения.",
        )
    if before_norm != after_norm:
        return WgStandCheckResult(
            host_name=host_name,
            intact=False,
            before_summary=before_norm,
            after_summary=after_norm,
            reason=f"Конфигурация {STAND_WG_INTERFACE} изменилась после применения.",
        )
    return WgStandCheckResult(
        host_name=host_name,
        intact=True,
        before_summary=before_norm,
        after_summary=after_norm,
        reason="ok",
    )


def _normalize_wg_snapshot(raw_output: str) -> str:
    """Keep stable interface/IP lines (ignoring volatile handshake counters/bytes)."""
    stable: list[str] = []
    for line in raw_output.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.startswith(("inet ", "interface:", "public key:", "peer:", "allowed ips:", "endpoint:")) or (
            STAND_WG_INTERFACE in stripped and "UP" in stripped
        ):
            stable.append(stripped)
    return "\n".join(stable)


def build_cp_s1_verification_plan(
    *,
    connection_mode: ConnectionMode = "public",
    topology: StandTopology | None = None,
    topology_path: Path | str | None = None,
    now: datetime | None = None,
) -> CpS1SmokePlan:
    """Build canonical Stand M smoke plan + Group H handle readbacks for live ``CP-S1`` acceptance."""
    topo = topology if topology is not None else load_stand_topology(path=topology_path)
    desired = build_stand_defaults("M", connection_mode=connection_mode, topology=topo)
    live_names = [s.host_name for s in desired.servers if s.host_kind == "live_vps"]
    target_hosts = assert_smoke_targets_safe(live_names, topology=topo)

    anchor = (now if now is not None else datetime.now(UTC)).astimezone(UTC).replace(microsecond=0)
    win_24h = Window.from_datetimes(anchor - timedelta(hours=24), anchor).model_dump(mode="json")
    win_7d = Window.from_datetimes(anchor - timedelta(days=7), anchor).model_dump(mode="json")
    win_14d = Window.from_datetimes(anchor - timedelta(days=14), anchor).model_dump(mode="json")

    readbacks: list[HandleReadbackSpec] = [
        HandleReadbackSpec("web-01", "web.now_probe", {}),
        HandleReadbackSpec("web-01", "web.cert_expiry", {"site": "example-trade.ru"}),
        HandleReadbackSpec("web-01", "web.access_excerpt", {"window": win_24h, "filter": "GET", "max_lines": 20}),
        HandleReadbackSpec("web-01", "host.ssh_access", {}),
        HandleReadbackSpec("web-01", "host.volumes_usage", {"window": win_14d}),
        HandleReadbackSpec("srv-1c", "host.sched_jobs", {"window": win_7d}),
        HandleReadbackSpec("srv-1c", "host.backup_files", {"path": "/backup/pg"}),
        HandleReadbackSpec("acc-01", "docker.now_containers", {}),
        HandleReadbackSpec("acc-01", "docker.container_resources", {"window": win_24h}),
        HandleReadbackSpec("gw-01", "host.now_resources", {}),
        HandleReadbackSpec("gw-01", "host.load_profile", {"window": win_7d, "resource": "cpu", "step": "day"}),
    ]

    return CpS1SmokePlan(
        desired_state=desired,
        target_hosts=target_hosts,
        readbacks=tuple(readbacks),
    )


async def default_wg_stand_probe(
    host_name: str,
    ip: str,
    *,
    evalbot_key_path: Path | str = DEFAULT_EVALBOT_KEY_PATH,
    known_hosts_path: Path | str = DEFAULT_KNOWN_HOSTS_PATH,
) -> str:
    """Read-only probe of ``ip -4 addr show dev wg-stand`` over SSH as ``evalbot``."""
    assert_allowed_live_target(host_name, ip)
    async with asyncssh.connect(
        host=ip,
        username="evalbot",
        client_keys=[str(evalbot_key_path)],
        known_hosts=str(known_hosts_path),
        connect_timeout=10.0,
    ) as conn:
        res = await conn.run(f"/usr/sbin/ip -4 addr show dev {STAND_WG_INTERFACE}", check=False, timeout=10.0)
        return str(res.stdout or "")


async def run_cp_s1_smoke(
    plan: CpS1SmokePlan,
    *,
    backend: LiveApplyBackend,
    wg_probe: WgStateProbe | None = None,
    executor: HandleExecutor | None = None,
    reader_factory: Callable[[str, str], HostReader] | None = None,
    evalbot_key_path: Path | str = DEFAULT_EVALBOT_KEY_PATH,
    known_hosts_path: Path | str = DEFAULT_KNOWN_HOSTS_PATH,
) -> CpS1SmokeReport:
    """Execute live ``CP-S1`` smoke: guard targets -> snapshot ``wg-stand`` -> apply -> verify ``wg-stand`` & H handles."""
    assert_smoke_targets_safe(plan.target_hosts)
    hosts_by_name = {srv.host_name: srv for srv in plan.desired_state.servers}
    probe = wg_probe or (
        lambda h, ip: default_wg_stand_probe(
            h,
            ip,
            evalbot_key_path=evalbot_key_path,
            known_hosts_path=known_hosts_path,
        )
    )

    before_wg: dict[str, str] = {}
    for hname in plan.target_hosts:
        srv = hosts_by_name[hname]
        before_wg[hname] = await probe(hname, srv.ip)

    events: list[ApplyStepEvent] = []

    async def _collect(ev: ApplyStepEvent) -> None:
        events.append(ev)

    apply_res = await backend.apply(plan.desired_state, job_id="cp-s1-smoke", emit=_collect)

    wg_checks: list[WgStandCheckResult] = []
    errors: list[str] = list(apply_res.errors)
    for hname in plan.target_hosts:
        srv = hosts_by_name[hname]
        after_out = await probe(hname, srv.ip)
        chk = check_wg_stand_intact(
            host_name=hname,
            before_wg_output=before_wg[hname],
            after_wg_output=after_out,
        )
        wg_checks.append(chk)
        if not chk.intact:
            errors.append(f"wg-stand check failed on {hname}: {chk.reason}")

    handle_exec = executor if executor is not None else HandleExecutor()
    readback_outcomes: dict[str, str] = {}

    effective_reader_factory: Callable[[str, str], HostReader]
    if reader_factory is None:
        raw_key = Path(evalbot_key_path).read_bytes()

        def _default_reader(hname: str, ip: str) -> HostReader:
            assert_allowed_live_target(hname, ip)
            conn = Connection(
                host=ip,
                user="evalbot",
                private_key=raw_key,
                known_hosts=str(known_hosts_path),
            )
            return HostReader(conn)

        effective_reader_factory = _default_reader
    else:
        effective_reader_factory = reader_factory

    for spec in plan.readbacks:
        target_srv = hosts_by_name.get(spec.host_name)
        if target_srv is None:
            continue
        assert_allowed_live_target(target_srv.host_name, target_srv.ip)
        reader = effective_reader_factory(target_srv.host_name, target_srv.ip)
        key = f"{spec.host_name}:{spec.handle_name}"
        res: HandleResult = await handle_exec.execute(
            spec.handle_name,
            spec.arguments,
            reader,
            HostRuntimeContext(),
        )
        if isinstance(res, Observation):
            readback_outcomes[key] = f"ok({len(res.data)} rows)"
        else:
            readback_outcomes[key] = f"error({res.code}:{res.subcode})"
            errors.append(f"Handle readback {key} failed: {res.code}/{res.subcode} — {res.comment}")

    all_wg_ok = all(c.intact for c in wg_checks)
    return CpS1SmokeReport(
        ok=apply_res.succeeded and all_wg_ok and len(errors) == 0,
        apply_result=apply_res,
        wg_checks=tuple(wg_checks),
        readback_outcomes=readback_outcomes,
        errors=tuple(errors),
    )


__all__ = [
    "ALLOWED_LIVE_VPS_HOSTS",
    "CpS1SmokePlan",
    "CpS1SmokeReport",
    "HandleReadbackSpec",
    "WgStandCheckResult",
    "WgStateProbe",
    "assert_smoke_targets_safe",
    "build_cp_s1_verification_plan",
    "check_wg_stand_intact",
    "default_wg_stand_probe",
    "run_cp_s1_smoke",
]
