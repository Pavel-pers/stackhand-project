"""H07. Telegraf JSONL observation parser, coverage evaluator, manifest readiness verifier, and volume projector.

Shared foundation for:
- H-P4 (`H-P4-T01`–`H-P4-T09` verification & live `clean-probe` validation),
- H-P5 (all 14 Type A historical handles),
- H-P6 (installer/uninstaller readiness receipts per ``docs/canon/contracts/toolkit-lifecycle.md``).
"""

from __future__ import annotations

import json
import math
import time
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from types import MappingProxyType
from typing import Any, Literal, TypeGuard

from .probe import (
    FirstRecordEvidence,
    ObservedSourceFile,
    SourceFileBoundaries,
    extract_new_bytes_beyond_boundary,
)
from .profiles import (
    ROTATION_INTERVAL_SECONDS,
    ROTATION_MAX_SIZE_BYTES,
    TOOLKIT_VERSION,
    VOLUME_TARGET_MAX_MB_MONTH,
    VOLUME_TARGET_MIN_MB_MONTH,
    ExcludedSource,
    SourceManifestEntry,
    ToolkitManifest,
    rotation_archives_for_source,
)

ParseIssueKind = Literal["malformed_json", "schema_error", "unsupported_version"]
CoverageState = Literal["open", "advance", "gap"]
LimitingThreshold = Literal["time_24h", "size_4mib"]

_MIB = 1024.0 * 1024.0
_SECONDS_PER_DAY = 86_400.0
_STATE_SORT_ORDER: Mapping[str, int] = MappingProxyType({"advance": 0, "gap": 1, "open": 2})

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
_GPU_FIELDS = frozenset(
    {
        "utilization_gpu",
        "utilization_memory",
        "gpu_busy_percent",
        "memory_used",
        "memory_total",
        "memory_free",
        "temperature_gpu",
        "power_draw",
    }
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


def _is_finite_number(value: Any) -> TypeGuard[int | float]:
    return not isinstance(value, bool) and isinstance(value, (int, float)) and math.isfinite(float(value))


def _is_non_empty_str(value: Any) -> TypeGuard[str]:
    return isinstance(value, str) and bool(value.strip())


def _to_unix_seconds(value: float | datetime, label: str) -> float:
    if isinstance(value, datetime):
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError(f"{label} должен быть datetime с часовым поясом.")
        return value.astimezone(UTC).timestamp()
    if _is_finite_number(value):
        return float(value)
    raise TypeError(f"{label} должен быть числом Unix UTC или timezone-aware datetime.")


def _format_utc_iso(ts: float) -> str:
    dt = datetime.fromtimestamp(float(ts), tz=UTC)
    if dt.microsecond == 0:
        return dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    return dt.isoformat().replace("+00:00", "Z")


# ---------------------------------------------------------------------------
# JSONL Parsing
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ParseIssue:
    """Single JSONL line parsing, schema, or unsupported-version diagnostic."""

    line_number: int
    kind: ParseIssueKind
    detail: str
    raw_line: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "line_number": self.line_number,
            "kind": self.kind,
            "detail": self.detail,
        }


@dataclass(frozen=True)
class ParsedObservation:
    """Validated Telegraf JSONL observation (domain observation or ``coverage`` service record)."""

    raw_line: str
    name: str
    kind: str
    src: str
    v: str
    tags: Mapping[str, str]
    fields: Mapping[str, Any]
    timestamp: float
    site: str | None = None
    target: str | None = None
    input_id: str | None = None
    record_class: str | None = None
    coverage_state: CoverageState | None = None
    coverage_from: float | None = None
    coverage_through: float | None = None
    coverage_position: str | None = None
    coverage_reason: str | None = None
    event_ts: float | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "tags", MappingProxyType(dict(self.tags)))
        object.__setattr__(self, "fields", MappingProxyType(dict(self.fields)))

    @property
    def is_coverage(self) -> bool:
        return self.record_class == "coverage"

    @property
    def is_domain(self) -> bool:
        return not self.is_coverage

    @property
    def effective_ts(self) -> float:
        """Original event timestamp when preserved on imported events, else record timestamp."""
        return self.event_ts if self.event_ts is not None else self.timestamp

    @property
    def source_pos(self) -> str | None:
        for key in ("source_pos", "cursor"):
            val = self.fields.get(key)
            if _is_non_empty_str(val):
                return val
        return None

    def to_raw_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "tags": dict(self.tags),
            "fields": dict(self.fields),
            "timestamp": int(self.timestamp) if float(self.timestamp).is_integer() else self.timestamp,
        }


@dataclass(frozen=True)
class StreamParseResult:
    """Parsed observations and line-level issues from a JSONL stream."""

    observations: tuple[ParsedObservation, ...]
    issues: tuple[ParseIssue, ...]


