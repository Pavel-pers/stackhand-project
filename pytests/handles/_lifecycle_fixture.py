"""Reusable embedded AsyncSSH + SFTP lifecycle fixture host and JSONL builders for H13–H14 tests.

Shared by ``pytests/handles/test_lifecycle.py``, ``pytests/handles/test_acceptance_h15.py``,
and ``pytests/integration/test_cp2_fullstack_two_paths.py`` (re-exported via ``test_lifecycle.py``).
"""

from __future__ import annotations

import json
import os
import shlex
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

import asyncssh
from pydantic import SecretStr

from pytests.handles._ssh_fixture import FixtureHost
from stackhand.app.servers import TransportCredentials
from stackhand.handles import (
    INFLUXDATA_GPG_FINGERPRINT,
    PINNED_TELEGRAF_VERSION,
    TOOLKIT_MANIFEST_PATH,
    CmdResult,
    InstallerRuntime,
    InstallPolicy,
    ProfileInstallPolicies,
    ToolkitManifest,
    execute_installer_request,
)

TEST_INSTALLER_PATH = "/usr/local/libexec/stackhand-installer"
TEST_INSTALL_POLICIES = ProfileInstallPolicies(
    host=InstallPolicy(steps=((TEST_INSTALLER_PATH,),), run_as="root"),
    web=InstallPolicy(steps=((TEST_INSTALLER_PATH,),), run_as="root"),
    docker=InstallPolicy(steps=((TEST_INSTALLER_PATH,),), run_as="root"),
)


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


__all__ = [
    "TEST_INSTALLER_PATH",
    "TEST_INSTALL_POLICIES",
    "LifecycleFixtureHost",
    "_build_ready_records_for_manifest",
    "_jsonl_line",
]
