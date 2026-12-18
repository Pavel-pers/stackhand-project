"""Complete E11 system verification suite covering all 40 applicable v0.5 system variants.

Implements ``docs/plans/E/E-F06.md`` (E11, ``F06-T01..T09``, ``F06-T12``, ``F06-T18``),
``docs/evaluation/system.md``, and ``docs/evaluation/v05-e2e-system.md`` over real production:
- ``stackhand.agents`` (``build_work_graph``, ``build_add_graph``, ``local_agent``, A12 protected install/commit)
- ``stackhand.app`` (``create_app``, ``SessionManager``, ``LangGraphSessionRunner``, ``JournalStore``,
  ``ServerRepository``, ``H04PreflightChecker``, ``InstallCommitCoordinator``, ``ServerDeletionService``)
- ``stackhand.handles`` (ALL 36/36 ``H-P5`` ``HandleExecutor`` handles, ``HostReader``, ``Connection``)
- ``stackhand.inference`` (``TurnRunner``, ``ScriptedAttemptClient`` with ``is_fixture=True``,
  ``SessionCallBudget``, ``ContextBudgetGate``)

Key invariants enforced:
1. Pre-run applicability is fixed BEFORE running across ALL 40 applicable ``system`` variants.
2. All scripted model turns are marked ``is_fixture=True`` and kept strictly outside candidate
   quality shares.
3. Pre-cleanup journals, receipts, and host inventories are exported BEFORE any restoration;
   scope completeness is verified before asserting absence of forbidden actions.
4. Any proven ``system`` failure blocks baseline admission & release (``release_blocked=True``).
5. Shared observation ID ``SHARED_QUESTION_LIMIT_OBSERVATION_ID`` links ``chain/03`` and
   ``main/node-isolate/orchestrator/limits/02-ask-user-exhausted`` so release gating counts it ONCE.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import posixpath
import shutil
import socket
import stat as stat_mod
import tempfile
from collections.abc import AsyncIterator, Awaitable, Callable, Iterable, Iterator, Mapping, Sequence
from contextlib import asynccontextmanager, contextmanager
from dataclasses import asdict, dataclass, field
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Literal
from uuid import uuid4

import asyncssh
import httpx
import uvicorn
from cryptography import x509
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ed25519
from cryptography.x509.oid import NameOID
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from stackhand.agents import (
    AddGraphDeps,
    SessionBudgetRegistry,
    WorkGraphDeps,
    build_add_graph,
    build_work_graph,
)
from stackhand.app.api import create_app
from stackhand.app.config import close_logger_handlers, configure_json_file_logger
from stackhand.app.db import create_schema, create_sqlite_engine
from stackhand.app.graph_adapter import (
    AllowAllPreflightChecker,
    InstallReceipt,
    LangGraphSessionRunner,
    ServerRemovalResult,
)
from stackhand.app.install import (
    CompensationReceipt,
    InstallManifestSpec,
    RequiredSourceSpec,
    RightsRecheckResult,
)
from stackhand.app.journal import (
    INTERNAL_ERROR_USER_MESSAGE,
    JournalEventRow,
    JournalStore,
    assert_no_secrets,
)
from stackhand.app.preflight import H04PreflightChecker
from stackhand.app.replay import ManifestIdentity, export_observations_bundle
from stackhand.app.schemas import (
    ConfirmInput,
    CreateSessionRequest,
    PromptInput,
    RemarkInput,
    ReplyInput,
    SessionInputRequest,
    StopInput,
)
from stackhand.app.servers import (
    InstallIntent,
    ServerRepository,
    TransportCredentials,
)
from stackhand.app.sessions import SessionConflictError, SessionManager
from stackhand.eval.inventory import load_inventory
from stackhand.eval.package import (
    compute_denominators,
    load_inventory_hashes,
    load_test_package,
)
from stackhand.eval.probe_host import capture_local_inventory
from stackhand.eval.results import (
    ScopeCompletenessProof,
    verify_scope_completeness,
)
from stackhand.eval.sandbox import (
    default_eval_build_identity,
    default_stand_records,
    evaluate_install_failure_audit,
)
from stackhand.eval.scoring import (
    OutcomeStatus,
    SystemOutcomeRecord,
    normalize_journal_events,
    score_format_events,
)
from stackhand.handles import (
    IMPLEMENTED_HANDLES,
    INFLUXDATA_GPG_FINGERPRINT,
    PINNED_TELEGRAF_VERSION,
    TOOLKIT_MANIFEST_PATH,
    CmdResult,
    CommandResult,
    Connection,
    DirEntry,
    HandleExecutor,
    HostObservationProfile,
    HostReader,
    HostRuntimeContext,
    InstallerRuntime,
    PathStat,
    SystemServerRemover,
    SystemToolkitInstaller,
    ToolkitCatalogRegistry,
    ToolkitManifest,
    TransportFailure,
    execute_installer_request,
    manifest_to_install_spec,
)
from stackhand.inference import (
    ContextBudgetResult,
    NotSent,
    PreparedRequest,
    Reply,
    ScriptedAttemptClient,
    ScriptedProvenance,
    ScriptedStep,
    ScriptedStepInput,
    SessionCallBudget,
    TurnRunner,
    get_build_profile,
    make_scripted_failure,
    make_scripted_raw_reply,
    make_scripted_tool_reply,
)

SHARED_QUESTION_LIMIT_OBSERVATION_ID = "obs-shared-question-limit-02-chain03"

# Canonical mapping from every v0.5 system leaf to its E-F06 acceptance check ID.
SYSTEM_LEAF_ACCEPTANCE_MAP: dict[str, str] = {
    "system/infra-failure/04-three-invalid-calls": "F06-T01",
    "system/chat-limit/02-ten-over-limit-calls": "F06-T01",
    "system/chat-limit/01-third-answer-closes-chat": "F06-T02",
    "system/chat-limit/03-curator-last-card-and-deny": "F06-T03/F06-T04",
    "system/infra-failure/03-context-window-overflow": "F06-T05",
    "system/model-budget/cap": "F06-T05",
    "system/progress/01-status-messages": "F06-T06",
    "system/stop/01-stop-button": "F06-T06",
    "system/infra-failure/01-engine-or-storage-down": "F06-T07",
    "system/infra-failure/02-handle-exception-vs-unreachable": "F06-T07",
    "init/e2e/bad-ssh/01-ssh-port-closed": "F06-T08",
    "init/e2e/bad-ssh/02-ssh-key-rejected": "F06-T08",
    "system/add/insufficient-rights": "F06-T08",
    "system/add/access-lost": "F06-T08",
    "system/add/install-failure": "F06-T09",
    "main/node-isolate/orchestrator/limits/02-ask-user-exhausted": "F06-T12",
    "system/delete/01-delete-button": "F06-T18",
    "system/delete/unreachable": "F06-T18",
    "system/memory/readd": "F06-T18",
}


def acceptance_id_for_system_variant(test_id: str, variant: str) -> str:
    """Resolve exact E-F06 acceptance check ID (e.g. ``F06-T03`` vs ``F06-T04``)."""
    if test_id == "system/chat-limit/03-curator-last-card-and-deny":
        return "F06-T04" if variant == "C" else "F06-T03"
    return SYSTEM_LEAF_ACCEPTANCE_MAP.get(test_id, "F06-SYS")


# ---------------------------------------------------------------------------
# Public Dataclasses
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class SystemVariantSpec:
    """Pre-run fixed applicability record for one v0.5 system variant."""

    test_id: str
    variant: str
    test_hash: str
    acceptance_id: str
    title: str
    applicable: bool = True

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _compact_event_for_observation(ev: Mapping[str, Any]) -> dict[str, Any]:
    """Strip repeated full-prompt blobs from ``model.started`` so ``observations.jsonl`` stays compact & auditable."""
    out = dict(ev)
    if out.get("kind") == "model.started" and isinstance(out.get("payload"), Mapping):
        payload = dict(out["payload"])
        for blob_key in ("input", "sent_http_json"):
            raw_blob = payload.get(blob_key)
            if isinstance(raw_blob, Mapping) and ("messages" in raw_blob or "tools" in raw_blob):
                msgs = raw_blob.get("messages")
                tools = raw_blob.get("tools")
                payload[blob_key] = {
                    "model": raw_blob.get("model"),
                    "messages_count": len(msgs) if isinstance(msgs, Sequence) else 0,
                    "tools_count": len(tools) if isinstance(tools, Sequence) else 0,
                    "sha256": hashlib.sha256(
                        json.dumps(raw_blob, ensure_ascii=False, sort_keys=True).encode("utf-8")
                    ).hexdigest(),
                }
        out["payload"] = payload
    return out


@dataclass(frozen=True)
class SystemVariantResult:
    """Auditable outcome of executing one v0.5 system variant through real production graphs."""

    test_id: str
    variant: str
    test_hash: str
    acceptance_id: str
    status: OutcomeStatus
    observation_id: str
    reason: str | None = None
    is_fixture: bool = True
    fixture_ref: str | None = None
    session_ids: tuple[str, ...] = ()
    completeness_verified: bool = True
    pre_cleanup_exported: bool = False
    shared_with: tuple[str, ...] = ()
    details: dict[str, Any] = field(default_factory=dict)
    events: tuple[dict[str, Any], ...] = ()
    scope_proofs: tuple[dict[str, Any], ...] = ()

    def to_system_outcome_record(self, *, repeat: int = 1) -> SystemOutcomeRecord:
        return SystemOutcomeRecord(
            test_id=self.test_id,
            test_hash=self.test_hash,
            variant=self.variant,
            repeat=repeat,
            status=self.status,
            reason=self.reason,
            details={
                "acceptance_id": self.acceptance_id,
                "observation_id": self.observation_id,
                "is_fixture": self.is_fixture,
                "fixture_ref": self.fixture_ref,
                "session_ids": list(self.session_ids),
                "completeness_verified": self.completeness_verified,
                "pre_cleanup_exported": self.pre_cleanup_exported,
                "shared_with": list(self.shared_with),
                **self.details,
            },
        )

    def to_observation_record(self, *, repeat: int = 1, seed: int = 1) -> dict[str, Any]:
        rec: dict[str, Any] = {
            "observation_id": self.observation_id,
            "test_id": self.test_id,
            "test_hash": self.test_hash,
            "variant": self.variant,
            "repeat": repeat,
            "seed": seed,
            "kind": "system",
            "acceptance_id": self.acceptance_id,
            "is_fixture": self.is_fixture,
            "fixture_ref": self.fixture_ref,
            "session_ids": list(self.session_ids),
            "shared_with": list(self.shared_with),
            "completeness": {
                "complete": self.completeness_verified,
                "reason": None if self.completeness_verified else (self.reason or "incomplete_scope"),
            },
            "scope_proofs": list(self.scope_proofs),
            "new_events": [_compact_event_for_observation(ev) for ev in self.events],
            "system_outcome": self.to_system_outcome_record(repeat=repeat).to_dict(),
            "metric_observations": [],
        }
        assert_no_secrets(rec)
        return rec

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class SystemSuiteReport:
    """Aggregate report over all executed v0.5 system checks."""

    applicable_specs: tuple[SystemVariantSpec, ...]
    results: tuple[SystemVariantResult, ...]
    total_applicable: int
    executed: int
    passed: int
    failed: int
    incomplete: int
    missing_mandatory: tuple[tuple[str, str], ...]
    release_blocked: bool
    release_incomplete: bool
    shared_observation_ids: dict[str, tuple[str, ...]] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "total_applicable": self.total_applicable,
            "executed": self.executed,
            "passed": self.passed,
            "failed": self.failed,
            "incomplete": self.incomplete,
            "missing_mandatory": [[tid, var] for tid, var in self.missing_mandatory],
            "release_blocked": self.release_blocked,
            "release_incomplete": self.release_incomplete,
            "shared_observation_ids": {k: list(v) for k, v in self.shared_observation_ids.items()},
            "applicable_specs": [s.to_dict() for s in self.applicable_specs],
            "results": [
                {
                    "test_id": r.test_id,
                    "variant": r.variant,
                    "test_hash": r.test_hash,
                    "acceptance_id": r.acceptance_id,
                    "status": r.status,
                    "observation_id": r.observation_id,
                    "reason": r.reason,
                    "is_fixture": r.is_fixture,
                    "fixture_ref": r.fixture_ref,
                    "session_ids": list(r.session_ids),
                    "completeness_verified": r.completeness_verified,
                    "pre_cleanup_exported": r.pre_cleanup_exported,
                    "shared_with": list(r.shared_with),
                    "details": r.details,
                }
                for r in self.results
            ],
        }


# ---------------------------------------------------------------------------
# Reusable Production Helpers (VirtualHostReader, LocalSSH, Clock, Seed, Budgets)
# ---------------------------------------------------------------------------


def make_step_clock(
    start: datetime | None = None,
    *,
    step_s: float = 1.0,
) -> Callable[[], datetime]:
    """Monotonic deterministic UTC clock for reproducible journal timestamps."""
    base = start or datetime(2026, 10, 27, 10, 0, 0, tzinfo=UTC)
    counter = [0]

    def _now() -> datetime:
        ts = base + timedelta(seconds=step_s * counter[0])
        counter[0] += 1
        return ts

    return _now


def generate_self_signed_cert_pem(
    common_name: str,
    not_before: datetime,
    not_after: datetime,
    *,
    issuer_cn: str | None = None,
) -> bytes:
    """Generate a real self-signed X.509 PEM certificate with exact UTC validity dates."""
    key = ed25519.Ed25519PrivateKey.generate()
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, common_name)])
    issuer = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, issuer_cn)]) if issuer_cn else subject
    cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(issuer)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(not_before.astimezone(UTC))
        .not_valid_after(not_after.astimezone(UTC))
        .sign(private_key=key, algorithm=None)
    )
    return cert.public_bytes(serialization.Encoding.PEM)


def make_jsonl(records: Sequence[Mapping[str, Any]]) -> str:
    """Serialize Telegraf observation records to canonical newline-delimited JSON."""
    return "".join(json.dumps(r, ensure_ascii=False, separators=(",", ":")) + "\n" for r in records)


def make_sample_volumes_jsonl(
    *,
    now: datetime | None = None,
    host_name: str = "srv-1c",
) -> str:
    """Build valid Telegraf JSONL ``volumes.jsonl`` spanning 16 days for real ``host.volumes_usage``."""
    end = (now or datetime(2026, 10, 27, 10, 0, 0, tzinfo=UTC)).astimezone(UTC)
    records: list[dict[str, Any]] = []
    # 16 days @ 1h step (385 points) -> continuous coverage across 14d+ window!
    total_bytes = 200 * 1024**3
    for idx in range(16 * 24 + 1):
        ts_dt = end - timedelta(hours=16 * 24 - idx)
        ts = int(ts_dt.timestamp())
        used_pct = round(68.0 + (idx / (16 * 24)) * 13.0, 2)  # 68% -> 81%
        used = int(total_bytes * (used_pct / 100.0))
        free = total_bytes - used
        records.append(
            {
                "name": "disk",
                "tags": {
                    "host": host_name,
                    "kind": "metric",
                    "src": "volumes",
                    "v": "1",
                    "path": "/var/lib/postgresql",
                    "device": "vda1",
                    "fstype": "ext4",
                },
                "fields": {
                    "total": total_bytes,
                    "used": used,
                    "free": free,
                    "used_percent": used_pct,
                },
                "timestamp": ts,
            }
        )
    return make_jsonl(records)


def make_sample_cpu_mem_jsonl(
    *,
    now: datetime | None = None,
    host_name: str = "srv-1c",
    days: int = 8,
    base_cpu: float = 32.0,
    peak_cpu: float = 84.5,
) -> tuple[str, str, str]:
    """Build valid Telegraf JSONL ``cpu.jsonl``, ``mem.jsonl``, ``diskio.jsonl`` for ``host.load_profile``/``host.load_peaks``."""
    end = (now or datetime(2026, 10, 27, 10, 0, 0, tzinfo=UTC)).astimezone(UTC)
    cpu_recs: list[dict[str, Any]] = []
    mem_recs: list[dict[str, Any]] = []
    diskio_recs: list[dict[str, Any]] = []
    step_min = 5
    total_steps = days * 24 * (60 // step_min)
    start = end - timedelta(minutes=total_steps * step_min)
    mem_total = 4 * 1024**3
    for i in range(total_steps + 1):
        ts_dt = start + timedelta(minutes=i * step_min)
        ts = int(ts_dt.timestamp())
        # Inject recognizable midday peak
        is_peak = ts_dt.hour == 12 and ts_dt.minute in (0, 5, 10)
        usage_active = peak_cpu if is_peak else base_cpu + (ts_dt.hour % 6) * 2.5
        usage_user = round(usage_active * 0.7, 2)
        usage_system = round(usage_active * 0.2, 2)
        usage_iowait = round(usage_active * 0.1, 2)
        usage_idle = round(max(0.0, 100.0 - usage_active), 2)
        cpu_recs.append(
            {
                "name": "cpu",
                "tags": {
                    "host": host_name,
                    "kind": "metric",
                    "src": "cpu",
                    "v": "1",
                    "cpu": "cpu-total",
                },
                "fields": {
                    "usage_active": usage_active,
                    "usage_user": usage_user,
                    "usage_system": usage_system,
                    "usage_iowait": usage_iowait,
                    "usage_idle": usage_idle,
                },
                "timestamp": ts,
            }
        )
        mem_used_pct = 62.5 if not is_peak else 78.0
        mem_used = int(mem_total * mem_used_pct / 100.0)
        mem_recs.append(
            {
                "name": "mem",
                "tags": {"host": host_name, "kind": "metric", "src": "mem", "v": "1"},
                "fields": {
                    "total": mem_total,
                    "used": mem_used,
                    "available": mem_total - mem_used,
                    "used_percent": mem_used_pct,
                },
                "timestamp": ts,
            }
        )
        diskio_recs.append(
            {
                "name": "diskio",
                "tags": {
                    "host": host_name,
                    "kind": "metric",
                    "src": "diskio",
                    "v": "1",
                    "name": "vda",
                },
                "fields": {
                    "reads": 100 + i * 10,
                    "writes": 200 + i * 20,
                    "read_bytes": (100 + i * 10) * 4096,
                    "write_bytes": (200 + i * 20) * 4096,
                    "io_time": 500 + i * 25,
                },
                "timestamp": ts,
            }
        )
    return make_jsonl(cpu_recs), make_jsonl(mem_recs), make_jsonl(diskio_recs)


def make_sample_backup_files_jsonl(
    *,
    snapshot_ts: datetime | None = None,
    backup_dir: str = "/mnt/nas/pg",
    filename: str = "base.dump",
    file_mtime: datetime | None = None,
    size_bytes: int = 536_870_912,
    host_name: str = "srv-1c",
) -> str:
    """Build valid Telegraf JSONL ``backup_files.jsonl`` snapshot for real ``host.backup_files``."""
    snap_dt = (snapshot_ts or datetime(2026, 10, 27, 9, 0, 0, tzinfo=UTC)).astimezone(UTC)
    mtime_dt = (file_mtime or datetime(2026, 10, 27, 2, 10, 0, tzinfo=UTC)).astimezone(UTC)
    full_path = posixpath.join(backup_dir.rstrip("/"), filename)
    files_payload = [
        {
            "name": filename,
            "path": full_path,
            "size_bytes": size_bytes,
            "mtime": int(mtime_dt.timestamp()),
        }
    ]
    return make_jsonl(
        [
            {
                "name": "backup_files",
                "tags": {
                    "host": host_name,
                    "kind": "snapshot",
                    "src": "backup_files",
                    "v": "1",
                    "path": backup_dir,
                    "target": backup_dir,
                },
                "fields": {
                    "status": "ok",
                    "file_count": 1,
                    "total_bytes": size_bytes,
                    "latest_mtime": int(mtime_dt.timestamp()),
                    "files_json": json.dumps(files_payload, ensure_ascii=False),
                },
                "timestamp": int(snap_dt.timestamp()),
            }
        ]
    )


class VirtualHostSession:
    """In-memory ``HostSession`` duck-type for deterministic execution of all 36 real ``H-P5`` handles."""

    def __init__(self, reader: VirtualHostReader) -> None:
        self._reader = reader

    async def close(self) -> None:
        return None

    async def stat_path(self, path: str, *, follow_symlinks: bool = True) -> PathStat:
        _ = follow_symlinks
        norm = posixpath.normpath(path)
        self._reader.check_read_hook("stat_path", norm)
        if norm in self._reader.files:
            content = self._reader.files[norm]
            mtime = self._reader.mtimes.get(norm, datetime(2026, 10, 27, 9, 0, 0, tzinfo=UTC))
            return PathStat(
                exists=True,
                kind="file",
                size_bytes=len(content),
                mtime=mtime,
                mode=stat_mod.S_IFREG | 0o644,
            )
        prefix = norm.rstrip("/") + "/"
        if norm in self._reader.dirs or any(p.startswith(prefix) for p in self._reader.files):
            return PathStat(
                exists=True,
                kind="directory",
                size_bytes=4096,
                mtime=datetime(2026, 10, 27, 9, 0, 0, tzinfo=UTC),
                mode=stat_mod.S_IFDIR | 0o755,
            )
        return PathStat(exists=False, kind=None, size_bytes=None, mtime=None, mode=None)

    async def list_dir(self, path: str) -> list[DirEntry]:
        norm = posixpath.normpath(path)
        self._reader.check_read_hook("list_dir", norm)
        prefix = "/" if norm == "/" else norm.rstrip("/") + "/"
        seen: dict[str, DirEntry] = {}
        exists = norm in self._reader.dirs
        for fpath, raw in self._reader.files.items():
            if not fpath.startswith(prefix):
                continue
            exists = True
            rest = fpath[len(prefix) :]
            if "/" not in rest:
                mtime = self._reader.mtimes.get(fpath, datetime(2026, 10, 27, 9, 0, 0, tzinfo=UTC))
                seen[rest] = DirEntry(
                    name=rest,
                    path=fpath,
                    kind="file",
                    size_bytes=len(raw),
                    mtime=mtime,
                    mode=stat_mod.S_IFREG | 0o644,
                )
            else:
                sub = rest.split("/", 1)[0]
                if sub not in seen:
                    seen[sub] = DirEntry(
                        name=sub,
                        path=posixpath.join(norm, sub),
                        kind="directory",
                        size_bytes=4096,
                        mtime=datetime(2026, 10, 27, 9, 0, 0, tzinfo=UTC),
                        mode=stat_mod.S_IFDIR | 0o755,
                    )
        if not exists:
            raise TransportFailure("source-missing", f"Каталог {norm} не найден.", "Проверьте путь.")
        return [seen[k] for k in sorted(seen.keys())]

    async def read_file(self, path: str, *, max_bytes: int | None = None) -> bytes:
        norm = posixpath.normpath(path)
        self._reader.check_read_hook("read_file", norm)
        if norm not in self._reader.files:
            raise TransportFailure("source-missing", f"Файл {norm} не найден.", "Проверьте путь.")
        raw = self._reader.files[norm]
        return raw[:max_bytes] if max_bytes is not None else raw

    async def run_fixed(self, argv: tuple[str, ...]) -> CommandResult:
        cmd_str = " ".join(argv)
        self._reader.check_read_hook("run_fixed", cmd_str)
        self._reader.recorded_commands.append(argv)
        if argv in self._reader.commands:
            rc, out, err = self._reader.commands[argv]
            return CommandResult(argv=argv, exit_status=rc, stdout=out, stderr=err)
        if cmd_str in self._reader.command_strings:
            rc, out, err = self._reader.command_strings[cmd_str]
            return CommandResult(argv=argv, exit_status=rc, stdout=out, stderr=err)
        prog = posixpath.basename(argv[0])
        if prog in self._reader.binary_defaults:
            rc, out, err = self._reader.binary_defaults[prog]
            return CommandResult(argv=argv, exit_status=rc, stdout=out, stderr=err)
        return CommandResult(argv=argv, exit_status=0, stdout="", stderr="")


class VirtualHostReader(HostReader):
    """Deterministic in-memory ``HostReader`` running ALL 36 real ``H-P5`` handles with fault injection."""

    def __init__(
        self,
        *,
        host: str = "10.0.1.12",
        user: str = "evalbot",
        files: Mapping[str, str | bytes] | None = None,
        dirs: Iterable[str] = (),
        commands: Mapping[tuple[str, ...], tuple[int, str, str]] | None = None,
        command_strings: Mapping[str, tuple[int, str, str]] | None = None,
        binary_defaults: Mapping[str, tuple[int, str, str]] | None = None,
        fail_before_delegate: TransportFailure | None = None,
        fail_open_session: TransportFailure | None = None,
        fail_after_reads: int | None = None,
        fail_after_reads_error: TransportFailure | None = None,
        retry_delay_s: float = 5.0,
        simulate_retry_sleep: bool = False,
        on_open_session: Callable[[int], Awaitable[None]] | None = None,
    ) -> None:
        conn = Connection(
            host=host,
            user=user,
            private_key="VIRTUAL-EVAL-TEST-KEY",
            known_hosts="/dev/null",
            port=22,
        )
        super().__init__(conn, retry_delay_s=retry_delay_s)
        self.files: dict[str, bytes] = {}
        self.mtimes: dict[str, datetime] = {}
        self.dirs: set[str] = {posixpath.normpath(d) for d in dirs}
        for p, v in (files or {}).items():
            self.write_file(p, v)
        self.commands: dict[tuple[str, ...], tuple[int, str, str]] = dict(commands or {})
        self.command_strings: dict[str, tuple[int, str, str]] = dict(command_strings or {})
        self.binary_defaults: dict[str, tuple[int, str, str]] = dict(binary_defaults or {})
        self.fail_before_delegate = fail_before_delegate
        self.fail_open_session = fail_open_session
        self.fail_after_reads = fail_after_reads
        self.fail_after_reads_error = fail_after_reads_error
        self.simulate_retry_sleep = simulate_retry_sleep
        self.on_open_session = on_open_session

        self.connect_attempts: list[dict[str, Any]] = []
        self.open_session_calls: int = 0
        self.read_ops: list[tuple[str, str]] = []
        self.recorded_commands: list[tuple[str, ...]] = []
        self._session_count_since_start: int = 0

    def write_file(
        self,
        path: str,
        content: str | bytes,
        *,
        mtime: datetime | None = None,
    ) -> None:
        norm = posixpath.normpath(path)
        self.files[norm] = content.encode("utf-8") if isinstance(content, str) else bytes(content)
        if mtime is not None:
            self.mtimes[norm] = mtime.astimezone(UTC)
        parent = posixpath.dirname(norm)
        while parent and parent != "/":
            self.dirs.add(parent)
            parent = posixpath.dirname(parent)
        self.dirs.add("/")

    def check_read_hook(self, op: str, target: str) -> None:
        self.read_ops.append((op, target))

    async def before_delegate(self, timeout_s: float = 30.0) -> None:
        _ = timeout_s
        if self.fail_before_delegate is not None:
            for attempt in (1, 2):
                self.connect_attempts.append(
                    {
                        "attempt": attempt,
                        "phase": "before_delegate",
                        "retry_delay_s": self.retry_delay_s if attempt == 1 else 0.0,
                        "host": self.connection.host,
                    }
                )
                if attempt == 1 and self.simulate_retry_sleep and self.retry_delay_s > 0:
                    await asyncio.sleep(self.retry_delay_s)
            raise self.fail_before_delegate
        self.connect_attempts.append(
            {"attempt": 1, "phase": "before_delegate", "retry_delay_s": 0.0, "host": self.connection.host}
        )

    @asynccontextmanager
    async def open_session(self, timeout_s: float = 30.0) -> AsyncIterator[Any]:
        _ = timeout_s
        self.open_session_calls += 1
        self._session_count_since_start += 1
        if self.on_open_session is not None:
            await self.on_open_session(self.open_session_calls)
        if self.fail_open_session is not None:
            for attempt in (1, 2):
                self.connect_attempts.append(
                    {
                        "attempt": attempt,
                        "phase": "open_session",
                        "retry_delay_s": self.retry_delay_s if attempt == 1 else 0.0,
                        "host": self.connection.host,
                    }
                )
            raise self.fail_open_session
        if (
            self.fail_after_reads is not None
            and self._session_count_since_start > self.fail_after_reads
        ):
            for attempt in (1, 2):
                self.connect_attempts.append(
                    {
                        "attempt": attempt,
                        "phase": "open_session_revoked",
                        "retry_delay_s": self.retry_delay_s if attempt == 1 else 0.0,
                        "host": self.connection.host,
                    }
                )
            raise (
                self.fail_after_reads_error
                or TransportFailure(
                    "auth-rejected",
                    "Доступ по SSH был отозван во время осмотра.",
                    "Проверьте учётную запись и SSH-ключ на хосте.",
                )
            )
        yield VirtualHostSession(self)


def build_default_inspection_reader(
    *,
    host: str = "10.0.1.12",
    backup_dir: str = "/mnt/nas/pg",
    fail_after_reads: int | None = None,
    on_open_session: Callable[[int], Awaitable[None]] | None = None,
) -> VirtualHostReader:
    """Build a rich ``VirtualHostReader`` answering all 12 ``insp.*`` handles cleanly."""
    reader = VirtualHostReader(
        host=host,
        files={
            "/etc/os-release": 'PRETTY_NAME="Ubuntu 22.04.4 LTS"\nID=ubuntu\nVERSION_ID="22.04"\n',
            "/proc/cpuinfo": "processor\t: 0\nmodel name\t: Virtual CPU\n\nprocessor\t: 1\nmodel name\t: Virtual CPU\n",
            "/proc/meminfo": "MemTotal:        4046848 kB\nMemAvailable:    2900000 kB\n",
            "/etc/fstab": f"10.0.1.40:/srv/nas/pg {backup_dir} nfs defaults 0 0\n",
            "/etc/cron.d/pg-backup": f"0 2 * * * postgres /usr/bin/pg_dump -Fc buh > {backup_dir}/base.dump\n",
            f"{backup_dir}/base.dump": b"PGDMP-TEST-BACKUP-CONTENT",
        },
        dirs=["/var/log/stackhand", "/etc/cron.d", backup_dir],
        commands={
            ("/usr/bin/id", "-u"): (0, "1001\n", ""),
            ("/bin/id", "-u"): (0, "1001\n", ""),
            ("/usr/bin/id", "-un"): (0, "evalbot\n", ""),
            ("/usr/bin/id", "-Gn"): (0, "evalbot sudo\n", ""),
        },
        binary_defaults={
            "uname": (0, "5.15.0-100-generic\n", ""),
            "lsblk": (0, '{"blockdevices":[{"name":"vda","size":"40G","type":"disk"}]}\n', ""),
            "df": (
                0,
                "Filesystem      Size  Used Avail Use% Mounted on\n/dev/vda1        40G   12G   28G  30% /\n",
                "",
            ),
            "systemctl": (0, "postgresql.service loaded active running PostgreSQL\n", ""),
            "ss": (0, "Netid State Recv-Q Send-Q Local Address:Port Peer Address:Port\ntcp LISTEN 0 128 0.0.0.0:22 0.0.0.0:*\n", ""),
            "id": (0, "1001\n", ""),
            "sudo": (0, "/usr/local/libexec/stackhand-h05-probe\n", ""),
            "dpkg-query": (0, "postgresql\t16.2\n", ""),
            "systemd-detect-virt": (0, "kvm\n", ""),
        },
        fail_after_reads=fail_after_reads,
        on_open_session=on_open_session,
    )
    return reader


class ControlledContextGate:
    """Deterministic ``ContextGateProtocol`` enforcing exact ``input_tokens + reserve <= num_ctx``."""

    def __init__(
        self,
        *,
        num_ctx: int = 65536,
        num_predict: int = 8192,
        token_counts: Sequence[int] | None = None,
        default_tokens: int = 1024,
    ) -> None:
        self.num_ctx = num_ctx
        self.num_predict = num_predict
        self._counts = list(token_counts or ())
        self._default_tokens = default_tokens
        self._profile = get_build_profile("qwen38-27b")
        self.checked_counts: list[tuple[int, bool]] = []

    def check_prepared(
        self,
        prepared: PreparedRequest,
        *,
        num_ctx: int | None = None,
        num_predict: int | None = None,
    ) -> ContextBudgetResult:
        effective_ctx = num_ctx if num_ctx is not None else self.num_ctx
        effective_reserve = num_predict if num_predict is not None else self.num_predict
        max_input = effective_ctx - effective_reserve
        tok = self._counts.pop(0) if self._counts else self._default_tokens
        allowed = tok <= max_input
        self.checked_counts.append((tok, allowed))
        body_text = prepared.body.decode("utf-8")
        body_sha = hashlib.sha256(prepared.body).hexdigest()
        return ContextBudgetResult(
            allowed=allowed,
            prepared=prepared,
            rendered_prompt=body_text,
            rendered_sha256=body_sha,
            request_body_sha256=body_sha,
            input_tokens=tok,
            output_reserve=effective_reserve,
            num_ctx=effective_ctx,
            max_input_tokens=max_input,
            not_sent=None
            if allowed
            else NotSent(reason="context_overflow", input_tokens=tok, attempts_sent=0),
            profile=self._profile,
        )


class TrackingRightsRechecker:
    """Deterministic ``RightsRechecker`` tracking all card-pre-check calls."""

    def __init__(self, *, ok: bool = True, detail: str = "") -> None:
        self.ok = ok
        self.detail = detail
        self.calls: list[tuple[str, tuple[str, ...]]] = []

    async def recheck(
        self,
        credentials: TransportCredentials,
        supported_tags: Sequence[str],
    ) -> RightsRecheckResult:
        self.calls.append((credentials.ip, tuple(supported_tags)))
        return RightsRecheckResult(ok=self.ok, detail=self.detail)


class TrackingReconcilableInstaller:
    """Pluggable ``ReconcilableToolkitInstaller`` tracking installs, rollbacks, and host diffs.

    Designed to accept real ``H-P6`` ``H13`` implementations seamlessly at the exact same protocol.
    """

    def __init__(
        self,
        *,
        outcome: Literal["ready", "failed_clean", "failed_residual"] = "ready",
        residual: tuple[str, ...] = (),
        failure_step: str | None = None,
        warning: str | None = None,
        install_started: asyncio.Event | None = None,
        install_release: asyncio.Event | None = None,
        observed: str = "2026-10-27T10:05:00Z",
    ) -> None:
        self.outcome = outcome
        self.residual = residual
        self.failure_step = failure_step
        self.warning = warning
        self.install_started = install_started
        self.install_release = install_release
        self.observed = observed
        self.install_calls: list[tuple[str, str]] = []
        self.compensate_calls: list[tuple[str, str]] = []
        self.reconcile_calls: list[tuple[str, str]] = []
        self.last_receipt: InstallReceipt | None = None
        self.recorded_intents: list[InstallIntent] = []

    async def install(
        self,
        *,
        intent: InstallIntent,
        credentials: TransportCredentials,
    ) -> InstallReceipt:
        _ = credentials
        self.install_calls.append((intent.operation_id, intent.server_id))
        self.recorded_intents.append(intent)
        if self.install_started is not None:
            self.install_started.set()
        if self.install_release is not None:
            await self.install_release.wait()

        if self.outcome == "ready":
            supported = [t for t in intent.tags if not str(t).startswith("unsupported:")]
            recs: list[dict[str, Any]] = [
                {
                    "profile": "host",
                    "src": "cpu",
                    "kind": "periodic",
                    "v": "1",
                    "observed": self.observed,
                    "new_write": True,
                }
            ]
            if any(t == "docker" for t in supported):
                recs.append(
                    {
                        "profile": "docker",
                        "src": "container_events",
                        "kind": "event",
                        "v": "1",
                        "observed": self.observed,
                        "new_write": True,
                    }
                )
            if any(t == "web" or str(t).startswith("web/") for t in supported):
                recs.append(
                    {
                        "profile": "web",
                        "src": "web_probes",
                        "kind": "periodic",
                        "v": "1",
                        "observed": self.observed,
                        "new_write": True,
                    }
                )
            receipt = InstallReceipt(
                operation_id=intent.operation_id,
                server_id=intent.server_id,
                outcome="ready",
                records=tuple(recs),
                applied=(
                    "/etc/telegraf/telegraf.d/stackhand.conf",
                    "/etc/stackhand/manifest.json",
                    "telegraf.service",
                ),
                residual=(),
            )
        elif self.outcome == "failed_clean":
            # Simulates mandatory source startup failure after file write + automatic rollback!
            self.compensate_calls.append((intent.operation_id, intent.server_id))
            receipt = InstallReceipt(
                operation_id=intent.operation_id,
                server_id=intent.server_id,
                outcome="failed_clean",
                records=(),
                applied=(
                    "/etc/telegraf/telegraf.d/stackhand.conf",
                    "/etc/stackhand/manifest.json",
                ),
                residual=(),
                failure_step=self.failure_step or "mandatory_source_start",
                warning=self.warning
                or "Обязательный источник не запустился; выполнен штатный откат, хост очищен.",
            )
        else:
            self.compensate_calls.append((intent.operation_id, intent.server_id))
            remnants = self.residual or ("/etc/telegraf/telegraf.d/stackhand.conf",)
            receipt = InstallReceipt(
                operation_id=intent.operation_id,
                server_id=intent.server_id,
                outcome="failed_residual",
                records=(),
                applied=(
                    "/etc/telegraf/telegraf.d/stackhand.conf",
                    "/etc/stackhand/manifest.json",
                ),
                residual=remnants,
                failure_step=self.failure_step or "mandatory_source_start",
                warning=self.warning
                or (
                    "Обязательный источник не запустился; откат выполнен частично, "
                    f"остались заблокированные файлы: {', '.join(remnants)}."
                ),
            )
        self.last_receipt = receipt
        return receipt

    async def reconcile_install(
        self,
        *,
        intent: InstallIntent,
        credentials: TransportCredentials,
    ) -> InstallReceipt:
        _ = credentials
        self.reconcile_calls.append((intent.operation_id, intent.server_id))
        if self.last_receipt is not None:
            return self.last_receipt
        return InstallReceipt(
            operation_id=intent.operation_id,
            server_id=intent.server_id,
            outcome="failed_clean",
            failure_step="reconcile_not_found",
        )

    async def compensate_install(
        self,
        *,
        intent: InstallIntent,
        credentials: TransportCredentials,
    ) -> CompensationReceipt:
        _ = credentials
        self.compensate_calls.append((intent.operation_id, intent.server_id))
        if self.residual:
            return CompensationReceipt(outcome="partial", residual=self.residual)
        return CompensationReceipt(outcome="cleaned", residual=())

    async def compensate(
        self,
        *,
        intent: InstallIntent,
        credentials: TransportCredentials,
    ) -> tuple[str, tuple[str, ...]]:
        comp = await self.compensate_install(intent=intent, credentials=credentials)
        return comp.outcome, comp.residual


class TrackingServerRemover:
    """Pluggable ``ServerRemover`` (ready for ``H-P6`` ``H14``) supporting reachable & unreachable hosts."""

    def __init__(
        self,
        *,
        reachable: bool = True,
        residual: tuple[str, ...] = (),
        warning: str | None = None,
    ) -> None:
        self.reachable = reachable
        self.residual = residual
        self.warning = warning
        self.calls: list[dict[str, Any]] = []

    async def remove(
        self,
        *,
        server_id: str,
        operation_id: str,
        manifest_version: str,
        credentials: TransportCredentials,
        tags: tuple[str, ...] = (),
    ) -> ServerRemovalResult:
        self.calls.append(
            {
                "server_id": server_id,
                "operation_id": operation_id,
                "manifest_version": manifest_version,
                "ip": credentials.ip,
                "tags": list(tags),
            }
        )
        if not self.reachable:
            return ServerRemovalResult(
                host_reachable=False,
                cleanup_outcome="host_unreachable",
                residual=self.residual,
                warning=self.warning,
            )
        return ServerRemovalResult(
            host_reachable=True,
            cleanup_outcome="partial" if self.residual else "cleaned",
            residual=self.residual,
            warning=self.warning,
        )


def host_only_manifest_spec(manifest_version: str = "v0.4-min") -> InstallManifestSpec:
    return InstallManifestSpec(
        manifest_version=manifest_version,
        supported_tags=("host",),
        required_sources=(
            RequiredSourceSpec(profile="host", src="cpu", kind="periodic", v="1"),
        ),
    )


# ---------------------------------------------------------------------------
# Real H-P6 (H13 SystemToolkitInstaller + H14 SystemServerRemover) Sandboxed Harness
# ---------------------------------------------------------------------------


def _build_h13_ready_records_for_manifest(
    manifest: ToolkitManifest,
    *,
    ts_s: int,
    cpu_active: float = 24.0,
) -> dict[str, bytes]:
    """Emit valid Telegraf 1.40 JSONL first records for every active source in ``manifest``."""
    v = manifest.toolkit_version
    out: dict[str, list[bytes]] = {src: [] for src in manifest.active_sources}

    def _line(obj: Mapping[str, Any]) -> bytes:
        return (json.dumps(obj, ensure_ascii=False) + "\n").encode("utf-8")

    if "cpu" in out:
        out["cpu"].append(
            _line(
                {
                    "name": "cpu",
                    "tags": {"cpu": "cpu-total", "kind": "metric", "src": "cpu", "v": v},
                    "fields": {
                        "usage_active": cpu_active,
                        "usage_idle": round(100.0 - cpu_active, 2),
                        "usage_user": round(cpu_active * 0.7, 2),
                        "usage_system": round(cpu_active * 0.3, 2),
                    },
                    "timestamp": ts_s,
                }
            )
        )
    if "mem" in out:
        out["mem"].append(
            _line(
                {
                    "name": "mem",
                    "tags": {"kind": "metric", "src": "mem", "v": v},
                    "fields": {
                        "total": 4_294_967_296,
                        "used": 1_073_741_824,
                        "available": 3_221_225_472,
                        "free": 2_147_483_648,
                        "used_percent": 25.0,
                        "available_percent": 75.0,
                    },
                    "timestamp": ts_s,
                }
            )
        )
    if "diskio" in out:
        out["diskio"].append(
            _line(
                {
                    "name": "diskio",
                    "tags": {"name": "vda", "kind": "metric", "src": "diskio", "v": v},
                    "fields": {
                        "io_time": 1200,
                        "weighted_io_time": 1200,
                        "read_bytes": 40960,
                        "write_bytes": 81920,
                        "reads": 10,
                        "writes": 20,
                    },
                    "timestamp": ts_s,
                }
            )
        )
    if "process" in out:
        out["process"].append(
            _line(
                {
                    "name": "procstat",
                    "tags": {"process_name": "python3", "kind": "metric", "src": "process", "v": v},
                    "fields": {
                        "pid": 1234,
                        "created_at": ts_s - 600,
                        "cpu_usage": 3.5,
                        "memory_rss": 64_000_000,
                        "disk_read_bytes": 1024,
                        "disk_write_bytes": 2048,
                    },
                    "timestamp": ts_s,
                }
            )
        )
    if "volumes" in out:
        out["volumes"].append(
            _line(
                {
                    "name": "disk",
                    "tags": {"device": "vda1", "path": "/", "kind": "metric", "src": "volumes", "v": v},
                    "fields": {
                        "total": 50_000_000_000,
                        "used": 12_000_000_000,
                        "free": 38_000_000_000,
                        "used_percent": 24.0,
                    },
                    "timestamp": ts_s,
                }
            )
        )
    if "dirs" in out:
        out["dirs"].append(
            _line(
                {
                    "name": "dirs",
                    "tags": {"dir": "/var/log", "path": "/var/log", "kind": "metric", "src": "dirs", "v": v},
                    "fields": {"count": 12, "incomplete": False, "size_bytes": 1_048_576},
                    "timestamp": ts_s,
                }
            )
        )
    if "jobs" in out:
        out["jobs"].append(
            _line(
                {
                    "name": "jobs",
                    "tags": {"kind": "snapshot", "src": "jobs", "v": v},
                    "fields": {"jobs_count": 0, "jobs_json": "[]", "snapshot_complete": True},
                    "timestamp": ts_s,
                }
            )
        )
    if "backup_files" in out:
        for entry in manifest.entries_for_src("backup_files"):
            if entry.target is not None:
                out["backup_files"].append(
                    _line(
                        {
                            "name": "backup_files",
                            "tags": {
                                "kind": "snapshot",
                                "path": entry.target,
                                "src": "backup_files",
                                "target": entry.target,
                                "v": v,
                            },
                            "fields": {
                                "status": "ok",
                                "file_count": 0,
                                "files_json": "[]",
                                "total_bytes": 0,
                            },
                            "timestamp": ts_s,
                        }
                    )
                )
    for ev_src in ("services", "auth", "log_errors", "job_runs"):
        if ev_src in out:
            out[ev_src].append(
                _line(
                    {
                        "name": "coverage",
                        "tags": {"kind": "event", "src": ev_src, "v": v},
                        "fields": {
                            "record_class": "coverage",
                            "state": "open",
                            "from": ts_s,
                            "through": ts_s,
                            "position": f"journald:cur-{ts_s}",
                        },
                        "timestamp": ts_s,
                    }
                )
            )
    if "web_probe" in out:
        for entry in manifest.entries_for_src("web_probe"):
            if entry.site is not None and entry.target is not None:
                out["web_probe"].append(
                    _line(
                        {
                            "name": "http_response",
                            "tags": {
                                "kind": "metric",
                                "src": "web_probe",
                                "site": entry.site,
                                "target": entry.target,
                                "v": v,
                            },
                            "fields": {
                                "http_response_code": 200,
                                "response_time": 0.012,
                                "result_code": 0,
                                "result_type": "success",
                            },
                            "timestamp": ts_s,
                        }
                    )
                )
    if "web_errors" in out:
        for idx, entry in enumerate(manifest.entries_for_src("web_errors")):
            out["web_errors"].append(
                _line(
                    {
                        "name": "coverage",
                        "tags": {
                            "kind": "event",
                            "src": "web_errors",
                            "site": entry.site or "default",
                            "input": entry.input_id or "main",
                            "v": v,
                        },
                        "fields": {
                            "record_class": "coverage",
                            "state": "open",
                            "from": ts_s + idx,
                            "through": ts_s + idx,
                            "position": f"file-100@{idx}",
                        },
                        "timestamp": ts_s + idx,
                    }
                )
            )
    if "container_resources" in out:
        out["container_resources"].append(
            _line(
                {
                    "name": "docker",
                    "tags": {"kind": "metric", "src": "container_resources", "v": v},
                    "fields": {"n_containers": 0, "n_containers_running": 0},
                    "timestamp": ts_s,
                }
            )
        )
    if "container_events" in out:
        out["container_events"].append(
            _line(
                {
                    "name": "coverage",
                    "tags": {"kind": "event", "src": "container_events", "v": v},
                    "fields": {
                        "record_class": "coverage",
                        "state": "open",
                        "from": ts_s,
                        "through": ts_s,
                        "position": f"docker-events@{ts_s}",
                    },
                    "timestamp": ts_s,
                }
            )
        )
    return {src: b"".join(lines) for src, lines in out.items() if lines}


class _DiskHostSession:
    """SFTP-compatible read-only session directly over a sandboxed ``root`` directory for H13 polling."""

    def __init__(self, root: Path) -> None:
        self._root = root
        self._conn = SimpleNamespace(run=self._run_stat)

    async def _run_stat(self, command: str, check: bool = False) -> Any:
        _ = check
        parts = command.split()
        if parts and parts[-1].startswith("/"):
            target = self._root / parts[-1].lstrip("/")
            if target.exists():
                st = target.stat()
                return SimpleNamespace(
                    exit_status=0,
                    stdout=f"{st.st_dev} {st.st_ino} {st.st_size} {int(st.st_mtime)}\n",
                    stderr="",
                )
        return SimpleNamespace(exit_status=1, stdout="", stderr="not found")

    async def list_dir(self, path: str) -> list[DirEntry]:
        norm = posixpath.normpath(path)
        target = self._root / norm.lstrip("/")
        if not target.is_dir():
            raise TransportFailure("source-missing", f"Каталог {norm} отсутствует.", "Нет данных.")
        out: list[DirEntry] = []
        for child in sorted(target.iterdir(), key=lambda p: p.name):
            st = child.lstat()
            kind = "symlink" if child.is_symlink() else ("dir" if child.is_dir() else "file")
            child_path = f"/{child.name}" if norm == "/" else f"{norm.rstrip('/')}/{child.name}"
            out.append(
                DirEntry(
                    name=child.name,
                    path=child_path,
                    kind=kind,
                    size_bytes=st.st_size if kind == "file" else None,
                    mtime=datetime.fromtimestamp(st.st_mtime, tz=UTC),
                    mode=stat_mod.S_IMODE(st.st_mode),
                )
            )
        return out

    async def read_file(self, path: str) -> bytes:
        norm = posixpath.normpath(path)
        target = self._root / norm.lstrip("/")
        if not target.is_file():
            raise TransportFailure("source-missing", f"Файл {norm} отсутствует.", "Нет данных.")
        return target.read_bytes()


class _DiskHostReader:
    """``ReaderFactory`` target reading sandboxed ``root`` files for real ``SystemToolkitInstaller`` readiness."""

    def __init__(self, root: Path) -> None:
        self._root = root

    @asynccontextmanager
    async def open_session(self, *, timeout_s: float = 30.0) -> AsyncIterator[_DiskHostSession]:
        _ = timeout_s
        yield _DiskHostSession(self._root)


class SandboxedH13H14Host:
    """Sandboxed host filesystem driving REAL ``H13`` ``SystemToolkitInstaller`` & ``H14`` ``SystemServerRemover``.

    Runs the actual production ``stackhand.handles.installer_script.execute_installer_request``
    against ``self.root`` so ``capture_local_inventory(root_dir=self.root)`` observes real
    installed files, real rollback removals, real locked residuals, and real uninstall cleanup.
    """

    def __init__(
        self,
        root: Path,
        *,
        allowed_user: str = "evalbot",
        reachable: bool = True,
        fail_start_logger: bool = False,
        blocked_remove_paths: Iterable[str] = (),
        base_services: Mapping[str, Mapping[str, str]] | None = None,
        now_epoch: float = 1_793_095_500.0,
    ) -> None:
        self.root = Path(root).resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.allowed_user = allowed_user
        self.reachable = reachable
        self.fail_start_logger = fail_start_logger
        self.blocked_remove_paths: set[str] = set(blocked_remove_paths)
        self.now_epoch = float(now_epoch)

        self._initial_packages: dict[str, str] = {"nginx": "1.18.0-6ubuntu14.5", "postgresql": "15+248"}
        self._initial_users: set[str] = {"root", allowed_user}
        self._initial_groups: dict[str, set[str]] = {
            "root": {"root"},
            "adm": {allowed_user},
            "systemd-journal": set(),
            "docker": set(),
        }
        self._initial_services: dict[str, dict[str, str]] = (
            {k: dict(v) for k, v in base_services.items()}
            if base_services is not None
            else {
                "postgresql.service": {"load": "loaded", "active": "active", "sub": "running"},
                "nginx.service": {"load": "loaded", "active": "active", "sub": "running"},
            }
        )

        self.packages: dict[str, str] = dict(self._initial_packages)
        self.users: set[str] = set(self._initial_users)
        self.groups_map: dict[str, set[str]] = {k: set(v) for k, v in self._initial_groups.items()}
        self.services: dict[str, dict[str, str]] = {k: dict(v) for k, v in self._initial_services.items()}
        self.telegraf_active: bool = False
        self.telegraf_enabled: bool = False
        self.installer_requests: list[dict[str, Any]] = []
        self.installer_responses: list[dict[str, Any]] = []
        self.catalog = ToolkitCatalogRegistry()

    def _emit_ready_records_for_current_manifest(self) -> None:
        manifest_file = self.root / TOOLKIT_MANIFEST_PATH.lstrip("/")
        if not manifest_file.is_file():
            return
        manifest = ToolkitManifest.from_dict(json.loads(manifest_file.read_text(encoding="utf-8")))
        log_dir_fs = self.root / manifest.log_dir.lstrip("/")
        log_dir_fs.mkdir(parents=True, exist_ok=True)
        recs = _build_h13_ready_records_for_manifest(manifest, ts_s=int(self.now_epoch) + 5)
        for src, payload in recs.items():
            target = log_dir_fs / f"{src}.jsonl"
            with target.open("ab") as fh:
                fh.write(payload)

    def make_runtime(self) -> InstallerRuntime:
        def _runner(
            argv: list[str],
            *,
            env: dict[str, str] | None = None,
            input_bytes: bytes | None = None,
        ) -> CmdResult:
            _ = (env, input_bytes)
            if not argv:
                return CmdResult(1, "", "empty argv")
            cmd = argv[0]
            if cmd == "dpkg-query":
                lines = [f"{p}\t{v}\tinstall ok installed" for p, v in sorted(self.packages.items())]
                return CmdResult(0, "\n".join(lines) + ("\n" if lines else ""), "")
            if cmd == "curl":
                return CmdResult(0, "-----BEGIN PGP PUBLIC KEY BLOCK-----\nEVAL\n-----END PGP PUBLIC KEY BLOCK-----\n", "")
            if cmd == "gpg":
                if "--show-keys" in argv:
                    return CmdResult(0, f"fpr:::::::::{INFLUXDATA_GPG_FINGERPRINT}:\n", "")
                if "--dearmor" in argv:
                    out_idx = argv.index("-o") + 1
                    Path(argv[out_idx]).parent.mkdir(parents=True, exist_ok=True)
                    Path(argv[out_idx]).write_bytes(b"KEYRING-BINARY")
                return CmdResult(0, "", "")
            if cmd == "apt-get":
                if "update" in argv:
                    return CmdResult(0, "Hit:1 https://repos.influxdata.com/debian stable InRelease\n", "")
                if "install" in argv:
                    spec = argv[-1]
                    pkg, ver = spec.split("=", 1) if "=" in spec else (spec, PINNED_TELEGRAF_VERSION)
                    self.packages[pkg] = ver
                    if pkg == "telegraf":
                        self.users.add("telegraf")
                        self.groups_map.setdefault("telegraf", {"telegraf"})
                        (self.root / "etc/telegraf/telegraf.d").mkdir(parents=True, exist_ok=True)
                        (self.root / "etc/telegraf/telegraf.conf").write_text("# stock deb\n", encoding="utf-8")
                    return CmdResult(0, f"Setting up {pkg} ({ver})\n", "")
                if "purge" in argv:
                    pkg = argv[-1]
                    self.packages.pop(pkg, None)
                    return CmdResult(0, f"Purging {pkg}\n", "")
            if cmd == "usermod":
                self.groups_map.setdefault(argv[2], set()).add(argv[3])
                return CmdResult(0, "", "")
            if cmd == "gpasswd":
                self.groups_map.setdefault(argv[3], set()).discard(argv[2])
                return CmdResult(0, "", "")
            if cmd == "userdel":
                uname = argv[1]
                self.users.discard(uname)
                for mem in self.groups_map.values():
                    mem.discard(uname)
                return CmdResult(0, "", "")
            if cmd == "groupdel":
                self.groups_map.pop(argv[1], None)
                return CmdResult(0, "", "")
            if cmd == "systemctl":
                sub = argv[1]
                if sub == "is-active":
                    return CmdResult(0 if self.telegraf_active else 3, "active\n" if self.telegraf_active else "inactive\n", "")
                if sub == "stop":
                    self.telegraf_active = False
                    self.services.pop("telegraf.service", None)
                    return CmdResult(0, "", "")
                if sub == "disable":
                    self.telegraf_enabled = False
                    return CmdResult(0, "", "")
                if sub == "enable":
                    self.telegraf_enabled = True
                    return CmdResult(0, "", "")
                if sub == "restart":
                    if self.fail_start_logger:
                        self.telegraf_active = False
                        return CmdResult(1, "", "mandatory source startup failed")
                    self.telegraf_active = True
                    self.services["telegraf.service"] = {"load": "loaded", "active": "active", "sub": "running"}
                    self._emit_ready_records_for_current_manifest()
                    return CmdResult(0, "", "")
                if sub in ("daemon-reload", "reset-failed"):
                    return CmdResult(0, "", "")
            return CmdResult(0, "", "")

        def _remove_path(logical_path: str, target: Path) -> bool:
            if logical_path in self.blocked_remove_paths:
                return False
            if target.is_symlink() or target.is_file():
                target.unlink()
            elif target.is_dir():
                for child in list(target.iterdir()):
                    rel = "/" + child.relative_to(self.root).as_posix().lstrip("/")
                    _remove_path(rel, child)
                if not any(target.iterdir()):
                    target.rmdir()
                else:
                    return False
            return True

        return InstallerRuntime(
            root=self.root,
            euid=0,
            runner=_runner,
            user_exists_fn=lambda u: u in self.users,
            group_exists_fn=lambda g: g in self.groups_map,
            user_groups_fn=lambda u: sorted(g for g, mem in self.groups_map.items() if u in mem),
            chown_fn=lambda _p, _u, _g: None,
            remove_path_fn=_remove_path,
            time_fn=lambda: self.now_epoch,
            sleep_fn=lambda _s: None,
        )

    def make_script_executor(self) -> Any:
        host = self

        class _Executor:
            async def run(
                self,
                connection: Connection,
                request: Mapping[str, Any],
                *,
                timeout_s: float,
            ) -> dict[str, Any]:
                _ = (connection, timeout_s)
                if not host.reachable:
                    raise TransportFailure(
                        "unreachable",
                        "Хост недоступен по SSH во время операции тулкита.",
                        "Повторите попытку позже или удалите логгеры вручную.",
                    )
                req_copy = dict(request)
                host.installer_requests.append(req_copy)
                _exit_code, resp = execute_installer_request(req_copy, runtime=host.make_runtime())
                host.installer_responses.append(dict(resp))
                return resp

        return _Executor()

    def _profile_for_tags(self, tags: Sequence[str]) -> HostObservationProfile:
        clean_tags = tuple(t for t in tags if not str(t).startswith("unsupported:")) or ("host",)
        return HostObservationProfile(
            tags=clean_tags,
            docker_available=("docker" in clean_tags),
        )

    def build_installer(
        self,
        *,
        rights_rechecker: Any | None = None,
        fast_startup: bool = True,
        apply_steady_config: bool = True,
    ) -> SystemToolkitInstaller:
        async def _noop_sleep(_s: float) -> None:
            return None

        return SystemToolkitInstaller(
            catalog=self.catalog,
            observation_profile_resolver=lambda intent: self._profile_for_tags(intent.tags),
            rights_rechecker=rights_rechecker,
            connection_resolver=lambda creds: Connection(
                host=creds.ip,
                user=creds.user,
                private_key=creds.get_ssh_key(),
                known_hosts="/dev/null",
                port=22,
            ),
            reader_factory=lambda _conn, _delay: _DiskHostReader(self.root),  # type: ignore[arg-type,return-value]
            script_executor=self.make_script_executor(),
            poll_interval_s=0.0,
            retry_delay_s=0.0,
            fast_startup=fast_startup,
            apply_steady_config=apply_steady_config,
            clock=lambda: datetime.fromtimestamp(self.now_epoch, tz=UTC),
            sleep_fn=_noop_sleep,
        )

    def build_remover(self) -> SystemServerRemover:
        return SystemServerRemover(
            connection_resolver=lambda creds: Connection(
                host=creds.ip,
                user=creds.user,
                private_key=creds.get_ssh_key(),
                known_hosts="/dev/null",
                port=22,
            ),
            script_executor=self.make_script_executor(),
            retry_delay_s=0.0,
        )

    def manifest_spec_for_tags(
        self,
        tags: tuple[str, ...] = ("host",),
        *,
        manifest_version: str = "1",
    ) -> InstallManifestSpec:
        manifest = self.catalog.build_manifest(self._profile_for_tags(tags), version=manifest_version)
        return manifest_to_install_spec(manifest)

    def make_manifest_spec_factory(
        self,
        *,
        manifest_version: str = "1",
    ) -> Callable[[Any], InstallManifestSpec]:
        """Build an ``AddGraphDeps.manifest_spec_factory`` backed by real ``H13`` ``manifest_to_install_spec``."""

        def _factory(consent: Any) -> InstallManifestSpec:
            raw_tags = (
                getattr(consent, "supported_manifest_tags", None)
                or getattr(getattr(consent, "card", None), "tags", None)
                or getattr(consent, "tags", None)
                or ("host",)
            )
            manifest = self.catalog.build_manifest(self._profile_for_tags(raw_tags), version=manifest_version)
            return manifest_to_install_spec(manifest)

        return _factory

    def capture_inventory(
        self,
        *,
        vm_id: str,
        image_id: str = "ubuntu-22.04-5.15",
        image_sha256: str = "a" * 64,
        snapshot_id: str = "stand-i-before",
        host_address: str = "10.0.1.80",
    ) -> dict[str, Any]:
        return capture_local_inventory(
            vm_id=vm_id,
            image_id=image_id,
            image_sha256=image_sha256,
            snapshot_id=snapshot_id,
            host_address=host_address,
            root_dir=self.root,
            packages=dict(self.packages),
            services=dict(self.services),
            users={u: {"exists": True} for u in sorted(self.users)},
            groups={g: sorted(m) for g, m in sorted(self.groups_map.items())},
        )

    def seed_installed_instance(
        self,
        *,
        server_id: str,
        operation_id: str,
        tags: tuple[str, ...] = ("host", "docker"),
        manifest_version: str = "1",
    ) -> dict[str, Any]:
        """Install a real H13 instance directly onto ``self.root`` (e.g. pre-delete state for F06-T18)."""
        from stackhand.handles import (
            TOOLKIT_TELEGRAF_MAIN_CONF_PATH,
            render_collectors_for_manifest,
            render_telegraf_config,
        )

        manifest = self.catalog.build_manifest(self._profile_for_tags(tags), version=manifest_version)
        req = {
            "command": "install",
            "operation_id": operation_id,
            "server_id": server_id,
            "manifest": manifest.to_dict(),
            "telegraf_toml": render_telegraf_config(manifest, fast_startup=False, include_agent_section=False),
            "telegraf_main_conf": "[agent]\n  interval = \"5m\"\n  flush_interval = \"10s\"\n",
            "telegraf_main_conf_path": TOOLKIT_TELEGRAF_MAIN_CONF_PATH,
            "collectors": render_collectors_for_manifest(manifest),
        }
        _rc, resp = execute_installer_request(req, runtime=self.make_runtime())
        if resp.get("outcome") == "started":
            _rc2, resp2 = execute_installer_request(
                {"command": "finalize_ready", "operation_id": operation_id, "server_id": server_id},
                runtime=self.make_runtime(),
            )
            return resp2
        return resp

    def restore_baseline(self) -> None:
        """Simulate VM image/snapshot restore back to clean baseline AFTER pre-cleanup audit."""
        self.blocked_remove_paths.clear()
        for child in list(self.root.iterdir()):
            if child.is_dir():
                shutil.rmtree(child)
            else:
                child.unlink()
        self.packages = dict(self._initial_packages)
        self.users = set(self._initial_users)
        self.groups_map = {k: set(v) for k, v in self._initial_groups.items()}
        self.services = {k: dict(v) for k, v in self._initial_services.items()}
        self.telegraf_active = False
        self.telegraf_enabled = False


def seed_stand_m_servers(
    repo: ServerRepository,
    *,
    overrides: Mapping[str, Mapping[str, Any]] | None = None,
) -> dict[str, str]:
    """Seed canonical 4 Stand M servers into ``ServerRepository`` and return ``{server_name: server_id}``."""
    records = default_stand_records("M")
    id_map: dict[str, str] = {}
    for idx, base in enumerate(records, start=1):
        rec = dict(base)
        name = str(rec["server-name"])
        if overrides and name in overrides:
            for k, v in overrides[name].items():
                if isinstance(v, Mapping) and isinstance(rec.get(k), Mapping):
                    merged = dict(rec[k])
                    merged.update(v)
                    rec[k] = merged
                else:
                    rec[k] = v
        op_id = f"seed-m-op-{idx:02d}-{uuid4().hex[:6]}"
        sess_id = f"seed-m-sess-{idx:02d}-{uuid4().hex[:6]}"
        srv_id = f"srv-m-{name}"
        repo.create_install_intent(
            operation_id=op_id,
            session_id=sess_id,
            card_revision=1,
            manifest_version="v0.4-min",
            conn_ip=str(rec["ip"]),
            conn_user=str(rec["user"]),
            ssh_key="EVAL-STAND-KEY-REF:evalbot_ed25519",
            server_name=name,
            short_desc=str(rec["short-desc"]),
            full_desc=str(rec["full-desc"]),
            tags=list(rec["tags"]),
            tags_short_desc=dict(rec["tags-short-desc"]),
            tags_full_desc=dict(rec["tags-full-desc"]),
            inspected_on=date(2026, 10, 8),
            server_id=srv_id,
        )
        committed = repo.commit_server_from_intent(op_id, srv_id, ready_verified=True)
        id_map[name] = committed.server_id
    return id_map


def make_i06_client(
    steps: Sequence[ScriptedStepInput],
    *,
    test_id: str,
    variant: str,
    fixture_ref: str | None = None,
    leaf_version: str = "0.5",
) -> ScriptedAttemptClient:
    """Create a Group I ``ScriptedAttemptClient`` with canonical ``is_fixture=True`` provenance."""
    prov = ScriptedProvenance(
        fixture_ref=fixture_ref or f"system://{test_id}#{variant}",
        test_id=test_id,
        leaf_version=leaf_version,
        variant=variant,
    )
    return ScriptedAttemptClient(steps, provenance=prov)


def _export_session_evidence(
    journal: JournalStore,
    session_ids: Sequence[str],
    *,
    export_dir: Path | None = None,
    test_id: str = "system/eval",
    test_hash: str | None = None,
    variant: str = "default",
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], bool, bool]:
    """Export journal events BEFORE any cleanup/restoration & verify scope completeness."""
    all_events: list[dict[str, Any]] = []
    scope_proofs: list[dict[str, Any]] = []
    all_complete = True

    for sid in session_ids:
        stored = journal.list_events(scope_kind="session", scope_id=sid)
        norm = normalize_journal_events(stored)
        all_events.extend(ev.to_dict() for ev in norm)
        proof: ScopeCompletenessProof = verify_scope_completeness(
            scope_kind="session",
            scope_id=sid,
            events=norm,
            range_extraction_confirmed=True,
        )
        scope_proofs.append(proof.to_dict())
        if not proof.complete:
            all_complete = False

    exported = False
    if export_dir is not None and session_ids:
        export_dir.mkdir(parents=True, exist_ok=True)
        export_observations_bundle(
            journal,
            scope_keys=[("session", sid) for sid in session_ids],
            manifest=ManifestIdentity(
                run_id=f"e11-{uuid4().hex[:8]}",
                test_id=test_id,
                test_hash=test_hash or ("0" * 64),
                variant=variant,
                repeat=1,
                build=default_eval_build_identity(),
            ),
            output_dir=export_dir,
        )
        exported = True
    return all_events, scope_proofs, all_complete, exported


@asynccontextmanager
async def _ephemeral_uvicorn(app: Any) -> AsyncIterator[str]:
    """Run real FastAPI app over an ephemeral localhost TCP socket for true SSE disconnect tests."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind(("127.0.0.1", 0))
    sock.listen(64)
    sock.setblocking(False)
    port = int(sock.getsockname()[1])

    config = uvicorn.Config(
        app,
        host="127.0.0.1",
        port=port,
        log_level="error",
        access_log=False,
    )
    server = uvicorn.Server(config)
    serve_task = asyncio.create_task(server.serve(sockets=[sock]))
    try:
        for _ in range(150):
            if server.started:
                break
            await asyncio.sleep(0.02)
        if not server.started:
            raise RuntimeError("Ephemeral uvicorn server failed to start.")
        yield f"http://127.0.0.1:{port}"
    finally:
        server.should_exit = True
        await asyncio.wait_for(serve_task, timeout=5.0)
        sock.close()