def parse_observation_line(
    raw_line: str,
    *,
    line_number: int = 1,
    supported_versions: Sequence[str] = (TOOLKIT_VERSION,),
) -> tuple[ParsedObservation | None, ParseIssue | None]:
    """Parse and strictly validate a single Telegraf JSONL observation line."""
    stripped = raw_line.strip()
    if not stripped:
        return None, ParseIssue(line_number, "schema_error", "Пустая строка наблюдения.", raw_line)

    try:
        decoded = json.loads(stripped)
    except json.JSONDecodeError as exc:
        return None, ParseIssue(line_number, "malformed_json", f"Некорректный JSON: {exc.msg}.", stripped)

    if not isinstance(decoded, dict):
        return None, ParseIssue(line_number, "malformed_json", "Строка JSONL должна быть JSON-объектом.", stripped)

    name = decoded.get("name")
    tags = decoded.get("tags")
    fields = decoded.get("fields")
    timestamp = decoded.get("timestamp")

    if not _is_non_empty_str(name):
        return None, ParseIssue(line_number, "schema_error", "Отсутствует непустое поле name.", stripped)
    if not isinstance(tags, dict):
        return None, ParseIssue(line_number, "schema_error", "Отсутствует объект tags.", stripped)
    if not isinstance(fields, dict) or not fields:
        return None, ParseIssue(line_number, "schema_error", "Отсутствует непустой объект fields.", stripped)
    if not _is_finite_number(timestamp) or float(timestamp) <= 0:
        return None, ParseIssue(
            line_number, "schema_error", "Поле timestamp должно быть положительным числом Unix UTC.", stripped
        )

    normalized_tags: dict[str, str] = {}
    for tk, tv in tags.items():
        if not isinstance(tk, str) or not isinstance(tv, str):
            return None, ParseIssue(
                line_number, "schema_error", f"Тег {tk!r} должен иметь строковое имя и строковое значение.", stripped
            )
        normalized_tags[tk] = tv

    for req_tag in ("kind", "src", "v"):
        if not _is_non_empty_str(normalized_tags.get(req_tag)):
            return None, ParseIssue(
                line_number, "schema_error", f"Отсутствует обязательный непустой тег tags.{req_tag}.", stripped
            )

    kind = normalized_tags["kind"]
    src = normalized_tags["src"]
    v = normalized_tags["v"]

    if v not in supported_versions:
        return None, ParseIssue(
            line_number,
            "unsupported_version",
            f"Неподдерживаемая версия тулкита v={v!r} на метке {_format_utc_iso(float(timestamp))} "
            f"(поддерживаются: {', '.join(supported_versions)}).",
            stripped,
        )

    site = normalized_tags.get("site") if _is_non_empty_str(normalized_tags.get("site")) else None
    target = normalized_tags.get("target") if _is_non_empty_str(normalized_tags.get("target")) else None
    input_id = normalized_tags.get("input") if _is_non_empty_str(normalized_tags.get("input")) else None

    record_class_raw = fields.get("record_class")
    record_class: str | None = str(record_class_raw) if _is_non_empty_str(record_class_raw) else None
    cov_state: CoverageState | None = None
    cov_from: float | None = None
    cov_through: float | None = None
    cov_position: str | None = None
    cov_reason: str | None = None
    event_ts: float | None = None

    if record_class == "coverage":
        raw_state = fields.get("state")
        if raw_state not in ("open", "advance", "gap"):
            return None, ParseIssue(
                line_number, "schema_error", f"Некорректное состояние coverage fields.state={raw_state!r}.", stripped
            )
        raw_from = fields.get("from")
        raw_through = fields.get("through")
        if not _is_finite_number(raw_from) or not _is_finite_number(raw_through):
            return None, ParseIssue(
                line_number, "schema_error", "В служебной строке coverage обязательны числовые fields.from и fields.through.", stripped
            )
        if float(raw_from) <= 0 or float(raw_through) <= 0 or float(raw_from) > float(raw_through):
            return None, ParseIssue(
                line_number, "schema_error", "В coverage должно выполняться 0 < fields.from <= fields.through.", stripped
            )
        cov_state = raw_state
        cov_from = float(raw_from)
        cov_through = float(raw_through)

        raw_pos = fields.get("position")
        cov_position = raw_pos if _is_non_empty_str(raw_pos) else None
        raw_reason = fields.get("reason")
        cov_reason = raw_reason if _is_non_empty_str(raw_reason) else None

        if cov_state == "open":
            if cov_from != cov_through:
                return None, ParseIssue(
                    line_number, "schema_error", "В coverage/open должно выполняться fields.from == fields.through.", stripped
                )
            if cov_position is None:
                return None, ParseIssue(
                    line_number, "schema_error", "В coverage/open обязательно непустое поле fields.position.", stripped
                )
        elif cov_state == "advance":
            if cov_position is None:
                return None, ParseIssue(
                    line_number, "schema_error", "В coverage/advance обязательно непустое поле fields.position.", stripped
                )
        elif cov_state == "gap" and cov_reason is None:
            return None, ParseIssue(
                line_number, "schema_error", "В coverage/gap обязательно непустое поле fields.reason.", stripped
            )
    else:
        raw_ev_ts = fields.get("event_ts")
        if _is_finite_number(raw_ev_ts) and float(raw_ev_ts) > 0:
            event_ts = float(raw_ev_ts)

    obs = ParsedObservation(
        raw_line=stripped,
        name=name,
        kind=kind,
        src=src,
        v=v,
        tags=normalized_tags,
        fields=fields,
        timestamp=float(timestamp),
        site=site,
        target=target,
        input_id=input_id,
        record_class=record_class,
        coverage_state=cov_state,
        coverage_from=cov_from,
        coverage_through=cov_through,
        coverage_position=cov_position,
        coverage_reason=cov_reason,
        event_ts=event_ts,
    )
    return obs, None


def parse_observation_stream(
    lines: Iterable[str],
    *,
    supported_versions: Sequence[str] = (TOOLKIT_VERSION,),
) -> StreamParseResult:
    """Parse a stream of JSONL lines, ignoring blank lines and returning observations + issues."""
    observations: list[ParsedObservation] = []
    issues: list[ParseIssue] = []
    for idx, line in enumerate(lines, start=1):
        if not line.strip():
            continue
        obs, issue = parse_observation_line(line, line_number=idx, supported_versions=supported_versions)
        if obs is not None:
            observations.append(obs)
        if issue is not None:
            issues.append(issue)
    return StreamParseResult(observations=tuple(observations), issues=tuple(issues))


