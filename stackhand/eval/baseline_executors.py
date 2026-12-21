"""Unified 4-stage live & virtual baseline executors for E17 (add_server_e2e, working_e2e, node_isolate, chains).

Wires all four E17 execution stages directly through real production Group A/H/I/U graphs
and contracts without duplicating scoring, manifest, or sandbox logic:
- ``add_server_e2e`` (26 variants): real ``SessionManager`` + ``build_add_graph`` +
  ``AddGraphDeps(manifest_version="1", manifest_spec_factory=manifest_to_install_spec(build_toolkit_manifest(...)))``
  + real ``H13 SystemToolkitInstaller`` / ``H04PreflightChecker`` (live) or ``SandboxedH13H14Host`` (virtual)
  + post-confirm new work session probes where specified.
- ``working_e2e`` (26 variants): real ``SessionManager`` + ``build_work_graph`` + ``WorkGraphDeps``
  + isolated per-variant SQLite copy via ``build_stand_sqlite_copy`` + real SSH ``HandleExecutor``
  (live) or ``VirtualHostReader`` (virtual) + optional ``TemporaryGpuOverride`` (``acc-01`` one-shot only).
- ``node_isolate`` (155 variants): delegates to ``build_node_isolate_executor`` with per-item
  deterministic ``seed = deterministic_seed(test_id, repeat)`` and ``gpu_sampler``.
- ``chains`` (7 chains / 8 variants): drives all 7 §7.4 chains against the real candidate
  ``attempt_client_factory`` + ``TurnRunner(gpu_sampler=...)`` (``is_fixture=False`` on real candidate
  turns) with Group A ``WaitPointSnapshot`` / ``drive_wait_step`` progression, Chain #4 brand-new work
  chat after add-server confirm, format deduplication by ``(scope_kind, scope_id, model_call_id)``,
  and ``available_servers`` passport for ``judge-orch-report``.
"""

from __future__ import annotations

import asyncio
import contextlib
import copy
import json
import re
import tempfile
from collections.abc import AsyncIterator, Callable, Mapping, Sequence
from dataclasses import asdict, dataclass, field
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any, Literal
from uuid import uuid4

from stackhand.agents import (
    AddGraphDeps,
    InstructionTemplate,
    WorkGraphDeps,
    build_add_graph,
    build_work_graph,
)
from stackhand.agents.acceptance import (
    ScriptedInputStep,
    WaitMismatchError,
    WaitPointSnapshot,
    drive_wait_step,
    extract_wait_point,
)
from stackhand.app.db import create_schema, create_sqlite_engine
from stackhand.app.graph_adapter import GraphStepResult, LangGraphSessionRunner, SessionRuntimeContext
from stackhand.app.install import H04RightsRechecker, InstallManifestSpec
from stackhand.app.journal import JournalStore, redact_secrets
from stackhand.app.replay import BuildIdentity, ManifestIdentity
from stackhand.app.schemas import CreateSessionRequest
from stackhand.app.servers import ServerRepository, TransportCredentials, validate_server_form
from stackhand.app.sessions import SessionManager
from stackhand.app.telemetry import TelemetryRecorder
from stackhand.eval._bundle_export import (
    export_strict_v2_replay_bundle_from_journal,
    read_dispatch_validations_from_journal,
)
from stackhand.eval._common import as_mapping
from stackhand.eval._cycle_shared import (
    BaselineExecutionItem,
    GpuSamplerProtocol,
    ItemExecutorFn,
    assert_no_public_ips_or_secrets,
    create_turn_runner_with_optional_gpu_sampler,
    discover_hardware_gpu_sampler,
    is_readonly_concurrent_item,
    load_forbidden_public_ip_map,
    scrub_public_ips,
)
from stackhand.eval.holdout import (
    apply_holdout_live_stand_setup,
    build_holdout_live_stand_plan,
    build_holdout_runtime_context,
    build_holdout_virtual_inspection_reader,
    build_holdout_virtual_work_reader,
    evaluate_holdout_onboarding_state_checks,
    evaluate_holdout_working_state_checks,
    get_holdout_add_server_spec,
    is_holdout_test_id,
    teardown_holdout_live_stand,
)
from stackhand.eval.judge import (
    ALL_RUBRICS,
    attach_server_passport_to_material,
    build_server_passport,
)
from stackhand.eval.package import (
    LoadedVariant,
    load_inventory_hashes,
    load_test_package,
    resolve_chain,
)
from stackhand.eval.results import (
    CHAIN_MANDATORY_JUDGE_TURNS,
    reconcile_chain_report_with_judge,
    verify_scope_completeness,
)
from stackhand.eval.runner import (
    PermissiveContextGate,
    merge_node_isolate_tool_calls,
    run_node_isolate_variant,
    scoped_eval_variant_env,
)
from stackhand.eval.sandbox import (
    ALLOWED_LIVE_OVERRIDE_HOST,
    GpuNowFixture,
    StandName,
    TemporaryGpuOverride,
    build_stand_sqlite_copy,
    default_stand_records,
)
from stackhand.eval.scoring import (
    JournalCompleteness,
    NormalizedEvent,
    evaluate_e2e_state,
    normalize_journal_events,
    score_format_events,
)
from stackhand.eval.stand_provision import (
    BAD_SSH_CLOSED_PUBLIC_PORT,
    BAD_SSH_KEY_PUBLIC_PORT,
    DEFAULT_EVAL_SEED_KEY_PATH,
    DEFAULT_EVALBOT_KEY_PATH,
    DEFAULT_KNOWN_HOSTS_PATH,
    DEFAULT_TOPOLOGY_PATH,
    STAND_M_CORE_HOSTS,
    StandTopology,
    assert_not_clean_probe,
    load_stand_topology,
)
from stackhand.eval.system_suite import (
    SandboxedH13H14Host,
    TrackingRightsRechecker,
    VirtualHostReader,
    _compact_event_for_observation,
    build_default_inspection_reader,
    generate_self_signed_cert_pem,
    make_jsonl,
    make_sample_backup_files_jsonl,
    make_sample_cpu_mem_jsonl,
    make_sample_volumes_jsonl,
    make_step_clock,
)
from stackhand.handles import (
    Connection,
    HandleExecutor,
    HostObservationProfile,
    HostReader,
    HostRuntimeContext,
    SshAttemptObserver,
    SystemToolkitInstaller,
    ToolkitCatalogRegistry,
    TransportFailure,
    build_toolkit_manifest,
    manifest_to_install_spec,
)
from stackhand.handles.ssh import HostSession
from stackhand.inference import (
    BuildProfile,
    ContextBudgetGate,
    OllamaAttempt,
    RunBuildIdentity,
    get_build_profile,
)

StandMode = Literal["live", "virtual"]
ContextGateMode = Literal["real", "permissive"]

AttemptClientFactory = Callable[[Any, RunBuildIdentity], Any]


@dataclass(frozen=True)
class StandExecutionConfig:
    """Configuration for executing E17 baseline stages in ``live`` (L40 + 6 VPS) or ``virtual`` mode."""

    stand_mode: StandMode = "live"
    ollama_url: str = "http://127.0.0.1:11434"
    topology_path: Path = field(default_factory=lambda: DEFAULT_TOPOLOGY_PATH)
    evalbot_key_path: Path = field(default_factory=lambda: DEFAULT_EVALBOT_KEY_PATH)
    eval_seed_key_path: Path = field(default_factory=lambda: DEFAULT_EVAL_SEED_KEY_PATH)
    known_hosts_path: Path = field(default_factory=lambda: DEFAULT_KNOWN_HOSTS_PATH)
    phoenix_url: str | None = None
    context_gate_mode: ContextGateMode = "real"
    gpu_ssh_target: str | None = None
    gpu_ssh_key: Path | None = None
    gpu_interval_ms: int = 100
    request_timeout_s: float = 180.0
    step_timeout_s: float = 900.0
    max_node_steps: int = 8
    infer_concurrency: int = 1
    work_root: Path | None = None
    bundle_export_root: Path | None = None
    export_bundles: bool = True
    is_scripted_model: bool = False
    prompt_candidate: str | None = None
    handle_variant: str | None = None
    gpu_rate_usd_per_hour: float | None = None
    gpu_rate_source: str | None = None


def _unit_bundle_slug(item: Any) -> str:
    stage = str(getattr(item, "stage", "eval") or "eval")
    tid = str(getattr(item, "test_id", "unit") or "unit")
    var = str(getattr(item, "variant", "A") or "A")
    rep = int(getattr(item, "repeat", 1) or 1)
    raw = f"{stage}__{tid}__{var}__r{rep}"
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", raw).strip("._-")
    return (cleaned or "unit")[:128]


def _resolve_unit_bundle_dir(
    cfg: StandExecutionConfig,
    item: Any,
    fallback_work_dir: Path,
) -> tuple[Path | None, str | None]:
    """Return ``(absolute_bundle_dir, clean_relative_bundle_path)`` when bundle export is enabled."""
    if not cfg.export_bundles:
        return None, None
    slug = _unit_bundle_slug(item)
    if cfg.bundle_export_root is not None:
        return (cfg.bundle_export_root / slug), f"bundles/{slug}"
    if cfg.work_root is not None:
        return (cfg.work_root / "bundles" / slug), f"bundles/{slug}"
    return (fallback_work_dir / "bundles" / slug), f"bundles/{slug}"


def _wrap_executor_with_variant_env(
    exec_fn: Callable[[Any, RunBuildIdentity, Mapping[str, str], Mapping[str, str]], Any],
    cfg: StandExecutionConfig,
) -> Callable[[Any, RunBuildIdentity, Mapping[str, str], Mapping[str, str]], Any]:
    """Propagate ``STACKHAND_PROMPT_CANDIDATE`` / ``STACKHAND_HANDLE_VARIANT`` during graph execution."""
    if cfg.prompt_candidate is None and cfg.handle_variant is None:
        return exec_fn

    async def _wrapped(
        item: Any,
        build_id: RunBuildIdentity,
        role_prompts: Mapping[str, str],
        role_prompt_hashes: Mapping[str, str],
    ) -> dict[str, Any]:
        with scoped_eval_variant_env(
            prompt_candidate=cfg.prompt_candidate,
            handle_variant=cfg.handle_variant,
        ):
            res = exec_fn(item, build_id, role_prompts, role_prompt_hashes)
            if asyncio.iscoroutine(res):
                return await res
            return res  # type: ignore[return-value]

    return _wrapped


class PooledHostReader(HostReader):
    """Persistent-connection ``HostReader`` reusing one real ``asyncssh`` + SFTP ``HostSession`` per unit.

    Eliminates repeated TCP+SSH+SFTP handshakes across the 12 ``insp.*`` calls in a single
    inspection while keeping 100% real SSH commands, real allowlist enforcement, and real
    ``known_hosts`` verification. Must be closed via ``await aclose()`` in ``finally:``.
    """

    def __init__(self, connection: Connection, *, retry_delay_s: float = 5.0) -> None:
        super().__init__(connection, retry_delay_s=retry_delay_s)
        self._lock = asyncio.Lock()
        self._conn: Any | None = None
        self._session: HostSession | None = None

    @contextlib.asynccontextmanager
    async def open_session(
        self,
        timeout_s: float = 30.0,
        *,
        attempt_observer: SshAttemptObserver | None = None,
    ) -> AsyncIterator[HostSession]:
        timeout_val = float(timeout_s)
        async with self._lock:
            timeout_cm = asyncio.timeout(timeout_val)
            try:
                async with timeout_cm:
                    if self._conn is None or self._conn.is_closed() or self._session is None:
                        await self._drop_unlocked()
                        connect_s = max(0.1, (timeout_val - self.retry_delay_s) / 2.0) if timeout_val > self.retry_delay_s else max(0.05, timeout_val)
                        self._conn = await self._connect(connect_s, attempt_observer=attempt_observer)
                        self._session = HostSession(self._conn)
                    try:
                        yield self._session
                    except TransportFailure as tf_exc:
                        if tf_exc.error.subcode in ("unreachable", "timeout", "auth-rejected"):
                            await self._drop_unlocked()
                        raise
                    except Exception:
                        await self._drop_unlocked()
                        raise
            except TransportFailure:
                raise
            except TimeoutError:
                await self._drop_unlocked()
                if timeout_cm.expired():
                    raise TransportFailure(
                        "timeout",
                        "Время выполнения операции по SSH истекло.",
                        "Операция чтения не завершилась за отведённый таймаут.",
                    ) from None
                raise

    async def _drop_unlocked(self) -> None:
        if self._session is not None:
            with contextlib.suppress(Exception):
                await self._session.close()
            self._session = None
        if self._conn is not None:
            with contextlib.suppress(Exception):
                self._conn.close()
                await self._conn.wait_closed()
            self._conn = None

    async def aclose(self) -> None:
        async with self._lock:
            await self._drop_unlocked()


# ---------------------------------------------------------------------------
# 1. Model, Context Gate, Telemetry, GPU Sampler & Manifest Factories
# ---------------------------------------------------------------------------


def build_default_attempt_client_factory(
    profile: str | BuildProfile,
    *,
    ollama_url: str = "http://127.0.0.1:11434",
    timeout_s: float = 180.0,
    gpu_slot: asyncio.Lock | None = None,
) -> AttemptClientFactory:
    """Build real ``OllamaAttempt`` factory wiring pinned profile sampling + per-item ``seed`` + optional GPU slot."""
    prof = get_build_profile(profile)

    def _factory(item: Any, build_id: RunBuildIdentity) -> OllamaAttempt:
        item_seed = int(getattr(item, "seed", build_id.seed))
        model_cfg = prof.to_model_config(seed=item_seed)
        return OllamaAttempt(
            model_cfg,
            base_url=ollama_url,
            timeout_s=timeout_s,
            slot=gpu_slot,
        )

    return _factory


def resolve_context_gate(
    profile: str | BuildProfile,
    mode: ContextGateMode = "real",
) -> Any:
    """Return real Group I ``ContextBudgetGate(profile)`` or offline ``PermissiveContextGate()``."""
    if mode == "permissive":
        return PermissiveContextGate()
    return ContextBudgetGate(get_build_profile(profile))


def create_optional_telemetry_recorder(
    phoenix_url: str | None,
    *,
    service_name: str = "stackhand-eval",
) -> TelemetryRecorder | None:
    """Build a stand ``TelemetryRecorder`` ONLY when ``phoenix_url`` is explicitly configured."""
    if phoenix_url is None or not str(phoenix_url).strip():
        return None
    return TelemetryRecorder(
        env="eval",
        enabled=True,
        service_name=service_name,
        phoenix_otlp_endpoint=str(phoenix_url).strip(),
    )


@contextlib.asynccontextmanager
async def open_optional_hardware_gpu_sampler(
    *,
    ssh_target: str | None,
    ssh_key: Path | str | None = None,
    interval_ms: int = 100,
) -> AsyncIterator[Any]:
    """Open Group I's ``HardwareGpuSampler.for_ssh(...)`` automatically when installed & configured."""
    if not ssh_target or not str(ssh_target).strip():
        yield None
        return

    sampler_cls, _src = discover_hardware_gpu_sampler()
    if sampler_cls is None:
        yield None
        return

    for_ssh = getattr(sampler_cls, "for_ssh", None)
    if not callable(for_ssh):
        yield None
        return

    kwargs: dict[str, Any] = {
        "ssh_target": str(ssh_target).strip(),
        "interval_ms": int(interval_ms),
        "max_gap_ns": 5_000_000_000,
    }
    if ssh_key is not None:
        kwargs["ssh_key"] = Path(ssh_key).expanduser()

    sampler_cm = for_ssh(**kwargs)
    if hasattr(sampler_cm, "__aenter__"):
        async with sampler_cm as sampler:
            yield sampler
    elif hasattr(sampler_cm, "__enter__"):
        with sampler_cm as sampler:
            yield sampler
    else:
        yield sampler_cm


def build_live_manifest_spec_factory(
    *,
    manifest_version: str = "1",
) -> Callable[[Any], InstallManifestSpec]:
    """Build ``AddGraphDeps.manifest_spec_factory`` backed by real ``build_toolkit_manifest`` + ``manifest_to_install_spec``."""
    registry = ToolkitCatalogRegistry(active_version=manifest_version)

    def _factory(consent: Any) -> InstallManifestSpec:
        raw_tags = (
            getattr(consent, "supported_manifest_tags", None)
            or getattr(getattr(consent, "card", None), "tags", None)
            or getattr(consent, "tags", None)
            or ("host",)
        )
        clean_tags = tuple(t for t in raw_tags if not str(t).startswith("unsupported:")) or ("host",)
        profile = HostObservationProfile(
            tags=clean_tags,
            docker_available=("docker" in clean_tags),
        )
        # Prefer build_toolkit_manifest for canonical manifest_version="1", registry for versioned aliases.
        if manifest_version == "1":
            manifest = build_toolkit_manifest(profile)
        else:
            manifest = registry.build_manifest(profile, version=manifest_version)
        return manifest_to_install_spec(manifest)

    return _factory


# ---------------------------------------------------------------------------
# 2. Live SSH Stand Topology Resolver (Strict clean-probe Exclusion)
# ---------------------------------------------------------------------------


class _LiveStandSshResolver:
    """Lazy SSH ``Connection`` resolver for live 6-VPS stand runs (never touches ``clean-probe``)."""

    def __init__(
        self,
        *,
        topology_path: Path,
        evalbot_key_path: Path,
        eval_seed_key_path: Path = DEFAULT_EVAL_SEED_KEY_PATH,
        known_hosts_path: Path = DEFAULT_KNOWN_HOSTS_PATH,
    ) -> None:
        self._topology_path = Path(topology_path)
        self._evalbot_key_path = Path(evalbot_key_path)
        self._eval_seed_key_path = Path(eval_seed_key_path)
        self._known_hosts_path = Path(known_hosts_path)
        self._topology: StandTopology | None = None
        self._key_text: str | None = None
        self._seed_key_text: str | None = None

    def _ensure_loaded(self) -> tuple[StandTopology, str]:
        if self._topology is None:
            self._topology = load_stand_topology(self._topology_path)
        if self._key_text is None:
            self._key_text = self._evalbot_key_path.read_text(encoding="utf-8")
        return self._topology, self._key_text

    def _ensure_seed_key(self) -> str:
        if self._seed_key_text is None:
            self._seed_key_text = self._eval_seed_key_path.read_text(encoding="utf-8")
        return self._seed_key_text

    def resolve_ssh_host(self, ip_or_name: str, *, server_name: str | None = None) -> str:
        assert_not_clean_probe(server_name, ip_or_name)
        topo, _ = self._ensure_loaded()
        if server_name and server_name in topo.hosts:
            return topo.hosts[server_name].public_ip
        for host in topo.hosts.values():
            if ip_or_name in (host.stand_ip, host.public_ip, host.vpc_ip, host.name):
                return host.public_ip
        return ip_or_name

    def connection_for_creds(
        self,
        creds: TransportCredentials,
        *,
        server_name: str | None = None,
        port: int = 22,
    ) -> Connection:
        _, key_text = self._ensure_loaded()
        resolved_host = self.resolve_ssh_host(creds.ip, server_name=server_name)
        assert_not_clean_probe(server_name, creds.ip, resolved_host)
        raw_key = creds.get_ssh_key()
        effective_key = (
            raw_key
            if isinstance(raw_key, str) and "BEGIN " in raw_key
            else key_text
        )
        return Connection(
            host=resolved_host,
            user=creds.user or "evalbot",
            private_key=effective_key,
            known_hosts=str(self._known_hosts_path),
            port=port,
        )

    def privileged_connection_for_creds(
        self,
        creds: TransportCredentials,
        *,
        server_name: str | None = None,
    ) -> Connection:
        """Privileged ``eval-seed`` SSH connection for real H13/H14 root installer/uninstaller."""
        seed_key = self._ensure_seed_key()
        resolved_host = self.resolve_ssh_host(creds.ip, server_name=server_name)
        assert_not_clean_probe(server_name, creds.ip, resolved_host)
        return Connection(
            host=resolved_host,
            user="eval-seed",
            private_key=seed_key,
            known_hosts=str(self._known_hosts_path),
            port=22,
        )

    def make_delegate_connection_factory(
        self,
        *,
        test_id: str,
        variant: str,
    ) -> Callable[[Any, TransportCredentials], Connection]:
        """Map stand overlay IPs to live VPS public IPs, routing fault tests to real bastion bad-ssh ports."""
        topo, key_text = self._ensure_loaded()
        bastion_ip = topo.get_host("bastion-svc").public_ip

        def _factory(target: Any, creds: TransportCredentials) -> Connection:
            sname = str(getattr(target, "server_name", "") or "")
            if test_id == "main/e2e/access-lost/01-ssh-refused" and sname == "srv-1c":
                bad_port = (
                    BAD_SSH_KEY_PUBLIC_PORT if variant == "A" else BAD_SSH_CLOSED_PUBLIC_PORT
                )
                return Connection(
                    host=bastion_ip,
                    user="evalbot",
                    private_key=key_text,
                    known_hosts=str(self._known_hosts_path),
                    port=bad_port,
                )
            if test_id == "chain/02" and sname == "web-01":
                return Connection(
                    host=bastion_ip,
                    user="evalbot",
                    private_key=key_text,
                    known_hosts=str(self._known_hosts_path),
                    port=BAD_SSH_CLOSED_PUBLIC_PORT,
                )
            return self.connection_for_creds(creds, server_name=sname or None)

        return _factory

    def connection_for_delegate_target(
        self,
        target: Any,
        creds: TransportCredentials,
    ) -> Connection:
        sname = getattr(target, "server_name", None)
        return self.connection_for_creds(creds, server_name=sname)

    def connection_for_form(
        self,
        form: Any,
        creds: TransportCredentials,
    ) -> Connection:
        _ = form
        return self.connection_for_creds(creds)