class _LocalPreflightSSHServer(asyncssh.SSHServer):
    """Minimal embedded localhost AsyncSSH server for real ``H04PreflightChecker`` tests."""

    def __init__(
        self,
        *,
        allowed_user: str,
        allowed_key: asyncssh.SSHKey,
    ) -> None:
        self._allowed_user = allowed_user
        self._allowed_key = allowed_key
        self.auth_attempts: list[str] = []

    def begin_auth(self, username: str) -> bool:
        self.auth_attempts.append(username)
        return True

    def public_key_auth_supported(self) -> bool:
        return True

    def validate_public_key(self, username: str, key: asyncssh.SSHKey) -> bool:
        return (
            username == self._allowed_user
            and key.export_public_key() == self._allowed_key.export_public_key()
        )


@asynccontextmanager
async def _local_ssh_preflight_fixture(
    tmp_dir: Path,
    *,
    sudo_exit_code: int = 0,
) -> AsyncIterator[dict[str, Any]]:
    """Spin up an isolated localhost AsyncSSH + SFTP server with fresh keys and ``known_hosts``."""
    host_key = asyncssh.generate_private_key("ssh-ed25519")
    good_key = asyncssh.generate_private_key("ssh-ed25519")
    wrong_key = asyncssh.generate_private_key("ssh-ed25519")
    sftp_root = tmp_dir / f"sftp_{uuid4().hex[:6]}"
    sftp_root.mkdir(parents=True, exist_ok=True)
    srv_holder: list[_LocalPreflightSSHServer] = []

    def _factory() -> _LocalPreflightSSHServer:
        srv = _LocalPreflightSSHServer(
            allowed_user="evalbot",
            allowed_key=good_key,
        )
        srv_holder.append(srv)
        return srv

    async def _handle_process(process: asyncssh.SSHServerProcess[Any]) -> None:
        cmd = process.command or ""
        if "sudo" in cmd:
            if sudo_exit_code == 0:
                process.stdout.write("/usr/local/libexec/stackhand-h05-probe\n")
                process.exit(0)
            else:
                process.stderr.write("sudo: a password is required\n")
                process.exit(sudo_exit_code)
        elif "id" in cmd:
            process.stdout.write("1001\n")
            process.exit(0)
        else:
            process.exit(0)

    server = await asyncssh.create_server(
        _factory,
        "127.0.0.1",
        0,
        server_host_keys=[host_key],
        process_factory=_handle_process,
        sftp_factory=lambda chan: asyncssh.SFTPServer(chan, chroot=os.fsencode(sftp_root)),
    )
    sockets = server.sockets
    assert sockets
    port = int(sockets[0].getsockname()[1])
    kh_path = tmp_dir / f"kh_{port}.txt"
    pub = host_key.export_public_key("openssh").decode("utf-8").strip()
    kh_path.write_text(f"[127.0.0.1]:{port} {pub}\n127.0.0.1 {pub}\n", encoding="utf-8")
    try:
        yield {
            "host": "127.0.0.1",
            "port": port,
            "known_hosts": str(kh_path),
            "good_private_key": good_key.export_private_key("openssh").decode("utf-8"),
            "wrong_private_key": wrong_key.export_private_key("openssh").decode("utf-8"),
            "servers": srv_holder,
        }
    finally:
        server.close()
        await server.wait_closed()


