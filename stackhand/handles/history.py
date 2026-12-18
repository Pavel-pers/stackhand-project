"""H08 + Type A of H11/H12. Unified SFTP history reader and all 14 Type A historical handles.

Implements the complete historical observation & summary layer from:
- ``docs/canon/contracts/handles.md``
- ``docs/canon/contracts/observation-source.md``
- ``docs/canon/design/handle-implementations.md``
- ``docs/canon/design/handle-argument-errors.md``
- ``docs/canon/design/telegraf-profiles.md``
- ``docs/plans/H/H-P5.md``
"""

from __future__ import annotations

import asyncio
import inspect
import itertools
import json
import math
import re
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta, timezone
from pathlib import PurePosixPath
from typing import Any, TypeGuard

from pydantic import JsonValue

from ._context import HostRuntimeContext
from .catalog import (
    Arguments,
    AuthEventsArgs,
    BackupFilesArgs,
    LoadPeaksArgs,
    LoadProfileArgs,
    LogErrorsArgs,
    ProcessTopArgs,
    SchedJobsArgs,
    VolumesUsageArgs,
    WebErrorsArgs,
    Window,
    Window24hArgs,
)
from .inspection import _is_fatal_transport
from .observations import (
    CoverageEvaluation,
    CoverageInterval,
    ParsedObservation,
    ParseIssue,
    evaluate_event_coverage,
    evaluate_periodic_coverage,
    parse_observation_stream,
)
from .probe import (
    FileBoundary,
    ObservedSourceFile,
    SourceFileBoundaries,
    extract_new_bytes_beyond_boundary,
)
from .profiles import (
    TOOLKIT_VERSION,
    is_archive_filename_for_src,
    rotation_archives_for_source,
)
from .results import HandleError, HandleResult, Observation, infra_error, no_data
from .ssh import DirEntry, HostReader, HostSession, TransportFailure
from .telemetry import (
    SafeCoverageBounds,
    build_handle_telemetry_meta,
    build_validation_error_meta,
    safe_coverage_bounds_from_evaluations,
    safe_snapshot_coverage_bounds,
)
from .validation import ValidationContext, validate_handle_arguments

# ---------------------------------------------------------------------------
# Generic helpers
# ---------------------------------------------------------------------------

_SECONDS_PER_DAY = 86_400.0
_MAX_CONCURRENT_SOURCE_READS = 8
_WINDOWED_NEXT_WAVE_SIZE = 4
_DEFAULT_EVENT_SAFETY_MARGIN_S = 3600.0
_MIN_PERIODIC_SAFETY_MARGIN_S = 3600.0
_PERIODIC_AND_COUNTER_SOURCES: frozenset[str] = frozenset(
    {"cpu", "mem", "diskio", "gpu", "process", "web_probe", "container_resources", "volumes"}
)
_TELEGRAF_ARCHIVE_TS_RE = re.compile(r"\.(\d{4}-\d{2}-\d{2})-(\d+)\.jsonl\Z")
_SUFFIX_DIGITS_RE = re.compile(r"\.jsonl\.(\d+)\Z")


def _ctx_or_default(ctx: HostRuntimeContext | None) -> HostRuntimeContext:
    return ctx if ctx is not None else HostRuntimeContext()


def _attach_history_meta(
    handle_name: str,
    arguments: Arguments,
    result: HandleResult,
    coverage_bounds: SafeCoverageBounds | None,
) -> HandleResult:
    meta = build_handle_telemetry_meta(
        handle_name,
        result,
        arguments=arguments,
        source_kind="telegraf_history",
        coverage_bounds=coverage_bounds,
    )
    return result.with_telemetry_meta(meta)


def _attach_validation_meta(
    handle_name: str,
    arguments: Arguments,
    error: HandleError,
) -> HandleError:
    return error.with_telemetry_meta(build_validation_error_meta(handle_name, arguments, error))


def _is_finite_number(value: Any) -> TypeGuard[int | float]:
    return not isinstance(value, bool) and isinstance(value, (int, float)) and math.isfinite(float(value))


def _is_strict_int(value: Any) -> TypeGuard[int]:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_non_empty_str(value: Any) -> TypeGuard[str]:
    return isinstance(value, str) and bool(value.strip())