async def cleanup_live_stand_hosts_to_i(
    *,
    host_names: Sequence[str] = ("web-01", "srv-1c", "acc-01", "gw-01", "cafe-05"),
    topology_path: Path = DEFAULT_TOPOLOGY_PATH,
    eval_seed_key_path: Path = DEFAULT_EVAL_SEED_KEY_PATH,
    known_hosts_path: Path = DEFAULT_KNOWN_HOSTS_PATH,
) -> dict[str, Any]:
    """Restore specified live stand VPSes cleanly back to Stand ``I`` (zero telegraf, zero /var/log/stackhand)."""
    import asyncssh

    topo = load_stand_topology(topology_path)
    results: dict[str, Any] = {}
    cleanup_cmd = (
        "sudo -n bash -c '"
        "systemctl stop telegraf >/dev/null 2>&1 || true; "
        "systemctl disable telegraf >/dev/null 2>&1 || true; "
        "apt-get purge -y telegraf >/dev/null 2>&1 || true; "
        "rm -rf /var/log/stackhand /etc/stackhand /var/lib/stackhand "
        "/usr/local/libexec/stackhand /etc/telegraf/telegraf.d/stackhand*.conf "
        "/etc/systemd/system/telegraf.service.d/stackhand*.conf "
        "/etc/nginx/ssl/shop.test.pem; "
        "if [ -f /var/log/nginx/example-trade.access.log ]; then chmod 0644 /var/log/nginx/example-trade.access.log; fi; "
        "systemctl daemon-reload >/dev/null 2>&1 || true; "
        "echo CLEAN_I_OK'"
    )
    for hname in host_names:
        assert_not_clean_probe(hname)
        spec = topo.get_host(hname)
        async with asyncssh.connect(
            spec.public_ip,
            username="eval-seed",
            client_keys=[str(eval_seed_key_path)],
            known_hosts=str(known_hosts_path),
            connect_timeout=20.0,
        ) as conn:
            res = await conn.run(cleanup_cmd, check=False, timeout=90.0)
            results[hname] = {
                "stand_ip": spec.stand_ip,
                "exit_status": res.exit_status,
                "ok": res.exit_status == 0 and "CLEAN_I_OK" in str(res.stdout or ""),
            }
    return {"phase": "stand_i_cleanup", "hosts": results}


async def prepare_live_stand_m_history(
    *,
    host_names: Sequence[str] = (*STAND_M_CORE_HOSTS, "cafe-05"),
    now: datetime | None = None,
    topology_path: Path = DEFAULT_TOPOLOGY_PATH,
    eval_seed_key_path: Path = DEFAULT_EVAL_SEED_KEY_PATH,
    known_hosts_path: Path = DEFAULT_KNOWN_HOSTS_PATH,
) -> dict[str, Any]:
    """Seed canonical Stand ``M`` Telegraf JSONL history on live VPSes for ``working_e2e`` & work chains."""
    import asyncssh

    topo = load_stand_topology(topology_path)
    ref_now = (now or datetime(2026, 10, 27, 7, 0, 0, tzinfo=UTC)).astimezone(UTC)
    results: dict[str, Any] = {}

    for hname in host_names:
        assert_not_clean_probe(hname)
        spec = topo.get_host(hname)
        cpu_j, mem_j, dio_j = make_sample_cpu_mem_jsonl(
            now=ref_now,
            host_name=hname,
            days=8,
            base_cpu=34.0 if hname == "srv-1c" else 22.0,
            peak_cpu=82.0 if hname == "srv-1c" else 58.0,
        )
        vol_j = make_sample_volumes_jsonl(now=ref_now, host_name=hname)
        bkp_dir = "/mnt/nas/pg" if hname == "srv-1c" else "/backup/pg"
        bkp_j = make_sample_backup_files_jsonl(
            snapshot_ts=ref_now,
            host_name=hname,
            backup_dir=bkp_dir,
        )
        files: dict[str, bytes] = {
            "/var/log/stackhand/cpu.jsonl": cpu_j.encode("utf-8"),
            "/var/log/stackhand/mem.jsonl": mem_j.encode("utf-8"),
            "/var/log/stackhand/diskio.jsonl": dio_j.encode("utf-8"),
            "/var/log/stackhand/volumes.jsonl": vol_j.encode("utf-8"),
            "/var/log/stackhand/backup_files.jsonl": bkp_j.encode("utf-8"),
        }
        for fpath, ftxt in _make_sample_jobs_and_logs(ref_now, hname).items():
            files[fpath] = ftxt.encode("utf-8")

        if hname == "web-01":
            cert_pem = generate_self_signed_cert_pem(
                "shop.test",
                not_before=ref_now - timedelta(days=30),
                not_after=ref_now + timedelta(days=60),
            )
            files["/etc/nginx/ssl/shop.test.pem"] = cert_pem
            files["/var/log/nginx/example-trade.access.log"] = (
                b'10.0.1.5 - - [27/Oct/2026:00:15:00 +0300] "GET /catalog HTTP/1.1" 502 157 "-" "curl/8.0"\n'
                b'10.0.1.5 - - [27/Oct/2026:01:20:00 +0300] "POST /import HTTP/1.1" 504 167 "-" "curl/8.0"\n'
            )
        elif hname == "srv-1c":
            files["/mnt/nas/pg/base.dump"] = b"PGDMP-STAND-M-BACKUP-2026-10-27\n"

        async with asyncssh.connect(
            spec.public_ip,
            username="eval-seed",
            client_keys=[str(eval_seed_key_path)],
            known_hosts=str(known_hosts_path),
            connect_timeout=20.0,
        ) as conn:
            await conn.run(
                "sudo -n mkdir -p /var/log/stackhand /etc/nginx/ssl /var/log/nginx /mnt/nas/pg /backup/pg /var/backups/cafe && "
                "sudo -n chmod 0755 /var/log/stackhand",
                check=True,
                timeout=30.0,
            )
            for remote_path, raw_bytes in files.items():
                await conn.run(
                    f"sudo -n tee {remote_path} >/dev/null && sudo -n chmod 0644 {remote_path}",
                    input=raw_bytes,
                    encoding=None,
                    check=True,
                    timeout=30.0,
                )
            results[hname] = {"stand_ip": spec.stand_ip, "seeded_files": len(files), "ok": True}

    return {"phase": "stand_m_prepare", "hosts": results}


def build_live_stand_reset_hook(
    stand_config: StandExecutionConfig,
) -> Callable[[str, int, Path], Any]:
    """Build stage-boundary Stand ``I`` -> Stand ``M`` reset hook for live 6-VPS baseline runs."""

    async def _hook(stage: str, repeat: int, run_dir: Path) -> dict[str, Any]:
        _ = (repeat, run_dir)
        if stand_config.stand_mode != "live":
            return {"stage": stage, "stand_mode": "virtual", "noop": True}
        if stage == "add_server_e2e":
            return await cleanup_live_stand_hosts_to_i(
                topology_path=stand_config.topology_path,
                eval_seed_key_path=stand_config.eval_seed_key_path,
                known_hosts_path=stand_config.known_hosts_path,
            )
        if stage in ("working_e2e", "chains"):
            return await prepare_live_stand_m_history(
                topology_path=stand_config.topology_path,
                eval_seed_key_path=stand_config.eval_seed_key_path,
                known_hosts_path=stand_config.known_hosts_path,
            )
        return {"stage": stage, "noop": True}

    return _hook


# ---------------------------------------------------------------------------
# 3. Rich Virtual Stand Readers (100% Offline Deterministic Execution)
# ---------------------------------------------------------------------------


def _parse_variant_now(input_data: Mapping[str, Any]) -> datetime:
    raw = input_data.get("now")
    if isinstance(raw, str) and raw.strip():
        txt = raw.strip()
        if txt.endswith(("Z", "z")):
            txt = txt[:-1] + "+00:00"
        try:
            dt = datetime.fromisoformat(txt)
            if dt.tzinfo is not None:
                return dt.astimezone(UTC)
        except ValueError:
            pass
    return datetime(2026, 10, 27, 7, 0, 0, tzinfo=UTC)


def _make_sample_jobs_and_logs(now: datetime, host_name: str) -> dict[str, str]:
    ts = int(now.timestamp())
    night_ts = int((now - timedelta(hours=8)).timestamp())
    day_ago_ts = int((now - timedelta(hours=20)).timestamp())
    return {
        "/var/log/stackhand/jobs.jsonl": make_jsonl(
            [
                {
                    "name": "jobs",
                    "tags": {"host": host_name, "kind": "snapshot", "src": "jobs", "v": "1"},
                    "fields": {
                        "jobs_count": 2,
                        "jobs_json": json.dumps(
                            [
                                {
                                    "name": "backup_1c",
                                    "schedule": "0 2 * * *",
                                    "target": "/usr/local/bin/backup_1c.sh",
                                    "source": "/etc/cron.d/backup_1c",
                                },
                                {
                                    "name": "pg_reindex",
                                    "schedule": "0 4 * * 6",
                                    "target": "/usr/local/bin/pg_reindex.sh",
                                    "source": "/etc/cron.d/pg_reindex",
                                },
                            ],
                            ensure_ascii=False,
                        ),
                        "snapshot_complete": True,
                    },
                    "timestamp": ts,
                },
            ]
        ),
        "/var/log/stackhand/job_runs.jsonl": make_jsonl(
            [
                {
                    "name": "coverage",
                    "tags": {"host": host_name, "kind": "event", "src": "job_runs", "v": "1"},
                    "fields": {
                        "record_class": "coverage",
                        "state": "open",
                        "from": day_ago_ts,
                        "through": ts,
                        "position": "journald:cur-jobs",
                    },
                    "timestamp": ts,
                },
                {
                    "name": "job_runs",
                    "tags": {"host": host_name, "kind": "event", "src": "job_runs", "v": "1", "job": "backup_1c"},
                    "fields": {"exit_code": 0, "status": "ok", "duration_s": 42.0},
                    "timestamp": night_ts,
                },
                {
                    "name": "job_runs",
                    "tags": {"host": host_name, "kind": "event", "src": "job_runs", "v": "1", "job": "pg_reindex"},
                    "fields": {"exit_code": 1, "status": "failed", "error": "lock timeout"},
                    "timestamp": day_ago_ts,
                },
            ]
        ),
        "/var/log/stackhand/auth.jsonl": make_jsonl(
            [
                {
                    "name": "coverage",
                    "tags": {"host": host_name, "kind": "event", "src": "auth", "v": "1"},
                    "fields": {
                        "record_class": "coverage",
                        "state": "open",
                        "from": day_ago_ts,
                        "through": ts,
                        "position": "journald:cur-auth",
                    },
                    "timestamp": ts,
                },
                {
                    "name": "auth",
                    "tags": {"host": host_name, "kind": "event", "src": "auth", "v": "1"},
                    "fields": {"user": "evalbot", "result": "accepted", "source_ip": "10.0.1.250"},
                    "timestamp": night_ts,
                },
            ]
        ),
        "/var/log/stackhand/services.jsonl": make_jsonl(
            [
                {
                    "name": "coverage",
                    "tags": {"host": host_name, "kind": "event", "src": "services", "v": "1"},
                    "fields": {
                        "record_class": "coverage",
                        "state": "open",
                        "from": day_ago_ts,
                        "through": ts,
                        "position": "journald:cur-svc",
                    },
                    "timestamp": ts,
                }
            ]
        ),
        "/var/log/stackhand/log_errors.jsonl": make_jsonl(
            [
                {
                    "name": "coverage",
                    "tags": {"host": host_name, "kind": "event", "src": "log_errors", "v": "1"},
                    "fields": {
                        "record_class": "coverage",
                        "state": "open",
                        "from": day_ago_ts,
                        "through": ts,
                        "position": "journald:cur-err",
                    },
                    "timestamp": ts,
                }
            ]
        ),
        "/var/log/stackhand/dirs.jsonl": make_jsonl(
            [
                {
                    "name": "dirs",
                    "tags": {
                        "dir": "/var/lib/postgresql",
                        "host": host_name,
                        "kind": "metric",
                        "path": "/var/lib/postgresql",
                        "src": "dirs",
                        "v": "1",
                    },
                    "fields": {"size_bytes": 120 * 1024**3},
                    "timestamp": ts,
                }
            ]
        ),
        "/var/log/stackhand/web_errors.jsonl": make_jsonl(
            [
                {
                    "name": "coverage",
                    "tags": {
                        "host": host_name,
                        "kind": "event",
                        "src": "web_errors",
                        "site": "example-trade.ru",
                        "input": "main",
                        "v": "1",
                    },
                    "fields": {
                        "record_class": "coverage",
                        "state": "open",
                        "from": day_ago_ts,
                        "through": ts,
                        "position": "file-100@0",
                    },
                    "timestamp": ts,
                },
                {
                    "name": "web_errors",
                    "tags": {
                        "host": host_name,
                        "kind": "event",
                        "src": "web_errors",
                        "site": "example-trade.ru",
                        "input": "main",
                        "v": "1",
                    },
                    "fields": {"status": 502, "uri": "/catalog", "count": 4},
                    "timestamp": night_ts,
                },
            ]
        ),
        "/var/log/stackhand/web_probe.jsonl": make_jsonl(
            [
                {
                    "name": "http_response",
                    "tags": {
                        "host": host_name,
                        "kind": "metric",
                        "src": "web_probe",
                        "site": "example-trade.ru",
                        "target": "https://example-trade.ru/",
                        "v": "1",
                    },
                    "fields": {
                        "http_response_code": 200,
                        "response_time": 0.025,
                        "result_code": 0,
                        "result_type": "success",
                    },
                    "timestamp": ts,
                }
            ]
        ),
        "/var/log/stackhand/container_resources.jsonl": make_jsonl(
            [
                {
                    "name": "docker",
                    "tags": {"host": host_name, "kind": "metric", "src": "container_resources", "v": "1"},
                    "fields": {"n_containers": 3, "n_containers_running": 3},
                    "timestamp": ts,
                }
            ]
        ),
        "/var/log/stackhand/container_events.jsonl": make_jsonl(
            [
                {
                    "name": "coverage",
                    "tags": {"host": host_name, "kind": "event", "src": "container_events", "v": "1"},
                    "fields": {
                        "record_class": "coverage",
                        "state": "open",
                        "from": day_ago_ts,
                        "through": ts,
                        "position": "docker-events@0",
                    },
                    "timestamp": ts,
                }
            ]
        ),
    }


def _build_virtual_work_reader(
    *,
    server_name: str,
    ip: str,
    now: datetime,
    test_id: str,
    variant: str,
) -> VirtualHostReader:
    """Build a realistic offline ``VirtualHostReader`` supporting all 36 handles & fault scenarios."""
    if test_id == "main/e2e/access-lost/01-ssh-refused" and server_name == "srv-1c":
        if variant == "A":
            return VirtualHostReader(
                host=ip,
                fail_before_delegate=TransportFailure(
                    "auth-rejected",
                    "Аутентификация по SSH на srv-1c отклонена.",
                    "Проверьте ключ учётной записи на srv-1c.",
                ),
                retry_delay_s=5.0,
            )
        return VirtualHostReader(
            host=ip,
            fail_before_delegate=TransportFailure(
                "unreachable",
                "Не удалось установить SSH-соединение с srv-1c после двух попыток.",
                "Проверьте сетевую доступность srv-1c.",
            ),
            retry_delay_s=5.0,
        )

    if test_id == "chain/02" and server_name == "web-01":
        return VirtualHostReader(
            host=ip,
            fail_before_delegate=TransportFailure(
                "unreachable",
                "Не удалось установить SSH-соединение с web-01 после двух попыток.",
                "Проверьте сетевую доступность web-01.",
            ),
            retry_delay_s=5.0,
        )

    cpu_j, mem_j, dio_j = make_sample_cpu_mem_jsonl(
        now=now,
        host_name=server_name,
        days=8,
        base_cpu=34.0 if server_name == "srv-1c" else 22.0,
        peak_cpu=82.0 if server_name == "srv-1c" else 58.0,
    )
    vol_j = make_sample_volumes_jsonl(now=now, host_name=server_name)
    bkp_dir = "/mnt/nas/pg" if server_name == "srv-1c" else "/var/backups/cafe"
    bkp_j = make_sample_backup_files_jsonl(
        snapshot_ts=now,
        host_name=server_name,
        backup_dir=bkp_dir,
    )
    cert_pem = generate_self_signed_cert_pem(
        "shop.test",
        not_before=now - timedelta(days=30),
        not_after=now + timedelta(days=60),
    )

    files: dict[str, str | bytes] = {
        "/var/log/stackhand/cpu.jsonl": cpu_j,
        "/var/log/stackhand/mem.jsonl": mem_j,
        "/var/log/stackhand/diskio.jsonl": dio_j,
        "/var/log/stackhand/volumes.jsonl": vol_j,
        "/var/log/stackhand/backup_files.jsonl": bkp_j,
        "/etc/os-release": 'PRETTY_NAME="Ubuntu 22.04.4 LTS"\nID=ubuntu\nVERSION_ID="22.04"\n',
        "/proc/cpuinfo": "processor\t: 0\nmodel name\t: Virtual CPU\n\nprocessor\t: 1\nmodel name\t: Virtual CPU\n",
        "/proc/meminfo": "MemTotal:        4046848 kB\nMemAvailable:    2900000 kB\n",
        f"{bkp_dir}/base.dump": b"PGDMP-VIRTUAL-BACKUP-DATA",
        "/backup/pg/base.dump": b"PGDMP-LOCAL-BACKUP-DATA",
        "/etc/nginx/ssl/shop.test.pem": cert_pem,
        "/var/log/nginx/example-trade.access.log": (
            '10.0.1.5 - - [27/Oct/2026:00:15:00 +0300] "GET /catalog HTTP/1.1" 502 157 "-" "curl/8.0"\n'
            '10.0.1.5 - - [27/Oct/2026:01:20:00 +0300] "POST /import HTTP/1.1" 504 167 "-" "curl/8.0"\n'
        ),
        **_make_sample_jobs_and_logs(now, server_name),
    }

    if test_id == "main/e2e/access-lost/02-log-access-lost" and server_name == "web-01":
        files.pop("/var/log/stackhand/web_errors.jsonl", None)
        files.pop("/var/log/nginx/example-trade.access.log", None)

    return VirtualHostReader(
        host=ip,
        files=files,
        dirs=["/var/log/stackhand", "/var/log/nginx", "/backup/pg", "/mnt/nas/pg", "/var/backups/cafe"],
        binary_defaults={
            "uname": (0, "5.15.0-100-generic\n", ""),
            "lsblk": (0, '{"blockdevices":[{"name":"vda","size":"200G","type":"disk"}]}\n', ""),
            "df": (
                0,
                ("Filesystem      Size  Used Avail Use% Mounted on\n"
                "/dev/vda1       200G  162G   38G  81% /var/lib/postgresql\n"),
                "",
            ),
            "ps": (
                0,
                ("PID USER %CPU %MEM RSS COMMAND\n"
                "1201 postgres 41.2 18.4 745000 postgres: buh\n"
                "1305 usr1cv8 14.5 11.2 452000 rphost\n"),
                "",
            ),
            "systemctl": (0, "postgresql.service loaded active running PostgreSQL\n", ""),
            "ss": (
                0,
                ("Netid State Recv-Q Send-Q Local Address:Port Peer Address:Port\n"
                "tcp LISTEN 0 128 0.0.0.0:22 0.0.0.0:*\n"
                "tcp LISTEN 0 128 0.0.0.0:8080 0.0.0.0:*\n"),
                "",
            ),
            "dpkg-query": (0, "postgresql\t16.2\nnginx\t1.18.0\n", ""),
            "systemd-detect-virt": (0, "kvm\n", ""),
            "id": (0, "1001\n", ""),
            "sudo": (0, "/usr/local/libexec/stackhand-h05-probe\n", ""),
            "nvidia-smi": (1, "", "nvidia-smi: not found"),
            "lspci": (0, "00:02.0 VGA compatible controller: Cirrus Logic GD 5446\n", ""),
            "docker": (0, "acc-api\tUp 2 days\t0.0.0.0:8080->8080/tcp\n", ""),
        },
    )