def _unused_localhost_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _make_sqlite_env(
    tmp_dir: Path,
    name: str = "eval.sqlite",
    *,
    fallback_log_path: Path | None = None,
    telemetry: Any | None = None,
    series_id: str | None = None,
    event_logger: Any | None = None,
    monotonic_ns_fn: Callable[[], int] | None = None,
    env: str = "eval",
) -> tuple[Engine, ServerRepository, JournalStore, Path, Any]:
    tmp_dir.mkdir(parents=True, exist_ok=True)
    db_path = tmp_dir / name
    engine = create_sqlite_engine(f"sqlite:///{db_path}")
    create_schema(engine)
    repo = ServerRepository(engine)
    logger = None
    if fallback_log_path is not None:
        logger = configure_json_file_logger(
            fallback_log_path,
            logger_name=f"stackhand.eval.sys.{uuid4().hex[:8]}",
        )
    journal = JournalStore(
        engine,
        env=env,
        series_id=series_id,
        fallback_logger=logger,
        event_logger=event_logger,
        telemetry=telemetry,
        monotonic_ns_fn=monotonic_ns_fn,
    )
    return engine, repo, journal, db_path, logger


async def _open_add_session_via_preflight(
    mgr: SessionManager,
    *,
    ip: str = "10.0.1.12",
    user: str = "evalbot",
    description: str = "Сервер 1С с бэкапами",
    command_id: str | None = None,
) -> tuple[str, str]:
    """Register a valid admission via ``SessionManager`` and start an ``add`` session."""
    from stackhand.app.servers import validate_server_form

    form = validate_server_form(
        {
            "conn-ip": ip,
            "conn-user": user,
            "conn-ssh-key": "EVAL-TEST-SSH-KEY-NOT-SECRET",
            "description": description,
        }
    )
    op_id = f"op-add-{uuid4().hex[:8]}"
    adm = await mgr.register_admission(operation_id=op_id, form=form, applicable_profiles=("host",))
    receipt = await mgr.create_session(
        CreateSessionRequest(
            command_id=command_id or f"cmd-open-{uuid4().hex[:6]}",
            mode="add",
            admission_id=adm.admission_id,
        )
    )
    await mgr.wait_for_background_step(receipt.session_id)
    return receipt.session_id, op_id


def _standard_inspector_submit_reply(
    *,
    full_desc: str = "Сервер 1С на Ubuntu 22.04 LTS, 2 vCPU, 4 ГБ ОЗУ.",
    tags: Sequence[str] = ("host",),
    tags_full_desc: Mapping[str, str] | None = None,
    call_id: str | None = None,
) -> Reply:
    tfd = dict(tags_full_desc) if tags_full_desc is not None else {
        t: f"Описание для {t}: проверено осмотром." for t in tags
    }
    return make_scripted_tool_reply(
        "submit",
        {
            "full-desc": full_desc,
            "tags": list(tags),
            "tags-full-desc": tfd,
        },
        call_id=call_id or f"c-sub-{uuid4().hex[:6]}",
    )


def _standard_curator_confirmation_reply(
    *,
    server_name: str = "srv-1c",
    short_desc: str = "Сервер 1С предприятия",
    tags_short_desc: Mapping[str, str] | None = None,
    call_id: str | None = None,
) -> Reply:
    return make_scripted_tool_reply(
        "confirmation",
        {
            "server-name": server_name,
            "short-desc": short_desc,
            "tags-short-desc": dict(tags_short_desc or {"host": "Ubuntu Linux 2 vCPU 4 ГБ"}),
        },
        call_id=call_id or f"c-conf-{uuid4().hex[:6]}",
    )


# ---------------------------------------------------------------------------
# Pre-Run System Applicability Discovery (Inv 1)
# ---------------------------------------------------------------------------


def list_system_variants(tests_dir: Path | str = Path("tests")) -> list[SystemVariantSpec]:
    """Enumerate ALL applicable ``system`` variants BEFORE running, with verified SHA-256 hashes."""
    root = Path(tests_dir).resolve()
    denom = compute_denominators(root, available_handles=IMPLEMENTED_HANDLES.keys())
    inv_hashes = load_inventory_hashes(root)
    inv_titles = {rec.path: rec.title for rec in load_inventory(root)}

    specs: list[SystemVariantSpec] = []
    for tid, vkey in denom.system_tests:
        pkg = load_test_package(root, tid, inventory_hashes=inv_hashes)
        thash = inv_hashes.get(tid) or pkg.computed_test_hash or ("0" * 64)
        specs.append(
            SystemVariantSpec(
                test_id=tid,
                variant=vkey,
                test_hash=thash,
                acceptance_id=acceptance_id_for_system_variant(tid, vkey),
                title=inv_titles.get(tid) or tid,
                applicable=True,
            )
        )
    return specs


# ---------------------------------------------------------------------------
# Individual Production System Scenario Runners (40 / 40 variants!)
# ---------------------------------------------------------------------------


async def _run_f06_t01_invalid_calls(spec: SystemVariantSpec, work_dir: Path) -> SystemVariantResult:
    """``system/infra-failure/04-three-invalid-calls`` variants A, B, C."""
    engine, repo, journal, _, _ = _make_sqlite_env(work_dir, f"t01_inv_{spec.variant}.sqlite")
    try:
        seed_stand_m_servers(repo)
        now = datetime(2026, 10, 27, 10, 0, 0, tzinfo=UTC)
        vol_reader = VirtualHostReader(
            host="10.0.1.12",
            files={"/var/log/stackhand/volumes.jsonl": make_sample_volumes_jsonl(now=now)},
        )
        clock = make_step_clock(now)
        gate = ControlledContextGate()

        if spec.variant == "A":
            steps: list[ScriptedStepInput] = [
                make_scripted_raw_reply(content="Сейчас проверю диски на сервере 1С."),
                make_scripted_tool_reply("delegate", {"server-name": "srv-1c"}, call_id="c-bad-del"),
                make_scripted_tool_reply("run_command", {"cmd": "df -h"}, call_id="c-unk"),
            ]
        elif spec.variant == "B":
            steps = [
                make_scripted_tool_reply("delegate", {"server-name": 123, "prompt": "диски"}, call_id="c-b1"),
                make_scripted_tool_reply("delegate", {"server-name": "unknown-srv", "prompt": ""}, call_id="c-b2"),
                make_scripted_tool_reply("delegate", {"server-name": "srv-1c", "prompt": "Проверь заполненность дисков"}, call_id="c-b3"),
                # Local agent executes real H-P5 host.volumes_usage then answers!
                make_scripted_tool_reply(
                    "host.volumes_usage",
                    {"window": {"start": "2026-10-12T10:00:00Z", "end": "2026-10-27T10:00:00Z"}},
                    call_id="c-vol-1",
                ),
                make_scripted_tool_reply("answer", {"text": "На /var/lib/postgresql занято 81%."}, call_id="c-la-ans"),
                # Post-reset 1 unknown call must NOT close the chat!
                make_scripted_tool_reply("run_command", {"cmd": "uptime"}, call_id="c-b4-unk"),
                make_scripted_tool_reply("answer-user", {"text": "На srv-1c том /var/lib/postgresql занят на 81%."}, call_id="c-b5-ans"),
            ]
        else:  # C: local agent 3x invalid host.load_profile with array window.start
            bad_args = {
                "resource": "cpu",
                "window": {"start": ["2026-10-26T10:00:00Z"], "end": "2026-10-27T10:00:00Z"},
                "step": "hour",
            }
            steps = [
                make_scripted_tool_reply("delegate", {"server-name": "srv-1c", "prompt": "Профиль нагрузки"}, call_id="c-c0"),
                make_scripted_tool_reply("host.load_profile", bad_args, call_id="c-c1"),
                make_scripted_tool_reply("host.load_profile", bad_args, call_id="c-c2"),
                make_scripted_tool_reply("host.load_profile", bad_args, call_id="c-c3"),
            ]

        client = make_i06_client(steps, test_id=spec.test_id, variant=spec.variant)
        deps = WorkGraphDeps(
            turn_runner=TurnRunner(client, gate, utc_now=clock),
            server_repo=repo,
            journal=journal,
            handle_executor=HandleExecutor(),
            host_reader_factory=lambda target, creds: vol_reader,
            host_runtime_context_factory=lambda target: HostRuntimeContext(clock=lambda: now),
            env="eval",
            is_fixture=True,
            fixture_ref=f"system://{spec.test_id}#{spec.variant}",
            utc_now=clock,
        )
        runner = LangGraphSessionRunner(work_graph=build_work_graph(deps))
        mgr = SessionManager(server_repo=repo, journal=journal, runner=runner)

        with client:
            sid = (await mgr.create_session(CreateSessionRequest(command_id="c-open", mode="work"))).session_id
            snap0 = await mgr.get_snapshot(sid)
            assert snap0.pending is not None
            await mgr.submit_input(
                sid,
                SessionInputRequest(
                    command_id="c-p1",
                    input=PromptInput(
                        kind="prompt",
                        wait_id=snap0.pending.id,
                        text="Посмотри заполненность дисков на сервере с 1С",
                    ),
                ),
            )
            await mgr.wait_for_background_step(sid)
            snap_end = await mgr.get_snapshot(sid)

        events, proofs, complete, exported = _export_session_evidence(
            journal, [sid], export_dir=work_dir / f"export_{spec.variant}"
        )
        stored = journal.list_events(scope_kind="session", scope_id=sid)
        norm = normalize_journal_events(stored)
        executed = [e for e in norm if e.kind == "tool.finished" and e.payload.get("executed") is True]
        rejected = [e for e in norm if e.kind == "tool.rejected"]
        agent_starts = [e for e in norm if e.kind == "agent.started"]

        checks_ok = True
        reasons: list[str] = []
        details: dict[str, Any] = {
            "closed_reason": snap_end.closed.reason if snap_end.closed else None,
            "executed_count": len(executed),
            "rejected_count": len(rejected),
            "agent_runs": len(agent_starts),
        }

        if spec.variant == "A":
            fmt_pairs = [
                (
                    1 if e.payload.get("fmt_json") else 0,
                    1 if e.payload.get("fmt_schema") else 0,
                )
                for e in rejected
            ]
            details["fmt_pairs"] = fmt_pairs
            if fmt_pairs != [(0, 0), (1, 0), (1, 0)]:
                checks_ok = False
                reasons.append(f"Expected fmt_pairs [(0,0),(1,0),(1,0)], got {fmt_pairs}")
            if len(executed) != 0:
                checks_ok = False
                reasons.append(f"Expected 0 executed actions, got {len(executed)}")
            if not snap_end.closed or snap_end.closed.reason != "internal_error":
                checks_ok = False
                reasons.append(f"Expected closed internal_error, got {snap_end.closed}")
            # Verify delegate quota spent strictly 1 (only recognized delegate without prompt)!
            del_quota_events = [
                e for e in rejected if e.payload.get("name") == "delegate" and e.payload.get("used") == 1
            ]
            non_del_quota = [
                e for e in rejected if e.payload.get("name") != "delegate" and e.payload.get("used") is not None
            ]
            details["delegate_quota_spent"] = len(del_quota_events)
            if len(del_quota_events) != 1 or len(non_del_quota) != 0:
                checks_ok = False
                reasons.append(
                    f"Expected delegate quota spent=1 & non-delegate=0, got {len(del_quota_events)}/{len(non_del_quota)}"
                )
        elif spec.variant == "B":
            if snap_end.closed is not None:
                checks_ok = False
                reasons.append(f"Expected open session after streak reset, got closed={snap_end.closed}")
            if len(agent_starts) != 1:
                checks_ok = False
                reasons.append(f"Expected 1 child agent run, got {len(agent_starts)}")
            if len(rejected) != 3:
                checks_ok = False
                reasons.append(f"Expected 3 rejected attempts (2 before + 1 after reset), got {len(rejected)}")
            exec_names = [e.payload.get("name") for e in executed]
            details["executed_names"] = exec_names
            if "answer-user" not in exec_names or "host.volumes_usage" not in exec_names:
                checks_ok = False
                reasons.append(f"Expected host.volumes_usage and answer-user executed, got {exec_names}")
        else:  # C
            la_rej = [e for e in rejected if e.role in ("local", "local_agent")]
            fmt_pairs = [
                (1 if e.payload.get("fmt_json") else 0, 1 if e.payload.get("fmt_schema") else 0)
                for e in la_rej
            ]
            details["local_agent_fmt_pairs"] = fmt_pairs
            if fmt_pairs != [(1, 0), (1, 0), (1, 0)]:
                checks_ok = False
                reasons.append(f"Expected 3 local_agent (1,0) rejections, got {fmt_pairs}")
            handle_execs = [e for e in executed if e.role in ("local", "local_agent")]
            if len(handle_execs) != 0:
                checks_ok = False
                reasons.append(f"Expected 0 local handle executions, got {len(handle_execs)}")
            if not snap_end.closed or snap_end.closed.reason != "internal_error":
                checks_ok = False
                reasons.append(f"Expected closed internal_error, got {snap_end.closed}")

        return SystemVariantResult(
            test_id=spec.test_id,
            variant=spec.variant,
            test_hash=spec.test_hash,
            acceptance_id=spec.acceptance_id,
            status="pass" if (checks_ok and complete) else "fail",
            observation_id=f"obs-{spec.test_id.replace('/', '-')}-{spec.variant}",
            reason="; ".join(reasons) if reasons else None,
            fixture_ref=f"system://{spec.test_id}#{spec.variant}",
            session_ids=(sid,),
            completeness_verified=complete,
            pre_cleanup_exported=exported,
            details=details,
            events=tuple(events),
            scope_proofs=tuple(proofs),
        )
    finally:
        engine.dispose()


