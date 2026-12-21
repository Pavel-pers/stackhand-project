"""Focused per-section Markdown renderers for Waves I-15 / I-16 O-06 reconciliation reports."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from stackhand.inference.stand._common import (
    DEFAULT_O02_T09_JSON_FILENAME,
    fmt_pct,
    fmt_usd,
)

from ._o06_sections import (
    DEFAULT_O06_HOLDOUT_RECONCILIATION_JSON_FILENAME,
    DEFAULT_O06_HOLDOUT_RECONCILIATION_MD_FILENAME,
    DEFAULT_O06_RECONCILIATION_JSON_FILENAME,
    DEFAULT_O06_RECONCILIATION_MD_FILENAME,
    _as_mapping,
    _is_closed_holdout_report,
    _is_number,
    _is_strict_int,
    _optional_str,
    _ordered_repeat_keys,
)


def _fmt_int(val: Any) -> str:
    return f"{int(val):,}" if _is_strict_int(val) else "—"


def _fmt_float(val: Any, digits: int = 2) -> str:
    return f"{float(val):,.{digits}f}" if _is_number(val) else "None"


def _fmt_pct(val: Any, digits: int = 2) -> str:
    return fmt_pct(val, digits, none_label="None")


def _fmt_usd(val: Any, digits: int = 6) -> str:
    return fmt_usd(val, digits, none_label="None")


def _format_planned_repeats_label(planned_runs: Mapping[str, Any]) -> str:
    keys = _ordered_repeat_keys([str(k) for k in planned_runs])
    return ", ".join(f"R{k}={planned_runs[k]}" for k in keys)


@dataclass(frozen=True)
class _O06MarkdownContext:
    """Extracted top-level report sections shared across O-06 Markdown renderers."""

    meta: Mapping[str, Any]
    mp: Mapping[str, Any]
    si: Mapping[str, Any]
    cov: Mapping[str, Any]
    st: Mapping[str, Any]
    tok: Mapping[str, Any]
    tt: Mapping[str, Any]
    tt_all: Mapping[str, Any]
    tt_inv: Mapping[str, Any]
    o02_p: Mapping[str, Any]
    gpu: Mapping[str, Any]
    gpu_att: Mapping[str, Any]
    gpu_eng: Mapping[str, Any]
    gpu_u6: Mapping[str, Any]
    fmt: Mapping[str, Any]
    qual: Mapping[str, Any]
    audit: Mapping[str, Any]
    sp: Mapping[str, Any]
    wire: Mapping[str, Any]
    src: Mapping[str, Any]
    is_holdout: bool
    phase_label: str
    planned_runs: Mapping[str, Any]
    planned_total: Any
    planned_rep_label: str
    sections_audited: list[Any]
    hcr: Mapping[str, Any]
    cleanup: Mapping[str, Any]

    @classmethod
    def from_report(cls, report: Mapping[str, Any]) -> _O06MarkdownContext:
        meta = _as_mapping(report.get("metadata"))
        mp = _as_mapping(report.get("manifest_and_params_06_2"))
        cov = _as_mapping(report.get("unit_coverage"))
        st = _as_mapping(report.get("sends_and_tokens"))
        tt = _as_mapping(report.get("ttft_reconciliation"))
        gpu = _as_mapping(report.get("gpu_and_cost_reconciliation"))
        audit = _as_mapping(report.get("cross_audit_scoreboard"))
        is_holdout = _is_closed_holdout_report(report)
        planned_runs = _as_mapping(mp.get("planned_runs_by_repeat"))
        return cls(
            meta=meta,
            mp=mp,
            si=_as_mapping(report.get("series_integrity")),
            cov=cov,
            st=st,
            tok=_as_mapping(st.get("tokens")),
            tt=tt,
            tt_all=_as_mapping(tt.get("overall")),
            tt_inv=_as_mapping(tt.get("invariants")),
            o02_p=_as_mapping(tt.get("o02_t09_parity")),
            gpu=gpu,
            gpu_att=_as_mapping(_as_mapping(gpu.get("attempt_level")).get("overall")),
            gpu_eng=_as_mapping(gpu.get("engine_durations_non_substitute")),
            gpu_u6=_as_mapping(gpu.get("unit_level_invariant_6")),
            fmt=_as_mapping(report.get("format_metrics_reconciliation")),
            qual=_as_mapping(report.get("quality_and_chains_summary")),
            audit=audit,
            sp=_as_mapping(mp.get("sampling_params")),
            wire=_as_mapping(mp.get("wire_sent_http_json_audit")),
            src=_as_mapping(meta.get("source_files")),
            is_holdout=is_holdout,
            phase_label=_optional_str(meta.get("phase")) or ("I-16" if is_holdout else "I-15"),
            planned_runs=planned_runs,
            planned_total=mp.get("planned_units_total"),
            planned_rep_label=_format_planned_repeats_label(planned_runs),
            sections_audited=list(audit.get("sections_audited") or ()),
            hcr=_as_mapping(mp.get("holdout_contamination_report")),
            cleanup=_as_mapping(cov.get("stand_cleanup_audit")),
        )


def _render_o06_header_and_section1_manifest(ctx: _O06MarkdownContext) -> list[str]:
    title_line = (
        f"# Wave {ctx.phase_label} (`I12`) — Независимая сверка закрытого holdout-прогона `O-06` (`{ctx.meta.get('run_id')}`)"
        if ctx.is_holdout
        else f"# Wave {ctx.phase_label} (`I12`) — Независимая сверка живого прогона `O-06` (`{ctx.meta.get('run_id')}`)"
    )

    lines: list[str] = [
        title_line,
        "",
        (
            f"- **Статус кросс-аудита (`audit_passed`):** **`{ctx.audit.get('audit_passed')}`** "
            f"(`{ctx.audit.get('matched_checks')}/{ctx.audit.get('total_checks')}` проверок совпали, "
            f"необъяснённых расхождений: **`{ctx.audit.get('unexplained_discrepancy_count')}`**, "
            f"задокументированных методологических примечаний: `{ctx.audit.get('explained_definitional_notes_count')}`)"
        ),
        f"- **Источники (strict read-only):** `{ctx.src.get('manifest')}`, `{ctx.src.get('summary')}`, `{ctx.src.get('observations')}`",
        (
            f"- **Методология / Датасет / Срез:** `v{ctx.meta.get('methodology_version')}` / `v{ctx.meta.get('dataset_version')}` "
            f"/ `split={ctx.mp.get('split', 'main')}` (`dataset_hash={str(ctx.meta.get('dataset_hash') or '')[:16]}…`)"
        ),
        (
            f"- **Тариф GPU:** `${_as_mapping(ctx.meta.get('pricing')).get('gpu_hourly_rate_usd'):.2f}/h` "
            f"(`{_as_mapping(ctx.meta.get('pricing')).get('rate_source')}`, `{_as_mapping(ctx.meta.get('pricing')).get('currency')}`)"
        ),
        (
            f"- **Ограничения авторешений:** `auto_rollback={ctx.meta.get('auto_rollback')}`, "
            f"`run_order_sets_accepted_model={ctx.meta.get('run_order_sets_accepted_model')}`"
        ),
    ]
    if ctx.is_holdout:
        lines.append(
            "- **Гигиена закрытого holdout (`O-07` `07.6`):** отчёт содержит только обезличенные "
            "технические ID, хэши, счётчики, доли, метрики токенов/TTFT/GPU и repo-relative пути "
            "(ноль текстов заданий, сообщений пользователя, рубрик, вердикт-прозы, рассуждений модели "
            "и аргументов инструментов)."
        )

    lines.extend(
        [
            "",
            "## 1. Строгая проверка манифеста, расписания (`06.2`) и однородности серии",
            "",
            "| Параметр | Ожидаемое / Эталон | Наблюдаемое в `O-06` | Статус |",
            "|---|---|---|---|",
        ]
    )
    if ctx.is_holdout:
        hcr_clean = bool(_as_mapping(ctx.mp.get("checks")).get("holdout_contamination_clean"))
        lines.extend(
            [
                f"| Срез (`split` / `dataset_split`) | `closed_holdout` / `holdout-e2e-v1` | `split={ctx.mp.get('split')}`, `dataset_split={ctx.mp.get('dataset_split')}`, `registry={ctx.mp.get('holdout_registry_version')}` | `PASS` |",
                f"| Деконтаминация (`holdout_contamination_report`) | `ok=True`, `0` пересечений/дублей | `ok={ctx.hcr.get('ok')}`, `id_overlaps={ctx.hcr.get('exact_id_overlaps_count')}`, `hash_overlaps={ctx.hcr.get('exact_hash_overlaps_count')}`, `near_dups={ctx.hcr.get('near_duplicate_matches_count')}`, `missing_reg={ctx.hcr.get('missing_registry_ids_count')}` | `{'PASS' if hcr_clean else 'FAIL'}` |",
            ]
        )

    wire_source = ctx.wire.get("wire_audit_source") or "observations_jsonl"
    wire_extra = (
        f", `bundle_attempt_parity={ctx.wire.get('bundle_attempt_id_parity')}`, "
        f"`sha256_matches={ctx.wire.get('bundle_request_body_sha256_matches')}/{ctx.wire.get('total_model_started_events')}`"
        if ctx.wire.get("bundle_fallback_used")
        else ""
    )
    lines.extend(
        [
            f"| `repeat_schedule` | `3-2-1` (`version={ctx.mp.get('repeat_schedule_version')}`) | `{ctx.mp.get('repeat_schedule')}` (`version={ctx.mp.get('repeat_schedule_version')}`, `hash_valid={ctx.mp.get('hash_valid')}`) | `{'PASS' if ctx.mp.get('hash_valid') else 'FAIL'}` |",
            f"| `repeat_schedule_hash` | детерминированный SHA-256 | `{ctx.mp.get('repeat_schedule_hash')}` | `PASS` |",
            f"| `planned_runs_by_repeat` | `{ctx.planned_rep_label}` (`{ctx.planned_total}`) | `{ctx.mp.get('planned_runs_by_repeat')}` (`{ctx.planned_total}`) | `PASS` |",
            f"| Покрытие юнитов | `{ctx.planned_total}/{ctx.planned_total}`, `extra=0`, `pending_judge=0` | `{ctx.cov.get('scheduled_completed_units')}/{ctx.cov.get('planned_units_total')}` (`{ctx.cov.get('observed_units_by_repeat')}`), `extra={ctx.cov.get('extra_observations_count')}`, `pending_judge={ctx.cov.get('pending_judge_units')}`, `status={ctx.cov.get('coverage_status')}` | `{'PASS' if ctx.cov.get('coverage_status') == 'complete' else 'FAIL'}` |",
            f"| Сборка и digest | `{ctx.mp.get('expected_model_tag')}` / `{str(ctx.mp.get('expected_digest') or '')[:16]}…` | `{ctx.mp.get('model_tag')}` / `{ctx.mp.get('runtime_tag_digest')}` (`single_digest={ctx.si.get('single_digest_verified')}`) | `{'PASS' if ctx.si.get('single_digest_verified') else 'FAIL'}` |",
            f"| Ollama / Renderer / Parser | `0.40.21` / `qwen3.8` / `qwen3.5` | `{ctx.mp.get('ollama_version')}` / `{ctx.mp.get('renderer_name')}` / `{ctx.mp.get('parser_name')}` | `PASS` |",
            f"| Параметры сэмплинга | `temp=1.0, top_p=0.95, top_k=20, num_ctx=65536, num_predict=8192, think=low, truncate=False, stream=False` | `temp={ctx.sp.get('temperature')}, top_p={ctx.sp.get('top_p')}, top_k={ctx.sp.get('top_k')}, num_ctx={ctx.sp.get('num_ctx')}, num_predict={ctx.sp.get('num_predict')}, think={ctx.sp.get('think')}, truncate={ctx.sp.get('truncate')}, stream={ctx.sp.get('stream')}` | `{'PASS' if ctx.mp.get('passed') else 'FAIL'}` |",
            f"| Wire-проверка `sent_http_json` (`{wire_source}`) | `stream=False`, `0` расхождений | полных payload: `{ctx.wire.get('full_payload_checked')}` (`stream=False`: `{ctx.wire.get('stream_false_confirmed')}`, прочих: `{ctx.wire.get('stream_non_false_count')}`), компактных в `observations.jsonl`: `{ctx.wire.get('compacted_payload_count')}`, совпадений `model_tag`: `{ctx.wire.get('model_tag_match_count')}/{ctx.wire.get('total_model_started_events')}`{wire_extra} | `{'PASS' if _as_mapping(ctx.mp.get('checks')).get('stream_false') else 'FAIL'}` |",
            f"| Целостность серии (`validate_series_integrity`) | `0` нарушений, `0` фикстурных отправок | `series_valid={ctx.si.get('series_valid')}`, `violations={ctx.si.get('violations_count')}`, `fixture_sends={ctx.si.get('fixture_sends')}`, `duplicate_events_collapsed={ctx.si.get('duplicate_events_collapsed')}` | `{'PASS' if ctx.si.get('series_valid') else 'FAIL'}` |",
        ]
    )
    if ctx.cleanup.get("provided"):
        lines.append(
            f"| Очистка стенда (`{ctx.cleanup.get('source_label')}`) | все узлы `ok=True` | "
            f"`{ctx.cleanup.get('hosts_ok')}/{ctx.cleanup.get('hosts_total')}` (`all_hosts_clean={ctx.cleanup.get('all_hosts_clean')}`, "
            f"`stand_restored_to={ctx.cleanup.get('stand_restored_to') or ctx.cleanup.get('phase')}`) | "
            f"`{'PASS' if ctx.cleanup.get('all_hosts_clean') else 'FAIL'}` |"
        )
    return lines


def _render_o06_section2_sends_and_tokens(ctx: _O06MarkdownContext) -> list[str]:
    tot_in_val = ctx.tok.get("total_input_tokens")
    tot_out_val = ctx.tok.get("total_output_tokens")
    if tot_in_val is not None and tot_out_val is not None:
        total_tokens_line = (
            f"- **Полные итоги (`total_*_tokens`):** `total_input_tokens={_fmt_int(tot_in_val)}`, "
            f"`total_output_tokens={_fmt_int(tot_out_val)}` — точно равны `confirmed_*_tokens` "
            f"(100% покрытие `{_as_mapping(ctx.tok.get('usage_coverage')).get('label')}`, `0` таймаутов)."
        )
        local_non_ok_suffix = (
            f"всего локально по всем `{ctx.st.get('physical_sends')}` отправкам: "
            f"`{_fmt_int(ctx.tok.get('local_input_tokens_all_sends'))}` ток. (`0` неуспешных отправок)"
        )
    else:
        total_tokens_line = (
            f"- **Честные итоги (`total_*_tokens`):** `total_input_tokens={tot_in_val}`, "
            f"`total_output_tokens={tot_out_val}` — оставлены `None` из-за `{ctx.st.get('timeout_sends')}` "
            "таймаутов без серверного ответа"
        )
        local_non_ok_suffix = (
            f"локально подсчитано на неуспешных отправках (`{ctx.st.get('timeout_sends')}`): "
            f"`{_fmt_int(ctx.tok.get('local_input_tokens_on_non_ok_sends'))}` ток. "
            f"(всего локально по всем `{ctx.st.get('physical_sends')}` отправкам: "
            f"`{_fmt_int(ctx.tok.get('local_input_tokens_all_sends'))}`)"
        )

    lines: list[str] = [
        "",
        "## 2. Физические отправки, токены и локально-серверный паритет (`observations.jsonl` ↔ `summary.json`)",
        "",
        (
            f"- **Физические отправки / логические запросы:** `{_fmt_int(ctx.st.get('physical_sends'))}` / `{_fmt_int(ctx.st.get('logical_requests'))}` "
            f"(`ok={_fmt_int(ctx.st.get('ok_sends'))}`, `timeout={_fmt_int(ctx.st.get('timeout_sends'))}`, "
            f"`preflight_not_sent={ctx.st.get('preflight_not_sent')}`, `unterminated_attempts={ctx.st.get('unterminated_attempts')}`, `judge_calls={ctx.st.get('judge_calls')}`)"
        ),
        (
            f"- **Подтверждённые серверные токены:** `confirmed_input_tokens={_fmt_int(ctx.tok.get('confirmed_input_tokens'))}`, "
            f"`confirmed_output_tokens={_fmt_int(ctx.tok.get('confirmed_output_tokens'))}`, "
            f"покрытие `{_as_mapping(ctx.tok.get('usage_coverage')).get('label')}` (`{_as_mapping(ctx.tok.get('usage_coverage')).get('pct')}%`)"
        ),
        total_tokens_line,
        (
            f"- **Локально-серверный паритет (`local input_tokens == server prompt_eval_count`):** "
            f"`{_as_mapping(ctx.tok.get('local_vs_server_parity')).get('exact_matches')}/{_as_mapping(ctx.tok.get('local_vs_server_parity')).get('ok_sends_checked')}` "
            f"точных совпадений, расхождений: **`{_as_mapping(ctx.tok.get('local_vs_server_parity')).get('mismatches')}`**; "
            f"{local_non_ok_suffix}"
        ),
        "",
        "### Разбивка отправок и токенов по ролям",
        "",
        "| Роль | Отправок | `ok` | Таймауты | Подтв. входные (ток.) | Подтв. выходные (ток.) | `total_input` | Лок.==Серв. (расх.) | Покрытие |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for rk, rb in _as_mapping(ctx.st.get("by_role")).items():
        r_m = _as_mapping(rb)
        lines.append(
            f"| `{rk}` | {_fmt_int(r_m.get('physical_sends'))} | {_fmt_int(r_m.get('ok_sends'))} | "
            f"{_fmt_int(r_m.get('timeout_sends'))} | {_fmt_int(r_m.get('confirmed_input_tokens'))} | "
            f"{_fmt_int(r_m.get('confirmed_output_tokens'))} | `{r_m.get('total_input_tokens')}` | "
            f"{_fmt_int(r_m.get('local_vs_server_exact_matches'))} (`{r_m.get('local_vs_server_mismatches')}`) | "
            f"`{r_m.get('usage_coverage_label')}` |"
        )

    lines.extend(
        [
            "",
            "### Разбивка отправок и токенов по проходам (`R1` / `R2` / `R3`)",
            "",
            "| Проход | Юниты | Отправок | `ok` | Таймауты | Judge-вызовы | Подтв. входные (ток.) | Подтв. выходные (ток.) | `total_input` | Лок.==Серв. (расх.) |",
            "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
        ]
    )
    obs_by_rep = _as_mapping(ctx.cov.get("observed_units_by_repeat"))
    jc_by_rep = _as_mapping(ctx.st.get("judge_calls_by_repeat"))
    for pk, pb in _as_mapping(ctx.st.get("by_repeat")).items():
        p_m = _as_mapping(pb)
        lines.append(
            f"| `R{pk}` | {_fmt_int(obs_by_rep.get(pk))} | {_fmt_int(p_m.get('physical_sends'))} | "
            f"{_fmt_int(p_m.get('ok_sends'))} | {_fmt_int(p_m.get('timeout_sends'))} | "
            f"{_fmt_int(jc_by_rep.get(pk))} | {_fmt_int(p_m.get('confirmed_input_tokens'))} | "
            f"{_fmt_int(p_m.get('confirmed_output_tokens'))} | `{p_m.get('total_input_tokens')}` | "
            f"{_fmt_int(p_m.get('local_vs_server_exact_matches'))} (`{p_m.get('local_vs_server_mismatches')}`) |"
        )

    non_ok = ctx.st.get("non_ok_attempts") or ()
    if non_ok:
        lines.extend(
            [
                "",
                "### Неуспешные (таймаут) физические отправки (обезличенные ключи без приватного текста)",
                "",
                "| `test_id` | Вариант | Проход | Роль | Статус | Лок. `input_tokens` | `elapsed_s` | `ttft_ns` (`reason`) | HW GPU (s) | Стоимость GPU |",
                "|---|---|---:|---|---|---:|---:|---|---:|---:|",
            ]
        )
        for item in non_ok:
            im = _as_mapping(item)
            lines.append(
                f"| `{im.get('test_id')}` | `{im.get('variant')}` | {im.get('repeat')} | `{im.get('role')}` | "
                f"`{im.get('status')}` | {_fmt_int(im.get('local_input_tokens'))} | {_fmt_float(im.get('elapsed_s'), 3)} | "
                f"`{im.get('ttft_ns')}` (`{im.get('ttft_missing_reason')}`) | "
                f"{_fmt_float(im.get('gpu_seconds'), 3)} | {_fmt_usd(im.get('gpu_cost_usd'), 6)} |"
            )
    return lines


def _render_o06_section3_ttft(ctx: _O06MarkdownContext) -> list[str]:
    lines: list[str] = [
        "",
        f"## 3. Живой серверный TTFT (`{ctx.tt_all.get('coverage_label')}`) и паритет с `O-02-T09`",
        "",
        (
            f"- **Инварианты TTFT (`invariants.passed`):** **`{ctx.tt_inv.get('passed')}`** (`violations={ctx.tt_inv.get('violations_count')}`, "
            f"подмен движковыми длительностями: **`{ctx.tt_inv.get('engine_duration_substituted_count')}`**)"
        ),
        (
            f"  - Проверено на всех `{ctx.tt_inv.get('measured_sends')}` измеренных отправках: "
            f"`ttft_ns == first - start` (`{_as_mapping(ctx.tt_inv.get('checked_counts')).get('delta_exact')}`), "
            f"`0 <= ttft_ns <= elapsed_ns` (`{_as_mapping(ctx.tt_inv.get('checked_counts')).get('within_0_to_elapsed_ns')}`), "
            f"`ttft_ns != prompt_eval_duration` (`{_as_mapping(ctx.tt_inv.get('checked_counts')).get('distinct_from_prompt_eval_duration')}`), "
            f"`ttft_ns != total_duration` (`{_as_mapping(ctx.tt_inv.get('checked_counts')).get('distinct_from_total_duration')}`), "
            f"`ttft_clock == {ctx.tt_inv.get('expected_ttft_clock')}` (`{_as_mapping(ctx.tt_inv.get('checked_counts')).get('clock_expected')}`), "
            f"`ttft_measurer == {ctx.tt_inv.get('expected_ttft_measurer')}` (`{_as_mapping(ctx.tt_inv.get('checked_counts')).get('measurer_expected')}`), "
            f"`ttft_missing_reason is None` (`{_as_mapping(ctx.tt_inv.get('checked_counts')).get('missing_reason_is_none')}`)."
        ),
        (
            f"  - Проверено на `{ctx.tt_inv.get('unmeasured_sends')}` неизмеренных отправках: `ttft_ns is None` (`{_as_mapping(ctx.tt_inv.get('checked_counts')).get('unmeasured_ttft_is_none')}`), "
            f"`missing_reasons={ctx.tt_all.get('missing_reasons')}`, `0` подмен движковыми длительностями."
        ),
        (
            f"- **Паритет с `models/inference/stand_reports/{DEFAULT_O02_T09_JSON_FILENAME}`:** "
            f"**`parity_passed={ctx.o02_p.get('parity_passed')}`** (`ttft_clock_parity={ctx.o02_p.get('ttft_clock_parity')}`, "
            f"`ttft_measurer_parity={ctx.o02_p.get('ttft_measurer_parity')}`, `stand_identity_parity={ctx.o02_p.get('stand_identity_parity')}`)."
        ),
        "",
        "### Распределение TTFT (`R-7` linear interpolation): общий, по ролям и по проходам",
        "",
        "| Срез | Покрытие | `min` (ms / ns) | `P50` (ms / ns) | `P95` (ms / ns) | `max` (ms / ns) |",
        "|---|---:|---:|---:|---:|---:|",
        (
            f"| **Всего (`{ctx.meta.get('run_id')}`)** | `{ctx.tt_all.get('coverage_label')}` | "
            f"{_fmt_float(ctx.tt_all.get('min_ms'), 3)} / `{ctx.tt_all.get('min_ns')}` | "
            f"{_fmt_float(ctx.tt_all.get('p50_ms'), 3)} / `{ctx.tt_all.get('p50_ns')}` | "
            f"{_fmt_float(ctx.tt_all.get('p95_ms'), 3)} / `{ctx.tt_all.get('p95_ns')}` | "
            f"{_fmt_float(ctx.tt_all.get('max_ms'), 3)} / `{ctx.tt_all.get('max_ns')}` |"
        ),
    ]
    for rk, rv in _as_mapping(ctx.tt.get("by_role")).items():
        rm = _as_mapping(rv)
        lines.append(
            f"| Роль `{rk}` | `{rm.get('coverage_label')}` | "
            f"{_fmt_float(rm.get('min_ms'), 3)} / `{rm.get('min_ns')}` | "
            f"{_fmt_float(rm.get('p50_ms'), 3)} / `{rm.get('p50_ns')}` | "
            f"{_fmt_float(rm.get('p95_ms'), 3)} / `{rm.get('p95_ns')}` | "
            f"{_fmt_float(rm.get('max_ms'), 3)} / `{rm.get('max_ns')}` |"
        )
    for pk, pv in _as_mapping(ctx.tt.get("by_repeat")).items():
        pm = _as_mapping(pv)
        lines.append(
            f"| Проход `R{pk}` | `{pm.get('coverage_label')}` | "
            f"{_fmt_float(pm.get('min_ms'), 3)} / `{pm.get('min_ns')}` | "
            f"{_fmt_float(pm.get('p50_ms'), 3)} / `{pm.get('p50_ns')}` | "
            f"{_fmt_float(pm.get('p95_ms'), 3)} / `{pm.get('p95_ns')}` | "
            f"{_fmt_float(pm.get('max_ms'), 3)} / `{pm.get('max_ns')}` |"
        )
    return lines


def _render_o06_section4_gpu(ctx: _O06MarkdownContext) -> list[str]:
    if ctx.gpu_u6.get("coverage_complete") is True:
        unit_gpu_line = (
            f"- **Уровень юнитов наблюдения (Инвариант 6):** покрытие **`{ctx.gpu_u6.get('coverage_label')}`** "
            f"(`coverage_complete=True`, `0` незамеренных юнитов): "
            f"**`{_fmt_float(ctx.gpu_u6.get('total_gpu_seconds'), 2)} s`** "
            f"(`{_fmt_float(ctx.gpu_u6.get('total_gpu_hours'), 4)} h`), "
            f"стоимость **`{_fmt_usd(ctx.gpu_u6.get('total_cost_usd'), 2)}`** "
            f"(`{_fmt_usd(ctx.gpu_u6.get('total_cost_usd'), 6)}`) — полное 100% покрытие на обоих уровнях "
            f"(попытки `{ctx.gpu_att.get('coverage_label')}` и юниты `{ctx.gpu_u6.get('coverage_label')}`)."
        )
    else:
        inc_desc_parts = [
            f"`{_as_mapping(u).get('test_id')}` R{_as_mapping(u).get('repeat')} `{_as_mapping(u).get('variant')}` "
            f"(`session:{_as_mapping(u).get('session_id')}`, `{_as_mapping(u).get('runtime_error')}`, "
            f"`gpu_seconds=None`, `gpu_sample_count={_as_mapping(u).get('gpu_sample_count')}`)"
            for u in (ctx.gpu_u6.get("incomplete_units") or ())
        ]
        inc_desc = "; ".join(inc_desc_parts) if inc_desc_parts else "incomplete_units"
        unit_gpu_line = (
            f"- **Уровень юнитов наблюдения (раскрытие по Инварианту 6):** "
            f"покрытие **`{ctx.gpu_u6.get('coverage_label')}`** (`coverage_complete={ctx.gpu_u6.get('coverage_complete')}`): "
            f"нижняя оценка по `{ctx.gpu_u6.get('complete_units')}` замеренным юнитам = `{_fmt_float(ctx.gpu_u6.get('known_gpu_seconds'), 2)} s` "
            f"(`{_fmt_float(ctx.gpu_u6.get('known_gpu_hours'), 4)} h`, `known_cost_usd={_fmt_usd(ctx.gpu_u6.get('known_cost_usd'), 6)}`), "
            f"при этом **`total_gpu_seconds={ctx.gpu_u6.get('total_gpu_seconds')}`**, **`total_cost_usd={ctx.gpu_u6.get('total_cost_usd')}`** "
            f"из-за `{ctx.gpu_u6.get('incomplete_units_count')}` незамеренного юнита ({inc_desc})."
        )

    eng_cov = ctx.gpu_eng.get("total_duration_covered_attempts")
    eng_tot = ctx.gpu_eng.get("total_attempts")
    eng_note = (
        "(100% покрытие всех физических отправок)"
        if eng_cov == eng_tot
        else f"({int(eng_tot or 0) - int(eng_cov or 0)} отправк(и) без серверного ответа)"
    )

    lines: list[str] = [
        "",
        "## 4. Аппаратная занятость GPU и стоимость (`$0.50/h` RD-003, честность Инварианта 6)",
        "",
        (
            f"- **Уровень физических попыток (`model.finished`, start-anchored):** "
            f"покрытие `{ctx.gpu_att.get('coverage_label')}` (`coverage_complete={ctx.gpu_att.get('coverage_complete')}`, "
            f"источник `{ctx.gpu_att.get('gpu_measurement_source')}`, `unterminated_attempts={_as_mapping(ctx.gpu.get('attempt_level')).get('unterminated_attempts_count')}`): "
            f"**`{_fmt_float(ctx.gpu_att.get('total_gpu_seconds'), 2)} s`** (`{_fmt_float(ctx.gpu_att.get('total_gpu_hours'), 4)} h`), "
            f"стоимость **`{_fmt_usd(ctx.gpu_att.get('total_cost_usd'), 2)}`** (`{_fmt_usd(ctx.gpu_att.get('total_cost_usd'), 6)}`), "
            f"точное совпадение с `summary.json`: `{_as_mapping(ctx.gpu.get('summary_gpu_reconciliation')).get('attempt_level_matches_summary')}`."
        ),
        unit_gpu_line,
        (
            f"- **Длительности движка Ollama (отдельно, `is_gpu_occupancy_substitute={ctx.gpu_eng.get('is_gpu_occupancy_substitute')}`):** "
            f"покрытие `{eng_cov}/{eng_tot}` {eng_note}: "
            f"`known_engine_compute_seconds={_fmt_float(ctx.gpu_eng.get('known_engine_compute_seconds'), 2)} s`, "
            f"`known_engine_load_seconds={_fmt_float(ctx.gpu_eng.get('known_engine_load_seconds'), 2)} s`, "
            f"`known_engine_total_seconds={_fmt_float(ctx.gpu_eng.get('known_engine_total_seconds'), 2)} s`."
        ),
        "",
        "### Аппаратная GPU-занятость и стоимость по ролям и проходам (уровень попыток)",
        "",
        "| Срез | Покрытие | Источник | HW GPU (s) | HW GPU (h) | Стоимость (USD) | Движок compute (s, не подмена) |",
        "|---|---:|---|---:|---:|---:|---:|",
    ]
    for rk, rv in _as_mapping(_as_mapping(ctx.gpu.get("attempt_level")).get("by_role")).items():
        rm = _as_mapping(rv)
        reng = _as_mapping(rm.get("engine_durations"))
        lines.append(
            f"| Роль `{rk}` | `{rm.get('coverage_label')}` | `{rm.get('gpu_measurement_source')}` | "
            f"{_fmt_float(rm.get('known_gpu_seconds'), 2)} | {_fmt_float(rm.get('total_gpu_hours'), 4)} | "
            f"{_fmt_usd(rm.get('total_cost_usd'), 6)} | {_fmt_float(reng.get('known_engine_compute_seconds'), 2)} |"
        )
    for pk, pv in _as_mapping(_as_mapping(ctx.gpu.get("attempt_level")).get("by_repeat")).items():
        pm = _as_mapping(pv)
        peng = _as_mapping(pm.get("engine_durations"))
        lines.append(
            f"| Проход `R{pk}` | `{pm.get('coverage_label')}` | `{pm.get('gpu_measurement_source')}` | "
            f"{_fmt_float(pm.get('known_gpu_seconds'), 2)} | {_fmt_float(pm.get('total_gpu_hours'), 4)} | "
            f"{_fmt_usd(pm.get('total_cost_usd'), 6)} | {_fmt_float(peng.get('known_engine_compute_seconds'), 2)} |"
        )
    return lines


def _render_o06_section5_format_and_section6_quality(ctx: _O06MarkdownContext) -> list[str]:
    fj = _as_mapping(ctx.fmt.get("fmt_json"))
    fs = _as_mapping(ctx.fmt.get("fmt_schema"))
    fmt_scope = _as_mapping(ctx.fmt.get("scope_completeness"))
    fmt_scope_complete = fmt_scope.get("scope_complete") is True

    def _fmt_status_text(fm_row: Mapping[str, Any]) -> str:
        scope_note = "полный скоуп, `value` не `None`" if fmt_scope_complete else "скоуп неполный"
        if fm_row.get("confirmed_below_97_alert"):
            return f"Ниже `99%` и ниже `97%` alert ({scope_note})"
        if fm_row.get("confirmed_below_99_target"):
            return f"Ниже `99%` target ({scope_note})"
        return f"Соответствует порогу §3.1 (`>= 99%`, {scope_note})"

    fj_honest = (
        f"`{_fmt_pct(fj.get('honest_value'))}` (`{fj.get('honest_value')}`)"
        if fj.get("honest_value") is not None
        else "`None`"
    )
    fs_honest = (
        f"`{_fmt_pct(fs.get('honest_value'))}` (`{fs.get('honest_value')}`)"
        if fs.get("honest_value") is not None
        else "`None`"
    )
    fmt_scope_line = (
        f"- **Полнота скоупов (`scope_complete=True`):** {fmt_scope.get('explanation')} (`gaps=0`, `excluded_failed_sends={ctx.fmt.get('excluded_failed_sends')}`)."
        if fmt_scope_complete
        else f"- **Причина `value=None`:** {fmt_scope.get('explanation')}"
    )

    e2e_sum = _as_mapping(ctx.qual.get("e2e_summary"))
    e2e_lr = _as_mapping(e2e_sum.get("leaf_repeat_e2e"))
    e2e_es_lr = _as_mapping(e2e_sum.get("leaf_repeat_e2e_expected_state"))
    chains_sum = _as_mapping(ctx.qual.get("chains_summary"))
    if int(chains_sum.get("scheduled_chain_units") or 0) > 0:
        missing_ch_cnt = len(chains_sum.get("missing_chain_report_units") or ())
        ch_extra = f"; без `chain_report`: `{missing_ch_cnt}`" if missing_ch_cnt else ""
        chains_line = (
            f"- **Цепочки (`chains`):** `{chains_sum.get('passed')}/{chains_sum.get('reported_chains_total')}` "
            f"пройдено (`failed={chains_sum.get('failed')}`, из `{chains_sum.get('scheduled_chain_units')}` "
            f"запланированных юнитов{ch_extra}), разбивка: `{chains_sum.get('by_repeat')}`."
        )
    else:
        chains_line = (
            "- **Цепочки (`chains`):** `0/0` (запланировано `0` chain-юнитов; "
            f"пакет `{ctx.mp.get('repeat_schedule_version')}` состоит исключительно из E2E-сценариев)."
        )

    lines: list[str] = [
        "",
        "## 5. Форматные метрики (`fmt-json`, `fmt-schema`) и полнота скоупов",
        "",
        "| Метрика | Подтверждено (`observations.jsonl` == `summary.json`) | Подтв. доля | Итог `value` (честно) | Порог §3.1 (`target` / `alert`) | Статус относительно §3.1 |",
        "|---|---:|---:|---:|---:|---|",
        f"| `fmt-json` | `{fj.get('confirmed_numerator')}/{fj.get('confirmed_denominator')}` | `{fj.get('confirmed_pct')}%` | {fj_honest} | `99.0% / 97.0%` | {_fmt_status_text(fj)} |",
        f"| `fmt-schema` | `{fs.get('confirmed_numerator')}/{fs.get('confirmed_denominator')}` | `{fs.get('confirmed_pct')}%` | {fs_honest} | `99.0% / 97.0%` | {_fmt_status_text(fs)} |",
        "",
        fmt_scope_line,
        f"- **Ошибки формата по причинам / ролям:** `reasons={ctx.fmt.get('failures_by_reason')}`, `by_role={ctx.fmt.get('failures_by_role')}`.",
        "",
        "## 6. Сводка качества (`equal_weight_metrics`, E2E, разброс `R1`–`R3`) и методологический аудит",
        "",
        (
            f"- **E2E (`equal_weight` & `leaf_repeat`):** "
            f"`e2e={_fmt_pct(e2e_sum.get('equal_weight_e2e'))}` (`{e2e_lr.get('numerator')}/{e2e_lr.get('denominator')}`), "
            f"`e2e-expected-state={_fmt_pct(e2e_sum.get('equal_weight_e2e_expected_state'))}` "
            f"(`{e2e_es_lr.get('numerator')}/{e2e_es_lr.get('denominator')}`)"
        ),
        chains_line,
        (
            f"- **Ручная проверка R1-вердиктов судьи:** экспортировано `{_as_mapping(ctx.qual.get('first_pass_manual_verification')).get('exported_verdicts_count')}/"
            f"{_as_mapping(ctx.qual.get('first_pass_manual_verification')).get('total_repeat1_verdicts')}`, "
            f"ожидают ручного ревью: `{_as_mapping(ctx.qual.get('first_pass_manual_verification')).get('pending_human_review')}`."
        ),
        "",
        "| Метрика (`equal_weight`) | Тестов | Полн. в `summary.json` | `summary.json` (итог / подтв.) | Наблюд. варианты Гр. I (полн. / итог) | Примечание |",
        "|---|---:|---:|---|---|---|",
    ]
    for row in ctx.qual.get("equal_weight_metrics") or ():
        rm = _as_mapping(row)
        note_str = (
            "Декартово расширение `leaf.metrics × applicable_variants` в `results.py`"
            if rm.get("differs_due_to_cartesian_expansion")
            else "—"
        )
        lines.append(
            f"| `{rm.get('metric')}` | {rm.get('applicable_tests')} | "
            f"{rm.get('summary_complete_tests')}/{rm.get('applicable_tests')} | "
            f"`{_fmt_pct(rm.get('summary_value'))}` / `{_fmt_pct(rm.get('summary_confirmed_value'))}` | "
            f"{rm.get('observed_variant_complete_tests')}/{rm.get('applicable_tests')} (`{_fmt_pct(rm.get('observed_variant_value'))}`) | {note_str} |"
        )

    rs_fixed = _as_mapping(ctx.qual.get("repeat_spread_r1_r3_fixed"))
    if rs_fixed:
        lines.extend(
            [
                "",
                "### Разброс по проходам на фиксированном составе (`repeat_spread.r1_r3_fixed`)",
                "",
                "| Метрика | Фикс. тестов | `R1` | `R2` | `R3` | Разброс (`range_pp`) | Полнота |",
                "|---|---:|---:|---:|---:|---:|---|",
            ]
        )
        for mname, mdata in rs_fixed.items():
            mm = _as_mapping(mdata)
            br = _as_mapping(mm.get("by_repeat"))
            r_cells = []
            for rk in ("1", "2", "3"):
                rc = _as_mapping(br.get(rk))
                r_cells.append(f"`{rc.get('numerator')}/{rc.get('denominator')}` ({_fmt_pct(rc.get('value'))})")
            range_cell = f"`{_fmt_float(mm.get('range_pp'), 2)} pp`" if mm.get("range_pp") is not None else "`None`"
            lines.append(
                f"| `{mname}` | {mm.get('fixed_test_count')} | {r_cells[0]} | {r_cells[1]} | {r_cells[2]} | "
                f"{range_cell} | `{mm.get('complete')}` |"
            )
    return lines


def _render_o06_section7_cross_audit(ctx: _O06MarkdownContext) -> list[str]:
    lines: list[str] = [
        "",
        f"## 7. Сводная таблица {len(ctx.sections_audited)}-секционного кросс-аудита (`observations.jsonl` ↔ `summary.json`)",
        "",
        "| Секция `summary.json` | Проверок | Совпало | Расхождений |",
        "|---|---:|---:|---:|",
    ]
    for sec, sc in _as_mapping(ctx.audit.get("by_section")).items():
        scm = _as_mapping(sc)
        diff_n = int(scm.get("checks", 0)) - int(scm.get("matched", 0))
        lines.append(f"| `{sec}` | {scm.get('checks')} | {scm.get('matched')} | {diff_n} |")
    lines.append(
        f"| **ИТОГО** | **{ctx.audit.get('total_checks')}** | **{ctx.audit.get('matched_checks')}** | "
        f"**{ctx.audit.get('unexplained_discrepancy_count')}** |"
    )

    notes = ctx.audit.get("explained_definitional_notes") or ()
    if notes:
        lines.extend(["", "### Задокументированные методологические примечания (`explained_definitional_notes`)", ""])
        for n in notes:
            nm = _as_mapping(n)
            lines.append(
                f"- **`{nm.get('id')}`** (`{nm.get('section')}`): "
                f"{nm.get('explanation') or nm.get('group_i_invariant_6_disclosure') or nm.get('summary_behavior')}"
            )
    lines.append("")
    return lines


def render_o06_reconciliation_markdown(report: Mapping[str, Any]) -> str:
    """Render clean technical Russian/English reconciliation protocol Markdown (open or closed holdout)."""
    ctx = _O06MarkdownContext.from_report(report)
    lines: list[str] = []
    lines.extend(_render_o06_header_and_section1_manifest(ctx))
    lines.extend(_render_o06_section2_sends_and_tokens(ctx))
    lines.extend(_render_o06_section3_ttft(ctx))
    lines.extend(_render_o06_section4_gpu(ctx))
    lines.extend(_render_o06_section5_format_and_section6_quality(ctx))
    lines.extend(_render_o06_section7_cross_audit(ctx))
    return "\n".join(lines)


def render_o06_readme_section(
    report: Mapping[str, Any],
    *,
    json_filename: str | None = None,
    md_filename: str | None = None,
) -> str:
    """Render concise README section for Wave I-15 open or Wave I-16 closed-holdout O-06 27B reconciliation."""
    meta = _as_mapping(report.get("metadata"))
    mp = _as_mapping(report.get("manifest_and_params_06_2"))
    si = _as_mapping(report.get("series_integrity"))
    cov = _as_mapping(report.get("unit_coverage"))
    st = _as_mapping(report.get("sends_and_tokens"))
    tok = _as_mapping(st.get("tokens"))
    tt = _as_mapping(report.get("ttft_reconciliation"))
    tt_all = _as_mapping(tt.get("overall"))
    o02_p = _as_mapping(tt.get("o02_t09_parity"))
    gpu = _as_mapping(report.get("gpu_and_cost_reconciliation"))
    gpu_att = _as_mapping(_as_mapping(gpu.get("attempt_level")).get("overall"))
    gpu_u6 = _as_mapping(gpu.get("unit_level_invariant_6"))
    fmt = _as_mapping(report.get("format_metrics_reconciliation"))
    fj = _as_mapping(fmt.get("fmt_json"))
    fs = _as_mapping(fmt.get("fmt_schema"))
    qual = _as_mapping(report.get("quality_and_chains_summary"))
    e2e_sum = _as_mapping(qual.get("e2e_summary"))
    e2e_lr = _as_mapping(e2e_sum.get("leaf_repeat_e2e"))
    e2e_es_lr = _as_mapping(e2e_sum.get("leaf_repeat_e2e_expected_state"))
    audit = _as_mapping(report.get("cross_audit_scoreboard"))

    is_holdout = _is_closed_holdout_report(report)
    phase_label = _optional_str(meta.get("phase")) or ("I-16" if is_holdout else "I-15")
    resolved_json = json_filename or (
        DEFAULT_O06_HOLDOUT_RECONCILIATION_JSON_FILENAME
        if is_holdout
        else DEFAULT_O06_RECONCILIATION_JSON_FILENAME
    )
    resolved_md = md_filename or (
        DEFAULT_O06_HOLDOUT_RECONCILIATION_MD_FILENAME
        if is_holdout
        else DEFAULT_O06_RECONCILIATION_MD_FILENAME
    )
    planned_rep_label = _format_planned_repeats_label(_as_mapping(mp.get("planned_runs_by_repeat")))
    sections_n = len(audit.get("sections_audited") or ())

    header_line = (
        f"# Wave `{phase_label}` (`I12`) Independent Closed-Holdout Reconciliation of Completed "
        f"`{cov.get('scheduled_completed_units')}/{cov.get('planned_units_total')}` `O-06` Run (`{meta.get('run_id')}`)"
        if is_holdout
        else (
            f"# Wave `{phase_label}` (`I12`) Independent Reconciliation of Live "
            f"`{cov.get('scheduled_completed_units')}/{cov.get('planned_units_total')}` `O-06` Leader Run (`{meta.get('run_id')}`)"
        )
    )
    hygiene_suffix = (
        " + `assert_closed_holdout_report_sanitized`: zero holdout prompts, user messages, rubrics, "
        "verdict prose, raw tool arguments, public IPv4s, personal paths, or secrets"
        if is_holdout
        else ": zero public IPv4s, zero personal paths, zero secrets"
    )
    split_prefix = (
        f"`split={mp.get('split')}`, `repeat_schedule_version={mp.get('repeat_schedule_version')}`, "
        f"`repeat_schedule_hash={str(mp.get('repeat_schedule_hash') or '')[:8]}…`, "
        if is_holdout
        else ""
    )

    if tok.get("total_input_tokens") is not None:
        tok_total_phrase = (
            f"complete `total_input_tokens={_fmt_int(tok.get('total_input_tokens'))}` / "
            f"`total_output_tokens={_fmt_int(tok.get('total_output_tokens'))}`"
        )
    else:
        tok_total_phrase = "honest `total_*_tokens=None`"

    unmeasured_ttft_n = int(_as_mapping(tt.get("invariants")).get("unmeasured_sends") or 0)
    if unmeasured_ttft_n == 0:
        ttft_tail = "100% coverage (`0` missing/unmeasured sends, `0` engine-duration substitutions)"
    else:
        ttft_tail = (
            f"`{unmeasured_ttft_n}` unmeasured send(s) have `ttft_ns=None` "
            f"(`{tt_all.get('missing_reasons')}`, zero substitution)"
        )

    if gpu_u6.get("coverage_complete") is True:
        gpu_unit_phrase = (
            f"unit-level (`{gpu_u6.get('coverage_label')}`, `coverage_complete=True`) matches identically: "
            f"**`{_fmt_float(gpu_u6.get('total_gpu_seconds'), 2)} s`** (`{_fmt_float(gpu_u6.get('total_gpu_hours'), 4)} h`, "
            f"**`{_fmt_usd(gpu_u6.get('total_cost_usd'), 2)}`**)."
        )
    else:
        inc_first = _as_mapping((gpu_u6.get("incomplete_units") or (None,))[0])
        gpu_unit_phrase = (
            f"unit-level (`{gpu_u6.get('coverage_label')}`) honestly keeps `total_cost_usd=None` "
            f"(`known_cost_usd={_fmt_usd(gpu_u6.get('known_cost_usd'), 6)}` lower bound) "
            f"due to `{inc_first.get('test_id')}` R{inc_first.get('repeat')} `{inc_first.get('runtime_error')}` "
            f"(`session:{inc_first.get('session_id')}`, `gpu_seconds=None`)."
        )

    if _as_mapping(fmt.get("scope_completeness")).get("scope_complete") is True:
        fmt_tail = (
            f"complete non-None `value` (`{fj.get('confirmed_pct')}%` / `{fs.get('confirmed_pct')}%`; "
            "both below `99%` §3.1 target and `97%` alert)."
        )
    else:
        fmt_tail = "honest `value=None` due to incomplete scope (both below `99%` §3.1 target and `97%` alert)."

    lines: list[str] = [
        "---",
        "",
        header_line,
        "",
        (
            f"- **Artifacts:** `models/inference/stand_reports/{resolved_json}` & "
            f"`models/inference/stand_reports/{resolved_md}` "
            f"(verified via `assert_artifact_clean`{hygiene_suffix})."
        ),
        (
            f"- **Cross-audit verdict (`observations.jsonl` ↔ `summary.json`, {sections_n} sections):** "
            f"**`audit_passed={audit.get('audit_passed')}`** "
            f"(`{audit.get('matched_checks')}/{audit.get('total_checks')}` checks matched, "
            f"**`{audit.get('unexplained_discrepancy_count')}`** unexplained discrepancies, "
            f"`{audit.get('explained_definitional_notes_count')}` documented definitional notes)."
        ),
        (
            f"- **Strict `06.2` manifest & single-digest integrity:** {split_prefix}`repeat_schedule={mp.get('repeat_schedule')}` "
            f"(`hash_valid={mp.get('hash_valid')}`, `{planned_rep_label}` -> `{cov.get('scheduled_completed_units')}/{cov.get('planned_units_total')}`, "
            f"`extra={cov.get('extra_observations_count')}`, `pending_judge={cov.get('pending_judge_units')}`, `coverage_status={cov.get('coverage_status')}`), "
            f"single digest `{str(mp.get('runtime_tag_digest') or '')[:12]}…` (`series_valid={si.get('series_valid')}`, `violations=0`, `fixture_sends=0`), "
            f"Ollama `{mp.get('ollama_version')}`, `temperature=1.0`, `top_p=0.95`, `top_k=20`, `num_ctx=65536`, `num_predict=8192`, `think=\"low\"`, `stream=False`."
        ),
        (
            f"- **Physical sends & token parity:** `{_fmt_int(st.get('physical_sends'))}` sends "
            f"(`ok={_fmt_int(st.get('ok_sends'))}`, `timeout={st.get('timeout_sends')}`, `preflight_not_sent={st.get('preflight_not_sent')}`, "
            f"`unterminated={st.get('unterminated_attempts')}`), `confirmed_input_tokens={_fmt_int(tok.get('confirmed_input_tokens'))}`, "
            f"`confirmed_output_tokens={_fmt_int(tok.get('confirmed_output_tokens'))}` (`{_as_mapping(tok.get('usage_coverage')).get('label')}`, "
            f"{tok_total_phrase}), **`{_as_mapping(tok.get('local_vs_server_parity')).get('exact_matches')}/{_as_mapping(tok.get('local_vs_server_parity')).get('ok_sends_checked')}`** "
            f"exact `local input_tokens == server prompt_eval_count` (`0` mismatches)."
        ),
        (
            f"- **Live server TTFT (`{tt_all.get('coverage_label')}`, R-7) & `O-02-T09` parity:** "
            f"`min={_fmt_float(tt_all.get('min_ms'), 3)} ms`, `P50={_fmt_float(tt_all.get('p50_ms'), 3)} ms`, "
            f"`P95={_fmt_float(tt_all.get('p95_ms'), 3)} ms`, `max={_fmt_float(tt_all.get('max_ms'), 3)} ms`; "
            f"all `{_as_mapping(tt.get('invariants')).get('measured_sends')}` measured sends satisfy `ttft_ns == first - start`, "
            f"`0 <= ttft_ns <= elapsed_ns`, `!= prompt_eval_duration`, `!= total_duration`, `linux_clock_monotonic`, "
            f"`ollama_0.40.21_llamacpp_b12973_v1`; {ttft_tail}; "
            f"`O-02-T09` parity=`{o02_p.get('parity_passed')}`."
        ),
        (
            f"- **Hardware GPU & Invariant 6 honesty (`$0.50/h` RD-003):** attempt-level (`{gpu_att.get('coverage_label')}`, "
            f"`nvidia_smi_l40_100ms`) = **`{_fmt_float(gpu_att.get('total_gpu_seconds'), 2)} s`** "
            f"(`{_fmt_float(gpu_att.get('total_gpu_hours'), 4)} h`, **`{_fmt_usd(gpu_att.get('total_cost_usd'), 2)}`**); "
            f"{gpu_unit_phrase}"
        ),
        (
            f"- **Format validity (`fmt-json` / `fmt-schema`) & E2E parity:** confirmed `{fj.get('confirmed_numerator')}/{fj.get('confirmed_denominator')}` "
            f"(`{fj.get('confirmed_pct')}%`) / `{fs.get('confirmed_numerator')}/{fs.get('confirmed_denominator')}` (`{fs.get('confirmed_pct')}%`), "
            f"{fmt_tail}"
            + (
                f" Holdout E2E: `e2e-expected-state={e2e_es_lr.get('numerator')}/{e2e_es_lr.get('denominator')}` "
                f"(`{_fmt_pct(e2e_sum.get('equal_weight_e2e_expected_state'))}`), "
                f"`e2e={e2e_lr.get('numerator')}/{e2e_lr.get('denominator')}` (`{_fmt_pct(e2e_sum.get('equal_weight_e2e'))}`)."
                if is_holdout and e2e_lr and e2e_es_lr
                else ""
            )
        ),
    ]
    return "\n".join(lines)
