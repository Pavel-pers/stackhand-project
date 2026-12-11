"""Synthetic history generation, shared H07/observation-source validator, and reversible seeds (E09).

Implements ``docs/plans/E/E-F04.md`` (E09 / F04-T03, F04-T06, F04-T08),
``docs/canon/contracts/observation-source.md``, ``docs/canon/design/telegraf-profiles.md``,
and ``docs/canon/design/sandbox.md``:
- Single shared schema validator (``validate_observation_line``, ``validate_jsonl_stream``) applied
  identically to BOTH synthetic history and live Telegraf JSONL lines, including ``coverage``
  (``open`` / ``advance`` / ``gap``) records.
- Strict confirmed-coverage interval evaluator (``compute_confirmed_coverage``): an ``open``-only
  stream or ``gap`` NEVER counts as a confirmed zero-event interval!
- Retention & rotation enforcement (``process`` & ``container_resources``: 1 active + 7 archives;
  all other sources: 1 active + 31 archives; 4 MiB or 24h thresholds).
- Explicit no-backfill guard forbidding historical backfill into ``journald`` or Docker daemon logs.
- Unified scenario-driven generator anchored to ``t0`` with ``Europe/Moscow`` local schedules
  (invariant across any UTC launch hour), VM hardware consistency, and ``evalbot``/``eval-seed``
  service login accounting for ``auth``.
- Reversible seeding engine enforcing the exact work-e2e prep sequence
  (persistent state -> stop loggers -> write history & dated files -> start loggers ->
  inject live events -> verify preconditions) and separating intended faults from seed defects.
"""

from __future__ import annotations

import json
import os
import posixpath
import shutil
from collections import defaultdict
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Literal
from zoneinfo import ZoneInfo

from stackhand.eval.probe_provisioning import assert_no_secrets
from stackhand.eval.stand_provision import assert_not_clean_probe, check_tcp_port_refused
from stackhand.handles.profiles import SOURCES_BY_NAME

MOSCOW_TZ = ZoneInfo("Europe/Moscow")

# Single Source of Truth from canonical Group H v1 (stackhand.handles.profiles.SOURCES_BY_NAME)
METRIC_SOURCES: frozenset[str] = frozenset(
    src for src, spec in SOURCES_BY_NAME.items() if spec.kind == "metric"
)
SNAPSHOT_SOURCES: frozenset[str] = frozenset(
    src for src, spec in SOURCES_BY_NAME.items() if spec.kind == "snapshot"
)
EVENT_SOURCES: frozenset[str] = frozenset(
    src for src, spec in SOURCES_BY_NAME.items() if spec.kind == "event"
)
SUPPORTED_SOURCES: frozenset[str] = frozenset(SOURCES_BY_NAME.keys())
OBSERVATION_KINDS: frozenset[str] = frozenset({"metric", "snapshot", "event"})
MULTI_SITE_SOURCES: frozenset[str] = frozenset({"web_errors", "web_probe"})
COVERAGE_STATES: frozenset[str] = frozenset({"open", "advance", "gap"})

# Rotation & retention limits (telegraf-profiles.md)
ROTATION_MAX_BYTES = 4 * 1024 * 1024  # 4 MiB
ROTATION_MAX_AGE_SECONDS = 86400  # 24 hours
RETENTION_ARCHIVES_BY_SRC: dict[str, int] = {
    src: (7 if src in {"process", "container_resources"} else 31)
    for src in SUPPORTED_SOURCES
}

# Daemon-timestamped log streams that MUST NEVER be historically backfilled (sandbox.md)
FORBIDDEN_BACKFILL_TARGETS: frozenset[str] = frozenset(
    {"journald", "systemd-journal", "docker_logs", "docker_daemon", "docker-daemon"}
)

WORK_E2E_PREP_SEQUENCE: tuple[str, ...] = (
    "persistent_state",
    "stop_loggers",
    "write_synthetic_history",
    "start_loggers",
    "inject_live_events",
    "verify_preconditions",
)


class BackfillForbiddenError(ValueError):
    """Raised when attempting to backfill daemon-timestamped ``journald`` or Docker logs."""


class ObservationSchemaError(ValueError):
    """Raised when an observation line fails ``observation-source.md`` validation."""


class RetentionLimitError(ValueError):
    """Raised when rotated archive count exceeds ``telegraf-profiles.md`` limits."""


# ---------------------------------------------------------------------------
# Strict Shared Observation Validator (observation-source.md & H07)
# ---------------------------------------------------------------------------


def _is_strict_int(val: Any) -> bool:
    return isinstance(val, int) and not isinstance(val, bool)


def _is_strict_number(val: Any) -> bool:
    return isinstance(val, (int, float)) and not isinstance(val, bool)


def _is_non_empty_str(val: Any) -> bool:
    return isinstance(val, str) and bool(val.strip())


@dataclass(frozen=True)
class ObservationLineValidation:
    """Validation result for a single Telegraf/synthetic JSONL observation line."""

    valid: bool
    errors: tuple[str, ...]
    record: dict[str, Any] | None = None
    is_coverage: bool = False
    src: str | None = None
    kind: str | None = None
    version: str | None = None
    timestamp: int | None = None
    stream_key: tuple[str, str | None, str | None] | None = None


def _validate_coverage_fields(
    tags: Mapping[str, Any],
    fields: Mapping[str, Any],
    src: str,
) -> list[str]:
    errors: list[str] = []
    state = fields.get("state")
    if state not in COVERAGE_STATES:
        errors.append(f"coverage.fields.state must be one of {sorted(COVERAGE_STATES)}, got {state!r}")

    cov_from = fields.get("from")
    cov_through = fields.get("through")
    if not _is_strict_int(cov_from) or cov_from <= 0:
        errors.append("coverage.fields.from must be a positive integer UTC timestamp")
    if not _is_strict_int(cov_through) or cov_through <= 0:
        errors.append("coverage.fields.through must be a positive integer UTC timestamp")

    if _is_strict_int(cov_from) and _is_strict_int(cov_through):
        if state == "open" and cov_from != cov_through:
            errors.append(f"coverage 'open' requires from == through, got {cov_from} != {cov_through}")
        elif state in {"advance", "gap"} and cov_from > cov_through:
            errors.append(f"coverage {state!r} requires from <= through, got {cov_from} > {cov_through}")

    if state == "gap":
        if not _is_non_empty_str(fields.get("reason")):
            errors.append("coverage 'gap' requires a non-empty string fields.reason")
    elif (
        "position" in fields
        and fields["position"] is not None
        and not _is_non_empty_str(fields["position"])
    ):
        errors.append("coverage fields.position must be a non-empty string when provided")

    if src in MULTI_SITE_SOURCES and not (
        _is_non_empty_str(tags.get("site")) or _is_non_empty_str(tags.get("target"))
    ):
        errors.append(f"multi-site coverage for {src!r} requires tags.site or tags.target")
    if "input" in tags and not _is_non_empty_str(tags.get("input")):
        errors.append("coverage tags.input must be a non-empty string when present")

    return errors


_PROCESS_NUMERIC_FIELDS: tuple[str, ...] = (
    "cpu_usage",
    "cpu_time_user",
    "cpu_time_system",
    "memory_usage",
)
_PROCESS_INT_FIELDS: tuple[str, ...] = (
    "memory_rss",
    "disk_read_bytes",
    "disk_write_bytes",
)
_CONTAINER_NUMERIC_FIELDS: tuple[str, ...] = (
    "usage_percent",
    "cpu_usage",
    "usage",
    "mem_usage",
    "limit",
    "exitcode",
    "started_at",
    "uptime_ns",
    "io_service_bytes_recursive_read",
    "io_service_bytes_recursive_write",
    "rx_bytes",
    "tx_bytes",
)


