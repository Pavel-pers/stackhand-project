"""Unified SFTP history reader: active + rotated archives, windowed waves, boundaries, and deduplication."""

from __future__ import annotations

import asyncio
import inspect
import json
import re
import sys
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import PurePosixPath
from typing import Any, Protocol, cast

from .._common import format_utc_iso, is_fatal_transport, is_finite_number
from .._context import HostRuntimeContext
from ..boundaries import (
    FileBoundary,
    ObservedSourceFile,
    SourceFileBoundaries,
    extract_new_bytes_beyond_boundary,
)
from ..observations import ParsedObservation, ParseIssue, parse_observation_stream
from ..profiles import (
    TOOLKIT_VERSION,
    is_archive_filename_for_src,
    rotation_archives_for_source,
)
from ..ssh import DirEntry, HostSession, TransportFailure
from ._common import MIN_PERIODIC_SAFETY_MARGIN_S, ts_to_dt

_MAX_CONCURRENT_SOURCE_READS = 8
_WINDOWED_NEXT_WAVE_SIZE = 4
_PERIODIC_AND_COUNTER_SOURCES: frozenset[str] = frozenset(
    {"cpu", "mem", "diskio", "gpu", "process", "web_probe", "container_resources", "volumes"}
)
_TELEGRAF_ARCHIVE_TS_RE = re.compile(r"\.(\d{4}-\d{2}-\d{2})-(\d+)\.jsonl\Z")
_SUFFIX_DIGITS_RE = re.compile(r"\.jsonl\.(\d+)\Z")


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
                loc += f", отметка {format_utc_iso(self.approx_start_ts)}"
            else:
                loc += f", участок {format_utc_iso(self.approx_start_ts)}–{format_utc_iso(self.approx_end_ts)}"
        elif self.approx_start_ts is not None:
            loc += f", после {format_utc_iso(self.approx_start_ts)}"
        elif self.approx_end_ts is not None:
            loc += f", до {format_utc_iso(self.approx_end_ts)}"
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
        return ts_to_dt(self.earliest_available_ts) if self.earliest_available_ts is not None else None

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
        if is_finite_number(ts) and float(ts) > 0:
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
                    if is_finite_number(raw_started) and float(raw_started) > 0:
                        ev_ts = float(raw_started)
                if ev_ts < install_ts:
                    continue

        kept_obs.append(item)
        kept_files.append(fname)

    return kept_obs, kept_files


def detect_uncertain_cross_file_repeats(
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
            span = format_utc_iso(uncertain_times[0])
        else:
            span = f"{format_utc_iso(uncertain_times[0])}–{format_utc_iso(uncertain_times[-1])}"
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
        if is_finite_number(raw_started) and float(raw_started) > 0:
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
    if not is_finite_number(safety_margin_s) or float(safety_margin_s) < 0:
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
        if is_fatal_transport(exc):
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
        effective_margin_s = max(float(safety_margin_s), step_s * 2.0, MIN_PERIODIC_SAFETY_MARGIN_S)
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
            if isinstance(res, TransportFailure) and is_fatal_transport(res):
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


class SourceLoader(Protocol):
    """Callable protocol matching ``load_source_observations`` for dynamic package lookup."""

    async def __call__(
        self,
        session: HostSession,
        src: str,
        context: HostRuntimeContext,
        *,
        required: bool = ...,
        supported_versions: Sequence[str] = ...,
        dir_cache: dict[str, list[DirEntry]] | None = ...,
        window_start_ts: float | None = ...,
        window_end_ts: float | None = ...,
        safety_margin_s: float = ...,
        _dir_lock: asyncio.Lock | None = ...,
        _dir_errors: dict[str, TransportFailure] | None = ...,
    ) -> LoadedSource: ...


_ORIGINAL_LOADER: SourceLoader = load_source_observations


def resolve_source_loader() -> SourceLoader:
    """Resolve ``load_source_observations`` through ``stackhand.handles.history`` when monkeypatched."""
    pkg = sys.modules.get(__package__ or "")
    if pkg is not None:
        pkg_loader = getattr(pkg, "load_source_observations", None)
        if callable(pkg_loader) and pkg_loader is not _ORIGINAL_LOADER:
            return cast(SourceLoader, pkg_loader)
    return load_source_observations


__all__ = [
    "LoadedSource",
    "SourceLoader",
    "SourceParseIssue",
    "detect_uncertain_cross_file_repeats",
    "load_source_observations",
    "resolve_source_loader",
]
