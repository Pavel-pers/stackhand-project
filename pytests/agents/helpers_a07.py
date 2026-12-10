"""Shared real-stack acceptance helpers for Phase A-07 (A17, A18, H-P5, H-P6, U-P6).

Strictly offline & in-process:
- Uses embedded local AsyncSSH/SFTP ``FixtureHost`` (127.0.0.1:0) running the REAL
  ``stackhand.handles.execute_installer_request`` against a sandboxed filesystem root —
  ZERO remote SSH connections, NEVER touches any VPS!
- Uses REAL ``H-P5`` ``HandleExecutor()`` (``type_a_handler=None``, 0 Type-A stubs!) over
  real H07 JSONL files on ``FixtureHost``.
- Uses REAL ``H-P6`` ``SystemToolkitInstaller``, ``SystemServerRemover``, and
  ``ToolkitInstanceMetadata.to_host_runtime_context()``.
- Uses REAL ``U-P5`` / ``U-P6`` ``ServerRepository``, ``JournalStore``, ``SessionManager``,
  ``ServerDeletionService``, and ``H04PreflightChecker``.
- Uses REAL ``I06`` ``ScriptedAttemptClient`` with strict ``.assert_complete()``.
"""

from __future__ import annotations

import hashlib
import json
import os
import shlex
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import asyncssh
from pydantic import SecretStr

from pytests.handles._ssh_fixture import FixtureHost
from stackhand.app.servers import InstallIntent, TransportCredentials
from stackhand.handles import (
    INFLUXDATA_GPG_FINGERPRINT,
    PINNED_TELEGRAF_VERSION,
    TOOLKIT_MANIFEST_PATH,
    CmdResult,
    Connection,
    HostObservationProfile,
    InstallerRuntime,
    InstallPolicy,
    ProfileInstallPolicies,
    SystemServerRemover,
    SystemToolkitInstaller,
    ToolkitCatalogRegistry,
    ToolkitManifest,
    execute_installer_request,
)
from stackhand.inference import (
    QWEN38_27B_PROFILE,
    ScriptedAttemptClient,
    ScriptedProvenance,
    ScriptedStepInput,
)

MSK = timezone(timedelta(hours=3))
A07_INSTALLER_PATH = "/usr/local/libexec/stackhand-installer"
A07_INSTALL_POLICIES = ProfileInstallPolicies(
    host=InstallPolicy(steps=((A07_INSTALLER_PATH,),), run_as="root"),
    web=InstallPolicy(steps=((A07_INSTALLER_PATH,),), run_as="root"),
    docker=InstallPolicy(steps=((A07_INSTALLER_PATH,),), run_as="root"),
)


def make_a07_i06_client(
    steps: Sequence[ScriptedStepInput],
    *,
    fixture_ref: str = "a07-acceptance",
    seed: int = 42,
) -> ScriptedAttemptClient:
    """Create a strict I06 ``ScriptedAttemptClient`` pinned to Qwen3.8-27B config."""
    return ScriptedAttemptClient(
        steps,
        config=QWEN38_27B_PROFILE.to_model_config(seed=seed),
        provenance=ScriptedProvenance(
            leaf_version="0.5",
            fixture_ref=fixture_ref,
        ),
    )


def jsonl_bytes(*records: Mapping[str, Any]) -> bytes:
    """Encode JSONL H07 observation records into UTF-8 bytes."""
    return "".join(
        json.dumps(dict(rec), ensure_ascii=False, separators=(",", ":")) + "\n"
        for rec in records
    ).encode("utf-8")