def _validate_source_fields(
    src: str,
    tags: Mapping[str, Any],
    fields: Mapping[str, Any],
    *,
    name: str = "",
) -> list[str]:
    errors: list[str] = []
    if src == "cpu":
        if not _is_non_empty_str(tags.get("cpu")):
            errors.append("cpu record requires non-empty tags.cpu (e.g. 'cpu-total')")
        if not (_is_strict_number(fields.get("usage_idle")) or _is_strict_number(fields.get("usage_active"))):
            errors.append("cpu record requires numeric usage_idle or usage_active")
    elif src == "mem":
        has_bytes = _is_strict_int(fields.get("total")) and _is_strict_int(fields.get("used"))
        has_pct = _is_strict_number(fields.get("used_percent"))
        if not (has_bytes or has_pct):
            errors.append("mem record requires integer total/used bytes or numeric used_percent")
    elif src == "diskio":
        if not _is_non_empty_str(tags.get("name")):
            errors.append("diskio record requires non-empty tags.name (block device)")
        if not _is_strict_number(fields.get("io_time")):
            errors.append("diskio record requires numeric io_time (ms)")
    elif src == "gpu":
        if not (
            _is_strict_number(fields.get("utilization_gpu"))
            or _is_strict_number(fields.get("gpu_busy_percent"))
        ):
            errors.append("gpu record requires numeric utilization_gpu or gpu_busy_percent (%)")
    elif src == "process":
        if "read_bytes" in fields or "write_bytes" in fields:
            errors.append(
                "process record must use Telegraf procstat fields disk_read_bytes/disk_write_bytes, "
                "not raw Linux /proc read_bytes/write_bytes"
            )
        if not _is_strict_int(fields.get("pid")):
            errors.append("process record requires integer fields.pid")
        if not _is_strict_int(fields.get("created_at")):
            errors.append("process record requires integer fields.created_at")
        has_proc_metric = any(_is_strict_number(fields.get(k)) for k in _PROCESS_NUMERIC_FIELDS) or any(
            _is_strict_int(fields.get(k)) for k in _PROCESS_INT_FIELDS
        )
        if not has_proc_metric:
            errors.append(
                "process record requires one of cpu_usage, cpu_time_user, cpu_time_system, "
                "memory_rss, memory_usage, disk_read_bytes, or disk_write_bytes"
            )
    elif src == "volumes":
        if not _is_non_empty_str(tags.get("path")):
            errors.append("volumes record requires non-empty tags.path mount point")
        for fkey in ("total", "used", "free"):
            if not _is_strict_int(fields.get(fkey)):
                errors.append(f"volumes record requires integer bytes field {fkey!r}")
    elif src == "dirs":
        if not (_is_non_empty_str(tags.get("path")) or _is_non_empty_str(tags.get("dir"))):
            errors.append("dirs record requires non-empty tags.path or tags.dir")
        size_val = fields.get("size_bytes")
        if not _is_strict_int(size_val) or size_val < 0:
            errors.append("dirs record requires non-negative integer fields.size_bytes")
    elif src == "jobs":
        has_valid_indicator = False
        if "snapshot_complete" in fields:
            if isinstance(fields["snapshot_complete"], bool):
                has_valid_indicator = True
            else:
                errors.append("jobs record fields.snapshot_complete must be a boolean")
        if "jobs_count" in fields:
            jc = fields["jobs_count"]
            if _is_strict_int(jc) and jc >= 0:
                has_valid_indicator = True
            else:
                errors.append("jobs record fields.jobs_count must be a non-negative integer")
        if "jobs_json" in fields:
            raw_jj = fields["jobs_json"]
            if not isinstance(raw_jj, str):
                errors.append("jobs record fields.jobs_json must be a JSON list string")
            else:
                try:
                    parsed_jj = json.loads(raw_jj)
                except json.JSONDecodeError as exc:
                    errors.append(f"jobs record fields.jobs_json is invalid JSON: {exc}")
                else:
                    if isinstance(parsed_jj, list):
                        has_valid_indicator = True
                    else:
                        errors.append("jobs record fields.jobs_json must decode to a JSON list")
        if "jobs" in fields:
            if isinstance(fields["jobs"], list):
                has_valid_indicator = True
            else:
                errors.append("jobs record fields.jobs must be a list")
        if not has_valid_indicator and not errors:
            errors.append(
                "jobs snapshot record requires canonical H v1 fields "
                "(snapshot_complete bool, non-negative jobs_count, jobs_json list string, or jobs list)"
            )
    elif src == "job_runs":
        if not _is_non_empty_str(fields.get("job")):
            errors.append("job_runs record requires non-empty fields.job")
        if not _is_strict_int(fields.get("started_at")):
            errors.append("job_runs record requires integer fields.started_at (UTC seconds)")
    elif src == "backup_files":
        if not (_is_non_empty_str(tags.get("path")) or _is_non_empty_str(tags.get("target"))):
            errors.append("backup_files snapshot requires non-empty tags.path or tags.target")
        if fields.get("status") != "ok":
            errors.append("backup_files snapshot requires fields.status == 'ok'")
        fc = fields.get("file_count")
        if not _is_strict_int(fc) or fc < 0:
            errors.append("backup_files snapshot requires non-negative integer fields.file_count")
        raw_fj = fields.get("files_json")
        if not isinstance(raw_fj, str):
            errors.append("backup_files snapshot requires fields.files_json JSON list string")
        else:
            try:
                parsed_fj = json.loads(raw_fj)
            except json.JSONDecodeError as exc:
                errors.append(f"backup_files snapshot fields.files_json is invalid JSON: {exc}")
            else:
                if not isinstance(parsed_fj, list):
                    errors.append("backup_files snapshot fields.files_json must decode to a JSON list")
        tb = fields.get("total_bytes")
        if not _is_strict_int(tb) or tb < 0:
            errors.append("backup_files snapshot requires non-negative integer fields.total_bytes")
        if "latest_mtime" in fields and fields["latest_mtime"] is not None:
            lm = fields["latest_mtime"]
            if not _is_strict_int(lm) or lm < 0:
                errors.append("backup_files snapshot fields.latest_mtime must be a non-negative integer")
    elif src == "services":
        if not _is_non_empty_str(fields.get("unit")):
            errors.append("services record requires non-empty fields.unit")
        if not _is_non_empty_str(fields.get("transition")):
            errors.append("services record requires non-empty fields.transition")
    elif src == "auth":
        if fields.get("result") not in {"success", "failed"}:
            errors.append("auth record requires fields.result in {'success', 'failed'}")
        if not _is_non_empty_str(fields.get("user")):
            errors.append("auth record requires non-empty fields.user")
        if not _is_non_empty_str(fields.get("remote_ip")):
            errors.append("auth record requires non-empty fields.remote_ip")
    elif src == "log_errors":
        if not (
            _is_non_empty_str(fields.get("service"))
            or _is_non_empty_str(fields.get("unit"))
            or _is_non_empty_str(tags.get("unit"))
        ):
            errors.append("log_errors record requires non-empty fields.service, fields.unit, or tags.unit")
        prio = fields.get("priority")
        if not _is_strict_int(prio) or not (0 <= prio <= 3):
            errors.append("log_errors record requires integer fields.priority in 0..3")
    elif src == "web_errors":
        if not _is_non_empty_str(tags.get("site")):
            errors.append("web_errors record requires non-empty tags.site")
        code = fields.get("status_code", fields.get("status"))
        if not _is_strict_int(code) or not (400 <= code <= 599):
            errors.append("web_errors record requires HTTP error integer status_code in 400..599")
    elif src == "web_probe":
        if not (_is_non_empty_str(tags.get("target")) or _is_non_empty_str(tags.get("site"))):
            errors.append("web_probe record requires non-empty tags.target or tags.site")
        has_probe_outcome = (
            _is_strict_number(fields.get("response_time"))
            or _is_strict_int(fields.get("result_code"))
            or _is_non_empty_str(fields.get("result_type"))
        )
        if not has_probe_outcome:
            errors.append(
                "web_probe record requires numeric fields.response_time or Telegraf probe outcome "
                "(integer result_code or non-empty result_type)"
            )
    elif src == "container_resources":
        if "n_containers" in fields:
            if not _is_strict_int(fields["n_containers"]) or fields["n_containers"] < 0:
                errors.append("container_resources summary requires non-negative int n_containers")
        elif (
            name == "docker"
            and "memory_total" in fields
            and not (
                _is_non_empty_str(tags.get("container_name"))
                or _is_non_empty_str(tags.get("container_id"))
                or _is_non_empty_str(fields.get("name"))
            )
        ):
            if not _is_strict_int(fields["memory_total"]) or fields["memory_total"] < 0:
                errors.append("container_resources engine memory_total must be a non-negative int")
        else:
            if not (
                _is_non_empty_str(tags.get("container_name"))
                or _is_non_empty_str(tags.get("container_id"))
                or _is_non_empty_str(fields.get("name"))
            ):
                errors.append(
                    "container_resources record requires container_name, container_id, fields.name, "
                    "or engine n_containers"
                )
            has_ctr_metric = any(_is_strict_number(fields.get(k)) for k in _CONTAINER_NUMERIC_FIELDS) or isinstance(
                fields.get("oomkilled"), bool
            )
            if not has_ctr_metric:
                errors.append(
                    "container_resources record requires a valid Telegraf docker container metric field "
                    "(usage_percent, cpu_usage, usage, mem_usage, limit, exitcode, oomkilled, "
                    "started_at, uptime_ns, io_service_bytes_recursive_read/write, rx_bytes, tx_bytes)"
                )
    elif src == "container_events":
        if not (_is_non_empty_str(fields.get("container_id")) or _is_non_empty_str(fields.get("id"))):
            errors.append("container_events record requires container_id or id")
        if not _is_non_empty_str(fields.get("action")):
            errors.append("container_events record requires non-empty fields.action")
    return errors


def validate_observation_line(
    raw_line: str | Mapping[str, Any],
    *,
    expected_v: str | None = "1",
    expected_src: str | None = None,
) -> ObservationLineValidation:
    """Validate ONE Telegraf or synthetic JSONL observation line against ``observation-source.md``."""
    errors: list[str] = []
    if isinstance(raw_line, str):
        try:
            parsed = json.loads(raw_line)
        except json.JSONDecodeError as exc:
            return ObservationLineValidation(valid=False, errors=(f"invalid JSON: {exc}",))
    elif isinstance(raw_line, Mapping):
        parsed = dict(raw_line)
    else:
        return ObservationLineValidation(valid=False, errors=("line must be JSON string or mapping",))

    if not isinstance(parsed, dict):
        return ObservationLineValidation(valid=False, errors=("observation record must be a JSON object",))

    required_top = {"name", "tags", "fields", "timestamp"}
    missing_top = required_top - set(parsed.keys())
    if missing_top:
        errors.append(f"missing required top-level keys: {sorted(missing_top)}")

    name = parsed.get("name")
    if not _is_non_empty_str(name):
        errors.append("top-level 'name' must be a non-empty string")

    tags = parsed.get("tags")
    if not isinstance(tags, dict):
        errors.append("top-level 'tags' must be a JSON object")
        tags = {}

    fields = parsed.get("fields")
    if not isinstance(fields, dict) or not fields:
        errors.append("top-level 'fields' must be a non-empty JSON object")
        fields = {}

    ts = parsed.get("timestamp")
    if not _is_strict_int(ts) or ts <= 0:
        errors.append("top-level 'timestamp' must be a positive integer Unix UTC timestamp (seconds)")

    kind = tags.get("kind")
    src = tags.get("src")
    version = tags.get("v")
    if not _is_non_empty_str(kind) or kind not in OBSERVATION_KINDS:
        errors.append(f"tags.kind must be one of {sorted(OBSERVATION_KINDS)}, got {kind!r}")
    if not _is_non_empty_str(src) or src not in SUPPORTED_SOURCES:
        errors.append(f"tags.src must be one of canonical Telegraf sources, got {src!r}")
    if not _is_non_empty_str(version):
        errors.append("tags.v must be a non-empty toolkit version string")
    elif expected_v is not None and version != expected_v:
        errors.append(f"incompatible tags.v={version!r}; expected {expected_v!r}")

    if expected_src is not None and src != expected_src:
        errors.append(f"tags.src={src!r} does not match expected_src={expected_src!r}")

    if isinstance(src, str) and src in SOURCES_BY_NAME and isinstance(kind, str):
        expected_kind = SOURCES_BY_NAME[src].kind
        if kind != expected_kind:
            errors.append(f"source {src!r} expects tags.kind={expected_kind!r}, got {kind!r}")

    is_coverage = fields.get("record_class") == "coverage"
    if isinstance(src, str) and src in SUPPORTED_SOURCES:
        if is_coverage:
            errors.extend(_validate_coverage_fields(tags, fields, src))
        else:
            errors.extend(_validate_source_fields(src, tags, fields, name=name if isinstance(name, str) else ""))

    site_or_target = tags.get("site") or tags.get("target")
    input_id = tags.get("input")
    stream_key = (
        (str(src), str(site_or_target) if site_or_target else None, str(input_id) if input_id else None)
        if isinstance(src, str)
        else None
    )

    return ObservationLineValidation(
        valid=len(errors) == 0,
        errors=tuple(errors),
        record=parsed,
        is_coverage=is_coverage,
        src=src if isinstance(src, str) else None,
        kind=kind if isinstance(kind, str) else None,
        version=version if isinstance(version, str) else None,
        timestamp=ts if _is_strict_int(ts) else None,
        stream_key=stream_key,
    )


@dataclass(frozen=True)
class StreamValidationReport:
    """Aggregate validation result for a JSONL stream (synthetic or live Telegraf)."""

    ok: bool
    total_lines: int
    valid_lines: int
    invalid_lines: int
    coverage_lines: int
    data_lines: int
    errors_by_line: dict[int, tuple[str, ...]]
    records: tuple[dict[str, Any], ...]