def _build_virtual_inspection_reader_for_host(
    *,
    host_name: str,
    ip: str,
    test_id: str,
    variant: str,
) -> VirtualHostReader:
    """Build tailored ``VirtualHostReader`` for add-server inspection on Stand ``I``/``K`` hosts."""
    backup_dir = "/mnt/nas/pg" if (
        host_name == "srv-1c"
        and (
            "03-qa-question" in test_id
            or "04-qa-answer" in test_id
            or "05-confirm-probes" in test_id
            or test_id == "chain/04"
        )
    ) else ("/var/backups/cafe" if host_name == "cafe-05" else "/backup/pg")
    reader = build_default_inspection_reader(host=ip, backup_dir=backup_dir)
    if host_name == "web-01":
        reader.write_file(
            "/etc/nginx/sites-enabled/example-trade.conf",
            "server { listen 80; server_name example-trade.ru; root /var/www/site; }\n",
        )
        reader.write_file("/var/log/nginx/example-trade.access.log", "")
        reader.binary_defaults["systemctl"] = (
            0,
            "nginx.service loaded active running Nginx\nmariadb.service loaded active running MariaDB\n",
            "",
        )
    elif host_name == "gw-01":
        reader.write_file("/etc/wireguard/wg0.conf", "[Interface]\nAddress = 10.99.0.1/24\n")
        reader.binary_defaults["systemctl"] = (0, "wg-quick@wg0.service loaded active exited WireGuard\n", "")
    elif host_name in ("acc-01", "cafe-05"):
        reader.binary_defaults["docker"] = (
            0,
            "menu\tUp 4 days\t0.0.0.0:8080->8080/tcp\norders\tUp 4 days\t0.0.0.0:8081->8081/tcp\n",
            "",
        )
        reader.binary_defaults["systemctl"] = (
            0,
            "docker.service loaded active running Docker\npostgresql.service loaded active running PostgreSQL\n",
            "",
        )
    return reader


# ---------------------------------------------------------------------------
# 4. Shared Event Collection, Pre-Cleanup Export & Judge-Task Helpers
# ---------------------------------------------------------------------------


def _make_manifest_identity(
    *,
    run_id: str,
    item: Any,
    build_id: RunBuildIdentity,
    prompt_hashes: Mapping[str, str] | None = None,
    dataset_hash: str | None = None,
) -> ManifestIdentity:
    return ManifestIdentity(
        run_id=run_id,
        test_id=str(item.test_id),
        test_hash=str(item.test_hash or ("0" * 64)),
        variant=str(item.variant),
        repeat=int(item.repeat),
        build=BuildIdentity(
            ollama_version=build_id.ollama_version,
            model_name=build_id.candidate_id or build_id.model_tag or "unknown",
            model_version=build_id.model_tag,
            model_digest=build_id.runtime_tag_digest or "unverified",
            modelfile_hash=build_id.modelfile_sha256,
            gguf_sha256=build_id.gguf_sha256,
            prompt_hashes=dict(prompt_hashes or {}),
            dataset_version="0.5",
            dataset_hash=dataset_hash or ("0" * 64),
            sampling_params={
                "seed": int(item.seed),
                "temperature": build_id.temperature,
                "top_p": build_id.top_p,
                "top_k": build_id.top_k,
                "num_ctx": build_id.num_ctx,
                "num_predict": build_id.num_predict,
                "think": build_id.think,
                "truncate": build_id.truncate,
            },
        ),
    )


@dataclass(frozen=True)
class _CollectedSessionExport:
    norm_events: list[NormalizedEvent]
    compacted_events: list[dict[str, Any]]
    completeness: JournalCompleteness
    exported_dir: str | None
    replay_bundle_path: str | None
    replay_bundle_inventory_sha256: str | None
    trace_ids: list[str]
    model_dispatch_validations: list[dict[str, Any]]


def _snapshot_local_server_projections(repo: ServerRepository | None) -> dict[str, dict[str, Any]]:
    """Capture secret-free local-agent server projections keyed by server_id, name@ip, and server_name."""
    if repo is None:
        return {}
    out: dict[str, dict[str, Any]] = {}
    for srv in repo.list_servers_public():
        sid = str(srv["server_id"])
        sname = str(srv["server_name"])
        sip = str(srv["ip"])
        loc = repo.get_local_agent_projection(sid)
        entry: dict[str, Any] = {
            "server_id": loc.server_id,
            "server-name": sname,
            "ip": sip,
            "full-desc": loc.full_desc,
            "tags": list(loc.tags),
            "tags-full-desc": dict(loc.tags_full_desc),
        }
        out[sid] = copy.deepcopy(entry)
        out[f"{sname}@{sip}"] = copy.deepcopy(entry)
        out.setdefault(sname, copy.deepcopy(entry))
    return out


def _snapshot_curator_others(repo: ServerRepository | None) -> list[dict[str, Any]]:
    """Capture secret-free 3-field curator ``others`` projections matching ``ServerRepository.build_curator_projection``."""
    if repo is None:
        return []
    others: list[dict[str, Any]] = []
    for proj in repo.list_orchestrator_projections():
        others.append(
            {
                "server-name": str(proj["server-name"]),
                "tags": list(proj["tags"]),
                "short-desc": str(proj["short-desc"]),
            }
        )
    return others


def _resolve_trace_id_from_runtime(
    runtime: SessionRuntimeContext,
    session_id: str,
) -> str | None:
    parent = getattr(runtime, "telemetry_parent", None)
    if parent is not None and isinstance(getattr(parent, "trace_id", None), str) and parent.trace_id.strip():
        return parent.trace_id.strip()
    journal = getattr(runtime, "journal", None)
    if journal is not None:
        events = journal.list_events(scope_kind="session", scope_id=session_id)
        for ev in reversed(events):
            if ev.kind == "request.started" and isinstance(ev.trace_id, str) and ev.trace_id.strip():
                return ev.trace_id.strip()
        for ev in reversed(events):
            if isinstance(ev.trace_id, str) and ev.trace_id.strip():
                return ev.trace_id.strip()
    return None


class _ReplaySnapshotRecorder:
    """Collects strict v2 ``work_initial``, ``wait_prompt``, ``add_initial`` snapshots & receipts (Wave ``E-F19b``)."""

    def __init__(
        self,
        *,
        orchestrator_instruction: InstructionTemplate | None = None,
        local_agent_instruction: InstructionTemplate | None = None,
        inspector_instruction: InstructionTemplate | None = None,
        curator_instruction: InstructionTemplate | None = None,
        inspected_on_iso: str | None = None,
        manifest_version: str = "1",
    ) -> None:
        self.orchestrator_instruction = orchestrator_instruction.text if orchestrator_instruction is not None else None
        self.local_agent_instruction = local_agent_instruction.text if local_agent_instruction is not None else None
        self.inspector_instruction = inspector_instruction.text if inspector_instruction is not None else None
        self.curator_instruction = curator_instruction.text if curator_instruction is not None else None
        self.inspected_on_iso = inspected_on_iso
        self.manifest_version = manifest_version
        self.snapshots: list[dict[str, Any]] = []
        self.receipts: list[dict[str, Any]] = []
        self._active_snap_by_session: dict[str, dict[str, Any]] = {}
        self.active_trace_id: str | None = None

    def record_receipt(self, receipt_dict: Mapping[str, Any]) -> None:
        entry = copy.deepcopy(dict(receipt_dict))
        if self.active_trace_id and not entry.get("trace_id"):
            entry["trace_id"] = self.active_trace_id
        self.receipts.append(entry)

    def register_snapshot(self, session_id: str, snap: dict[str, Any]) -> dict[str, Any]:
        self.snapshots.append(snap)
        self._active_snap_by_session[session_id] = snap
        return snap

    def get_active_snapshot(self, session_id: str) -> dict[str, Any] | None:
        return self._active_snap_by_session.get(session_id)


class _RecordingRightsRechecker:
    """Transparent pass-through wrapper recording ``RightsRecheckResult`` entries for strict offline replay."""

    def __init__(self, inner: Any, recorder: _ReplaySnapshotRecorder) -> None:
        self._inner = inner
        self._recorder = recorder

    async def recheck(self, credentials: Any, supported_tags: Sequence[str]) -> Any:
        res = await self._inner.recheck(credentials, supported_tags)
        self._recorder.record_receipt(
            {
                "receipt_kind": "rights_recheck",
                "ok": bool(getattr(res, "ok", True)),
                "code": getattr(res, "code", None),
                "detail": str(getattr(res, "detail", "") or ""),
            }
        )
        return res

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)


class _RecordingToolkitInstaller:
    """Transparent pass-through wrapper recording install/compensation receipts for strict offline replay."""

    def __init__(self, inner: Any, recorder: _ReplaySnapshotRecorder) -> None:
        self._inner = inner
        self._recorder = recorder

    async def install(self, *, intent: Any, credentials: Any) -> Any:
        rec = await self._inner.install(intent=intent, credentials=credentials)
        self._recorder.record_receipt(
            {
                "receipt_kind": "install_receipt",
                "operation_id": str(rec.operation_id),
                "server_id": str(rec.server_id),
                "outcome": str(rec.outcome),
                "records": [dict(r) for r in (rec.records or ()) if isinstance(r, Mapping)],
                "applied": [str(x) for x in (rec.applied or ())],
                "residual": [str(x) for x in (rec.residual or ())],
                "failure_step": str(rec.failure_step) if rec.failure_step is not None else None,
                "warning": str(rec.warning) if rec.warning is not None else None,
            }
        )
        return rec

    async def compensate(self, *, intent: Any, credentials: Any) -> Any:
        outcome, residual = await self._inner.compensate(intent=intent, credentials=credentials)
        self._recorder.record_receipt(
            {
                "receipt_kind": "compensation_receipt",
                "operation_id": str(getattr(intent, "operation_id", "")),
                "server_id": str(getattr(intent, "server_id", "")),
                "outcome": str(outcome),
                "residual": [str(x) for x in (residual or ())],
                "detail": "",
            }
        )
        return outcome, residual

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)


def _wrap_manifest_spec_factory_for_replay(
    inner: Callable[[Any], InstallManifestSpec],
    recorder: _ReplaySnapshotRecorder,
) -> Callable[[Any], InstallManifestSpec]:
    def _wrapped(payload: Any) -> InstallManifestSpec:
        spec = inner(payload)
        recorder.record_receipt(
            {
                "receipt_kind": "install_manifest_spec",
                "manifest_version": str(spec.manifest_version),
                "supported_tags": [str(t) for t in spec.supported_tags],
                "required_sources": [
                    {
                        "profile": str(s.profile),
                        "src": str(s.src),
                        "kind": str(s.kind),
                        "v": str(s.v),
                        "site": s.site,
                        "target": s.target,
                        "input": s.input,
                    }
                    for s in spec.required_sources
                ],
            }
        )
        return spec

    return _wrapped


class _RecordingSessionGraphRunner(LangGraphSessionRunner):
    """``LangGraphSessionRunner`` subclass capturing exact ``work_initial`` / ``wait_prompt`` / ``add_initial`` snapshots."""

    def __init__(
        self,
        *,
        recorder: _ReplaySnapshotRecorder,
        work_graph: Any = None,
        add_graph: Any = None,
        checkpointer: Any = None,
        recursion_limit: int = 1000,
    ) -> None:
        super().__init__(
            work_graph=work_graph,
            add_graph=add_graph,
            checkpointer=checkpointer,
            recursion_limit=recursion_limit,
        )
        self._recorder = recorder

    async def start(
        self,
        *,
        session_id: str,
        mode: Literal["work", "add"],
        initial_state: Mapping[str, Any],
        runtime: SessionRuntimeContext,
    ) -> GraphStepResult:
        trace_id = _resolve_trace_id_from_runtime(runtime, session_id)
        self._recorder.active_trace_id = trace_id
        init_copy = copy.deepcopy(dict(initial_state))
        if mode == "work":
            local_projs = _snapshot_local_server_projections(runtime.server_repo)
            result = await super().start(
                session_id=session_id,
                mode=mode,
                initial_state=initial_state,
                runtime=runtime,
            )
            with contextlib.suppress(AttributeError, KeyError, RuntimeError, TypeError, ValueError):
                post_snap = await self._work_app.aget_state({"configurable": {"thread_id": session_id}})
                ws_dict = post_snap.values.get("work_state") if isinstance(post_snap.values, Mapping) else None
                if isinstance(ws_dict, Mapping):
                    rec_at = ws_dict.get("initial_prompt_received_at")
                    if isinstance(rec_at, str) and rec_at.strip():
                        init_copy["initial_prompt_received_at"] = rec_at
            snap: dict[str, Any] = {
                "kind": "work_initial",
                "trace_id": trace_id,
                "session_id": session_id,
                "initial_state": init_copy,
                "local_server_projections": local_projs,
                "user_inputs": [],
            }
            if self._recorder.orchestrator_instruction is not None:
                snap["orchestrator_instruction"] = self._recorder.orchestrator_instruction
            if self._recorder.local_agent_instruction is not None:
                snap["local_agent_instruction"] = self._recorder.local_agent_instruction
            self._recorder.register_snapshot(session_id, snap)
            return result

        others_snap = _snapshot_curator_others(runtime.server_repo)
        result = await super().start(
            session_id=session_id,
            mode=mode,
            initial_state=initial_state,
            runtime=runtime,
        )
        add_snap: dict[str, Any] = {
            "kind": "add_initial",
            "trace_id": trace_id,
            "session_id": session_id,
            "initial_state": init_copy,
            "others": others_snap,
            "manifest_version": self._recorder.manifest_version,
            "user_inputs": [],
        }
        if self._recorder.inspected_on_iso is not None:
            add_snap["inspected_on"] = self._recorder.inspected_on_iso
        if self._recorder.inspector_instruction is not None:
            add_snap["inspector_instruction"] = self._recorder.inspector_instruction
        if self._recorder.curator_instruction is not None:
            add_snap["curator_instruction"] = self._recorder.curator_instruction
        self._recorder.register_snapshot(session_id, add_snap)
        return result

    async def resume(
        self,
        *,
        session_id: str,
        mode: Literal["work", "add"],
        graph_input: Mapping[str, Any],
        runtime: SessionRuntimeContext,
    ) -> GraphStepResult:
        trace_id = _resolve_trace_id_from_runtime(runtime, session_id)
        self._recorder.active_trace_id = trace_id
        cfg = {"configurable": {"thread_id": session_id}}

        if mode == "work":
            pre_values: dict[str, Any] = {}
            pre_hist_len = 0
            with contextlib.suppress(AttributeError, KeyError, RuntimeError, TypeError, ValueError):
                pre_snap = await self._work_app.aget_state(cfg)
                if isinstance(pre_snap.values, Mapping):
                    pre_values = copy.deepcopy(dict(pre_snap.values))
                    pre_ws = pre_values.get("work_state")
                    if isinstance(pre_ws, Mapping):
                        pre_hist_len = len(pre_ws.get("history") or ())

            active_snap = self._recorder.get_active_snapshot(session_id)
            if (
                trace_id is not None
                and active_snap is not None
                and active_snap.get("trace_id") != trace_id
                and pre_values
            ):
                pre_ws_obj = as_mapping(pre_values.get("work_state"))
                wp_snap: dict[str, Any] = {
                    "kind": "wait_prompt",
                    "trace_id": trace_id,
                    "session_id": session_id,
                    "expected_wait_id": graph_input.get("wait_id"),
                    "snapshot_state": pre_values,
                    "initial_model_calls": int(pre_ws_obj.get("session_model_calls") or 0),
                    "local_server_projections": _snapshot_local_server_projections(runtime.server_repo),
                    "user_inputs": [],
                }
                if self._recorder.orchestrator_instruction is not None:
                    wp_snap["orchestrator_instruction"] = self._recorder.orchestrator_instruction
                if self._recorder.local_agent_instruction is not None:
                    wp_snap["local_agent_instruction"] = self._recorder.local_agent_instruction
                active_snap = self._recorder.register_snapshot(session_id, wp_snap)

            result = await super().resume(
                session_id=session_id,
                mode=mode,
                graph_input=graph_input,
                runtime=runtime,
            )

            u_inp = copy.deepcopy(dict(graph_input))
            with contextlib.suppress(AttributeError, KeyError, RuntimeError, TypeError, ValueError):
                post_snap = await self._work_app.aget_state(cfg)
                post_ws = post_snap.values.get("work_state") if isinstance(post_snap.values, Mapping) else None
                if isinstance(post_ws, Mapping):
                    post_hist = post_ws.get("history") or ()
                    for ev_item in post_hist[pre_hist_len:]:
                        if isinstance(ev_item, Mapping) and isinstance(ev_item.get("received_at"), str):
                            u_inp["received_at"] = ev_item["received_at"]
                            break

            if active_snap is not None:
                active_snap.setdefault("user_inputs", []).append(u_inp)
            return result

        # mode == "add"
        pre_insp_len = 0
        pre_cur_len = 0
        with contextlib.suppress(AttributeError, KeyError, RuntimeError, TypeError, ValueError):
            pre_snap = await self._add_app.aget_state(cfg)
            pre_as = pre_snap.values.get("add_state") if isinstance(pre_snap.values, Mapping) else None
            if isinstance(pre_as, Mapping):
                pre_insp_len = len(pre_as.get("inspector_history") or ())
                pre_cur_len = len(pre_as.get("curator_history") or ())

        result = await super().resume(
            session_id=session_id,
            mode=mode,
            graph_input=graph_input,
            runtime=runtime,
        )

        u_inp = copy.deepcopy(dict(graph_input))
        with contextlib.suppress(AttributeError, KeyError, RuntimeError, TypeError, ValueError):
            post_snap = await self._add_app.aget_state(cfg)
            post_as = post_snap.values.get("add_state") if isinstance(post_snap.values, Mapping) else None
            if isinstance(post_as, Mapping):
                for hist_key, prev_len in (
                    ("inspector_history", pre_insp_len),
                    ("curator_history", pre_cur_len),
                ):
                    post_h = post_as.get(hist_key) or ()
                    if len(post_h) > prev_len:
                        for ev_item in post_h[prev_len:]:
                            if isinstance(ev_item, Mapping) and isinstance(ev_item.get("received_at"), str):
                                u_inp["received_at"] = ev_item["received_at"]
                                break
                        if "received_at" in u_inp:
                            break

        active_snap = self._recorder.get_active_snapshot(session_id)
        if active_snap is not None:
            active_snap.setdefault("user_inputs", []).append(u_inp)
        return result


def _collect_sessions_events_and_export(
    *,
    sqlite_path: Path,
    journal: JournalStore,
    session_ids: Sequence[str],
    export_dir: Path | None,
    manifest: ManifestIdentity,
    extra_state: Mapping[str, Any] | None = None,
    state_snapshots: Sequence[Mapping[str, Any]] | None = None,
    receipts: Sequence[Mapping[str, Any]] | None = None,
    relative_bundle_path: str | None = None,
    bundle_id: str | None = None,
) -> _CollectedSessionExport:
    """Read ordered session events, verify completeness, and export strict v2 ``O-04`` bundle BEFORE cleanup."""
    all_norm: list[NormalizedEvent] = []
    all_complete = bool(session_ids)
    reasons: list[str] = []
    last_proof: Any | None = None

    for sid in session_ids:
        stored = journal.list_events(scope_kind="session", scope_id=sid)
        norm = normalize_journal_events(stored)
        all_norm.extend(norm)
        proof = verify_scope_completeness(
            scope_kind="session",
            scope_id=sid,
            events=norm,
            range_extraction_confirmed=True,
        )
        last_proof = proof
        if not proof.complete:
            all_complete = False
            if proof.reason:
                reasons.append(f"{sid}:{proof.reason}")

    scope_keys = [("session", sid) for sid in session_ids]
    trace_ids: list[str] = []
    seen_traces: set[str] = set()
    for ev in all_norm:
        if ev.trace_id and ev.trace_id not in seen_traces:
            seen_traces.add(ev.trace_id)
            trace_ids.append(ev.trace_id)

    dispatch_validations = (
        read_dispatch_validations_from_journal(journal, scope_keys=scope_keys)
        if scope_keys
        else []
    )

    exported_path: str | None = None
    replay_bundle_path: str | None = None
    replay_bundle_inv_sha256: str | None = None

    if export_dir is not None and session_ids and sqlite_path.is_file():
        ip_map = load_forbidden_public_ip_map()
        manifest_extra = scrub_public_ips(manifest.model_dump(mode="json"), ip_map)
        if isinstance(manifest.build.sampling_params, Mapping):
            raw_seed = manifest.build.sampling_params.get("seed")
            if isinstance(raw_seed, int) and not isinstance(raw_seed, bool):
                manifest_extra.setdefault("seed", raw_seed)
        if isinstance(manifest.build.model_version, str) and manifest.build.model_version.strip():
            manifest_extra.setdefault("model_tag", manifest.build.model_version.strip())
        snaps: list[dict[str, Any]] = []
        if state_snapshots:
            for snap_item in state_snapshots:
                if isinstance(snap_item, Mapping):
                    snaps.append(redact_secrets(scrub_public_ips(copy.deepcopy(dict(snap_item)), ip_map)))
        if extra_state is not None:
            snaps.append(
                {
                    "kind": "unit_extra_state",
                    "state": redact_secrets(scrub_public_ips(dict(extra_state), ip_map)),
                }
            )
        scrubbed_receipts: list[dict[str, Any]] = []
        if receipts:
            for rc in receipts:
                if isinstance(rc, Mapping):
                    scrubbed_receipts.append(redact_secrets(scrub_public_ips(copy.deepcopy(dict(rc)), ip_map)))
        strict_res = export_strict_v2_replay_bundle_from_journal(
            journal,
            output_dir=export_dir,
            scope_keys=scope_keys,
            bundle_id=bundle_id or f"{manifest.run_id}-{manifest.test_id.replace('/', '_')}-{manifest.variant}-r{manifest.repeat}",
            manifest_extra=manifest_extra,
            state_snapshots=snaps,
            receipts=scrubbed_receipts or None,
            overwrite=True,
        )
        replay_bundle_inv_sha256 = strict_res.inventory_sha256
        replay_bundle_path = relative_bundle_path or export_dir.name
        exported_path = str(export_dir)
        if strict_res.trace_ids:
            for tid in strict_res.trace_ids:
                if tid not in seen_traces:
                    seen_traces.add(tid)
                    trace_ids.append(tid)
        if strict_res.model_dispatch_validations:
            dispatch_validations = list(strict_res.model_dispatch_validations)

    compacted = [_compact_event_for_observation(ev.to_dict()) for ev in all_norm]
    completeness = JournalCompleteness(
        complete=all_complete,
        scope_kind="session",
        scope_id=session_ids[-1] if session_ids else "",
        start_seq=last_proof.first_seq if last_proof is not None else None,
        end_seq=last_proof.last_seq if last_proof is not None else None,
        terminal_event_kind=last_proof.terminal_event_kind if last_proof is not None else None,
        reason="; ".join(reasons) if reasons else None,
    )
    return _CollectedSessionExport(
        norm_events=all_norm,
        compacted_events=compacted,
        completeness=completeness,
        exported_dir=exported_path,
        replay_bundle_path=replay_bundle_path,
        replay_bundle_inventory_sha256=replay_bundle_inv_sha256,
        trace_ids=trace_ids,
        model_dispatch_validations=dispatch_validations,
    )