# ---------------------------------------------------------------------------
# Event & Periodic Coverage Evaluation
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class CoverageInterval:
    """Half-open UTC time interval ``[start, end)`` in Unix seconds."""

    start: float
    end: float

    def __post_init__(self) -> None:
        if not _is_finite_number(self.start) or not _is_finite_number(self.end) or self.end < self.start:
            raise ValueError(f"Некорректный интервал покрытия [{self.start}, {self.end}).")

    @property
    def duration_s(self) -> float:
        return self.end - self.start

    def to_dict(self) -> dict[str, Any]:
        return {
            "start": _format_utc_iso(self.start),
            "end": _format_utc_iso(self.end),
            "start_unix": self.start,
            "end_unix": self.end,
        }


@dataclass(frozen=True)
class CoverageGap:
    """Recorded coverage loss (``coverage/gap``) with mandatory reason."""

    start: float
    end: float
    reason: str
    src: str | None = None
    site: str | None = None
    target: str | None = None
    input_id: str | None = None

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "start": _format_utc_iso(self.start),
            "end": _format_utc_iso(self.end),
            "reason": self.reason,
        }
        if self.src is not None:
            payload["src"] = self.src
        if self.site is not None:
            payload["site"] = self.site
        if self.target is not None:
            payload["target"] = self.target
        if self.input_id is not None:
            payload["input"] = self.input_id
        return payload


@dataclass(frozen=True)
class CoverageEvaluation:
    """Evaluated coverage over ``[window_start, window_end)`` with separated domain events and warnings."""

    window_start: float
    window_end: float
    full_coverage: bool
    covered_intervals: tuple[CoverageInterval, ...]
    uncovered_intervals: tuple[CoverageInterval, ...]
    gaps: tuple[CoverageGap, ...]
    domain_events: tuple[ParsedObservation, ...]
    coverage_records: tuple[ParsedObservation, ...]
    warnings: tuple[str, ...]

    @property
    def covered_seconds(self) -> float:
        return sum(iv.duration_s for iv in self.covered_intervals)

    @property
    def coverage_ratio(self) -> float:
        total = self.window_end - self.window_start
        return (self.covered_seconds / total) if total > 0 else 0.0


def _complement_intervals(
    window_start: float,
    window_end: float,
    covered: Sequence[CoverageInterval],
) -> tuple[CoverageInterval, ...]:
    if not covered:
        return (CoverageInterval(window_start, window_end),)
    uncovered: list[CoverageInterval] = []
    cursor = window_start
    for iv in sorted(covered, key=lambda x: (x.start, x.end)):
        if iv.start > cursor:
            uncovered.append(CoverageInterval(cursor, iv.start))
        cursor = max(cursor, iv.end)
    if cursor < window_end:
        uncovered.append(CoverageInterval(cursor, window_end))
    return tuple(uncovered)


def _intersect_segment_lists(
    a: Sequence[CoverageInterval],
    b: Sequence[CoverageInterval],
) -> list[CoverageInterval]:
    out: list[CoverageInterval] = []
    for iv_a in a:
        for iv_b in b:
            s = max(iv_a.start, iv_b.start)
            e = min(iv_a.end, iv_b.end)
            if e > s:
                out.append(CoverageInterval(s, e))
    return out


def _build_single_stream_segments(
    stream_records: Sequence[ParsedObservation],
    window_start: float,
    window_end: float,
) -> tuple[list[CoverageInterval], list[CoverageGap]]:
    """Build non-merged continuous segments and gaps for a single logical event stream."""
    indexed = list(enumerate(stream_records))
    indexed.sort(
        key=lambda pair: (
            pair[1].coverage_from if pair[1].coverage_from is not None else pair[1].timestamp,
            pair[1].coverage_through if pair[1].coverage_through is not None else pair[1].timestamp,
            _STATE_SORT_ORDER.get(pair[1].coverage_state or "", 9),
            pair[0],
        )
    )

    raw_segments: list[tuple[float, float]] = []
    gaps: list[CoverageGap] = []
    current_seg: tuple[float, float] | None = None

    for _idx, rec in indexed:
        state = rec.coverage_state
        c_from = rec.coverage_from
        c_through = rec.coverage_through
        if state is None or c_from is None or c_through is None:
            continue

        if state == "open":
            # A new `open` starts a distinct segment; it NEVER stitches across prior silence or gap.
            if current_seg is not None and current_seg[1] > current_seg[0]:
                raw_segments.append(current_seg)
            current_seg = (c_from, c_through)
        elif state == "advance":
            if c_through <= c_from:
                continue
            if current_seg is not None and current_seg[0] <= c_from <= current_seg[1]:
                current_seg = (current_seg[0], max(current_seg[1], c_through))
            else:
                if current_seg is not None and current_seg[1] > current_seg[0]:
                    raw_segments.append(current_seg)
                current_seg = (c_from, c_through)
        elif state == "gap":
            if current_seg is not None and current_seg[1] > current_seg[0]:
                raw_segments.append(current_seg)
            current_seg = None
            gaps.append(
                CoverageGap(
                    start=c_from,
                    end=c_through,
                    reason=rec.coverage_reason or "Разрыв наблюдения источника.",
                    src=rec.src,
                    site=rec.site,
                    target=rec.target,
                    input_id=rec.input_id,
                )
            )

    if current_seg is not None and current_seg[1] > current_seg[0]:
        raw_segments.append(current_seg)

    # Clip segments to [window_start, window_end) WITHOUT merging across distinct segments!
    clipped_segments: list[CoverageInterval] = []
    for seg_s, seg_e in raw_segments:
        cs = max(seg_s, window_start)
        ce = min(seg_e, window_end)
        if ce > cs:
            clipped_segments.append(CoverageInterval(cs, ce))

    # Filter gaps affecting the window (including point-gaps strictly inside the window)
    window_gaps: list[CoverageGap] = []
    for gap in gaps:
        if gap.end > gap.start:
            if gap.end > window_start and gap.start < window_end:
                window_gaps.append(gap)
        else:
            # Point gap (from == through): breaks continuity if inside (window_start, window_end)
            # OR right at the end of a covered prefix before uncovered remainder.
            if window_start < gap.start < window_end or (
                gap.start in (window_start, window_end)
                and not (
                    len(clipped_segments) == 1
                    and clipped_segments[0].start == window_start
                    and clipped_segments[0].end == window_end
                )
            ):
                window_gaps.append(gap)

    return clipped_segments, window_gaps