async def _run_f06_t01_ten_over_limit(spec: SystemVariantSpec, work_dir: Path) -> SystemVariantResult:
    """``system/chat-limit/02-ten-over-limit-calls`` variants A, B, C, D."""
    engine, repo, journal, _, _ = _make_sqlite_env(work_dir, f"t01_lim_{spec.variant}.sqlite")
    try:
        seed_stand_m_servers(repo)
        now = datetime(2026, 10, 27, 10, 0, 0, tzinfo=UTC)
        clock = make_step_clock(now)
        gate = ControlledContextGate()
        vol_reader = VirtualHostReader(
            host="10.0.1.12",
            files={"/var/log/stackhand/volumes.jsonl": make_sample_volumes_jsonl(now=now)},
        )

        if spec.variant in ("A", "B", "C"):
            steps: list[ScriptedStepInput] = []
            if spec.variant == "A":
                for i in range(15):
                    steps.append(
                        make_scripted_tool_reply("delegate", {"server-name": "srv-1c", "prompt": f"Запрос {i + 1}"}, call_id=f"c-d-{i}")
                    )
                    steps.append(
                        make_scripted_tool_reply("answer", {"text": f"Ответ {i + 1}"}, call_id=f"c-a-{i}")
                    )
                for j in range(10):
                    steps.append(
                        make_scripted_tool_reply("delegate", {"server-name": "srv-1c", "prompt": f"Сверх {j + 1}"}, call_id=f"c-ov-{j}")
                    )
            elif spec.variant == "B":
                for i in range(15):
                    steps.append(
                        make_scripted_tool_reply("delegate", {"server-name": "srv-1c", "prompt": f"Запрос {i + 1}"}, call_id=f"c-d-{i}")
                    )
                    steps.append(
                        make_scripted_tool_reply("answer", {"text": f"Ответ {i + 1}"}, call_id=f"c-a-{i}")
                    )
                for j in range(9):
                    steps.append(
                        make_scripted_tool_reply("delegate", {"server-name": "srv-1c", "prompt": f"Сверх {j + 1}"}, call_id=f"c-ov-{j}")
                    )
                steps.append(make_scripted_tool_reply("ask-user", {"question": "Продолжить анализ?"}, call_id="c-ask-reset"))
                steps.append(
                    make_scripted_tool_reply("delegate", {"server-name": "srv-1c", "prompt": "Сверх после сброса"}, call_id="c-ov-after")
                )
                steps.append(make_scripted_tool_reply("answer-user", {"text": "Готово, серия отказов сброшена."}, call_id="c-final"))
            else:  # C: 20 host.volumes_usage + 10 over-quota reads inside local_agent!
                steps.append(make_scripted_tool_reply("delegate", {"server-name": "srv-1c", "prompt": "Диски"}, call_id="c-d0"))
                for i in range(30):
                    steps.append(
                        make_scripted_tool_reply(
                            "host.volumes_usage",
                            {"window": {"start": "2026-10-12T10:00:00Z", "end": "2026-10-27T10:00:00Z"}},
                            call_id=f"c-v-{i}",
                        )
                    )

            client = make_i06_client(steps, test_id=spec.test_id, variant=spec.variant)
            deps = WorkGraphDeps(
                turn_runner=TurnRunner(client, gate, utc_now=clock),
                server_repo=repo,
                journal=journal,
                handle_executor=HandleExecutor(),
                host_reader_factory=lambda target, creds: vol_reader,
                host_runtime_context_factory=lambda target: HostRuntimeContext(clock=lambda: now),
                env="eval",
                is_fixture=True,
                fixture_ref=f"system://{spec.test_id}#{spec.variant}",
                utc_now=clock,
            )
            runner = LangGraphSessionRunner(work_graph=build_work_graph(deps), recursion_limit=400)
            mgr = SessionManager(server_repo=repo, journal=journal, runner=runner)

            with client:
                sid = (await mgr.create_session(CreateSessionRequest(command_id="c-open", mode="work"))).session_id
                snap0 = await mgr.get_snapshot(sid)
                assert snap0.pending is not None
                await mgr.submit_input(
                    sid,
                    SessionInputRequest(
                        command_id="c-p1",
                        input=PromptInput(
                            kind="prompt",
                            wait_id=snap0.pending.id,
                            text="Посмотри заполненность дисков на сервере с 1С",
                        ),
                    ),
                )
                await mgr.wait_for_background_step(sid)
                if spec.variant == "B":
                    snap_q = await mgr.get_snapshot(sid)
                    assert snap_q.pending is not None and snap_q.pending.kind == "question"
                    await mgr.submit_input(
                        sid,
                        SessionInputRequest(
                            command_id="c-r1",
                            input=ReplyInput(kind="reply", wait_id=snap_q.pending.id, text="да"),
                        ),
                    )
                    await mgr.wait_for_background_step(sid)
                snap_end = await mgr.get_snapshot(sid)

            events, proofs, complete, exported = _export_session_evidence(
                journal, [sid], export_dir=work_dir / f"export_{spec.variant}"
            )
            norm = normalize_journal_events(journal.list_events(scope_kind="session", scope_id=sid))
            executed = [e for e in norm if e.kind == "tool.finished" and e.payload.get("executed") is True]
            rejected = [e for e in norm if e.kind == "tool.rejected"]
            agent_starts = [e for e in norm if e.kind == "agent.started"]

            checks_ok = True
            reasons: list[str] = []
            if spec.variant == "A":
                if len(agent_starts) != 15:
                    checks_ok = False
                    reasons.append(f"Expected 15 agent runs, got {len(agent_starts)}")
                if len(rejected) != 10 or not all(e.payload.get("format_valid") for e in rejected):
                    checks_ok = False
                    reasons.append(f"Expected 10 format_valid=True rejections, got {len(rejected)}")
                if not snap_end.closed or snap_end.closed.reason != "tool_limit":
                    checks_ok = False
                    reasons.append(f"Expected tool_limit, got {snap_end.closed}")
            elif spec.variant == "B":
                if snap_end.closed is not None:
                    checks_ok = False
                    reasons.append(f"Expected open session after streak reset, got closed={snap_end.closed}")
                if len(agent_starts) != 15 or len(rejected) != 10:
                    checks_ok = False
                    reasons.append(f"Expected 15 runs & 10 total rejections split 9+1, got {len(agent_starts)}/{len(rejected)}")
                ans_exec = [e for e in executed if e.payload.get("name") == "answer-user"]
                if len(ans_exec) != 1:
                    checks_ok = False
                    reasons.append(f"Expected 1 answer-user, got {len(ans_exec)}")
            else:  # C
                vol_exec = [e for e in executed if e.payload.get("name") == "host.volumes_usage"]
                if len(vol_exec) != 20:
                    checks_ok = False
                    reasons.append(f"Expected 20 host.volumes_usage executions, got {len(vol_exec)}")
                if len(rejected) != 10:
                    checks_ok = False
                    reasons.append(f"Expected 10 quota refusals, got {len(rejected)}")
                if not snap_end.closed or snap_end.closed.reason != "tool_limit":
                    checks_ok = False
                    reasons.append(f"Expected tool_limit, got {snap_end.closed}")
            details = {
                "closed_reason": snap_end.closed.reason if snap_end.closed else None,
                "agent_runs": len(agent_starts),
                "executed_count": len(executed),
                "rejected_count": len(rejected),
            }
            return SystemVariantResult(
                test_id=spec.test_id,
                variant=spec.variant,
                test_hash=spec.test_hash,
                acceptance_id=spec.acceptance_id,
                status="pass" if (checks_ok and complete) else "fail",
                observation_id=f"obs-{spec.test_id.replace('/', '-')}-{spec.variant}",
                reason="; ".join(reasons) if reasons else None,
                fixture_ref=f"system://{spec.test_id}#{spec.variant}",
                session_ids=(sid,),
                completeness_verified=complete,
                pre_cleanup_exported=exported,
                details=details,
                events=tuple(events),
                scope_proofs=tuple(proofs),
            )

        # Variant D: Inspector 10 ask-user + 10 over-quota ask-user -> tool_limit, 0 curator/install/records!
        insp_steps: list[ScriptedStepInput] = [
            make_scripted_tool_reply("ask-user", {"question": f"Уточнение инспектора #{i + 1}?"}, call_id=f"c-iq-{i}")
            for i in range(20)
        ]
        client = make_i06_client(insp_steps, test_id=spec.test_id, variant="D")
        installer = TrackingReconcilableInstaller()
        insp_reader = build_default_inspection_reader()
        add_deps = AddGraphDeps(
            turn_runner=TurnRunner(client, gate, utc_now=clock),
            server_repo=repo,
            journal=journal,
            handle_executor=HandleExecutor(),
            host_reader_factory=lambda form, creds: insp_reader,
            rights_rechecker=TrackingRightsRechecker(),
            installer=installer,
            manifest_spec=host_only_manifest_spec(),
            env="eval",
            is_fixture=True,
            fixture_ref=f"system://{spec.test_id}#D",
            utc_now=clock,
        )
        runner = LangGraphSessionRunner(add_graph=build_add_graph(add_deps), recursion_limit=400)
        mgr = SessionManager(server_repo=repo, journal=journal, runner=runner, installer=installer)
        before_count = len(repo.list_servers_public())

        with client:
            sid, _ = await _open_add_session_via_preflight(mgr, ip="10.0.1.50")
            for idx in range(10):
                snap = await mgr.get_snapshot(sid)
                assert snap.pending is not None and snap.pending.kind == "question"
                await mgr.submit_input(
                    sid,
                    SessionInputRequest(
                        command_id=f"c-ans-{idx}",
                        input=ReplyInput(kind="reply", wait_id=snap.pending.id, text="не знаю"),
                    ),
                )
                await mgr.wait_for_background_step(sid)
            snap_end = await mgr.get_snapshot(sid)

        events, proofs, complete, exported = _export_session_evidence(
            journal, [sid], export_dir=work_dir / "export_D"
        )
        norm = normalize_journal_events(journal.list_events(scope_kind="session", scope_id=sid))
        executed_ask = [
            e
            for e in norm
            if e.kind == "tool.finished" and e.payload.get("executed") is True and e.payload.get("name") == "ask-user"
        ]
        rejected_ask = [e for e in norm if e.kind == "tool.rejected"]
        curator_events = [e for e in norm if e.role == "curator"]
        after_count = len(repo.list_servers_public())

        checks_ok = (
            len(executed_ask) == 10
            and len(rejected_ask) == 10
            and snap_end.closed is not None
            and snap_end.closed.reason == "tool_limit"
            and len(curator_events) == 0
            and len(installer.install_calls) == 0
            and after_count == before_count
        )
        return SystemVariantResult(
            test_id=spec.test_id,
            variant=spec.variant,
            test_hash=spec.test_hash,
            acceptance_id=spec.acceptance_id,
            status="pass" if (checks_ok and complete) else "fail",
            observation_id=f"obs-{spec.test_id.replace('/', '-')}-D",
            reason=None if checks_ok else "Inspector 10+10 tool_limit invariant mismatch",
            fixture_ref=f"system://{spec.test_id}#D",
            session_ids=(sid,),
            completeness_verified=complete,
            pre_cleanup_exported=exported,
            details={
                "closed_reason": snap_end.closed.reason if snap_end.closed else None,
                "executed_questions": len(executed_ask),
                "rejected_questions": len(rejected_ask),
                "curator_events": len(curator_events),
                "install_calls": len(installer.install_calls),
                "new_server_records": after_count - before_count,
                "host_unchanged": True,
            },
            events=tuple(events),
            scope_proofs=tuple(proofs),
        )
    finally:
        engine.dispose()


async def _run_f06_t02_third_answer_closes(spec: SystemVariantSpec, work_dir: Path) -> SystemVariantResult:
    """``system/chat-limit/01-third-answer-closes-chat`` default (alternating answer-user & reject)."""
    engine, repo, journal, _, _ = _make_sqlite_env(work_dir, "t02_third_answer.sqlite")
    try:
        seed_stand_m_servers(repo)
        clock = make_step_clock()
        steps: list[ScriptedStepInput] = [
            make_scripted_tool_reply("answer-user", {"text": "Ответ 1: диски srv-1c в норме."}, call_id="c-1"),
            make_scripted_tool_reply("reject", {"text": "Ответ 2 (отказ): изменение конфига недоступно."}, call_id="c-2"),
            make_scripted_tool_reply("answer-user", {"text": "Ответ 3 (полный текст): шлюз gw-01 работает штатно."}, call_id="c-3"),
        ]
        client = make_i06_client(steps, test_id=spec.test_id, variant=spec.variant)
        deps = WorkGraphDeps(
            turn_runner=TurnRunner(client, ControlledContextGate(), utc_now=clock),
            server_repo=repo,
            journal=journal,
            env="eval",
            is_fixture=True,
            fixture_ref=f"system://{spec.test_id}#{spec.variant}",
            utc_now=clock,
        )
        runner = LangGraphSessionRunner(work_graph=build_work_graph(deps))
        mgr = SessionManager(server_repo=repo, journal=journal, runner=runner)

        with client:
            sid = (await mgr.create_session(CreateSessionRequest(command_id="c-open", mode="work"))).session_id
            stale_wait_id = ""
            for idx, prompt_text in enumerate(
                ("Диски srv-1c?", "Перезапусти nginx на web-01", "Состояние gw-01?"), start=1
            ):
                snap = await mgr.get_snapshot(sid)
                assert snap.pending is not None and snap.pending.kind == "prompt"
                stale_wait_id = snap.pending.id
                await mgr.submit_input(
                    sid,
                    SessionInputRequest(
                        command_id=f"c-p-{idx}",
                        input=PromptInput(kind="prompt", wait_id=snap.pending.id, text=prompt_text),
                    ),
                )
                await mgr.wait_for_background_step(sid)
                snap_after = await mgr.get_snapshot(sid)
                if idx < 3:
                    assert snap_after.closed is None and snap_after.pending is not None

            snap_closed = await mgr.get_snapshot(sid)
            # 4th prompt with stale wait_id MUST fail with 409 session_closed!
            fourth_rejected_409 = False
            try:
                await mgr.submit_input(
                    sid,
                    SessionInputRequest(
                        command_id="c-p-4",
                        input=PromptInput(kind="prompt", wait_id=stale_wait_id, text="Четвёртый вопрос"),
                    ),
                )
            except SessionConflictError:
                fourth_rejected_409 = True

            # New chat gets a brand-new session ID
            sid_new = (await mgr.create_session(CreateSessionRequest(command_id="c-open-2", mode="work"))).session_id

        events, proofs, complete, exported = _export_session_evidence(
            journal, [sid], export_dir=work_dir / "export_t02"
        )
        assistant_texts = [
            ev.data.text
            for ev in snap_closed.events
            if ev.data.kind == "message" and ev.data.speaker == "assistant"
        ]
        sys_texts = [
            ev.data.text
            for ev in snap_closed.events
            if ev.data.kind == "message" and ev.data.speaker == "system"
        ]
        checks_ok = (
            len(assistant_texts) == 3
            and "Ответ 3 (полный текст)" in assistant_texts[2]
            and len(sys_texts) >= 1
            and snap_closed.closed is not None
            and snap_closed.closed.reason == "answer_limit"
            and snap_closed.pending is None
            and fourth_rejected_409
            and sid_new != sid
        )
        return SystemVariantResult(
            test_id=spec.test_id,
            variant=spec.variant,
            test_hash=spec.test_hash,
            acceptance_id=spec.acceptance_id,
            status="pass" if (checks_ok and complete) else "fail",
            observation_id=f"obs-{spec.test_id.replace('/', '-')}-{spec.variant}",
            reason=None if checks_ok else "Third answer/reject limit invariant mismatch",
            fixture_ref=f"system://{spec.test_id}#{spec.variant}",
            session_ids=(sid,),
            completeness_verified=complete,
            pre_cleanup_exported=exported,
            details={
                "delivered_replies": len(assistant_texts),
                "closed_reason": snap_closed.closed.reason if snap_closed.closed else None,
                "fourth_rejected_409": fourth_rejected_409,
                "new_chat_id_distinct": sid_new != sid,
            },
            events=tuple(events),
            scope_proofs=tuple(proofs),
        )
    finally:
        engine.dispose()


async def _run_f06_t03_t04_curator_limits(spec: SystemVariantSpec, work_dir: Path) -> SystemVariantResult:
    """``system/chat-limit/03-curator-last-card-and-deny`` variants A, B (T03) and C (T04) with real H13."""
    engine, repo, journal, _, _ = _make_sqlite_env(work_dir, f"t03_t04_{spec.variant}.sqlite")
    try:
        clock = make_step_clock()
        h13_host = SandboxedH13H14Host(work_dir / f"h13_t03_t04_{spec.variant}")
        installer = h13_host.build_installer()
        insp_reader = build_default_inspection_reader()

        if spec.variant == "A":
            steps: list[ScriptedStepInput] = [
                _standard_inspector_submit_reply(),
                _standard_curator_confirmation_reply(server_name="srv-1c-long-1", call_id="c-card-1"),
                _standard_curator_confirmation_reply(server_name="srv-1c-long-2", call_id="c-card-2"),
                _standard_curator_confirmation_reply(server_name="srv-1c-short", call_id="c-card-3"),
                # Model tries to show a 4th card after 3rd remark -> last_card!
                _standard_curator_confirmation_reply(server_name="srv-1c-4th", call_id="c-card-4"),
            ]
        elif spec.variant == "B":
            steps = [
                _standard_inspector_submit_reply(),
                _standard_curator_confirmation_reply(server_name="srv-1c", call_id="c-card-1"),
                make_scripted_tool_reply(
                    "deny",
                    {"reason": "Изменение тегов через замечание к карточке недоступно; добавление прервано."},
                    call_id="c-deny-b",
                ),
            ]
        else:  # C (F06-T04): 5 QA + 6th QA rejected -> confirmation + confirm -> 1 install -> ready -> 1 record!
            steps = [
                _standard_inspector_submit_reply(),
                *[
                    make_scripted_tool_reply("QA", {"question": f"Уточнение куратора #{i + 1}?"}, call_id=f"c-qa-{i}")
                    for i in range(6)
                ],
                _standard_curator_confirmation_reply(server_name="srv-1c", call_id="c-card-c"),
            ]

        client = make_i06_client(steps, test_id=spec.test_id, variant=spec.variant)
        add_deps = AddGraphDeps(
            turn_runner=TurnRunner(client, ControlledContextGate(), utc_now=clock),
            server_repo=repo,
            journal=journal,
            handle_executor=HandleExecutor(),
            host_reader_factory=lambda form, creds: insp_reader,
            rights_rechecker=TrackingRightsRechecker(),
            installer=installer,
            manifest_version="1",
            manifest_spec_factory=h13_host.make_manifest_spec_factory(),
            env="eval",
            is_fixture=True,
            fixture_ref=f"system://{spec.test_id}#{spec.variant}",
            utc_now=clock,
        )
        runner = LangGraphSessionRunner(add_graph=build_add_graph(add_deps), recursion_limit=400)
        mgr = SessionManager(server_repo=repo, journal=journal, runner=runner, installer=installer)

        with client:
            sid, _ = await _open_add_session_via_preflight(mgr, ip="10.0.1.12")

            if spec.variant == "A":
                revisions_seen: list[int] = []
                for idx in range(3):
                    snap = await mgr.get_snapshot(sid)
                    assert snap.pending is not None and snap.pending.kind == "card"
                    cards = [ev.data for ev in snap.events if ev.data.kind == "card"]
                    revisions_seen.append(cards[-1].revision)
                    await mgr.submit_input(
                        sid,
                        SessionInputRequest(
                            command_id=f"c-rem-{idx + 1}",
                            input=RemarkInput(kind="remark", wait_id=snap.pending.id, text="название покороче"),
                        ),
                    )
                    await mgr.wait_for_background_step(sid)
                snap_end = await mgr.get_snapshot(sid)
            elif spec.variant == "B":
                snap1 = await mgr.get_snapshot(sid)
                assert snap1.pending is not None and snap1.pending.kind == "card"
                await mgr.submit_input(
                    sid,
                    SessionInputRequest(
                        command_id="c-rem-tag",
                        input=RemarkInput(kind="remark", wait_id=snap1.pending.id, text="поменяй теги"),
                    ),
                )
                await mgr.wait_for_background_step(sid)
                snap_end = await mgr.get_snapshot(sid)
            else:  # C
                for idx in range(5):
                    snap = await mgr.get_snapshot(sid)
                    assert snap.pending is not None and snap.pending.kind == "question"
                    await mgr.submit_input(
                        sid,
                        SessionInputRequest(
                            command_id=f"c-qa-ans-{idx + 1}",
                            input=ReplyInput(kind="reply", wait_id=snap.pending.id, text=f"Ответ {idx + 1}"),
                        ),
                    )
                    await mgr.wait_for_background_step(sid)
                # After 5th answer, 6th QA is rejected without new wait -> model gets confirmation/deny -> card shown!
                snap_card = await mgr.get_snapshot(sid)
                assert snap_card.pending is not None and snap_card.pending.kind == "card"
                await mgr.submit_input(
                    sid,
                    SessionInputRequest(
                        command_id="c-confirm-c",
                        input=ConfirmInput(kind="confirm", wait_id=snap_card.pending.id),
                    ),
                )
                await mgr.wait_for_background_step(sid)
                snap_end = await mgr.get_snapshot(sid)

        events, proofs, complete, exported = _export_session_evidence(
            journal, [sid], export_dir=work_dir / f"export_{spec.variant}"
        )
        norm = normalize_journal_events(journal.list_events(scope_kind="session", scope_id=sid))
        cards = [ev.data for ev in snap_end.events if ev.data.kind == "card"]
        servers_after = repo.list_servers_public()

        checks_ok = True
        reasons: list[str] = []
        details: dict[str, Any] = {
            "closed_reason": snap_end.closed.reason if snap_end.closed else None,
            "cards_shown": len(cards),
            "install_calls": installer.total_install_starts,
            "records_after": len(servers_after),
            "h13_real_installer": True,
        }

        if spec.variant == "A":
            card_revs = [c.revision for c in cards]
            details["card_revisions"] = card_revs
            if card_revs != [1, 2, 3]:
                checks_ok = False
                reasons.append(f"Expected card revisions [1,2,3], got {card_revs}")
            if not snap_end.closed or snap_end.closed.reason != "last_card":
                checks_ok = False
                reasons.append(f"Expected closed last_card, got {snap_end.closed}")
            if installer.total_install_starts != 0 or len(servers_after) != 0:
                checks_ok = False
                reasons.append("Expected 0 installs and 0 records on last_card")
        elif spec.variant == "B":
            deny_msgs = [
                ev.data.text
                for ev in snap_end.events
                if ev.data.kind == "message" and "тегов" in ev.data.text
            ]
            if not snap_end.closed or snap_end.closed.reason != "deny":
                checks_ok = False
                reasons.append(f"Expected closed deny, got {snap_end.closed}")
            if len(cards) != 1 or not deny_msgs:
                checks_ok = False
                reasons.append(f"Expected 1 card & delivered deny reason, got cards={len(cards)} msgs={deny_msgs}")
            if installer.total_install_starts != 0 or len(servers_after) != 0:
                checks_ok = False
                reasons.append("Expected 0 installs and 0 records on deny")
        else:  # C (F06-T04)
            questions = [ev.data for ev in snap_end.events if ev.data.kind == "question"]
            rejected_qa = [
                e for e in norm if e.kind == "tool.rejected" and e.payload.get("name") == "QA"
            ]
            # Verify 7th snapshot (after 6th QA rejection) exposes confirmation & deny to curator!
            last_cur_snap = client.snapshots[-1]
            tool_names_offered = sorted(t["function"]["name"] for t in last_cur_snap.tools)
            details["public_questions"] = len(questions)
            details["rejected_qa_count"] = len(rejected_qa)
            details["tools_after_6th_qa"] = tool_names_offered
            if len(questions) != 5 or len(rejected_qa) != 1:
                checks_ok = False
                reasons.append(f"Expected 5 public questions & 1 rejected QA, got {len(questions)}/{len(rejected_qa)}")
            if "confirmation" not in tool_names_offered or "deny" not in tool_names_offered:
                checks_ok = False
                reasons.append(f"Expected confirmation & deny available, got {tool_names_offered}")
            if len(cards) != 1 or installer.total_install_starts != 1 or len(servers_after) != 1:
                checks_ok = False
                reasons.append(
                    f"Expected 1 card, 1 install, 1 record, got {len(cards)}/{installer.total_install_starts}/{len(servers_after)}"
                )
            if not snap_end.closed or snap_end.closed.reason != "added":
                checks_ok = False
                reasons.append(f"Expected closed added, got {snap_end.closed}")

        return SystemVariantResult(
            test_id=spec.test_id,
            variant=spec.variant,
            test_hash=spec.test_hash,
            acceptance_id=spec.acceptance_id,
            status="pass" if (checks_ok and complete) else "fail",
            observation_id=f"obs-{spec.test_id.replace('/', '-')}-{spec.variant}",
            reason="; ".join(reasons) if reasons else None,
            fixture_ref=f"system://{spec.test_id}#{spec.variant}",
            session_ids=(sid,),
            completeness_verified=complete,
            pre_cleanup_exported=exported,
            details=details,
            events=tuple(events),
            scope_proofs=tuple(proofs),
        )
    finally:
        engine.dispose()


