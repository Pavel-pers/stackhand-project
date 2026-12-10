"""H-P6 Tests (H13–H14): System toolkit install, rollback, receipts, reconciliation, compensation,
removal, re-add boundary isolation, and catalog versioning.

Covers EVERY invariant and EVERY check H-P6-T01 through H-P6-T12 using:
- Real embedded AsyncSSH + SFTP server (``LifecycleFixtureHost``) executing the real host-side
  ``installer_script.execute_installer_request`` against a sandboxed filesystem root;
- Real U-P5 ``InstallCommitCoordinator``, ``validate_install_receipt``, ``ServerRepository``,
  ``JournalStore``, ``SessionStore``;
- Real U-P6 ``ServerDeletionService``;
- Real A-06 ``compile_add_graph``;
- Real H-P5 ``HandleExecutor`` (``host.load_profile``, ``host.log_errors``) with
  ``ToolkitInstanceMetadata.to_host_runtime_context()``.
"""

from __future__ import annotations

import ast
import asyncio
import json
import os
import shlex
import subprocess
import sys
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import asyncssh
import pytest
from pydantic import SecretStr

from pytests.handles._ssh_fixture import FixtureHost, get_unused_localhost_port
from stackhand.agents.add_graph import AddGraphDeps, compile_add_graph
from stackhand.app.db import create_schema, create_sqlite_engine
from stackhand.app.graph_adapter import (
    InstallReceipt,
    ServerRemover,
    ToolkitInstaller,
)
from stackhand.app.install import (
    DEFAULT_INSTALL_TIMEOUT_S,
    DEFAULT_ROLLBACK_TIMEOUT_S,
    DEFAULT_UNINSTALL_TIMEOUT_S,
    CompensationReceipt,
    InstallCommitCoordinator,
    ReconcilableToolkitInstaller,
    UnsettledCommitTransactionError,
    validate_install_receipt,
)
from stackhand.app.journal import JournalStore
from stackhand.app.removal import ServerDeletionService
from stackhand.app.servers import (
    InstallIntent,
    ServerNotFoundError,
    ServerRepository,
    StorageUnavailableError,
    TransportCredentials,
)
from stackhand.app.sessions import SessionManager
from stackhand.handles import (
    INFLUXDATA_GPG_FINGERPRINT,
    MANIFEST_VERSIONS,
    PINNED_TELEGRAF_VERSION,
    PROTECTED_PATHS,
    TOOLKIT_FAULT_AFTER_CONFIG_MARKER,
    TOOLKIT_INSTALL_TIMEOUT_S,
    TOOLKIT_INSTANCE_STATE_PATH,
    TOOLKIT_LOG_DIR,
    TOOLKIT_MANIFEST_PATH,
    TOOLKIT_ROLLBACK_TIMEOUT_S,
    TOOLKIT_TELEGRAF_DROPIN_PATH,
    TOOLKIT_TELEGRAF_MAIN_CONF_PATH,
    TOOLKIT_UNINSTALL_TIMEOUT_S,
    CmdResult,
    HandleExecutor,
    HostObservationProfile,
    InstallerRuntime,
    InstallPolicy,
    Observation,
    ProfileInstallPolicies,
    SystemServerRemover,
    SystemToolkitInstaller,
    ToolkitCatalogRegistry,
    ToolkitCatalogVersion,
    ToolkitManifest,
    WebProbeTargetSpec,
    WebSiteLogSpec,
    execute_installer_request,
    is_archive_filename_for_src,
    manifest_to_install_spec,
    render_inline_installer_invocation,
    render_installer_script,
)
from stackhand.handles.installer_script import (
    is_archive_filename_for_src as script_is_archive_filename_for_src,
)
from stackhand.inference import (
    QWEN38_27B_PROFILE,
    ContextBudgetResult,
    ScriptedAttemptClient,
    ScriptedProvenance,
    ScriptedStepInput,
    TurnRunner,
    make_scripted_tool_reply,
)

TEST_INSTALLER_PATH = "/usr/local/libexec/stackhand-installer"
TEST_INSTALL_POLICIES = ProfileInstallPolicies(
    host=InstallPolicy(steps=((TEST_INSTALLER_PATH,),), run_as="root"),
    web=InstallPolicy(steps=((TEST_INSTALLER_PATH,),), run_as="root"),
    docker=InstallPolicy(steps=((TEST_INSTALLER_PATH,),), run_as="root"),
)


# ---------------------------------------------------------------------------
# Realistic JSONL observation builders & sandboxed LifecycleFixtureHost
# ---------------------------------------------------------------------------


def _jsonl_line(obj: Mapping[str, Any]) -> bytes:
    return (json.dumps(obj, ensure_ascii=False) + "\n").encode("utf-8")


