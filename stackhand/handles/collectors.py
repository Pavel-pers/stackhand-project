"""H07. Production stdlib-only Python 3.10+ collector script renderers for Telegraf ``exec`` and ``execd``.

Every rendered script has zero third-party runtime dependencies, emits Influx Line Protocol
compatible with Telegraf 1.40.x (``data_format = "influx"`` -> JSONL via ``outputs.file``),
and enforces the canonical coverage & readiness contracts from:
- ``docs/canon/design/telegraf-profiles.md``
- ``docs/canon/contracts/observation-source.md``
- ``docs/plans/H/H-P4.md`` (``H-P4-T04``, ``H-P4-T05``, ``H-P4-T06``, ``H-P4-T07``)
"""

from __future__ import annotations

from collections.abc import Sequence

from .profiles import (
    DEFAULT_CURSOR_DIR,
    JOURNAL_EXEC_SOURCES,
    TOOLKIT_VERSION,
    ToolkitManifest,
    WebSiteLogSpec,
)

DEFAULT_ADVANCE_INTERVAL_S: float = 300.0
DEFAULT_CRON_DIRS: tuple[str, ...] = (
    "/etc/cron.d",
    "/etc/cron.hourly",
    "/etc/cron.daily",
    "/etc/cron.weekly",
    "/etc/cron.monthly",
)

_INFLUX_ESCAPE_SNIPPET = r'''def esc_tag(val: str) -> str:
    cleaned = val.replace("\n", "_").replace("\r", "_")
    if not cleaned:
        return "unknown"
    return (
        cleaned.replace("\\", "\\\\")
        .replace(",", "\\,")
        .replace("=", "\\=")
        .replace(" ", "\\ ")
    )


def esc_field(val: str) -> str:
    return val.replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ").replace("\r", " ")'''


def _validate_positive_number(value: float, label: str) -> None:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
        raise ValueError(f"{label} должен быть положительным числом.")


def render_dirs_collector(
    watched_dirs: Sequence[str],
    *,
    toolkit_version: str = TOOLKIT_VERSION,
) -> str:
    """Render ``stackhand-dirs.py`` (``inputs.exec``) computing logical sizes of regular files.

    Walks every configured directory with a single non-symlink recursion rule and records
    ``incomplete`` + ``inaccessible_paths`` whenever any subdirectory or file cannot be read.
    """
    dirs_tuple = tuple(watched_dirs)
    for d in dirs_tuple:
        if not isinstance(d, str) or not d.startswith("/") or "\x00" in d:
            raise ValueError(f"Каталог обхода должен быть абсолютным путём Linux: {d!r}.")

    template = r'''#!/usr/bin/env python3
"""Stackhand dirs collector (inputs.exec): logical size sum of regular files with incompleteness flag."""

from __future__ import annotations

import json
import os
import stat
import sys
import time

WATCHED_DIRS = __WATCHED_DIRS__
TOOLKIT_VERSION = __TOOLKIT_VERSION__
MAX_INACCESSIBLE_REPORTED = 50


__INFLUX_ESCAPE_SNIPPET__


def scan_dir(root_path: str) -> tuple[int, int, list[str], int]:
    total_bytes = 0
    file_count = 0
    inaccessible: list[str] = []
    inaccessible_count = 0

    def record_inaccessible(path: str) -> None:
        nonlocal inaccessible_count
        inaccessible_count += 1
        if len(inaccessible) < MAX_INACCESSIBLE_REPORTED:
            inaccessible.append(path)

    if not os.path.isdir(root_path):
        record_inaccessible(root_path)
        return 0, 0, inaccessible, inaccessible_count

    try:
        os.listdir(root_path)
    except OSError:
        record_inaccessible(root_path)
        return 0, 0, inaccessible, inaccessible_count

    def on_err(exc: OSError) -> None:
        target = getattr(exc, "filename", None) or root_path
        record_inaccessible(str(target))

    for cur_root, _dirs, files in os.walk(root_path, followlinks=False, onerror=on_err):
        for fname in files:
            fpath = os.path.join(cur_root, fname)
            try:
                st = os.lstat(fpath)
                if stat.S_ISREG(st.st_mode):
                    total_bytes += int(st.st_size)
                    file_count += 1
            except OSError:
                record_inaccessible(fpath)

    return total_bytes, file_count, inaccessible, inaccessible_count


def main() -> int:
    ts_ns = int(time.time()) * 1_000_000_000
    for dpath in WATCHED_DIRS:
        size_bytes, count, inaccessible, inaccessible_count = scan_dir(dpath)
        inc_bool = "true" if inaccessible_count > 0 else "false"
        inc_json = esc_field(json.dumps(inaccessible, ensure_ascii=False))
        dtag = esc_tag(dpath)
        sys.stdout.write(
            f"dirs,dir={dtag},kind=metric,path={dtag},src=dirs,v={esc_tag(TOOLKIT_VERSION)} "
            f'count={count}i,inaccessible_count={inaccessible_count}i,'
            f'inaccessible_paths="{inc_json}",incomplete={inc_bool},size_bytes={size_bytes}i '
            f"{ts_ns}\n"
        )
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
'''
    return (
        template.replace("__WATCHED_DIRS__", repr(dirs_tuple))
        .replace("__TOOLKIT_VERSION__", repr(toolkit_version))
        .replace("__INFLUX_ESCAPE_SNIPPET__", _INFLUX_ESCAPE_SNIPPET)
    )


def render_jobs_collector(
    *,
    crontab_path: str = "/etc/crontab",
    cron_dirs: Sequence[str] = DEFAULT_CRON_DIRS,
    systemctl_argv: Sequence[str] = ("systemctl", "list-timers", "--all", "--no-legend", "--no-pager"),
    toolkit_version: str = TOOLKIT_VERSION,
) -> str:
    """Render ``stackhand-jobs.py`` (``inputs.exec``) snapshotting cron & systemd timer definitions.

    A complete read that finds zero scheduled jobs emits a valid empty snapshot
    (``jobs_count=0i,jobs_json="[]",snapshot_complete=true``).
    """
    template = r'''#!/usr/bin/env python3
"""Stackhand jobs collector (inputs.exec): snapshot of cron entries and systemd timers."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from typing import Any

CRONTAB_PATH = __CRONTAB_PATH__
CRON_DIRS = __CRON_DIRS__
SYSTEMCTL_ARGV = __SYSTEMCTL_ARGV__
TOOLKIT_VERSION = __TOOLKIT_VERSION__
MAX_SERIALIZED_JOBS = 200


__INFLUX_ESCAPE_SNIPPET__


def _parse_crontab_file(path: str, *, has_user_col: bool) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            for idx, raw in enumerate(fh, start=1):
                line = raw.strip()
                if not line or line.startswith("#"):
                    continue
                first_tok = line.split()[0]
                if "=" in first_tok and not first_tok.startswith("@"):
                    continue
                if first_tok.startswith("@"):
                    parts = line.split(None, 2 if has_user_col else 1)
                    schedule = parts[0]
                    cmd = parts[-1] if len(parts) >= 2 else ""
                else:
                    min_cols = 7 if has_user_col else 6
                    parts = line.split(None, min_cols - 1)
                    if len(parts) < min_cols:
                        continue
                    schedule = " ".join(parts[:5])
                    cmd = parts[6] if has_user_col else parts[5]
                items.append(
                    {
                        "name": f"{os.path.basename(path)}:{idx}",
                        "schedule": schedule,
                        "target": cmd[:200],
                        "source": path,
                    }
                )
    except OSError:
        return items
    return items


def collect_jobs() -> list[dict[str, Any]]:
    jobs: list[dict[str, Any]] = []

    if CRONTAB_PATH and os.path.isfile(CRONTAB_PATH):
        jobs.extend(_parse_crontab_file(CRONTAB_PATH, has_user_col=True))

    periodic_map = {
        "cron.hourly": "@hourly",
        "cron.daily": "@daily",
        "cron.weekly": "@weekly",
        "cron.monthly": "@monthly",
    }

    for cdir in CRON_DIRS:
        if not os.path.isdir(cdir):
            continue
        base = os.path.basename(cdir.rstrip("/"))
        try:
            names = sorted(os.listdir(cdir))
        except OSError:
            continue
        for name in names:
            if name.startswith(".") or name == ".placeholder":
                continue
            full = os.path.join(cdir, name)
            if not os.path.isfile(full):
                continue
            if base == "cron.d":
                jobs.extend(_parse_crontab_file(full, has_user_col=True))
            else:
                jobs.append(
                    {
                        "name": name,
                        "schedule": periodic_map.get(base, base),
                        "target": full,
                        "source": cdir,
                    }
                )

    if SYSTEMCTL_ARGV:
        try:
            proc = subprocess.run(
                list(SYSTEMCTL_ARGV),
                capture_output=True,
                text=True,
                check=False,
                timeout=10,
            )
            if proc.returncode == 0:
                for line in proc.stdout.splitlines():
                    parts = line.split()
                    timer_name = ""
                    activates = ""
                    for idx, tok in enumerate(parts):
                        if tok.endswith(".timer"):
                            timer_name = tok
                            if idx + 1 < len(parts):
                                activates = parts[idx + 1]
                            break
                    if timer_name:
                        jobs.append(
                            {
                                "name": timer_name,
                                "schedule": "systemd-timer",
                                "target": activates or timer_name,
                                "source": "systemd-timer",
                            }
                        )
        except (OSError, subprocess.SubprocessError):
            pass

    return jobs


def main() -> int:
    jobs = collect_jobs()
    ts_ns = int(time.time()) * 1_000_000_000
    payload = esc_field(json.dumps(jobs[:MAX_SERIALIZED_JOBS], ensure_ascii=False))
    sys.stdout.write(
        f"jobs,kind=snapshot,src=jobs,v={esc_tag(TOOLKIT_VERSION)} "
        f'jobs_count={len(jobs)}i,jobs_json="{payload}",snapshot_complete=true '
        f"{ts_ns}\n"
    )
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
'''
    return (
        template.replace("__CRONTAB_PATH__", repr(crontab_path))
        .replace("__CRON_DIRS__", repr(tuple(cron_dirs)))
        .replace("__SYSTEMCTL_ARGV__", repr(tuple(systemctl_argv)))
        .replace("__TOOLKIT_VERSION__", repr(toolkit_version))
        .replace("__INFLUX_ESCAPE_SNIPPET__", _INFLUX_ESCAPE_SNIPPET)
    )