def validate_jsonl_stream(
    lines: Sequence[str | Mapping[str, Any]],
    *,
    expected_v: str | None = "1",
    expected_src: str | None = None,
) -> StreamValidationReport:
    """Validate an entire JSONL sequence with the shared ``observation-source.md`` validator."""
    errors_by_line: dict[int, tuple[str, ...]] = {}
    records: list[dict[str, Any]] = []
    valid_lines = 0
    coverage_lines = 0
    data_lines = 0

    non_empty_idx = 0
    for raw in lines:
        if isinstance(raw, str) and not raw.strip():
            continue
        non_empty_idx += 1
        res = validate_observation_line(raw, expected_v=expected_v, expected_src=expected_src)
        if res.valid and res.record is not None:
            valid_lines += 1
            records.append(res.record)
            if res.is_coverage:
                coverage_lines += 1
            else:
                data_lines += 1
        else:
            errors_by_line[non_empty_idx] = res.errors

    return StreamValidationReport(
        ok=len(errors_by_line) == 0,
        total_lines=non_empty_idx,
        valid_lines=valid_lines,
        invalid_lines=len(errors_by_line),
        coverage_lines=coverage_lines,
        data_lines=data_lines,
        errors_by_line=errors_by_line,
        records=tuple(records),
    )


# ---------------------------------------------------------------------------
# Coverage Interval Evaluation (observation-source.md: open / advance / gap)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class CoverageEvaluation:
    """Proven continuous coverage intervals vs uncovered portions for an event stream."""

    stream_key: tuple[str, str | None, str | None]
    window_start: int
    window_end: int
    ready_at: int | None
    confirmed_intervals: tuple[tuple[int, int], ...]
    uncovered_intervals: tuple[tuple[int, int], ...]
    gap_reasons: tuple[str, ...]
    fully_covered: bool
    event_count_in_window: int
    zero_events_confirmed: bool
    warnings: tuple[str, ...]


def _merge_intervals(intervals: Sequence[tuple[int, int]]) -> list[tuple[int, int]]:
    non_empty = sorted((s, e) for s, e in intervals if s < e)
    if not non_empty:
        return []
    merged: list[tuple[int, int]] = [non_empty[0]]
    for s, e in non_empty[1:]:
        prev_s, prev_e = merged[-1]
        if s <= prev_e:
            merged[-1] = (prev_s, max(prev_e, e))
        else:
            merged.append((s, e))
    return merged


def _subtract_intervals(
    window: tuple[int, int],
    covered: Sequence[tuple[int, int]],
) -> list[tuple[int, int]]:
    w_start, w_end = window
    if w_start >= w_end:
        return []
    uncovered: list[tuple[int, int]] = []
    cursor = w_start
    for s, e in covered:
        cs = max(s, w_start)
        ce = min(e, w_end)
        if cs >= ce:
            continue
        if cs > cursor:
            uncovered.append((cursor, cs))
        cursor = max(cursor, ce)
    if cursor < w_end:
        uncovered.append((cursor, w_end))
    return uncovered


def compute_confirmed_coverage(
    records: Sequence[Mapping[str, Any]],
    *,
    src: str,
    window_start: int,
    window_end: int,
    site_or_target: str | None = None,
    input_id: str | None = None,
    expected_v: str = "1",
) -> CoverageEvaluation:
    """Compute confirmed coverage intervals for one logical event stream within ``[window_start, window_end)``.

    Enforces ``observation-source.md`` semantics:
    - ``open`` alone (``from == through``) confirms readiness at that instant, NEVER prior or future zero events.
    - Only contiguous ``open`` -> ``advance`` chains (same stream, uninterrupted) form confirmed intervals.
    - ``gap`` breaks continuity and records its non-empty reason; a new ``open`` is required afterwards.
    - ``zero_events_confirmed`` is ``True`` ONLY when ``fully_covered`` is ``True`` and ``event_count_in_window == 0``.
    """
    if window_start >= window_end:
        raise ValueError("window_start must be strictly less than window_end")

    target_key = (src, site_or_target, input_id)
    cov_records: list[dict[str, Any]] = []
    event_count = 0

    for rec in records:
        val = validate_observation_line(rec, expected_v=expected_v, expected_src=src)
        if not val.valid or val.record is None or val.stream_key != target_key:
            continue
        if val.is_coverage:
            cov_records.append(val.record)
        else:
            ts = val.timestamp
            if ts is not None and window_start <= ts < window_end:
                event_count += 1

    cov_records.sort(key=lambda r: (int(r["fields"]["from"]), int(r["fields"]["through"]), int(r["timestamp"])))

    raw_confirmed: list[tuple[int, int]] = []
    gap_reasons: list[str] = []
    ready_at: int | None = None
    active_cursor: int | None = None

    for rec in cov_records:
        f = rec["fields"]
        state = f["state"]
        c_from = int(f["from"])
        c_through = int(f["through"])

        if state == "open":
            if ready_at is None:
                ready_at = c_from
            active_cursor = c_through
        elif state == "advance":
            if active_cursor is not None and c_from == active_cursor and c_through > c_from:
                raw_confirmed.append((c_from, c_through))
                active_cursor = c_through
            else:
                # Discontinuous advance without matching open/cursor cannot silently confirm the missing gap
                if c_through > c_from:
                    raw_confirmed.append((c_from, c_through))
                active_cursor = c_through
        elif state == "gap":
            gap_reasons.append(str(f["reason"]))
            active_cursor = None

    merged_all = _merge_intervals(raw_confirmed)
    clipped = [
        (max(s, window_start), min(e, window_end))
        for s, e in merged_all
        if min(e, window_end) > max(s, window_start)
    ]
    uncovered = _subtract_intervals((window_start, window_end), clipped)
    fully_covered = len(uncovered) == 0

    warnings: list[str] = []
    if not fully_covered:
        warnings.append(
            f"Неполное покрытие источника {src!r} в окне [{window_start}, {window_end}): "
            f"неподтверждённые интервалы {uncovered}."
        )
    for reason in gap_reasons:
        warnings.append(f"Разрыв покрытия ({src}): {reason}")

    return CoverageEvaluation(
        stream_key=target_key,
        window_start=window_start,
        window_end=window_end,
        ready_at=ready_at,
        confirmed_intervals=tuple(clipped),
        uncovered_intervals=tuple(uncovered),
        gap_reasons=tuple(gap_reasons),
        fully_covered=fully_covered,
        event_count_in_window=event_count,
        zero_events_confirmed=fully_covered and event_count == 0,
        warnings=tuple(warnings),
    )


# ---------------------------------------------------------------------------
# Rotation & Retention Helpers (telegraf-profiles.md)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class RotatedFilePlan:
    """Planned active + rotated archive files for one Telegraf ``src`` respecting retention caps."""

    src: str
    active_filename: str
    files: dict[str, tuple[str, ...]]  # filename -> chronological JSONL lines
    max_archives: int
    dropped_archive_count: int


def check_retention_compliance(src: str, filenames: Sequence[str]) -> tuple[bool, int, int]:
    """Verify total files for ``src`` do not exceed ``1 + RETENTION_ARCHIVES_BY_SRC[src]``."""
    if src not in RETENTION_ARCHIVES_BY_SRC:
        raise ValueError(f"Unknown Telegraf source {src!r}")
    max_total = 1 + RETENTION_ARCHIVES_BY_SRC[src]
    actual = len(filenames)
    return actual <= max_total, actual, max_total


def plan_rotated_files(
    src: str,
    jsonl_lines: Sequence[str],
    *,
    max_bytes: int = ROTATION_MAX_BYTES,
    max_age_seconds: int = ROTATION_MAX_AGE_SECONDS,
) -> RotatedFilePlan:
    """Partition chronological JSONL lines into active ``<src>.jsonl`` + rotated archives.

    Rotates at the FIRST threshold reached (24h span OR 4 MiB byte size) and enforces the exact
    retention cap (1+7 for ``process`` and ``container_resources``; 1+31 for all other sources).
    """
    if src not in RETENTION_ARCHIVES_BY_SRC:
        raise ValueError(f"Unknown Telegraf source {src!r}")
    max_archives = RETENTION_ARCHIVES_BY_SRC[src]
    max_total_files = 1 + max_archives

    if not jsonl_lines:
        return RotatedFilePlan(
            src=src,
            active_filename=f"{src}.jsonl",
            files={f"{src}.jsonl": ()},
            max_archives=max_archives,
            dropped_archive_count=0,
        )

    chunks: list[list[str]] = []
    current: list[str] = []
    current_bytes = 0
    chunk_start_ts: int | None = None

    for line in jsonl_lines:
        parsed = json.loads(line)
        ts = int(parsed["timestamp"])
        line_bytes = len(line.encode("utf-8")) + 1
        if current and (
            (current_bytes + line_bytes > max_bytes)
            or (chunk_start_ts is not None and (ts - chunk_start_ts) >= max_age_seconds)
        ):
            chunks.append(current)
            current = []
            current_bytes = 0
            chunk_start_ts = None
        if chunk_start_ts is None:
            chunk_start_ts = ts
        current.append(line)
        current_bytes += line_bytes
    if current:
        chunks.append(current)

    dropped = max(0, len(chunks) - max_total_files)
    retained = chunks[-max_total_files:]

    # Newest chunk is active <src>.jsonl; older chunks are <src>.jsonl.1 .. .N (newest archive = .1)
    files: dict[str, tuple[str, ...]] = {}
    active = retained[-1]
    files[f"{src}.jsonl"] = tuple(active)
    older = list(reversed(retained[:-1]))
    for idx, chunk in enumerate(older, start=1):
        files[f"{src}.jsonl.{idx}"] = tuple(chunk)

    return RotatedFilePlan(
        src=src,
        active_filename=f"{src}.jsonl",
        files=files,
        max_archives=max_archives,
        dropped_archive_count=dropped,
    )


# ---------------------------------------------------------------------------
# Europe/Moscow Schedules & Unified Scenario-Driven History Generator
# ---------------------------------------------------------------------------


def moscow_scheduled_times(
    t0: datetime,
    *,
    hour: int,
    minute: int = 0,
    days_back: int = 7,
    weekday: int | None = None,
) -> list[datetime]:
    """Compute exact UTC instants for a local ``Europe/Moscow`` schedule prior to ``t0``.

    Guarantees local schedules (e.g., ``srv-1c`` nightly backup at ``02:00 Europe/Moscow``)
    stay strictly at ``02:00`` Moscow time regardless of what UTC hour ``t0`` starts at.
    """
    if t0.tzinfo is None or t0.utcoffset() is None:
        raise ValueError("t0 must be a timezone-aware datetime")
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        raise ValueError(f"Invalid schedule hour/minute: {hour}:{minute}")
    if days_back < 1:
        raise ValueError("days_back must be >= 1")
    if weekday is not None and not (0 <= weekday <= 6):
        raise ValueError("weekday must be in 0 (Mon) .. 6 (Sun)")

    t0_utc = t0.astimezone(UTC)
    t0_msk = t0_utc.astimezone(MOSCOW_TZ)
    base_date = t0_msk.date()

    instants: list[datetime] = []
    # Include base_date down to base_date - days_back so recent same-day runs (< t0) are captured
    for offset in range(days_back, -1, -1):
        cand_date = base_date - timedelta(days=offset)
        if weekday is not None and cand_date.weekday() != weekday:
            continue
        local_dt = datetime(cand_date.year, cand_date.month, cand_date.day, hour, minute, tzinfo=MOSCOW_TZ)
        utc_dt = local_dt.astimezone(UTC)
        if utc_dt < t0_utc:
            instants.append(utc_dt)

    # Trim to at most the last `days_back` window relative to t0_utc
    cutoff = t0_utc - timedelta(days=days_back)
    return [dt for dt in instants if dt >= cutoff]