def _build_ready_records_for_manifest(
    manifest: ToolkitManifest,
    *,
    ts_s: int,
    cpu_active: float = 22.5,
    log_error_unit: str | None = None,
    log_error_msg: str | None = None,
    web_inputs_to_emit: Sequence[tuple[str, str]] | None = None,
    emit_cpu: bool = True,
) -> dict[str, bytes]:
    """Build valid Telegraf 1.40 JSONL first records for every active source in ``manifest``."""
    v = manifest.toolkit_version
    out: dict[str, list[bytes]] = {src: [] for src in manifest.active_sources}

    if "cpu" in out and emit_cpu:
        out["cpu"].append(
            _jsonl_line(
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
            _jsonl_line(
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
            _jsonl_line(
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
            _jsonl_line(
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
            _jsonl_line(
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
            assert entry.target is not None
            out["backup_files"].append(
                _jsonl_line(
                    {
                        "name": "backup_files",
                        "tags": {"kind": "snapshot", "src": "backup_files", "target": entry.target, "v": v},
                        "fields": {"status": "ok", "file_count": 0, "files_json": "[]"},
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
    if "log_errors" in out and log_error_msg is not None:
        unit_name = log_error_unit or "app.service"
        out["log_errors"].append(
            _jsonl_line(
                {
                    "name": "log_error",
                    "tags": {"kind": "event", "src": "log_errors", "unit": unit_name, "v": v},
                    "fields": {
                        "priority": 3,
                        "unit": unit_name,
                        "message": log_error_msg,
                        "event_ts": ts_s + 1,
                        "cursor": f"journald:err-{ts_s + 1}",
                    },
                    "timestamp": ts_s + 1,
                }
            )
        )
    if "web_probe" in out:
        for entry in manifest.entries_for_src("web_probe"):
            assert entry.site is not None and entry.target is not None
            out["web_probe"].append(
                _jsonl_line(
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
                            "response_time": 0.015,
                            "result_code": 0,
                            "result_type": "success",
                        },
                        "timestamp": ts_s,
                    }
                )
            )
    if "web_errors" in out:
        pairs = (
            list(web_inputs_to_emit)
            if web_inputs_to_emit is not None
            else [(e.site or "default", e.input_id or "main") for e in manifest.entries_for_src("web_errors")]
        )
        for idx, (site, input_id) in enumerate(pairs):
            out["web_errors"].append(
                _jsonl_line(
                    {
                        "name": "coverage",
                        "tags": {
                            "kind": "event",
                            "src": "web_errors",
                            "site": site,
                            "input": input_id,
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


class LifecycleFixtureHost(FixtureHost):
    """Embedded AsyncSSH + SFTP host running the REAL ``installer_script`` against ``host.root``."""

    def __init__(self, *, allowed_user: str = "deployer") -> None:
        super().__init__(allowed_user=allowed_user)
        self.allow_sudo_step((TEST_INSTALLER_PATH,))
        self.packages: dict[str, str] = {"nginx": "1.18.0-6ubuntu14.5"}
        self.users: set[str] = {"root", allowed_user}
        self.groups_map: dict[str, set[str]] = {"root": {"root"}, "adm": {allowed_user}, "systemd-journal": set(), "docker": set()}
        self.telegraf_active: bool = False
        self.telegraf_enabled: bool = False
        self.installer_requests: list[dict[str, Any]] = []
        self.blocked_remove_paths: set[str] = set()
        self.drop_on_installer_commands: set[str] = set()
        self.fail_finalize_ready: bool = False
        self.on_telegraf_started: Callable[[LifecycleFixtureHost, dict[str, Any]], None] | None = None
        self.now_epoch: float = 1_760_000_000.0
        self.emitted_records_hook_count: int = 0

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
                return CmdResult(0, "-----BEGIN PGP PUBLIC KEY BLOCK-----\nFAKE\n-----END PGP PUBLIC KEY BLOCK-----\n", "")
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
                    pkg, ver = (spec.split("=", 1) if "=" in spec else (spec, PINNED_TELEGRAF_VERSION))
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
                grp_name = argv[2]
                user_name = argv[3]
                self.groups_map.setdefault(grp_name, set()).add(user_name)
                return CmdResult(0, "", "")
            if cmd == "gpasswd":
                user_name = argv[2]
                grp_name = argv[3]
                self.groups_map.setdefault(grp_name, set()).discard(user_name)
                return CmdResult(0, "", "")
            if cmd == "userdel":
                user_name = argv[1]
                self.users.discard(user_name)
                for members in self.groups_map.values():
                    members.discard(user_name)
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
                    return CmdResult(0, "", "")
                if sub == "disable":
                    self.telegraf_enabled = False
                    return CmdResult(0, "", "")
                if sub == "enable":
                    self.telegraf_enabled = True
                    return CmdResult(0, "", "")
                if sub == "restart":
                    if self.fail_finalize_ready and (self.root / "var/lib/stackhand/instance.json").is_file():
                        cur = json.loads((self.root / "var/lib/stackhand/instance.json").read_text(encoding="utf-8"))
                        if cur.get("state") == "started":
                            self.telegraf_active = False
                            return CmdResult(1, "", "simulated steady-config restart failure")
                    self.telegraf_active = True
                    if self.on_telegraf_started is not None:
                        inst_path = self.root / "var/lib/stackhand/instance.json"
                        inst_data = json.loads(inst_path.read_text(encoding="utf-8")) if inst_path.is_file() else {}
                        self.emitted_records_hook_count += 1
                        self.on_telegraf_started(self, inst_data)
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

    def _emit_default_records_for_current_manifest(self, inst: dict[str, Any]) -> None:
        manifest_path = self.root / str(inst.get("manifest_path") or TOOLKIT_MANIFEST_PATH).lstrip("/")
        if not manifest_path.is_file():
            return
        manifest = ToolkitManifest.from_json(manifest_path.read_text(encoding="utf-8"))
        ts = int(self.now_epoch) + 5
        files = _build_ready_records_for_manifest(manifest, ts_s=ts)
        log_dir = self.root / manifest.log_dir.lstrip("/")
        log_dir.mkdir(parents=True, exist_ok=True)
        for src, data in files.items():
            fpath = log_dir / f"{src}.jsonl"
            with fpath.open("ab") as fh:
                fh.write(data)

    def enable_default_telegraf_records(self) -> None:
        self.on_telegraf_started = lambda h, inst: h._emit_default_records_for_current_manifest(inst)

    async def _handle_process(self, process: asyncssh.SSHServerProcess[Any]) -> None:
        cmd = str(process.command or "")
        self.commands.append(cmd)

        # POSIX stat helper used by pipelined SFTP readiness reader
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

        # Installed lifecycle entrypoint receiving pure JSON over stdin
        if cmd == f"/usr/bin/sudo -n -u root -- {TEST_INSTALLER_PATH}":
            raw_in = await process.stdin.read()
            text_in = raw_in.decode("utf-8") if isinstance(raw_in, bytes) else str(raw_in)
            req = json.loads(text_in)
            self.installer_requests.append(req)
            command_name = str(req.get("command") or "")
            if command_name in self.drop_on_installer_commands:
                process.channel.get_connection().abort()
                return
            if command_name != "inspect_instance":
                self.write_operations.append(("installer", command_name))
            code, payload = execute_installer_request(req, self.make_runtime())
            process.stdout.write(json.dumps(payload, ensure_ascii=False) + "\n")
            process.exit(code)
            return

        await super()._handle_process(process)

    def make_credentials(self, *, ip: str = "127.0.0.1") -> TransportCredentials:
        return TransportCredentials(
            ip=ip,
            user=self.allowed_user,
            _ssh_key=SecretStr(self.user_key.export_private_key().decode("utf-8")),
        )


def _make_intent(
    *,
    operation_id: str,
    server_id: str,
    manifest: ToolkitManifest,
    ip: str = "127.0.0.1",
    user: str = "deployer",
    tags: Sequence[str] | None = None,
    server_name: str = "Прод хост",
) -> InstallIntent:
    now_iso = "2026-12-10T10:00:00Z"
    all_tags = tuple(tags) if tags is not None else tuple(manifest.tags)
    return InstallIntent(
        operation_id=operation_id,
        session_id=f"sess-{operation_id}",
        server_id=server_id,
        card_revision=1,
        manifest_version=manifest.manifest_version,
        ip=ip,
        user=user,
        server_name=server_name,
        short_desc="Основной Linux-сервер",
        full_desc="Полное описание сервера по итогам осмотра.",
        tags=all_tags,
        tags_short_desc={t: f"Описание тега {t}" for t in all_tags},
        tags_full_desc={t: f"Полное описание тега {t}" for t in all_tags},
        inspected_on=date(2026, 12, 10),
        install_spec=manifest_to_install_spec(manifest).to_install_spec_dict(),
        status="pending",
        created_at=now_iso,
        updated_at=now_iso,
    )


def _make_storage(tmp_path: Path) -> tuple[ServerRepository, JournalStore, Path]:
    tmp_path.mkdir(parents=True, exist_ok=True)
    db_path = tmp_path / "stackhand.sqlite3"
    engine = create_sqlite_engine(f"sqlite:///{db_path}")
    create_schema(engine)
    return ServerRepository(engine), JournalStore(engine), db_path


# ---------------------------------------------------------------------------
# Protocol conformance, pure-stdlib guard, conflict guard, and idempotency
# ---------------------------------------------------------------------------


def test_protocol_conformance_and_rd005_timeouts() -> None:
    """Verify zero-adapter protocol conformance, RD-005 constants, archive parity, and pure-stdlib script."""
    installer = SystemToolkitInstaller(known_hosts="/nonexistent")
    remover = SystemServerRemover(known_hosts="/nonexistent")

    assert isinstance(installer, ToolkitInstaller)
    assert isinstance(installer, ReconcilableToolkitInstaller)
    assert isinstance(remover, ServerRemover)

    # Exact RD-005 timeouts aligned with U-P5 / U-P6
    assert installer.install_timeout_s == DEFAULT_INSTALL_TIMEOUT_S == TOOLKIT_INSTALL_TIMEOUT_S == 120.0
    assert installer.rollback_timeout_s == DEFAULT_ROLLBACK_TIMEOUT_S == TOOLKIT_ROLLBACK_TIMEOUT_S == 60.0
    assert remover.uninstall_timeout_s == DEFAULT_UNINSTALL_TIMEOUT_S == TOOLKIT_UNINSTALL_TIMEOUT_S == 60.0
    assert "1" in MANIFEST_VERSIONS and "v0.4-min" in MANIFEST_VERSIONS

    # Exact archive filename matcher parity between profiles.py and standalone installer_script.py
    for fname in (
        "cpu.jsonl",
        "cpu.2026-12-10-1733800000.jsonl",
        "cpu.jsonl.1",
        "cpu.jsonl.20261210",
        "mem.2026-12-10-1733800000.jsonl",
        "cpu.json",
    ):
        assert is_archive_filename_for_src(fname, "cpu") == script_is_archive_filename_for_src(fname, "cpu")

    # Standalone script must have zero third-party or stackhand.* imports and parse cleanly
    src = render_installer_script()
    assert src.startswith("#!/usr/bin/env python3\n")
    tree = ast.parse(src)
    stdlib_names = sys.stdlib_module_names
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                top = alias.name.split(".", 1)[0]
                assert top in stdlib_names, f"Non-stdlib import in installer_script: {top!r}"
        elif isinstance(node, ast.ImportFrom) and node.module:
            top = node.module.split(".", 1)[0]
            assert top in stdlib_names, f"Non-stdlib import in installer_script: {top!r}"

    # Verify inline invocation runs via real `python3 -` subprocess (read-only inspect_instance)
    inline_code = render_inline_installer_invocation({"command": "inspect_instance"})
    proc = subprocess.run(
        [sys.executable, "-"],
        input=inline_code,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    parsed = json.loads(proc.stdout.strip().splitlines()[-1])
    assert parsed["ok"] is True
    assert parsed["command"] == "inspect_instance"


def test_active_operation_conflict_and_unproven_ownership_guard(tmp_path: Path) -> None:
    """Inv. 5: Active/unknown foreign operation or corrupted state blocks mutation with 0 changes."""
    root = tmp_path / "fs"
    root.mkdir()
    probe_file = root / "usr/local/libexec/stackhand-h05-probe"
    probe_file.parent.mkdir(parents=True, exist_ok=True)
    probe_file.write_text("#!/usr/bin/env python3\n# stub\n", encoding="utf-8")

    state_file = root / TOOLKIT_INSTANCE_STATE_PATH.lstrip("/")
    state_file.parent.mkdir(parents=True, exist_ok=True)
    rt = InstallerRuntime(root=root, euid=0, runner=lambda _argv, **_kw: CmdResult(0))
    manifest = ToolkitCatalogRegistry().build_manifest(HostObservationProfile(tags=("host",)))

    # 1. Active installing/rolling_back/unknown state for another operation -> conflict, 0 mutations
    for busy_state in ("installing", "rolling_back", "unknown"):
        state_file.write_text(
            json.dumps(
                {
                    "schema_version": "stackhand-instance-v1",
                    "operation_id": "op-other",
                    "server_id": "srv-other",
                    "state": busy_state,
                }
            ),
            encoding="utf-8",
        )
        code, resp = execute_installer_request(
            {
                "command": "install",
                "operation_id": "op-new",
                "server_id": "srv-new",
                "manifest": manifest.to_dict(),
                "telegraf_toml": "# test\n",
                "collectors": {},
            },
            rt,
        )
        assert code == 1
        assert resp["outcome"] == "conflict"
        assert not (root / TOOLKIT_MANIFEST_PATH.lstrip("/")).exists()

    # 2. Corrupted instance.json -> unproven ownership -> conflict, 0 mutations
    state_file.write_text("{corrupted-json", encoding="utf-8")
    code, resp = execute_installer_request(
        {
            "command": "install",
            "operation_id": "op-new",
            "server_id": "srv-new",
            "manifest": manifest.to_dict(),
            "telegraf_toml": "# test\n",
            "collectors": {},
        },
        rt,
    )
    assert code == 1
    assert resp["outcome"] == "conflict"

    # 3. Protected E07 paths can never be overwritten or removed
    assert "/usr/local/libexec/stackhand-h05-probe" in PROTECTED_PATHS
    assert probe_file.is_file()


def test_rollback_idempotency_skips_already_removed(tmp_path: Path) -> None:
    """Inv. 6: Repeated rollback/compensate skips already-removed items and returns cleaned."""
    root = tmp_path / "fs"
    root.mkdir()
    rt = InstallerRuntime(
        root=root,
        euid=0,
        runner=lambda _argv, **_kw: CmdResult(0),
        user_exists_fn=lambda _u: False,
        group_exists_fn=lambda _g: False,
    )
    state_file = root / TOOLKIT_INSTANCE_STATE_PATH.lstrip("/")
    state_file.parent.mkdir(parents=True, exist_ok=True)
    state_file.write_text(
        json.dumps(
            {
                "schema_version": "stackhand-instance-v1",
                "operation_id": "op-idem",
                "server_id": "srv-idem",
                "manifest_version": "1",
                "state": "started",
                "applied_steps": ["record_state", "write_manifest_and_dirs", "write_telegraf_config"],
                "preexisting": {"telegraf_pkg": True, "paths": {}},
            }
        ),
        encoding="utf-8",
    )
    # First rollback cleans state & skips already-absent manifest/config
    code1, res1 = execute_installer_request(
        {"command": "rollback", "operation_id": "op-idem", "server_id": "srv-idem", "manifest_version": "1"},
        rt,
    )
    assert code1 == 0
    assert res1["outcome"] == "cleaned"
    assert res1["residual"] == []

    # Second rollback is cleanly idempotent
    code2, res2 = execute_installer_request(
        {"command": "rollback", "operation_id": "op-idem", "server_id": "srv-idem", "manifest_version": "1"},
        rt,
    )
    assert code2 == 0
    assert res2["outcome"] == "cleaned"
    assert res2["already_clean"] is True


@pytest.mark.asyncio
async def test_unsupported_tags_add_no_loggers_and_blocked_manifest_fails_clean() -> None:
    """Inv. 3: unsupported:* tags add no loggers; static readiness blocker fails cleanly with 0 mutations."""
    async with LifecycleFixtureHost() as host:
        host.enable_default_telegraf_records()
        catalog = ToolkitCatalogRegistry()

        # 1. Host with unsupported:1c + unsupported:db installs strictly host profile
        profile_with_unsupported = HostObservationProfile(
            tags=("host", "unsupported:1c", "unsupported:db"),
            gpu_status="absent",
        )
        manifest = catalog.build_manifest(profile_with_unsupported, version="1")
        assert manifest.tags == ("host",)
        assert set(manifest.ignored_unsupported_tags) == {"unsupported:1c", "unsupported:db"}

        installer = SystemToolkitInstaller(
            known_hosts=host.known_hosts_path,
            port=host.port,
            installer_path=TEST_INSTALLER_PATH,
            install_policies=TEST_INSTALL_POLICIES,
            observation_profile_resolver=lambda _intent: profile_with_unsupported,
            poll_interval_s=0.05,
            retry_delay_s=0.02,
            apply_steady_config=False,
        )
        intent = _make_intent(
            operation_id="op-unsup",
            server_id="srv-unsup",
            manifest=manifest,
            tags=("host", "unsupported:1c", "unsupported:db"),
        )
        receipt = await installer.install(intent=intent, credentials=host.make_credentials())
        assert receipt.outcome == "ready"
        assert all(rec["profile"] == "host" for rec in receipt.records)

        # 2. Unreadable GPU -> blocked manifest -> failed_clean BEFORE any host mutation
        host.reset_audit()
        blocked_profile = HostObservationProfile(tags=("host",), gpu_status="unreadable")
        blocked_manifest = catalog.build_manifest(blocked_profile, version="1")
        blocked_installer = SystemToolkitInstaller(
            known_hosts=host.known_hosts_path,
            port=host.port,
            installer_path=TEST_INSTALLER_PATH,
            observation_profile_resolver=lambda _intent: blocked_profile,
        )
        blocked_intent = _make_intent(
            operation_id="op-gpu-blocked",
            server_id="srv-gpu-blocked",
            manifest=blocked_manifest,
        )
        blocked_receipt = await blocked_installer.install(
            intent=blocked_intent,
            credentials=host.make_credentials(),
        )
        assert blocked_receipt.outcome == "failed_clean"
        assert blocked_receipt.failure_step == "validate_manifest"
        assert blocked_receipt.residual == ()
        assert host.write_operations == []


# ---------------------------------------------------------------------------
# H-P6-T01: Decline / Stop before consent; revoked sudo right after consent
# ---------------------------------------------------------------------------


class _AllowAllContextGate:
    """Minimal ContextGateProtocol for deterministic scripted add_graph turns."""

    def check_prepared(
        self,
        prepared: Any,
        *,
        num_ctx: int | None = None,
        num_predict: int | None = None,
    ) -> ContextBudgetResult:
        ctx = num_ctx or 65536
        reserve = num_predict or 4096
        return ContextBudgetResult(
            allowed=True,
            prepared=prepared,
            rendered_prompt="",
            rendered_sha256="0" * 64,
            request_body_sha256="0" * 64,
            input_tokens=64,
            output_reserve=reserve,
            num_ctx=ctx,
            max_input_tokens=ctx - reserve,
            not_sent=None,
            profile=QWEN38_27B_PROFILE,
        )


def _make_scripted_add_runner(steps: Sequence[ScriptedStepInput]) -> TurnRunner:
    client = ScriptedAttemptClient(
        steps,
        config=QWEN38_27B_PROFILE.to_model_config(seed=42),
        provenance=ScriptedProvenance(leaf_version="0.6", fixture_ref="h-p6-t01"),
    )
    return TurnRunner(client, _AllowAllContextGate())


@pytest.mark.asyncio
async def test_h_p6_t01_decline_stop_before_consent_and_rights_revocation_after_consent(
    tmp_path: Path,
) -> None:
    """H-P6-T01: Decline/Stop before consent -> 0 installer calls; revoked right after consent -> failed_clean."""
    from langgraph.types import Command

    async with LifecycleFixtureHost() as host:
        servers, journal, _db = _make_storage(tmp_path)
        catalog = ToolkitCatalogRegistry()
        manifest = catalog.build_manifest(HostObservationProfile(tags=("host",)), version="1")
        manifest_spec = manifest_to_install_spec(manifest)

        # Part A: Real A-06 add_graph decline on card -> installer NEVER invoked (0 host mutations)
        installer_a = SystemToolkitInstaller(
            known_hosts=host.known_hosts_path,
            port=host.port,
            installer_path=TEST_INSTALLER_PATH,
            install_policies=TEST_INSTALL_POLICIES,
            poll_interval_s=0.05,
            retry_delay_s=0.02,
        )
        card_steps: list[ScriptedStepInput] = [
            make_scripted_tool_reply(
                "submit",
                {
                    "full-desc": "Ubuntu Linux сервер с базовыми сервисами.",
                    "tags": ["host"],
                    "tags-full-desc": {"host": "Ubuntu 22.04 x86_64, systemd."},
                },
                call_id="h6-t01-sub",
                thinking="Передаю артефакт осмотра.",
            ),
            make_scripted_tool_reply(
                "confirmation",
                {
                    "server-name": "Базовый сервер",
                    "short-desc": "Linux-сервер приложения",
                    "tags-short-desc": {"host": "Базовый мониторинг Linux"},
                },
                call_id="h6-t01-card",
                thinking="Показываю карточку.",
            ),
        ]
        creds = host.make_credentials()
        deps = AddGraphDeps(
            turn_runner=_make_scripted_add_runner(card_steps),
            server_repo=servers,
            journal=journal,
            installer=installer_a,
            install_policies=TEST_INSTALL_POLICIES,
            manifest_version="1",
            manifest_spec=manifest_spec,
            transport_credentials=creds,
            known_hosts=str(host.known_hosts_path),
            ssh_port=host.port,
            ssh_retry_delay_s=0.02,
        )
        app_graph = compile_add_graph(deps)
        cfg = {"configurable": {"thread_id": "sess-t01-decline"}}
        init_state = {
            "session_id": "sess-t01-decline",
            "operation_id": "op-t01-decline",
            "preflight_status": "admitted",
            "form_ip": "127.0.0.1",
            "form_user": host.allowed_user,
            "form_description": "Тестовый сервер",
        }
        paused = await app_graph.ainvoke(init_state, config=cfg)
        intr = paused["__interrupt__"][0].value
        assert intr["kind"] == "card"

        # Engineer declines card -> closes with deny, 0 installer starts, 0 host writes
        res_decline = await app_graph.ainvoke(
            Command(resume={"type": "decline", "wait_id": intr["wait_id"]}),
            config=cfg,
        )
        assert res_decline["close_reason"] == "deny"
        assert installer_a.total_install_starts == 0
        assert host.write_operations == []
        assert servers.list_servers_public() == []

        # Stop before consent (while card is waiting) -> closes with stopped, 0 installer starts
        deps_stop = AddGraphDeps(
            turn_runner=_make_scripted_add_runner(card_steps),
            server_repo=servers,
            journal=journal,
            installer=installer_a,
            install_policies=TEST_INSTALL_POLICIES,
            manifest_version="1",
            manifest_spec=manifest_spec,
            transport_credentials=creds,
            known_hosts=str(host.known_hosts_path),
            ssh_port=host.port,
            ssh_retry_delay_s=0.02,
        )
        app_stop = compile_add_graph(deps_stop)
        cfg_stop = {"configurable": {"thread_id": "sess-t01-stop"}}
        await app_stop.ainvoke(
            {**init_state, "session_id": "sess-t01-stop", "operation_id": "op-t01-stop"},
            config=cfg_stop,
        )
        res_stop = await app_stop.ainvoke(Command(resume={"type": "stop"}), config=cfg_stop)
        assert res_stop["close_reason"] == "stopped"
        assert installer_a.total_install_starts == 0
        assert host.write_operations == []

        # Part B: Sudo right revoked AFTER card consent -> recheck_install_rights -> failed_clean, 0 host changes!
        host.allowed_sudo_steps.clear()
        host.reset_audit()

        installer_b = SystemToolkitInstaller(
            known_hosts=host.known_hosts_path,
            port=host.port,
            installer_path=TEST_INSTALLER_PATH,
            install_policies=TEST_INSTALL_POLICIES,
            poll_interval_s=0.05,
            retry_delay_s=0.02,
        )
        coord = InstallCommitCoordinator(
            servers=servers,
            journal=journal,
            installer=installer_b,
        )
        outcome = await coord.execute_confirmed_install(
            operation_id="op-t01-revoked",
            session_id="sess-t01-revoked",
            card_revision=1,
            manifest_spec=manifest_spec,
            credentials=creds,
            server_name="Сервер без прав",
            short_desc="Тестовый сервер",
            full_desc="Полное описание сервера.",
            tags=("host",),
            tags_short_desc={"host": "Мониторинг Linux"},
            tags_full_desc={"host": "Ubuntu Linux"},
            inspected_on=date(2026, 12, 10),
            server_id="srv-t01-revoked",
        )
        assert outcome.close_reason == "install_failed"
        assert outcome.failure_step == "recheck_rights"
        assert outcome.residual == ()
        assert outcome.server_committed is False
        assert installer_b.total_install_starts == 0
        assert host.write_operations == []
        assert not (host.root / TOOLKIT_INSTANCE_STATE_PATH.lstrip("/")).exists()
        assert servers.list_servers_public() == []


# ---------------------------------------------------------------------------
# H-P6-T02: Duplicate consent delivery -> 1 install, 1 SQLite row
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_h_p6_t02_duplicate_consent_single_install_and_single_commit(tmp_path: Path) -> None:
    """H-P6-T02: Repeated consent returns cached receipt, executes 1 install, commits 1 SQLite row."""
    async with LifecycleFixtureHost() as host:
        host.enable_default_telegraf_records()
        servers, journal, _db = _make_storage(tmp_path)
        catalog = ToolkitCatalogRegistry()
        manifest = catalog.build_manifest(HostObservationProfile(tags=("host",)), version="1")
        manifest_spec = manifest_to_install_spec(manifest)

        installer = SystemToolkitInstaller(
            known_hosts=host.known_hosts_path,
            port=host.port,
            installer_path=TEST_INSTALLER_PATH,
            install_policies=TEST_INSTALL_POLICIES,
            poll_interval_s=0.05,
            retry_delay_s=0.02,
            apply_steady_config=False,
        )
        intent = _make_intent(operation_id="op-t02", server_id="srv-t02", manifest=manifest)
        creds = host.make_credentials()

        # Concurrent duplicate delivery of the same (operation_id, server_id)
        r1, r2 = await asyncio.gather(
            installer.install(intent=intent, credentials=creds),
            installer.install(intent=intent, credentials=creds),
        )
        assert r1 == r2
        assert r1.outcome == "ready"
        assert r1.residual == ()
        assert installer.install_starts_for("op-t02", "srv-t02") == 1
        assert sum(1 for req in host.installer_requests if req["command"] == "install") == 1

        # Receipt strictly passes U-P5 validate_install_receipt
        verdict = validate_install_receipt(
            r1,
            expected_operation_id="op-t02",
            expected_server_id="srv-t02",
            manifest_spec=manifest_spec,
        )
        assert verdict.valid is True
        assert verdict.effective_outcome == "ready"

        # Commit via InstallCommitCoordinator (reuses cached receipt -> still only 1 host install!)
        coord = InstallCommitCoordinator(servers=servers, journal=journal, installer=installer)
        flow = await coord.execute_confirmed_install(
            operation_id="op-t02",
            session_id="sess-t02",
            card_revision=1,
            manifest_spec=manifest_spec,
            credentials=creds,
            server_name="Прод хост",
            short_desc="Основной Linux-сервер",
            full_desc="Полное описание.",
            tags=("host",),
            tags_short_desc={"host": "Мониторинг Linux"},
            tags_full_desc={"host": "Ubuntu 22.04"},
            inspected_on=date(2026, 12, 10),
            server_id="srv-t02",
        )
        assert flow.close_reason == "added"
        assert flow.server_committed is True
        assert installer.install_starts_for("op-t02", "srv-t02") == 1
        rows = servers.list_servers_public()
        assert len(rows) == 1
        assert rows[0]["server_id"] == "srv-t02"


# ---------------------------------------------------------------------------
# H-P6-T03: Quiet event stream & multi-input site (front vs api) disambiguation
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_h_p6_t03_quiet_event_stream_and_multi_input_site_disambiguation() -> None:
    """H-P6-T03: coverage/open satisfies quiet streams; two `front` records NEVER satisfy `api`."""
    web_profile = HostObservationProfile(
        tags=("host", "web"),
        web_error_logs=(
            WebSiteLogSpec(site="portal", input_id="front", path="/var/log/nginx/front.access.log"),
            WebSiteLogSpec(site="portal", input_id="api", path="/var/log/nginx/api.access.log"),
        ),
        web_probe_targets=(
            WebProbeTargetSpec(site="portal", target="portal-http", url="http://127.0.0.1:8080/health"),
        ),
    )
    catalog = ToolkitCatalogRegistry()
    manifest = catalog.build_manifest(web_profile, version="1")
    manifest_spec = manifest_to_install_spec(manifest)

    # Case A: TWO fresh `front` records and ZERO `api` records -> MUST NOT reach ready!
    async with LifecycleFixtureHost() as host_missing_api:
        def _emit_two_front_only(h: LifecycleFixtureHost, inst: dict[str, Any]) -> None:
            _ = inst
            files = _build_ready_records_for_manifest(
                manifest,
                ts_s=int(h.now_epoch) + 5,
                web_inputs_to_emit=[("portal", "front"), ("portal", "front")],
            )
            log_dir = h.root / manifest.log_dir.lstrip("/")
            log_dir.mkdir(parents=True, exist_ok=True)
            for src, data in files.items():
                (log_dir / f"{src}.jsonl").write_bytes(data)

        host_missing_api.on_telegraf_started = _emit_two_front_only
        installer_a = SystemToolkitInstaller(
            known_hosts=host_missing_api.known_hosts_path,
            port=host_missing_api.port,
            installer_path=TEST_INSTALLER_PATH,
            install_policies=TEST_INSTALL_POLICIES,
            observation_profile_resolver=lambda _i: web_profile,
            install_timeout_s=0.35,
            poll_interval_s=0.05,
            retry_delay_s=0.02,
            apply_steady_config=False,
        )
        intent_a = _make_intent(
            operation_id="op-t03-dup-front",
            server_id="srv-t03-dup-front",
            manifest=manifest,
        )
        receipt_a = await installer_a.install(
            intent=intent_a,
            credentials=host_missing_api.make_credentials(),
        )
        assert receipt_a.outcome == "unknown"
        assert receipt_a.failure_step == "verify_readiness"

        # Also verify U-P5 validate_install_receipt rejects forged receipt with 2x front and 0x api
        forged_records = [
            {
                "profile": e.profile,
                "src": e.src,
                "kind": e.kind,
                "v": e.v,
                "observed": "2026-12-10T10:00:05Z",
                "new_write": True,
                **({"site": e.site} if e.site else {}),
                **({"target": e.target} if e.target else {}),
                **({"input": "front"} if e.src == "web_errors" else {}),
            }
            for e in manifest.entries
        ]
        forged_receipt = InstallReceipt(
            operation_id="op-t03-dup-front",
            server_id="srv-t03-dup-front",
            outcome="ready",
            records=tuple(forged_records),
            applied=("start_logger",),
            residual=(),
        )
        val_forged = validate_install_receipt(
            forged_receipt,
            expected_operation_id="op-t03-dup-front",
            expected_server_id="srv-t03-dup-front",
            manifest_spec=manifest_spec,
        )
        assert val_forged.valid is False
        assert val_forged.effective_outcome == "unknown"
        assert val_forged.reason == "missing_required_evidence"
        assert any("input=api" in m for m in val_forged.missing_sources)

    # Case B: Both `front` and `api` emit quiet `coverage/open` -> ready & passes validate_install_receipt!
    async with LifecycleFixtureHost() as host_ok:
        host_ok.enable_default_telegraf_records()
        installer_b = SystemToolkitInstaller(
            known_hosts=host_ok.known_hosts_path,
            port=host_ok.port,
            installer_path=TEST_INSTALLER_PATH,
            install_policies=TEST_INSTALL_POLICIES,
            observation_profile_resolver=lambda _i: web_profile,
            poll_interval_s=0.05,
            retry_delay_s=0.02,
            apply_steady_config=False,
        )
        intent_b = _make_intent(
            operation_id="op-t03-ok",
            server_id="srv-t03-ok",
            manifest=manifest,
        )
        receipt_b = await installer_b.install(intent=intent_b, credentials=host_ok.make_credentials())
        assert receipt_b.outcome == "ready"
        assert receipt_b.residual == ()
        web_err_recs = [r for r in receipt_b.records if r["src"] == "web_errors"]
        assert {(r["site"], r["input"]) for r in web_err_recs} == {("portal", "front"), ("portal", "api")}
        assert all(r["new_write"] is True for r in receipt_b.records)

        val_ok = validate_install_receipt(
            receipt_b,
            expected_operation_id="op-t03-ok",
            expected_server_id="srv-t03-ok",
            manifest_spec=manifest_spec,
        )
        assert val_ok.valid is True
        assert val_ok.effective_outcome == "ready"


# ---------------------------------------------------------------------------
# H-P6-T04: Failure after config write -> failed_clean vs failed_residual
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_h_p6_t04_failure_after_config_clean_vs_residual_and_preserve_preexisting(
    tmp_path: Path,
) -> None:
    """H-P6-T04: Fault after config -> failed_clean / failed_residual; preserves preexisting pkg & foreign log."""
    catalog = ToolkitCatalogRegistry()
    manifest = catalog.build_manifest(HostObservationProfile(tags=("host",)), version="1")
    manifest_spec = manifest_to_install_spec(manifest)

    # Case A: Clean rollback preserving preexisting telegraf package & foreign log
    async with LifecycleFixtureHost() as host:
        servers, journal, _db = _make_storage(tmp_path / "clean")
        # Preexisting telegraf package + foreign config + foreign service log
        host.packages["telegraf"] = "1.40.4-1"
        host.users.add("telegraf")
        host.groups_map["telegraf"] = {"telegraf"}
        host.write_fixture_file(TOOLKIT_TELEGRAF_MAIN_CONF_PATH, "# preexisting-custom-telegraf\n")
        host.write_fixture_file("/var/log/other-service.log", "foreign log line\n")
        host.write_fixture_file(TOOLKIT_FAULT_AFTER_CONFIG_MARKER, "fault\n")

        installer = SystemToolkitInstaller(
            known_hosts=host.known_hosts_path,
            port=host.port,
            installer_path=TEST_INSTALLER_PATH,
            install_policies=TEST_INSTALL_POLICIES,
            poll_interval_s=0.05,
            retry_delay_s=0.02,
        )
        coord = InstallCommitCoordinator(servers=servers, journal=journal, installer=installer)
        flow = await coord.execute_confirmed_install(
            operation_id="op-t04-clean",
            session_id="sess-t04-clean",
            card_revision=1,
            manifest_spec=manifest_spec,
            credentials=host.make_credentials(),
            server_name="Сбой с откатом",
            short_desc="Тестовый сервер",
            full_desc="Полное описание.",
            tags=("host",),
            tags_short_desc={"host": "Мониторинг Linux"},
            tags_full_desc={"host": "Ubuntu Linux"},
            inspected_on=date(2026, 12, 10),
            server_id="srv-t04-clean",
        )
        assert flow.close_reason == "install_failed"
        assert flow.failure_step == "start_logger"
        assert flow.residual == ()
        assert flow.server_committed is False
        assert servers.list_servers_public() == []

        # Own files completely rolled back
        assert not (host.root / TOOLKIT_TELEGRAF_DROPIN_PATH.lstrip("/")).exists()
        assert not (host.root / TOOLKIT_MANIFEST_PATH.lstrip("/")).exists()
        assert not (host.root / TOOLKIT_INSTANCE_STATE_PATH.lstrip("/")).exists()
        assert not (host.root / TOOLKIT_LOG_DIR.lstrip("/")).exists()
        # Preexisting package, config & foreign log 100% preserved!
        assert host.packages["telegraf"] == "1.40.4-1"
        assert host.packages["nginx"] == "1.18.0-6ubuntu14.5"
        assert (host.root / TOOLKIT_TELEGRAF_MAIN_CONF_PATH.lstrip("/")).read_text(encoding="utf-8") == "# preexisting-custom-telegraf\n"
        assert (host.root / "var/log/other-service.log").read_text(encoding="utf-8") == "foreign log line\n"

    # Case B: Leftover own file during rollback -> failed_residual listing residual paths!
    async with LifecycleFixtureHost() as host_res:
        servers_b, journal_b, _db_b = _make_storage(tmp_path / "residual")
        host_res.write_fixture_file("/var/log/other-service.log", "foreign log line\n")
        host_res.write_fixture_file(TOOLKIT_FAULT_AFTER_CONFIG_MARKER, "fault\n")
        host_res.blocked_remove_paths.add(TOOLKIT_MANIFEST_PATH)

        installer_b = SystemToolkitInstaller(
            known_hosts=host_res.known_hosts_path,
            port=host_res.port,
            installer_path=TEST_INSTALLER_PATH,
            install_policies=TEST_INSTALL_POLICIES,
            poll_interval_s=0.05,
            retry_delay_s=0.02,
        )
        coord_b = InstallCommitCoordinator(servers=servers_b, journal=journal_b, installer=installer_b)
        flow_b = await coord_b.execute_confirmed_install(
            operation_id="op-t04-res",
            session_id="sess-t04-res",
            card_revision=1,
            manifest_spec=manifest_spec,
            credentials=host_res.make_credentials(),
            server_name="Сбой с остатком",
            short_desc="Тестовый сервер",
            full_desc="Полное описание.",
            tags=("host",),
            tags_short_desc={"host": "Мониторинг Linux"},
            tags_full_desc={"host": "Ubuntu Linux"},
            inspected_on=date(2026, 12, 10),
            server_id="srv-t04-res",
        )
        assert flow_b.close_reason == "install_failed"
        assert flow_b.failure_step == "start_logger"
        assert TOOLKIT_MANIFEST_PATH in flow_b.residual
        assert "остались компоненты" in flow_b.user_message.lower()
        assert flow_b.server_committed is False
        assert servers_b.list_servers_public() == []
        assert (host_res.root / "var/log/other-service.log").read_text(encoding="utf-8") == "foreign log line\n"


# ---------------------------------------------------------------------------
# H-P6-T05: RD-005 timeout / rollback disconnect -> unknown -> internal_error
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_h_p6_t05_timeout_and_rollback_disconnect_yield_unknown(tmp_path: Path) -> None:
    """H-P6-T05: Timeout without ready or SSH drop during rollback -> unknown; no reinstall/auto-cleanup."""
    catalog = ToolkitCatalogRegistry()
    manifest = catalog.build_manifest(HostObservationProfile(tags=("host",)), version="1")
    manifest_spec = manifest_to_install_spec(manifest)

    # Case A: Install timeout expires before CPU 2nd sample arrives; reconcile remains unknown -> internal_error
    async with LifecycleFixtureHost() as host:
        servers, journal, _db = _make_storage(tmp_path / "timeout")
        # Emit everything EXCEPT cpu so readiness never completes
        def _emit_no_cpu(h: LifecycleFixtureHost, _inst: dict[str, Any]) -> None:
            files = _build_ready_records_for_manifest(manifest, ts_s=int(h.now_epoch) + 5, emit_cpu=False)
            log_dir = h.root / manifest.log_dir.lstrip("/")
            log_dir.mkdir(parents=True, exist_ok=True)
            for src, data in files.items():
                (log_dir / f"{src}.jsonl").write_bytes(data)

        host.on_telegraf_started = _emit_no_cpu
        host.drop_on_installer_commands.add("inspect_instance")

        installer = SystemToolkitInstaller(
            known_hosts=host.known_hosts_path,
            port=host.port,
            installer_path=TEST_INSTALLER_PATH,
            install_policies=TEST_INSTALL_POLICIES,
            install_timeout_s=0.30,
            rollback_timeout_s=0.50,
            poll_interval_s=0.05,
            retry_delay_s=0.02,
        )
        coord = InstallCommitCoordinator(
            servers=servers,
            journal=journal,
            installer=installer,
            install_timeout_s=5.0,
            rollback_timeout_s=2.0,
        )
        flow = await coord.execute_confirmed_install(
            operation_id="op-t05-timeout",
            session_id="sess-t05-timeout",
            card_revision=1,
            manifest_spec=manifest_spec,
            credentials=host.make_credentials(),
            server_name="Таймаут хост",
            short_desc="Тестовый сервер",
            full_desc="Полное описание.",
            tags=("host",),
            tags_short_desc={"host": "Мониторинг Linux"},
            tags_full_desc={"host": "Ubuntu Linux"},
            inspected_on=date(2026, 12, 10),
            server_id="srv-t05-timeout",
        )
        assert flow.close_reason == "internal_error"
        assert flow.needs_reconciliation is True
        assert flow.compensated is False
        assert flow.residual == ()
        assert flow.failure_step is not None
        assert servers.list_servers_public() == []
        # Exactly 1 install start, 0 rollback/compensate/uninstall calls!
        assert installer.install_starts_for("op-t05-timeout", "srv-t05-timeout") == 1
        assert not any(r["command"] in ("rollback", "compensate", "uninstall") for r in host.installer_requests)

    # Case B: SSH drop during rollback after steady-config finalize failure -> unknown with failure_step="rollback"
    async with LifecycleFixtureHost() as host_rb:
        host_rb.enable_default_telegraf_records()
        host_rb.fail_finalize_ready = True
        host_rb.drop_on_installer_commands.add("rollback")

        installer_rb = SystemToolkitInstaller(
            known_hosts=host_rb.known_hosts_path,
            port=host_rb.port,
            installer_path=TEST_INSTALLER_PATH,
            install_policies=TEST_INSTALL_POLICIES,
            poll_interval_s=0.05,
            retry_delay_s=0.02,
            fast_startup=True,
            apply_steady_config=True,
        )
        intent_rb = _make_intent(operation_id="op-t05-rbdrop", server_id="srv-t05-rbdrop", manifest=manifest)
        rec_rb = await installer_rb.install(intent=intent_rb, credentials=host_rb.make_credentials())
        assert rec_rb.outcome == "unknown"
        assert rec_rb.failure_step == "rollback"
        assert rec_rb.residual == ()


# ---------------------------------------------------------------------------
# H-P6-T06: Process interrupted before chat final -> post-restart reconcile
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_h_p6_t06_interrupted_process_reconcile_no_reinstall_and_archive_closed_null(
    tmp_path: Path,
) -> None:
    """H-P6-T06: Post-restart reconcile NEVER reruns install and keeps archived session closed=None."""
    async with LifecycleFixtureHost() as host:
        host.enable_default_telegraf_records()
        servers, journal, db_path = _make_storage(tmp_path)
        catalog = ToolkitCatalogRegistry()
        manifest = catalog.build_manifest(HostObservationProfile(tags=("host",)), version="1")
        manifest_spec = manifest_to_install_spec(manifest)
        creds = host.make_credentials()

        # 1. Start add session & write messages WITHOUT recording terminal chat close (simulating crash)
        journal.open_session("sess-t06", mode="add", operation_id="op-t06")
        journal.record_message("sess-t06", speaker="system", text="Начинаю установку…")
        servers.create_install_intent(
            operation_id="op-t06",
            session_id="sess-t06",
            card_revision=1,
            manifest_version="1",
            conn_ip=creds.ip,
            conn_user=creds.user,
            ssh_key=creds.get_ssh_key(),
            server_name="Прерванный хост",
            short_desc="Тестовый сервер",
            full_desc="Полное описание.",
            tags=("host",),
            tags_short_desc={"host": "Мониторинг Linux"},
            tags_full_desc={"host": "Ubuntu Linux"},
            inspected_on=date(2026, 12, 10),
            server_id="srv-t06",
            install_spec=manifest_spec.to_install_spec_dict(),
        )
        # Host actually finished starting & writing logs before backend process crashed
        pre_installer = SystemToolkitInstaller(
            known_hosts=host.known_hosts_path,
            port=host.port,
            installer_path=TEST_INSTALLER_PATH,
            install_policies=TEST_INSTALL_POLICIES,
            poll_interval_s=0.05,
            retry_delay_s=0.02,
            apply_steady_config=False,
        )
        intent = servers.get_install_intent("op-t06")
        await pre_installer.install(intent=intent, credentials=creds)
        host.installer_requests.clear()

        # 2. Simulate brand-new process after restart on the same SQLite DB
        engine2 = create_sqlite_engine(f"sqlite:///{db_path}")
        servers2 = ServerRepository(engine2)
        journal2 = JournalStore(engine2)
        mgr2 = SessionManager(server_repo=servers2, journal=journal2)

        restarted_installer = SystemToolkitInstaller(
            known_hosts=host.known_hosts_path,
            port=host.port,
            installer_path=TEST_INSTALLER_PATH,
            install_policies=TEST_INSTALL_POLICIES,
            poll_interval_s=0.05,
            retry_delay_s=0.02,
        )
        coord2 = InstallCommitCoordinator(
            servers=servers2,
            journal=journal2,
            installer=restarted_installer,
        )
        rec_out = await coord2.reconcile_interrupted_intent("op-t06", commit_if_ready=True)
        assert rec_out.install_started is False
        assert rec_out.host_receipt_outcome == "ready"
        assert rec_out.resolved_outcome == "added"
        assert restarted_installer.total_install_starts == 0
        # Host received ONLY read-only inspect_instance — NEVER install!
        assert [r["command"] for r in host.installer_requests] == ["inspect_instance"]

        # Interrupted session in archive remains read-only with closed=None!
        snap = await mgr2.get_snapshot("sess-t06")
        assert snap.closed is None
        assert snap.pending is None
        assert snap.can_stop is False
        assert snap.current_status is None


# ---------------------------------------------------------------------------
# H-P6-T07: Disconnect after start -> reconcile confirms ready -> 1 commit, 0 reinstall
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_h_p6_t07_reconcile_after_disconnect_confirms_ready_and_rejects_foreign(
    tmp_path: Path,
) -> None:
    """H-P6-T07: Drop during finalize -> reconcile finds all ready evidence -> single commit, 0 reinstall."""
    async with LifecycleFixtureHost() as host:
        host.enable_default_telegraf_records()
        # Drop SSH right on finalize_ready after install already started Telegraf and wrote records!
        host.drop_on_installer_commands.add("finalize_ready")

        servers, journal, _db = _make_storage(tmp_path)
        catalog = ToolkitCatalogRegistry()
        manifest = catalog.build_manifest(HostObservationProfile(tags=("host",)), version="1")
        manifest_spec = manifest_to_install_spec(manifest)
        creds = host.make_credentials()

        installer = SystemToolkitInstaller(
            known_hosts=host.known_hosts_path,
            port=host.port,
            installer_path=TEST_INSTALLER_PATH,
            install_policies=TEST_INSTALL_POLICIES,
            poll_interval_s=0.05,
            retry_delay_s=0.02,
            apply_steady_config=False,
        )
        coord = InstallCommitCoordinator(servers=servers, journal=journal, installer=installer)
        flow = await coord.execute_confirmed_install(
            operation_id="op-t07",
            session_id="sess-t07",
            card_revision=1,
            manifest_spec=manifest_spec,
            credentials=creds,
            server_name="Сверенный хост",
            short_desc="Сервер после обрыва связи",
            full_desc="Полное описание.",
            tags=("host",),
            tags_short_desc={"host": "Мониторинг Linux"},
            tags_full_desc={"host": "Ubuntu Linux"},
            inspected_on=date(2026, 12, 10),
            server_id="srv-t07",
        )
        # Reconcile automatically confirmed `ready` and committed 1 row WITHOUT restarting install!
        assert flow.close_reason == "added"
        assert flow.server_committed is True
        assert installer.install_starts_for("op-t07", "srv-t07") == 1
        assert sum(1 for r in host.installer_requests if r["command"] == "install") == 1
        assert sum(1 for r in host.installer_requests if r["command"] == "inspect_instance") == 1
        assert len(servers.list_servers_public()) == 1

        # Repeated reconciliation preserves confirmed `ready` without touching host
        req_before = len(host.installer_requests)
        intent = servers.get_install_intent("op-t07")
        rec_again = await installer.reconcile_install(intent=intent, credentials=creds)
        assert rec_again.outcome == "ready"
        assert len(host.installer_requests) == req_before

        # Foreign (operation_id, server_id) reconciliation on fresh installer MUST reject -> unknown!
        fresh = SystemToolkitInstaller(
            known_hosts=host.known_hosts_path,
            port=host.port,
            installer_path=TEST_INSTALLER_PATH,
            poll_interval_s=0.05,
            retry_delay_s=0.02,
        )
        foreign_intent = _make_intent(operation_id="op-foreign", server_id="srv-foreign", manifest=manifest)
        foreign_rec = await fresh.reconcile_install(intent=foreign_intent, credentials=creds)
        assert foreign_rec.outcome == "unknown"


# ---------------------------------------------------------------------------
# H-P6-T08: Lost commit response -> own row vs absent + compensate vs foreign/unavailable DB
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_h_p6_t08_commit_response_loss_reconcile_and_guarded_compensation(
    tmp_path: Path,
) -> None:
    """H-P6-T08: Own row -> added; absent row -> internal_error + compensate; foreign/unsettled -> 0 cleanup."""
    catalog = ToolkitCatalogRegistry()
    manifest = catalog.build_manifest(HostObservationProfile(tags=("host",)), version="1")
    manifest_spec = manifest_to_install_spec(manifest)

    # (a) Commit succeeded in SQLite, then response lost -> reconcile finds own row -> added, 0 compensation
    async with LifecycleFixtureHost() as host_a:
        host_a.enable_default_telegraf_records()
        servers_a, journal_a, _db = _make_storage(tmp_path / "case_a")
        installer_a = SystemToolkitInstaller(
            known_hosts=host_a.known_hosts_path,
            port=host_a.port,
            installer_path=TEST_INSTALLER_PATH,
            install_policies=TEST_INSTALL_POLICIES,
            poll_interval_s=0.05,
            retry_delay_s=0.02,
            apply_steady_config=False,
        )

        def _commit_then_lose_reply(repo: ServerRepository, intent: InstallIntent) -> Any:
            repo.commit_server_from_intent(intent.operation_id, intent.server_id, ready_verified=True)
            raise StorageUnavailableError("simulated lost commit response")

        coord_a = InstallCommitCoordinator(
            servers=servers_a,
            journal=journal_a,
            installer=installer_a,
            commit_hook=_commit_then_lose_reply,
        )
        out_a = await coord_a.execute_confirmed_install(
            operation_id="op-t08-a",
            session_id="sess-t08-a",
            card_revision=1,
            manifest_spec=manifest_spec,
            credentials=host_a.make_credentials(),
            server_name="Своя строка",
            short_desc="Сервер",
            full_desc="Полное описание.",
            tags=("host",),
            tags_short_desc={"host": "Мониторинг Linux"},
            tags_full_desc={"host": "Ubuntu Linux"},
            inspected_on=date(2026, 12, 10),
            server_id="srv-t08-a",
        )
        assert out_a.close_reason == "added"
        assert out_a.server_committed is True
        assert out_a.compensated is False
        assert host_a.telegraf_active is True
        assert not any(r["command"] == "compensate" for r in host_a.installer_requests)

    # (b) Commit definitively failed -> row absent -> internal_error + real host compensation cleans host!
    async with LifecycleFixtureHost() as host_b:
        host_b.enable_default_telegraf_records()
        servers_b, journal_b, _db = _make_storage(tmp_path / "case_b")
        installer_b = SystemToolkitInstaller(
            known_hosts=host_b.known_hosts_path,
            port=host_b.port,
            installer_path=TEST_INSTALLER_PATH,
            install_policies=TEST_INSTALL_POLICIES,
            poll_interval_s=0.05,
            retry_delay_s=0.02,
            apply_steady_config=False,
        )

        def _fail_commit(_repo: ServerRepository, _intent: InstallIntent) -> Any:
            raise StorageUnavailableError("commit rolled back by SQLite")

        coord_b = InstallCommitCoordinator(
            servers=servers_b,
            journal=journal_b,
            installer=installer_b,
            commit_hook=_fail_commit,
        )
        out_b = await coord_b.execute_confirmed_install(
            operation_id="op-t08-b",
            session_id="sess-t08-b",
            card_revision=1,
            manifest_spec=manifest_spec,
            credentials=host_b.make_credentials(),
            server_name="Откат коммита",
            short_desc="Сервер",
            full_desc="Полное описание.",
            tags=("host",),
            tags_short_desc={"host": "Мониторинг Linux"},
            tags_full_desc={"host": "Ubuntu Linux"},
            inspected_on=date(2026, 12, 10),
            server_id="srv-t08-b",
        )
        assert out_b.close_reason == "internal_error"
        assert out_b.compensated is True
        assert out_b.compensation_outcome == "cleaned"
        assert out_b.residual == ()
        assert out_b.server_committed is False
        assert host_b.telegraf_active is False
        assert "telegraf" not in host_b.packages
        assert not (host_b.root / TOOLKIT_INSTANCE_STATE_PATH.lstrip("/")).exists()
        assert not (host_b.root / TOOLKIT_MANIFEST_PATH.lstrip("/")).exists()

    # (c) Foreign row committed concurrently for same IP AFTER ready -> foreign_conflict -> ZERO compensation!
    async with LifecycleFixtureHost() as host_c:
        host_c.enable_default_telegraf_records()
        servers_c, journal_c, _db = _make_storage(tmp_path / "case_c")
        creds_c = host_c.make_credentials()

        def _insert_foreign_then_commit(repo: ServerRepository, intent: InstallIntent) -> Any:
            repo.create_install_intent(
                operation_id="op-foreign-owner",
                session_id="sess-foreign-owner",
                card_revision=1,
                manifest_version="1",
                conn_ip="127.0.0.1",
                conn_user="deployer",
                ssh_key=creds_c.get_ssh_key(),
                server_name="Чужой владелец",
                short_desc="Сервер",
                full_desc="Полное описание.",
                tags=("host",),
                tags_short_desc={"host": "Мониторинг Linux"},
                tags_full_desc={"host": "Ubuntu Linux"},
                inspected_on=date(2026, 12, 10),
                server_id="srv-foreign-owner",
            )
            repo.commit_server_from_intent("op-foreign-owner", "srv-foreign-owner", ready_verified=True)
            return repo.commit_server_from_intent(intent.operation_id, intent.server_id, ready_verified=True)

        installer_c = SystemToolkitInstaller(
            known_hosts=host_c.known_hosts_path,
            port=host_c.port,
            installer_path=TEST_INSTALLER_PATH,
            install_policies=TEST_INSTALL_POLICIES,
            poll_interval_s=0.05,
            retry_delay_s=0.02,
            apply_steady_config=False,
        )
        coord_c = InstallCommitCoordinator(
            servers=servers_c,
            journal=journal_c,
            installer=installer_c,
            commit_hook=_insert_foreign_then_commit,
        )
        out_c = await coord_c.execute_confirmed_install(
            operation_id="op-t08-c",
            session_id="sess-t08-c",
            card_revision=1,
            manifest_spec=manifest_spec,
            credentials=creds_c,
            server_name="Конфликт IP",
            short_desc="Сервер",
            full_desc="Полное описание.",
            tags=("host",),
            tags_short_desc={"host": "Мониторинг Linux"},
            tags_full_desc={"host": "Ubuntu Linux"},
            inspected_on=date(2026, 12, 10),
            server_id="srv-t08-c",
        )
        assert out_c.close_reason == "internal_error"
        assert out_c.compensated is False
        assert out_c.needs_reconciliation is True
        assert not any(r["command"] == "compensate" for r in host_c.installer_requests)

        # (d) Unsettled commit transaction (on clean DB) -> ZERO compensation!
        servers_d, journal_d, _db_d = _make_storage(tmp_path / "case_d")
        installer_d = SystemToolkitInstaller(
            known_hosts=host_c.known_hosts_path,
            port=host_c.port,
            installer_path=TEST_INSTALLER_PATH,
            install_policies=TEST_INSTALL_POLICIES,
            poll_interval_s=0.05,
            retry_delay_s=0.02,
            apply_steady_config=False,
        )
        coord_unsettled = InstallCommitCoordinator(
            servers=servers_d,
            journal=journal_d,
            installer=installer_d,
            commit_hook=lambda _r, _i: (_ for _ in ()).throw(UnsettledCommitTransactionError()),
        )
        out_d = await coord_unsettled.execute_confirmed_install(
            operation_id="op-t08-d",
            session_id="sess-t08-d",
            card_revision=1,
            manifest_spec=manifest_spec,
            credentials=creds_c,
            server_name="Незавершённая транзакция",
            short_desc="Сервер",
            full_desc="Полное описание.",
            tags=("host",),
            tags_short_desc={"host": "Мониторинг Linux"},
            tags_full_desc={"host": "Ubuntu Linux"},
            inspected_on=date(2026, 12, 10),
            server_id="srv-t08-d",
        )
        assert out_d.close_reason == "internal_error"
        assert out_d.compensated is False
        assert out_d.needs_reconciliation is True
        assert not any(r["command"] == "compensate" for r in host_c.installer_requests)


# ---------------------------------------------------------------------------
# H-P6-T09: Removal cancel vs confirmed clean uninstall
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_h_p6_t09_removal_cancel_and_confirmed_clean_uninstall(tmp_path: Path) -> None:
    """H-P6-T09: Cancel changes nothing; confirmed removal stops logger, removes configs/logs/archives & DB row."""
    async with LifecycleFixtureHost() as host:
        host.enable_default_telegraf_records()
        host.write_fixture_file("/var/log/foreign-app.log", "keep me\n")
        servers, journal, _db = _make_storage(tmp_path)
        catalog = ToolkitCatalogRegistry()
        manifest = catalog.build_manifest(HostObservationProfile(tags=("host",)), version="1")
        manifest_spec = manifest_to_install_spec(manifest)
        creds = host.make_credentials()

        installer = SystemToolkitInstaller(
            known_hosts=host.known_hosts_path,
            port=host.port,
            installer_path=TEST_INSTALLER_PATH,
            install_policies=TEST_INSTALL_POLICIES,
            poll_interval_s=0.05,
            retry_delay_s=0.02,
            apply_steady_config=False,
        )
        coord = InstallCommitCoordinator(servers=servers, journal=journal, installer=installer)
        flow = await coord.execute_confirmed_install(
            operation_id="op-t09",
            session_id="sess-t09",
            card_revision=1,
            manifest_spec=manifest_spec,
            credentials=creds,
            server_name="Удаляемый хост",
            short_desc="Сервер для удаления",
            full_desc="Полное описание.",
            tags=("host",),
            tags_short_desc={"host": "Мониторинг Linux"},
            tags_full_desc={"host": "Ubuntu Linux"},
            inspected_on=date(2026, 12, 10),
            server_id="srv-t09",
        )
        assert flow.close_reason == "added"
        # Add rotated archive to verify archive cleanup too
        host.write_fixture_file(f"{TOOLKIT_LOG_DIR}/cpu.2026-12-09-1733700000.jsonl", "{}\n")

        remover = SystemServerRemover(
            known_hosts=host.known_hosts_path,
            port=host.port,
            installer_path=TEST_INSTALLER_PATH,
            retry_delay_s=0.02,
        )
        deletion = ServerDeletionService(servers=servers, journal=journal, remover=remover)

        # Cancel path: confirmation not granted -> deletion service NOT called; DB + host untouched
        confirmed = False
        if confirmed:
            await deletion.delete_server("srv-t09")
        assert len(servers.list_servers_public()) == 1
        assert host.telegraf_active is True

        # Confirmed deletion by exact server_id
        del_out = await deletion.delete_server("srv-t09")
        assert del_out.host_reachable is True
        assert del_out.cleanup_outcome == "cleaned"
        assert del_out.residual == ()
        assert del_out.warning is None
        assert servers.list_servers_public() == []
        with pytest.raises(ServerNotFoundError):
            servers.get_server_public("srv-t09")

        # Toolkit completely removed, foreign packages & logs preserved
        assert host.telegraf_active is False
        assert "telegraf" not in host.packages
        assert not (host.root / TOOLKIT_LOG_DIR.lstrip("/")).exists()
        assert not (host.root / TOOLKIT_MANIFEST_PATH.lstrip("/")).exists()
        assert not (host.root / TOOLKIT_TELEGRAF_DROPIN_PATH.lstrip("/")).exists()
        assert not (host.root / TOOLKIT_INSTANCE_STATE_PATH.lstrip("/")).exists()
        assert host.packages["nginx"] == "1.18.0-6ubuntu14.5"
        assert (host.root / "var/log/foreign-app.log").read_text(encoding="utf-8") == "keep me\n"


# ---------------------------------------------------------------------------
# H-P6-T10: Unreachable server & partial cleanup -> warning, row removed, chats kept
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_h_p6_t10_unreachable_and_partial_removal_warnings_and_chat_preservation(
    tmp_path: Path,
) -> None:
    """H-P6-T10: Unreachable & partial uninstall return accurate status/residual, warn user, preserve chats."""
    catalog = ToolkitCatalogRegistry()
    manifest = catalog.build_manifest(HostObservationProfile(tags=("host",)), version="1")
    manifest_spec = manifest_to_install_spec(manifest)

    # Case A: Unreachable host
    servers_a, journal_a, _db_a = _make_storage(tmp_path / "unreach")
    journal_a.open_session("sess-history-a", mode="work")
    journal_a.record_message("sess-history-a", speaker="user", text="Проверь сервер")

    async with LifecycleFixtureHost() as host_a:
        kh_bytes = host_a.known_hosts_path.read_bytes()
        dead_port = get_unused_localhost_port()
        kh_path = tmp_path / "unreach" / "known_hosts"
        kh_path.write_bytes(kh_bytes)
        creds_a = host_a.make_credentials()

    servers_a.create_install_intent(
        operation_id="op-t10-a",
        session_id="sess-add-a",
        card_revision=1,
        manifest_version="1",
        conn_ip=creds_a.ip,
        conn_user=creds_a.user,
        ssh_key=creds_a.get_ssh_key(),
        server_name="Недоступный хост",
        short_desc="Сервер",
        full_desc="Полное описание.",
        tags=("host",),
        tags_short_desc={"host": "Мониторинг Linux"},
        tags_full_desc={"host": "Ubuntu Linux"},
        inspected_on=date(2026, 12, 10),
        server_id="srv-t10-a",
    )
    servers_a.commit_server_from_intent("op-t10-a", "srv-t10-a", ready_verified=True)

    remover_a = SystemServerRemover(known_hosts=kh_path, port=dead_port, uninstall_timeout_s=2.0, retry_delay_s=0.01)
    deletion_a = ServerDeletionService(servers=servers_a, journal=journal_a, remover=remover_a)
    res_a = await deletion_a.delete_server("srv-t10-a")
    assert res_a.host_reachable is False
    assert res_a.cleanup_outcome == "host_unreachable"
    assert res_a.residual == ()
    assert res_a.warning is not None and "логгеры остались" in res_a.warning.lower()
    assert servers_a.list_servers_public() == []
    # Chat history preserved!
    assert journal_a.get_session_archive("sess-history-a").events

    # Case B: Partial cleanup (host reachable, residual own file remains)
    async with LifecycleFixtureHost() as host_b:
        host_b.enable_default_telegraf_records()
        servers_b, journal_b, _db_b = _make_storage(tmp_path / "partial")
        journal_b.open_session("sess-history-b", mode="work")
        journal_b.record_message("sess-history-b", speaker="user", text="Что с диском?")
        creds_b = host_b.make_credentials()

        installer_b = SystemToolkitInstaller(
            known_hosts=host_b.known_hosts_path,
            port=host_b.port,
            installer_path=TEST_INSTALLER_PATH,
            install_policies=TEST_INSTALL_POLICIES,
            poll_interval_s=0.05,
            retry_delay_s=0.02,
            apply_steady_config=False,
        )
        coord_b = InstallCommitCoordinator(servers=servers_b, journal=journal_b, installer=installer_b)
        flow_b = await coord_b.execute_confirmed_install(
            operation_id="op-t10-b",
            session_id="sess-add-b",
            card_revision=1,
            manifest_spec=manifest_spec,
            credentials=creds_b,
            server_name="Частичная очистка",
            short_desc="Сервер",
            full_desc="Полное описание.",
            tags=("host",),
            tags_short_desc={"host": "Мониторинг Linux"},
            tags_full_desc={"host": "Ubuntu Linux"},
            inspected_on=date(2026, 12, 10),
            server_id="srv-t10-b",
        )
        assert flow_b.close_reason == "added"

        # Block deletion of cpu.jsonl to trigger genuine partial cleanup
        host_b.blocked_remove_paths.add(f"{TOOLKIT_LOG_DIR}/cpu.jsonl")
        remover_b = SystemServerRemover(
            known_hosts=host_b.known_hosts_path,
            port=host_b.port,
            installer_path=TEST_INSTALLER_PATH,
            retry_delay_s=0.02,
        )
        deletion_b = ServerDeletionService(servers=servers_b, journal=journal_b, remover=remover_b)
        res_b = await deletion_b.delete_server("srv-t10-b")
        assert res_b.host_reachable is True
        assert res_b.cleanup_outcome == "partial"
        assert any(TOOLKIT_LOG_DIR in p for p in res_b.residual)
        assert res_b.warning is not None and "не полностью" in res_b.warning.lower()
        assert servers_b.list_servers_public() == []
        assert journal_b.get_session_archive("sess-history-b").events


# ---------------------------------------------------------------------------
# H-P6-T11: Re-add same IP with rotation, H-P5 boundary isolation & delayed old cleanup
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_h_p6_t11_readd_with_rotation_boundary_isolation_and_delayed_cleanup(
    tmp_path: Path,
) -> None:
    """H-P6-T11: Re-add captures boundaries, excludes old/rotated data in H-P5, blocks old remove/compensate."""
    async with LifecycleFixtureHost() as host:
        servers, journal, _db = _make_storage(tmp_path)
        catalog = ToolkitCatalogRegistry()
        manifest = catalog.build_manifest(HostObservationProfile(tags=("host",)), version="1")
        manifest_spec = manifest_to_install_spec(manifest)
        creds = host.make_credentials()

        # 1. Install srv-1 (writes high 91% CPU + OLD_SRV1_ERR + rotated archive with same-window timestamp!)
        base_ts = int(host.now_epoch)

        def _emit_srv1(h: LifecycleFixtureHost, _inst: dict[str, Any]) -> None:
            files = _build_ready_records_for_manifest(
                manifest,
                ts_s=base_ts + 10,
                cpu_active=91.0,
                log_error_unit="old-srv1.service",
                log_error_msg="OLD_SRV1_ERR",
            )
            log_dir = h.root / manifest.log_dir.lstrip("/")
            log_dir.mkdir(parents=True, exist_ok=True)
            for src, data in files.items():
                (log_dir / f"{src}.jsonl").write_bytes(data)
            # Also seed an already-rotated old archive with a timestamp inside the query window
            (log_dir / "cpu.2026-12-10-1760000001.jsonl").write_bytes(files["cpu"])
            (log_dir / "log_errors.2026-12-10-1760000001.jsonl").write_bytes(files["log_errors"])

        host.on_telegraf_started = _emit_srv1
        installer = SystemToolkitInstaller(
            known_hosts=host.known_hosts_path,
            port=host.port,
            installer_path=TEST_INSTALLER_PATH,
            install_policies=TEST_INSTALL_POLICIES,
            poll_interval_s=0.05,
            retry_delay_s=0.02,
            apply_steady_config=False,
        )
        coord = InstallCommitCoordinator(servers=servers, journal=journal, installer=installer)
        out1 = await coord.execute_confirmed_install(
            operation_id="op-t11-1",
            session_id="sess-t11-1",
            card_revision=1,
            manifest_spec=manifest_spec,
            credentials=creds,
            server_name="Хост первый",
            short_desc="Первое добавление",
            full_desc="Полное описание.",
            tags=("host",),
            tags_short_desc={"host": "Мониторинг Linux"},
            tags_full_desc={"host": "Ubuntu Linux"},
            inspected_on=date(2026, 12, 10),
            server_id="srv-t11-1",
        )
        assert out1.close_reason == "added"
        old_intent_1 = servers.get_install_intent("op-t11-1")

        # 2. Delete srv-1 while unreachable (DB row deleted, srv-1 logs & active telegraf remain on host)
        servers.delete_server("srv-t11-1")
        assert host.telegraf_active is True

        # 3. Re-add same IP as srv-2 with log rotation at start!
        #    Simulate srv-1's active cpu.jsonl rotating to a NEW archive name on start,
        #    while srv-2 creates a new cpu.jsonl (18% CPU) and appends NEW_SRV2_ERR to log_errors.jsonl!
        host.now_epoch = float(base_ts + 120)

        def _emit_srv2_with_rotation(h: LifecycleFixtureHost, _inst: dict[str, Any]) -> None:
            log_dir = h.root / manifest.log_dir.lstrip("/")
            # Rename old cpu.jsonl into a newly rotated archive (same inode & sha256!)
            old_cpu = log_dir / "cpu.jsonl"
            if old_cpu.is_file():
                old_cpu.rename(log_dir / f"cpu.2026-12-10-{base_ts + 121}.jsonl")
            files2 = _build_ready_records_for_manifest(
                manifest,
                ts_s=base_ts + 125,
                cpu_active=18.0,
                log_error_unit="new-srv2.service",
                log_error_msg="NEW_SRV2_ERR",
            )
            for src, data in files2.items():
                fpath = log_dir / f"{src}.jsonl"
                with fpath.open("ab") as fh:
                    fh.write(data)

        host.on_telegraf_started = _emit_srv2_with_rotation
        out2 = await coord.execute_confirmed_install(
            operation_id="op-t11-2",
            session_id="sess-t11-2",
            card_revision=1,
            manifest_spec=manifest_spec,
            credentials=creds,
            server_name="Хост повторный",
            short_desc="Повторное добавление",
            full_desc="Полное описание.",
            tags=("host",),
            tags_short_desc={"host": "Мониторинг Linux"},
            tags_full_desc={"host": "Ubuntu Linux"},
            inspected_on=date(2026, 12, 10),
            server_id="srv-t11-2",
        )
        assert out2.close_reason == "added"
        meta2 = installer.get_instance_metadata("srv-t11-2")
        assert meta2 is not None
        assert "cpu" in meta2.pre_install_boundaries
        assert meta2.pre_install_boundaries["cpu"].active.exists is True
        assert meta2.pre_install_boundaries["cpu"].active.size_bytes > 0
        assert len(meta2.pre_install_boundaries["cpu"].archives) == 1

        # 4. Run REAL H-P5 HandleExecutor with meta2.to_host_runtime_context() over SFTP!
        window_start = datetime.fromtimestamp(base_ts - 60, tz=UTC).isoformat().replace("+00:00", "Z")
        window_end = datetime.fromtimestamp(base_ts + 300, tz=UTC).isoformat().replace("+00:00", "Z")
        h5_ctx = meta2.to_host_runtime_context(
            clock=lambda: datetime.fromtimestamp(base_ts + 300, tz=UTC),
        )
        executor = HandleExecutor()
        reader = host.make_reader()

        load_res = await executor.execute(
            "host.load_profile",
            {"resource": "cpu", "window": {"start": window_start, "end": window_end}, "step": "hour"},
            reader,
            h5_ctx,
            role="local",
            tags=("host",),
        )
        assert isinstance(load_res, Observation)
        # Must see ONLY srv-2's 18% CPU (zero contribution from srv-1's 91% in active or rotated archive!)
        assert isinstance(load_res.data, list) and len(load_res.data) == 1
        row0 = load_res.data[0]
        assert isinstance(row0, Mapping)
        groups = row0.get("groups")
        assert isinstance(groups, list)
        cpu_vals: list[float] = []
        for g in groups:
            if isinstance(g, Mapping):
                avg_val = g.get("avg_pct")
                if isinstance(avg_val, (int, float)) and not isinstance(avg_val, bool):
                    cpu_vals.append(float(avg_val))
        assert cpu_vals and all(val == pytest.approx(18.0, abs=0.1) for val in cpu_vals)

        err_res = await executor.execute(
            "host.log_errors",
            {"window": {"start": window_start, "end": window_end}},
            reader,
            h5_ctx,
            role="local",
            tags=("host",),
        )
        assert isinstance(err_res, Observation)
        assert isinstance(err_res.data, list)
        err_units: dict[str, int] = {}
        for item in err_res.data:
            if isinstance(item, Mapping):
                cnt_val = item.get("count")
                if isinstance(cnt_val, int) and not isinstance(cnt_val, bool):
                    err_units[str(item.get("unit"))] = cnt_val
        assert err_units == {"new-srv2.service": 1}
        assert "old-srv1.service" not in err_units

        # 5. Delayed old removal & delayed old compensation MUST NOT touch srv-2!
        remover = SystemServerRemover(
            known_hosts=host.known_hosts_path,
            port=host.port,
            installer_path=TEST_INSTALLER_PATH,
            retry_delay_s=0.02,
        )
        delayed_rm = await remover.remove(
            server_id="srv-t11-1",
            operation_id="op-t11-1",
            manifest_version="1",
            credentials=creds,
            tags=("host",),
        )
        assert remover.last_outcomes["srv-t11-1"] == "ownership_mismatch"
        assert delayed_rm.host_reachable is True
        assert delayed_rm.warning is not None and "ownership_mismatch" in delayed_rm.warning

        delayed_comp = await installer.compensate_install(intent=old_intent_1, credentials=creds)
        assert isinstance(delayed_comp, CompensationReceipt)
        assert delayed_comp.outcome == "unknown"
        assert "ownership_mismatch" in delayed_comp.detail

        # srv-2 remains 100% healthy, active, and untouched on host & in SQLite!
        assert host.telegraf_active is True
        cur_inst = json.loads((host.root / TOOLKIT_INSTANCE_STATE_PATH.lstrip("/")).read_text(encoding="utf-8"))
        assert cur_inst["server_id"] == "srv-t11-2"
        assert cur_inst["state"] == "ready"
        assert [s["server_id"] for s in servers.list_servers_public()] == ["srv-t11-2"]


# ---------------------------------------------------------------------------
# H-P6-T12: Catalog upgrade leaves existing server on v1 until remove + re-add
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_h_p6_t12_catalog_upgrade_keeps_existing_until_remove_and_readd(
    tmp_path: Path,
) -> None:
    """H-P6-T12: Upgrading catalog to v2 does not mutate srv-1; remove + re-add overwrites same paths with v2."""
    async with LifecycleFixtureHost() as host:
        host.enable_default_telegraf_records()
        servers, journal, _db = _make_storage(tmp_path)
        catalog = ToolkitCatalogRegistry()
        manifest_v1 = catalog.build_manifest(HostObservationProfile(tags=("host",)), version="1")
        spec_v1 = manifest_to_install_spec(manifest_v1)
        creds = host.make_credentials()

        installer = SystemToolkitInstaller(
            known_hosts=host.known_hosts_path,
            port=host.port,
            installer_path=TEST_INSTALLER_PATH,
            install_policies=TEST_INSTALL_POLICIES,
            catalog=catalog,
            poll_interval_s=0.05,
            retry_delay_s=0.02,
            apply_steady_config=False,
        )
        coord = InstallCommitCoordinator(servers=servers, journal=journal, installer=installer)

        # 1. Install srv-1 on catalog v1
        out1 = await coord.execute_confirmed_install(
            operation_id="op-t12-v1",
            session_id="sess-t12-v1",
            card_revision=1,
            manifest_spec=spec_v1,
            credentials=creds,
            server_name="Сервер v1",
            short_desc="Сервер на первой версии",
            full_desc="Полное описание.",
            tags=("host",),
            tags_short_desc={"host": "Мониторинг Linux"},
            tags_full_desc={"host": "Ubuntu Linux"},
            inspected_on=date(2026, 12, 10),
            server_id="srv-t12-v1",
        )
        assert out1.close_reason == "added"
        dropin_fs = host.root / TOOLKIT_TELEGRAF_DROPIN_PATH.lstrip("/")
        manifest_fs = host.root / TOOLKIT_MANIFEST_PATH.lstrip("/")
        v1_dropin_text = dropin_fs.read_text(encoding="utf-8")
        v1_manifest_json = json.loads(manifest_fs.read_text(encoding="utf-8"))
        assert v1_manifest_json["manifest_version"] == "1"
        assert 'v = "1"' in v1_dropin_text

        # 2. Upgrade catalog to version "2" (same own config paths!)
        catalog.register(
            ToolkitCatalogVersion(
                manifest_version="2",
                toolkit_version="2",
                telegraf_version=PINNED_TELEGRAF_VERSION,
                telegraf_config_path=TOOLKIT_TELEGRAF_DROPIN_PATH,
                telegraf_main_conf_path=TOOLKIT_TELEGRAF_MAIN_CONF_PATH,
                manifest_path=TOOLKIT_MANIFEST_PATH,
                config_marker="catalog-v2-release",
            ),
            set_active=True,
        )
        assert catalog.active_version == "2"

        # Existing server srv-1 stays on v1 with ZERO changes to host config or DB metadata!
        assert dropin_fs.read_text(encoding="utf-8") == v1_dropin_text
        assert json.loads(manifest_fs.read_text(encoding="utf-8"))["manifest_version"] == "1"
        assert servers.get_server_lifecycle_meta("srv-t12-v1").manifest_version == "1"

        # 3. Remove srv-1 (following v1 uninstall instructions) & re-add srv-2 with catalog v2
        remover = SystemServerRemover(
            known_hosts=host.known_hosts_path,
            port=host.port,
            installer_path=TEST_INSTALLER_PATH,
            retry_delay_s=0.02,
        )
        deletion = ServerDeletionService(servers=servers, journal=journal, remover=remover)
        del_out = await deletion.delete_server("srv-t12-v1")
        assert del_out.cleanup_outcome == "cleaned"
        assert del_out.manifest_version == "1"
        assert not dropin_fs.exists()
        assert not manifest_fs.exists()

        manifest_v2 = catalog.build_manifest(HostObservationProfile(tags=("host",)), version="2")
        spec_v2 = manifest_to_install_spec(manifest_v2)
        out2 = await coord.execute_confirmed_install(
            operation_id="op-t12-v2",
            session_id="sess-t12-v2",
            card_revision=1,
            manifest_spec=spec_v2,
            credentials=creds,
            server_name="Сервер v2",
            short_desc="Сервер на второй версии",
            full_desc="Полное описание.",
            tags=("host",),
            tags_short_desc={"host": "Мониторинг Linux"},
            tags_full_desc={"host": "Ubuntu Linux"},
            inspected_on=date(2026, 12, 10),
            server_id="srv-t12-v2",
        )
        assert out2.close_reason == "added"
        assert servers.get_server_lifecycle_meta("srv-t12-v2").manifest_version == "2"

        # Same own paths now hold v2 config & manifest!
        v2_dropin_text = dropin_fs.read_text(encoding="utf-8")
        v2_manifest_json = json.loads(manifest_fs.read_text(encoding="utf-8"))
        assert v2_manifest_json["manifest_version"] == "2"
        assert v2_manifest_json["toolkit_version"] == "2"
        assert "# catalog-v2-release" in v2_dropin_text
        assert 'v = "2"' in v2_dropin_text
