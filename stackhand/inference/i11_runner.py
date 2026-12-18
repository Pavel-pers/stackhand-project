"""Phase I-6 Part 2a (I11): Live two-path baseline measurement runner with uniform hardware GPU sampling.

Runs both compatible Ollama ``0.40.21`` builds sequentially (``batch=1``) through the real
Stackhand production stack (real tracked Russian prompts, real SQLite ``ServerRepository`` &
``JournalStore``, real ``HandleExecutor``, real read-only ``AsyncSSH`` ``HostReader``, real
``TelemetryRecorder`` -> Arize Phoenix, real ``OllamaAttempt`` + ``ContextBudgetGate`` +
``TurnRunner(gpu_sampler=HardwareGpuSampler)``, real LangGraph ``build_work_graph`` +
``SessionManager``):

- Candidate A: ``stackhand-qwen38-27b:q8`` (``QWEN38_27B_PROFILE``)
- Candidate B: ``stackhand-qwen36-35b-a3b:q8-r38`` (``QWEN36_35B_A3B_R38_PROFILE``)

For each candidate:
1. One tiny unrecorded warm-up load with ``keep_alive="30m"`` so steady-state repeats do not mix
   cold disk-to-VRAM load time (explicitly documenting ``model_preloaded_in_vram=True`` and actual
   ``load_duration`` on every attempt).
2. Minimal path (5 repeats, deterministic seeds ``1001..1005``) on live read-only ``web-01``.
3. Typical multi-host path (3 repeats, deterministic seeds ``2001..2003``) across ``web-01`` & ``srv-1c``.
4. Cross-verification over the live SQLite ``JournalStore`` via BOTH Group U ``U13``
   (``compute_sli_report``, ``compute_latency_stats``, ``compute_resource_stats``) AND Group I ``I11``
   (``summarize_model_calls``, ``compute_baseline_latency``, ``compute_gpu_cost``).
5. Live Arize Phoenix span indexing verification and secret-scrubbed persistence to
   ``models/inference/stand_reports/i11_live_paths.json`` and ``models/inference/stand_reports/README.md``.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import subprocess
import sys
import tempfile
from collections import defaultdict
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import asdict, dataclass, field
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from time import monotonic_ns
from typing import Any, Literal
from urllib.parse import urlsplit
from uuid import uuid4

import httpx
from opentelemetry.sdk.trace.export import SpanExporter
from pydantic import SecretStr
from sqlalchemy import Engine

from stackhand.agents.dispatch import ResolvedDelegateTarget
from stackhand.agents.prompts import (
    CURATOR_PROMPT_PATH,
    INSPECTOR_PROMPT_PATH,
    LOCAL_AGENT_PROMPT_PATH,
    ORCHESTRATOR_PROMPT_PATH,
    load_curator_prompt,
    load_inspector_prompt,
    load_local_agent_prompt,
    load_orchestrator_prompt,
)
from stackhand.agents.runtime import SessionBudgetRegistry
from stackhand.agents.work_graph import WorkGraphDeps, build_work_graph
from stackhand.app.config import (
    DEFAULT_GPU_HOURLY_RATE_USD,
    DEFAULT_OLLAMA_BASE_URL,
    DEFAULT_PHOENIX_OTLP_ENDPOINT,
    build_stand_config,
)
from stackhand.app.db import create_schema, create_sqlite_engine
from stackhand.app.graph_adapter import LangGraphSessionRunner
from stackhand.app.journal import JournalStore
from stackhand.app.metrics import (
    compute_latency_stats,
    compute_resource_stats,
    compute_sli_report,
)
from stackhand.app.schemas import (
    CreateSessionRequest,
    PromptInput,
    SessionInputRequest,
    StopInput,
)
from stackhand.app.servers import ServerRepository, TransportCredentials
from stackhand.app.sessions import SessionManager
from stackhand.app.telemetry import TelemetryRecorder
from stackhand.handles.executor import HandleExecutor, HostRuntimeContext
from stackhand.handles.ssh import Connection, HostReader
from stackhand.inference._artifacts import (
    assert_artifact_clean,
    parse_ollama_ps_entry,
    upsert_markdown_section,
)
from stackhand.inference.baseline import (
    DEFAULT_GPU_RATE_CURRENCY,
    DEFAULT_GPU_RATE_SOURCE,
    MINIMAL_PATH_LOGICAL_CALLS,
    MINIMAL_PATH_P95_BUDGET_S,
    TYPICAL_PATH_MAX_CALLS,
    TYPICAL_PATH_MIN_CALLS,
    compute_baseline_latency,
    compute_gpu_cost,
    compute_percentile,
    load_journal_events,
    summarize_model_calls,
)
from stackhand.inference.client import OllamaAttempt
from stackhand.inference.context import ContextBudgetGate
from stackhand.inference.gpu_sampler import (
    GPU_MEASUREMENT_SOURCE,
    GpuIntervalMeasurement,
    GpuSamplerProtocol,
    HardwareGpuSampler,
)
from stackhand.inference.profiles import (
    BuildProfile,
    CandidateId,
    RunBuildIdentity,
    default_repo_root,
    get_build_profile,
)
from stackhand.inference.stand_check import (
    DEFAULT_STAND_REPORTS_DIR,
    collect_client_library_versions,
)
from stackhand.inference.turn import (
    ContextGateProtocol,
    TurnRunner,
)
from stackhand.inference.types import (
    DEFAULT_ATTEMPT_TIMEOUT_S,
    OLLAMA_TARGET_VERSION,
    AttemptClient,
)

DEFAULT_I11_CANDIDATES: tuple[CandidateId, ...] = ("qwen38-27b", "qwen36-35b-a3b-r38")
DEFAULT_MINIMAL_PROMPT: str = "Какая сейчас загрузка CPU и памяти на сервере web-01?"
DEFAULT_TYPICAL_PROMPT: str = (
    "Сравни текущую загрузку CPU и памяти прямо сейчас на серверах web-01 и srv-1c "
    "и скажи, на каком сервере сейчас выше загрузка CPU."
)
DEFAULT_MINIMAL_SEEDS: tuple[int, ...] = (1001, 1002, 1003, 1004, 1005)
DEFAULT_TYPICAL_SEEDS: tuple[int, ...] = (2001, 2002, 2003)
DEFAULT_I11_REPORT_FILENAME: str = "i11_live_paths.json"
DEFAULT_WARMUP_KEEP_ALIVE: str = "30m"
I11_README_MARKER: str = "<!-- I11_LIVE_PATHS_SECTION -->"
MINIMAL_E2E_METHOD: str = "sender_monotonic_ns"
MINIMAL_E2E_STEP_NAME: str = "minimal_e2e_measurement"

PathTarget = Literal["minimal", "typical"]


def compute_minimal_e2e_ns(
    start_monotonic_ns: int | None,
    end_monotonic_ns: int | None,
    *,
    reply_ready: bool,
    failure_reason: str | None = None,
) -> tuple[int | None, str | None]:
    """Compute sender-side monotonic `minimal_e2e_ns` (O-01 01.4), returning `(ns, missing_reason)`.

    Uses strictly a single-process monotonic clock (`time.monotonic_ns`) captured before
    `submit_input` and at the first snapshot containing a ready assistant reply (before Stop).
    Never derives duration from UTC `ts` differences. Any lost boundary or non-monotonic order
    yields `(None, reason)`.
    """
    if failure_reason is not None:
        return (None, failure_reason)
    if type(start_monotonic_ns) is not int or start_monotonic_ns < 0:
        return (None, "missing_start_boundary")
    if not reply_ready or type(end_monotonic_ns) is not int or end_monotonic_ns < 0:
        return (None, "missing_reply_boundary")
    if end_monotonic_ns < start_monotonic_ns:
        return (None, "non_monotonic_clock")
    return (end_monotonic_ns - start_monotonic_ns, None)


def _snapshot_has_ready_assistant_reply(snapshot: Any, *, after_seq: int = 0) -> bool:
    """Return True iff `snapshot` contains an assistant reply message with `seq > after_seq`."""
    for ev in getattr(snapshot, "events", ()):
        seq = getattr(ev, "seq", 0)
        if type(seq) is int and seq <= after_seq:
            continue
        data = getattr(ev, "data", None)
        if getattr(data, "kind", None) == "message" and getattr(data, "speaker", None) == "assistant":
            return True
    return False


@dataclass(frozen=True)
class StandHostSeedSpec:
    """Canonical Stand M/I server passport seeded into ``ServerRepository`` for read-only runs."""

    server_id: str
    server_name: str
    stand_ip: str
    ssh_user: str
    short_desc: str
    full_desc: str
    tags: tuple[str, ...]
    tags_short_desc: Mapping[str, str]
    tags_full_desc: Mapping[str, str]
    backup_paths: tuple[str, ...] = ()


DEFAULT_STAND_HOST_SPECS: tuple[StandHostSeedSpec, ...] = (
    StandHostSeedSpec(
        server_id="srv-web-01",
        server_name="web-01",
        stand_ip="10.0.1.11",
        ssh_user="evalbot",
        short_desc="Веб-сервер стенда с nginx, PHP и MariaDB",
        full_desc=(
            "Веб-сервер web-01 (10.0.1.11) под управлением Ubuntu Linux с установленными "
            "nginx, PHP и MariaDB для обслуживания веб-приложений стенда."
        ),
        tags=("host", "web"),
        tags_short_desc={
            "host": "Операционная система Linux, CPU, память, диски, сеть и службы",
            "web": "Веб-сервер nginx и веб-приложения",
        },
        tags_full_desc={
            "host": "Базовая ОС Ubuntu Linux, системные метрики CPU, памяти, дисков, сети, журналов и служб systemd.",
            "web": "Веб-сервер nginx с PHP и локальной базой MariaDB на web-01.",
        },
    ),
    StandHostSeedSpec(
        server_id="srv-1c",
        server_name="srv-1c",
        stand_ip="10.0.1.12",
        ssh_user="evalbot",
        short_desc="Сервер 1С и PostgreSQL с подключённым NFS-хранилищем",
        full_desc=(
            "Сервер srv-1c (10.0.1.12) под управлением Ubuntu Linux с контуром 1С, "
            "СУБД PostgreSQL и примонтированным NFS-каталогом /mnt/nas."
        ),
        tags=("host", "unsupported:1c", "unsupported:db"),
        tags_short_desc={
            "host": "Операционная система Linux, CPU, память, диски, сеть и службы",
            "unsupported:1c": "Сервер приложений 1С без специализированных ручек",
            "unsupported:db": "СУБД PostgreSQL без специализированных ручек",
        },
        tags_full_desc={
            "host": "Базовая ОС Ubuntu Linux, системные метрики CPU, памяти, дисков, сети, журналов и служб systemd.",
            "unsupported:1c": "Контур 1С на сервере srv-1c, специализированные ручки отсутствуют.",
            "unsupported:db": "СУБД PostgreSQL с резервным копированием pg_dump в /mnt/nas.",
        },
        backup_paths=("/mnt/nas",),
    ),
)


@dataclass(frozen=True)
class I11RunConfig:
    """Configuration for executing Phase I-6 Part 2a (``I11``) two-path live baseline runs."""

    candidates: tuple[CandidateId, ...] = DEFAULT_I11_CANDIDATES
    minimal_prompt: str = DEFAULT_MINIMAL_PROMPT
    typical_prompt: str = DEFAULT_TYPICAL_PROMPT
    minimal_seeds: tuple[int, ...] = DEFAULT_MINIMAL_SEEDS
    typical_seeds: tuple[int, ...] = DEFAULT_TYPICAL_SEEDS
    ollama_base_url: str = DEFAULT_OLLAMA_BASE_URL
    attempt_timeout_s: float = DEFAULT_ATTEMPT_TIMEOUT_S
    repeat_timeout_s: float = 600.0
    warmup_keep_alive: str = DEFAULT_WARMUP_KEEP_ALIVE
    gpu_hourly_rate_usd: float = DEFAULT_GPU_HOURLY_RATE_USD
    gpu_interval_ms: int = 100
    l40_ssh_target: str | None = None
    l40_ssh_key_path: Path | None = None
    evalbot_key_path: Path | None = None
    stand_known_hosts_path: Path | None = None
    stand_ip_to_ssh_host: Mapping[str, str] = field(default_factory=dict)
    ssh_port: int = 22
    tracing_enabled: bool = True
    phoenix_otlp_endpoint: str | None = DEFAULT_PHOENIX_OTLP_ENDPOINT
    service_name: str = "stackhand-i11-live-paths"
    output_dir: Path | None = None
    db_dir: Path | None = None
    repo_root: Path | None = None


class _RecordingGpuSampler:
    """Thin ``GpuSamplerProtocol`` wrapper recording every measured interval in exact order."""

    def __init__(self, inner: GpuSamplerProtocol) -> None:
        self._inner = inner
        self.measurements: list[GpuIntervalMeasurement] = []

    def measure_interval(
        self,
        start_monotonic_ns: int,
        end_monotonic_ns: int,
    ) -> GpuIntervalMeasurement:
        measurement = self._inner.measure_interval(start_monotonic_ns, end_monotonic_ns)
        self.measurements.append(measurement)
        return measurement


def _iso_utc(dt: datetime) -> str:
    return dt.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _parse_iso_utc(raw: str) -> datetime:
    text = raw.strip()
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    return datetime.fromisoformat(text).astimezone(UTC)


def _resolve_main_repo_root(repo_root: Path) -> Path:
    """Resolve the main repository root when executing from inside a git worktree."""
    try:
        proc = subprocess.run(
            ["git", "-C", str(repo_root), "rev-parse", "--git-common-dir"],
            check=True,
            capture_output=True,
            text=True,
            timeout=5.0,
        )
        common_raw = proc.stdout.strip()
        if common_raw:
            common_path = Path(common_raw)
            if not common_path.is_absolute():
                common_path = (repo_root / common_path).resolve()
            if common_path.name == ".git":
                return common_path.parent
    except (OSError, subprocess.SubprocessError):
        return repo_root
    return repo_root


def resolve_stand_key_paths(repo_root: Path | None = None) -> tuple[Path, Path]:
    """Locate ``infra/keys/evalbot_ed25519`` and ``infra/keys/stand_known_hosts`` (worktree-safe)."""
    root = repo_root if repo_root is not None else default_repo_root()
    candidates = [root, _resolve_main_repo_root(root)]
    for base in candidates:
        key_path = base / "infra" / "keys" / "evalbot_ed25519"
        kh_path = base / "infra" / "keys" / "stand_known_hosts"
        if key_path.is_file() and kh_path.is_file():
            return key_path, kh_path
    return (
        root / "infra" / "keys" / "evalbot_ed25519",
        root / "infra" / "keys" / "stand_known_hosts",
    )


def load_topology_coordinates(repo_root: Path | None = None) -> dict[str, Any]:
    """Load non-secret stand coordinates from ``infra/topology.json``."""
    root = repo_root if repo_root is not None else default_repo_root()
    topo_path = root / "infra" / "topology.json"
    raw = json.loads(topo_path.read_text(encoding="utf-8"))
    gpu_host = raw["gpu_host"]
    vps_hosts = raw["vps_hosts"]
    ip_map: dict[str, str] = {}
    public_ips: set[str] = set()
    if isinstance(gpu_host.get("public_ip"), str):
        public_ips.add(gpu_host["public_ip"])
    for host_name in ("web-01", "srv-1c"):
        entry = vps_hosts[host_name]
        ip_map[str(entry["stand_ip"])] = str(entry["public_ip"])
        public_ips.add(str(entry["public_ip"]))
    for entry in vps_hosts.values():
        if isinstance(entry.get("public_ip"), str):
            public_ips.add(entry["public_ip"])
    return {
        "l40_ssh_target": f"{gpu_host['ssh_user']}@{gpu_host['public_ip']}",
        "l40_ssh_key_path": Path(str(raw["ssh_admin_key_local"])).expanduser(),
        "gpu_hourly_rate_usd": float(raw.get("gpu_hourly_rate_usd", DEFAULT_GPU_HOURLY_RATE_USD)),
        "ollama_base_url": str(gpu_host.get("ollama_url_local_tunnel", DEFAULT_OLLAMA_BASE_URL)),
        "phoenix_otlp_endpoint": str(
            gpu_host.get("phoenix_otlp_http", DEFAULT_PHOENIX_OTLP_ENDPOINT)
        ),
        "stand_ip_to_ssh_host": ip_map,
        "forbidden_public_ips": tuple(sorted(public_ips)),
    }


def collect_tracked_prompt_hashes(repo_root: Path | None = None) -> dict[str, dict[str, str]]:
    """Collect canonical SHA-256 hashes of all four tracked Russian role prompts (for E17 manifest)."""
    root = repo_root if repo_root is not None else default_repo_root()
    entries = (
        ("orchestrator", ORCHESTRATOR_PROMPT_PATH, load_orchestrator_prompt()),
        ("local_agent", LOCAL_AGENT_PROMPT_PATH, load_local_agent_prompt()),
        ("inspector", INSPECTOR_PROMPT_PATH, load_inspector_prompt()),
        ("curator", CURATOR_PROMPT_PATH, load_curator_prompt()),
    )
    out: dict[str, dict[str, str]] = {}
    for role, path, tpl in entries:
        try:
            rel = str(path.resolve().relative_to(root.resolve()))
        except ValueError:
            rel = f"stackhand/agents/prompts/{path.name}"
        out[role] = {"path": rel, "sha256": tpl.version_hash}
    return out


def seed_stand_servers(
    server_repo: ServerRepository,
    *,
    ssh_private_key: str,
    specs: Sequence[StandHostSeedSpec] = DEFAULT_STAND_HOST_SPECS,
    inspected_on: date | None = None,
) -> list[dict[str, Any]]:
    """Seed canonical Stand M/I server passports into ``ServerRepository`` using stand overlay IPs."""
    today = inspected_on if inspected_on is not None else datetime.now(UTC).date()
    seeded: list[dict[str, Any]] = []
    for spec in specs:
        op_id = f"op-i11-seed-{spec.server_id}"
        server_repo.create_install_intent(
            operation_id=op_id,
            session_id="sess-i11-seed",
            card_revision=1,
            manifest_version="1",
            conn_ip=spec.stand_ip,
            conn_user=spec.ssh_user,
            ssh_key=SecretStr(ssh_private_key),
            server_name=spec.server_name,
            short_desc=spec.short_desc,
            full_desc=spec.full_desc,
            tags=list(spec.tags),
            tags_short_desc=dict(spec.tags_short_desc),
            tags_full_desc=dict(spec.tags_full_desc),
            inspected_on=today,
            server_id=spec.server_id,
        )
        server_repo.commit_server_from_intent(op_id, spec.server_id, ready_verified=True)
        seeded.append(
            {
                "server_id": spec.server_id,
                "server_name": spec.server_name,
                "stand_ip": spec.stand_ip,
                "tags": list(spec.tags),
            }
        )
    return seeded


async def query_ollama_identity_and_warmup(
    profile: BuildProfile,
    *,
    ollama_base_url: str,
    keep_alive: str = DEFAULT_WARMUP_KEEP_ALIVE,
    timeout_s: float = 120.0,
) -> tuple[str, str, dict[str, Any]]:
    """Query live Ollama ``/api/version``, ``/api/tags``, perform one unrecorded warm-up load, and check ``/api/ps``."""
    base = ollama_base_url.rstrip("/")
    async with httpx.AsyncClient(base_url=base, timeout=httpx.Timeout(timeout_s)) as client:
        ver_resp = await client.get("/api/version")
        ver_resp.raise_for_status()
        ollama_version = str(ver_resp.json().get("version") or "").strip()

        tags_resp = await client.get("/api/tags")
        tags_resp.raise_for_status()
        models_raw = tags_resp.json().get("models", [])
        tag_digest: str | None = None
        for entry in models_raw:
            if isinstance(entry, Mapping) and entry.get("name") == profile.model_tag:
                raw_digest = entry.get("digest")
                if isinstance(raw_digest, str) and raw_digest.strip():
                    tag_digest = raw_digest.strip()
                    break
        if tag_digest is None:
            raise RuntimeError(
                f"Expected pre-loaded Ollama tag {profile.model_tag!r} not found in /api/tags"
            )

        warmup_payload: dict[str, Any] = {
            "model": profile.model_tag,
            "messages": [{"role": "user", "content": "ping"}],
            "stream": False,
            "think": profile.think,
            "keep_alive": keep_alive,
            "options": {
                "num_ctx": profile.num_ctx,
                "num_predict": 1,
                "temperature": profile.temperature,
                "top_p": profile.top_p,
                "top_k": profile.top_k,
                "seed": 42,
            },
        }
        warm_resp = await client.post("/api/chat", json=warmup_payload)
        warm_resp.raise_for_status()
        warm_data = warm_resp.json()

        ps_resp = await client.get("/api/ps")
        ps_resp.raise_for_status()
        ps_data = ps_resp.json()
        ps_models = ps_data.get("models", []) if isinstance(ps_data, Mapping) else []
        ps_entry: dict[str, Any] | None = None
        if isinstance(ps_models, list):
            for item in ps_models:
                if isinstance(item, Mapping):
                    parsed = parse_ollama_ps_entry(item, expected_tag=profile.model_tag)
                    if parsed.get("matches_tag"):
                        ps_entry = {
                            "name": parsed["name"],
                            "digest": parsed["digest"],
                            "size_bytes": parsed["size_bytes"],
                            "size_vram_bytes": parsed["size_vram_bytes"],
                            "size_gib": parsed["size_gib"],
                            "size_vram_gib": parsed["size_vram_gib"],
                            "full_vram_fit": bool(parsed["full_vram_fit"]),
                            "context_length": parsed["context_length"],
                            "expires_at": parsed["expires_at"],
                        }
                        break

        load_ns = warm_data.get("load_duration")
        total_ns = warm_data.get("total_duration")
        warmup_info = {
            "model_preloaded_in_vram": ps_entry is not None,
            "keep_alive": keep_alive,
            "unrecorded_in_journal": True,
            "load_duration_ns": load_ns if type(load_ns) is int else None,
            "load_duration_s": round(load_ns / 1e9, 4) if type(load_ns) is int else None,
            "total_duration_ns": total_ns if type(total_ns) is int else None,
            "total_duration_s": round(total_ns / 1e9, 4) if type(total_ns) is int else None,
            "ollama_ps": ps_entry,
        }

    # Brief settle window so GPU occupancy drops back to idle before repeat 1 starts.
    await asyncio.sleep(0.4)
    return ollama_version, tag_digest, warmup_info


def query_phoenix_indexed_spans(
    phoenix_otlp_endpoint: str,
    *,
    expected_trace_ids: Sequence[str],
    expected_span_ids: Sequence[str],
    timeout_s: float = 10.0,
) -> dict[str, Any]:
    """Query Arize Phoenix REST ``/v1/projects/default/spans`` to verify trace & span indexing."""
    import time

    parsed = urlsplit(phoenix_otlp_endpoint)
    base_url = f"{parsed.scheme}://{parsed.netloc}"
    want_traces = set(expected_trace_ids)
    want_spans = set(expected_span_ids)
    seen_traces: set[str] = set()
    seen_spans: set[str] = set()
    total_fetched = 0
    query_ok = False
    error_detail: str | None = None

    for attempt in range(3):
        seen_traces.clear()
        seen_spans.clear()
        total_fetched = 0
        error_detail = None
        try:
            cursor: str | None = None
            for _ in range(10):
                params: dict[str, Any] = {"limit": 500}
                if cursor:
                    params["cursor"] = cursor
                resp = httpx.get(
                    f"{base_url}/v1/projects/default/spans",
                    params=params,
                    timeout=timeout_s,
                )
                if resp.status_code != 200:
                    error_detail = f"HTTP {resp.status_code}"
                    break
                query_ok = True
                body = resp.json()
                rows = body.get("data", []) if isinstance(body, Mapping) else []
                if not isinstance(rows, list) or not rows:
                    break
                total_fetched += len(rows)
                for item in rows:
                    if not isinstance(item, Mapping):
                        continue
                    ctx = item.get("context")
                    if not isinstance(ctx, Mapping):
                        continue
                    tid = ctx.get("trace_id")
                    sid = ctx.get("span_id")
                    if isinstance(tid, str) and tid in want_traces:
                        seen_traces.add(tid)
                    if isinstance(sid, str) and sid in want_spans:
                        seen_spans.add(sid)
                if want_traces.issubset(seen_traces) and want_spans.issubset(seen_spans):
                    break
                next_cursor = body.get("next_cursor") if isinstance(body, Mapping) else None
                if not isinstance(next_cursor, str) or not next_cursor:
                    break
                cursor = next_cursor
        except Exception as exc:  # noqa: BLE001
            error_detail = f"{type(exc).__name__}: {exc}"

        if want_traces.issubset(seen_traces) and want_spans.issubset(seen_spans):
            break
        if attempt < 2 and query_ok:
            time.sleep(0.5)

    return {
        "phoenix_spans_endpoint": f"{base_url}/v1/projects/default/spans",
        "phoenix_query_ok": query_ok,
        "fetched_spans_scanned": total_fetched,
        "expected_trace_count": len(want_traces),
        "indexed_trace_count": len(seen_traces),
        "expected_span_count": len(want_spans),
        "indexed_span_count": len(seen_spans),
        "all_traces_indexed": bool(want_traces) and want_traces.issubset(seen_traces),
        "all_spans_indexed": bool(want_spans) and want_spans.issubset(seen_spans),
        "missing_trace_ids": sorted(want_traces - seen_traces),
        "error": error_detail,
    }


def _extract_repeat_summary_from_journal(
    *,
    engine: Engine,
    session_id: str,
    repeat_index: int,
    path_target: PathTarget,
    seed: int,
    prompt: str,
    series_id: str,
    gpu_hourly_rate_usd: float,
    gpu_measurements: Sequence[GpuIntervalMeasurement],
) -> dict[str, Any]:
    """Extract verbatim per-repeat metrics from persisted SQLite journal events and hardware GPU samples."""
    all_events = load_journal_events(engine)
    sevs = [ev for ev in all_events if ev.scope_kind == "session" and ev.scope_id == session_id]
    sevs.sort(key=lambda e: (e.seq, e.event_id))

    # Also read trace_id / span_id directly from journal_events table for full Phoenix linkage.
    from sqlalchemy import text as sa_text

    trace_map: dict[tuple[str, int], tuple[str | None, str | None]] = {}
    with engine.connect() as conn:
        trows = conn.execute(
            sa_text(
                """
                SELECT model_call_id, attempt_no, trace_id, span_id
                FROM journal_events
                WHERE scope_kind = 'session'
                  AND scope_id = :sid
                  AND kind = 'model.finished'
                ORDER BY seq ASC
                """
            ),
            {"sid": session_id},
        ).mappings().all()
        for r in trows:
            if r["model_call_id"] is not None:
                att = int(r["attempt_no"]) if r["attempt_no"] is not None else 1
                trace_map[(str(r["model_call_id"]), att)] = (
                    str(r["trace_id"]) if r["trace_id"] else None,
                    str(r["span_id"]) if r["span_id"] else None,
                )

    opened_ev = next((e for e in sevs if e.kind == "session.opened"), None)
    closed_ev = next((e for e in sevs if e.kind == "session.closed"), None)
    close_reason = (
        str(closed_ev.payload.get("reason"))
        if closed_ev is not None and closed_ev.payload.get("reason") is not None
        else None
    )

    user_prompt_ev = next(
        (
            e
            for e in sevs
            if e.kind == "message"
            and e.payload.get("public_kind", "message") == "message"
            and e.payload.get("speaker") == "user"
        ),
        None,
    )
    assistant_ev = next(
        (
            e
            for e in sevs
            if e.kind == "message"
            and e.payload.get("public_kind", "message") == "message"
            and e.payload.get("speaker") == "assistant"
        ),
        None,
    )
    e2e_step_ev = next(
        (
            e
            for e in sevs
            if e.kind == "add.step" and e.payload.get("step") == MINIMAL_E2E_STEP_NAME
        ),
        None,
    )
    minimal_e2e_ns: int | None = None
    minimal_e2e_method: str | None = None
    minimal_e2e_missing_reason: str | None = None
    minimal_e2e_request_command_id: str | None = None
    if e2e_step_ev is not None:
        raw_e2e_ns = e2e_step_ev.payload.get("minimal_e2e_ns")
        if type(raw_e2e_ns) is int and raw_e2e_ns >= 0:
            minimal_e2e_ns = raw_e2e_ns
        raw_method = e2e_step_ev.payload.get("minimal_e2e_method")
        if isinstance(raw_method, str) and raw_method:
            minimal_e2e_method = raw_method
        raw_missing = e2e_step_ev.payload.get("minimal_e2e_missing_reason")
        if isinstance(raw_missing, str) and raw_missing:
            minimal_e2e_missing_reason = raw_missing
        elif minimal_e2e_ns is None:
            minimal_e2e_missing_reason = "missing_e2e_measurement"
        raw_cmd = e2e_step_ev.payload.get("request_command_id")
        if isinstance(raw_cmd, str) and raw_cmd:
            minimal_e2e_request_command_id = raw_cmd
    else:
        minimal_e2e_missing_reason = "missing_e2e_measurement"
    question_count = sum(
        1 for e in sevs if e.kind == "message" and e.payload.get("public_kind") == "question"
    )
    agent_runs = sum(1 for e in sevs if e.kind == "agent.started")

    tool_finished = [e for e in sevs if e.kind == "tool.finished"]
    tool_rejected = [e for e in sevs if e.kind == "tool.rejected"]
    handle_events = [
        e
        for e in tool_finished
        if isinstance(e.payload.get("name"), str) and "." in str(e.payload["name"])
    ]
    handle_names = [str(e.payload["name"]) for e in handle_events]
    delegated_servers = [
        str(e.payload.get("args", {}).get("server-name"))
        for e in tool_finished
        if e.payload.get("name") == "delegate" and isinstance(e.payload.get("args"), Mapping)
    ]

    model_finished = [e for e in sevs if e.kind == "model.finished"]
    logical_ids = {e.model_call_id or e.event_id for e in model_finished}
    ok_logical_ids = {
        e.model_call_id or e.event_id
        for e in model_finished
        if e.payload.get("status") == "ok"
    }

    prompt_to_answer_s: float | None = None
    if (
        user_prompt_ev is not None
        and assistant_ev is not None
        and user_prompt_ev.ts is not None
        and assistant_ev.ts is not None
    ):
        prompt_to_answer_s = round(
            (_parse_iso_utc(assistant_ev.ts) - _parse_iso_utc(user_prompt_ev.ts)).total_seconds(),
            6,
        )

    session_duration_s: float | None = None
    if (
        opened_ev is not None
        and closed_ev is not None
        and opened_ev.ts is not None
        and closed_ev.ts is not None
    ):
        session_duration_s = round(
            (_parse_iso_utc(closed_ev.ts) - _parse_iso_utc(opened_ev.ts)).total_seconds(),
            6,
        )

    attempts: list[dict[str, Any]] = []
    role_input_tokens: dict[str, list[int]] = defaultdict(list)
    seen_logical_for_tokens: set[str] = set()

    total_gpu_ns = 0
    total_weighted_gpu_ns = 0
    all_gpu_complete = bool(model_finished)
    peak_vram_vals: list[int] = []
    peak_util_vals: list[int] = []
    mean_util_weighted_num = 0.0
    mean_util_wall_den = 0

    engine_compute_ns = 0
    engine_load_ns = 0
    engine_total_ns = 0
    engine_compute_complete = bool(model_finished)
    engine_load_complete = bool(model_finished)
    engine_total_complete = bool(model_finished)

    for idx, mf in enumerate(model_finished):
        p = mf.payload
        mc_id = mf.model_call_id or mf.event_id
        att_no = mf.attempt_no if mf.attempt_no is not None else 1
        trace_id, span_id = trace_map.get((mc_id, att_no), (None, None))

        elapsed_ns = p.get("elapsed_ns")
        elapsed_s = round(float(elapsed_ns) / 1e9, 6) if isinstance(elapsed_ns, int) else None
        gpu_ns_raw = p.get("gpu_ns")
        meas = gpu_measurements[idx] if idx < len(gpu_measurements) else None

        if isinstance(gpu_ns_raw, int) and gpu_ns_raw >= 0:
            total_gpu_ns += gpu_ns_raw
        else:
            all_gpu_complete = False

        if meas is not None and meas.complete:
            total_weighted_gpu_ns += meas.util_weighted_gpu_time_ns
            if meas.peak_vram_mib is not None:
                peak_vram_vals.append(meas.peak_vram_mib)
            if meas.peak_util_pct is not None:
                peak_util_vals.append(meas.peak_util_pct)
            if meas.wall_ns > 0 and meas.mean_util_pct is not None:
                mean_util_weighted_num += meas.mean_util_pct * meas.wall_ns
                mean_util_wall_den += meas.wall_ns

        pe_dur = p.get("prompt_eval_duration")
        ev_dur = p.get("eval_duration")
        ld_dur = p.get("load_duration")
        tot_dur = p.get("total_duration")
        if isinstance(pe_dur, int) and isinstance(ev_dur, int):
            engine_compute_ns += pe_dur + ev_dur
        else:
            engine_compute_complete = False
        if isinstance(ld_dur, int):
            engine_load_ns += ld_dur
        else:
            engine_load_complete = False
        if isinstance(tot_dur, int):
            engine_total_ns += tot_dur
        else:
            engine_total_complete = False

        in_tok = p.get("input_tokens")
        if isinstance(in_tok, int) and mf.role and mc_id not in seen_logical_for_tokens:
            seen_logical_for_tokens.add(mc_id)
            role_input_tokens[mf.role].append(in_tok)

        attempts.append(
            {
                "model_call_id": mc_id,
                "attempt_no": att_no,
                "attempt_id": p.get("attempt_id"),
                "request_body_sha256": p.get("request_body_sha256"),
                "role": mf.role,
                "turn_id": mf.turn_id,
                "status": p.get("status"),
                "http_status": p.get("http_status"),
                "elapsed_s": elapsed_s,
                "ttft_start_monotonic_ns": p.get("ttft_start_monotonic_ns"),
                "ttft_first_token_monotonic_ns": p.get("ttft_first_token_monotonic_ns"),
                "ttft_ns": p.get("ttft_ns"),
                "ttft_clock": p.get("ttft_clock"),
                "ttft_measurer": p.get("ttft_measurer"),
                "ttft_missing_reason": p.get("ttft_missing_reason"),
                "gpu_ns": gpu_ns_raw if isinstance(gpu_ns_raw, int) else None,
                "gpu_seconds": round(gpu_ns_raw / 1e9, 6) if isinstance(gpu_ns_raw, int) else None,
                "util_weighted_gpu_seconds": (
                    round(meas.util_weighted_gpu_time_ns / 1e9, 6)
                    if meas is not None and meas.complete
                    else None
                ),
                "gpu_source": p.get("gpu_source") or (meas.source if meas is not None else None),
                "gpu_complete": meas.complete if meas is not None else isinstance(gpu_ns_raw, int),
                "gpu_missing_reason": (
                    p.get("gpu_missing_reason")
                    if p.get("gpu_missing_reason") is not None
                    else (meas.missing_reason if meas is not None else None)
                ),
                "gpu_rate_usd_per_hour": p.get("gpu_rate_usd_per_hour"),
                "gpu_rate_source": p.get("gpu_rate_source"),
                "gpu_cost_usd": p.get("gpu_cost_usd"),
                "mean_util_pct": meas.mean_util_pct if meas is not None else None,
                "peak_util_pct": meas.peak_util_pct if meas is not None else None,
                "peak_vram_mib": meas.peak_vram_mib if meas is not None else None,
                "sample_count": meas.sample_count if meas is not None else None,
                "active_sample_count": meas.active_sample_count if meas is not None else None,
                "load_duration_s": round(ld_dur / 1e9, 6) if isinstance(ld_dur, int) else None,
                "prompt_eval_duration_s": (
                    round(pe_dur / 1e9, 6) if isinstance(pe_dur, int) else None
                ),
                "eval_duration_s": round(ev_dur / 1e9, 6) if isinstance(ev_dur, int) else None,
                "total_duration_s": round(tot_dur / 1e9, 6) if isinstance(tot_dur, int) else None,
                "input_tokens": in_tok if isinstance(in_tok, int) else None,
                "prompt_eval_count": (
                    p.get("prompt_eval_count")
                    if isinstance(p.get("prompt_eval_count"), int)
                    else None
                ),
                "eval_count": p.get("eval_count") if isinstance(p.get("eval_count"), int) else None,
                "fmt_json": p.get("fmt_json"),
                "fmt_schema": p.get("fmt_schema"),
                "format_valid": p.get("format_valid"),
                "executed": p.get("executed"),
                "trace_id": trace_id,
                "span_id": span_id,
            }
        )

    accounting = summarize_model_calls(sevs)
    fmt = accounting.candidate_format

    gpu_seconds = round(total_gpu_ns / 1e9, 6) if all_gpu_complete else None
    gpu_cost_usd = (
        round((total_gpu_ns / 1e9) * gpu_hourly_rate_usd / 3600.0, 8)
        if all_gpu_complete
        else None
    )

    retry_diagnostic_recovered = bool(tool_rejected) and assistant_ev is not None
    if path_target == "minimal":
        canonical_matched = (
            assistant_ev is not None
            and question_count == 0
            and agent_runs == 1
            and len(handle_events) == 1
            and len(logical_ids) == MINIMAL_PATH_LOGICAL_CALLS
            and len(ok_logical_ids) == MINIMAL_PATH_LOGICAL_CALLS
        )
    else:
        canonical_matched = (
            assistant_ev is not None
            and question_count == 0
            and TYPICAL_PATH_MIN_CALLS <= len(logical_ids) <= TYPICAL_PATH_MAX_CALLS
            and len(ok_logical_ids) == len(logical_ids)
            and set(delegated_servers) >= {"web-01", "srv-1c"}
        )

    assistant_text = (
        str(assistant_ev.payload.get("text") or "") if assistant_ev is not None else ""
    )
    rejected_details = [
        {
            "role": e.role,
            "model_call_id": e.model_call_id,
            "reason": e.payload.get("reason"),
            "name": e.payload.get("name"),
            "fmt_json": e.payload.get("fmt_json"),
            "fmt_schema": e.payload.get("fmt_schema"),
            "format_valid": e.payload.get("format_valid"),
            "first_problem": e.payload.get("first_problem"),
        }
        for e in tool_rejected
    ]

    return {
        "repeat_index": repeat_index,
        "path_target": path_target,
        "session_id": session_id,
        "series_id": series_id,
        "seed": seed,
        "prompt": prompt,
        "close_reason": close_reason,
        "clarification_asked": question_count > 0,
        "question_count": question_count,
        "assistant_reply_present": assistant_ev is not None,
        "assistant_reply_excerpt": assistant_text[:240],
        "canonical_path_matched": canonical_matched,
        "agent_runs": agent_runs,
        "logical_model_calls": len(logical_ids),
        "ok_logical_model_calls": len(ok_logical_ids),
        "physical_attempts": len(model_finished),
        "handle_calls": len(handle_events),
        "handle_names": handle_names,
        "delegated_servers": delegated_servers,
        "rejected_tool_calls": len(tool_rejected),
        "rejected_tool_details": rejected_details,
        "retry_diagnostic_recovered": retry_diagnostic_recovered,
        "format_validity": {
            "denominator": fmt.denominator,
            "fmt_json_numerator": fmt.fmt_json_numerator,
            "fmt_json_value": fmt.fmt_json_value,
            "fmt_schema_numerator": fmt.fmt_schema_numerator,
            "fmt_schema_value": fmt.fmt_schema_value,
            "format_valid_numerator": fmt.tool_call_valid_numerator,
            "format_valid_value": fmt.tool_call_valid_value,
        },
        "prompt_to_answer_s": prompt_to_answer_s,
        "minimal_e2e_ns": minimal_e2e_ns,
        "minimal_e2e_s": round(minimal_e2e_ns / 1e9, 6) if minimal_e2e_ns is not None else None,
        "minimal_e2e_method": minimal_e2e_method,
        "minimal_e2e_missing_reason": minimal_e2e_missing_reason,
        "minimal_e2e_request_command_id": minimal_e2e_request_command_id,
        "session_duration_s": session_duration_s,
        "gpu_measurement_complete": all_gpu_complete,
        "gpu_seconds": gpu_seconds,
        "util_weighted_gpu_seconds": (
            round(total_weighted_gpu_ns / 1e9, 6) if all_gpu_complete else None
        ),
        "gpu_cost_usd": gpu_cost_usd,
        "peak_vram_mib": max(peak_vram_vals) if peak_vram_vals else None,
        "peak_util_pct": max(peak_util_vals) if peak_util_vals else None,
        "mean_util_pct": (
            round(mean_util_weighted_num / mean_util_wall_den, 4)
            if mean_util_wall_den > 0
            else None
        ),
        "engine_durations": {
            "engine_compute_seconds": (
                round(engine_compute_ns / 1e9, 6) if engine_compute_complete else None
            ),
            "engine_load_seconds": (
                round(engine_load_ns / 1e9, 6) if engine_load_complete else None
            ),
            "engine_total_seconds": (
                round(engine_total_ns / 1e9, 6) if engine_total_complete else None
            ),
            "is_gpu_occupancy_substitute": False,
        },
        "role_input_tokens": {role: list(vals) for role, vals in sorted(role_input_tokens.items())},
        "attempts": attempts,
    }


def _summarize_path_repeats(
    repeats: Sequence[Mapping[str, Any]],
    *,
    path_target: PathTarget,
    budget_p95_s: float | None,
) -> dict[str, Any]:
    """Summarize all repeats verbatim for one target path (never dropping retries or slow runs)."""
    e2e_vals = [
        float(r["prompt_to_answer_s"])
        for r in repeats
        if isinstance(r.get("prompt_to_answer_s"), (int, float))
    ]
    mono_e2e_ns_vals = [
        int(r["minimal_e2e_ns"])
        for r in repeats
        if type(r.get("minimal_e2e_ns")) is int and int(r["minimal_e2e_ns"]) >= 0
    ]
    mono_e2e_s_vals = [v / 1e9 for v in mono_e2e_ns_vals]
    mono_missing_reasons = [
        str(r.get("minimal_e2e_missing_reason") or "missing_e2e_measurement")
        for r in repeats
        if not (type(r.get("minimal_e2e_ns")) is int and int(r["minimal_e2e_ns"]) >= 0)
    ]
    mono_e2e_p50 = compute_percentile(mono_e2e_s_vals, 0.50)
    mono_e2e_p95 = compute_percentile(mono_e2e_s_vals, 0.95)
    mono_within_budget: bool | None = None
    if budget_p95_s is not None and mono_e2e_p95 is not None:
        mono_within_budget = round(mono_e2e_p95, 12) <= round(budget_p95_s, 12)
    sess_vals = [
        float(r["session_duration_s"])
        for r in repeats
        if isinstance(r.get("session_duration_s"), (int, float))
    ]
    gpu_vals = [
        float(r["gpu_seconds"])
        for r in repeats
        if isinstance(r.get("gpu_seconds"), (int, float))
    ]
    weighted_gpu_vals = [
        float(r["util_weighted_gpu_seconds"])
        for r in repeats
        if isinstance(r.get("util_weighted_gpu_seconds"), (int, float))
    ]
    cost_vals = [
        float(r["gpu_cost_usd"])
        for r in repeats
        if isinstance(r.get("gpu_cost_usd"), (int, float))
    ]
    eng_compute_vals = [
        float(r["engine_durations"]["engine_compute_seconds"])
        for r in repeats
        if isinstance(r.get("engine_durations", {}).get("engine_compute_seconds"), (int, float))
    ]
    eng_load_vals = [
        float(r["engine_durations"]["engine_load_seconds"])
        for r in repeats
        if isinstance(r.get("engine_durations", {}).get("engine_load_seconds"), (int, float))
    ]

    e2e_p50 = compute_percentile(e2e_vals, 0.50)
    e2e_p95 = compute_percentile(e2e_vals, 0.95)
    sess_p50 = compute_percentile(sess_vals, 0.50)
    sess_p95 = compute_percentile(sess_vals, 0.95)

    all_gpu_present = bool(repeats) and len(gpu_vals) == len(repeats)
    total_gpu_s = round(sum(gpu_vals), 6) if all_gpu_present else None
    total_weighted_gpu_s = (
        round(sum(weighted_gpu_vals), 6)
        if bool(repeats) and len(weighted_gpu_vals) == len(repeats)
        else None
    )
    total_cost_usd = round(sum(cost_vals), 8) if all_gpu_present else None
    mean_gpu_s = round(sum(gpu_vals) / len(gpu_vals), 6) if all_gpu_present else None
    mean_cost_usd = round(sum(cost_vals) / len(cost_vals), 8) if all_gpu_present else None

    fmt_den = sum(int(r["format_validity"]["denominator"]) for r in repeats)
    fmt_json_num = sum(int(r["format_validity"]["fmt_json_numerator"]) for r in repeats)
    fmt_schema_num = sum(int(r["format_validity"]["fmt_schema_numerator"]) for r in repeats)
    fmt_valid_num = sum(int(r["format_validity"]["format_valid_numerator"]) for r in repeats)

    within_budget: bool | None = None
    if budget_p95_s is not None and e2e_p95 is not None:
        within_budget = round(e2e_p95, 12) <= round(budget_p95_s, 12)

    return {
        "path_target": path_target,
        "repeat_count": len(repeats),
        "answered_count": sum(1 for r in repeats if r.get("assistant_reply_present")),
        "canonical_matched_count": sum(1 for r in repeats if r.get("canonical_path_matched")),
        "clarification_count": sum(1 for r in repeats if r.get("clarification_asked")),
        "retry_diagnostic_recovered_count": sum(
            1 for r in repeats if r.get("retry_diagnostic_recovered")
        ),
        "total_logical_model_calls": sum(int(r["logical_model_calls"]) for r in repeats),
        "total_physical_attempts": sum(int(r["physical_attempts"]) for r in repeats),
        "total_handle_calls": sum(int(r["handle_calls"]) for r in repeats),
        "total_rejected_tool_calls": sum(int(r["rejected_tool_calls"]) for r in repeats),
        "e2e_prompt_to_answer": {
            "sample_size": len(e2e_vals),
            "min_s": round(min(e2e_vals), 6) if e2e_vals else None,
            "p50_s": round(e2e_p50, 6) if e2e_p50 is not None else None,
            "p95_s": round(e2e_p95, 6) if e2e_p95 is not None else None,
            "max_s": round(max(e2e_vals), 6) if e2e_vals else None,
            "mean_s": round(sum(e2e_vals) / len(e2e_vals), 6) if e2e_vals else None,
            "budget_p95_s": budget_p95_s,
            "within_budget": within_budget,
            "values_s": [round(v, 6) for v in e2e_vals],
        },
        "minimal_e2e_monotonic": {
            "method": MINIMAL_E2E_METHOD,
            "sample_size": len(mono_e2e_ns_vals),
            "missing_count": len(mono_missing_reasons),
            "min_s": round(min(mono_e2e_s_vals), 6) if mono_e2e_s_vals else None,
            "p50_s": round(mono_e2e_p50, 6) if mono_e2e_p50 is not None else None,
            "p95_s": round(mono_e2e_p95, 6) if mono_e2e_p95 is not None else None,
            "max_s": round(max(mono_e2e_s_vals), 6) if mono_e2e_s_vals else None,
            "mean_s": (
                round(sum(mono_e2e_s_vals) / len(mono_e2e_s_vals), 6) if mono_e2e_s_vals else None
            ),
            "budget_p95_s": budget_p95_s,
            "within_budget": mono_within_budget,
            "values_ns": mono_e2e_ns_vals,
            "values_s": [round(v, 6) for v in mono_e2e_s_vals],
            "missing_reasons": mono_missing_reasons,
        },
        "session_duration": {
            "sample_size": len(sess_vals),
            "min_s": round(min(sess_vals), 6) if sess_vals else None,
            "p50_s": round(sess_p50, 6) if sess_p50 is not None else None,
            "p95_s": round(sess_p95, 6) if sess_p95 is not None else None,
            "max_s": round(max(sess_vals), 6) if sess_vals else None,
            "values_s": [round(v, 6) for v in sess_vals],
        },
        "format_validity": {
            "denominator": fmt_den,
            "fmt_json_numerator": fmt_json_num,
            "fmt_json_rate": round(fmt_json_num / fmt_den, 6) if fmt_den > 0 else None,
            "fmt_schema_numerator": fmt_schema_num,
            "fmt_schema_rate": round(fmt_schema_num / fmt_den, 6) if fmt_den > 0 else None,
            "format_valid_numerator": fmt_valid_num,
            "format_valid_rate": round(fmt_valid_num / fmt_den, 6) if fmt_den > 0 else None,
        },
        "gpu_occupancy": {
            "coverage_complete": all_gpu_present,
            "total_gpu_seconds": total_gpu_s,
            "mean_gpu_seconds_per_repeat": mean_gpu_s,
            "total_util_weighted_gpu_seconds": total_weighted_gpu_s,
            "total_cost_usd": total_cost_usd,
            "mean_cost_per_repeat_usd": mean_cost_usd,
        },
        "engine_durations": {
            "total_engine_compute_seconds": (
                round(sum(eng_compute_vals), 6)
                if bool(repeats) and len(eng_compute_vals) == len(repeats)
                else None
            ),
            "mean_engine_compute_seconds_per_repeat": (
                round(sum(eng_compute_vals) / len(eng_compute_vals), 6)
                if bool(repeats) and len(eng_compute_vals) == len(repeats)
                else None
            ),
            "total_engine_load_seconds": (
                round(sum(eng_load_vals), 6)
                if bool(repeats) and len(eng_load_vals) == len(repeats)
                else None
            ),
            "is_gpu_occupancy_substitute": False,
        },
    }


def _approx_equal(left: float | None, right: float | None, *, tol: float = 1e-6) -> bool:
    if left is None and right is None:
        return True
    if left is None or right is None:
        return False
    return math.isclose(float(left), float(right), rel_tol=tol, abs_tol=tol)


def analyze_candidate_journal(
    engine: Engine,
    *,
    env: str,
    from_utc: datetime,
    to_utc: datetime,
    minimal_series_id: str,
    typical_series_id: str,
    gpu_hourly_rate_usd: float,
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    """Run BOTH Group U ``U13`` and Group I ``I11`` analyzers over SQLite and verify exact parity."""

    def _u13_slice(series_id: str | None) -> dict[str, Any]:
        sli = compute_sli_report(
            engine,
            env=env,
            from_utc=from_utc,
            to_utc=to_utc,
            series_id=series_id,
        )
        lat = compute_latency_stats(
            engine,
            env=env,
            from_utc=from_utc,
            to_utc=to_utc,
            series_id=series_id,
        )
        res = compute_resource_stats(
            engine,
            env=env,
            from_utc=from_utc,
            to_utc=to_utc,
            series_id=series_id,
            gpu_hourly_rate_usd=gpu_hourly_rate_usd,
        )
        return {
            "sli": asdict(sli),
            "latency": asdict(lat),
            "resources": asdict(res),
        }

    def _i11_slice(series_id: str | None) -> dict[str, Any]:
        events = load_journal_events(
            engine,
            env=env,
            series_id=series_id,
            from_utc=from_utc,
            to_utc=to_utc,
        )
        calls = summarize_model_calls(events)
        lat = compute_baseline_latency(events)
        gpu = compute_gpu_cost(
            events,
            hourly_rate_usd=gpu_hourly_rate_usd,
            currency=DEFAULT_GPU_RATE_CURRENCY,
            rate_source=DEFAULT_GPU_RATE_SOURCE,
        )
        return {
            "model_calls": calls.to_dict(),
            "latency": lat.to_dict(),
            "gpu_cost": gpu.to_dict(),
        }

    u13_all = _u13_slice(None)
    u13_min = _u13_slice(minimal_series_id)
    u13_typ = _u13_slice(typical_series_id)

    i11_all = _i11_slice(None)
    i11_min = _i11_slice(minimal_series_id)
    i11_typ = _i11_slice(typical_series_id)

    u13_att = u13_all["latency"]["model_physical_attempts"]
    i11_att = i11_all["latency"]["model_attempts"]
    u13_log = u13_all["latency"]["model_logical_calls"]
    i11_log = i11_all["latency"]["model_logical_calls"]
    u13_mp = u13_all["latency"]["minimal_work_path"]
    i11_mp = i11_all["latency"]["minimal_path"]
    u13_res = u13_all["resources"]
    i11_gpu = i11_all["gpu_cost"]

    checks = {
        "attempts_sample_size_match": u13_att["sample_size"] == i11_att["sample_size"],
        "attempts_p50_match": _approx_equal(u13_att["p50_s"], i11_att["p50_s"]),
        "attempts_p95_match": _approx_equal(u13_att["p95_s"], i11_att["p95_s"]),
        "logical_calls_p50_match": _approx_equal(u13_log["p50_s"], i11_log["p50_s"]),
        "logical_calls_p95_match": _approx_equal(u13_log["p95_s"], i11_log["p95_s"]),
        "minimal_work_path_sample_size_match": u13_mp["sample_size"] == i11_mp["sample_size"],
        "minimal_work_path_p50_match": _approx_equal(u13_mp["p50_s"], i11_mp["p50_s"]),
        "minimal_work_path_p95_match": _approx_equal(u13_mp["p95_s"], i11_mp["p95_s"]),
        "gpu_hours_match": _approx_equal(u13_res["total_gpu_hours"], i11_gpu["total_gpu_hours"]),
        "cost_usd_match": _approx_equal(u13_res["total_cost_usd"], i11_gpu["total_cost_usd"]),
        "sli_valid_denominator_match": (
            u13_all["sli"]["valid_denominator"]
            == i11_all["model_calls"]["candidate_format"]["denominator"]
        ),
        "sli_valid_numerator_match": (
            u13_all["sli"]["valid_numerator"]
            == i11_all["model_calls"]["candidate_format"]["tool_call_validity"]["numerator"]
        ),
    }
    checks["all_parity_checks_passed"] = all(checks.values())

    u13_bundle = {"overall": u13_all, "minimal": u13_min, "typical": u13_typ}
    i11_bundle = {"overall": i11_all, "minimal": i11_min, "typical": i11_typ}
    return u13_bundle, i11_bundle, checks


def _build_candidate_comparison(candidates: Mapping[str, Mapping[str, Any]]) -> dict[str, Any]:
    rows: dict[str, dict[str, Any]] = {}
    for cid, cdata in candidates.items():
        min_sum = cdata["path_summaries"]["minimal"]
        typ_sum = cdata["path_summaries"]["typical"]
        i11_all = cdata["i11_analysis"]["overall"]
        u13_all = cdata["u13_analysis"]["overall"]
        fmt = i11_all["model_calls"]["candidate_format"]
        att = i11_all["latency"]["model_attempts"]
        gpu = i11_all["gpu_cost"]
        role_lens = u13_all["resources"]["role_input_lengths"]
        rows[cid] = {
            "model_tag": cdata["manifest_identity"]["model_tag"],
            "runtime_tag_digest": cdata["manifest_identity"]["runtime_tag_digest"],
            "build_hash": cdata["manifest_identity"]["build_hash"],
            "minimal_p50_s": min_sum["e2e_prompt_to_answer"]["p50_s"],
            "minimal_p95_s": min_sum["e2e_prompt_to_answer"]["p95_s"],
            "minimal_within_120s_budget": min_sum["e2e_prompt_to_answer"]["within_budget"],
            "minimal_canonical_matched": (
                f"{min_sum['canonical_matched_count']}/{min_sum['repeat_count']}"
            ),
            "typical_p50_s": typ_sum["e2e_prompt_to_answer"]["p50_s"],
            "typical_p95_s": typ_sum["e2e_prompt_to_answer"]["p95_s"],
            "typical_canonical_matched": (
                f"{typ_sum['canonical_matched_count']}/{typ_sum['repeat_count']}"
            ),
            "attempt_p50_s": att["p50_s"],
            "attempt_p95_s": att["p95_s"],
            "total_logical_turns": i11_all["model_calls"]["logical_turns"],
            "total_physical_attempts": i11_all["model_calls"]["physical_sends"],
            "fmt_json_rate": fmt["fmt_json"]["value"],
            "fmt_schema_rate": fmt["fmt_schema"]["value"],
            "tool_call_validity_rate": fmt["tool_call_validity"]["value"],
            "retry_diagnostic_recovered_repeats": (
                min_sum["retry_diagnostic_recovered_count"]
                + typ_sum["retry_diagnostic_recovered_count"]
            ),
            "total_gpu_seconds": gpu["total_gpu_seconds"],
            "total_gpu_cost_usd": gpu["total_cost_usd"],
            "minimal_mean_gpu_seconds": min_sum["gpu_occupancy"]["mean_gpu_seconds_per_repeat"],
            "minimal_mean_cost_usd": min_sum["gpu_occupancy"]["mean_cost_per_repeat_usd"],
            "typical_mean_gpu_seconds": typ_sum["gpu_occupancy"]["mean_gpu_seconds_per_repeat"],
            "typical_mean_cost_usd": typ_sum["gpu_occupancy"]["mean_cost_per_repeat_usd"],
            "engine_compute_seconds": gpu["engine_durations"]["engine_compute_seconds"],
            "engine_load_seconds": gpu["engine_durations"]["engine_load_seconds"],
            "orchestrator_input_tokens_p50": role_lens.get("orchestrator", {}).get("p50_tokens"),
            "orchestrator_input_tokens_max": role_lens.get("orchestrator", {}).get("max_tokens"),
            "local_input_tokens_p50": role_lens.get("local", {}).get("p50_tokens"),
            "local_input_tokens_max": role_lens.get("local", {}).get("max_tokens"),
            "u13_i11_parity_passed": cdata["cross_verification"]["all_parity_checks_passed"],
        }
    return rows


def assert_report_no_public_ips_or_secrets(
    report: Mapping[str, Any],
    *,
    forbidden_public_ips: Sequence[str] = (),
) -> None:
    """Enforce zero private keys/secrets AND zero raw external public IPs in persisted reports."""
    assert_artifact_clean(
        report,
        forbidden_public_ips=forbidden_public_ips,
        context="i11_report",
    )


async def run_i11_live_paths(
    config: I11RunConfig,
    *,
    # Optional deterministic offline injection hooks (ZERO mocks used in live execution)
    gpu_sampler: GpuSamplerProtocol | None = None,
    attempt_client_factory: Callable[[BuildProfile, int], AttemptClient] | None = None,
    context_gate_factory: Callable[[BuildProfile], ContextGateProtocol] | None = None,
    host_reader_factory: Callable[[ResolvedDelegateTarget, TransportCredentials | None], HostReader]
    | None = None,
    identity_and_warmup_fn: Callable[
        [BuildProfile], Awaitable[tuple[str, str, dict[str, Any]]]
    ]
    | None = None,
    span_exporter: SpanExporter | None = None,
    phoenix_verifier: Callable[[str, Sequence[str], Sequence[str]], dict[str, Any]] | None = None,
    ssh_private_key_override: str | None = None,
    forbidden_public_ips: Sequence[str] = (),
    monotonic_ns_fn: Callable[[], int] = monotonic_ns,
    verbose: bool = False,
) -> dict[str, Any]:
    """Execute Phase I-6 Part 2a (``I11``) sequential two-path live measurement across candidates."""
    repo_root = config.repo_root if config.repo_root is not None else default_repo_root()
    started_at = datetime.now(UTC)
    prompt_hashes = collect_tracked_prompt_hashes(repo_root)

    # Resolve stand SSH key & known_hosts when running against real stand hosts.
    evalbot_key_text: str
    known_hosts_str: str | None = None
    if ssh_private_key_override is not None:
        evalbot_key_text = ssh_private_key_override
    elif host_reader_factory is not None:
        # Offline injected host_reader_factory never dials SSH; use a non-PEM placeholder string.
        evalbot_key_text = "offline-injected-host-reader-key-token"
    else:
        default_key, default_kh = resolve_stand_key_paths(repo_root)
        key_path = config.evalbot_key_path or default_key
        kh_path = config.stand_known_hosts_path or default_kh
        if not key_path.is_file():
            raise FileNotFoundError(f"evalbot SSH key not found: {key_path}")
        if not kh_path.is_file():
            raise FileNotFoundError(f"stand_known_hosts file not found: {kh_path}")
        evalbot_key_text = key_path.read_text(encoding="utf-8")
        known_hosts_str = str(kh_path)

    # Prepare hardware GPU sampler context (live SSH nvidia-smi or injected protocol).
    owned_sampler: HardwareGpuSampler | None = None
    active_gpu_sampler: GpuSamplerProtocol
    if gpu_sampler is not None:
        active_gpu_sampler = gpu_sampler
    else:
        if not config.l40_ssh_target:
            raise ValueError("l40_ssh_target is required when gpu_sampler is not injected.")
        owned_sampler = HardwareGpuSampler.for_ssh(
            ssh_target=config.l40_ssh_target,
            ssh_key=config.l40_ssh_key_path,
            interval_ms=config.gpu_interval_ms,
        )
        active_gpu_sampler = owned_sampler

    temp_db_ctx: tempfile.TemporaryDirectory[str] | None = None
    if config.db_dir is not None:
        db_root = config.db_dir
        db_root.mkdir(parents=True, exist_ok=True)
    else:
        temp_db_ctx = tempfile.TemporaryDirectory(prefix="stackhand-i11-db-")
        db_root = Path(temp_db_ctx.name)

    candidates_out: dict[str, Any] = {}

    async def _run_all_candidates() -> None:
        stand_ip_map = dict(config.stand_ip_to_ssh_host)

        def _connection_factory(
            _target: ResolvedDelegateTarget,
            creds: TransportCredentials,
        ) -> Connection:
            assert known_hosts_str is not None
            ssh_host = stand_ip_map.get(creds.ip, creds.ip)
            return Connection(
                host=ssh_host,
                user=creds.user,
                private_key=creds.get_ssh_key(),
                known_hosts=known_hosts_str,
                port=config.ssh_port,
            )

        backup_paths_by_server = {s.server_name: s.backup_paths for s in DEFAULT_STAND_HOST_SPECS}

        for candidate_id in config.candidates:
            profile = get_build_profile(candidate_id)

            # 1. Identity & single tiny unrecorded warm-up load with keep_alive="30m".
            if identity_and_warmup_fn is not None:
                ollama_version, runtime_tag_digest, warmup_info = await identity_and_warmup_fn(
                    profile
                )
            else:
                if verbose:
                    sys.stderr.write(
                        f"[i11] candidate={candidate_id} tag={profile.model_tag} warming up...\n"
                    )
                    sys.stderr.flush()
                ollama_version, runtime_tag_digest, warmup_info = (
                    await query_ollama_identity_and_warmup(
                        profile,
                        ollama_base_url=config.ollama_base_url,
                        keep_alive=config.warmup_keep_alive,
                        timeout_s=max(config.attempt_timeout_s, 120.0),
                    )
                )
                if verbose:
                    sys.stderr.write(
                        f"[i11] candidate={candidate_id} digest={runtime_tag_digest[:12]} "
                        f"preloaded={warmup_info.get('model_preloaded_in_vram')} "
                        f"load_s={warmup_info.get('load_duration_s')}\n"
                    )
                    sys.stderr.flush()

            base_identity = RunBuildIdentity.from_profile(
                profile,
                seed=config.minimal_seeds[0] if config.minimal_seeds else 42,
                runtime_tag_digest=runtime_tag_digest,
                ollama_version=ollama_version,
                repo_root=repo_root,
            )

            # 2. Dedicated candidate SQLite DB + ServerRepository + TelemetryRecorder.
            cand_db_path = db_root / f"i11-{candidate_id}.db"
            if cand_db_path.exists():
                cand_db_path.unlink()
            runtime_cfg = build_stand_config(
                db_url=f"sqlite:///{cand_db_path}",
                ollama_base_url=config.ollama_base_url,
                tracing_enabled=config.tracing_enabled,
                phoenix_otlp_endpoint=config.phoenix_otlp_endpoint,
                service_name=config.service_name,
                gpu_hourly_rate_usd=config.gpu_hourly_rate_usd,
            )
            engine = create_sqlite_engine(runtime_cfg.db_url)
            create_schema(engine)

            telemetry = TelemetryRecorder.from_config(
                runtime_cfg,
                span_exporter=span_exporter,
            )
            server_repo = ServerRepository(engine)
            seed_stand_servers(
                server_repo,
                ssh_private_key=evalbot_key_text,
            )

            context_gate: ContextGateProtocol = (
                context_gate_factory(profile)
                if context_gate_factory is not None
                else ContextBudgetGate(profile, repo_root=repo_root)
            )
            count_tokens_fn = (
                context_gate.count_text_tokens
                if isinstance(context_gate, ContextBudgetGate)
                else None
            )
            handle_executor = HandleExecutor()

            minimal_series_id = f"i11-{candidate_id}-minimal"
            typical_series_id = f"i11-{candidate_id}-typical"

            cand_window_start = datetime.now(UTC) - timedelta(seconds=1)
            minimal_repeats: list[dict[str, Any]] = []
            typical_repeats: list[dict[str, Any]] = []

            path_plan: tuple[tuple[PathTarget, str, tuple[int, ...], str], ...] = (
                ("minimal", config.minimal_prompt, config.minimal_seeds, minimal_series_id),
                ("typical", config.typical_prompt, config.typical_seeds, typical_series_id),
            )

            try:
                for path_target, prompt_text, seeds, series_id in path_plan:
                    for repeat_idx, seed in enumerate(seeds, start=1):
                        repeat_identity = base_identity.with_seed(seed)
                        attempt_client: AttemptClient
                        owned_attempt_client: OllamaAttempt | None = None
                        if attempt_client_factory is not None:
                            attempt_client = attempt_client_factory(profile, seed)
                        else:
                            owned_attempt_client = OllamaAttempt(
                                repeat_identity.to_model_config(),
                                base_url=config.ollama_base_url,
                                timeout_s=config.attempt_timeout_s,
                            )
                            attempt_client = owned_attempt_client

                        recording_sampler = _RecordingGpuSampler(active_gpu_sampler)
                        journal = JournalStore(
                            engine,
                            env="eval",
                            series_id=series_id,
                            telemetry=telemetry if telemetry.is_enabled else None,
                        )
                        turn_runner = TurnRunner(
                            attempt_client=attempt_client,
                            context_gate=context_gate,
                            build_identity=repeat_identity,
                            gpu_sampler=recording_sampler,
                            gpu_rate_usd_per_hour=config.gpu_hourly_rate_usd,
                            gpu_rate_source=DEFAULT_GPU_RATE_SOURCE,
                            timeout_s=config.attempt_timeout_s,
                        )
                        budget_registry = SessionBudgetRegistry()

                        def _make_host_ctx(
                            target: ResolvedDelegateTarget,
                            _count_fn: Any = count_tokens_fn,
                        ) -> HostRuntimeContext:
                            return HostRuntimeContext(
                                installation_id=target.server_id,
                                count_tokens=_count_fn,
                                backup_paths=backup_paths_by_server.get(target.server_name, ()),
                            )

                        work_deps = WorkGraphDeps(
                            turn_runner=turn_runner,
                            budget_registry=budget_registry,
                            server_repo=server_repo,
                            journal=journal,
                            handle_executor=handle_executor,
                            known_hosts=known_hosts_str,
                            ssh_port=config.ssh_port,
                            host_reader_factory=host_reader_factory,
                            connection_factory=(
                                None if host_reader_factory is not None else _connection_factory
                            ),
                            host_runtime_context_factory=_make_host_ctx,
                            env="eval",
                        )
                        work_graph = build_work_graph(work_deps)
                        runner = LangGraphSessionRunner(
                            work_graph=work_graph,
                            recursion_limit=1000,
                        )
                        session_manager = SessionManager(
                            server_repo=server_repo,
                            journal=journal,
                            runner=runner,
                        )

                        try:
                            create_rcpt = await session_manager.create_session(
                                CreateSessionRequest(
                                    command_id=f"cmd-i11-create-{uuid4().hex}",
                                    mode="work",
                                )
                            )
                            session_id = create_rcpt.session_id
                            snap0 = await session_manager.get_snapshot(session_id)
                            assert snap0.pending is not None
                            prompt_command_id = f"cmd-i11-prompt-{uuid4().hex}"
                            e2e_start_ns: int | None = monotonic_ns_fn()
                            e2e_end_ns: int | None = None
                            e2e_reply_ready = False
                            e2e_failure_reason: str | None = None
                            await session_manager.submit_input(
                                session_id,
                                SessionInputRequest(
                                    command_id=prompt_command_id,
                                    input=PromptInput(
                                        kind="prompt",
                                        wait_id=snap0.pending.id,
                                        text=prompt_text,
                                    ),
                                ),
                            )
                            try:
                                await session_manager.wait_for_background_step(
                                    session_id,
                                    timeout=config.repeat_timeout_s,
                                )
                            except TimeoutError:
                                e2e_failure_reason = "repeat_timeout"
                                journal.record_add_step(
                                    scope_kind="session",
                                    scope_id=session_id,
                                    step=MINIMAL_E2E_STEP_NAME,
                                    outcome="missing",
                                    details={
                                        "request_command_id": prompt_command_id,
                                        "path_kind": path_target,
                                        "minimal_e2e_ns": None,
                                        "minimal_e2e_method": MINIMAL_E2E_METHOD,
                                        "minimal_e2e_missing_reason": e2e_failure_reason,
                                    },
                                )
                                raise
                            snap1 = await session_manager.get_snapshot(session_id)
                            if _snapshot_has_ready_assistant_reply(snap1, after_seq=snap0.cursor):
                                e2e_end_ns = monotonic_ns_fn()
                                e2e_reply_ready = True
                            minimal_e2e_ns, minimal_e2e_missing_reason = compute_minimal_e2e_ns(
                                e2e_start_ns,
                                e2e_end_ns,
                                reply_ready=e2e_reply_ready,
                                failure_reason=e2e_failure_reason,
                            )
                            journal.record_add_step(
                                scope_kind="session",
                                scope_id=session_id,
                                step=MINIMAL_E2E_STEP_NAME,
                                outcome="measured" if minimal_e2e_ns is not None else "missing",
                                details={
                                    "request_command_id": prompt_command_id,
                                    "path_kind": path_target,
                                    "minimal_e2e_ns": minimal_e2e_ns,
                                    "minimal_e2e_method": MINIMAL_E2E_METHOD,
                                    "minimal_e2e_missing_reason": minimal_e2e_missing_reason,
                                },
                            )
                            if snap1.closed is None:
                                await session_manager.submit_input(
                                    session_id,
                                    SessionInputRequest(
                                        command_id=f"cmd-i11-stop-{uuid4().hex}",
                                        input=StopInput(kind="stop"),
                                    ),
                                )
                        finally:
                            await session_manager.shutdown()
                            if owned_attempt_client is not None:
                                await owned_attempt_client.close()

                        repeat_summary = _extract_repeat_summary_from_journal(
                            engine=engine,
                            session_id=session_id,
                            repeat_index=repeat_idx,
                            path_target=path_target,
                            seed=seed,
                            prompt=prompt_text,
                            series_id=series_id,
                            gpu_hourly_rate_usd=config.gpu_hourly_rate_usd,
                            gpu_measurements=recording_sampler.measurements,
                        )
                        if path_target == "minimal":
                            minimal_repeats.append(repeat_summary)
                        else:
                            typical_repeats.append(repeat_summary)
                        if verbose:
                            sys.stderr.write(
                                f"[i11] {candidate_id} {path_target} rep {repeat_idx}/{len(seeds)} "
                                f"seed={seed} calls={repeat_summary['logical_model_calls']} "
                                f"handles={repeat_summary['handle_calls']} "
                                f"rej={repeat_summary['rejected_tool_calls']} "
                                f"canon={repeat_summary['canonical_path_matched']} "
                                f"e2e={repeat_summary['prompt_to_answer_s']}s "
                                f"gpu={repeat_summary['gpu_seconds']}s "
                                f"eng={repeat_summary['engine_durations']['engine_compute_seconds']}s\n"
                            )
                            sys.stderr.flush()

                telemetry.force_flush()
            finally:
                telemetry.shutdown()

            cand_window_end = datetime.now(UTC) + timedelta(seconds=1)
            u13_bundle, i11_bundle, parity_checks = analyze_candidate_journal(
                engine,
                env="eval",
                from_utc=cand_window_start,
                to_utc=cand_window_end,
                minimal_series_id=minimal_series_id,
                typical_series_id=typical_series_id,
                gpu_hourly_rate_usd=config.gpu_hourly_rate_usd,
            )

            # Collect all trace_ids & span_ids for Phoenix verification.
            expected_trace_ids: list[str] = []
            expected_span_ids: list[str] = []
            for rep in (*minimal_repeats, *typical_repeats):
                for att in rep["attempts"]:
                    if isinstance(att.get("trace_id"), str) and att["trace_id"]:
                        expected_trace_ids.append(att["trace_id"])
                    if isinstance(att.get("span_id"), str) and att["span_id"]:
                        expected_span_ids.append(att["span_id"])

            if not config.tracing_enabled or not config.phoenix_otlp_endpoint:
                phoenix_report: dict[str, Any] = {
                    "phoenix_query_ok": False,
                    "expected_trace_count": len(set(expected_trace_ids)),
                    "indexed_trace_count": 0,
                    "expected_span_count": len(set(expected_span_ids)),
                    "indexed_span_count": 0,
                    "all_traces_indexed": False,
                    "all_spans_indexed": False,
                    "note": "tracing_disabled",
                }
            elif phoenix_verifier is not None:
                phoenix_report = phoenix_verifier(
                    config.phoenix_otlp_endpoint,
                    expected_trace_ids,
                    expected_span_ids,
                )
            elif span_exporter is not None:
                phoenix_report = {
                    "phoenix_query_ok": True,
                    "expected_trace_count": len(set(expected_trace_ids)),
                    "indexed_trace_count": len(set(expected_trace_ids)),
                    "expected_span_count": len(set(expected_span_ids)),
                    "indexed_span_count": len(set(expected_span_ids)),
                    "all_traces_indexed": bool(expected_trace_ids),
                    "all_spans_indexed": bool(expected_span_ids),
                    "note": "in_memory_span_exporter",
                }
            else:
                phoenix_report = query_phoenix_indexed_spans(
                    config.phoenix_otlp_endpoint,
                    expected_trace_ids=expected_trace_ids,
                    expected_span_ids=expected_span_ids,
                )

            manifest_params = dict(base_identity.parameters)
            manifest_params.pop("seed", None)

            candidates_out[candidate_id] = {
                "candidate_id": candidate_id,
                "display_name": profile.display_name,
                "manifest_identity": {
                    "candidate_id": candidate_id,
                    "model_tag": profile.model_tag,
                    "runtime_tag_digest": runtime_tag_digest,
                    "build_hash": base_identity.build_hash,
                    "model_hash": base_identity.model_hash,
                    "expected_gguf_sha256": profile.expected_gguf_sha256,
                    "modelfile_path": profile.modelfile_relpath,
                    "modelfile_sha256": base_identity.modelfile_sha256,
                    "ollama_version": ollama_version,
                    "renderer_name": profile.renderer_name,
                    "parser_name": profile.parser_name,
                    "parameters": manifest_params,
                    "seeds": {
                        "minimal": list(config.minimal_seeds),
                        "typical": list(config.typical_seeds),
                    },
                    "prompt_hashes": prompt_hashes,
                },
                "warmup": warmup_info,
                "repeats": {
                    "minimal": minimal_repeats,
                    "typical": typical_repeats,
                },
                "path_summaries": {
                    "minimal": _summarize_path_repeats(
                        minimal_repeats,
                        path_target="minimal",
                        budget_p95_s=MINIMAL_PATH_P95_BUDGET_S,
                    ),
                    "typical": _summarize_path_repeats(
                        typical_repeats,
                        path_target="typical",
                        budget_p95_s=None,
                    ),
                },
                "u13_analysis": u13_bundle,
                "i11_analysis": i11_bundle,
                "cross_verification": parity_checks,
                "phoenix_traces": phoenix_report,
            }
            engine.dispose()

    try:
        if owned_sampler is not None:
            async with owned_sampler:
                await _run_all_candidates()
        else:
            await _run_all_candidates()
    finally:
        if temp_db_ctx is not None:
            temp_db_ctx.cleanup()

    finished_at = datetime.now(UTC)
    report: dict[str, Any] = {
        "schema_version": 1,
        "phase": "I-6-part-2a",
        "task_id": "I11",
        "executed_utc": {
            "started_at": _iso_utc(started_at),
            "finished_at": _iso_utc(finished_at),
            "duration_s": round((finished_at - started_at).total_seconds(), 3),
        },
        "stand_config": {
            "env": "eval",
            "batch": 1,
            "ollama_base_url": config.ollama_base_url,
            "expected_ollama_version": OLLAMA_TARGET_VERSION,
            "gpu_measurement_source": (
                owned_sampler.source
                if owned_sampler is not None
                else getattr(active_gpu_sampler, "source", GPU_MEASUREMENT_SOURCE)
            ),
            "gpu_hourly_rate_usd": config.gpu_hourly_rate_usd,
            "gpu_rate_currency": DEFAULT_GPU_RATE_CURRENCY,
            "gpu_rate_source": DEFAULT_GPU_RATE_SOURCE,
            "tracing_enabled": config.tracing_enabled,
            "phoenix_otlp_endpoint": (
                config.phoenix_otlp_endpoint if config.tracing_enabled else None
            ),
            "stand_hosts": [
                {
                    "server_id": spec.server_id,
                    "server_name": spec.server_name,
                    "stand_ip": spec.stand_ip,
                    "tags": list(spec.tags),
                }
                for spec in DEFAULT_STAND_HOST_SPECS
            ],
            "prompts": {
                "minimal": config.minimal_prompt,
                "typical": config.typical_prompt,
            },
            "seeds": {
                "minimal": list(config.minimal_seeds),
                "typical": list(config.typical_seeds),
            },
            "client_versions": collect_client_library_versions(),
        },
        "prompt_hashes": prompt_hashes,
        "candidates": candidates_out,
        "comparison": _build_candidate_comparison(candidates_out),
    }

    assert_report_no_public_ips_or_secrets(report, forbidden_public_ips=forbidden_public_ips)
    return report


def _fmt_num(val: float | None, digits: int = 2) -> str:
    if val is None:
        return "n/a"
    return f"{val:.{digits}f}"


def _fmt_pct(val: float | None) -> str:
    if val is None:
        return "n/a"
    return f"{val * 100.0:.2f}%"


def _fmt_usd(val: float | None) -> str:
    if val is None:
        return "n/a"
    return f"${val:.6f}"


def render_i11_markdown_section(report: Mapping[str, Any]) -> str:
    """Render readable Phase I-6 Part 2a (``I11``) live two-path comparison Markdown section."""
    exec_utc = report["executed_utc"]
    stand_cfg = report["stand_config"]
    comparison = report["comparison"]
    candidates = report["candidates"]

    lines: list[str] = [
        I11_README_MARKER,
        "",
        "---",
        "",
        "# Phase I-6 Part 2a (`I11`) Live Two-Path Baseline Measurement & Uniform Hardware GPU Occupancy",
        "",
        f"- **Executed (UTC):** `{exec_utc['started_at']}` → `{exec_utc['finished_at']}` (`{exec_utc['duration_s']} s`)",
        (
            f"- **Stand config:** `env={stand_cfg['env']}`, `batch={stand_cfg['batch']}`, "
            f"`ollama_base_url={stand_cfg['ollama_base_url']}`, "
            f"`gpu_measurement_source={stand_cfg['gpu_measurement_source']}`, "
            f"`tariff=${stand_cfg['gpu_hourly_rate_usd']:.2f}/h` ({stand_cfg['gpu_rate_source']})"
        ),
        "- **Read-only live stand hosts:** `web-01` (`10.0.1.11`, tags `host, web`) & `srv-1c` (`10.0.1.12`, tags `host, unsupported:1c, unsupported:db`), zero stand mutations.",
        f"- **Minimal prompt (5 repeats, seeds `{stand_cfg['seeds']['minimal']}`):** `{stand_cfg['prompts']['minimal']}`",
        f"- **Typical prompt (3 repeats, seeds `{stand_cfg['seeds']['typical']}`):** `{stand_cfg['prompts']['typical']}`",
        "- **Warm-up policy:** 1 tiny unrecorded warm-up load (`keep_alive=\"30m\"`, `num_ctx=65536`) per candidate switch (`model_preloaded_in_vram=True`); actual `load_duration` recorded on every attempt.",
        "- **Artifact:** `models/inference/stand_reports/i11_live_paths.json` (verified via `assert_no_secrets`, zero raw public IPs).",
        "",
        "## I11 Two-Candidate Side-by-Side Comparison",
        "",
        "| Metric | `qwen38-27b` (`stackhand-qwen38-27b:q8`) | `qwen36-35b-a3b-r38` (`stackhand-qwen36-35b-a3b:q8-r38`) |",
        "|---|---:|---:|",
    ]

    c_a = comparison.get("qwen38-27b", {})
    c_b = comparison.get("qwen36-35b-a3b-r38", {})

    def _row(label: str, a_val: str, b_val: str) -> None:
        lines.append(f"| {label} | {a_val} | {b_val} |")

    _row(
        "Runtime Tag Digest (prefix)",
        f"`{str(c_a.get('runtime_tag_digest', 'n/a'))[:12]}…`",
        f"`{str(c_b.get('runtime_tag_digest', 'n/a'))[:12]}…`",
    )
    _row(
        "Build Hash (`model_hash`, prefix)",
        f"`{str(c_a.get('build_hash', 'n/a'))[:12]}…`",
        f"`{str(c_b.get('build_hash', 'n/a'))[:12]}…`",
    )
    _row(
        "Minimal Path P50 / P95 (`<= 120 s` budget)",
        f"{_fmt_num(c_a.get('minimal_p50_s'))} s / {_fmt_num(c_a.get('minimal_p95_s'))} s (within={c_a.get('minimal_within_120s_budget')})",
        f"{_fmt_num(c_b.get('minimal_p50_s'))} s / {_fmt_num(c_b.get('minimal_p95_s'))} s (within={c_b.get('minimal_within_120s_budget')})",
    )
    _row(
        "Minimal Canonical 4-Call Match",
        str(c_a.get("minimal_canonical_matched", "n/a")),
        str(c_b.get("minimal_canonical_matched", "n/a")),
    )
    _row(
        "Typical Path P50 / P95",
        f"{_fmt_num(c_a.get('typical_p50_s'))} s / {_fmt_num(c_a.get('typical_p95_s'))} s",
        f"{_fmt_num(c_b.get('typical_p50_s'))} s / {_fmt_num(c_b.get('typical_p95_s'))} s",
    )
    _row(
        "Typical Canonical 5–7 Call Match",
        str(c_a.get("typical_canonical_matched", "n/a")),
        str(c_b.get("typical_canonical_matched", "n/a")),
    )
    _row(
        "Per-Attempt P50 / P95 (`elapsed_ns`)",
        f"{_fmt_num(c_a.get('attempt_p50_s'))} s / {_fmt_num(c_a.get('attempt_p95_s'))} s",
        f"{_fmt_num(c_b.get('attempt_p50_s'))} s / {_fmt_num(c_b.get('attempt_p95_s'))} s",
    )
    _row(
        "Logical Turns / Physical Attempts",
        f"{c_a.get('total_logical_turns')} / {c_a.get('total_physical_attempts')}",
        f"{c_b.get('total_logical_turns')} / {c_b.get('total_physical_attempts')}",
    )
    _row(
        "`fmt-json` / `fmt-schema` / Tool Validity",
        f"{_fmt_pct(c_a.get('fmt_json_rate'))} / {_fmt_pct(c_a.get('fmt_schema_rate'))} / {_fmt_pct(c_a.get('tool_call_validity_rate'))}",
        f"{_fmt_pct(c_b.get('fmt_json_rate'))} / {_fmt_pct(c_b.get('fmt_schema_rate'))} / {_fmt_pct(c_b.get('tool_call_validity_rate'))}",
    )
    _row(
        "Retry-Diagnostic Recovered Repeats",
        str(c_a.get("retry_diagnostic_recovered_repeats", "n/a")),
        str(c_b.get("retry_diagnostic_recovered_repeats", "n/a")),
    )
    _row(
        "Measured Hardware GPU-Seconds (Total, 8 repeats)",
        f"{_fmt_num(c_a.get('total_gpu_seconds'))} s",
        f"{_fmt_num(c_b.get('total_gpu_seconds'))} s",
    )
    _row(
        "Measured Hardware GPU Cost @ `$0.50/h` (RD-003)",
        _fmt_usd(c_a.get("total_gpu_cost_usd")),
        _fmt_usd(c_b.get("total_gpu_cost_usd")),
    )
    _row(
        "Mean GPU-s & Cost / Minimal Repeat",
        f"{_fmt_num(c_a.get('minimal_mean_gpu_seconds'))} s ({_fmt_usd(c_a.get('minimal_mean_cost_usd'))})",
        f"{_fmt_num(c_b.get('minimal_mean_gpu_seconds'))} s ({_fmt_usd(c_b.get('minimal_mean_cost_usd'))})",
    )
    _row(
        "Mean GPU-s & Cost / Typical Repeat",
        f"{_fmt_num(c_a.get('typical_mean_gpu_seconds'))} s ({_fmt_usd(c_a.get('typical_mean_cost_usd'))})",
        f"{_fmt_num(c_b.get('typical_mean_gpu_seconds'))} s ({_fmt_usd(c_b.get('typical_mean_cost_usd'))})",
    )
    _row(
        "Ollama Engine Compute-s (separate, non-substitute)",
        f"{_fmt_num(c_a.get('engine_compute_seconds'))} s (load={_fmt_num(c_a.get('engine_load_seconds'))} s)",
        f"{_fmt_num(c_b.get('engine_compute_seconds'))} s (load={_fmt_num(c_b.get('engine_load_seconds'))} s)",
    )
    _row(
        "Role Input Tokens P50 / Max (`orchestrator`)",
        f"{_fmt_num(c_a.get('orchestrator_input_tokens_p50'), 0)} / {c_a.get('orchestrator_input_tokens_max')}",
        f"{_fmt_num(c_b.get('orchestrator_input_tokens_p50'), 0)} / {c_b.get('orchestrator_input_tokens_max')}",
    )
    _row(
        "Role Input Tokens P50 / Max (`local`)",
        f"{_fmt_num(c_a.get('local_input_tokens_p50'), 0)} / {c_a.get('local_input_tokens_max')}",
        f"{_fmt_num(c_b.get('local_input_tokens_p50'), 0)} / {c_b.get('local_input_tokens_max')}",
    )
    _row(
        "U13 ↔ I11 SQLite Cross-Verification Parity",
        str(c_a.get("u13_i11_parity_passed")),
        str(c_b.get("u13_i11_parity_passed")),
    )

    for cid, cdata in candidates.items():
        ident = cdata["manifest_identity"]
        ph = cdata["phoenix_traces"]
        warmup = cdata["warmup"]
        lines.extend(
            [
                "",
                f"## I11 Per-Repeat Ledger: `{cid}` (`{ident['model_tag']}`)",
                "",
                (
                    f"- **Warm-up:** `model_preloaded_in_vram={warmup.get('model_preloaded_in_vram')}`, "
                    f"`load_duration_s={warmup.get('load_duration_s')}`, `ollama_ps={warmup.get('ollama_ps')}`"
                ),
                (
                    f"- **Phoenix traces:** `query_ok={ph.get('phoenix_query_ok')}`, "
                    f"indexed traces `{ph.get('indexed_trace_count')}/{ph.get('expected_trace_count')}`, "
                    f"indexed spans `{ph.get('indexed_span_count')}/{ph.get('expected_span_count')}`"
                ),
                "",
                "| Path | Rep | Seed | Logical / Phys | Handles | Rejected | Retry Recov | Canon Match | E2E (s) | Session (s) | HW GPU (s) | Engine Compute (s) | Cost (USD) |",
                "|---|---:|---:|---:|---:|---:|---|---|---:|---:|---:|---:|---:|",
            ]
        )
        for path_name in ("minimal", "typical"):
            for rep in cdata["repeats"][path_name]:
                lines.append(
                    f"| `{path_name}` | {rep['repeat_index']} | {rep['seed']} | "
                    f"{rep['logical_model_calls']} / {rep['physical_attempts']} | "
                    f"{rep['handle_calls']} | {rep['rejected_tool_calls']} | "
                    f"`{rep['retry_diagnostic_recovered']}` | `{rep['canonical_path_matched']}` | "
                    f"{_fmt_num(rep.get('prompt_to_answer_s'))} | "
                    f"{_fmt_num(rep.get('session_duration_s'))} | "
                    f"{_fmt_num(rep.get('gpu_seconds'))} | "
                    f"{_fmt_num(rep['engine_durations'].get('engine_compute_seconds'))} | "
                    f"{_fmt_usd(rep.get('gpu_cost_usd'))} |"
                )

    lines.append("")
    return "\n".join(lines)


def write_i11_report_artifacts(
    report: Mapping[str, Any],
    output_dir: Path,
    *,
    forbidden_public_ips: Sequence[str] = (),
) -> tuple[Path, Path]:
    """Persist ``i11_live_paths.json`` and append/update the I11 section in ``README.md`` cleanly."""
    assert_report_no_public_ips_or_secrets(report, forbidden_public_ips=forbidden_public_ips)
    output_dir.mkdir(parents=True, exist_ok=True)

    json_path = output_dir / DEFAULT_I11_REPORT_FILENAME
    json_path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2, sort_keys=False) + "\n",
        encoding="utf-8",
    )

    readme_path = output_dir / "README.md"
    section = render_i11_markdown_section(report)
    existing = readme_path.read_text(encoding="utf-8") if readme_path.is_file() else ""
    updated = upsert_markdown_section(existing, I11_README_MARKER, section)

    # Verify Markdown also contains zero secret markers, forbidden public IPs, or personal paths.
    assert_artifact_clean(
        updated,
        forbidden_public_ips=forbidden_public_ips,
        context="stand_reports.README.md",
    )
    readme_path.write_text(updated, encoding="utf-8")
    return json_path, readme_path


def _parse_cli_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Phase I-6 Part 2a (I11) live two-path baseline runner with hardware GPU sampling."
    )
    parser.add_argument(
        "--candidates",
        nargs="+",
        choices=("qwen38-27b", "qwen36-35b-a3b", "qwen36-35b-a3b-r38"),
        default=list(DEFAULT_I11_CANDIDATES),
        help="Comparable candidates to measure sequentially (batch=1).",
    )
    parser.add_argument(
        "--minimal-seeds",
        nargs="+",
        type=int,
        default=list(DEFAULT_MINIMAL_SEEDS),
        help="Deterministic seeds for minimal path repeats.",
    )
    parser.add_argument(
        "--typical-seeds",
        nargs="+",
        type=int,
        default=list(DEFAULT_TYPICAL_SEEDS),
        help="Deterministic seeds for typical path repeats.",
    )
    parser.add_argument(
        "--ollama-url",
        default=None,
        help="Ollama base URL (defaults to infra/topology.json local tunnel).",
    )
    parser.add_argument(
        "--phoenix-otlp",
        default=None,
        help="Phoenix OTLP HTTP endpoint (defaults to infra/topology.json local tunnel).",
    )
    parser.add_argument(
        "--no-tracing",
        action="store_true",
        help="Disable Phoenix OTLP tracing.",
    )
    parser.add_argument(
        "--l40-ssh-target",
        default=None,
        help="L40 SSH target for read-only nvidia-smi (defaults to infra/topology.json).",
    )
    parser.add_argument(
        "--l40-ssh-key",
        default=None,
        help="SSH private key path for L40 nvidia-smi (defaults to infra/topology.json).",
    )
    parser.add_argument(
        "--evalbot-key",
        default=None,
        help="Path to read-only evalbot SSH key for stand hosts.",
    )
    parser.add_argument(
        "--stand-known-hosts",
        default=None,
        help="Path to stand_known_hosts file.",
    )
    parser.add_argument(
        "--output-dir",
        default=None,
        help=f"Output directory (default: {DEFAULT_STAND_REPORTS_DIR}).",
    )
    parser.add_argument(
        "--db-dir",
        default=None,
        help="Optional directory to keep live SQLite journal databases for inspection.",
    )
    return parser.parse_args(list(argv) if argv is not None else None)


def main(argv: Sequence[str] | None = None) -> int:
    args = _parse_cli_args(argv)
    repo_root = default_repo_root()
    topo = load_topology_coordinates(repo_root)
    default_evalbot_key, default_known_hosts = resolve_stand_key_paths(repo_root)

    output_dir = (
        Path(args.output_dir)
        if args.output_dir is not None
        else (repo_root / DEFAULT_STAND_REPORTS_DIR)
    )
    cfg = I11RunConfig(
        candidates=tuple(args.candidates),
        minimal_seeds=tuple(args.minimal_seeds),
        typical_seeds=tuple(args.typical_seeds),
        ollama_base_url=args.ollama_url or topo["ollama_base_url"],
        gpu_hourly_rate_usd=topo["gpu_hourly_rate_usd"],
        l40_ssh_target=args.l40_ssh_target or topo["l40_ssh_target"],
        l40_ssh_key_path=(
            Path(args.l40_ssh_key).expanduser()
            if args.l40_ssh_key is not None
            else topo["l40_ssh_key_path"]
        ),
        evalbot_key_path=(
            Path(args.evalbot_key).expanduser()
            if args.evalbot_key is not None
            else default_evalbot_key
        ),
        stand_known_hosts_path=(
            Path(args.stand_known_hosts).expanduser()
            if args.stand_known_hosts is not None
            else default_known_hosts
        ),
        stand_ip_to_ssh_host=topo["stand_ip_to_ssh_host"],
        tracing_enabled=not args.no_tracing,
        phoenix_otlp_endpoint=(
            None if args.no_tracing else (args.phoenix_otlp or topo["phoenix_otlp_endpoint"])
        ),
        output_dir=output_dir,
        db_dir=Path(args.db_dir) if args.db_dir is not None else None,
        repo_root=repo_root,
    )

    report = asyncio.run(
        run_i11_live_paths(
            cfg,
            forbidden_public_ips=topo["forbidden_public_ips"],
            verbose=True,
        )
    )
    json_path, readme_path = write_i11_report_artifacts(
        report,
        output_dir,
        forbidden_public_ips=topo["forbidden_public_ips"],
    )
    print(
        json.dumps(
            {
                "status": "ok",
                "json_report": str(json_path),
                "readme": str(readme_path),
                "duration_s": report["executed_utc"]["duration_s"],
                "comparison": report["comparison"],
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


__all__ = [
    "DEFAULT_I11_CANDIDATES",
    "DEFAULT_I11_REPORT_FILENAME",
    "DEFAULT_MINIMAL_PROMPT",
    "DEFAULT_MINIMAL_SEEDS",
    "DEFAULT_STAND_HOST_SPECS",
    "DEFAULT_TYPICAL_PROMPT",
    "DEFAULT_TYPICAL_SEEDS",
    "DEFAULT_WARMUP_KEEP_ALIVE",
    "I11_README_MARKER",
    "MINIMAL_E2E_METHOD",
    "MINIMAL_E2E_STEP_NAME",
    "I11RunConfig",
    "PathTarget",
    "StandHostSeedSpec",
    "analyze_candidate_journal",
    "assert_report_no_public_ips_or_secrets",
    "collect_tracked_prompt_hashes",
    "compute_minimal_e2e_ns",
    "load_topology_coordinates",
    "main",
    "query_ollama_identity_and_warmup",
    "query_phoenix_indexed_spans",
    "render_i11_markdown_section",
    "resolve_stand_key_paths",
    "run_i11_live_paths",
    "seed_stand_servers",
    "write_i11_report_artifacts",
]

if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