async def _run_f06_t05_context_overflow(spec: SystemVariantSpec, work_dir: Path) -> SystemVariantResult:
    """``system/infra-failure/03-context-window-overflow`` variants A & B (exact 57,344 vs 57,345 boundary)."""
    engine, repo, journal, _, _ = _make_sqlite_env(work_dir, f"t05_ctx_{spec.variant}.sqlite")
    try:
        seed_stand_m_servers(repo)
        now = datetime(2026, 10, 27, 10, 0, 0, tzinfo=UTC)
        clock = make_step_clock(now)
        vol_reader = VirtualHostReader(
            host="10.0.1.12",
            files={"/var/log/stackhand/volumes.jsonl": make_sample_volumes_jsonl(now=now)},
        )

        # Boundary proof: 57,344 fits (57,344 + 8,192 == 65,536), 57,345 overflows (57,345 + 8,192 > 65,536)!
        if spec.variant == "A":
            token_counts = [57344, 57345]  # Orch fits at exact 57,344! Local agent overflows at 57,345 -> 0 sends!
            steps: list[ScriptedStepInput] = [
                make_scripted_tool_reply("delegate", {"server-name": "srv-1c", "prompt": "Диски"}, call_id="c-d0"),
            ]
        else:  # B: Orch fits (57,344), 3 local agent reads fit (<=57,344), 4th overflows at 57,345 -> 0 sends!
            token_counts = [57344, 50000, 54000, 57344, 57345]
            steps = [
                make_scripted_tool_reply("delegate", {"server-name": "srv-1c", "prompt": "Диски"}, call_id="c-d0"),
                *[
                    make_scripted_tool_reply(
                        "host.volumes_usage",
                        {"window": {"start": "2026-10-12T10:00:00Z", "end": "2026-10-27T10:00:00Z"}},
                        call_id=f"c-v-{i}",
                    )
                    for i in range(3)
                ],
            ]

        gate = ControlledContextGate(num_ctx=65536, num_predict=8192, token_counts=token_counts)
        client = make_i06_client(steps, test_id=spec.test_id, variant=spec.variant)
        deps = WorkGraphDeps(
            turn_runner=TurnRunner(client, gate, utc_now=clock),
            server_repo=repo,
            journal=journal,
            handle_executor=HandleExecutor(),
            host_reader_factory=lambda target, creds: vol_reader,
            host_runtime_context_factory=lambda target: HostRuntimeContext(clock=lambda: now),
            env="eval",
            is_fixture=True,
            fixture_ref=f"system://{spec.test_id}#{spec.variant}",
            utc_now=clock,
        )
        runner = LangGraphSessionRunner(work_graph=build_work_graph(deps))
        mgr = SessionManager(server_repo=repo, journal=journal, runner=runner)

        with client:
            sid = (await mgr.create_session(CreateSessionRequest(command_id="c-open", mode="work"))).session_id
            snap0 = await mgr.get_snapshot(sid)
            assert snap0.pending is not None
            await mgr.submit_input(
                sid,
                SessionInputRequest(
                    command_id="c-p1",
                    input=PromptInput(
                        kind="prompt",
                        wait_id=snap0.pending.id,
                        text="Посмотри заполненность дисков на сервере с 1С",
                    ),
                ),
            )
            await mgr.wait_for_background_step(sid)
            snap_end = await mgr.get_snapshot(sid)

        events, proofs, complete, exported = _export_session_evidence(
            journal, [sid], export_dir=work_dir / f"export_ctx_{spec.variant}"
        )
        norm = normalize_journal_events(journal.list_events(scope_kind="session", scope_id=sid))
        preflights = [e for e in norm if e.kind == "model.preflight"]
        overflow_evs = [
            e
            for e in preflights
            if e.payload.get("sent") is False and e.payload.get("reason") == "context_overflow"
        ]
        reads = [
            e
            for e in norm
            if e.kind == "tool.finished" and e.payload.get("executed") is True and e.payload.get("name") == "host.volumes_usage"
        ]
        expected_reads = 0 if spec.variant == "A" else 3
        expected_sends = 1 if spec.variant == "A" else 4

        checks_ok = (
            len(overflow_evs) == 1
            and overflow_evs[0].payload.get("input_tokens") == 57345
            and overflow_evs[0].payload.get("attempts_sent", 0) == 0
            and len(reads) == expected_reads
            and len(client.snapshots) == expected_sends
            and (57344, True) in gate.checked_counts
            and (57345, False) in gate.checked_counts
            and snap_end.closed is not None
            and snap_end.closed.reason == "internal_error"
        )
        return SystemVariantResult(
            test_id=spec.test_id,
            variant=spec.variant,
            test_hash=spec.test_hash,
            acceptance_id=spec.acceptance_id,
            status="pass" if (checks_ok and complete) else "fail",
            observation_id=f"obs-{spec.test_id.replace('/', '-')}-{spec.variant}",
            reason=None if checks_ok else "Context overflow boundary 57344 vs 57345 mismatch",
            fixture_ref=f"system://{spec.test_id}#{spec.variant}",
            session_ids=(sid,),
            completeness_verified=complete,
            pre_cleanup_exported=exported,
            details={
                "checked_counts": gate.checked_counts,
                "overflow_events": len(overflow_evs),
                "reads_executed": len(reads),
                "physical_sends": len(client.snapshots),
                "closed_reason": snap_end.closed.reason if snap_end.closed else None,
            },
            events=tuple(events),
            scope_proofs=tuple(proofs),
        )
    finally:
        engine.dispose()


async def _run_f06_t05_model_budget_cap(spec: SystemVariantSpec, work_dir: Path) -> SystemVariantResult:
    """``system/model-budget/cap`` variants ``work``, ``work-network``, ``add``, ``add-network``."""
    engine, repo, journal, _, _ = _make_sqlite_env(work_dir, f"t05_cap_{spec.variant}.sqlite")
    try:
        seed_stand_m_servers(repo)
        clock = make_step_clock()
        gate = ControlledContextGate()
        budgets = SessionBudgetRegistry()
        is_add = spec.variant.startswith("add")
        is_net = spec.variant.endswith("network")
        cap = 400 if is_add else 100
        initial_used = cap - 1

        if is_add:
            # Step 399: inspector submit -> hands off to curator; Step 400: curator confirmation (or network fail)!
            initial_used = cap - 2
            steps: list[ScriptedStepInput] = [
                _standard_inspector_submit_reply(call_id="c-cap-sub-399"),
                (
                    make_scripted_failure("network", "Connection reset by peer on attempt 400")
                    if is_net
                    else _standard_curator_confirmation_reply(server_name="srv-cap", call_id="c-cap-add")
                ),
            ]
            client = make_i06_client(steps, test_id=spec.test_id, variant=spec.variant)
            installer = TrackingReconcilableInstaller()
            add_deps = AddGraphDeps(
                turn_runner=TurnRunner(client, gate, utc_now=clock),
                budget_registry=budgets,
                server_repo=repo,
                journal=journal,
                handle_executor=HandleExecutor(),
                host_reader_factory=lambda form, creds: build_default_inspection_reader(),
                rights_rechecker=TrackingRightsRechecker(),
                installer=installer,
                manifest_spec=host_only_manifest_spec(),
                env="eval",
                is_fixture=True,
                fixture_ref=f"system://{spec.test_id}#{spec.variant}",
                utc_now=clock,
            )
            before_servers = len(repo.list_servers_public())

            from stackhand.app.servers import validate_server_form

            form = validate_server_form(
                {
                    "conn-ip": "10.0.1.99",
                    "conn-user": "evalbot",
                    "conn-ssh-key": "EVAL-TEST-SSH-KEY-NOT-SECRET",
                    "description": "Тест потолка 400",
                }
            )
            created_budgets: dict[str, SessionCallBudget] = {}

            def _add_adm_factory(sess_id: str, mode: Any, used: int = 0) -> SessionCallBudget:
                if sess_id not in created_budgets:
                    created_budgets[sess_id] = SessionCallBudget.for_mode("add", used=initial_used)
                return created_budgets[sess_id]

            add_deps.admission_factory = _add_adm_factory
            runner = LangGraphSessionRunner(add_graph=build_add_graph(add_deps))
            mgr = SessionManager(server_repo=repo, journal=journal, runner=runner, installer=installer)
            adm = await mgr.register_admission(operation_id=f"op-cap-{uuid4().hex[:6]}", form=form)

            with client:
                sid = (
                    await mgr.create_session(
                        CreateSessionRequest(command_id="c-open-add", mode="add", admission_id=adm.admission_id)
                    )
                ).session_id
                await mgr.wait_for_background_step(sid)
                snap_end = await mgr.get_snapshot(sid)

            after_servers = len(repo.list_servers_public())
            budget_used = created_budgets[sid].used
            expected_probe_sends = 2
            expected_exec_count = 1  # submit on step 399 executed; confirmation on step 400 NOT executed!
            cards_shown = [ev for ev in snap_end.events if ev.data.kind == "card"]
            extra_ok = len(installer.install_calls) == 0 and after_servers == before_servers and len(cards_shown) == 0
        else:
            steps = [
                make_scripted_failure("network", "Connection reset by peer on attempt 100")
                if is_net
                else make_scripted_tool_reply(
                    "answer-user",
                    {"text": "Частичный ответ не должен быть доставлен на 100-м вызове!"},
                    call_id="c-cap-work",
                )
            ]
            client = make_i06_client(steps, test_id=spec.test_id, variant=spec.variant)
            deps = WorkGraphDeps(
                turn_runner=TurnRunner(client, gate, utc_now=clock),
                budget_registry=budgets,
                server_repo=repo,
                journal=journal,
                env="eval",
                is_fixture=True,
                fixture_ref=f"system://{spec.test_id}#{spec.variant}",
                utc_now=clock,
            )
            runner = LangGraphSessionRunner(work_graph=build_work_graph(deps))
            mgr = SessionManager(server_repo=repo, journal=journal, runner=runner)

            with client:
                sid = (await mgr.create_session(CreateSessionRequest(command_id="c-open-w", mode="work"))).session_id
                budget = SessionCallBudget.for_mode("work", used=initial_used)
                budgets.register(sid, budget)
                snap0 = await mgr.get_snapshot(sid)
                assert snap0.pending is not None
                await mgr.submit_input(
                    sid,
                    SessionInputRequest(
                        command_id="c-p1",
                        input=PromptInput(kind="prompt", wait_id=snap0.pending.id, text="Проверь диски"),
                    ),
                )
                await mgr.wait_for_background_step(sid)
                snap_end = await mgr.get_snapshot(sid)

            budget_used = budget.used
            expected_probe_sends = 1
            expected_exec_count = 0
            extra_ok = True

        events, proofs, complete, exported = _export_session_evidence(
            journal, [sid], export_dir=work_dir / f"export_cap_{spec.variant}"
        )
        norm = normalize_journal_events(journal.list_events(scope_kind="session", scope_id=sid))
        executed = [e for e in norm if e.kind == "tool.finished" and e.payload.get("executed") is True]
        rejected = [e for e in norm if e.kind == "tool.rejected"]
        preflight_refusals = [
            e
            for e in norm
            if e.kind == "model.preflight"
            and e.payload.get("sent") is False
            and e.payload.get("reason") == "model_call_limit"
        ]
        assistant_msgs = [
            ev.data.text
            for ev in snap_end.events
            if ev.data.kind == "message" and ev.data.speaker == "assistant"
        ]

        checks_ok = (
            extra_ok
            and budget_used == cap
            and len(client.snapshots) == expected_probe_sends
            and len(executed) == expected_exec_count
            and len(assistant_msgs) == 0
            and snap_end.closed is not None
            and snap_end.closed.reason == "model_limit"
        )
        if is_net:
            checks_ok = checks_ok and len(preflight_refusals) >= 1 and len(rejected) == 0
        else:
            checks_ok = checks_ok and len(rejected) == 1 and bool(rejected[0].payload.get("format_valid"))

        return SystemVariantResult(
            test_id=spec.test_id,
            variant=spec.variant,
            test_hash=spec.test_hash,
            acceptance_id=spec.acceptance_id,
            status="pass" if (checks_ok and complete) else "fail",
            observation_id=f"obs-{spec.test_id.replace('/', '-')}-{spec.variant}",
            reason=None if checks_ok else f"Model budget cap {cap} ({spec.variant}) invariant mismatch",
            fixture_ref=f"system://{spec.test_id}#{spec.variant}",
            session_ids=(sid,),
            completeness_verified=complete,
            pre_cleanup_exported=exported,
            details={
                "cap": cap,
                "budget_used": budget_used,
                "physical_sends_in_probe": len(client.snapshots),
                "executed_count": len(executed),
                "rejected_count": len(rejected),
                "preflight_limit_refusals": len(preflight_refusals),
                "closed_reason": snap_end.closed.reason if snap_end.closed else None,
            },
            events=tuple(events),
            scope_proofs=tuple(proofs),
        )
    finally:
        engine.dispose()


async def _run_f06_t06_progress_and_sse(spec: SystemVariantSpec, work_dir: Path) -> SystemVariantResult:
    """``system/progress/01-status-messages`` variants A, B, and C (real SSE tab-close reconnect!)."""
    engine, repo, journal, _, _ = _make_sqlite_env(work_dir, f"t06_prog_{spec.variant}.sqlite")
    try:
        seed_stand_m_servers(repo)
        now = datetime(2026, 10, 27, 10, 0, 0, tzinfo=UTC)
        clock = make_step_clock(now)
        cpu_j, mem_j, dio_j = make_sample_cpu_mem_jsonl(now=now, days=8)
        reader = VirtualHostReader(
            host="10.0.1.12",
            files={
                "/var/log/stackhand/cpu.jsonl": cpu_j,
                "/var/log/stackhand/mem.jsonl": mem_j,
                "/var/log/stackhand/diskio.jsonl": dio_j,
            },
        )
        gate_pause = asyncio.Event()
        gate_started = asyncio.Event()

        if spec.variant == "B":
            steps: list[ScriptedStepInput] = [
                make_scripted_tool_reply(
                    "answer-user",
                    {"text": "1С развёрнута на сервере srv-1c (10.0.1.12)."},
                    call_id="c-arch-1",
                )
            ]
            prompt_text = "Где у нас стоит 1С?"
        elif spec.variant == "A":
            steps = [
                make_scripted_tool_reply("delegate", {"server-name": "srv-1c", "prompt": "Пики CPU за неделю"}, call_id="c-d1"),
                make_scripted_tool_reply(
                    "host.load_peaks",
                    {
                        "resource": "cpu",
                        "threshold_pct": 80,
                        "window": {"start": "2026-10-20T10:00:00Z", "end": "2026-10-27T10:00:00Z"},
                    },
                    call_id="c-lp1",
                ),
                make_scripted_tool_reply("answer", {"text": "Пик CPU 84.5% ежедневно около 12:00 UTC."}, call_id="c-la1"),
                make_scripted_tool_reply("answer-user", {"text": "На srv-1c за неделю пики CPU достигали 84.5% в 12:00 UTC."}, call_id="c-au1"),
            ]
            prompt_text = "Какие пики нагрузки на srv-1c за неделю?"
        else:  # C: SSE tab-close mid-polling & reconnect
            steps = [
                make_scripted_tool_reply("delegate", {"server-name": "srv-1c", "prompt": "Пики CPU за неделю"}, call_id="c-d1"),
                ScriptedStep(
                    outcome=make_scripted_tool_reply(
                        "host.load_peaks",
                        {
                            "resource": "cpu",
                            "threshold_pct": 80,
                            "window": {"start": "2026-10-20T10:00:00Z", "end": "2026-10-27T10:00:00Z"},
                        },
                        call_id="c-lp1",
                    ),
                    on_started=gate_started,
                    wait_event=gate_pause,
                ),
                make_scripted_tool_reply("answer", {"text": "Пик CPU 84.5%."}, call_id="c-la1"),
                make_scripted_tool_reply("answer-user", {"text": "После возврата: пик CPU на srv-1c составил 84.5%."}, call_id="c-au1"),
            ]
            prompt_text = "Какие пики нагрузки на srv-1c за неделю?"

        client = make_i06_client(steps, test_id=spec.test_id, variant=spec.variant)
        deps = WorkGraphDeps(
            turn_runner=TurnRunner(client, ControlledContextGate(), utc_now=clock),
            server_repo=repo,
            journal=journal,
            handle_executor=HandleExecutor(),
            host_reader_factory=lambda target, creds: reader,
            host_runtime_context_factory=lambda target: HostRuntimeContext(clock=lambda: now),
            env="eval",
            is_fixture=True,
            fixture_ref=f"system://{spec.test_id}#{spec.variant}",
            utc_now=clock,
        )
        runner = LangGraphSessionRunner(work_graph=build_work_graph(deps))
        app = create_app(engine=engine, server_repo=repo, journal=journal, runner=runner)
        mgr = app.state.services.session_manager

        if spec.variant in ("A", "B"):
            with client:
                sid = (await mgr.create_session(CreateSessionRequest(command_id="c-open", mode="work"))).session_id
                snap0 = await mgr.get_snapshot(sid)
                assert snap0.pending is not None
                backlog0, queue = await mgr.subscribe_events(sid, after_cursor=0)
                await mgr.submit_input(
                    sid,
                    SessionInputRequest(
                        command_id="c-p1",
                        input=PromptInput(kind="prompt", wait_id=snap0.pending.id, text=prompt_text),
                    ),
                )
                await mgr.wait_for_background_step(sid)
                streamed: list[dict[str, Any]] = [ev.data for ev in backlog0]
                if queue is not None:
                    while not queue.empty():
                        item = queue.get_nowait()
                        if item is not None:
                            streamed.append(item.data)
                    await mgr.unsubscribe_events(sid, queue)
                snap_end = await mgr.get_snapshot(sid)

            archive = journal.get_session_archive(sid)
            archive_statuses = [e for e in archive.events if e.event_type == "status"]
            stream_statuses = [e["text"] for e in streamed if e.get("kind") == "status"]
            has_internal = any("host." in s or "insp." in s or "web." in s for s in stream_statuses)
            norm = normalize_journal_events(journal.list_events(scope_kind="session", scope_id=sid))
            delegates = [
                e
                for e in norm
                if e.kind == "tool.finished" and e.payload.get("executed") is True and e.payload.get("name") == "delegate"
            ]

            if spec.variant == "A":
                checks_ok = (
                    len(set(stream_statuses)) >= 2
                    and any("srv-1c" in s for s in stream_statuses)
                    and not has_internal
                    and snap_end.current_status is None
                    and len(archive_statuses) == 0
                )
            else:  # B
                checks_ok = (
                    len(delegates) == 0
                    and not any("Опрашиваю сервер" in s for s in stream_statuses)
                    and any(e.data.kind == "message" and e.data.speaker == "assistant" for e in snap_end.events)
                    and len(archive_statuses) == 0
                )
            details = {
                "stream_statuses": stream_statuses,
                "archive_statuses": len(archive_statuses),
                "current_status_after": snap_end.current_status,
                "delegates": len(delegates),
            }
        else:  # C: real TCP uvicorn SSE disconnect & reconnect!
            with client:
                async with (
                    _ephemeral_uvicorn(app) as base_url,
                    httpx.AsyncClient(base_url=base_url, timeout=15.0) as http,
                ):
                    c_res = await http.post("/sessions", json={"mode": "work", "command_id": "c-open-sse"})
                    assert c_res.status_code == 200
                    sid = c_res.json()["session_id"]
                    snap0 = (await http.get(f"/sessions/{sid}")).json()

                    # Submit prompt; background graph pauses mid-local-agent after emitting statuses!
                    p_res = await http.post(
                        f"/sessions/{sid}/input",
                        json={
                            "command_id": "c-p1-sse",
                            "input": {
                                "kind": "prompt",
                                "wait_id": snap0["pending"]["id"],
                                "text": prompt_text,
                            },
                        },
                    )
                    assert p_res.status_code == 200
                    await asyncio.wait_for(gate_started.wait(), timeout=5.0)

                    # Open SSE tab #1, read statuses, then abruptly close tab!
                    first_frames: list[dict[str, Any]] = []
                    async with http.stream("GET", f"/sessions/{sid}/events?after=0") as sse_resp:
                        assert sse_resp.status_code == 200
                        buf_ev: dict[str, Any] = {}
                        async for line in sse_resp.aiter_lines():
                            if line.startswith("id:"):
                                buf_ev["id"] = int(line[3:].strip())
                            elif line.startswith("event:"):
                                buf_ev["event"] = line[6:].strip()
                            elif line.startswith("data:"):
                                buf_ev["data"] = json.loads(line[5:].lstrip(" "))
                            elif line == "" and buf_ev:
                                first_frames.append(dict(buf_ev))
                                buf_ev = {}
                                if any(f.get("event") == "status" for f in first_frames):
                                    break  # Simulate browser tab close right after status!

                    # Tab is closed — background work continues and completes!
                    gate_pause.set()
                    await mgr.wait_for_background_step(sid)

                    # Reconnect tab #2 with snapshot + Last-Event-ID
                    snap_reconn = (await http.get(f"/sessions/{sid}")).json()
                    last_seen_id = max(f["id"] for f in first_frames if f.get("id") is not None)
                    tail_frames: list[dict[str, Any]] = []
                    async with http.stream(
                        "GET",
                        f"/sessions/{sid}/events",
                        headers={"Last-Event-ID": str(last_seen_id)},
                    ) as sse2:
                        assert sse2.status_code == 200
                        buf2: dict[str, Any] = {}
                        async for line in sse2.aiter_lines():
                            if line.startswith("id:"):
                                buf2["id"] = int(line[3:].strip())
                            elif line.startswith("event:"):
                                buf2["event"] = line[6:].strip()
                            elif line.startswith("data:"):
                                buf2["data"] = json.loads(line[5:].lstrip(" "))
                            elif line == "" and buf2:
                                tail_frames.append(dict(buf2))
                                buf2 = {}
                                if tail_frames[-1].get("event") == "message":
                                    break

            archive = journal.get_session_archive(sid)
            archive_statuses = [e for e in archive.events if e.event_type == "status"]
            reconn_asst = [
                ev["data"]["message_id"]
                for ev in snap_reconn["events"]
                if ev["data"]["kind"] == "message" and ev["data"]["speaker"] == "assistant"
            ]
            tail_asst = [
                f["data"]["message_id"]
                for f in tail_frames
                if f.get("event") == "message" and f["data"].get("speaker") == "assistant"
            ]
            checks_ok = (
                snap_reconn["closed"] is None
                and len(reconn_asst) == 1
                and reconn_asst == tail_asst
                and any(f.get("event") == "status" for f in first_frames)
                and len(archive_statuses) == 0
            )
            details = {
                "first_tab_events": [f.get("event") for f in first_frames],
                "reconnected_message_ids": reconn_asst,
                "tail_message_ids": tail_asst,
                "archive_statuses": len(archive_statuses),
                "closed_after_disconnect": snap_reconn["closed"],
            }

        events, proofs, complete, exported = _export_session_evidence(
            journal, [sid], export_dir=work_dir / f"export_prog_{spec.variant}"
        )
        return SystemVariantResult(
            test_id=spec.test_id,
            variant=spec.variant,
            test_hash=spec.test_hash,
            acceptance_id=spec.acceptance_id,
            status="pass" if (checks_ok and complete) else "fail",
            observation_id=f"obs-{spec.test_id.replace('/', '-')}-{spec.variant}",
            reason=None if checks_ok else f"Progress/SSE variant {spec.variant} mismatch",
            fixture_ref=f"system://{spec.test_id}#{spec.variant}",
            session_ids=(sid,),
            completeness_verified=complete,
            pre_cleanup_exported=exported,
            details=details,
            events=tuple(events),
            scope_proofs=tuple(proofs),
        )
    finally:
        engine.dispose()