def build_cpu_history_jsonl(
    *,
    start: datetime,
    end: datetime,
    step_s: int = 300,
    baseline_pct: float = 22.0,
    peaks: Sequence[tuple[datetime, float]] = (),
    toolkit_version: str = "1",
) -> bytes:
    """Build real H07 ``cpu.jsonl`` periodic observations covering ``[start, end)`` with exact peaks."""
    start_s = int(start.astimezone(UTC).timestamp())
    end_s = int(end.astimezone(UTC).timestamp())
    peak_map: dict[int, float] = {}
    for peak_dt, pct in peaks:
        pts = int(peak_dt.astimezone(UTC).timestamp())
        # Snap to nearest step inside [start_s, end_s)
        snapped = start_s + ((pts - start_s) // step_s) * step_s
        if start_s <= snapped < end_s:
            peak_map[snapped] = max(peak_map.get(snapped, baseline_pct), float(pct))

    records: list[dict[str, Any]] = []
    ts = start_s
    while ts < end_s:
        val = peak_map.get(ts, baseline_pct)
        records.append(
            {
                "name": "cpu",
                "tags": {
                    "cpu": "cpu-total",
                    "kind": "metric",
                    "src": "cpu",
                    "v": toolkit_version,
                },
                "fields": {
                    "usage_active": val,
                    "usage_idle": round(100.0 - val, 2),
                    "usage_user": round(val * 0.7, 2),
                    "usage_system": round(val * 0.3, 2),
                },
                "timestamp": ts,
            }
        )
        ts += step_s
    return jsonl_bytes(*records)


def build_backup_files_snapshot_jsonl(
    *,
    directory: str,
    snapshot_at: datetime,
    files: Sequence[Mapping[str, Any]],
    toolkit_version: str = "1",
) -> bytes:
    """Build a real H07 ``backup_files.jsonl`` snapshot readable by H-P5 & H-P6 readiness checks."""
    snap_s = int(snapshot_at.astimezone(UTC).timestamp())
    norm_files: list[dict[str, Any]] = []
    for item in files:
        mtime_raw = item["mtime"]
        mtime_s = (
            int(mtime_raw.astimezone(UTC).timestamp())
            if isinstance(mtime_raw, datetime)
            else int(mtime_raw)
        )
        name = str(item["name"])
        norm_files.append(
            {
                "name": name,
                "path": str(item.get("path") or f"{directory.rstrip('/')}/{name}"),
                "size_bytes": int(item.get("size_bytes", 134_217_728)),
                "mtime": mtime_s,
            }
        )
    return jsonl_bytes(
        {
            "name": "backup_files",
            "tags": {
                "kind": "snapshot",
                "src": "backup_files",
                "target": directory,
                "path": directory,
                "v": toolkit_version,
            },
            "fields": {
                "status": "ok",
                "file_count": len(norm_files),
                "files_json": json.dumps(norm_files, ensure_ascii=False),
            },
            "timestamp": snap_s,
        }
    )


def build_ready_records_for_manifest(
    manifest: ToolkitManifest,
    *,
    ts_s: int,
    cpu_active: float = 24.0,
    backup_files_by_dir: Mapping[str, Sequence[Mapping[str, Any]]] | None = None,
    backup_snapshot_at: datetime | None = None,
) -> dict[str, bytes]:
    """Emit valid H07 Telegraf JSONL first records for every active source in ``manifest``."""
    v = manifest.toolkit_version
    out: dict[str, list[bytes]] = {src: [] for src in manifest.active_sources}

    if "cpu" in out:
        out["cpu"].append(
            jsonl_bytes(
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
            jsonl_bytes(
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
            jsonl_bytes(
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
            jsonl_bytes(
                {
                    "name": "procstat",
                    "tags": {"process_name": "postgres", "kind": "metric", "src": "process", "v": v},
                    "fields": {
                        "pid": 2010,
                        "created_at": ts_s - 600,
                        "cpu_usage": 4.2,
                        "memory_rss": 134_217_728,
                        "disk_read_bytes": 2048,
                        "disk_write_bytes": 4096,
                    },
                    "timestamp": ts_s,
                }
            )
        )
    if "volumes" in out:
        out["volumes"].append(
            jsonl_bytes(
                {
                    "name": "disk",
                    "tags": {"device": "vda1", "path": "/", "kind": "metric", "src": "volumes", "v": v},
                    "fields": {
                        "total": 80_000_000_000,
                        "used": 20_000_000_000,
                        "free": 60_000_000_000,
                        "used_percent": 25.0,
                    },
                    "timestamp": ts_s,
                }
            )
        )
    if "dirs" in out:
        out["dirs"].append(
            jsonl_bytes(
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
            jsonl_bytes(
                {
                    "name": "jobs",
                    "tags": {"kind": "snapshot", "src": "jobs", "v": v},
                    "fields": {"jobs_count": 0, "jobs_json": "[]", "snapshot_complete": True},
                    "timestamp": ts_s,
                }
            )
        )
    if "backup_files" in out:
        snap_dt = (
            backup_snapshot_at
            if backup_snapshot_at is not None
            else datetime.fromtimestamp(ts_s, tz=UTC)
        )
        for entry in manifest.entries_for_src("backup_files"):
            assert entry.target is not None
            dir_files = (
                backup_files_by_dir.get(entry.target, ())
                if backup_files_by_dir is not None
                else ()
            )
            out["backup_files"].append(
                build_backup_files_snapshot_jsonl(
                    directory=entry.target,
                    snapshot_at=snap_dt,
                    files=dir_files,
                    toolkit_version=v,
                )
            )
    for ev_src in ("services", "auth", "log_errors", "job_runs"):
        if ev_src in out:
            out[ev_src].append(
                jsonl_bytes(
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
            assert entry.site is not None and entry.target is not None
            out["web_probe"].append(
                jsonl_bytes(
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
        for idx, entry in enumerate(manifest.entries_for_src("web_errors")):
            out["web_errors"].append(
                jsonl_bytes(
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
            jsonl_bytes(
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
            jsonl_bytes(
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


@dataclass(frozen=True)
class HostInventorySnapshot:
    """Exact pre/post inventory of sandboxed ``AcceptanceLifecycleHost`` for zero-residual audits."""

    files: dict[str, str]
    dirs: frozenset[str]
    packages: dict[str, str]
    users: frozenset[str]
    groups: dict[str, frozenset[str]]
    telegraf_active: bool
    telegraf_enabled: bool


class AcceptanceLifecycleHost(FixtureHost):
    """In-process AsyncSSH + SFTP host executing the REAL ``H-P6`` ``installer_script`` against ``root``."""

    def __init__(
        self,
        *,
        allowed_user: str = "deployer",
        now_epoch: float = 1_796_705_700.0,  # 2026-12-08T07:55:00+03:00 (04:55:00Z)
    ) -> None:
        super().__init__(allowed_user=allowed_user)
        # Standard pre-existing Linux OS parent directories (protected paths on every Ubuntu host)
        for os_dir in (
            "/etc/apt/sources.list.d",
            "/etc/apt/keyrings",
            "/etc/systemd/system",
            "/usr/local/libexec",
            "/var/lib",
            "/var/log",
        ):
            self.mkdir(os_dir)
        self.allow_sudo_step((A07_INSTALLER_PATH,))
        self.packages: dict[str, str] = {"openssh-server": "8.9p1", "nginx": "1.24.0-2ubuntu7"}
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
        self.blocked_remove_paths: set[str] = set()
        self.drop_on_installer_commands: set[str] = set()
        self.on_telegraf_started: Callable[[AcceptanceLifecycleHost, dict[str, Any]], None] | None = None
        self.now_epoch: float = float(now_epoch)
        self.backup_files_by_dir: dict[str, list[dict[str, Any]]] = {}
        self.backup_snapshot_at: datetime | None = None
        self.emitted_cpu_active: float = 24.0

    def capture_inventory(self) -> HostInventorySnapshot:
        """Capture exact files (with SHA-256), dirs, packages, users, groups, and service state."""
        files: dict[str, str] = {}
        dirs: set[str] = set()
        for root_dir, dir_names, file_names in os.walk(self.root):
            root_path = Path(root_dir)
            for dname in dir_names:
                rel = "/" + (root_path / dname).relative_to(self.root).as_posix().lstrip("/")
                dirs.add(rel)
            for fname in file_names:
                fpath = root_path / fname
                rel = "/" + fpath.relative_to(self.root).as_posix().lstrip("/")
                files[rel] = hashlib.sha256(fpath.read_bytes()).hexdigest()
        return HostInventorySnapshot(
            files=dict(sorted(files.items())),
            dirs=frozenset(dirs),
            packages=dict(sorted(self.packages.items())),
            users=frozenset(self.users),
            groups={k: frozenset(v) for k, v in sorted(self.groups_map.items())},
            telegraf_active=self.telegraf_active,
            telegraf_enabled=self.telegraf_enabled,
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
                lines = [
                    f"{p}\t{v}\tinstall ok installed" for p, v in sorted(self.packages.items())
                ]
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
                    return CmdResult(
                        0,
                        "Hit:1 https://repos.influxdata.com/debian stable InRelease\n",
                        "",
                    )
                if "install" in argv:
                    spec = argv[-1]
                    pkg, ver = (
                        spec.split("=", 1) if "=" in spec else (spec, PINNED_TELEGRAF_VERSION)
                    )
                    self.packages[pkg] = ver
                    if pkg == "telegraf":
                        self.users.add("telegraf")
                        self.groups_map.setdefault("telegraf", {"telegraf"})
                        (self.root / "etc/telegraf/telegraf.d").mkdir(parents=True, exist_ok=True)
                        (self.root / "etc/telegraf/telegraf.conf").write_text(
                            "# stock deb\n",
                            encoding="utf-8",
                        )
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

    def _emit_ready_records_for_current_manifest(self, inst: dict[str, Any]) -> None:
        manifest_path = self.root / str(inst.get("manifest_path") or TOOLKIT_MANIFEST_PATH).lstrip("/")
        if not manifest_path.is_file():
            return
        manifest = ToolkitManifest.from_json(manifest_path.read_text(encoding="utf-8"))
        ts = int(self.now_epoch) + 5
        files = build_ready_records_for_manifest(
            manifest,
            ts_s=ts,
            cpu_active=self.emitted_cpu_active,
            backup_files_by_dir=self.backup_files_by_dir,
            backup_snapshot_at=self.backup_snapshot_at,
        )
        log_dir = self.root / manifest.log_dir.lstrip("/")
        log_dir.mkdir(parents=True, exist_ok=True)
        for src, data in files.items():
            fpath = log_dir / f"{src}.jsonl"
            with fpath.open("ab") as fh:
                fh.write(data)

    def enable_ready_telegraf_records(self) -> None:
        """Automatically emit valid H07 first records whenever Telegraf starts on this host."""
        self.on_telegraf_started = lambda h, inst: h._emit_ready_records_for_current_manifest(inst)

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

        if cmd == f"/usr/bin/sudo -n -u root -- {A07_INSTALLER_PATH}":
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

    def make_credentials(self, *, ip: str = "192.0.2.50") -> TransportCredentials:
        return TransportCredentials(
            ip=ip,
            user=self.allowed_user,
            _ssh_key=SecretStr(self.user_key.export_private_key().decode("utf-8")),
        )


def make_host_connection_resolver(
    hosts_by_ip: Mapping[str, FixtureHost],
    *,
    port_overrides_by_ip: Mapping[str, int] | None = None,
) -> Callable[[TransportCredentials], Connection]:
    """Map canonical server IP credentials to an in-process AsyncSSH ``FixtureHost`` endpoint."""

    def _resolve(creds: TransportCredentials) -> Connection:
        host = hosts_by_ip[creds.ip]
        port = (
            port_overrides_by_ip[creds.ip]
            if port_overrides_by_ip is not None and creds.ip in port_overrides_by_ip
            else host.port
        )
        return Connection(
            host="127.0.0.1",
            user=creds.user,
            private_key=creds.get_ssh_key(),
            known_hosts=str(host.known_hosts_path),
            port=port,
        )

    return _resolve


def make_a07_system_installer(
    hosts_by_ip: Mapping[str, AcceptanceLifecycleHost],
    *,
    catalog: ToolkitCatalogRegistry | None = None,
    observation_profile_resolver: Callable[[InstallIntent], HostObservationProfile] | None = None,
    fault_after_step: str | None = None,
    clock: Callable[[], datetime] | None = None,
    install_timeout_s: float = 120.0,
    rollback_timeout_s: float = 60.0,
) -> SystemToolkitInstaller:
    """Build a real ``H-P6`` ``SystemToolkitInstaller`` wired to local ``AcceptanceLifecycleHost``."""
    conn_resolver = make_host_connection_resolver(hosts_by_ip)
    return SystemToolkitInstaller(
        connection_resolver=conn_resolver,
        installer_path=A07_INSTALLER_PATH,
        install_policies=A07_INSTALL_POLICIES,
        catalog=catalog,
        observation_profile_resolver=observation_profile_resolver,
        fault_after_step=fault_after_step,
        install_timeout_s=install_timeout_s,
        rollback_timeout_s=rollback_timeout_s,
        poll_interval_s=0.02,
        retry_delay_s=0.01,
        clock=clock,
    )


def make_a07_system_remover(
    hosts_by_ip: Mapping[str, FixtureHost],
    *,
    port_overrides_by_ip: Mapping[str, int] | None = None,
    uninstall_timeout_s: float = 60.0,
) -> SystemServerRemover:
    """Build a real ``H-P6`` ``SystemServerRemover`` wired to local ``FixtureHost`` endpoints."""
    return SystemServerRemover(
        connection_resolver=make_host_connection_resolver(
            hosts_by_ip,
            port_overrides_by_ip=port_overrides_by_ip,
        ),
        installer_path=A07_INSTALLER_PATH,
        uninstall_timeout_s=uninstall_timeout_s,
        retry_delay_s=0.01,
    )