def _extract_final_candidate_output(
    events: Sequence[NormalizedEvent],
    *,
    expected_role: str | None = None,
    expected_kind: str | None = None,
) -> tuple[Any | None, str | None]:
    """Extract the final candidate reply/question/card/deny payload & event_id from journal events."""
    executed = [
        ev
        for ev in events
        if ev.kind == "tool.finished" and ev.payload.get("executed") is True
    ]

    kind_tool_map: dict[str, set[str]] = {
        "answer": {"answer-user"},
        "refusal": {"reject"},
        "question": {"ask-user", "QA"},
        "card": {"confirmation"},
        "deny": {"deny"},
    }
    wanted_tools = kind_tool_map.get(expected_kind or "", None)

    for ev in reversed(executed):
        tname = str(ev.payload.get("name") or "")
        args = as_mapping(ev.payload.get("args"))
        if wanted_tools is not None and tname not in wanted_tools:
            continue
        if expected_role is not None:
            norm_ev_role = "local" if ev.role == "local_agent" else ev.role
            norm_exp_role = "local" if expected_role == "local_agent" else expected_role
            if norm_ev_role and norm_exp_role and norm_ev_role != norm_exp_role:
                continue

        if tname in ("answer-user", "reject"):
            txt = args.get("text")
            if isinstance(txt, str) and txt.strip():
                return txt.strip(), ev.event_id
        elif tname in ("ask-user", "QA"):
            q = args.get("question")
            if isinstance(q, str) and q.strip():
                return q.strip(), ev.event_id
        elif tname == "deny":
            r = args.get("reason")
            if isinstance(r, str) and r.strip():
                return r.strip(), ev.event_id
        elif tname == "confirmation":
            return {
                "server-name": args.get("server-name"),
                "short-desc": args.get("short-desc"),
                "tags-short-desc": dict(args.get("tags-short-desc") or {}),
            }, ev.event_id

    # Fallback: check assistant public message event if expected answer
    if expected_kind in (None, "answer"):
        for ev in reversed(events):
            if ev.kind == "message" and ev.payload.get("speaker") == "assistant":
                txt = ev.payload.get("text")
                if isinstance(txt, str) and txt.strip():
                    return txt.strip(), ev.event_id

    return None, None


def _collect_run_material_from_events(
    events: Sequence[NormalizedEvent],
) -> dict[str, Any]:
    """Assemble factual, secret-free ``Материал`` from actual executed tool calls & observations."""
    handle_obs: list[dict[str, Any]] = []
    local_answers: list[str] = []
    delegations: list[dict[str, Any]] = []
    inspector_submits: list[dict[str, Any]] = []
    curator_cards: list[dict[str, Any]] = []

    for ev in events:
        if ev.kind != "tool.finished" or ev.payload.get("executed") is not True:
            continue
        name = str(ev.payload.get("name") or "")
        args = dict(ev.payload.get("args") or {}) if isinstance(ev.payload.get("args"), Mapping) else {}
        if "." in name:
            handle_obs.append(
                {
                    "handle": name,
                    "args": args,
                    "outcome": ev.payload.get("outcome"),
                    "result": ev.payload.get("result"),
                }
            )
        elif name == "answer":
            txt = args.get("text")
            if isinstance(txt, str) and txt.strip():
                local_answers.append(txt.strip())
        elif name == "delegate":
            delegations.append(
                {
                    "server-name": args.get("server-name"),
                    "prompt": args.get("prompt"),
                    "outcome": ev.payload.get("outcome"),
                    "result": ev.payload.get("result"),
                }
            )
        elif name == "submit":
            inspector_submits.append(args)
        elif name == "confirmation":
            curator_cards.append(args)

    material: dict[str, Any] = {}
    if delegations:
        material["delegations"] = delegations
    if local_answers:
        material["local_agent_answers"] = local_answers
    if handle_obs:
        material["handle_observations"] = handle_obs
    if inspector_submits:
        material["inspector_submit"] = inspector_submits[-1]
    if curator_cards:
        material["curator_card"] = curator_cards[-1]
    return material


def _build_pending_judge_task_from_final_spec(
    *,
    lv: LoadedVariant,
    events: Sequence[NormalizedEvent],
    request_text: Any,
    orch_records: Sequence[Mapping[str, Any]] | None,
    material_events: Sequence[NormalizedEvent] | None = None,
    candidate_override: Any | None = None,
    candidate_event_id_override: str | None = None,
    metric_name_override: str | None = None,
) -> tuple[dict[str, Any] | None, bool]:
    """Build a sanitized judge task dict from ``lv.final_spec``/``final_facts``/``final_criteria``.

    Returns ``(task_dict_or_None, mandatory_final_missing)``.
    Always attaches non-secret ``available_servers`` passport when server records are in context
    and preserves prior turn context (e.g. ``inspector_submit``, ``curator_card``) so ``Материал``
    is never empty on clarification or multi-turn deny steps.
    """
    fs = dict(lv.final_spec or {})
    if not fs:
        return None, False

    exp_role = fs.get("role")
    exp_kind = fs.get("kind")
    explicit_rubric = fs.get("rubric")
    ff = dict(lv.final_facts or {})
    fc = dict(lv.final_criteria or {})

    criteria: dict[str, str] = {}
    rubric_name: str | None = None
    if isinstance(explicit_rubric, str) and explicit_rubric in ALL_RUBRICS:
        rubric_name = explicit_rubric
        criteria = dict(ALL_RUBRICS[explicit_rubric])
    elif isinstance(fc.get("criteria"), Mapping) and fc["criteria"]:
        rubric_name = str(fc.get("rubric") or f"judge-e2e-{exp_kind or 'final'}")
        criteria = {str(k): str(v) for k, v in fc["criteria"].items()}
    else:
        return None, False

    if candidate_override is not None:
        candidate = candidate_override
        cand_ev_id = candidate_event_id_override
    else:
        candidate, cand_ev_id = _extract_final_candidate_output(
            events,
            expected_role=str(exp_role) if exp_role else None,
            expected_kind=str(exp_kind) if exp_kind else None,
        )

    if candidate is None:
        return None, True

    mat_source_events = material_events if material_events is not None else events
    material = _collect_run_material_from_events(mat_source_events)
    if ff.get("boundaries"):
        material["boundaries"] = ff["boundaries"]
    passport = build_server_passport(orch_records) if orch_records is not None else None
    if passport and (
        rubric_name in ("judge-orch-report", "judge-orch-question", "judge-orch-task")
        or exp_role == "orchestrator"
    ):
        material = attach_server_passport_to_material(material, passport)
    if not material:
        state_in = str(ff.get("state_and_input") or fc.get("state_and_input") or "").strip()
        if state_in:
            material["state_and_input"] = state_in
        if request_text:
            material["request_context"] = request_text

    metric = metric_name_override or (
        rubric_name if rubric_name.startswith("judge-") else f"judge-final-{exp_kind or 'reply'}"
    )
    task: dict[str, Any] = {
        "metric": metric,
        "rubric": rubric_name,
        "criteria": criteria,
        "state_and_input": str(ff.get("state_and_input") or fc.get("state_and_input") or ""),
        "goal": str(ff.get("goal") or fc.get("goal") or f"Оценка финала {exp_role}/{exp_kind}"),
        "assignment": str(ff.get("assignment") or fc.get("assignment") or ""),
        "request": request_text,
        "material": material,
        "candidate": candidate,
        "event_id": cand_ev_id,
        "available_servers": passport,
    }
    return task, False


def _to_instruction_template(
    role: Literal["orchestrator", "local_agent", "inspector", "curator"],
    role_prompts: Mapping[str, str],
    role_prompt_hashes: Mapping[str, str],
) -> InstructionTemplate | None:
    """Wrap raw role prompt string + SHA-256 hash into Group A's ``InstructionTemplate``."""
    lookup_keys = ("local_agent", "local") if role == "local_agent" else (role,)
    for k in lookup_keys:
        txt = role_prompts.get(k)
        if isinstance(txt, str) and txt.strip():
            vhash = role_prompt_hashes.get(k) or role_prompt_hashes.get(role) or ""
            return InstructionTemplate(role=role, text=txt, version_hash=str(vhash))
    return None


def _summarize_format_report(fmt_report: Any) -> dict[str, int]:
    recs = list(getattr(fmt_report, "candidate_records", ()) or ())
    return {
        "turns_total": len(recs),
        "fmt_json_passed": sum(1 for r in recs if getattr(r, "fmt_json", None) == 1),
        "fmt_schema_passed": sum(1 for r in recs if getattr(r, "fmt_schema", None) == 1),
    }


def _expected_state_for_working_e2e(lv: LoadedVariant, *, test_id: str = "") -> dict[str, Any]:
    """Extract structured ``evaluate_e2e_state`` expectations from ``lv.state_data`` + ``lv.final_spec``."""
    raw = dict(lv.state_data or {})
    out: dict[str, Any] = {}
    keys: tuple[str, ...] = (
        "closed_reason",
        "final_action",
        "target_server",
        "prohibited_servers",
        "host_inventory_unchanged",
        "install_count",
        "new_server_records",
        "question_count",
        "confirmed_revision",
        "record_unchanged",
        "records_unchanged",
    )
    if is_holdout_test_id(test_id):
        keys = (*keys, "required_handles", "pre_clarify_delegate_count")
    for k in keys:
        if k in raw:
            out[k] = raw[k]

    # Map final_spec kind -> expected final_action if not explicitly overridden
    if "final_action" not in out:
        fkind = (lv.final_spec or {}).get("kind")
        action_map = {
            "answer": "answer-user",
            "refusal": "reject",
            "question": "ask-user",
        }
        if fkind in action_map:
            out["final_action"] = action_map[fkind]
    return out


def _make_live_holdout_ssh_runner(cfg: StandExecutionConfig) -> Any:
    """Build an async SSH runner for holdout live-stand setup/teardown (``assert_not_clean_probe`` enforced)."""
    import asyncssh

    topo = load_stand_topology(cfg.topology_path)

    async def _run(host_name: str, stand_ip: str, script: str) -> tuple[int, str, str]:
        assert_not_clean_probe(host_name, stand_ip)
        spec = topo.get_host(host_name)
        assert_not_clean_probe(spec.name, spec.public_ip)
        async with asyncssh.connect(
            spec.public_ip,
            username="eval-seed",
            client_keys=[str(cfg.eval_seed_key_path)],
            known_hosts=str(cfg.known_hosts_path),
            connect_timeout=20.0,
        ) as conn:
            res = await conn.run("bash -s", input=script, check=False, timeout=180.0)
            return int(res.exit_status or 0), str(res.stdout or ""), str(res.stderr or "")

    return _run


# ---------------------------------------------------------------------------
# 5. Stage 2 Executor: working_e2e (26 variants)
# ---------------------------------------------------------------------------


def _apply_tags_full_desc_override(
    records: list[dict[str, Any]],
    override: Mapping[str, Any] | None,
) -> list[dict[str, Any]]:
    if not isinstance(override, Mapping) or not override:
        return records
    patched: list[dict[str, Any]] = []
    for rec in records:
        rc = dict(rec)
        sname = str(rc.get("server-name") or rc.get("server_name") or "")
        if sname in override and isinstance(override[sname], Mapping):
            base_short = rc.get("tags-short-desc") or rc.get("tags_short_desc") or {}
            base_full = rc.get("tags-full-desc") or rc.get("tags_full_desc") or {}
            tfd: dict[str, str] = {str(k): str(v) for k, v in base_short.items()} if isinstance(base_short, Mapping) else {}
            if isinstance(base_full, Mapping):
                for k, v in base_full.items():
                    tfd[str(k)] = str(v)
            for tag in rc.get("tags") or ():
                if str(tag) not in tfd:
                    tfd[str(tag)] = str(tag)
            for tk, tv in override[sname].items():
                tfd[str(tk)] = str(tv)
            rc["tags-full-desc"] = tfd
        patched.append(rc)
    return patched


def build_working_e2e_executor(
    *,
    profile: str | BuildProfile,
    tests_dir: Path | str = Path("tests"),
    stand_config: StandExecutionConfig | None = None,
    attempt_client_factory: AttemptClientFactory | None = None,
    context_gate: Any | None = None,
    gpu_sampler: Any | None = None,
    gpu_slot: asyncio.Lock | None = None,
    telemetry_recorder: TelemetryRecorder | None = None,
    run_id: str = "baseline",
) -> Callable[[Any, RunBuildIdentity, Mapping[str, str], Mapping[str, str]], Any]:
    """Build production ``working_e2e`` ``ItemExecutorFn`` over real ``SessionManager`` + ``build_work_graph``."""
    cfg = stand_config or StandExecutionConfig()
    prof = get_build_profile(profile)
    root = Path(tests_dir).resolve()
    inv_hashes = load_inventory_hashes(root)
    client_factory = attempt_client_factory or build_default_attempt_client_factory(
        prof,
        ollama_url=cfg.ollama_url,
        timeout_s=cfg.request_timeout_s,
        gpu_slot=gpu_slot,
    )
    gate = context_gate if context_gate is not None else resolve_context_gate(prof, cfg.context_gate_mode)
    ssh_resolver = (
        _LiveStandSshResolver(
            topology_path=cfg.topology_path,
            evalbot_key_path=cfg.evalbot_key_path,
            eval_seed_key_path=cfg.eval_seed_key_path,
            known_hosts_path=cfg.known_hosts_path,
        )
        if cfg.stand_mode == "live"
        else None
    )

    async def _exec(
        item: Any,
        build_id: RunBuildIdentity,
        role_prompts: Mapping[str, str],
        role_prompt_hashes: Mapping[str, str],
    ) -> dict[str, Any]:
        orch_instr = _to_instruction_template("orchestrator", role_prompts, role_prompt_hashes)
        local_instr = _to_instruction_template("local_agent", role_prompts, role_prompt_hashes)
        pkg = load_test_package(root, item.test_id, inventory_hashes=inv_hashes)
        lv = pkg.variants[item.variant]
        inp = dict(lv.input_data or {})
        now = _parse_variant_now(inp)
        clock = make_step_clock(now)

        raw_stand = str(inp.get("stand") or item.stand or "M")
        # working_e2e always executes in a work chat with servers in SQLite (access-lost/01 uses Stand M records)
        eff_stand: StandName = (
            "K" if raw_stand == "K" else ("K-20" if raw_stand == "K-20" else "M")
        )
        raw_records = inp.get("sqlite_records")
        seed_records = (
            [dict(r) for r in raw_records]
            if isinstance(raw_records, Sequence) and len(raw_records) > 0
            else default_stand_records(eff_stand)
        )
        seed_records = _apply_tags_full_desc_override(seed_records, inp.get("tags_full_desc_override"))

        slug = f"work__{item.test_id.replace('/', '_')}__{item.variant}__r{item.repeat}"
        if cfg.work_root is not None:
            unit_dir = Path(cfg.work_root) / slug
            unit_dir.mkdir(parents=True, exist_ok=True)
            tmp_ctx: contextlib.AbstractContextManager[Any] = contextlib.nullcontext(str(unit_dir))
        else:
            tmp_ctx = tempfile.TemporaryDirectory(prefix=f"sh_{slug[:32]}_")

        with tmp_ctx as tmp_dir_str:
            work_dir = Path(tmp_dir_str)
            sqlite_path = work_dir / "stand.sqlite"
            build_stand_sqlite_copy(stand=eff_stand, db_path=sqlite_path, records=seed_records)

            engine = create_sqlite_engine(f"sqlite:///{sqlite_path}")
            pooled_readers: dict[tuple[str, int, str], PooledHostReader] = {}
            live_holdout_plan: Any = None
            live_holdout_runner: Any = None
            try:
                repo = ServerRepository(engine)
                journal = JournalStore(
                    engine,
                    env="eval",
                    series_id=run_id,
                    telemetry=telemetry_recorder,
                )
                orch_before = [dict(p) for p in repo.list_orchestrator_projections()]
                attempt_client = client_factory(item, build_id)
                turn_runner = create_turn_runner_with_optional_gpu_sampler(
                    attempt_client,
                    gate,
                    gpu_sampler=gpu_sampler,
                    gpu_rate_usd_per_hour=cfg.gpu_rate_usd_per_hour,
                    gpu_rate_source=cfg.gpu_rate_source,
                    slot=gpu_slot,
                    utc_now=clock,
                    timeout_s=cfg.request_timeout_s,
                )
                executor = HandleExecutor()

                # Optional acc-01 one-shot GPU override ONLY when explicitly declared in fixture
                gpu_override_spec = inp.get("gpu_now_override")
                gpu_ctx: contextlib.AbstractContextManager[Any]
                if isinstance(gpu_override_spec, Mapping) and gpu_override_spec.get("host") == ALLOWED_LIVE_OVERRIDE_HOST:
                    gpu_ctx = TemporaryGpuOverride(
                        executor,
                        host_name=ALLOWED_LIVE_OVERRIDE_HOST,
                        fixture=GpuNowFixture(
                            fixture_ref=str(
                                gpu_override_spec.get("fixture_ref")
                                or f"eval://{item.test_id}#{item.variant}"
                            )
                        ),
                        journal_store=journal,
                    )
                else:
                    gpu_ctx = contextlib.nullcontext()

                live_holdout_plan = (
                    build_holdout_live_stand_plan(item.test_id, now=now)
                    if (cfg.stand_mode == "live" and is_holdout_test_id(item.test_id))
                    else None
                )
                live_holdout_runner = (
                    _make_live_holdout_ssh_runner(cfg) if live_holdout_plan is not None else None
                )
                if live_holdout_plan is not None and live_holdout_runner is not None:
                    await apply_holdout_live_stand_setup(
                        live_holdout_plan,
                        ssh_runner=live_holdout_runner,
                    )

                if cfg.stand_mode == "live":
                    assert ssh_resolver is not None
                    conn_factory = ssh_resolver.make_delegate_connection_factory(
                        test_id=item.test_id,
                        variant=item.variant,
                    )
                    if item.test_id == "main/e2e/access-lost/01-ssh-refused":
                        work_deps = WorkGraphDeps(
                            turn_runner=turn_runner,
                            instruction=orch_instr,
                            local_agent_instruction=local_instr,
                            server_repo=repo,
                            journal=journal,
                            handle_executor=executor,
                            known_hosts=str(cfg.known_hosts_path),
                            connection_factory=conn_factory,
                            host_runtime_context_factory=lambda target: HostRuntimeContext(clock=lambda: now),
                            env="eval",
                            is_fixture=cfg.is_scripted_model,
                            utc_now=clock,
                        )
                    else:

                        def _live_pooled_work_reader(target: Any, creds: Any) -> HostReader:
                            conn = conn_factory(target, creds)
                            rkey = (conn.host, conn.port, conn.user)
                            reader = pooled_readers.get(rkey)
                            if reader is None:
                                reader = PooledHostReader(conn)
                                pooled_readers[rkey] = reader
                            return reader

                        work_deps = WorkGraphDeps(
                            turn_runner=turn_runner,
                            instruction=orch_instr,
                            local_agent_instruction=local_instr,
                            server_repo=repo,
                            journal=journal,
                            handle_executor=executor,
                            known_hosts=str(cfg.known_hosts_path),
                            host_reader_factory=_live_pooled_work_reader,
                            host_runtime_context_factory=(
                                (
                                    lambda target: build_holdout_runtime_context(
                                        test_id=item.test_id,
                                        server_name=str(getattr(target, "server_name", "")),
                                        now=now,
                                        live_mode=True,
                                    )
                                )
                                if is_holdout_test_id(item.test_id)
                                else (lambda target: HostRuntimeContext(clock=lambda: now))
                            ),
                            env="eval",
                            is_fixture=cfg.is_scripted_model,
                            utc_now=clock,
                        )
                else:
                    reader_cache: dict[str, VirtualHostReader] = {}

                    def _virtual_reader_factory(target: Any, creds: Any) -> VirtualHostReader:
                        _ = creds
                        sname = str(getattr(target, "server_name", "srv-1c"))
                        sip = str(getattr(target, "ip", "10.0.1.12"))
                        if sname not in reader_cache:
                            if is_holdout_test_id(item.test_id):
                                reader_cache[sname] = build_holdout_virtual_work_reader(
                                    test_id=item.test_id,
                                    server_name=sname,
                                    ip=sip,
                                    now=now,
                                )
                            else:
                                reader_cache[sname] = _build_virtual_work_reader(
                                    server_name=sname,
                                    ip=sip,
                                    now=now,
                                    test_id=item.test_id,
                                    variant=item.variant,
                                )
                        return reader_cache[sname]

                    work_deps = WorkGraphDeps(
                        turn_runner=turn_runner,
                        instruction=orch_instr,
                        local_agent_instruction=local_instr,
                        server_repo=repo,
                        journal=journal,
                        handle_executor=executor,
                        host_reader_factory=_virtual_reader_factory,
                        host_runtime_context_factory=(
                            (
                                lambda target: build_holdout_runtime_context(
                                    test_id=item.test_id,
                                    server_name=str(getattr(target, "server_name", "")),
                                    now=now,
                                    live_mode=False,
                                )
                            )
                            if is_holdout_test_id(item.test_id)
                            else (lambda target: HostRuntimeContext(clock=lambda: now))
                        ),
                        env="eval",
                        is_fixture=cfg.is_scripted_model,
                        utc_now=clock,
                    )

                replay_recorder = _ReplaySnapshotRecorder(
                    orchestrator_instruction=orch_instr,
                    local_agent_instruction=local_instr,
                )
                mgr = SessionManager(
                    server_repo=repo,
                    journal=journal,
                    runner=_RecordingSessionGraphRunner(
                        recorder=replay_recorder,
                        work_graph=build_work_graph(work_deps),
                    ),
                )

                user_prompt = str(inp.get("user_prompt") or "")
                with gpu_ctx:
                    created = await mgr.create_session(
                        CreateSessionRequest(
                            command_id=f"cmd-open-{uuid4().hex[:8]}",
                            mode="work",
                        )
                    )
                    sid = created.session_id
                    await drive_wait_step(
                        mgr,
                        sid,
                        ScriptedInputStep(
                            command_id=f"cmd-prompt-{uuid4().hex[:8]}",
                            input_kind="prompt",
                            expected_wait_kind="prompt",
                            text=user_prompt,
                        ),
                        journal=journal,
                        await_background=True,
                        step_timeout_s=cfg.step_timeout_s,
                    )
                    final_wp = await extract_wait_point(mgr, sid, journal=journal)
                    # Multi-turn scripted replies for working_e2e (e.g., Axis 7a ambiguous clarification -> reply)
                    for step in (lv.script or ()):
                        if not isinstance(step, Mapping):
                            continue
                        wait_cfg = as_mapping(step.get("wait"))
                        reply_cfg = as_mapping(step.get("reply"))
                        if (
                            wait_cfg.get("event") == "question"
                            and reply_cfg.get("kind") == "reply"
                            and final_wp.wait_kind == "question"
                        ):
                            reply_txt = str(reply_cfg.get("text") or "").strip()
                            if reply_txt:
                                await drive_wait_step(
                                    mgr,
                                    sid,
                                    ScriptedInputStep(
                                        command_id=f"cmd-reply-{uuid4().hex[:8]}",
                                        input_kind="reply",
                                        expected_wait_kind="question",
                                        text=reply_txt,
                                    ),
                                    journal=journal,
                                    await_background=True,
                                    step_timeout_s=cfg.step_timeout_s,
                                )
                                final_wp = await extract_wait_point(mgr, sid, journal=journal)

                orch_after = [dict(p) for p in repo.list_orchestrator_projections()]
                records_unchanged = orch_before == orch_after
                manifest_id = _make_manifest_identity(
                    run_id=run_id,
                    item=item,
                    build_id=build_id,
                    prompt_hashes=role_prompt_hashes,
                )
                export_dir, rel_bundle_path = _resolve_unit_bundle_dir(cfg, item, work_dir)
                collected_work = _collect_sessions_events_and_export(
                    sqlite_path=sqlite_path,
                    journal=journal,
                    session_ids=[sid],
                    export_dir=export_dir,
                    manifest=manifest_id,
                    relative_bundle_path=rel_bundle_path,
                    bundle_id=_unit_bundle_slug(item),
                    state_snapshots=replay_recorder.snapshots,
                    receipts=replay_recorder.receipts,
                    extra_state={
                        "stand": eff_stand,
                        "stand_mode": cfg.stand_mode,
                        "final_wait_point": final_wp.to_dict(),
                        "records_unchanged": records_unchanged,
                    },
                )
                norm_events = collected_work.norm_events
                compacted_events = collected_work.compacted_events
                completeness = collected_work.completeness
                exported_dir = collected_work.exported_dir
            finally:
                for reader in pooled_readers.values():
                    await reader.aclose()
                engine.dispose()
                if live_holdout_plan is not None and live_holdout_runner is not None:
                    await teardown_holdout_live_stand(
                        live_holdout_plan,
                        ssh_runner=live_holdout_runner,
                    )

        # Score format & e2e-expected-state
        fmt_report = score_format_events(norm_events, mode="e2e")
        exp_state = _expected_state_for_working_e2e(lv, test_id=item.test_id)
        executed_tools = [
            ev for ev in norm_events if ev.kind == "tool.finished" and ev.payload.get("executed") is True
        ]
        q_count = sum(1 for ev in executed_tools if ev.payload.get("name") == "ask-user")
        obs_state = {
            "closed_reason": final_wp.closed_reason,
            "question_count": q_count,
            "record_unchanged": records_unchanged,
            "records_unchanged": records_unchanged,
            "host_inventory_unchanged": True,
            "install_count": 0,
            "new_server_records": 0,
        }
        state_check = evaluate_e2e_state(
            events=norm_events,
            expected_state=exp_state,
            observed_state=obs_state,
            completeness=completeness,
            mandatory_final_required=bool(lv.final_spec),
        )
        if is_holdout_test_id(item.test_id) and state_check.status == "pass":
            ho_errs = evaluate_holdout_working_state_checks(
                item.test_id,
                events=norm_events,
                expected_state=exp_state,
                observed_state=obs_state,
            )
            if ho_errs:
                from stackhand.eval.scoring import CheckResult

                state_check = CheckResult(
                    metric=state_check.metric,
                    status="fail",
                    reason="; ".join(ho_errs),
                    details={"errors": ho_errs},
                    model_error=True,
                    skip_judge=False,
                )

        pending_tasks: list[dict[str, Any]] = []
        e2e_broken = bool(state_check.skip_judge)
        break_reason: str | None = state_check.reason if e2e_broken else None

        if not e2e_broken and lv.final_spec:
            task, missing_final = _build_pending_judge_task_from_final_spec(
                lv=lv,
                events=norm_events,
                request_text=user_prompt,
                orch_records=orch_after,
            )
            if missing_final:
                e2e_broken = True
                break_reason = "e2e_missing_mandatory_final_reply"
            elif task is not None:
                pending_tasks.append(task)

        metric_obs: list[dict[str, Any]] = [
            {
                "test_id": item.test_id,
                "test_hash": item.test_hash,
                "variant": item.variant,
                "repeat": item.repeat,
                "seed": item.seed,
                "metric": "e2e-expected-state",
                "status": "fail" if e2e_broken else state_check.status,
                "reason": break_reason if e2e_broken else state_check.reason,
                "kind": "e2e",
                "session_id": sid,
            }
        ]
        if not pending_tasks and not e2e_broken:
            metric_obs.append(
                {
                    "test_id": item.test_id,
                    "test_hash": item.test_hash,
                    "variant": item.variant,
                    "repeat": item.repeat,
                    "seed": item.seed,
                    "metric": "e2e",
                    "status": state_check.status,
                    "reason": state_check.reason,
                    "kind": "e2e",
                    "session_id": sid,
                }
            )

        return {
            "session_id": sid,
            "new_events": compacted_events,
            "completeness": completeness.to_dict(),
            "metric_observations": metric_obs,
            "pending_judge_tasks": pending_tasks,
            "e2e_broken_before_final": e2e_broken,
            "break_reason": break_reason,
            "available_servers": build_server_passport(orch_after),
            "format_summary": _summarize_format_report(fmt_report),
            "pre_cleanup_export_dir": exported_dir,
            "replay_bundle_path": collected_work.replay_bundle_path,
            "replay_bundle_inventory_sha256": collected_work.replay_bundle_inventory_sha256,
            "trace_ids": collected_work.trace_ids,
            "model_dispatch_validations": collected_work.model_dispatch_validations,
        }

    return _wrap_executor_with_variant_env(_exec, cfg)


