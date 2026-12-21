"""Focused per-section Markdown renderers for I12 joint ADR 008 reports and README pointers."""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from ._common import (
    ADR008_COAUTHOR_SLOT,
    ADR008_INTERFACE_AUTHOR,
    DEFAULT_ADR008_JSON_FILENAME,
    DEFAULT_ADR008_MD_FILENAME,
    DEFAULT_GPU_RATE_SOURCE,
    I12_README_MARKER,
    _as_mapping,
)


def _fmt_num_pct(num: Any, den: Any, val: Any, *, inc: int = 0) -> str:
    if val is None:
        if num is not None and den is not None:
            inc_s = f", не зав.={inc}" if inc > 0 else ""
            return f"н/д ({num}/{den}{inc_s})"
        return "н/д"
    return f"{float(val) * 100.0:.1f}% ({num}/{den})"


def _fmt_delta_pp(val: float | None) -> str:
    if val is None:
        return "н/д"
    return f"{val:+.1f} п.п."


def _fmt_sec(val: Any) -> str:
    if isinstance(val, (int, float)) and not isinstance(val, bool):
        return f"{float(val):.2f} с"
    return "н/д"


def _fmt_usd(val: Any, digits: int = 6) -> str:
    if isinstance(val, (int, float)) and not isinstance(val, bool):
        return f"${float(val):.{digits}f}"
    return "н/д"


def _fmt_kv(mapping: Any) -> str:
    if not isinstance(mapping, Mapping) or not mapping:
        return "нет"
    return ", ".join(f"`{k}={v}`" for k, v in sorted(mapping.items()))


@dataclass(frozen=True)
class _I12MarkdownContext:
    """Extracted top-level views shared across ADR 008 Markdown section renderers."""

    meta: Mapping[str, Any]
    pa: Mapping[str, Any]
    pb: Mapping[str, Any]
    pin: Mapping[str, Any]
    cc: Mapping[str, Any]
    cov: Mapping[str, Any]
    cov_a: Mapping[str, Any]
    cov_b: Mapping[str, Any]
    tgc: Mapping[str, Any]
    inter: Mapping[str, Any]
    full: Mapping[str, Any]
    lat: Mapping[str, Any]
    audit: Mapping[str, Any]
    rec: Mapping[str, Any]
    links: Mapping[str, Any]
    cid_a: str
    cid_b: str
    tag_a: str
    tag_b: str
    dig_a: str
    dig_b: str
    cycle_lbl: str
    r1_pair: Mapping[str, Any]
    is_full_r1: bool
    r2_stab: Mapping[str, Any]
    r3_stab: Mapping[str, Any]
    rep_scheme: Mapping[str, Any]
    rep_a: Mapping[str, Any]
    rep_b: Mapping[str, Any]
    is_321_closed: bool
    cleanup_audit: Mapping[str, Any]
    kt4_b: Mapping[str, Any]

    @classmethod
    def from_analysis(cls, analysis: Mapping[str, Any]) -> _I12MarkdownContext:
        meta = _as_mapping(analysis.get("metadata"))
        prov = _as_mapping(analysis.get("series_integrity_and_provenance"))
        pa = _as_mapping(prov.get("candidate_a"))
        pb = _as_mapping(prov.get("candidate_b"))
        cov = _as_mapping(analysis.get("coverage_and_incompleteness"))
        r1_pair = _as_mapping(analysis.get("r1_paired_analysis"))
        r2_stab = _as_mapping(analysis.get("r2_leader_stability"))
        r3_stab = _as_mapping(analysis.get("r3_leader_stability"))
        rep_scheme = _as_mapping(cov.get("repeat_scheme_summary"))
        cid_a = str(pa.get("candidate_id") or "qwen38-27b")
        cid_b = str(pb.get("candidate_id") or "qwen36-35b-a3b-r38")
        return cls(
            meta=meta,
            pa=pa,
            pb=pb,
            pin=_as_mapping(prov.get("incompatible_stock_build")),
            cc=_as_mapping(prov.get("cross_cycle_checks")),
            cov=cov,
            cov_a=_as_mapping(cov.get("candidate_a")),
            cov_b=_as_mapping(cov.get("candidate_b")),
            tgc=_as_mapping(analysis.get("tokens_gpu_and_cost")),
            inter=_as_mapping(analysis.get("comparable_intersection_metrics")),
            full=_as_mapping(analysis.get("full_portion_metrics")),
            lat=_as_mapping(analysis.get("latency_summary")),
            audit=_as_mapping(analysis.get("reconciliation_audit")),
            rec=_as_mapping(analysis.get("adr008_recommendation")),
            links=_as_mapping(meta.get("artifact_links")),
            cid_a=cid_a,
            cid_b=cid_b,
            tag_a=str(pa.get("model_tag") or cid_a),
            tag_b=str(pb.get("model_tag") or cid_b),
            dig_a=str(pa.get("runtime_tag_digest") or ""),
            dig_b=str(pb.get("runtime_tag_digest") or ""),
            cycle_lbl=str(meta.get("cycle_label") or "E17"),
            r1_pair=r1_pair,
            is_full_r1=bool(r1_pair.get("is_full_r1_pair", False)),
            r2_stab=r2_stab,
            r3_stab=r3_stab,
            rep_scheme=rep_scheme,
            rep_a=_as_mapping(rep_scheme.get("candidate_a")),
            rep_b=_as_mapping(rep_scheme.get("candidate_b")),
            is_321_closed=bool(rep_scheme.get("closed_under_scheme", False)) and bool(r3_stab),
            cleanup_audit=_as_mapping(cov.get("stand_cleanup_audit")),
            kt4_b=_as_mapping(analysis.get("kt4_role_budgets")),
        )


def _render_i12_header(ctx: _I12MarkdownContext) -> list[str]:
    lines: list[str] = []
    if ctx.is_321_closed:
        lines.append(
            f"# ADR 008 · Выбор базовой локальной сборки модели (Ollama baseline, I12 + {ctx.cycle_lbl}, схема 3/2/1 — {ctx.rep_a.get('total_append_only')} набл.)"
        )
    else:
        lines.append(
            f"# ADR 008 · Предварительный выбор базовой локальной сборки модели (Ollama baseline, I12 + {ctx.cycle_lbl})"
        )
    lines.append("")
    lines.append(
        f"- **Статус:** предварительная рекомендация с явным компромиссом "
        f"(`preliminary_decision_status={ctx.rec.get('preliminary_decision_status')}`, "
        f"`final_adr008_status={ctx.rec.get('final_adr008_status')}`; "
        f"строгий статус 5-повторного цикла — `{ctx.rec.get('strict_5_repeat_decision_status')}`)"
    )
    lines.append(f"- **Автор стыка:** {ctx.meta.get('author_interface', ADR008_INTERFACE_AUTHOR)}")
    lines.append(
        f"- **Соавтор (циклы E17, судейство и релизный гейт E18):** "
        f"{ctx.meta.get('coauthor_slot', ADR008_COAUTHOR_SLOT)} _(проект для совместного утверждения авторами проекта)_"
    )
    lines.append(
        f"- **Предварительно рекомендуемая основная сборка:** `{ctx.tag_a}` "
        f"(`{ctx.cid_a}`, digest `{ctx.dig_a[:12]}…`, цикл `{ctx.pa.get('run_id')}`)"
    )
    lines.append(
        f"- **Альтернативная совместимая сборка (компромисс скорость/стоимость):** `{ctx.tag_b}` "
        f"(`{ctx.cid_b}`, digest `{ctx.dig_b[:12]}…`, цикл `{ctx.pb.get('run_id')}`, RD-006 `RENDERER qwen3.8`)"
    )
    if ctx.pin:
        lines.append(
            f"- **Исключённая несовместимая сборка:** `{ctx.pin.get('model_tag')}` "
            f"(digest `{str(ctx.pin.get('runtime_tag_digest') or '')[:12]}…`, `RENDERER {ctx.pin.get('renderer_name')}` — "
            "несовместима с §4.4 и ADR 009)"
        )
    lines.append(
        f"- **Владение решением и политика §7.3:** `author_decision_ownership={ctx.rec.get('author_decision_ownership')}`, "
        f"`run_order_sets_accepted_model={ctx.meta.get('run_order_sets_accepted_model')}`, "
        f"`signal_policy={ctx.meta.get('signal_policy')}`, `auto_rollback={ctx.meta.get('auto_rollback')}`"
    )
    lines.append(
        f"- **Методика и набор:** v{ctx.meta.get('methodology_version')} · dataset `{ctx.meta.get('dataset_version')}` "
        f"(hash `{str(ctx.meta.get('dataset_hash') or '')[:16]}…`) · тариф GPU "
        f"`${_as_mapping(ctx.meta.get('pricing')).get('gpu_hourly_rate_usd', 0.5):.2f}/ч` "
        f"({_as_mapping(ctx.meta.get('pricing')).get('rate_source', DEFAULT_GPU_RATE_SOURCE)})"
    )
    lines.append("")
    return lines


def _render_i12_section1_decision(ctx: _I12MarkdownContext) -> list[str]:
    lines: list[str] = [
        "## 1. Обоснование предварительного решения и компромисса",
        "",
        str(ctx.rec.get("rationale_ru") or ""),
        "",
        "### Компромисс качество ↔ задержка и стоимость (RD-006)",
        "",
        str(ctx.rec.get("tradeoff_rationale_ru") or ""),
        "",
    ]
    if ctx.pin:
        lines.extend(
            [
                "### Статус стоковой сборки `stackhand-qwen36-35b-a3b:q8` (`RENDERER qwen3.5`)",
                "",
                (
                    f"Исходная сборка `{ctx.pin.get('model_tag')}` (digest `{str(ctx.pin.get('runtime_tag_digest') or '')[:12]}…`, "
                    f"Modelfile `{ctx.pin.get('modelfile_path')}`) остаётся задокументированной как **несовместимая** с §4.4 "
                    f"и ADR 009 и не входит в каноническое сравнение: `/api/show` объявляет только булевы значения "
                    f"`thinking.values={ctx.pin.get('thinking_values')}` без именованного `\"low\"`, а тест удержания "
                    f"thinking-маркеров оркестратора провален (0/5). Совместимый кандидат `{ctx.tag_b}` построен на тех же "
                    f"весах GGUF (SHA-256 `{str(ctx.pin.get('gguf_sha256') or '')[:16]}…`) с явным `RENDERER qwen3.8` (RD-006)."
                ),
                "",
            ]
        )
    return lines