def evaluate_event_coverage(
    records: Sequence[ParsedObservation],
    window_start: float | datetime,
    window_end: float | datetime,
    *,
    src: str | None = None,
    site: str | None = None,
    target: str | None = None,
    input_id: str | None = None,
    parse_issues: Sequence[ParseIssue] = (),
) -> CoverageEvaluation:
    """Evaluate event-stream coverage over ``[window_start, window_end)``.

    Enforces:
    - Service ``coverage`` lines are strictly excluded from ``domain_events``.
    - Contiguous ``advance`` segments are clipped to ``[window_start, window_end)`` even when
      ``timestamp >= window_end``.
    - Any ``gap`` (including point-gap) or unannounced break splits segments; a new ``open`` after
      ``gap`` starts a separate non-contiguous segment and NEVER restores continuity retroactively.
    - Duplicate domain events sharing ``source_pos`` across rotated archives are deduplicated;
      distinct events with identical timestamps/text and different positions are preserved.
    """
    w_start = _to_unix_seconds(window_start, "window_start")
    w_end = _to_unix_seconds(window_end, "window_end")
    if w_end <= w_start:
        raise ValueError("window_end должен быть строго больше window_start.")

    filtered = [
        rec
        for rec in records
        if (src is None or rec.src == src)
        and (site is None or rec.site == site)
        and (target is None or rec.target == target)
        and (input_id is None or rec.input_id == input_id)
    ]

    # Separate domain events vs coverage rows, deduplicating archive overlaps by source_pos
    raw_domain = [rec for rec in filtered if rec.is_domain and w_start <= rec.effective_ts < w_end]
    seen_pos: set[tuple[str, str | None, str | None, str | None, str]] = set()
    domain_events: list[ParsedObservation] = []
    for rec in raw_domain:
        pos = rec.source_pos
        if pos is not None:
            dedup_key = (rec.src, rec.site, rec.target, rec.input_id, pos)
            if dedup_key in seen_pos:
                continue
            seen_pos.add(dedup_key)
        domain_events.append(rec)
    domain_events.sort(key=lambda r: (r.effective_ts, r.timestamp))

    cov_records = [rec for rec in filtered if rec.is_coverage]

    # Group coverage records by stream identity so multi-stream inputs never mask one another
    by_stream: dict[tuple[str, str | None, str | None, str | None], list[ParsedObservation]] = {}
    for rec in cov_records:
        key = (rec.src, rec.site, rec.target, rec.input_id)
        by_stream.setdefault(key, []).append(rec)

    all_gaps: list[CoverageGap] = []
    combined_segments: list[CoverageInterval] | None = None
    for stream_recs in by_stream.values():
        segs, stream_gaps = _build_single_stream_segments(stream_recs, w_start, w_end)
        all_gaps.extend(stream_gaps)
        if combined_segments is None:
            combined_segments = segs
        else:
            combined_segments = _intersect_segment_lists(combined_segments, segs)

    covered = tuple(combined_segments or ())
    uncovered = _complement_intervals(w_start, w_end, covered)

    warnings: list[str] = []
    has_unsupported_version = any(issue.kind == "unsupported_version" for issue in parse_issues)
    if parse_issues:
        for issue in parse_issues:
            warnings.append(f"Строка {issue.line_number}: {issue.detail}")

    for gap in all_gaps:
        if gap.start == gap.end:
            warnings.append(
                f"Разрыв наблюдения на отметке {_format_utc_iso(gap.start)}: {gap.reason}"
            )
        else:
            warnings.append(
                f"Разрыв наблюдения за {_format_utc_iso(gap.start)}–{_format_utc_iso(gap.end)}: {gap.reason}"
            )

    if not cov_records:
        warnings.append(
            f"Нет служебных записей покрытия (coverage) за окно "
            f"{_format_utc_iso(w_start)}–{_format_utc_iso(w_end)}; непрерывность не подтверждена."
        )
    elif uncovered:
        for iv in uncovered:
            warnings.append(
                f"Непокрытый участок окна: {_format_utc_iso(iv.start)}–{_format_utc_iso(iv.end)}."
            )
    elif len(covered) > 1 and not all_gaps:
        warnings.append(
            "Покрытие окна состоит из нескольких несмежных участков без подтверждения непрерывности."
        )

    full_coverage = (
        len(covered) == 1
        and covered[0].start == w_start
        and covered[0].end == w_end
        and len(uncovered) == 0
        and len(all_gaps) == 0
        and not has_unsupported_version
    )

    return CoverageEvaluation(
        window_start=w_start,
        window_end=w_end,
        full_coverage=full_coverage,
        covered_intervals=covered,
        uncovered_intervals=uncovered,
        gaps=tuple(all_gaps),
        domain_events=tuple(domain_events),
        coverage_records=tuple(cov_records),
        warnings=tuple(warnings),
    )