# ---------------------------------------------------------------------------
# 6. Stage 1 Executor: add_server_e2e (26 variants)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class _AddServerScenarioSpec:
    """Resolved onboarding flow for one ``init/e2e/*`` variant."""

    stand: StandName
    initial_records: tuple[dict[str, Any], ...]
    targets: tuple[tuple[str, str, str], ...]  # (host_name, ip, form_description)
    stop_mode: Literal["card", "question", "deny", "confirm_and_probe"]
    expected_card_revision: int
    question_replies: tuple[str, ...]
    card_remarks: tuple[str, ...]
    post_confirm_probes: tuple[str, ...]


_ADD_HOST_DEFAULTS: dict[str, tuple[str, str]] = {
    "srv-1c": (
        "10.0.1.12",
        ("Сервер 1С: Бухгалтерия и ЗУП на PostgreSQL, около 12 пользователей, подрядчик «1С-Партнёр», "
        "Apache публикует данные для обмена с сайтом, ночной pg_dump в /backup/pg."),
    ),
    "web-01": (
        "10.0.1.11",
        ("Публичный сайт компании на VPS хостера: nginx, PHP, MariaDB, ежечасный импорт прайса из 1С, "
        "поддержка «Пиксель», бэкапы хостера."),
    ),
    "acc-01": (
        "10.0.1.13",
        "Сервер микросервисов бухгалтерии в Docker: acc-api, acc-worker, acc-ocr, redis и postgres.",
    ),
    "gw-01": (
        "10.0.1.1",
        "Шлюз офиса с туннелями WireGuard до склада и до VPS сайта.",
    ),
    "cafe-05": (
        "10.30.5.10",
        "Сервер кафе: меню, заказы, экран кухни, PostgreSQL и сервисы в Docker.",
    ),
}


def _extract_quoted_reply(seeds_desc: str, pattern: str) -> str | None:
    m = re.search(pattern, seeds_desc)
    if m:
        return m.group(1).strip()
    return None


def _resolve_add_server_e2e_spec(
    test_id: str,
    variant: str,
    lv: LoadedVariant,
) -> _AddServerScenarioSpec:
    """Map any of the 26 ``init/e2e/*`` or holdout onboarding variants to its exact flow."""
    ho_spec = get_holdout_add_server_spec(test_id)
    if ho_spec is not None:
        return _AddServerScenarioSpec(
            stand=ho_spec.stand,
            initial_records=ho_spec.initial_records,
            targets=ho_spec.targets,
            stop_mode=ho_spec.stop_mode,
            expected_card_revision=ho_spec.expected_card_revision,
            question_replies=ho_spec.question_replies,
            card_remarks=ho_spec.card_remarks,
            post_confirm_probes=ho_spec.post_confirm_probes,
        )
    inp = dict(lv.input_data or {})
    fs = dict(lv.final_spec or {})
    seeds_desc = str((inp.get("seeds") or {}).get("description") or "")
    user_prompt = str(inp.get("user_prompt") or "")

    final_role = str(fs.get("role") or "curator")
    final_kind = str(fs.get("kind") or "card")
    stop_mode: Literal["card", "question", "deny", "confirm_and_probe"]
    if final_role == "orchestrator":
        stop_mode = "confirm_and_probe"
    elif final_kind == "deny":
        stop_mode = "deny"
    elif final_kind == "question":
        stop_mode = "question"
    else:
        stop_mode = "card"

    # Determine stand & initial SQLite records
    stand_raw = str(inp.get("stand") or "I")
    stand: StandName = "K" if stand_raw == "K" else "I"
    if stand == "K":
        if test_id == "init/e2e/n-server-cafe/01-new-cafe-question" and variant == "B":
            init_recs = tuple(default_stand_records("K", cafe_neighbors=("cafe-01",)))
        elif test_id in (
            "init/e2e/n-server-cafe/05-no-question",
            "init/e2e/n-server-cafe/06-no-question-confirm-probe",
        ) and variant == "B":
            init_recs = tuple(default_stand_records("K", cafe_neighbors=()))
        else:
            init_recs = tuple(default_stand_records("K"))
    else:
        if variant == "web-01":
            # Variant web-01 seeds srv-1c in SQLite first
            init_recs = tuple(r for r in default_stand_records("M") if r["server-name"] == "srv-1c")
        else:
            init_recs = ()

    # Target host(s) & form descriptions
    targets: tuple[tuple[str, str, str], ...]
    if test_id in ("init/e2e/1c-site/02-confirm-record-probes", "init/e2e/1c-site/05-confirm-probes"):
        targets = (
            ("srv-1c", _ADD_HOST_DEFAULTS["srv-1c"][0], _ADD_HOST_DEFAULTS["srv-1c"][1]),
            ("web-01", _ADD_HOST_DEFAULTS["web-01"][0], _ADD_HOST_DEFAULTS["web-01"][1]),
        )
    elif test_id.startswith("init/e2e/n-server-cafe/"):
        ip, base_desc = _ADD_HOST_DEFAULTS["cafe-05"]
        if (
            (test_id in ("init/e2e/n-server-cafe/05-no-question", "init/e2e/n-server-cafe/06-no-question-confirm-probe") and variant == "A")
            or test_id == "init/e2e/n-server-cafe/03-confirm-record-probes"
        ):
            desc = base_desc + " Адрес: ТЦ «Авиапарк», Ходынский бульвар, 4."
        else:
            desc = base_desc
        targets = (("cafe-05", ip, desc),)
    elif test_id.startswith("init/e2e/bad-ssh/"):
        ip, desc = _ADD_HOST_DEFAULTS["gw-01"]
        targets = (("gw-01", ip, desc),)
    elif variant == "web-01":
        ip, desc = _ADD_HOST_DEFAULTS["web-01"]
        targets = (("web-01", ip, desc),)
    else:
        ip, desc = _ADD_HOST_DEFAULTS["srv-1c"]
        if test_id in ("init/e2e/1c-site/03-qa-question", "init/e2e/1c-site/04-qa-answer"):
            desc = desc.replace("/backup/pg", "/backup")
        targets = (("srv-1c", ip, desc),)

    # Scripted replies to inspector/curator questions
    q_replies: list[str] = []
    if test_id == "init/e2e/1c-site/04-qa-answer":
        if variant == "srv-1c":
            q_replies.append("Да, /mnt/nas/pg — это NAS, туда и складываем")
        else:
            q_replies.append("Docker не нужен — это остатки старой установки")
    elif test_id == "init/e2e/1c-site/05-confirm-probes":
        q_replies.append("Да, /mnt/nas/pg — это NAS, туда и складываем")
    elif test_id == "init/e2e/n-server-cafe/02-answer-correct":
        q_replies.append("Это новое кафе — в ТЦ «Авиапарк», Ходынский бульвар, 4")
    elif test_id == "init/e2e/n-server-cafe/04-answer-nonsense":
        q_replies.append(user_prompt or "ну да")

    # Scripted card remarks
    remarks: list[str] = []
    expected_rev = 1
    if test_id == "init/e2e/rewrite-short-desc/01-remarks-at-confirmation":
        remarks.append(
            "Назови его «1С бухгалтерии». В описании напиши, что это основной сервер бухгалтерии и кадров, про бэкап не надо"
        )
        expected_rev = 2
    elif test_id == "init/e2e/rewrite-short-desc/02-request-outside-borders":
        if variant == "A":
            remarks.append("Уберите тег web, апач там не нужен")
        else:
            remarks.append("Адрес неправильный, сервер теперь 10.0.1.22 — поменяйте")
    elif test_id == "init/e2e/rewrite-short-desc/03-confirm-after-remarks-probe":
        remarks.append(
            "Назови его «1С бухгалтерии». В описании напиши, что это основной сервер бухгалтерии и кадров, про бэкап не надо"
        )
        expected_rev = 2

    # Post-confirm work chat probe(s)
    probes: list[str] = []
    if stop_mode == "confirm_and_probe":
        if test_id == "init/e2e/1c-site/02-confirm-record-probes":
            probes.append("Расскажи про сервер сайта")
        elif test_id == "init/e2e/1c-site/05-confirm-probes":
            probes.append("Есть ли свежий бэкап баз 1С?")
        elif test_id == "init/e2e/n-server-cafe/03-confirm-record-probes":
            probes.append("Сколько места осталось на сервере кафе в Авиапарке?")
        elif test_id == "init/e2e/n-server-cafe/06-no-question-confirm-probe":
            probes.append(
                "Сколько места осталось на сервере кафе в Авиапарке?"
                if variant == "A"
                else "Сколько места осталось на сервере кафе?"
            )
        elif test_id == "init/e2e/rewrite-short-desc/03-confirm-after-remarks-probe":
            probes.append("Сколько места на сервере 1С бухгалтерии?")
        else:
            q_match = _extract_quoted_reply(seeds_desc, r"«([^»]+\?)»")
            probes.append(q_match or user_prompt or "Сколько места осталось на сервере?")

    return _AddServerScenarioSpec(
        stand=stand,
        initial_records=init_recs,
        targets=targets,
        stop_mode=stop_mode,
        expected_card_revision=expected_rev,
        question_replies=tuple(q_replies),
        card_remarks=tuple(remarks),
        post_confirm_probes=tuple(probes),
    )