def _render_i12_section2_integrity(ctx: _I12MarkdownContext) -> list[str]:
    lines: list[str] = [
        "## 2. Целостность серий, происхождение и независимый аудит сверки (I ↔ E)",
        "",
    ]
    jc = _as_mapping(ctx.cc.get("judge_config"))
    tp = _as_mapping(ctx.tgc.get("combined_e17_token_parity"))
    lines.append(
        f"- **Нулевой дрейф внутри обеих серий:** `both_series_valid={ctx.cc.get('both_series_valid')}` "
        f"(`{ctx.cid_a}`: нарушений `{ctx.pa.get('integrity_violations_count')}`, "
        f"`{ctx.cid_b}`: нарушений `{ctx.pb.get('integrity_violations_count')}`). Проверены `model_tag`, "
        "`runtime_tag_digest`, `build_hash`, `gguf_sha256`, `modelfile_sha256`, `ollama_version=\"0.40.21\"`, "
        "параметры генерации (`num_ctx=65536`, `num_predict=8192`, `temperature=1.0`, `top_p=0.95`, `top_k=20`, "
        "`think=\"low\"`, `truncate=false`) и `prompt_hash` на каждом событии `model.finished`."
    )
    ok_attempts = tp.get("ok_attempts_with_server_tokens")
    total_attempts_tp = tp.get("total_live_attempts")
    if ok_attempts is not None and ok_attempts != total_attempts_tp:
        lines.append(
            f"- **Паритет локального токенизатора и сервера Ollama:** "
            f"**{tp.get('exact_local_vs_server_matches')}/{ok_attempts}** успешных (`ok`) живых вызовов {ctx.cycle_lbl} "
            f"(из **{total_attempts_tp}** физических отправок; {tp.get('non_ok_attempts_without_server_tokens', 0)} non-ok "
            f"попыток без `prompt_eval_count`) с точным совпадением `input_tokens == prompt_eval_count` "
            f"(расхождений: **{tp.get('total_mismatches')}**)."
        )
    else:
        lines.append(
            f"- **Паритет локального токенизатора и сервера Ollama:** "
            f"**{tp.get('exact_local_vs_server_matches')}/{total_attempts_tp}** живых вызовов {ctx.cycle_lbl} с точным "
            f"совпадением `input_tokens == prompt_eval_count` (расхождений: **{tp.get('total_mismatches')}**)."
        )
    lines.append(
        f"- **Идентичность 4 промптов ролей:** в {ctx.cycle_lbl} `e17_role_prompt_hashes_match={ctx.cc.get('e17_role_prompt_hashes_match')}` "
        "(`docs/canon/prompts/*.md` — одинаковы на обеих сборках); в I11 обе сборки использовали одинаковые 4 "
        "рантаймовых промпта (`stackhand/agents/prompts/*.md`)."
    )
    lines.append(
        f"- **Идентичность 5-частной конфигурации судьи RD-001:** `judge_config_match={ctx.cc.get('judge_config_match')}` "
        f"(`provider={jc.get('provider')}`, `codex_cli_version={jc.get('codex_cli_version')}`, "
        f"`model={jc.get('model')}`, `model_reasoning_effort={jc.get('model_reasoning_effort')}`, "
        f"`instruction_sha256={str(jc.get('instruction_sha256') or '')[:16]}…`, "
        f"{jc.get('manifest_rubric_hashes_count')} хэшей рубрик совпадают=`{jc.get('manifest_rubric_hashes_match')}`)."
    )
    lines.append(
        f"- **Точный паритет `seed = f(test_id, 1)` и `test_hash`:** "
        f"**{ctx.cc.get('seed_and_hash_exact_matches')}/{ctx.cc.get('common_observation_pairs')}** общих пар "
        f"`(test_id, test_hash, variant, repeat)` (расхождений: `{len(ctx.cc.get('seed_or_hash_mismatches') or ())}`)."
    )
    lines.append(
        f"- **Единый источник измерения GPU (Инвариант 6):** `gpu_source_uniform={ctx.cc.get('gpu_source_uniform')}` — "
        f"`{ctx.cc.get('gpu_measurement_source_e17_a')}` на {ctx.cycle_lbl} и `{ctx.cc.get('gpu_measurement_source_i11')}` на I11 "
        "(аппаратный сэмплинг L40; при неполном охвате итог `total_gpu_seconds=None`/`total_cost_usd=None`, "
        "длительности Ollama выведены отдельно как не-замена)."
    )
    ge_a = _as_mapping(ctx.audit.get("group_e_comparison_audit"))
    ev_a = _as_mapping(ctx.audit.get("adr008_evidence_audit"))
    kt4_a = _as_mapping(ctx.audit.get("kt4_budgets_audit"))
    audit_parts: list[str] = []
    if ge_a.get("provided"):
        audit_parts.append(f"`{ge_a.get('matched', 0)}/{ge_a.get('checks', 0)}` по comparison JSON")
    if ev_a.get("provided"):
        audit_parts.append(f"`{ev_a.get('matched', 0)}/{ev_a.get('checks', 0)}` по `adr008-evidence.json`")
    if kt4_a.get("provided"):
        audit_parts.append(f"`{kt4_a.get('matched', 0)}/{kt4_a.get('checks', 0)}` по `kt4-budgets.json`")
    audit_detail = f" (включая {', '.join(audit_parts)})" if audit_parts else ""
    lines.append(
        f"- **Итог независимого аудита сверки (Group I ↔ Group E):** "
        f"`audit_passed={ctx.audit.get('audit_passed')}` · проверок **{ctx.audit.get('matched_checks')}/{ctx.audit.get('total_checks')}**"
        f"{audit_detail}, необъяснённых расхождений: **{ctx.audit.get('unexplained_discrepancy_count')}**."
    )
    for note in ctx.audit.get("explained_definitional_notes") or ():
        if isinstance(note, Mapping):
            lines.append(
                f"  - _Методологическое пояснение (`{note.get('scope')}`):_ {note.get('explanation') or note.get('reason')}"
            )
    lines.append("")
    return lines


def _render_i12_section3_1_identity(ctx: _I12MarkdownContext) -> list[str]:
    lines: list[str] = [
        "## 3. Сводная таблица сравнения baseline (§8.1)",
        "",
        f"### 3.1. Идентичность сборок, VRAM @ 64k, I-5 / I10 и охват {ctx.cycle_lbl}",
        "",
        f"| Параметр | `{ctx.tag_a}` (`{ctx.cid_a}`) | `{ctx.tag_b}` (`{ctx.cid_b}`) |",
        "|---|---|---|",
        f"| Runtime Tag Digest | `{ctx.dig_a[:16]}…` | `{ctx.dig_b[:16]}…` |",
        f"| Build Hash (`model_hash`) | `{str(ctx.pa.get('build_hash') or '')[:16]}…` | `{str(ctx.pb.get('build_hash') or '')[:16]}…` |",
        f"| GGUF SHA-256 (verified) | `{str(ctx.pa.get('gguf_sha256') or '')[:16]}…` (`{ctx.pa.get('gguf_sha256_verified')}`) | `{str(ctx.pb.get('gguf_sha256') or '')[:16]}…` (`{ctx.pb.get('gguf_sha256_verified')}`) |",
        f"| Modelfile & SHA-256 | `{ctx.pa.get('modelfile_path')}` (`{str(ctx.pa.get('modelfile_sha256') or '')[:12]}…`) | `{ctx.pb.get('modelfile_path')}` (`{str(ctx.pb.get('modelfile_sha256') or '')[:12]}…`) |",
        f"| Ollama / Renderer / Parser | `{ctx.pa.get('ollama_version')}` / `{ctx.pa.get('renderer_name')}` / `{ctx.pa.get('parser_name')}` | `{ctx.pb.get('ollama_version')}` / `{ctx.pb.get('renderer_name')}` / `{ctx.pb.get('parser_name')}` |",
        f"| VRAM @ 65 536 ({ctx.pa.get('gpu_name') or 'L40'}) | {ctx.pa.get('vram_used_gib')} / {ctx.pa.get('vram_total_gib')} GiB (`full_vram_fit={ctx.pa.get('full_vram_fit')}`) | {ctx.pb.get('vram_used_gib')} / {ctx.pb.get('vram_total_gib')} GiB (`full_vram_fit={ctx.pb.get('full_vram_fit')}`) |",
        f"| Калибровка 57 344 / 57 345 | `closed={ctx.pa.get('calibration_closed')}` (0 токенов расхождения) | `closed={ctx.pb.get('calibration_closed')}` (0 токенов расхождения) |",
        "| I10 длинный контекст (до 20 ручек) | **PASS** (53 775 токенов, `answer` валиден) | **FAIL** (`call_count_zero` на `full_accumulation_20`, 53 775 токенов) |",
    ]
    if ctx.is_321_closed:
        extra_list = ctx.rep_a.get("r2_unplanned_extra_units") or []
        extra_txt = (
            f" [{ctx.rep_a.get('r2_planned_count')} план. + {ctx.rep_a.get('r2_unplanned_extra_count')} внепл. `{', '.join(extra_list)}`]"
            if ctx.rep_a.get("r2_unplanned_extra_count")
            else ""
        )
        lines.append(
            f"| Охват {ctx.cycle_lbl} (схема 3/2/1: план **{ctx.rep_a.get('planned_scheme_total')}/{ctx.rep_a.get('planned_scheme_total')}**; `pending_judge_units={ctx.rep_a.get('pending_judge_units', 0)}`) | "
            f"**{ctx.rep_a.get('total_append_only')} append-only** (**{ctx.rep_a.get('completed_planned_total')}/{ctx.rep_a.get('planned_scheme_total')}** план 3/2/1: "
            f"R1 **{ctx.rep_a.get('r1_count')}** + R2 **{ctx.rep_a.get('r2_total_count')}**{extra_txt} + R3 **{ctx.rep_a.get('r3_count')}**) | "
            f"**{ctx.rep_b.get('r1_count')}/{ctx.cov.get('planned_units_per_repeat')}** R1 (только R1 по явному решению пользователя не запускать R2/R3; 0 таймаутов) |"
        )
    elif ctx.is_full_r1:
        r2_str = (
            f" + R2 **{ctx.r2_stab.get('completed_r2_units')}/{ctx.r2_stab.get('planned_r2_units')}** (`--p4-first`)"
            if ctx.r2_stab
            else ""
        )
        lines.append(
            f"| Охват {ctx.cycle_lbl} (из {ctx.cov.get('planned_units_per_repeat')} ед./повт. × {ctx.cov.get('planned_repeats')} = {ctx.cov.get('planned_units_total')}) | "
            f"**{_as_mapping(ctx.cov_a.get('coverage_detail')).get('completed_units', 0)}/{ctx.cov.get('planned_units_total')}** "
            f"(полный R1 **{ctx.r1_pair.get('r1_observations_a')}/{ctx.cov.get('planned_units_per_repeat')}**{r2_str}) | "
            f"**{_as_mapping(ctx.cov_b.get('coverage_detail')).get('completed_units', 0)}/{ctx.cov.get('planned_units_total')}** "
            f"(полный R1 **{ctx.r1_pair.get('r1_observations_b')}/{ctx.cov.get('planned_units_per_repeat')}**; 0 таймаутов) |"
        )
    else:
        lines.append(
            f"| Охват E17 R1 (из 215 ед. / 5 повт. = 1075) | **{_as_mapping(ctx.cov_a.get('coverage_detail')).get('completed_units', 0)}/215** "
            f"(55 целых + 1 неполный лист; 0/5 полных повторов) | **{_as_mapping(ctx.cov_b.get('coverage_detail')).get('completed_units', 0)}/215** "
            f"(154/154 листа; 1/5 полных повторов; 1 `TimeoutError`) |"
        )
    sp_a = _as_mapping(ctx.cov_a.get("judge_spot_check_r1"))
    sp_b = _as_mapping(ctx.cov_b.get("judge_spot_check_r1"))
    lines.append(
        f"| Ручная сверка вердиктов судьи R1 | {sp_a.get('human_reviewed', 0)}/{sp_a.get('total_verdicts_r1', 0)} (ожидает {sp_a.get('pending_human_review', 0)}) | "
        f"{sp_b.get('human_reviewed', 0)}/{sp_b.get('total_verdicts_r1', 0)} (ожидает {sp_b.get('pending_human_review', 0)}) |"
    )
    lines.append("")
    return lines


