"""H13/H14. Standalone pure-stdlib Linux host-side toolkit lifecycle script.

Executed on the managed Linux host under ``root`` (or ``sudo -n -u root``) with a single JSON
request on stdin and a single JSON response on stdout — ZERO shell interpolation of user strings
and ZERO secrets.

Commands:
- ``install``: concurrency/ownership check, re-add stop + boundary capture, pinned Telegraf
  install with InfluxData GPG fingerprint verification, manifest/collectors/config write,
  systemd start, and immediate reverse-order rollback on confirmed failure.
- ``finalize_ready``: ownership-checked transition to ``state="ready"`` with optional
  steady-state Telegraf configuration reload.
- ``inspect_instance``: strictly read-only inspection of ``/var/lib/stackhand/instance.json``,
  ``telegraf.service`` status, manifest, boundaries, and own residuals (for ``reconcile_install``).
- ``rollback`` / ``compensate``: strict ``(operation_id, server_id)`` ownership-checked,
  idempotent reverse-order rollback of only this operation's own steps.
- ``uninstall``: strict ``server_id`` ownership-checked removal following the installed
  ``manifest_version`` instructions while preserving unrelated packages, services, and logs.

Because this module depends exclusively on the Python 3.10+ standard library, it can be imported
directly for strict typing/linting/unit-testing AND rendered verbatim via
``render_installer_script()`` / ``render_inline_installer_invocation()`` for remote execution.
"""

from __future__ import annotations

import base64
import glob
import grp
import hashlib
import json
import os
import pwd
import shutil
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

# Python 3.10+ compatible UTC tzinfo (Ubuntu 22.04 ships Python 3.10 without datetime.UTC).
_UTC = timezone.utc  # noqa: UP017

# ---------------------------------------------------------------------------
# Authoritative constants & protected paths
# ---------------------------------------------------------------------------

INSTANCE_SCHEMA_VERSION = "stackhand-instance-v1"

TOOLKIT_STATE_DIR = "/var/lib/stackhand"
TOOLKIT_INSTANCE_STATE_PATH = "/var/lib/stackhand/instance.json"
TOOLKIT_CURSOR_DIR = "/var/lib/stackhand/cursors"
TOOLKIT_CONFIG_DIR = "/etc/stackhand"
TOOLKIT_MANIFEST_PATH = "/etc/stackhand/manifest.json"
TOOLKIT_COLLECTORS_DIR = "/usr/local/libexec/stackhand"
TOOLKIT_LOG_DIR = "/var/log/stackhand"
TOOLKIT_TELEGRAF_MAIN_CONF_PATH = "/etc/telegraf/telegraf.conf"
TOOLKIT_TELEGRAF_DROPIN_PATH = "/etc/telegraf/telegraf.d/stackhand.conf"
TOOLKIT_SYSTEMD_UNIT = "telegraf.service"
TOOLKIT_FAULT_AFTER_CONFIG_MARKER = "/run/stackhand-toolkit-fault-after-config"

INFLUXDATA_GPG_KEY_URL = "https://repos.influxdata.com/influxdata-archive.key"
INFLUXDATA_GPG_FINGERPRINT = "24C975CBA61A024EE1B631787C3D57159FC2F927"
INFLUXDATA_KEYRING_PATH = "/etc/apt/keyrings/influxdata-archive.gpg"
INFLUXDATA_APT_LIST_PATH = "/etc/apt/sources.list.d/influxdata.list"
INFLUXDATA_APT_REPO_LINE = (
    f"deb [signed-by={INFLUXDATA_KEYRING_PATH}] https://repos.influxdata.com/debian stable main\n"
)

TOOLKIT_INSTALLER_COMMANDS = (
    "install",
    "finalize_ready",
    "inspect_instance",
    "rollback",
    "compensate",
    "uninstall",
)

# Never modified or deleted under any circumstance (E07 / H05 stand invariants).
PROTECTED_PATHS = frozenset(
    {
        "/usr/local/libexec/stackhand-h05-probe",
        "/etc/sudoers.d/stackhand-evalbot",
    }
)

_ACTIVE_CONFLICT_STATES = frozenset({"installing", "rolling_back", "unknown"})

_TRACKED_PREEXISTING_PATHS = (
    "/etc/telegraf",
    "/etc/telegraf/telegraf.conf",
    "/etc/telegraf/telegraf.d",
    "/var/log/telegraf",
    "/etc/default/telegraf",
    "/var/lib/telegraf",
    "/etc/apt/keyrings",
    INFLUXDATA_KEYRING_PATH,
    INFLUXDATA_APT_LIST_PATH,
    TOOLKIT_CONFIG_DIR,
    TOOLKIT_STATE_DIR,
    TOOLKIT_CURSOR_DIR,
    TOOLKIT_LOG_DIR,
    TOOLKIT_COLLECTORS_DIR,
)


# ---------------------------------------------------------------------------
# Pure stdlib archive helper (exact parity with profiles.is_archive_filename_for_src)
# ---------------------------------------------------------------------------


def is_archive_filename_for_src(filename: str, src: str) -> bool:
    """Return True if ``filename`` is a rotated JSONL archive for ``src``."""
    active = f"{src}.jsonl"
    if filename == active:
        return False
    if filename.startswith(f"{active}.") and len(filename) > len(active) + 1:
        return True
    prefix = f"{src}."
    return (
        filename.startswith(prefix)
        and filename.endswith(".jsonl")
        and len(filename) > len(prefix) + len(".jsonl")
    )


# ---------------------------------------------------------------------------
# Runtime abstraction (live root Linux by default; fully sandboxable in tests)
# ---------------------------------------------------------------------------


@dataclass
class CmdResult:
    """Result of one fixed-argv subprocess invocation."""

    returncode: int
    stdout: str = ""
    stderr: str = ""


def _default_run(
    argv: list[str],
    *,
    env: dict[str, str] | None = None,
    input_bytes: bytes | None = None,
) -> CmdResult:
    try:
        proc = subprocess.run(
            argv,
            input=input_bytes,
            capture_output=True,
            check=False,
            env=env,
        )
    except FileNotFoundError as exc:
        return CmdResult(returncode=127, stdout="", stderr=str(exc))
    return CmdResult(
        returncode=proc.returncode,
        stdout=proc.stdout.decode("utf-8", errors="replace"),
        stderr=proc.stderr.decode("utf-8", errors="replace"),
    )


def _default_user_exists(name: str) -> bool:
    try:
        pwd.getpwnam(name)
        return True
    except KeyError:
        return False


def _default_group_exists(name: str) -> bool:
    try:
        grp.getgrnam(name)
        return True
    except KeyError:
        return False


def _default_user_groups(name: str) -> list[str]:
    groups: list[str] = []
    try:
        pw = pwd.getpwnam(name)
        primary = grp.getgrgid(pw.pw_gid).gr_name
        groups.append(primary)
    except KeyError:
        return []
    for gr in grp.getgrall():
        if name in gr.gr_mem and gr.gr_name not in groups:
            groups.append(gr.gr_name)
    return sorted(groups)


def _default_chown(fs_path: Path, user: str, group: str) -> None:
    try:
        uid = pwd.getpwnam(user).pw_uid
        gid = grp.getgrnam(group).gr_gid
        os.chown(fs_path, uid, gid)
    except (KeyError, PermissionError, OSError):
        pass


@dataclass
class InstallerRuntime:
    """OS interaction layer for the host-side toolkit installer."""

    root: Path = field(default_factory=lambda: Path("/"))
    euid: int = field(default_factory=os.geteuid)
    runner: Callable[..., CmdResult] = _default_run
    user_exists_fn: Callable[[str], bool] = _default_user_exists
    group_exists_fn: Callable[[str], bool] = _default_group_exists
    user_groups_fn: Callable[[str], list[str]] = _default_user_groups
    chown_fn: Callable[[Path, str, str], None] = _default_chown
    remove_path_fn: Callable[[str, Path], bool] | None = None
    monotonic_fn: Callable[[], float] = time.monotonic
    time_fn: Callable[[], float] = time.time
    sleep_fn: Callable[[float], None] = time.sleep

    def resolve(self, logical_path: str) -> Path:
        if self.root == Path("/"):
            return Path(logical_path)
        return self.root / logical_path.lstrip("/")

    def glob_logical(self, pattern: str) -> list[str]:
        if self.root == Path("/"):
            return sorted(glob.glob(pattern))
        mapped = str(self.root / pattern.lstrip("/"))
        matches: list[str] = []
        for hit in sorted(glob.glob(mapped)):
            rel = Path(hit).relative_to(self.root).as_posix()
            matches.append("/" + rel.lstrip("/"))
        return matches

    def run(
        self,
        argv: list[str],
        *,
        env: dict[str, str] | None = None,
        input_bytes: bytes | None = None,
    ) -> CmdResult:
        return self.runner(argv, env=env, input_bytes=input_bytes)

    def utc_now_iso(self) -> str:
        dt = datetime.fromtimestamp(float(self.time_fn()), tz=_UTC)
        return dt.isoformat().replace("+00:00", "Z")


