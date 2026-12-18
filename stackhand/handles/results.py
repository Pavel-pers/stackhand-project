"""H02. Canonical handle result envelopes (Observation & HandleError) and token budgeting."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import replace
from datetime import datetime
from typing import Annotated, Literal, Self

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    PrivateAttr,
    StrictStr,
    model_validator,
)

from .catalog import IsoDatetimeStr, Window, format_iso_datetime, parse_iso_datetime
from .telemetry import HandleTelemetryMeta, is_observation_empty

ErrorCode = Literal["invalid-param", "no-data-for-period", "infra"]
InfraSubcode = Literal[
    "unreachable",
    "auth-rejected",
    "permission-denied",
    "source-missing",
    "timeout",
    "command-failed",
]


def _require_non_blank(value: str) -> str:
    if not value.strip():
        raise ValueError("Строка не должна быть пустой или состоять только из пробелов.")
    return value


NonBlankStr = Annotated[StrictStr, Field(min_length=1), AfterValidator(_require_non_blank)]


class WireModel(BaseModel):
    """Strict JSON wire model: no extra fields, no type coercion, no NaN/Inf."""

    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)


def _is_excerpt_entry(entry: dict[str, JsonValue]) -> bool:
    if not isinstance(entry, dict):
        return False
    if "source" not in entry or "window" not in entry or "lines" not in entry:
        return False
    lines = entry["lines"]
    return isinstance(lines, list) and all(isinstance(line, str) for line in lines)


def _is_excerpt_data(data: list[dict[str, JsonValue]]) -> bool:
    return bool(data) and all(_is_excerpt_entry(entry) for entry in data)


def _allocate_excerpt_counts(lengths: list[int], total_lines: int) -> list[int]:
    """Compute round-robin chronological line quotas across excerpt sources in O(M log M)."""
    n = len(lengths)
    if total_lines <= 0 or n == 0:
        return [0] * n
    counts = [0] * n
    remaining = total_lines
    active = n
    done = [False] * n
    for idx in sorted(range(n), key=lambda i: lengths[i]):
        if active <= 0 or remaining <= 0:
            break
        share = remaining // active
        if lengths[idx] <= share:
            counts[idx] = lengths[idx]
            remaining -= lengths[idx]
            done[idx] = True
            active -= 1
        else:
            break
    if active > 0 and remaining > 0:
        share, extra = divmod(remaining, active)
        for idx in range(n):
            if not done[idx]:
                take = share + (1 if extra > 0 else 0)
                if extra > 0:
                    extra -= 1
                counts[idx] = min(lengths[idx], take)
    return counts


def _slice_excerpt_entries(
    entries: list[dict[str, JsonValue]],
    total_lines: int,
) -> list[dict[str, JsonValue]]:
    lengths = [len(entry["lines"]) for entry in entries if isinstance(entry["lines"], list)]
    counts = _allocate_excerpt_counts(lengths, total_lines)
    sliced: list[dict[str, JsonValue]] = []
    for entry, take in zip(entries, counts, strict=True):
        raw_lines = entry["lines"]
        assert isinstance(raw_lines, list)
        sliced.append({**entry, "lines": list(raw_lines[:take])})
    return sliced


class Observation(WireModel):
    """Unified success envelope for all 36 handles (no top-level ``source`` field)."""

    data: list[dict[str, JsonValue]]
    period: Window | None = None
    observed_at: IsoDatetimeStr | None = None
    warnings: list[StrictStr] = Field(default_factory=list)
    truncated: bool = False
    _telemetry_meta: HandleTelemetryMeta | None = PrivateAttr(default=None)

    @property
    def telemetry_meta(self) -> HandleTelemetryMeta | None:
        """Non-wire sidecar observability metadata (never included in ``wire()`` or ``model_dump()``)."""
        return self._telemetry_meta

    def with_telemetry_meta(self, meta: HandleTelemetryMeta | None) -> Self:
        """Return a copy carrying ``meta`` as non-wire sidecar metadata without mutating ``self``."""
        cloned = self.model_copy()
        cloned._telemetry_meta = meta
        return cloned

    def __eq__(self, other: object) -> bool:
        if isinstance(other, BaseModel):
            return type(self) is type(other) and self.__dict__ == other.__dict__
        return NotImplemented

    @model_validator(mode="after")
    def _validate_time(self) -> Self:
        if (self.period is None) == (self.observed_at is None):
            raise ValueError("Требуется ровно одно временное поле: period или observed_at.")
        if self.period is not None and self.period.start_utc >= self.period.end_utc:
            raise ValueError("Период результата должен иметь положительную длительность (start < end в UTC).")
        return self

    def wire(self) -> str:
        """Serialize to compact UTF-8 JSON, omitting the unused time field."""
        exclude = {"period"} if self.period is None else {"observed_at"}
        return self.model_dump_json(exclude=exclude)

    def bounded(self, count_tokens: Callable[[str], int], limit: int = 2000) -> Self:
        """Trim ``data`` so the entire serialized ``wire()`` fits within ``limit`` tokens.

        - For excerpt payloads (entries with ``source``, ``window``, ``lines`` and optional
          ``site``): keeps source metadata, time, and warnings intact, sets ``truncated=True``,
          and retains the maximum number of complete chronological lines without ever splitting
          a line mid-string.
        - For tabular/ranked payloads: keeps the longest prefix of complete rows ``data[:size]``
          in original significance order, preserving time, warnings, and ``truncated=True``.
        - Raises ``ValueError`` if ``limit <= 0`` or even the empty envelope / mandatory metadata
          exceeds ``limit``.
        """
        if limit <= 0:
            raise ValueError("Лимит токенов результата должен быть положительным.")
        if count_tokens(self.wire()) <= limit:
            return self

        if _is_excerpt_data(self.data):
            return self._sync_bounded_telemetry(self._bounded_excerpt(count_tokens, limit))
        return self._sync_bounded_telemetry(self._bounded_tabular(count_tokens, limit))

    def _sync_bounded_telemetry(self, bounded_obs: Self) -> Self:
        meta = bounded_obs._telemetry_meta
        if meta is not None:
            bounded_obs._telemetry_meta = replace(
                meta,
                truncated=bounded_obs.truncated,
                has_warnings=bool(bounded_obs.warnings),
                warnings_count=len(bounded_obs.warnings),
                is_empty_result=is_observation_empty(bounded_obs),
            )
        return bounded_obs

    def _bounded_excerpt(self, count_tokens: Callable[[str], int], limit: int) -> Self:
        skeleton = _slice_excerpt_entries(self.data, 0)
        base = self.model_copy(update={"data": skeleton, "truncated": True})
        if count_tokens(base.wire()) <= limit:
            entries = self.data
            best = base
        else:
            empty_wrapper = self.model_copy(update={"data": [], "truncated": True})
            if count_tokens(empty_wrapper.wire()) > limit:
                raise ValueError("Служебные поля и предупреждения результата превышают лимит токенов.")
            one_source = self.model_copy(update={"data": skeleton[:1], "truncated": True})
            if count_tokens(one_source.wire()) > limit:
                raise ValueError("Служебные поля и метаданные источника превышают лимит токенов.")
            lo_m, hi_m = 1, len(self.data)
            best_m = 1
            best = one_source
            while lo_m <= hi_m:
                mid_m = (lo_m + hi_m) // 2
                cand_m = self.model_copy(update={"data": skeleton[:mid_m], "truncated": True})
                if count_tokens(cand_m.wire()) <= limit:
                    best_m = mid_m
                    best = cand_m
                    lo_m = mid_m + 1
                else:
                    hi_m = mid_m - 1
            entries = self.data[:best_m]

        total_lines = sum(len(e["lines"]) for e in entries if isinstance(e["lines"], list))
        lo, hi = 1, total_lines
        while lo <= hi:
            mid = (lo + hi) // 2
            candidate = self.model_copy(
                update={"data": _slice_excerpt_entries(entries, mid), "truncated": True}
            )
            if count_tokens(candidate.wire()) <= limit:
                best = candidate
                lo = mid + 1
            else:
                hi = mid - 1
        return best

    def _bounded_tabular(self, count_tokens: Callable[[str], int], limit: int) -> Self:
        best = self.model_copy(update={"data": [], "truncated": True})
        if count_tokens(best.wire()) > limit:
            raise ValueError("Служебные поля и предупреждения результата превышают лимит токенов.")
        lo, hi = 1, len(self.data)
        while lo <= hi:
            size = (lo + hi) // 2
            candidate = self.model_copy(update={"data": self.data[:size], "truncated": True})
            if count_tokens(candidate.wire()) <= limit:
                best = candidate
                lo = size + 1
            else:
                hi = size - 1
        return best


class HandleError(WireModel):
    """Domain-level error returned by an executed handle (distinct from schema/system errors)."""

    code: ErrorCode
    subcode: InfraSubcode | None = None
    comment: NonBlankStr
    example: NonBlankStr
    _telemetry_meta: HandleTelemetryMeta | None = PrivateAttr(default=None)

    @property
    def telemetry_meta(self) -> HandleTelemetryMeta | None:
        """Non-wire sidecar observability metadata (never included in ``wire()`` or ``model_dump()``)."""
        return self._telemetry_meta

    def with_telemetry_meta(self, meta: HandleTelemetryMeta | None) -> Self:
        """Return a copy carrying ``meta`` as non-wire sidecar metadata without mutating ``self``."""
        cloned = self.model_copy()
        cloned._telemetry_meta = meta
        return cloned

    def __eq__(self, other: object) -> bool:
        if isinstance(other, BaseModel):
            return type(self) is type(other) and self.__dict__ == other.__dict__
        return NotImplemented

    @model_validator(mode="after")
    def _validate_subcode(self) -> Self:
        if (self.code == "infra") != (self.subcode is not None):
            raise ValueError("Поле subcode обязательно и допустимо только при code='infra'.")
        return self

    def wire(self) -> str:
        """Serialize to compact UTF-8 JSON, omitting ``subcode`` for non-infra errors."""
        exclude = {"subcode"} if self.subcode is None else None
        return self.model_dump_json(exclude=exclude)


HandleResult = Observation | HandleError


def no_data(window: Window, earliest: IsoDatetimeStr | datetime | None = None) -> HandleError:
    """Build a ``no-data-for-period`` error naming the requested window and earliest record if known."""
    if isinstance(earliest, datetime):
        earliest_str: str | None = format_iso_datetime(earliest)
    elif isinstance(earliest, str):
        parse_iso_datetime(earliest)
        earliest_str = earliest
    else:
        earliest_str = None

    if earliest_str is not None:
        hint = f"Самая ранняя доступная запись — {earliest_str}."
    else:
        hint = "Самая ранняя доступная запись неизвестна."
    return HandleError(
        code="no-data-for-period",
        comment=f"За период [{window.start}, {window.end}) данных нет. {hint}",
        example="Сообщите инженеру, что за запрошенное окно данных нет, и назовите самую раннюю доступную запись, если она известна.",
    )


def infra_error(subcode: InfraSubcode, comment: str, example: str) -> HandleError:
    """Build an ``infra`` error with one of the six canonical subcodes."""
    return HandleError(code="infra", subcode=subcode, comment=comment, example=example)


def invalid_param(comment: str, example: str) -> HandleError:
    """Build an ``invalid-param`` error without subcode."""
    return HandleError(code="invalid-param", comment=comment, example=example)


def excerpt_entry(
    source: str,
    window: Window,
    lines: Sequence[str],
    *,
    site: str | None = None,
) -> dict[str, JsonValue]:
    """Build a canonical excerpt item inside ``Observation.data``."""
    if not isinstance(source, str) or not source.strip():
        raise ValueError("Поле source выдержки должно быть непустой строкой.")
    if window.start_utc >= window.end_utc:
        raise ValueError("Окно выдержки должно иметь положительную длительность (start < end в UTC).")
    line_list: list[JsonValue] = []
    for line in lines:
        if not isinstance(line, str):
            raise TypeError("Все элементы lines выдержки должны быть строками.")
        line_list.append(line)
    entry: dict[str, JsonValue] = {
        "source": source,
        "window": {"start": window.start, "end": window.end},
        "lines": line_list,
    }
    if site is not None:
        if not isinstance(site, str) or not site.strip():
            raise ValueError("Поле site выдержки при указании должно быть непустой строкой.")
        entry["site"] = site
    return entry
