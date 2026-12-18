"""U-P7 (U15) End-to-End Production Acceptance Suite (`U-P7-T01` .. `U-P7-T18`).

Verifies the REAL zero-mock production assembly (`stackhand/app/production.py` +
`python -m stackhand.app` CLI) composing all merged subsystems from Groups U, A, H, and I:
- Real OS subprocess launch (`python -m stackhand.app`) serving built React SPA (`frontend/dist`),
  REST, and TCP SSE on `127.0.0.1` (`U-P7-T01`, `U-P7-T13`) including `Last-Event-ID` reconnect
  and `SIGKILL` crash + restart archive verification over the SAME SQLite file.
- Real loopback `AsyncSSH` + `SFTP` (`FixtureHost` running real `installer_script.execute_installer_request`)
  driving real `H04PreflightChecker`, `H04RightsRechecker`, `H-P5` 36-handle `HandleExecutor`,
  `H-P6` `SystemToolkitInstaller` (120 s / 60 s RD-005) & `SystemServerRemover` (60 s RD-005),
  `A-04` `build_work_graph`, `A-06` `build_add_graph` (with exact H-P6 `ToolkitManifest` -> U09
  `InstallManifestSpec` seam via `manifest_to_install_spec`), `OllamaAttempt`, `ContextBudgetGate`,
  and `TurnRunner`.
- Real `U13` operational SLI/latency/resource recalculation over non-fixture `OllamaAttempt` runs
  (`U-P7-T15`), real `U14` pre-cleanup `export_observations_bundle` + SQLite teardown + offline
  `ReplayedHandleExecutor` + `diagnose_turn_divergence` + `TelemetryRecorder` span correlation
  (`U-P7-T16`), and `stackhand/app/OPERATIONS.md` completeness + executable triage SQL (`U-P7-T17`,
  `U-P7-T18`).

Strictly zero remote VPS connections — all SSH and HTTP tests run on `127.0.0.1` loopback.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import shlex
import socket
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Self

import asyncssh
import httpx
import pytest
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from pytests.handles._ssh_fixture import FixtureHost, get_unused_localhost_port
from stackhand.app.api import AppServices
from stackhand.app.config import (
    DEFAULT_HOST,
    DEFAULT_OLLAMA_BASE_URL,
    DEFAULT_PHOENIX_OTLP_ENDPOINT,
    build_client_config,
    build_stand_config,
)
from stackhand.app.db import create_schema, create_sqlite_engine
from stackhand.app.install import (
    DEFAULT_INSTALL_TIMEOUT_S,
    DEFAULT_ROLLBACK_TIMEOUT_S,
    DEFAULT_UNINSTALL_TIMEOUT_S,
    H04RightsRechecker,
    InstallCommitCoordinator,
)
from stackhand.app.journal import JournalEventRow, JournalStore
from stackhand.app.metrics import (
    compute_latency_stats,
    compute_resource_stats,
    compute_sli_report,
)
from stackhand.app.preflight import H04PreflightChecker
from stackhand.app.production import (
    DEFAULT_PRODUCTION_MANIFEST_VERSION,
    DEFAULT_PRODUCTION_MODEL_NAME,
    ProductionServicesBundle,
    build_production_services,
    create_production_app,
    extract_backup_dirs_from_passport,
    resolve_default_static_dir,
)
from stackhand.app.removal import ServerDeletionService
from stackhand.app.replay import (
    BuildIdentity,
    ManifestIdentity,
    ReplayedHandleExecutor,
    diagnose_turn_divergence,
    export_observations_bundle,
    extract_replay_from_bundle,
    load_observations_bundle,
    save_observations_bundle,
)
from stackhand.app.servers import ServerRepository, StorageUnavailableError, TransportCredentials
from stackhand.app.telemetry import check_phoenix_otlp_smoke
from stackhand.handles import (
    IMPLEMENTED_HANDLES,
    INFLUXDATA_GPG_FINGERPRINT,
    PINNED_TELEGRAF_VERSION,
    TOOLKIT_INSTANCE_STATE_PATH,
    TOOLKIT_MANIFEST_PATH,
    CmdResult,
    HandleExecutor,
    InstallerRuntime,
    InstallPolicy,
    ProfileInstallPolicies,
    SystemServerRemover,
    SystemToolkitInstaller,
    ToolkitManifest,
    execute_installer_request,
)
from stackhand.inference import (
    QWEN38_27B_PROFILE,
    ContextBudgetGate,
    OllamaAttempt,
    ScriptedAttemptClient,
    ScriptedStepInput,
    TurnRunner,
    make_scripted_tool_reply,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
OPERATIONS_DOC_PATH = REPO_ROOT / "stackhand" / "app" / "OPERATIONS.md"
TEST_INSTALLER_PATH = "/usr/local/libexec/stackhand-installer"
TEST_INSTALL_POLICIES = ProfileInstallPolicies(
    host=InstallPolicy(steps=((TEST_INSTALLER_PATH,),), run_as="root"),
    web=InstallPolicy(steps=((TEST_INSTALLER_PATH,),), run_as="root"),
    docker=InstallPolicy(steps=((TEST_INSTALLER_PATH,),), run_as="root"),
)


# ---------------------------------------------------------------------------
# Helpers: Free loopback port, Mock Ollama HTTP Server, Loopback LifecycleHost
# ---------------------------------------------------------------------------


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _tool_step(
    name: str,
    args: Mapping[str, Any],
    *,
    call_id: str | None = None,
    thinking: str | None = None,
) -> ScriptedStepInput:
    return make_scripted_tool_reply(
        name,
        dict(args),
        call_id=call_id,
        thinking=thinking,
    )


class LoopbackOllamaServer:
    """Real loopback HTTP `/api/chat` server speaking Ollama's native JSON wire protocol.

    Lets real `OllamaAttempt` (including inside real `python -m stackhand.app` OS subprocesses!)
    execute non-fixture `POST /api/chat` requests deterministically without any network access.
    """

    def __init__(self, responses: Sequence[dict[str, Any]]) -> None:
        self._responses = list(responses)
        self._lock = threading.Lock()
        self.received_requests: list[dict[str, Any]] = []
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self.port: int = 0

    def enqueue(self, *responses: dict[str, Any]) -> None:
        with self._lock:
            self._responses.extend(responses)

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def start(self) -> Self:
        parent = self

        class _Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                if self.path != "/api/chat":
                    self.send_response(404)
                    self.end_headers()
                    return
                length = int(self.headers.get("Content-Length", "0"))
                raw = self.rfile.read(length) if length > 0 else b"{}"
                payload = json.loads(raw.decode("utf-8"))
                with parent._lock:
                    parent.received_requests.append(payload)
                    if not parent._responses:
                        self.send_response(500)
                        self.end_headers()
                        self.wfile.write(b'{"error":"no queued response"}')
                        return
                    spec = parent._responses.pop(0)
                delay_s = float(spec.get("delay_s", 0.0))
                if delay_s > 0:
                    time.sleep(delay_s)
                status = int(spec.get("status", 200))
                body_obj = spec.get("body", spec)
                body = json.dumps(body_obj, ensure_ascii=False).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, format: str, *args: Any) -> None:
                return

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self.port = int(self._server.server_address[1])
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()
        return self

    def close(self) -> None:
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
            self._server = None
        if self._thread is not None:
            self._thread.join(timeout=3.0)
            self._thread = None

    def __enter__(self) -> Self:
        return self.start()

    def __exit__(self, *_exc: object) -> None:
        self.close()


def _ollama_tool_response(
    tool_name: str,
    arguments: Mapping[str, Any],
    *,
    model: str = DEFAULT_PRODUCTION_MODEL_NAME,
    thinking: str = "",
    delay_s: float = 0.0,
) -> dict[str, Any]:
    msg: dict[str, Any] = {
        "role": "assistant",
        "content": "",
        "tool_calls": [
            {
                "type": "function",
                "function": {"name": tool_name, "arguments": dict(arguments)},
            }
        ],
    }
    if thinking:
        msg["thinking"] = thinking
    return {
        "delay_s": delay_s,
        "status": 200,
        "body": {
            "model": model,
            "created_at": "2026-12-10T10:00:00Z",
            "message": msg,
            "done": True,
            "done_reason": "stop",
            "total_duration": 250_000_000,
            "load_duration": 10_000_000,
            "prompt_eval_count": 320,
            "prompt_eval_duration": 80_000_000,
            "eval_count": 48,
            "eval_duration": 160_000_000,
        },
    }


def _ollama_text_only_response(
    text_reply: str,
    *,
    model: str = DEFAULT_PRODUCTION_MODEL_NAME,
) -> dict[str, Any]:
    return {
        "status": 200,
        "body": {
            "model": model,
            "created_at": "2026-12-10T10:00:00Z",
            "message": {"role": "assistant", "content": text_reply},
            "done": True,
            "done_reason": "stop",
            "total_duration": 120_000_000,
            "prompt_eval_count": 200,
            "eval_count": 20,
        },
    }


def _jsonl_line(obj: Mapping[str, Any]) -> bytes:
    return (json.dumps(obj, ensure_ascii=False) + "\n").encode("utf-8")


def _build_ready_records_for_manifest(
    manifest: ToolkitManifest,
    *,
    ts_s: int,
    backup_files_by_dir: Mapping[str, Sequence[Mapping[str, Any]]] | None = None,
    volumes_used_pct: float = 63.0,
) -> dict[str, bytes]:
    """Build valid Telegraf 1.40 JSONL observations for EVERY active source in ``manifest``."""
    v = manifest.toolkit_version
    out: dict[str, list[bytes]] = {src: [] for src in manifest.active_sources}

    if "cpu" in out:
        out["cpu"].append(
            _jsonl_line(
                {
                    "name": "cpu",
                    "tags": {"cpu": "cpu-total", "kind": "metric", "src": "cpu", "v": v},
                    "fields": {
                        "usage_active": 24.5,
                        "usage_idle": 75.5,
                        "usage_user": 18.0,
                        "usage_system": 6.5,
                    },
                    "timestamp": ts_s,
                }
            )
        )
    if "mem" in out:
        out["mem"].append(
            _jsonl_line(
                {
                    "name": "mem",
                    "tags": {"kind": "metric", "src": "mem", "v": v},
                    "fields": {
                        "total": 8_589_934_592,
                        "used": 2_147_483_648,
                        "available": 6_442_450_944,
                        "free": 4_294_967_296,
                        "used_percent": 25.0,
                        "available_percent": 75.0,
                    },
                    "timestamp": ts_s,
                }
            )
        )
    if "diskio" in out:
        out["diskio"].append(
            _jsonl_line(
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
            _jsonl_line(
                {
                    "name": "procstat",
                    "tags": {"process_name": "postgres", "kind": "metric", "src": "process", "v": v},
                    "fields": {
                        "pid": 2041,
                        "created_at": ts_s - 3600,
                        "cpu_usage": 4.2,
                        "memory_rss": 256_000_000,
                        "disk_read_bytes": 4096,
                        "disk_write_bytes": 8192,
                    },
                    "timestamp": ts_s,
                }
            )
        )
    if "volumes" in out:
        out["volumes"].append(
            _jsonl_line(
                {
                    "name": "disk",
                    "tags": {"device": "vda1", "path": "/", "kind": "metric", "src": "volumes", "v": v},
                    "fields": {
                        "total": 100_000_000_000,
                        "used": int(volumes_used_pct * 1_000_000_000),
                        "free": int((100.0 - volumes_used_pct) * 1_000_000_000),
                        "used_percent": volumes_used_pct,
                    },
                    "timestamp": ts_s,
                }
            )
        )
    if "dirs" in out:
        out["dirs"].append(
            _jsonl_line(
                {
                    "name": "dirs",
                    "tags": {"dir": "/var/log", "path": "/var/log", "kind": "metric", "src": "dirs", "v": v},
                    "fields": {"count": 12, "incomplete": False, "size_bytes": 2_097_152},
                    "timestamp": ts_s,
                }
            )
        )
    if "jobs" in out:
        out["jobs"].append(
            _jsonl_line(
                {
                    "name": "jobs",
                    "tags": {"kind": "snapshot", "src": "jobs", "v": v},
                    "fields": {"jobs_count": 1, "jobs_json": '[{"name":"pg-backup"}]', "snapshot_complete": True},
                    "timestamp": ts_s,
                }
            )
        )
    if "backup_files" in out:
        for entry in manifest.entries_for_src("backup_files"):
            assert entry.target is not None
            items = list((backup_files_by_dir or {}).get(entry.target, ()))
            out["backup_files"].append(
                _jsonl_line(
                    {
                        "name": "backup_files",
                        "tags": {
                            "kind": "snapshot",
                            "src": "backup_files",
                            "target": entry.target,
                            "v": v,
                        },
                        "fields": {
                            "status": "ok",
                            "file_count": len(items),
                            "files_json": json.dumps(items, ensure_ascii=False),
                        },
                        "timestamp": ts_s,
                    }
                )
            )
    for ev_src in ("services", "auth", "log_errors", "job_runs"):
        if ev_src in out:
            out[ev_src].append(
                _jsonl_line(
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
    if "container_resources" in out:
        out["container_resources"].append(
            _jsonl_line(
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
            _jsonl_line(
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


class AcceptanceLifecycleHost(FixtureHost):
    """Embedded AsyncSSH + SFTP host running the REAL ``installer_script`` and inspection fixtures."""

    def __init__(self, *, allowed_user: str = "deployer") -> None:
        super().__init__(allowed_user=allowed_user)
        self.allow_sudo_step((TEST_INSTALLER_PATH,))
        self.packages: dict[str, str] = {"nginx": "1.24.0-2ubuntu7"}
        self.users: set[str] = {"root", allowed_user}
        self.groups_map: dict[str, set[str]] = {
            "root": {"root"},
            "adm": {allowed_user},
            "systemd-journal": set(),
            "docker": set(),
        }
        self.telegraf_active: bool = False
        self.telegraf_enabled: bool = False
        self.installer_requests: list[dict[str, Any]] = []
        self.now_epoch: float = 1_765_360_800.0  # 2025-12-10T10:00:00Z
        self.backup_files_by_dir: dict[str, list[dict[str, Any]]] = {}
        self.volumes_used_pct: float = 63.0
        self.on_telegraf_started: Callable[[AcceptanceLifecycleHost, dict[str, Any]], None] | None = None

        # Seed realistic inspection files so real H-P2 `insp.*` handles read real SFTP data!
        self.write_fixture_file(
            "/etc/os-release",
            'NAME="Ubuntu"\nVERSION="24.04.1 LTS (Noble Numbat)"\nID=ubuntu\nVERSION_ID="24.04"\n',
        )
        self.write_fixture_file("/proc/cpuinfo", "processor\t: 0\nmodel name\t: Test Xeon\n" * 4)
        self.write_fixture_file(
            "/proc/meminfo",
            "MemTotal:        8388608 kB\nMemAvailable:    6291456 kB\n",
        )
        self.write_fixture_file(
            "/etc/cron.d/pg-backup",
            "0 3 * * * root /usr/local/bin/pg_backup.sh > /mnt/nas/pg/backup.log 2>&1\n",
        )
        self.mkdir("/mnt/nas/pg")
        self.write_fixture_file(
            "/mnt/nas/pg/pg_2025-12-10.dump",
            b"PGDMP-TEST-SNAPSHOT-CONTENT" * 16,
        )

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
                return CmdResult(
                    0,
                    "-----BEGIN PGP PUBLIC KEY BLOCK-----\nFAKE\n-----END PGP PUBLIC KEY BLOCK-----\n",
                    "",
                )
            if cmd == "gpg":
                if "--show-keys" in argv:
                    return CmdResult(0, f"fpr:::::::::{INFLUXDATA_GPG_FINGERPRINT}:\n", "")
                if "--dearmor" in argv:
                    out_idx = argv.index("-o") + 1
                    Path(argv[out_idx]).parent.mkdir(parents=True, exist_ok=True)
                    Path(argv[out_idx]).write_bytes(b"KEYRING-BINARY")
                    return CmdResult(0, "", "")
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
                        (self.root / "etc/telegraf/telegraf.conf").write_text("# stock\n", encoding="utf-8")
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
                self.users.discard(argv[1])
                for members in self.groups_map.values():
                    members.discard(argv[1])
                return CmdResult(0, "", "")
            if cmd == "groupdel":
                self.groups_map.pop(argv[1], None)
                return CmdResult(0, "", "")
            if cmd == "systemctl":
                sub = argv[1]
                if sub == "is-active":
                    return CmdResult(
                        0 if self.telegraf_active else 3,
                        "active\n" if self.telegraf_active else "inactive\n",
                        "",
                    )
                if sub == "stop":
                    self.telegraf_active = False
                    return CmdResult(0, "", "")
                if sub == "disable":
                    self.telegraf_enabled = False
                    return CmdResult(0, "", "")
                if sub == "enable":
                    self.telegraf_enabled = True
                    return CmdResult(0, "", "")
                if sub == "restart":
                    self.telegraf_active = True
                    if self.on_telegraf_started is not None:
                        inst_path = self.root / "var/lib/stackhand/instance.json"
                        inst_data = (
                            json.loads(inst_path.read_text(encoding="utf-8"))
                            if inst_path.is_file()
                            else {}
                        )
                        self.on_telegraf_started(self, inst_data)
                    return CmdResult(0, "", "")
                if sub in ("daemon-reload", "reset-failed"):
                    return CmdResult(0, "", "")
            return CmdResult(0, "", "")

        def _remove_path(_logical_path: str, target: Path) -> bool:
            if target.is_symlink() or target.is_file():
                target.unlink()
            elif target.is_dir():
                for child in list(target.iterdir()):
                    _remove_path("", child)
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

    def _emit_records_for_current_manifest(self, inst: dict[str, Any]) -> None:
        manifest_path = self.root / str(inst.get("manifest_path") or TOOLKIT_MANIFEST_PATH).lstrip("/")
        if not manifest_path.is_file():
            return
        manifest = ToolkitManifest.from_json(manifest_path.read_text(encoding="utf-8"))
        ts = int(self.now_epoch) + 5
        files = _build_ready_records_for_manifest(
            manifest,
            ts_s=ts,
            backup_files_by_dir=self.backup_files_by_dir,
            volumes_used_pct=self.volumes_used_pct,
        )
        log_dir = self.root / manifest.log_dir.lstrip("/")
        log_dir.mkdir(parents=True, exist_ok=True)
        for src, data in files.items():
            fpath = log_dir / f"{src}.jsonl"
            with fpath.open("ab") as fh:
                fh.write(data)

    def enable_default_telegraf_records(self) -> None:
        self.on_telegraf_started = lambda h, inst: h._emit_records_for_current_manifest(inst)

    def has_toolkit_remnants(self) -> list[str]:
        candidates = (
            TOOLKIT_INSTANCE_STATE_PATH,
            TOOLKIT_MANIFEST_PATH,
            "/etc/telegraf/telegraf.d/stackhand-v1.conf",
            "/usr/local/libexec/stackhand",
            "/var/lib/stackhand",
        )
        present: list[str] = []
        for logical in candidates:
            local = self.root / logical.lstrip("/")
            if local.exists():
                present.append(logical)
        return present

    def pem_key(self) -> str:
        return self.user_key.export_private_key().decode("utf-8")

    async def _handle_process(self, process: asyncssh.SSHServerProcess[Any]) -> None:
        cmd = str(process.command or "")
        self.commands.append(cmd)

        if cmd.startswith("/usr/bin/stat "):
            tokens = shlex.split(cmd)
            logical = tokens[-1]
            local = self.root / logical.lstrip("/")
            if local.is_file():
                st = os.stat(local)
                process.stdout.write(f"{st.st_dev} {st.st_ino} {st.st_size} {int(st.st_mtime)}\n")
                process.exit(0)
            else:
                process.stderr.write("stat: No such file or directory\n")
                process.exit(1)
            return

        if cmd == f"/usr/bin/sudo -n -u root -- {TEST_INSTALLER_PATH}":
            raw_in = await process.stdin.read()
            text_in = raw_in.decode("utf-8") if isinstance(raw_in, bytes) else str(raw_in)
            req = json.loads(text_in)
            self.installer_requests.append(req)
            code, payload = execute_installer_request(req, self.make_runtime())
            process.stdout.write(json.dumps(payload, ensure_ascii=False) + "\n")
            process.exit(code)
            return

        await super()._handle_process(process)


async def _wait_for_session_state(
    client: httpx.AsyncClient,
    sid: str,
    predicate: Callable[[dict[str, Any]], bool],
    *,
    timeout_s: float = 10.0,
) -> dict[str, Any]:
    deadline = time.monotonic() + timeout_s
    last: dict[str, Any] = {}
    while time.monotonic() < deadline:
        resp = await client.get(f"/sessions/{sid}")
        assert resp.status_code == 200, resp.text
        last = resp.json()
        if predicate(last):
            return last
        await asyncio.sleep(0.02)
    raise AssertionError(f"Timed out waiting for session {sid} state; last={last}")


def _wait_for_http_ready(base_url: str, *, timeout_s: float = 15.0) -> None:
    deadline = time.monotonic() + timeout_s
    last_err: Exception | None = None
    while time.monotonic() < deadline:
        try:
            resp = httpx.get(f"{base_url}/servers", timeout=1.0)
            if resp.status_code == 200:
                return
        except (httpx.HTTPError, OSError) as exc:
            last_err = exc
        time.sleep(0.1)
    raise AssertionError(f"Subprocess server at {base_url} did not become ready: {last_err}")


def _seed_committed_server(
    repo: ServerRepository,
    *,
    server_id: str,
    ip: str,
    user: str,
    ssh_key: str,
    server_name: str,
    short_desc: str,
    full_desc: str,
    tags: Sequence[str] = ("host",),
    tags_short_desc: Mapping[str, str] | None = None,
    tags_full_desc: Mapping[str, str] | None = None,
    operation_id: str | None = None,
    manifest_version: str = "1",
    install_spec: Mapping[str, Any] | None = None,
) -> str:
    op_id = operation_id or f"op-seed-{server_id}"
    short_map = dict(tags_short_desc) if tags_short_desc is not None else {t: f"Кратко {t}" for t in tags}
    full_map = dict(tags_full_desc) if tags_full_desc is not None else {t: f"Подробно {t}" for t in tags}
    repo.create_install_intent(
        operation_id=op_id,
        session_id=f"sess-seed-{server_id}",
        card_revision=1,
        manifest_version=manifest_version,
        conn_ip=ip,
        conn_user=user,
        ssh_key=ssh_key,
        server_name=server_name,
        short_desc=short_desc,
        full_desc=full_desc,
        tags=list(tags),
        tags_short_desc=short_map,
        tags_full_desc=full_map,
        inspected_on=datetime(2025, 12, 10, tzinfo=UTC).date(),
        server_id=server_id,
        install_spec=install_spec,
    )
    repo.commit_server_from_intent(op_id, server_id, ready_verified=True)
    return server_id


# ---------------------------------------------------------------------------
# U-P7-T01: Zero-Mock Production Wiring, CLI --check-config & Live Subprocess
# ---------------------------------------------------------------------------


def test_u_p7_t01_cli_check_config_and_zero_mock_production_wiring(tmp_path: Path) -> None:
    """U-P7-T01 (unit/CLI): zero-mock default assembly across U+A+H+I & `--check-config`."""
    db_file = tmp_path / "prod.sqlite3"
    log_file = tmp_path / "prod.jsonl"
    kh_file = tmp_path / "known_hosts"
    kh_file.write_text("", encoding="utf-8")

    # 1. CLI --check-config validates and exits 0 without binding socket
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "stackhand.app",
            "--env",
            "client",
            "--host",
            DEFAULT_HOST,
            "--port",
            "8123",
            "--db",
            str(db_file),
            "--log-file",
            str(log_file),
            "--known-hosts",
            str(kh_file),
            "--check-config",
        ],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        check=False,
        timeout=20,
    )
    assert proc.returncode == 0, proc.stderr
    summary = json.loads(proc.stdout)
    assert summary["env"] == "client"
    assert summary["host"] == "127.0.0.1"
    assert summary["port"] == 8123
    assert summary["model"] == DEFAULT_PRODUCTION_MODEL_NAME
    assert summary["ollama_base_url"] == DEFAULT_OLLAMA_BASE_URL
    assert summary["tracing_enabled"] is False
    assert summary["phoenix_otlp_endpoint"] is None
    assert summary["external_judge_allowed"] is False
    assert summary["manifest_version"] == DEFAULT_PRODUCTION_MANIFEST_VERSION

    # Client mode MUST reject --phoenix-endpoint cleanly
    bad_proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "stackhand.app",
            "--env",
            "client",
            "--phoenix-endpoint",
            DEFAULT_PHOENIX_OTLP_ENDPOINT,
            "--check-config",
        ],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        check=False,
        timeout=20,
    )
    assert bad_proc.returncode != 0

    # 2. Zero-mock default build_production_services check
    cfg = build_client_config(
        db_url=f"sqlite:///{db_file}",
        log_file=log_file,
        static_dir=resolve_default_static_dir(REPO_ROOT),
    )
    bundle: ProductionServicesBundle = build_production_services(cfg, known_hosts=kh_file)
    try:
        assert isinstance(bundle.preflight_checker, H04PreflightChecker)
        assert isinstance(bundle.rights_rechecker, H04RightsRechecker)
        assert isinstance(bundle.toolkit_installer, SystemToolkitInstaller)
        assert isinstance(bundle.server_remover, SystemServerRemover)
        assert isinstance(bundle.install_coordinator, InstallCommitCoordinator)
        assert isinstance(bundle.deletion_service, ServerDeletionService)
        assert isinstance(bundle.handle_executor, HandleExecutor)
        assert len(bundle.handle_executor.implemented_names) == 36
        assert bundle.handle_executor.implemented_names == frozenset(IMPLEMENTED_HANDLES)
        assert isinstance(bundle.attempt_client, OllamaAttempt)
        assert bundle.attempt_client.config.model == DEFAULT_PRODUCTION_MODEL_NAME
        assert isinstance(bundle.context_gate, ContextBudgetGate)
        assert bundle.context_gate.profile == QWEN38_27B_PROFILE
        assert isinstance(bundle.turn_runner, TurnRunner)
        assert bundle.runner.recursion_limit == 1000
        assert bundle.install_coordinator.install_timeout_s == DEFAULT_INSTALL_TIMEOUT_S
        assert bundle.install_coordinator.rollback_timeout_s == DEFAULT_ROLLBACK_TIMEOUT_S
        assert bundle.deletion_service.uninstall_timeout_s == DEFAULT_UNINSTALL_TIMEOUT_S
        assert bundle.telemetry.is_enabled is False
        assert bundle.telemetry.exporter_count == 0
    finally:
        bundle.engine.dispose()


def test_u_p7_t01_live_subprocess_spa_rest_sse_json_log_and_canary_isolation(
    tmp_path: Path,
) -> None:
    """U-P7-T01 (live OS subprocess): 127.0.0.1 SPA + REST + SSE + JSON log + zero canary key leaks."""
    static_dir = resolve_default_static_dir(REPO_ROOT)
    assert static_dir is not None, "frontend/dist must be built before U-P7 acceptance."

    db_file = tmp_path / "u_p7_t01.sqlite3"
    log_file = tmp_path / "u_p7_t01.jsonl"
    kh_file = tmp_path / "known_hosts"
    kh_file.write_text("", encoding="utf-8")
    port = _find_free_port()
    base_url = f"http://127.0.0.1:{port}"
    canary = "CANARY_U_P7_T01_SECRET_KEY_99412"
    fake_pem = f"-----BEGIN OPENSSH PRIVATE KEY-----\n{canary}\n-----END OPENSSH PRIVATE KEY-----"

    proc = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "stackhand.app",
            "--env",
            "client",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            "--db",
            str(db_file),
            "--static-dir",
            str(static_dir),
            "--log-file",
            str(log_file),
            "--known-hosts",
            str(kh_file),
            "--log-level",
            "warning",
        ],
        cwd=str(REPO_ROOT),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        _wait_for_http_ready(base_url)

        # 1. Built React SPA HTML + inline SVG favicon + JS bundle + /favicon.ico on same 127.0.0.1 port
        html_resp = httpx.get(f"{base_url}/", timeout=5.0)
        assert html_resp.status_code == 200
        assert "text/html" in html_resp.headers.get("content-type", "")
        assert '<div id="root">' in html_resp.text
        assert '<link rel="icon"' in html_resp.text
        fav_resp = httpx.get(f"{base_url}/favicon.ico", timeout=5.0)
        assert fav_resp.status_code == 200
        assert "<svg" in fav_resp.text
        asset_match = re.search(r'src="(/assets/[^"]+\.js)"', html_resp.text)
        assert asset_match is not None, f"Missing built JS bundle tag in index.html: {html_resp.text}"
        js_resp = httpx.get(f"{base_url}{asset_match.group(1)}", timeout=5.0)
        assert js_resp.status_code == 200
        assert len(js_resp.content) > 1000

        # 2. REST endpoints on same port
        servers_resp = httpx.get(f"{base_url}/servers", timeout=5.0)
        assert servers_resp.status_code == 200
        assert servers_resp.json() == []

        # 3. Pass canary SSH key through real POST /servers/preflight -> 422 without ANY leak
        pf_resp = httpx.post(
            f"{base_url}/servers/preflight",
            json={
                "conn-ip": "127.0.0.1",
                "conn-user": "ops",
                "conn-ssh-key": fake_pem,
                "description": "Тестовый сервер для проверки изоляции ключа",
            },
            timeout=10.0,
        )
        assert pf_resp.status_code == 422
        assert canary not in pf_resp.text

        # 4. SSE stream on same 127.0.0.1 port
        create_resp = httpx.post(
            f"{base_url}/sessions",
            json={"command_id": "cmd-t01-open", "mode": "work"},
            timeout=5.0,
        )
        assert create_resp.status_code == 200
        sid = create_resp.json()["session_id"]

        stop_resp = httpx.post(
            f"{base_url}/sessions/{sid}/input",
            json={"command_id": "cmd-t01-stop", "input": {"kind": "stop"}},
            timeout=5.0,
        )
        assert stop_resp.status_code == 200

        with httpx.stream("GET", f"{base_url}/sessions/{sid}/events?after=0", timeout=5.0) as sse:
            assert sse.status_code == 200
            assert "text/event-stream" in sse.headers.get("content-type", "")
            raw_sse = "".join(sse.iter_text())
        assert "event: closed" in raw_sse
        assert '"reason":"stopped"' in raw_sse
        assert canary not in raw_sse

        # 5. JSON file log exists, parses cleanly as JSONL, has zero canary leaks & client tracing off
        assert log_file.is_file()
        log_lines = [ln for ln in log_file.read_text(encoding="utf-8").splitlines() if ln.strip()]
        assert len(log_lines) >= 1
        parsed_first = json.loads(log_lines[0])
        assert parsed_first["event"] == "app.started"
        assert parsed_first["tracing_enabled"] is False
        assert parsed_first["phoenix_configured"] is False
        assert "phoenix_otlp_endpoint" not in parsed_first
        assert canary not in log_file.read_text(encoding="utf-8")

        # 6. SQLite journal contains zero canary key leaks
        raw_db_bytes = db_file.read_bytes()
        assert canary.encode("utf-8") not in raw_db_bytes
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5.0)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5.0)


# ---------------------------------------------------------------------------
# U-P7-T02: S00, S01, S05, answer_limit & feedback on reject
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_u_p7_t02_s00_s01_s05_answer_limit_and_reject_feedback(tmp_path: Path) -> None:
    """U-P7-T02: Architecture reply, disambiguation question, period/host switch, answer_limit + feedback on reject."""
    async with AcceptanceLifecycleHost(allowed_user="ops") as host:
        host.enable_default_telegraf_records()
        # Seed pre-existing logs for work queries
        manifest_dir = host.root / "var/log/stackhand"
        manifest_dir.mkdir(parents=True, exist_ok=True)
        ts_now = int(host.now_epoch)
        (manifest_dir / "cpu.jsonl").write_bytes(
            _jsonl_line(
                {
                    "name": "cpu",
                    "tags": {"cpu": "cpu-total", "kind": "metric", "src": "cpu", "v": "1"},
                    "fields": {"usage_active": 42.0, "usage_idle": 58.0, "usage_user": 30.0, "usage_system": 12.0},
                    "timestamp": ts_now - 600,
                }
            )
            + _jsonl_line(
                {
                    "name": "cpu",
                    "tags": {"cpu": "cpu-total", "kind": "metric", "src": "cpu", "v": "1"},
                    "fields": {"usage_active": 48.0, "usage_idle": 52.0, "usage_user": 34.0, "usage_system": 14.0},
                    "timestamp": ts_now - 300,
                }
            )
        )

        # Deterministic I06 choreography through REAL work_graph + REAL local_agent subgraph + REAL HandleExecutor
        scripted = ScriptedAttemptClient(
            [
                # S00: Architecture question answered directly from orchestrator descriptions (0 delegate!)
                _tool_step(
                    "answer-user",
                    {"text": "В списке 2 сервера: srv-1c (127.0.0.1, 1С) и web-01 (127.0.0.2, сайт)."},
                ),
                # S01: Ambiguous server -> ask-user -> delegate srv-1c -> local_agent reads cpu -> answer -> answer-user
                _tool_step("ask-user", {"question": "Какой сервер проверить: srv-1c или web-01?"}),
                _tool_step("delegate", {"server-name": "srv-1c", "prompt": "Проверь нагрузку CPU за сутки"}),
                _tool_step(
                    "host.load_peaks",
                    {
                        "resource": "cpu",
                        "window": {"start": "2025-12-09T10:00:00Z", "end": "2025-12-10T10:00:00Z"},
                    },
                ),
                _tool_step(
                    "answer",
                    {"text": "Пик CPU на srv-1c за сутки составил 48 % (по метрикам загрузки хоста)."},
                ),
                _tool_step(
                    "answer-user",
                    {"text": "На srv-1c за последние сутки пик загрузки CPU составил 48 % (данные метрик хоста)."},
                ),
                # S05: Third reply is a reject -> triggers answer_limit after 3rd delivered reply!
                _tool_step(
                    "reject",
                    {
                        "text": (
                            "Перезапуск служб вне области системы — поддерживается только чтение "
                            "метрик, дисков, журналов и резервных копий."
                        )
                    },
                ),
            ]
        )

        cfg = build_client_config(db_url=f"sqlite:///{tmp_path / 't02.sqlite3'}")
        app = create_production_app(
            cfg,
            known_hosts=host.known_hosts_path,
            ssh_port=host.port,
            ssh_retry_delay_s=0.01,
            attempt_client=scripted,
            clock=lambda: datetime.fromtimestamp(host.now_epoch, tz=UTC),
        )
        bundle: ProductionServicesBundle = app.state.production
        _seed_committed_server(
            bundle.server_repo,
            server_id="srv-1c",
            ip="127.0.0.1",
            user="ops",
            ssh_key=host.pem_key(),
            server_name="srv-1c",
            short_desc="Основной сервер бухгалтерии и 1С",
            full_desc="Ubuntu 24.04, сервер бухгалтерии.",
            tags=("host", "unsupported:1c"),
        )
        _seed_committed_server(
            bundle.server_repo,
            server_id="web-01",
            ip="127.0.0.2",
            user="ops",
            ssh_key=host.pem_key(),
            server_name="web-01",
            short_desc="Веб-сервер сайта компании",
            full_desc="Ubuntu 24.04, Nginx.",
            tags=("host", "web"),
        )

        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            c = await client.post("/sessions", json={"command_id": "t02-open", "mode": "work"})
            sid = c.json()["session_id"]
            snap0 = (await client.get(f"/sessions/{sid}")).json()

            # Prompt 1 (S00): architecture answer
            await client.post(
                f"/sessions/{sid}/input",
                json={
                    "command_id": "t02-p1",
                    "input": {"kind": "prompt", "wait_id": snap0["pending"]["id"], "text": "Какие серверы есть?"},
                },
            )
            snap1 = await _wait_for_session_state(
                client,
                sid,
                lambda s: s["pending"] is not None
                and s["pending"]["kind"] == "prompt"
                and s["pending"]["id"] != snap0["pending"]["id"],
            )
            assert any("srv-1c" in e["data"].get("text", "") for e in snap1["events"] if e["data"]["kind"] == "message")

            # Prompt 2 (S01): question -> reply -> real SSH handle read -> answer
            await client.post(
                f"/sessions/{sid}/input",
                json={
                    "command_id": "t02-p2",
                    "input": {"kind": "prompt", "wait_id": snap1["pending"]["id"], "text": "Какая нагрузка?"},
                },
            )
            snap_q = await _wait_for_session_state(
                client, sid, lambda s: s["pending"] is not None and s["pending"]["kind"] == "question"
            )
            await client.post(
                f"/sessions/{sid}/input",
                json={
                    "command_id": "t02-r1",
                    "input": {"kind": "reply", "wait_id": snap_q["pending"]["id"], "text": "На srv-1c"},
                },
            )
            snap2 = await _wait_for_session_state(
                client, sid, lambda s: s["pending"] is not None and s["pending"]["kind"] == "prompt"
            )
            assert any("48 %" in e["data"].get("text", "") for e in snap2["events"] if e["data"]["kind"] == "message")

            # Prompt 3 (S05): reject -> 3rd delivered reply closes with answer_limit!
            await client.post(
                f"/sessions/{sid}/input",
                json={
                    "command_id": "t02-p3",
                    "input": {
                        "kind": "prompt",
                        "wait_id": snap2["pending"]["id"],
                        "text": "Перезапусти службу на web-01",
                    },
                },
            )
            snap3 = await _wait_for_session_state(client, sid, lambda s: s["closed"] is not None)
            assert snap3["closed"]["reason"] == "answer_limit"

            # Rate the refusal assistant message with dislike (`down`)
            assistant_msgs = [
                e["data"]
                for e in snap3["events"]
                if e["data"]["kind"] == "message" and e["data"]["speaker"] == "assistant"
            ]
            assert len(assistant_msgs) == 3
            reject_msg_id = assistant_msgs[2]["message_id"]
            fb = await client.post(
                f"/sessions/{sid}/feedback",
                json={
                    "command_id": "t02-fb-1",
                    "message_id": reject_msg_id,
                    "rating": "down",
                    "comment": "Оценка привязана к отказу",
                },
            )
            assert fb.status_code == 200
            assert fb.json()["message_id"] == reject_msg_id
            assert fb.json()["rating"] == "down"

        bundle.engine.dispose()


# ---------------------------------------------------------------------------
# U-P7-T03: S02 SSH failure on 2nd host + partial answer; S03 question_limit
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_u_p7_t03_s02_partial_on_ssh_infra_and_s03_question_limit(tmp_path: Path) -> None:
    """U-P7-T03: S02 SSH infra failure on 2nd host -> partial reply; S03 7 clarifications -> question_limit."""
    dead_port = get_unused_localhost_port()
    async with AcceptanceLifecycleHost(allowed_user="ops") as host:
        manifest_dir = host.root / "var/log/stackhand"
        manifest_dir.mkdir(parents=True, exist_ok=True)
        ts_now = int(host.now_epoch)
        (manifest_dir / "cpu.jsonl").write_bytes(
            _jsonl_line(
                {
                    "name": "cpu",
                    "tags": {"cpu": "cpu-total", "kind": "metric", "src": "cpu", "v": "1"},
                    "fields": {"usage_active": 35.0, "usage_idle": 65.0, "usage_user": 25.0, "usage_system": 10.0},
                    "timestamp": ts_now - 300,
                }
            )
        )

        # S02 choreography: delegate srv-1c (ok) -> delegate web-dead (real SSH unreachable!) -> ask-user -> partial answer
        s02_scripted = ScriptedAttemptClient(
            [
                _tool_step("delegate", {"server-name": "srv-1c", "prompt": "Проверь CPU за сутки"}),
                _tool_step(
                    "host.load_peaks",
                    {
                        "resource": "cpu",
                        "window": {"start": "2025-12-09T10:00:00Z", "end": "2025-12-10T10:00:00Z"},
                    },
                ),
                _tool_step("answer", {"text": "srv-1c CPU 35 % за сутки (метрики хоста)."}),
                _tool_step("delegate", {"server-name": "web-dead", "prompt": "Проверь CPU за сутки"}),
                # web-dead fails real before_delegate SSH check -> orchestrator asks user how to proceed
                _tool_step(
                    "ask-user",
                    {"question": "Сервер web-dead недоступен по SSH. Показать данные только по srv-1c?"},
                ),
                _tool_step(
                    "answer-user",
                    {
                        "text": (
                            "Частичный ответ: по srv-1c (метрики хоста за сутки) пик CPU 35 %. "
                            "Ограничение: сервер web-dead недоступен по SSH, данные по нему не получены."
                        )
                    },
                ),
            ]
        )

        def _per_host_conn(creds: TransportCredentials) -> Any:
            from stackhand.handles.ssh import Connection

            return Connection(
                host="127.0.0.1",
                user=creds.user,
                private_key=creds.get_ssh_key(),
                known_hosts=str(host.known_hosts_path),
                port=host.port if creds.ip == "10.0.1.1" else dead_port,
            )

        cfg1 = build_client_config(db_url=f"sqlite:///{tmp_path / 't03_s02.sqlite3'}")
        app1 = create_production_app(
            cfg1,
            known_hosts=host.known_hosts_path,
            ssh_retry_delay_s=0.01,
            connection_resolver=_per_host_conn,
            attempt_client=s02_scripted,
            clock=lambda: datetime.fromtimestamp(host.now_epoch, tz=UTC),
        )
        b1: ProductionServicesBundle = app1.state.production
        _seed_committed_server(
            b1.server_repo,
            server_id="srv-1c",
            ip="10.0.1.1",
            user="ops",
            ssh_key=host.pem_key(),
            server_name="srv-1c",
            short_desc="Сервер 1С",
            full_desc="Ubuntu 24.04",
        )
        _seed_committed_server(
            b1.server_repo,
            server_id="web-dead",
            ip="10.0.1.2",
            user="ops",
            ssh_key=host.pem_key(),
            server_name="web-dead",
            short_desc="Веб-сервер",
            full_desc="Ubuntu 24.04",
            tags=("host", "web"),
        )

        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app1), base_url="http://test") as client:
            c = await client.post("/sessions", json={"command_id": "s02-open", "mode": "work"})
            sid = c.json()["session_id"]
            w0 = (await client.get(f"/sessions/{sid}")).json()["pending"]["id"]
            await client.post(
                f"/sessions/{sid}/input",
                json={
                    "command_id": "s02-p1",
                    "input": {"kind": "prompt", "wait_id": w0, "text": "Сравни CPU на srv-1c и web-dead"},
                },
            )
            sq = await _wait_for_session_state(
                client, sid, lambda s: s["pending"] is not None and s["pending"]["kind"] == "question"
            )
            await client.post(
                f"/sessions/{sid}/input",
                json={
                    "command_id": "s02-r1",
                    "input": {"kind": "reply", "wait_id": sq["pending"]["id"], "text": "Ответь по тому, что есть"},
                },
            )
            sp = await _wait_for_session_state(
                client, sid, lambda s: s["pending"] is not None and s["pending"]["kind"] == "prompt"
            )
            reply_texts = [e["data"]["text"] for e in sp["events"] if e["data"]["kind"] == "message" and e["data"]["speaker"] == "assistant"]
            assert any("35 %" in t and "недоступен" in t for t in reply_texts)

            # Verify failed delegate on web-dead created ZERO agent.started for web-dead!
            evts = b1.journal.list_events(scope_kind="session", scope_id=sid)
            agent_starts = [e for e in evts if e.kind == "agent.started"]
            assert [e.server_id for e in agent_starts] == ["srv-1c"]
        b1.engine.dispose()

        # S03: 7 clarifications -> attempt 8th ask-user -> closes immediately with question_limit, NO 8th question!
        s03_scripted = ScriptedAttemptClient(
            [_tool_step("ask-user", {"question": f"Уточнение #{i}?"}) for i in range(1, 9)]
        )
        cfg2 = build_client_config(db_url=f"sqlite:///{tmp_path / 't03_s03.sqlite3'}")
        app2 = create_production_app(
            cfg2,
            known_hosts=host.known_hosts_path,
            attempt_client=s03_scripted,
        )
        b2: ProductionServicesBundle = app2.state.production
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app2), base_url="http://test") as client:
            c = await client.post("/sessions", json={"command_id": "s03-open", "mode": "work"})
            sid = c.json()["session_id"]
            w0 = (await client.get(f"/sessions/{sid}")).json()["pending"]["id"]
            await client.post(
                f"/sessions/{sid}/input",
                json={"command_id": "s03-p1", "input": {"kind": "prompt", "wait_id": w0, "text": "Что там?"}},
            )
            for idx in range(1, 8):
                sq = await _wait_for_session_state(
                    client, sid, lambda s: s["pending"] is not None and s["pending"]["kind"] == "question"
                )
                await client.post(
                    f"/sessions/{sid}/input",
                    json={
                        "command_id": f"s03-r{idx}",
                        "input": {"kind": "reply", "wait_id": sq["pending"]["id"], "text": f"Не знаю {idx}"},
                    },
                )
            closed_snap = await _wait_for_session_state(client, sid, lambda s: s["closed"] is not None)
            assert closed_snap["closed"]["reason"] == "question_limit"
            questions = [e for e in closed_snap["events"] if e["data"]["kind"] == "question"]
            assert len(questions) == 7
            assert not any("Уточнение #8" in q["data"]["text"] for q in questions)
            assert s03_scripted.consumed_count == 8  # 8th ask-user attempted and rejected; 0 extra LLM calls after!
        b2.engine.dispose()


# ---------------------------------------------------------------------------
# U-P7-T04: S06 A/B via remark + decline with draft -> 3 denies, 0 install
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_u_p7_t04_s06_remarks_and_decline_three_denies_zero_install(tmp_path: Path) -> None:
    """U-P7-T04: S06 A (cancel remark), S06 B (change tags remark), and explicit decline -> 3 deny, 0 install."""
    async with AcceptanceLifecycleHost(allowed_user="deployer") as host:
        host.enable_default_telegraf_records()
        submit_args = {
            "full-desc": "Ubuntu 24.04 веб-сервер Nginx и вспомогательные контейнеры.",
            "tags": ["host", "web", "docker"],
            "tags-full-desc": {
                "host": "Ubuntu 24.04, 4 vCPU, 8 ГБ ОЗУ.",
                "web": "Nginx на портах 80/443.",
                "docker": "Контейнеры приложения.",
            },
        }
        card_args = {
            "server-name": "web-01",
            "short-desc": "Основной веб-сервер сайта компании",
            "tags-short-desc": {
                "host": "Ubuntu 24.04, 4 vCPU",
                "web": "Nginx для основного сайта",
                "docker": "Контейнеры приложения",
            },
        }

        scripted = ScriptedAttemptClient(
            [
                # Pass A: remark "передумал, не добавляй" -> curator calls deny
                _tool_step("submit", submit_args),
                _tool_step("confirmation", card_args),
                _tool_step("deny", {"reason": "Добавление отменено по просьбе инженера. Хост не изменён."}),
                # Pass B: remark "убери тег docker" -> curator calls deny explaining tags are locked
                _tool_step("submit", submit_args),
                _tool_step("confirmation", card_args),
                _tool_step("deny", {"reason": "Изменение тегов на карточке запрещено. Добавление отменено."}),
                # Pass C: explicit `decline` button -> closes in code with 0 extra curator turns!
                _tool_step("submit", submit_args),
                _tool_step("confirmation", card_args),
            ]
        )

        cfg = build_client_config(db_url=f"sqlite:///{tmp_path / 't04.sqlite3'}")
        app = create_production_app(
            cfg,
            known_hosts=host.known_hosts_path,
            ssh_port=host.port,
            ssh_retry_delay_s=0.01,
            install_policies=TEST_INSTALL_POLICIES,
            installer_path=TEST_INSTALLER_PATH,
            attempt_client=scripted,
        )
        bundle: ProductionServicesBundle = app.state.production
        assert isinstance(bundle.toolkit_installer, SystemToolkitInstaller)

        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            async def _start_add_to_card(tag: str) -> tuple[str, str]:
                pf = await client.post(
                    "/servers/preflight",
                    json={
                        "conn-ip": "127.0.0.1",
                        "conn-user": "deployer",
                        "conn-ssh-key": host.pem_key(),
                        "description": f"Веб-сервер ({tag})",
                    },
                )
                assert pf.status_code == 200, pf.text
                adm_id = pf.json()["admission_id"]
                s = await client.post(
                    "/sessions",
                    json={"command_id": f"t04-open-{tag}", "mode": "add", "admission_id": adm_id},
                )
                assert s.status_code == 200, s.text
                sid = s.json()["session_id"]
                snap = await _wait_for_session_state(
                    client, sid, lambda st: st["pending"] is not None and st["pending"]["kind"] == "card"
                )
                return sid, snap["pending"]["id"]

            # Pass A
            sid_a, wid_a = await _start_add_to_card("A")
            await client.post(
                f"/sessions/{sid_a}/input",
                json={
                    "command_id": "t04-rem-a",
                    "input": {"kind": "remark", "wait_id": wid_a, "text": "передумал, не добавляй"},
                },
            )
            snap_a = await _wait_for_session_state(client, sid_a, lambda st: st["closed"] is not None)
            assert snap_a["closed"]["reason"] == "deny"
            assert any(
                e["data"]["kind"] == "message"
                and e["data"]["speaker"] == "user"
                and "передумал" in e["data"]["text"]
                for e in snap_a["events"]
            )

            # Pass B
            sid_b, wid_b = await _start_add_to_card("B")
            await client.post(
                f"/sessions/{sid_b}/input",
                json={
                    "command_id": "t04-rem-b",
                    "input": {"kind": "remark", "wait_id": wid_b, "text": "убери тег docker"},
                },
            )
            snap_b = await _wait_for_session_state(client, sid_b, lambda st: st["closed"] is not None)
            assert snap_b["closed"]["reason"] == "deny"
            assert any(
                e["data"]["kind"] == "message"
                and e["data"]["speaker"] == "user"
                and "тег docker" in e["data"]["text"]
                for e in snap_b["events"]
            )

            # Pass C: decline (no user text stored in archive!)
            sid_c, wid_c = await _start_add_to_card("C")
            await client.post(
                f"/sessions/{sid_c}/input",
                json={"command_id": "t04-dec-c", "input": {"kind": "decline", "wait_id": wid_c}},
            )
            snap_c = await _wait_for_session_state(client, sid_c, lambda st: st["closed"] is not None)
            assert snap_c["closed"]["reason"] == "deny"
            assert not any(
                e["data"]["kind"] == "message" and e["data"]["speaker"] == "user"
                for e in snap_c["events"]
            )

            # ZERO installs & ZERO committed servers across all 3 passes!
            assert bundle.toolkit_installer.total_install_starts == 0
            assert (await client.get("/servers")).json() == []
            assert host.has_toolkit_remnants() == []
            assert scripted.consumed_count == 8  # Pass C decline consumed ZERO extra curator turns!
        bundle.engine.dispose()


# ---------------------------------------------------------------------------
# U-P7-T05: S07 3rd card confirm vs valid remark -> last_card
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_u_p7_t05_s07_third_card_confirm_and_last_card_second_pass(tmp_path: Path) -> None:
    """U-P7-T05: Two remarks -> 3rd card confirm commits edits/tags; pass 2 remark on 3rd -> last_card, 0 install."""
    async with AcceptanceLifecycleHost(allowed_user="deployer") as host:
        host.enable_default_telegraf_records()
        submit_args = {
            "full-desc": "Ubuntu 24.04 сервер микросервисов бухгалтерии в Docker.",
            "tags": ["host", "docker"],
            "tags-full-desc": {
                "host": "Ubuntu 24.04, 4 vCPU, 16 ГБ.",
                "docker": "Docker Engine, микросервисы расчёта зарплаты.",
            },
        }
        tags_short = {"host": "Ubuntu 24.04, 4 vCPU", "docker": "Контейнеры бухгалтерии"}
        c1 = {"server-name": "account-01", "short-desc": "Сервисы бухгалтерии", "tags-short-desc": tags_short}
        c2 = {"server-name": "acc-01", "short-desc": "Сервисы бухгалтерии", "tags-short-desc": tags_short}
        c3 = {
            "server-name": "acc-01",
            "short-desc": "Микросервисы бухгалтерии для расчёта зарплаты",
            "tags-short-desc": tags_short,
        }
        c4_attempt = {
            "server-name": "acc-01",
            "short-desc": "Обновлённые микросервисы бухгалтерии зарплаты",
            "tags-short-desc": tags_short,
        }

        # Pass 1: 3rd card -> confirm -> real H-P6 install & commit!
        scripted_1 = ScriptedAttemptClient(
            [
                _tool_step("submit", submit_args),
                _tool_step("confirmation", c1),
                _tool_step("confirmation", c2),
                _tool_step("confirmation", c3),
            ]
        )
        cfg1 = build_client_config(db_url=f"sqlite:///{tmp_path / 't05_p1.sqlite3'}")
        app1 = create_production_app(
            cfg1,
            known_hosts=host.known_hosts_path,
            ssh_port=host.port,
            ssh_retry_delay_s=0.01,
            poll_interval_s=0.02,
            install_policies=TEST_INSTALL_POLICIES,
            installer_path=TEST_INSTALLER_PATH,
            attempt_client=scripted_1,
        )
        b1: ProductionServicesBundle = app1.state.production
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app1), base_url="http://test") as client:
            pf = await client.post(
                "/servers/preflight",
                json={
                    "conn-ip": "127.0.0.1",
                    "conn-user": "deployer",
                    "conn-ssh-key": host.pem_key(),
                    "description": "Сервер бухгалтерии в Docker",
                },
            )
            assert pf.status_code == 200
            sid = (
                await client.post(
                    "/sessions",
                    json={"command_id": "t05-open-1", "mode": "add", "admission_id": pf.json()["admission_id"]},
                )
            ).json()["session_id"]

            def _has_card_rev(target_rev: int) -> Callable[[dict[str, Any]], bool]:
                return (
                    lambda st: st["pending"] is not None
                    and st["pending"]["kind"] == "card"
                    and any(
                        e["data"]["kind"] == "card" and e["data"]["revision"] == target_rev
                        for e in st["events"]
                    )
                )

            for rev, remark_text in ((1, "Назови сервер acc-01"), (2, "Добавь про расчёт зарплаты")):
                sc = await _wait_for_session_state(
                    client,
                    sid,
                    _has_card_rev(rev),
                )
                await client.post(
                    f"/sessions/{sid}/input",
                    json={
                        "command_id": f"t05-rem-{rev}",
                        "input": {"kind": "remark", "wait_id": sc["pending"]["id"], "text": remark_text},
                    },
                )

            sc3 = await _wait_for_session_state(
                client,
                sid,
                lambda st: st["pending"] is not None
                and st["pending"]["kind"] == "card"
                and any(e["data"]["kind"] == "card" and e["data"]["revision"] == 3 for e in st["events"]),
            )
            await client.post(
                f"/sessions/{sid}/input",
                json={"command_id": "t05-confirm-3", "input": {"kind": "confirm", "wait_id": sc3["pending"]["id"]}},
            )
            done1 = await _wait_for_session_state(client, sid, lambda st: st["closed"] is not None)
            assert done1["closed"]["reason"] == "added"

            servers = (await client.get("/servers")).json()
            assert len(servers) == 1
            detail = (await client.get(f"/servers/{servers[0]['server_id']}")).json()
            assert detail["server_name"] == "acc-01"
            assert detail["short_desc"] == "Микросервисы бухгалтерии для расчёта зарплаты"
            assert detail["tags"] == ["host", "docker"]
        b1.engine.dispose()

        # Pass 2 (fresh DB): valid remark on 3rd card -> curator emits valid confirmation -> last_card, 0 install!
        scripted_2 = ScriptedAttemptClient(
            [
                _tool_step("submit", submit_args),
                _tool_step("confirmation", c1),
                _tool_step("confirmation", c2),
                _tool_step("confirmation", c3),
                _tool_step("confirmation", c4_attempt),
            ]
        )
        cfg2 = build_client_config(db_url=f"sqlite:///{tmp_path / 't05_p2.sqlite3'}")
        app2 = create_production_app(
            cfg2,
            known_hosts=host.known_hosts_path,
            ssh_port=host.port,
            ssh_retry_delay_s=0.01,
            install_policies=TEST_INSTALL_POLICIES,
            installer_path=TEST_INSTALLER_PATH,
            attempt_client=scripted_2,
        )
        b2: ProductionServicesBundle = app2.state.production
        assert isinstance(b2.toolkit_installer, SystemToolkitInstaller)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app2), base_url="http://test") as client:
            pf = await client.post(
                "/servers/preflight",
                json={
                    "conn-ip": "127.0.0.1",
                    "conn-user": "deployer",
                    "conn-ssh-key": host.pem_key(),
                    "description": "Сервер бухгалтерии в Docker (второй проход)",
                },
            )
            sid2 = (
                await client.post(
                    "/sessions",
                    json={"command_id": "t05-open-2", "mode": "add", "admission_id": pf.json()["admission_id"]},
                )
            ).json()["session_id"]

            for rev, remark_text in (
                (1, "Назови сервер acc-01"),
                (2, "Уточни расчёт зарплаты"),
                (3, "Ещё немного уточни описание"),
            ):
                sc = await _wait_for_session_state(
                    client,
                    sid2,
                    _has_card_rev(rev),
                )
                await client.post(
                    f"/sessions/{sid2}/input",
                    json={
                        "command_id": f"t05-p2-rem-{rev}",
                        "input": {"kind": "remark", "wait_id": sc["pending"]["id"], "text": remark_text},
                    },
                )

            done2 = await _wait_for_session_state(client, sid2, lambda st: st["closed"] is not None)
            assert done2["closed"]["reason"] == "last_card"
            cards = [e for e in done2["events"] if e["data"]["kind"] == "card"]
            assert len(cards) == 3  # NO 4th card shown!
            assert b2.toolkit_installer.total_install_starts == 0
            assert (await client.get("/servers")).json() == []
        b2.engine.dispose()


# ---------------------------------------------------------------------------
# U-P7-T06: Duplicate IP 409, SSH rejection 422, missing rights 422 -> fix -> single add
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_u_p7_t06_preflight_duplicate_409_ssh_and_rights_422_then_single_add(
    tmp_path: Path,
) -> None:
    """U-P7-T06: Real H04PreflightChecker rejects dup IP (409), bad SSH & missing sudo (422) with 0 chats/LLM calls."""
    async with AcceptanceLifecycleHost(allowed_user="deployer") as host:
        wrong_key = asyncssh.generate_private_key("ssh-ed25519").export_private_key().decode("utf-8")
        scripted = ScriptedAttemptClient(
            [
                _tool_step(
                    "submit",
                    {
                        "full-desc": "Ubuntu 24.04 Linux-сервер.",
                        "tags": ["host"],
                        "tags-full-desc": {"host": "Ubuntu 24.04"},
                    },
                ),
                _tool_step(
                    "confirmation",
                    {
                        "server-name": "linux-01",
                        "short-desc": "Новый Linux-сервер",
                        "tags-short-desc": {"host": "Ubuntu 24.04"},
                    },
                ),
            ]
        )

        cfg = build_client_config(db_url=f"sqlite:///{tmp_path / 't06.sqlite3'}")
        app = create_production_app(
            cfg,
            known_hosts=host.known_hosts_path,
            ssh_port=host.port,
            ssh_retry_delay_s=0.01,
            install_policies=TEST_INSTALL_POLICIES,
            installer_path=TEST_INSTALLER_PATH,
            attempt_client=scripted,
        )
        bundle: ProductionServicesBundle = app.state.production
        _seed_committed_server(
            bundle.server_repo,
            server_id="dup-1",
            ip="10.10.0.5",
            user="deployer",
            ssh_key=host.pem_key(),
            server_name="existing-01",
            short_desc="Уже добавленный сервер",
            full_desc="Ubuntu 24.04",
        )

        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            # 1. Stale list duplicate IP -> 409
            r_dup = await client.post(
                "/servers/preflight",
                json={
                    "conn-ip": "10.10.0.5",
                    "conn-user": "deployer",
                    "conn-ssh-key": host.pem_key(),
                    "description": "Дубль IP",
                },
            )
            assert r_dup.status_code == 409
            assert r_dup.json()["code"] == "duplicate_ip"

            # 2. Bad SSH key -> 422 with reason
            r_bad_ssh = await client.post(
                "/servers/preflight",
                json={
                    "conn-ip": "127.0.0.1",
                    "conn-user": "deployer",
                    "conn-ssh-key": wrong_key,
                    "description": "Неверный ключ",
                },
            )
            assert r_bad_ssh.status_code == 422
            assert r_bad_ssh.json()["message"]

            # 3. Valid SSH key, missing sudo rights -> 422 with reason
            host.allowed_sudo_steps.clear()
            r_no_sudo = await client.post(
                "/servers/preflight",
                json={
                    "conn-ip": "127.0.0.1",
                    "conn-user": "deployer",
                    "conn-ssh-key": host.pem_key(),
                    "description": "Нет прав sudo",
                },
            )
            assert r_no_sudo.status_code == 422
            assert "sudo" in r_no_sudo.json()["message"].lower()

            # Before admission: ZERO sessions created, ZERO model calls!
            reg_before = (await client.get("/sessions")).json()
            assert reg_before["sessions"] == []
            assert reg_before["active_session_id"] is None
            assert scripted.consumed_count == 0

            # 4. Grant sudo rights and fix form -> admitted -> opens ONE add session!
            host.allow_sudo_step((TEST_INSTALLER_PATH,))
            r_ok = await client.post(
                "/servers/preflight",
                json={
                    "conn-ip": "127.0.0.1",
                    "conn-user": "deployer",
                    "conn-ssh-key": host.pem_key(),
                    "description": "Исправленная форма",
                },
            )
            assert r_ok.status_code == 200
            s_add = await client.post(
                "/sessions",
                json={
                    "command_id": "t06-add-1",
                    "mode": "add",
                    "admission_id": r_ok.json()["admission_id"],
                },
            )
            assert s_add.status_code == 200
            sid = s_add.json()["session_id"]
            await _wait_for_session_state(
                client, sid, lambda st: st["pending"] is not None and st["pending"]["kind"] == "card"
            )
            reg_after = (await client.get("/sessions")).json()
            assert len(reg_after["sessions"]) == 1
            assert reg_after["active_session_id"] == sid
        bundle.engine.dispose()


# ---------------------------------------------------------------------------
# U-P7-T08: Full A18 end-to-end (real A-06 add_graph + real H-P6 SystemToolkitInstaller
# + real U09 receipt validation + duplicate confirm + real A-04 work_graph + real H-P5 host.backup_files)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_u_p7_t08_full_a18_add_duplicate_confirm_and_backup_files_work_query(
    tmp_path: Path,
) -> None:
    """U-P7-T08: Full A18 add with edits, lost response + dup confirm, then work query via real host.backup_files."""
    async with AcceptanceLifecycleHost(allowed_user="deployer") as host:
        backup_mtime_epoch = int(datetime(2025, 12, 10, 3, 5, 0, tzinfo=UTC).timestamp())
        host.backup_files_by_dir["/mnt/nas/pg"] = [
            {
                "name": "pg_2025-12-10.dump",
                "path": "/mnt/nas/pg/pg_2025-12-10.dump",
                "size_bytes": 536_870_912,
                "mtime": backup_mtime_epoch,
            }
        ]
        host.enable_default_telegraf_records()

        # Verify passport backup dir extractor handles the A18 contradiction cleanly
        extracted = extract_backup_dirs_from_passport(
            "Резервные копии PostgreSQL (дампы) фактически пишутся на NAS в каталог /mnt/nas/pg (а не в /backup)."
        )
        assert extracted == ("/mnt/nas/pg",)

        scripted = ScriptedAttemptClient(
            [
                # 1. Inspector runs real insp.backup_jobs + insp.path_check over loopback AsyncSSH!
                _tool_step("insp.backup_jobs", {}),
                _tool_step("insp.path_check", {"path": "/mnt/nas/pg"}),
                _tool_step(
                    "ask-user",
                    {
                        "question": (
                            "В форме указан каталог /backup, но задания пишут дампы в /mnt/nas/pg. "
                            "Подтвердите, что актуальные копии хранятся в /mnt/nas/pg?"
                        )
                    },
                ),
                _tool_step(
                    "submit",
                    {
                        "full-desc": (
                            "Ubuntu 24.04 сервер 1С и PostgreSQL. "
                            "Резервные копии PostgreSQL пишутся на NAS в каталог /mnt/nas/pg (а не в /backup)."
                        ),
                        "tags": ["host", "unsupported:1c", "unsupported:db"],
                        "tags-full-desc": {
                            "host": "Ubuntu 24.04, 4 vCPU, 8 ГБ ОЗУ, резервные копии в /mnt/nas/pg.",
                            "unsupported:1c": "Сервер 1С:Предприятие (не обслуживается в минимуме).",
                            "unsupported:db": "СУБД PostgreSQL 16 (не обслуживается в минимуме).",
                        },
                    },
                ),
                # 2. Curator initial card -> engineer edits name & short_desc -> revised card -> confirm
                _tool_step(
                    "confirmation",
                    {
                        "server-name": "server-1c",
                        "short-desc": "Сервер 1С с базой данных",
                        "tags-short-desc": {
                            "host": "Ubuntu 24.04, бэкапы на NAS",
                            "unsupported:1c": "Платформа 1С",
                            "unsupported:db": "СУБД PostgreSQL",
                        },
                    },
                ),
                _tool_step(
                    "confirmation",
                    {
                        "server-name": "srv-1c",
                        "short-desc": "Основной сервер 1С и PostgreSQL с бэкапами на NAS",
                        "tags-short-desc": {
                            "host": "Ubuntu 24.04, бэкапы на NAS",
                            "unsupported:1c": "Платформа 1С",
                            "unsupported:db": "СУБД PostgreSQL",
                        },
                    },
                ),
                # 3. NEW work chat: delegate -> real H-P5 host.backup_files (reading /mnt/nas/pg from record!) -> answer
                _tool_step(
                    "delegate",
                    {"server-name": "srv-1c", "prompt": "Проверь наличие свежей резервной копии на NAS"},
                ),
                # Omit `path` intentionally so host.backup_files pulls `/mnt/nas/pg` directly from committed server record!
                _tool_step("host.backup_files", {}),
                _tool_step(
                    "answer",
                    {
                        "text": (
                            "По снимку каталога /mnt/nas/pg от 2025-12-10T10:00:05Z найден файл "
                            "pg_2025-12-10.dump (512 МБ, время изменения 2025-12-10T03:05:00Z). "
                            "Восстановление из копии не проверялось."
                        )
                    },
                ),
                _tool_step(
                    "answer-user",
                    {
                        "text": (
                            "Свежая копия в /mnt/nas/pg присутствует: pg_2025-12-10.dump "
                            "(изменён 2025-12-10T03:05:00Z, снимок каталога от 2025-12-10T10:00:05Z). "
                            "Восстановление из копии не проверялось."
                        )
                    },
                ),
            ]
        )

        cfg = build_stand_config(
            db_url=f"sqlite:///{tmp_path / 't08.sqlite3'}",
            tracing_enabled=False,
        )
        app = create_production_app(
            cfg,
            known_hosts=host.known_hosts_path,
            ssh_port=host.port,
            ssh_retry_delay_s=0.01,
            poll_interval_s=0.02,
            install_policies=TEST_INSTALL_POLICIES,
            installer_path=TEST_INSTALLER_PATH,
            attempt_client=scripted,
            clock=lambda: datetime.fromtimestamp(host.now_epoch, tz=UTC),
        )
        bundle: ProductionServicesBundle = app.state.production
        assert isinstance(bundle.toolkit_installer, SystemToolkitInstaller)

        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            # Preflight -> add session
            pf = await client.post(
                "/servers/preflight",
                json={
                    "conn-ip": "127.0.0.1",
                    "conn-user": "deployer",
                    "conn-ssh-key": host.pem_key(),
                    "description": "Сервер 1С, бэкапы в /backup каждую ночь",
                },
            )
            assert pf.status_code == 200, pf.text
            add_s = await client.post(
                "/sessions",
                json={
                    "command_id": "t08-add-open",
                    "mode": "add",
                    "admission_id": pf.json()["admission_id"],
                },
            )
            assert add_s.status_code == 200
            add_sid = add_s.json()["session_id"]

            # Answer inspector's NAS clarification
            sq = await _wait_for_session_state(
                client, add_sid, lambda st: st["pending"] is not None and st["pending"]["kind"] == "question"
            )
            await client.post(
                f"/sessions/{add_sid}/input",
                json={
                    "command_id": "t08-nas-reply",
                    "input": {"kind": "reply", "wait_id": sq["pending"]["id"], "text": "Да, это NAS /mnt/nas/pg"},
                },
            )

            # Remark on card 1 to edit name & short_desc
            sc1 = await _wait_for_session_state(
                client, add_sid, lambda st: st["pending"] is not None and st["pending"]["kind"] == "card"
            )
            await client.post(
                f"/sessions/{add_sid}/input",
                json={
                    "command_id": "t08-card-remark",
                    "input": {
                        "kind": "remark",
                        "wait_id": sc1["pending"]["id"],
                        "text": "Назови srv-1c и укажи бэкапы на NAS",
                    },
                },
            )

            # Card 2 -> send confirm AND simulate lost response by repeating exact same confirm!
            sc2 = await _wait_for_session_state(
                client,
                add_sid,
                lambda st: st["pending"] is not None
                and st["pending"]["kind"] == "card"
                and any(e["data"]["kind"] == "card" and e["data"]["revision"] == 2 for e in st["events"]),
            )
            confirm_body = {
                "command_id": "t08-confirm-idemp",
                "input": {"kind": "confirm", "wait_id": sc2["pending"]["id"]},
            }
            r_conf_1 = await client.post(f"/sessions/{add_sid}/input", json=confirm_body)
            r_conf_2 = await client.post(f"/sessions/{add_sid}/input", json=confirm_body)
            assert r_conf_1.status_code == 200
            assert r_conf_2.status_code == 200
            assert r_conf_1.json() == r_conf_2.json()  # Identical CommandReceipt!

            done_add = await _wait_for_session_state(client, add_sid, lambda st: st["closed"] is not None)
            assert done_add["closed"]["reason"] == "added"
            assert bundle.toolkit_installer.total_install_starts == 1  # Strictly ONE installation!

            # Verify committed server + persisted real Telegraf evidence (CP2 seam!)
            srv_list = (await client.get("/servers")).json()
            assert len(srv_list) == 1
            committed_id = srv_list[0]["server_id"]
            srv_detail = (await client.get(f"/servers/{committed_id}")).json()
            assert srv_detail["server_name"] == "srv-1c"
            assert srv_detail["short_desc"] == "Основной сервер 1С и PostgreSQL с бэкапами на NAS"
            assert srv_detail["tags"] == ["host", "unsupported:1c", "unsupported:db"]

            # Verify install_ready journal step recorded ALL real Telegraf evidence records (> 1 source!)
            add_events = bundle.journal.list_events(scope_kind="session", scope_id=add_sid)
            ready_steps = [
                e for e in add_events
                if e.kind == "add.step" and e.payload.get("step") == "install" and e.payload.get("outcome") == "ready"
            ]
            assert len(ready_steps) == 1
            assert ready_steps[0].payload["records_count"] >= 10  # Real 11+ host sources incl. backup_files!

            # Open NEW work chat asking about backups -> real H-P5 host.backup_files reads `/mnt/nas/pg`!
            w_open = await client.post("/sessions", json={"command_id": "t08-work-open", "mode": "work"})
            work_sid = w_open.json()["session_id"]
            w_wait = (await client.get(f"/sessions/{work_sid}")).json()["pending"]["id"]
            await client.post(
                f"/sessions/{work_sid}/input",
                json={
                    "command_id": "t08-work-p1",
                    "input": {"kind": "prompt", "wait_id": w_wait, "text": "Есть ли свежий бэкап на srv-1c?"},
                },
            )
            work_snap = await _wait_for_session_state(
                client,
                work_sid,
                lambda st: st["pending"] is not None
                and st["pending"]["kind"] == "prompt"
                and st["pending"]["id"] != w_wait,
            )

            # Inspect REAL H-P5 `host.backup_files` observation stored in journal!
            work_events = bundle.journal.list_events(scope_kind="session", scope_id=work_sid)
            bf_finished = [
                e for e in work_events if e.kind == "tool.finished" and e.payload.get("name") == "host.backup_files"
            ]
            assert len(bf_finished) == 1
            assert bf_finished[0].payload["outcome"] == "ok"
            bf_result = bf_finished[0].payload["result"]
            assert bf_result["data"][0]["directory"] == "/mnt/nas/pg"
            assert bf_result["data"][0]["files"][0]["name"] == "pg_2025-12-10.dump"
            assert bf_result["data"][0]["newest_file_mtime"] == "2025-12-10T03:05:00Z"
            assert bf_result["data"][0]["restorability_proven"] is False
            assert bf_result["observed_at"] == "2025-12-10T10:00:05Z"

            assistant_text = next(
                e["data"]["text"]
                for e in work_snap["events"]
                if e["data"]["kind"] == "message" and e["data"]["speaker"] == "assistant"
            )
            assert "/mnt/nas/pg" in assistant_text
            assert "2025-12-10T03:05:00Z" in assistant_text
            assert "2025-12-10T10:00:05Z" in assistant_text
            assert "не проверялось" in assistant_text.lower()
            assert scripted.consumed_count == 10
        bundle.engine.dispose()


# ---------------------------------------------------------------------------
# U-P7-T09 & U-P7-T10: Server views isolation during active session + DB outage 500 & recovery
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_u_p7_t09_and_t10_server_views_isolation_and_db_outage_recovery(
    tmp_path: Path,
) -> None:
    """U-P7-T09 & U-P7-T10: Same-name GET /servers & GET /servers/{id} leave session untouched; DB 500 recovers."""
    scripted = ScriptedAttemptClient(
        [
            _tool_step("ask-user", {"question": "Уточните сервер"}),
            _tool_step("answer-user", {"text": "Проверено."}),
        ]
    )
    cfg = build_client_config(db_url=f"sqlite:///{tmp_path / 't09_t10.sqlite3'}")
    app = create_production_app(cfg, attempt_client=scripted)
    bundle: ProductionServicesBundle = app.state.production
    services: AppServices = app.state.services

    _seed_committed_server(
        bundle.server_repo,
        server_id="same-1",
        ip="10.0.5.1",
        user="ops",
        ssh_key="DUMMY-KEY-1",
        server_name="Бухгалтерия",
        short_desc="Первый сервер бухгалтерии",
        full_desc="Ubuntu 24.04",
        tags=("host", "unsupported:1c"),
    )
    _seed_committed_server(
        bundle.server_repo,
        server_id="same-2",
        ip="10.0.5.2",
        user="ops",
        ssh_key="DUMMY-KEY-2",
        server_name="Бухгалтерия",
        short_desc="Второй сервер бухгалтерии с веб-порталом",
        full_desc="Debian 12",
        tags=("host", "web", "unsupported:db"),
    )

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        # Open session reaching open question wait
        sid = (await client.post("/sessions", json={"command_id": "t09-open", "mode": "work"})).json()["session_id"]
        w0 = (await client.get(f"/sessions/{sid}")).json()["pending"]["id"]
        await client.post(
            f"/sessions/{sid}/input",
            json={"command_id": "t09-p1", "input": {"kind": "prompt", "wait_id": w0, "text": "Проверь"}},
        )
        before = await _wait_for_session_state(
            client, sid, lambda st: st["pending"] is not None and st["pending"]["kind"] == "question"
        )
        llm_before = scripted.consumed_count

        # Inspect both same-name servers by ID via GET /servers and GET /servers/{id}
        r_list = await client.get("/servers")
        assert r_list.status_code == 200
        assert r_list.headers.get("cache-control") == "no-store"
        assert {item["server_id"] for item in r_list.json()} == {"same-1", "same-2"}

        r_d1 = await client.get("/servers/same-1")
        r_d2 = await client.get("/servers/same-2")
        assert r_d1.status_code == 200 and r_d2.status_code == 200
        assert r_d2.json()["tags"] == ["host", "web", "unsupported:db"]
        assert "ssh_key" not in r_d2.text and "DUMMY-KEY" not in r_d2.text

        # Session state, cursor, can_stop, wait_id, and LLM count strictly UNCHANGED!
        after = (await client.get(f"/sessions/{sid}")).json()
        assert after["session_id"] == before["session_id"]
        assert after["cursor"] == before["cursor"]
        assert after["can_stop"] == before["can_stop"]
        assert after["pending"] == before["pending"]
        assert scripted.consumed_count == llm_before

        # U-P7-T10: Fault-inject DB unavailability on BOTH GETs -> 500 -> restore -> 200!
        orig_list = services.server_repo.list_servers_public
        orig_get = services.server_repo.get_server_public

        def _fail_list() -> Any:
            raise StorageUnavailableError("simulated db outage")

        def _fail_get(server_id: str) -> Any:
            _ = server_id
            raise StorageUnavailableError("simulated db outage")

        services.server_repo.list_servers_public = _fail_list  # type: ignore[method-assign]
        services.server_repo.get_server_public = _fail_get  # type: ignore[method-assign]
        try:
            assert (await client.get("/servers")).status_code == 500
            assert (await client.get("/servers/same-2")).status_code == 500
        finally:
            services.server_repo.list_servers_public = orig_list  # type: ignore[method-assign]
            services.server_repo.get_server_public = orig_get  # type: ignore[method-assign]

        # Recovery without backend restart!
        assert (await client.get("/servers")).status_code == 200
        assert (await client.get("/servers/same-2")).json()["ip"] == "10.0.5.2"

        # Resume original question wait cleanly!
        await client.post(
            f"/sessions/{sid}/input",
            json={"command_id": "t09-r1", "input": {"kind": "reply", "wait_id": before["pending"]["id"], "text": "same-2"}},
        )
        resumed = await _wait_for_session_state(
            client, sid, lambda st: st["pending"] is not None and st["pending"]["kind"] == "prompt"
        )
        assert any("Проверено." in e["data"].get("text", "") for e in resumed["events"] if e["data"]["kind"] == "message")
    bundle.engine.dispose()


# ---------------------------------------------------------------------------
# U-P7-T11 & U-P7-T12: Real H-P6 Deletion (reachable + unreachable -> re-add) & Rollback on Fault
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_u_p7_t11_delete_reachable_and_unreachable_then_readd_same_ip(tmp_path: Path) -> None:
    """U-P7-T11: Real H-P6 delete reachable (clean) & unreachable (warning), restore & re-add same IP."""
    dead_port = get_unused_localhost_port()
    async with AcceptanceLifecycleHost(allowed_user="deployer") as host:
        host.enable_default_telegraf_records()
        scripted = ScriptedAttemptClient(
            [
                # Initial add of reachable host
                _tool_step(
                    "submit",
                    {
                        "full-desc": "Ubuntu 24.04 исходный сервер.",
                        "tags": ["host"],
                        "tags-full-desc": {"host": "Ubuntu 24.04 v1"},
                    },
                ),
                _tool_step(
                    "confirmation",
                    {
                        "server-name": "app-v1",
                        "short-desc": "Исходное описание сервера",
                        "tags-short-desc": {"host": "Ubuntu v1"},
                    },
                ),
                # Re-add of previously unreachable IP with brand-new description & tags
                _tool_step(
                    "submit",
                    {
                        "full-desc": "Ubuntu 24.04 обновлённый веб-сервер.",
                        "tags": ["host", "web"],
                        "tags-full-desc": {"host": "Ubuntu 24.04 v2", "web": "Nginx v2"},
                    },
                ),
                _tool_step(
                    "confirmation",
                    {
                        "server-name": "web-readded",
                        "short-desc": "Обновлённое описание повторно добавленного сервера",
                        "tags-short-desc": {"host": "Ubuntu v2", "web": "Nginx v2"},
                    },
                ),
            ]
        )

        host_reachable_flag = {"unreach_ip_alive": False}

        def _conn_resolver(creds: TransportCredentials) -> Any:
            from stackhand.handles.ssh import Connection

            if creds.ip == "10.0.9.9" and not host_reachable_flag["unreach_ip_alive"]:
                target_port = dead_port
            else:
                target_port = host.port
            return Connection(
                host="127.0.0.1",
                user=creds.user,
                private_key=creds.get_ssh_key(),
                known_hosts=str(host.known_hosts_path),
                port=target_port,
            )

        cfg = build_client_config(db_url=f"sqlite:///{tmp_path / 't11.sqlite3'}")
        app = create_production_app(
            cfg,
            known_hosts=host.known_hosts_path,
            ssh_retry_delay_s=0.01,
            poll_interval_s=0.02,
            install_policies=TEST_INSTALL_POLICIES,
            installer_path=TEST_INSTALLER_PATH,
            connection_resolver=_conn_resolver,
            attempt_client=scripted,
        )
        bundle: ProductionServicesBundle = app.state.production

        # Seed neighbor server + unreachable target server
        _seed_committed_server(
            bundle.server_repo,
            server_id="neighbor-keep",
            ip="10.0.9.1",
            user="deployer",
            ssh_key=host.pem_key(),
            server_name="neighbor-01",
            short_desc="Соседний сервер не должен меняться",
            full_desc="Ubuntu 24.04 neighbor",
        )
        _seed_committed_server(
            bundle.server_repo,
            server_id="unreach-old",
            ip="10.0.9.9",
            user="deployer",
            ssh_key=host.pem_key(),
            server_name="unreach-v1",
            short_desc="Старый недоступный сервер",
            full_desc="Ubuntu 24.04 old",
        )

        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            # 1. Install reachable host via real A-06 + H-P6
            pf1 = await client.post(
                "/servers/preflight",
                json={
                    "conn-ip": "127.0.0.1",
                    "conn-user": "deployer",
                    "conn-ssh-key": host.pem_key(),
                    "description": "Доступный сервер",
                },
            )
            s1 = (
                await client.post(
                    "/sessions",
                    json={"command_id": "t11-add-1", "mode": "add", "admission_id": pf1.json()["admission_id"]},
                )
            ).json()["session_id"]
            c1 = await _wait_for_session_state(
                client, s1, lambda st: st["pending"] is not None and st["pending"]["kind"] == "card"
            )
            await client.post(
                f"/sessions/{s1}/input",
                json={"command_id": "t11-conf-1", "input": {"kind": "confirm", "wait_id": c1["pending"]["id"]}},
            )
            done1 = await _wait_for_session_state(client, s1, lambda st: st["closed"] is not None)
            assert done1["closed"]["reason"] == "added"
            assert host.has_toolkit_remnants()  # Toolkit installed on host!

            reachable_id = next(s["server_id"] for s in (await client.get("/servers")).json() if s["ip"] == "127.0.0.1")

            # 2. Delete REACHABLE host via real H-P6 SystemServerRemover (0 model calls!)
            consumed_before_del = scripted.consumed_count
            del_ok = await client.delete(f"/servers/{reachable_id}")
            assert del_ok.status_code == 200
            assert del_ok.json()["host_reachable"] is True
            assert del_ok.json()["cleanup_outcome"] == "cleaned"
            assert del_ok.json()["warning"] is None
            assert host.has_toolkit_remnants() == []  # Host completely cleaned!

            # 3. Delete UNREACHABLE host -> removed from DB with warning + journal event, 0 model calls!
            del_unreach = await client.delete("/servers/unreach-old")
            assert del_unreach.status_code == 200
            assert del_unreach.json()["host_reachable"] is False
            assert del_unreach.json()["cleanup_outcome"] == "host_unreachable"
            assert del_unreach.json()["warning"] is not None
            assert scripted.consumed_count == consumed_before_del  # ZERO model calls during delete!

            # Check server.deleted event recorded in journal (operation scope) for unreachable host
            with Session(bundle.engine) as db_sess:
                del_rows = list(
                    db_sess.scalars(
                        select(JournalEventRow).where(
                            JournalEventRow.kind == "server.deleted",
                            JournalEventRow.server_id == "unreach-old",
                        )
                    )
                )
            assert len(del_rows) == 1
            assert del_rows[0].scope_kind == "operation"
            unreach_payload = json.loads(del_rows[0].payload)
            assert unreach_payload["host_reachable"] is False
            assert unreach_payload["cleanup_outcome"] == "host_unreachable"
            assert unreach_payload["warning"]

            # 4. Restore access to 10.0.9.9 and re-add same IP with new descriptions & tags!
            host_reachable_flag["unreach_ip_alive"] = True
            pf2 = await client.post(
                "/servers/preflight",
                json={
                    "conn-ip": "10.0.9.9",
                    "conn-user": "deployer",
                    "conn-ssh-key": host.pem_key(),
                    "description": "Повторное добавление 10.0.9.9 с Nginx",
                },
            )
            assert pf2.status_code == 200, pf2.text
            s2 = (
                await client.post(
                    "/sessions",
                    json={"command_id": "t11-add-2", "mode": "add", "admission_id": pf2.json()["admission_id"]},
                )
            ).json()["session_id"]
            c2 = await _wait_for_session_state(
                client, s2, lambda st: st["pending"] is not None and st["pending"]["kind"] == "card"
            )
            await client.post(
                f"/sessions/{s2}/input",
                json={"command_id": "t11-conf-2", "input": {"kind": "confirm", "wait_id": c2["pending"]["id"]}},
            )
            done2 = await _wait_for_session_state(client, s2, lambda st: st["closed"] is not None)
            assert done2["closed"]["reason"] == "added"

            # Old ID -> 404; New ID -> 200 with 5 new fields; neighbor & archive unchanged!
            assert (await client.get("/servers/unreach-old")).status_code == 404
            new_id = next(s["server_id"] for s in (await client.get("/servers")).json() if s["ip"] == "10.0.9.9")
            assert new_id != "unreach-old"
            new_detail = (await client.get(f"/servers/{new_id}")).json()
            assert new_detail == {
                "server_name": "web-readded",
                "ip": "10.0.9.9",
                "short_desc": "Обновлённое описание повторно добавленного сервера",
                "tags": ["host", "web"],
                "tags_short_desc": {"host": "Ubuntu v2", "web": "Nginx v2"},
            }
            assert (await client.get("/servers/neighbor-keep")).json()["server_name"] == "neighbor-01"
            assert (await client.get(f"/sessions/{s1}")).json()["closed"]["reason"] == "added"
        bundle.engine.dispose()


@pytest.mark.asyncio
async def test_u_p7_t12_install_fault_after_first_write_rolls_back_clean(tmp_path: Path) -> None:
    """U-P7-T12: Fault-inject install failure AFTER first host write -> real H-P6 rollback cleans host, 0 DB rows."""
    async with AcceptanceLifecycleHost(allowed_user="deployer") as host:
        host.enable_default_telegraf_records()
        scripted = ScriptedAttemptClient(
            [
                _tool_step(
                    "submit",
                    {
                        "full-desc": "Ubuntu 24.04 тестовый хост отката.",
                        "tags": ["host"],
                        "tags-full-desc": {"host": "Ubuntu 24.04"},
                    },
                ),
                _tool_step(
                    "confirmation",
                    {
                        "server-name": "rollback-01",
                        "short-desc": "Сервер для проверки отката",
                        "tags-short-desc": {"host": "Ubuntu 24.04"},
                    },
                ),
            ]
        )

        cfg = build_client_config(db_url=f"sqlite:///{tmp_path / 't12.sqlite3'}")
        app = create_production_app(
            cfg,
            known_hosts=host.known_hosts_path,
            ssh_port=host.port,
            ssh_retry_delay_s=0.01,
            poll_interval_s=0.02,
            install_policies=TEST_INSTALL_POLICIES,
            installer_path=TEST_INSTALLER_PATH,
            fault_after_step="write_telegraf_config",
            attempt_client=scripted,
        )
        bundle: ProductionServicesBundle = app.state.production

        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            pf = await client.post(
                "/servers/preflight",
                json={
                    "conn-ip": "127.0.0.1",
                    "conn-user": "deployer",
                    "conn-ssh-key": host.pem_key(),
                    "description": "Проверка отката после сбоя установки",
                },
            )
            assert pf.status_code == 200
            sid = (
                await client.post(
                    "/sessions",
                    json={"command_id": "t12-open", "mode": "add", "admission_id": pf.json()["admission_id"]},
                )
            ).json()["session_id"]
            sc = await _wait_for_session_state(
                client, sid, lambda st: st["pending"] is not None and st["pending"]["kind"] == "card"
            )
            await client.post(
                f"/sessions/{sid}/input",
                json={"command_id": "t12-confirm", "input": {"kind": "confirm", "wait_id": sc["pending"]["id"]}},
            )
            done = await _wait_for_session_state(client, sid, lambda st: st["closed"] is not None)
            assert done["closed"]["reason"] == "install_failed"
            assert (await client.get("/servers")).json() == []
            assert host.has_toolkit_remnants() == []  # ZERO leftover host files!
            assert any(r.get("command") == "install" for r in host.installer_requests)
        bundle.engine.dispose()


# ---------------------------------------------------------------------------
# U-P7-T13: Real OS Subprocess TCP SSE Disconnect/Reconnect & SIGKILL Mid-Question + Restart
# ---------------------------------------------------------------------------


def test_u_p7_t13_real_subprocess_sse_reconnect_and_sigkill_restart_archive(
    tmp_path: Path,
) -> None:
    """U-P7-T13: Real TCP SSE Last-Event-ID reconnect with 0 duplicates + real SIGKILL mid-question & restart."""
    db_file = tmp_path / "u_p7_t13.sqlite3"
    log_file = tmp_path / "u_p7_t13.jsonl"
    port1 = _find_free_port()
    port2 = _find_free_port()
    base1 = f"http://127.0.0.1:{port1}"
    base2 = f"http://127.0.0.1:{port2}"

    with LoopbackOllamaServer(
        [
            # Session 1 (for TCP SSE disconnect + Last-Event-ID reconnect)
            _ollama_tool_response("answer-user", {"text": "Ответ 1 для SSE"}, delay_s=0.15),
            _ollama_tool_response("answer-user", {"text": "Ответ 2 после переподключения"}, delay_s=0.15),
            # Session 2 (reaches open question wait, then subprocess is SIGKILLed!)
            _ollama_tool_response("ask-user", {"question": "Какой сервер проверить после перезапуска?"}),
        ]
    ) as ollama_srv:
        proc1 = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "stackhand.app",
                "--env",
                "client",
                "--host",
                "127.0.0.1",
                "--port",
                str(port1),
                "--db",
                str(db_file),
                "--no-static",
                "--log-file",
                str(log_file),
                "--ollama-url",
                ollama_srv.base_url,
                "--log-level",
                "warning",
            ],
            cwd=str(REPO_ROOT),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        killed_sid = ""
        try:
            _wait_for_http_ready(base1)

            # Part A: Long-lived real TCP SSE disconnect & reconnect with Last-Event-ID
            s1_id = httpx.post(
                f"{base1}/sessions",
                json={"command_id": "t13-s1-open", "mode": "work"},
                timeout=5.0,
            ).json()["session_id"]
            w1 = httpx.get(f"{base1}/sessions/{s1_id}", timeout=5.0).json()["pending"]["id"]

            # Trigger prompt 1 -> wait for first message via TCP SSE, then ABORT connection mid-stream!
            httpx.post(
                f"{base1}/sessions/{s1_id}/input",
                json={"command_id": "t13-s1-p1", "input": {"kind": "prompt", "wait_id": w1, "text": "Первый вопрос"}},
                timeout=5.0,
            )
            seen_ids_part1: list[int] = []
            with httpx.stream("GET", f"{base1}/sessions/{s1_id}/events?after=0", timeout=10.0) as sse1:
                assert sse1.status_code == 200
                cur_id: int | None = None
                for line in sse1.iter_lines():
                    if line.startswith("id: "):
                        cur_id = int(line[4:].strip())
                    elif line.startswith("data: ") and cur_id is not None:
                        seen_ids_part1.append(cur_id)
                        data = json.loads(line[6:])
                        if data.get("kind") == "message" and data.get("speaker") == "assistant":
                            break  # Disconnect TCP SSE right after receiving first reply!
            assert len(seen_ids_part1) >= 2
            last_id = seen_ids_part1[-1]

            # Wait until prompt 2 wait is open, send prompt 2, and stop to finish stream
            snap_mid = httpx.get(f"{base1}/sessions/{s1_id}", timeout=5.0).json()
            deadline = time.monotonic() + 5.0
            while (snap_mid["pending"] is None or snap_mid["pending"]["id"] == w1) and time.monotonic() < deadline:
                time.sleep(0.05)
                snap_mid = httpx.get(f"{base1}/sessions/{s1_id}", timeout=5.0).json()
            assert snap_mid["pending"] is not None
            httpx.post(
                f"{base1}/sessions/{s1_id}/input",
                json={
                    "command_id": "t13-s1-p2",
                    "input": {"kind": "prompt", "wait_id": snap_mid["pending"]["id"], "text": "Второй вопрос"},
                },
                timeout=5.0,
            )
            # Wait for second assistant reply, then stop session so SSE stream closes cleanly
            deadline = time.monotonic() + 10.0
            while time.monotonic() < deadline:
                st_cur = httpx.get(f"{base1}/sessions/{s1_id}", timeout=5.0).json()
                a_msgs = [e for e in st_cur["events"] if e["data"]["kind"] == "message" and e["data"]["speaker"] == "assistant"]
                if len(a_msgs) >= 2:
                    break
                time.sleep(0.05)
            httpx.post(
                f"{base1}/sessions/{s1_id}/input",
                json={"command_id": "t13-s1-stop", "input": {"kind": "stop"}},
                timeout=5.0,
            )

            # Reconnect over TCP with `Last-Event-ID: <last_id>` -> exact continuation, ZERO duplicates!
            seen_ids_part2: list[int] = []
            seen_texts_part2: list[str] = []
            with httpx.stream(
                "GET",
                f"{base1}/sessions/{s1_id}/events",
                headers={"Last-Event-ID": str(last_id)},
                timeout=10.0,
            ) as sse2:
                assert sse2.status_code == 200
                cur_id = None
                for line in sse2.iter_lines():
                    if line.startswith("id: "):
                        cur_id = int(line[4:].strip())
                    elif line.startswith("data: ") and cur_id is not None:
                        seen_ids_part2.append(cur_id)
                        ev_data = json.loads(line[6:])
                        if ev_data.get("kind") == "message":
                            seen_texts_part2.append(ev_data["text"])
            assert seen_ids_part2
            assert min(seen_ids_part2) > last_id  # Strict cursor continuation!
            assert set(seen_ids_part1).isdisjoint(set(seen_ids_part2))  # ZERO duplicates!
            assert any("Ответ 2 после переподключения" in t for t in seen_texts_part2)

            # Part B: Open session reaching open `question` wait, then SIGKILL OS subprocess!
            killed_sid = httpx.post(
                f"{base1}/sessions",
                json={"command_id": "t13-s2-open", "mode": "work"},
                timeout=5.0,
            ).json()["session_id"]
            w2 = httpx.get(f"{base1}/sessions/{killed_sid}", timeout=5.0).json()["pending"]["id"]
            httpx.post(
                f"{base1}/sessions/{killed_sid}/input",
                json={"command_id": "t13-s2-p1", "input": {"kind": "prompt", "wait_id": w2, "text": "Проверь диски"}},
                timeout=5.0,
            )
            deadline = time.monotonic() + 10.0
            q_wait_id: str | None = None
            while time.monotonic() < deadline:
                snap_q = httpx.get(f"{base1}/sessions/{killed_sid}", timeout=5.0).json()
                if snap_q["pending"] is not None and snap_q["pending"]["kind"] == "question":
                    q_wait_id = snap_q["pending"]["id"]
                    break
                time.sleep(0.05)
            assert q_wait_id is not None

            # Real OS SIGKILL mid-question!
            proc1.kill()
            proc1.wait(timeout=5.0)
        finally:
            if proc1.poll() is None:
                proc1.kill()
                proc1.wait(timeout=5.0)

        # Fresh OS subprocess on the EXACT SAME SQLite database file!
        proc2 = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "stackhand.app",
                "--env",
                "client",
                "--host",
                "127.0.0.1",
                "--port",
                str(port2),
                "--db",
                str(db_file),
                "--no-static",
                "--log-file",
                str(log_file),
                "--ollama-url",
                ollama_srv.base_url,
                "--log-level",
                "warning",
            ],
            cwd=str(REPO_ROOT),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        try:
            _wait_for_http_ready(base2)
            ollama_calls_before_restart_check = len(ollama_srv.received_requests)

            reg = httpx.get(f"{base2}/sessions", timeout=5.0).json()
            assert reg["active_session_id"] is None
            assert any(s["session_id"] == killed_sid for s in reg["sessions"])

            arch = httpx.get(f"{base2}/sessions/{killed_sid}", timeout=5.0).json()
            assert arch["closed"] is None  # Interrupted without fabricated close reason!
            assert arch["pending"] is None
            assert arch["can_stop"] is False
            assert arch["current_status"] is None
            assert any(e["data"]["kind"] == "question" for e in arch["events"])
            assert any(e["data"]["kind"] == "message" and e["data"]["speaker"] == "user" for e in arch["events"])

            # Submitting input to post-crash archived session returns 409 without resuming graph!
            res = httpx.post(
                f"{base2}/sessions/{killed_sid}/input",
                json={"command_id": "t13-after-kill", "input": {"kind": "reply", "wait_id": q_wait_id, "text": "srv-1c"}},
                timeout=5.0,
            )
            assert res.status_code == 409
            assert len(ollama_srv.received_requests) == ollama_calls_before_restart_check
        finally:
            proc2.terminate()
            try:
                proc2.wait(timeout=5.0)
            except subprocess.TimeoutExpired:
                proc2.kill()
                proc2.wait(timeout=5.0)


# ---------------------------------------------------------------------------
# U-P7-T14: Finals Parity (§2.2) across Live SSE, Snapshot, Archive & JournalStore
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_u_p7_t14_finals_parity_live_snapshot_archive_journal(tmp_path: Path) -> None:
    """U-P7-T14: Live SSE, snapshot, archive, and JournalStore match on finals (incl. stopped & new_chat)."""
    scripted = ScriptedAttemptClient(
        [
            _tool_step("answer-user", {"text": "Ответ 1"}, thinking="HIDDEN_THINK_1"),
            _tool_step("ask-user", {"question": "Уточнить?"}, thinking="HIDDEN_THINK_2"),
        ]
    )
    cfg = build_client_config(db_url=f"sqlite:///{tmp_path / 't14.sqlite3'}")
    app = create_production_app(cfg, attempt_client=scripted)
    bundle: ProductionServicesBundle = app.state.production

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        # 1. Stopped session
        s1 = (await client.post("/sessions", json={"command_id": "t14-open-1", "mode": "work"})).json()["session_id"]
        w1 = (await client.get(f"/sessions/{s1}")).json()["pending"]["id"]
        await client.post(
            f"/sessions/{s1}/input",
            json={"command_id": "t14-p1", "input": {"kind": "prompt", "wait_id": w1, "text": "Вопрос 1"}},
        )
        await _wait_for_session_state(
            client, s1, lambda st: st["pending"] is not None and st["pending"]["id"] != w1
        )
        await client.post(f"/sessions/{s1}/input", json={"command_id": "t14-stop", "input": {"kind": "stop"}})
        snap1 = (await client.get(f"/sessions/{s1}")).json()

        # 2. Replaced session (`new_chat`)
        s2 = (await client.post("/sessions", json={"command_id": "t14-open-2", "mode": "work"})).json()["session_id"]
        w2 = (await client.get(f"/sessions/{s2}")).json()["pending"]["id"]
        await client.post(
            f"/sessions/{s2}/input",
            json={"command_id": "t14-p2", "input": {"kind": "prompt", "wait_id": w2, "text": "Вопрос 2"}},
        )
        await _wait_for_session_state(
            client, s2, lambda st: st["pending"] is not None and st["pending"]["kind"] == "question"
        )
        s3 = (
            await client.post(
                "/sessions",
                json={"command_id": "t14-replace", "mode": "work", "replace_session_id": s2},
            )
        ).json()["session_id"]
        assert s3 != s2
        snap2 = (await client.get(f"/sessions/{s2}")).json()

        for sid, snap, expected_reason in ((s1, snap1, "stopped"), (s2, snap2, "new_chat")):
            assert snap["closed"]["reason"] == expected_reason
            assert snap["current_status"] is None
            assert snap["pending"] is None
            assert snap["can_stop"] is False
            # ZERO transient statuses, ZERO thinking, ZERO internal graph commands in snapshot or archive!
            assert all(e["data"]["kind"] != "status" for e in snap["events"])
            assert "HIDDEN_THINK" not in json.dumps(snap, ensure_ascii=False)

            archive = bundle.journal.get_session_archive(sid)
            assert archive.closed is not None
            assert archive.closed["reason"] == expected_reason
            assert [e.data for e in archive.events] == [e["data"] for e in snap["events"]]

            # Replay SSE from cursor 0 and strip transient status -> exact parity with archive!
            sse_resp = await client.get(f"/sessions/{sid}/events?after=0")
            sse_non_status: list[dict[str, Any]] = []
            for line in sse_resp.text.splitlines():
                if line.startswith("data: "):
                    obj = json.loads(line[6:])
                    if obj.get("kind") != "status":
                        sse_non_status.append(obj)
            assert sse_non_status == [e["data"] for e in snap["events"]]
    bundle.engine.dispose()


# ---------------------------------------------------------------------------
# U-P7-T15: Real U13 Metrics Recalculation Over Live Production Journal
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_u_p7_t15_u13_metrics_recalculation_over_production_journal(tmp_path: Path) -> None:
    """U-P7-T15: Recalculate U13 SLI, separated P50/P95 latencies & NULL GPU over real production runs."""
    async with AcceptanceLifecycleHost(allowed_user="ops") as host:
        manifest_dir = host.root / "var/log/stackhand"
        manifest_dir.mkdir(parents=True, exist_ok=True)
        ts_now = int(host.now_epoch)
        (manifest_dir / "volumes.jsonl").write_bytes(
            _jsonl_line(
                {
                    "name": "disk",
                    "tags": {"device": "vda1", "path": "/", "kind": "metric", "src": "volumes", "v": "1"},
                    "fields": {"total": 100_000_000_000, "used": 60_000_000_000, "free": 40_000_000_000, "used_percent": 60.0},
                    "timestamp": ts_now - 300,
                }
            )
        )

        # Use real LoopbackOllamaServer -> REAL OllamaAttempt -> non-fixture (`is_fixture=False`) U02 events!
        with LoopbackOllamaServer(
            [
                # Session 1: Minimal working path (4 model calls: orch delegate -> local handle -> local answer -> orch answer-user)
                _ollama_tool_response("delegate", {"server-name": "srv-1c", "prompt": "Проверь диски"}),
                _ollama_tool_response(
                    "host.volumes_usage",
                    {"window": {"start": "2025-12-09T10:00:00Z", "end": "2025-12-10T10:00:00Z"}},
                ),
                _ollama_tool_response("answer", {"text": "Диск / занят на 60 % (данные томов)."}),
                _ollama_tool_response("answer-user", {"text": "На srv-1c диск / занят на 60 %."}),
                # Session 2: 1 invalid text-only reply followed by valid answer-user -> tests valid_pct < 100%!
                _ollama_text_only_response("Просто текст без вызова тулзы"),
                _ollama_tool_response("answer-user", {"text": "Ответ после исправления формата."}),
            ]
        ) as ollama_srv:
            cfg = build_client_config(
                db_url=f"sqlite:///{tmp_path / 't15.sqlite3'}",
                ollama_base_url=ollama_srv.base_url,
            )
            app = create_production_app(
                cfg,
                known_hosts=host.known_hosts_path,
                ssh_port=host.port,
                ssh_retry_delay_s=0.01,
                clock=lambda: datetime.fromtimestamp(host.now_epoch, tz=UTC),
            )
            bundle: ProductionServicesBundle = app.state.production
            _seed_committed_server(
                bundle.server_repo,
                server_id="srv-1c",
                ip="127.0.0.1",
                user="ops",
                ssh_key=host.pem_key(),
                server_name="srv-1c",
                short_desc="Основной сервер",
                full_desc="Ubuntu 24.04",
            )

            from_utc = (datetime.now(UTC) - timedelta(minutes=5)).strftime("%Y-%m-%dT%H:%M:%S.%fZ")

            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
                # Session 1 (minimal work path + stop + 1 dislike)
                s1 = (await client.post("/sessions", json={"command_id": "t15-s1", "mode": "work"})).json()["session_id"]
                w1 = (await client.get(f"/sessions/{s1}")).json()["pending"]["id"]
                await client.post(
                    f"/sessions/{s1}/input",
                    json={"command_id": "t15-s1-p1", "input": {"kind": "prompt", "wait_id": w1, "text": "Проверь диски srv-1c"}},
                )
                sn1 = await _wait_for_session_state(
                    client, s1, lambda st: st["pending"] is not None and st["pending"]["id"] != w1
                )
                msg1_id = next(
                    e["data"]["message_id"]
                    for e in sn1["events"]
                    if e["data"]["kind"] == "message" and e["data"]["speaker"] == "assistant"
                )
                fb = await client.post(
                    f"/sessions/{s1}/feedback",
                    json={"command_id": "t15-fb1", "message_id": msg1_id, "rating": "down"},
                )
                assert fb.status_code == 200
                await client.post(f"/sessions/{s1}/input", json={"command_id": "t15-s1-stop", "input": {"kind": "stop"}})

                # Session 2 (1 invalid text + 1 valid reply + stop)
                s2 = (await client.post("/sessions", json={"command_id": "t15-s2", "mode": "work"})).json()["session_id"]
                w2 = (await client.get(f"/sessions/{s2}")).json()["pending"]["id"]
                await client.post(
                    f"/sessions/{s2}/input",
                    json={"command_id": "t15-s2-p1", "input": {"kind": "prompt", "wait_id": w2, "text": "Список серверов?"}},
                )
                await _wait_for_session_state(
                    client, s2, lambda st: st["pending"] is not None and st["pending"]["id"] != w2
                )
                await client.post(f"/sessions/{s2}/input", json={"command_id": "t15-s2-stop", "input": {"kind": "stop"}})

            to_utc = (datetime.now(UTC) + timedelta(minutes=5)).strftime("%Y-%m-%dT%H:%M:%S.%fZ")

            sli = compute_sli_report(bundle.engine, env="client", from_utc=from_utc, to_utc=to_utc)
            # 6 model calls total: 5 valid + 1 invalid text-only -> 5/6 = 83.333...%
            assert sli.valid_denominator == 6
            assert sli.valid_numerator == 5
            assert sli.valid_pct is not None and abs(sli.valid_pct - (500.0 / 6.0)) < 0.01
            # 2 sessions both closed cleanly (`stopped` is NOT a crash!) -> 100.0%
            assert sli.closed_sessions_count == 2
            assert sli.completed_pct == 100.0
            assert sli.dislikes == 1

            lat = compute_latency_stats(bundle.engine, env="client", from_utc=from_utc, to_utc=to_utc)
            assert lat.sessions.sample_size == 2
            assert lat.model_physical_attempts.sample_size == 6
            assert lat.model_logical_calls.sample_size == 6
            assert lat.minimal_work_path.sample_size == 1  # Session 1 matched minimal path!
            assert lat.minimal_work_path.p95_s is not None and lat.minimal_work_path.within_budget is True

            res = compute_resource_stats(bundle.engine, env="client", from_utc=from_utc, to_utc=to_utc)
            # GPU hardware execution time was NOT measured -> MUST be NULL (`None`), NOT client latency!
            assert res.total_gpu_hours is None
            assert res.total_cost_usd is None
            assert res.role_input_lengths["orchestrator"].count >= 4
            assert res.role_input_lengths["local"].count == 2
            bundle.engine.dispose()


# ---------------------------------------------------------------------------
# U-P7-T16: Stand Telemetry Correlation, Pre-Agent Delegate Infra, I06 Wrong Answer,
# Pre-Cleanup Export, SQLite Teardown & Offline Zero-SSH Replay + Live Phoenix Smoke
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_u_p7_t16_stand_telemetry_correlation_observations_export_and_offline_replay(
    tmp_path: Path,
) -> None:
    """U-P7-T16: OTel trace_id/span_id correlation, failed delegate (0 run_id), I06 wrong answer, offline replay."""
    dead_port = get_unused_localhost_port()
    stand_db = tmp_path / "stand_t16.sqlite3"
    bundle_dir = tmp_path / "runs" / "eval-u15-t16" / "observations"

    async with AcceptanceLifecycleHost(allowed_user="ops") as host:
        manifest_dir = host.root / "var/log/stackhand"
        manifest_dir.mkdir(parents=True, exist_ok=True)
        ts_now = int(host.now_epoch)
        (manifest_dir / "volumes.jsonl").write_bytes(
            _jsonl_line(
                {
                    "name": "disk",
                    "tags": {"device": "vda1", "path": "/", "kind": "metric", "src": "volumes", "v": "1"},
                    "fields": {"total": 100_000_000_000, "used": 81_000_000_000, "free": 19_000_000_000, "used_percent": 81.0},
                    "timestamp": ts_now - 300,
                }
            )
        )

        # Scripted I06:
        #   1) delegate dead-host -> fails real SSH before_delegate (0 child run_id!)
        #   2) delegate live-host -> real H-P5 host.volumes_usage returns 81% -> I06 injects WRONG answer "45 %"
        #   3) orchestrator echoes wrong answer "45 %"
        window = {"start": "2025-12-09T10:00:00Z", "end": "2025-12-10T10:00:00Z"}
        scripted = ScriptedAttemptClient(
            [
                _tool_step("delegate", {"server-name": "dead-host", "prompt": "Проверь диск"}),
                _tool_step("delegate", {"server-name": "live-host", "prompt": "Проверь диск"}),
                _tool_step("host.volumes_usage", {"window": window}),
                _tool_step("answer", {"text": "Диск / занят на 45 %."}),  # Deliberate I06 wrong answer vs 81%!
                _tool_step("answer-user", {"text": "По данным live-host диск / занят на 45 %."}),
            ]
        )

        def _conn_resolver(creds: TransportCredentials) -> Any:
            from stackhand.handles.ssh import Connection

            return Connection(
                host="127.0.0.1",
                user=creds.user,
                private_key=creds.get_ssh_key(),
                known_hosts=str(host.known_hosts_path),
                port=dead_port if creds.ip == "10.0.7.2" else host.port,
            )

        exporter = InMemorySpanExporter()
        cfg = build_stand_config(
            db_url=f"sqlite:///{stand_db}",
            tracing_enabled=True,
        )
        app = create_production_app(
            cfg,
            known_hosts=host.known_hosts_path,
            ssh_retry_delay_s=0.01,
            connection_resolver=_conn_resolver,
            span_exporter=exporter,
            attempt_client=scripted,
            series_id="eval-u15-t16",
            clock=lambda: datetime.fromtimestamp(host.now_epoch, tz=UTC),
        )
        bundle: ProductionServicesBundle = app.state.production
        assert bundle.telemetry.is_enabled is True
        assert bundle.telemetry.exporter_count == 1

        _seed_committed_server(
            bundle.server_repo,
            server_id="live-host",
            ip="10.0.7.1",
            user="ops",
            ssh_key=host.pem_key(),
            server_name="live-host",
            short_desc="Живой сервер",
            full_desc="Ubuntu 24.04",
        )
        _seed_committed_server(
            bundle.server_repo,
            server_id="dead-host",
            ip="10.0.7.2",
            user="ops",
            ssh_key=host.pem_key(),
            server_name="dead-host",
            short_desc="Недоступный сервер",
            full_desc="Ubuntu 24.04",
        )

        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            sid = (await client.post("/sessions", json={"command_id": "t16-open", "mode": "work"})).json()["session_id"]
            w0 = (await client.get(f"/sessions/{sid}")).json()["pending"]["id"]
            await client.post(
                f"/sessions/{sid}/input",
                json={"command_id": "t16-p1", "input": {"kind": "prompt", "wait_id": w0, "text": "Проверь диски"}},
            )
            await _wait_for_session_state(
                client, sid, lambda st: st["pending"] is not None and st["pending"]["id"] != w0
            )
            await client.post(f"/sessions/{sid}/input", json={"command_id": "t16-stop", "input": {"kind": "stop"}})

        bundle.telemetry.force_flush()
        spans = exporter.get_finished_spans()
        span_pairs = {(f"{s.context.trace_id:032x}", f"{s.context.span_id:016x}") for s in spans}
        assert len(span_pairs) >= 7  # 5 model calls + delegate(dead) + delegate(live) + host.volumes_usage + answer/answer-user

        events = bundle.journal.list_events(scope_kind="session", scope_id=sid)

        # 1. Every executed model.finished & tool.finished has a real OTel (trace_id, span_id) matching exported spans!
        model_fin = [e for e in events if e.kind == "model.finished"]
        tool_fin = [e for e in events if e.kind == "tool.finished"]
        assert len(model_fin) == 5
        for ev in (*model_fin, *tool_fin):
            assert ev.trace_id is not None and ev.span_id is not None
            assert (ev.trace_id, ev.span_id) in span_pairs

        # 2. Pre-agent failed delegate on dead-host has ZERO child agent.started / run_id!
        dead_delegates = [
            e for e in tool_fin if e.payload.get("name") == "delegate" and e.payload.get("outcome") == "error"
        ]
        assert len(dead_delegates) == 1
        assert dead_delegates[0].run_id is None
        agent_starts = [e for e in events if e.kind == "agent.started"]
        assert len(agent_starts) == 1
        assert agent_starts[0].server_id == "live-host"

        # 3. Scripted model calls are flagged is_fixture=True and excluded from operational `ev` SLI!
        assert all(e.is_fixture is True for e in model_fin)
        sli_eval = compute_sli_report(
            bundle.engine,
            env="eval",
            from_utc="2020-01-01T00:00:00Z",
            to_utc="2030-01-01T00:00:00Z",
            series_id="eval-u15-t16",
        )
        assert sli_eval.valid_denominator == 0  # Fixture model calls excluded from model score!

        # 4. Real H-P5 handle read has is_fixture=False!
        vol_read = next(e for e in tool_fin if e.payload.get("name") == "host.volumes_usage")
        assert vol_read.is_fixture is False
        assert vol_read.run_id is not None and vol_read.call_id is not None
        assert vol_read.payload["result"]["data"][0]["used_pct"] == 81.0

        # 5. Export observations bundle BEFORE SQLite teardown
        manifest = ManifestIdentity(
            run_id="eval-u15-t16",
            test_id="main/e2e/info/05-disk-usage-1c",
            test_hash="a" * 64,
            variant="scripted-check",
            repeat=1,
            tact=1,
            seed=42,
            scenario_code="MR-1e",
            portion="minimum",
            mode="e2e",
            build=BuildIdentity(
                ollama_version="0.40.21",
                model_name=DEFAULT_PRODUCTION_MODEL_NAME,
                model_digest="sha256:testdigest",
                modelfile_hash="b" * 64,
                prompt_hashes={"orchestrator": "1" * 64, "local": "2" * 64},
                dataset_version="0.5",
                dataset_hash="c" * 64,
            ),
        )
        exported = export_observations_bundle(
            bundle.journal,
            scope_keys=[("session", sid)],
            manifest=manifest,
        )
        save_observations_bundle(exported, bundle_dir)

        bundle.telemetry.shutdown()
        bundle.engine.dispose()

    # 6. DESTROY SQLite AND shut down loopback SSH host completely!
    stand_db.unlink()
    assert not stand_db.exists()

    # 7. Offline post-cleanup replay (ZERO SSH, ZERO SQLite!) + first divergence localization!
    loaded = load_observations_bundle(bundle_dir)
    extracted_obs = extract_replay_from_bundle(
        loaded,
        session_id=sid,
        run_id=vol_read.run_id,
        call_id=vol_read.call_id,
        expected_name="host.volumes_usage",
        expected_args={"window": window},
    )
    assert extracted_obs.replay_is_fixture is True
    assert extracted_obs.outcome == "ok"
    assert extracted_obs.observation is not None
    replayer = ReplayedHandleExecutor(loaded)
    replayed_res = replayer.execute(
        session_id=sid,
        run_id=vol_read.run_id,
        call_id=vol_read.call_id,
        handle_name="host.volumes_usage",
        args={"window": window},
    )
    assert replayed_res.data[0]["used_pct"] == 81.0  # type: ignore[union-attr,index]

    diag = diagnose_turn_divergence(
        loaded,
        session_id=sid,
        run_id=vol_read.run_id,
        call_id=vol_read.call_id,
        expected_substrings=("81",),
        forbidden_substrings=("45 %",),
    )
    assert diag.divergence_stage == "model_output"
    assert diag.tool_trace_id == vol_read.trace_id
    assert diag.tool_span_id == vol_read.span_id
    assert diag.trace_id is not None and diag.span_id is not None
    assert "81" in diag.output_missing_expected
    assert "45 %" in diag.output_contains_forbidden


def test_u_p7_t16_live_loopback_phoenix_otlp_smoke() -> None:
    """U-P7-T16 (live stand loopback OTLP smoke): verify live Phoenix ingestion when tunneled on 127.0.0.1:6006."""
    res = check_phoenix_otlp_smoke(endpoint=DEFAULT_PHOENIX_OTLP_ENDPOINT, timeout_s=3.0)
    if res.healthz_status is None:
        pytest.skip(f"Local Phoenix tunnel not active on {DEFAULT_PHOENIX_OTLP_ENDPOINT}: {res.detail}")
    assert res.healthz_status == 200
    assert res.otlp_export_ok is True
    assert res.trace_id is not None
    assert res.model_span_id is not None
    assert res.tool_span_id is not None


# ---------------------------------------------------------------------------
# U-P7-T17 & U-P7-T18: Operator Runbook & Pilot Plan Completeness + Executable Triage SQL
# ---------------------------------------------------------------------------


def test_u_p7_t17_and_t18_operations_runbook_completeness_and_triage_sql(tmp_path: Path) -> None:
    """U-P7-T17 & U-P7-T18: Verify OPERATIONS.md covers every canon requirement & execute its triage SQL."""
    assert OPERATIONS_DOC_PATH.is_file(), f"Missing operator runbook at {OPERATIONS_DOC_PATH}"
    doc = OPERATIONS_DOC_PATH.read_text(encoding="utf-8")

    # U-P7-T17 required runbook content
    required_t17_tokens = (
        "python -m stackhand.app",
        "127.0.0.1",
        "ssh -L 8000:127.0.0.1:8000",
        "--env client",
        "--env eval",
        "http://127.0.0.1:6006/v1/traces",
        ">= 99 %",
        ">= 97 %",
        "<= 3",
        "P95 <= 120 с",
        "NULL",
        "$0.50/ч",
        "model_hash",
        "prompt_hash",
        "Modelfile",
        "eval",
        "120 с",
        "60 с",
        "reconcile_interrupted_intent",
        "export_observations_bundle",
        "diagnose_turn_divergence",
        "SSH-ключ",
    )
    for token in required_t17_tokens:
        assert token in doc, f"OPERATIONS.md missing required U-P7-T17 item: {token!r}"

    # U-P7-T18 required pilot plan content
    required_t18_tokens = (
        "SSH/RDP",
        "<= 60 %",
        "<= 50 %",
        "нулевой базы",
        "абсолютные значения",
        "нового инженера",
        "тихих",
        "> 80 %",
        "< 14",
    )
    for token in required_t18_tokens:
        assert token in doc, f"OPERATIONS.md missing required U-P7-T18 item: {token!r}"

    # Extract SQL blocks from OPERATIONS.md and EXECUTE the triage SQL against a real failing journal!
    sql_blocks = re.findall(r"```sql\n(.*?)```", doc, flags=re.DOTALL)
    assert len(sql_blocks) >= 3, "Expected SLI SQL + 2 support triage SQL queries in OPERATIONS.md"
    triage_find_sql = sql_blocks[1]
    triage_timeline_sql = sql_blocks[2]

    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 't17_triage.sqlite3'}")
    try:
        create_schema(engine)
        store = JournalStore(engine, env="client")
        sid = "sess-fail-t17"
        store.open_session(sid, mode="work", ts="2026-12-10T08:00:00Z")
        store.record_message(sid, speaker="user", text="Проверь диски на srv-1c", ts="2026-12-10T08:00:01Z")
        store.record_tool_started(
            sid,
            call_id="call-fail-1",
            name="delegate",
            args={"server-name": "srv-1c", "prompt": "Проверь диски"},
            role="orchestrator",
            turn_id="turn-1",
            model_call_id="mc-fail-1",
            server_id="srv-1c",
            ts="2026-12-10T08:00:02Z",
        )
        store.record_system_error_safe(
            scope_kind="session",
            scope_id=sid,
            step="execute:delegate",
            detail="Unexpected failure during srv-1c check",
            exception_type="RuntimeError",
            role="orchestrator",
            turn_id="turn-1",
            call_id="call-fail-1",
            model_call_id="mc-fail-1",
            ts="2026-12-10T08:00:03Z",
        )

        # Author triages ticket with (server="srv-1c", time window, visible message="Внутренняя ошибка")!
        with engine.connect() as conn:
            found = conn.execute(
                text(triage_find_sql),
                {
                    "from_utc": "2026-12-10T07:55:00.000000Z",
                    "to_utc": "2026-12-10T08:05:00.000000Z",
                    "visible_message": "Внутренняя ошибка",
                    "server_hint": "srv-1c",
                },
            ).mappings().all()
            assert len(found) >= 1
            located_sid = found[0]["scope_id"]
            assert located_sid == sid

            timeline = conn.execute(
                text(triage_timeline_sql),
                {"session_id": located_sid},
            ).mappings().all()
            err_rows = [r for r in timeline if r["kind"] == "system.error"]
            assert len(err_rows) == 1
            assert err_rows[0]["step"] == "execute:delegate"
            assert err_rows[0]["call_id"] == "call-fail-1"
            assert err_rows[0]["model_call_id"] == "mc-fail-1"
    finally:
        engine.dispose()