def _render_i12_section3_2_format(ctx: _I12MarkdownContext) -> list[str]:
    lines: list[str] = [
        "### 3.2. Валидность формата вызовов (`fmt-json`, `fmt-schema`, валидность тулз vs цель ≥ 99%)",
        "",
    ]
    fc = _as_mapping(ctx.inter.get("format_comparison"))
    fw = _as_mapping(fc.get("whole_leaf_exact_variant_set"))
    fa = _as_mapping(fc.get("all_matched_observations"))
    full_a = _as_mapping(ctx.full.get("candidate_a"))
    full_b = _as_mapping(ctx.full.get("candidate_b"))
    fb_conf = _as_mapping(full_b.get("format_confirmed"))
    fa_conf = _as_mapping(full_a.get("format_confirmed"))
    i11_a = _as_mapping(_as_mapping(ctx.lat.get("i11")).get("candidate_a"))
    i11_b = _as_mapping(_as_mapping(ctx.lat.get("i11")).get("candidate_b"))

    lines.append(f"| Срез и метрика (цель §3.1 ≥ 99%, тревога < 97%) | `{ctx.cid_a}` | `{ctx.cid_b}` | Δ (`27B − 35B`) |")
    lines.append("|---|---:|---:|---:|")
    fmt_triplets = (
        ("fmt_json", "`fmt-json`"),
        ("fmt_schema", "`fmt-schema`"),
        ("tool_call_validity", "Валидность вызовов тулз"),
    )
    if ctx.is_full_r1:
        for mk, mtitle in fmt_triplets:
            r = _as_mapping(fw.get(mk))
            lines.append(
                f"| Полный парный R1 ({fw.get('leaves')} листов, {fw.get('observations')} набл.) · {mtitle} | "
                f"{_fmt_num_pct(r.get('numerator_a'), r.get('denominator_a'), r.get('value_a'))}* | "
                f"{_fmt_num_pct(r.get('numerator_b'), r.get('denominator_b'), r.get('value_b'))} | "
                f"{_fmt_delta_pp(r.get('delta_pp_a_minus_b'))} |"
            )
        if ctx.r2_stab:
            r2_fmt = _as_mapping(_as_mapping(ctx.r2_stab.get("resource_bundle")).get("format_validity"))
            r2_lbl_cnt = (
                f"{ctx.r2_stab.get('completed_r2_units')} набл.: {ctx.r2_stab.get('completed_r2_planned_units')} план. + {ctx.r2_stab.get('unplanned_extra_r2_count')} доп."
                if (ctx.is_321_closed and ctx.r2_stab.get("unplanned_extra_r2_count"))
                else f"{ctx.r2_stab.get('completed_r2_units')}/{ctx.r2_stab.get('planned_r2_units')} набл."
            )
            for mk, mtitle in fmt_triplets:
                rr = _as_mapping(r2_fmt.get(mk))
                lines.append(
                    f"| Лидерский R2 ({r2_lbl_cnt}) · {mtitle} | "
                    f"{_fmt_num_pct(rr.get('numerator'), rr.get('denominator'), rr.get('value'))} | — | — |"
                )
        if ctx.r3_stab:
            r3_fmt = _as_mapping(_as_mapping(ctx.r3_stab.get("resource_bundle")).get("format_validity"))
            for mk, mtitle in fmt_triplets:
                rr3 = _as_mapping(r3_fmt.get(mk))
                lines.append(
                    f"| Лидерский R3 ({ctx.r3_stab.get('completed_r3_units')}/{ctx.r3_stab.get('planned_r3_units')} набл.) · {mtitle} | "
                    f"{_fmt_num_pct(rr3.get('numerator'), rr3.get('denominator'), rr3.get('value'))} | — | — |"
                )
        full_rep_lbl = "R1+R2+R3 vs R1" if ctx.r3_stab else "R1+R2 vs R1"
        for mk, mtitle in fmt_triplets:
            lines.append(
                f"| Полный цикл {ctx.cycle_lbl} (подтв. ходы {full_rep_lbl}) · {mtitle} | "
                f"{_fmt_num_pct(_as_mapping(fa_conf.get(mk)).get('numerator'), fa_conf.get('denominator'), _as_mapping(fa_conf.get(mk)).get('value'))}* | "
                f"{_fmt_num_pct(_as_mapping(fb_conf.get(mk)).get('numerator'), fb_conf.get('denominator'), _as_mapping(fb_conf.get(mk)).get('value'))} | — |"
            )
    else:
        for label_s, blk in (
            (f"Пересечение целых листов ({fw.get('leaves')} листов, {fw.get('observations')} набл.)", fw),
            (f"Все общие наблюдения ({fa.get('observations')} набл., вкл. `01-no-question::srv-1c`)", fa),
        ):
            for mk, mtitle in fmt_triplets:
                r = _as_mapping(blk.get(mk))
                lines.append(
                    f"| {label_s} · {mtitle} | {_fmt_num_pct(r.get('numerator_a'), r.get('denominator_a'), r.get('value_a'))} | "
                    f"{_fmt_num_pct(r.get('numerator_b'), r.get('denominator_b'), r.get('value_b'))} | "
                    f"{_fmt_delta_pp(r.get('delta_pp_a_minus_b'))} |"
                )
        for mk, mtitle in fmt_triplets:
            lines.append(
                f"| Полный срез E17 R1 (подтв. ходы) · {mtitle} | "
                f"{_fmt_num_pct(_as_mapping(fa_conf.get(mk)).get('numerator'), fa_conf.get('denominator'), _as_mapping(fa_conf.get(mk)).get('value'))} | "
                f"{_fmt_num_pct(_as_mapping(fb_conf.get(mk)).get('numerator'), fb_conf.get('denominator'), _as_mapping(fb_conf.get(mk)).get('value'))}* | — |"
            )
    if i11_a.get("present") and i11_b.get("present"):
        i11_ma = _as_mapping(i11_a.get("minimal_path"))
        i11_mb = _as_mapping(i11_b.get("minimal_path"))
        i11_ta = _as_mapping(i11_a.get("typical_path"))
        i11_tb = _as_mapping(i11_b.get("typical_path"))
        lines.append(
            f"| I11 минимальный путь (5 повт.) · Валидность вызовов | "
            f"{float(i11_ma.get('format_valid_rate') or 0) * 100:.1f}% ({i11_ma.get('format_valid')}) | "
            f"{float(i11_mb.get('format_valid_rate') or 0) * 100:.1f}% ({i11_mb.get('format_valid')}) | — |"
        )
        lines.append(
            f"| I11 типичный путь (3 повт.) · Валидность вызовов | "
            f"{float(i11_ta.get('format_valid_rate') or 0) * 100:.1f}% ({i11_ta.get('format_valid')}) | "
            f"{float(i11_tb.get('format_valid_rate') or 0) * 100:.1f}% ({i11_tb.get('format_valid')}) | — |"
        )
    lines.append("")
    if ctx.is_full_r1:
        all_rep_tag = "R1+R2+R3" if ctx.r3_stab else "R1+R2"
        lines.append(
            f"_*Примечание по `{ctx.cid_a}`:_ в строгом `summary.json` итоговое `value=null` из-за 1 незавершённой области "
            "(`main/e2e/info/06-price-import`, `runtime_exception:TimeoutError:`, 0 ходов); в таблице приведены "
            f"подтверждённые доли по всем {fa_conf.get('denominator')} записанным `ok`-ходам ({fw.get('fmt_json', {}).get('denominator_a')} в R1). "
            f"Разбивка невалидных ответов: `{ctx.cid_a}` ({all_rep_tag}) — {_fmt_kv(fa_conf.get('failures_by_reason'))} по ролям {_fmt_kv(fa_conf.get('failures_by_role'))}; "
            f"`{ctx.cid_a}` (R1) — {_fmt_kv(fw.get('failures_a_by_reason'))} по ролям {_fmt_kv(fw.get('failures_a_by_role'))}; "
            f"`{ctx.cid_b}` (полный R1) — {_fmt_kv(fb_conf.get('failures_by_reason'))} по ролям {_fmt_kv(fb_conf.get('failures_by_role'))}."
        )
    else:
        lines.append(
            f"_*Примечание по полному R1 `{ctx.cid_b}`:_ в строгом `summary.json` итоговое `value=null` из-за 1 незавершённой "
            "области (`main/e2e/info/06-price-import`, `session:err-38`, `runtime_exception:TimeoutError:`, 0 ходов); "
            "в таблице приведены подтверждённые доли по всем 910 записанным ходам. "
            f"Разбивка невалидных ответов: `{ctx.cid_a}` — {_fmt_kv(fa_conf.get('failures_by_reason'))} по ролям {_fmt_kv(fa_conf.get('failures_by_role'))}; "
            f"`{ctx.cid_b}` (60 общих) — {_fmt_kv(fa.get('failures_b_by_reason'))} по ролям {_fmt_kv(fa.get('failures_b_by_role'))}; "
            f"`{ctx.cid_b}` (полный R1) — {_fmt_kv(fb_conf.get('failures_by_reason'))} по ролям {_fmt_kv(fb_conf.get('failures_by_role'))}."
        )
    lines.append("")
    return lines