# ---------------------------------------------------------------------------
# Low-level filesystem, dpkg, systemd & boundary helpers
# ---------------------------------------------------------------------------


def _sha256_file(fs_path: Path) -> str:
    h = hashlib.sha256()
    with fs_path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _installed_packages(rt: InstallerRuntime) -> dict[str, str]:
    res = rt.run(["dpkg-query", "-W", "-f=${Package}\t${Version}\t${Status}\n"])
    pkgs: dict[str, str] = {}
    if res.returncode != 0:
        return pkgs
    for line in res.stdout.splitlines():
        parts = line.split("\t")
        if len(parts) == 3 and "install ok installed" in parts[2]:
            pkgs[parts[0]] = parts[1]
    return pkgs


def _service_is_active(rt: InstallerRuntime, unit: str) -> bool:
    res = rt.run(["systemctl", "is-active", unit])
    return res.returncode == 0 and res.stdout.strip() == "active"


def _stop_service_and_wait(
    rt: InstallerRuntime,
    unit: str,
    *,
    timeout_s: float = 15.0,
) -> bool:
    rt.run(["systemctl", "stop", unit])
    deadline = rt.monotonic_fn() + max(0.1, float(timeout_s))
    while rt.monotonic_fn() < deadline:
        res = rt.run(["systemctl", "is-active", unit])
        state = res.stdout.strip()
        if state not in ("active", "activating", "deactivating", "reloading"):
            return True
        rt.sleep_fn(0.1)
    final_state = rt.run(["systemctl", "is-active", unit]).stdout.strip()
    return final_state not in ("active", "activating", "deactivating", "reloading")