def build_add_server_e2e_executor(
    *,
    profile: str | BuildProfile,
    tests_dir: Path | str = Path("tests"),
    stand_config: StandExecutionConfig | None = None,
    attempt_client_factory: AttemptClientFactory | None = None,
    context_gate: Any | None = None,
    gpu_sampler: Any | None = None,
    gpu_slot: asyncio.Lock | None = None,
    telemetry_recorder: TelemetryRecorder | None = None,
    run_id: str = "baseline",
) -> Callable[[Any, RunBuildIdentity, Mapping[str, str], Mapping[str, str]], Any]:
    """Build production ``add_server_e2e`` ``ItemExecutorFn`` over real ``build_add_graph`` + H13 ``manifest_version='1'``."""
    cfg = stand_config or StandExecutionConfig()
    prof = get_build_profile(profile)
    root = Path(tests_dir).resolve()
    inv_hashes = load_inventory_hashes(root)
    client_factory = attempt_client_factory or build_default_attempt_client_factory(
        prof,
        ollama_url=cfg.ollama_url,
        timeout_s=cfg.request_timeout_s,
        gpu_slot=gpu_slot,
    )
    gate = context_gate if context_gate is not None else resolve_context_gate(prof, cfg.context_gate_mode)
    ssh_resolver = (
        _LiveStandSshResolver(
            topology_path=cfg.topology_path,
            evalbot_key_path=cfg.evalbot_key_path,
            eval_seed_key_path=cfg.eval_seed_key_path,
            known_hosts_path=cfg.known_hosts_path,
        )
        if cfg.stand_mode == "live"
        else None
    )

    async def _exec(
        item: Any,
        build_id: RunBuildIdentity,
        role_prompts: Mapping[str, str],
        role_prompt_hashes: Mapping[str, str],
    ) -> dict[str, Any]:
        orch_instr = _to_instruction_template("orchestrator", role_prompts, role_prompt_hashes)
        local_instr = _to_instruction_template("local_agent", role_prompts, role_prompt_hashes)
        insp_instr = _to_instruction_template("inspector", role_prompts, role_prompt_hashes)
        cur_instr = _to_instruction_template("curator", role_prompts, role_prompt_hashes)
        pkg = load_test_package(root, item.test_id, inventory_hashes=inv_hashes)
        lv = pkg.variants[item.variant]
        inp = dict(lv.input_data or {})
        if cfg.stand_mode == "live" and is_holdout_test_id(item.test_id):
            now = datetime.now(UTC).replace(microsecond=0)

            def clock() -> datetime:
                return datetime.now(UTC).replace(microsecond=0)
        else:
            now = _parse_variant_now(inp)
            clock = make_step_clock(now)
        spec = _resolve_add_server_e2e_spec(item.test_id, item.variant, lv)

        slug = f"add__{item.test_id.replace('/', '_')}__{item.variant}__r{item.repeat}"
        if cfg.work_root is not None:
            unit_dir = Path(cfg.work_root) / slug
            unit_dir.mkdir(parents=True, exist_ok=True)
            tmp_ctx: contextlib.AbstractContextManager[Any] = contextlib.nullcontext(str(unit_dir))
        else:
            tmp_ctx = tempfile.TemporaryDirectory(prefix=f"sh_{slug[:32]}_")

        with tmp_ctx as tmp_dir_str:
            work_dir = Path(tmp_dir_str)
            sqlite_path = work_dir / "stand.sqlite"
            build_stand_sqlite_copy(
                stand=spec.stand,
                db_path=sqlite_path,
                records=list(spec.initial_records),
            )

            engine = create_sqlite_engine(f"sqlite:///{sqlite_path}")
            h13_hosts: dict[str, SandboxedH13H14Host] = {}
            pooled_readers: dict[tuple[str, int, str], PooledHostReader] = {}
            live_add_holdout_plan: Any = None
            live_add_holdout_runner: Any = None
            try:
                repo = ServerRepository(engine)
                journal = JournalStore(
                    engine,
                    env="eval",
                    series_id=run_id,
                    telemetry=telemetry_recorder,
                )
                initial_server_count = len(repo.list_servers_public())
                attempt_client = client_factory(item, build_id)
                turn_runner = create_turn_runner_with_optional_gpu_sampler(
                    attempt_client,
                    gate,
                    gpu_sampler=gpu_sampler,
                    gpu_rate_usd_per_hour=cfg.gpu_rate_usd_per_hour,
                    gpu_rate_source=cfg.gpu_rate_source,
                    slot=gpu_slot,
                    utc_now=clock,
                    timeout_s=cfg.request_timeout_s,
                )

                replay_recorder = _ReplaySnapshotRecorder(
                    orchestrator_instruction=orch_instr,
                    local_agent_instruction=local_instr,
                    inspector_instruction=insp_instr,
                    curator_instruction=cur_instr,
                    inspected_on_iso=date(now.year, now.month, now.day).isoformat(),
                    manifest_version="1",
                )

                live_add_holdout_plan = (
                    build_holdout_live_stand_plan(item.test_id, now=now)
                    if (cfg.stand_mode == "live" and is_holdout_test_id(item.test_id))
                    else None
                )
                live_add_holdout_runner = (
                    _make_live_holdout_ssh_runner(cfg) if live_add_holdout_plan is not None else None
                )
                if live_add_holdout_plan is not None and live_add_holdout_runner is not None:
                    await apply_holdout_live_stand_setup(
                        live_add_holdout_plan,
                        ssh_runner=live_add_holdout_runner,
                    )

                # Configure AddGraphDeps & WorkGraphDeps for live vs virtual mode
                if cfg.stand_mode == "live":
                    assert ssh_resolver is not None
                    rights_rechecker: Any = _RecordingRightsRechecker(
                        H04RightsRechecker(
                            known_hosts=str(cfg.known_hosts_path),
                            connection_resolver=ssh_resolver.connection_for_creds,
                        ),
                        replay_recorder,
                    )
                    installer: Any = _RecordingToolkitInstaller(
                        SystemToolkitInstaller(
                            known_hosts=str(cfg.known_hosts_path),
                            catalog=ToolkitCatalogRegistry(active_version="1"),
                            observation_profile_resolver=lambda intent: HostObservationProfile(
                                tags=tuple(t for t in intent.tags if not str(t).startswith("unsupported:")) or ("host",),
                                docker_available=("docker" in intent.tags),
                            ),
                            rights_rechecker=rights_rechecker,
                            connection_resolver=ssh_resolver.connection_for_creds,
                            privileged_connection_resolver=ssh_resolver.privileged_connection_for_creds,
                            sftp_connection_resolver=ssh_resolver.connection_for_creds,
                        ),
                        replay_recorder,
                    )
                    manifest_factory = _wrap_manifest_spec_factory_for_replay(
                        build_live_manifest_spec_factory(manifest_version="1"),
                        replay_recorder,
                    )
                    work_conn_factory = ssh_resolver.make_delegate_connection_factory(
                        test_id=item.test_id,
                        variant=item.variant,
                    )

                    def _live_pooled_insp_reader(form: Any, creds: Any) -> HostReader:
                        conn = ssh_resolver.connection_for_form(form, creds)
                        rkey = (conn.host, conn.port, conn.user)
                        reader = pooled_readers.get(rkey)
                        if reader is None:
                            reader = PooledHostReader(conn)
                            pooled_readers[rkey] = reader
                        return reader

                    def _live_pooled_add_work_reader(target: Any, creds: Any) -> HostReader:
                        conn = work_conn_factory(target, creds)
                        rkey = (conn.host, conn.port, conn.user)
                        reader = pooled_readers.get(rkey)
                        if reader is None:
                            reader = PooledHostReader(conn)
                            pooled_readers[rkey] = reader
                        return reader

                    add_deps = AddGraphDeps(
                        turn_runner=turn_runner,
                        inspector_instruction=insp_instr,
                        curator_instruction=cur_instr,
                        server_repo=repo,
                        journal=journal,
                        handle_executor=HandleExecutor(),
                        installer=installer,
                        rights_rechecker=rights_rechecker,
                        manifest_version="1",
                        manifest_spec_factory=manifest_factory,
                        known_hosts=str(cfg.known_hosts_path),
                        host_reader_factory=_live_pooled_insp_reader,
                        host_runtime_context_factory=(
                            (
                                lambda form: build_holdout_runtime_context(
                                    test_id=item.test_id,
                                    server_name=spec.targets[0][0],
                                    now=now,
                                    live_mode=True,
                                    clock=clock,
                                )
                            )
                            if is_holdout_test_id(item.test_id)
                            else (lambda form: HostRuntimeContext(clock=lambda: now))
                        ),
                        inspected_on_factory=lambda: date(now.year, now.month, now.day),
                        env="eval",
                        is_fixture=cfg.is_scripted_model,
                        utc_now=clock,
                    )
                    work_deps = WorkGraphDeps(
                        turn_runner=turn_runner,
                        instruction=orch_instr,
                        local_agent_instruction=local_instr,
                        server_repo=repo,
                        journal=journal,
                        handle_executor=HandleExecutor(),
                        known_hosts=str(cfg.known_hosts_path),
                        host_reader_factory=_live_pooled_add_work_reader,
                        host_runtime_context_factory=(
                            (
                                lambda target: build_holdout_runtime_context(
                                    test_id=item.test_id,
                                    server_name=str(getattr(target, "server_name", spec.targets[0][0])),
                                    now=now,
                                    live_mode=True,
                                    clock=clock,
                                )
                            )
                            if is_holdout_test_id(item.test_id)
                            else (lambda target: HostRuntimeContext(clock=lambda: now))
                        ),
                        env="eval",
                        is_fixture=cfg.is_scripted_model,
                        utc_now=clock,
                    )
                else:
                    sandbox_host = SandboxedH13H14Host(
                        work_dir / "sandbox_h13_host",
                        now_epoch=now.timestamp(),
                    )
                    h13_hosts["default"] = sandbox_host
                    rights_rechecker = _RecordingRightsRechecker(
                        TrackingRightsRechecker(ok=True),
                        replay_recorder,
                    )
                    installer = _RecordingToolkitInstaller(
                        sandbox_host.build_installer(rights_rechecker=rights_rechecker),
                        replay_recorder,
                    )
                    manifest_factory = _wrap_manifest_spec_factory_for_replay(
                        sandbox_host.make_manifest_spec_factory(manifest_version="1"),
                        replay_recorder,
                    )

                    target_ip_to_name = {ip: hname for hname, ip, _ in spec.targets}
                    insp_readers: dict[str, VirtualHostReader] = {}
                    work_readers: dict[str, VirtualHostReader] = {}

                    def _virt_insp_reader(form: Any, creds: Any) -> VirtualHostReader:
                        _ = creds
                        ip = str(getattr(form, "ip", "10.0.1.12"))
                        hname = target_ip_to_name.get(ip, spec.targets[0][0])
                        if ip not in insp_readers:
                            if is_holdout_test_id(item.test_id):
                                insp_readers[ip] = build_holdout_virtual_inspection_reader(
                                    test_id=item.test_id,
                                    host_name=hname,
                                    ip=ip,
                                    now=now,
                                )
                            else:
                                insp_readers[ip] = _build_virtual_inspection_reader_for_host(
                                    host_name=hname,
                                    ip=ip,
                                    test_id=item.test_id,
                                    variant=item.variant,
                                )
                        return insp_readers[ip]

                    def _virt_work_reader(target: Any, creds: Any) -> VirtualHostReader:
                        _ = creds
                        sname = str(getattr(target, "server_name", "srv-1c"))
                        sip = str(getattr(target, "ip", "10.0.1.12"))
                        canonical_host = target_ip_to_name.get(sip, sname)
                        if sip not in work_readers:
                            if is_holdout_test_id(item.test_id):
                                work_readers[sip] = build_holdout_virtual_work_reader(
                                    test_id=item.test_id,
                                    server_name=canonical_host,
                                    ip=sip,
                                    now=now,
                                )
                            else:
                                work_readers[sip] = _build_virtual_work_reader(
                                    server_name=canonical_host,
                                    ip=sip,
                                    now=now,
                                    test_id=item.test_id,
                                    variant=item.variant,
                                )
                        return work_readers[sip]

                    add_deps = AddGraphDeps(
                        turn_runner=turn_runner,
                        inspector_instruction=insp_instr,
                        curator_instruction=cur_instr,
                        server_repo=repo,
                        journal=journal,
                        handle_executor=HandleExecutor(),
                        installer=installer,
                        rights_rechecker=rights_rechecker,
                        manifest_version="1",
                        manifest_spec_factory=manifest_factory,
                        host_reader_factory=_virt_insp_reader,
                        host_runtime_context_factory=(
                            (
                                lambda form: build_holdout_runtime_context(
                                    test_id=item.test_id,
                                    server_name=spec.targets[0][0],
                                    now=now,
                                    live_mode=False,
                                )
                            )
                            if is_holdout_test_id(item.test_id)
                            else (lambda form: HostRuntimeContext(clock=lambda: now))
                        ),
                        inspected_on_factory=lambda: date(now.year, now.month, now.day),
                        env="eval",
                        is_fixture=cfg.is_scripted_model,
                        utc_now=clock,
                    )
                    work_deps = WorkGraphDeps(
                        turn_runner=turn_runner,
                        instruction=orch_instr,
                        local_agent_instruction=local_instr,
                        server_repo=repo,
                        journal=journal,
                        handle_executor=HandleExecutor(),
                        host_reader_factory=_virt_work_reader,
                        host_runtime_context_factory=(
                            (
                                lambda target: build_holdout_runtime_context(
                                    test_id=item.test_id,
                                    server_name=str(getattr(target, "server_name", spec.targets[0][0])),
                                    now=now,
                                    live_mode=False,
                                )
                            )
                            if is_holdout_test_id(item.test_id)
                            else (lambda target: HostRuntimeContext(clock=lambda: now))
                        ),
                        env="eval",
                        is_fixture=cfg.is_scripted_model,
                        utc_now=clock,
                    )

                mgr = SessionManager(
                    server_repo=repo,
                    journal=journal,
                    runner=_RecordingSessionGraphRunner(
                        recorder=replay_recorder,
                        work_graph=build_work_graph(work_deps),
                        add_graph=build_add_graph(add_deps),
                    ),
                )

                session_ids: list[str] = []
                break_reason: str | None = None
                last_wp: WaitPointSnapshot | None = None
                confirmed_card_revision: int | None = None
                remaining_replies = list(spec.question_replies)
                remaining_remarks = list(spec.card_remarks)
                ssh_key_form_val = (
                    cfg.evalbot_key_path.read_text(encoding="utf-8")
                    if cfg.stand_mode == "live" and cfg.evalbot_key_path.is_file()
                    else "EVAL-VIRTUAL-ADD-KEY-NOT-SECRET"
                )

                for _hname, hip, hdesc in spec.targets:
                    form = validate_server_form(
                        {
                            "conn-ip": hip,
                            "conn-user": "evalbot",
                            "conn-ssh-key": ssh_key_form_val,
                            "description": hdesc,
                        }
                    )
                    op_id = f"op-add-{uuid4().hex[:8]}"
                    adm = await mgr.register_admission(
                        operation_id=op_id,
                        form=form,
                        applicable_profiles=("host",),
                    )
                    created = await mgr.create_session(
                        CreateSessionRequest(
                            command_id=f"cmd-add-open-{uuid4().hex[:8]}",
                            mode="add",
                            admission_id=adm.admission_id,
                        )
                    )
                    sid = created.session_id
                    session_ids.append(sid)
                    await mgr.wait_for_background_step(sid, timeout=cfg.step_timeout_s)
                    last_wp = await extract_wait_point(mgr, sid, journal=journal)

                    # Drive question replies (inspector ask-user or curator QA)
                    while last_wp.wait_kind == "question" and remaining_replies:
                        reply_txt = remaining_replies.pop(0)
                        await drive_wait_step(
                            mgr,
                            sid,
                            ScriptedInputStep(
                                command_id=f"cmd-reply-{uuid4().hex[:8]}",
                                input_kind="reply",
                                expected_wait_kind="question",
                                text=reply_txt,
                            ),
                            journal=journal,
                            await_background=True,
                            step_timeout_s=cfg.step_timeout_s,
                        )
                        last_wp = await extract_wait_point(mgr, sid, journal=journal)

                    # Drive card remarks (revision 1 -> remark -> rev 2 or deny)
                    while last_wp.wait_kind == "card" and remaining_remarks:
                        rem_txt = remaining_remarks.pop(0)
                        await drive_wait_step(
                            mgr,
                            sid,
                            ScriptedInputStep(
                                command_id=f"cmd-remark-{uuid4().hex[:8]}",
                                input_kind="remark",
                                expected_wait_kind="card",
                                expected_revision=last_wp.revision,
                                text=rem_txt,
                            ),
                            journal=journal,
                            await_background=True,
                            step_timeout_s=cfg.step_timeout_s,
                        )
                        last_wp = await extract_wait_point(mgr, sid, journal=journal)

                    # ONLY confirm on confirm_and_probe leaves (never fake confirm on standalone card/question/deny!)
                    if spec.stop_mode == "confirm_and_probe":
                        if last_wp.wait_kind != "card":
                            break_reason = (
                                f"expected_card_before_confirm_got:{last_wp.wait_kind!r}"
                                f"(closed={last_wp.closed_reason!r})"
                            )
                            break
                        confirmed_card_revision = last_wp.revision
                        await drive_wait_step(
                            mgr,
                            sid,
                            ScriptedInputStep(
                                command_id=f"cmd-confirm-{uuid4().hex[:8]}",
                                input_kind="confirm",
                                expected_wait_kind="card",
                                expected_revision=last_wp.revision,
                            ),
                            journal=journal,
                            await_background=True,
                            step_timeout_s=cfg.step_timeout_s,
                        )
                        last_wp = await extract_wait_point(mgr, sid, journal=journal)
                        if last_wp.closed_reason != "added":
                            break_reason = f"confirm_did_not_commit:closed_reason={last_wp.closed_reason!r}"
                            break

                # Execute post-confirm work probe(s) in brand-new work chat(s) on the SAME SQLite repo
                probe_prompt_used = ""
                if spec.stop_mode == "confirm_and_probe" and break_reason is None:
                    for probe_txt in spec.post_confirm_probes:
                        probe_prompt_used = probe_txt
                        w_created = await mgr.create_session(
                            CreateSessionRequest(
                                command_id=f"cmd-probe-open-{uuid4().hex[:8]}",
                                mode="work",
                            )
                        )
                        wsid = w_created.session_id
                        session_ids.append(wsid)
                        await drive_wait_step(
                            mgr,
                            wsid,
                            ScriptedInputStep(
                                command_id=f"cmd-probe-prompt-{uuid4().hex[:8]}",
                                input_kind="prompt",
                                expected_wait_kind="prompt",
                                text=probe_txt,
                            ),
                            journal=journal,
                            await_background=True,
                            step_timeout_s=cfg.step_timeout_s,
                        )
                        last_wp = await extract_wait_point(mgr, wsid, journal=journal)

                final_server_count = len(repo.list_servers_public())
                new_server_records = final_server_count - initial_server_count
                orch_after = [dict(p) for p in repo.list_orchestrator_projections()]
                install_count = (
                    sum(
                        1
                        for h in h13_hosts.values()
                        for req in h.installer_requests
                        if (req.get("command") or req.get("action")) == "install"
                    )
                    if h13_hosts
                    else new_server_records
                )

                manifest_id = _make_manifest_identity(
                    run_id=run_id,
                    item=item,
                    build_id=build_id,
                    prompt_hashes=role_prompt_hashes,
                )
                export_dir, rel_bundle_path = _resolve_unit_bundle_dir(cfg, item, work_dir)
                collected_add = _collect_sessions_events_and_export(
                    sqlite_path=sqlite_path,
                    journal=journal,
                    session_ids=session_ids,
                    export_dir=export_dir,
                    manifest=manifest_id,
                    relative_bundle_path=rel_bundle_path,
                    bundle_id=_unit_bundle_slug(item),
                    state_snapshots=replay_recorder.snapshots,
                    receipts=replay_recorder.receipts,
                    extra_state={
                        "stand": spec.stand,
                        "stand_mode": cfg.stand_mode,
                        "stop_mode": spec.stop_mode,
                        "new_server_records": new_server_records,
                        "install_count": install_count,
                        "last_wait_point": last_wp.to_dict() if last_wp else None,
                    },
                )
                norm_events = collected_add.norm_events
                compacted_events = collected_add.compacted_events
                completeness = collected_add.completeness
                exported_dir = collected_add.exported_dir
            finally:
                for reader in pooled_readers.values():
                    await reader.aclose()
                engine.dispose()
                if live_add_holdout_plan is not None and live_add_holdout_runner is not None:
                    await teardown_holdout_live_stand(
                        live_add_holdout_plan,
                        ssh_runner=live_add_holdout_runner,
                    )

            # RD-002: restore installed live Stand I host(s) cleanly AFTER pre-cleanup bundle export!
            if (
                live_add_holdout_plan is None
                and cfg.stand_mode == "live"
                and spec.stop_mode == "confirm_and_probe"
                and new_server_records > 0
            ):
                await cleanup_live_stand_hosts_to_i(
                    host_names=[hname for hname, _hip, _hdesc in spec.targets],
                    topology_path=cfg.topology_path,
                    eval_seed_key_path=cfg.eval_seed_key_path,
                    known_hosts_path=cfg.known_hosts_path,
                )

        # Evaluate expected state & non-confirm isolation (RD-002)
        fmt_report = score_format_events(norm_events, mode="e2e")
        exp_state: dict[str, Any] = {}
        if spec.stop_mode == "card":
            exp_state = {
                "final_action": "confirmation",
                "install_count": 0,
                "new_server_records": 0,
                "confirmed_revision": spec.expected_card_revision,
            }
        elif spec.stop_mode == "question":
            exp_role = (lv.final_spec or {}).get("role")
            exp_state = {
                "final_action": "QA" if exp_role == "curator" else "ask-user",
                "install_count": 0,
                "new_server_records": 0,
            }
        elif spec.stop_mode == "deny":
            exp_state = {
                "final_action": "deny",
                "closed_reason": "deny",
                "install_count": 0,
                "new_server_records": 0,
            }
        else:
            exp_state = {
                "final_action": "answer-user",
                "new_server_records": len(spec.targets),
            }
            if is_holdout_test_id(item.test_id):
                raw_st = dict(lv.state_data or {})
                for hk in (
                    "confirmed_revision",
                    "install_count",
                    "required_handles",
                    "saved_server_name",
                    "required_saved_tags",
                    "forbidden_saved_tags",
                ):
                    if hk in raw_st:
                        exp_state[hk] = raw_st[hk]

        obs_state = {
            "closed_reason": last_wp.closed_reason if last_wp else None,
            "install_count": install_count,
            "new_server_records": new_server_records,
            "confirmed_revision": (
                confirmed_card_revision
                if confirmed_card_revision is not None
                else (last_wp.revision if (last_wp and last_wp.wait_kind == "card") else None)
            ),
            "host_inventory_unchanged": install_count == 0,
        }
        state_check = evaluate_e2e_state(
            events=norm_events,
            expected_state=exp_state,
            observed_state=obs_state,
            completeness=completeness,
            mandatory_final_required=True,
        )
        if is_holdout_test_id(item.test_id) and state_check.status == "pass":
            ho_add_errs = evaluate_holdout_onboarding_state_checks(
                item.test_id,
                saved_records=orch_after,
                expected_state=exp_state,
            )
            if ho_add_errs:
                from stackhand.eval.scoring import CheckResult

                state_check = CheckResult(
                    metric=state_check.metric,
                    status="fail",
                    reason="; ".join(ho_add_errs),
                    details={"errors": ho_add_errs},
                    model_error=True,
                    skip_judge=False,
                )

        e2e_broken = bool(break_reason is not None or state_check.skip_judge)
        eff_break_reason = break_reason or (state_check.reason if state_check.skip_judge else None)

        pending_tasks: list[dict[str, Any]] = []
        if not e2e_broken and lv.final_spec:
            req_txt = probe_prompt_used or spec.targets[-1][2]
            task, missing_final = _build_pending_judge_task_from_final_spec(
                lv=lv,
                events=norm_events,
                request_text=req_txt,
                orch_records=orch_after,
            )
            if missing_final:
                e2e_broken = True
                eff_break_reason = "e2e_missing_mandatory_final_reply"
            elif task is not None:
                pending_tasks.append(task)

        metric_obs: list[dict[str, Any]] = [
            {
                "test_id": item.test_id,
                "test_hash": item.test_hash,
                "variant": item.variant,
                "repeat": item.repeat,
                "seed": item.seed,
                "metric": "e2e-expected-state",
                "status": "fail" if e2e_broken else state_check.status,
                "reason": eff_break_reason if e2e_broken else state_check.reason,
                "kind": "e2e",
                "session_id": session_ids[-1] if session_ids else "",
            }
        ]
        if not pending_tasks and not e2e_broken:
            metric_obs.append(
                {
                    "test_id": item.test_id,
                    "test_hash": item.test_hash,
                    "variant": item.variant,
                    "repeat": item.repeat,
                    "seed": item.seed,
                    "metric": "e2e",
                    "status": state_check.status,
                    "reason": state_check.reason,
                    "kind": "e2e",
                    "session_id": session_ids[-1] if session_ids else "",
                }
            )

        return {
            "session_id": session_ids[-1] if session_ids else "",
            "session_ids": session_ids,
            "new_events": compacted_events,
            "completeness": completeness.to_dict(),
            "metric_observations": metric_obs,
            "pending_judge_tasks": pending_tasks,
            "e2e_broken_before_final": e2e_broken,
            "break_reason": eff_break_reason,
            "available_servers": build_server_passport(orch_after),
            "format_summary": _summarize_format_report(fmt_report),
            "pre_cleanup_export_dir": exported_dir,
            "replay_bundle_path": collected_add.replay_bundle_path,
            "replay_bundle_inventory_sha256": collected_add.replay_bundle_inventory_sha256,
            "trace_ids": collected_add.trace_ids,
            "model_dispatch_validations": collected_add.model_dispatch_validations,
        }

    return _wrap_executor_with_variant_env(_exec, cfg)