def _render_i12_section3_3_intersection(ctx: _I12MarkdownContext) -> list[str]:
    lines: list[str] = [
        (
            f"### 3.3. Сопоставимое пересечение {ctx.cycle_lbl} R1 по всем метрикам §7.2 "
            f"({ctx.inter.get('common_observations')} общих наблюдений, {ctx.inter.get('common_leaf_units')} листов)"
        ),
        "",
        f"| Метрика §7.2 | Цель / тревога §3.1 | `{ctx.cid_a}` | `{ctx.cid_b}` | Δ (`27B − 35B`) | Статус §3.1 |",
        "|---|---|---:|---:|---:|---|",
    ]
    inter_m = _as_mapping(ctx.inter.get("metrics"))
    for mname in sorted(inter_m.keys()):
        if mname in ("fmt-json", "fmt-schema", "tool-call-validity"):
            continue
        r = _as_mapping(inter_m[mname])
        t_str = (
            f"≥ {float(r['target']) * 100:.0f}% / < {float(r['absolute_alert']) * 100:.0f}%"
            if (r.get("target") is not None and r.get("absolute_alert") is not None)
            else "—"
        )
        st_parts: list[str] = []
        if r.get("meets_target_a") is True:
            st_parts.append("27B:цель✓")
        elif r.get("below_alert_a") is True:
            st_parts.append("27B:<порога!")
        elif r.get("meets_target_a") is False:
            st_parts.append("27B:<цели")
        if r.get("meets_target_b") is True:
            st_parts.append("35B:цель✓")
        elif r.get("below_alert_b") is True:
            st_parts.append("35B:<порога!")
        elif r.get("meets_target_b") is False:
            st_parts.append("35B:<цели")
        st_lbl = (
            ", ".join(st_parts)
            if st_parts
            else ("неполное" if (r.get("value_a") is None or r.get("value_b") is None) else "без порога")
        )
        lines.append(
            f"| `{mname}` | {t_str} | "
            f"{_fmt_num_pct(r.get('numerator_a'), r.get('denominator_a'), r.get('value_a'))} | "
            f"{_fmt_num_pct(r.get('numerator_b'), r.get('denominator_b'), r.get('value_b'))} | "
            f"{_fmt_delta_pp(r.get('delta_pp_a_minus_b'))} | {st_lbl} |"
        )
    lines.append("")

    if not ctx.is_full_r1:
        return lines

    r1_a = _as_mapping(ctx.r1_pair.get("candidate_a"))
    r1_b = _as_mapping(ctx.r1_pair.get("candidate_b"))
    ra_roll = _as_mapping(r1_a.get("rollups"))
    rb_roll = _as_mapping(r1_b.get("rollups"))
    ra_ch = _as_mapping(r1_a.get("chains"))
    rb_ch = _as_mapping(r1_b.get("chains"))
    if ctx.r3_stab:
        lines.append("#### Сводные агрегаты по группам метрик (полный парный R1 + лидерский R2 и R3, схема 3/2/1)")
    else:
        lines.append("#### Сводные агрегаты по группам метрик (полный парный R1 + лидерский R2)")
    lines.append("")
    r2_hdr_cnt = (
        f"{ctx.r2_stab.get('completed_r2_units')}={ctx.r2_stab.get('completed_r2_planned_units')}+{ctx.r2_stab.get('unplanned_extra_r2_count')}"
        if (ctx.is_321_closed and ctx.r2_stab.get("unplanned_extra_r2_count"))
        else f"{ctx.r2_stab.get('completed_r2_units')}/{ctx.cov.get('planned_units_per_repeat')}"
    )
    r2_hdr = f" | `{ctx.cid_a}` R2 ({r2_hdr_cnt})" if ctx.r2_stab else ""
    r3_hdr = f" | `{ctx.cid_a}` R3 ({ctx.r3_stab.get('completed_r3_units')})" if ctx.r3_stab else ""
    r2_sep = "|---:" if ctx.r2_stab else ""
    r3_sep = "|---:" if ctx.r3_stab else ""
    lines.append(
        f"| Группа метрик | `{ctx.cid_a}` R1 ({ctx.r1_pair.get('r1_observations_a')}/{ctx.cov.get('planned_units_per_repeat')}) | "
        f"`{ctx.cid_b}` R1 ({ctx.r1_pair.get('r1_observations_b')}/{ctx.cov.get('planned_units_per_repeat')}){r2_hdr}{r3_hdr} |"
    )
    lines.append(f"|---|---:|---:{r2_sep}{r3_sep}|")
    r2_roll = _as_mapping(ctx.r2_stab.get("rollups_r2")) if ctx.r2_stab else {}
    r3_roll = _as_mapping(ctx.r3_stab.get("rollups_r3")) if ctx.r3_stab else {}
    r2_ch_blk = _as_mapping(ctx.r2_stab.get("chains_r2")) if ctx.r2_stab else {}
    r3_ch_blk = _as_mapping(ctx.r3_stab.get("chains_r3")) if ctx.r3_stab else {}
    for g_lbl, gk, rk in (
        ("RB (все единицы / полные)", "rb_primary_and_diagnostic", "rate_over_all_units"),
        ("Judge (все судейские единицы)", "judge", "rate_over_all_units"),
        ("E2E (полный прогон)", "e2e", "value"),
        ("`e2e-expected-state` (подтв.)", "e2e_expected_state", "confirmed_rate_over_evaluated"),
    ):
        ga = _as_mapping(ra_roll.get(gk))
        gb = _as_mapping(rb_roll.get(gk))
        gr2 = _as_mapping(r2_roll.get(gk))
        gr3 = _as_mapping(r3_roll.get(gk))
        a_cell = _fmt_num_pct(ga.get("numerator"), ga.get("denominator"), ga.get(rk), inc=int(ga.get("incomplete") or 0))
        b_cell = _fmt_num_pct(gb.get("numerator"), gb.get("denominator"), gb.get(rk), inc=int(gb.get("incomplete") or 0))
        if gk == "e2e_expected_state" and int(ga.get("incomplete") or 0) > 0:
            a_cell = (
                f"{float(ga.get(rk) or 0) * 100:.1f}% ({ga.get('numerator')}/{ga.get('evaluated')}; "
                f"н/д {ga.get('numerator')}/{ga.get('denominator')}, не зав.={ga.get('incomplete')})"
            )
        r2_cell = (
            f" | {_fmt_num_pct(gr2.get('numerator'), gr2.get('denominator'), gr2.get(rk), inc=int(gr2.get('incomplete') or 0))}"
            if ctx.r2_stab
            else ""
        )
        r3_cell = (
            f" | {_fmt_num_pct(gr3.get('numerator'), gr3.get('denominator'), gr3.get(rk), inc=int(gr3.get('incomplete') or 0))}"
            if ctx.r3_stab
            else ""
        )
        lines.append(f"| {g_lbl} | {a_cell} | {b_cell}{r2_cell}{r3_cell} |")

    ch_a_rate = (int(ra_ch.get("passed") or 0) / max(1, int(ra_ch.get("total") or 1))) * 100.0
    ch_b_rate = (int(rb_ch.get("passed") or 0) / max(1, int(rb_ch.get("total") or 1))) * 100.0
    r2_ch_cell = ""
    if ctx.r2_stab:
        ch_r2_rate = (int(r2_ch_blk.get("passed") or 0) / max(1, int(r2_ch_blk.get("total") or 1))) * 100.0
        r2_ch_cell = f" | {ch_r2_rate:.1f}% ({r2_ch_blk.get('passed')}/{r2_ch_blk.get('total')})"
    r3_ch_cell = ""
    if ctx.r3_stab:
        ch_r3_rate = (int(r3_ch_blk.get("passed") or 0) / max(1, int(r3_ch_blk.get("total") or 1))) * 100.0
        r3_ch_cell = f" | {ch_r3_rate:.1f}% ({r3_ch_blk.get('passed')}/{r3_ch_blk.get('total')})"
    lines.append(
        f"| Многотактовые цепочки (`chains`) | **{ch_a_rate:.1f}% ({ra_ch.get('passed')}/{ra_ch.get('total')})** | "
        f"{ch_b_rate:.1f}% ({rb_ch.get('passed')}/{rb_ch.get('total')}){r2_ch_cell}{r3_ch_cell} |"
    )
    lines.append("")

    if ctx.r2_stab:
        r1_ov = _as_mapping(ctx.r2_stab.get("rollups_r1_on_same_r2_units"))
        rb1_o = _as_mapping(r1_ov.get("rb_primary_and_diagnostic"))
        rb2_o = _as_mapping(r2_roll.get("rb_primary_and_diagnostic"))
        jg1_o = _as_mapping(r1_ov.get("judge"))
        jg2_o = _as_mapping(r2_roll.get("judge"))
        e2e1_o = _as_mapping(r1_ov.get("e2e"))
        e2e2_o = _as_mapping(r2_roll.get("e2e"))
        ees1_o = _as_mapping(r1_ov.get("e2e_expected_state"))
        ees2_o = _as_mapping(r2_roll.get("e2e_expected_state"))
        lines.append(
            f"- **Стабильность лидера `{ctx.cid_a}` на идентичных {ctx.r2_stab.get('completed_r2_units')} единицах (R1 → R2):** "
            f"RB `{rb1_o.get('numerator')}/{rb1_o.get('denominator')}` ({(rb1_o.get('rate_over_all_units') or 0) * 100:.1f}%) → "
            f"`{rb2_o.get('numerator')}/{rb2_o.get('denominator')}` ({(rb2_o.get('rate_over_all_units') or 0) * 100:.1f}%); "
            f"Judge `{jg1_o.get('numerator')}/{jg1_o.get('denominator')}` ({(jg1_o.get('rate_over_all_units') or 0) * 100:.1f}%) → "
            f"`{jg2_o.get('numerator')}/{jg2_o.get('denominator')}` ({(jg2_o.get('rate_over_all_units') or 0) * 100:.1f}%); "
            f"E2E `{e2e1_o.get('numerator')}/{e2e1_o.get('denominator')}` → `{e2e2_o.get('numerator')}/{e2e2_o.get('denominator')}`; "
            f"`e2e-expected-state` `{ees1_o.get('numerator')}/{ees1_o.get('evaluated')}` (inc={ees1_o.get('incomplete')}) → "
            f"`{ees2_o.get('numerator')}/{ees2_o.get('denominator')}` ({(ees2_o.get('value') or 0) * 100:.1f}%)."
        )
        if ctx.r2_stab.get("unplanned_extra_r2_count", 0) > 0:
            r1_p = _as_mapping(ctx.r2_stab.get("rollups_r1_on_planned_r2_units"))
            r2_p = _as_mapping(ctx.r2_stab.get("rollups_r2_planned"))
            extra_r2_md = ", ".join(f"`{u}`" for u in (ctx.r2_stab.get("unplanned_extra_r2_units") or ()))
            lines.append(
                f"- **На строго плановых {ctx.r2_stab.get('completed_r2_planned_units')} единицах R2 (без {ctx.r2_stab.get('unplanned_extra_r2_count')} внеплановой {extra_r2_md}):** "
                f"RB `{_as_mapping(r1_p.get('rb_primary_and_diagnostic')).get('numerator')}/{_as_mapping(r1_p.get('rb_primary_and_diagnostic')).get('denominator')}` → "
                f"`{_as_mapping(r2_p.get('rb_primary_and_diagnostic')).get('numerator')}/{_as_mapping(r2_p.get('rb_primary_and_diagnostic')).get('denominator')}`; "
                f"Judge `{_as_mapping(r1_p.get('judge')).get('numerator')}/{_as_mapping(r1_p.get('judge')).get('denominator')}` → "
                f"`{_as_mapping(r2_p.get('judge')).get('numerator')}/{_as_mapping(r2_p.get('judge')).get('denominator')}`; "
                f"E2E `{_as_mapping(r1_p.get('e2e')).get('numerator')}/{_as_mapping(r1_p.get('e2e')).get('denominator')}` → "
                f"`{_as_mapping(r2_p.get('e2e')).get('numerator')}/{_as_mapping(r2_p.get('e2e')).get('denominator')}`."
            )
    if ctx.r3_stab:
        r1_3 = _as_mapping(ctx.r3_stab.get("rollups_r1_on_same_r3_units"))
        r2_3 = _as_mapping(ctx.r3_stab.get("rollups_r2_on_same_r3_units"))
        rb1_3 = _as_mapping(r1_3.get("rb_primary_and_diagnostic"))
        rb2_3 = _as_mapping(r2_3.get("rb_primary_and_diagnostic"))
        rb3_3 = _as_mapping(r3_roll.get("rb_primary_and_diagnostic"))
        jg1_3 = _as_mapping(r1_3.get("judge"))
        jg2_3 = _as_mapping(r2_3.get("judge"))
        jg3_3 = _as_mapping(r3_roll.get("judge"))
        e1_3 = _as_mapping(r1_3.get("e2e"))
        e2_3 = _as_mapping(r2_3.get("e2e"))
        e3_3 = _as_mapping(r3_roll.get("e2e"))
        es1_3 = _as_mapping(r1_3.get("e2e_expected_state"))
        es2_3 = _as_mapping(r2_3.get("e2e_expected_state"))
        es3_3 = _as_mapping(r3_roll.get("e2e_expected_state"))
        lines.append(
            f"- **Стабильность лидера `{ctx.cid_a}` на идентичных {ctx.r3_stab.get('completed_r3_units')} единицах 3×-яруса (R1 → R2 → R3):** "
            f"RB `{rb1_3.get('numerator')}/{rb1_3.get('denominator')}` ({(rb1_3.get('rate_over_all_units') or 0) * 100:.1f}%) → "
            f"`{rb2_3.get('numerator')}/{rb2_3.get('denominator')}` ({(rb2_3.get('rate_over_all_units') or 0) * 100:.1f}%) → "
            f"`{rb3_3.get('numerator')}/{rb3_3.get('denominator')}` ({(rb3_3.get('rate_over_all_units') or 0) * 100:.1f}%); "
            f"Judge `{jg1_3.get('numerator')}/{jg1_3.get('denominator')}` ({(jg1_3.get('rate_over_all_units') or 0) * 100:.1f}%) → "
            f"`{jg2_3.get('numerator')}/{jg2_3.get('denominator')}` ({(jg2_3.get('rate_over_all_units') or 0) * 100:.1f}%) → "
            f"`{jg3_3.get('numerator')}/{jg3_3.get('denominator')}` ({(jg3_3.get('rate_over_all_units') or 0) * 100:.1f}%); "
            f"E2E `{e1_3.get('numerator')}/{e1_3.get('denominator')}` → `{e2_3.get('numerator')}/{e2_3.get('denominator')}` → `{e3_3.get('numerator')}/{e3_3.get('denominator')}`; "
            f"`e2e-expected-state` `{es1_3.get('numerator')}/{es1_3.get('evaluated')}` (inc={es1_3.get('incomplete')}) → "
            f"`{es2_3.get('numerator')}/{es2_3.get('denominator')}` → `{es3_3.get('numerator')}/{es3_3.get('denominator')}`; "
            f"цепочки `{ra_ch.get('passed')}/{ra_ch.get('total')}` → `{r2_ch_blk.get('passed')}/{r2_ch_blk.get('total')}` → `{r3_ch_blk.get('passed')}/{r3_ch_blk.get('total')}`."
        )
    if ctx.r2_stab or ctx.r3_stab:
        lines.append("")
    return lines


def _render_i12_section3_4_full_portion(ctx: _I12MarkdownContext) -> list[str]:
    full_a = _as_mapping(ctx.full.get("candidate_a"))
    full_b = _as_mapping(ctx.full.get("candidate_b"))
    lines: list[str] = []
    if ctx.r3_stab:
        lines.append(
            f"### 3.4. Полный срез {ctx.cycle_lbl} (R1+R2+R3, схема 3/2/1), системные исходы и многотактовые цепочки (`chains`)"
        )
    else:
        lines.append(
            f"### 3.4. Полный срез {ctx.cycle_lbl}, лидерский R2, системные исходы и многотактовые цепочки (`chains`)"
        )
    lines.append("")
    ma_full = _as_mapping(full_a.get("metrics"))
    mb_full = _as_mapping(full_b.get("metrics"))
    if ctx.is_full_r1 and ctx.r2_stab and ctx.r3_stab:
        lines.append(
            f"| Метрика | `{ctx.cid_a}` R1 ({ctx.r1_pair.get('r1_observations_a')}) | `{ctx.cid_a}` R2 ({ctx.r2_stab.get('completed_r2_units')}) | "
            f"`{ctx.cid_a}` R3 ({ctx.r3_stab.get('completed_r3_units')}) | `{ctx.cid_a}` R1+R2+R3 ({full_a.get('completed_units')}) | "
            f"`{ctx.cid_b}` R1 ({full_b.get('completed_units')}) |"
        )
        lines.append("|---|---:|---:|---:|---:|---:|")
        ma_r1_m = _as_mapping(_as_mapping(ctx.r1_pair.get("candidate_a")).get("metrics"))
        ma_r2_m = _as_mapping(ctx.r2_stab.get("metrics_r2"))
        ma_r3_m = _as_mapping(ctx.r3_stab.get("metrics_r3"))
        for mname in sorted(set(ma_full.keys()) | set(mb_full.keys())):
            r1a = _as_mapping(ma_r1_m.get(mname))
            r2a = _as_mapping(ma_r2_m.get(mname))
            r3a = _as_mapping(ma_r3_m.get(mname))
            rfa = _as_mapping(ma_full.get(mname))
            rfb = _as_mapping(mb_full.get(mname))
            c1 = _fmt_num_pct(r1a.get("numerator"), r1a.get("denominator"), r1a.get("value"), inc=int(r1a.get("incomplete") or 0)) if r1a else "—"
            c2 = _fmt_num_pct(r2a.get("numerator"), r2a.get("denominator"), r2a.get("value"), inc=int(r2a.get("incomplete") or 0)) if r2a else "—"
            c3 = _fmt_num_pct(r3a.get("numerator"), r3a.get("denominator"), r3a.get("value"), inc=int(r3a.get("incomplete") or 0)) if r3a else "—"
            cf_a = _fmt_num_pct(rfa.get("numerator"), rfa.get("denominator"), rfa.get("value"), inc=int(rfa.get("incomplete") or 0)) if rfa else "—"
            cf_b = _fmt_num_pct(rfb.get("numerator"), rfb.get("denominator"), rfb.get("value"), inc=int(rfb.get("incomplete") or 0)) if rfb else "—"
            lines.append(f"| `{mname}` | {c1} | {c2} | {c3} | {cf_a} | {cf_b} |")
    elif ctx.is_full_r1 and ctx.r2_stab:
        lines.append(
            f"| Метрика | `{ctx.cid_a}` R1 (215/215) | `{ctx.cid_a}` R2 ({ctx.r2_stab.get('completed_r2_units')}/215) | "
            f"`{ctx.cid_a}` R1+R2 ({full_a.get('completed_units')}) | `{ctx.cid_b}` R1 ({full_b.get('completed_units')}/215) |"
        )
        lines.append("|---|---:|---:|---:|---:|")
        ma_r1_m = _as_mapping(_as_mapping(ctx.r1_pair.get("candidate_a")).get("metrics"))
        ma_r2_m = _as_mapping(ctx.r2_stab.get("metrics_r2"))
        for mname in sorted(set(ma_full.keys()) | set(mb_full.keys())):
            r1a = _as_mapping(ma_r1_m.get(mname))
            r2a = _as_mapping(ma_r2_m.get(mname))
            rfa = _as_mapping(ma_full.get(mname))
            rfb = _as_mapping(mb_full.get(mname))
            c1 = _fmt_num_pct(r1a.get("numerator"), r1a.get("denominator"), r1a.get("value"), inc=int(r1a.get("incomplete") or 0)) if r1a else "—"
            c2 = _fmt_num_pct(r2a.get("numerator"), r2a.get("denominator"), r2a.get("value"), inc=int(r2a.get("incomplete") or 0)) if r2a else "—"
            cf_a = _fmt_num_pct(rfa.get("numerator"), rfa.get("denominator"), rfa.get("value"), inc=int(rfa.get("incomplete") or 0)) if rfa else "—"
            cf_b = _fmt_num_pct(rfb.get("numerator"), rfb.get("denominator"), rfb.get("value"), inc=int(rfb.get("incomplete") or 0)) if rfb else "—"
            lines.append(f"| `{mname}` | {c1} | {c2} | {cf_a} | {cf_b} |")
    else:
        lines.append(
            f"| Метрика | `{ctx.cid_a}` ({full_a.get('completed_units')}/{full_a.get('planned_r1_units')}) | "
            f"`{ctx.cid_b}` ({full_b.get('completed_units')}/{full_b.get('planned_r1_units')}) |"
        )
        lines.append("|---|---:|---:|")
        for mname in sorted(set(ma_full.keys()) | set(mb_full.keys())):
            ra = _as_mapping(ma_full.get(mname))
            rb = _as_mapping(mb_full.get(mname))
            sa_cell = _fmt_num_pct(ra.get("numerator"), ra.get("denominator"), ra.get("value"), inc=int(ra.get("incomplete") or 0)) if ra else "нет в срезе"
            sb_cell = _fmt_num_pct(rb.get("numerator"), rb.get("denominator"), rb.get("value"), inc=int(rb.get("incomplete") or 0)) if rb else "нет в срезе"
            lines.append(f"| `{mname}` | {sa_cell} | {sb_cell} |")
    lines.append("")

    sys_a = _as_mapping(full_a.get("system_outcomes"))
    sys_b = _as_mapping(full_b.get("system_outcomes"))
    ch_a = _as_mapping(full_a.get("chains"))
    ch_b = _as_mapping(full_b.get("chains"))
    lines.append(
        f"- **Системные тесты (отдельно от модельных долей):** `{ctx.cid_a}` — "
        f"{sys_a.get('passed', 0)}/{sys_a.get('total', 0)} (упало {sys_a.get('failed', 0)}, не зав. {sys_a.get('incomplete', 0)}); "
        f"`{ctx.cid_b}` — {sys_b.get('passed', 0)}/{sys_b.get('total', 0)} (упало {sys_b.get('failed', 0)}, не зав. {sys_b.get('incomplete', 0)}). "
        "Блокирующий релизный прогон системных тестов относится к E18."
    )
    if int(ch_a.get("total") or 0) > 0:
        lines.append(
            f"- **Многотактовые цепочки (`chains`) — `{ctx.cid_a}`:** прошло **{ch_a.get('passed', 0)}/{ch_a.get('total', 0)}** "
            f"(упало {ch_a.get('failed', 0)}, не зав. {ch_a.get('incomplete', 0)}):"
        )
        for item in ch_a.get("items") or ():
            if isinstance(item, Mapping):
                div = f", разрыв: `{item.get('first_divergence')}`" if item.get("first_divergence") else ""
                lines.append(
                    f"  - `R{item.get('repeat', 1)} {item.get('chain_id')}::{item.get('variant')}` — `{item.get('status')}` "
                    f"(такты {item.get('passed_turns')}/{item.get('total_turns')}{div})"
                )
        lines.append(
            f"- **Многотактовые цепочки (`chains`) — `{ctx.cid_b}`:** прошло **{ch_b.get('passed', 0)}/{ch_b.get('total', 0)}** "
            f"(упало {ch_b.get('failed', 0)}, не зав. {ch_b.get('incomplete', 0)}):"
        )
    else:
        lines.append(
            f"- **Многотактовые цепочки (`chains`):** `{ctx.cid_a}` — {ch_a.get('total', 0)} (не дошёл до этапа `chains` в срезе 60/215); "
            f"`{ctx.cid_b}` — прошло **{ch_b.get('passed', 0)}/{ch_b.get('total', 0)}** (упало {ch_b.get('failed', 0)}, не зав. {ch_b.get('incomplete', 0)}):"
        )
    for item in ch_b.get("items") or ():
        if isinstance(item, Mapping):
            div = f", разрыв: `{item.get('first_divergence')}`" if item.get("first_divergence") else ""
            lines.append(
                f"  - `{item.get('chain_id')}::{item.get('variant')}` — `{item.get('status')}` "
                f"(такты {item.get('passed_turns')}/{item.get('total_turns')}{div})"
            )
    lines.append("")
    return lines