def render_backup_files_collector(
    backup_dirs: Sequence[str],
    *,
    toolkit_version: str = TOOLKIT_VERSION,
) -> str:
    """Render ``stackhand-backup-files.py`` (``inputs.exec``) for configured backup directories.

    Contract (``H-P4-T04`` & ``telegraf-profiles.md``):
    - Readable empty directory -> valid snapshot (``status="ok", file_count=0i, files_json="[]"``).
    - Readable populated directory -> name, size in bytes, and Unix UTC ``mtime`` for every regular file.
    - Unreadable / permission-denied / missing directory -> error to stderr, NO valid snapshot emitted
      for that directory, and non-zero exit code so the input remains unconfirmed.
    """
    dirs_tuple = tuple(backup_dirs)
    for d in dirs_tuple:
        if not isinstance(d, str) or not d.startswith("/") or "\x00" in d:
            raise ValueError(f"Каталог бэкапов должен быть абсолютным путём Linux: {d!r}.")

    template = r'''#!/usr/bin/env python3
"""Stackhand backup_files collector (inputs.exec): dated snapshots of configured backup directories."""

from __future__ import annotations

import json
import os
import stat
import sys
import time
from typing import Any

BACKUP_DIRS = __BACKUP_DIRS__
TOOLKIT_VERSION = __TOOLKIT_VERSION__
MAX_SERIALIZED_FILES = 200


__INFLUX_ESCAPE_SNIPPET__


def scan_backup_dir(root_path: str) -> list[dict[str, Any]]:
    if not os.path.exists(root_path):
        raise FileNotFoundError(f"Каталог бэкапов не найден: {root_path}")
    if not os.path.isdir(root_path):
        raise NotADirectoryError(f"Путь бэкапов не является каталогом: {root_path}")

    # Verify root directory listing succeeds before walking (raises PermissionError on chmod 000).
    os.listdir(root_path)

    walk_error: OSError | None = None

    def on_err(exc: OSError) -> None:
        nonlocal walk_error
        if walk_error is None:
            walk_error = exc

    files: list[dict[str, Any]] = []
    for cur_root, _dirs, filenames in os.walk(root_path, followlinks=False, onerror=on_err):
        if walk_error is not None:
            raise walk_error
        for fname in sorted(filenames):
            fpath = os.path.join(cur_root, fname)
            st = os.lstat(fpath)
            if stat.S_ISREG(st.st_mode):
                rel = os.path.relpath(fpath, root_path)
                files.append(
                    {
                        "name": rel,
                        "path": fpath,
                        "size_bytes": int(st.st_size),
                        "mtime": int(st.st_mtime),
                    }
                )

    if walk_error is not None:
        raise walk_error

    files.sort(key=lambda item: (-int(item["mtime"]), str(item["name"])))
    return files


def main() -> int:
    ts_ns = int(time.time()) * 1_000_000_000
    had_error = False

    for dpath in BACKUP_DIRS:
        try:
            files = scan_backup_dir(dpath)
        except OSError as exc:
            sys.stderr.write(f"stackhand-backup-files: failed to read {dpath}: {exc}\n")
            had_error = True
            continue

        total_bytes = sum(int(item["size_bytes"]) for item in files)
        payload = esc_field(json.dumps(files[:MAX_SERIALIZED_FILES], ensure_ascii=False))
        dtag = esc_tag(dpath)
        extra = f",latest_mtime={int(files[0]['mtime'])}i" if files else ""
        sys.stdout.write(
            f"backup_files,kind=snapshot,path={dtag},src=backup_files,target={dtag},"
            f"v={esc_tag(TOOLKIT_VERSION)} "
            f'file_count={len(files)}i,files_json="{payload}"{extra},status="ok",total_bytes={total_bytes}i '
            f"{ts_ns}\n"
        )

    sys.stdout.flush()
    return 1 if had_error else 0


if __name__ == "__main__":
    raise SystemExit(main())
'''
    return (
        template.replace("__BACKUP_DIRS__", repr(dirs_tuple))
        .replace("__TOOLKIT_VERSION__", repr(toolkit_version))
        .replace("__INFLUX_ESCAPE_SNIPPET__", _INFLUX_ESCAPE_SNIPPET)
    )