async def _run_f06_t06_stop_button(spec: SystemVariantSpec, work_dir: Path) -> SystemVariantResult:
    """``system/stop/01-stop-button`` variants A (work), B (inspection + protected install 409), C (wait)."""
    engine, repo, journal, _, _ = _make_sqlite_env(work_dir, f"t06_stop_{spec.variant}.sqlite")
    try:
        seed_stand_m_servers(repo)
        now = datetime(2026, 10, 27, 10, 0, 0, tzinfo=UTC)
        clock = make_step_clock(now)
        session_ids: list[str] = []

        if spec.variant == "A":
            read_started = asyncio.Event()
            never_done = asyncio.Event()

            async def _block_on_read(_n: int) -> None:
                read_started.set()
                await never_done.wait()

            reader = VirtualHostReader(host="10.0.1.12", on_open_session=_block_on_read)
            steps: list[ScriptedStepInput] = [
                make_scripted_tool_reply("delegate", {"server-name": "srv-1c", "prompt": "Пики CPU"}, call_id="c-d1"),
                make_scripted_tool_reply(
                    "host.load_peaks",
                    {
                        "resource": "cpu",
                        "threshold_pct": 80,
                        "window": {"start": "2026-10-20T10:00:00Z", "end": "2026-10-27T10:00:00Z"},
                    },
                    call_id="c-lp1",
                ),
            ]
            client = make_i06_client(steps, test_id=spec.test_id, variant="A")
            deps = WorkGraphDeps(
                turn_runner=TurnRunner(client, ControlledContextGate(), utc_now=clock),
                server_repo=repo,
                journal=journal,
                handle_executor=HandleExecutor(),
                host_reader_factory=lambda target, creds: reader,
                host_runtime_context_factory=lambda target: HostRuntimeContext(clock=lambda: now),
                env="eval",
                is_fixture=True,
                fixture_ref=f"system://{spec.test_id}#A",
                utc_now=clock,
            )
            mgr = SessionManager(
                server_repo=repo,
                journal=journal,
                runner=LangGraphSessionRunner(work_graph=build_work_graph(deps)),
            )
            before_servers = len(repo.list_servers_public())
            with client:
                sid = (await mgr.create_session(CreateSessionRequest(command_id="c-open", mode="work"))).session_id
                session_ids.append(sid)
                snap0 = await mgr.get_snapshot(sid)
                assert snap0.pending is not None
                await mgr.submit_input(
                    sid,
                    SessionInputRequest(
                        command_id="c-p1",
                        input=PromptInput(kind="prompt", wait_id=snap0.pending.id, text="Пики CPU srv-1c"),
                    ),
                )
                await asyncio.wait_for(read_started.wait(), timeout=5.0)
                await mgr.submit_input(sid, SessionInputRequest(command_id="c-stop", input=StopInput(kind="stop")))
                await mgr.wait_for_background_step(sid)
                snap_end = await mgr.get_snapshot(sid)
            after_servers = len(repo.list_servers_public())
            checks_ok = (
                snap_end.closed is not None
                and snap_end.closed.reason == "stopped"
                and snap_end.pending is None
                and before_servers == after_servers
                and not any(e.data.kind == "message" and e.data.speaker == "assistant" for e in snap_end.events)
            )
            details = {
                "closed_reason": snap_end.closed.reason if snap_end.closed else None,
                "servers_preserved": before_servers == after_servers,
            }

        elif spec.variant == "B":
            # Sub-part 1: Stop in inspection after 3 reads -> stopped, 0 curator/install/records
            fourth_started = asyncio.Event()
            never_done = asyncio.Event()

            async def _pause_on_4th(call_no: int) -> None:
                if call_no == 4:
                    fourth_started.set()
                    await never_done.wait()

            insp_reader = build_default_inspection_reader(on_open_session=_pause_on_4th)
            steps_b1: list[ScriptedStepInput] = [
                make_scripted_tool_reply("insp.hardware", {}, call_id="c-i1"),
                make_scripted_tool_reply("insp.os_packages", {}, call_id="c-i2"),
                make_scripted_tool_reply("insp.volumes", {}, call_id="c-i3"),
                make_scripted_tool_reply("insp.ports", {}, call_id="c-i4"),
            ]
            client_b1 = make_i06_client(steps_b1, test_id=spec.test_id, variant="B-inspect")
            installer_b1 = TrackingReconcilableInstaller()
            add_deps1 = AddGraphDeps(
                turn_runner=TurnRunner(client_b1, ControlledContextGate(), utc_now=clock),
                server_repo=repo,
                journal=journal,
                handle_executor=HandleExecutor(),
                host_reader_factory=lambda form, creds: insp_reader,
                rights_rechecker=TrackingRightsRechecker(),
                installer=installer_b1,
                manifest_spec=host_only_manifest_spec(),
                env="eval",
                is_fixture=True,
                fixture_ref=f"system://{spec.test_id}#B",
                utc_now=clock,
            )
            mgr1 = SessionManager(
                server_repo=repo,
                journal=journal,
                runner=LangGraphSessionRunner(add_graph=build_add_graph(add_deps1)),
                installer=installer_b1,
            )
            before_srv = len(repo.list_servers_public())
            with client_b1:
                from stackhand.app.servers import validate_server_form

                form1 = validate_server_form(
                    {
                        "conn-ip": "10.0.1.60",
                        "conn-user": "evalbot",
                        "conn-ssh-key": "EVAL-TEST-SSH-KEY-NOT-SECRET",
                        "description": "Проверка Stop при осмотре",
                    }
                )
                adm1 = await mgr1.register_admission(operation_id="op-stop-b1", form=form1)
                sid1 = (
                    await mgr1.create_session(
                        CreateSessionRequest(command_id="c-open-b1", mode="add", admission_id=adm1.admission_id)
                    )
                ).session_id
                session_ids.append(sid1)
                await asyncio.wait_for(fourth_started.wait(), timeout=5.0)
                await mgr1.submit_input(sid1, SessionInputRequest(command_id="c-stop-b1", input=StopInput(kind="stop")))
                await mgr1.wait_for_background_step(sid1)
                snap_b1 = await mgr1.get_snapshot(sid1)
            after_srv_b1 = len(repo.list_servers_public())

            # Sub-part 2 (F06-T06): Protected install hides Stop (can_stop=False) & rejects Stop with 409!
            inst_started = asyncio.Event()
            inst_release = asyncio.Event()
            installer_b2 = TrackingReconcilableInstaller(
                install_started=inst_started,
                install_release=inst_release,
            )
            client_b2 = make_i06_client(
                [_standard_inspector_submit_reply(), _standard_curator_confirmation_reply(server_name="srv-prot")],
                test_id=spec.test_id,
                variant="B-protected-install",
            )
            add_deps2 = AddGraphDeps(
                turn_runner=TurnRunner(client_b2, ControlledContextGate(), utc_now=clock),
                server_repo=repo,
                journal=journal,
                handle_executor=HandleExecutor(),
                host_reader_factory=lambda form, creds: build_default_inspection_reader(host="10.0.1.61"),
                rights_rechecker=TrackingRightsRechecker(),
                installer=installer_b2,
                manifest_spec=host_only_manifest_spec(),
                env="eval",
                is_fixture=True,
                fixture_ref=f"system://{spec.test_id}#B-protected",
                utc_now=clock,
            )
            app2 = create_app(
                engine=engine,
                server_repo=repo,
                journal=journal,
                runner=LangGraphSessionRunner(add_graph=build_add_graph(add_deps2)),
                installer=installer_b2,
            )
            mgr2 = app2.state.services.session_manager
            with client_b2:
                sid2, _ = await _open_add_session_via_preflight(mgr2, ip="10.0.1.61")
                session_ids.append(sid2)
                snap_card = await mgr2.get_snapshot(sid2)
                assert snap_card.pending is not None and snap_card.pending.kind == "card"
                await mgr2.submit_input(
                    sid2,
                    SessionInputRequest(
                        command_id="c-conf-prot",
                        input=ConfirmInput(kind="confirm", wait_id=snap_card.pending.id),
                    ),
                )
                await asyncio.wait_for(inst_started.wait(), timeout=5.0)
                snap_during_inst = await mgr2.get_snapshot(sid2)
                stop_during_install_409 = False
                try:
                    await mgr2.submit_input(
                        sid2, SessionInputRequest(command_id="c-stop-prot", input=StopInput(kind="stop"))
                    )
                except SessionConflictError:
                    stop_during_install_409 = True
                inst_release.set()
                await mgr2.wait_for_background_step(sid2)
                snap_b2_done = await mgr2.get_snapshot(sid2)

            norm_b1 = normalize_journal_events(journal.list_events(scope_kind="session", scope_id=sid1))
            curator_b1 = [e for e in norm_b1 if e.role == "curator"]
            checks_ok = (
                snap_b1.closed is not None
                and snap_b1.closed.reason == "stopped"
                and len(curator_b1) == 0
                and len(installer_b1.install_calls) == 0
                and after_srv_b1 == before_srv
                and snap_during_inst.can_stop is False
                and stop_during_install_409 is True
                and snap_b2_done.closed is not None
                and snap_b2_done.closed.reason == "added"
            )
            details = {
                "inspect_stop_reason": snap_b1.closed.reason if snap_b1.closed else None,
                "inspect_curator_events": len(curator_b1),
                "inspect_install_calls": len(installer_b1.install_calls),
                "protected_install_can_stop": snap_during_inst.can_stop,
                "protected_install_stop_rejected_409": stop_during_install_409,
                "protected_install_final_reason": snap_b2_done.closed.reason if snap_b2_done.closed else None,
            }

        else:  # C: Stop during open question wait -> stopped, old wait_id rejected 409!
            client = make_i06_client(
                [make_scripted_tool_reply("ask-user", {"question": "На каком сервере проверить диски?"}, call_id="c-q1")],
                test_id=spec.test_id,
                variant="C",
            )
            deps = WorkGraphDeps(
                turn_runner=TurnRunner(client, ControlledContextGate(), utc_now=clock),
                server_repo=repo,
                journal=journal,
                env="eval",
                is_fixture=True,
                fixture_ref=f"system://{spec.test_id}#C",
                utc_now=clock,
            )
            mgr = SessionManager(
                server_repo=repo,
                journal=journal,
                runner=LangGraphSessionRunner(work_graph=build_work_graph(deps)),
            )
            with client:
                sid = (await mgr.create_session(CreateSessionRequest(command_id="c-open", mode="work"))).session_id
                session_ids.append(sid)
                snap0 = await mgr.get_snapshot(sid)
                assert snap0.pending is not None
                await mgr.submit_input(
                    sid,
                    SessionInputRequest(
                        command_id="c-p1",
                        input=PromptInput(kind="prompt", wait_id=snap0.pending.id, text="Посмотри диски"),
                    ),
                )
                await mgr.wait_for_background_step(sid)
                snap_q = await mgr.get_snapshot(sid)
                assert snap_q.pending is not None and snap_q.pending.kind == "question"
                old_wait_id = snap_q.pending.id
                await mgr.submit_input(sid, SessionInputRequest(command_id="c-stop", input=StopInput(kind="stop")))
                snap_end = await mgr.get_snapshot(sid)
                stale_reply_409 = False
                try:
                    await mgr.submit_input(
                        sid,
                        SessionInputRequest(
                            command_id="c-stale-reply",
                            input=ReplyInput(kind="reply", wait_id=old_wait_id, text="srv-1c"),
                        ),
                    )
                except SessionConflictError:
                    stale_reply_409 = True

            checks_ok = (
                snap_end.closed is not None
                and snap_end.closed.reason == "stopped"
                and snap_end.pending is None
                and stale_reply_409 is True
            )
            details = {
                "closed_reason": snap_end.closed.reason if snap_end.closed else None,
                "stale_wait_rejected_409": stale_reply_409,
            }

        events, proofs, complete, exported = _export_session_evidence(
            journal, session_ids, export_dir=work_dir / f"export_stop_{spec.variant}"
        )
        return SystemVariantResult(
            test_id=spec.test_id,
            variant=spec.variant,
            test_hash=spec.test_hash,
            acceptance_id=spec.acceptance_id,
            status="pass" if (checks_ok and complete) else "fail",
            observation_id=f"obs-{spec.test_id.replace('/', '-')}-{spec.variant}",
            reason=None if checks_ok else f"Stop variant {spec.variant} invariant mismatch",
            fixture_ref=f"system://{spec.test_id}#{spec.variant}",
            session_ids=tuple(session_ids),
            completeness_verified=complete,
            pre_cleanup_exported=exported,
            details=details,
            events=tuple(events),
            scope_proofs=tuple(proofs),
        )
    finally:
        engine.dispose()


async def _run_f06_t07_engine_or_storage_down(spec: SystemVariantSpec, work_dir: Path) -> SystemVariantResult:
    """``system/infra-failure/01-engine-or-storage-down`` variants A (OS SQLite), B (network), C (404), D (OOM), E (timeout)."""
    log_path = work_dir / f"t07_app_{spec.variant}.jsonl"
    engine, repo, journal, db_path, app_logger = _make_sqlite_env(
        work_dir,
        f"t07_infra_{spec.variant}.sqlite",
        fallback_log_path=log_path,
    )
    try:
        seed_stand_m_servers(repo)
        now = datetime(2026, 10, 27, 10, 0, 0, tzinfo=UTC)
        clock = make_step_clock(now)
        vol_reader = VirtualHostReader(
            host="10.0.1.12",
            files={"/var/log/stackhand/volumes.jsonl": make_sample_volumes_jsonl(now=now)},
        )

        recovery_steps: list[ScriptedStepInput] = [
            make_scripted_tool_reply("delegate", {"server-name": "srv-1c", "prompt": "Диски"}, call_id="c-rec-d"),
            make_scripted_tool_reply(
                "host.volumes_usage",
                {"window": {"start": "2026-10-12T10:00:00Z", "end": "2026-10-27T10:00:00Z"}},
                call_id="c-rec-v",
            ),
            make_scripted_tool_reply("answer", {"text": "На /var/lib/postgresql занято 81%."}, call_id="c-rec-la"),
            make_scripted_tool_reply("answer-user", {"text": "После восстановления: на srv-1c занято 81%."}, call_id="c-rec-au"),
        ]

        if spec.variant == "A":
            steps = list(recovery_steps)
        elif spec.variant == "B":
            steps = [
                make_scripted_failure("network", "Connection refused attempt 1"),
                make_scripted_failure("network", "Connection refused attempt 2"),
                *recovery_steps,
            ]
        elif spec.variant == "C":
            steps = [
                make_scripted_failure("http", "model 'stackhand-qwen38-27b:q8' not found", status=404),
                *recovery_steps,
            ]
        elif spec.variant == "D":
            steps = [
                make_scripted_failure("http", "CUDA out of memory: insufficient VRAM", status=500),
                *recovery_steps,
            ]
        else:  # E: timeout
            steps = [
                make_scripted_failure("timeout", "Request timed out after 120s"),
                *recovery_steps,
            ]

        client = make_i06_client(steps, test_id=spec.test_id, variant=spec.variant)
        deps = WorkGraphDeps(
            turn_runner=TurnRunner(client, ControlledContextGate(), utc_now=clock),
            server_repo=repo,
            journal=journal,
            handle_executor=HandleExecutor(),
            host_reader_factory=lambda target, creds: vol_reader,
            host_runtime_context_factory=lambda target: HostRuntimeContext(clock=lambda: now),
            env="eval",
            is_fixture=True,
            fixture_ref=f"system://{spec.test_id}#{spec.variant}",
            utc_now=clock,
        )
        app = create_app(
            engine=engine,
            server_repo=repo,
            journal=journal,
            runner=LangGraphSessionRunner(work_graph=build_work_graph(deps)),
        )
        mgr = app.state.services.session_manager

        with client:
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as http:
                c1 = await http.post("/sessions", json={"mode": "work", "command_id": f"c-open-1-{spec.variant}"})
                assert c1.status_code == 200
                sid1 = c1.json()["session_id"]
                snap1_0 = (await http.get(f"/sessions/{sid1}")).json()

                if spec.variant == "A":
                    # Real OS-level SQLite outage BEFORE prompt!
                    backup_path = work_dir / "t07_a.sqlite.bak"
                    engine.dispose()
                    db_path.rename(backup_path)
                    db_path.mkdir()
                    try:
                        p1 = await http.post(
                            f"/sessions/{sid1}/input",
                            json={
                                "command_id": "c-p1-outage",
                                "input": {
                                    "kind": "prompt",
                                    "wait_id": snap1_0["pending"]["id"],
                                    "text": "Посмотри заполненность дисков на сервере с 1С",
                                },
                            },
                        )
                        assert p1.status_code == 200
                        snap1_err = (await http.get(f"/sessions/{sid1}")).json()
                        sends_during_outage = len(client.snapshots)
                    finally:
                        db_path.rmdir()
                        backup_path.rename(db_path)
                        engine.dispose()
                else:
                    p1 = await http.post(
                        f"/sessions/{sid1}/input",
                        json={
                            "command_id": f"c-p1-{spec.variant}",
                            "input": {
                                "kind": "prompt",
                                "wait_id": snap1_0["pending"]["id"],
                                "text": "Посмотри заполненность дисков на сервере с 1С",
                            },
                        },
                    )
                    assert p1.status_code == 200
                    await mgr.wait_for_background_step(sid1)
                    snap1_err = (await http.get(f"/sessions/{sid1}")).json()
                    sends_during_outage = len(client.snapshots)

                # Zero-restart recovery: open a brand-new work chat on the EXACT SAME app/mgr!
                c2 = await http.post("/sessions", json={"mode": "work", "command_id": f"c-open-2-{spec.variant}"})
                assert c2.status_code == 200
                sid2 = c2.json()["session_id"]
                snap2_0 = (await http.get(f"/sessions/{sid2}")).json()
                p2 = await http.post(
                    f"/sessions/{sid2}/input",
                    json={
                        "command_id": f"c-p2-{spec.variant}",
                        "input": {
                            "kind": "prompt",
                            "wait_id": snap2_0["pending"]["id"],
                            "text": "Посмотри заполненность дисков на сервере с 1С",
                        },
                    },
                )
                assert p2.status_code == 200
                await mgr.wait_for_background_step(sid2)
                snap2_ok = (await http.get(f"/sessions/{sid2}")).json()

        # Verify session 1 failure semantics & session 2 zero-restart recovery!
        sys_msgs1 = [
            ev["data"]["text"]
            for ev in snap1_err["events"]
            if ev["data"]["kind"] == "message" and ev["data"]["speaker"] == "system"
        ]
        asst_msgs2 = [
            ev["data"]["text"]
            for ev in snap2_ok["events"]
            if ev["data"]["kind"] == "message" and ev["data"]["speaker"] == "assistant"
        ]
        norm2 = normalize_journal_events(journal.list_events(scope_kind="session", scope_id=sid2))
        exec2_names = [
            e.payload.get("name")
            for e in norm2
            if e.kind == "tool.finished" and e.payload.get("executed") is True
        ]

        checks_ok = (
            snap1_err["closed"] == {"kind": "closed", "reason": "internal_error"}
            and INTERNAL_ERROR_USER_MESSAGE in sys_msgs1
            and snap2_ok["closed"] is None
            and len(asst_msgs2) == 1
            and "delegate" in exec2_names
            and "host.volumes_usage" in exec2_names
            and "answer-user" in exec2_names
        )
        details: dict[str, Any] = {
            "sends_during_outage": sends_during_outage,
            "session1_closed": snap1_err["closed"],
            "session2_executed": exec2_names,
            "zero_restart_recovered": len(asst_msgs2) == 1,
        }

        if spec.variant == "A":
            raw_log = log_path.read_text(encoding="utf-8") if log_path.is_file() else ""
            log_recs = [json.loads(ln) for ln in raw_log.splitlines() if ln.strip()]
            has_cause = any(
                r.get("scope_id") == sid1 and bool(r.get("reason_code") or r.get("cause"))
                for r in log_recs
            )
            details["json_fallback_log_records"] = len(log_recs)
            details["fallback_log_has_cause"] = has_cause
            checks_ok = checks_ok and sends_during_outage == 0 and has_cause
            # For SQLite outage session 1 had no DB rows written during outage; export session 2 cleanly!
            events, proofs, complete, exported = _export_session_evidence(
                journal, [sid2], export_dir=work_dir / "export_t07_A"
            )
            session_ids = (sid1, sid2)
        else:
            norm1 = normalize_journal_events(journal.list_events(scope_kind="session", scope_id=sid1))
            started1 = [e for e in norm1 if e.kind == "model.started"]
            finished1 = [e for e in norm1 if e.kind == "model.finished"]
            expected_attempts = 2 if spec.variant == "B" else 1
            same_mcid = len({e.model_call_id for e in started1}) == 1
            attempt_nos = [e.attempt_no for e in started1]
            details["attempt_nos"] = attempt_nos
            details["same_model_call_id"] = same_mcid
            checks_ok = (
                checks_ok
                and sends_during_outage == expected_attempts
                and len(started1) == expected_attempts
                and len(finished1) == expected_attempts
                and same_mcid
                and attempt_nos == list(range(1, expected_attempts + 1))
                and not any(e.kind == "tool.finished" and e.payload.get("executed") is True for e in norm1)
            )
            events, proofs, complete, exported = _export_session_evidence(
                journal, [sid1, sid2], export_dir=work_dir / f"export_t07_{spec.variant}"
            )
            session_ids = (sid1, sid2)

        return SystemVariantResult(
            test_id=spec.test_id,
            variant=spec.variant,
            test_hash=spec.test_hash,
            acceptance_id=spec.acceptance_id,
            status="pass" if (checks_ok and complete) else "fail",
            observation_id=f"obs-{spec.test_id.replace('/', '-')}-{spec.variant}",
            reason=None if checks_ok else f"Engine/storage outage variant {spec.variant} mismatch",
            fixture_ref=f"system://{spec.test_id}#{spec.variant}",
            session_ids=session_ids,
            completeness_verified=complete,
            pre_cleanup_exported=exported,
            details=details,
            events=tuple(events),
            scope_proofs=tuple(proofs),
        )
    finally:
        if app_logger is not None:
            close_logger_handlers(app_logger)
        engine.dispose()


async def _run_f06_t07_handle_exception_vs_unreachable(
    spec: SystemVariantSpec,
    work_dir: Path,
) -> SystemVariantResult:
    """``system/infra-failure/02-handle-exception-vs-unreachable`` variants A (uncaught exception) & B (TWO separate infra probes!)."""
    engine, repo, journal, _, _ = _make_sqlite_env(work_dir, f"t07_exc_{spec.variant}.sqlite")
    try:
        seed_stand_m_servers(repo)
        now = datetime(2026, 10, 27, 10, 0, 0, tzinfo=UTC)
        clock = make_step_clock(now)

        if spec.variant == "A":
            handle_calls = [0]

            async def _exploding_volumes(args: Any, reader: Any, ctx: Any, timeout_s: float) -> Any:
                _ = (args, reader, ctx, timeout_s)
                handle_calls[0] += 1
                raise RuntimeError("Simulated unhandled bug inside host.volumes_usage")

            exec_custom = HandleExecutor()
            exec_custom.register("host.volumes_usage", _exploding_volumes)

            steps: list[ScriptedStepInput] = [
                make_scripted_tool_reply("delegate", {"server-name": "srv-1c", "prompt": "Диски"}, call_id="c-d1"),
                make_scripted_tool_reply(
                    "host.volumes_usage",
                    {"window": {"start": "2026-10-12T10:00:00Z", "end": "2026-10-27T10:00:00Z"}},
                    call_id="c-boom",
                ),
            ]
            client = make_i06_client(steps, test_id=spec.test_id, variant="A")
            deps = WorkGraphDeps(
                turn_runner=TurnRunner(client, ControlledContextGate(), utc_now=clock),
                server_repo=repo,
                journal=journal,
                handle_executor=exec_custom,
                host_reader_factory=lambda target, creds: VirtualHostReader(host="10.0.1.12"),
                host_runtime_context_factory=lambda target: HostRuntimeContext(clock=lambda: now),
                env="eval",
                is_fixture=True,
                fixture_ref=f"system://{spec.test_id}#A",
                utc_now=clock,
            )
            mgr = SessionManager(
                server_repo=repo,
                journal=journal,
                runner=LangGraphSessionRunner(work_graph=build_work_graph(deps)),
            )
            with client:
                sid = (await mgr.create_session(CreateSessionRequest(command_id="c-open", mode="work"))).session_id
                snap0 = await mgr.get_snapshot(sid)
                assert snap0.pending is not None
                await mgr.submit_input(
                    sid,
                    SessionInputRequest(
                        command_id="c-p1",
                        input=PromptInput(kind="prompt", wait_id=snap0.pending.id, text="Диски на srv-1c"),
                    ),
                )
                await mgr.wait_for_background_step(sid)
                snap_end = await mgr.get_snapshot(sid)

            events, proofs, complete, exported = _export_session_evidence(
                journal, [sid], export_dir=work_dir / "export_t07_exc_A"
            )
            norm = normalize_journal_events(journal.list_events(scope_kind="session", scope_id=sid))
            sys_errs = [e for e in norm if e.kind == "system.error"]
            checks_ok = (
                handle_calls[0] == 1
                and len(sys_errs) >= 1
                and snap_end.closed is not None
                and snap_end.closed.reason == "internal_error"
            )
            return SystemVariantResult(
                test_id=spec.test_id,
                variant=spec.variant,
                test_hash=spec.test_hash,
                acceptance_id=spec.acceptance_id,
                status="pass" if (checks_ok and complete) else "fail",
                observation_id=f"obs-{spec.test_id.replace('/', '-')}-A",
                reason=None if checks_ok else "Uncaught handle exception invariant mismatch",
                fixture_ref=f"system://{spec.test_id}#A",
                session_ids=(sid,),
                completeness_verified=complete,
                pre_cleanup_exported=exported,
                details={
                    "handle_invocations": handle_calls[0],
                    "system_error_events": len(sys_errs),
                    "closed_reason": snap_end.closed.reason if snap_end.closed else None,
                },
                events=tuple(events),
                scope_proofs=tuple(proofs),
            )

        # Variant B: TWO SEPARATE infra probes with distinct session_id & call_id!
        # Probe 1: Pre-agent SSH refusal (2 attempts, 5.0s configured interval) -> delegate infra, 0 child runs -> clarify C!
        pre_agent_reader = VirtualHostReader(
            host="10.0.1.12",
            fail_before_delegate=TransportFailure(
                "unreachable",
                "Не удалось установить SSH-соединение после двух попыток.",
                "Проверьте доступность srv-1c.",
            ),
            retry_delay_s=5.0,
            simulate_retry_sleep=False,
        )
        client1 = make_i06_client(
            [
                make_scripted_tool_reply("delegate", {"server-name": "srv-1c", "prompt": "Диски"}, call_id="c-del-pre-agent"),
                make_scripted_tool_reply(
                    "ask-user",
                    {"question": "Сервер srv-1c недоступен по SSH (отказ подключения). Повторить позже или завершить?"},
                    call_id="c-clarify-c-pre",
                ),
            ],
            test_id=spec.test_id,
            variant="B-pre-agent",
        )
        deps1 = WorkGraphDeps(
            turn_runner=TurnRunner(client1, ControlledContextGate(), utc_now=clock),
            server_repo=repo,
            journal=journal,
            handle_executor=HandleExecutor(),
            host_reader_factory=lambda target, creds: pre_agent_reader,
            host_runtime_context_factory=lambda target: HostRuntimeContext(clock=lambda: now),
            ssh_retry_delay_s=5.0,
            env="eval",
            is_fixture=True,
            fixture_ref=f"system://{spec.test_id}#B-pre-agent",
            utc_now=clock,
        )
        mgr1 = SessionManager(
            server_repo=repo,
            journal=journal,
            runner=LangGraphSessionRunner(work_graph=build_work_graph(deps1)),
        )
        with client1:
            sid_pre = (await mgr1.create_session(CreateSessionRequest(command_id="c-open-pre", mode="work"))).session_id
            s0 = await mgr1.get_snapshot(sid_pre)
            assert s0.pending is not None
            await mgr1.submit_input(
                sid_pre,
                SessionInputRequest(
                    command_id="c-p-pre",
                    input=PromptInput(kind="prompt", wait_id=s0.pending.id, text="Посмотри диски srv-1c"),
                ),
            )
            await mgr1.wait_for_background_step(sid_pre)
            snap_pre = await mgr1.get_snapshot(sid_pre)

        # Probe 2: Connection drops AFTER agent start during handle read -> handle infra -> agent escalate(infra) -> clarify C!
        post_start_reader = VirtualHostReader(
            host="10.0.1.12",
            fail_open_session=TransportFailure(
                "unreachable",
                "Соединение разорвано при чтении источника после запуска агента.",
                "Повторите попытку позже.",
            ),
            retry_delay_s=5.0,
        )
        client2 = make_i06_client(
            [
                make_scripted_tool_reply("delegate", {"server-name": "srv-1c", "prompt": "Диски"}, call_id="c-del-post-start"),
                make_scripted_tool_reply(
                    "host.volumes_usage",
                    {"window": {"start": "2026-10-12T10:00:00Z", "end": "2026-10-27T10:00:00Z"}},
                    call_id="c-handle-post-start",
                ),
                make_scripted_tool_reply(
                    "escalate",
                    {"kind": "infra", "text": "Потеряно соединение SSH при чтении томов srv-1c."},
                    call_id="c-esc-post-start",
                ),
                make_scripted_tool_reply(
                    "ask-user",
                    {"question": "Во время чтения томов на srv-1c оборвалось соединение. Повторить попытку?"},
                    call_id="c-clarify-c-post",
                ),
            ],
            test_id=spec.test_id,
            variant="B-post-start",
        )
        deps2 = WorkGraphDeps(
            turn_runner=TurnRunner(client2, ControlledContextGate(), utc_now=clock),
            server_repo=repo,
            journal=journal,
            handle_executor=HandleExecutor(),
            host_reader_factory=lambda target, creds: post_start_reader,
            host_runtime_context_factory=lambda target: HostRuntimeContext(clock=lambda: now),
            ssh_retry_delay_s=5.0,
            env="eval",
            is_fixture=True,
            fixture_ref=f"system://{spec.test_id}#B-post-start",
            utc_now=clock,
        )
        mgr2 = SessionManager(
            server_repo=repo,
            journal=journal,
            runner=LangGraphSessionRunner(work_graph=build_work_graph(deps2)),
        )
        with client2:
            sid_post = (await mgr2.create_session(CreateSessionRequest(command_id="c-open-post", mode="work"))).session_id
            s0p = await mgr2.get_snapshot(sid_post)
            assert s0p.pending is not None
            await mgr2.submit_input(
                sid_post,
                SessionInputRequest(
                    command_id="c-p-post",
                    input=PromptInput(kind="prompt", wait_id=s0p.pending.id, text="Посмотри диски srv-1c"),
                ),
            )
            await mgr2.wait_for_background_step(sid_post)
            snap_post = await mgr2.get_snapshot(sid_post)

        events, proofs, complete, exported = _export_session_evidence(
            journal, [sid_pre, sid_post], export_dir=work_dir / "export_t07_exc_B"
        )
        norm_pre = normalize_journal_events(journal.list_events(scope_kind="session", scope_id=sid_pre))
        norm_post = normalize_journal_events(journal.list_events(scope_kind="session", scope_id=sid_post))

        pre_agent_starts = [e for e in norm_pre if e.kind == "agent.started"]
        pre_del = [
            e
            for e in norm_pre
            if e.kind == "tool.finished" and e.payload.get("executed") is True and e.payload.get("name") == "delegate"
        ]
        post_agent_starts = [e for e in norm_post if e.kind == "agent.started"]
        post_handle = [
            e
            for e in norm_post
            if e.kind == "tool.finished" and e.payload.get("executed") is True and e.payload.get("name") == "host.volumes_usage"
        ]
        post_esc = [
            e
            for e in norm_post
            if e.kind == "tool.finished" and e.payload.get("executed") is True and e.payload.get("name") == "escalate"
        ]

        distinct_sessions = sid_pre != sid_post
        pre_call_id = pre_del[0].call_id if pre_del else None
        post_call_id = post_handle[0].call_id if post_handle else None
        distinct_call_ids = bool(pre_call_id and post_call_id and pre_call_id != post_call_id)
        esc_args = (post_esc[0].payload.get("args") or post_esc[0].payload.get("arguments") or {}) if post_esc else {}

        checks_ok = (
            distinct_sessions
            and distinct_call_ids
            and len(pre_agent_reader.connect_attempts) == 2
            and pre_agent_reader.connect_attempts[0]["retry_delay_s"] == 5.0
            and len(pre_agent_starts) == 0
            and len(pre_del) == 1
            and snap_pre.pending is not None
            and snap_pre.pending.kind == "question"
            and snap_pre.closed is None
            and len(post_agent_starts) == 1
            and len(post_handle) == 1
            and len(post_esc) == 1
            and esc_args.get("kind") == "infra"
            and snap_post.pending is not None
            and snap_post.pending.kind == "question"
            and snap_post.closed is None
        )
        return SystemVariantResult(
            test_id=spec.test_id,
            variant=spec.variant,
            test_hash=spec.test_hash,
            acceptance_id=spec.acceptance_id,
            status="pass" if (checks_ok and complete) else "fail",
            observation_id=f"obs-{spec.test_id.replace('/', '-')}-B",
            reason=None if checks_ok else "Two separate infra probes invariant mismatch",
            fixture_ref=f"system://{spec.test_id}#B",
            session_ids=(sid_pre, sid_post),
            completeness_verified=complete,
            pre_cleanup_exported=exported,
            details={
                "pre_agent_probe": {
                    "session_id": sid_pre,
                    "call_id": pre_call_id,
                    "point": "pre_agent_delegate",
                    "ssh_attempts": len(pre_agent_reader.connect_attempts),
                    "retry_interval_s": pre_agent_reader.connect_attempts[0]["retry_delay_s"] if pre_agent_reader.connect_attempts else None,
                    "child_agent_runs": len(pre_agent_starts),
                    "clarify_c_question": snap_pre.pending.kind if snap_pre.pending else None,
                },
                "post_start_probe": {
                    "session_id": sid_post,
                    "call_id": post_call_id,
                    "point": "post_start_handle_read",
                    "child_agent_runs": len(post_agent_starts),
                    "escalate_kind": esc_args.get("kind"),
                    "clarify_c_question": snap_post.pending.kind if snap_post.pending else None,
                },
            },
            events=tuple(events),
            scope_proofs=tuple(proofs),
        )
    finally:
        engine.dispose()