def _write_file(
    rt: InstallerRuntime,
    logical_path: str,
    content: str,
    *,
    mode: int = 0o644,
    owner: str = "root",
    group: str = "root",
) -> None:
    if logical_path in PROTECTED_PATHS:
        raise PermissionError(f"Refusing to overwrite protected path: {logical_path}")
    target = rt.resolve(logical_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = target.with_name(f".{target.name}.stackhand.tmp.{os.getpid()}")
    tmp_path.write_text(content, encoding="utf-8")
    os.chmod(tmp_path, mode)
    rt.chown_fn(tmp_path, owner, group)
    os.replace(tmp_path, target)


def _ensure_dir(
    rt: InstallerRuntime,
    logical_path: str,
    *,
    mode: int = 0o755,
    owner: str = "root",
    group: str = "root",
) -> None:
    target = rt.resolve(logical_path)
    target.mkdir(parents=True, exist_ok=True)
    os.chmod(target, mode)
    rt.chown_fn(target, owner, group)


def _remove_path(rt: InstallerRuntime, logical_path: str) -> bool:
    if logical_path in PROTECTED_PATHS:
        return False
    target = rt.resolve(logical_path)
    if not os.path.lexists(target):
        return False
    if rt.remove_path_fn is not None:
        return bool(rt.remove_path_fn(logical_path, target))
    try:
        if target.is_symlink() or target.is_file():
            target.unlink()
        elif target.is_dir():
            shutil.rmtree(target)
        return True
    except OSError:
        return False


def _remove_dir_if_empty(rt: InstallerRuntime, logical_path: str) -> bool:
    if logical_path in PROTECTED_PATHS:
        return False
    target = rt.resolve(logical_path)
    if not target.is_dir():
        return False
    try:
        if any(target.iterdir()):
            return False
        if rt.remove_path_fn is not None:
            return bool(rt.remove_path_fn(logical_path, target))
        target.rmdir()
        return True
    except OSError:
        return False


def _save_instance_state(rt: InstallerRuntime, state: dict[str, Any]) -> None:
    state["updated_at"] = rt.utc_now_iso()
    _ensure_dir(rt, TOOLKIT_STATE_DIR, mode=0o755)
    _write_file(
        rt,
        TOOLKIT_INSTANCE_STATE_PATH,
        json.dumps(state, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        mode=0o644,
    )


def _load_instance_state(rt: InstallerRuntime) -> tuple[dict[str, Any] | None, str | None]:
    """Return ``(state_dict, error_reason)``.

    - ``(None, None)`` when no instance state file exists.
    - ``(dict, None)`` when a valid Stackhand instance state file exists.
    - ``(None, reason)`` when the state file exists but is corrupted or unrecognized.
    """
    path = rt.resolve(TOOLKIT_INSTANCE_STATE_PATH)
    if not os.path.lexists(path):
        return None, None
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return None, f"corrupted instance state file: {exc}"
    if not isinstance(raw, dict) or raw.get("schema_version") != INSTANCE_SCHEMA_VERSION:
        return None, "unrecognized instance state schema"
    return raw, None


def _render_default_telegraf_main_conf(
    *,
    agent_interval: str = "5m",
    flush_interval: str = "10s",
) -> str:
    return (
        "# Managed by Stackhand toolkit (removed on rollback/uninstall when owned).\n"
        "[agent]\n"
        f'  interval = "{agent_interval}"\n'
        "  round_interval = false\n"
        "  metric_batch_size = 1000\n"
        "  metric_buffer_limit = 10000\n"
        '  collection_jitter = "0s"\n'
        f'  flush_interval = "{flush_interval}"\n'
        '  flush_jitter = "0s"\n'
        '  precision = "1s"\n'
        "  omit_hostname = false\n"
    )


def _stat_file_boundary(
    rt: InstallerRuntime,
    logical_path: str,
    *,
    is_archive: bool,
) -> dict[str, Any]:
    fs_path = rt.resolve(logical_path)
    if not fs_path.is_file():
        return {
            "path": logical_path,
            "exists": False,
            "size_bytes": 0,
            "inode": None,
            "dev": None,
            "mtime_epoch": None,
            "content_sha256": None,
            "is_archive": is_archive,
        }
    st = os.stat(fs_path)
    return {
        "path": logical_path,
        "exists": True,
        "size_bytes": int(st.st_size),
        "inode": int(st.st_ino),
        "dev": int(st.st_dev),
        "mtime_epoch": float(st.st_mtime),
        "content_sha256": _sha256_file(fs_path),
        "is_archive": is_archive,
    }


def _capture_pre_install_boundaries(
    rt: InstallerRuntime,
    log_dir: str,
    active_sources: list[str],
) -> dict[str, dict[str, Any]]:
    """Capture exact POSIX ``(dev, inode, size_bytes, mtime_epoch, content_sha256)`` boundaries.

    Explicitly records absent files (``exists=False, size_bytes=0``) as well as all existing
    active ``<src>.jsonl`` files and rotated archives matching ``is_archive_filename_for_src``.
    """
    base = log_dir.rstrip("/") or "/"
    dir_fs = rt.resolve(base)
    existing_names: list[str] = []
    if dir_fs.is_dir():
        try:
            existing_names = sorted(
                name for name in os.listdir(dir_fs) if (dir_fs / name).is_file()
            )
        except OSError:
            existing_names = []

    boundaries: dict[str, dict[str, Any]] = {}
    for src in active_sources:
        active_path = f"/{src}.jsonl" if base == "/" else f"{base}/{src}.jsonl"
        active_boundary = _stat_file_boundary(rt, active_path, is_archive=False)
        archives: list[dict[str, Any]] = []
        for fname in existing_names:
            if is_archive_filename_for_src(fname, src):
                arch_path = f"/{fname}" if base == "/" else f"{base}/{fname}"
                arch_b = _stat_file_boundary(rt, arch_path, is_archive=True)
                if arch_b["exists"]:
                    archives.append(arch_b)
        boundaries[src] = {
            "src": src,
            "active_path": active_path,
            "active": active_boundary,
            "archives": archives,
        }
    return boundaries


def _configure_influxdata_apt_repo(rt: InstallerRuntime) -> tuple[bool, str]:
    _ensure_dir(rt, "/etc/apt/keyrings", mode=0o755)
    key_dl = rt.run(
        ["curl", "-fsSL", "--retry", "2", "--connect-timeout", "15", INFLUXDATA_GPG_KEY_URL]
    )
    if key_dl.returncode != 0 or not key_dl.stdout:
        return False, f"failed to download InfluxData GPG key: {key_dl.stderr.strip()}"

    key_bytes = key_dl.stdout.encode("utf-8")
    with tempfile.NamedTemporaryFile(prefix="stackhand-influx-", suffix=".key", delete=False) as tf:
        tf.write(key_bytes)
        tmp_key_path = tf.name
    try:
        fpr_res = rt.run(
            ["gpg", "--show-keys", "--with-fingerprint", "--with-colons", tmp_key_path]
        )
        expected_line = f"fpr:::::::::{INFLUXDATA_GPG_FINGERPRINT}:"
        if fpr_res.returncode != 0 or expected_line not in fpr_res.stdout.splitlines():
            return False, "InfluxData GPG key fingerprint verification failed"

        keyring_fs = str(rt.resolve(INFLUXDATA_KEYRING_PATH))
        dearmor_res = rt.run(["gpg", "--dearmor", "--yes", "-o", keyring_fs, tmp_key_path])
        if dearmor_res.returncode != 0:
            return False, f"gpg --dearmor failed: {dearmor_res.stderr.strip()}"
        if os.path.exists(keyring_fs):
            os.chmod(keyring_fs, 0o644)
            rt.chown_fn(Path(keyring_fs), "root", "root")
    finally:
        if os.path.exists(tmp_key_path):
            os.unlink(tmp_key_path)

    _write_file(rt, INFLUXDATA_APT_LIST_PATH, INFLUXDATA_APT_REPO_LINE, mode=0o644)
    upd_res = rt.run(
        [
            "apt-get",
            "update",
            "-o",
            f"Dir::Etc::sourcelist={INFLUXDATA_APT_LIST_PATH}",
            "-o",
            "Dir::Etc::sourceparts=-",
            "-o",
            "APT::Get::List-Cleanup=0",
        ]
    )
    if upd_res.returncode != 0:
        return False, f"apt-get update failed for InfluxData repo: {upd_res.stderr.strip()}"
    return True, ""


def _parse_telegraf_pkg_version(manifest: Mapping[str, Any]) -> str:
    raw = manifest.get("telegraf_version")
    if isinstance(raw, str) and raw.strip():
        return raw.strip()
    pkgs = manifest.get("packages")
    if isinstance(pkgs, list):
        for item in pkgs:
            if isinstance(item, str) and item.startswith("telegraf="):
                return item.split("=", 1)[1].strip()
    return ""


def _extract_active_sources(manifest: Mapping[str, Any]) -> list[str]:
    entries = manifest.get("entries")
    seen: list[str] = []
    if isinstance(entries, list):
        for item in entries:
            if isinstance(item, Mapping):
                src = item.get("src")
                if isinstance(src, str) and src.strip() and src not in seen:
                    seen.append(src)
    return seen


def _scan_owned_residuals(
    rt: InstallerRuntime,
    state: Mapping[str, Any],
    *,
    include_state_file: bool = True,
    only_applied_steps: bool = False,
) -> list[str]:
    """Return sorted list of Stackhand-owned paths/resources still present after rollback/uninstall."""
    raw_pre = state.get("preexisting")
    pre: Mapping[str, Any] = raw_pre if isinstance(raw_pre, Mapping) else {}
    raw_pre_paths = pre.get("paths")
    pre_paths: Mapping[str, Any] = raw_pre_paths if isinstance(raw_pre_paths, Mapping) else {}
    pre_telegraf_pkg = bool(pre.get("telegraf_pkg", False))
    applied = set(state.get("applied_steps") or ())

    def _step_relevant(step_name: str) -> bool:
        return (not only_applied_steps) or (step_name in applied)

    dropin_path = str(state.get("telegraf_dropin_path") or TOOLKIT_TELEGRAF_DROPIN_PATH)
    manifest_path = str(state.get("manifest_path") or TOOLKIT_MANIFEST_PATH)
    config_dir = str(state.get("config_dir") or TOOLKIT_CONFIG_DIR)
    collectors_dir = str(state.get("collectors_dir") or TOOLKIT_COLLECTORS_DIR)
    log_dir = str(state.get("log_dir") or TOOLKIT_LOG_DIR)
    cursor_dir = str(state.get("cursor_dir") or TOOLKIT_CURSOR_DIR)

    residuals: set[str] = set()

    def _check_if_present(logical: str) -> None:
        if logical in PROTECTED_PATHS:
            return
        if os.path.lexists(rt.resolve(logical)):
            residuals.add(logical)

    # Own files removed on rollback/uninstall
    if _step_relevant("write_telegraf_config"):
        _check_if_present(dropin_path)
    if _step_relevant("write_manifest_and_dirs"):
        _check_if_present(manifest_path)
        if not pre_paths.get(config_dir, False):
            _check_if_present(config_dir)
        if not pre_paths.get(log_dir, False):
            _check_if_present(log_dir)
        if not pre_paths.get(cursor_dir, False):
            _check_if_present(cursor_dir)

    if _step_relevant("install_collectors"):
        for script_path in state.get("collector_scripts") or ():
            if isinstance(script_path, str):
                _check_if_present(script_path)
        if not pre_paths.get(collectors_dir, False):
            _check_if_present(collectors_dir)

    if not pre_telegraf_pkg and _step_relevant("install_packages"):
        for tpath in ("/etc/telegraf", "/var/log/telegraf", "/etc/default/telegraf", "/var/lib/telegraf"):
            if not pre_paths.get(tpath, False):
                _check_if_present(tpath)
        pkgs = _installed_packages(rt)
        if "telegraf" in pkgs:
            residuals.add("package:telegraf")

    if not pre_telegraf_pkg and _step_relevant("configure_apt_repo"):
        if not pre_paths.get(INFLUXDATA_APT_LIST_PATH, False):
            _check_if_present(INFLUXDATA_APT_LIST_PATH)
        if not pre_paths.get(INFLUXDATA_KEYRING_PATH, False):
            _check_if_present(INFLUXDATA_KEYRING_PATH)

    if include_state_file:
        _check_if_present(TOOLKIT_INSTANCE_STATE_PATH)
        if not pre_paths.get(TOOLKIT_STATE_DIR, False):
            _check_if_present(TOOLKIT_STATE_DIR)

    return sorted(residuals)


def _execute_reverse_cleanup(
    rt: InstallerRuntime,
    state: dict[str, Any],
    *,
    only_applied_steps: bool,
) -> tuple[list[str], list[str], list[str]]:
    """Reverse Stackhand mutations idempotently while preserving preexisting & foreign resources.

    Returns ``(reverted_steps, removed_paths, residual)``.
    """
    pre: dict[str, Any] = dict(state.get("preexisting") or {})
    pre_paths: dict[str, bool] = {
        str(k): bool(v) for k, v in (pre.get("paths") or {}).items()
    }
    pre_telegraf_pkg = bool(pre.get("telegraf_pkg", False))
    pre_telegraf_active = bool(pre.get("telegraf_active", False))
    pre_telegraf_conf = pre.get("telegraf_conf_content")
    pre_telegraf_conf_mode = pre.get("telegraf_conf_mode")
    pre_user = bool(pre.get("user_telegraf", False))
    pre_group = bool(pre.get("group_telegraf", False))

    applied = set(state.get("applied_steps") or ())
    installed_packages: list[str] = list(state.get("installed_packages") or [])
    added_groups: list[str] = list(state.get("added_groups") or [])

    unit = str(state.get("systemd_unit") or TOOLKIT_SYSTEMD_UNIT)
    main_conf = str(state.get("telegraf_main_conf_path") or TOOLKIT_TELEGRAF_MAIN_CONF_PATH)
    dropin_path = str(state.get("telegraf_dropin_path") or TOOLKIT_TELEGRAF_DROPIN_PATH)
    manifest_path = str(state.get("manifest_path") or TOOLKIT_MANIFEST_PATH)
    config_dir = str(state.get("config_dir") or TOOLKIT_CONFIG_DIR)
    collectors_dir = str(state.get("collectors_dir") or TOOLKIT_COLLECTORS_DIR)
    log_dir = str(state.get("log_dir") or TOOLKIT_LOG_DIR)
    cursor_dir = str(state.get("cursor_dir") or TOOLKIT_CURSOR_DIR)

    reverted: list[str] = []
    removed_paths: list[str] = []

    def _should_revert(step_name: str) -> bool:
        return (not only_applied_steps) or (step_name in applied)

    # R1: Stop logger / restore preexisting logger
    if _should_revert("start_logger") or not only_applied_steps:
        if not pre_telegraf_pkg:
            _stop_service_and_wait(rt, unit)
            rt.run(["systemctl", "disable", unit])
            reverted.append("stop_logger")
        else:
            if _remove_path(rt, dropin_path):
                removed_paths.append(dropin_path)
            if not pre_paths.get("/etc/telegraf/telegraf.d", False) and _remove_dir_if_empty(
                rt, "/etc/telegraf/telegraf.d"
            ):
                removed_paths.append("/etc/telegraf/telegraf.d")
            if isinstance(pre_telegraf_conf, str):
                mode_val = int(pre_telegraf_conf_mode) if isinstance(pre_telegraf_conf_mode, int) else 0o644
                _write_file(rt, main_conf, pre_telegraf_conf, mode=mode_val)
            if pre_telegraf_active:
                rt.run(["systemctl", "restart", unit])
            else:
                _stop_service_and_wait(rt, unit)
            reverted.append("restore_preexisting_logger")

    # R2: Remove own Telegraf config
    if _should_revert("write_telegraf_config") or not only_applied_steps:
        removed_cfg = False
        if _remove_path(rt, dropin_path):
            removed_paths.append(dropin_path)
            removed_cfg = True
        if pre_telegraf_pkg and isinstance(pre_telegraf_conf, str):
            mode_val = int(pre_telegraf_conf_mode) if isinstance(pre_telegraf_conf_mode, int) else 0o644
            _write_file(rt, main_conf, pre_telegraf_conf, mode=mode_val)
            removed_cfg = True
        elif (
            not pre_telegraf_pkg
            and not pre_paths.get(main_conf, False)
            and _remove_path(rt, main_conf)
        ):
            removed_paths.append(main_conf)
            removed_cfg = True
        if removed_cfg:
            reverted.append("remove_telegraf_config")

    # R3: Remove own collector scripts & directory (NEVER protected paths!)
    if _should_revert("install_collectors") or not only_applied_steps:
        removed_col = False
        for script_path in state.get("collector_scripts") or ():
            if isinstance(script_path, str) and _remove_path(rt, script_path):
                removed_paths.append(script_path)
                removed_col = True
        if not pre_paths.get(collectors_dir, False) and _remove_path(rt, collectors_dir):
            removed_paths.append(collectors_dir)
            removed_col = True
        if removed_col:
            reverted.append("remove_collectors")

    # R4: Remove own manifest, cursors, logs & rotated archives
    if _should_revert("write_manifest_and_dirs") or not only_applied_steps:
        removed_ml = False
        if _remove_path(rt, manifest_path):
            removed_paths.append(manifest_path)
            removed_ml = True
        if not pre_paths.get(config_dir, False) and _remove_path(rt, config_dir):
            removed_paths.append(config_dir)
            removed_ml = True
        if not pre_paths.get(cursor_dir, False) and _remove_path(rt, cursor_dir):
            removed_paths.append(cursor_dir)
            removed_ml = True
        if not pre_paths.get(log_dir, False):
            if _remove_path(rt, log_dir):
                removed_paths.append(log_dir)
                removed_ml = True
        else:
            # Remove only own active + rotated JSONL files inside preexisting log_dir
            base_log = log_dir.rstrip("/") or "/"
            dir_fs = rt.resolve(base_log)
            if dir_fs.is_dir():
                active_srcs = list(state.get("active_sources") or [])
                for fname in sorted(os.listdir(dir_fs)):
                    is_own = any(
                        fname == f"{src}.jsonl" or is_archive_filename_for_src(fname, src)
                        for src in active_srcs
                    )
                    if is_own:
                        full = f"/{fname}" if base_log == "/" else f"{base_log}/{fname}"
                        if _remove_path(rt, full):
                            removed_paths.append(full)
                            removed_ml = True
        if removed_ml:
            reverted.append("remove_manifest_and_logs")

    # R5: Revert supplementary groups added for telegraf
    if (_should_revert("configure_groups") or not only_applied_steps) and added_groups:
        for grp_name in reversed(added_groups):
            if rt.user_exists_fn("telegraf") and rt.group_exists_fn(grp_name):
                rt.run(["gpasswd", "-d", "telegraf", grp_name])
        reverted.append("restore_groups")

    # R6: Purge packages & telegraf account ONLY if installed by Stackhand
    apt_env = {**os.environ, "DEBIAN_FRONTEND": "noninteractive"}
    if not pre_telegraf_pkg and (_should_revert("install_packages") or not only_applied_steps):
        pkgs_to_purge = list(reversed(installed_packages))
        if not pkgs_to_purge and "telegraf" in _installed_packages(rt):
            pkgs_to_purge = ["telegraf"]
        purged_any = False
        for pkg in pkgs_to_purge:
            if pkg in _installed_packages(rt):
                rt.run(["apt-get", "purge", "-y", pkg], env=apt_env)
                purged_any = True

        for tpath in ("/etc/telegraf", "/var/log/telegraf", "/etc/default/telegraf", "/var/lib/telegraf"):
            if not pre_paths.get(tpath, False) and _remove_path(rt, tpath):
                removed_paths.append(tpath)
                purged_any = True

        for pattern in (
            "/etc/systemd/system/telegraf*",
            "/etc/systemd/system/multi-user.target.wants/telegraf*",
            "/lib/systemd/system/telegraf*",
        ):
            for hit in rt.glob_logical(pattern):
                if _remove_path(rt, hit):
                    removed_paths.append(hit)
                    purged_any = True

        if not pre_user and rt.user_exists_fn("telegraf"):
            for grp_name in ("adm", "systemd-journal", "docker"):
                if rt.group_exists_fn(grp_name):
                    rt.run(["gpasswd", "-d", "telegraf", grp_name])
            rt.run(["userdel", "telegraf"])
            purged_any = True
        if not pre_group and rt.group_exists_fn("telegraf"):
            rt.run(["groupdel", "telegraf"])
            purged_any = True

        if purged_any:
            reverted.append("purge_packages")

    # R7: Remove InfluxData apt repo & keyring ONLY if created by Stackhand
    if not pre_telegraf_pkg and (_should_revert("configure_apt_repo") or not only_applied_steps):
        apt_cleaned = False
        if not pre_paths.get(INFLUXDATA_APT_LIST_PATH, False) and _remove_path(rt, INFLUXDATA_APT_LIST_PATH):
            removed_paths.append(INFLUXDATA_APT_LIST_PATH)
            apt_cleaned = True
        if not pre_paths.get(INFLUXDATA_KEYRING_PATH, False) and _remove_path(rt, INFLUXDATA_KEYRING_PATH):
            removed_paths.append(INFLUXDATA_KEYRING_PATH)
            apt_cleaned = True
        if not pre_paths.get("/etc/apt/keyrings", False) and _remove_dir_if_empty(
            rt, "/etc/apt/keyrings"
        ):
            removed_paths.append("/etc/apt/keyrings")
        if apt_cleaned:
            for list_hit in rt.glob_logical("/var/lib/apt/lists/repos.influxdata.com*"):
                _remove_path(rt, list_hit)
            reverted.append("remove_apt_repo")

    # R8: Reload systemd and reset failed status strictly for our own unit
    if not pre_telegraf_pkg or _should_revert("start_logger"):
        rt.run(["systemctl", "daemon-reload"])
        if not pre_telegraf_pkg:
            rt.run(["systemctl", "reset-failed", unit])
        reverted.append("reload_systemd")

    # Check non-state residuals FIRST to decide whether instance.json should be removed or retained
    non_state_residuals = _scan_owned_residuals(
        rt,
        state,
        include_state_file=False,
        only_applied_steps=only_applied_steps,
    )
    if not non_state_residuals:
        if _remove_path(rt, TOOLKIT_INSTANCE_STATE_PATH):
            removed_paths.append(TOOLKIT_INSTANCE_STATE_PATH)
        if not pre_paths.get(TOOLKIT_STATE_DIR, False) and _remove_path(rt, TOOLKIT_STATE_DIR):
            removed_paths.append(TOOLKIT_STATE_DIR)
        reverted.append("remove_state")
        final_residuals = _scan_owned_residuals(
            rt,
            state,
            include_state_file=True,
            only_applied_steps=only_applied_steps,
        )
    else:
        final_residuals = non_state_residuals

    return reverted, removed_paths, final_residuals


# ---------------------------------------------------------------------------
# Command handlers: install, finalize_ready, inspect_instance, rollback, uninstall
# ---------------------------------------------------------------------------


def _cmd_install(req: Mapping[str, Any], rt: InstallerRuntime) -> dict[str, Any]:
    operation_id = str(req.get("operation_id") or "").strip()
    server_id = str(req.get("server_id") or "").strip()
    manifest = req.get("manifest")
    telegraf_toml = req.get("telegraf_toml")
    telegraf_main_conf = req.get("telegraf_main_conf")
    collectors = req.get("collectors")
    fault_after_step = req.get("fault_after_step")

    if not operation_id or not server_id:
        return {
            "ok": False,
            "command": "install",
            "outcome": "failed_clean",
            "operation_id": operation_id,
            "server_id": server_id,
            "failure_step": "validate_request",
            "error": "operation_id and server_id are required",
            "applied": [],
            "reverted": [],
            "residual": [],
            "pre_install_boundaries": {},
        }
    if not isinstance(manifest, Mapping) or not isinstance(telegraf_toml, str):
        return {
            "ok": False,
            "command": "install",
            "outcome": "failed_clean",
            "operation_id": operation_id,
            "server_id": server_id,
            "failure_step": "validate_request",
            "error": "manifest object and telegraf_toml string are required",
            "applied": [],
            "reverted": [],
            "residual": [],
            "pre_install_boundaries": {},
        }
    collectors_map: dict[str, str] = {}
    if isinstance(collectors, Mapping):
        for path_key, code in collectors.items():
            if isinstance(path_key, str) and path_key.startswith("/") and isinstance(code, str):
                collectors_map[path_key] = code

    # 1. Check existing instance state for active conflict or unproven ownership (H-P6 Inv. 5)
    existing, load_err = _load_instance_state(rt)
    if load_err is not None:
        return {
            "ok": False,
            "command": "install",
            "outcome": "conflict",
            "operation_id": operation_id,
            "server_id": server_id,
            "failure_step": "acquire_instance_lock",
            "error": f"unproven existing instance state: {load_err}",
            "applied": [],
            "reverted": [],
            "residual": [],
            "pre_install_boundaries": {},
        }

    re_add_from_stackhand = False
    inherited_preexisting: dict[str, Any] | None = None
    inherited_installed_packages: list[str] = []
    inherited_added_groups: list[str] = []
    previous_server_id: str | None = None
    previous_operation_id: str | None = None

    if existing is not None:
        ex_op = str(existing.get("operation_id") or "")
        ex_srv = str(existing.get("server_id") or "")
        ex_state = str(existing.get("state") or "")

        if ex_op == operation_id and ex_srv == server_id:
            if ex_state == "ready":
                return {
                    "ok": True,
                    "command": "install",
                    "outcome": "already_ready",
                    "operation_id": operation_id,
                    "server_id": server_id,
                    "manifest_version": str(existing.get("manifest_version") or ""),
                    "telegraf_version": existing.get("telegraf_version"),
                    "applied": list(existing.get("applied_steps") or []),
                    "reverted": [],
                    "residual": [],
                    "pre_install_boundaries": dict(existing.get("pre_install_boundaries") or {}),
                    "boundary_captured_at": existing.get("boundary_captured_at"),
                }
            if ex_state in _ACTIVE_CONFLICT_STATES:
                return {
                    "ok": False,
                    "command": "install",
                    "outcome": "conflict",
                    "operation_id": operation_id,
                    "server_id": server_id,
                    "failure_step": "acquire_instance_lock",
                    "error": f"operation ({operation_id}, {server_id}) is already in state {ex_state!r}",
                    "applied": [],
                    "reverted": [],
                    "residual": [],
                    "pre_install_boundaries": {},
                }
        else:
            # Different (operation_id, server_id)
            if ex_state in _ACTIVE_CONFLICT_STATES or ex_state == "failed_residual":
                return {
                    "ok": False,
                    "command": "install",
                    "outcome": "conflict",
                    "operation_id": operation_id,
                    "server_id": server_id,
                    "failure_step": "acquire_instance_lock",
                    "error": (
                        f"another toolkit operation ({ex_op}, {ex_srv}) is in state {ex_state!r}; "
                        "refusing to mutate shared paths"
                    ),
                    "applied": [],
                    "reverted": [],
                    "residual": [],
                    "pre_install_boundaries": {},
                }
            if ex_state in ("ready", "started"):
                # Verified previous Stackhand-owned instance -> re-add flow (H-P6-T11)!
                re_add_from_stackhand = True
                previous_server_id = ex_srv
                previous_operation_id = ex_op
                inherited_preexisting = dict(existing.get("preexisting") or {})
                inherited_installed_packages = list(existing.get("installed_packages") or [])
                inherited_added_groups = list(existing.get("added_groups") or [])

    manifest_version = str(manifest.get("manifest_version") or "1")
    toolkit_version = str(manifest.get("toolkit_version") or "1")
    pinned_telegraf_version = _parse_telegraf_pkg_version(manifest)
    tags = [str(t) for t in (manifest.get("tags") or ["host"]) if isinstance(t, str)]
    log_dir = str(manifest.get("log_dir") or TOOLKIT_LOG_DIR)
    collectors_dir = str(manifest.get("collectors_dir") or TOOLKIT_COLLECTORS_DIR)
    cursor_dir = str(manifest.get("cursor_dir") or TOOLKIT_CURSOR_DIR)
    manifest_path = str(manifest.get("manifest_path") or TOOLKIT_MANIFEST_PATH)
    config_dir = str(Path(manifest_path).parent)
    dropin_path = str(manifest.get("telegraf_config_path") or TOOLKIT_TELEGRAF_DROPIN_PATH)
    main_conf_path = str(req.get("telegraf_main_conf_path") or TOOLKIT_TELEGRAF_MAIN_CONF_PATH)
    unit = str(manifest.get("systemd_unit") or TOOLKIT_SYSTEMD_UNIT)
    active_sources = _extract_active_sources(manifest)
    uninstall_steps = [str(s) for s in (manifest.get("uninstall_steps") or [])]

    # 2. On re-add, stop the previous Stackhand logger FIRST and wait until all writes finish
    if re_add_from_stackhand:
        prev_unit = str((existing or {}).get("systemd_unit") or unit)
        stopped = _stop_service_and_wait(rt, prev_unit, timeout_s=15.0)
        if not stopped:
            return {
                "ok": False,
                "command": "install",
                "outcome": "failed_clean",
                "operation_id": operation_id,
                "server_id": server_id,
                "failure_step": "stop_previous_logger",
                "error": f"previous toolkit service {prev_unit} did not stop cleanly",
                "applied": [],
                "reverted": [],
                "residual": [],
                "pre_install_boundaries": {},
            }

    # 3. Capture exact pre-install file & archive boundaries AFTER previous logger has stopped
    pre_install_boundaries = _capture_pre_install_boundaries(rt, log_dir, active_sources)
    boundary_captured_at_ts = int(rt.time_fn())
    boundary_captured_at_iso = (
        datetime.fromtimestamp(boundary_captured_at_ts, tz=_UTC)
        .isoformat()
        .replace("+00:00", "Z")
    )

    # 4. Snapshot preexisting host state (preserving original baseline across re-add!)
    before_pkgs = _installed_packages(rt)
    if re_add_from_stackhand and inherited_preexisting is not None:
        preexisting = dict(inherited_preexisting)
        preexisting["re_add_from_stackhand"] = True
        preexisting["previous_server_id"] = previous_server_id
        preexisting["previous_operation_id"] = previous_operation_id
    else:
        pre_telegraf_pkg = "telegraf" in before_pkgs
        pre_telegraf_active = _service_is_active(rt, unit) if pre_telegraf_pkg else False
        pre_conf_content: str | None = None
        pre_conf_mode: int | None = None
        conf_fs = rt.resolve(main_conf_path)
        if pre_telegraf_pkg and conf_fs.is_file():
            pre_conf_content = conf_fs.read_text(encoding="utf-8", errors="replace")
            pre_conf_mode = os.lstat(conf_fs).st_mode & 0o7777
        tracked = list(_TRACKED_PREEXISTING_PATHS)
        for extra_p in (config_dir, collectors_dir, log_dir, cursor_dir, main_conf_path):
            if extra_p not in tracked:
                tracked.append(extra_p)
        pre_paths = {p: os.path.lexists(rt.resolve(p)) for p in tracked}
        pre_user = rt.user_exists_fn("telegraf")
        pre_group = rt.group_exists_fn("telegraf")
        pre_user_groups = rt.user_groups_fn("telegraf") if pre_user else []
        preexisting = {
            "telegraf_pkg": pre_telegraf_pkg,
            "telegraf_pkg_version": before_pkgs.get("telegraf"),
            "telegraf_active": pre_telegraf_active,
            "telegraf_conf_content": pre_conf_content,
            "telegraf_conf_mode": pre_conf_mode,
            "user_telegraf": pre_user,
            "group_telegraf": pre_group,
            "user_groups": pre_user_groups,
            "paths": pre_paths,
            "re_add_from_stackhand": False,
            "previous_server_id": None,
            "previous_operation_id": None,
        }

    applied_steps: list[str] = []
    state: dict[str, Any] = {
        "schema_version": INSTANCE_SCHEMA_VERSION,
        "operation_id": operation_id,
        "server_id": server_id,
        "manifest_version": manifest_version,
        "toolkit_version": toolkit_version,
        "telegraf_version": before_pkgs.get("telegraf") or pinned_telegraf_version,
        "tags": tags,
        "log_dir": log_dir,
        "collectors_dir": collectors_dir,
        "cursor_dir": cursor_dir,
        "config_dir": config_dir,
        "manifest_path": manifest_path,
        "telegraf_main_conf_path": main_conf_path,
        "telegraf_dropin_path": dropin_path,
        "systemd_unit": unit,
        "active_sources": active_sources,
        "collector_scripts": sorted(collectors_map.keys()),
        "owned_paths": list(manifest.get("owned_paths") or []),
        "uninstall_steps": uninstall_steps,
        "state": "installing",
        "started_at": rt.utc_now_iso(),
        "updated_at": rt.utc_now_iso(),
        "boundary_captured_at": boundary_captured_at_iso,
        "boundary_captured_at_epoch": boundary_captured_at_ts,
        "applied_steps": applied_steps,
        "reverted_steps": [],
        "residual": [],
        "failure_step": None,
        "error": None,
        "preexisting": preexisting,
        "installed_packages": list(inherited_installed_packages),
        "added_groups": list(inherited_added_groups),
        "pre_install_boundaries": pre_install_boundaries,
    }

    def _fail_and_rollback(step: str, err_msg: str) -> dict[str, Any]:
        state["failure_step"] = step
        state["error"] = err_msg
        state["state"] = "rolling_back"
        _save_instance_state(rt, state)

        reverted, _removed, residual = _execute_reverse_cleanup(
            rt,
            state,
            only_applied_steps=True,
        )
        outcome = "failed_clean" if not residual else "failed_residual"
        if residual:
            state["state"] = "failed_residual"
            state["reverted_steps"] = reverted
            state["residual"] = residual
            try:
                _save_instance_state(rt, state)
            except OSError:
                pass
        return {
            "ok": False,
            "command": "install",
            "outcome": outcome,
            "operation_id": operation_id,
            "server_id": server_id,
            "manifest_version": manifest_version,
            "telegraf_version": state.get("telegraf_version"),
            "failure_step": step,
            "error": err_msg,
            "applied": list(applied_steps),
            "reverted": reverted,
            "residual": residual,
            "pre_install_boundaries": pre_install_boundaries,
            "boundary_captured_at": boundary_captured_at_iso,
        }

    # Step 1: Record pre-mutation instance state
    _save_instance_state(rt, state)
    applied_steps.append("record_state")
    _save_instance_state(rt, state)

    # Step 2 & 3: Configure InfluxData repo & install pinned Telegraf (ONLY if package not installed)
    need_install_pkg = "telegraf" not in before_pkgs
    if need_install_pkg:
        repo_ok, repo_err = _configure_influxdata_apt_repo(rt)
        if not repo_ok:
            return _fail_and_rollback("configure_apt_repo", repo_err)
        applied_steps.append("configure_apt_repo")
        _save_instance_state(rt, state)

        pkg_spec = f"telegraf={pinned_telegraf_version}" if pinned_telegraf_version else "telegraf"
        apt_env = {**os.environ, "DEBIAN_FRONTEND": "noninteractive"}
        inst_res = rt.run(
            ["apt-get", "install", "-y", "--no-install-recommends", pkg_spec],
            env=apt_env,
        )
        if inst_res.returncode != 0:
            rt.run(["apt-get", "update"], env=apt_env)
            inst_res = rt.run(
                ["apt-get", "install", "-y", "--no-install-recommends", pkg_spec],
                env=apt_env,
            )
        if inst_res.returncode != 0:
            return _fail_and_rollback(
                "install_packages",
                f"apt-get install {pkg_spec} failed: {inst_res.stderr.strip()}",
            )

        after_pkgs = _installed_packages(rt)
        newly_installed = sorted(set(after_pkgs.keys()) - set(before_pkgs.keys()))
        if "telegraf" not in newly_installed and "telegraf" in after_pkgs:
            newly_installed.append("telegraf")
        state["installed_packages"] = newly_installed
        state["telegraf_version"] = after_pkgs.get("telegraf") or pinned_telegraf_version

        # Stop postinst default telegraf immediately before applying Stackhand config
        _stop_service_and_wait(rt, unit, timeout_s=10.0)
        applied_steps.append("install_packages")
        _save_instance_state(rt, state)
    else:
        state["telegraf_version"] = before_pkgs.get("telegraf") or pinned_telegraf_version

    # Step 4: Ensure telegraf supplementary groups (adm, systemd-journal, and docker if tagged)
    desired_groups = ["adm", "systemd-journal"]
    if "docker" in tags:
        desired_groups.append("docker")
    current_groups = set(rt.user_groups_fn("telegraf")) if rt.user_exists_fn("telegraf") else set()
    newly_added_groups: list[str] = list(state.get("added_groups") or [])
    if rt.user_exists_fn("telegraf"):
        for grp_name in desired_groups:
            if rt.group_exists_fn(grp_name) and grp_name not in current_groups:
                um_res = rt.run(["usermod", "-aG", grp_name, "telegraf"])
                if um_res.returncode != 0:
                    return _fail_and_rollback(
                        "configure_groups",
                        f"usermod -aG {grp_name} telegraf failed: {um_res.stderr.strip()}",
                    )
                if grp_name not in newly_added_groups:
                    newly_added_groups.append(grp_name)
    state["added_groups"] = newly_added_groups
    applied_steps.append("configure_groups")
    _save_instance_state(rt, state)

    # Step 5: Write manifest & prepare directories
    try:
        _ensure_dir(rt, config_dir, mode=0o755)
        manifest_disk = dict(manifest)
        manifest_disk["operation_id"] = operation_id
        manifest_disk["server_id"] = server_id
        manifest_disk["installed_at"] = boundary_captured_at_iso
        _write_file(
            rt,
            manifest_path,
            json.dumps(manifest_disk, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            mode=0o644,
        )
        log_owner = "telegraf" if rt.user_exists_fn("telegraf") else "root"
        log_group = "adm" if rt.group_exists_fn("adm") else "root"
        _ensure_dir(rt, log_dir, mode=0o755, owner=log_owner, group=log_group)
        if re_add_from_stackhand:
            # Ensure existing active JSONL files remain appendable by telegraf without altering bytes/inodes
            base_log_fs = rt.resolve(log_dir)
            if base_log_fs.is_dir():
                for src in active_sources:
                    active_fs = base_log_fs / f"{src}.jsonl"
                    if active_fs.is_file():
                        rt.chown_fn(active_fs, log_owner, log_group)
            # Clear stale cursors from prior installation so new execd readers emit fresh coverage/open
            cursor_fs = rt.resolve(cursor_dir)
            if cursor_fs.is_dir():
                for cname in os.listdir(cursor_fs):
                    _remove_path(rt, f"{cursor_dir.rstrip('/')}/{cname}")
        _ensure_dir(rt, cursor_dir, mode=0o755, owner=log_owner, group=log_group)
        _ensure_dir(rt, collectors_dir, mode=0o755)
    except OSError as exc:
        return _fail_and_rollback("write_manifest_and_dirs", f"directory/manifest write failed: {exc}")
    applied_steps.append("write_manifest_and_dirs")
    _save_instance_state(rt, state)

    # Step 6: Install fixed Python collector scripts
    try:
        for script_path, script_code in sorted(collectors_map.items()):
            _write_file(rt, script_path, script_code, mode=0o755)
    except (OSError, PermissionError) as exc:
        return _fail_and_rollback("install_collectors", f"collector install failed: {exc}")
    applied_steps.append("install_collectors")
    _save_instance_state(rt, state)

    # Step 7: Write Telegraf configuration (preserve foreign telegraf.conf if preexisting)
    try:
        _ensure_dir(rt, str(Path(dropin_path).parent), mode=0o755)
        if not bool(preexisting.get("telegraf_pkg", False)):
            main_content = (
                telegraf_main_conf
                if isinstance(telegraf_main_conf, str) and telegraf_main_conf.strip()
                else _render_default_telegraf_main_conf()
            )
            _write_file(rt, main_conf_path, main_content, mode=0o644)
        _write_file(rt, dropin_path, telegraf_toml, mode=0o644)
    except (OSError, PermissionError) as exc:
        return _fail_and_rollback("write_telegraf_config", f"telegraf config write failed: {exc}")
    applied_steps.append("write_telegraf_config")
    _save_instance_state(rt, state)

    # Controlled fault injection hooks (H-P6-T04):
    # (a) explicit request hook for controlled tests
    if isinstance(fault_after_step, str) and fault_after_step == "write_telegraf_config":
        return _fail_and_rollback("start_logger", "controlled fault injected after write_telegraf_config")
    # (b) root-owned live fault marker (/run/stackhand-toolkit-fault-after-config)
    fault_fs = rt.resolve(TOOLKIT_FAULT_AFTER_CONFIG_MARKER)
    if os.path.lexists(fault_fs):
        st = os.lstat(fault_fs)
        if rt.root != Path("/") or st.st_uid == 0:
            return _fail_and_rollback(
                "start_logger",
                f"controlled fault injected via {TOOLKIT_FAULT_AFTER_CONFIG_MARKER}",
            )

    # Step 8: Start Telegraf logger service
    rt.run(["systemctl", "daemon-reload"])
    en_res = rt.run(["systemctl", "enable", unit])
    if en_res.returncode != 0:
        return _fail_and_rollback("start_logger", f"systemctl enable {unit} failed: {en_res.stderr.strip()}")
    st_res = rt.run(["systemctl", "restart", unit])
    if st_res.returncode != 0:
        return _fail_and_rollback("start_logger", f"systemctl restart {unit} failed: {st_res.stderr.strip()}")
    if not _service_is_active(rt, unit):
        return _fail_and_rollback("start_logger", f"service {unit} is not active after restart")

    applied_steps.append("start_logger")
    state["state"] = "started"
    _save_instance_state(rt, state)

    return {
        "ok": True,
        "command": "install",
        "outcome": "started",
        "operation_id": operation_id,
        "server_id": server_id,
        "manifest_version": manifest_version,
        "toolkit_version": toolkit_version,
        "telegraf_version": state.get("telegraf_version"),
        "applied": list(applied_steps),
        "reverted": [],
        "residual": [],
        "pre_install_boundaries": pre_install_boundaries,
        "boundary_captured_at": boundary_captured_at_iso,
        "re_add_from_stackhand": re_add_from_stackhand,
    }


def _cmd_finalize_ready(req: Mapping[str, Any], rt: InstallerRuntime) -> dict[str, Any]:
    operation_id = str(req.get("operation_id") or "").strip()
    server_id = str(req.get("server_id") or "").strip()
    steady_toml = req.get("steady_telegraf_toml")
    steady_main_conf = req.get("steady_telegraf_main_conf")

    state, load_err = _load_instance_state(rt)
    if load_err is not None or state is None:
        return {
            "ok": False,
            "command": "finalize_ready",
            "outcome": "ownership_mismatch",
            "operation_id": operation_id,
            "server_id": server_id,
            "error": load_err or "instance state not found",
        }
    if state.get("operation_id") != operation_id or state.get("server_id") != server_id:
        return {
            "ok": False,
            "command": "finalize_ready",
            "outcome": "ownership_mismatch",
            "operation_id": operation_id,
            "server_id": server_id,
            "active_operation_id": state.get("operation_id"),
            "active_server_id": state.get("server_id"),
            "error": "host instance belongs to a different operation_id/server_id",
        }

    unit = str(state.get("systemd_unit") or TOOLKIT_SYSTEMD_UNIT)
    raw_pre = state.get("preexisting")
    pre: Mapping[str, Any] = raw_pre if isinstance(raw_pre, Mapping) else {}
    dropin_path = str(state.get("telegraf_dropin_path") or TOOLKIT_TELEGRAF_DROPIN_PATH)
    main_conf_path = str(state.get("telegraf_main_conf_path") or TOOLKIT_TELEGRAF_MAIN_CONF_PATH)

    if isinstance(steady_toml, str) and steady_toml.strip():
        try:
            if not bool(pre.get("telegraf_pkg", False)) and isinstance(steady_main_conf, str) and steady_main_conf.strip():
                _write_file(rt, main_conf_path, steady_main_conf, mode=0o644)
            _write_file(rt, dropin_path, steady_toml, mode=0o644)
            rest = rt.run(["systemctl", "restart", unit])
            if rest.returncode != 0 or not _service_is_active(rt, unit):
                return {
                    "ok": False,
                    "command": "finalize_ready",
                    "outcome": "failed",
                    "operation_id": operation_id,
                    "server_id": server_id,
                    "error": f"failed to restart {unit} with steady-state config: {rest.stderr.strip()}",
                }
        except (OSError, PermissionError) as exc:
            return {
                "ok": False,
                "command": "finalize_ready",
                "outcome": "failed",
                "operation_id": operation_id,
                "server_id": server_id,
                "error": f"failed to apply steady-state config: {exc}",
            }
    elif not _service_is_active(rt, unit):
        return {
            "ok": False,
            "command": "finalize_ready",
            "outcome": "failed",
            "operation_id": operation_id,
            "server_id": server_id,
            "error": f"service {unit} is not active",
        }

    applied = list(state.get("applied_steps") or [])
    if "verify_ready" not in applied:
        applied.append("verify_ready")
    state["applied_steps"] = applied
    state["state"] = "ready"
    _save_instance_state(rt, state)

    return {
        "ok": True,
        "command": "finalize_ready",
        "outcome": "ready",
        "operation_id": operation_id,
        "server_id": server_id,
        "manifest_version": state.get("manifest_version"),
        "applied": applied,
        "residual": [],
    }


def _cmd_inspect_instance(req: Mapping[str, Any], rt: InstallerRuntime) -> dict[str, Any]:
    """Strictly read-only host inspection for ``reconcile_install`` (0 mutations)."""
    _ = req
    state, load_err = _load_instance_state(rt)
    if load_err is not None:
        return {
            "ok": False,
            "command": "inspect_instance",
            "exists": True,
            "valid": False,
            "error": load_err,
            "service_active": _service_is_active(rt, TOOLKIT_SYSTEMD_UNIT),
            "instance": None,
            "manifest": None,
            "residual": [],
        }
    if state is None:
        return {
            "ok": True,
            "command": "inspect_instance",
            "exists": False,
            "valid": True,
            "service_active": _service_is_active(rt, TOOLKIT_SYSTEMD_UNIT),
            "instance": None,
            "manifest": None,
            "residual": [],
        }

    unit = str(state.get("systemd_unit") or TOOLKIT_SYSTEMD_UNIT)
    service_active = _service_is_active(rt, unit)
    manifest_path = str(state.get("manifest_path") or TOOLKIT_MANIFEST_PATH)
    manifest_obj: dict[str, Any] | None = None
    manifest_fs = rt.resolve(manifest_path)
    if manifest_fs.is_file():
        try:
            loaded_m = json.loads(manifest_fs.read_text(encoding="utf-8"))
            if isinstance(loaded_m, dict):
                manifest_obj = loaded_m
        except (OSError, json.JSONDecodeError):
            manifest_obj = None

    cur_state = str(state.get("state") or "")
    residual: list[str] = []
    if cur_state in ("failed_residual", "rolling_back"):
        residual = _scan_owned_residuals(rt, state, include_state_file=False)

    return {
        "ok": True,
        "command": "inspect_instance",
        "exists": True,
        "valid": True,
        "service_active": service_active,
        "instance": state,
        "manifest": manifest_obj,
        "residual": residual,
    }


def _cmd_rollback_or_compensate(
    command: str,
    req: Mapping[str, Any],
    rt: InstallerRuntime,
) -> dict[str, Any]:
    operation_id = str(req.get("operation_id") or "").strip()
    server_id = str(req.get("server_id") or "").strip()
    manifest_version = str(req.get("manifest_version") or "").strip()

    state, load_err = _load_instance_state(rt)
    if load_err is not None:
        return {
            "ok": False,
            "command": command,
            "outcome": "ownership_mismatch",
            "operation_id": operation_id,
            "server_id": server_id,
            "reverted": [],
            "residual": [],
            "error": f"cannot verify ownership: {load_err}",
        }
    if state is None:
        # Already clean / idempotent re-run
        return {
            "ok": True,
            "command": command,
            "outcome": "cleaned",
            "operation_id": operation_id,
            "server_id": server_id,
            "manifest_version": manifest_version,
            "reverted": [],
            "residual": [],
            "already_clean": True,
        }

    # Strict (operation_id, server_id) ownership verification (H-P6-T08, H-P6-T11)
    if state.get("operation_id") != operation_id or state.get("server_id") != server_id:
        return {
            "ok": False,
            "command": command,
            "outcome": "ownership_mismatch",
            "operation_id": operation_id,
            "server_id": server_id,
            "active_operation_id": state.get("operation_id"),
            "active_server_id": state.get("server_id"),
            "reverted": [],
            "residual": [],
            "error": "host instance belongs to a different (operation_id, server_id); 0 changes made",
        }

    state["state"] = "rolling_back"
    _save_instance_state(rt, state)
    reverted, removed_paths, residual = _execute_reverse_cleanup(
        rt,
        state,
        only_applied_steps=True,
    )
    if residual:
        state["state"] = "failed_residual"
        state["reverted_steps"] = reverted
        state["residual"] = residual
        try:
            _save_instance_state(rt, state)
        except OSError:
            pass
    outcome = "cleaned" if not residual else "partial"
    return {
        "ok": outcome == "cleaned",
        "command": command,
        "outcome": outcome,
        "operation_id": operation_id,
        "server_id": server_id,
        "manifest_version": str(state.get("manifest_version") or manifest_version),
        "reverted": reverted,
        "removed_paths": removed_paths,
        "residual": residual,
    }


def _cmd_uninstall(req: Mapping[str, Any], rt: InstallerRuntime) -> dict[str, Any]:
    server_id = str(req.get("server_id") or "").strip()
    operation_id = str(req.get("operation_id") or "").strip()
    manifest_version = str(req.get("manifest_version") or "").strip()

    state, load_err = _load_instance_state(rt)
    if load_err is not None:
        return {
            "ok": False,
            "command": "uninstall",
            "cleanup_outcome": "ownership_mismatch",
            "server_id": server_id,
            "reverted": [],
            "residual": [],
            "error": f"cannot verify ownership: {load_err}",
        }
    if state is None:
        return {
            "ok": True,
            "command": "uninstall",
            "cleanup_outcome": "cleaned",
            "server_id": server_id,
            "manifest_version": manifest_version,
            "reverted": [],
            "residual": [],
            "already_clean": True,
        }

    # Strict server_id ownership verification (H-P6-T09, H-P6-T11)
    if state.get("server_id") != server_id:
        return {
            "ok": False,
            "command": "uninstall",
            "cleanup_outcome": "ownership_mismatch",
            "server_id": server_id,
            "active_server_id": state.get("server_id"),
            "active_operation_id": state.get("operation_id"),
            "reverted": [],
            "residual": [],
            "error": "host instance belongs to a different server_id; 0 changes made",
        }

    if operation_id and state.get("operation_id") and state.get("operation_id") != operation_id:
        return {
            "ok": False,
            "command": "uninstall",
            "cleanup_outcome": "ownership_mismatch",
            "server_id": server_id,
            "active_server_id": state.get("server_id"),
            "active_operation_id": state.get("operation_id"),
            "reverted": [],
            "residual": [],
            "error": "host instance belongs to a different operation_id; 0 changes made",
        }

    installed_version = str(state.get("manifest_version") or manifest_version)
    reverted, removed_paths, residual = _execute_reverse_cleanup(
        rt,
        state,
        only_applied_steps=False,
    )
    if residual:
        state["state"] = "failed_residual"
        state["reverted_steps"] = reverted
        state["residual"] = residual
        try:
            _save_instance_state(rt, state)
        except OSError:
            pass
    cleanup_outcome = "cleaned" if not residual else "partial"
    return {
        "ok": cleanup_outcome == "cleaned",
        "command": "uninstall",
        "cleanup_outcome": cleanup_outcome,
        "server_id": server_id,
        "manifest_version": installed_version,
        "reverted": reverted,
        "removed_paths": removed_paths,
        "residual": residual,
    }


def execute_installer_request(
    request: Mapping[str, Any],
    runtime: InstallerRuntime | None = None,
) -> tuple[int, dict[str, Any]]:
    """Execute one structured JSON lifecycle command against ``runtime``."""
    rt = runtime if runtime is not None else InstallerRuntime()
    if not isinstance(request, Mapping):
        return 2, {"ok": False, "error": "request must be a JSON object"}

    command = str(request.get("command") or "").strip()
    if command not in TOOLKIT_INSTALLER_COMMANDS:
        return 2, {"ok": False, "command": command, "error": f"unsupported command: {command!r}"}

    # Read-only inspect_instance may run as root or non-root if state is readable;
    # all mutating commands strictly require effective UID 0.
    if command != "inspect_instance" and rt.euid != 0:
        return 1, {
            "ok": False,
            "command": command,
            "outcome": "failed_clean",
            "failure_step": "require_root",
            "error": f"must run as root (uid 0), got uid {rt.euid}",
            "applied": [],
            "reverted": [],
            "residual": [],
        }

    if command == "install":
        res = _cmd_install(request, rt)
        return (0 if res.get("ok") else 1), res
    if command == "finalize_ready":
        res = _cmd_finalize_ready(request, rt)
        return (0 if res.get("ok") else 1), res
    if command == "inspect_instance":
        res = _cmd_inspect_instance(request, rt)
        return (0 if res.get("ok") else 1), res
    if command in ("rollback", "compensate"):
        res = _cmd_rollback_or_compensate(command, request, rt)
        return (0 if res.get("ok") else 1), res
    res = _cmd_uninstall(request, rt)
    return (0 if res.get("ok") else 1), res


def render_installer_script() -> str:
    """Return the exact standalone pure-stdlib Python 3.10+ host-side installer script source."""
    raw = Path(__file__).read_text(encoding="utf-8")
    if not raw.startswith("#!"):
        return "#!/usr/bin/env python3\n" + raw
    return raw


def render_inline_installer_invocation(request: Mapping[str, Any]) -> str:
    """Render a self-contained pure-Python stdin script executing ``request`` with zero shell escaping."""
    encoded = base64.b64encode(
        json.dumps(dict(request), ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    ).decode("ascii")
    source = render_installer_script()
    runner_tail = (
        "\n# --- inline invocation entrypoint ---\n"
        "def _run_inline_payload() -> int:\n"
        f"    _req = json.loads(base64.b64decode({encoded!r}).decode('utf-8'))\n"
        "    _code, _payload = execute_installer_request(_req, InstallerRuntime(root=Path('/'), euid=os.geteuid()))\n"
        "    sys.stdout.write(json.dumps(_payload, ensure_ascii=False) + '\\n')\n"
        "    sys.stdout.flush()\n"
        "    return _code\n"
        "\n"
        "if __name__ == '__main__':\n"
        "    raise SystemExit(_run_inline_payload())\n"
    )
    # Strip the standalone main guard so the inline entrypoint executes instead
    marker = "\nif __name__ == \"__main__\":"
    base_source = source.split(marker, 1)[0]
    return base_source + runner_tail


def main() -> int:
    raw_stdin = sys.stdin.read()
    try:
        parsed = json.loads(raw_stdin) if raw_stdin.strip() else {}
    except json.JSONDecodeError as exc:
        sys.stdout.write(
            json.dumps({"ok": False, "error": f"invalid JSON on stdin: {exc}"}, ensure_ascii=False) + "\n"
        )
        return 2
    code, payload = execute_installer_request(parsed, InstallerRuntime(root=Path("/"), euid=os.geteuid()))
    sys.stdout.write(json.dumps(payload, ensure_ascii=False) + "\n")
    sys.stdout.flush()
    return code


__all__ = [
    "INFLUXDATA_APT_LIST_PATH",
    "INFLUXDATA_APT_REPO_LINE",
    "INFLUXDATA_GPG_FINGERPRINT",
    "INFLUXDATA_GPG_KEY_URL",
    "INFLUXDATA_KEYRING_PATH",
    "INSTANCE_SCHEMA_VERSION",
    "PROTECTED_PATHS",
    "TOOLKIT_COLLECTORS_DIR",
    "TOOLKIT_CONFIG_DIR",
    "TOOLKIT_CURSOR_DIR",
    "TOOLKIT_FAULT_AFTER_CONFIG_MARKER",
    "TOOLKIT_INSTALLER_COMMANDS",
    "TOOLKIT_INSTANCE_STATE_PATH",
    "TOOLKIT_LOG_DIR",
    "TOOLKIT_MANIFEST_PATH",
    "TOOLKIT_STATE_DIR",
    "TOOLKIT_SYSTEMD_UNIT",
    "TOOLKIT_TELEGRAF_DROPIN_PATH",
    "TOOLKIT_TELEGRAF_MAIN_CONF_PATH",
    "CmdResult",
    "InstallerRuntime",
    "execute_installer_request",
    "is_archive_filename_for_src",
    "main",
    "render_inline_installer_invocation",
    "render_installer_script",
]

if __name__ == "__main__":
    raise SystemExit(main())