def evaluate_periodic_coverage(
    records: Sequence[ParsedObservation],
    window_start: float | datetime,
    window_end: float | datetime,
    *,
    expected_step_s: float,
    tolerance_factor: float = 1.5,
    src: str | None = None,
    site: str | None = None,
    target: str | None = None,
    parse_issues: Sequence[ParseIssue] = (),
) -> CoverageEvaluation:
    """Evaluate periodic metric/snapshot coverage over ``[window_start, window_end)``."""
    w_start = _to_unix_seconds(window_start, "window_start")
    w_end = _to_unix_seconds(window_end, "window_end")
    if w_end <= w_start:
        raise ValueError("window_end должен быть строго больше window_start.")
    if not _is_finite_number(expected_step_s) or float(expected_step_s) <= 0:
        raise ValueError("expected_step_s должен быть положительным числом секунд.")
    if not _is_finite_number(tolerance_factor) or float(tolerance_factor) < 1.0:
        raise ValueError("tolerance_factor должен быть не меньше 1.0.")

    step = float(expected_step_s)
    max_step = step * float(tolerance_factor)

    domain_events = sorted(
        (
            rec
            for rec in records
            if rec.is_domain
            and w_start <= rec.effective_ts < w_end
            and (src is None or rec.src == src)
            and (site is None or rec.site == site)
            and (target is None or rec.target == target)
        ),
        key=lambda r: (r.effective_ts, r.timestamp),
    )

    warnings: list[str] = [f"Строка {i.line_number}: {i.detail}" for i in parse_issues]
    has_unsupported_version = any(i.kind == "unsupported_version" for i in parse_issues)

    if not domain_events:
        warnings.append(
            f"Нет периодических наблюдений за окно {_format_utc_iso(w_start)}–{_format_utc_iso(w_end)}."
        )
        return CoverageEvaluation(
            window_start=w_start,
            window_end=w_end,
            full_coverage=False,
            covered_intervals=(),
            uncovered_intervals=(CoverageInterval(w_start, w_end),),
            gaps=(),
            domain_events=(),
            coverage_records=(),
            warnings=tuple(warnings),
        )

    timestamps = sorted({rec.effective_ts for rec in domain_events})
    segments: list[CoverageInterval] = []
    gaps: list[CoverageGap] = []

    seg_start = w_start if (timestamps[0] - w_start) <= step else timestamps[0]
    if seg_start > w_start:
        warnings.append(
            f"Начало окна не покрыто периодическими замерами: "
            f"{_format_utc_iso(w_start)}–{_format_utc_iso(seg_start)}."
        )

    prev = timestamps[0]
    for ts in timestamps[1:]:
        if (ts - prev) > max_step:
            if prev > seg_start:
                segments.append(CoverageInterval(seg_start, prev))
            reason = (
                f"Пропуск периодических замеров более {max_step:g} с "
                f"(фактический интервал {ts - prev:g} с)."
            )
            gaps.append(CoverageGap(start=prev, end=ts, reason=reason, src=src, site=site, target=target))
            warnings.append(
                f"Разрыв периодического ряда {_format_utc_iso(prev)}–{_format_utc_iso(ts)}: {reason}"
            )
            seg_start = ts
        prev = ts

    seg_end = w_end if (w_end - prev) <= step else prev
    if seg_end > seg_start:
        segments.append(CoverageInterval(seg_start, seg_end))
    if seg_end < w_end:
        warnings.append(
            f"Конец окна не покрыт периодическими замерами: "
            f"{_format_utc_iso(seg_end)}–{_format_utc_iso(w_end)}."
        )

    covered = tuple(segments)
    uncovered = _complement_intervals(w_start, w_end, covered)
    full_coverage = (
        len(covered) == 1
        and covered[0].start == w_start
        and covered[0].end == w_end
        and len(uncovered) == 0
        and len(gaps) == 0
        and not has_unsupported_version
    )

    return CoverageEvaluation(
        window_start=w_start,
        window_end=w_end,
        full_coverage=full_coverage,
        covered_intervals=covered,
        uncovered_intervals=uncovered,
        gaps=tuple(gaps),
        domain_events=tuple(domain_events),
        coverage_records=(),
        warnings=tuple(warnings),
    )


# ---------------------------------------------------------------------------
# Manifest Readiness Verification (H-P4-T02..T06 & H-P6 consumer contract)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ManifestReadinessResult:
    """Aggregate readiness verification across every mandatory entry in a ``ToolkitManifest``."""

    ready: bool
    evidences: tuple[FirstRecordEvidence, ...]
    missing_entries: tuple[SourceManifestEntry, ...]
    blocked_entries: tuple[SourceManifestEntry, ...]
    excluded_sources: tuple[ExcludedSource, ...]

    @property
    def receipt_records(self) -> tuple[dict[str, Any], ...]:
        """Return ``toolkit-lifecycle.md`` receipt ``records`` entries."""
        return tuple(ev.to_receipt_record() for ev in self.evidences)

    def to_dict(self) -> dict[str, Any]:
        return {
            "ready": self.ready,
            "evidences": [ev.to_dict() for ev in self.evidences],
            "receipt_records": list(self.receipt_records),
            "missing_entries": [e.to_dict() for e in self.missing_entries],
            "blocked_entries": [e.to_dict() for e in self.blocked_entries],
            "excluded_sources": [x.to_dict() for x in self.excluded_sources],
        }


