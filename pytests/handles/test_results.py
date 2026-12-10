"""Tests for H02 & HD-003: Observation/HandleError envelopes, 3 history outcomes, and token budgeting."""

from __future__ import annotations

import json
import math
from datetime import UTC, datetime, timedelta, timezone

import pytest
from pydantic import JsonValue, ValidationError

from stackhand.handles import (
    HandleError,
    Observation,
    Window,
    excerpt_entry,
    infra_error,
    invalid_param,
    no_data,
)


def _synthetic_token_counter(payload: str) -> int:
    """Deterministic monotonic synthetic tokenizer (~3 UTF-8 bytes per token)."""
    return math.ceil(len(payload.encode("utf-8")) / 3)


def _sample_window() -> Window:
    return Window(start="2026-10-26T22:00:00+03:00", end="2026-10-27T09:00:00+03:00")


# ---------------------------------------------------------------------------
# H-P1-T07: Three history outcomes (zero matches, partial coverage, no data)
# ---------------------------------------------------------------------------


def test_three_history_outcomes_empty_partial_no_data() -> None:
    """H-P1-T07: cleanly distinguish full-coverage zero matches, partial coverage, and no-data-for-period."""
    window = _sample_window()

    # 1a. Full coverage with 0 matches (historical summary)
    empty_hist = Observation(data=[], period=window, warnings=[], truncated=False)
    empty_hist_wire = json.loads(empty_hist.wire())
    assert empty_hist_wire == {
        "data": [],
        "period": {"start": window.start, "end": window.end},
        "warnings": [],
        "truncated": False,
    }
    assert "observed_at" not in empty_hist_wire
    assert "source" not in empty_hist_wire

    # 1b. Full coverage with 0 matches (log excerpt preserves source, window, lines=[])
    empty_excerpt = Observation(
        data=[excerpt_entry("/var/log/nginx/access.log", window, [], site="shop.test")],
        observed_at="2026-10-27T09:01:00+03:00",
        warnings=[],
        truncated=False,
    )
    empty_excerpt_wire = json.loads(empty_excerpt.wire())
    assert empty_excerpt_wire == {
        "data": [
            {
                "source": "/var/log/nginx/access.log",
                "window": {"start": window.start, "end": window.end},
                "lines": [],
                "site": "shop.test",
            }
        ],
        "observed_at": "2026-10-27T09:01:00+03:00",
        "warnings": [],
        "truncated": False,
    }
    assert "period" not in empty_excerpt_wire
    assert "source" not in empty_excerpt_wire

    # 2. Partial coverage: keeps measured rows, preserves original requested period, adds warning
    partial = Observation(
        data=[{"site": "shop.test", "status": 502, "count": 241}],
        period=window,
        warnings=["Журнал ошибок сайта shop.test покрывает только 22:00–23:59; после 23:59 данных нет."],
        truncated=False,
    )
    assert partial.period == window
    assert partial.data[0]["count"] == 241
    assert len(partial.warnings) == 1
    assert Observation.model_validate_json(partial.wire()) == partial

    # 3. No usable history without read failures -> no-data-for-period with earliest record
    sept_window = Window(start="2026-09-01T00:00:00Z", end="2026-10-01T00:00:00Z")
    err_with_earliest_str = no_data(sept_window, earliest="2026-10-08T14:20:00+03:00")
    assert err_with_earliest_str.code == "no-data-for-period"
    assert err_with_earliest_str.subcode is None
    assert "2026-09-01T00:00:00Z" in err_with_earliest_str.comment
    assert "2026-10-01T00:00:00Z" in err_with_earliest_str.comment
    assert "2026-10-08T14:20:00+03:00" in err_with_earliest_str.comment
    assert "subcode" not in json.loads(err_with_earliest_str.wire())

    earliest_dt = datetime(2026, 10, 8, 11, 20, tzinfo=UTC)
    err_with_earliest_dt = no_data(sept_window, earliest=earliest_dt)
    assert "2026-10-08T11:20:00Z" in err_with_earliest_dt.comment

    err_without_earliest = no_data(sept_window)
    assert err_without_earliest.code == "no-data-for-period"
    assert "неизвестна" in err_without_earliest.comment