def _json_int(value: JsonValue, default: int = 0) -> int:
    return int(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else default


def _json_float(value: JsonValue, default: float = 0.0) -> float:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else default


def _fmt_utc(ts: float) -> str:
    dt = datetime.fromtimestamp(float(ts), tz=UTC)
    if dt.microsecond == 0:
        return dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    return dt.isoformat().replace("+00:00", "Z")


def _ts_to_dt(ts: float) -> datetime:
    return datetime.fromtimestamp(float(ts), tz=UTC)


def _p95_linear(values: Sequence[float]) -> float:
    """Exact linear-interpolation p95 at 0-based position ``0.95 * (n - 1)``."""
    if not values:
        raise ValueError("Невозможно вычислить p95 для пустого набора значений.")
    ordered = sorted(float(v) for v in values)
    n = len(ordered)
    if n == 1:
        return ordered[0]
    pos = 0.95 * (n - 1)
    lo = math.floor(pos)
    hi = math.ceil(pos)
    if lo == hi:
        return ordered[lo]
    return ordered[lo] + (pos - lo) * (ordered[hi] - ordered[lo])


def _mean(values: Sequence[float]) -> float:
    return sum(values) / len(values)


def _round_stat(value: float, digits: int = 4) -> float:
    rounded = round(float(value), digits)
    return 0.0 if rounded == 0.0 else rounded


def _dedup_warnings(warnings: Iterable[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for item in warnings:
        if item and item not in seen:
            seen.add(item)
            out.append(item)
    return out


def _json_str_list(items: Iterable[str]) -> list[JsonValue]:
    return list(items)


def _format_interval_list(intervals: Sequence[CoverageInterval]) -> list[JsonValue]:
    return [{"start": _fmt_utc(iv.start), "end": _fmt_utc(iv.end)} for iv in intervals]


def _format_intervals_text(intervals: Sequence[CoverageInterval]) -> str:
    return ", ".join(f"{_fmt_utc(iv.start)}–{_fmt_utc(iv.end)}" for iv in intervals)


def _resolve_grouping_tz(window: Window) -> tuple[timezone, str]:
    """Resolve grouping timezone per ``handles.md`` & ``handle-implementations.md``.

    Uses the shared fixed offset when both ``start`` and ``end`` specify the exact same
    non-zero fixed offset (without ``Z``); otherwise groups in ``UTC``.
    """
    start_off = window.start_dt.utcoffset()
    end_off = window.end_dt.utcoffset()
    uses_z = window.start.endswith(("Z", "z")) or window.end.endswith(("Z", "z"))
    if (
        not uses_z
        and start_off is not None
        and end_off is not None
        and start_off == end_off
        and start_off != timedelta(0)
    ):
        total_min = int(start_off.total_seconds() // 60)
        sign = "+" if total_min >= 0 else "-"
        abs_min = abs(total_min)
        hh, mm = divmod(abs_min, 60)
        return timezone(start_off), f"UTC{sign}{hh:02d}:{mm:02d}"
    return UTC, "UTC"


def _expected_profile_buckets(window: Window, step: str, tz: timezone) -> list[str]:
    """Enumerate ordered bucket keys touched by ``[window.start_utc, window.end_utc)`` in ``tz``."""
    start_local = window.start_utc.astimezone(tz)
    end_local = window.end_utc.astimezone(tz)
    if step == "hour":
        # Walk distinct hours of day touched by [start_local, end_local)
        touched_hours: set[int] = set()
        cursor = start_local.replace(minute=0, second=0, microsecond=0)
        limit_hours = 0
        while cursor < end_local and limit_hours < 48:
            touched_hours.add(cursor.hour)
            cursor += timedelta(hours=1)
            limit_hours += 1
        return [f"{h:02d}" for h in sorted(touched_hours)]

    # step == "day"
    days: list[str] = []
    cur_date = start_local.date()
    # End is exclusive: subtract 1 microsecond to get the last included local calendar date
    last_included_date = (end_local - timedelta(microseconds=1)).date()
    while cur_date <= last_included_date:
        days.append(cur_date.isoformat())
        cur_date += timedelta(days=1)
    return days


# ---------------------------------------------------------------------------
# Unified SFTP History Reader (active + rotated archives, boundaries, dedup)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class SourceParseIssue:
    """Line-level parse/version issue annotated with filename and approximate UTC span."""

    src: str
    filename: str
    issue: ParseIssue
    approx_start_ts: float | None = None
    approx_end_ts: float | None = None

    def overlaps_window(self, w_start: float, w_end: float) -> bool:
        if self.approx_start_ts is None and self.approx_end_ts is None:
            return True
        lo = self.approx_start_ts if self.approx_start_ts is not None else self.approx_end_ts
        hi = self.approx_end_ts if self.approx_end_ts is not None else self.approx_start_ts
        assert lo is not None and hi is not None
        if lo == hi:
            return w_start <= lo < w_end
        return hi > w_start and lo < w_end

    def format_warning(self) -> str:
        loc = f"Источник {self.src} ({self.filename}, строка {self.issue.line_number}"
        if self.approx_start_ts is not None and self.approx_end_ts is not None:
            if self.approx_start_ts == self.approx_end_ts:
                loc += f", отметка {_fmt_utc(self.approx_start_ts)}"
            else:
                loc += f", участок {_fmt_utc(self.approx_start_ts)}–{_fmt_utc(self.approx_end_ts)}"
        elif self.approx_start_ts is not None:
            loc += f", после {_fmt_utc(self.approx_start_ts)}"
        elif self.approx_end_ts is not None:
            loc += f", до {_fmt_utc(self.approx_end_ts)}"
        loc += ")"
        return f"{loc}: {self.issue.detail}"


@dataclass(frozen=True)
class LoadedSource:
    """All validated observations, parse diagnostics, and read errors loaded for one ``src``."""

    src: str
    exists: bool
    files_read: tuple[str, ...]
    observations: tuple[ParsedObservation, ...]
    record_files: tuple[str, ...]
    parse_issues: tuple[SourceParseIssue, ...]
    read_warnings: tuple[str, ...]
    earliest_available_ts: float | None
    permission_denied: bool = False
    source_missing: bool = False
    all_files_read: bool = True

    @property
    def raw_parse_issues(self) -> tuple[ParseIssue, ...]:
        return tuple(item.issue for item in self.parse_issues)

    def earliest_dt(self) -> datetime | None:
        return _ts_to_dt(self.earliest_available_ts) if self.earliest_available_ts is not None else None

    def issues_in_window(self, w_start: float, w_end: float) -> tuple[SourceParseIssue, ...]:
        return tuple(item for item in self.parse_issues if item.overlaps_window(w_start, w_end))

    def issue_warnings_for_window(self, w_start: float, w_end: float) -> list[str]:
        return [item.format_warning() for item in self.issues_in_window(w_start, w_end)]

    def all_issue_warnings(self) -> list[str]:
        return [item.format_warning() for item in self.parse_issues]


def _archive_recency_key(entry: DirEntry, src: str) -> tuple[int, float, str]:
    """Higher key means MORE RECENT archive (supports Telegraf native & ``history_gen`` naming)."""
    m_tg = _TELEGRAF_ARCHIVE_TS_RE.search(entry.name)
    if m_tg is not None and entry.name.startswith(f"{src}."):
        return (2, float(int(m_tg.group(2))), entry.name)

    m_num = _SUFFIX_DIGITS_RE.search(entry.name)
    if m_num is not None and entry.name.startswith(f"{src}.jsonl."):
        num = int(m_num.group(1))
        if num >= 1_000_000_000:
            return (2, float(num), entry.name)
        # Rotation index (.1 is newest, .2 is older, ...)
        return (1, float(-num), entry.name)

    mtime_val = entry.mtime.timestamp() if entry.mtime is not None else 0.0
    return (0, mtime_val, entry.name)


def _select_files_for_src(entries: Sequence[DirEntry], src: str) -> list[tuple[DirEntry, bool]]:
    """Select active ``<src>.jsonl`` + up to canonical archive cap, ordered oldest -> newest -> active."""
    active_name = f"{src}.jsonl"
    active_entry: DirEntry | None = None
    archives: list[DirEntry] = []

    for entry in entries:
        if entry.kind not in {"file", "symlink"}:
            continue
        if entry.name == active_name:
            active_entry = entry
        elif is_archive_filename_for_src(entry.name, src):
            archives.append(entry)

    max_archives = rotation_archives_for_source(src)
    # Keep newest `max_archives` archives, then process oldest -> newest -> active
    archives.sort(key=lambda e: _archive_recency_key(e, src), reverse=True)
    retained = list(reversed(archives[:max_archives]))

    ordered: list[tuple[DirEntry, bool]] = [(arch, True) for arch in retained]
    if active_entry is not None:
        ordered.append((active_entry, False))
    return ordered


def _build_pre_source_boundary(
    src: str,
    active_path: str,
    context: HostRuntimeContext,
) -> SourceFileBoundaries | None:
    """Resolve optional pre-install boundaries for ``src`` from ``HostRuntimeContext``."""
    boundaries = context.installation_file_boundaries
    if not boundaries:
        return None

    for key in (src, active_path):
        direct = boundaries.get(key)
        if isinstance(direct, SourceFileBoundaries):
            return direct

    active_fb: FileBoundary | None = None
    archive_fbs: list[FileBoundary] = []
    for key, val in boundaries.items():
        if isinstance(val, SourceFileBoundaries):
            if val.src == src or val.active_path == active_path:
                return val
            continue
        # Single FileBoundary
        fname = PurePosixPath(val.path).name
        if key in {src, active_path} or val.path == active_path or fname == f"{src}.jsonl":
            active_fb = val
        elif is_archive_filename_for_src(fname, src):
            archive_fbs.append(val)

    if active_fb is None and not archive_fbs:
        return None
    return SourceFileBoundaries(
        src=src,
        active_path=active_path,
        active=active_fb or FileBoundary(path=active_path, exists=False),
        archives=tuple(archive_fbs),
    )


def _extract_raw_timestamp(raw_line: str) -> float | None:
    try:
        decoded = json.loads(raw_line)
    except (json.JSONDecodeError, TypeError):
        return None
    if isinstance(decoded, dict):
        ts = decoded.get("timestamp")
        if _is_finite_number(ts) and float(ts) > 0:
            return float(ts)
    return None


def _parse_file_with_context(
    raw_bytes: bytes,
    *,
    src: str,
    filename: str,
    supported_versions: Sequence[str],
) -> tuple[list[ParsedObservation], list[SourceParseIssue]]:
    """Parse one JSONL file, preserving line-level timestamps around every parse/version issue."""
    decode_issues: list[SourceParseIssue] = []
    try:
        text = raw_bytes.decode("utf-8")
    except UnicodeDecodeError as exc:
        text = raw_bytes.decode("utf-8", errors="replace")
        decode_issues.append(
            SourceParseIssue(
                src=src,
                filename=filename,
                issue=ParseIssue(
                    line_number=1,
                    kind="malformed_json",
                    detail=f"Повреждённая UTF-8 последовательность в файле: {exc.reason}.",
                ),
            )
        )

    lines = text.splitlines()
    stream_res = parse_observation_stream(lines, supported_versions=supported_versions)

    # Track line_number -> timestamp for valid lines to localize corrupt-line regions
    valid_by_line: list[tuple[int, float]] = []
    valid_obs: list[ParsedObservation] = []
    obs_queue = list(stream_res.observations)
    q_idx = 0
    for line_no, raw_ln in enumerate(lines, start=1):
        stripped = raw_ln.strip()
        if not stripped:
            continue
        if q_idx < len(obs_queue) and obs_queue[q_idx].raw_line == stripped:
            obs = obs_queue[q_idx]
            q_idx += 1
            if obs.src == src:
                valid_obs.append(obs)
                valid_by_line.append((line_no, obs.effective_ts))

    annotated_issues: list[SourceParseIssue] = list(decode_issues)
    for issue in stream_res.issues:
        # Try extracting explicit timestamp from unsupported_version / schema_error JSON
        exact_ts = _extract_raw_timestamp(issue.raw_line)
        if exact_ts is not None:
            annotated_issues.append(
                SourceParseIssue(
                    src=src,
                    filename=filename,
                    issue=issue,
                    approx_start_ts=exact_ts,
                    approx_end_ts=exact_ts,
                )
            )
            continue

        prev_ts: float | None = None
        next_ts: float | None = None
        for ln, ts in valid_by_line:
            if ln < issue.line_number:
                prev_ts = ts
            elif ln > issue.line_number:
                next_ts = ts
                break
        annotated_issues.append(
            SourceParseIssue(
                src=src,
                filename=filename,
                issue=issue,
                approx_start_ts=prev_ts,
                approx_end_ts=next_ts,
            )
        )

    return valid_obs, annotated_issues


def _apply_installation_filters(
    obs_list: Sequence[ParsedObservation],
    file_names: Sequence[str],
    context: HostRuntimeContext,
) -> tuple[list[ParsedObservation], list[str]]:
    """Filter out observations belonging to a prior installation via ``installation_id`` / ``install_started_at``."""
    install_id = context.installation_id
    install_ts = context.install_started_at_ts()
    if install_id is None and install_ts is None:
        return list(obs_list), list(file_names)

    kept_obs: list[ParsedObservation] = []
    kept_files: list[str] = []

    for obs, fname in zip(obs_list, file_names, strict=True):
        if install_id is not None:
            rec_inst = obs.tags.get("installation_id")
            if rec_inst and rec_inst != install_id:
                continue

        item = obs
        if install_ts is not None:
            if item.is_coverage:
                c_from = item.coverage_from
                c_through = item.coverage_through
                if c_from is None or c_through is None or c_through < install_ts:
                    continue
                if c_from < install_ts:
                    if item.coverage_state == "open":
                        continue
                    item = replace(item, coverage_from=install_ts)
            else:
                ev_ts = item.effective_ts
                if item.src == "job_runs":
                    raw_started = item.fields.get("started_at")
                    if _is_finite_number(raw_started) and float(raw_started) > 0:
                        ev_ts = float(raw_started)
                if ev_ts < install_ts:
                    continue

        kept_obs.append(item)
        kept_files.append(fname)

    return kept_obs, kept_files


def _detect_uncertain_cross_file_repeats(
    loaded: LoadedSource,
    w_start: float,
    w_end: float,
    *,
    site: str | None = None,
    input_id: str | None = None,
) -> list[str]:
    """Warn if identical domain events WITHOUT ``source_pos``/``cursor`` span multiple rotated files.

    Canon (``handle-implementations.md``):
    - Same ``source_pos``/``cursor`` across archive + active -> cleanly deduplicated (1 event).
    - Two identical events inside the SAME file -> distinct events, both preserved without error.
    - Identical event without ``source_pos``/``cursor`` across DIFFERENT files -> provenance of
      the repeat cannot be proven, so warn and note quantitative limit.
    """
    seen_files_by_sig: dict[tuple[Any, ...], set[str]] = defaultdict(set)
    ts_by_sig: dict[tuple[Any, ...], float] = {}

    for obs, fname in zip(loaded.observations, loaded.record_files, strict=True):
        if not obs.is_domain:
            continue
        if site is not None and obs.site != site:
            continue
        if input_id is not None and obs.input_id != input_id:
            continue
        if not (w_start <= obs.effective_ts < w_end):
            continue
        if obs.source_pos is not None:
            continue
        sig = (
            obs.name,
            tuple(sorted(obs.tags.items())),
            json.dumps(dict(obs.fields), sort_keys=True, ensure_ascii=False, separators=(",", ":")),
            obs.timestamp,
        )
        seen_files_by_sig[sig].add(fname)
        ts_by_sig[sig] = obs.effective_ts

    warnings: list[str] = []
    uncertain_times = sorted({ts_by_sig[sig] for sig, files in seen_files_by_sig.items() if len(files) > 1})
    if uncertain_times:
        if len(uncertain_times) == 1:
            span = _fmt_utc(uncertain_times[0])
        else:
            span = f"{_fmt_utc(uncertain_times[0])}–{_fmt_utc(uncertain_times[-1])}"
        warnings.append(
            f"Источник {loaded.src}: на участке {span} найдены совпадающие события без source_pos/cursor "
            "в разных файлах ротации; происхождение повтора не доказано, точный количественный итог ограничен."
        )
    return warnings


@dataclass(frozen=True)
class _ProcessedFile:
    """Parsed & installation-filtered outcome of reading a single source file."""

    entry: DirEntry
    read_error: TransportFailure | None
    filtered_obs: tuple[ParsedObservation, ...]
    filtered_files: tuple[str, ...]
    parse_issues: tuple[SourceParseIssue, ...]
    min_boundary_ts: float | None
    has_domain_in_window: bool


def _session_accepts_known_size(session: HostSession) -> bool:
    """Return True if ``session.read_file`` accepts keyword argument ``known_size``."""
    if type(session).read_file is HostSession.read_file:
        return True
    try:
        params = inspect.signature(session.read_file).parameters
    except (TypeError, ValueError):
        return False
    if "known_size" in params:
        return True
    return any(p.kind is inspect.Parameter.VAR_KEYWORD for p in params.values())


async def _read_entry_bytes(
    session: HostSession,
    entry: DirEntry,
    *,
    is_archive: bool,
    supports_known_size: bool,
) -> bytes | TransportFailure:
    """Read one source file via SFTP, passing ``known_size`` ONLY for immutable regular archives."""
    known_size = (
        entry.size_bytes
        if is_archive and entry.kind == "file" and entry.size_bytes is not None and entry.size_bytes > 0
        else None
    )
    try:
        if known_size is not None and supports_known_size:
            return await session.read_file(entry.path, known_size=known_size)
        return await session.read_file(entry.path)
    except TransportFailure as exc:
        return exc


def _has_ordered_archives(selected: Sequence[tuple[DirEntry, bool]], src: str) -> bool:
    """Return True iff every retained archive has a uniform deterministic recency class (1 or 2)."""
    classes: set[int] = set()
    for entry, is_archive in selected:
        if not is_archive:
            continue
        rec_class = _archive_recency_key(entry, src)[0]
        if rec_class not in (1, 2):
            return False
        classes.add(rec_class)
    return len(classes) <= 1


def _obs_domain_ts(obs: ParsedObservation) -> float:
    """Return domain timestamp consistent with handle filtering (``started_at`` for ``job_runs``)."""
    if obs.src == "job_runs" and obs.event_ts is None:
        raw_started = obs.fields.get("started_at")
        if _is_finite_number(raw_started) and float(raw_started) > 0:
            return float(raw_started)
    return obs.effective_ts


def _obs_boundary_ts(obs: ParsedObservation) -> float:
    """Conservative observation/write timestamp used to prove left-boundary archive coverage."""
    if obs.is_domain:
        return max(_obs_domain_ts(obs), obs.timestamp)
    return obs.timestamp


def _build_windowed_waves(selected: Sequence[tuple[DirEntry, bool]]) -> list[list[int]]:
    """Partition canonical indices ``0..len(selected)-1`` into newest-to-oldest read waves.

    Wave 1 reads ``active`` (if present) + the 2 newest archives concurrently.
    Subsequent waves read older archives in parallel batches of ``_WINDOWED_NEXT_WAVE_SIZE``.
    """
    n = len(selected)
    if n == 0:
        return []
    has_active = not selected[-1][1]
    wave1_count = min(n, 3 if has_active else 2)
    newest_to_oldest = list(range(n - 1, -1, -1))
    waves: list[list[int]] = [newest_to_oldest[:wave1_count]]
    cursor = wave1_count
    while cursor < n:
        waves.append(newest_to_oldest[cursor : cursor + _WINDOWED_NEXT_WAVE_SIZE])
        cursor += _WINDOWED_NEXT_WAVE_SIZE
    return waves


def _process_file_outcome(
    entry: DirEntry,
    *,
    is_archive: bool,
    read_result: bytes | TransportFailure,
    src: str,
    pre_boundary: SourceFileBoundaries | None,
    supported_versions: Sequence[str],
    context: HostRuntimeContext,
    window_start_ts: float | None,
    window_end_ts: float | None,
) -> _ProcessedFile:
    if isinstance(read_result, TransportFailure):
        return _ProcessedFile(
            entry=entry,
            read_error=read_result,
            filtered_obs=(),
            filtered_files=(),
            parse_issues=(),
            min_boundary_ts=None,
            has_domain_in_window=False,
        )

    effective_raw = read_result
    if pre_boundary is not None:
        obs_file = ObservedSourceFile(
            boundary=FileBoundary(
                path=entry.path,
                exists=True,
                size_bytes=len(read_result),
                mtime_epoch=entry.mtime.timestamp() if entry.mtime is not None else None,
                is_archive=is_archive,
            ),
            content=read_result,
        )
        effective_raw, _offset = extract_new_bytes_beyond_boundary(obs_file, pre_boundary)
        if not effective_raw:
            return _ProcessedFile(
                entry=entry,
                read_error=None,
                filtered_obs=(),
                filtered_files=(),
                parse_issues=(),
                min_boundary_ts=None,
                has_domain_in_window=False,
            )

    file_obs, file_issues = _parse_file_with_context(
        effective_raw,
        src=src,
        filename=entry.name,
        supported_versions=supported_versions,
    )
    filtered_obs, filtered_files = _apply_installation_filters(
        file_obs,
        [entry.name] * len(file_obs),
        context,
    )
    min_boundary_ts = min((_obs_boundary_ts(obs) for obs in filtered_obs), default=None)
    has_domain_in_win = False
    if window_start_ts is not None:
        for obs in filtered_obs:
            if not obs.is_domain:
                continue
            ts = _obs_domain_ts(obs)
            if ts >= window_start_ts and (window_end_ts is None or ts < window_end_ts):
                has_domain_in_win = True
                break

    return _ProcessedFile(
        entry=entry,
        read_error=None,
        filtered_obs=tuple(filtered_obs),
        filtered_files=tuple(filtered_files),
        parse_issues=tuple(file_issues),
        min_boundary_ts=min_boundary_ts,
        has_domain_in_window=has_domain_in_win,
    )


async def _list_log_dir_cached(
    session: HostSession,
    log_dir: str,
    cache: dict[str, list[DirEntry]],
    *,
    lock: asyncio.Lock | None = None,
    error_cache: dict[str, TransportFailure] | None = None,
) -> list[DirEntry]:
    if log_dir in cache:
        return cache[log_dir]
    if error_cache is not None and log_dir in error_cache:
        raise error_cache[log_dir]
    if lock is not None:
        async with lock:
            if log_dir in cache:
                return cache[log_dir]
            if error_cache is not None and log_dir in error_cache:
                raise error_cache[log_dir]
            try:
                cache[log_dir] = await session.list_dir(log_dir)
            except TransportFailure as exc:
                if error_cache is not None:
                    error_cache[log_dir] = exc
                raise
            return cache[log_dir]
    try:
        cache[log_dir] = await session.list_dir(log_dir)
    except TransportFailure as exc:
        if error_cache is not None:
            error_cache[log_dir] = exc
        raise
    return cache[log_dir]


async def load_source_observations(
    session: HostSession,
    src: str,
    context: HostRuntimeContext,
    *,
    required: bool = True,
    supported_versions: Sequence[str] = (TOOLKIT_VERSION,),
    dir_cache: dict[str, list[DirEntry]] | None = None,
    window_start_ts: float | None = None,
    window_end_ts: float | None = None,
    safety_margin_s: float = 0.0,
    _dir_lock: asyncio.Lock | None = None,
    _dir_errors: dict[str, TransportFailure] | None = None,
) -> LoadedSource:
    """Fetch active ``<src>.jsonl`` + retained rotated archives via SFTP and parse in Python.

    When ``window_start_ts`` is provided and all retained archives have uniform ordered rotation
    keys (class 1 numeric or class 2 timestamped), reads newest-to-oldest in bounded concurrent
    waves and stops early ONLY when provably equivalent to full reading.
    """
    if not _is_finite_number(safety_margin_s) or float(safety_margin_s) < 0:
        raise ValueError("safety_margin_s не может быть отрицательным.")

    log_dir = context.log_dir.rstrip("/") or "/"
    active_path = f"/{src}.jsonl" if log_dir == "/" else f"{log_dir}/{src}.jsonl"
    cache = dir_cache if dir_cache is not None else {}

    try:
        dir_entries = await _list_log_dir_cached(
            session,
            log_dir,
            cache,
            lock=_dir_lock,
            error_cache=_dir_errors,
        )
    except TransportFailure as exc:
        if _is_fatal_transport(exc):
            raise
        if exc.error.subcode == "permission-denied":
            if required:
                raise
            return LoadedSource(
                src=src,
                exists=False,
                files_read=(),
                observations=(),
                record_files=(),
                parse_issues=(),
                read_warnings=(f"Нет прав на чтение каталога логов {log_dir} для источника {src}.",),
                earliest_available_ts=None,
                permission_denied=True,
            )
        if exc.error.subcode == "source-missing":
            if required:
                raise TransportFailure(
                    "source-missing",
                    f"Каталог логов {log_dir} с источником {src} отсутствует на сервере.",
                    f"Ожидаемый источник наблюдений {active_path} не найден.",
                ) from None
            return LoadedSource(
                src=src,
                exists=False,
                files_read=(),
                observations=(),
                record_files=(),
                parse_issues=(),
                read_warnings=(),
                earliest_available_ts=None,
                source_missing=True,
            )
        if required:
            raise
        return LoadedSource(
            src=src,
            exists=False,
            files_read=(),
            observations=(),
            record_files=(),
            parse_issues=(),
            read_warnings=(f"Не удалось прочитать каталог {log_dir} для источника {src}: {exc.error.comment}",),
            earliest_available_ts=None,
        )

    selected = _select_files_for_src(dir_entries, src)
    if not selected:
        if required:
            raise TransportFailure(
                "source-missing",
                f"Обязательный файл источника {src} ({active_path}) отсутствует на сервере.",
                f"Проверьте наличие и сборку источника {src} в каталоге {log_dir}.",
            )
        return LoadedSource(
            src=src,
            exists=False,
            files_read=(),
            observations=(),
            record_files=(),
            parse_issues=(),
            read_warnings=(),
            earliest_available_ts=None,
            source_missing=True,
        )

    pre_boundary = _build_pre_source_boundary(src, active_path, context)
    if src in _PERIODIC_AND_COUNTER_SOURCES:
        step_s = float(context.expected_step_for(src, 300))
        effective_margin_s = max(float(safety_margin_s), step_s * 2.0, _MIN_PERIODIC_SAFETY_MARGIN_S)
    else:
        effective_margin_s = float(safety_margin_s)

    use_windowed = window_start_ts is not None and _has_ordered_archives(selected, src)
    waves = _build_windowed_waves(selected) if use_windowed else [list(range(len(selected)))]

    semaphore = asyncio.Semaphore(_MAX_CONCURRENT_SOURCE_READS)
    supports_known_size = _session_accepts_known_size(session)

    async def _read_idx(idx: int) -> bytes | TransportFailure:
        entry, is_archive = selected[idx]
        async with semaphore:
            return await _read_entry_bytes(
                session,
                entry,
                is_archive=is_archive,
                supports_known_size=supports_known_size,
            )

    processed_by_idx: dict[int, _ProcessedFile] = {}
    any_domain_in_window = False
    stopped_early = False
    cutoff_ts = (window_start_ts - effective_margin_s) if window_start_ts is not None else None

    for wave_pos, wave_indices in enumerate(waves):
        wave_results = await asyncio.gather(*(_read_idx(idx) for idx in wave_indices))
        wave_map = dict(zip(wave_indices, wave_results, strict=True))

        # Re-raise fatal TransportFailure deterministically in canonical ascending `selected` order.
        for idx in sorted(wave_indices):
            res = wave_map[idx]
            if isinstance(res, TransportFailure) and _is_fatal_transport(res):
                raise res

        for idx in wave_indices:
            entry, is_archive = selected[idx]
            outcome = _process_file_outcome(
                entry,
                is_archive=is_archive,
                read_result=wave_map[idx],
                src=src,
                pre_boundary=pre_boundary,
                supported_versions=supported_versions,
                context=context,
                window_start_ts=window_start_ts,
                window_end_ts=window_end_ts,
            )
            processed_by_idx[idx] = outcome
            if outcome.has_domain_in_window:
                any_domain_in_window = True

        has_more_waves = wave_pos + 1 < len(waves)
        if use_windowed and has_more_waves and cutoff_ts is not None:
            oldest_idx = min(processed_by_idx)
            oldest = processed_by_idx[oldest_idx]
            # Stop early ONLY when all 3 provable conditions hold:
            # 1. Uniform ordered archive keys (already enforced by `use_windowed`).
            # 2. Oldest file read so far succeeded with >=1 valid observation and covers <= cutoff_ts.
            # 3. >=1 domain observation falls inside [window_start_ts, window_end_ts) (never skip on potential no_data).
            if (
                oldest.read_error is None
                and oldest.min_boundary_ts is not None
                and oldest.min_boundary_ts <= cutoff_ts
                and any_domain_in_window
            ):
                stopped_early = True
                break

    filtered_obs: list[ParsedObservation] = []
    filtered_files: list[str] = []
    all_issues: list[SourceParseIssue] = []
    read_warnings: list[str] = []
    files_read: list[str] = []
    first_perm_err: TransportFailure | None = None
    first_missing_err: TransportFailure | None = None

    # Assemble in exact canonical oldest -> newest -> active order.
    for idx in sorted(processed_by_idx):
        outcome = processed_by_idx[idx]
        entry = outcome.entry
        if outcome.read_error is not None:
            read_err = outcome.read_error
            if read_err.error.subcode == "permission-denied":
                first_perm_err = first_perm_err or read_err
                read_warnings.append(
                    f"Источник {src}: нет прав на чтение файла {entry.name}; данные из него не учтены."
                )
            elif read_err.error.subcode == "source-missing":
                first_missing_err = first_missing_err or read_err
                read_warnings.append(
                    f"Источник {src}: файл {entry.name} исчез во время чтения; часть архива не учтена."
                )
            else:
                read_warnings.append(f"Источник {src}: ошибка чтения {entry.name}: {read_err.error.comment}")
            continue

        files_read.append(entry.name)
        filtered_obs.extend(outcome.filtered_obs)
        filtered_files.extend(outcome.filtered_files)
        all_issues.extend(outcome.parse_issues)

    if not files_read:
        if first_perm_err is not None:
            if required:
                raise first_perm_err
            return LoadedSource(
                src=src,
                exists=True,
                files_read=(),
                observations=(),
                record_files=(),
                parse_issues=(),
                read_warnings=tuple(read_warnings),
                earliest_available_ts=None,
                permission_denied=True,
                all_files_read=not stopped_early,
            )
        if first_missing_err is not None:
            if required:
                raise first_missing_err
            return LoadedSource(
                src=src,
                exists=False,
                files_read=(),
                observations=(),
                record_files=(),
                parse_issues=(),
                read_warnings=tuple(read_warnings),
                earliest_available_ts=None,
                source_missing=True,
                all_files_read=not stopped_early,
            )

    # Track earliest available valid record across all loaded files of current installation
    domain_timestamps = [obs.effective_ts for obs in filtered_obs if obs.is_domain]
    if domain_timestamps:
        earliest_ts: float | None = min(domain_timestamps)
    else:
        cov_timestamps = [
            obs.coverage_from
            for obs in filtered_obs
            if obs.is_coverage and obs.coverage_from is not None
        ]
        earliest_ts = min(cov_timestamps) if cov_timestamps else None

    return LoadedSource(
        src=src,
        exists=True,
        files_read=tuple(files_read),
        observations=tuple(filtered_obs),
        record_files=tuple(filtered_files),
        parse_issues=tuple(all_issues),
        read_warnings=tuple(read_warnings),
        earliest_available_ts=earliest_ts,
        permission_denied=first_perm_err is not None,
        source_missing=False,
        all_files_read=not stopped_early,
    )


# ---------------------------------------------------------------------------
# Resource metric extractors (CPU, MEM, GPU, Disk IO)
# ---------------------------------------------------------------------------


def _extract_cpu_pct(obs: ParsedObservation) -> float | None:
    idle = obs.fields.get("usage_idle")
    if _is_finite_number(idle):
        val = 100.0 - float(idle)
        if 0.0 <= val <= 100.0:
            return val
    active = obs.fields.get("usage_active")
    if _is_finite_number(active):
        val = float(active)
        if 0.0 <= val <= 100.0:
            return val
    return None


def _extract_mem_pct(obs: ParsedObservation) -> float | None:
    pct = obs.fields.get("used_percent")
    if _is_finite_number(pct) and 0.0 <= float(pct) <= 100.0:
        return float(pct)
    used = obs.fields.get("used")
    total = obs.fields.get("total")
    if _is_finite_number(used) and _is_finite_number(total) and float(total) > 0:
        val = 100.0 * float(used) / float(total)
        if 0.0 <= val <= 100.0:
            return val
    return None


def _extract_gpu_pct(obs: ParsedObservation) -> float | None:
    for key in ("utilization_gpu", "gpu_busy_percent", "usage_pct", "gpu_pct"):
        val = obs.fields.get(key)
        if _is_finite_number(val) and 0.0 <= float(val) <= 100.0:
            return float(val)
    return None


def _select_cpu_records(observations: Sequence[ParsedObservation]) -> list[ParsedObservation]:
    domain = [o for o in observations if o.is_domain]
    totals = [o for o in domain if o.tags.get("cpu") == "cpu-total"]
    return totals if totals else domain


def _extract_scalar_series(
    resource: str,
    observations: Sequence[ParsedObservation],
    w_start: float,
    w_end: float,
) -> list[tuple[float, float]]:
    """Extract chronological ``(ts, pct)`` points strictly inside ``[w_start, w_end)``."""
    if resource == "cpu":
        candidates = _select_cpu_records(observations)
        extractor = _extract_cpu_pct
    elif resource == "mem":
        candidates = [o for o in observations if o.is_domain]
        extractor = _extract_mem_pct
    elif resource == "gpu":
        candidates = [o for o in observations if o.is_domain]
        extractor = _extract_gpu_pct
    else:
        return []

    by_ts: dict[float, float] = {}
    for obs in candidates:
        ts = obs.effective_ts
        if not (w_start <= ts < w_end):
            continue
        val = extractor(obs)
        if val is not None:
            by_ts[ts] = val
    return sorted(by_ts.items(), key=lambda pair: pair[0])


def _extract_diskio_device_series(
    observations: Sequence[ParsedObservation],
    w_start: float,
    w_end: float,
    *,
    max_step_s: float,
) -> tuple[dict[str, list[tuple[float, float, float]]], list[str]]:
    """Compute per-device ``(t_start, t_end, busy_pct)`` pairs from consecutive ``io_time`` counters.

    Formula (``handle-implementations.md``): ``100.0 * delta(io_time_ms) / (dt_s * 1000.0)``.
    Counter resets (``io2 < io1``) and coverage gaps (``dt_s > max_step_s``) split segments.
    """
    by_device: dict[str, dict[float, float]] = defaultdict(dict)
    for obs in observations:
        if not obs.is_domain:
            continue
        ts = obs.effective_ts
        if not (w_start <= ts < w_end):
            continue
        io_time = obs.fields.get("io_time")
        if not _is_finite_number(io_time):
            continue
        dev = obs.tags.get("name") or obs.tags.get("device") or str(obs.fields.get("name") or "disk")
        by_device[dev][ts] = float(io_time)

    result: dict[str, list[tuple[float, float, float]]] = {}
    warnings: list[str] = []

    for dev in sorted(by_device):
        pts = sorted(by_device[dev].items(), key=lambda pair: pair[0])
        pairs: list[tuple[float, float, float]] = []
        resets = 0
        for (t1, io1), (t2, io2) in itertools.pairwise(pts):
            dt_s = t2 - t1
            if dt_s <= 0 or dt_s > max_step_s:
                continue
            if io2 < io1:
                resets += 1
                continue
            busy_pct = 100.0 * (io2 - io1) / (dt_s * 1000.0)
            pairs.append((t1, t2, busy_pct))
        if resets > 0:
            warnings.append(
                f"Устройство {dev}: зафиксирован сброс счётчика io_time ({resets} раз); "
                "приращения через границу сброса исключены."
            )
        if pairs:
            result[dev] = pairs
        elif pts:
            warnings.append(
                f"Устройство {dev}: недостаточно последовательных сопоставимых замеров io_time "
                "для вычисления занятости в %."
            )

    return result, warnings


def _resource_to_src(resource: str) -> str:
    return "diskio" if resource == "disk_io" else resource


def _summarize_processes_for_interval(
    proc_obs: Sequence[ParsedObservation],
    p_start: float,
    p_end: float,
    resource: str,
    max_step_s: float,
    *,
    limit: int = 5,
) -> list[JsonValue]:
    """Summarize top processes observed during ``[p_start, p_end]`` for ``host.load_peaks``."""
    grouped: dict[tuple[int, int | str | None], list[ParsedObservation]] = defaultdict(list)
    for obs in proc_obs:
        if not obs.is_domain:
            continue
        if not (p_start <= obs.effective_ts <= p_end):
            continue
        raw_pid = obs.fields.get("pid")
        if _is_strict_int(raw_pid):
            pid = raw_pid
        elif _is_non_empty_str(obs.tags.get("pid")) and str(obs.tags.get("pid")).isdigit():
            pid = int(obs.tags["pid"])
        else:
            continue
        created = obs.fields.get("created_at")
        created_key: int | str | None = (
            int(created) if _is_strict_int(created) else (str(created) if _is_non_empty_str(created) else None)
        )
        grouped[(pid, created_key)].append(obs)

    rows: list[tuple[float, dict[str, JsonValue]]] = []
    for (pid, _created), items in grouped.items():
        items.sort(key=lambda o: o.effective_ts)
        pname = (
            items[-1].tags.get("process_name")
            or str(items[-1].fields.get("process_name") or items[-1].fields.get("comm") or f"pid-{pid}")
        )
        if resource == "mem":
            vals = [float(o.fields["memory_rss"]) for o in items if _is_finite_number(o.fields.get("memory_rss"))]
            if not vals:
                continue
            avg_rss = round(_mean(vals))
            rows.append((float(avg_rss), {"pid": pid, "process_name": pname, "avg_rss_bytes": avg_rss}))
        elif resource == "disk_io":
            pts = [
                (o.effective_ts, float(o.fields["disk_read_bytes"]), float(o.fields["disk_write_bytes"]))
                for o in items
                if _is_finite_number(o.fields.get("disk_read_bytes"))
                and _is_finite_number(o.fields.get("disk_write_bytes"))
            ]
            total_delta = 0.0
            total_dt = 0.0
            for (t1, r1, w1), (t2, r2, w2) in itertools.pairwise(pts):
                dt = t2 - t1
                if 0 < dt <= max_step_s and r2 >= r1 and w2 >= w1:
                    total_delta += (r2 - r1) + (w2 - w1)
                    total_dt += dt
            if total_dt <= 0:
                continue
            bps = _round_stat(total_delta / total_dt, 2)
            rows.append((bps, {"pid": pid, "process_name": pname, "bytes_per_sec": bps}))
        elif resource == "gpu":
            gpu_vals = [
                float(o.fields[k])
                for o in items
                for k in ("gpu_usage", "gpu_pct", "utilization_gpu")
                if _is_finite_number(o.fields.get(k))
            ]
            if gpu_vals:
                avg_gpu = _round_stat(_mean(gpu_vals), 2)
                rows.append((avg_gpu, {"pid": pid, "process_name": pname, "avg_gpu_pct": avg_gpu}))
            else:
                cpu_vals = [float(o.fields["cpu_usage"]) for o in items if _is_finite_number(o.fields.get("cpu_usage"))]
                if cpu_vals:
                    avg_cpu = _round_stat(_mean(cpu_vals), 2)
                    rows.append((avg_cpu, {"pid": pid, "process_name": pname, "avg_cpu_pct": avg_cpu}))
        else:
            vals = [float(o.fields["cpu_usage"]) for o in items if _is_finite_number(o.fields.get("cpu_usage"))]
            if not vals:
                continue
            avg_cpu = _round_stat(_mean(vals), 2)
            rows.append((avg_cpu, {"pid": pid, "process_name": pname, "avg_cpu_pct": avg_cpu}))

    rows.sort(key=lambda pair: (-pair[0], str(pair[1].get("process_name") or "")))
    return [item for _, item in rows[:limit]]


# ---------------------------------------------------------------------------
# 1. host.load_peaks
# ---------------------------------------------------------------------------


async def host_load_peaks(
    arguments: Arguments,
    reader: HostReader,
    context: HostRuntimeContext | None = None,
    timeout_s: float = 30.0,
) -> HandleResult:
    if not isinstance(arguments, LoadPeaksArgs):
        raise TypeError(f"Для host.load_peaks ожидается LoadPeaksArgs, получено {type(arguments).__name__}.")
    pre_err = validate_handle_arguments("host.load_peaks", arguments)
    if pre_err is not None:
        return _attach_validation_meta("host.load_peaks", arguments, pre_err)

    ctx = _ctx_or_default(context)
    window = arguments.window
    w_start = window.start_utc.timestamp()
    w_end = window.end_utc.timestamp()
    resource = arguments.resource
    threshold = float(arguments.threshold_pct)
    primary_src = _resource_to_src(resource)
    step_s = float(ctx.expected_step_for(primary_src, 300))
    max_step_s = step_s * 1.5

    dir_cache: dict[str, list[DirEntry]] = {}
    warnings: list[str] = []

    async with reader.open_session(timeout_s) as session:
        primary_loaded = await load_source_observations(
            session,
            primary_src,
            ctx,
            required=(resource != "gpu"),
            dir_cache=dir_cache,
            window_start_ts=w_start,
            window_end_ts=w_end,
            safety_margin_s=max(step_s * 2.0, _MIN_PERIODIC_SAFETY_MARGIN_S),
        )
        warnings.extend(primary_loaded.read_warnings)
        warnings.extend(primary_loaded.issue_warnings_for_window(w_start, w_end))

        if not primary_loaded.exists:
            if primary_loaded.permission_denied:
                return _attach_history_meta(
                    "host.load_peaks",
                    arguments,
                    infra_error(
                        subcode="permission-denied",
                        comment=f"Нет прав на чтение источника {primary_src}.",
                        example="Проверьте права учётки на чтение каталога и файлов логов.",
                    ),
                    SafeCoverageBounds(coverage_status="no_data"),
                )
            return _attach_history_meta(
                "host.load_peaks",
                arguments,
                no_data(window, earliest=None),
                SafeCoverageBounds(coverage_status="no_data"),
            )

        cov = evaluate_periodic_coverage(
            primary_loaded.observations,
            w_start,
            w_end,
            expected_step_s=step_s,
            src=primary_src,
        )
        if not cov.full_coverage:
            warnings.extend(cov.warnings)

        # Build peak intervals strictly above threshold_pct; split across coverage gaps
        peak_specs: list[tuple[float, float, str | None, list[float]]] = []
        if resource == "disk_io":
            dev_series, dio_warns = _extract_diskio_device_series(
                primary_loaded.observations,
                w_start,
                w_end,
                max_step_s=max_step_s,
            )
            warnings.extend(dio_warns)
            if not dev_series:
                if not primary_loaded.all_files_read:
                    primary_loaded = await load_source_observations(
                        session,
                        primary_src,
                        ctx,
                        required=(resource != "gpu"),
                        dir_cache=dir_cache,
                    )
                return _attach_history_meta(
                    "host.load_peaks",
                    arguments,
                    no_data(window, earliest=primary_loaded.earliest_dt()),
                    SafeCoverageBounds(coverage_status="no_data"),
                )
            for dev, pairs in sorted(dev_series.items()):
                cur_start: float | None = None
                cur_end: float | None = None
                cur_vals: list[float] = []
                for t1, t2, pct in pairs:
                    if pct > threshold:
                        if cur_start is not None and cur_end is not None and (t1 - cur_end) <= max_step_s:
                            cur_end = t2
                            cur_vals.append(pct)
                        else:
                            if cur_start is not None and cur_end is not None:
                                peak_specs.append((cur_start, cur_end, dev, cur_vals))
                            cur_start, cur_end, cur_vals = t1, t2, [pct]
                    else:
                        if cur_start is not None and cur_end is not None:
                            peak_specs.append((cur_start, cur_end, dev, cur_vals))
                            cur_start = cur_end = None
                            cur_vals = []
                if cur_start is not None and cur_end is not None:
                    peak_specs.append((cur_start, cur_end, dev, cur_vals))
        else:
            scalar_pts = _extract_scalar_series(resource, primary_loaded.observations, w_start, w_end)
            if not scalar_pts:
                if not primary_loaded.all_files_read:
                    primary_loaded = await load_source_observations(
                        session,
                        primary_src,
                        ctx,
                        required=(resource != "gpu"),
                        dir_cache=dir_cache,
                    )
                return _attach_history_meta(
                    "host.load_peaks",
                    arguments,
                    no_data(window, earliest=primary_loaded.earliest_dt()),
                    SafeCoverageBounds(coverage_status="no_data"),
                )
            cur_start = None
            cur_end = None
            cur_vals = []
            for ts, pct in scalar_pts:
                if pct > threshold:
                    if cur_start is not None and cur_end is not None and (ts - cur_end) <= max_step_s:
                        cur_end = ts
                        cur_vals.append(pct)
                    else:
                        if cur_start is not None and cur_end is not None:
                            peak_specs.append((cur_start, cur_end, None, cur_vals))
                        cur_start, cur_end, cur_vals = ts, ts, [pct]
                else:
                    if cur_start is not None and cur_end is not None:
                        peak_specs.append((cur_start, cur_end, None, cur_vals))
                        cur_start = cur_end = None
                        cur_vals = []
            if cur_start is not None and cur_end is not None:
                peak_specs.append((cur_start, cur_end, None, cur_vals))

        if not peak_specs:
            return _attach_history_meta(
                "host.load_peaks",
                arguments,
                Observation(
                    data=[],
                    period=window,
                    warnings=_dedup_warnings(warnings),
                    truncated=False,
                ),
                safe_coverage_bounds_from_evaluations((cov,)),
            )

        # Load auxiliary resources and process metrics concurrently over the narrow peak span
        # (optional — missing/unreadable yields warnings only; preserve exact warning & fatal-error order).
        min_peak_start = min(item[0] for item in peak_specs)
        max_peak_end = max(item[1] for item in peak_specs)
        aux_resources = tuple(aux_res for aux_res in ("cpu", "mem", "disk_io", "gpu") if aux_res != resource)
        dir_lock = asyncio.Lock()
        dir_errors: dict[str, TransportFailure] = {}

        async def _load_aux_resource(aux_res: str) -> LoadedSource:
            aux_src = _resource_to_src(aux_res)
            aux_step_s = float(ctx.expected_step_for(aux_src, 300))
            aux_w_start = (min_peak_start - aux_step_s * 1.5) if aux_res == "disk_io" else min_peak_start
            return await load_source_observations(
                session,
                aux_src,
                ctx,
                required=False,
                dir_cache=dir_cache,
                window_start_ts=aux_w_start,
                window_end_ts=max_peak_end + 1.0,
                safety_margin_s=max(aux_step_s * 2.0, _MIN_PERIODIC_SAFETY_MARGIN_S),
                _dir_lock=dir_lock,
                _dir_errors=dir_errors,
            )

        proc_step_s = float(ctx.expected_step_for("process", 300))
        aux_results = await asyncio.gather(
            *(_load_aux_resource(aux_res) for aux_res in aux_resources),
            load_source_observations(
                session,
                "process",
                ctx,
                required=False,
                dir_cache=dir_cache,
                window_start_ts=min_peak_start,
                window_end_ts=max_peak_end + 1.0,
                safety_margin_s=max(proc_step_s * 2.0, _MIN_PERIODIC_SAFETY_MARGIN_S),
                _dir_lock=dir_lock,
                _dir_errors=dir_errors,
            ),
            return_exceptions=True,
        )
        for item in aux_results:
            if isinstance(item, BaseException):
                raise item

        aux_loaded: dict[str, LoadedSource] = {}
        for aux_res, loaded_aux in zip(aux_resources, aux_results[:-1], strict=True):
            assert isinstance(loaded_aux, LoadedSource)
            aux_src = _resource_to_src(aux_res)
            aux_loaded[aux_res] = loaded_aux
            if loaded_aux.permission_denied:
                warnings.extend(loaded_aux.read_warnings)
            elif not loaded_aux.exists and aux_res != "gpu":
                warnings.append(
                    f"Дополнительный ряд {aux_src} отсутствует; сопоставление по {aux_res} на пиках недоступно."
                )

        proc_loaded = aux_results[-1]
        assert isinstance(proc_loaded, LoadedSource)
        if not proc_loaded.exists or proc_loaded.permission_denied:
            warnings.extend(proc_loaded.read_warnings)
            warnings.append(
                "Замеры процессов (process) недоступны; ведущие процессы на пиковых интервалах не определены."
            )

    peak_specs.sort(key=lambda item: (item[0], item[2] or ""))
    proc_step = float(ctx.expected_step_for("process", 300)) * 1.5
    missing_proc_on_peak = False
    rows: list[dict[str, JsonValue]] = []

    for p_start, p_end, device, vals in peak_specs:
        other_resources: dict[str, JsonValue] = {}
        for aux_res, loaded_aux in aux_loaded.items():
            if not loaded_aux.exists or not loaded_aux.observations:
                continue
            if aux_res == "disk_io":
                dio_step = float(ctx.expected_step_for("diskio", 300)) * 1.5
                dev_map, _ = _extract_diskio_device_series(
                    loaded_aux.observations, p_start - dio_step, p_end + 1.0, max_step_s=dio_step
                )
                dev_summary: dict[str, JsonValue] = {}
                for dname, dpairs in dev_map.items():
                    in_peak = [pct for t1, t2, pct in dpairs if t2 >= p_start and t1 <= p_end]
                    if in_peak:
                        dev_summary[dname] = {
                            "avg_pct": _round_stat(_mean(in_peak), 2),
                            "max_pct": _round_stat(max(in_peak), 2),
                        }
                if dev_summary:
                    other_resources["disk_io"] = dev_summary
            else:
                pts = _extract_scalar_series(aux_res, loaded_aux.observations, p_start, p_end + 1e-6)
                if pts:
                    aux_vals = [v for _, v in pts]
                    other_resources[aux_res] = {
                        "avg_pct": _round_stat(_mean(aux_vals), 2),
                        "max_pct": _round_stat(max(aux_vals), 2),
                    }

        top_procs = (
            _summarize_processes_for_interval(
                proc_loaded.observations,
                p_start,
                p_end,
                resource,
                proc_step,
            )
            if proc_loaded.exists and proc_loaded.observations
            else []
        )
        if proc_loaded.exists and not top_procs:
            missing_proc_on_peak = True

        row: dict[str, JsonValue] = {
            "resource": resource,
            "start": _fmt_utc(p_start),
            "end": _fmt_utc(p_end),
            "avg_pct": _round_stat(_mean(vals), 2),
            "max_pct": _round_stat(max(vals), 2),
            "sample_count": len(vals),
            "other_resources": other_resources,
            "top_processes": top_procs,
        }
        if device is not None:
            row["device"] = device
        rows.append(row)

    if missing_proc_on_peak:
        warnings.append(
            "За часть пиковых интервалов отсутствуют сопоставимые замеры процессов (process)."
        )

    return _attach_history_meta(
        "host.load_peaks",
        arguments,
        Observation(
            data=rows,
            period=window,
            warnings=_dedup_warnings(warnings),
            truncated=False,
        ),
        safe_coverage_bounds_from_evaluations((cov,)),
    )


# ---------------------------------------------------------------------------
# 2. host.load_profile
# ---------------------------------------------------------------------------


def _build_profile_summary_row(
    *,
    resource: str,
    step: str,
    grouping_tz: str,
    expected_buckets: Sequence[str],
    values_by_bucket: Mapping[str, list[float]],
    device: str | None = None,
) -> dict[str, JsonValue]:
    groups: list[JsonValue] = []
    non_empty_avgs: list[tuple[float, str]] = []
    total_samples = 0

    for bucket in expected_buckets:
        vals = values_by_bucket.get(bucket, [])
        if vals:
            avg_v = _round_stat(_mean(vals), 4)
            p95_v = _round_stat(_p95_linear(vals), 4)
            max_v = _round_stat(max(vals), 4)
            total_samples += len(vals)
            non_empty_avgs.append((avg_v, bucket))
            groups.append(
                {
                    "bucket": bucket,
                    "sample_count": len(vals),
                    "avg_pct": avg_v,
                    "p95_pct": p95_v,
                    "max_pct": max_v,
                }
            )
        else:
            # Empty group stays strictly without fabricated estimates (H-P5-T08)
            groups.append(
                {
                    "bucket": bucket,
                    "sample_count": 0,
                    "avg_pct": None,
                    "p95_pct": None,
                    "max_pct": None,
                }
            )

    ranked = sorted(non_empty_avgs, key=lambda pair: (pair[0], pair[1]))
    n_nonempty = len(ranked)
    k = min(3, max(1, n_nonempty // 2)) if n_nonempty >= 2 else n_nonempty
    quiet_windows: list[JsonValue] = [
        {"bucket": b, "avg_pct": a} for a, b in ranked[:k]
    ]
    busy_windows: list[JsonValue] = [
        {"bucket": b, "avg_pct": a} for a, b in sorted(ranked[-k:], key=lambda pair: (-pair[0], pair[1]))
    ] if k > 0 else []

    row: dict[str, JsonValue] = {
        "resource": resource,
        "unit": "%",
        "step": step,
        "grouping_tz": grouping_tz,
        "groups": groups,
        "quiet_windows": quiet_windows,
        "busy_windows": busy_windows,
        "sample_count": total_samples,
    }
    if device is not None:
        row["device"] = device
    return row


async def host_load_profile(
    arguments: Arguments,
    reader: HostReader,
    context: HostRuntimeContext | None = None,
    timeout_s: float = 30.0,
) -> HandleResult:
    if not isinstance(arguments, LoadProfileArgs):
        raise TypeError(f"Для host.load_profile ожидается LoadProfileArgs, получено {type(arguments).__name__}.")
    pre_err = validate_handle_arguments("host.load_profile", arguments)
    if pre_err is not None:
        return _attach_validation_meta("host.load_profile", arguments, pre_err)

    ctx = _ctx_or_default(context)
    window = arguments.window
    w_start = window.start_utc.timestamp()
    w_end = window.end_utc.timestamp()
    resource = arguments.resource
    step = arguments.step
    primary_src = _resource_to_src(resource)
    step_s = float(ctx.expected_step_for(primary_src, 300))
    max_step_s = step_s * 1.5

    dir_cache: dict[str, list[DirEntry]] = {}
    async with reader.open_session(timeout_s) as session:
        loaded = await load_source_observations(
            session,
            primary_src,
            ctx,
            required=(resource != "gpu"),
            dir_cache=dir_cache,
            window_start_ts=w_start,
            window_end_ts=w_end,
            safety_margin_s=max(step_s * 2.0, _MIN_PERIODIC_SAFETY_MARGIN_S),
        )

        if not loaded.exists:
            if loaded.permission_denied:
                return _attach_history_meta(
                    "host.load_profile",
                    arguments,
                    infra_error(
                        subcode="permission-denied",
                        comment=f"Нет прав на чтение источника {primary_src}.",
                        example="Проверьте права учётки на чтение каталога и файлов логов.",
                    ),
                    SafeCoverageBounds(coverage_status="no_data"),
                )
            return _attach_history_meta(
                "host.load_profile",
                arguments,
                no_data(window, earliest=None),
                SafeCoverageBounds(coverage_status="no_data"),
            )

        warnings: list[str] = list(loaded.read_warnings)
        warnings.extend(loaded.issue_warnings_for_window(w_start, w_end))

        cov = evaluate_periodic_coverage(
            loaded.observations,
            w_start,
            w_end,
            expected_step_s=step_s,
            src=primary_src,
        )
        if not cov.full_coverage:
            warnings.extend(cov.warnings)

        group_tz, grouping_tz_label = _resolve_grouping_tz(window)
        expected_buckets = _expected_profile_buckets(window, step, group_tz)
        rows: list[dict[str, JsonValue]] = []

        if resource == "disk_io":
            dev_series, dio_warns = _extract_diskio_device_series(
                loaded.observations,
                w_start,
                w_end,
                max_step_s=max_step_s,
            )
            warnings.extend(dio_warns)
            if not dev_series:
                if not loaded.all_files_read:
                    loaded = await load_source_observations(
                        session,
                        primary_src,
                        ctx,
                        required=(resource != "gpu"),
                        dir_cache=dir_cache,
                    )
                return _attach_history_meta(
                    "host.load_profile",
                    arguments,
                    no_data(window, earliest=loaded.earliest_dt()),
                    SafeCoverageBounds(coverage_status="no_data"),
                )
            for dev, pairs in sorted(dev_series.items()):
                buckets: dict[str, list[float]] = defaultdict(list)
                for t_start, _t_end, pct in pairs:
                    local_dt = datetime.fromtimestamp(t_start, tz=UTC).astimezone(group_tz)
                    bkey = f"{local_dt.hour:02d}" if step == "hour" else local_dt.date().isoformat()
                    buckets[bkey].append(pct)
                rows.append(
                    _build_profile_summary_row(
                        resource="disk_io",
                        step=step,
                        grouping_tz=grouping_tz_label,
                        expected_buckets=expected_buckets,
                        values_by_bucket=buckets,
                        device=dev,
                    )
                )
        else:
            pts = _extract_scalar_series(resource, loaded.observations, w_start, w_end)
            if not pts:
                if not loaded.all_files_read:
                    loaded = await load_source_observations(
                        session,
                        primary_src,
                        ctx,
                        required=(resource != "gpu"),
                        dir_cache=dir_cache,
                    )
                return _attach_history_meta(
                    "host.load_profile",
                    arguments,
                    no_data(window, earliest=loaded.earliest_dt()),
                    SafeCoverageBounds(coverage_status="no_data"),
                )
            buckets = defaultdict(list)
            for ts, pct in pts:
                local_dt = datetime.fromtimestamp(ts, tz=UTC).astimezone(group_tz)
                bkey = f"{local_dt.hour:02d}" if step == "hour" else local_dt.date().isoformat()
                buckets[bkey].append(pct)
            rows.append(
                _build_profile_summary_row(
                    resource=resource,
                    step=step,
                    grouping_tz=grouping_tz_label,
                    expected_buckets=expected_buckets,
                    values_by_bucket=buckets,
                )
            )

    if not cov.full_coverage or loaded.issues_in_window(w_start, w_end):
        warnings.append(
            f"Сравнение интервалов профиля {resource} ограничено пропусками или ошибками разбора в окне."
        )

    return _attach_history_meta(
        "host.load_profile",
        arguments,
        Observation(
            data=rows,
            period=window,
            warnings=_dedup_warnings(warnings),
            truncated=False,
        ),
        safe_coverage_bounds_from_evaluations((cov,)),
    )


# ---------------------------------------------------------------------------
# 3. host.volumes_usage
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class _VolumePoint:
    ts: float
    total: int
    used: int
    free: int
    used_pct: float
    fstype: str


async def host_volumes_usage(
    arguments: Arguments,
    reader: HostReader,
    context: HostRuntimeContext | None = None,
    timeout_s: float = 30.0,
) -> HandleResult:
    if not isinstance(arguments, VolumesUsageArgs):
        raise TypeError(f"Для host.volumes_usage ожидается VolumesUsageArgs, получено {type(arguments).__name__}.")
    pre_err = validate_handle_arguments("host.volumes_usage", arguments)
    if pre_err is not None:
        return _attach_validation_meta("host.volumes_usage", arguments, pre_err)

    ctx = _ctx_or_default(context)
    window = arguments.window
    w_start = window.start_utc.timestamp()
    w_end = window.end_utc.timestamp()
    step_s = float(ctx.expected_step_for("volumes", 3600))
    max_step_s = step_s * 1.5

    async with reader.open_session(timeout_s) as session:
        loaded = await load_source_observations(session, "volumes", ctx, required=True)

    warnings: list[str] = list(loaded.read_warnings)
    window_issues = loaded.issues_in_window(w_start, w_end)
    warnings.extend(item.format_warning() for item in window_issues)
    has_unsupported_in_window = any(item.issue.kind == "unsupported_version" for item in window_issues)

    by_volume: dict[tuple[str, str], dict[float, _VolumePoint]] = defaultdict(dict)
    for obs in loaded.observations:
        if not obs.is_domain:
            continue
        ts = obs.effective_ts
        if not (w_start <= ts < w_end):
            continue
        total = obs.fields.get("total")
        used = obs.fields.get("used")
        free = obs.fields.get("free")
        if not (_is_finite_number(total) and _is_finite_number(used) and _is_finite_number(free)):
            continue
        if float(total) <= 0 or float(used) < 0 or float(free) < 0:
            continue
        mountpoint = obs.tags.get("path") or obs.tags.get("mountpoint") or str(obs.fields.get("path") or "")
        if not mountpoint:
            continue
        device = obs.tags.get("device") or ""
        fstype = obs.tags.get("fstype") or ""
        raw_pct = obs.fields.get("used_percent")
        used_pct = float(raw_pct) if _is_finite_number(raw_pct) else (100.0 * float(used) / float(total))
        by_volume[(mountpoint, device)][ts] = _VolumePoint(
            ts=ts,
            total=int(total),
            used=int(used),
            free=int(free),
            used_pct=used_pct,
            fstype=fstype,
        )

    if not by_volume:
        return _attach_history_meta(
            "host.volumes_usage",
            arguments,
            no_data(window, earliest=loaded.earliest_dt()),
            SafeCoverageBounds(coverage_status="no_data"),
        )

    cov = evaluate_periodic_coverage(
        loaded.observations,
        w_start,
        w_end,
        expected_step_s=step_s,
        src="volumes",
    )
    if not cov.full_coverage:
        warnings.extend(cov.warnings)

    n_full_steps = int((w_end - w_start) // step_s)
    rows: list[dict[str, JsonValue]] = []

    for (mountpoint, device), pts_map in by_volume.items():
        snaps = [pts_map[ts] for ts in sorted(pts_map)]
        first = snaps[0]
        last = snaps[-1]
        horizon_days = (last.ts - first.ts) / _SECONDS_PER_DAY if len(snaps) >= 2 else 0.0

        capacity_constant = len({s.total for s in snaps}) == 1
        growth_bytes_per_day: float | None = None
        if len(snaps) >= 2 and last.ts > first.ts and capacity_constant:
            growth_bytes_per_day = (last.used - first.used) / horizon_days

        forecast_days: float | None = None
        forecast_full_at: str | None = None
        forecast_reason: str | None = None

        if len(snaps) < 2 or last.ts <= first.ts:
            forecast_reason = (
                "Недостаточно снимков для расчёта роста и прогноза "
                "(требуется не менее двух снимков с разным временем)."
            )
        elif not capacity_constant:
            forecast_reason = (
                "Ёмкость тома изменялась в пределах окна; прогноз по несопоставимым снимкам не строится."
            )
        elif (first.ts - w_start) > step_s or (w_end - last.ts) > step_s:
            forecast_reason = (
                "Первая или последняя точка ряда отстоит от границ окна более чем на один шаг сбора; "
                "покрытие окна неполное."
            )
        elif has_unsupported_in_window or any(
            (snaps[i].ts - snaps[i - 1].ts) > max_step_s for i in range(1, len(snaps))
        ) or (n_full_steps >= 2 and len(snaps) < n_full_steps):
            forecast_reason = (
                "В ряде наблюдений тома имеются разрывы или пропущенные шаги сбора; прогноз не строится."
            )
        elif growth_bytes_per_day is None or growth_bytes_per_day <= 0:
            forecast_reason = "За наблюдаемый период положительный рост занятого места отсутствует."
        else:
            raw_days = last.free / growth_bytes_per_day
            forecast_days = _round_stat(raw_days, 2)
            forecast_full_at = _fmt_utc(last.ts + raw_days * _SECONDS_PER_DAY)

        row: dict[str, JsonValue] = {
            "mountpoint": mountpoint,
            "device": device,
            "fstype": last.fstype,
            "capacity_bytes": last.total,
            "used_bytes": last.used,
            "free_bytes": last.free,
            "used_pct": _round_stat(last.used_pct, 2),
            "latest_snapshot_at": _fmt_utc(last.ts),
            "observed_from": _fmt_utc(first.ts),
            "observed_to": _fmt_utc(last.ts),
            "snapshot_count": len(snaps),
            "observation_horizon_days": _round_stat(horizon_days, 4),
            "growth_bytes_per_day": (
                _round_stat(growth_bytes_per_day, 2) if growth_bytes_per_day is not None else None
            ),
            "forecast_days": forecast_days,
            "forecast_full_at": forecast_full_at,
            "forecast_unavailable_reason": forecast_reason,
        }
        rows.append(row)

    rows.sort(key=lambda r: (-_json_float(r["used_pct"]), str(r["mountpoint"])))

    return _attach_history_meta(
        "host.volumes_usage",
        arguments,
        Observation(
            data=rows,
            period=window,
            warnings=_dedup_warnings(warnings),
            truncated=False,
        ),
        safe_coverage_bounds_from_evaluations((cov,)),
    )


# ---------------------------------------------------------------------------
# 4. host.dir_sizes
# ---------------------------------------------------------------------------


async def host_dir_sizes(
    arguments: Arguments,
    reader: HostReader,
    context: HostRuntimeContext | None = None,
    timeout_s: float = 30.0,
) -> HandleResult:
    _ = arguments
    ctx = _ctx_or_default(context)

    async with reader.open_session(timeout_s) as session:
        loaded = await load_source_observations(session, "dirs", ctx, required=True)

    warnings: list[str] = list(loaded.read_warnings)
    warnings.extend(loaded.all_issue_warnings())

    valid_entries: list[tuple[float, str, ParsedObservation, int]] = []
    for obs in loaded.observations:
        if not obs.is_domain:
            continue
        dir_path = obs.tags.get("dir") or obs.tags.get("path") or str(obs.fields.get("path") or "")
        if not dir_path:
            continue
        raw_size = obs.fields.get("size_bytes", obs.fields.get("size", obs.fields.get("logical_bytes")))
        if not _is_finite_number(raw_size) or float(raw_size) < 0:
            continue
        valid_entries.append((obs.effective_ts, dir_path, obs, int(raw_size)))

    if not valid_entries:
        return _attach_history_meta(
            "host.dir_sizes",
            arguments,
            infra_error(
                subcode="source-missing",
                comment="В источнике dirs отсутствуют пригодные датированные снимки размеров каталогов.",
                example="Проверьте наличие актуального снимка размеров каталогов на сервере.",
            ),
            SafeCoverageBounds(coverage_status="no_data"),
        )

    latest_ts = max(item[0] for item in valid_entries)
    # Keep entries belonging to the latest snapshot batch (within 60 s of latest_ts), latest per path
    latest_by_path: dict[str, tuple[float, ParsedObservation, int]] = {}
    for ts, dir_path, obs, size_bytes in valid_entries:
        if latest_ts - ts <= 60.0:
            prev = latest_by_path.get(dir_path)
            if prev is None or ts >= prev[0]:
                latest_by_path[dir_path] = (ts, obs, size_bytes)

    rows: list[dict[str, JsonValue]] = []
    for dir_path, (ts, obs, size_bytes) in latest_by_path.items():
        incomplete = bool(obs.fields.get("incomplete"))
        inacc_count_raw = obs.fields.get("inaccessible_count")
        inacc_count = int(inacc_count_raw) if _is_finite_number(inacc_count_raw) else 0
        if inacc_count > 0:
            incomplete = True

        inacc_paths: list[JsonValue] = []
        raw_inacc = obs.fields.get("inaccessible_paths")
        if isinstance(raw_inacc, str) and raw_inacc.strip():
            try:
                parsed_inacc = json.loads(raw_inacc)
                if isinstance(parsed_inacc, list):
                    inacc_paths = [str(p) for p in parsed_inacc]
            except json.JSONDecodeError:
                pass
        elif isinstance(raw_inacc, list):
            inacc_paths = [str(p) for p in raw_inacc]

        if incomplete:
            warnings.append(
                f"Снимок каталога {dir_path} неполон: недоступно объектов — {inacc_count or len(inacc_paths)}."
            )

        row: dict[str, JsonValue] = {
            "path": dir_path,
            "size_bytes": size_bytes,
            "snapshot_at": _fmt_utc(ts),
            "incomplete": incomplete,
        }
        if _is_finite_number(obs.fields.get("count")):
            row["file_count"] = int(obs.fields["count"])
        if inacc_paths:
            row["inaccessible_paths"] = inacc_paths
        rows.append(row)

    rows.sort(key=lambda r: (-_json_int(r["size_bytes"]), str(r["path"])))
    obs_at = _fmt_utc(latest_ts)
    incomplete_count = sum(1 for r in rows if r.get("incomplete") is True)
    has_snap_issues = (
        bool(loaded.read_warnings)
        or bool(loaded.all_issue_warnings())
        or incomplete_count > 0
    )
    snap_bounds = safe_snapshot_coverage_bounds(
        observed_at=obs_at,
        has_issues=has_snap_issues,
        gaps_count=incomplete_count,
        segments_count=len(rows),
        streams_total=len(rows),
        streams_ok=len(rows),
    )

    return _attach_history_meta(
        "host.dir_sizes",
        arguments,
        Observation(
            data=rows,
            observed_at=obs_at,
            warnings=_dedup_warnings(warnings),
            truncated=False,
        ),
        snap_bounds,
    )


# ---------------------------------------------------------------------------
# 5. host.process_top
# ---------------------------------------------------------------------------


def _extract_proc_gpu_pct(obs: ParsedObservation) -> float | None:
    for key in ("gpu_usage", "gpu_pct", "utilization_gpu", "gpu_busy_percent"):
        val = obs.fields.get(key)
        if _is_finite_number(val) and 0.0 <= float(val) <= 100.0:
            return float(val)
    return None


async def host_process_top(
    arguments: Arguments,
    reader: HostReader,
    context: HostRuntimeContext | None = None,
    timeout_s: float = 30.0,
) -> HandleResult:
    if not isinstance(arguments, ProcessTopArgs):
        raise TypeError(f"Для host.process_top ожидается ProcessTopArgs, получено {type(arguments).__name__}.")
    pre_err = validate_handle_arguments("host.process_top", arguments)
    if pre_err is not None:
        return _attach_validation_meta("host.process_top", arguments, pre_err)

    ctx = _ctx_or_default(context)
    window = arguments.window
    w_start = window.start_utc.timestamp()
    w_end = window.end_utc.timestamp()
    resource = arguments.resource
    step_s = float(ctx.expected_step_for("process", 300))
    max_step_s = step_s * 1.5

    dir_cache: dict[str, list[DirEntry]] = {}
    async with reader.open_session(timeout_s) as session:
        loaded = await load_source_observations(
            session,
            "process",
            ctx,
            required=(resource != "gpu"),
            dir_cache=dir_cache,
            window_start_ts=w_start,
            window_end_ts=w_end,
            safety_margin_s=max(step_s * 2.0, _MIN_PERIODIC_SAFETY_MARGIN_S),
        )

        if not loaded.exists:
            if loaded.permission_denied:
                return _attach_history_meta(
                    "host.process_top",
                    arguments,
                    infra_error(
                        subcode="permission-denied",
                        comment="Нет прав на чтение источника процессов (process).",
                        example="Проверьте права учётки на чтение каталога и файлов логов.",
                    ),
                    SafeCoverageBounds(coverage_status="no_data"),
                )
            return _attach_history_meta(
                "host.process_top",
                arguments,
                no_data(window, earliest=None),
                SafeCoverageBounds(coverage_status="no_data"),
            )

        warnings: list[str] = list(loaded.read_warnings)
        warnings.extend(loaded.issue_warnings_for_window(w_start, w_end))

        cov = evaluate_periodic_coverage(
            loaded.observations,
            w_start,
            w_end,
            expected_step_s=step_s,
            src="process",
        )
        if not cov.full_coverage:
            warnings.extend(cov.warnings)

        # Group strictly by process instance identity (pid, created_at)
        instances: dict[tuple[int, int | str | None], list[ParsedObservation]] = defaultdict(list)
        earliest_gpu_proc_ts: float | None = None

        for obs in loaded.observations:
            if not obs.is_domain:
                continue
            if (
                resource == "gpu"
                and _extract_proc_gpu_pct(obs) is not None
                and (earliest_gpu_proc_ts is None or obs.effective_ts < earliest_gpu_proc_ts)
            ):
                earliest_gpu_proc_ts = obs.effective_ts
            if not (w_start <= obs.effective_ts < w_end):
                continue
            raw_pid = obs.fields.get("pid")
            if _is_strict_int(raw_pid):
                pid = raw_pid
            elif _is_non_empty_str(obs.tags.get("pid")) and str(obs.tags.get("pid")).isdigit():
                pid = int(obs.tags["pid"])
            else:
                continue
            raw_created = obs.fields.get("created_at")
            created_key: int | str | None = (
                int(raw_created)
                if _is_strict_int(raw_created)
                else (str(raw_created) if _is_non_empty_str(raw_created) else None)
            )
            instances[(pid, created_key)].append(obs)

        if not instances:
            if not loaded.all_files_read:
                full_loaded = await load_source_observations(
                    session,
                    "process",
                    ctx,
                    required=(resource != "gpu"),
                    dir_cache=dir_cache,
                )
                if resource == "gpu":
                    gpu_ts = [
                        o.effective_ts
                        for o in full_loaded.observations
                        if o.is_domain and _extract_proc_gpu_pct(o) is not None
                    ]
                    earliest_gpu_proc_ts = min(gpu_ts) if gpu_ts else None
                else:
                    loaded = full_loaded
            earliest = _ts_to_dt(earliest_gpu_proc_ts) if resource == "gpu" and earliest_gpu_proc_ts else (
                None if resource == "gpu" else loaded.earliest_dt()
            )
            return _attach_history_meta(
                "host.process_top",
                arguments,
                no_data(window, earliest=earliest),
                SafeCoverageBounds(coverage_status="no_data"),
            )

        rows: list[tuple[bool, float, dict[str, JsonValue]]] = []
        unknown_io_instances: list[str] = []

        for (pid, created_key), items in instances.items():
            items.sort(key=lambda o: o.effective_ts)
            # Deduplicate identical timestamps within same instance keeping last
            dedup_items: dict[float, ParsedObservation] = {o.effective_ts: o for o in items}
            ordered = [dedup_items[t] for t in sorted(dedup_items)]
            pname = (
                ordered[-1].tags.get("process_name")
                or str(ordered[-1].fields.get("process_name") or ordered[-1].fields.get("comm") or f"pid-{pid}")
            )
            obs_from = _fmt_utc(ordered[0].effective_ts)
            obs_to = _fmt_utc(ordered[-1].effective_ts)

            if resource == "cpu":
                vals = [float(o.fields["cpu_usage"]) for o in ordered if _is_finite_number(o.fields.get("cpu_usage"))]
                if not vals:
                    continue
                avg_v = _round_stat(_mean(vals), 2)
                max_v = _round_stat(max(vals), 2)
                row: dict[str, JsonValue] = {
                    "pid": pid,
                    "created_at": created_key,
                    "process_name": pname,
                    "resource": "cpu",
                    "unit": "%",
                    "value": avg_v,
                    "avg_cpu_pct": avg_v,
                    "max_cpu_pct": max_v,
                    "observed_from": obs_from,
                    "observed_to": obs_to,
                    "sample_count": len(vals),
                }
                rows.append((True, avg_v, row))

            elif resource == "mem":
                vals = [float(o.fields["memory_rss"]) for o in ordered if _is_finite_number(o.fields.get("memory_rss"))]
                if not vals:
                    continue
                avg_rss = round(_mean(vals))
                max_rss = round(max(vals))
                row = {
                    "pid": pid,
                    "created_at": created_key,
                    "process_name": pname,
                    "resource": "mem",
                    "unit": "bytes",
                    "value": avg_rss,
                    "avg_rss_bytes": avg_rss,
                    "max_rss_bytes": max_rss,
                    "observed_from": obs_from,
                    "observed_to": obs_to,
                    "sample_count": len(vals),
                }
                rows.append((True, float(avg_rss), row))

            elif resource == "gpu":
                vals = [v for o in ordered if (v := _extract_proc_gpu_pct(o)) is not None]
                if not vals:
                    continue
                avg_gpu = _round_stat(_mean(vals), 2)
                max_gpu = _round_stat(max(vals), 2)
                row = {
                    "pid": pid,
                    "created_at": created_key,
                    "process_name": pname,
                    "resource": "gpu",
                    "unit": "%",
                    "value": avg_gpu,
                    "avg_gpu_pct": avg_gpu,
                    "max_gpu_pct": max_gpu,
                    "observed_from": obs_from,
                    "observed_to": obs_to,
                    "sample_count": len(vals),
                }
                rows.append((True, avg_gpu, row))

            elif resource == "disk_io":
                pts = [
                    (o.effective_ts, float(o.fields["disk_read_bytes"]), float(o.fields["disk_write_bytes"]))
                    for o in ordered
                    if _is_finite_number(o.fields.get("disk_read_bytes"))
                    and _is_finite_number(o.fields.get("disk_write_bytes"))
                ]
                if not pts:
                    continue
                total_delta = 0.0
                total_dt = 0.0
                segments: list[tuple[float, float]] = []
                for (t1, r1, w1), (t2, r2, w2) in itertools.pairwise(pts):
                    dt = t2 - t1
                    if dt <= 0 or dt > max_step_s:
                        continue
                    if r2 < r1 or w2 < w1:
                        continue
                    total_delta += (r2 - r1) + (w2 - w1)
                    total_dt += dt
                    if segments and segments[-1][1] == t1:
                        segments[-1] = (segments[-1][0], t2)
                    else:
                        segments.append((t1, t2))

                cov_ivs = [CoverageInterval(s, e) for s, e in segments]
                if total_dt > 0:
                    bps = _round_stat(total_delta / total_dt, 2)
                    row = {
                        "pid": pid,
                        "created_at": created_key,
                        "process_name": pname,
                        "resource": "disk_io",
                        "unit": "bytes/s",
                        "value": bps,
                        "bytes_per_sec": bps,
                        "observed_from": obs_from,
                        "observed_to": obs_to,
                        "covered_intervals": _format_interval_list(cov_ivs),
                        "sample_count": len(pts),
                    }
                    rows.append((True, bps, row))
                else:
                    unknown_io_instances.append(f"{pname}(pid={pid})")
                    row = {
                        "pid": pid,
                        "created_at": created_key,
                        "process_name": pname,
                        "resource": "disk_io",
                        "unit": "bytes/s",
                        "value": None,
                        "bytes_per_sec": None,
                        "observed_from": obs_from,
                        "observed_to": obs_to,
                        "covered_intervals": [],
                        "sample_count": len(pts),
                    }
                    rows.append((False, -1.0, row))

        if not rows:
            if not loaded.all_files_read:
                full_loaded = await load_source_observations(
                    session,
                    "process",
                    ctx,
                    required=(resource != "gpu"),
                    dir_cache=dir_cache,
                )
                if resource == "gpu":
                    gpu_ts = [
                        o.effective_ts
                        for o in full_loaded.observations
                        if o.is_domain and _extract_proc_gpu_pct(o) is not None
                    ]
                    earliest_gpu_proc_ts = min(gpu_ts) if gpu_ts else None
                else:
                    loaded = full_loaded
            if resource == "gpu":
                earliest_gpu = _ts_to_dt(earliest_gpu_proc_ts) if earliest_gpu_proc_ts is not None else None
                return _attach_history_meta(
                    "host.process_top",
                    arguments,
                    no_data(window, earliest=earliest_gpu),
                    SafeCoverageBounds(coverage_status="no_data"),
                )
            return _attach_history_meta(
                "host.process_top",
                arguments,
                no_data(window, earliest=loaded.earliest_dt()),
                SafeCoverageBounds(coverage_status="no_data"),
            )

    if unknown_io_instances:
        sample_names = ", ".join(unknown_io_instances[:5])
        warnings.append(
            f"Для экземпляров процесса с единственным замером или без пригодных пар ({sample_names}) "
            "скорость disk_io не определена."
        )

    # Known numeric values descending first, then unknown-speed rows
    rows.sort(key=lambda item: (0 if item[0] else 1, -item[1], str(item[2]["process_name"]), _json_int(item[2]["pid"])))

    return _attach_history_meta(
        "host.process_top",
        arguments,
        Observation(
            data=[item[2] for item in rows],
            period=window,
            warnings=_dedup_warnings(warnings),
            truncated=False,
        ),
        safe_coverage_bounds_from_evaluations((cov,)),
    )


# ---------------------------------------------------------------------------
# 6. host.service_events
# ---------------------------------------------------------------------------


def _is_confirmed_service_restart(obs: ParsedObservation, transition: str) -> bool:
    if obs.fields.get("restart") is True:
        return True
    low = transition.lower()
    if low in {"restart", "restarting", "restarted"}:
        return True
    msg = str(obs.fields.get("message") or "")
    return "Scheduled restart job" in msg or "Restarting " in msg


async def host_service_events(
    arguments: Arguments,
    reader: HostReader,
    context: HostRuntimeContext | None = None,
    timeout_s: float = 30.0,
) -> HandleResult:
    if not isinstance(arguments, Window24hArgs):
        raise TypeError(f"Для host.service_events ожидается Window24hArgs, получено {type(arguments).__name__}.")
    pre_err = validate_handle_arguments("host.service_events", arguments)
    if pre_err is not None:
        return _attach_validation_meta("host.service_events", arguments, pre_err)

    ctx = _ctx_or_default(context)
    window = arguments.window
    w_start = window.start_utc.timestamp()
    w_end = window.end_utc.timestamp()

    async with reader.open_session(timeout_s) as session:
        loaded = await load_source_observations(
            session,
            "services",
            ctx,
            required=True,
            window_start_ts=w_start,
            window_end_ts=w_end,
            safety_margin_s=_DEFAULT_EVENT_SAFETY_MARGIN_S,
        )

    window_issues = loaded.issues_in_window(w_start, w_end)
    cov = evaluate_event_coverage(
        loaded.observations,
        w_start,
        w_end,
        src="services",
        parse_issues=[i.issue for i in window_issues],
    )

    if not cov.covered_intervals and not cov.domain_events:
        return _attach_history_meta(
            "host.service_events",
            arguments,
            no_data(window, earliest=loaded.earliest_dt()),
            safe_coverage_bounds_from_evaluations((cov,), empty_status="no_data"),
        )

    warnings: list[str] = list(loaded.read_warnings)
    warnings.extend(item.format_warning() for item in window_issues)
    warnings.extend(_detect_uncertain_cross_file_repeats(loaded, w_start, w_end))
    if not cov.full_coverage:
        if cov.covered_intervals:
            warnings.append(
                f"Источник services: фактически покрытые участки окна — {_format_intervals_text(cov.covered_intervals)}."
            )
        warnings.extend(w for w in cov.warnings if not w.startswith("Строка "))

    by_service: dict[str, list[ParsedObservation]] = defaultdict(list)
    for ev in cov.domain_events:
        svc = str(ev.fields.get("unit") or ev.tags.get("unit") or ev.fields.get("service") or "unknown")
        by_service[svc].append(ev)

    rows: list[dict[str, JsonValue]] = []
    for svc in sorted(by_service):
        evs = sorted(by_service[svc], key=lambda e: e.effective_ts)
        restarts = 0
        ev_items: list[JsonValue] = []
        for ev in evs:
            transition = str(
                ev.fields.get("transition") or ev.tags.get("transition") or ev.fields.get("state") or "unknown"
            )
            if _is_confirmed_service_restart(ev, transition):
                restarts += 1
            entry: dict[str, JsonValue] = {
                "event_ts": _fmt_utc(ev.effective_ts),
                "transition": transition,
            }
            msg = ev.fields.get("message")
            if _is_non_empty_str(msg):
                entry["message"] = msg
            ev_items.append(entry)
        rows.append(
            {
                "service": svc,
                "restart_count": restarts,
                "event_count": len(ev_items),
                "events": ev_items,
            }
        )

    return _attach_history_meta(
        "host.service_events",
        arguments,
        Observation(
            data=rows,
            period=window,
            warnings=_dedup_warnings(warnings),
            truncated=False,
        ),
        safe_coverage_bounds_from_evaluations((cov,)),
    )


# ---------------------------------------------------------------------------
# 7. host.auth_events
# ---------------------------------------------------------------------------

_AUTH_SUCCESS_VALUES: frozenset[str] = frozenset({"success", "accepted", "ok", "succeeded"})
_AUTH_FAILED_VALUES: frozenset[str] = frozenset({"failed", "failure", "fail", "denied", "rejected", "invalid"})


def _normalize_auth_outcome(obs: ParsedObservation) -> str | None:
    """Extract and normalize auth outcome from canonical fields/tags into ``'success'`` or ``'failed'``."""
    for raw in (
        obs.fields.get("result"),
        obs.fields.get("outcome"),
        obs.tags.get("result"),
        obs.tags.get("outcome"),
    ):
        if not isinstance(raw, str):
            continue
        norm = raw.strip().lower()
        if norm in _AUTH_SUCCESS_VALUES:
            return "success"
        if norm in _AUTH_FAILED_VALUES:
            return "failed"
    return None


async def host_auth_events(
    arguments: Arguments,
    reader: HostReader,
    context: HostRuntimeContext | None = None,
    timeout_s: float = 30.0,
) -> HandleResult:
    if not isinstance(arguments, AuthEventsArgs):
        raise TypeError(f"Для host.auth_events ожидается AuthEventsArgs, получено {type(arguments).__name__}.")
    pre_err = validate_handle_arguments("host.auth_events", arguments)
    if pre_err is not None:
        return _attach_validation_meta("host.auth_events", arguments, pre_err)

    ctx = _ctx_or_default(context)
    window = arguments.window
    w_start = window.start_utc.timestamp()
    w_end = window.end_utc.timestamp()
    result_filter = arguments.result

    async with reader.open_session(timeout_s) as session:
        loaded = await load_source_observations(
            session,
            "auth",
            ctx,
            required=True,
            window_start_ts=w_start,
            window_end_ts=w_end,
            safety_margin_s=_DEFAULT_EVENT_SAFETY_MARGIN_S,
        )

    window_issues = loaded.issues_in_window(w_start, w_end)
    cov = evaluate_event_coverage(
        loaded.observations,
        w_start,
        w_end,
        src="auth",
        parse_issues=[i.issue for i in window_issues],
    )

    if not cov.covered_intervals and not cov.domain_events:
        return _attach_history_meta(
            "host.auth_events",
            arguments,
            no_data(window, earliest=loaded.earliest_dt()),
            safe_coverage_bounds_from_evaluations((cov,), empty_status="no_data"),
        )

    warnings: list[str] = list(loaded.read_warnings)
    warnings.extend(item.format_warning() for item in window_issues)
    warnings.extend(_detect_uncertain_cross_file_repeats(loaded, w_start, w_end))
    if not cov.full_coverage:
        if cov.covered_intervals:
            warnings.append(
                f"Источник auth: фактически покрытые участки окна — {_format_intervals_text(cov.covered_intervals)}."
            )
        warnings.extend(w for w in cov.warnings if not w.startswith("Строка "))

    success_rows: list[dict[str, JsonValue]] = []
    failed_buckets: dict[tuple[str, str], list[float]] = defaultdict(list)

    for ev in cov.domain_events:
        outcome = _normalize_auth_outcome(ev)
        if outcome is None:
            continue
        if result_filter != "all" and outcome != result_filter:
            continue
        user = str(ev.fields.get("user") or ev.tags.get("user") or "unknown")
        remote_ip = str(
            ev.fields.get("remote_ip")
            or ev.fields.get("remote_addr")
            or ev.tags.get("remote_ip")
            or "unknown"
        )
        method = str(ev.fields.get("method") or ev.tags.get("method") or "unknown")

        if outcome == "success":
            success_rows.append(
                {
                    "outcome": "success",
                    "event_ts": _fmt_utc(ev.effective_ts),
                    "user": user,
                    "remote_ip": remote_ip,
                    "method": method,
                }
            )
        else:
            failed_buckets[(remote_ip, user)].append(ev.effective_ts)

    failed_rows: list[dict[str, JsonValue]] = []
    for (remote_ip, user), times in failed_buckets.items():
        times.sort()
        failed_rows.append(
            {
                "outcome": "failed",
                "remote_ip": remote_ip,
                "user": user,
                "count": len(times),
                "first": _fmt_utc(times[0]),
                "last": _fmt_utc(times[-1]),
            }
        )
    failed_rows.sort(key=lambda r: (-_json_int(r["count"]), str(r["remote_ip"]), str(r["user"])))

    rows = success_rows + failed_rows
    return _attach_history_meta(
        "host.auth_events",
        arguments,
        Observation(
            data=rows,
            period=window,
            warnings=_dedup_warnings(warnings),
            truncated=False,
        ),
        safe_coverage_bounds_from_evaluations((cov,)),
    )


# ---------------------------------------------------------------------------
# 8. host.sched_jobs (dual HD-009 jobs snapshot + job_runs event coverage)
# ---------------------------------------------------------------------------


def _extract_latest_schedule_snapshot(
    observations: Sequence[ParsedObservation],
) -> tuple[float | None, list[dict[str, JsonValue]]]:
    """Parse latest ``jobs`` snapshot supporting BOTH batch ``jobs_json`` and per-row ``history_gen``."""
    domain = [o for o in observations if o.is_domain]
    if not domain:
        return None, []

    # Separate batch snapshot rows (live collectors.py) vs per-row records (history_gen.py)
    batch_rows = [
        o for o in domain if "jobs_json" in o.fields or isinstance(o.fields.get("jobs"), list)
    ]
    if batch_rows:
        latest = max(batch_rows, key=lambda o: o.effective_ts)
        raw_jobs: list[Any] = []
        if isinstance(latest.fields.get("jobs"), list):
            raw_jobs = list(latest.fields["jobs"])
        elif isinstance(latest.fields.get("jobs_json"), str):
            try:
                parsed = json.loads(latest.fields["jobs_json"])
                if isinstance(parsed, list):
                    raw_jobs = parsed
            except json.JSONDecodeError:
                raw_jobs = []
        items: list[dict[str, JsonValue]] = []
        for raw_item in raw_jobs:
            if not isinstance(raw_item, dict):
                continue
            jname = str(raw_item.get("name") or raw_item.get("job") or "")
            if not jname:
                continue
            entry: dict[str, JsonValue] = {
                "job": jname,
                "schedule": str(raw_item.get("schedule") or ""),
                "target": str(
                    raw_item.get("target") or raw_item.get("target_path") or raw_item.get("command") or ""
                ),
                "source": str(raw_item.get("source") or ""),
            }
            if _is_non_empty_str(raw_item.get("command")):
                entry["command"] = str(raw_item["command"])
            if _is_non_empty_str(raw_item.get("schedule_tz")):
                entry["schedule_tz"] = str(raw_item["schedule_tz"])
            items.append(entry)
        return latest.effective_ts, items

    # Per-row format (history_gen.py)
    latest_ts = max(o.effective_ts for o in domain)
    latest_rows = [o for o in domain if latest_ts - o.effective_ts <= 60.0]
    items = []
    for obs in latest_rows:
        if obs.fields.get("empty_snapshot"):
            continue
        jname = str(obs.fields.get("job") or obs.fields.get("name") or "")
        if not jname:
            continue
        entry = {
            "job": jname,
            "schedule": str(obs.fields.get("schedule") or ""),
            "target": str(obs.fields.get("target_path") or obs.fields.get("target") or obs.fields.get("command") or ""),
            "source": str(obs.fields.get("source") or "schedule"),
        }
        if _is_non_empty_str(obs.fields.get("command")):
            entry["command"] = str(obs.fields["command"])
        if _is_non_empty_str(obs.fields.get("schedule_tz")):
            entry["schedule_tz"] = str(obs.fields["schedule_tz"])
        items.append(entry)
    return latest_ts, items


def _normalize_job_run_observations(observations: Sequence[ParsedObservation]) -> list[ParsedObservation]:
    """Ensure ``job_runs`` domain records use ``started_at`` as ``event_ts`` when present."""
    normalized: list[ParsedObservation] = []
    for obs in observations:
        item = obs
        if item.is_domain and item.event_ts is None:
            started_at = item.fields.get("started_at")
            if _is_finite_number(started_at) and float(started_at) > 0:
                item = replace(item, event_ts=float(started_at))
        normalized.append(item)
    return normalized


async def host_sched_jobs(
    arguments: Arguments,
    reader: HostReader,
    context: HostRuntimeContext | None = None,
    timeout_s: float = 30.0,
) -> HandleResult:
    if not isinstance(arguments, SchedJobsArgs):
        raise TypeError(f"Для host.sched_jobs ожидается SchedJobsArgs, получено {type(arguments).__name__}.")
    pre_err = validate_handle_arguments("host.sched_jobs", arguments)
    if pre_err is not None:
        return _attach_validation_meta("host.sched_jobs", arguments, pre_err)

    ctx = _ctx_or_default(context)
    window = arguments.window
    w_start = window.start_utc.timestamp()
    w_end = window.end_utc.timestamp()
    job_filter = arguments.job

    dir_cache: dict[str, list[DirEntry]] = {}
    dir_lock = asyncio.Lock()
    dir_errors: dict[str, TransportFailure] = {}
    async with reader.open_session(timeout_s) as session:
        jobs_res, runs_res = await asyncio.gather(
            load_source_observations(
                session,
                "jobs",
                ctx,
                required=False,
                dir_cache=dir_cache,
                _dir_lock=dir_lock,
                _dir_errors=dir_errors,
            ),
            load_source_observations(
                session,
                "job_runs",
                ctx,
                required=False,
                dir_cache=dir_cache,
                window_start_ts=w_start,
                window_end_ts=w_end,
                safety_margin_s=_DEFAULT_EVENT_SAFETY_MARGIN_S,
                _dir_lock=dir_lock,
                _dir_errors=dir_errors,
            ),
            return_exceptions=True,
        )
    if isinstance(jobs_res, BaseException):
        raise jobs_res
    if isinstance(runs_res, BaseException):
        raise runs_res
    jobs_loaded = jobs_res
    runs_loaded = runs_res

    # Both sources inaccessible/missing -> infra error (permission-denied has priority)
    if (not jobs_loaded.exists or jobs_loaded.permission_denied) and (
        not runs_loaded.exists or runs_loaded.permission_denied
    ):
        if jobs_loaded.permission_denied or runs_loaded.permission_denied:
            return _attach_history_meta(
                "host.sched_jobs",
                arguments,
                infra_error(
                    subcode="permission-denied",
                    comment="Нет прав на чтение источников расписания и запусков заданий (jobs, job_runs).",
                    example="Проверьте права учётки на чтение каталога и файлов логов.",
                ),
                SafeCoverageBounds(coverage_status="no_data"),
            )
        return _attach_history_meta(
            "host.sched_jobs",
            arguments,
            infra_error(
                subcode="source-missing",
                comment="Источники расписания (jobs) и запусков заданий (job_runs) отсутствуют на сервере.",
                example="Проверьте наличие файлов jobs.jsonl и job_runs.jsonl в каталоге логов.",
            ),
            SafeCoverageBounds(coverage_status="no_data"),
        )

    warnings: list[str] = []
    warnings.extend(jobs_loaded.read_warnings)
    warnings.extend(jobs_loaded.all_issue_warnings())
    warnings.extend(runs_loaded.read_warnings)
    runs_window_issues = runs_loaded.issues_in_window(w_start, w_end)
    warnings.extend(item.format_warning() for item in runs_window_issues)

    schedule_ts, scheduled_jobs = (
        _extract_latest_schedule_snapshot(jobs_loaded.observations)
        if jobs_loaded.exists and not jobs_loaded.permission_denied
        else (None, [])
    )
    if schedule_ts is None:
        warnings.append("Снимок расписания (jobs) недоступен; показаны только наблюдаемые запуски.")

    runs_cov: CoverageEvaluation | None = None
    runs_available = runs_loaded.exists and not runs_loaded.permission_denied
    if runs_available:
        norm_runs = _normalize_job_run_observations(runs_loaded.observations)
        runs_cov = evaluate_event_coverage(
            norm_runs,
            w_start,
            w_end,
            src="job_runs",
            parse_issues=[i.issue for i in runs_window_issues],
        )
        warnings.extend(_detect_uncertain_cross_file_repeats(runs_loaded, w_start, w_end))
        if not runs_cov.full_coverage:
            if runs_cov.covered_intervals:
                warnings.append(
                    f"Источник job_runs: фактически покрытые участки окна — "
                    f"{_format_intervals_text(runs_cov.covered_intervals)}."
                )
            else:
                warnings.append(
                    "История фактических запусков (job_runs) за запрошенное окно отсутствует или не подтверждена."
                )
            warnings.extend(w for w in runs_cov.warnings if not w.startswith("Строка "))
    else:
        warnings.append(
            "Журнал фактических запусков (job_runs) недоступен; по одному расписанию факты запусков не установлены."
        )

    # If neither schedule nor run history has any usable data
    has_runs_data = runs_cov is not None and (bool(runs_cov.covered_intervals) or bool(runs_cov.domain_events))
    if schedule_ts is None and not has_runs_data:
        candidates = [t for t in (jobs_loaded.earliest_available_ts, runs_loaded.earliest_available_ts) if t is not None]
        earliest = _ts_to_dt(min(candidates)) if candidates else None
        return _attach_history_meta(
            "host.sched_jobs",
            arguments,
            no_data(window, earliest=earliest),
            SafeCoverageBounds(coverage_status="no_data"),
        )

    # Filter BOTH schedule and historical runs by `job` independently
    if job_filter is not None:
        scheduled_jobs = [item for item in scheduled_jobs if item.get("job") == job_filter]

    run_rows: list[JsonValue] = []
    if runs_cov is not None:
        for ev in runs_cov.domain_events:
            jname = str(ev.fields.get("job") or ev.fields.get("unit") or "unknown")
            if job_filter is not None and jname != job_filter:
                continue
            run_entry: dict[str, JsonValue] = {
                "job": jname,
                "started_at": _fmt_utc(ev.effective_ts),
            }
            if _is_finite_number(ev.fields.get("finished_at")):
                run_entry["finished_at"] = _fmt_utc(float(ev.fields["finished_at"]))
            if _is_finite_number(ev.fields.get("duration_s")):
                run_entry["duration_s"] = _round_stat(float(ev.fields["duration_s"]), 2)
            if _is_strict_int(ev.fields.get("exit_code")):
                run_entry["exit_code"] = int(ev.fields["exit_code"])
            if _is_non_empty_str(ev.fields.get("action")):
                run_entry["action"] = str(ev.fields["action"])
            excerpt = ev.fields.get("output_tail") or ev.fields.get("message")
            if _is_non_empty_str(excerpt):
                run_entry["output_excerpt"] = str(excerpt)[:300]
            run_rows.append(run_entry)

    payload: dict[str, JsonValue] = {
        "schedule_snapshot_at": _fmt_utc(schedule_ts) if schedule_ts is not None else None,
        "scheduled_jobs": list(scheduled_jobs),
        "runs": run_rows,
        "runs_coverage_complete": bool(runs_cov.full_coverage) if runs_cov is not None else False,
        "runs_covered_intervals": _format_interval_list(runs_cov.covered_intervals) if runs_cov is not None else [],
    }

    sched_bounds = (
        safe_coverage_bounds_from_evaluations((runs_cov,), empty_status="no_data")
        if runs_cov is not None
        else SafeCoverageBounds(
            coverage_status="partial",
            has_gap=True,
            gaps_count=1,
            streams_total=1,
            streams_no_data=1,
        )
    )

    return _attach_history_meta(
        "host.sched_jobs",
        arguments,
        Observation(
            data=[payload],
            period=window,
            warnings=_dedup_warnings(warnings),
            truncated=False,
        ),
        sched_bounds,
    )


# ---------------------------------------------------------------------------
# 9. host.backup_files (dual HD-009 snapshot + metadata type validation)
# ---------------------------------------------------------------------------


def _norm_dir_path(path: str) -> str:
    stripped = path.rstrip("/")
    return stripped if stripped else "/"


async def host_backup_files(
    arguments: Arguments,
    reader: HostReader,
    context: HostRuntimeContext | None = None,
    timeout_s: float = 30.0,
) -> HandleResult:
    if not isinstance(arguments, BackupFilesArgs):
        raise TypeError(f"Для host.backup_files ожидается BackupFilesArgs, получено {type(arguments).__name__}.")
    ctx = _ctx_or_default(context)
    pre_err = validate_handle_arguments(
        "host.backup_files",
        arguments,
        ValidationContext(backup_paths=ctx.backup_paths),
    )
    if pre_err is not None:
        return _attach_validation_meta("host.backup_files", arguments, pre_err)

    explicit_path = arguments.path is not None
    target_dirs = (
        [_norm_dir_path(arguments.path)]
        if arguments.path is not None
        else [_norm_dir_path(p) for p in ctx.backup_paths]
    )

    async with reader.open_session(timeout_s) as session:
        loaded = await load_source_observations(session, "backup_files", ctx, required=True)

    warnings: list[str] = list(loaded.read_warnings)
    warnings.extend(loaded.all_issue_warnings())

    # Organize batch directory snapshots (collectors.py) and per-row file entries (history_gen.py)
    batch_by_dir: dict[str, list[ParsedObservation]] = defaultdict(list)
    per_row_files: list[tuple[float, str, int, int]] = []
    known_regular_file_paths: set[str] = set()
    non_dir_metadata: dict[str, str] = {}

    for obs in loaded.observations:
        if not obs.is_domain:
            continue
        fields = obs.fields
        dir_tag = obs.tags.get("path") or obs.tags.get("target") or obs.tags.get("dir")
        raw_kind = fields.get("path_kind") or fields.get("object_type")
        status_val = str(fields.get("status") or "").lower()

        if dir_tag:
            norm_d = _norm_dir_path(dir_tag)
            if _is_non_empty_str(raw_kind) and raw_kind.lower() not in {"dir", "directory"}:
                non_dir_metadata[norm_d] = raw_kind.lower()
            elif status_val in {"not_a_directory", "not_dir"}:
                non_dir_metadata[norm_d] = "file"

        if "files_json" in fields or "file_count" in fields or status_val or fields.get("empty_snapshot"):
            if dir_tag:
                norm_d = _norm_dir_path(dir_tag)
                batch_by_dir[norm_d].append(obs)
                if isinstance(fields.get("files_json"), str):
                    try:
                        parsed_files = json.loads(fields["files_json"])
                        if isinstance(parsed_files, list):
                            for item in parsed_files:
                                if isinstance(item, dict) and _is_non_empty_str(item.get("path")):
                                    known_regular_file_paths.add(_norm_dir_path(str(item["path"])))
                    except json.JSONDecodeError:
                        pass
                elif isinstance(fields.get("files"), list):
                    for item in fields["files"]:
                        if isinstance(item, dict) and _is_non_empty_str(item.get("path")):
                            known_regular_file_paths.add(_norm_dir_path(str(item["path"])))
            continue

        # Per-row format (history_gen.py)
        fpath = fields.get("path")
        fsize = fields.get("size_bytes")
        fmtime = fields.get("mtime")
        if _is_non_empty_str(fpath) and _is_finite_number(fsize) and _is_finite_number(fmtime):
            norm_f = _norm_dir_path(fpath)
            known_regular_file_paths.add(norm_f)
            per_row_files.append((obs.effective_ts, norm_f, int(fsize), int(fmtime)))

    # Check snapshot-proven non-directory type for explicit `path` (NEVER runs live FS stat!)
    if explicit_path:
        req_dir = target_dirs[0]
        if req_dir in non_dir_metadata:
            type_err = validate_handle_arguments(
                "host.backup_files",
                arguments,
                ValidationContext(backup_paths=ctx.backup_paths, path_kind=non_dir_metadata[req_dir]),
            )
            assert type_err is not None
            return _attach_history_meta("host.backup_files", arguments, type_err, None)
        if req_dir not in batch_by_dir and req_dir in known_regular_file_paths:
            type_err = validate_handle_arguments(
                "host.backup_files",
                arguments,
                ValidationContext(backup_paths=ctx.backup_paths, path_kind="file"),
            )
            assert type_err is not None
            return _attach_history_meta("host.backup_files", arguments, type_err, None)

    rows: list[dict[str, JsonValue]] = []
    snapshot_timestamps: list[float] = []
    denied_dirs: list[str] = []
    missing_dirs: list[str] = []

    for tdir in target_dirs:
        if tdir in batch_by_dir:
            latest = max(batch_by_dir[tdir], key=lambda o: o.effective_ts)
            status_val = str(latest.fields.get("status") or "ok").lower()
            if status_val == "permission_denied":
                denied_dirs.append(tdir)
                continue
            if status_val not in {"ok", ""}:
                missing_dirs.append(tdir)
                continue

            files_list: list[dict[str, Any]] = []
            if isinstance(latest.fields.get("files_json"), str):
                try:
                    decoded = json.loads(latest.fields["files_json"])
                    if isinstance(decoded, list):
                        files_list = [x for x in decoded if isinstance(x, dict)]
                except json.JSONDecodeError:
                    warnings.append(f"Повреждённый список files_json в снимке каталога {tdir}.")
            elif isinstance(latest.fields.get("files"), list):
                files_list = [x for x in latest.fields["files"] if isinstance(x, dict)]

            norm_files: list[tuple[int, str, dict[str, JsonValue]]] = []
            for fitem in files_list:
                fname = str(fitem.get("name") or PurePosixPath(str(fitem.get("path") or "")).name)
                fpath_str = str(fitem.get("path") or f"{tdir.rstrip('/')}/{fname}")
                fsize_val = int(fitem.get("size_bytes") or 0)
                fmtime_val = int(fitem.get("mtime") or 0)
                norm_files.append(
                    (
                        fmtime_val,
                        fname,
                        {
                            "name": fname,
                            "path": fpath_str,
                            "size_bytes": fsize_val,
                            "mtime": _fmt_utc(fmtime_val),
                        },
                    )
                )
            norm_files.sort(key=lambda tup: (-tup[0], tup[1]))
            snap_ts = latest.effective_ts
            snapshot_timestamps.append(snap_ts)
            newest_mtime = norm_files[0][0] if norm_files else None
            rows.append(
                {
                    "directory": tdir,
                    "snapshot_at": _fmt_utc(snap_ts),
                    "file_count": len(norm_files),
                    "files": [item[2] for item in norm_files],
                    "newest_file_mtime": _fmt_utc(newest_mtime) if newest_mtime is not None else None,
                    "newest_file_age_days": (
                        _round_stat((snap_ts - newest_mtime) / _SECONDS_PER_DAY, 2)
                        if newest_mtime is not None
                        else None
                    ),
                    "daily_creation_proven": False,
                    "restorability_proven": False,
                }
            )
            continue

        # Fallback: match per-row records (history_gen.py) under directory `tdir`
        prefix = "/" if tdir == "/" else f"{tdir}/"
        latest_file_map: dict[str, tuple[float, int, int]] = {}
        for rec_ts, fpath_str, fsize_val, fmtime_val in per_row_files:
            if fpath_str.startswith(prefix):
                prev = latest_file_map.get(fpath_str)
                if prev is None or rec_ts >= prev[0]:
                    latest_file_map[fpath_str] = (rec_ts, fsize_val, fmtime_val)

        if latest_file_map:
            snap_ts = max(v[0] for v in latest_file_map.values())
            snapshot_timestamps.append(snap_ts)
            norm_files = []
            for fpath_str, (_rec_ts, fsize_val, fmtime_val) in latest_file_map.items():
                rel_name = fpath_str[len(prefix) :]
                norm_files.append(
                    (
                        fmtime_val,
                        rel_name,
                        {
                            "name": rel_name,
                            "path": fpath_str,
                            "size_bytes": fsize_val,
                            "mtime": _fmt_utc(fmtime_val),
                        },
                    )
                )
            norm_files.sort(key=lambda tup: (-tup[0], tup[1]))
            newest_mtime = norm_files[0][0]
            rows.append(
                {
                    "directory": tdir,
                    "snapshot_at": _fmt_utc(snap_ts),
                    "file_count": len(norm_files),
                    "files": [item[2] for item in norm_files],
                    "newest_file_mtime": _fmt_utc(newest_mtime),
                    "newest_file_age_days": _round_stat((snap_ts - newest_mtime) / _SECONDS_PER_DAY, 2),
                    "daily_creation_proven": False,
                    "restorability_proven": False,
                }
            )
        else:
            missing_dirs.append(tdir)

    if not rows:
        if denied_dirs:
            return _attach_history_meta(
                "host.backup_files",
                arguments,
                infra_error(
                    subcode="permission-denied",
                    comment=f"Запрещено чтение каталога резервных копий {', '.join(denied_dirs)}.",
                    example="Проверьте права чтения указанного каталога резервных копий.",
                ),
                SafeCoverageBounds(coverage_status="no_data"),
            )
        return _attach_history_meta(
            "host.backup_files",
            arguments,
            infra_error(
                subcode="source-missing",
                comment=f"Для каталога резервных копий {', '.join(target_dirs)} отсутствует источник снимков backup_files.",
                example="Убедитесь, что каталог включён в сборщик снимков резервных копий сервера.",
            ),
            SafeCoverageBounds(coverage_status="no_data"),
        )

    for d in denied_dirs:
        warnings.append(f"Каталог резервных копий {d} недоступен для чтения (permission-denied).")
    for d in missing_dirs:
        warnings.append(f"Для каталога резервных копий {d} отсутствует снимок в backup_files.")

    latest_overall = max(snapshot_timestamps)
    obs_at = _fmt_utc(latest_overall)
    has_backup_issues = (
        bool(loaded.read_warnings)
        or bool(loaded.all_issue_warnings())
        or bool(denied_dirs)
        or bool(missing_dirs)
    )
    backup_bounds = safe_snapshot_coverage_bounds(
        observed_at=obs_at,
        has_issues=has_backup_issues,
        gaps_count=len(denied_dirs) + len(missing_dirs),
        segments_count=len(rows),
        streams_total=len(target_dirs),
        streams_ok=len(rows),
    )
    return _attach_history_meta(
        "host.backup_files",
        arguments,
        Observation(
            data=rows,
            observed_at=obs_at,
            warnings=_dedup_warnings(warnings),
            truncated=False,
        ),
        backup_bounds,
    )


# ---------------------------------------------------------------------------
# 10. host.log_errors (H12)
# ---------------------------------------------------------------------------


async def host_log_errors(
    arguments: Arguments,
    reader: HostReader,
    context: HostRuntimeContext | None = None,
    timeout_s: float = 30.0,
) -> HandleResult:
    if not isinstance(arguments, LogErrorsArgs):
        raise TypeError(f"Для host.log_errors ожидается LogErrorsArgs, получено {type(arguments).__name__}.")
    ctx = _ctx_or_default(context)
    pre_err = validate_handle_arguments(
        "host.log_errors",
        arguments,
        ValidationContext(observed_units=ctx.observed_units),
    )
    if pre_err is not None:
        return _attach_validation_meta("host.log_errors", arguments, pre_err)

    if arguments.window is not None:
        window = arguments.window
    else:
        now_dt = ctx.now_utc()
        window = Window.from_datetimes(now_dt - timedelta(hours=24), now_dt)

    w_start = window.start_utc.timestamp()
    w_end = window.end_utc.timestamp()
    unit_filter = arguments.unit

    async with reader.open_session(timeout_s) as session:
        loaded = await load_source_observations(
            session,
            "log_errors",
            ctx,
            required=True,
            window_start_ts=w_start,
            window_end_ts=w_end,
            safety_margin_s=_DEFAULT_EVENT_SAFETY_MARGIN_S,
        )

    window_issues = loaded.issues_in_window(w_start, w_end)
    cov = evaluate_event_coverage(
        loaded.observations,
        w_start,
        w_end,
        src="log_errors",
        parse_issues=[i.issue for i in window_issues],
    )

    if not cov.covered_intervals and not cov.domain_events:
        return _attach_history_meta(
            "host.log_errors",
            arguments,
            no_data(window, earliest=loaded.earliest_dt()),
            safe_coverage_bounds_from_evaluations((cov,), empty_status="no_data"),
        )

    warnings: list[str] = list(loaded.read_warnings)
    warnings.extend(item.format_warning() for item in window_issues)
    warnings.extend(_detect_uncertain_cross_file_repeats(loaded, w_start, w_end))
    if not cov.full_coverage:
        if cov.covered_intervals:
            warnings.append(
                f"Источник log_errors: фактически покрытые участки окна — "
                f"{_format_intervals_text(cov.covered_intervals)}."
            )
        warnings.extend(w for w in cov.warnings if not w.startswith("Строка "))

    grouped: dict[tuple[str, int], list[float]] = defaultdict(list)
    for ev in cov.domain_events:
        prio = ev.fields.get("priority")
        if not _is_strict_int(prio) or not (0 <= prio <= 3):
            # Exclude warnings (priority 4+) and records without integer priority 0..3
            continue
        ev_unit = str(
            ev.fields.get("unit")
            or ev.fields.get("service")
            or ev.tags.get("unit")
            or ev.tags.get("service")
            or "unknown"
        )
        if unit_filter is not None and ev_unit != unit_filter:
            continue
        grouped[(ev_unit, prio)].append(ev.effective_ts)

    rows: list[dict[str, JsonValue]] = []
    for (ev_unit, prio), times in grouped.items():
        times.sort()
        rows.append(
            {
                "unit": ev_unit,
                "priority": prio,
                "count": len(times),
                "first": _fmt_utc(times[0]),
                "last": _fmt_utc(times[-1]),
            }
        )

    rows.sort(key=lambda r: (_json_int(r["priority"]), -_json_int(r["count"]), str(r["unit"])))

    return _attach_history_meta(
        "host.log_errors",
        arguments,
        Observation(
            data=rows,
            period=window,
            warnings=_dedup_warnings(warnings),
            truncated=False,
        ),
        safe_coverage_bounds_from_evaluations((cov,)),
    )


# ---------------------------------------------------------------------------
# 11. web.errors
# ---------------------------------------------------------------------------


async def web_errors(
    arguments: Arguments,
    reader: HostReader,
    context: HostRuntimeContext | None = None,
    timeout_s: float = 30.0,
) -> HandleResult:
    if not isinstance(arguments, WebErrorsArgs):
        raise TypeError(f"Для web.errors ожидается WebErrorsArgs, получено {type(arguments).__name__}.")
    pre_err = validate_handle_arguments("web.errors", arguments)
    if pre_err is not None:
        return _attach_validation_meta("web.errors", arguments, pre_err)

    ctx = _ctx_or_default(context)
    window = arguments.window
    w_start = window.start_utc.timestamp()
    w_end = window.end_utc.timestamp()
    status_filter = arguments.status

    async with reader.open_session(timeout_s) as session:
        loaded = await load_source_observations(
            session,
            "web_errors",
            ctx,
            required=True,
            window_start_ts=w_start,
            window_end_ts=w_end,
            safety_margin_s=_DEFAULT_EVENT_SAFETY_MARGIN_S,
        )

    window_issues = loaded.issues_in_window(w_start, w_end)
    warnings: list[str] = list(loaded.read_warnings)
    warnings.extend(item.format_warning() for item in window_issues)

    # Discover every logical site present in records (keeping each site isolated!)
    named_sites = sorted({obs.site for obs in loaded.observations if obs.site is not None})
    sites: list[str | None] = [*named_sites]
    if not sites and loaded.observations:
        sites = [None]

    if not sites:
        return _attach_history_meta(
            "web.errors",
            arguments,
            no_data(window, earliest=loaded.earliest_dt()),
            SafeCoverageBounds(coverage_status="no_data"),
        )

    any_site_usable = False
    all_site_covs: list[CoverageEvaluation] = []
    usable_site_covs: list[CoverageEvaluation] = []
    rows: list[dict[str, JsonValue]] = []

    for site in sites:
        site_label = site if site is not None else "default"
        # Capture CoverageEvaluation BEFORE HTTP status filtering (O-03 03.3 / T03).
        site_cov = evaluate_event_coverage(
            loaded.observations,
            w_start,
            w_end,
            src="web_errors",
            site=site,
            parse_issues=[i.issue for i in window_issues],
        )
        all_site_covs.append(site_cov)
        if not site_cov.covered_intervals and not site_cov.domain_events:
            continue
        any_site_usable = True
        usable_site_covs.append(site_cov)

        warnings.extend(_detect_uncertain_cross_file_repeats(loaded, w_start, w_end, site=site))
        if not site_cov.full_coverage:
            if site_cov.covered_intervals:
                warnings.append(
                    f"Сайт {site_label} (web_errors): подтверждённое покрытие окна — "
                    f"{_format_intervals_text(site_cov.covered_intervals)}."
                )
            for w in site_cov.warnings:
                if not w.startswith("Строка "):
                    warnings.append(f"Сайт {site_label}: {w}")

        by_status: dict[int, list[ParsedObservation]] = defaultdict(list)
        unstructured_count = 0
        for ev in site_cov.domain_events:
            raw_code = ev.fields.get("status_code", ev.fields.get("status"))
            if not _is_strict_int(raw_code) or not (400 <= raw_code <= 599):
                unstructured_count += 1
                continue
            if status_filter is not None and raw_code != status_filter:
                continue
            by_status[raw_code].append(ev)

        if unstructured_count > 0:
            warnings.append(
                f"Сайт {site_label}: пропущено {unstructured_count} записей без числового HTTP-кода 400–599; "
                "неструктурированные сообщения не включаются в HTTP-счётчики."
            )

        covered_serialized = _format_interval_list(site_cov.covered_intervals)
        for code, evs in sorted(by_status.items()):
            evs.sort(key=lambda e: e.effective_ts)
            url_counts: Counter[str] = Counter()
            for ev in evs:
                raw_url = ev.fields.get("url")
                if _is_non_empty_str(raw_url):
                    url_counts[raw_url] += 1
            row: dict[str, JsonValue] = {
                "site": site_label,
                "status": code,
                "count": len(evs),
                "first": _fmt_utc(evs[0].effective_ts),
                "last": _fmt_utc(evs[-1].effective_ts),
                "covered_intervals": covered_serialized,
                "coverage_complete": site_cov.full_coverage,
            }
            if url_counts:
                row["top_urls"] = [
                    {"url": u, "count": cnt}
                    for u, cnt in sorted(url_counts.items(), key=lambda p: (-p[1], p[0]))[:5]
                ]
            rows.append(row)

    if not any_site_usable:
        return _attach_history_meta(
            "web.errors",
            arguments,
            no_data(window, earliest=loaded.earliest_dt()),
            safe_coverage_bounds_from_evaluations(all_site_covs, empty_status="no_data"),
        )

    rows.sort(key=lambda r: (str(r["site"]), -_json_int(r["count"]), _json_int(r["status"])))

    return _attach_history_meta(
        "web.errors",
        arguments,
        Observation(
            data=rows,
            period=window,
            warnings=_dedup_warnings(warnings),
            truncated=False,
        ),
        safe_coverage_bounds_from_evaluations(usable_site_covs, empty_status="no_data"),
    )


# ---------------------------------------------------------------------------
# 12. web.probes
# ---------------------------------------------------------------------------


def _classify_web_probe(obs: ParsedObservation) -> tuple[bool, str | None, float | None]:
    """Return ``(is_success, failure_reason, latency_ms_or_None)`` for one ``web_probe`` record."""
    fields = obs.fields
    rt = fields.get("response_time")
    latency_ms = float(rt) * 1000.0 if _is_finite_number(rt) and float(rt) >= 0 else None

    result_code = fields.get("result_code")
    result_type = str(
        fields.get("result_type") or fields.get("result") or obs.tags.get("result") or ""
    ).strip().lower()
    http_code = fields.get("http_response_code")
    if not _is_strict_int(http_code) and _is_strict_int(fields.get("status_code")):
        http_code = fields.get("status_code")
    if not _is_strict_int(http_code) and _is_non_empty_str(obs.tags.get("status_code")):
        raw_sc = str(obs.tags["status_code"])
        if raw_sc.isdigit():
            http_code = int(raw_sc)

    failed_reason: str | None = None
    if _is_strict_int(result_code) and result_code != 0:
        failed_reason = result_type or f"result_code={result_code}"
    elif result_type and result_type != "success":
        failed_reason = result_type
    elif _is_strict_int(http_code) and http_code >= 400:
        failed_reason = f"http_{http_code}"
    elif _is_strict_int(http_code) and http_code == 0:
        failed_reason = result_type or "no_response"

    return (failed_reason is None), failed_reason, latency_ms


async def web_probes(
    arguments: Arguments,
    reader: HostReader,
    context: HostRuntimeContext | None = None,
    timeout_s: float = 30.0,
) -> HandleResult:
    if not isinstance(arguments, Window24hArgs):
        raise TypeError(f"Для web.probes ожидается Window24hArgs, получено {type(arguments).__name__}.")
    pre_err = validate_handle_arguments("web.probes", arguments)
    if pre_err is not None:
        return _attach_validation_meta("web.probes", arguments, pre_err)

    ctx = _ctx_or_default(context)
    window = arguments.window
    w_start = window.start_utc.timestamp()
    w_end = window.end_utc.timestamp()
    step_s = float(ctx.expected_step_for("web_probe", 300))
    max_step_s = step_s * 1.5

    async with reader.open_session(timeout_s) as session:
        loaded = await load_source_observations(
            session,
            "web_probe",
            ctx,
            required=True,
            window_start_ts=w_start,
            window_end_ts=w_end,
            safety_margin_s=max(step_s * 2.0, _MIN_PERIODIC_SAFETY_MARGIN_S),
        )

    warnings: list[str] = list(loaded.read_warnings)
    warnings.extend(loaded.issue_warnings_for_window(w_start, w_end))

    by_target: dict[str, list[ParsedObservation]] = defaultdict(list)
    for obs in loaded.observations:
        if not obs.is_domain:
            continue
        if not (w_start <= obs.effective_ts < w_end):
            continue
        tgt = obs.target or obs.site or obs.tags.get("server") or "default"
        by_target[tgt].append(obs)

    if not by_target:
        return _attach_history_meta(
            "web.probes",
            arguments,
            no_data(window, earliest=loaded.earliest_dt()),
            SafeCoverageBounds(coverage_status="no_data"),
        )

    target_covs: list[CoverageEvaluation] = []
    # Warn if any configured target in backend context had no observations in window
    for cfg_tgt in ctx.web_targets:
        if cfg_tgt.target_id not in by_target and (cfg_tgt.site is None or cfg_tgt.site not in by_target):
            warnings.append(
                f"Цель пробы {cfg_tgt.target_id} ({cfg_tgt.url}): за окно наблюдений не зафиксировано."
            )
            target_covs.append(
                evaluate_periodic_coverage(
                    (),
                    w_start,
                    w_end,
                    expected_step_s=step_s,
                    src="web_probe",
                    target=cfg_tgt.target_id,
                )
            )

    rows: list[dict[str, JsonValue]] = []
    for target_id in sorted(by_target):
        obs_list = sorted(by_target[target_id], key=lambda o: o.effective_ts)
        site_val = next((o.site for o in obs_list if o.site is not None), None)
        url_val = next((o.tags.get("server") for o in obs_list if o.tags.get("server")), None)

        cov = evaluate_periodic_coverage(
            obs_list,
            w_start,
            w_end,
            expected_step_s=step_s,
            src="web_probe",
        )
        target_covs.append(cov)
        if not cov.full_coverage:
            for w in cov.warnings:
                warnings.append(f"Цель {target_id}: {w}")

        total = len(obs_list)
        succ = 0
        latencies_ms: list[float] = []
        fail_intervals: list[JsonValue] = []
        cur_fail_start: float | None = None
        cur_fail_end: float | None = None
        cur_fail_count = 0
        cur_fail_reasons: list[str] = []

        for obs in obs_list:
            ok, reason, lat_ms = _classify_web_probe(obs)
            if lat_ms is not None:
                latencies_ms.append(lat_ms)
            if ok:
                succ += 1
                if cur_fail_start is not None and cur_fail_end is not None:
                    fail_intervals.append(
                        {
                            "start": _fmt_utc(cur_fail_start),
                            "end": _fmt_utc(cur_fail_end),
                            "failed_probes": cur_fail_count,
                            "reasons": _json_str_list(sorted(set(cur_fail_reasons))),
                        }
                    )
                    cur_fail_start = cur_fail_end = None
                    cur_fail_count = 0
                    cur_fail_reasons = []
            else:
                ts = obs.effective_ts
                if cur_fail_start is not None and cur_fail_end is not None and (ts - cur_fail_end) <= max_step_s:
                    cur_fail_end = ts
                    cur_fail_count += 1
                    if reason:
                        cur_fail_reasons.append(reason)
                else:
                    if cur_fail_start is not None and cur_fail_end is not None:
                        fail_intervals.append(
                            {
                                "start": _fmt_utc(cur_fail_start),
                                "end": _fmt_utc(cur_fail_end),
                                "failed_probes": cur_fail_count,
                                "reasons": _json_str_list(sorted(set(cur_fail_reasons))),
                            }
                        )
                    cur_fail_start = cur_fail_end = ts
                    cur_fail_count = 1
                    cur_fail_reasons = [reason] if reason else []

        if cur_fail_start is not None and cur_fail_end is not None:
            fail_intervals.append(
                {
                    "start": _fmt_utc(cur_fail_start),
                    "end": _fmt_utc(cur_fail_end),
                    "failed_probes": cur_fail_count,
                    "reasons": _json_str_list(sorted(set(cur_fail_reasons))),
                }
            )

        row: dict[str, JsonValue] = {
            "target": target_id,
            "total_probes": total,
            "successful_probes": succ,
            "failed_probes": total - succ,
            "success_rate": _round_stat(succ / total, 4),
            "avg_latency_ms": _round_stat(_mean(latencies_ms), 2) if latencies_ms else None,
            "p95_latency_ms": _round_stat(_p95_linear(latencies_ms), 2) if latencies_ms else None,
            "max_latency_ms": _round_stat(max(latencies_ms), 2) if latencies_ms else None,
            "failure_intervals": fail_intervals,
            "coverage_complete": cov.full_coverage,
        }
        if site_val is not None:
            row["site"] = site_val
        if url_val is not None:
            row["url"] = url_val
        rows.append(row)

    return _attach_history_meta(
        "web.probes",
        arguments,
        Observation(
            data=rows,
            period=window,
            warnings=_dedup_warnings(warnings),
            truncated=False,
        ),
        safe_coverage_bounds_from_evaluations(target_covs, empty_status="no_data"),
    )


# ---------------------------------------------------------------------------
# 13. docker.container_events
# ---------------------------------------------------------------------------


async def docker_container_events(
    arguments: Arguments,
    reader: HostReader,
    context: HostRuntimeContext | None = None,
    timeout_s: float = 30.0,
) -> HandleResult:
    if not isinstance(arguments, Window24hArgs):
        raise TypeError(
            f"Для docker.container_events ожидается Window24hArgs, получено {type(arguments).__name__}."
        )
    pre_err = validate_handle_arguments("docker.container_events", arguments)
    if pre_err is not None:
        return _attach_validation_meta("docker.container_events", arguments, pre_err)

    ctx = _ctx_or_default(context)
    window = arguments.window
    w_start = window.start_utc.timestamp()
    w_end = window.end_utc.timestamp()

    async with reader.open_session(timeout_s) as session:
        loaded = await load_source_observations(
            session,
            "container_events",
            ctx,
            required=True,
            window_start_ts=w_start,
            window_end_ts=w_end,
            safety_margin_s=_DEFAULT_EVENT_SAFETY_MARGIN_S,
        )

    window_issues = loaded.issues_in_window(w_start, w_end)
    cov = evaluate_event_coverage(
        loaded.observations,
        w_start,
        w_end,
        src="container_events",
        parse_issues=[i.issue for i in window_issues],
    )

    if not cov.covered_intervals and not cov.domain_events:
        return _attach_history_meta(
            "docker.container_events",
            arguments,
            no_data(window, earliest=loaded.earliest_dt()),
            safe_coverage_bounds_from_evaluations((cov,), empty_status="no_data"),
        )

    warnings: list[str] = list(loaded.read_warnings)
    warnings.extend(item.format_warning() for item in window_issues)
    warnings.extend(_detect_uncertain_cross_file_repeats(loaded, w_start, w_end))
    if not cov.full_coverage:
        if cov.covered_intervals:
            warnings.append(
                f"Источник container_events: фактически покрытые участки окна — "
                f"{_format_intervals_text(cov.covered_intervals)}."
            )
        warnings.extend(w for w in cov.warnings if not w.startswith("Строка "))

    # Group strictly by container_id so reusing a container name preserves instance boundary (H-P5-T14)
    by_cid: dict[str, list[ParsedObservation]] = defaultdict(list)
    for ev in cov.domain_events:
        cid = str(ev.fields.get("container_id") or ev.fields.get("id") or ev.tags.get("container_id") or "")
        if not cid:
            cname_fallback = str(ev.fields.get("container_name") or ev.tags.get("container_name") or "unknown")
            cid = f"unknown:{cname_fallback}"
        by_cid[cid].append(ev)

    gap_times = [g.start for g in cov.gaps]

    def _has_gap_between(t1: float, t2: float) -> bool:
        return any(t1 <= gt <= t2 for gt in gap_times)

    rows: list[dict[str, JsonValue]] = []
    for cid, evs in by_cid.items():
        evs.sort(key=lambda e: e.effective_ts)
        cname = next(
            (
                str(e.fields.get("container_name") or e.tags.get("container_name") or e.fields.get("name"))
                for e in reversed(evs)
                if _is_non_empty_str(e.fields.get("container_name") or e.tags.get("container_name") or e.fields.get("name"))
            ),
            "",
        )
        restart_count = 0
        last_die_ts: float | None = None
        last_die_start_ts: float | None = None
        event_items: list[JsonValue] = []

        for ev in evs:
            action = str(ev.fields.get("action") or ev.tags.get("action") or "unknown")
            low = action.lower()
            ts = ev.effective_ts

            if low == "die":
                last_die_ts = ts
            elif low == "start" and last_die_ts is not None and not _has_gap_between(last_die_ts, ts):
                restart_count += 1
                last_die_ts = None
                last_die_start_ts = ts
            elif low == "restart" or ev.fields.get("restart") is True:
                if last_die_start_ts is not None and abs(ts - last_die_start_ts) <= 5.0:
                    last_die_start_ts = None
                else:
                    restart_count += 1
                    last_die_ts = None

            ev_dict: dict[str, JsonValue] = {
                "event_ts": _fmt_utc(ts),
                "action": action,
                "name": str(
                    ev.fields.get("container_name") or ev.tags.get("container_name") or ev.fields.get("name") or cname
                ),
                "container_id": cid,
            }
            if _is_non_empty_str(ev.fields.get("image")):
                ev_dict["image"] = str(ev.fields["image"])
            event_items.append(ev_dict)

        rows.append(
            {
                "container_id": cid,
                "name": cname,
                "restart_count": restart_count,
                "event_count": len(event_items),
                "first_event_at": _fmt_utc(evs[0].effective_ts),
                "last_event_at": _fmt_utc(evs[-1].effective_ts),
                "events": event_items,
            }
        )

    rows.sort(key=lambda r: (str(r["first_event_at"]), str(r["container_id"])))

    return _attach_history_meta(
        "docker.container_events",
        arguments,
        Observation(
            data=rows,
            period=window,
            warnings=_dedup_warnings(warnings),
            truncated=False,
        ),
        safe_coverage_bounds_from_evaluations((cov,)),
    )


# ---------------------------------------------------------------------------
# 14. docker.container_resources
# ---------------------------------------------------------------------------


def _compute_counter_rate(
    pts: Sequence[tuple[float, float]],
    max_step_s: float,
) -> tuple[float | None, int]:
    """Compute average bytes/s from monotonic cumulative counter pairs, resetting segments on drop or gap."""
    ordered = sorted(pts, key=lambda p: p[0])
    total_delta = 0.0
    total_dt = 0.0
    resets = 0
    for (t1, v1), (t2, v2) in itertools.pairwise(ordered):
        dt = t2 - t1
        if dt <= 0 or dt > max_step_s:
            continue
        if v2 < v1:
            resets += 1
            continue
        total_delta += v2 - v1
        total_dt += dt
    if total_dt <= 0:
        return None, resets
    return _round_stat(total_delta / total_dt, 2), resets


async def docker_container_resources(
    arguments: Arguments,
    reader: HostReader,
    context: HostRuntimeContext | None = None,
    timeout_s: float = 30.0,
) -> HandleResult:
    if not isinstance(arguments, Window24hArgs):
        raise TypeError(
            f"Для docker.container_resources ожидается Window24hArgs, получено {type(arguments).__name__}."
        )
    pre_err = validate_handle_arguments("docker.container_resources", arguments)
    if pre_err is not None:
        return _attach_validation_meta("docker.container_resources", arguments, pre_err)

    ctx = _ctx_or_default(context)
    window = arguments.window
    w_start = window.start_utc.timestamp()
    w_end = window.end_utc.timestamp()
    step_s = float(ctx.expected_step_for("container_resources", 300))
    max_step_s = step_s * 1.5

    dir_cache: dict[str, list[DirEntry]] = {}
    async with reader.open_session(timeout_s) as session:
        loaded = await load_source_observations(
            session,
            "container_resources",
            ctx,
            required=True,
            dir_cache=dir_cache,
            window_start_ts=w_start,
            window_end_ts=w_end,
            safety_margin_s=max(step_s * 2.0, _MIN_PERIODIC_SAFETY_MARGIN_S),
        )

        warnings: list[str] = list(loaded.read_warnings)
        warnings.extend(loaded.issue_warnings_for_window(w_start, w_end))

        window_domain = [
            obs
            for obs in loaded.observations
            if obs.is_domain and w_start <= obs.effective_ts < w_end
        ]
        if not window_domain:
            if not loaded.all_files_read:
                loaded = await load_source_observations(
                    session,
                    "container_resources",
                    ctx,
                    required=True,
                    dir_cache=dir_cache,
                )
            return _attach_history_meta(
                "docker.container_resources",
                arguments,
                no_data(window, earliest=loaded.earliest_dt()),
                SafeCoverageBounds(coverage_status="no_data"),
            )

        cov = evaluate_periodic_coverage(
            loaded.observations,
            w_start,
            w_end,
            expected_step_s=step_s,
            src="container_resources",
        )
        if not cov.full_coverage:
            warnings.extend(cov.warnings)

        # Separate Engine-level summary (`docker` with `n_containers`) vs per-container observations
        empty_engine_confirmed = False
        by_cid: dict[str, list[ParsedObservation]] = defaultdict(list)

        for obs in window_domain:
            if obs.name == "docker" and "n_containers" in obs.fields:
                nc = obs.fields.get("n_containers")
                if _is_finite_number(nc) and int(nc) == 0:
                    empty_engine_confirmed = True
                continue
            if obs.name == "docker" and not (
                obs.tags.get("container_id") or obs.fields.get("container_id") or obs.tags.get("container_name")
            ):
                continue

            cid = str(
                obs.tags.get("container_id")
                or obs.fields.get("container_id")
                or obs.fields.get("id")
                or ""
            )
            cname = str(obs.tags.get("container_name") or obs.fields.get("name") or "")
            if not cid:
                if not cname:
                    continue
                cid = f"name:{cname}"
            by_cid[cid].append(obs)

        if not by_cid:
            if empty_engine_confirmed:
                return _attach_history_meta(
                    "docker.container_resources",
                    arguments,
                    Observation(
                        data=[],
                        period=window,
                        warnings=_dedup_warnings(warnings),
                        truncated=False,
                    ),
                    safe_coverage_bounds_from_evaluations((cov,)),
                )
            if not loaded.all_files_read:
                loaded = await load_source_observations(
                    session,
                    "container_resources",
                    ctx,
                    required=True,
                    dir_cache=dir_cache,
                )
            return _attach_history_meta(
                "docker.container_resources",
                arguments,
                no_data(window, earliest=loaded.earliest_dt()),
                SafeCoverageBounds(coverage_status="no_data"),
            )

    rows: list[dict[str, JsonValue]] = []
    for cid, obs_list in by_cid.items():
        obs_list.sort(key=lambda o: o.effective_ts)
        cname = next(
            (
                str(o.tags.get("container_name") or o.fields.get("name"))
                for o in reversed(obs_list)
                if _is_non_empty_str(o.tags.get("container_name") or o.fields.get("name"))
            ),
            "",
        )

        cpu_vals: list[float] = []
        mem_bytes_vals: list[float] = []
        blkio_read_pts: list[tuple[float, float]] = []
        blkio_write_pts: list[tuple[float, float]] = []
        net_rx_pts: list[tuple[float, float]] = []
        net_tx_pts: list[tuple[float, float]] = []

        has_blkio_total = any(
            o.name == "docker_container_blkio" and o.tags.get("device") == "total" for o in obs_list
        )
        has_net_total = any(
            o.name == "docker_container_net" and o.tags.get("network") == "total" for o in obs_list
        )

        for obs in obs_list:
            ts = obs.effective_ts
            f = obs.fields

            # CPU (%)
            if obs.name == "docker_container_cpu":
                cpu_v = f.get("usage_percent")
                if not _is_finite_number(cpu_v):
                    cpu_v = f.get("cpu_usage")
                if _is_finite_number(cpu_v):
                    cpu_vals.append(float(cpu_v))
            elif _is_finite_number(f.get("cpu_usage")):
                cpu_vals.append(float(f["cpu_usage"]))

            # Memory (bytes)
            if obs.name == "docker_container_mem":
                mem_v = f.get("usage")
                if not _is_finite_number(mem_v):
                    mem_v = f.get("mem_usage")
                if _is_finite_number(mem_v):
                    mem_bytes_vals.append(float(mem_v))
            elif _is_finite_number(f.get("mem_usage")):
                mem_bytes_vals.append(float(f["mem_usage"]))

            # Cumulative Block IO counters (bytes); prefer device="total" when Telegraf emits both total & per-device
            if not (has_blkio_total and obs.name == "docker_container_blkio" and obs.tags.get("device") != "total"):
                for rk in ("io_service_bytes_recursive_read", "blkio_read_bytes", "read_bytes"):
                    if _is_finite_number(f.get(rk)):
                        blkio_read_pts.append((ts, float(f[rk])))
                        break
                for wk in ("io_service_bytes_recursive_write", "blkio_write_bytes", "write_bytes"):
                    if _is_finite_number(f.get(wk)):
                        blkio_write_pts.append((ts, float(f[wk])))
                        break

            # Cumulative Network counters (bytes); prefer network="total" when Telegraf emits both total & per-iface
            if not (has_net_total and obs.name == "docker_container_net" and obs.tags.get("network") != "total"):
                if _is_finite_number(f.get("rx_bytes")):
                    net_rx_pts.append((ts, float(f["rx_bytes"])))
                if _is_finite_number(f.get("tx_bytes")):
                    net_tx_pts.append((ts, float(f["tx_bytes"])))

        ctr_cov = evaluate_periodic_coverage(
            obs_list,
            w_start,
            w_end,
            expected_step_s=step_s,
            src="container_resources",
        )

        row: dict[str, JsonValue] = {
            "container_id": cid,
            "name": cname,
            "observed_from": _fmt_utc(obs_list[0].effective_ts),
            "observed_to": _fmt_utc(obs_list[-1].effective_ts),
            "covered_intervals": _format_interval_list(ctr_cov.covered_intervals),
        }
        if cpu_vals:
            row["cpu"] = {
                "unit": "%",
                "avg_pct": _round_stat(_mean(cpu_vals), 2),
                "max_pct": _round_stat(max(cpu_vals), 2),
                "sample_count": len(cpu_vals),
            }
        if mem_bytes_vals:
            row["mem"] = {
                "unit": "bytes",
                "avg_bytes": round(_mean(mem_bytes_vals)),
                "max_bytes": round(max(mem_bytes_vals)),
                "sample_count": len(mem_bytes_vals),
            }

        total_resets = 0
        if blkio_read_pts or blkio_write_pts:
            read_rate, r_resets = _compute_counter_rate(blkio_read_pts, max_step_s)
            write_rate, w_resets = _compute_counter_rate(blkio_write_pts, max_step_s)
            total_resets += r_resets + w_resets
            row["blkio"] = {
                "unit": "bytes/s",
                "read_bytes_per_sec": read_rate,
                "write_bytes_per_sec": write_rate,
                "counter_resets": r_resets + w_resets,
            }
        if net_rx_pts or net_tx_pts:
            rx_rate, rx_resets = _compute_counter_rate(net_rx_pts, max_step_s)
            tx_rate, tx_resets = _compute_counter_rate(net_tx_pts, max_step_s)
            total_resets += rx_resets + tx_resets
            row["net"] = {
                "unit": "bytes/s",
                "rx_bytes_per_sec": rx_rate,
                "tx_bytes_per_sec": tx_rate,
                "counter_resets": rx_resets + tx_resets,
            }

        if total_resets > 0:
            warnings.append(
                f"Контейнер {cname or cid} ({cid}): обнаружен сброс накопительных счётчиков ({total_resets} раз); "
                "скорость вычислена раздельно по непрерывным отрезкам."
            )

        rows.append(row)

    rows.sort(key=lambda r: (str(r["name"]), str(r["observed_from"]), str(r["container_id"])))

    return _attach_history_meta(
        "docker.container_resources",
        arguments,
        Observation(
            data=rows,
            period=window,
            warnings=_dedup_warnings(warnings),
            truncated=False,
        ),
        safe_coverage_bounds_from_evaluations((cov,)),
    )


__all__ = [
    "LoadedSource",
    "SourceParseIssue",
    "docker_container_events",
    "docker_container_resources",
    "host_auth_events",
    "host_backup_files",
    "host_dir_sizes",
    "host_load_peaks",
    "host_load_profile",
    "host_log_errors",
    "host_process_top",
    "host_sched_jobs",
    "host_service_events",
    "host_volumes_usage",
    "load_source_observations",
    "web_errors",
    "web_probes",
]