def _matches_entry_tags(obs: ParsedObservation, entry: SourceManifestEntry) -> bool:
    if obs.kind != entry.kind or obs.src != entry.src or obs.v != entry.v:
        return False
    if entry.site is not None and obs.site != entry.site:
        return False
    if entry.target is not None and obs.target != entry.target:
        return False
    return not (entry.input_id is not None and obs.input_id != entry.input_id)


def _validate_entry_periodic_observation(obs: ParsedObservation, entry: SourceManifestEntry) -> bool:
    if obs.is_coverage:
        return False
    fields = obs.fields

    if entry.src == "cpu":
        # H-P4-T04: percentage CPU requires 2nd comparable sample (usage_* in 0..100).
        return any(
            _is_finite_number(fields.get(k)) and 0.0 <= float(fields[k]) <= 100.0
            for k in _CPU_PERCENT_FIELDS
        )

    if entry.src == "mem":
        return any(_is_finite_number(fields.get(k)) for k in _MEM_FIELDS)

    if entry.src == "diskio":
        return any(_is_finite_number(fields.get(k)) for k in _DISKIO_FIELDS)

    if entry.src == "gpu":
        return any(_is_finite_number(fields.get(k)) for k in _GPU_FIELDS)

    if entry.src == "volumes":
        return any(_is_finite_number(fields.get(k)) for k in _VOLUME_FIELDS)

    if entry.src == "dirs":
        return any(_is_finite_number(fields.get(k)) for k in ("size_bytes", "size", "count", "logical_bytes"))

    if entry.src == "process":
        return any(_is_finite_number(val) for key, val in fields.items() if key != "record_class")

    if entry.src == "jobs":
        if isinstance(fields.get("jobs"), list):
            return True
        if _is_finite_number(fields.get("jobs_count")) and float(fields["jobs_count"]) >= 0:
            return True
        if isinstance(fields.get("jobs_json"), str):
            try:
                return isinstance(json.loads(fields["jobs_json"]), list)
            except json.JSONDecodeError:
                return False
        return False

    if entry.src == "backup_files":
        # H-P4-T04: readable empty dir emits status="ok" & file_count=0; unreadable dir emits no valid snapshot.
        if fields.get("status") != "ok":
            return False
        if _is_finite_number(fields.get("file_count")) and float(fields["file_count"]) >= 0:
            return True
        if isinstance(fields.get("files_json"), str):
            try:
                return isinstance(json.loads(fields["files_json"]), list)
            except json.JSONDecodeError:
                return False
        return False

    if entry.src == "web_probe":
        return any(
            k in fields and (_is_finite_number(fields[k]) or _is_non_empty_str(fields[k]))
            for k in _WEB_PROBE_FIELDS
        )

    if entry.src == "container_resources":
        # Empty Docker Engine requires fresh `docker` metric with `n_containers >= 0` (NOT just n_containers_running=0).
        if obs.name == "docker":
            n_containers = fields.get("n_containers")
            return _is_finite_number(n_containers) and float(n_containers) >= 0
        if obs.name == "docker_container_status":
            return any(
                _is_finite_number(val) or isinstance(val, bool) or _is_non_empty_str(val)
                for val in fields.values()
            )
        if (
            obs.name in _DOCKER_CONTAINER_MEASUREMENTS
            or _is_non_empty_str(obs.tags.get("container_name"))
            or _is_non_empty_str(obs.tags.get("container_id"))
        ):
            return any(_is_finite_number(val) for val in fields.values())
        return False

    return any(_is_finite_number(v) or _is_non_empty_str(v) for v in fields.values())


def _lookup_boundary(
    boundaries: Mapping[str, SourceFileBoundaries],
    entry: SourceManifestEntry,
) -> SourceFileBoundaries | None:
    if entry.src in boundaries:
        return boundaries[entry.src]
    if entry.file_path in boundaries:
        return boundaries[entry.file_path]
    return None


def _lookup_observed_files(
    files_by_path: Mapping[str, Sequence[ObservedSourceFile] | ObservedSourceFile],
    entry: SourceManifestEntry,
) -> tuple[ObservedSourceFile, ...]:
    collected: list[ObservedSourceFile] = []
    seen_ids: set[int] = set()
    for key in (entry.file_path, entry.src):
        val = files_by_path.get(key)
        if val is None:
            continue
        items = (val,) if isinstance(val, ObservedSourceFile) else tuple(val)
        for item in items:
            if id(item) not in seen_ids:
                seen_ids.add(id(item))
                collected.append(item)
    return tuple(collected)