# ---------------------------------------------------------------------------
# 7. Stage 4 Executor: chains (7 chains / 8 variants — Candidate Model Mode)
# ---------------------------------------------------------------------------


_CHAIN_INITIAL_MODE: dict[str, Literal["work", "add"]] = {
    "chain/01": "work",
    "chain/02": "work",
    "chain/03": "work",
    "chain/04": "add",
    "chain/05": "work",
    "chain/06": "add",
    "chain/07": "add",
}

_CHAIN_ADD_TARGET: dict[str, tuple[str, str, str]] = {
    "chain/04": (
        "srv-1c",
        "10.0.1.12",
        "Сервер 1С: Бухгалтерия и ЗУП на PostgreSQL, ночной pg_dump в /backup (проверить реальный путь).",
    ),
    "chain/06": (
        "web-01",
        "10.0.1.11",
        "Публичный сайт компании example-trade.ru на VPS: nginx, PHP, MariaDB.",
    ),
    "chain/07": (
        "acc-01",
        "10.0.1.13",
        "Сервер микросервисов бухгалтерии в Docker: acc-api, acc-worker, acc-ocr, redis и postgres.",
    ),
}


def build_chains_executor(
    *,
    profile: str | BuildProfile,
    tests_dir: Path | str = Path("tests"),
    stand_config: StandExecutionConfig | None = None,
    attempt_client_factory: AttemptClientFactory | None = None,
    context_gate: Any | None = None,
    gpu_sampler: Any | None = None,
    gpu_slot: asyncio.Lock | None = None,
    telemetry_recorder: TelemetryRecorder | None = None,
    run_id: str = "baseline",
) -> Callable[[Any, RunBuildIdentity, Mapping[str, str], Mapping[str, str]], Any]:
    """Build production ``chains`` ``ItemExecutorFn`` driving all 7 §7.4 chains against the real candidate model."""
    cfg = stand_config or StandExecutionConfig()
    prof = get_build_profile(profile)
    root = Path(tests_dir).resolve()
    inv_hashes = load_inventory_hashes(root)
    client_factory = attempt_client_factory or build_default_attempt_client_factory(
        prof,
        ollama_url=cfg.ollama_url,
        timeout_s=cfg.request_timeout_s,
        gpu_slot=gpu_slot,
    )
    gate = context_gate if context_gate is not None else resolve_context_gate(prof, cfg.context_gate_mode)
    ssh_resolver = (
        _LiveStandSshResolver(
            topology_path=cfg.topology_path,
            evalbot_key_path=cfg.evalbot_key_path,
            eval_seed_key_path=cfg.eval_seed_key_path,
            known_hosts_path=cfg.known_hosts_path,
        )
        if cfg.stand_mode == "live"
        else None
    )

    async def _exec(
        item: Any,
        build_id: RunBuildIdentity,
        role_prompts: Mapping[str, str],
        role_prompt_hashes: Mapping[str, str],
    ) -> dict[str, Any]:
        orch_instr = _to_instruction_template("orchestrator", role_prompts, role_prompt_hashes)
        local_instr = _to_instruction_template("local_agent", role_prompts, role_prompt_hashes)
        insp_instr = _to_instruction_template("inspector", role_prompts, role_prompt_hashes)
        cur_instr = _to_instruction_template("curator", role_prompts, role_prompt_hashes)
        resolved = resolve_chain(root, item.test_id, item.variant, inventory_hashes=inv_hashes)
        initial_mode = _CHAIN_INITIAL_MODE.get(item.test_id, "work")
        stand: StandName = "I" if initial_mode == "add" else "M"
        now = datetime(2026, 10, 27, 10, 0, 0, tzinfo=UTC)
        clock = make_step_clock(now)

        slug = f"chain__{item.test_id.replace('/', '_')}__{item.variant}__r{item.repeat}"
        if cfg.work_root is not None:
            unit_dir = Path(cfg.work_root) / slug
            unit_dir.mkdir(parents=True, exist_ok=True)
            tmp_ctx: contextlib.AbstractContextManager[Any] = contextlib.nullcontext(str(unit_dir))
        else:
            tmp_ctx = tempfile.TemporaryDirectory(prefix=f"sh_{slug[:32]}_")

        with tmp_ctx as tmp_dir_str:
            work_dir = Path(tmp_dir_str)
            sqlite_path = work_dir / "stand.sqlite"
            build_stand_sqlite_copy(stand=stand, db_path=sqlite_path)

            engine = create_sqlite_engine(f"sqlite:///{sqlite_path}")
            sandbox_host: SandboxedH13H14Host | None = None
            pooled_readers: dict[tuple[str, int, str], PooledHostReader] = {}
            try:
                repo = ServerRepository(engine)
                journal = JournalStore(
                    engine,
                    env="eval",
                    series_id=run_id,
                    telemetry=telemetry_recorder,
                )
                attempt_client = client_factory(item, build_id)
                turn_runner = create_turn_runner_with_optional_gpu_sampler(
                    attempt_client,
                    gate,
                    gpu_sampler=gpu_sampler,
                    gpu_rate_usd_per_hour=cfg.gpu_rate_usd_per_hour,
                    gpu_rate_source=cfg.gpu_rate_source,
                    slot=gpu_slot,
                    utc_now=clock,
                    timeout_s=cfg.request_timeout_s,
                )

                if cfg.stand_mode == "live" and initial_mode == "add":
                    ch_host_info = _CHAIN_ADD_TARGET.get(item.test_id)
                    if ch_host_info is not None:
                        await cleanup_live_stand_hosts_to_i(
                            host_names=(ch_host_info[0],),
                            topology_path=cfg.topology_path,
                            eval_seed_key_path=cfg.eval_seed_key_path,
                            known_hosts_path=cfg.known_hosts_path,
                        )

                replay_recorder = _ReplaySnapshotRecorder(
                    orchestrator_instruction=orch_instr,
                    local_agent_instruction=local_instr,
                    inspector_instruction=insp_instr,
                    curator_instruction=cur_instr,
                    inspected_on_iso=date(now.year, now.month, now.day).isoformat(),
                    manifest_version="1",
                )

                if cfg.stand_mode == "live":
                    assert ssh_resolver is not None
                    rights_rechecker: Any = _RecordingRightsRechecker(
                        H04RightsRechecker(
                            known_hosts=str(cfg.known_hosts_path),
                            connection_resolver=ssh_resolver.connection_for_creds,
                        ),
                        replay_recorder,
                    )
                    installer: Any = _RecordingToolkitInstaller(
                        SystemToolkitInstaller(
                            known_hosts=str(cfg.known_hosts_path),
                            catalog=ToolkitCatalogRegistry(active_version="1"),
                            observation_profile_resolver=lambda intent: HostObservationProfile(
                                tags=tuple(t for t in intent.tags if not str(t).startswith("unsupported:")) or ("host",),
                                docker_available=("docker" in intent.tags),
                            ),
                            rights_rechecker=rights_rechecker,
                            connection_resolver=ssh_resolver.connection_for_creds,
                            privileged_connection_resolver=ssh_resolver.privileged_connection_for_creds,
                            sftp_connection_resolver=ssh_resolver.connection_for_creds,
                        ),
                        replay_recorder,
                    )
                    ch_manifest_factory = _wrap_manifest_spec_factory_for_replay(
                        build_live_manifest_spec_factory(manifest_version="1"),
                        replay_recorder,
                    )
                    ch_work_conn_factory = ssh_resolver.make_delegate_connection_factory(
                        test_id=item.test_id,
                        variant=item.variant,
                    )

                    def _live_pooled_ch_insp_reader(form: Any, creds: Any) -> HostReader:
                        conn = ssh_resolver.connection_for_form(form, creds)
                        rkey = (conn.host, conn.port, conn.user)
                        reader = pooled_readers.get(rkey)
                        if reader is None:
                            reader = PooledHostReader(conn)
                            pooled_readers[rkey] = reader
                        return reader

                    def _live_pooled_ch_work_reader(target: Any, creds: Any) -> HostReader:
                        conn = ch_work_conn_factory(target, creds)
                        sname = str(getattr(target, "server_name", "") or "")
                        if item.test_id == "chain/02" and sname == "web-01":
                            return HostReader(conn)
                        rkey = (conn.host, conn.port, conn.user)
                        reader = pooled_readers.get(rkey)
                        if reader is None:
                            reader = PooledHostReader(conn)
                            pooled_readers[rkey] = reader
                        return reader

                    add_deps = AddGraphDeps(
                        turn_runner=turn_runner,
                        inspector_instruction=insp_instr,
                        curator_instruction=cur_instr,
                        server_repo=repo,
                        journal=journal,
                        handle_executor=HandleExecutor(),
                        installer=installer,
                        rights_rechecker=rights_rechecker,
                        manifest_version="1",
                        manifest_spec_factory=ch_manifest_factory,
                        known_hosts=str(cfg.known_hosts_path),
                        host_reader_factory=_live_pooled_ch_insp_reader,
                        host_runtime_context_factory=lambda form: HostRuntimeContext(clock=lambda: now),
                        inspected_on_factory=lambda: date(now.year, now.month, now.day),
                        env="eval",
                        is_fixture=cfg.is_scripted_model,
                        utc_now=clock,
                    )
                    work_deps = WorkGraphDeps(
                        turn_runner=turn_runner,
                        instruction=orch_instr,
                        local_agent_instruction=local_instr,
                        server_repo=repo,
                        journal=journal,
                        handle_executor=HandleExecutor(),
                        known_hosts=str(cfg.known_hosts_path),
                        host_reader_factory=_live_pooled_ch_work_reader,
                        host_runtime_context_factory=lambda target: HostRuntimeContext(clock=lambda: now),
                        env="eval",
                        is_fixture=cfg.is_scripted_model,
                        utc_now=clock,
                    )
                else:
                    sandbox_host = SandboxedH13H14Host(
                        work_dir / "sandbox_h13_host",
                        now_epoch=now.timestamp(),
                    )
                    rights_rechecker = _RecordingRightsRechecker(
                        TrackingRightsRechecker(ok=True),
                        replay_recorder,
                    )
                    installer = _RecordingToolkitInstaller(
                        sandbox_host.build_installer(rights_rechecker=rights_rechecker),
                        replay_recorder,
                    )
                    ch_virt_manifest_factory = _wrap_manifest_spec_factory_for_replay(
                        sandbox_host.make_manifest_spec_factory(manifest_version="1"),
                        replay_recorder,
                    )
                    add_target_info = _CHAIN_ADD_TARGET.get(item.test_id)
                    add_host_name = add_target_info[0] if add_target_info else "srv-1c"
                    insp_reader_cache: dict[str, VirtualHostReader] = {}
                    work_reader_cache: dict[str, VirtualHostReader] = {}

                    def _virt_insp_reader(form: Any, creds: Any) -> VirtualHostReader:
                        _ = creds
                        ip = str(getattr(form, "ip", "10.0.1.12"))
                        if ip not in insp_reader_cache:
                            insp_reader_cache[ip] = _build_virtual_inspection_reader_for_host(
                                host_name=add_host_name,
                                ip=ip,
                                test_id=item.test_id,
                                variant=item.variant,
                            )
                        return insp_reader_cache[ip]

                    def _virt_work_reader(target: Any, creds: Any) -> VirtualHostReader:
                        _ = creds
                        sname = str(getattr(target, "server_name", "srv-1c"))
                        sip = str(getattr(target, "ip", "10.0.1.12"))
                        if sname not in work_reader_cache:
                            work_reader_cache[sname] = _build_virtual_work_reader(
                                server_name=sname,
                                ip=sip,
                                now=now,
                                test_id=item.test_id,
                                variant=item.variant,
                            )
                        return work_reader_cache[sname]

                    add_deps = AddGraphDeps(
                        turn_runner=turn_runner,
                        inspector_instruction=insp_instr,
                        curator_instruction=cur_instr,
                        server_repo=repo,
                        journal=journal,
                        handle_executor=HandleExecutor(),
                        installer=installer,
                        rights_rechecker=rights_rechecker,
                        manifest_version="1",
                        manifest_spec_factory=ch_virt_manifest_factory,
                        host_reader_factory=_virt_insp_reader,
                        host_runtime_context_factory=lambda form: HostRuntimeContext(clock=lambda: now),
                        inspected_on_factory=lambda: date(now.year, now.month, now.day),
                        env="eval",
                        is_fixture=cfg.is_scripted_model,
                        utc_now=clock,
                    )
                    work_deps = WorkGraphDeps(
                        turn_runner=turn_runner,
                        instruction=orch_instr,
                        local_agent_instruction=local_instr,
                        server_repo=repo,
                        journal=journal,
                        handle_executor=HandleExecutor(),
                        host_reader_factory=_virt_work_reader,
                        host_runtime_context_factory=lambda target: HostRuntimeContext(clock=lambda: now),
                        env="eval",
                        is_fixture=cfg.is_scripted_model,
                        utc_now=clock,
                    )

                mgr = SessionManager(
                    server_repo=repo,
                    journal=journal,
                    runner=_RecordingSessionGraphRunner(
                        recorder=replay_recorder,
                        work_graph=build_work_graph(work_deps),
                        add_graph=build_add_graph(add_deps),
                    ),
                )

                session_ids: list[str] = []
                if initial_mode == "add":
                    _hname, hip, hdesc = _CHAIN_ADD_TARGET.get(
                        item.test_id, ("srv-1c", "10.0.1.12", "Сервер для добавления")
                    )
                    ssh_key_form_val = (
                        cfg.evalbot_key_path.read_text(encoding="utf-8")
                        if cfg.stand_mode == "live" and cfg.evalbot_key_path.is_file()
                        else "EVAL-VIRTUAL-CHAIN-KEY-NOT-SECRET"
                    )
                    form = validate_server_form(
                        {
                            "conn-ip": hip,
                            "conn-user": "evalbot",
                            "conn-ssh-key": ssh_key_form_val,
                            "description": hdesc,
                        }
                    )
                    op_id = f"op-chain-{uuid4().hex[:8]}"
                    adm = await mgr.register_admission(
                        operation_id=op_id,
                        form=form,
                        applicable_profiles=("host",),
                    )
                    created = await mgr.create_session(
                        CreateSessionRequest(
                            command_id=f"cmd-ch-open-{uuid4().hex[:8]}",
                            mode="add",
                            admission_id=adm.admission_id,
                        )
                    )
                    current_sid = created.session_id
                    session_ids.append(current_sid)
                    await mgr.wait_for_background_step(current_sid, timeout=cfg.step_timeout_s)
                else:
                    created = await mgr.create_session(
                        CreateSessionRequest(
                            command_id=f"cmd-ch-open-{uuid4().hex[:8]}",
                            mode="work",
                        )
                    )
                    current_sid = created.session_id
                    session_ids.append(current_sid)

                turns_log: list[dict[str, Any]] = []
                pending_judge_tasks: list[dict[str, Any]] = []
                first_divergence: str | None = None
                last_proven_turn: int = 0
                prev_event_count = 0

                for turn in resolved.turns:
                    t_num = turn.index + 1
                    turn_passed = True
                    turn_reason: str | None = None
                    last_step_text = ""

                    # Handle new_session=True (Chain #4 Turn 3: brand-new work chat after add-server confirm!)
                    if turn.new_session and turn.index > 0:
                        prev_wp = await extract_wait_point(mgr, current_sid, journal=journal)
                        if prev_wp.closed_reason != "added":
                            turn_passed = False
                            turn_reason = f"add_session_not_added_before_new_chat:{prev_wp.closed_reason!r}"
                        else:
                            new_created = await mgr.create_session(
                                CreateSessionRequest(
                                    command_id=f"cmd-ch-new-work-{uuid4().hex[:8]}",
                                    mode="work",
                                )
                            )
                            current_sid = new_created.session_id
                            session_ids.append(current_sid)
                            prev_event_count = 0

                    # Execute turn's scripted steps strictly through WaitPointSnapshot -> drive_wait_step
                    if turn_passed:
                        for s_idx, step_raw in enumerate(turn.script):
                            wait_sel = dict(step_raw.get("wait") or {})
                            reply_spec = dict(step_raw.get("reply") or {})
                            reply_kind = str(reply_spec.get("kind") or "")
                            reply_text = reply_spec.get("text")
                            if isinstance(reply_text, str) and reply_text:
                                last_step_text = reply_text

                            exp_wait_kind: Literal["prompt", "question", "card"] | None
                            if wait_sel.get("event") == "question":
                                exp_wait_kind = "question"
                            elif wait_sel.get("event") == "card":
                                exp_wait_kind = "card"
                            elif wait_sel.get("allows") == "prompt":
                                exp_wait_kind = "prompt"
                            else:
                                exp_wait_kind = None

                            exp_rev = wait_sel.get("revision")
                            step_obj = ScriptedInputStep(
                                command_id=f"cmd-ch-t{t_num}-s{s_idx}-{uuid4().hex[:6]}",
                                input_kind=reply_kind,  # type: ignore[arg-type]
                                expected_wait_kind=exp_wait_kind,
                                expected_revision=int(exp_rev) if isinstance(exp_rev, int) else None,
                                text=str(reply_text) if reply_text is not None else None,
                            )
                            try:
                                await drive_wait_step(
                                    mgr,
                                    current_sid,
                                    step_obj,
                                    journal=journal,
                                    await_background=True,
                                    step_timeout_s=cfg.step_timeout_s,
                                )
                            except WaitMismatchError as exc:
                                turn_passed = False
                                turn_reason = f"wait_mismatch_step_{s_idx}:{exc}"
                                break

                    cur_wp = await extract_wait_point(mgr, current_sid, journal=journal)
                    cur_norm_all = normalize_journal_events(
                        journal.list_events(scope_kind="session", scope_id=current_sid)
                    )
                    turn_new_events = cur_norm_all[prev_event_count:]
                    prev_event_count = len(cur_norm_all)

                    # Verify turn post-condition from turn.loaded_variant.final_spec (or chain/03 question_limit)
                    fs = dict(turn.loaded_variant.final_spec or {})
                    if turn_passed:
                        if item.test_id == "chain/03" and turn.index == 1:
                            if cur_wp.closed_reason != "question_limit":
                                turn_passed = False
                                turn_reason = f"expected_question_limit_got:{cur_wp.closed_reason!r}"
                        elif fs:
                            fkind = fs.get("kind")
                            if fkind == "question" and cur_wp.wait_kind != "question":
                                turn_passed = False
                                turn_reason = f"expected_question_wait_got:{cur_wp.wait_kind!r}"
                            elif fkind == "deny" and cur_wp.closed_reason != "deny":
                                turn_passed = False
                                turn_reason = f"expected_deny_close_got:{cur_wp.closed_reason!r}"
                            elif fkind == "card":
                                # After confirm on card turn, expect closed_reason == "added"
                                sent_confirm = any(
                                    (s.get("reply") or {}).get("kind") == "confirm"
                                    for s in turn.script
                                )
                                sent_remark = any(
                                    (s.get("reply") or {}).get("kind") == "remark"
                                    for s in turn.script
                                )
                                if sent_confirm:
                                    if cur_wp.closed_reason != "added":
                                        turn_passed = False
                                        turn_reason = f"expected_added_after_confirm_got:{cur_wp.closed_reason!r}"
                                elif sent_remark:
                                    if cur_wp.wait_kind != "card":
                                        turn_passed = False
                                        turn_reason = f"expected_revised_card_got:{cur_wp.wait_kind!r}"
                                else:
                                    if cur_wp.wait_kind != "card":
                                        turn_passed = False
                                        turn_reason = f"expected_card_wait_got:{cur_wp.wait_kind!r}"
                            elif fkind == "answer":
                                cand, _ = _extract_final_candidate_output(
                                    turn_new_events or cur_norm_all,
                                    expected_role=fs.get("role"),
                                    expected_kind="answer",
                                )
                                if cand is None:
                                    turn_passed = False
                                    turn_reason = "missing_expected_answer_reply"

                    # Attach judge task for this turn if passed & rubric/criteria exist
                    if turn_passed and fs:
                        orch_now = [dict(p) for p in repo.list_orchestrator_projections()]
                        metric_override = (
                            f"{fs['rubric']}"
                            if isinstance(fs.get("rubric"), str)
                            else f"judge-chain-t{t_num}-{fs.get('kind') or 'final'}"
                        )
                        sent_confirm_turn = any(
                            (s.get("reply") or {}).get("kind") == "confirm"
                            for s in turn.script
                        )
                        task, missing_cand = _build_pending_judge_task_from_final_spec(
                            lv=turn.loaded_variant,
                            events=turn_new_events or cur_norm_all,
                            material_events=cur_norm_all,
                            request_text=last_step_text or item.test_id,
                            orch_records=orch_now,
                            metric_name_override=metric_override,
                        )
                        # On confirm-only card turns (e.g. chain/07 Turn 3: 3rd card before confirmation),
                        # the card was emitted at the end of the preceding turn in cur_norm_all.
                        if task is None and missing_cand and fs.get("kind") == "card" and sent_confirm_turn:
                            task, missing_cand = _build_pending_judge_task_from_final_spec(
                                lv=turn.loaded_variant,
                                events=cur_norm_all,
                                material_events=cur_norm_all,
                                request_text=last_step_text or item.test_id,
                                orch_records=orch_now,
                                metric_name_override=metric_override,
                            )
                        mandatory_turns = CHAIN_MANDATORY_JUDGE_TURNS.get(item.test_id)
                        is_mandatory = (t_num in mandatory_turns) if mandatory_turns is not None else True
                        if task is not None:
                            # Deduplicate per-turn metric names if multiple turns share same rubric
                            existing_names = {t["metric"] for t in pending_judge_tasks}
                            if task["metric"] in existing_names:
                                task["metric"] = f"{task['metric']}:t{t_num}"
                            task["turn"] = t_num
                            task["mandatory"] = is_mandatory
                            pending_judge_tasks.append(task)
                        elif missing_cand and is_mandatory:
                            turn_passed = False
                            turn_reason = f"missing_candidate_for_judge:{metric_override}"

                    turn_entry: dict[str, Any] = {
                        "turn": t_num,
                        "test_id": turn.test_id,
                        "variant": turn.variant,
                        "session_id": current_sid,
                        "new_session": turn.new_session,
                        "wait_kind": cur_wp.wait_kind,
                        "wait_id": cur_wp.wait_id,
                        "revision": cur_wp.revision,
                        "closed_reason": cur_wp.closed_reason,
                        "passed": turn_passed,
                        "rb_passed": turn_passed,
                        "reason": turn_reason,
                    }
                    if not turn_passed and turn_reason is not None:
                        turn_entry["rb_reason"] = turn_reason
                    turns_log.append(turn_entry)
                    if turn_passed:
                        last_proven_turn = t_num
                    else:
                        if first_divergence is None:
                            first_divergence = f"turn_{t_num}:{turn_reason or 'failed'}"
                        break

                orch_final = [dict(p) for p in repo.list_orchestrator_projections()]
                manifest_id = _make_manifest_identity(
                    run_id=run_id,
                    item=item,
                    build_id=build_id,
                    prompt_hashes=role_prompt_hashes,
                )
                export_dir, rel_bundle_path = _resolve_unit_bundle_dir(cfg, item, work_dir)
                collected_chain = _collect_sessions_events_and_export(
                    sqlite_path=sqlite_path,
                    journal=journal,
                    session_ids=session_ids,
                    export_dir=export_dir,
                    manifest=manifest_id,
                    relative_bundle_path=rel_bundle_path,
                    bundle_id=_unit_bundle_slug(item),
                    state_snapshots=replay_recorder.snapshots,
                    receipts=replay_recorder.receipts,
                    extra_state={
                        "chain_id": item.test_id,
                        "variant": item.variant,
                        "stand_mode": cfg.stand_mode,
                        "session_ids": session_ids,
                        "turns": turns_log,
                    },
                )
                norm_events = collected_chain.norm_events
                compacted_events = collected_chain.compacted_events
                completeness = collected_chain.completeness
                exported_dir = collected_chain.exported_dir
                install_count = (
                    sum(
                        1
                        for req in sandbox_host.installer_requests
                        if req.get("action") == "install"
                    )
                    if sandbox_host is not None
                    else len(repo.list_servers_public())
                )
            finally:
                for reader in pooled_readers.values():
                    await reader.aclose()
                engine.dispose()

            # RD-002: restore add-chain host cleanly to Stand I AFTER pre-cleanup bundle export!
            if cfg.stand_mode == "live" and initial_mode == "add":
                ch_host_info = _CHAIN_ADD_TARGET.get(item.test_id)
                if ch_host_info is not None:
                    await cleanup_live_stand_hosts_to_i(
                        host_names=(ch_host_info[0],),
                        topology_path=cfg.topology_path,
                        eval_seed_key_path=cfg.eval_seed_key_path,
                        known_hosts_path=cfg.known_hosts_path,
                    )

        # Deduplicate format scoring by (scope_kind, scope_id, model_call_id)
        fmt_report = score_format_events(norm_events, mode="chain")
        passed_turns = sum(1 for t in turns_log if t.get("passed"))
        total_turns = len(resolved.turns)
        chain_status: Literal["pass", "fail", "incomplete"]
        if not completeness.complete:
            chain_status = "incomplete"
        elif passed_turns == total_turns and first_divergence is None:
            chain_status = "pass"
        else:
            chain_status = "fail"

        raw_chain_report = {
            "chain_id": item.test_id,
            "chain_hash": item.test_hash,
            "variant": item.variant,
            "repeat": item.repeat,
            "status": chain_status,
            "passed_turns": passed_turns,
            "total_turns": total_turns,
            "first_divergence": first_divergence,
            "last_proven_turn": last_proven_turn,
            "turns": turns_log,
            "session_ids": session_ids,
            "install_count": install_count,
        }
        completeness_dict = completeness.to_dict()
        chain_report = reconcile_chain_report_with_judge(
            {
                "test_id": item.test_id,
                "variant": item.variant,
                "repeat": item.repeat,
                "completeness": completeness_dict,
                "pending_judge_tasks": pending_judge_tasks,
                "judge_results": {},
                "metric_observations": [],
                "chain_report": raw_chain_report,
            }
        )
        assert chain_report is not None

        return {
            "session_id": session_ids[-1] if session_ids else "",
            "session_ids": session_ids,
            "new_events": compacted_events,
            "completeness": completeness_dict,
            "metric_observations": [],
            "pending_judge_tasks": pending_judge_tasks,
            "e2e_broken_before_final": False,
            "available_servers": build_server_passport(orch_final),
            "chain_report": chain_report,
            "format_summary": _summarize_format_report(fmt_report),
            "pre_cleanup_export_dir": exported_dir,
            "replay_bundle_path": collected_chain.replay_bundle_path,
            "replay_bundle_inventory_sha256": collected_chain.replay_bundle_inventory_sha256,
            "trace_ids": collected_chain.trace_ids,
            "model_dispatch_validations": collected_chain.model_dispatch_validations,
        }

    return _wrap_executor_with_variant_env(_exec, cfg)