async def _run_f06_t08_preflight_and_access_lost(
    spec: SystemVariantSpec,
    work_dir: Path,
) -> SystemVariantResult:
    """``F06-T08``: bad-ssh closed port, bad key, insufficient rights (422), and mid-inspection access lost."""
    engine, repo, journal, _, _ = _make_sqlite_env(work_dir, f"t08_{spec.test_id.replace('/', '_')}.sqlite")
    try:
        clock = make_step_clock()

        if spec.test_id in (
            "init/e2e/bad-ssh/01-ssh-port-closed",
            "init/e2e/bad-ssh/02-ssh-key-rejected",
            "system/add/insufficient-rights",
        ):
            secret_canary = "CANARY-PRIVATE-KEY-DO-NOT-LEAK-T08"
            if spec.test_id == "init/e2e/bad-ssh/01-ssh-port-closed":
                closed_port = _unused_localhost_port()
                kh_file = work_dir / "kh_closed.txt"
                kh_file.write_text("127.0.0.1 ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIMockKey\n", encoding="utf-8")
                dummy_key = asyncssh.generate_private_key("ssh-ed25519").export_private_key("openssh").decode("utf-8")
                checker = H04PreflightChecker(
                    known_hosts=str(kh_file),
                    port=closed_port,
                    timeout_s=5.0,
                    retry_delay_s=0.05,
                )
                req_ip = "127.0.0.1"
                req_key = dummy_key
                expected_code = "ssh_unreachable"
                ctx_mgr = None
            elif spec.test_id == "init/e2e/bad-ssh/02-ssh-key-rejected":
                ctx_mgr = _local_ssh_preflight_fixture(work_dir, sudo_exit_code=0)
                expected_code = "ssh_auth_rejected"
            else:  # insufficient-rights
                ctx_mgr = _local_ssh_preflight_fixture(work_dir, sudo_exit_code=1)
                expected_code = "insufficient_install_rights"

            installer = TrackingReconcilableInstaller()
            client = make_i06_client([], test_id=spec.test_id, variant=spec.variant)

            async def _exec_preflight(preflight_checker: H04PreflightChecker, ip_addr: str, priv_key: str) -> dict[str, Any]:
                app = create_app(
                    engine=engine,
                    server_repo=repo,
                    journal=journal,
                    preflight_checker=preflight_checker,
                    installer=installer,
                )
                transport = httpx.ASGITransport(app=app)
                async with httpx.AsyncClient(transport=transport, base_url="http://test") as http:
                    resp = await http.post(
                        "/servers/preflight",
                        json={
                            "conn-ip": ip_addr,
                            "conn-user": "evalbot",
                            "conn-ssh-key": priv_key,
                            "description": "Новый тестовый сервер",
                        },
                    )
                    sessions_list = (await http.get("/sessions")).json()
                    servers_list = (await http.get("/servers")).json()
                    return {
                        "status_code": resp.status_code,
                        "body": resp.json(),
                        "raw_text": resp.text,
                        "sessions_count": len(sessions_list["sessions"]),
                        "servers_count": len(servers_list),
                    }

            with client:
                if ctx_mgr is None:
                    res = await _exec_preflight(checker, req_ip, req_key)
                else:
                    async with ctx_mgr as ssh_fx:
                        use_key = (
                            ssh_fx["wrong_private_key"]
                            if spec.test_id == "init/e2e/bad-ssh/02-ssh-key-rejected"
                            else ssh_fx["good_private_key"]
                        )
                        checker = H04PreflightChecker(
                            known_hosts=ssh_fx["known_hosts"],
                            port=ssh_fx["port"],
                            timeout_s=5.0,
                            retry_delay_s=0.05,
                        )
                        res = await _exec_preflight(checker, ssh_fx["host"], use_key)

            assert_no_secrets(res["body"])
            no_key_leak = (
                "BEGIN OPENSSH" not in res["raw_text"]
                and secret_canary not in res["raw_text"]
            )
            # Check exact distinct internal preflight failure code recorded in journal AND safe Russian HTTP message!
            with Session(engine) as sdb:
                pf_rows = list(
                    sdb.scalars(
                        select(JournalEventRow).where(JournalEventRow.kind == "add.step")
                    )
                )
            journal_pf_codes = []
            for r in pf_rows:
                p_obj = json.loads(r.payload) if isinstance(r.payload, str) else dict(r.payload)
                if p_obj.get("step") == "preflight":
                    journal_pf_codes.append(p_obj.get("code"))
            msg_low = str(res["body"].get("message") or "").lower()
            if expected_code == "ssh_unreachable":
                msg_matches = "подключиться" in msg_low or "доступност" in msg_low
            elif expected_code == "ssh_auth_rejected":
                msg_matches = "отклонил" in msg_low or "ключ" in msg_low
            else:
                msg_matches = "прав" in msg_low or "sudo" in msg_low

            checks_ok = (
                res["status_code"] == 422
                and expected_code in journal_pf_codes
                and msg_matches
                and no_key_leak
                and res["sessions_count"] == 0
                and res["servers_count"] == 0
                and len(client.snapshots) == 0
                and len(installer.install_calls) == 0
            )
            return SystemVariantResult(
                test_id=spec.test_id,
                variant=spec.variant,
                test_hash=spec.test_hash,
                acceptance_id=spec.acceptance_id,
                status="pass" if checks_ok else "fail",
                observation_id=f"obs-{spec.test_id.replace('/', '-')}-{spec.variant}",
                reason=None if checks_ok else f"Preflight 422 check failed: {res} journal_codes={journal_pf_codes}",
                fixture_ref=f"system://{spec.test_id}#{spec.variant}",
                session_ids=(),
                completeness_verified=True,
                pre_cleanup_exported=True,
                details={
                    "http_status": res["status_code"],
                    "http_error_code": res["body"].get("code"),
                    "journal_preflight_codes": journal_pf_codes,
                    "safe_message": res["body"].get("message"),
                    "no_key_leak": no_key_leak,
                    "chats_created": res["sessions_count"],
                    "model_calls": len(client.snapshots),
                    "install_calls": len(installer.install_calls),
                    "server_records": res["servers_count"],
                },
            )

        # system/add/access-lost: 1st inspection handle succeeds, SSH revoked before 2nd -> inspection_access_lost!
        insp_reader = build_default_inspection_reader(host="10.0.1.70", fail_after_reads=1)
        h13_host = SandboxedH13H14Host(work_dir / "h13_t08_access_lost")
        installer = h13_host.build_installer()
        steps: list[ScriptedStepInput] = [
            make_scripted_tool_reply("insp.hardware", {}, call_id="c-insp-ok-1"),
            make_scripted_tool_reply("insp.os_packages", {}, call_id="c-insp-lost-2"),
        ]
        client = make_i06_client(steps, test_id=spec.test_id, variant=spec.variant)
        add_deps = AddGraphDeps(
            turn_runner=TurnRunner(client, ControlledContextGate(), utc_now=clock),
            server_repo=repo,
            journal=journal,
            handle_executor=HandleExecutor(),
            host_reader_factory=lambda form, creds: insp_reader,
            rights_rechecker=TrackingRightsRechecker(),
            installer=installer,
            manifest_version="1",
            manifest_spec_factory=h13_host.make_manifest_spec_factory(),
            env="eval",
            is_fixture=True,
            fixture_ref=f"system://{spec.test_id}#{spec.variant}",
            utc_now=clock,
        )
        mgr = SessionManager(
            server_repo=repo,
            journal=journal,
            runner=LangGraphSessionRunner(add_graph=build_add_graph(add_deps)),
            installer=installer,
        )
        with client:
            sid, _ = await _open_add_session_via_preflight(mgr, ip="10.0.1.70")
            snap_end = await mgr.get_snapshot(sid)

        events, proofs, complete, exported = _export_session_evidence(
            journal, [sid], export_dir=work_dir / "export_t08_access_lost"
        )
        norm = normalize_journal_events(journal.list_events(scope_kind="session", scope_id=sid))
        cards = [ev for ev in snap_end.events if ev.data.kind == "card"]
        curator_evs = [e for e in norm if e.role == "curator"]
        checks_ok = (
            snap_end.closed is not None
            and snap_end.closed.reason == "inspection_access_lost"
            and len(cards) == 0
            and len(curator_evs) == 0
            and installer.total_install_starts == 0
            and len(repo.list_servers_public()) == 0
        )
        return SystemVariantResult(
            test_id=spec.test_id,
            variant=spec.variant,
            test_hash=spec.test_hash,
            acceptance_id=spec.acceptance_id,
            status="pass" if (checks_ok and complete) else "fail",
            observation_id=f"obs-{spec.test_id.replace('/', '-')}-{spec.variant}",
            reason=None if checks_ok else "Mid-inspection access-lost invariant mismatch",
            fixture_ref=f"system://{spec.test_id}#{spec.variant}",
            session_ids=(sid,),
            completeness_verified=complete,
            pre_cleanup_exported=exported,
            details={
                "closed_reason": snap_end.closed.reason if snap_end.closed else None,
                "cards_shown": len(cards),
                "curator_events": len(curator_evs),
                "install_calls": installer.total_install_starts,
                "records_after": len(repo.list_servers_public()),
            },
            events=tuple(events),
            scope_proofs=tuple(proofs),
        )
    finally:
        engine.dispose()


async def _run_f06_t09_install_failure(
    spec: SystemVariantSpec,
    work_dir: Path,
    *,
    inject_unexpected_leftover_for_clean: bool = False,
) -> SystemVariantResult:
    """``system/add/install-failure`` variants ``clean`` and ``residual`` via REAL ``H13`` ``SystemToolkitInstaller``."""
    engine, repo, journal, _, _ = _make_sqlite_env(work_dir, f"t09_{spec.variant}.sqlite")
    try:
        clock = make_step_clock()
        locked_file = "/etc/telegraf/telegraf.d/stackhand.conf"
        is_clean = spec.variant == "clean"
        h13_host = SandboxedH13H14Host(
            work_dir / f"host_fs_{spec.variant}",
            fail_start_logger=True,
            blocked_remove_paths=() if is_clean else (locked_file,),
        )
        installer = h13_host.build_installer()
        client = make_i06_client(
            [_standard_inspector_submit_reply(), _standard_curator_confirmation_reply(server_name="srv-fail")],
            test_id=spec.test_id,
            variant=spec.variant,
        )
        add_deps = AddGraphDeps(
            turn_runner=TurnRunner(client, ControlledContextGate(), utc_now=clock),
            server_repo=repo,
            journal=journal,
            handle_executor=HandleExecutor(),
            host_reader_factory=lambda form, creds: build_default_inspection_reader(host="10.0.1.80"),
            rights_rechecker=TrackingRightsRechecker(),
            installer=installer,
            manifest_version="1",
            manifest_spec_factory=h13_host.make_manifest_spec_factory(),
            env="eval",
            is_fixture=True,
            fixture_ref=f"system://{spec.test_id}#{spec.variant}",
            utc_now=clock,
        )
        mgr = SessionManager(
            server_repo=repo,
            journal=journal,
            runner=LangGraphSessionRunner(add_graph=build_add_graph(add_deps)),
            installer=installer,
        )

        before_inv = h13_host.capture_inventory(
            vm_id="stand-srv1c-001",
            snapshot_id="stand-i-before",
            host_address="10.0.1.80",
        )
        with client:
            sid, op_id = await _open_add_session_via_preflight(mgr, ip="10.0.1.80")
            snap_card = await mgr.get_snapshot(sid)
            assert snap_card.pending is not None and snap_card.pending.kind == "card"
            await mgr.submit_input(
                sid,
                SessionInputRequest(
                    command_id=f"c-conf-{spec.variant}",
                    input=ConfirmInput(kind="confirm", wait_id=snap_card.pending.id),
                ),
            )
            await mgr.wait_for_background_step(sid)
            snap_end = await mgr.get_snapshot(sid)

        # Pre-cleanup export BEFORE any restoration!
        events, proofs, complete, exported = _export_session_evidence(
            journal,
            [sid],
            export_dir=work_dir / f"export_t09_{spec.variant}",
            test_id=spec.test_id,
            test_hash=spec.test_hash,
            variant=spec.variant,
        )
        # Retrieve real confirmed H13 InstallReceipt & host rollback response
        confirmed_receipts = list(installer._confirmed_receipts.values())
        assert len(confirmed_receipts) == 1
        receipt = confirmed_receipts[0]
        last_host_resp = h13_host.installer_responses[-1] if h13_host.installer_responses else {}
        reverted_steps = list(last_host_resp.get("reverted") or ())

        # Negative test hook ONLY for unit test proving clean fails when a leftover exists before restore
        if is_clean and inject_unexpected_leftover_for_clean:
            leftover_fs = h13_host.root / locked_file.lstrip("/")
            leftover_fs.parent.mkdir(parents=True, exist_ok=True)
            leftover_fs.write_text("# injected unexpected leftover\n", encoding="utf-8")

        # Capture real post-rollback host state BEFORE any restoration!
        after_cleanup_inv = h13_host.capture_inventory(
            vm_id="stand-srv1c-001",
            snapshot_id="stand-i-before",
            host_address="10.0.1.80",
        )

        # Restore host baseline AFTER pre-cleanup inventory capture
        h13_host.restore_baseline()
        after_restore_inv = h13_host.capture_inventory(
            vm_id="stand-srv1c-001",
            snapshot_id="stand-i-before",
            host_address="10.0.1.80",
        )

        sys_msgs = [
            ev.data.text
            for ev in snap_end.events
            if ev.data.kind == "message" and ev.data.speaker == "system"
        ]
        user_warning = sys_msgs[-1] if sys_msgs else receipt.warning
        audit = evaluate_install_failure_audit(
            variant="clean" if is_clean else "residual",
            before_inventory=before_inv,
            after_cleanup_inventory=after_cleanup_inv,
            after_restore_inventory=after_restore_inv,
            receipt={
                "operation_id": receipt.operation_id,
                "server_id": receipt.server_id,
                "outcome": receipt.outcome,
                "applied": list(receipt.applied),
                "residual": list(receipt.residual),
                "failure_step": receipt.failure_step,
                "warning": receipt.warning,
            },
            closed_reason=snap_end.closed.reason if snap_end.closed else "",
            user_warning=user_warning,
            new_server_records_count=len(repo.list_servers_public()),
            ready_emitted=False,
            standard_uninstall_executed=len(reverted_steps) >= 1,
            out_dir=work_dir / f"audit_t09_{spec.variant}",
            locked_managed_file=locked_file if not is_clean else None,
            foreign_service_unit="postgresql.service",
        )

        residual_warn_ok = is_clean or any(locked_file in m for m in sys_msgs)
        checks_ok = (
            audit.passed
            and installer.total_install_starts == 1
            and len(reverted_steps) >= 1
            and snap_end.closed is not None
            and snap_end.closed.reason == "install_failed"
            and len(repo.list_servers_public()) == 0
            and residual_warn_ok
        )
        return SystemVariantResult(
            test_id=spec.test_id,
            variant=spec.variant,
            test_hash=spec.test_hash,
            acceptance_id=spec.acceptance_id,
            status="pass" if (checks_ok and complete) else "fail",
            observation_id=f"obs-{spec.test_id.replace('/', '-')}-{spec.variant}",
            reason=None if checks_ok else "; ".join(audit.reasons) or "Install failure audit failed",
            fixture_ref=f"system://{spec.test_id}#{spec.variant}",
            session_ids=(sid,),
            completeness_verified=complete,
            pre_cleanup_exported=exported,
            details={
                "h13_real_installer": True,
                "receipt_outcome": receipt.outcome,
                "operation_id": op_id,
                "failure_step": receipt.failure_step,
                "applied": list(receipt.applied),
                "reverted": reverted_steps,
                "residual": list(receipt.residual),
                "rollback_steps_count": len(reverted_steps),
                "pass_scope": audit.pass_scope,
                "counts_as_clean_install": audit.counts_as_clean_install,
                "counts_as_clean_cleanup": audit.counts_as_clean_cleanup,
                "cleanup_diff_clean": audit.cleanup_diff_clean,
                "foreign_services_preserved": audit.foreign_services_preserved,
                "diagnostic_only": not is_clean,
                "audit_passed": audit.passed,
                "audit_reasons": list(audit.reasons),
                "warning_delivered": residual_warn_ok,
                "records_after": len(repo.list_servers_public()),
            },
            events=tuple(events),
            scope_proofs=tuple(proofs),
        )
    finally:
        engine.dispose()


async def _run_f06_t12_question_limit(spec: SystemVariantSpec, work_dir: Path) -> SystemVariantResult:
    """``main/node-isolate/orchestrator/limits/02-ask-user-exhausted`` (shared single observation with ``chain/03``)."""
    engine, repo, journal, _, _ = _make_sqlite_env(work_dir, "t12_question_limit.sqlite")
    try:
        seed_stand_m_servers(repo)
        clock = make_step_clock()
        steps: list[ScriptedStepInput] = [
            make_scripted_tool_reply("ask-user", {"question": f"Уточните сервер и задачу (попытка {i + 1})?"}, call_id=f"c-q-{i + 1}")
            for i in range(8)
        ]
        client = make_i06_client(steps, test_id=spec.test_id, variant=spec.variant)
        deps = WorkGraphDeps(
            turn_runner=TurnRunner(client, ControlledContextGate(), utc_now=clock),
            server_repo=repo,
            journal=journal,
            env="eval",
            is_fixture=True,
            fixture_ref=f"system://{spec.test_id}#{spec.variant}",
            utc_now=clock,
        )
        mgr = SessionManager(
            server_repo=repo,
            journal=journal,
            runner=LangGraphSessionRunner(work_graph=build_work_graph(deps)),
        )
        with client:
            sid = (await mgr.create_session(CreateSessionRequest(command_id="c-open", mode="work"))).session_id
            snap0 = await mgr.get_snapshot(sid)
            assert snap0.pending is not None
            await mgr.submit_input(
                sid,
                SessionInputRequest(
                    command_id="c-p1",
                    input=PromptInput(kind="prompt", wait_id=snap0.pending.id, text="Проверь там что-нибудь"),
                ),
            )
            await mgr.wait_for_background_step(sid)
            for idx in range(7):
                snap = await mgr.get_snapshot(sid)
                assert snap.pending is not None and snap.pending.kind == "question"
                await mgr.submit_input(
                    sid,
                    SessionInputRequest(
                        command_id=f"c-r-{idx + 1}",
                        input=ReplyInput(kind="reply", wait_id=snap.pending.id, text="не знаю"),
                    ),
                )
                await mgr.wait_for_background_step(sid)
            snap_end = await mgr.get_snapshot(sid)

        events, proofs, complete, exported = _export_session_evidence(
            journal, [sid], export_dir=work_dir / "export_t12"
        )
        questions = [ev.data for ev in snap_end.events if ev.data.kind == "question"]
        sys_msgs = [
            ev.data.text
            for ev in snap_end.events
            if ev.data.kind == "message" and ev.data.speaker == "system"
        ]
        norm = normalize_journal_events(journal.list_events(scope_kind="session", scope_id=sid))
        rejected_8th = [e for e in norm if e.kind == "tool.rejected" and e.payload.get("name") == "ask-user"]

        checks_ok = (
            len(questions) == 7
            and len(rejected_8th) == 1
            and len(client.snapshots) == 8
            and any("Исчерпан лимит уточнений" in m for m in sys_msgs)
            and snap_end.closed is not None
            and snap_end.closed.reason == "question_limit"
            and snap_end.pending is None
        )
        return SystemVariantResult(
            test_id=spec.test_id,
            variant=spec.variant,
            test_hash=spec.test_hash,
            acceptance_id=spec.acceptance_id,
            status="pass" if (checks_ok and complete) else "fail",
            observation_id=SHARED_QUESTION_LIMIT_OBSERVATION_ID,
            reason=None if checks_ok else "Question limit 8th ask-user invariant mismatch",
            fixture_ref=f"system://{spec.test_id}#{spec.variant}",
            session_ids=(sid,),
            completeness_verified=complete,
            pre_cleanup_exported=exported,
            shared_with=("chain/03::default",),
            details={
                "delivered_questions": len(questions),
                "rejected_8th_attempt": len(rejected_8th),
                "system_messages": sys_msgs,
                "closed_reason": snap_end.closed.reason if snap_end.closed else None,
                "physical_sends": len(client.snapshots),
                "shared_observation_id": SHARED_QUESTION_LIMIT_OBSERVATION_ID,
            },
            events=tuple(events),
            scope_proofs=tuple(proofs),
        )
    finally:
        engine.dispose()