def render_journal_execd_collector(
    enabled_streams: Sequence[str] = JOURNAL_EXEC_SOURCES,
    *,
    cursor_dir: str = DEFAULT_CURSOR_DIR,
    advance_interval_s: float = DEFAULT_ADVANCE_INTERVAL_S,
    journalctl_bin: str = "journalctl",
    toolkit_version: str = TOOLKIT_VERSION,
) -> str:
    """Render ``stackhand-journal-execd.py`` (``inputs.execd``) for journald event streams.

    Serves any subset of ``("services", "auth", "log_errors", "job_runs")`` with:
    - Per-stream cursor persistence under ``cursor_dir``;
    - Exact saved-cursor verification via ``journalctl --cursor=<saved> -n 1 -o json``
      (if the returned ``__CURSOR`` differs from ``saved``, emits ``coverage/gap`` then fresh
      ``coverage/open`` without stitching continuity — ``H-P4-T07``);
    - Immediate ``coverage/open`` on initial start confirming journald cursor or empty EOF (``H-P4-T05``);
    - Periodic ``coverage/advance`` across quiet windows;
    - Preserved original ``event_ts``, ``priority``, ``unit``, and ``cursor``;
    - Non-blocking ``select.select`` loop with immediate child ``journalctl`` termination on ``SIGTERM``.
    """
    streams = tuple(dict.fromkeys(enabled_streams))
    if not streams:
        raise ValueError("Список потоков journald не может быть пустым.")
    unknown = [s for s in streams if s not in JOURNAL_EXEC_SOURCES]
    if unknown:
        raise ValueError(f"Неизвестные потоки journald: {unknown}.")
    if not isinstance(cursor_dir, str) or not cursor_dir.startswith("/") or "\x00" in cursor_dir:
        raise ValueError(f"cursor_dir должен быть абсолютным путём Linux: {cursor_dir!r}.")
    _validate_positive_number(advance_interval_s, "advance_interval_s")

    template = r'''#!/usr/bin/env python3
"""Stackhand journald execd collector: services, auth, log_errors, job_runs with strict cursor coverage."""

from __future__ import annotations

import json
import os
import re
import select
import signal
import subprocess
import sys
import time
from typing import Any

ENABLED_STREAMS = __ENABLED_STREAMS__
CURSOR_DIR = __CURSOR_DIR__
ADVANCE_INTERVAL_S = __ADVANCE_INTERVAL_S__
JOURNALCTL_BIN = __JOURNALCTL_BIN__
TOOLKIT_VERSION = __TOOLKIT_VERSION__

RUNNING = True
CHILD_PROC: subprocess.Popen[bytes] | None = None

_AUTH_IDENTIFIERS = frozenset({"sshd", "sudo", "login", "su", "systemd-logind", "passwd", "chpasswd"})
_AUTH_UNITS = frozenset({"ssh.service", "sshd.service", "systemd-logind.service"})
_SERVICE_MSG_PATTERNS = (
    ("restarting", ("Scheduled restart job", "Restarting ")),
    ("failed", ("Entered failed state", "Failed with result", "Failed to start", "Main process exited, code=exited, status=")),
    ("started", ("Started ",)),
    ("stopped", ("Stopped ", "Deactivated successfully")),
    ("reloaded", ("Reloaded ",)),
)
_SSH_ACCEPTED_RE = re.compile(
    r"Accepted\s+(?P<method>\S+)\s+for\s+(?P<user>\S+)\s+from\s+(?P<addr>\S+)"
)
_SSH_FAILED_RE = re.compile(
    r"Failed\s+(?P<method>\S+)\s+for\s+(?:invalid user\s+)?(?P<user>\S+)\s+from\s+(?P<addr>\S+)"
)
_SSH_INVALID_RE = re.compile(r"Invalid user\s+(?P<user>\S+)\s+from\s+(?P<addr>\S+)")
_SUDO_RE = re.compile(r"^\s*(?P<user>[A-Za-z0-9_.-]+)\s*:\s+.*COMMAND=")
_CRON_CMD_RE = re.compile(r"\((?P<user>[^)]+)\)\s+CMD\s+\((?P<cmd>.+)\)")


def _stop(_sig: int, _frame: Any) -> None:
    global RUNNING
    RUNNING = False
    if CHILD_PROC is not None and CHILD_PROC.poll() is None:
        try:
            CHILD_PROC.terminate()
        except OSError:
            pass


__INFLUX_ESCAPE_SNIPPET__


def _cursor_file(src: str) -> str:
    return os.path.join(CURSOR_DIR, f"{src}.cursor")


def _load_saved_cursor(src: str) -> tuple[str, int] | None:
    path = _cursor_file(src)
    if not os.path.isfile(path):
        return None
    try:
        with open(path, encoding="utf-8") as fh:
            raw = fh.read().strip()
        if not raw:
            return None
        if raw.startswith("{"):
            data = json.loads(raw)
            cur = str(data.get("cursor") or "").strip()
            ts = int(data.get("ts") or 0)
            if cur and ts > 0:
                return cur, ts
            return None
        mtime = int(os.path.getmtime(path))
        return raw, mtime if mtime > 0 else int(time.time())
    except (OSError, ValueError, json.JSONDecodeError):
        return None


def _save_cursor(src: str, cursor: str, ts_s: int) -> None:
    try:
        os.makedirs(CURSOR_DIR, exist_ok=True)
        target = _cursor_file(src)
        tmp = f"{target}.tmp.{os.getpid()}"
        with open(tmp, "w", encoding="utf-8") as fh:
            fh.write(json.dumps({"cursor": cursor, "ts": ts_s}, ensure_ascii=False) + "\n")
        os.replace(tmp, target)
    except OSError as exc:
        sys.stderr.write(f"stackhand-journal-execd: warning saving cursor for {src}: {exc}\n")


def _parse_first_cursor(stdout: str) -> str | None:
    cursor: str | None = None
    for line in stdout.splitlines():
        s = line.strip()
        if not s:
            continue
        if s.startswith("{"):
            try:
                obj = json.loads(s)
                if isinstance(obj, dict) and obj.get("__CURSOR"):
                    return str(obj["__CURSOR"])
            except json.JSONDecodeError:
                pass
        elif s.startswith("-- cursor:"):
            cursor = s.split(":", 1)[1].strip()
    return cursor


def read_head_cursor() -> str | None:
    try:
        proc = subprocess.run(
            [JOURNALCTL_BIN, "--no-pager", "-n", "1", "--show-cursor", "-o", "json"],
            capture_output=True,
            text=True,
            check=False,
            timeout=10,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        sys.stderr.write(f"stackhand-journal-execd: journalctl failed: {exc}\n")
        return None
    if proc.returncode != 0:
        sys.stderr.write(f"stackhand-journal-execd: journalctl rc={proc.returncode}: {proc.stderr.strip()}\n")
        return None
    cursor = _parse_first_cursor(proc.stdout)
    return cursor if cursor else "eof"


def verify_exact_cursor(saved_cursor: str) -> bool:
    if not saved_cursor or saved_cursor == "eof":
        return False
    try:
        proc = subprocess.run(
            [JOURNALCTL_BIN, "--no-pager", f"--cursor={saved_cursor}", "-n", "1", "-o", "json"],
            capture_output=True,
            text=True,
            check=False,
            timeout=10,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    if proc.returncode != 0:
        return False
    returned = _parse_first_cursor(proc.stdout)
    return returned == saved_cursor


def emit_coverage(
    src: str,
    state: str,
    from_ts: int,
    through_ts: int,
    *,
    position: str | None = None,
    reason: str | None = None,
) -> None:
    fields = [
        f"from={from_ts}i",
        'record_class="coverage"',
        f'state="{state}"',
        f"through={through_ts}i",
    ]
    if position is not None:
        fields.append(f'position="{esc_field(position)}"')
    if reason is not None:
        fields.append(f'reason="{esc_field(reason)}"')
    ts_ns = through_ts * 1_000_000_000
    sys.stdout.write(
        f"coverage,kind=event,src={esc_tag(src)},v={esc_tag(TOOLKIT_VERSION)} "
        f"{','.join(fields)} {ts_ns}\n"
    )
    sys.stdout.flush()


def _extract_event_ts(entry: dict[str, Any]) -> int:
    raw_us = entry.get("__REALTIME_TIMESTAMP")
    if raw_us is not None:
        try:
            sec = int(str(raw_us)) // 1_000_000
            if sec > 0:
                return sec
        except (TypeError, ValueError):
            pass
    return int(time.time())


def _extract_message(entry: dict[str, Any]) -> str:
    msg = entry.get("MESSAGE")
    if isinstance(msg, str):
        return msg
    if isinstance(msg, list):
        try:
            return bytes(int(b) & 0xFF for b in msg).decode("utf-8", errors="replace")
        except (TypeError, ValueError):
            return str(msg)
    return "" if msg is None else str(msg)


def _route_entry(entry: dict[str, Any], stream_set: frozenset[str]) -> None:
    ev_ts = _extract_event_ts(entry)
    ev_ns = ev_ts * 1_000_000_000
    cursor = str(entry.get("__CURSOR") or "")
    msg = _extract_message(entry)
    msg_short = esc_field(msg[:300])
    cursor_esc = esc_field(cursor)
    unit = str(entry.get("UNIT") or entry.get("_SYSTEMD_UNIT") or entry.get("SYSLOG_IDENTIFIER") or "system")
    unit_tag = esc_tag(unit)
    unit_field = esc_field(unit)
    ident = str(entry.get("SYSLOG_IDENTIFIER") or "")
    vtag = esc_tag(TOOLKIT_VERSION)

    # 1. log_errors: original PRIORITY 0..3
    if "log_errors" in stream_set:
        prio_raw = entry.get("PRIORITY")
        try:
            prio = int(prio_raw) if prio_raw is not None else 6
        except (TypeError, ValueError):
            prio = 6
        if 0 <= prio <= 3:
            sys.stdout.write(
                f"log_error,kind=event,src=log_errors,unit={unit_tag},v={vtag} "
                f'cursor="{cursor_esc}",event_ts={ev_ts}i,message="{msg_short}",'
                f'priority={prio}i,service="{unit_field}",unit="{unit_field}" {ev_ns}\n'
            )
            sys.stdout.flush()

    # 2. services: systemd service lifecycle transitions
    if "services" in stream_set:
        is_systemd_mgr = (
            ident == "systemd"
            or str(entry.get("_SYSTEMD_UNIT") or "") == "init.scope"
            or bool(entry.get("UNIT"))
        )
        if is_systemd_mgr and msg:
            transition: str | None = None
            for kind_name, prefixes in _SERVICE_MSG_PATTERNS:
                if any(p in msg for p in prefixes):
                    transition = kind_name
                    break
            if transition is not None:
                svc_unit = str(entry.get("UNIT") or entry.get("USER_UNIT") or unit)
                sys.stdout.write(
                    f"service_event,kind=event,src=services,transition={esc_tag(transition)},"
                    f"unit={esc_tag(svc_unit)},v={vtag} "
                    f'cursor="{cursor_esc}",event_ts={ev_ts}i,message="{msg_short}",'
                    f'transition="{esc_field(transition)}",unit="{esc_field(svc_unit)}" {ev_ns}\n'
                )
                sys.stdout.flush()

    # 3. auth: authentication attempts (success / failed)
    if "auth" in stream_set:
        facility = str(entry.get("SYSLOG_FACILITY") or "")
        is_auth = (
            ident in _AUTH_IDENTIFIERS
            or str(entry.get("_SYSTEMD_UNIT") or "") in _AUTH_UNITS
            or facility in ("4", "10")
        )
        if is_auth and msg:
            outcome: str | None = None
            user = ""
            remote_addr = ""
            method = ""
            m_acc = _SSH_ACCEPTED_RE.search(msg)
            m_fail = _SSH_FAILED_RE.search(msg)
            m_inv = _SSH_INVALID_RE.search(msg)
            m_sudo = _SUDO_RE.search(msg) if ident == "sudo" else None
            if m_acc:
                outcome = "success"
                method = m_acc.group("method")
                user = m_acc.group("user")
                remote_addr = m_acc.group("addr")
            elif m_fail:
                outcome = "failed"
                method = m_fail.group("method")
                user = m_fail.group("user")
                remote_addr = m_fail.group("addr")
            elif m_inv:
                outcome = "failed"
                method = "ssh"
                user = m_inv.group("user")
                remote_addr = m_inv.group("addr")
            elif m_sudo:
                outcome = "success"
                method = "sudo"
                user = m_sudo.group("user")
            elif "authentication failure" in msg.lower() or "failed password" in msg.lower():
                outcome = "failed"
                method = ident or "pam"
            elif "session opened for user" in msg.lower():
                outcome = "success"
                method = ident or "pam"

            if outcome is not None:
                user_val = user or "unknown"
                ip_val = remote_addr or "local"
                sys.stdout.write(
                    f"auth_event,kind=event,outcome={esc_tag(outcome)},src=auth,v={vtag} "
                    f'cursor="{cursor_esc}",event_ts={ev_ts}i,message="{msg_short}",'
                    f'method="{esc_field(method)}",outcome="{outcome}",'
                    f'remote_addr="{esc_field(remote_addr)}",remote_ip="{esc_field(ip_val)}",'
                    f'result="{outcome}",user="{esc_field(user_val)}" {ev_ns}\n'
                )
                sys.stdout.flush()

    # 4. job_runs: cron & timer-triggered executions
    if "job_runs" in stream_set and msg:
        m_cron = _CRON_CMD_RE.search(msg) if ident.lower() in ("cron", "crond", "anacron") else None
        is_timer = str(entry.get("UNIT") or "").endswith(".timer") or str(entry.get("_SYSTEMD_UNIT") or "").endswith(".timer")
        if m_cron:
            job_cmd = m_cron.group("cmd").strip()[:200]
            sys.stdout.write(
                f"job_run,action=start,kind=event,src=job_runs,v={vtag} "
                f'action="start",cursor="{cursor_esc}",event_ts={ev_ts}i,'
                f'job="{esc_field(job_cmd)}",message="{msg_short}",started_at={ev_ts}i,'
                f'unit="{unit_field}" {ev_ns}\n'
            )
            sys.stdout.flush()
        elif is_timer:
            action = "failed" if "failed" in msg.lower() else ("finish" if "finished" in msg.lower() or "succeeded" in msg.lower() else "start")
            sys.stdout.write(
                f"job_run,action={action},kind=event,src=job_runs,v={vtag} "
                f'action="{action}",cursor="{cursor_esc}",event_ts={ev_ts}i,'
                f'job="{unit_field}",message="{msg_short}",started_at={ev_ts}i,'
                f'unit="{unit_field}" {ev_ns}\n'
            )
            sys.stdout.flush()


def main() -> int:
    global CHILD_PROC
    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)

    head_cursor = read_head_cursor()
    if head_cursor is None:
        return 1

    now_s = int(time.time())
    last_ts: dict[str, int] = {}
    intact_cursors: list[str] = []
    all_intact = True

    for src in ENABLED_STREAMS:
        saved = _load_saved_cursor(src)
        if saved is None:
            all_intact = False
            emit_coverage(src, "open", now_s, now_s, position=f"journald:{head_cursor}")
            _save_cursor(src, head_cursor, now_s)
            last_ts[src] = now_s
        else:
            saved_cursor, saved_ts = saved
            if saved_cursor == "eof" and head_cursor == "eof":
                if now_s >= saved_ts:
                    emit_coverage(src, "advance", saved_ts, now_s, position="journald:eof")
                _save_cursor(src, "eof", now_s)
                last_ts[src] = now_s
            elif verify_exact_cursor(saved_cursor):
                intact_cursors.append(saved_cursor)
                end_ts = max(saved_ts, now_s)
                emit_coverage(src, "advance", saved_ts, end_ts, position=f"journald:{head_cursor}")
                _save_cursor(src, head_cursor, end_ts)
                last_ts[src] = end_ts
            else:
                all_intact = False
                gap_end = max(saved_ts, now_s)
                emit_coverage(
                    src,
                    "gap",
                    saved_ts,
                    gap_end,
                    reason="Сохранённый курсор journald утрачен; непрерывность не подтверждена.",
                )
                emit_coverage(src, "open", gap_end, gap_end, position=f"journald:{head_cursor}")
                _save_cursor(src, head_cursor, gap_end)
                last_ts[src] = gap_end

    if all_intact and intact_cursors and len(set(intact_cursors)) == 1:
        follow_argv = [JOURNALCTL_BIN, "--follow", f"--after-cursor={intact_cursors[0]}", "-o", "json"]
    else:
        follow_argv = [JOURNALCTL_BIN, "--follow", "--lines=0", "-o", "json"]

    proc = subprocess.Popen(
        follow_argv,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        bufsize=0,
    )
    CHILD_PROC = proc

    stream_set = frozenset(ENABLED_STREAMS)
    current_cursor = head_cursor
    next_advance_mono = time.monotonic() + float(ADVANCE_INTERVAL_S)
    read_buf = bytearray()

    try:
        while RUNNING:
            if proc.stdout is not None:
                fd = proc.stdout.fileno()
                ready, _, _ = select.select([fd], [], [], 0.2)
                if ready:
                    chunk = os.read(fd, 4096)
                    if chunk:
                        read_buf.extend(chunk)
                        while b"\n" in read_buf:
                            raw_line, _, rest = read_buf.partition(b"\n")
                            read_buf = bytearray(rest)
                            line = raw_line.decode("utf-8", errors="replace").strip()
                            if not line:
                                continue
                            try:
                                entry = json.loads(line)
                            except json.JSONDecodeError:
                                entry = None
                            if isinstance(entry, dict):
                                if entry.get("__CURSOR"):
                                    current_cursor = str(entry["__CURSOR"])
                                _route_entry(entry, stream_set)
                    elif proc.poll() is not None and RUNNING:
                        now_s = int(time.time())
                        for src in ENABLED_STREAMS:
                            emit_coverage(
                                src,
                                "gap",
                                last_ts[src],
                                max(last_ts[src], now_s),
                                reason="Процесс чтения journald завершился неожиданно; непрерывность не подтверждена.",
                            )
                        return 1

            if proc.poll() is not None and not read_buf:
                if RUNNING:
                    now_s = int(time.time())
                    for src in ENABLED_STREAMS:
                        emit_coverage(
                            src,
                            "gap",
                            last_ts[src],
                            max(last_ts[src], now_s),
                            reason="Процесс чтения journald завершился неожиданно; непрерывность не подтверждена.",
                        )
                    return 1
                break

            now_mono = time.monotonic()
            if now_mono >= next_advance_mono:
                now_s = int(time.time())
                for src in ENABLED_STREAMS:
                    end_ts = max(last_ts[src], now_s)
                    emit_coverage(src, "advance", last_ts[src], end_ts, position=f"journald:{current_cursor}")
                    _save_cursor(src, current_cursor, end_ts)
                    last_ts[src] = end_ts
                next_advance_mono = now_mono + float(ADVANCE_INTERVAL_S)
    finally:
        for src in ENABLED_STREAMS:
            _save_cursor(src, current_cursor, last_ts.get(src, int(time.time())))
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=1)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
'''
    return (
        template.replace("__ENABLED_STREAMS__", repr(streams))
        .replace("__CURSOR_DIR__", repr(cursor_dir))
        .replace("__ADVANCE_INTERVAL_S__", repr(float(advance_interval_s)))
        .replace("__JOURNALCTL_BIN__", repr(journalctl_bin))
        .replace("__TOOLKIT_VERSION__", repr(toolkit_version))
        .replace("__INFLUX_ESCAPE_SNIPPET__", _INFLUX_ESCAPE_SNIPPET)
    )