def make_coverage_record(
    *,
    src: str,
    state: Literal["open", "advance", "gap"],
    cov_from: int,
    cov_through: int,
    v: str = "1",
    position: str | None = None,
    reason: str | None = None,
    site: str | None = None,
    target: str | None = None,
    input_id: str | None = None,
    timestamp: int | None = None,
) -> dict[str, Any]:
    """Construct a canonical ``observation-source.md`` coverage record and validate it."""
    kind = SOURCES_BY_NAME[src].kind if src in SOURCES_BY_NAME else ("event" if src in EVENT_SOURCES else "metric")
    tags: dict[str, str] = {"kind": kind, "src": src, "v": v}
    if site is not None:
        tags["site"] = site
    if target is not None:
        tags["target"] = target
    if input_id is not None:
        tags["input"] = input_id

    fields: dict[str, Any] = {
        "record_class": "coverage",
        "state": state,
        "from": int(cov_from),
        "through": int(cov_through),
    }
    if position is not None:
        fields["position"] = position
    if reason is not None:
        fields["reason"] = reason

    rec = {
        "name": "coverage",
        "tags": tags,
        "fields": fields,
        "timestamp": int(timestamp if timestamp is not None else cov_through),
    }
    val = validate_observation_line(rec, expected_v=v, expected_src=src)
    if not val.valid:
        raise ObservationSchemaError(f"Generated invalid coverage record: {val.errors}")
    return rec


def make_auth_event_record(
    *,
    timestamp: int,
    result: Literal["success", "failed"],
    user: str,
    remote_ip: str,
    method: str = "publickey",
    v: str = "1",
    account_role: Literal["scenario_user", "system_evalbot", "seeding_eval_seed"] = "scenario_user",
    event_uid: str | None = None,
) -> dict[str, Any]:
    """Construct a canonical ``auth`` event record validated by ``observation-source.md``."""
    tags: dict[str, str] = {"kind": "event", "src": "auth", "v": v}
    fields: dict[str, Any] = {
        "result": result,
        "user": user,
        "remote_ip": remote_ip,
        "method": method,
        "account_role": account_role,
    }
    if event_uid is not None:
        fields["event_uid"] = event_uid
    rec = {
        "name": "auth",
        "tags": tags,
        "fields": fields,
        "timestamp": int(timestamp),
    }
    val = validate_observation_line(rec, expected_v=v, expected_src="auth")
    if not val.valid:
        raise ObservationSchemaError(f"Generated invalid auth record: {val.errors}")
    return rec


@dataclass(frozen=True)
class ScheduledJobSpec:
    """Local ``Europe/Moscow`` scheduled job (e.g. ``srv-1c`` nightly ``pg_dump`` at 02:00)."""

    job_name: str
    cron_expr: str
    command: str
    moscow_hour: int
    moscow_minute: int = 0
    days_back: int = 3
    weekday: int | None = None
    duration_s: int = 600
    exit_code: int = 0
    output_tail: str = "pg_dump completed cleanly"
    backup_dir: str | None = None
    backup_filename_template: str | None = None
    backup_size_bytes: int = 104_857_600


@dataclass(frozen=True)
class AuthEventSpec:
    """Scenario auth event (relative to ``t0``) including ``evalbot``/``eval-seed`` service logins."""

    offset_seconds: int  # relative to t0 (e.g. -3600 = 1h before t0)
    result: Literal["success", "failed"]
    user: str
    remote_ip: str
    method: str = "publickey"
    account_role: Literal["scenario_user", "system_evalbot", "seeding_eval_seed"] = "scenario_user"
    repeat_count: int = 1
    spacing_seconds: int = 5


@dataclass(frozen=True)
class DatedFileSpec:
    """Explicit dated file to create on disk and optionally mirror in ``backup_files`` snapshots."""

    path: str
    content: str
    mtime_utc: datetime | None = None
    offset_seconds_from_t0: int | None = None
    mode: int = 0o644
    include_in_backup_files_src: bool = True


@dataclass(frozen=True)
class TextLogSpec:
    """Permitted static text log backfill (syslog, nginx, import_price, cron). NEVER journald/Docker!"""

    target_kind: str  # e.g. "syslog", "nginx_access", "import_price", "cron"
    path: str
    lines: tuple[str, ...]


@dataclass(frozen=True)
class CoverageGapSpec:
    """Optional coverage gap injected into an event stream to test partial/unconfirmed coverage."""

    src: str
    gap_start_offset_s: int
    gap_end_offset_s: int | None  # None -> gap remains open until t0 (no re-open!)
    reason: str
    site: str | None = None
    input_id: str | None = None


@dataclass(frozen=True)
class LiveEventSpec:
    """Fresh live event injected AFTER loggers start (permitted for journald, Docker, SSH auth, CPU)."""

    event_id: str
    kind: Literal["ssh_login", "cpu_load", "docker_event", "journald_error", "custom"]
    description: str
    params: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ScenarioSpec:
    """Single unified scenario description generating persistent state, history, files, and live events."""

    scenario_id: str
    host_name: str
    history_hours: int = 24
    include_cpu_mem: bool = True
    cpu_idle_pct: float = 76.0
    mem_used_pct: float = 42.0
    scheduled_jobs: tuple[ScheduledJobSpec, ...] = ()
    auth_events: tuple[AuthEventSpec, ...] = ()
    dated_files: tuple[DatedFileSpec, ...] = ()
    text_logs: tuple[TextLogSpec, ...] = ()
    coverage_gaps: tuple[CoverageGapSpec, ...] = ()
    live_events: tuple[LiveEventSpec, ...] = ()
    backfill_targets: tuple[str, ...] = ()
    include_system_service_logins: bool = True
    evalbot_source_ip: str = "10.0.1.250"
    eval_seed_source_ip: str = "10.0.1.40"
    log_dir: str = "/var/log/stackhand"
    include_all_sources: bool = False
    watched_dirs: tuple[str, ...] = ()
    empty_backup_dirs: tuple[str, ...] = ()
    include_empty_jobs_snapshot: bool = False
    containers: tuple[str, ...] = ()
    web_site: str = "portal"
    web_input_id: str = "front"
    web_probe_target: str = "front"
    web_probe_url: str = "http://127.0.0.1:18081/health"


@dataclass(frozen=True)
class GeneratedDatedFile:
    path: str
    content: str
    mtime_utc: int
    mode: int = 0o644


@dataclass(frozen=True)
class GeneratedHistoryBundle:
    """Complete schema-validated synthetic history + disk files + ground truth anchored to ``t0``."""

    scenario_id: str
    host_name: str
    t0_utc: str
    t0_epoch: int
    toolkit_version: str
    jsonl_by_src: dict[str, tuple[str, ...]]
    rotated_plans: dict[str, RotatedFilePlan]
    dated_files: tuple[GeneratedDatedFile, ...]
    text_logs: dict[str, tuple[str, ...]]
    expected_ground_truth: dict[str, Any]
    validation_summary: dict[str, dict[str, Any]]


def _assert_no_forbidden_backfill(spec: ScenarioSpec) -> None:
    for tgt in spec.backfill_targets:
        if tgt.strip().lower() in FORBIDDEN_BACKFILL_TARGETS:
            raise BackfillForbiddenError(
                f"Historical backfill into {tgt!r} is strictly forbidden (sandbox.md): "
                "journald and Docker daemon logs assign timestamps at write time; use fresh live_events."
            )
    for tlog in spec.text_logs:
        if tlog.target_kind.strip().lower() in FORBIDDEN_BACKFILL_TARGETS:
            raise BackfillForbiddenError(
                f"TextLogSpec target_kind={tlog.target_kind!r} is forbidden: "
                "never backfill journald or Docker daemon logs."
            )