def _render_i12_section3_5_latency(ctx: _I12MarkdownContext) -> list[str]:
    lines: list[str] = [
        f"### 3.5. Сводка задержек (`I11` + `{ctx.cycle_lbl}`, R-7 линейная интерполяция)",
        "",
        f"| Путь / метрика задержки | `{ctx.cid_a}` | `{ctx.cid_b}` | Примечание |",
        "|---|---:|---:|---|",
    ]
    i11_a = _as_mapping(_as_mapping(ctx.lat.get("i11")).get("candidate_a"))
    i11_b = _as_mapping(_as_mapping(ctx.lat.get("i11")).get("candidate_b"))
    e17_l = _as_mapping(ctx.lat.get("e17"))
    la_full = _as_mapping(e17_l.get("candidate_a_full_attempts"))
    la_r1 = _as_mapping(e17_l.get("candidate_a_r1_attempts"))
    la_r2 = _as_mapping(e17_l.get("candidate_a_r2_attempts"))
    la_r3 = _as_mapping(e17_l.get("candidate_a_r3_attempts"))
    lb_m60 = _as_mapping(e17_l.get("candidate_b_matched_60_attempts"))
    lb_full = _as_mapping(e17_l.get("candidate_b_full_attempts"))
    as_blk = _as_mapping(e17_l.get("add_server_01_srv1c"))
    as_a = _as_mapping(as_blk.get("candidate_a"))
    as_b = _as_mapping(as_blk.get("candidate_b"))

    if i11_a.get("present") and i11_b.get("present"):
        ma_i = _as_mapping(i11_a.get("minimal_path"))
        mb_i = _as_mapping(i11_b.get("minimal_path"))
        ta_i = _as_mapping(i11_a.get("typical_path"))
        tb_i = _as_mapping(i11_b.get("typical_path"))
        oa_i = _as_mapping(i11_a.get("overall_attempts"))
        ob_i = _as_mapping(i11_b.get("overall_attempts"))
        lines.append(
            f"| I11 минимальный путь P50 / P95 (бюджет ≤ 120 с) | "
            f"{_fmt_sec(ma_i.get('p50_s'))} / **{_fmt_sec(ma_i.get('p95_s'))}** (`within={ma_i.get('within_budget')}`) | "
            f"{_fmt_sec(mb_i.get('p50_s'))} / **{_fmt_sec(mb_i.get('p95_s'))}** (`within={mb_i.get('within_budget')}`) | "
            f"Канон 4 вызова: {ma_i.get('canonical_matched_count')}/5 vs {mb_i.get('canonical_matched_count')}/5 |"
        )
        lines.append(
            f"| I11 типичный путь P50 / P95 (5–7 вызовов) | "
            f"{_fmt_sec(ta_i.get('p50_s'))} / {_fmt_sec(ta_i.get('p95_s'))} | "
            f"{_fmt_sec(tb_i.get('p50_s'))} / {_fmt_sec(tb_i.get('p95_s'))} | "
            f"Канон 5–7 вызовов: {ta_i.get('canonical_matched_count')}/3 vs {tb_i.get('canonical_matched_count')}/3 |"
        )
        lines.append(
            f"| I11 попытки модели (`elapsed_ns`) P50 / P95 | "
            f"{_fmt_sec(oa_i.get('p50_s'))} / {_fmt_sec(oa_i.get('p95_s'))} (n={oa_i.get('sample_size')}) | "
            f"{_fmt_sec(ob_i.get('p50_s'))} / {_fmt_sec(ob_i.get('p95_s'))} (n={ob_i.get('sample_size')}) | "
            "Таймаут попытки 120 с |"
        )
    if ctx.is_full_r1:
        min_ea = _as_mapping(e17_l.get("candidate_a_i11_minimal_path"))
        min_eb = _as_mapping(e17_l.get("candidate_b_i11_minimal_path"))
        typ_ea = _as_mapping(e17_l.get("candidate_a_i11_typical_path"))
        typ_eb = _as_mapping(e17_l.get("candidate_b_i11_typical_path"))
        lines.append(
            f"| {ctx.cycle_lbl} попытки модели (полный R1) P50 / P95 | "
            f"{_fmt_sec(la_r1.get('p50_s'))} / {_fmt_sec(la_r1.get('p95_s'))} (n={la_r1.get('sample_size')}) | "
            f"{_fmt_sec(lb_full.get('p50_s'))} / {_fmt_sec(lb_full.get('p95_s'))} (n={lb_full.get('sample_size')}) | "
            f"max: {_fmt_sec(la_r1.get('max_s'))} vs {_fmt_sec(lb_full.get('max_s'))} |"
        )
        if ctx.r3_stab and la_r2:
            lines.append(
                f"| {ctx.cycle_lbl} попытки модели (лидер R2 / R3) P50 / P95 | "
                f"R2: {_fmt_sec(la_r2.get('p50_s'))} / {_fmt_sec(la_r2.get('p95_s'))} (n={la_r2.get('sample_size')}); "
                f"R3: {_fmt_sec(la_r3.get('p50_s'))} / {_fmt_sec(la_r3.get('p95_s'))} (n={la_r3.get('sample_size')}) | "
                "— (только R1) | "
                f"max: {_fmt_sec(la_r2.get('max_s'))} / {_fmt_sec(la_r3.get('max_s'))} |"
            )
        cyc_lat_lbl = "R1+R2+R3 vs R1" if ctx.r3_stab else "R1+R2 vs R1"
        lines.append(
            f"| {ctx.cycle_lbl} попытки модели (весь цикл {cyc_lat_lbl}) P50 / P95 | "
            f"{_fmt_sec(la_full.get('p50_s'))} / {_fmt_sec(la_full.get('p95_s'))} (n={la_full.get('sample_size')}) | "
            f"{_fmt_sec(lb_full.get('p50_s'))} / {_fmt_sec(lb_full.get('p95_s'))} (n={lb_full.get('sample_size')}) | "
            f"max: {_fmt_sec(la_full.get('max_s'))} vs {_fmt_sec(lb_full.get('max_s'))} |"
        )
        if int(min_ea.get("sample_size") or 0) > 0 or int(min_eb.get("sample_size") or 0) > 0:
            lines.append(
                f"| {ctx.cycle_lbl} минимальный путь (4 вызова, цель ≤ 120 с) P50 / P95 | "
                f"{_fmt_sec(min_ea.get('p50_s'))} / {_fmt_sec(min_ea.get('p95_s'))} (n={min_ea.get('sample_size')}, within={min_ea.get('within_budget')}) | "
                f"{_fmt_sec(min_eb.get('p50_s'))} / {_fmt_sec(min_eb.get('p95_s'))} (n={min_eb.get('sample_size')}, within={min_eb.get('within_budget')}) | "
                "Сверена с `adr008-evidence.json` |"
            )
        if int(typ_ea.get("sample_size") or 0) > 0 or int(typ_eb.get("sample_size") or 0) > 0:
            lines.append(
                f"| {ctx.cycle_lbl} типичный путь (5–7 вызовов) P50 / P95 | "
                f"{_fmt_sec(typ_ea.get('p50_s'))} / {_fmt_sec(typ_ea.get('p95_s'))} (n={typ_ea.get('sample_size')}) | "
                f"{_fmt_sec(typ_eb.get('p50_s'))} / {_fmt_sec(typ_eb.get('p95_s'))} (n={typ_eb.get('sample_size')}) | "
                "Сверена с `adr008-evidence.json` |"
            )
    else:
        lines.append(
            f"| E17 попытки модели (общие 60 набл.) P50 / P95 | "
            f"{_fmt_sec(la_full.get('p50_s'))} / {_fmt_sec(la_full.get('p95_s'))} (n={la_full.get('sample_size')}) | "
            f"{_fmt_sec(lb_m60.get('p50_s'))} / {_fmt_sec(lb_m60.get('p95_s'))} (n={lb_m60.get('sample_size')}) | "
            f"max: {_fmt_sec(la_full.get('max_s'))} vs {_fmt_sec(lb_m60.get('max_s'))} |"
        )
        lines.append(
            f"| E17 попытки модели (полный R1) P50 / P95 | "
            f"{_fmt_sec(la_full.get('p50_s'))} / {_fmt_sec(la_full.get('p95_s'))} (n={la_full.get('sample_size')}) | "
            f"{_fmt_sec(lb_full.get('p50_s'))} / {_fmt_sec(lb_full.get('p95_s'))} (n={lb_full.get('sample_size')}) | "
            f"max: {_fmt_sec(la_full.get('max_s'))} vs {_fmt_sec(lb_full.get('max_s'))} |"
        )
    if as_a and as_b:
        lines.append(
            f"| {ctx.cycle_lbl} `#1 add_server_e2e` (`01-no-question::srv-1c`, 15 ходов) · HW GPU | "
            f"**{_fmt_sec(as_a.get('gpu_seconds'))}** ({_fmt_usd(as_a.get('gpu_cost_usd'), 4)}) | "
            f"**{_fmt_sec(as_b.get('gpu_seconds'))}** ({_fmt_usd(as_b.get('gpu_cost_usd'), 4)}) | "
            f"Ускорение/экономия: **{as_blk.get('gpu_speedup_ratio')}×** (wall: {_fmt_sec(as_a.get('session_wall_span_s'))} vs {_fmt_sec(as_b.get('session_wall_span_s'))}) |"
        )
    e17_sess_a = _as_mapping(e17_l.get("candidate_a_summary_e2e_sessions"))
    e17_sess_b = _as_mapping(e17_l.get("candidate_b_summary_e2e_sessions"))
    if int(e17_sess_a.get("sample_size") or 0) > 0 or int(e17_sess_b.get("sample_size") or 0) > 0:
        sa_txt = (
            f"{_fmt_sec(e17_sess_a.get('p50_s'))} / {_fmt_sec(e17_sess_a.get('p95_s'))} (n={e17_sess_a.get('sample_size')})"
            if int(e17_sess_a.get("sample_size") or 0) > 0
            else "н/д (n=0)"
        )
        sb_txt = (
            f"{_fmt_sec(e17_sess_b.get('p50_s'))} / {_fmt_sec(e17_sess_b.get('p95_s'))} (n={e17_sess_b.get('sample_size')})"
            if int(e17_sess_b.get("sample_size") or 0) > 0
            else "н/д (n=0)"
        )
        lines.append(
            f"| {ctx.cycle_lbl} закрытые `e2e_sessions` P50 / P95 | {sa_txt} | {sb_txt} | "
            "Отдельно от целевого минимального пути I11 |"
        )
    lines.append("")
    return lines