def verify_manifest_readiness(
    manifest: ToolkitManifest,
    boundaries: Mapping[str, SourceFileBoundaries],
    files_by_path: Mapping[str, Sequence[ObservedSourceFile] | ObservedSourceFile],
    *,
    now_mono_s: float | None = None,
) -> ManifestReadinessResult:
    """Verify first valid new-instance records beyond ``boundaries`` for every entry in ``manifest``.

    Enforces:
    - ``H-P4-T02``: ``readiness_blocked`` entries (e.g. unreadable detected GPU) ALWAYS block ``ready``.
    - ``H-P4-T03``: old pre-boundary lines and renamed same-version archives are rejected.
    - ``H-P4-T04``: ``cpu`` requires 2nd percentage sample; readable empty ``backup_files`` passes,
      unreadable dir stays missing.
    - ``H-P4-T05``: quiet event streams confirmed by ``coverage/open`` or domain event (not ``advance``/``gap``).
    - ``H-P4-T06``: duplicate evidences for one ``site``/``input`` NEVER satisfy another input.
    """
    mono = time.monotonic() if now_mono_s is None else float(now_mono_s)

    parsed_by_src: dict[str, list[tuple[str, int, ParsedObservation]]] = {}
    for src in manifest.active_sources:
        sample_entry = manifest.entries_for_src(src)[0]
        pre_src = _lookup_boundary(boundaries, sample_entry)
        obs_files = _lookup_observed_files(files_by_path, sample_entry)
        parsed_rows: list[tuple[str, int, ParsedObservation]] = []

        for obs_file in obs_files:
            new_bytes, base_offset = extract_new_bytes_beyond_boundary(obs_file, pre_src)
            if not new_bytes:
                continue
            rel_offset = 0
            for raw_line in new_bytes.splitlines(keepends=True):
                line_offset = base_offset + rel_offset
                rel_offset += len(raw_line)
                stripped = raw_line.strip()
                if not stripped:
                    continue
                try:
                    text = stripped.decode("utf-8")
                except UnicodeDecodeError:
                    continue
                parsed, _issue = parse_observation_line(
                    text, supported_versions=(manifest.toolkit_version,)
                )
                if parsed is not None:
                    parsed_rows.append((obs_file.boundary.path, line_offset, parsed))
        parsed_by_src[src] = parsed_rows

    evidences: list[FirstRecordEvidence] = []
    missing_entries: list[SourceManifestEntry] = []
    blocked_entries: list[SourceManifestEntry] = []

    for entry in manifest.entries:
        if entry.readiness_blocked:
            blocked_entries.append(entry)
            missing_entries.append(entry)
            continue

        matched_ev: FirstRecordEvidence | None = None
        for file_path, byte_offset, obs in parsed_by_src.get(entry.src, ()):
            if not _matches_entry_tags(obs, entry):
                continue

            record_kind: Literal["periodic", "event", "coverage_open"] | None = None
            if entry.mode == "periodic":
                if _validate_entry_periodic_observation(obs, entry):
                    record_kind = "periodic"
            else:
                if obs.is_coverage:
                    if obs.coverage_state == "open":
                        record_kind = "coverage_open"
                elif any(_is_finite_number(v) or _is_non_empty_str(v) for v in obs.fields.values()):
                    record_kind = "event"

            if record_kind is None:
                continue

            matched_ev = FirstRecordEvidence(
                requirement_id=entry.entry_id,
                profile=entry.profile,
                src=entry.src,
                kind=entry.kind,
                v=entry.v,
                observed=_format_utc_iso(obs.effective_ts),
                new_write=True,
                record_kind=record_kind,
                confirmed_mono_s=mono,
                file_path=file_path,
                byte_offset=byte_offset,
                raw_record=obs.to_raw_dict(),
                site=entry.site,
                target=entry.target,
                input=entry.input_id,
            )
            break

        if matched_ev is not None:
            evidences.append(matched_ev)
        else:
            missing_entries.append(entry)

    ready = len(missing_entries) == 0 and len(blocked_entries) == 0
    return ManifestReadinessResult(
        ready=ready,
        evidences=tuple(evidences),
        missing_entries=tuple(missing_entries),
        blocked_entries=tuple(blocked_entries),
        excluded_sources=manifest.excluded,
    )


# ---------------------------------------------------------------------------
# Monthly Volume & Retention Depth Projection (H-P4-T08)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class SourceVolumeProjection:
    """Projected byte rate, monthly volume, and effective retention depth for one ``src``."""

    src: str
    measured_bytes: int
    bytes_per_second: float
    mb_per_day: float
    mb_per_month: float
    max_archives: int
    limiting_threshold: LimitingThreshold
    effective_rotation_period_s: float
    estimated_depth_days: float
    depth_less_than_archive_days: bool
    max_disk_footprint_mb: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "src": self.src,
            "measured_bytes": self.measured_bytes,
            "bytes_per_second": round(self.bytes_per_second, 6),
            "mb_per_day": round(self.mb_per_day, 4),
            "mb_per_month": round(self.mb_per_month, 4),
            "max_archives": self.max_archives,
            "limiting_threshold": self.limiting_threshold,
            "effective_rotation_period_s": round(self.effective_rotation_period_s, 2),
            "estimated_depth_days": round(self.estimated_depth_days, 4),
            "depth_less_than_archive_days": self.depth_less_than_archive_days,
            "max_disk_footprint_mb": round(self.max_disk_footprint_mb, 2),
        }


@dataclass(frozen=True)
class VolumeProjection:
    """Host-wide monthly log volume projection and per-source rotation depth analysis."""

    elapsed_seconds: float
    days_per_month: float
    rotation_max_size_bytes: int
    rotation_interval_seconds: int
    total_measured_bytes: int
    total_bytes_per_second: float
    total_mb_per_day: float
    total_mb_per_month: float
    target_min_mb_month: float
    target_max_mb_month: float
    within_target_range: bool
    below_target_ceiling: bool
    by_src: Mapping[str, SourceVolumeProjection]

    def __post_init__(self) -> None:
        object.__setattr__(self, "by_src", MappingProxyType(dict(self.by_src)))

    def to_dict(self) -> dict[str, Any]:
        return {
            "elapsed_seconds": round(self.elapsed_seconds, 3),
            "days_per_month": self.days_per_month,
            "rotation_max_size_bytes": self.rotation_max_size_bytes,
            "rotation_interval_seconds": self.rotation_interval_seconds,
            "total_measured_bytes": self.total_measured_bytes,
            "total_bytes_per_second": round(self.total_bytes_per_second, 6),
            "total_mb_per_day": round(self.total_mb_per_day, 4),
            "total_mb_per_month": round(self.total_mb_per_month, 4),
            "target_min_mb_month": self.target_min_mb_month,
            "target_max_mb_month": self.target_max_mb_month,
            "within_target_range": self.within_target_range,
            "below_target_ceiling": self.below_target_ceiling,
            "by_src": {src: proj.to_dict() for src, proj in self.by_src.items()},
        }