def render_web_errors_execd_collector(
    web_error_logs: Sequence[WebSiteLogSpec],
    *,
    cursor_dir: str = DEFAULT_CURSOR_DIR,
    advance_interval_s: float = DEFAULT_ADVANCE_INTERVAL_S,
    poll_interval_s: float = 0.25,
    toolkit_version: str = TOOLKIT_VERSION,
) -> str:
    """Render ``stackhand-web-errors-execd.py`` (``inputs.execd``) for 1..N web logs.

    Contract (``H-P4-T05``, ``H-P4-T06``):
    - Every domain and coverage line carries ``tags.site`` AND ``tags.input``.
    - Opens each file to EOF on start (empty file -> ``file-<inode>@0``) and emits ``coverage/open``.
    - Tracks ``(dev, inode, offset)`` persistently under ``cursor_dir``.
    - Detects file replacement or truncation on rotation and emits ``coverage/gap`` (even with 0
      HTTP errors) followed by a fresh ``coverage/open`` on the new file.
    - Extracts HTTP status ``400..599``, URL, method, original ``event_ts``, and ``source_pos``.
    """
    logs_payload = tuple((spec.site, spec.input_id, spec.path, spec.log_format) for spec in web_error_logs)
    if not logs_payload:
        raise ValueError("Список журналов web_error_logs не может быть пустым.")
    if not isinstance(cursor_dir, str) or not cursor_dir.startswith("/") or "\x00" in cursor_dir:
        raise ValueError(f"cursor_dir должен быть абсолютным путём Linux: {cursor_dir!r}.")
    _validate_positive_number(advance_interval_s, "advance_interval_s")
    _validate_positive_number(poll_interval_s, "poll_interval_s")

    template = r'''#!/usr/bin/env python3
"""Stackhand web_errors execd collector: multi-input HTTP status reader with rotation gap detection."""

from __future__ import annotations

import json
import os
import re
import signal
import sys
import time
from datetime import datetime, timezone
from typing import IO, Any

WEB_ERROR_LOGS = __WEB_ERROR_LOGS__
CURSOR_DIR = __CURSOR_DIR__
ADVANCE_INTERVAL_S = __ADVANCE_INTERVAL_S__
POLL_INTERVAL_S = __POLL_INTERVAL_S__
TOOLKIT_VERSION = __TOOLKIT_VERSION__

RUNNING = True

# Standard nginx / Apache combined & common access log line
_CLF_RE = re.compile(
    r'^(?P<ip>\S+)\s+\S+\s+\S+\s+\[(?P<time>[^\]]+)\]\s+'
    r'"(?P<method>[A-Z]+)\s+(?P<url>\S+)(?:\s+HTTP/[^"]+)?"\s+'
    r'(?P<status>\d{3})\s+'
)
_FALLBACK_STATUS_RE = re.compile(r'"(?P<method>[A-Z]+)\s+(?P<url>\S+)[^"]*"\s+(?P<status>\d{3})\b')
_ERROR_STATUS_RE = re.compile(
    r'(?:status[=:\s]+|HTTP/\d\.\d["\s]+)(?P<status>[45]\d{2})\b'
)
_ERROR_URL_RE = re.compile(r'request:\s+"(?P<method>[A-Z]+)\s+(?P<url>\S+)')


def _stop(_sig: int, _frame: Any) -> None:
    global RUNNING
    RUNNING = False


__INFLUX_ESCAPE_SNIPPET__


def _safe_id(input_id: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", input_id)


def _state_path(input_id: str) -> str:
    return os.path.join(CURSOR_DIR, f"web-errors-{_safe_id(input_id)}.json")


def _load_state(input_id: str) -> dict[str, int] | None:
    path = _state_path(input_id)
    if not os.path.isfile(path):
        return None
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.loads(fh.read())
        if not isinstance(data, dict):
            return None
        return {
            "dev": int(data["dev"]),
            "inode": int(data["inode"]),
            "offset": int(data["offset"]),
            "ts": int(data["ts"]),
        }
    except (OSError, KeyError, TypeError, ValueError, json.JSONDecodeError):
        return None


def _save_state(input_id: str, dev: int, inode: int, offset: int, ts_s: int) -> None:
    try:
        os.makedirs(CURSOR_DIR, exist_ok=True)
        target = _state_path(input_id)
        tmp = f"{target}.tmp.{os.getpid()}"
        payload = {"dev": dev, "inode": inode, "offset": offset, "ts": ts_s}
        with open(tmp, "w", encoding="utf-8") as fh:
            fh.write(json.dumps(payload, ensure_ascii=False) + "\n")
        os.replace(tmp, target)
    except OSError as exc:
        sys.stderr.write(f"stackhand-web-errors-execd: warning saving state for {input_id}: {exc}\n")


def emit_coverage(
    site: str,
    input_id: str,
    state: str,
    from_ts: int,
    through_ts: int,
    *,
    position: str | None = None,
    reason: str | None = None,
) -> None:
    fields = [
        f"from={from_ts}i",
        'record_class="coverage"',
        f'state="{state}"',
        f"through={through_ts}i",
    ]
    if position is not None:
        fields.append(f'position="{esc_field(position)}"')
    if reason is not None:
        fields.append(f'reason="{esc_field(reason)}"')
    ts_ns = through_ts * 1_000_000_000
    sys.stdout.write(
        f"coverage,input={esc_tag(input_id)},kind=event,site={esc_tag(site)},"
        f"src=web_errors,v={esc_tag(TOOLKIT_VERSION)} "
        f"{','.join(fields)} {ts_ns}\n"
    )
    sys.stdout.flush()


def _parse_clf_ts(raw_time: str) -> int:
    try:
        dt = datetime.strptime(raw_time.strip(), "%d/%b/%Y:%H:%M:%S %z")
        return int(dt.astimezone(timezone.utc).timestamp())
    except ValueError:
        return int(time.time())


def _parse_log_line(text: str, log_format: str) -> tuple[int, str, str, int] | None:
    if log_format in ("nginx_access", "apache_access"):
        m = _CLF_RE.search(text)
        if m:
            status = int(m.group("status"))
            if 400 <= status <= 599:
                ev_ts = _parse_clf_ts(m.group("time"))
                return status, m.group("url"), m.group("method"), ev_ts
            return None
        m2 = _FALLBACK_STATUS_RE.search(text)
        if m2:
            status = int(m2.group("status"))
            if 400 <= status <= 599:
                return status, m2.group("url"), m2.group("method"), int(time.time())
        return None

    # error_with_status: only count lines carrying an explicit HTTP status 400..599
    m_err = _ERROR_STATUS_RE.search(text)
    if not m_err:
        return None
    status = int(m_err.group("status"))
    m_url = _ERROR_URL_RE.search(text)
    url = m_url.group("url") if m_url else ""
    method = m_url.group("method") if m_url else ""
    return status, url, method, int(time.time())


class WatchedWebLog:
    def __init__(self, site: str, input_id: str, path: str, log_format: str) -> None:
        self.site = site
        self.input_id = input_id
        self.path = path
        self.log_format = log_format
        self.fh: IO[bytes] | None = None
        self.dev: int = 0
        self.inode: int = 0
        self.offset: int = 0
        self.last_ts: int = 0

    def open_initial(self) -> bool:
        try:
            fh = open(self.path, "rb")
        except OSError as exc:
            sys.stderr.write(f"stackhand-web-errors-execd: cannot open {self.path}: {exc}\n")
            return False

        st = os.fstat(fh.fileno())
        self.fh = fh
        self.dev = int(st.st_dev)
        self.inode = int(st.st_ino)
        now_s = int(time.time())
        saved = _load_state(self.input_id)

        if saved is not None:
            if saved["dev"] == self.dev and saved["inode"] == self.inode and saved["offset"] <= int(st.st_size):
                fh.seek(saved["offset"])
                self.offset = saved["offset"]
                self.drain_lines()
                end_ts = max(saved["ts"], now_s)
                emit_coverage(
                    self.site,
                    self.input_id,
                    "advance",
                    saved["ts"],
                    end_ts,
                    position=f"file-{self.inode}@{self.offset}",
                )
                self.last_ts = end_ts
                _save_state(self.input_id, self.dev, self.inode, self.offset, self.last_ts)
                return True

            # Saved file identity or offset lost across rotation/truncation
            gap_end = max(saved["ts"], now_s)
            emit_coverage(
                self.site,
                self.input_id,
                "gap",
                saved["ts"],
                gap_end,
                reason="Позиция файла утрачена при ротации; непрерывность не подтверждена.",
            )
            fh.seek(0, os.SEEK_END)
            self.offset = fh.tell()
            emit_coverage(
                self.site,
                self.input_id,
                "open",
                gap_end,
                gap_end,
                position=f"file-{self.inode}@{self.offset}",
            )
            self.last_ts = gap_end
            _save_state(self.input_id, self.dev, self.inode, self.offset, self.last_ts)
            return True

        # Fresh start: read/seek to EOF (0 on empty file -> file-<inode>@0)
        fh.seek(0, os.SEEK_END)
        self.offset = fh.tell()
        emit_coverage(
            self.site,
            self.input_id,
            "open",
            now_s,
            now_s,
            position=f"file-{self.inode}@{self.offset}",
        )
        self.last_ts = now_s
        _save_state(self.input_id, self.dev, self.inode, self.offset, self.last_ts)
        return True

    def drain_lines(self) -> None:
        if self.fh is None:
            return
        while True:
            line_start = self.fh.tell()
            raw = self.fh.readline()
            if not raw:
                break
            if not raw.endswith(b"\n"):
                # Incomplete write in progress; wait for newline on next tick
                self.fh.seek(line_start)
                break
            self.offset = self.fh.tell()
            text = raw.decode("utf-8", errors="replace").strip()
            if not text:
                continue
            parsed = _parse_log_line(text, self.log_format)
            if parsed is None:
                continue
            status, url, method, ev_ts = parsed
            ev_ns = ev_ts * 1_000_000_000
            source_pos = f"file-{self.inode}@{line_start}"
            sys.stdout.write(
                f"web_error,input={esc_tag(self.input_id)},kind=event,site={esc_tag(self.site)},"
                f"src=web_errors,v={esc_tag(TOOLKIT_VERSION)} "
                f'event_ts={ev_ts}i,method="{esc_field(method)}",'
                f'source_pos="{esc_field(source_pos)}",status={status}i,url="{esc_field(url)}" '
                f"{ev_ns}\n"
            )
            sys.stdout.flush()

    def check_rotation(self) -> None:
        if self.fh is None:
            self.open_initial()
            return
        try:
            st = os.stat(self.path)
        except FileNotFoundError:
            return
        except OSError:
            return

        replaced = (int(st.st_dev), int(st.st_ino)) != (self.dev, self.inode)
        truncated = (not replaced) and int(st.st_size) < self.offset
        if not replaced and not truncated:
            return

        now_s = int(time.time())
        gap_end = max(self.last_ts, now_s)
        reason = (
            "Позиция файла утрачена при ротации; непрерывность не подтверждена."
            if replaced
            else "Позиция файла утрачена при ротации (усечение файла); непрерывность не подтверждена."
        )
        emit_coverage(self.site, self.input_id, "gap", self.last_ts, gap_end, reason=reason)

        try:
            self.fh.close()
        except OSError:
            pass
        self.fh = None

        try:
            new_fh = open(self.path, "rb")
        except OSError as exc:
            sys.stderr.write(f"stackhand-web-errors-execd: failed reopening rotated {self.path}: {exc}\n")
            return

        new_st = os.fstat(new_fh.fileno())
        self.fh = new_fh
        self.dev = int(new_st.st_dev)
        self.inode = int(new_st.st_ino)
        # Reopened new file: seek to EOF (0 if fresh rotated file) and emit new open segment
        new_fh.seek(0, os.SEEK_END)
        self.offset = new_fh.tell()
        emit_coverage(
            self.site,
            self.input_id,
            "open",
            gap_end,
            gap_end,
            position=f"file-{self.inode}@{self.offset}",
        )
        self.last_ts = gap_end
        _save_state(self.input_id, self.dev, self.inode, self.offset, self.last_ts)

    def emit_advance(self) -> None:
        if self.fh is None:
            return
        now_s = int(time.time())
        end_ts = max(self.last_ts, now_s)
        emit_coverage(
            self.site,
            self.input_id,
            "advance",
            self.last_ts,
            end_ts,
            position=f"file-{self.inode}@{self.offset}",
        )
        self.last_ts = end_ts
        _save_state(self.input_id, self.dev, self.inode, self.offset, self.last_ts)

    def close(self) -> None:
        if self.fh is not None:
            _save_state(self.input_id, self.dev, self.inode, self.offset, self.last_ts or int(time.time()))
            try:
                self.fh.close()
            except OSError:
                pass
            self.fh = None


def main() -> int:
    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)

    watchers = [WatchedWebLog(site, inp, path, fmt) for site, inp, path, fmt in WEB_ERROR_LOGS]
    opened_any = False
    for watcher in watchers:
        if watcher.open_initial():
            opened_any = True

    if not opened_any:
        return 1

    next_advance_mono = time.monotonic() + float(ADVANCE_INTERVAL_S)
    try:
        while RUNNING:
            for watcher in watchers:
                if watcher.fh is not None:
                    watcher.drain_lines()
                watcher.check_rotation()

            now_mono = time.monotonic()
            if now_mono >= next_advance_mono:
                for watcher in watchers:
                    watcher.emit_advance()
                next_advance_mono = now_mono + float(ADVANCE_INTERVAL_S)

            time.sleep(float(POLL_INTERVAL_S))
    finally:
        for watcher in watchers:
            watcher.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
'''
    return (
        template.replace("__WEB_ERROR_LOGS__", repr(logs_payload))
        .replace("__CURSOR_DIR__", repr(cursor_dir))
        .replace("__ADVANCE_INTERVAL_S__", repr(float(advance_interval_s)))
        .replace("__POLL_INTERVAL_S__", repr(float(poll_interval_s)))
        .replace("__TOOLKIT_VERSION__", repr(toolkit_version))
        .replace("__INFLUX_ESCAPE_SNIPPET__", _INFLUX_ESCAPE_SNIPPET)
    )


