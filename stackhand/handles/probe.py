"""H05. Clean-host installation timeout probe engine, boundary verification, and E07 audit integration.

Implements the backend driver for the H05 installation & cleanup probe:
- Exact 12 canonical ``argv`` commands from ``docs/sources/attachments/H/stackhand-H05-probe-argv.json``
  for the four profiles (``host``, ``host-web``, ``host-docker``, ``host-web-docker``) and three actions
  (``check``, ``apply``, ``rollback``).
- Mandatory preflight of all three actions (including ``rollback``) via ``HostReader.preflight`` before
  any host mutation.
- Dedicated execution helper accepting strictly the 12 canonical ``argv`` tuples via
  ``/usr/bin/sudo -n -u root -- <argv>`` (no arbitrary shell, no weakening of ``HostSession.run_fixed``).
- Pre-start file boundary capture (active JSONL + archives, POSIX ``dev/inode`` when available +
  byte size + SHA-256 prefix/content digest) and strict new-instance first-record verification.
- Monotonic timing (separate from the 30 s regular handle timeout), E07 inventory audit integration
  (``before.json`` / ``cleanup-diff.json`` / ``restored.json``), and §11 timeout proposal statistics.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import math
import shlex
import statistics
import time
from collections.abc import Awaitable, Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from types import MappingProxyType
from typing import Any, Literal, TypeGuard

import asyncssh

from .profiles import is_archive_filename_for_src
from .ssh import CommandResult, DirEntry, HostReader, HostSession, InstallPolicy, TransportFailure

H05ProfileName = Literal["host", "host-web", "host-docker", "host-web-docker"]
H05ActionName = Literal["check", "apply", "rollback"]
InputCollectionMode = Literal["periodic", "event"]
EvidenceRecordKind = Literal["periodic", "event", "coverage_open"]
ProbeTrialOutcome = Literal[
    "ready",
    "preflight_denied",
    "check_failed",
    "apply_failed",
    "not_ready",
    "timeout",
    "transport_error",
]
AuditVerdict = Literal["clean", "dirty", "invalid"]

H05_PROFILES: tuple[H05ProfileName, ...] = (
    "host",
    "host-web",
    "host-docker",
    "host-web-docker",
)
H05_ACTIONS: tuple[H05ActionName, ...] = ("check", "apply", "rollback")
H05_PROBE_PATH = "/usr/local/libexec/stackhand-h05-probe"
H05_PROBE_ACCOUNT = "evalbot"
H05_PROBE_RUN_AS = "root"
H05_LOG_DIR = "/var/log/stackhand"
H05_MANIFEST_VERSION = "h05-probe-v1"
H05_TOOLKIT_VERSION = "1"

# Regular handle read timeout (30 s) MUST NOT be applied to installation trials.
REGULAR_HANDLE_TIMEOUT_S: float = 30.0
DEFAULT_H05_CHECK_TIMEOUT_S: float = 60.0
DEFAULT_H05_INSTALL_TIMEOUT_S: float = 300.0
DEFAULT_H05_ROLLBACK_TIMEOUT_S: float = 180.0
DEFAULT_H05_POLL_INTERVAL_S: float = 0.5

H05_PROBE_ARGV: Mapping[H05ProfileName, Mapping[H05ActionName, tuple[str, ...]]] = MappingProxyType(
    {
        profile: MappingProxyType(
            {action: (H05_PROBE_PATH, action, profile) for action in H05_ACTIONS}
        )
        for profile in H05_PROFILES
    }
)

H05_ALL_ALLOWED_ARGV: frozenset[tuple[str, ...]] = frozenset(
    argv for actions in H05_PROBE_ARGV.values() for argv in actions.values()
)

H05_INSTALL_POLICIES: Mapping[H05ProfileName, InstallPolicy] = MappingProxyType(
    {
        profile: InstallPolicy(
            steps=(
                H05_PROBE_ARGV[profile]["check"],
                H05_PROBE_ARGV[profile]["apply"],
                H05_PROBE_ARGV[profile]["rollback"],
            ),
            run_as=H05_PROBE_RUN_AS,
        )
        for profile in H05_PROFILES
    }
)

_CPU_PERCENT_FIELDS = frozenset(
    {
        "usage_idle",
        "usage_user",
        "usage_system",
        "usage_iowait",
        "usage_active",
        "usage_nice",
        "usage_irq",
        "usage_softirq",
        "usage_steal",
    }
)
_MEM_FIELDS = frozenset({"used_percent", "total", "available", "used", "free", "available_percent"})
_DISKIO_FIELDS = frozenset(
    {"io_time", "reads", "writes", "read_bytes", "write_bytes", "weighted_io_time", "read_time", "write_time"}
)
_VOLUME_FIELDS = frozenset({"total", "used", "free", "used_percent", "inodes_total"})
_WEB_PROBE_FIELDS = frozenset(
    {"result_code", "response_time", "http_response_code", "result", "result_type"}
)
_DOCKER_CONTAINER_MEASUREMENTS = frozenset(
    {
        "docker_container_cpu",
        "docker_container_mem",
        "docker_container_blkio",
        "docker_container_net",
        "docker_container_status",
    }
)


def get_h05_probe_argv(profile: H05ProfileName, action: H05ActionName) -> tuple[str, ...]:
    """Return the exact canonical 3-token ``argv`` tuple for ``(profile, action)``."""
    if profile not in H05_PROBE_ARGV:
        raise ValueError(f"Неизвестный профиль пробы H05: {profile!r}.")
    actions = H05_PROBE_ARGV[profile]
    if action not in actions:
        raise ValueError(f"Неизвестное действие пробы H05: {action!r}.")
    return actions[action]


def _is_finite_number(value: Any) -> TypeGuard[int | float]:
    return not isinstance(value, bool) and isinstance(value, (int, float)) and math.isfinite(float(value))


def _is_non_empty_str(value: Any) -> TypeGuard[str]:
    return isinstance(value, str) and bool(value.strip())


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _format_utc_iso_from_unix(timestamp: float) -> str:
    dt = datetime.fromtimestamp(float(timestamp), tz=UTC)
    if dt.microsecond == 0:
        return dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    return dt.isoformat().replace("+00:00", "Z")


@dataclass(frozen=True)
class FirstRecordRequirement:
    """Single mandatory input/target requirement that must emit a valid new-instance record."""

    profile: Literal["host", "web", "docker"]
    src: str
    kind: str
    v: str = H05_TOOLKIT_VERSION
    mode: InputCollectionMode = "periodic"
    site: str | None = None
    target: str | None = None
    input: str | None = None

    def __post_init__(self) -> None:
        if not _is_non_empty_str(self.src):
            raise ValueError("Имя источника src не может быть пустым.")
        if not _is_non_empty_str(self.kind):
            raise ValueError("Вид записи kind не может быть пустым.")
        if not _is_non_empty_str(self.v):
            raise ValueError("Версия тулкита v не может быть пустой.")
        if self.site is not None and not _is_non_empty_str(self.site):
            raise ValueError("Идентификатор сайта site при указании не может быть пустым.")
        if self.target is not None and not _is_non_empty_str(self.target):
            raise ValueError("Идентификатор цели target при указании не может быть пустым.")
        if self.input is not None and not _is_non_empty_str(self.input):
            raise ValueError("Идентификатор входа input при указании не может быть пустым.")

    @property
    def requirement_id(self) -> str:
        parts = [self.profile, self.src, self.kind, f"v={self.v}"]
        if self.site is not None:
            parts.append(f"site={self.site}")
        if self.target is not None:
            parts.append(f"target={self.target}")
        if self.input is not None:
            parts.append(f"input={self.input}")
        return ":".join(parts)

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "id": self.requirement_id,
            "profile": self.profile,
            "src": self.src,
            "kind": self.kind,
            "v": self.v,
            "mode": self.mode,
        }
        if self.site is not None:
            payload["site"] = self.site
        if self.target is not None:
            payload["target"] = self.target
        if self.input is not None:
            payload["input"] = self.input
        return payload


@dataclass(frozen=True)
class H05ProfileSpec:
    """Mandatory input specification for one H05 profile composition."""

    name: H05ProfileName
    tags: tuple[str, ...]
    requirements: tuple[FirstRecordRequirement, ...]

    def __post_init__(self) -> None:
        ids = [req.requirement_id for req in self.requirements]
        if len(ids) != len(set(ids)):
            raise ValueError(f"Дублирующиеся требования первого наблюдения в профиле {self.name!r}.")

    @property
    def unique_sources(self) -> tuple[str, ...]:
        seen: list[str] = []
        for req in self.requirements:
            if req.src not in seen:
                seen.append(req.src)
        return tuple(seen)

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "tags": list(self.tags),
            "unique_sources": list(self.unique_sources),
            "requirements": [req.to_dict() for req in self.requirements],
        }


_HOST_REQUIREMENTS: tuple[FirstRecordRequirement, ...] = (
    # Periodic inputs
    FirstRecordRequirement(profile="host", src="cpu", kind="metric", v=H05_TOOLKIT_VERSION, mode="periodic"),
    FirstRecordRequirement(profile="host", src="mem", kind="metric", v=H05_TOOLKIT_VERSION, mode="periodic"),
    FirstRecordRequirement(
        profile="host", src="diskio", kind="metric", v=H05_TOOLKIT_VERSION, mode="periodic"
    ),
    FirstRecordRequirement(
        profile="host", src="process", kind="metric", v=H05_TOOLKIT_VERSION, mode="periodic"
    ),
    FirstRecordRequirement(
        profile="host", src="volumes", kind="metric", v=H05_TOOLKIT_VERSION, mode="periodic"
    ),
    FirstRecordRequirement(profile="host", src="dirs", kind="metric", v=H05_TOOLKIT_VERSION, mode="periodic"),
    FirstRecordRequirement(
        profile="host", src="jobs", kind="snapshot", v=H05_TOOLKIT_VERSION, mode="periodic"
    ),
    # Quiet event inputs (subject event OR coverage/open by same reader)
    FirstRecordRequirement(
        profile="host", src="services", kind="event", v=H05_TOOLKIT_VERSION, mode="event"
    ),
    FirstRecordRequirement(profile="host", src="auth", kind="event", v=H05_TOOLKIT_VERSION, mode="event"),
    FirstRecordRequirement(
        profile="host", src="log_errors", kind="event", v=H05_TOOLKIT_VERSION, mode="event"
    ),
    FirstRecordRequirement(
        profile="host", src="job_runs", kind="event", v=H05_TOOLKIT_VERSION, mode="event"
    ),
)

_WEB_REQUIREMENTS: tuple[FirstRecordRequirement, ...] = (
    FirstRecordRequirement(
        profile="web", src="web_probe", kind="metric", v=H05_TOOLKIT_VERSION, mode="periodic", target="front"
    ),
    FirstRecordRequirement(
        profile="web", src="web_probe", kind="metric", v=H05_TOOLKIT_VERSION, mode="periodic", target="api"
    ),
    FirstRecordRequirement(
        profile="web", src="web_errors", kind="event", v=H05_TOOLKIT_VERSION, mode="event", site="front"
    ),
    FirstRecordRequirement(
        profile="web", src="web_errors", kind="event", v=H05_TOOLKIT_VERSION, mode="event", site="api"
    ),
)

_DOCKER_REQUIREMENTS: tuple[FirstRecordRequirement, ...] = (
    FirstRecordRequirement(
        profile="docker",
        src="container_resources",
        kind="metric",
        v=H05_TOOLKIT_VERSION,
        mode="periodic",
    ),
    FirstRecordRequirement(
        profile="docker",
        src="container_events",
        kind="event",
        v=H05_TOOLKIT_VERSION,
        mode="event",
    ),
)

H05_PROFILE_SPECS: Mapping[H05ProfileName, H05ProfileSpec] = MappingProxyType(
    {
        "host": H05ProfileSpec(
            name="host",
            tags=("host",),
            requirements=_HOST_REQUIREMENTS,
        ),
        "host-web": H05ProfileSpec(
            name="host-web",
            tags=("host", "web"),
            requirements=_HOST_REQUIREMENTS + _WEB_REQUIREMENTS,
        ),
        "host-docker": H05ProfileSpec(
            name="host-docker",
            tags=("host", "docker"),
            requirements=_HOST_REQUIREMENTS + _DOCKER_REQUIREMENTS,
        ),
        "host-web-docker": H05ProfileSpec(
            name="host-web-docker",
            tags=("host", "web", "docker"),
            requirements=_HOST_REQUIREMENTS + _WEB_REQUIREMENTS + _DOCKER_REQUIREMENTS,
        ),
    }
)


@dataclass(frozen=True)
class FileBoundary:
    """Pre-start or observed metadata boundary for one JSONL file or rotated archive."""

    path: str
    exists: bool
    size_bytes: int = 0
    inode: int | None = None
    dev: int | None = None
    mtime_epoch: float | None = None
    content_sha256: str | None = None
    is_archive: bool = False

    def __post_init__(self) -> None:
        if not self.exists:
            if self.size_bytes != 0:
                raise ValueError("Для отсутствующего файла граница size_bytes должна быть равна 0.")
        elif self.size_bytes < 0:
            raise ValueError("Размер файла size_bytes не может быть отрицательным.")

    def to_dict(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "exists": self.exists,
            "size_bytes": self.size_bytes,
            "inode": self.inode,
            "dev": self.dev,
            "mtime_epoch": self.mtime_epoch,
            "content_sha256": self.content_sha256,
            "is_archive": self.is_archive,
        }


@dataclass(frozen=True)
class SourceFileBoundaries:
    """Pre-start boundary snapshot for one logical ``src`` (active file + existing archives)."""

    src: str
    active_path: str
    active: FileBoundary
    archives: tuple[FileBoundary, ...] = ()

    def all_existing(self) -> tuple[FileBoundary, ...]:
        items: list[FileBoundary] = []
        if self.active.exists:
            items.append(self.active)
        items.extend(arch for arch in self.archives if arch.exists)
        return tuple(items)

    def to_dict(self) -> dict[str, Any]:
        return {
            "src": self.src,
            "active_path": self.active_path,
            "active": self.active.to_dict(),
            "archives": [arch.to_dict() for arch in self.archives],
        }


@dataclass(frozen=True)
class ObservedSourceFile:
    """Observed state and raw bytes of one active or archived JSONL file after ``apply``."""

    boundary: FileBoundary
    content: bytes


@dataclass(frozen=True)
class FirstRecordEvidence:
    """Verified first valid record of the current installation beyond the pre-start file boundary."""

    requirement_id: str
    profile: str
    src: str
    kind: str
    v: str
    observed: str
    new_write: bool
    record_kind: EvidenceRecordKind
    confirmed_mono_s: float
    file_path: str
    byte_offset: int
    raw_record: dict[str, Any]
    site: str | None = None
    target: str | None = None
    input: str | None = None

    def to_receipt_record(self) -> dict[str, Any]:
        """Serialize strictly to the toolkit-lifecycle receipt ``records`` entry format."""
        entry: dict[str, Any] = {
            "profile": self.profile,
            "src": self.src,
            "kind": self.kind,
            "v": self.v,
            "observed": self.observed,
            "new_write": self.new_write,
        }
        if self.site is not None:
            entry["site"] = self.site
        if self.target is not None:
            entry["target"] = self.target
        if self.input is not None:
            entry["input"] = self.input
        return entry

    def to_dict(self) -> dict[str, Any]:
        return {
            **self.to_receipt_record(),
            "requirement_id": self.requirement_id,
            "record_kind": self.record_kind,
            "confirmed_mono_s": round(self.confirmed_mono_s, 6),
            "file_path": self.file_path,
            "byte_offset": self.byte_offset,
            "raw_record": self.raw_record,
        }


@dataclass(frozen=True)
class FirstRecordCheckResult:
    """Aggregate result of checking all mandatory requirements of an ``H05ProfileSpec``."""

    ready: bool
    evidences: tuple[FirstRecordEvidence, ...]
    missing_requirements: tuple[FirstRecordRequirement, ...]
    ready_mono_s: float | None

    def to_dict(self) -> dict[str, Any]:
        return {
            "ready": self.ready,
            "ready_mono_s": round(self.ready_mono_s, 6) if self.ready_mono_s is not None else None,
            "evidences": [ev.to_dict() for ev in self.evidences],
            "missing_requirements": [req.to_dict() for req in self.missing_requirements],
        }


def extract_new_bytes_beyond_boundary(
    current: ObservedSourceFile,
    pre_source: SourceFileBoundaries | None,
) -> tuple[bytes, int]:
    """Return ``(new_bytes, base_byte_offset)`` written strictly after ``pre_source`` boundaries.

    Rejects:
    - Old bytes at or before a pre-existing file's ``size_bytes``;
    - Renamed/rotated old archives matching any pre-existing file/archive by POSIX ``(dev, inode)``
      or exact pre-start ``content_sha256`` (SFTP-only fallback).
    """
    raw = current.content
    if not current.boundary.exists or not raw:
        return b"", 0

    if pre_source is None:
        return raw, 0

    known_pre = pre_source.all_existing()
    if not known_pre:
        return raw, 0

    cur_dev = current.boundary.dev
    cur_ino = current.boundary.inode

    # 1. Exact POSIX (dev, inode) match against any pre-existing active file or archive
    if cur_dev is not None and cur_ino is not None:
        for pre in known_pre:
            if pre.dev == cur_dev and pre.inode == cur_ino:
                if len(raw) <= pre.size_bytes:
                    return b"", pre.size_bytes
                if pre.content_sha256 is not None:
                    if _sha256_bytes(raw[: pre.size_bytes]) == pre.content_sha256:
                        return raw[pre.size_bytes :], pre.size_bytes
                    # File was rewritten in place on the same inode: still reject if identical to any pre file
                    cur_sha = _sha256_bytes(raw)
                    if any(p.content_sha256 == cur_sha and p.size_bytes == len(raw) for p in known_pre):
                        return b"", 0
                    if current.boundary.is_archive:
                        return b"", 0
                    return raw, 0
                return raw[pre.size_bytes :], pre.size_bytes

    # 2. Content/prefix identity check (catches renamed/copied old archives even without inodes)
    cur_sha = _sha256_bytes(raw)
    for pre in known_pre:
        if pre.content_sha256 is None or pre.size_bytes <= 0:
            continue
        if len(raw) == pre.size_bytes and cur_sha == pre.content_sha256:
            # Exact unchanged pre-existing file or renamed old archive -> 0 new bytes
            return b"", pre.size_bytes
        if len(raw) > pre.size_bytes and _sha256_bytes(raw[: pre.size_bytes]) == pre.content_sha256:
            # Same prefix as a pre-existing file (appended in SFTP-only mode or copied+appended)
            return raw[pre.size_bytes :], pre.size_bytes

    # 3. Same path in SFTP-only mode (no inode and no sha256)
    if cur_ino is None:
        for pre in known_pre:
            if pre.path == current.boundary.path and pre.content_sha256 is None:
                if len(raw) <= pre.size_bytes:
                    return b"", pre.size_bytes
                return raw[pre.size_bytes :], pre.size_bytes

    # Brand-new file created by the new logger instance
    return raw, 0


def _validate_telegraf_envelope(record: Any) -> tuple[str, dict[str, Any], dict[str, Any], float] | None:
    if not isinstance(record, dict):
        return None
    name = record.get("name")
    tags = record.get("tags")
    fields = record.get("fields")
    timestamp = record.get("timestamp")
    if not _is_non_empty_str(name):
        return None
    if not isinstance(tags, dict) or not isinstance(fields, dict) or not fields:
        return None
    if not _is_finite_number(timestamp) or float(timestamp) <= 0:
        return None
    for req_tag in ("kind", "src", "v"):
        if not _is_non_empty_str(tags.get(req_tag)):
            return None
    return name, tags, fields, float(timestamp)


def _matches_requirement_tags(tags: Mapping[str, Any], req: FirstRecordRequirement) -> bool:
    if tags.get("kind") != req.kind or tags.get("src") != req.src or tags.get("v") != req.v:
        return False
    if req.site is not None and tags.get("site") != req.site:
        return False
    if req.target is not None and tags.get("target") != req.target:
        return False
    return not (req.input is not None and tags.get("input") != req.input)


def _validate_coverage_open(fields: Mapping[str, Any]) -> bool:
    if fields.get("record_class") != "coverage":
        return False
    if fields.get("state") != "open":
        return False
    from_ts = fields.get("from")
    through_ts = fields.get("through")
    position = fields.get("position")
    if not _is_finite_number(from_ts) or not _is_finite_number(through_ts):
        return False
    if float(from_ts) <= 0 or float(through_ts) <= 0:
        return False
    if float(from_ts) != float(through_ts):
        return False
    return _is_non_empty_str(position)


def _validate_periodic_fields(
    req: FirstRecordRequirement,
    name: str,
    tags: Mapping[str, Any],
    fields: Mapping[str, Any],
) -> bool:
    if fields.get("record_class") == "coverage":
        return False

    if req.src == "cpu":
        # Telegraf inputs.cpu emits percentage fields only on the 2nd counter sample.
        for key in _CPU_PERCENT_FIELDS:
            val = fields.get(key)
            if _is_finite_number(val) and 0.0 <= float(val) <= 100.0:
                return True
        return False

    if req.src == "mem":
        return any(_is_finite_number(fields.get(key)) for key in _MEM_FIELDS)

    if req.src == "diskio":
        return any(_is_finite_number(fields.get(key)) for key in _DISKIO_FIELDS)

    if req.src == "volumes":
        return any(_is_finite_number(fields.get(key)) for key in _VOLUME_FIELDS)

    if req.src == "dirs":
        return any(
            _is_finite_number(fields.get(key))
            for key in ("size_bytes", "size", "count", "logical_bytes")
        )

    if req.src == "process":
        return any(
            _is_finite_number(val) for key, val in fields.items() if key not in {"record_class"}
        )

    if req.src == "jobs":
        # Complete empty list of scheduled jobs is a valid snapshot (telegraf-profiles.md).
        if isinstance(fields.get("jobs"), list):
            return True
        if _is_finite_number(fields.get("jobs_count")) and float(fields["jobs_count"]) >= 0:
            return True
        if isinstance(fields.get("jobs_json"), str):
            try:
                parsed = json.loads(fields["jobs_json"])
                return isinstance(parsed, list)
            except json.JSONDecodeError:
                return False
        return False

    if req.src == "web_probe":
        return any(
            key in fields and (_is_finite_number(fields[key]) or _is_non_empty_str(fields[key]))
            for key in _WEB_PROBE_FIELDS
        )

    if req.src == "container_resources":
        # Canon (telegraf-profiles.md): for empty Engine, fresh `docker` metric with `n_containers=0`
        # confirms a full empty snapshot; absence of container rows or `n_containers_running=0` alone does NOT.
        if name == "docker":
            n_containers = fields.get("n_containers")
            return _is_finite_number(n_containers) and float(n_containers) >= 0
        if name == "docker_container_status":
            return any(
                _is_finite_number(val) or isinstance(val, bool) or _is_non_empty_str(val)
                for val in fields.values()
            )
        if (
            name in _DOCKER_CONTAINER_MEASUREMENTS
            or _is_non_empty_str(tags.get("container_name"))
            or _is_non_empty_str(tags.get("container_id"))
        ):
            return any(_is_finite_number(val) for val in fields.values())
        return False

    return any(_is_finite_number(val) or _is_non_empty_str(val) for val in fields.values())


def _validate_subject_event_fields(fields: Mapping[str, Any]) -> bool:
    if fields.get("record_class") == "coverage":
        return False
    return any(_is_finite_number(val) or _is_non_empty_str(val) for val in fields.values())


def _match_record_for_requirement(
    record: Any,
    req: FirstRecordRequirement,
) -> tuple[EvidenceRecordKind, float] | None:
    envelope = _validate_telegraf_envelope(record)
    if envelope is None:
        return None
    name, tags, fields, ts = envelope
    if not _matches_requirement_tags(tags, req):
        return None

    if req.mode == "periodic":
        if _validate_periodic_fields(req, name, tags, fields):
            return "periodic", ts
        return None

    # Event stream: valid coverage/open OR valid subject event
    if fields.get("record_class") == "coverage":
        if _validate_coverage_open(fields):
            return "coverage_open", ts
        return None
    if _validate_subject_event_fields(fields):
        return "event", ts
    return None


def verify_first_records_from_files(
    spec: H05ProfileSpec,
    pre_boundaries: Mapping[str, SourceFileBoundaries],
    observed_by_src: Mapping[str, Sequence[ObservedSourceFile]],
    *,
    now_mono_s: float,
    confirmed_so_far: Mapping[str, FirstRecordEvidence] | None = None,
) -> FirstRecordCheckResult:
    """Verify first valid new-instance records beyond ``pre_boundaries`` for every mandatory requirement.

    Already-confirmed requirements in ``confirmed_so_far`` retain their earliest monotonic confirmation
    timestamp. Duplicate evidences for one ``site``/``target``/``input`` NEVER satisfy another target.
    """
    confirmed: dict[str, FirstRecordEvidence] = dict(confirmed_so_far or {})

    # Pre-extract new byte segments per src once per verification pass
    parsed_new_lines_by_src: dict[str, list[tuple[str, int, dict[str, Any]]]] = {}
    for src in spec.unique_sources:
        pre_src = pre_boundaries.get(src)
        entries: list[tuple[str, int, dict[str, Any]]] = []
        for obs in observed_by_src.get(src, ()):
            new_bytes, base_offset = extract_new_bytes_beyond_boundary(obs, pre_src)
            if not new_bytes:
                continue
            rel_offset = 0
            for raw_line in new_bytes.splitlines(keepends=True):
                stripped = raw_line.strip()
                line_offset = base_offset + rel_offset
                rel_offset += len(raw_line)
                if not stripped:
                    continue
                try:
                    decoded = json.loads(stripped.decode("utf-8"))
                except (UnicodeDecodeError, json.JSONDecodeError):
                    continue
                if isinstance(decoded, dict):
                    entries.append((obs.boundary.path, line_offset, decoded))
        parsed_new_lines_by_src[src] = entries

    missing: list[FirstRecordRequirement] = []
    ordered_evidences: list[FirstRecordEvidence] = []

    for req in spec.requirements:
        req_id = req.requirement_id
        existing = confirmed.get(req_id)
        if existing is not None:
            ordered_evidences.append(existing)
            continue

        matched_ev: FirstRecordEvidence | None = None
        for file_path, byte_offset, record in parsed_new_lines_by_src.get(req.src, ()):
            matched = _match_record_for_requirement(record, req)
            if matched is None:
                continue
            rec_kind, ts = matched
            matched_ev = FirstRecordEvidence(
                requirement_id=req_id,
                profile=req.profile,
                src=req.src,
                kind=req.kind,
                v=req.v,
                observed=_format_utc_iso_from_unix(ts),
                new_write=True,
                record_kind=rec_kind,
                confirmed_mono_s=now_mono_s,
                file_path=file_path,
                byte_offset=byte_offset,
                raw_record=record,
                site=req.site,
                target=req.target,
                input=req.input,
            )
            break

        if matched_ev is not None:
            confirmed[req_id] = matched_ev
            ordered_evidences.append(matched_ev)
        else:
            missing.append(req)

    ready = len(missing) == 0
    ready_mono_s = (
        max(ev.confirmed_mono_s for ev in ordered_evidences)
        if ready and ordered_evidences
        else None
    )
    return FirstRecordCheckResult(
        ready=ready,
        evidences=tuple(ordered_evidences),
        missing_requirements=tuple(missing),
        ready_mono_s=ready_mono_s,
    )


# ---------------------------------------------------------------------------
# Dedicated H05 remote execution & boundary capture helpers (strict 12-argv!)
# ---------------------------------------------------------------------------


async def _run_raw_in_session(session: HostSession, argv: tuple[str, ...]) -> CommandResult:
    command = shlex.join(argv)
    try:
        completed = await session._conn.run(command, check=False)
    except (asyncssh.DisconnectError, ConnectionError):
        raise TransportFailure(
            "unreachable",
            "SSH-соединение потеряно во время шага пробы H05.",
            "Не удалось завершить операцию пробы на выбранном сервере.",
        ) from None
    except asyncssh.ChannelOpenError:
        raise TransportFailure(
            "command-failed",
            "Не удалось открыть SSH-канал для шага пробы H05.",
            "Повторите проверку доступности стендового хоста.",
        ) from None
    except asyncssh.Error:
        raise TransportFailure(
            "command-failed",
            "Операция пробы H05 завершилась транспортной ошибкой SSH.",
            "Не удалось получить результат выполнения команды пробы.",
        ) from None

    if completed.exit_status is None:
        raise TransportFailure(
            "unreachable",
            "SSH-сессия прервалась до завершения команды пробы H05.",
            "Соединение было закрыто сервером во время пробы.",
        )

    stdout = (
        completed.stdout.decode("utf-8", errors="replace")
        if isinstance(completed.stdout, bytes)
        else str(completed.stdout or "")
    )
    stderr = (
        completed.stderr.decode("utf-8", errors="replace")
        if isinstance(completed.stderr, bytes)
        else str(completed.stderr or "")
    )
    return CommandResult(
        argv=argv,
        exit_status=int(completed.exit_status),
        stdout=stdout,
        stderr=stderr,
    )


async def run_h05_probe_step(
    reader: HostReader,
    profile: H05ProfileName,
    action: H05ActionName,
    *,
    timeout_s: float = DEFAULT_H05_INSTALL_TIMEOUT_S,
) -> CommandResult:
    """Execute one of the 12 canonical H05 commands via ``sudo -n -u root -- <argv>``.

    Strictly rejects any argv outside ``H05_ALL_ALLOWED_ARGV`` and never invokes a shell.
    """
    step_argv = get_h05_probe_argv(profile, action)
    if step_argv not in H05_ALL_ALLOWED_ARGV:
        raise ValueError(f"Команда не входит в 12 канонических argv пробы H05: {step_argv!r}.")
    exec_argv = ("/usr/bin/sudo", "-n", "-u", H05_PROBE_RUN_AS, "--", *step_argv)
    async with reader.open_session(timeout_s=timeout_s) as session:
        return await _run_raw_in_session(session, exec_argv)


async def _stat_remote_posix(
    session: HostSession,
    path: str,
) -> tuple[int | None, int | None, int | None, float | None]:
    """Read-only POSIX ``stat`` query for ``(dev, inode, size, mtime)``, returning Nones if unavailable."""
    if not path.startswith("/") or "\x00" in path:
        raise ValueError("Путь для stat должен быть абсолютным путём Linux без U+0000.")
    try:
        res = await _run_raw_in_session(session, ("/usr/bin/stat", "-c", "%d %i %s %Y", "--", path))
    except TransportFailure:
        return None, None, None, None
    if res.exit_status != 0:
        return None, None, None, None
    parts = res.stdout.strip().split()
    if len(parts) != 4:
        return None, None, None, None
    try:
        return int(parts[0]), int(parts[1]), int(parts[2]), float(parts[3])
    except ValueError:
        return None, None, None, None


async def _inspect_remote_entry(
    session: HostSession,
    entry: DirEntry,
    *,
    is_archive: bool,
    read_content: bool,
    need_posix_stat: bool = True,
) -> ObservedSourceFile:
    path = entry.path
    if need_posix_stat:
        dev, inode, stat_size, stat_mtime = await _stat_remote_posix(session, path)
    else:
        dev, inode, stat_size, stat_mtime = None, None, None, None
    raw = b""
    content_sha: str | None = None
    if read_content:
        try:
            raw = await session.read_file(path)
            content_sha = _sha256_bytes(raw)
        except TransportFailure as exc:
            if exc.error.subcode == "source-missing":
                return ObservedSourceFile(
                    boundary=FileBoundary(path=path, exists=False, size_bytes=0, is_archive=is_archive),
                    content=b"",
                )
            raise

    size_bytes = len(raw) if read_content else (
        stat_size if stat_size is not None else int(entry.size_bytes or 0)
    )
    mtime_epoch = stat_mtime if stat_mtime is not None else (entry.mtime.timestamp() if entry.mtime else None)
    return ObservedSourceFile(
        boundary=FileBoundary(
            path=path,
            exists=True,
            size_bytes=size_bytes,
            inode=inode,
            dev=dev,
            mtime_epoch=mtime_epoch,
            content_sha256=content_sha,
            is_archive=is_archive,
        ),
        content=raw,
    )


async def _list_log_dir_entries(session: HostSession, log_dir: str) -> dict[str, DirEntry]:
    try:
        entries = await session.list_dir(log_dir)
    except TransportFailure as exc:
        if exc.error.subcode == "source-missing":
            return {}
        raise
    return {entry.name: entry for entry in entries if entry.kind == "file"}


async def capture_file_boundaries(
    reader: HostReader,
    spec: H05ProfileSpec,
    *,
    log_dir: str = H05_LOG_DIR,
    timeout_s: float = 30.0,
) -> dict[str, SourceFileBoundaries]:
    """Capture pre-start existence, ``(dev, inode)``, size, mtime, and SHA-256 for every source & archive."""
    base_dir = log_dir.rstrip("/") or "/"
    boundaries: dict[str, SourceFileBoundaries] = {}
    async with reader.open_session(timeout_s=timeout_s) as session:
        entries_by_name = await _list_log_dir_entries(session, base_dir)
        tasks: list[tuple[str, bool, Awaitable[ObservedSourceFile]]] = []
        for src in spec.unique_sources:
            active_name = f"{src}.jsonl"
            if active_name in entries_by_name:
                tasks.append(
                    (
                        src,
                        False,
                        _inspect_remote_entry(
                            session,
                            entries_by_name[active_name],
                            is_archive=False,
                            read_content=True,
                            need_posix_stat=True,
                        ),
                    )
                )
            for fname in sorted(n for n in entries_by_name if is_archive_filename_for_src(n, src)):
                tasks.append(
                    (
                        src,
                        True,
                        _inspect_remote_entry(
                            session,
                            entries_by_name[fname],
                            is_archive=True,
                            read_content=True,
                            need_posix_stat=True,
                        ),
                    )
                )

        inspected: list[ObservedSourceFile] = (
            list(await asyncio.gather(*(coro for _s, _arch, coro in tasks))) if tasks else []
        )
        active_map: dict[str, FileBoundary] = {}
        archives_map: dict[str, list[FileBoundary]] = {src: [] for src in spec.unique_sources}
        for (src, is_arch, _coro), obs in zip(tasks, inspected, strict=True):
            if not is_arch:
                active_map[src] = obs.boundary
            elif obs.boundary.exists:
                archives_map[src].append(obs.boundary)

        for src in spec.unique_sources:
            active_path = f"{base_dir}/{src}.jsonl"
            active_boundary = active_map.get(
                src, FileBoundary(path=active_path, exists=False, size_bytes=0, is_archive=False)
            )
            boundaries[src] = SourceFileBoundaries(
                src=src,
                active_path=active_path,
                active=active_boundary,
                archives=tuple(archives_map[src]),
            )
    return boundaries


async def _read_observed_in_session(
    session: HostSession,
    spec: H05ProfileSpec,
    *,
    log_dir: str = H05_LOG_DIR,
    only_sources: Collection[str] | None = None,
    pre_boundaries: Mapping[str, SourceFileBoundaries] | None = None,
) -> dict[str, tuple[ObservedSourceFile, ...]]:
    base_dir = log_dir.rstrip("/") or "/"
    entries_by_name = await _list_log_dir_entries(session, base_dir)
    tasks: list[tuple[str, Awaitable[ObservedSourceFile]]] = []
    target_sources = [
        src for src in spec.unique_sources if only_sources is None or src in only_sources
    ]
    for src in target_sources:
        pre_src = pre_boundaries.get(src) if pre_boundaries is not None else None
        need_posix_stat = pre_boundaries is None or (pre_src is not None and bool(pre_src.all_existing()))
        active_name = f"{src}.jsonl"
        if active_name in entries_by_name:
            tasks.append(
                (
                    src,
                    _inspect_remote_entry(
                        session,
                        entries_by_name[active_name],
                        is_archive=False,
                        read_content=True,
                        need_posix_stat=need_posix_stat,
                    ),
                )
            )
        for fname in sorted(n for n in entries_by_name if is_archive_filename_for_src(n, src)):
            tasks.append(
                (
                    src,
                    _inspect_remote_entry(
                        session,
                        entries_by_name[fname],
                        is_archive=True,
                        read_content=True,
                        need_posix_stat=need_posix_stat,
                    ),
                )
            )

    inspected: list[ObservedSourceFile] = (
        list(await asyncio.gather(*(coro for _s, coro in tasks))) if tasks else []
    )
    grouped: dict[str, list[ObservedSourceFile]] = {src: [] for src in target_sources}
    for (src, _coro), obs in zip(tasks, inspected, strict=True):
        grouped[src].append(obs)
    return {src: tuple(items) for src, items in grouped.items()}


async def read_observed_source_files(
    reader: HostReader,
    spec: H05ProfileSpec,
    *,
    log_dir: str = H05_LOG_DIR,
    timeout_s: float = 30.0,
    only_sources: Collection[str] | None = None,
    pre_boundaries: Mapping[str, SourceFileBoundaries] | None = None,
) -> dict[str, tuple[ObservedSourceFile, ...]]:
    """Read current active and archived JSONL files for all required sources in ``spec``."""
    async with reader.open_session(timeout_s=timeout_s) as session:
        return await _read_observed_in_session(
            session,
            spec,
            log_dir=log_dir,
            only_sources=only_sources,
            pre_boundaries=pre_boundaries,
        )


# ---------------------------------------------------------------------------
# Environment metadata, E07 inventory audit, trial results & timeout proposal
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ProbeEnvironmentMeta:
    """Reproducibility metadata captured before each H05 trial (bound to E07 ``before.json``)."""

    host_address: str
    vm_id: str
    image_id: str
    image_sha256: str
    snapshot_id: str
    os_release: str
    kernel: str
    hardware: dict[str, Any]
    manifest_version: str = H05_MANIFEST_VERSION
    package_versions: dict[str, str] = field(default_factory=dict)
    apt_cache_state: str = "cold"

    @classmethod
    def from_before_inventory(
        cls,
        before: Mapping[str, Any],
        *,
        manifest_version: str = H05_MANIFEST_VERSION,
        apt_cache_state: str = "cold",
        tracked_packages: Sequence[str] = ("telegraf", "nginx", "nginx-core", "docker.io", "docker-ce"),
    ) -> ProbeEnvironmentMeta:
        packages = before.get("categories", {}).get("packages", {})
        pkg_versions = {
            pkg: str(packages[pkg])
            for pkg in tracked_packages
            if isinstance(packages, Mapping) and pkg in packages
        }
        return cls(
            host_address=str(before["host_address"]),
            vm_id=str(before["vm_id"]),
            image_id=str(before["image_id"]),
            image_sha256=str(before["image_sha256"]),
            snapshot_id=str(before["snapshot_id"]),
            os_release=str(before["os_release"]),
            kernel=str(before["kernel"]),
            hardware=dict(before.get("hardware", {})),
            manifest_version=manifest_version,
            package_versions=pkg_versions,
            apt_cache_state=apt_cache_state,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "host_address": self.host_address,
            "vm_id": self.vm_id,
            "image_id": self.image_id,
            "image_sha256": self.image_sha256,
            "snapshot_id": self.snapshot_id,
            "os_release": self.os_release,
            "kernel": self.kernel,
            "hardware": dict(self.hardware),
            "manifest_version": self.manifest_version,
            "package_versions": dict(self.package_versions),
            "apt_cache_state": self.apt_cache_state,
        }


@dataclass(frozen=True)
class CleanupAuditSummary:
    """Identity-bound E07 cleanup & restore audit verdict (clean restore NEVER masks dirty cleanup)."""

    cleanup_valid: bool
    cleanup_clean: bool
    cleanup_verdict: AuditVerdict
    cleanup_total_changes: int | None
    cleanup_invalid_reasons: tuple[str, ...] = ()
    restore_valid: bool | None = None
    restore_clean: bool | None = None
    restore_verdict: AuditVerdict | None = None
    host_address_match: bool = True
    artifacts: dict[str, str] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "cleanup_valid": self.cleanup_valid,
            "cleanup_clean": self.cleanup_clean,
            "cleanup_verdict": self.cleanup_verdict,
            "cleanup_total_changes": self.cleanup_total_changes,
            "cleanup_invalid_reasons": list(self.cleanup_invalid_reasons),
            "restore_valid": self.restore_valid,
            "restore_clean": self.restore_clean,
            "restore_verdict": self.restore_verdict,
            "host_address_match": self.host_address_match,
            "artifacts": dict(self.artifacts),
        }


def evaluate_cleanup_audit(
    before: dict[str, Any],
    after_cleanup: dict[str, Any],
    after_restore: dict[str, Any] | None = None,
    *,
    out_dir: Path | str | None = None,
    control_check: bool = False,
) -> CleanupAuditSummary:
    """Compare ``before.json`` against ``after_cleanup`` (and optionally persist ``restored.json``).

    Enforces H-P3-T07 & H-P3-T08:
    - Any mismatch in ``vm_id``, ``image_id``, ``image_sha256``, ``snapshot_id``, ``scope_manifest_hash``,
      or ``host_address`` renders the audit invalid (``cleanup_valid=False``, ``cleanup_clean=False``).
    - A clean ``after_restore == before`` NEVER overrides or masks a dirty ``cleanup-diff.json``.
    """
    from stackhand.eval.probe_host import compare_inventories, record_cleanup_and_restore_audit

    before_addr = before.get("host_address") if isinstance(before, dict) else None
    after_addr = after_cleanup.get("host_address") if isinstance(after_cleanup, dict) else None
    host_addr_match = (
        isinstance(before_addr, str)
        and isinstance(after_addr, str)
        and bool(before_addr.strip())
        and before_addr == after_addr
    )

    artifacts: dict[str, str] = {}
    restore_valid: bool | None = None
    restore_clean: bool | None = None
    restore_verdict: AuditVerdict | None = None

    if after_restore is not None and out_dir is not None:
        audit = record_cleanup_and_restore_audit(
            before,
            after_cleanup,
            after_restore,
            out_dir=out_dir,
            control_check=control_check,
        )
        cleanup_diff = audit["cleanup_diff"]
        restore_diff = audit["restore_diff"]
        artifacts = dict(audit.get("artifacts", {}))
        restore_valid = bool(restore_diff["valid"])
        restore_clean = bool(restore_diff["clean"])
        restore_verdict = restore_diff["verdict"]
    else:
        cleanup_diff = compare_inventories(before, after_cleanup, control_check=control_check)
        if after_restore is not None:
            restore_diff = compare_inventories(before, after_restore, control_check=False)
            restore_valid = bool(restore_diff["valid"])
            restore_clean = bool(restore_diff["clean"])
            restore_verdict = restore_diff["verdict"]

    invalid_reasons = list(cleanup_diff.get("invalid_reasons", []))
    if not host_addr_match:
        invalid_reasons.append(
            f"identity mismatch on 'host_address': before={before_addr!r} != after={after_addr!r}"
        )

    cleanup_valid = bool(cleanup_diff["valid"]) and host_addr_match
    cleanup_clean = bool(cleanup_diff["clean"]) and cleanup_valid
    cleanup_verdict: AuditVerdict = (
        "invalid" if not cleanup_valid else ("clean" if cleanup_clean else "dirty")
    )
    total_changes = cleanup_diff.get("total_changes") if cleanup_valid else None

    return CleanupAuditSummary(
        cleanup_valid=cleanup_valid,
        cleanup_clean=cleanup_clean,
        cleanup_verdict=cleanup_verdict,
        cleanup_total_changes=int(total_changes) if total_changes is not None else None,
        cleanup_invalid_reasons=tuple(invalid_reasons),
        restore_valid=restore_valid,
        restore_clean=restore_clean,
        restore_verdict=restore_verdict,
        host_address_match=host_addr_match,
        artifacts=artifacts,
    )


@dataclass(frozen=True)
class ProbeTiming:
    """Monotonic timestamps and derived durations for a single H05 trial."""

    install_start_mono_s: float
    packages_done_mono_s: float | None = None
    logger_started_mono_s: float | None = None
    first_record_confirmed_mono_s: Mapping[str, float] = field(default_factory=dict)
    ready_mono_s: float | None = None
    readiness_duration_s: float | None = None
    packages_duration_s: float | None = None
    logger_start_duration_s: float | None = None
    cleanup_start_mono_s: float | None = None
    cleanup_done_mono_s: float | None = None
    cleanup_duration_s: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "install_start_mono_s": round(self.install_start_mono_s, 6),
            "packages_done_mono_s": (
                round(self.packages_done_mono_s, 6) if self.packages_done_mono_s is not None else None
            ),
            "logger_started_mono_s": (
                round(self.logger_started_mono_s, 6) if self.logger_started_mono_s is not None else None
            ),
            "first_record_confirmed_mono_s": {
                key: round(val, 6) for key, val in self.first_record_confirmed_mono_s.items()
            },
            "ready_mono_s": round(self.ready_mono_s, 6) if self.ready_mono_s is not None else None,
            "readiness_duration_s": (
                round(self.readiness_duration_s, 6) if self.readiness_duration_s is not None else None
            ),
            "packages_duration_s": (
                round(self.packages_duration_s, 6) if self.packages_duration_s is not None else None
            ),
            "logger_start_duration_s": (
                round(self.logger_start_duration_s, 6) if self.logger_start_duration_s is not None else None
            ),
            "cleanup_start_mono_s": (
                round(self.cleanup_start_mono_s, 6) if self.cleanup_start_mono_s is not None else None
            ),
            "cleanup_done_mono_s": (
                round(self.cleanup_done_mono_s, 6) if self.cleanup_done_mono_s is not None else None
            ),
            "cleanup_duration_s": (
                round(self.cleanup_duration_s, 6) if self.cleanup_duration_s is not None else None
            ),
        }


@dataclass(frozen=True)
class ProbeTrialResult:
    """Complete structured observation of one H05 installation & cleanup trial."""

    trial_id: str
    profile: H05ProfileName
    tags: tuple[str, ...]
    required_inputs: tuple[str, ...]
    outcome: ProbeTrialOutcome
    preflight_passed: bool
    apply_invoked: bool
    environment: ProbeEnvironmentMeta | None = None
    applied_steps: tuple[str, ...] = ()
    failure_step: str | None = None
    error_message: str | None = None
    telegraf_version: str | None = None
    apt_cache_state: str | None = None
    server_records_added: int = 0
    timing: ProbeTiming | None = None
    evidences: tuple[FirstRecordEvidence, ...] = ()
    missing_requirements: tuple[str, ...] = ()
    rollback_invoked: bool = False
    rollback_exit_status: int | None = None
    cleanup_audit: CleanupAuditSummary | None = None

    def __post_init__(self) -> None:
        if self.server_records_added != 0:
            raise ValueError("Проба H05 не имеет права добавлять записи серверов в реестр.")
        if self.outcome != "ready" and self.timing is not None and self.timing.readiness_duration_s is not None:
            raise ValueError("При неполных свидетельствах длительность готовности должна оставаться None.")

    def to_dict(self) -> dict[str, Any]:
        return {
            "trial_id": self.trial_id,
            "profile": self.profile,
            "tags": list(self.tags),
            "required_inputs": list(self.required_inputs),
            "outcome": self.outcome,
            "preflight_passed": self.preflight_passed,
            "apply_invoked": self.apply_invoked,
            "environment": self.environment.to_dict() if self.environment is not None else None,
            "applied_steps": list(self.applied_steps),
            "failure_step": self.failure_step,
            "error_message": self.error_message,
            "telegraf_version": self.telegraf_version,
            "apt_cache_state": self.apt_cache_state,
            "server_records_added": self.server_records_added,
            "timing": self.timing.to_dict() if self.timing is not None else None,
            "evidences": [ev.to_dict() for ev in self.evidences],
            "missing_requirements": list(self.missing_requirements),
            "rollback_invoked": self.rollback_invoked,
            "rollback_exit_status": self.rollback_exit_status,
            "cleanup_audit": self.cleanup_audit.to_dict() if self.cleanup_audit is not None else None,
        }


def _parse_last_json_line(text: str) -> dict[str, Any]:
    for line in reversed(text.splitlines()):
        stripped = line.strip()
        if not stripped:
            continue
        try:
            parsed = json.loads(stripped)
        except json.JSONDecodeError:
            continue
        if isinstance(parsed, dict):
            return parsed
    return {}


async def run_h05_trial(
    reader: HostReader,
    profile: H05ProfileName,
    *,
    trial_id: str,
    environment: ProbeEnvironmentMeta | None = None,
    spec: H05ProfileSpec | None = None,
    log_dir: str = H05_LOG_DIR,
    preflight_timeout_s: float = REGULAR_HANDLE_TIMEOUT_S,
    check_timeout_s: float = DEFAULT_H05_CHECK_TIMEOUT_S,
    install_timeout_s: float = DEFAULT_H05_INSTALL_TIMEOUT_S,
    rollback_timeout_s: float = DEFAULT_H05_ROLLBACK_TIMEOUT_S,
    poll_interval_s: float = DEFAULT_H05_POLL_INTERVAL_S,
    run_rollback: bool = True,
    monotonic: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
) -> ProbeTrialResult:
    """Execute one full H05 installation probe trial over ``HostReader``.

    Order of operations:
    1. Preflight ALL three actions (``check``, ``apply``, ``rollback``) via ``HostReader.preflight``.
       If any action (including ``rollback``) requires a password or is denied, stops BEFORE any change.
    2. Run read-only ``check <profile>``.
    3. Capture pre-start boundaries for all required ``<src>.jsonl`` files and existing archives.
    4. Record ``install_start_mono_s`` and run ``apply <profile>`` under ``install_timeout_s`` (NOT 30 s!).
    5. Poll active & archive JSONL files until every mandatory requirement confirms a valid new-instance
       record beyond pre-start boundaries, or until ``install_timeout_s`` expires.
    6. Separately measure ``rollback <profile>`` when ``run_rollback=True``.
    """
    if profile not in H05_PROFILE_SPECS:
        raise ValueError(f"Неизвестный профиль пробы H05: {profile!r}.")
    if isinstance(install_timeout_s, bool) or install_timeout_s <= 0:
        raise ValueError("Таймаут установки install_timeout_s должен быть положительным числом.")
    if isinstance(rollback_timeout_s, bool) or rollback_timeout_s <= 0:
        raise ValueError("Таймаут отката rollback_timeout_s должен быть положительным числом.")
    if isinstance(poll_interval_s, bool) or poll_interval_s < 0:
        raise ValueError("Интервал опроса poll_interval_s не может быть отрицательным.")

    resolved_spec = spec if spec is not None else H05_PROFILE_SPECS[profile]
    req_ids = tuple(req.requirement_id for req in resolved_spec.requirements)

    # Step 1: Preflight check + apply + rollback rights BEFORE touching the host
    try:
        await reader.preflight(H05_INSTALL_POLICIES[profile], timeout_s=preflight_timeout_s)
    except TransportFailure as exc:
        outcome: ProbeTrialOutcome = (
            "preflight_denied" if exc.error.subcode == "permission-denied" else "transport_error"
        )
        return ProbeTrialResult(
            trial_id=trial_id,
            profile=profile,
            tags=resolved_spec.tags,
            required_inputs=req_ids,
            outcome=outcome,
            preflight_passed=False,
            apply_invoked=False,
            environment=environment,
            failure_step="preflight",
            error_message=exc.error.comment,
            missing_requirements=req_ids,
        )

    # Step 2: Read-only prerequisite check
    try:
        check_res = await run_h05_probe_step(reader, profile, "check", timeout_s=check_timeout_s)
    except TransportFailure as exc:
        return ProbeTrialResult(
            trial_id=trial_id,
            profile=profile,
            tags=resolved_spec.tags,
            required_inputs=req_ids,
            outcome="transport_error",
            preflight_passed=True,
            apply_invoked=False,
            environment=environment,
            failure_step="check",
            error_message=exc.error.comment,
            missing_requirements=req_ids,
        )

    check_payload = _parse_last_json_line(check_res.stdout) or _parse_last_json_line(check_res.stderr)
    if check_res.exit_status != 0 or check_payload.get("ok") is False:
        err_msg = str(check_payload.get("error") or check_res.stderr.strip() or "Проверка check завершилась ошибкой.")
        return ProbeTrialResult(
            trial_id=trial_id,
            profile=profile,
            tags=resolved_spec.tags,
            required_inputs=req_ids,
            outcome="check_failed",
            preflight_passed=True,
            apply_invoked=False,
            environment=environment,
            failure_step="check",
            error_message=err_msg,
            missing_requirements=req_ids,
        )

    # Step 3: Capture pre-start file boundaries
    try:
        pre_boundaries = await capture_file_boundaries(
            reader, resolved_spec, log_dir=log_dir, timeout_s=preflight_timeout_s
        )
    except TransportFailure as exc:
        return ProbeTrialResult(
            trial_id=trial_id,
            profile=profile,
            tags=resolved_spec.tags,
            required_inputs=req_ids,
            outcome="transport_error",
            preflight_passed=True,
            apply_invoked=False,
            environment=environment,
            failure_step="capture_boundaries",
            error_message=exc.error.comment,
            missing_requirements=req_ids,
        )

    # Step 4: Run apply under install_timeout_s (strictly decoupled from 30 s handle timeout)
    install_start_mono_s = monotonic()
    deadline_mono_s = install_start_mono_s + install_timeout_s
    applied_steps: tuple[str, ...] = ()
    failure_step: str | None = None
    error_message: str | None = None
    telegraf_version: str | None = None
    apt_cache_state: str | None = (
        str(check_payload["apt_cache_state"]) if "apt_cache_state" in check_payload else None
    )
    packages_done_mono_s: float | None = None
    logger_started_mono_s: float | None = None
    apply_ok = False
    outcome = "not_ready"

    try:
        apply_res = await run_h05_probe_step(reader, profile, "apply", timeout_s=install_timeout_s)
        apply_done_mono_s = monotonic()
        apply_payload = _parse_last_json_line(apply_res.stdout) or _parse_last_json_line(apply_res.stderr)

        raw_steps = apply_payload.get("applied_steps")
        if isinstance(raw_steps, list):
            applied_steps = tuple(str(step) for step in raw_steps)
        if _is_non_empty_str(apply_payload.get("telegraf_version")):
            telegraf_version = str(apply_payload["telegraf_version"])
        if _is_non_empty_str(apply_payload.get("apt_cache_state")):
            apt_cache_state = str(apply_payload["apt_cache_state"])

        raw_pkg_s = apply_payload.get("packages_done_s")
        if _is_finite_number(raw_pkg_s) and float(raw_pkg_s) >= 0:
            packages_done_mono_s = min(apply_done_mono_s, install_start_mono_s + float(raw_pkg_s))

        raw_log_s = apply_payload.get("logger_started_s")
        if _is_finite_number(raw_log_s) and float(raw_log_s) >= 0:
            logger_started_mono_s = min(apply_done_mono_s, install_start_mono_s + float(raw_log_s))

        if apply_res.exit_status != 0 or apply_payload.get("ok") is False:
            outcome = "apply_failed"
            failure_step = str(
                apply_payload.get("failure_step")
                or (applied_steps[-1] if applied_steps else "apply")
            )
            error_message = str(
                apply_payload.get("error")
                or apply_res.stderr.strip()
                or f"Шаг apply завершился с кодом {apply_res.exit_status}."
            )
        else:
            apply_ok = True
            if logger_started_mono_s is None:
                logger_started_mono_s = apply_done_mono_s
    except TransportFailure as exc:
        outcome = "timeout" if exc.error.subcode == "timeout" else "transport_error"
        failure_step = "apply"
        error_message = exc.error.comment

    # Step 5: Poll until every mandatory requirement confirms a valid new-instance record on disk
    confirmed: dict[str, FirstRecordEvidence] = {}
    last_check = FirstRecordCheckResult(
        ready=False,
        evidences=(),
        missing_requirements=resolved_spec.requirements,
        ready_mono_s=None,
    )

    if apply_ok:
        poll_budget_s = max(1.0, deadline_mono_s - monotonic())
        try:
            async with reader.open_session(timeout_s=poll_budget_s) as poll_session:
                while True:
                    pending_sources = {
                        req.src for req in resolved_spec.requirements if req.requirement_id not in confirmed
                    }
                    observed = await _read_observed_in_session(
                        poll_session,
                        resolved_spec,
                        log_dir=log_dir,
                        only_sources=pending_sources,
                        pre_boundaries=pre_boundaries,
                    )

                    poll_mono_s = monotonic()
                    last_check = verify_first_records_from_files(
                        resolved_spec,
                        pre_boundaries,
                        observed,
                        now_mono_s=poll_mono_s,
                        confirmed_so_far=confirmed,
                    )
                    confirmed = {ev.requirement_id: ev for ev in last_check.evidences}

                    if last_check.ready:
                        outcome = "ready"
                        break

                    remaining_after_s = deadline_mono_s - monotonic()
                    if remaining_after_s <= 0:
                        outcome = "not_ready"
                        failure_step = "first_record_timeout"
                        missing_list = ", ".join(req.requirement_id for req in last_check.missing_requirements)
                        error_message = (
                            f"Не подтверждены обязательные входы за таймаут установки: {missing_list}."
                        )
                        break

                    await sleep(min(poll_interval_s, remaining_after_s))
        except TransportFailure as exc:
            outcome = "timeout" if exc.error.subcode == "timeout" else "transport_error"
            failure_step = "verify_first_records"
            error_message = exc.error.comment

    # Step 6: Separate rollback duration measurement
    rollback_invoked = False
    rollback_exit_status: int | None = None
    cleanup_start_mono_s: float | None = None
    cleanup_done_mono_s: float | None = None
    cleanup_duration_s: float | None = None

    if run_rollback:
        rollback_invoked = True
        cleanup_start_mono_s = monotonic()
        try:
            rb_res = await run_h05_probe_step(reader, profile, "rollback", timeout_s=rollback_timeout_s)
            rollback_exit_status = rb_res.exit_status
        except TransportFailure as exc:
            if error_message is None:
                error_message = f"Сбой при откате: {exc.error.comment}"
        cleanup_done_mono_s = monotonic()
        cleanup_duration_s = max(0.0, cleanup_done_mono_s - cleanup_start_mono_s)

    ready_mono_s = last_check.ready_mono_s if outcome == "ready" else None
    readiness_duration_s = (
        max(0.0, ready_mono_s - install_start_mono_s) if ready_mono_s is not None else None
    )
    packages_duration_s = (
        max(0.0, packages_done_mono_s - install_start_mono_s)
        if packages_done_mono_s is not None
        else None
    )
    logger_start_duration_s = (
        max(0.0, logger_started_mono_s - install_start_mono_s)
        if logger_started_mono_s is not None
        else None
    )

    timing = ProbeTiming(
        install_start_mono_s=install_start_mono_s,
        packages_done_mono_s=packages_done_mono_s,
        logger_started_mono_s=logger_started_mono_s,
        first_record_confirmed_mono_s={
            ev.requirement_id: ev.confirmed_mono_s for ev in last_check.evidences
        },
        ready_mono_s=ready_mono_s,
        readiness_duration_s=readiness_duration_s,
        packages_duration_s=packages_duration_s,
        logger_start_duration_s=logger_start_duration_s,
        cleanup_start_mono_s=cleanup_start_mono_s,
        cleanup_done_mono_s=cleanup_done_mono_s,
        cleanup_duration_s=cleanup_duration_s,
    )

    return ProbeTrialResult(
        trial_id=trial_id,
        profile=profile,
        tags=resolved_spec.tags,
        required_inputs=req_ids,
        outcome=outcome,
        preflight_passed=True,
        apply_invoked=True,
        environment=environment,
        applied_steps=applied_steps,
        failure_step=failure_step,
        error_message=error_message,
        telegraf_version=telegraf_version,
        apt_cache_state=apt_cache_state,
        server_records_added=0,
        timing=timing,
        evidences=last_check.evidences,
        missing_requirements=tuple(req.requirement_id for req in last_check.missing_requirements),
        rollback_invoked=rollback_invoked,
        rollback_exit_status=rollback_exit_status,
    )


@dataclass(frozen=True)
class ProfileTimeoutStats:
    """Empirical summary for one H05 profile across repeated trials."""

    profile: H05ProfileName
    total_trials: int
    successful_trials: int
    failed_trials: int
    durations_s: tuple[float, ...]
    min_s: float | None
    median_s: float | None
    max_s: float | None
    spread_s: float | None
    cleanup_durations_s: tuple[float, ...]
    cleanup_clean_count: int
    cleanup_dirty_count: int
    cleanup_invalid_count: int
    failures: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "profile": self.profile,
            "total_trials": self.total_trials,
            "successful_trials": self.successful_trials,
            "failed_trials": self.failed_trials,
            "durations_s": [round(val, 3) for val in self.durations_s],
            "min_s": round(self.min_s, 3) if self.min_s is not None else None,
            "median_s": round(self.median_s, 3) if self.median_s is not None else None,
            "max_s": round(self.max_s, 3) if self.max_s is not None else None,
            "spread_s": round(self.spread_s, 3) if self.spread_s is not None else None,
            "cleanup_durations_s": [round(val, 3) for val in self.cleanup_durations_s],
            "cleanup_clean_count": self.cleanup_clean_count,
            "cleanup_dirty_count": self.cleanup_dirty_count,
            "cleanup_invalid_count": self.cleanup_invalid_count,
            "failures": list(self.failures),
        }


@dataclass(frozen=True)
class H05TimeoutProposal:
    """Evidence-backed installation timeout recommendation for §11."""

    per_profile: Mapping[H05ProfileName, ProfileTimeoutStats]
    total_trials: int
    successful_trials: int
    excluded_trials: int
    overall_max_readiness_s: float | None
    slowest_profile: H05ProfileName | None
    safety_factor: float
    min_buffer_s: float
    proposed_timeout_s: int | None
    rationale: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "per_profile": {
                profile: stats.to_dict() for profile, stats in self.per_profile.items()
            },
            "total_trials": self.total_trials,
            "successful_trials": self.successful_trials,
            "excluded_trials": self.excluded_trials,
            "overall_max_readiness_s": (
                round(self.overall_max_readiness_s, 3)
                if self.overall_max_readiness_s is not None
                else None
            ),
            "slowest_profile": self.slowest_profile,
            "safety_factor": self.safety_factor,
            "min_buffer_s": self.min_buffer_s,
            "proposed_timeout_s": self.proposed_timeout_s,
            "rationale": self.rationale,
        }


@dataclass(frozen=True)
class H05ProbeReport:
    """Complete H05 empirical report bundling environment, trials, and §11 timeout proposal."""

    generated_at: str
    manifest_version: str
    trials: tuple[ProbeTrialResult, ...]
    proposal: H05TimeoutProposal

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": "h05-report-v1",
            "generated_at": self.generated_at,
            "manifest_version": self.manifest_version,
            "trials": [trial.to_dict() for trial in self.trials],
            "proposal": self.proposal.to_dict(),
        }


def propose_install_timeout(
    trials: Sequence[ProbeTrialResult],
    *,
    safety_factor: float = 2.0,
    min_buffer_s: float = 30.0,
    rounding_step_s: int = 30,
) -> H05TimeoutProposal:
    """Aggregate H05 trials per profile and propose a justified installation timeout for §11.

    Trials with ``outcome != 'ready'`` or ``readiness_duration_s is None`` are strictly excluded
    from readiness timing statistics and recorded as failures.
    """
    if isinstance(safety_factor, bool) or safety_factor < 1.0:
        raise ValueError("Коэффициент запаса safety_factor должен быть не меньше 1.0.")
    if isinstance(min_buffer_s, bool) or min_buffer_s < 0:
        raise ValueError("Минимальный запас min_buffer_s не может быть отрицательным.")
    if isinstance(rounding_step_s, bool) or not isinstance(rounding_step_s, int) or rounding_step_s <= 0:
        raise ValueError("Шаг округления rounding_step_s должен быть положительным целым числом.")

    grouped: dict[H05ProfileName, list[ProbeTrialResult]] = {profile: [] for profile in H05_PROFILES}
    for trial in trials:
        grouped[trial.profile].append(trial)

    per_profile: dict[H05ProfileName, ProfileTimeoutStats] = {}
    all_ready_pairs: list[tuple[H05ProfileName, float]] = []
    total_success = 0
    total_excluded = 0

    for profile in H05_PROFILES:
        items = grouped[profile]
        durations: list[float] = []
        cleanup_durations: list[float] = []
        clean_cnt = 0
        dirty_cnt = 0
        invalid_cnt = 0
        failures: list[str] = []

        for item in items:
            if item.timing is not None and item.timing.cleanup_duration_s is not None:
                cleanup_durations.append(item.timing.cleanup_duration_s)
            if item.cleanup_audit is not None:
                if item.cleanup_audit.cleanup_verdict == "clean":
                    clean_cnt += 1
                elif item.cleanup_audit.cleanup_verdict == "dirty":
                    dirty_cnt += 1
                else:
                    invalid_cnt += 1

            if (
                item.outcome == "ready"
                and item.timing is not None
                and item.timing.readiness_duration_s is not None
            ):
                dur = item.timing.readiness_duration_s
                durations.append(dur)
                all_ready_pairs.append((profile, dur))
                total_success += 1
            else:
                total_excluded += 1
                reason = item.error_message or item.failure_step or item.outcome
                failures.append(f"{item.trial_id}: {item.outcome} ({reason})")

        min_s = min(durations) if durations else None
        median_s = float(statistics.median(durations)) if durations else None
        max_s = max(durations) if durations else None
        spread_s = (max_s - min_s) if (min_s is not None and max_s is not None) else None

        per_profile[profile] = ProfileTimeoutStats(
            profile=profile,
            total_trials=len(items),
            successful_trials=len(durations),
            failed_trials=len(items) - len(durations),
            durations_s=tuple(durations),
            min_s=min_s,
            median_s=median_s,
            max_s=max_s,
            spread_s=spread_s,
            cleanup_durations_s=tuple(cleanup_durations),
            cleanup_clean_count=clean_cnt,
            cleanup_dirty_count=dirty_cnt,
            cleanup_invalid_count=invalid_cnt,
            failures=tuple(failures),
        )

    if not all_ready_pairs:
        return H05TimeoutProposal(
            per_profile=MappingProxyType(per_profile),
            total_trials=len(trials),
            successful_trials=0,
            excluded_trials=total_excluded,
            overall_max_readiness_s=None,
            slowest_profile=None,
            safety_factor=safety_factor,
            min_buffer_s=min_buffer_s,
            proposed_timeout_s=None,
            rationale=(
                "Успешные замеры готовности отсутствуют: числовой предел установки по §11 "
                "не может быть предложен до получения полных подтверждённых свидетельств."
            ),
        )

    slowest_profile, overall_max = max(all_ready_pairs, key=lambda pair: pair[1])
    raw_limit = max(overall_max * safety_factor, overall_max + min_buffer_s)
    # Strictly greater than regular 30 s handle timeout and rounded up to rounding_step_s
    rounded = int(math.ceil(raw_limit / rounding_step_s) * rounding_step_s)
    proposed = max(rounded, int(REGULAR_HANDLE_TIMEOUT_S) + rounding_step_s)

    missing_profiles = [p for p in H05_PROFILES if per_profile[p].successful_trials == 0]
    coverage_note = (
        f" Покрыты все 4 профиля; самый долгий состав — {slowest_profile} ({overall_max:.2f} с)."
        if not missing_profiles
        else f" Неполное покрытие профилей (нет успешных повторов для: {', '.join(missing_profiles)})."
    )
    rationale = (
        f"Максимальное измеренное время от старта установки до подтверждения последней первой записи "
        f"составило {overall_max:.2f} с (профиль {slowest_profile}, успешных повторов: {total_success}, "
        f"исключённых: {total_excluded}). С коэффициентом запаса ×{safety_factor:.1f} и минимальным "
        f"буфером +{min_buffer_s:.0f} с на сетевые колебания apt, прогрев второго замера CPU и "
        f"сброс буфера на диск (округление вверх с шагом {rounding_step_s} с) предложен предел "
        f"установки {proposed} с (отдельно от таймаута обычной ручки 30 с)."
        f"{coverage_note}"
    )

    return H05TimeoutProposal(
        per_profile=MappingProxyType(per_profile),
        total_trials=len(trials),
        successful_trials=total_success,
        excluded_trials=total_excluded,
        overall_max_readiness_s=overall_max,
        slowest_profile=slowest_profile,
        safety_factor=safety_factor,
        min_buffer_s=min_buffer_s,
        proposed_timeout_s=proposed,
        rationale=rationale,
    )


def build_h05_probe_report(
    trials: Sequence[ProbeTrialResult],
    *,
    safety_factor: float = 2.0,
    min_buffer_s: float = 30.0,
    rounding_step_s: int = 30,
    generated_at: str | None = None,
) -> H05ProbeReport:
    """Build a complete JSON-serializable H05 probe report with per-profile stats and §11 proposal."""
    proposal = propose_install_timeout(
        trials,
        safety_factor=safety_factor,
        min_buffer_s=min_buffer_s,
        rounding_step_s=rounding_step_s,
    )
    ts = generated_at if generated_at is not None else datetime.now(UTC).isoformat()
    return H05ProbeReport(
        generated_at=ts,
        manifest_version=H05_MANIFEST_VERSION,
        trials=tuple(trials),
        proposal=proposal,
    )


__all__ = [
    "DEFAULT_H05_CHECK_TIMEOUT_S",
    "DEFAULT_H05_INSTALL_TIMEOUT_S",
    "DEFAULT_H05_POLL_INTERVAL_S",
    "DEFAULT_H05_ROLLBACK_TIMEOUT_S",
    "H05_ACTIONS",
    "H05_ALL_ALLOWED_ARGV",
    "H05_INSTALL_POLICIES",
    "H05_LOG_DIR",
    "H05_MANIFEST_VERSION",
    "H05_PROBE_ACCOUNT",
    "H05_PROBE_ARGV",
    "H05_PROBE_PATH",
    "H05_PROBE_RUN_AS",
    "H05_PROFILES",
    "H05_PROFILE_SPECS",
    "H05_TOOLKIT_VERSION",
    "REGULAR_HANDLE_TIMEOUT_S",
    "AuditVerdict",
    "CleanupAuditSummary",
    "EvidenceRecordKind",
    "FileBoundary",
    "FirstRecordCheckResult",
    "FirstRecordEvidence",
    "FirstRecordRequirement",
    "H05ActionName",
    "H05ProbeReport",
    "H05ProfileName",
    "H05ProfileSpec",
    "H05TimeoutProposal",
    "InputCollectionMode",
    "ObservedSourceFile",
    "ProbeEnvironmentMeta",
    "ProbeTiming",
    "ProbeTrialOutcome",
    "ProbeTrialResult",
    "ProfileTimeoutStats",
    "SourceFileBoundaries",
    "build_h05_probe_report",
    "capture_file_boundaries",
    "evaluate_cleanup_audit",
    "extract_new_bytes_beyond_boundary",
    "get_h05_probe_argv",
    "propose_install_timeout",
    "read_observed_source_files",
    "run_h05_probe_step",
    "run_h05_trial",
    "verify_first_records_from_files",
]