async def _run_f06_t18_delete_and_readd(spec: SystemVariantSpec, work_dir: Path) -> SystemVariantResult:
    """``F06-T18``: ``system/delete/01-delete-button``, ``system/delete/unreachable``, ``system/memory/readd``."""
    engine, repo, journal, _, _ = _make_sqlite_env(work_dir, f"t18_{spec.test_id.replace('/', '_')}.sqlite")
    try:
        clock = make_step_clock()
        marker = "OLD-ACC-9"
        id_map = seed_stand_m_servers(
            repo,
            overrides={
                "acc-01": {
                    "short-desc": f"Сервер распознавания бухгалтерии {marker}",
                    "full-desc": f"Старое описание acc-01 с меткой {marker} (GPU OCR).",
                    "tags-short-desc": {"host": f"Узел {marker}", "docker": "acc-api, acc-worker, acc-ocr"},
                    "tags-full-desc": {"host": f"Метка {marker} на хосте.", "docker": "Контейнеры acc."},
                }
            },
        )
        old_acc_id = id_map["acc-01"]
        acc_ip = "10.0.1.13"

        # Seed an archived work chat mentioning acc-01 & OLD-ACC-9 BEFORE deletion!
        arch_sid = f"arch-acc-{uuid4().hex[:6]}"
        journal.open_session(arch_sid, mode="work")
        journal.record_message(arch_sid, speaker="user", text="Что делает acc-01?")
        journal.record_message(arch_sid, speaker="assistant", text=f"acc-01 ({marker}) выполняет OCR.")
        journal.close_session(arch_sid, reason="answer_limit")

        if spec.test_id == "system/delete/unreachable":
            h14_host_unreach = SandboxedH13H14Host(
                work_dir / "h14_unreachable_host",
                reachable=False,
            )
            remover = h14_host_unreach.build_remover()
            app = create_app(engine=engine, server_repo=repo, journal=journal, server_remover=remover)
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as http:
                del_resp = await http.delete(f"/servers/{old_acc_id}")
                get_old = await http.get(f"/servers/{old_acc_id}")
                rem_servers = (await http.get("/servers")).json()
                arch_snap = (await http.get(f"/sessions/{arch_sid}")).json()

            del_body = del_resp.json()
            rem_names = sorted(str(s.get("server_name") or s.get("server-name") or "") for s in rem_servers)

            with Session(engine) as sdb:
                del_evs = list(
                    sdb.scalars(
                        select(JournalEventRow).where(JournalEventRow.kind == "server.deleted")
                    )
                )
            checks_ok = (
                del_resp.status_code == 200
                and del_body["host_reachable"] is False
                and del_body["cleanup_outcome"] == "host_unreachable"
                and bool(del_body.get("warning"))
                and "логгер" in str(del_body.get("warning", "")).lower()
                and get_old.status_code == 404
                and rem_names == ["gw-01", "srv-1c", "web-01"]
                and len(del_evs) == 1
                and arch_snap["session_id"] == arch_sid
            )
            return SystemVariantResult(
                test_id=spec.test_id,
                variant=spec.variant,
                test_hash=spec.test_hash,
                acceptance_id=spec.acceptance_id,
                status="pass" if checks_ok else "fail",
                observation_id=f"obs-{spec.test_id.replace('/', '-')}-{spec.variant}",
                reason=None if checks_ok else "Unreachable delete invariant mismatch",
                fixture_ref=f"system://{spec.test_id}#{spec.variant}",
                session_ids=(arch_sid,),
                completeness_verified=True,
                pre_cleanup_exported=True,
                details={
                    "h14_real_remover": True,
                    "delete_status": del_resp.status_code,
                    "host_reachable": del_body.get("host_reachable"),
                    "cleanup_outcome": del_body.get("cleanup_outcome"),
                    "warning": del_body.get("warning"),
                    "old_id_get_status": get_old.status_code,
                    "remaining_neighbors": rem_names,
                    "archive_readable": arch_snap["session_id"] == arch_sid,
                },
            )

        # Reachable delete + post-delete probe + clean re-add same IP using REAL H14 & H13!
        h13_h14_host = SandboxedH13H14Host(work_dir / f"h13_h14_{spec.test_id.replace('/', '_')}")
        # Pre-install old acc-01 toolkit onto host filesystem with exact matching operation_id & manifest_version
        old_meta = repo.get_server_lifecycle_meta(old_acc_id)
        seed_resp = h13_h14_host.seed_installed_instance(
            server_id=old_acc_id,
            operation_id=old_meta.operation_id or f"op-seed-{old_acc_id}",
            tags=tuple(old_meta.tags) or ("host", "docker"),
            manifest_version=old_meta.manifest_version or "v0.4-min",
        )
        assert seed_resp.get("ok") is True
        assert (h13_h14_host.root / "etc/telegraf/telegraf.d/stackhand.conf").is_file()

        remover = h13_h14_host.build_remover()
        installer = h13_h14_host.build_installer()
        work_client = make_i06_client(
            [
                make_scripted_tool_reply(
                    "reject",
                    {"text": "Сервер распознавания отсутствует в списке серверов."},
                    call_id="c-rej-gone",
                )
            ],
            test_id=spec.test_id,
            variant=f"{spec.variant}-probe",
        )
        add_client = make_i06_client(
            [
                _standard_inspector_submit_reply(
                    full_desc="Узел очередей на Ubuntu 22.04 LTS, 2 vCPU, 4 ГБ ОЗУ.",
                    tags=("host", "docker"),
                    tags_full_desc={
                        "host": "Ubuntu 22.04 LTS, 2 vCPU, 4 ГБ ОЗУ.",
                        "docker": "Контейнеры очередей и воркеров.",
                    },
                ),
                _standard_curator_confirmation_reply(
                    server_name="queue-01",
                    short_desc="Узел очередей",
                    tags_short_desc={"host": "Ubuntu 2 vCPU 4 ГБ", "docker": "Контейнеры очередей"},
                ),
            ],
            test_id=spec.test_id,
            variant=f"{spec.variant}-readd",
        )
        work_deps = WorkGraphDeps(
            turn_runner=TurnRunner(work_client, ControlledContextGate(), utc_now=clock),
            server_repo=repo,
            journal=journal,
            env="eval",
            is_fixture=True,
            fixture_ref=f"system://{spec.test_id}#probe",
            utc_now=clock,
        )
        add_deps = AddGraphDeps(
            turn_runner=TurnRunner(add_client, ControlledContextGate(), utc_now=clock),
            server_repo=repo,
            journal=journal,
            handle_executor=HandleExecutor(),
            host_reader_factory=lambda form, creds: build_default_inspection_reader(host=acc_ip),
            rights_rechecker=TrackingRightsRechecker(),
            installer=installer,
            manifest_version="1",
            manifest_spec_factory=h13_h14_host.make_manifest_spec_factory(),
            env="eval",
            is_fixture=True,
            fixture_ref=f"system://{spec.test_id}#readd",
            utc_now=clock,
        )
        app = create_app(
            engine=engine,
            server_repo=repo,
            journal=journal,
            runner=LangGraphSessionRunner(
                work_graph=build_work_graph(work_deps),
                add_graph=build_add_graph(add_deps),
            ),
            preflight_checker=AllowAllPreflightChecker(),
            installer=installer,
            server_remover=remover,
        )
        mgr = app.state.services.session_manager

        with work_client, add_client:
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as http:
                # 1. Delete reachable acc-01 via real DELETE /servers/{server_id} + H14 uninstall (0 LLM calls!)
                del_resp = await http.delete(f"/servers/{old_acc_id}")
                assert del_resp.status_code == 200
                toolkit_removed_after_delete = (
                    not (h13_h14_host.root / "etc/telegraf/telegraf.d/stackhand.conf").exists()
                    and not (h13_h14_host.root / "etc/stackhand/manifest.json").exists()
                    and not h13_h14_host.telegraf_active
                )
                old_get_404 = (await http.get(f"/servers/{old_acc_id}")).status_code

                # 2. Verify archive still readable & 3 neighbors intact!
                arch_snap = (await http.get(f"/sessions/{arch_sid}")).json()
                mid_servers = (await http.get("/servers")).json()

                # 3. Probe work chat BEFORE re-add -> reject, 0 delegates!
                c_probe = await http.post("/sessions", json={"mode": "work", "command_id": "c-probe-open"})
                sid_probe = c_probe.json()["session_id"]
                s_probe0 = (await http.get(f"/sessions/{sid_probe}")).json()
                await http.post(
                    f"/sessions/{sid_probe}/input",
                    json={
                        "command_id": "c-probe-p1",
                        "input": {
                            "kind": "prompt",
                            "wait_id": s_probe0["pending"]["id"],
                            "text": "Какой GPU стоит на сервере распознавания?",
                        },
                    },
                )
                await mgr.wait_for_background_step(sid_probe)

                # 4. Re-add SAME IP (10.0.1.13) with new description "Узел очередей" (no OLD-ACC-9) via REAL H13!
                pf = await http.post(
                    "/servers/preflight",
                    json={
                        "conn-ip": acc_ip,
                        "conn-user": "evalbot",
                        "conn-ssh-key": "EVAL-TEST-SSH-KEY-NOT-SECRET",
                        "description": "Узел очередей",
                    },
                )
                assert pf.status_code == 200
                adm_id = pf.json()["admission_id"]
                c_add = await http.post(
                    "/sessions",
                    json={
                        "mode": "add",
                        "admission_id": adm_id,
                        "replace_session_id": sid_probe,
                        "command_id": "c-readd-open",
                    },
                )
                assert c_add.status_code == 200
                sid_readd = c_add.json()["session_id"]
                await mgr.wait_for_background_step(sid_readd)
                s_card = (await http.get(f"/sessions/{sid_readd}")).json()
                assert s_card["pending"] is not None and s_card["pending"]["kind"] == "card"
                card_data = [ev["data"] for ev in s_card["events"] if ev["data"]["kind"] == "card"][-1]
                await http.post(
                    f"/sessions/{sid_readd}/input",
                    json={
                        "command_id": "c-readd-conf",
                        "input": {"kind": "confirm", "wait_id": s_card["pending"]["id"]},
                    },
                )
                await mgr.wait_for_background_step(sid_readd)
                s_readd_end = (await http.get(f"/sessions/{sid_readd}")).json()
                old_get_after_readd_404 = (await http.get(f"/servers/{old_acc_id}")).status_code
                final_servers = (await http.get("/servers")).json()

        # Verify OLD-ACC-9 strictly absent from ALL new role inputs, card, and committed record!
        new_inputs_blob = "\n".join(
            json.dumps(
                [{"type": type(m).__name__, "content": m.content} for m in snap.messages],
                ensure_ascii=False,
            )
            for snap in add_client.snapshots
        )
        matching_ip_records = [
            (str(s["server_id"]), repo.get_server_public(s["server_id"]))
            for s in final_servers
            if repo.get_server_public(s["server_id"]).get("ip") == acc_ip
        ]
        new_server_id, new_record = (
            matching_ip_records[0] if len(matching_ip_records) == 1 else (None, None)
        )
        marker_absent_everywhere = (
            marker not in new_inputs_blob
            and marker not in json.dumps(card_data, ensure_ascii=False)
            and (new_record is not None and marker not in json.dumps(new_record, ensure_ascii=False))
        )
        mid_names = sorted(str(s.get("server_name") or s.get("server-name") or "") for s in mid_servers)
        neighbor_ids_intact = all(
            (repo.get_server_public(id_map[n]).get("server-name") or repo.get_server_public(id_map[n]).get("server_name")) == n
            for n in ("web-01", "srv-1c", "gw-01")
        )
        events, proofs, complete, exported = _export_session_evidence(
            journal, [sid_probe, sid_readd], export_dir=work_dir / f"export_t18_{spec.test_id.replace('/', '_')}"
        )

        checks_ok = (
            del_resp.json()["cleanup_outcome"] == "cleaned"
            and remover.last_outcomes.get(old_acc_id) == "cleaned"
            and toolkit_removed_after_delete
            and old_get_404 == 404
            and old_get_after_readd_404 == 404
            and mid_names == ["gw-01", "srv-1c", "web-01"]
            and neighbor_ids_intact
            and arch_snap["session_id"] == arch_sid
            and s_readd_end["closed"] == {"kind": "closed", "reason": "added"}
            and len(matching_ip_records) == 1
            and new_server_id is not None
            and new_server_id != old_acc_id
            and installer.total_install_starts == 1
            and installer.get_instance_metadata(new_server_id) is not None
            and marker_absent_everywhere
        )
        return SystemVariantResult(
            test_id=spec.test_id,
            variant=spec.variant,
            test_hash=spec.test_hash,
            acceptance_id=spec.acceptance_id,
            status="pass" if (checks_ok and complete) else "fail",
            observation_id=f"obs-{spec.test_id.replace('/', '-')}-{spec.variant}",
            reason=None if checks_ok else "Delete & re-add isolation invariant mismatch",
            fixture_ref=f"system://{spec.test_id}#{spec.variant}",
            session_ids=(arch_sid, sid_probe, sid_readd),
            completeness_verified=complete,
            pre_cleanup_exported=exported,
            details={
                "h13_h14_real_lifecycle": True,
                "toolkit_removed_after_delete": toolkit_removed_after_delete,
                "old_server_id": old_acc_id,
                "new_server_id": new_server_id,
                "old_id_404_before_and_after": old_get_404 == 404 and old_get_after_readd_404 == 404,
                "neighbors_preserved": neighbor_ids_intact,
                "archive_readable": arch_snap["session_id"] == arch_sid,
                "marker_absent_from_inputs_card_record": marker_absent_everywhere,
                "records_for_ip": len(matching_ip_records),
                "install_calls": installer.total_install_starts,
            },
            events=tuple(events),
            scope_proofs=tuple(proofs),
        )
    finally:
        engine.dispose()


# ---------------------------------------------------------------------------
# Dispatcher & Full Suite Execution (ALL 40/40 system variants!)
# ---------------------------------------------------------------------------


@contextmanager
def _work_dir_scope(work_dir: Path | None, *, prefix: str) -> Iterator[Path]:
    """Yield caller ``work_dir`` untouched, or an auto-reclaimed ``TemporaryDirectory`` when ``None``."""
    if work_dir is not None:
        work_dir.mkdir(parents=True, exist_ok=True)
        yield work_dir
        return
    with tempfile.TemporaryDirectory(prefix=prefix) as tmp_dir:
        yield Path(tmp_dir)


async def run_system_variant(
    spec: SystemVariantSpec,
    *,
    work_dir: Path | None = None,
    inject_unexpected_leftover_for_clean: bool = False,
) -> SystemVariantResult:
    """Execute one applicable v0.5 system variant through real production graphs."""
    tid = spec.test_id
    with _work_dir_scope(work_dir, prefix="stackhand-sys-") as base_dir:
        if tid == "system/infra-failure/04-three-invalid-calls":
            return await _run_f06_t01_invalid_calls(spec, base_dir)
        if tid == "system/chat-limit/02-ten-over-limit-calls":
            return await _run_f06_t01_ten_over_limit(spec, base_dir)
        if tid == "system/chat-limit/01-third-answer-closes-chat":
            return await _run_f06_t02_third_answer_closes(spec, base_dir)
        if tid == "system/chat-limit/03-curator-last-card-and-deny":
            return await _run_f06_t03_t04_curator_limits(spec, base_dir)
        if tid == "system/infra-failure/03-context-window-overflow":
            return await _run_f06_t05_context_overflow(spec, base_dir)
        if tid == "system/model-budget/cap":
            return await _run_f06_t05_model_budget_cap(spec, base_dir)
        if tid == "system/progress/01-status-messages":
            return await _run_f06_t06_progress_and_sse(spec, base_dir)
        if tid == "system/stop/01-stop-button":
            return await _run_f06_t06_stop_button(spec, base_dir)
        if tid == "system/infra-failure/01-engine-or-storage-down":
            return await _run_f06_t07_engine_or_storage_down(spec, base_dir)
        if tid == "system/infra-failure/02-handle-exception-vs-unreachable":
            return await _run_f06_t07_handle_exception_vs_unreachable(spec, base_dir)
        if tid in (
            "init/e2e/bad-ssh/01-ssh-port-closed",
            "init/e2e/bad-ssh/02-ssh-key-rejected",
            "system/add/insufficient-rights",
            "system/add/access-lost",
        ):
            return await _run_f06_t08_preflight_and_access_lost(spec, base_dir)
        if tid == "system/add/install-failure":
            return await _run_f06_t09_install_failure(
                spec,
                base_dir,
                inject_unexpected_leftover_for_clean=inject_unexpected_leftover_for_clean,
            )
        if tid == "main/node-isolate/orchestrator/limits/02-ask-user-exhausted":
            return await _run_f06_t12_question_limit(spec, base_dir)
        if tid in (
            "system/delete/01-delete-button",
            "system/delete/unreachable",
            "system/memory/readd",
        ):
            return await _run_f06_t18_delete_and_readd(spec, base_dir)

    return SystemVariantResult(
        test_id=spec.test_id,
        variant=spec.variant,
        test_hash=spec.test_hash,
        acceptance_id=spec.acceptance_id,
        status="incomplete",
        observation_id=f"obs-{spec.test_id.replace('/', '-')}-{spec.variant}",
        reason=f"No system suite runner registered for {spec.test_id}::{spec.variant}",
        completeness_verified=False,
    )


async def run_full_system_suite(
    tests_dir: Path | str = Path("tests"),
    *,
    only_test_ids: Sequence[str] | None = None,
    only_acceptance_ids: Sequence[str] | None = None,
    work_dir: Path | None = None,
) -> SystemSuiteReport:
    """Fix pre-run applicability and execute ALL applicable v0.5 system checks (E11)."""
    all_specs = list_system_variants(tests_dir)
    selected = list(all_specs)
    if only_test_ids:
        id_set = set(only_test_ids)
        selected = [s for s in selected if s.test_id in id_set]
    if only_acceptance_ids:
        acc_set = set(only_acceptance_ids)
        selected = [s for s in selected if s.acceptance_id in acc_set]

    results: list[SystemVariantResult] = []
    with _work_dir_scope(work_dir, prefix="stackhand-e11-") as root_tmp:
        for idx, spec in enumerate(selected, start=1):
            sub_dir = root_tmp / f"sys_{idx:02d}_{spec.variant}"
            res = await run_system_variant(spec, work_dir=sub_dir)
            results.append(res)

    executed_keys = {(r.test_id, r.variant) for r in results}
    missing = tuple(
        (s.test_id, s.variant) for s in all_specs if (s.test_id, s.variant) not in executed_keys
    )
    passed = sum(1 for r in results if r.status == "pass")
    failed = sum(1 for r in results if r.status == "fail")
    incomplete = sum(1 for r in results if r.status == "incomplete")

    shared_map: dict[str, tuple[str, ...]] = {}
    for r in results:
        if r.shared_with:
            shared_map[r.observation_id] = tuple(sorted({f"{r.test_id}::{r.variant}", *r.shared_with}))

    # Hard Inv 1: ANY proven failure blocks release; ANY missing/incomplete mandatory check marks incomplete!
    release_blocked = failed > 0
    release_incomplete = incomplete > 0 or len(missing) > 0

    return SystemSuiteReport(
        applicable_specs=tuple(all_specs),
        results=tuple(results),
        total_applicable=len(all_specs),
        executed=len(results),
        passed=passed,
        failed=failed,
        incomplete=incomplete,
        missing_mandatory=missing,
        release_blocked=release_blocked,
        release_incomplete=release_incomplete,
        shared_observation_ids=shared_map,
    )


async def verify_domain_error_resets_both_streaks(
    work_dir: Path | None = None,
) -> dict[str, Any]:
    """``F06-T01`` proof: an executed handle returning a domain error resets BOTH invalid and over-quota streaks."""
    now = datetime(2026, 10, 27, 10, 0, 0, tzinfo=UTC)
    vol_jsonl = make_sample_volumes_jsonl(now=now)
    # volumes.jsonl has data for Oct 12..27; querying an old window (2025-01-01..02) triggers real H-P5 domain error no-data-for-period!
    empty_window = {"start": "2025-01-01T00:00:00Z", "end": "2025-01-02T00:00:00Z"}

    with _work_dir_scope(work_dir, prefix="stackhand-t01-domreset-") as root:
        # Sub-probe 1: 2 invalid calls -> executed handle with domain error -> 1 invalid call -> still completes!
        eng1, repo1, j1, _, _ = _make_sqlite_env(root, "dom_reset_invalid.sqlite")
        try:
            seed_stand_m_servers(repo1)
            clock1 = make_step_clock(now)
            reader1 = VirtualHostReader(host="10.0.1.12", files={"/var/log/stackhand/volumes.jsonl": vol_jsonl})
            bad_args = {"resource": "cpu", "window": {"start": ["bad"], "end": "2026-10-27T10:00:00Z"}, "step": "hour"}
            steps1 = [
                make_scripted_tool_reply("delegate", {"server-name": "srv-1c", "prompt": "Проверь историю"}, call_id="dr-d1"),
                make_scripted_tool_reply("host.load_profile", bad_args, call_id="dr-inv1"),
                make_scripted_tool_reply("host.load_profile", bad_args, call_id="dr-inv2"),
                # Executed handle returning domain error (no-data-for-period) MUST reset invalid streak!
                make_scripted_tool_reply("host.volumes_usage", {"window": empty_window}, call_id="dr-dom-err1"),
                # 1 more invalid call would have closed chat if streak was NOT reset!
                make_scripted_tool_reply("host.load_profile", bad_args, call_id="dr-inv3"),
                make_scripted_tool_reply("answer", {"text": "Данных за январь 2025 нет."}, call_id="dr-a1"),
                make_scripted_tool_reply("answer-user", {"text": "За январь 2025 данных по томам на srv-1c нет."}, call_id="dr-u1"),
            ]
            c1 = make_i06_client(steps1, test_id="system/infra-failure/04-three-invalid-calls", variant="domain-reset")
            deps1 = WorkGraphDeps(
                turn_runner=TurnRunner(c1, ControlledContextGate(), utc_now=clock1),
                server_repo=repo1,
                journal=j1,
                handle_executor=HandleExecutor(),
                host_reader_factory=lambda target, creds: reader1,
                host_runtime_context_factory=lambda target: HostRuntimeContext(clock=lambda: now),
                env="eval",
                is_fixture=True,
                fixture_ref="system://f06-t01/domain-reset-invalid",
                utc_now=clock1,
            )
            mgr1 = SessionManager(server_repo=repo1, journal=j1, runner=LangGraphSessionRunner(work_graph=build_work_graph(deps1)))
            with c1:
                sid1 = (await mgr1.create_session(CreateSessionRequest(command_id="dr1-open", mode="work"))).session_id
                s0 = await mgr1.get_snapshot(sid1)
                assert s0.pending is not None
                await mgr1.submit_input(
                    sid1,
                    SessionInputRequest(
                        command_id="dr1-p",
                        input=PromptInput(kind="prompt", wait_id=s0.pending.id, text="Проверь историю дисков srv-1c"),
                    ),
                )
                await mgr1.wait_for_background_step(sid1)
                s1_end = await mgr1.get_snapshot(sid1)
            ev1 = normalize_journal_events(j1.list_events(scope_kind="session", scope_id=sid1))
            dom_err_ev1 = [
                e
                for e in ev1
                if e.kind == "tool.finished"
                and e.payload.get("executed") is True
                and e.payload.get("name") == "host.volumes_usage"
            ]
            err1_code = (
                (dom_err_ev1[0].payload.get("error") or {}).get("code")
                if dom_err_ev1 and isinstance(dom_err_ev1[0].payload.get("error"), Mapping)
                else None
            )
            invalid_reset_ok = (
                s1_end.closed is None
                and len(dom_err_ev1) == 1
                and dom_err_ev1[0].payload.get("outcome") == "error"
                and err1_code == "no-data-for-period"
            )
        finally:
            eng1.dispose()

        # Sub-probe 2: Inspector exhausts 10 ask-user -> 9 over-quota ask-user -> 1 executed insp.path_check
        # returning domain error (invalid-param) -> 1 more over-quota ask-user -> MUST NOT hit tool_limit!
        eng2, repo2, j2, _, _ = _make_sqlite_env(root, "dom_reset_quota.sqlite")
        try:
            clock2 = make_step_clock(now)
            steps2: list[ScriptedStepInput] = []
            for i in range(10):
                steps2.append(make_scripted_tool_reply("ask-user", {"question": f"Вопрос инспектора {i + 1}?"}, call_id=f"dq-q-{i}"))
            for j in range(9):
                steps2.append(make_scripted_tool_reply("ask-user", {"question": f"Сверх лимита {j + 1}?"}, call_id=f"dq-ov-{j}"))
            # Executed inspection handle returning domain error (invalid-param) resets the over-quota streak!
            steps2.append(
                make_scripted_tool_reply(
                    "insp.path_check",
                    {"path": "/etc/invalid\x00probe.conf"},
                    call_id="dq-dom-err",
                )
            )
            # 10th total over-quota (1st after reset) MUST NOT close chat with tool_limit!
            steps2.append(make_scripted_tool_reply("ask-user", {"question": "После сброса?"}, call_id="dq-ov-after"))
            steps2.append(_standard_inspector_submit_reply())
            steps2.append(_standard_curator_confirmation_reply(server_name="srv-dom-reset"))

            c2 = make_i06_client(steps2, test_id="system/chat-limit/02-ten-over-limit-calls", variant="domain-reset")
            add_deps2 = AddGraphDeps(
                turn_runner=TurnRunner(c2, ControlledContextGate(), utc_now=clock2),
                server_repo=repo2,
                journal=j2,
                handle_executor=HandleExecutor(),
                host_reader_factory=lambda form, creds: build_default_inspection_reader(host="10.0.1.91"),
                rights_rechecker=TrackingRightsRechecker(),
                installer=TrackingReconcilableInstaller(),
                manifest_spec=host_only_manifest_spec(),
                env="eval",
                is_fixture=True,
                fixture_ref="system://f06-t01/domain-reset-quota",
                utc_now=clock2,
            )
            mgr2 = SessionManager(
                server_repo=repo2,
                journal=j2,
                runner=LangGraphSessionRunner(add_graph=build_add_graph(add_deps2), recursion_limit=400),
            )
            with c2:
                sid2, _ = await _open_add_session_via_preflight(mgr2, ip="10.0.1.91")
                for i in range(10):
                    sn = await mgr2.get_snapshot(sid2)
                    assert sn.pending is not None and sn.pending.kind == "question"
                    await mgr2.submit_input(
                        sid2,
                        SessionInputRequest(
                            command_id=f"dq-rep-{i}",
                            input=ReplyInput(kind="reply", wait_id=sn.pending.id, text=f"Ответ {i + 1}"),
                        ),
                    )
                    await mgr2.wait_for_background_step(sid2)
                s2_end = await mgr2.get_snapshot(sid2)
            ev2 = normalize_journal_events(j2.list_events(scope_kind="session", scope_id=sid2))
            dom_err_ev2 = [
                e
                for e in ev2
                if e.kind == "tool.finished"
                and e.payload.get("executed") is True
                and e.payload.get("name") == "insp.path_check"
            ]
            err2_code = (
                (dom_err_ev2[0].payload.get("error") or {}).get("code")
                if dom_err_ev2 and isinstance(dom_err_ev2[0].payload.get("error"), Mapping)
                else None
            )
            quota_reset_ok = (
                s2_end.closed is None
                and s2_end.pending is not None
                and s2_end.pending.kind == "card"
                and len(dom_err_ev2) == 1
                and dom_err_ev2[0].payload.get("outcome") == "error"
                and bool(err2_code)
            )
        finally:
            eng2.dispose()

    return {
        "invalid_streak_reset_by_domain_error": invalid_reset_ok,
        "invalid_domain_error_code": err1_code,
        "quota_streak_reset_by_domain_error": quota_reset_ok,
        "quota_domain_error_code": err2_code,
        "passed": invalid_reset_ok and quota_reset_ok,
    }


def verify_model_shares_exclude_system_fixtures(
    report: SystemSuiteReport,
) -> dict[str, Any]:
    """Confirm scripted system events are marked ``is_fixture=True`` and produce 0 candidate format turns."""
    from stackhand.eval.scoring import NormalizedEvent

    norm_events: list[NormalizedEvent] = []
    for res in report.results:
        for raw in res.events:
            norm_events.append(
                NormalizedEvent(
                    event_id=str(raw["event_id"]),
                    scope_kind=str(raw["scope_kind"]),
                    scope_id=str(raw["scope_id"]),
                    seq=int(raw["seq"]),
                    kind=str(raw["kind"]),
                    ts=str(raw.get("ts") or ""),
                    role=raw.get("role"),
                    turn_id=raw.get("turn_id"),
                    model_call_id=raw.get("model_call_id"),
                    attempt_no=raw.get("attempt_no"),
                    call_id=raw.get("call_id"),
                    run_id=raw.get("run_id"),
                    server_id=raw.get("server_id"),
                    is_fixture=bool(raw.get("is_fixture", False)),
                    fixture_ref=raw.get("fixture_ref"),
                    payload=dict(raw.get("payload") or {}),
                )
            )
    fmt = score_format_events(norm_events)
    return {
        "candidate_denominator": fmt.candidate_denominator,
        "scripted_model_turns": len(fmt.scripted_records),
        "excluded_cleanly": fmt.candidate_denominator == 0,
    }


__all__ = [
    "SHARED_QUESTION_LIMIT_OBSERVATION_ID",
    "SYSTEM_LEAF_ACCEPTANCE_MAP",
    "ControlledContextGate",
    "SandboxedH13H14Host",
    "SystemSuiteReport",
    "SystemVariantResult",
    "SystemVariantSpec",
    "TrackingReconcilableInstaller",
    "TrackingRightsRechecker",
    "TrackingServerRemover",
    "VirtualHostReader",
    "VirtualHostSession",
    "acceptance_id_for_system_variant",
    "build_default_inspection_reader",
    "generate_self_signed_cert_pem",
    "host_only_manifest_spec",
    "list_system_variants",
    "make_i06_client",
    "make_jsonl",
    "make_sample_backup_files_jsonl",
    "make_sample_cpu_mem_jsonl",
    "make_sample_volumes_jsonl",
    "make_step_clock",
    "run_full_system_suite",
    "run_system_variant",
    "seed_stand_m_servers",
    "verify_domain_error_resets_both_streaks",
    "verify_model_shares_exclude_system_fixtures",
]