def test_observation_and_error_invariants() -> None:
    """Invariant 5: XOR time field, positive period, no top-level source, strict infra subcode."""
    window = _sample_window()

    # Observation requires XOR(period, observed_at)
    with pytest.raises(ValidationError):
        Observation(data=[])
    with pytest.raises(ValidationError):
        Observation(data=[], period=window, observed_at="2026-10-27T07:00:00Z")

    # Observation rejects non-positive period (reversed or cross-offset equal)
    with pytest.raises(ValidationError):
        Observation(
            data=[],
            period=Window(start="2026-10-27T09:00:00+03:00", end="2026-10-26T22:00:00+03:00"),
        )
    with pytest.raises(ValidationError):
        Observation(
            data=[],
            period=Window(start="2026-10-27T10:00:00+03:00", end="2026-10-27T07:00:00Z"),
        )

    # Top-level source field is strictly forbidden
    with pytest.raises(ValidationError):
        Observation.model_validate(
            {
                "data": [],
                "observed_at": "2026-10-27T07:00:00Z",
                "source": "/var/log/syslog",
            }
        )

    # Nested null values inside data dicts MUST survive wire() serialization
    probe_obs = Observation(
        data=[{"target": "https://shop.test", "ok": False, "http_status": None, "latency_ms": None}],
        observed_at="2026-10-27T07:00:00Z",
    )
    wire_text = probe_obs.wire()
    wire_obj = json.loads(wire_text)
    assert wire_obj["data"][0]["http_status"] is None
    assert "period" not in wire_obj
    assert Observation.model_validate_json(wire_text) == probe_obs

    # Raw Russian UTF-8 is emitted unescaped (compact JSON)
    ru_obs = Observation(
        data=[{"note": "Замер CPU выполнен"}],
        observed_at="2026-10-27T07:00:00Z",
        warnings=["Неполное покрытие"],
    )
    assert "Замер CPU выполнен" in ru_obs.wire()
    assert "Неполное покрытие" in ru_obs.wire()

    # HandleError: all 6 infra subcodes valid; subcode required iff code == "infra"
    for subcode in (
        "unreachable",
        "auth-rejected",
        "permission-denied",
        "source-missing",
        "timeout",
        "command-failed",
    ):
        err = infra_error(subcode, "Причина сбоя.", "Пояснение для агента.")
        wire = err.wire()
        assert json.loads(wire) == {
            "code": "infra",
            "subcode": subcode,
            "comment": "Причина сбоя.",
            "example": "Пояснение для агента.",
        }
        assert HandleError.model_validate_json(wire) == err

    with pytest.raises(ValidationError):
        HandleError(code="infra", comment="Сбой.", example="Пример.")
    with pytest.raises(ValidationError):
        HandleError(code="infra", subcode="other-reason", comment="Сбой.", example="Пример.")  # type: ignore[arg-type]
    with pytest.raises(ValidationError):
        HandleError(code="invalid-param", subcode="timeout", comment="Сбой.", example="Пример.")
    with pytest.raises(ValidationError):
        HandleError(code="no-data-for-period", subcode="source-missing", comment="Сбой.", example="Пример.")

    # Blank / whitespace-only comment or example rejected
    for bad_text in ("", "   ", "\t\n"):
        with pytest.raises(ValidationError):
            invalid_param(bad_text, "Валидный пример.")
        with pytest.raises(ValidationError):
            invalid_param("Валидный комментарий.", bad_text)

    # excerpt_entry guards invalid inputs
    with pytest.raises(ValueError):
        excerpt_entry("   ", window, [])
    with pytest.raises(ValueError):
        excerpt_entry("/var/log/a.log", Window(start=window.end, end=window.start), [])
    with pytest.raises(TypeError):
        excerpt_entry("/var/log/a.log", window, [123])  # type: ignore[list-item]


# ---------------------------------------------------------------------------
# H-P1-T08: Token-budget truncation (~2 000 tokens of the entire wire envelope)
# ---------------------------------------------------------------------------