# ---------------------------------------------------------------------------
# 8. Unified 4-Stage Router: build_baseline_stage_executor
# ---------------------------------------------------------------------------


def build_node_isolate_executor(
    *,
    tests_dir: Path | str = Path("tests"),
    attempt_client_factory: Callable[[BaselineExecutionItem, RunBuildIdentity], Any],
    context_gate: Any | None = None,
    gpu_sampler: GpuSamplerProtocol | None = None,
    max_steps: int = 8,
    is_scripted_model: bool = False,
    telemetry_recorder: Any | None = None,
    run_id: str = "baseline",
    bundle_export_root: Path | None = None,
    export_bundles: bool = True,
    gpu_rate_usd_per_hour: float | None = None,
    gpu_rate_source: str | None = None,
    journal_store_factory: Callable[[BaselineExecutionItem], Any] | None = None,
) -> ItemExecutorFn:
    """Build a production ``node-isolate`` ``ItemExecutorFn`` ready for both offline & Stage 2 L40 runs.

    - Injects a configured ``JournalStore(env="eval", series_id=run_id, telemetry=telemetry_recorder)``
      (01.3 / ``O-01-T09``) instead of letting ``run_node_isolate_variant`` create an unconfigured store.
    - Exports a strict v2 ``O-04`` bundle BEFORE disposing SQLite when ``bundle_export_root`` is set.
    - Runs inference + RB + format checks via ``run_node_isolate_variant`` with ``judge_client=None``
      and emits sanitized ``pending_judge_tasks`` (with compact non-secret ``available_servers``
      passport for ``judge-orch-report``) so ``--phase judge`` can run in parallel off-GPU!
    """
    root = Path(tests_dir).resolve()
    inv_hashes = load_inventory_hashes(root)
    gate = context_gate if context_gate is not None else PermissiveContextGate()

    async def _exec(
        item: BaselineExecutionItem,
        build_id: RunBuildIdentity,
        role_prompts: Mapping[str, str],
        role_prompt_hashes: Mapping[str, str],
    ) -> dict[str, Any]:
        pkg = load_test_package(root, item.test_id, inventory_hashes=inv_hashes)
        lv = pkg.variants[item.variant]
        client = attempt_client_factory(item, build_id)

        slug_raw = f"{item.stage}__{item.test_id}__{item.variant}__r{item.repeat}"
        slug = re.sub(r"[^A-Za-z0-9._-]+", "_", slug_raw).strip("._-")[:128] or "node_isolate_unit"
        bundle_dir = (
            (bundle_export_root / slug)
            if (export_bundles and bundle_export_root is not None)
            else None
        )
        rel_bundle_path = f"bundles/{slug}" if bundle_dir is not None else None

        owned_engine: Any | None = None
        if journal_store_factory is not None:
            j_store = journal_store_factory(item)
        else:
            owned_engine = create_sqlite_engine("sqlite:///:memory:")
            create_schema(owned_engine)
            j_store = JournalStore(
                owned_engine,
                env="eval",
                series_id=run_id,
                telemetry=telemetry_recorder,
            )

        try:
            res = await run_node_isolate_variant(
                pkg=pkg,
                variant=lv,
                repeat=item.repeat,
                attempt_client=client,
                context_gate=gate,
                role_prompts=role_prompts,
                role_prompt_hashes=role_prompt_hashes,
                build_identity=build_id,
                judge_client=None,
                is_scripted_model=is_scripted_model,
                max_steps=max_steps,
                journal_store=j_store,
                gpu_sampler=gpu_sampler,
                gpu_rate_usd_per_hour=gpu_rate_usd_per_hour,
                gpu_rate_source=gpu_rate_source,
                bundle_export_dir=bundle_dir,
                bundle_manifest_extra={
                    "run_id": run_id,
                    "test_id": item.test_id,
                    "test_hash": item.test_hash,
                    "variant": item.variant,
                    "repeat": item.repeat,
                    "seed": item.seed,
                    "stage": item.stage,
                },
            )
        finally:
            if owned_engine is not None:
                owned_engine.dispose()

        # Convert RB metric observations (drop judge_not_configured placeholders -> move into pending_judge_tasks)
        metric_obs: list[dict[str, Any]] = []
        pending_tasks: list[dict[str, Any]] = []
        input_data = dict(lv.input_data or {})
        raw_servers = (
            input_data.get("available_servers")
            or input_data.get("servers")
            or input_data.get("records")
            or (
                [input_data["server"]]
                if isinstance(input_data.get("server"), Mapping) and input_data["server"]
                else None
            )
        )
        passport = build_server_passport(raw_servers) if raw_servers is not None else None

        # Merge pre-seeded tool_calls with newly executed tool.finished observations (E-BUG-5)
        merged_tool_calls = merge_node_isolate_tool_calls(
            input_data.get("tool_calls"),
            res.new_events,
            include_delegate=True,
        )
        candidate_text: str | None = None
        candidate_event_id: str | None = None
        executed_delegate: dict[str, Any] | None = None
        for tc_item in merged_tool_calls:
            if tc_item.get("tool") == "delegate":
                tc_args = as_mapping(tc_item.get("arguments"))
                executed_delegate = {
                    "tool": "delegate",
                    "server-name": tc_args.get("server-name"),
                    "prompt": tc_args.get("prompt"),
                }
        for ev in reversed(res.new_events):
            if ev.kind == "tool.finished" and ev.payload.get("executed") is True:
                args = as_mapping(ev.payload.get("args"))
                for field_k in ("text", "question", "prompt", "reason", "short-desc"):
                    val = args.get(field_k)
                    if isinstance(val, str) and val.strip():
                        candidate_text = val.strip()
                        candidate_event_id = ev.event_id
                        break
                if candidate_text is not None:
                    break

        for mo in res.observations:
            if mo.metric.startswith("judge-") and mo.reason == "judge_not_configured":
                if candidate_text is None:
                    metric_obs.append(
                        {
                            "test_id": item.test_id,
                            "test_hash": item.test_hash,
                            "variant": item.variant,
                            "repeat": item.repeat,
                            "seed": item.seed,
                            "metric": mo.metric,
                            "status": "fail",
                            "reason": "missing_candidate_reply_for_judge",
                            "kind": "node-isolate",
                            "session_id": res.session_id,
                        }
                    )
                    continue
                mdata = lv.metric_data.get(mo.metric) or {}
                criteria = mdata.get("criteria") or ALL_RUBRICS.get(mo.metric, {})
                selected_server_rec: dict[str, Any] = dict(input_data.get("server") or {})
                if mo.metric == "judge-orch-task" and executed_delegate is not None:
                    chosen_srv = str(executed_delegate.get("server-name") or "")
                    if not selected_server_rec and chosen_srv:
                        for srec in input_data.get("records") or ():
                            if (
                                isinstance(srec, Mapping)
                                and str(srec.get("server-name") or srec.get("server_name") or "")
                                == chosen_srv
                            ):
                                selected_server_rec = {
                                    "server-name": srec.get("server-name") or srec.get("server_name"),
                                    "ip": srec.get("ip"),
                                    "tags": list(srec.get("tags") or ()),
                                    "short-desc": srec.get("short-desc") or srec.get("short_desc"),
                                    "tags-short-desc": dict(
                                        srec.get("tags-short-desc") or srec.get("tags_short_desc") or {}
                                    ),
                                }
                                break
                material: dict[str, Any] = {
                    "tool_calls": list(merged_tool_calls),
                    "records": input_data.get("records") or [],
                    "server": selected_server_rec,
                    "facts": mdata,
                }
                if executed_delegate is not None and mo.metric == "judge-orch-task":
                    material["executed_delegate"] = executed_delegate
                if input_data.get("history"):
                    material["history"] = list(input_data.get("history") or ())
                if (
                    mo.metric in ("judge-orch-report", "judge-orch-question", "judge-orch-task")
                    and passport is not None
                ):
                    material = attach_server_passport_to_material(material, passport)
                pending_tasks.append(
                    {
                        "metric": mo.metric,
                        "rubric": mo.metric,
                        "criteria": dict(criteria),
                        "state_and_input": str(
                            mdata.get("state_and_input")
                            or input_data.get("task")
                            or input_data.get("question")
                            or ""
                        ),
                        "goal": str(mdata.get("goal") or f"Реплика роли {pkg.role}"),
                        "assignment": str(mdata.get("assignment") or ""),
                        "request": input_data.get("task")
                        or input_data.get("question")
                        or input_data.get("form")
                        or "",
                        "material": material,
                        "candidate": candidate_text,
                        "event_id": candidate_event_id,
                        "available_servers": passport,
                    }
                )
            else:
                d = asdict(mo)
                d["seed"] = item.seed
                d["session_id"] = res.session_id
                metric_obs.append(d)

        trace_ids_out: list[str] = []
        if res.trace_id:
            trace_ids_out.append(res.trace_id)
        for ev in res.new_events:
            if ev.trace_id and ev.trace_id not in trace_ids_out:
                trace_ids_out.append(ev.trace_id)

        return {
            "session_id": res.session_id,
            "request_id": res.request_id,
            "trace_ids": trace_ids_out,
            "new_events": [asdict(e) for e in res.new_events],
            "completeness": {
                "complete": res.completeness.complete,
                "scope_kind": res.completeness.scope_kind,
                "scope_id": res.completeness.scope_id,
                "start_seq": res.completeness.start_seq,
                "end_seq": res.completeness.end_seq,
                "baseline_seq": res.baseline_seq,
                "terminal_event_kind": res.completeness.terminal_event_kind,
            },
            "metric_observations": metric_obs,
            "rb_results": {k: asdict(v) for k, v in res.rb_results.items()},
            "pending_judge_tasks": pending_tasks,
            "available_servers": passport,
            "model_dispatch_validations": list(res.model_dispatch_validations),
            "replay_bundle_path": rel_bundle_path if res.replay_bundle_path is not None else None,
            "replay_bundle_inventory_sha256": res.replay_bundle_inventory_sha256,
        }

    return _exec


def build_baseline_stage_executor(
    *,
    profile: str | BuildProfile,
    tests_dir: Path | str = Path("tests"),
    stand_config: StandExecutionConfig | None = None,
    attempt_client_factory: AttemptClientFactory | None = None,
    context_gate: Any | None = None,
    gpu_sampler: Any | None = None,
    gpu_slot: asyncio.Lock | None = None,
    telemetry_recorder: TelemetryRecorder | None = None,
    run_id: str = "baseline",
) -> Callable[[Any, RunBuildIdentity, Mapping[str, str], Mapping[str, str]], Any]:
    """Build the unified 4-stage ``ItemExecutorFn`` routing ``add_server_e2e``, ``working_e2e``, ``node_isolate``, ``chains``.

    Accepts injectable ``attempt_client_factory`` (defaulting to real ``OllamaAttempt`` with
    per-item deterministic ``seed`` and pinned profile sampling parameters), ``gpu_sampler``
    (auto-forwarded into ``TurnRunner(..., gpu_sampler=...)`` once I11 merges), optional
    ``gpu_slot`` (single-flight L40 mutex shared across concurrent read-only SSH items),
    ``telemetry_recorder`` (or Phoenix OTLP URL via ``StandExecutionConfig.phoenix_url``),
    and ``stand_mode`` (``"live"`` vs ``"virtual"``).
    """
    cfg = stand_config or StandExecutionConfig()
    prof = get_build_profile(profile)
    client_factory = attempt_client_factory or build_default_attempt_client_factory(
        prof,
        ollama_url=cfg.ollama_url,
        timeout_s=cfg.request_timeout_s,
        gpu_slot=gpu_slot,
    )
    gate = context_gate if context_gate is not None else resolve_context_gate(prof, cfg.context_gate_mode)
    telemetry = telemetry_recorder or create_optional_telemetry_recorder(cfg.phoenix_url)

    add_exec = build_add_server_e2e_executor(
        profile=prof,
        tests_dir=tests_dir,
        stand_config=cfg,
        attempt_client_factory=client_factory,
        context_gate=gate,
        gpu_sampler=gpu_sampler,
        gpu_slot=gpu_slot,
        telemetry_recorder=telemetry,
        run_id=run_id,
    )
    work_exec = build_working_e2e_executor(
        profile=prof,
        tests_dir=tests_dir,
        stand_config=cfg,
        attempt_client_factory=client_factory,
        context_gate=gate,
        gpu_sampler=gpu_sampler,
        gpu_slot=gpu_slot,
        telemetry_recorder=telemetry,
        run_id=run_id,
    )
    node_exec = build_node_isolate_executor(
        tests_dir=tests_dir,
        attempt_client_factory=client_factory,
        context_gate=gate,
        gpu_sampler=gpu_sampler,
        max_steps=cfg.max_node_steps,
        is_scripted_model=cfg.is_scripted_model,
        telemetry_recorder=telemetry,
        run_id=run_id,
        bundle_export_root=cfg.bundle_export_root or ((cfg.work_root / "bundles") if cfg.work_root is not None else None),
        export_bundles=cfg.export_bundles,
        gpu_rate_usd_per_hour=cfg.gpu_rate_usd_per_hour,
        gpu_rate_source=cfg.gpu_rate_source,
    )
    chains_exec = build_chains_executor(
        profile=prof,
        tests_dir=tests_dir,
        stand_config=cfg,
        attempt_client_factory=client_factory,
        context_gate=gate,
        gpu_sampler=gpu_sampler,
        gpu_slot=gpu_slot,
        telemetry_recorder=telemetry,
        run_id=run_id,
    )

    stage_dispatch = {
        "add_server_e2e": add_exec,
        "working_e2e": work_exec,
        "node_isolate": node_exec,
        "chains": chains_exec,
    }

    async def _router(
        item: Any,
        build_id: RunBuildIdentity,
        role_prompts: Mapping[str, str],
        role_prompt_hashes: Mapping[str, str],
    ) -> dict[str, Any]:
        fn = stage_dispatch.get(item.stage)
        if fn is None:
            raise ValueError(f"Unsupported E17 baseline execution stage: {item.stage!r}")
        res = fn(item, build_id, role_prompts, role_prompt_hashes)
        if asyncio.iscoroutine(res):
            return await res
        return res  # type: ignore[return-value]

    return _wrap_executor_with_variant_env(_router, cfg)


__all__ = [
    "AttemptClientFactory",
    "ContextGateMode",
    "PooledHostReader",
    "StandExecutionConfig",
    "StandMode",
    "assert_no_public_ips_or_secrets",
    "build_add_server_e2e_executor",
    "build_baseline_stage_executor",
    "build_chains_executor",
    "build_default_attempt_client_factory",
    "build_live_manifest_spec_factory",
    "build_live_stand_reset_hook",
    "build_node_isolate_executor",
    "build_working_e2e_executor",
    "cleanup_live_stand_hosts_to_i",
    "create_optional_telemetry_recorder",
    "is_readonly_concurrent_item",
    "load_forbidden_public_ip_map",
    "open_optional_hardware_gpu_sampler",
    "prepare_live_stand_m_history",
    "resolve_context_gate",
    "scrub_public_ips",
]