def render_docker_events_execd_collector(
    docker_socket: str = "/var/run/docker.sock",
    *,
    advance_interval_s: float = DEFAULT_ADVANCE_INTERVAL_S,
    reconnect_delay_s: float = 1.0,
    socket_timeout_s: float = 0.25,
    toolkit_version: str = TOOLKIT_VERSION,
) -> str:
    """Render ``stackhand-docker-events-execd.py`` (``inputs.execd``) for Docker Engine events.

    Contract (``H-P4-T05``, ``H-P4-T07``):
    - Confirms Docker Engine handshake via ``/_ping`` + ``GET /events`` -> emits ``coverage/open``.
    - Emits container lifecycle events with ``container_id``, ``container_name``, ``action``,
      ``event_ts``, and ``source_pos``.
    - Emits periodic ``coverage/advance`` while subscription stays alive.
    - On stream disconnect/EOF -> emits ``coverage/gap`` with reason; subsequent reconnect emits
      a new ``coverage/open`` and NEVER closes the gap retroactively.
    """
    if not isinstance(docker_socket, str) or not docker_socket.startswith("/") or "\x00" in docker_socket:
        raise ValueError(f"docker_socket должен быть абсолютным путём Linux: {docker_socket!r}.")
    _validate_positive_number(advance_interval_s, "advance_interval_s")
    _validate_positive_number(reconnect_delay_s, "reconnect_delay_s")
    _validate_positive_number(socket_timeout_s, "socket_timeout_s")

    template = r'''#!/usr/bin/env python3
"""Stackhand docker_events execd collector: Engine subscription with disconnect gap detection."""

from __future__ import annotations

import http.client
import json
import select
import signal
import socket
import sys
import time
from typing import Any

DOCKER_SOCK = __DOCKER_SOCK__
ADVANCE_INTERVAL_S = __ADVANCE_INTERVAL_S__
RECONNECT_DELAY_S = __RECONNECT_DELAY_S__
SOCKET_TIMEOUT_S = __SOCKET_TIMEOUT_S__
TOOLKIT_VERSION = __TOOLKIT_VERSION__

RUNNING = True


def _stop(_sig: int, _frame: Any) -> None:
    global RUNNING
    RUNNING = False


__INFLUX_ESCAPE_SNIPPET__


class UnixHTTPConnection(http.client.HTTPConnection):
    def __init__(self, sock_path: str, timeout: float = 5.0) -> None:
        super().__init__("localhost", timeout=timeout)
        self._sock_path = sock_path

    def connect(self) -> None:
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.settimeout(self.timeout)
        sock.connect(self._sock_path)
        self.sock = sock


def emit_coverage(
    state: str,
    from_ts: int,
    through_ts: int,
    *,
    position: str | None = None,
    reason: str | None = None,
) -> None:
    fields = [
        f"from={from_ts}i",
        'record_class="coverage"',
        f'state="{state}"',
        f"through={through_ts}i",
    ]
    if position is not None:
        fields.append(f'position="{esc_field(position)}"')
    if reason is not None:
        fields.append(f'reason="{esc_field(reason)}"')
    ts_ns = through_ts * 1_000_000_000
    sys.stdout.write(
        f"coverage,kind=event,src=container_events,v={esc_tag(TOOLKIT_VERSION)} "
        f"{','.join(fields)} {ts_ns}\n"
    )
    sys.stdout.flush()


def _ping_engine() -> bool:
    conn = UnixHTTPConnection(DOCKER_SOCK, timeout=5.0)
    try:
        conn.request("GET", "/_ping")
        resp = conn.getresponse()
        body = resp.read()
        return resp.status == 200 and b"OK" in body
    except (OSError, http.client.HTTPException) as exc:
        sys.stderr.write(f"stackhand-docker-events-execd: /_ping failed: {exc}\n")
        return False
    finally:
        conn.close()


def _emit_container_event(ev: dict[str, Any]) -> None:
    if ev.get("Type") != "container" and "status" not in ev:
        return
    actor = ev.get("Actor") if isinstance(ev.get("Actor"), dict) else {}
    attrs = actor.get("Attributes") if isinstance(actor.get("Attributes"), dict) else {}
    cid = str(ev.get("id") or actor.get("ID") or "")
    cname = str(attrs.get("name") or "")
    action = str(ev.get("Action") or ev.get("status") or "unknown")
    image = str(attrs.get("image") or ev.get("from") or "")
    ev_ts = int(ev.get("time") or time.time())
    ev_nano = int(ev.get("timeNano") or ev_ts * 1_000_000_000)
    ev_ns = ev_ts * 1_000_000_000
    source_pos = f"docker-events@{ev_nano}"
    sys.stdout.write(
        f"container_event,action={esc_tag(action)},container_name={esc_tag(cname or 'unknown')},"
        f"kind=event,src=container_events,v={esc_tag(TOOLKIT_VERSION)} "
        f'action="{esc_field(action)}",container_id="{esc_field(cid)}",'
        f'container_name="{esc_field(cname)}",event_ts={ev_ts}i,'
        f'image="{esc_field(image)}",source_pos="{esc_field(source_pos)}" {ev_ns}\n'
    )
    sys.stdout.flush()


def _sleep_interruptible(seconds: float) -> None:
    deadline = time.monotonic() + seconds
    while RUNNING and time.monotonic() < deadline:
        time.sleep(min(0.1, max(0.0, deadline - time.monotonic())))


def _open_events_stream() -> tuple[socket.socket, bool, bytearray] | None:
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    sock.settimeout(5.0)
    try:
        sock.connect(DOCKER_SOCK)
        sock.sendall(b"GET /events HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n\r\n")
        buf = bytearray()
        while b"\r\n\r\n" not in buf:
            chunk = sock.recv(4096)
            if not chunk:
                sock.close()
                return None
            buf.extend(chunk)
            if len(buf) > 65536:
                sock.close()
                return None
        header_bytes, _, body_rest = buf.partition(b"\r\n\r\n")
        header_text = header_bytes.decode("iso-8859-1", errors="replace")
        header_lines = header_text.split("\r\n")
        status_parts = header_lines[0].split(None, 2) if header_lines else []
        if len(status_parts) < 2 or not status_parts[0].startswith("HTTP/") or status_parts[1] != "200":
            sys.stderr.write(f"stackhand-docker-events-execd: /events unexpected status: {header_lines[:1]}\n")
            sock.close()
            return None
        is_chunked = False
        for ln in header_lines[1:]:
            hname, has_colon, hval = ln.partition(":")
            if has_colon and hname.strip().lower() == "transfer-encoding":
                if any(tok.strip().lower() == "chunked" for tok in hval.split(",")):
                    is_chunked = True
        sock.settimeout(None)
        return sock, is_chunked, bytearray(body_rest)
    except OSError as exc:
        sys.stderr.write(f"stackhand-docker-events-execd: /events handshake failed: {exc}\n")
        try:
            sock.close()
        except OSError:
            pass
        return None


_HEX_BYTES = frozenset(b"0123456789abcdefABCDEF")
_MAX_FRAMING_LINE_BYTES = 8192
_MAX_CHUNK_BYTES = 16 * 1024 * 1024
_STATE_SIZE = 0
_STATE_DATA = 1
_STATE_DATA_CRLF = 2
_STATE_TRAILERS = 3
_STATE_DONE = 4

_DECODE_GAP_REASON = (
    "Сбой декодирования потока событий Docker (HTTP chunked/JSON): возможна потеря событий."
)
_DISCONNECT_GAP_REASON = "Разрыв подписки Docker Engine; непрерывность не подтверждена."


class _StreamDecodeError(Exception):
    """Raised on HTTP/1.1 chunked framing, UTF-8, or JSON event decode corruption."""


class _ChunkedStreamDecoder:
    """Strict incremental RFC 9112 HTTP/1.1 Transfer-Encoding: chunked decoder."""

    def __init__(self) -> None:
        self._state: int = _STATE_SIZE
        self._raw = bytearray()
        self._chunk_buf = bytearray()
        self._remaining: int = 0
        self.eof: bool = False

    @property
    def at_clean_chunk_boundary(self) -> bool:
        return self._state == _STATE_SIZE and not self._raw and not self._chunk_buf

    @property
    def has_pending_data(self) -> bool:
        if self._state == _STATE_DONE:
            return False
        return not self.at_clean_chunk_boundary

    def feed(self, data: bytes) -> bytes:
        if data:
            if self._state == _STATE_DONE:
                return b""
            self._raw.extend(data)

        out = bytearray()
        while True:
            if self._state == _STATE_SIZE:
                idx = self._raw.find(b"\r\n")
                if idx == -1:
                    if b"\n" in self._raw:
                        raise _StreamDecodeError("Отсутствует CRLF в строке размера чанка HTTP chunked.")
                    cr_idx = self._raw.find(b"\r")
                    if cr_idx != -1 and cr_idx < len(self._raw) - 1:
                        raise _StreamDecodeError("Одиночный CR в строке размера чанка HTTP chunked.")
                    if len(self._raw) > _MAX_FRAMING_LINE_BYTES:
                        raise _StreamDecodeError("Превышена допустимая длина строки размера чанка HTTP chunked.")
                    break
                line = bytes(self._raw[:idx])
                del self._raw[: idx + 2]
                if b"\r" in line or b"\n" in line:
                    raise _StreamDecodeError("Недопустимый CR/LF внутри строки размера чанка HTTP chunked.")
                size_part, has_semi, _ext = line.partition(b";")
                if has_semi:
                    size_part = size_part.rstrip(b" \t")
                if not size_part or any(b not in _HEX_BYTES for b in size_part):
                    raise _StreamDecodeError(f"Некорректный hex-размер чанка HTTP chunked: {line!r}.")
                chunk_size = int(size_part.decode("ascii"), 16)
                if chunk_size > _MAX_CHUNK_BYTES:
                    raise _StreamDecodeError(f"Слишком большой размер чанка HTTP chunked: {chunk_size}.")
                if chunk_size == 0:
                    self._state = _STATE_TRAILERS
                else:
                    self._remaining = chunk_size
                    self._chunk_buf.clear()
                    self._state = _STATE_DATA

            elif self._state == _STATE_DATA:
                if not self._raw:
                    break
                take = min(self._remaining, len(self._raw))
                self._chunk_buf.extend(self._raw[:take])
                del self._raw[:take]
                self._remaining -= take
                if self._remaining == 0:
                    self._state = _STATE_DATA_CRLF
                else:
                    break

            elif self._state == _STATE_DATA_CRLF:
                if len(self._raw) < 2:
                    if len(self._raw) == 1 and self._raw[0] != 0x0D:
                        raise _StreamDecodeError("Ожидался CRLF после тела чанка HTTP chunked.")
                    break
                if self._raw[:2] != b"\r\n":
                    raise _StreamDecodeError(
                        f"Некорректный терминатор чанка HTTP chunked (ожидался CRLF): {bytes(self._raw[:2])!r}."
                    )
                del self._raw[:2]
                out.extend(self._chunk_buf)
                self._chunk_buf.clear()
                self._state = _STATE_SIZE

            elif self._state == _STATE_TRAILERS:
                idx = self._raw.find(b"\r\n")
                if idx == -1:
                    if b"\n" in self._raw:
                        raise _StreamDecodeError("Отсутствует CRLF в секции trailer HTTP chunked.")
                    cr_idx = self._raw.find(b"\r")
                    if cr_idx != -1 and cr_idx < len(self._raw) - 1:
                        raise _StreamDecodeError("Одиночный CR в секции trailer HTTP chunked.")
                    if len(self._raw) > _MAX_FRAMING_LINE_BYTES:
                        raise _StreamDecodeError("Превышена допустимая длина строки trailer HTTP chunked.")
                    break
                trailer_line = bytes(self._raw[:idx])
                del self._raw[: idx + 2]
                if b"\r" in trailer_line or b"\n" in trailer_line:
                    raise _StreamDecodeError("Недопустимый CR/LF в секции trailer HTTP chunked.")
                if trailer_line == b"":
                    self._state = _STATE_DONE
                    self.eof = True
                    break
                name_part, has_colon, _val_part = trailer_line.partition(b":")
                if not has_colon or not name_part.strip():
                    raise _StreamDecodeError(f"Некорректный заголовок trailer HTTP chunked: {trailer_line!r}.")

            else:
                break

        return bytes(out)

    def validate_eof(self) -> None:
        if self._state == _STATE_DONE or self.at_clean_chunk_boundary:
            return
        raise _StreamDecodeError(
            f"Неожиданный EOF потока Docker посреди HTTP chunked фрейма "
            f"(state={self._state}, remaining={self._remaining})."
        )


def _drain_payload_lines(payload_buf: bytearray) -> None:
    while b"\n" in payload_buf:
        raw_line, _, rest = payload_buf.partition(b"\n")
        payload_buf[:] = rest
        try:
            decoded_line = raw_line.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise _StreamDecodeError(f"Некорректная UTF-8 последовательность в строке события: {exc}.") from exc
        stripped = decoded_line.strip()
        if not stripped:
            continue
        try:
            ev = json.loads(stripped)
        except json.JSONDecodeError as exc:
            raise _StreamDecodeError(f"Некорректный JSON в потоке событий Docker: {exc}.") from exc
        if not isinstance(ev, dict):
            raise _StreamDecodeError(
                f"Ожидался JSON-объект события Docker, получено {type(ev).__name__}."
            )
        _emit_container_event(ev)


def main() -> int:
    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)

    ever_opened = False
    while RUNNING:
        if not _ping_engine():
            if not ever_opened:
                return 1
            _sleep_interruptible(float(RECONNECT_DELAY_S))
            continue

        opened = _open_events_stream()
        if opened is None:
            if not ever_opened:
                return 1
            _sleep_interruptible(float(RECONNECT_DELAY_S))
            continue

        sock, is_chunked, initial_body = opened
        opened_this_conn = False
        last_ts = int(time.time())
        gap_reason = _DISCONNECT_GAP_REASON
        decode_error_occurred = False
        try:
            t0 = int(time.time())
            emit_coverage("open", t0, t0, position=f"docker-events@{t0}")
            opened_this_conn = True
            ever_opened = True
            last_ts = t0
            next_advance_mono = time.monotonic() + float(ADVANCE_INTERVAL_S)
            decoder = _ChunkedStreamDecoder() if is_chunked else None
            payload_buf = bytearray()
            eof_seen = False

            def _ingest(raw_bytes: bytes) -> bool:
                if decoder is not None:
                    decoded = decoder.feed(raw_bytes)
                    if decoded:
                        payload_buf.extend(decoded)
                    _drain_payload_lines(payload_buf)
                    if decoder.eof:
                        if payload_buf.strip():
                            raise _StreamDecodeError(
                                "Незавершённый фрагмент JSON-события в конце chunked-потока Docker."
                            )
                        return True
                    return False
                if raw_bytes:
                    payload_buf.extend(raw_bytes)
                    _drain_payload_lines(payload_buf)
                return False

            try:
                if initial_body and _ingest(bytes(initial_body)):
                    eof_seen = True

                while RUNNING and not eof_seen:
                    ready, _, _ = select.select([sock], [], [], float(SOCKET_TIMEOUT_S))
                    if ready:
                        try:
                            chunk = sock.recv(4096)
                        except OSError:
                            break
                        if not chunk:
                            if decoder is not None:
                                decoder.validate_eof()
                            if payload_buf.strip():
                                raise _StreamDecodeError(
                                    "Неожиданный EOF потока событий Docker с незавершённым фрагментом JSON."
                                )
                            break
                        if _ingest(chunk):
                            eof_seen = True
                            break

                    now_mono = time.monotonic()
                    has_pending = bool(payload_buf) or (decoder is not None and decoder.has_pending_data)
                    if now_mono >= next_advance_mono and not has_pending:
                        now_s = int(time.time())
                        end_ts = max(last_ts, now_s)
                        emit_coverage("advance", last_ts, end_ts, position=f"docker-events@{end_ts}")
                        last_ts = end_ts
                        next_advance_mono = now_mono + float(ADVANCE_INTERVAL_S)
            except _StreamDecodeError as exc:
                decode_error_occurred = True
                gap_reason = _DECODE_GAP_REASON
                sys.stderr.write(f"stackhand-docker-events-execd: stream decode error: {exc}\n")
                sys.stderr.flush()
        finally:
            try:
                sock.close()
            except OSError:
                pass

        if opened_this_conn and (RUNNING or decode_error_occurred):
            disconnect_ts = max(last_ts, int(time.time()))
            emit_coverage(
                "gap",
                last_ts,
                disconnect_ts,
                reason=gap_reason,
            )
            if RUNNING:
                _sleep_interruptible(float(RECONNECT_DELAY_S))

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
'''
    return (
        template.replace("__DOCKER_SOCK__", repr(docker_socket))
        .replace("__ADVANCE_INTERVAL_S__", repr(float(advance_interval_s)))
        .replace("__RECONNECT_DELAY_S__", repr(float(reconnect_delay_s)))
        .replace("__SOCKET_TIMEOUT_S__", repr(float(socket_timeout_s)))
        .replace("__TOOLKIT_VERSION__", repr(toolkit_version))
        .replace("__INFLUX_ESCAPE_SNIPPET__", _INFLUX_ESCAPE_SNIPPET)
    )