def project_monthly_volume(
    measured_bytes_by_src: Mapping[str, int],
    elapsed_seconds: float,
    *,
    archive_counts_by_src: Mapping[str, int] | None = None,
    rotation_max_size_bytes: int = ROTATION_MAX_SIZE_BYTES,
    rotation_interval_seconds: int = ROTATION_INTERVAL_SECONDS,
    days_per_month: float = 30.0,
) -> VolumeProjection:
    """Compute host-wide MB/month projection and per-source rotation depth (``24h`` vs ``4 MiB``).

    Explicitly demonstrates ``H-P4-T08``: whenever a source exceeds ``4 MiB / 24h``, the size
    threshold triggers first and ``estimated_depth_days`` drops strictly below ``max_archives``
    calendar days (``depth_less_than_archive_days = True``).
    """
    if not _is_finite_number(elapsed_seconds) or float(elapsed_seconds) <= 0:
        raise ValueError("elapsed_seconds должен быть положительным числом секунд.")
    if isinstance(rotation_max_size_bytes, bool) or rotation_max_size_bytes <= 0:
        raise ValueError("rotation_max_size_bytes должен быть положительным целым числом.")
    if isinstance(rotation_interval_seconds, bool) or rotation_interval_seconds <= 0:
        raise ValueError("rotation_interval_seconds должен быть положительным целым числом.")
    if not _is_finite_number(days_per_month) or float(days_per_month) <= 0:
        raise ValueError("days_per_month должен быть положительным числом.")

    elapsed = float(elapsed_seconds)
    per_src: dict[str, SourceVolumeProjection] = {}
    total_measured = 0

    for src, raw_bytes in sorted(measured_bytes_by_src.items()):
        if isinstance(raw_bytes, bool) or not isinstance(raw_bytes, int) or raw_bytes < 0:
            raise ValueError(f"Число байт для источника {src!r} должно быть неотрицательным целым.")
        total_measured += raw_bytes
        max_archives = (
            int(archive_counts_by_src[src])
            if archive_counts_by_src is not None and src in archive_counts_by_src
            else rotation_archives_for_source(src)
        )
        if max_archives <= 0:
            raise ValueError(f"Число архивов для {src!r} должно быть положительным.")

        bps = raw_bytes / elapsed
        mb_day = (bps * _SECONDS_PER_DAY) / _MIB
        mb_month = mb_day * float(days_per_month)

        time_to_size_s = (rotation_max_size_bytes / bps) if bps > 0 else float("inf")
        if time_to_size_s < float(rotation_interval_seconds):
            limiting: LimitingThreshold = "size_4mib"
            eff_period_s = time_to_size_s
        else:
            limiting = "time_24h"
            eff_period_s = float(rotation_interval_seconds)

        # Guaranteed archived depth across max_archives rotated files
        depth_days = (max_archives * eff_period_s) / _SECONDS_PER_DAY
        max_footprint_mb = ((max_archives + 1) * rotation_max_size_bytes) / _MIB

        per_src[src] = SourceVolumeProjection(
            src=src,
            measured_bytes=raw_bytes,
            bytes_per_second=bps,
            mb_per_day=mb_day,
            mb_per_month=mb_month,
            max_archives=max_archives,
            limiting_threshold=limiting,
            effective_rotation_period_s=eff_period_s,
            estimated_depth_days=depth_days,
            depth_less_than_archive_days=depth_days < float(max_archives),
            max_disk_footprint_mb=max_footprint_mb,
        )

    total_bps = total_measured / elapsed
    total_mb_day = (total_bps * _SECONDS_PER_DAY) / _MIB
    total_mb_month = total_mb_day * float(days_per_month)

    return VolumeProjection(
        elapsed_seconds=elapsed,
        days_per_month=float(days_per_month),
        rotation_max_size_bytes=rotation_max_size_bytes,
        rotation_interval_seconds=rotation_interval_seconds,
        total_measured_bytes=total_measured,
        total_bytes_per_second=total_bps,
        total_mb_per_day=total_mb_day,
        total_mb_per_month=total_mb_month,
        target_min_mb_month=VOLUME_TARGET_MIN_MB_MONTH,
        target_max_mb_month=VOLUME_TARGET_MAX_MB_MONTH,
        within_target_range=VOLUME_TARGET_MIN_MB_MONTH <= total_mb_month <= VOLUME_TARGET_MAX_MB_MONTH,
        below_target_ceiling=total_mb_month <= VOLUME_TARGET_MAX_MB_MONTH,
        by_src=per_src,
    )


__all__ = [
    "CoverageEvaluation",
    "CoverageGap",
    "CoverageInterval",
    "CoverageState",
    "LimitingThreshold",
    "ManifestReadinessResult",
    "ParseIssue",
    "ParseIssueKind",
    "ParsedObservation",
    "SourceVolumeProjection",
    "StreamParseResult",
    "VolumeProjection",
    "evaluate_event_coverage",
    "evaluate_periodic_coverage",
    "parse_observation_line",
    "parse_observation_stream",
    "project_monthly_volume",
    "verify_manifest_readiness",
]