def test_bounded_single_source_excerpt_preserves_metadata_and_whole_lines() -> None:
    """H-P1-T08: single-source excerpt truncates to whole chronological lines within 2000 tokens."""
    window = Window(start="2026-10-27T06:00:00Z", end="2026-10-27T07:00:00Z")
    lines = [
        f"2026-10-27T06:{i // 60:02d}:{i % 60:02d}Z ERROR worker[{1000 + i}] upstream timeout on /api/v1/orders/{i}"
        for i in range(400)
    ]
    obs = Observation(
        data=[excerpt_entry("/var/log/app/worker.log", window, lines)],
        observed_at="2026-10-27T07:00:05Z",
        warnings=["Пропуск записей между 06:10 и 06:12 из-за ротации."],
        truncated=False,
    )
    assert _synthetic_token_counter(obs.wire()) > 2000

    trimmed = obs.bounded(_synthetic_token_counter, limit=2000)
    assert trimmed.truncated is True
    assert trimmed.observed_at == obs.observed_at
    assert trimmed.warnings == obs.warnings
    assert _synthetic_token_counter(trimmed.wire()) <= 2000

    assert len(trimmed.data) == 1
    entry = trimmed.data[0]
    assert entry["source"] == "/var/log/app/worker.log"
    assert entry["window"] == {"start": window.start, "end": window.end}
    kept_lines = entry["lines"]
    assert isinstance(kept_lines, list)
    assert 0 < len(kept_lines) < len(lines)
    # Exact chronological prefix of whole lines (zero mid-line splits!)
    assert kept_lines == lines[: len(kept_lines)]

    # Verify optimality: adding one more whole line would exceed the 2000-token limit
    one_more = obs.model_copy(
        update={
            "data": [excerpt_entry("/var/log/app/worker.log", window, lines[: len(kept_lines) + 1])],
            "truncated": True,
        }
    )
    assert _synthetic_token_counter(one_more.wire()) > 2000

    # Within-budget observation is returned untouched with truncated=False
    small = Observation(
        data=[excerpt_entry("/var/log/app/worker.log", window, lines[:3])],
        observed_at="2026-10-27T07:00:05Z",
    )
    unchanged = small.bounded(_synthetic_token_counter, limit=2000)
    assert unchanged == small
    assert unchanged.truncated is False


def test_bounded_multi_source_excerpt_preserves_all_sources_and_sites() -> None:
    """H-P1-T08: multi-source web.access_excerpt preserves source, window, site, and whole lines per site."""
    window = Window(start="2026-10-27T06:00:00+03:00", end="2026-10-27T07:00:00+03:00")
    shop_lines = [
        f'10.0.1.50 - - [27/Oct/2026:06:{i // 60:02d}:{i % 60:02d} +0300] "GET /catalog/{i} HTTP/1.1" 502 552'
        for i in range(200)
    ]
    admin_lines = [
        f'10.0.1.51 - - [27/Oct/2026:06:{i // 60:02d}:{i % 60:02d} +0300] "POST /admin/sync/{i} HTTP/1.1" 504 167'
        for i in range(200)
    ]
    obs = Observation(
        data=[
            excerpt_entry("/var/log/nginx/shop.access.log", window, shop_lines, site="shop.test"),
            excerpt_entry("/var/log/nginx/admin.access.log", window, admin_lines, site="admin.test"),
        ],
        observed_at="2026-10-27T07:01:00+03:00",
        warnings=["Журнал третьего сайта billing.test недоступен для чтения."],
    )
    assert _synthetic_token_counter(obs.wire()) > 2000

    trimmed = obs.bounded(_synthetic_token_counter, limit=2000)
    assert trimmed.truncated is True
    assert trimmed.observed_at == obs.observed_at
    assert trimmed.warnings == obs.warnings
    assert _synthetic_token_counter(trimmed.wire()) <= 2000

    # Both sites preserved with metadata and chronological complete lines
    assert len(trimmed.data) == 2
    assert trimmed.data[0]["site"] == "shop.test"
    assert trimmed.data[0]["source"] == "/var/log/nginx/shop.access.log"
    assert trimmed.data[0]["window"] == {"start": window.start, "end": window.end}
    assert trimmed.data[1]["site"] == "admin.test"
    assert trimmed.data[1]["source"] == "/var/log/nginx/admin.access.log"
    assert trimmed.data[1]["window"] == {"start": window.start, "end": window.end}

    kept_shop = trimmed.data[0]["lines"]
    kept_admin = trimmed.data[1]["lines"]
    assert isinstance(kept_shop, list) and isinstance(kept_admin, list)
    assert len(kept_shop) > 0 and len(kept_admin) > 0
    assert kept_shop == shop_lines[: len(kept_shop)]
    assert kept_admin == admin_lines[: len(kept_admin)]

    # Single giant line exceeding limit is NEVER split mid-string: source metadata stays with lines=[]
    giant_obs = Observation(
        data=[excerpt_entry("/var/log/giant.log", window, ["X" * 10_000])],
        observed_at="2026-10-27T07:01:00+03:00",
        warnings=["Длинная строка"],
    )
    giant_trimmed = giant_obs.bounded(_synthetic_token_counter, limit=2000)
    assert giant_trimmed.truncated is True
    assert giant_trimmed.data[0]["source"] == "/var/log/giant.log"
    assert giant_trimmed.data[0]["window"] == {"start": window.start, "end": window.end}
    assert giant_trimmed.data[0]["lines"] == []
    assert giant_trimmed.warnings == ["Длинная строка"]
    assert _synthetic_token_counter(giant_trimmed.wire()) <= 2000