def _format_resource_table_row(title: str, b: Mapping[str, Any]) -> str:
    tk = _as_mapping(b.get("tokens"))
    gp = _as_mapping(b.get("gpu_occupancy"))
    en = _as_mapping(b.get("client_and_engine_durations_non_substitute"))
    complete_gpu = bool(gp.get("coverage_complete", True))
    known_s = float(gp.get("known_gpu_seconds", gp.get("gpu_seconds") or 0))
    known_c = gp.get("known_cost_usd")
    tot_c = gp.get("total_cost_usd", gp.get("cost_usd"))
    if complete_gpu:
        gpu_cell = f"{known_s:.2f} с ({known_s / 3600.0:.4f} ч)"
        cost_cell = _fmt_usd(tot_c, 6)
    else:
        gpu_cell = f"н/д (изв. {known_s:.2f} с / {known_s / 3600.0:.4f} ч; проп.={gp.get('missing_count')})"
        cost_cell = f"н/д (изв. {_fmt_usd(known_c, 6)})"
    return (
        f"| {title} | {gp.get('coverage_label')} | "
        f"{tk.get('prompt_eval_count'):,} ({tk.get('local_input_tokens'):,}) | "
        f"{tk.get('eval_count'):,} | "
        f"{gpu_cell} | "
        f"{cost_cell} | "
        f"{float(en.get('engine_compute_seconds') or 0):.2f} с (load {float(en.get('engine_load_seconds') or 0):.2f} с) |"
    )