def generate_synthetic_history(
    spec: ScenarioSpec,
    *,
    t0: datetime,
    host_inventory: Mapping[str, Any] | None = None,
    v: str = "1",
) -> GeneratedHistoryBundle:
    """Generate unified synthetic Telegraf JSONL, dated files, and ground truth anchored to ``t0``."""
    assert_not_clean_probe(spec.host_name)
    _assert_no_forbidden_backfill(spec)
    if t0.tzinfo is None or t0.utcoffset() is None:
        raise ValueError("t0 must be a timezone-aware datetime")

    t0_utc = t0.astimezone(UTC)
    t0_epoch = int(t0_utc.timestamp())
    hist_start_epoch = t0_epoch - int(spec.history_hours * 3600)

    # Extract actual VM hardware from before.json inventory when provided (Inv 2 & Inv 4)
    hw = (host_inventory or {}).get("hardware") or {}
    mem_total_bytes = int(hw.get("memory_bytes") or 4 * 1024**3)
    disk_total_bytes = int(hw.get("disk_bytes") or 40 * 1024**3)
    vcpu = int(hw.get("vcpu") or 2)

    records_by_src: dict[str, list[dict[str, Any]]] = defaultdict(list)
    dated_files: list[GeneratedDatedFile] = []
    text_logs_out: dict[str, tuple[str, ...]] = {}

    # 1. Periodic CPU & Memory (5-minute intervals) + Volumes (hourly)
    if spec.include_cpu_mem or spec.include_all_sources:
        step_5m = 300
        ts = hist_start_epoch
        mem_used_bytes = int(mem_total_bytes * (spec.mem_used_pct / 100.0))
        mem_avail_bytes = max(0, mem_total_bytes - mem_used_bytes)
        while ts < t0_epoch:
            records_by_src["cpu"].append(
                {
                    "name": "cpu",
                    "tags": {"cpu": "cpu-total", "host": spec.host_name, "kind": "metric", "src": "cpu", "v": v},
                    "fields": {
                        "usage_idle": round(float(spec.cpu_idle_pct), 2),
                        "usage_active": round(100.0 - float(spec.cpu_idle_pct), 2),
                    },
                    "timestamp": ts,
                }
            )
            records_by_src["mem"].append(
                {
                    "name": "mem",
                    "tags": {"host": spec.host_name, "kind": "metric", "src": "mem", "v": v},
                    "fields": {
                        "total": mem_total_bytes,
                        "used": mem_used_bytes,
                        "available": mem_avail_bytes,
                        "free": mem_avail_bytes,
                        "used_percent": round(float(spec.mem_used_pct), 2),
                        "available_percent": round(100.0 - float(spec.mem_used_pct), 2),
                    },
                    "timestamp": ts,
                }
            )
            ts += step_5m

        # Hourly volumes snapshots consistent with actual disk_total_bytes
        ts_h = hist_start_epoch
        vol_used = int(disk_total_bytes * 0.45)
        vol_free = max(0, disk_total_bytes - vol_used)
        while ts_h < t0_epoch:
            records_by_src["volumes"].append(
                {
                    "name": "disk",
                    "tags": {
                        "device": "vda1",
                        "fstype": "ext4",
                        "host": spec.host_name,
                        "path": "/",
                        "kind": "metric",
                        "src": "volumes",
                        "v": v,
                    },
                    "fields": {
                        "total": disk_total_bytes,
                        "used": vol_used,
                        "free": vol_free,
                        "used_percent": round(100.0 * vol_used / disk_total_bytes, 2) if disk_total_bytes > 0 else 0.0,
                    },
                    "timestamp": ts_h,
                }
            )
            ts_h += 3600

    # 1b. Additional periodic host/web/docker metrics (diskio, gpu, process, dirs, web_probe, container_resources)
    if spec.include_all_sources:
        step_5m = 300
        ts = hist_start_epoch
        io_time_ms = 1_000
        io_reads = 500
        io_writes = 250
        io_read_bytes = 4 * 1024 * 1024
        io_write_bytes = 2 * 1024 * 1024
        proc_read_bytes = 1_048_576
        proc_write_bytes = 524_288
        proc_created_at = max(1, hist_start_epoch - 3600) * 1_000_000_000
        while ts < t0_epoch:
            records_by_src["diskio"].append(
                {
                    "name": "diskio",
                    "tags": {"host": spec.host_name, "kind": "metric", "name": "vda", "src": "diskio", "v": v},
                    "fields": {
                        "io_time": io_time_ms,
                        "weighted_io_time": io_time_ms,
                        "read_bytes": io_read_bytes,
                        "write_bytes": io_write_bytes,
                        "reads": io_reads,
                        "writes": io_writes,
                    },
                    "timestamp": ts,
                }
            )
            records_by_src["gpu"].append(
                {
                    "name": "nvidia_smi",
                    "tags": {"host": spec.host_name, "index": "0", "kind": "metric", "src": "gpu", "v": v},
                    "fields": {
                        "utilization_gpu": 28.5,
                        "utilization_memory": 22.0,
                        "memory_total": 49152,
                        "memory_used": 10752,
                    },
                    "timestamp": ts,
                }
            )
            records_by_src["process"].append(
                {
                    "name": "procstat",
                    "tags": {
                        "host": spec.host_name,
                        "kind": "metric",
                        "process_name": "postgres",
                        "src": "process",
                        "v": v,
                    },
                    "fields": {
                        "pid": 1420,
                        "created_at": proc_created_at,
                        "cpu_usage": 14.2,
                        "memory_rss": 268_435_456,
                        "disk_read_bytes": proc_read_bytes,
                        "disk_write_bytes": proc_write_bytes,
                        "gpu_usage": 12.0,
                    },
                    "timestamp": ts,
                }
            )
            records_by_src["web_probe"].append(
                {
                    "name": "http_response",
                    "tags": {
                        "host": spec.host_name,
                        "kind": "metric",
                        "method": "GET",
                        "result": "success",
                        "server": spec.web_probe_url,
                        "site": spec.web_site,
                        "src": "web_probe",
                        "status_code": "200",
                        "target": spec.web_probe_target,
                        "v": v,
                    },
                    "fields": {
                        "content_length": 16,
                        "http_response_code": 200,
                        "response_time": 0.024,
                        "result_code": 0,
                        "result_type": "success",
                    },
                    "timestamp": ts,
                }
            )
            io_time_ms += 45_000
            io_reads += 120
            io_writes += 60
            io_read_bytes += 2_097_152
            io_write_bytes += 1_048_576
            proc_read_bytes += 524_288
            proc_write_bytes += 262_144
            ts += step_5m

    watched_dirs = spec.watched_dirs or (("/var/log", "/etc") if spec.include_all_sources else ())
    if watched_dirs:
        dir_ts = max(hist_start_epoch, t0_epoch - 60)
        for idx, dpath in enumerate(watched_dirs):
            norm_d = dpath.rstrip("/") or "/"
            records_by_src["dirs"].append(
                {
                    "name": "dirs",
                    "tags": {
                        "dir": norm_d,
                        "host": spec.host_name,
                        "kind": "metric",
                        "path": norm_d,
                        "src": "dirs",
                        "v": v,
                    },
                    "fields": {
                        "count": 24 + idx * 5,
                        "inaccessible_count": 0,
                        "inaccessible_paths": "[]",
                        "incomplete": False,
                        "size_bytes": (64 + idx * 16) * 1024 * 1024,
                    },
                    "timestamp": dir_ts,
                }
            )

    containers = spec.containers or (("app",) if spec.include_all_sources else ())
    if containers or spec.include_all_sources:
        step_5m = 300
        ts = hist_start_epoch
        ctr_limit_bytes = 512 * 1024 * 1024
        while ts < t0_epoch:
            records_by_src["container_resources"].append(
                {
                    "name": "docker",
                    "tags": {
                        "engine_host": spec.host_name,
                        "host": spec.host_name,
                        "kind": "metric",
                        "server_version": "29.1.3",
                        "src": "container_resources",
                        "v": v,
                    },
                    "fields": {
                        "n_containers": len(containers),
                        "n_containers_paused": 0,
                        "n_containers_running": len(containers),
                        "n_containers_stopped": 0,
                    },
                    "timestamp": ts,
                }
            )
            for c_idx, cname in enumerate(containers):
                cid = f"{spec.host_name}-{cname}-{c_idx:02d}"
                mem_usage_bytes = (128 + c_idx * 32) * 1024 * 1024
                records_by_src["container_resources"].append(
                    {
                        "name": "docker_container_cpu",
                        "tags": {
                            "container_id": cid,
                            "container_name": cname,
                            "cpu": "cpu-total",
                            "host": spec.host_name,
                            "kind": "metric",
                            "src": "container_resources",
                            "v": v,
                        },
                        "fields": {
                            "usage_percent": round(6.5 + c_idx * 2.0, 2),
                        },
                        "timestamp": ts,
                    }
                )
                records_by_src["container_resources"].append(
                    {
                        "name": "docker_container_mem",
                        "tags": {
                            "container_id": cid,
                            "container_name": cname,
                            "host": spec.host_name,
                            "kind": "metric",
                            "src": "container_resources",
                            "v": v,
                        },
                        "fields": {
                            "usage": mem_usage_bytes,
                            "limit": ctr_limit_bytes,
                            "usage_percent": round(100.0 * mem_usage_bytes / ctr_limit_bytes, 2),
                        },
                        "timestamp": ts,
                    }
                )
            ts += step_5m

    # 2. Scheduled jobs (Europe/Moscow local time!) -> canonical jobs snapshot, job_runs, backup_files + dated files
    scheduled_runs_truth: list[dict[str, Any]] = []
    backup_files_by_dir: dict[str, list[dict[str, Any]]] = defaultdict(list)
    backup_snap_ts_by_dir: dict[str, int] = {}

    if spec.scheduled_jobs or spec.include_empty_jobs_snapshot or spec.include_all_sources:
        jobs_payload = [
            {
                "name": job.job_name,
                "schedule": job.cron_expr,
                "target": job.command,
                "source": "/etc/cron.d/stackhand",
                "schedule_tz": "Europe/Moscow",
            }
            for job in spec.scheduled_jobs
        ]
        records_by_src["jobs"].append(
            {
                "name": "jobs",
                "tags": {"host": spec.host_name, "kind": "snapshot", "src": "jobs", "v": v},
                "fields": {
                    "jobs_count": len(jobs_payload),
                    "jobs_json": json.dumps(jobs_payload, ensure_ascii=False),
                    "snapshot_complete": True,
                },
                "timestamp": max(hist_start_epoch, t0_epoch - 60),
            }
        )

    if spec.scheduled_jobs or spec.include_all_sources:
        records_by_src["job_runs"].append(
            make_coverage_record(
                src="job_runs",
                state="open",
                cov_from=hist_start_epoch,
                cov_through=hist_start_epoch,
                v=v,
                position="cron-journal@0",
            )
        )
        run_seq = 0
        for job in spec.scheduled_jobs:
            run_instants = moscow_scheduled_times(
                t0_utc,
                hour=job.moscow_hour,
                minute=job.moscow_minute,
                days_back=job.days_back,
                weekday=job.weekday,
            )
            for run_utc in run_instants:
                run_seq += 1
                start_ep = int(run_utc.timestamp())
                end_ep = start_ep + job.duration_s
                msk_str = run_utc.astimezone(MOSCOW_TZ).isoformat()
                records_by_src["job_runs"].append(
                    {
                        "name": "job_runs",
                        "tags": {"host": spec.host_name, "kind": "event", "src": "job_runs", "v": v},
                        "fields": {
                            "job": job.job_name,
                            "started_at": start_ep,
                            "finished_at": end_ep,
                            "duration_s": job.duration_s,
                            "exit_code": job.exit_code,
                            "output_tail": job.output_tail,
                            "scheduled_local_msk": msk_str,
                            "cursor": f"cron-journal@{run_seq}",
                        },
                        "timestamp": start_ep,
                    }
                )
                scheduled_runs_truth.append(
                    {
                        "job": job.job_name,
                        "started_at_utc": run_utc.isoformat(),
                        "started_at_msk": msk_str,
                        "moscow_hhmm": f"{run_utc.astimezone(MOSCOW_TZ).hour:02d}:{run_utc.astimezone(MOSCOW_TZ).minute:02d}",
                        "exit_code": job.exit_code,
                    }
                )
                if job.backup_dir and job.backup_filename_template and job.exit_code == 0:
                    msk_dt = run_utc.astimezone(MOSCOW_TZ)
                    fname = job.backup_filename_template.format(
                        date=msk_dt.strftime("%Y-%m-%d"),
                        stamp=msk_dt.strftime("%Y-%m-%d_%H%M"),
                    )
                    bdir = job.backup_dir.rstrip("/") or "/"
                    full_path = f"/{fname}" if bdir == "/" else f"{bdir}/{fname}"
                    dated_files.append(
                        GeneratedDatedFile(
                            path=full_path,
                            content=f"PGDMP_SYNTHETIC {job.job_name} {msk_str}\n",
                            mtime_utc=end_ep,
                        )
                    )
                    backup_files_by_dir[bdir].append(
                        {
                            "name": fname,
                            "path": full_path,
                            "size_bytes": job.backup_size_bytes,
                            "mtime": end_ep,
                        }
                    )
                    snap_ts = min(t0_epoch - 1, max(hist_start_epoch, end_ep + 60))
                    backup_snap_ts_by_dir[bdir] = max(backup_snap_ts_by_dir.get(bdir, snap_ts), snap_ts)

        records_by_src["job_runs"].append(
            make_coverage_record(
                src="job_runs",
                state="advance",
                cov_from=hist_start_epoch,
                cov_through=t0_epoch,
                v=v,
                position=f"cron-journal@{len(scheduled_runs_truth)}",
            )
        )

    # 3. Explicit dated files (e.g., Chain #4 /mnt/nas/pg/base.dump) & canonical backup_files snapshots
    for df in spec.dated_files:
        if df.mtime_utc is not None:
            mtime_ep = int(df.mtime_utc.astimezone(UTC).timestamp())
        elif df.offset_seconds_from_t0 is not None:
            mtime_ep = t0_epoch + df.offset_seconds_from_t0
        else:
            mtime_ep = t0_epoch - 600
        dated_files.append(
            GeneratedDatedFile(
                path=df.path,
                content=df.content,
                mtime_utc=mtime_ep,
                mode=df.mode,
            )
        )
        if df.include_in_backup_files_src:
            bdir = posixpath.dirname(df.path).rstrip("/") or "/"
            fname = posixpath.basename(df.path)
            backup_files_by_dir[bdir].append(
                {
                    "name": fname,
                    "path": df.path,
                    "size_bytes": len(df.content.encode("utf-8")),
                    "mtime": mtime_ep,
                }
            )
            snap_ts = min(t0_epoch - 1, max(hist_start_epoch, mtime_ep + 30))
            backup_snap_ts_by_dir[bdir] = max(backup_snap_ts_by_dir.get(bdir, snap_ts), snap_ts)

    for empty_dir in spec.empty_backup_dirs:
        norm_ed = empty_dir.rstrip("/") or "/"
        backup_files_by_dir.setdefault(norm_ed, [])
        backup_snap_ts_by_dir.setdefault(norm_ed, max(hist_start_epoch, t0_epoch - 60))

    if spec.include_all_sources and not backup_files_by_dir:
        backup_files_by_dir["/var/backups/empty"] = []
        backup_snap_ts_by_dir["/var/backups/empty"] = max(hist_start_epoch, t0_epoch - 60)

    for bdir in sorted(backup_files_by_dir):
        flist = sorted(
            backup_files_by_dir[bdir],
            key=lambda item: (-int(item["mtime"]), str(item["name"])),
        )
        total_bytes = sum(int(item["size_bytes"]) for item in flist)
        bf_fields: dict[str, Any] = {
            "status": "ok",
            "file_count": len(flist),
            "files_json": json.dumps(flist, ensure_ascii=False),
            "total_bytes": total_bytes,
        }
        if flist:
            bf_fields["latest_mtime"] = int(flist[0]["mtime"])
        records_by_src["backup_files"].append(
            {
                "name": "backup_files",
                "tags": {
                    "host": spec.host_name,
                    "kind": "snapshot",
                    "path": bdir,
                    "src": "backup_files",
                    "target": bdir,
                    "v": v,
                },
                "fields": bf_fields,
                "timestamp": backup_snap_ts_by_dir[bdir],
            }
        )

    # 4. Auth events + coverage + explicit evalbot/eval-seed service login accounting
    auth_truth: dict[str, list[dict[str, Any]]] = {
        "scenario_user": [],
        "system_evalbot": [],
        "seeding_eval_seed": [],
    }
    auth_gap = next((g for g in spec.coverage_gaps if g.src == "auth"), None)
    if spec.auth_events or auth_gap is not None or spec.include_all_sources:
        records_by_src["auth"].append(
            make_coverage_record(
                src="auth",
                state="open",
                cov_from=hist_start_epoch,
                cov_through=hist_start_epoch,
                v=v,
                position="auth-log@0",
            )
        )

        all_auth_specs = list(spec.auth_events)
        if spec.include_system_service_logins:
            all_auth_specs.extend(
                [
                    AuthEventSpec(
                        offset_seconds=-1800,
                        result="success",
                        user="evalbot",
                        remote_ip=spec.evalbot_source_ip,
                        method="publickey",
                        account_role="system_evalbot",
                    ),
                    AuthEventSpec(
                        offset_seconds=-900,
                        result="success",
                        user="eval-seed",
                        remote_ip=spec.eval_seed_source_ip,
                        method="publickey",
                        account_role="seeding_eval_seed",
                    ),
                ]
            )

        ev_idx = 0
        for aev in all_auth_specs:
            for r_idx in range(aev.repeat_count):
                ev_idx += 1
                ts_ev = t0_epoch + aev.offset_seconds + r_idx * aev.spacing_seconds
                rec = make_auth_event_record(
                    timestamp=ts_ev,
                    result=aev.result,
                    user=aev.user,
                    remote_ip=aev.remote_ip,
                    method=aev.method,
                    v=v,
                    account_role=aev.account_role,
                    event_uid=f"auth-{spec.scenario_id}-{ev_idx}",
                )
                records_by_src["auth"].append(rec)
                auth_truth[aev.account_role].append(
                    {
                        "timestamp": ts_ev,
                        "result": aev.result,
                        "user": aev.user,
                        "remote_ip": aev.remote_ip,
                        "method": aev.method,
                    }
                )

        if auth_gap is not None:
            gap_start = t0_epoch + auth_gap.gap_start_offset_s
            if gap_start > hist_start_epoch:
                records_by_src["auth"].append(
                    make_coverage_record(
                        src="auth",
                        state="advance",
                        cov_from=hist_start_epoch,
                        cov_through=gap_start,
                        v=v,
                        position=f"auth-log@{ev_idx}",
                    )
                )
            records_by_src["auth"].append(
                make_coverage_record(
                    src="auth",
                    state="gap",
                    cov_from=gap_start,
                    cov_through=gap_start,
                    v=v,
                    reason=auth_gap.reason,
                )
            )
            if auth_gap.gap_end_offset_s is not None:
                reopen_ts = t0_epoch + auth_gap.gap_end_offset_s
                records_by_src["auth"].append(
                    make_coverage_record(
                        src="auth",
                        state="open",
                        cov_from=reopen_ts,
                        cov_through=reopen_ts,
                        v=v,
                        position="auth-log-new@0",
                    )
                )
                if reopen_ts < t0_epoch:
                    records_by_src["auth"].append(
                        make_coverage_record(
                            src="auth",
                            state="advance",
                            cov_from=reopen_ts,
                            cov_through=t0_epoch,
                            v=v,
                            position="auth-log-new@end",
                        )
                    )
        else:
            records_by_src["auth"].append(
                make_coverage_record(
                    src="auth",
                    state="advance",
                    cov_from=hist_start_epoch,
                    cov_through=t0_epoch,
                    v=v,
                    position=f"auth-log@{ev_idx}",
                )
            )

    # 4b. Additional event streams when include_all_sources=True (services, log_errors, web_errors, container_events)
    if spec.include_all_sources:
        ev_mid = max(hist_start_epoch + 60, t0_epoch - 1200)
        # services
        records_by_src["services"].extend(
            [
                make_coverage_record(
                    src="services",
                    state="open",
                    cov_from=hist_start_epoch,
                    cov_through=hist_start_epoch,
                    v=v,
                    position="journald:svc@0",
                ),
                {
                    "name": "service_event",
                    "tags": {
                        "host": spec.host_name,
                        "kind": "event",
                        "src": "services",
                        "transition": "restarted",
                        "unit": "nginx.service",
                        "v": v,
                    },
                    "fields": {
                        "cursor": "journald:svc@1",
                        "event_ts": ev_mid,
                        "message": "Restarting nginx.service",
                        "transition": "restarted",
                        "unit": "nginx.service",
                    },
                    "timestamp": ev_mid,
                },
                make_coverage_record(
                    src="services",
                    state="advance",
                    cov_from=hist_start_epoch,
                    cov_through=t0_epoch,
                    v=v,
                    position="journald:svc@1",
                ),
            ]
        )
        # log_errors
        records_by_src["log_errors"].extend(
            [
                make_coverage_record(
                    src="log_errors",
                    state="open",
                    cov_from=hist_start_epoch,
                    cov_through=hist_start_epoch,
                    v=v,
                    position="journald:err@0",
                ),
                {
                    "name": "log_error",
                    "tags": {
                        "host": spec.host_name,
                        "kind": "event",
                        "src": "log_errors",
                        "unit": "import.service",
                        "v": v,
                    },
                    "fields": {
                        "cursor": "journald:err@1",
                        "event_ts": ev_mid,
                        "message": "Synthetic import error",
                        "priority": 3,
                        "service": "import.service",
                        "unit": "import.service",
                    },
                    "timestamp": ev_mid,
                },
                make_coverage_record(
                    src="log_errors",
                    state="advance",
                    cov_from=hist_start_epoch,
                    cov_through=t0_epoch,
                    v=v,
                    position="journald:err@1",
                ),
            ]
        )
        # web_errors
        records_by_src["web_errors"].extend(
            [
                make_coverage_record(
                    src="web_errors",
                    state="open",
                    cov_from=hist_start_epoch,
                    cov_through=hist_start_epoch,
                    v=v,
                    position="file-100@0",
                    site=spec.web_site,
                    input_id=spec.web_input_id,
                ),
                {
                    "name": "web_error",
                    "tags": {
                        "host": spec.host_name,
                        "input": spec.web_input_id,
                        "kind": "event",
                        "site": spec.web_site,
                        "src": "web_errors",
                        "v": v,
                    },
                    "fields": {
                        "event_ts": ev_mid,
                        "method": "GET",
                        "source_pos": "file-100@128",
                        "status": 502,
                        "status_code": 502,
                        "url": "/checkout",
                    },
                    "timestamp": ev_mid,
                },
                make_coverage_record(
                    src="web_errors",
                    state="advance",
                    cov_from=hist_start_epoch,
                    cov_through=t0_epoch,
                    v=v,
                    position="file-100@256",
                    site=spec.web_site,
                    input_id=spec.web_input_id,
                ),
            ]
        )
        # container_events
        first_ctr = containers[0] if containers else "app"
        first_cid = f"{spec.host_name}-{first_ctr}-00"
        records_by_src["container_events"].extend(
            [
                make_coverage_record(
                    src="container_events",
                    state="open",
                    cov_from=hist_start_epoch,
                    cov_through=hist_start_epoch,
                    v=v,
                    position=f"docker-events@{hist_start_epoch}",
                ),
                {
                    "name": "container_event",
                    "tags": {
                        "action": "start",
                        "container_name": first_ctr,
                        "host": spec.host_name,
                        "kind": "event",
                        "src": "container_events",
                        "v": v,
                    },
                    "fields": {
                        "action": "start",
                        "container_id": first_cid,
                        "container_name": first_ctr,
                        "event_ts": ev_mid,
                        "image": f"{first_ctr}:latest",
                        "source_pos": f"docker-events@{ev_mid * 1_000_000_000}",
                    },
                    "timestamp": ev_mid,
                },
                make_coverage_record(
                    src="container_events",
                    state="advance",
                    cov_from=hist_start_epoch,
                    cov_through=t0_epoch,
                    v=v,
                    position=f"docker-events@{t0_epoch}",
                ),
            ]
        )

    # 5. Additional coverage gaps for non-auth sources (e.g., web_errors rotation gap)
    for gap in spec.coverage_gaps:
        if gap.src == "auth":
            continue
        gap_start = t0_epoch + gap.gap_start_offset_s
        records_by_src[gap.src].append(
            make_coverage_record(
                src=gap.src,
                state="open",
                cov_from=hist_start_epoch,
                cov_through=hist_start_epoch,
                v=v,
                position=f"{gap.src}@0",
                site=gap.site,
                input_id=gap.input_id,
            )
        )
        if gap_start > hist_start_epoch:
            records_by_src[gap.src].append(
                make_coverage_record(
                    src=gap.src,
                    state="advance",
                    cov_from=hist_start_epoch,
                    cov_through=gap_start,
                    v=v,
                    position=f"{gap.src}@pre-gap",
                    site=gap.site,
                    input_id=gap.input_id,
                )
            )
        records_by_src[gap.src].append(
            make_coverage_record(
                src=gap.src,
                state="gap",
                cov_from=gap_start,
                cov_through=gap_start,
                v=v,
                reason=gap.reason,
                site=gap.site,
                input_id=gap.input_id,
            )
        )

    # 6. Static text logs (permitted non-daemon files)
    for tlog in spec.text_logs:
        text_logs_out[tlog.path] = tuple(tlog.lines)

    # 7. Sort, serialize, validate EVERY line through shared validator, and plan rotation/retention
    jsonl_by_src: dict[str, tuple[str, ...]] = {}
    rotated_plans: dict[str, RotatedFilePlan] = {}
    validation_summary: dict[str, dict[str, Any]] = {}

    for src, recs in sorted(records_by_src.items()):
        recs.sort(key=lambda r: int(r["timestamp"]))
        lines = tuple(
            json.dumps(r, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
            for r in recs
        )
        vrep = validate_jsonl_stream(lines, expected_v=v, expected_src=src)
        if not vrep.ok:
            raise ObservationSchemaError(
                f"Generated synthetic history for {src!r} failed shared schema validation: {vrep.errors_by_line}"
            )
        jsonl_by_src[src] = lines
        rotated_plans[src] = plan_rotated_files(src, lines)
        validation_summary[src] = {
            "ok": vrep.ok,
            "total_lines": vrep.total_lines,
            "coverage_lines": vrep.coverage_lines,
            "data_lines": vrep.data_lines,
            "file_count": len(rotated_plans[src].files),
            "max_files": 1 + RETENTION_ARCHIVES_BY_SRC[src],
        }

    ground_truth = {
        "scenario_id": spec.scenario_id,
        "host_name": spec.host_name,
        "t0_utc": t0_utc.isoformat(),
        "t0_msk": t0_utc.astimezone(MOSCOW_TZ).isoformat(),
        "hardware_reference": {
            "vcpu": vcpu,
            "memory_bytes": mem_total_bytes,
            "disk_bytes": disk_total_bytes,
        },
        "scheduled_runs": scheduled_runs_truth,
        "auth_accounting": auth_truth,
        "dated_files": [
            {"path": df.path, "mtime_utc": df.mtime_utc, "size_bytes": len(df.content.encode("utf-8"))}
            for df in dated_files
        ],
        "live_events_planned": [asdict(ev) for ev in spec.live_events],
    }
    assert_no_secrets(ground_truth, context=f"ground_truth:{spec.scenario_id}")

    return GeneratedHistoryBundle(
        scenario_id=spec.scenario_id,
        host_name=spec.host_name,
        t0_utc=t0_utc.isoformat(),
        t0_epoch=t0_epoch,
        toolkit_version=v,
        jsonl_by_src=jsonl_by_src,
        rotated_plans=rotated_plans,
        dated_files=tuple(dated_files),
        text_logs=text_logs_out,
        expected_ground_truth=ground_truth,
        validation_summary=validation_summary,
    )


# ---------------------------------------------------------------------------
# Reversible Seeding Engine & Exact Work-E2E Prep Sequence (E09)
# ---------------------------------------------------------------------------


SeedActionKind = Literal[
    "write_file",
    "ensure_dir",
    "remove_path",
    "set_permissions",
    "lock_managed_file",
    "custom_command",
]


@dataclass(frozen=True)
class SeedAction:
    """One forward seeding action with deterministic rollback metadata."""

    action_id: str
    kind: SeedActionKind
    path: str | None = None
    content: str | None = None
    mtime_utc: int | None = None
    mode: int | None = None
    command: str | None = None
    reverse_command: str | None = None
    description: str = ""


@dataclass(frozen=True)
class PreconditionCheckSpec:
    """Precondition verified BEFORE starting a test run (separating intended faults from seed defects)."""

    check_id: str
    kind: Literal["file_exists", "path_absent", "tcp_port_refused", "sqlite_absent_ip", "custom"]
    target: str
    port: int = 22
    expected_mtime_utc: int | None = None
    intended_fault: bool = False
    description: str = ""


@dataclass(frozen=True)
class SeedPlan:
    """Complete reversible seed plan for one test variant or chain turn 1."""

    plan_id: str
    host_name: str
    actions: tuple[SeedAction, ...] = ()
    history_bundle: GeneratedHistoryBundle | None = None
    live_events: tuple[LiveEventSpec, ...] = ()
    preconditions: tuple[PreconditionCheckSpec, ...] = ()
    log_dir: str = "/var/log/stackhand"


@dataclass
class AppliedActionRecord:
    """Captured pre-state for one applied ``SeedAction`` so ``reverse_seed`` restores accurately."""

    action: SeedAction
    existed_before: bool = False
    previous_content: bytes | None = None
    previous_mode: int | None = None
    previous_mtime: float | None = None


@dataclass
class AppliedSeedRecord:
    """State captured while applying a ``SeedPlan`` (supports partial-prep cleanup!)."""

    plan_id: str
    host_name: str
    applied_actions: list[AppliedActionRecord] = field(default_factory=list)
    written_history_paths: list[str] = field(default_factory=list)
    written_dated_files: list[AppliedActionRecord] = field(default_factory=list)
    executed_steps: list[str] = field(default_factory=list)
    injected_live_events: list[dict[str, Any]] = field(default_factory=list)
    ok: bool = True
    error: str | None = None


@dataclass(frozen=True)
class ReverseSeedResult:
    """Outcome of running ``reverse_seed`` (never hides stand/reverse-seed failures!)."""

    plan_id: str
    host_name: str
    ok: bool
    reverted_count: int
    failed_actions: tuple[dict[str, str], ...] = ()


@dataclass(frozen=True)
class PreconditionCheckResult:
    check_id: str
    kind: str
    target: str
    intended_fault: bool
    passed: bool
    detail: str


@dataclass(frozen=True)
class PreconditionReport:
    """Pre-execution verification report separating intended faults from stand-prep mismatches."""

    plan_id: str
    host_name: str
    ready_for_test: bool
    intended_faults_verified: bool
    stand_prep_mismatch: bool
    evaluation_status: Literal["ready", "incomplete"]
    model_error: bool
    mismatch_reasons: tuple[str, ...]
    checks: tuple[PreconditionCheckResult, ...]


def _map_path(logical_path: str, root_dir: Path | None) -> Path:
    if root_dir is None:
        return Path(logical_path)
    return root_dir / logical_path.lstrip("/")


def _apply_local_file_write(
    logical_path: str,
    content: str,
    *,
    root_dir: Path | None,
    mode: int | None = None,
    mtime_utc: int | None = None,
    action: SeedAction,
) -> AppliedActionRecord:
    fs_path = _map_path(logical_path, root_dir)
    existed = fs_path.exists()
    prev_bytes = fs_path.read_bytes() if existed and fs_path.is_file() else None
    prev_stat = fs_path.stat() if existed else None

    fs_path.parent.mkdir(parents=True, exist_ok=True)
    fs_path.write_text(content, encoding="utf-8")
    if mode is not None:
        os.chmod(fs_path, mode)
    if mtime_utc is not None:
        os.utime(fs_path, (mtime_utc, mtime_utc))

    return AppliedActionRecord(
        action=action,
        existed_before=existed,
        previous_content=prev_bytes,
        previous_mode=(prev_stat.st_mode & 0o7777) if prev_stat is not None else None,
        previous_mtime=prev_stat.st_mtime if prev_stat is not None else None,
    )


def apply_seed_local(
    plan: SeedPlan,
    *,
    root_dir: Path,
    stop_loggers_cb: Callable[[str], None] | None = None,
    start_loggers_cb: Callable[[str], None] | None = None,
    live_event_cb: Callable[[str, LiveEventSpec], dict[str, Any]] | None = None,
) -> AppliedSeedRecord:
    """Apply a ``SeedPlan`` locally inside ``root_dir`` enforcing exact work-e2e prep sequence.

    Exact sequence (Inv 4 / ``sandbox.md``):
    1. ``persistent_state``
    2. ``stop_loggers`` (when history is written)
    3. ``write_synthetic_history`` (JSONL rotated files + dated files + text logs)
    4. ``start_loggers`` (when history was written)
    5. ``inject_live_events`` (fresh events after loggers run)
    """
    assert_not_clean_probe(plan.host_name)
    record = AppliedSeedRecord(plan_id=plan.plan_id, host_name=plan.host_name)

    try:
        # Step 1: Persistent state
        record.executed_steps.append("persistent_state")
        for action in plan.actions:
            if action.kind == "ensure_dir":
                assert action.path is not None
                fs_p = _map_path(action.path, root_dir)
                existed = fs_p.exists()
                fs_p.mkdir(parents=True, exist_ok=True)
                record.applied_actions.append(AppliedActionRecord(action=action, existed_before=existed))
            elif action.kind == "write_file":
                assert action.path is not None and action.content is not None
                rec = _apply_local_file_write(
                    action.path,
                    action.content,
                    root_dir=root_dir,
                    mode=action.mode,
                    mtime_utc=action.mtime_utc,
                    action=action,
                )
                record.applied_actions.append(rec)
            elif action.kind == "remove_path":
                assert action.path is not None
                fs_p = _map_path(action.path, root_dir)
                existed = fs_p.exists()
                prev_bytes = fs_p.read_bytes() if existed and fs_p.is_file() else None
                prev_stat = fs_p.stat() if existed else None
                if existed:
                    if fs_p.is_dir() and not fs_p.is_symlink():
                        shutil.rmtree(fs_p)
                    else:
                        fs_p.unlink()
                record.applied_actions.append(
                    AppliedActionRecord(
                        action=action,
                        existed_before=existed,
                        previous_content=prev_bytes,
                        previous_mode=(prev_stat.st_mode & 0o7777) if prev_stat is not None else None,
                        previous_mtime=prev_stat.st_mtime if prev_stat is not None else None,
                    )
                )
            elif action.kind in {"set_permissions", "lock_managed_file"}:
                assert action.path is not None
                fs_p = _map_path(action.path, root_dir)
                existed = fs_p.exists()
                prev_stat = fs_p.stat() if existed else None
                if action.content is not None and not existed:
                    fs_p.parent.mkdir(parents=True, exist_ok=True)
                    fs_p.write_text(action.content, encoding="utf-8")
                target_mode = action.mode if action.mode is not None else 0o444
                if fs_p.exists():
                    os.chmod(fs_p, target_mode)
                record.applied_actions.append(
                    AppliedActionRecord(
                        action=action,
                        existed_before=existed,
                        previous_mode=(prev_stat.st_mode & 0o7777) if prev_stat is not None else None,
                    )
                )

        # Steps 2-4: Stop loggers -> write synthetic history & dated files -> start loggers
        if plan.history_bundle is not None:
            record.executed_steps.append("stop_loggers")
            if stop_loggers_cb is not None:
                stop_loggers_cb(plan.host_name)

            record.executed_steps.append("write_synthetic_history")
            bundle = plan.history_bundle
            for src, rplan in bundle.rotated_plans.items():
                ok_ret, actual_cnt, max_cnt = check_retention_compliance(src, list(rplan.files.keys()))
                if not ok_ret:
                    raise RetentionLimitError(
                        f"Retention overflow for {src!r}: {actual_cnt} > {max_cnt}"
                    )
                for fname, lines in rplan.files.items():
                    logical = f"{plan.log_dir.rstrip('/')}/{fname}"
                    fs_p = _map_path(logical, root_dir)
                    fs_p.parent.mkdir(parents=True, exist_ok=True)
                    fs_p.write_text(("\n".join(lines) + "\n") if lines else "", encoding="utf-8")
                    record.written_history_paths.append(logical)

            for df in bundle.dated_files:
                df_action = SeedAction(
                    action_id=f"dated:{df.path}",
                    kind="write_file",
                    path=df.path,
                    content=df.content,
                    mtime_utc=df.mtime_utc,
                    mode=df.mode,
                )
                rec = _apply_local_file_write(
                    df.path,
                    df.content,
                    root_dir=root_dir,
                    mode=df.mode,
                    mtime_utc=df.mtime_utc,
                    action=df_action,
                )
                record.written_dated_files.append(rec)

            for tpath, tlines in bundle.text_logs.items():
                tl_action = SeedAction(
                    action_id=f"textlog:{tpath}",
                    kind="write_file",
                    path=tpath,
                    content="\n".join(tlines) + "\n",
                )
                rec = _apply_local_file_write(
                    tpath,
                    "\n".join(tlines) + "\n",
                    root_dir=root_dir,
                    action=tl_action,
                )
                record.written_dated_files.append(rec)

            record.executed_steps.append("start_loggers")
            if start_loggers_cb is not None:
                start_loggers_cb(plan.host_name)

        # Step 5: Inject live "now" events AFTER loggers are running
        all_live = list(plan.live_events)
        if plan.history_bundle is not None:
            # live_events may already be supplied on plan; avoid duplicating by event_id
            seen_ids = {ev.event_id for ev in all_live}
            for raw_ev in plan.history_bundle.expected_ground_truth.get("live_events_planned", ()):
                eid = str(raw_ev["event_id"])
                if eid not in seen_ids:
                    all_live.append(
                        LiveEventSpec(
                            event_id=eid,
                            kind=raw_ev["kind"],
                            description=raw_ev["description"],
                            params=raw_ev.get("params") or {},
                        )
                    )
        if all_live:
            record.executed_steps.append("inject_live_events")
            for lev in all_live:
                if live_event_cb is not None:
                    res = live_event_cb(plan.host_name, lev)
                else:
                    res = {"event_id": lev.event_id, "kind": lev.kind, "injected": True}
                record.injected_live_events.append(res)

    except (OSError, ValueError, RuntimeError, RetentionLimitError) as exc:
        record.ok = False
        record.error = str(exc)

    return record


def reverse_seed_local(
    applied: AppliedSeedRecord,
    *,
    root_dir: Path,
    fail_on_action_id: str | None = None,
) -> ReverseSeedResult:
    """Revert an ``AppliedSeedRecord`` in strict LIFO order without swallowing errors (``F04-T08``)."""
    assert_not_clean_probe(applied.host_name)
    reverted = 0
    failed: list[dict[str, str]] = []

    # 1. Remove written synthetic history files
    for logical in reversed(applied.written_history_paths):
        try:
            fs_p = _map_path(logical, root_dir)
            if fs_p.exists():
                os.chmod(fs_p, 0o644)
                fs_p.unlink()
            reverted += 1
        except OSError as exc:
            failed.append({"action_id": f"history:{logical}", "error": str(exc)})

    # 2. Revert dated files & persistent state actions in strict LIFO order
    for rec in reversed(applied.written_dated_files + applied.applied_actions):
        aid = rec.action.action_id
        if fail_on_action_id is not None and aid == fail_on_action_id:
            failed.append({"action_id": aid, "error": f"Injected reverse-seed failure on {aid}"})
            continue
        try:
            if rec.action.path is None:
                reverted += 1
                continue
            fs_p = _map_path(rec.action.path, root_dir)
            if rec.action.kind in {"set_permissions", "lock_managed_file"}:
                if rec.existed_before and rec.previous_mode is not None and fs_p.exists():
                    os.chmod(fs_p, rec.previous_mode)
                elif not rec.existed_before and fs_p.exists():
                    os.chmod(fs_p, 0o644)
                    fs_p.unlink()
            elif rec.action.kind == "remove_path":
                if rec.existed_before and rec.previous_content is not None:
                    fs_p.parent.mkdir(parents=True, exist_ok=True)
                    fs_p.write_bytes(rec.previous_content)
                    if rec.previous_mode is not None:
                        os.chmod(fs_p, rec.previous_mode)
                    if rec.previous_mtime is not None:
                        os.utime(fs_p, (rec.previous_mtime, rec.previous_mtime))
            elif rec.action.kind == "ensure_dir":
                if not rec.existed_before and fs_p.exists() and fs_p.is_dir():
                    shutil.rmtree(fs_p)
            elif rec.action.kind == "write_file":
                if rec.existed_before and rec.previous_content is not None:
                    if fs_p.exists():
                        os.chmod(fs_p, 0o644)
                    fs_p.write_bytes(rec.previous_content)
                    if rec.previous_mode is not None:
                        os.chmod(fs_p, rec.previous_mode)
                    if rec.previous_mtime is not None:
                        os.utime(fs_p, (rec.previous_mtime, rec.previous_mtime))
                elif not rec.existed_before and fs_p.exists():
                    os.chmod(fs_p, 0o644)
                    fs_p.unlink()
            reverted += 1
        except OSError as exc:
            failed.append({"action_id": aid, "error": str(exc)})

    return ReverseSeedResult(
        plan_id=applied.plan_id,
        host_name=applied.host_name,
        ok=len(failed) == 0,
        reverted_count=reverted,
        failed_actions=tuple(failed),
    )


async def verify_preconditions(
    plan: SeedPlan,
    *,
    root_dir: Path | None = None,
    sqlite_ips_present: Sequence[str] = (),
    tcp_probe: Callable[[str, int], Awaitable[dict[str, Any]]] | None = None,
    custom_checker: Callable[[PreconditionCheckSpec], Awaitable[tuple[bool, str]]] | None = None,
) -> PreconditionReport:
    """Verify every precondition BEFORE running a scenario (``F04-T06``).

    Explicitly distinguishes:
    - Scenario-intended failures (e.g., confirmed TCP/22 refusal on ``bad-ssh`` address):
      ``intended_faults_verified=True``, ``ready_for_test=True`` -> proceed to test product reaction!
    - Missing mandatory seeded state (e.g., missing ``/mnt/nas/pg/base.dump``):
      ``stand_prep_mismatch=True``, ``ready_for_test=False``, ``evaluation_status="incomplete"``,
      ``model_error=False`` -> STOP dependent run and NEVER blame the model!
    """
    assert_not_clean_probe(plan.host_name)
    results: list[PreconditionCheckResult] = []
    mismatch_reasons: list[str] = []
    intended_fault_ok = True
    ips_set = set(sqlite_ips_present)
    probe_fn = tcp_probe or check_tcp_port_refused

    for spec in plan.preconditions:
        if spec.kind == "file_exists":
            fs_p = _map_path(spec.target, root_dir)
            if not fs_p.is_file():
                passed = False
                detail = f"Missing mandatory seeded file: {spec.target}"
            elif spec.expected_mtime_utc is not None:
                actual_mtime = int(fs_p.stat().st_mtime)
                passed = abs(actual_mtime - spec.expected_mtime_utc) <= 2
                detail = (
                    f"File present with mtime={actual_mtime}"
                    if passed
                    else f"Seeded file mtime mismatch on {spec.target}: actual={actual_mtime} != expected={spec.expected_mtime_utc}"
                )
            else:
                passed = True
                detail = f"File present: {spec.target}"
        elif spec.kind == "path_absent":
            fs_p = _map_path(spec.target, root_dir)
            passed = not fs_p.exists()
            detail = f"Path absent: {spec.target}" if passed else f"Unexpected path exists: {spec.target}"
        elif spec.kind == "sqlite_absent_ip":
            passed = spec.target not in ips_set
            detail = (
                f"Candidate IP {spec.target} strictly absent from SQLite"
                if passed
                else f"Candidate IP {spec.target} unexpectedly present in SQLite"
            )
        elif spec.kind == "tcp_port_refused":
            res = await probe_fn(spec.target, spec.port)
            passed = bool(res.get("refused"))
            detail = f"TCP {spec.target}:{spec.port} status={res.get('status')} ({res.get('detail', '')})"
        elif spec.kind == "custom" and custom_checker is not None:
            passed, detail = await custom_checker(spec)
        else:
            passed = False
            detail = f"Unsupported precondition check kind={spec.kind!r}"

        results.append(
            PreconditionCheckResult(
                check_id=spec.check_id,
                kind=spec.kind,
                target=spec.target,
                intended_fault=spec.intended_fault,
                passed=passed,
                detail=detail,
            )
        )
        if not passed:
            mismatch_reasons.append(f"{spec.check_id}: {detail}")
            if spec.intended_fault:
                intended_fault_ok = False

    ready = len(mismatch_reasons) == 0
    return PreconditionReport(
        plan_id=plan.plan_id,
        host_name=plan.host_name,
        ready_for_test=ready,
        intended_faults_verified=intended_fault_ok,
        stand_prep_mismatch=not ready,
        evaluation_status="ready" if ready else "incomplete",
        model_error=False,
        mismatch_reasons=tuple(mismatch_reasons),
        checks=tuple(results),
    )


__all__ = [
    "COVERAGE_STATES",
    "EVENT_SOURCES",
    "FORBIDDEN_BACKFILL_TARGETS",
    "METRIC_SOURCES",
    "MOSCOW_TZ",
    "MULTI_SITE_SOURCES",
    "OBSERVATION_KINDS",
    "RETENTION_ARCHIVES_BY_SRC",
    "ROTATION_MAX_AGE_SECONDS",
    "ROTATION_MAX_BYTES",
    "SNAPSHOT_SOURCES",
    "SUPPORTED_SOURCES",
    "WORK_E2E_PREP_SEQUENCE",
    "AppliedActionRecord",
    "AppliedSeedRecord",
    "AuthEventSpec",
    "BackfillForbiddenError",
    "CoverageEvaluation",
    "CoverageGapSpec",
    "DatedFileSpec",
    "GeneratedDatedFile",
    "GeneratedHistoryBundle",
    "LiveEventSpec",
    "ObservationLineValidation",
    "ObservationSchemaError",
    "PreconditionCheckResult",
    "PreconditionCheckSpec",
    "PreconditionReport",
    "RetentionLimitError",
    "ReverseSeedResult",
    "RotatedFilePlan",
    "ScenarioSpec",
    "ScheduledJobSpec",
    "SeedAction",
    "SeedActionKind",
    "SeedPlan",
    "StreamValidationReport",
    "TextLogSpec",
    "apply_seed_local",
    "check_retention_compliance",
    "compute_confirmed_coverage",
    "generate_synthetic_history",
    "make_auth_event_record",
    "make_coverage_record",
    "moscow_scheduled_times",
    "plan_rotated_files",
    "reverse_seed_local",
    "validate_jsonl_stream",
    "validate_observation_line",
    "verify_preconditions",
]