def test_bounded_tabular_summary_and_unfit_envelope_error() -> None:
    """H-P1-T08: tabular summaries trim whole rows by prefix; unfit service envelope raises ValueError."""
    start = datetime(2026, 10, 26, 10, 0, tzinfo=timezone(timedelta(hours=3)))
    end = datetime(2026, 10, 27, 10, 0, tzinfo=timezone(timedelta(hours=3)))
    window = Window.from_datetimes(start, end)
    rows: list[dict[str, JsonValue]] = [
        {"rank": i + 1, "process": f"worker-{i:03d}", "cpu_pct": round(99.0 - i * 0.2, 2), "pid": 2000 + i}
        for i in range(250)
    ]
    obs = Observation(
        data=rows,
        period=window,
        warnings=["Неполное покрытие за 03:00–03:15."],
    )
    assert _synthetic_token_counter(obs.wire()) > 2000

    trimmed = obs.bounded(_synthetic_token_counter, limit=2000)
    assert trimmed.truncated is True
    assert trimmed.period == window
    assert trimmed.warnings == obs.warnings
    assert _synthetic_token_counter(trimmed.wire()) <= 2000
    assert 0 < len(trimmed.data) < len(rows)
    assert trimmed.data == rows[: len(trimmed.data)]

    # Adding one more row exceeds limit
    next_candidate = obs.model_copy(update={"data": rows[: len(trimmed.data) + 1], "truncated": True})
    assert _synthetic_token_counter(next_candidate.wire()) > 2000

    # Envelope whose service fields + warnings alone exceed limit raises ValueError
    with pytest.raises(ValueError):
        obs.bounded(_synthetic_token_counter, limit=10)
    with pytest.raises(ValueError):
        obs.bounded(_synthetic_token_counter, limit=0)

    # Excerpt whose service fields/metadata exceed limit also raises ValueError
    excerpt_obs = Observation(
        data=[excerpt_entry("/var/log/app.log", window, ["line 1", "line 2"])],
        observed_at="2026-10-27T10:00:00+03:00",
        warnings=["Предупреждение " * 50],
    )
    with pytest.raises(ValueError):
        excerpt_obs.bounded(_synthetic_token_counter, limit=20)

    # Multi-source excerpt where one site has 0 matches, one has few lines, and one has many lines
    mixed_obs = Observation(
        data=[
            excerpt_entry("/var/log/nginx/small.log", window, [f"small line {i}" for i in range(4)], site="small.test"),
            excerpt_entry("/var/log/nginx/empty.log", window, [], site="empty.test"),
            excerpt_entry(
                "/var/log/nginx/busy.log",
                window,
                [f"2026-10-27T09:{i // 60:02d}:{i % 60:02d}Z 502 bad gateway /item/{i}" for i in range(300)],
                site="busy.test",
            ),
        ],
        observed_at="2026-10-27T10:00:00+03:00",
    )
    mixed_trimmed = mixed_obs.bounded(_synthetic_token_counter, limit=2000)
    assert mixed_trimmed.truncated is True
    assert _synthetic_token_counter(mixed_trimmed.wire()) <= 2000
    assert len(mixed_trimmed.data) == 3
    assert mixed_trimmed.data[0]["lines"] == [f"small line {i}" for i in range(4)]
    assert mixed_trimmed.data[1]["lines"] == []
    busy_kept = mixed_trimmed.data[2]["lines"]
    assert isinstance(busy_kept, list) and 0 < len(busy_kept) < 300
    assert busy_kept == mixed_obs.data[2]["lines"][: len(busy_kept)]  # type: ignore[index]