def render_collectors_for_manifest(
    manifest: ToolkitManifest,
    *,
    advance_interval_s: float = DEFAULT_ADVANCE_INTERVAL_S,
) -> dict[str, str]:
    """Render all required collector script files ``{logical_path: source_code}`` for ``manifest``."""
    scripts: dict[str, str] = {}
    active = set(manifest.active_sources)
    cdir = manifest.collectors_dir
    v = manifest.toolkit_version

    if "dirs" in active:
        scripts[f"{cdir}/stackhand-dirs.py"] = render_dirs_collector(
            manifest.watched_dirs, toolkit_version=v
        )
    if "jobs" in active:
        scripts[f"{cdir}/stackhand-jobs.py"] = render_jobs_collector(toolkit_version=v)
    if "backup_files" in active:
        scripts[f"{cdir}/stackhand-backup-files.py"] = render_backup_files_collector(
            manifest.backup_dirs, toolkit_version=v
        )
    if manifest.enabled_journal_streams:
        scripts[f"{cdir}/stackhand-journal-execd.py"] = render_journal_execd_collector(
            manifest.enabled_journal_streams,
            cursor_dir=manifest.cursor_dir,
            advance_interval_s=advance_interval_s,
            toolkit_version=v,
        )
    if "web_errors" in active and manifest.web_error_logs:
        scripts[f"{cdir}/stackhand-web-errors-execd.py"] = render_web_errors_execd_collector(
            manifest.web_error_logs,
            cursor_dir=manifest.cursor_dir,
            advance_interval_s=advance_interval_s,
            toolkit_version=v,
        )
    if "container_events" in active:
        ev_entry = manifest.entries_for_src("container_events")[0]
        if not ev_entry.readiness_blocked:
            scripts[f"{cdir}/stackhand-docker-events-execd.py"] = render_docker_events_execd_collector(
                manifest.docker_socket,
                advance_interval_s=advance_interval_s,
                toolkit_version=v,
            )

    return scripts


__all__ = [
    "DEFAULT_ADVANCE_INTERVAL_S",
    "DEFAULT_CRON_DIRS",
    "render_backup_files_collector",
    "render_collectors_for_manifest",
    "render_dirs_collector",
    "render_docker_events_execd_collector",
    "render_jobs_collector",
    "render_journal_execd_collector",
    "render_web_errors_execd_collector",
]