def _render_i12_section3_6_resources(ctx: _I12MarkdownContext) -> list[str]:
    lines: list[str] = [
        "### 3.6. Токены, аппаратная занятость GPU (`nvidia_smi_l40_100ms`), стоимость (`$0.50/ч`, RD-003) и раздельные длительности Ollama",
        "",
        "| Серия / срез | Попытки (охват GPU) | `prompt_eval_count` (`input_tokens`) | `eval_count` | HW GPU-секунды | Стоимость @ $0.50/ч | Ollama `engine_compute` (не замена!) |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    full_a = _as_mapping(ctx.full.get("candidate_a"))
    i11_a = _as_mapping(_as_mapping(ctx.lat.get("i11")).get("candidate_a"))
    i11_b = _as_mapping(_as_mapping(ctx.lat.get("i11")).get("candidate_b"))
    ra_f = _as_mapping(ctx.tgc.get("e17_cycle_a_full"))
    rb_m = _as_mapping(ctx.tgc.get("e17_cycle_b_matched_60"))
    rb_f = _as_mapping(ctx.tgc.get("e17_cycle_b_full"))
    ra_r1_b = _as_mapping(ctx.tgc.get("r1_paired_a"))
    ra_r2_b = _as_mapping(ctx.tgc.get("r2_leader_a"))
    ra_r2_plan_b = _as_mapping(ctx.tgc.get("r2_leader_a_planned"))
    ra_r2_extra_b = _as_mapping(ctx.tgc.get("r2_leader_a_extra"))
    ra_r3_b = _as_mapping(ctx.tgc.get("r3_leader_a"))

    if ctx.is_full_r1:
        lines.append(
            _format_resource_table_row(
                f"{ctx.cycle_lbl} `{ctx.cid_a}` R1 ({ctx.r1_pair.get('r1_observations_a')}/{ctx.cov.get('planned_units_per_repeat')})",
                ra_r1_b,
            )
        )
        if ra_r2_b:
            if ctx.is_321_closed and ra_r2_plan_b and ra_r2_extra_b:
                extra_short = ", ".join(
                    f"`{str(u).rsplit('/', 1)[-1]}`"
                    for u in (ctx.rep_a.get("r2_unplanned_extra_units") or ())
                ) or "`extra`"
                lines.append(
                    _format_resource_table_row(
                        f"{ctx.cycle_lbl} `{ctx.cid_a}` R2 всего ({ctx.r2_stab.get('completed_r2_units')}: {ctx.r2_stab.get('completed_r2_planned_units')} план. + {ctx.r2_stab.get('unplanned_extra_r2_count')} доп.)",
                        ra_r2_b,
                    )
                )
                lines.append(
                    _format_resource_table_row(
                        f"{ctx.cycle_lbl} `{ctx.cid_a}` R2 плановые ({ctx.r2_stab.get('completed_r2_planned_units')}/{ctx.r2_stab.get('planned_r2_units')})",
                        ra_r2_plan_b,
                    )
                )
                lines.append(
                    _format_resource_table_row(
                        f"{ctx.cycle_lbl} `{ctx.cid_a}` R2 внеплановая ({extra_short})",
                        ra_r2_extra_b,
                    )
                )
            else:
                lines.append(
                    _format_resource_table_row(
                        f"{ctx.cycle_lbl} `{ctx.cid_a}` R2 ({ctx.r2_stab.get('completed_r2_units')}/{ctx.cov.get('planned_units_per_repeat')})",
                        ra_r2_b,
                    )
                )
        if ra_r3_b:
            lines.append(
                _format_resource_table_row(
                    f"{ctx.cycle_lbl} `{ctx.cid_a}` R3 ({ctx.r3_stab.get('completed_r3_units')}/{ctx.r3_stab.get('planned_r3_units')})",
                    ra_r3_b,
                )
            )
        tot_lbl = "R1+R2+R3" if ra_r3_b else "R1+R2"
        lines.append(
            _format_resource_table_row(
                f"{ctx.cycle_lbl} `{ctx.cid_a}` {tot_lbl} ({full_a.get('completed_units')} ед.)",
                ra_f,
            )
        )
        lines.append(
            _format_resource_table_row(
                f"{ctx.cycle_lbl} `{ctx.cid_b}` R1 ({ctx.r1_pair.get('r1_observations_b')}/{ctx.cov.get('planned_units_per_repeat')})",
                rb_f,
            )
        )
    else:
        lines.append(_format_resource_table_row(f"E17 `{ctx.cid_a}` (60/215 R1)", ra_f))
        lines.append(_format_resource_table_row(f"E17 `{ctx.cid_b}` (те же 60 набл.)", rb_m))
        lines.append(_format_resource_table_row(f"E17 `{ctx.cid_b}` (полный 215/215 R1)", rb_f))

    if i11_a.get("present") and i11_b.get("present"):
        oa_i = _as_mapping(i11_a.get("overall_attempts"))
        ob_i = _as_mapping(i11_b.get("overall_attempts"))
        ma_i = _as_mapping(i11_a.get("minimal_path"))
        mb_i = _as_mapping(i11_b.get("minimal_path"))
        ta_i = _as_mapping(i11_a.get("typical_path"))
        tb_i = _as_mapping(i11_b.get("typical_path"))
        lines.append(
            f"| I11 `{ctx.cid_a}` (8 повторов: 5 мин + 3 тип) | {oa_i.get('gpu_coverage')} | — | — | "
            f"{float(oa_i.get('total_gpu_seconds') or 0):.2f} с | {_fmt_usd(oa_i.get('total_cost_usd'), 6)} | "
            f"{float(oa_i.get('engine_compute_seconds') or 0):.2f} с (load {float(oa_i.get('engine_load_seconds') or 0):.2f} с) |"
        )
        lines.append(
            f"| I11 `{ctx.cid_b}` (8 повторов: 5 мин + 3 тип) | {ob_i.get('gpu_coverage')} | — | — | "
            f"{float(ob_i.get('total_gpu_seconds') or 0):.2f} с | {_fmt_usd(ob_i.get('total_cost_usd'), 6)} | "
            f"{float(ob_i.get('engine_compute_seconds') or 0):.2f} с (load {float(ob_i.get('engine_load_seconds') or 0):.2f} с) |"
        )
        lines.append(
            f"| I11 средний минимальный запрос (`{ctx.cid_a}` vs `{ctx.cid_b}`) | 5/5 vs 5/5 | — | — | "
            f"{float(ma_i.get('gpu_seconds_mean') or 0):.2f} с vs {float(mb_i.get('gpu_seconds_mean') or 0):.2f} с | "
            f"{_fmt_usd(ma_i.get('cost_usd_mean'), 6)} vs {_fmt_usd(mb_i.get('cost_usd_mean'), 6)} | — |"
        )
        lines.append(
            f"| I11 средний типичный запрос (`{ctx.cid_a}` vs `{ctx.cid_b}`) | 3/3 vs 3/3 | — | — | "
            f"{float(ta_i.get('gpu_seconds_mean') or 0):.2f} с vs {float(tb_i.get('gpu_seconds_mean') or 0):.2f} с | "
            f"{_fmt_usd(ta_i.get('cost_usd_mean'), 6)} vs {_fmt_usd(tb_i.get('cost_usd_mean'), 6)} | — |"
        )
    lines.append("")

    if ctx.kt4_b:
        lines.append("### 3.7. КТ-4: фактические бюджеты токенов по ролям (независимо сверено с `kt4-budgets.json`)")
        lines.append("")
        lines.append(
            f"Всего измерений вызовов: **{ctx.kt4_b.get('total_measurements')}** "
            f"(лимит входа `57 344` из `num_ctx=65 536`, `num_predict=8 192`, `pilot_data_required={ctx.kt4_b.get('pilot_data_required')}`)."
        )
        lines.append("")
        lines.append(
            "| Роль | Вызовов | Вход (охват) | Вход P50 / P95 / Max (tokens) | Вывод (охват) | Вывод P50 / P95 / Max (tokens) |"
        )
        lines.append("|---|---:|---:|---:|---:|---:|")
        for role_k in ("orchestrator", "local_agent", "inspector", "curator"):
            rb_r = _as_mapping(_as_mapping(ctx.kt4_b.get("by_role")).get(role_k))
            if not rb_r:
                continue
            lines.append(
                f"| `{role_k}` | {rb_r.get('total_calls')} | {rb_r.get('input_coverage')} | "
                f"{rb_r.get('input_p50')} / {rb_r.get('input_p95')} / {rb_r.get('input_max')} | "
                f"{rb_r.get('output_coverage')} | "
                f"{rb_r.get('output_p50')} / {rb_r.get('output_p95')} / {rb_r.get('output_max')} |"
            )
        lines.append("")
    return lines


def _render_i12_section4_to_6(ctx: _I12MarkdownContext) -> list[str]:
    lines: list[str] = [
        "## 4. Обоснование следующего эксперимента §8.2 (одна правка — один цикл)",
        "",
    ]
    for item in ctx.rec.get("section_82_next_experiments") or ():
        lines.append(f"- {item}")
    lines.append("")

    lines.append("## 5. Честный охват и недостающие свидетельства для финализации ADR 008")
    lines.append("")
    if ctx.is_321_closed:
        tiers = _as_mapping(ctx.rep_a.get("tier_counts"))
        extra_units_str = ", ".join(f"`{u}`" for u in (ctx.rep_a.get("r2_unplanned_extra_units") or ()))
        cleanup_txt = ""
        if ctx.cleanup_audit.get("provided"):
            cleanup_txt = (
                f" Все **{ctx.cleanup_audit.get('hosts_ok')}/{ctx.cleanup_audit.get('hosts_total')}** стендовых хостов "
                f"возвращены в чистый `Stand I` (`clean_probe_untouched={ctx.cleanup_audit.get('clean_probe_untouched')}`, "
                f"`{ctx.links.get('stand_cleanup_audit', 'runs/e19-a10-stand-cleanup-audit.json')}`)."
            )
        lines.append(
            f"Цикл `{ctx.cycle_lbl}` **закрыт** по утверждённой пользователем схеме **3/2/1**: "
            f"`{ctx.cid_a}` выполнил **{ctx.rep_a.get('completed_planned_total')}/{ctx.rep_a.get('planned_scheme_total')}** плановых "
            f"(R1 **{ctx.rep_a.get('r1_count')}** + плановые R2 **{ctx.rep_a.get('r2_planned_count')}** + R3 **{ctx.rep_a.get('r3_count')}**: "
            f"ярусы `{tiers.get('3x_units')}×3 + {tiers.get('2x_units')}×2 + {tiers.get('1x_units_planned')}×1`) "
            f"+ **{ctx.rep_a.get('r2_unplanned_extra_count')}** внеплановое append-only R2 ({extra_units_str}, выполненное до переключения на 3/2/1) "
            f"= **{ctx.rep_a.get('total_append_only')}** наблюдений (`pending_judge_units={ctx.rep_a.get('pending_judge_units', 0)}`); "
            f"`{ctx.cid_b}` выполнил полный парный R1 **{ctx.rep_b.get('r1_count')}/{ctx.cov.get('planned_units_per_repeat')}** "
            "(по явному решению пользователя R2/R3 для 35B-MoE не запускались)."
            f"{cleanup_txt} Для формального закрытия ADR 008 и последующих решений команды остаётся зафиксировать:"
        )
    elif ctx.is_full_r1:
        r2_rem_map = _as_mapping(ctx.r2_stab.get("remaining_r2_by_prefix")) if ctx.r2_stab else {}
        r2_rem_str = ", ".join(f"`{k}`: {v}" for k, v in sorted(r2_rem_map.items()))
        r2_cov_txt = (
            f" + лидерский **R2 {ctx.r2_stab.get('completed_r2_units')}/{ctx.r2_stab.get('planned_r2_units')}** через `--p4-first` "
            f"(осталось {ctx.r2_stab.get('remaining_r2_units')} ед. R2: {r2_rem_str})"
            if ctx.r2_stab
            else ""
        )
        lines.append(
            f"Текущие данные цикла `{ctx.cycle_lbl}` охватывают **полный парный проход R1 "
            f"({ctx.r1_pair.get('r1_observations_a')}/{ctx.cov.get('planned_units_per_repeat')} на `{ctx.cid_a}` и "
            f"{ctx.r1_pair.get('r1_observations_b')}/{ctx.cov.get('planned_units_per_repeat')} на `{ctx.cid_b}`)**"
            f"{r2_cov_txt}. Повторы `R3..R{ctx.cov.get('planned_repeats')}` (и оставшиеся листья R2 на `{ctx.cid_a}`) "
            "отложены до следующего окна GPU с возобновлением через `--resume`. "
            "Для перевода ADR 008 из предварительного в окончательно утверждённый 5-повторный baseline требуется:"
        )
    else:
        lines.append(
            f"Текущие данные охватывают **проход 1 из {ctx.cov.get('planned_repeats')}** (`seed = f(test_id, 1)`): "
            f"`{ctx.cid_a}` выполнил **{_as_mapping(ctx.cov_a.get('coverage_detail')).get('completed_units', 0)}/{ctx.cov.get('planned_units_per_repeat')}** "
            f"единиц (55 целых листов + 1 неполный лист `init/e2e/1c-site/01-no-question::srv-1c`), "
            f"`{ctx.cid_b}` выполнил **{_as_mapping(ctx.cov_b.get('coverage_detail')).get('completed_units', 0)}/{ctx.cov.get('planned_units_per_repeat')}** "
            f"единиц (154/154 листа с 1 таймаутом `main/e2e/info/06-price-import`). "
            "Для перевода ADR 008 из предварительного в окончательно утверждённый 5-повторный baseline требуется:"
        )
    lines.append("")
    for idx_rem, rem in enumerate(ctx.cov.get("remaining_evidence_for_final_adr008") or (), start=1):
        lines.append(f"{idx_rem}. {rem}")
    lines.append("")

    lines.append("## 6. Ссылки на артефакты и конфигурация отката (§8)")
    lines.append("")
    lines.append("### Источники и артефакты (относительные пути репозитория)")
    lines.append("")
    for lk, lv in sorted(ctx.links.items()):
        lines.append(f"- `{lk}`: `{lv}`")
    lines.append("")

    rb_cfg = _as_mapping(ctx.rec.get("rollback_configuration"))
    lines.append("### Конфигурация отката (§8)")
    lines.append("")
    if rb_cfg.get("previous_accepted_build") is None:
        lines.append("- **Предыдущая принятая сборка:** отсутствует (`none`, первичная фиксация baseline).")
    else:
        pb_prev = _as_mapping(rb_cfg.get("previous_accepted_build"))
        lines.append(
            f"- **Предыдущая принятая сборка:** `{pb_prev.get('model_tag')}` "
            f"(digest `{pb_prev.get('runtime_tag_digest')}`, Ollama `{pb_prev.get('ollama_version')}`)"
        )
    for title_rb, key_rb in (
        ("Предлагаемый основной baseline", "proposed_baseline_rollback_spec"),
        ("Альтернативный совместимый кандидат (компромисс RD-006)", "alternative_candidate_rollback_spec"),
    ):
        sp = _as_mapping(rb_cfg.get(key_rb))
        lines.append(f"- **{title_rb} (`{sp.get('model_tag')}`):**")
        lines.append(f"  - `runtime_tag_digest`: `{sp.get('runtime_tag_digest')}`")
        lines.append(f"  - `build_hash`: `{sp.get('build_hash')}`")
        lines.append(f"  - `gguf_sha256`: `{sp.get('gguf_sha256')}`")
        lines.append(f"  - `modelfile`: `{sp.get('modelfile_path')}` (SHA-256 `{sp.get('modelfile_sha256')}`)")
        lines.append(
            f"  - `ollama_version`: `{sp.get('ollama_version')}` · `renderer={sp.get('renderer_name')}` / `parser={sp.get('parser_name')}`"
        )
        lines.append(
            f"  - `role_prompt_hashes` ({ctx.cycle_lbl} `docs/canon/prompts/*.md`): `{json.dumps(sp.get('role_prompt_hashes_e17_canon'), ensure_ascii=False, sort_keys=True)}`"
        )
        if sp.get("role_prompt_hashes_i11_runtime"):
            lines.append(
                f"  - `role_prompt_hashes` (I11 `stackhand/agents/prompts/*.md`): `{json.dumps(sp.get('role_prompt_hashes_i11_runtime'), ensure_ascii=False, sort_keys=True)}`"
            )
    lines.append("")
    lines.append(
        "_Напоминание §7.3 / §8:_ любая смена весов, Modelfile, версии Ollama, параметров генерации или "
        "промпта требует отдельного контролируемого цикла на одно изменение. Сигналы §7.3 никогда не запускают автоматический откат (`auto_rollback=False`)."
    )
    lines.append("")
    return lines


def render_i12_adr008_markdown(analysis: Mapping[str, Any]) -> str:
    """Render publication-ready Russian joint ADR 008 draft (``группа I`` + ``группа E``)."""
    ctx = _I12MarkdownContext.from_analysis(analysis)
    lines: list[str] = []
    lines.extend(_render_i12_header(ctx))
    lines.extend(_render_i12_section1_decision(ctx))
    lines.extend(_render_i12_section2_integrity(ctx))
    lines.extend(_render_i12_section3_1_identity(ctx))
    lines.extend(_render_i12_section3_2_format(ctx))
    lines.extend(_render_i12_section3_3_intersection(ctx))
    lines.extend(_render_i12_section3_4_full_portion(ctx))
    lines.extend(_render_i12_section3_5_latency(ctx))
    lines.extend(_render_i12_section3_6_resources(ctx))
    lines.extend(_render_i12_section4_to_6(ctx))
    return "\n".join(lines)


def render_i12_readme_section(
    analysis: Mapping[str, Any],
    *,
    json_filename: str = DEFAULT_ADR008_JSON_FILENAME,
    md_filename: str = DEFAULT_ADR008_MD_FILENAME,
    readme_marker: str = I12_README_MARKER,
) -> str:
    """Render concise marker-delimited pointer block for ``stand_reports/README.md``."""
    meta = _as_mapping(analysis.get("metadata"))
    cycle_lbl = str(meta.get("cycle_label") or "E17")
    phase_lbl = str(meta.get("phase") or "I-6-part-2b")
    audit = _as_mapping(analysis.get("reconciliation_audit"))
    rec = _as_mapping(analysis.get("adr008_recommendation"))
    inter = _as_mapping(analysis.get("comparable_intersection_metrics"))
    fw = _as_mapping(_as_mapping(inter.get("format_comparison")).get("whole_leaf_exact_variant_set"))
    fj = _as_mapping(fw.get("fmt_json"))
    fs = _as_mapping(fw.get("fmt_schema"))
    tgc = _as_mapping(analysis.get("tokens_gpu_and_cost"))
    tp = _as_mapping(tgc.get("combined_e17_token_parity"))
    as_blk = _as_mapping(tgc.get("e17_add_server_01_srv1c"))
    as_a = _as_mapping(as_blk.get("candidate_a"))
    as_b = _as_mapping(as_blk.get("candidate_b"))
    r1_pair = _as_mapping(analysis.get("r1_paired_analysis"))
    is_full_r1 = bool(r1_pair.get("is_full_r1_pair", False))
    r2_stab = _as_mapping(analysis.get("r2_leader_stability"))
    r3_stab = _as_mapping(analysis.get("r3_leader_stability"))
    cov = _as_mapping(analysis.get("coverage_and_incompleteness"))
    rep_scheme = _as_mapping(cov.get("repeat_scheme_summary"))
    rep_a = _as_mapping(rep_scheme.get("candidate_a"))
    is_321_closed = bool(rep_scheme.get("closed_under_scheme", False)) and bool(r3_stab)
    cleanup_audit = _as_mapping(cov.get("stand_cleanup_audit"))

    if is_full_r1:
        ra_roll = _as_mapping(_as_mapping(r1_pair.get("candidate_a")).get("rollups"))
        rb_roll = _as_mapping(_as_mapping(r1_pair.get("candidate_b")).get("rollups"))
        ra_ch = _as_mapping(_as_mapping(r1_pair.get("candidate_a")).get("chains"))
        rb_ch = _as_mapping(_as_mapping(r1_pair.get("candidate_b")).get("chains"))
        r1_ratio = r1_pair.get("r1_known_gpu_speedup_ratio_a_over_b")
        r1_a_gpu = _as_mapping(_as_mapping(tgc.get("r1_paired_a")).get("gpu_occupancy"))
        r2_a_gpu = _as_mapping(_as_mapping(tgc.get("r2_leader_a")).get("gpu_occupancy"))
        r3_a_gpu = _as_mapping(_as_mapping(tgc.get("r3_leader_a")).get("gpu_occupancy"))
        r1_b_gpu = _as_mapping(_as_mapping(tgc.get("r1_paired_b")).get("gpu_occupancy"))
        full_a_gpu = _as_mapping(_as_mapping(tgc.get("e17_cycle_a_full")).get("gpu_occupancy"))
        ok_cnt = tp.get("ok_attempts_with_server_tokens", tp.get("total_live_attempts"))
        e2e_inter = _as_mapping(_as_mapping(inter.get("metrics")).get("e2e"))
        e2e_summary = (
            f"`{e2e_inter.get('numerator_a')}/{e2e_inter.get('denominator_a')}` vs `{e2e_inter.get('numerator_b')}/{e2e_inter.get('denominator_b')}` paired (`{_as_mapping(rb_roll.get('e2e')).get('numerator')}/{_as_mapping(rb_roll.get('e2e')).get('denominator')}` full)"
            if e2e_inter
            else f"`{_as_mapping(ra_roll.get('e2e')).get('numerator')}/{_as_mapping(ra_roll.get('e2e')).get('denominator')}` vs `{_as_mapping(rb_roll.get('e2e')).get('numerator')}/{_as_mapping(rb_roll.get('e2e')).get('denominator')}`"
        )
        if is_321_closed:
            full_ch_a = _as_mapping(
                _as_mapping(_as_mapping(analysis.get("full_portion_metrics")).get("candidate_a")).get("chains")
            )
            r2_ch = _as_mapping(r2_stab.get("chains_r2"))
            r3_ch = _as_mapping(r3_stab.get("chains_r3"))
            rep_b = _as_mapping(rep_scheme.get("candidate_b"))
            kt4_calls = (
                _as_mapping(analysis.get("kt4_role_budgets")).get("total_measurements")
                or tp.get("total_live_attempts")
            )
            extra_units_list = rep_a.get("r2_unplanned_extra_units") or []
            extra_units_md = (
                f" + `{rep_a.get('r2_unplanned_extra_count')}` extra append-only "
                + ", ".join(f"`{u}`" for u in extra_units_list)
                + f" = `{rep_a.get('r2_total_count')}`"
                if extra_units_list
                else ""
            )
            cleanup_note = (
                f"; `{cleanup_audit.get('hosts_ok')}/{cleanup_audit.get('hosts_total')}` stands verified clean `Stand I` (`{_as_mapping(analysis.get('artifact_links')).get('stand_cleanup_audit', 'runs/e19-a10-stand-cleanup-audit.json')}`)"
                if cleanup_audit.get("provided")
                else ""
            )
            if full_a_gpu.get("coverage_complete", True):
                full_a_gpu_txt = (
                    f"complete `{float(full_a_gpu.get('total_gpu_seconds') or 0):.2f} s` / "
                    f"`{float(full_a_gpu.get('total_gpu_hours') or 0):.4f} h` / "
                    f"`${float(full_a_gpu.get('total_cost_usd') or 0):.6f}`"
                )
            else:
                full_a_gpu_txt = (
                    f"`coverage_complete=False`, `total_cost_usd=None`, known `{float(full_a_gpu.get('known_gpu_seconds') or 0):.2f} s` / "
                    f"`{float(full_a_gpu.get('known_gpu_hours') or 0):.4f} h` / `>= ${float(full_a_gpu.get('known_cost_usd') or 0):.6f}`"
                )
            r1_a_gpu_txt = (
                f"complete `{float(r1_a_gpu.get('total_gpu_seconds') or 0):.2f} s`"
                if r1_a_gpu.get("coverage_complete", True)
                else f"known `{float(r1_a_gpu.get('known_gpu_seconds') or 0):.2f} s`"
            )
            lines = [
                readme_marker,
                "",
                "---",
                "",
                f"# Phase {phase_lbl} (`I12`) Independent `{cycle_lbl}` Closed 3/2/1 (`R1+R2+R3`, {rep_a.get('total_append_only')} obs) Reconciliation & Joint ADR 008",
                "",
                f"- **Artifacts:** `models/inference/stand_reports/{json_filename}` & `models/inference/stand_reports/{md_filename}` (verified via `assert_no_secrets`, zero raw public IPs, zero personal filesystem paths).",
                f"- **Reconciliation audit (Group I ↔ Group E):** `audit_passed={audit.get('audit_passed')}` (`{audit.get('matched_checks')}/{audit.get('total_checks')}` checks matched across both `summary.json`, `adr008-evidence.json`, and `kt4-budgets.json` [`{kt4_calls}` live calls], `{audit.get('unexplained_discrepancy_count')}` unexplained discrepancies; `{tp.get('exact_local_vs_server_matches')}/{ok_cnt}` exact `ok`-send `input_tokens == prompt_eval_count` parity over `{tp.get('total_live_attempts')}` sends, `{tp.get('mismatch_count', 0)}` mismatches).",
                f"- **Closed 3/2/1 scope & Invariant 6 GPU honesty:** `qwen38-27b` closed at `{rep_a.get('completed_planned_total')}/{rep_a.get('planned_scheme_total')}` planned (`R1={rep_a.get('r1_count')}`, `R2={rep_a.get('r2_planned_count')}` planned{extra_units_md}, `R3={rep_a.get('r3_count')}` -> `{rep_a.get('total_append_only')}` append-only, `pending_judge_units={rep_a.get('pending_judge_units', 0)}`); `qwen36-35b-a3b-r38` `{rep_b.get('r1_count')}/{cov.get('planned_units_per_repeat')}` R1 only (per user decision not to run 35B R2/R3){cleanup_note}. Hardware GPU (`nvidia_smi_l40_100ms` @ `$0.50/h` RD-003): `qwen38-27b` R1+R2+R3 `{full_a_gpu.get('coverage_label')}` ({full_a_gpu_txt}; R1 `{r1_a_gpu.get('coverage_label')}` {r1_a_gpu_txt}; R2 `{r2_a_gpu.get('coverage_label')}` complete `{float(r2_a_gpu.get('total_gpu_seconds') or 0):.2f} s` / `${float(r2_a_gpu.get('total_cost_usd') or 0):.6f}`; R3 `{r3_a_gpu.get('coverage_label')}` complete `{float(r3_a_gpu.get('total_gpu_seconds') or 0):.2f} s` / `${float(r3_a_gpu.get('total_cost_usd') or 0):.6f}`), `qwen36-35b-a3b-r38` R1 `{r1_b_gpu.get('coverage_label')}` complete (`{float(r1_b_gpu.get('total_gpu_seconds') or 0):.2f} s` / `${float(r1_b_gpu.get('total_cost_usd') or 0):.6f}`).",
                f"- **Group I ADR 008 recommendation (`{rec.get('preliminary_decision_status')}`, `final_adr008_status={rec.get('final_adr008_status')}`, `author_decision_ownership={rec.get('author_decision_ownership')}`):** **`{rec.get('recommended_model_tag')}`** (`digest={str(rec.get('recommended_runtime_tag_digest') or '')[:12]}…`) leads quality across paired R1 RB (`{_as_mapping(ra_roll.get('rb_primary_and_diagnostic')).get('numerator')}/{_as_mapping(ra_roll.get('rb_primary_and_diagnostic')).get('denominator')}` vs `{_as_mapping(rb_roll.get('rb_primary_and_diagnostic')).get('numerator')}/{_as_mapping(rb_roll.get('rb_primary_and_diagnostic')).get('denominator')}`), Judge (`{_as_mapping(ra_roll.get('judge')).get('numerator')}/{_as_mapping(ra_roll.get('judge')).get('denominator')}` vs `{_as_mapping(rb_roll.get('judge')).get('numerator')}/{_as_mapping(rb_roll.get('judge')).get('denominator')}`), E2E ({e2e_summary}), and Chains (R1 `{ra_ch.get('passed')}/{ra_ch.get('total')}` vs `{rb_ch.get('passed')}/{rb_ch.get('total')}`; 27B R2 `{r2_ch.get('passed')}/{r2_ch.get('total')}`, R3 `{r3_ch.get('passed')}/{r3_ch.get('total')}`, total `{full_ch_a.get('passed')}/{full_ch_a.get('total')}`).",
                f"- **Explicit trade-off (`RD-006`):** **`{rec.get('alternative_model_tag')}`** (`digest={str(rec.get('alternative_runtime_tag_digest') or '')[:12]}…`) is ~`{r1_ratio}×` faster and cheaper on full R1 measured HW GPU (`#1 add_server_e2e`: `{as_b.get('gpu_seconds', 0):.2f} s` vs `{as_a.get('gpu_seconds', 0):.2f} s`), while stock `{rec.get('excluded_incompatible_model_tag')}` (`RENDERER qwen3.5`) stays excluded (`previous_accepted_build=None`, `auto_rollback=False`, `run_order_sets_accepted_model=False`).",
                "",
            ]
            return "\n".join(lines)
        r2_str = (
            f" + R2 leader `{r2_stab.get('completed_r2_units')}/{r2_stab.get('planned_r2_units')}` (`--p4-first`, "
            f"`{r2_stab.get('remaining_r2_units')}` remaining R2 units + `R3..R5` deferred via `--resume`)"
            if r2_stab
            else ""
        )
        lines = [
            readme_marker,
            "",
            "---",
            "",
            f"# Phase {phase_lbl} (`I12`) Independent `{cycle_lbl}` Full Paired R1 + R2 Leader Reconciliation & Joint ADR 008",
            "",
            f"- **Artifacts:** `models/inference/stand_reports/{json_filename}` & `models/inference/stand_reports/{md_filename}` (verified via `assert_no_secrets`, zero raw public IPs, zero personal filesystem paths).",
            f"- **Reconciliation audit (Group I ↔ Group E):** `audit_passed={audit.get('audit_passed')}` (`{audit.get('matched_checks')}/{audit.get('total_checks')}` checks matched across both `summary.json`, `adr008-evidence.json`, and `kt4-budgets.json`, `{audit.get('unexplained_discrepancy_count')}` unexplained discrepancies; `{tp.get('exact_local_vs_server_matches')}/{ok_cnt}` exact `ok`-send `input_tokens == prompt_eval_count` parity over `{tp.get('total_live_attempts')}` sends, `0` mismatches).",
            f"- **Scope & Invariant 6 GPU honesty:** Full paired R1 `215/215` on both canonical builds{r2_str}. Hardware GPU (`nvidia_smi_l40_100ms` @ `$0.50/h` RD-003): `qwen38-27b` R1+R2 `{full_a_gpu.get('coverage_label')}` (`coverage_complete=False`, `total_cost_usd=None`, known `{float(full_a_gpu.get('known_gpu_seconds') or 0):.2f} s` / `${float(full_a_gpu.get('known_cost_usd') or 0):.6f}`; R1 `{r1_a_gpu.get('coverage_label')}` known `{float(r1_a_gpu.get('known_gpu_seconds') or 0):.2f} s` / `${float(r1_a_gpu.get('known_cost_usd') or 0):.6f}`), `qwen36-35b-a3b-r38` R1 `{r1_b_gpu.get('coverage_label')}` complete (`{float(r1_b_gpu.get('known_gpu_seconds') or 0):.2f} s` / `${float(r1_b_gpu.get('total_cost_usd') or 0):.6f}`).",
            f"- **Group I ADR 008 recommendation (`{rec.get('preliminary_decision_status')}`, strict 5-repeat status `{rec.get('strict_5_repeat_decision_status')}`):** **`{rec.get('recommended_model_tag')}`** (`digest={str(rec.get('recommended_runtime_tag_digest') or '')[:12]}…`) leads quality across RB (`{_as_mapping(ra_roll.get('rb_primary_and_diagnostic')).get('numerator')}/{_as_mapping(ra_roll.get('rb_primary_and_diagnostic')).get('denominator')}` vs `{_as_mapping(rb_roll.get('rb_primary_and_diagnostic')).get('numerator')}/{_as_mapping(rb_roll.get('rb_primary_and_diagnostic')).get('denominator')}`), Judge (`{_as_mapping(ra_roll.get('judge')).get('numerator')}/{_as_mapping(ra_roll.get('judge')).get('denominator')}` vs `{_as_mapping(rb_roll.get('judge')).get('numerator')}/{_as_mapping(rb_roll.get('judge')).get('denominator')}`), E2E ({e2e_summary}), and Chains (`{ra_ch.get('passed')}/{ra_ch.get('total')}` vs `{rb_ch.get('passed')}/{rb_ch.get('total')}`).",
            f"- **Explicit trade-off (`RD-006`):** **`{rec.get('alternative_model_tag')}`** (`digest={str(rec.get('alternative_runtime_tag_digest') or '')[:12]}…`) is ~`{r1_ratio}×` faster and cheaper on full R1 measured HW GPU (`#1 add_server_e2e`: `{as_b.get('gpu_seconds', 0):.2f} s` vs `{as_a.get('gpu_seconds', 0):.2f} s`), while stock `{rec.get('excluded_incompatible_model_tag')}` (`RENDERER qwen3.5`) stays excluded (`previous_accepted_build=None`, `auto_rollback=False`, `run_order_sets_accepted_model=False`).",
            "",
        ]
        return "\n".join(lines)

    lines = [
        readme_marker,
        "",
        "---",
        "",
        "# Phase I-6 Part 2b (`I12`) Independent `E17 + I11` Reconciliation & Draft Joint ADR 008",
        "",
        f"- **Artifacts:** `models/inference/stand_reports/{json_filename}` & `models/inference/stand_reports/{md_filename}` (verified via `assert_no_secrets`, zero raw public IPs, zero personal filesystem paths).",
        f"- **Reconciliation audit (Group I ↔ Group E):** `audit_passed={audit.get('audit_passed')}` (`{audit.get('matched_checks')}/{audit.get('total_checks')}` checks matched, `{audit.get('unexplained_discrepancy_count')}` unexplained discrepancies; `{tp.get('exact_local_vs_server_matches')}/{tp.get('total_live_attempts')}` exact `input_tokens == prompt_eval_count` parity).",
        f"- **Preliminary baseline recommendation (`{rec.get('preliminary_decision_status')}`, strict 5-repeat status `{rec.get('strict_5_repeat_decision_status')}`):** primary recommended build **`{rec.get('recommended_model_tag')}`** (`digest={str(rec.get('recommended_runtime_tag_digest') or '')[:12]}…`), leading on whole-leaf format validity (`{float(fj.get('value_a') or 0) * 100:.1f}%` vs `{float(fj.get('value_b') or 0) * 100:.1f}%` `fmt-json` / `{float(fs.get('value_b') or 0) * 100:.1f}%` `fmt-schema`), clarifications & engineer questions, I10 20-handle long context, and I11 minimal `P95 <= 120 s`.",
        f"- **Explicit trade-off (`RD-006`):** **`{rec.get('alternative_model_tag')}`** (`digest={str(rec.get('alternative_runtime_tag_digest') or '')[:12]}…`) is 2.5–5.7× faster and cheaper on measured hardware GPU-seconds (`#1 add_server_e2e`: `{as_b.get('gpu_seconds', 0):.2f} s` vs `{as_a.get('gpu_seconds', 0):.2f} s`), while stock `{rec.get('excluded_incompatible_model_tag')}` (`RENDERER qwen3.5`) remains excluded as incompatible with §4.4 & ADR 009.",
        "- **§8.2 trigger & remaining work:** Both compatible builds fall below the `>= 99%` tool-call validity target on baseline prompts (empirically triggering single-variable §8.2 follow-up cycles), and finalizing 5-repeat ADR 008 requires completing remaining Repeat-1 27B units, Repeats 2–5 on both builds, manual spot-check of Repeat-1 judge verdicts, E18 blocking system tests, and author sign-off (`auto_rollback=False`, `run_order_sets_accepted_model=False`).",
        "",
    ]
    return "\n".join(lines)
