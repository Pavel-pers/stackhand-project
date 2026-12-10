# -*- coding: utf-8 -*-
"""Deterministic parser for docs/evaluation/ chapter files and E02 contract examples.

Extracts all 189 catalog entries and 276 variants (160 original 0.4.1 + 13 v05-nodes +
9 v05-e2e-system + 7 chains) with exact target kind, portion/area, RB rules, judge blocks,
and historical-judge exclusions.
"""
import json
import os
import re

CHAPTERS = (
    "orchestrator-actions.md",
    "orchestrator-reports.md",
    "local-agent.md",
    "inspector.md",
    "curator.md",
    "e2e-main.md",
    "e2e-init.md",
    "system.md",
    "v05-nodes.md",
    "v05-e2e-system.md",
    "chains.md",
)

KNOWN_SECTION_HEADINGS = {
    "Область",
    "Состояние и вход",
    "Что проверяем",
    "RB",
    "Отбор реплики",
    "Границы зачёта",
    "Диагностика по журналу",
    "Условия версии",
    "LLM-judge",
    "Цель",
    "Задание",
}

PURPOSE_MAP = {
    "Основная оценка текста узла": "primary_node",
    "Обязательный текст сквозной проверки": "e2e_final",
    "Диагностическая оценка · отдельный результат": "diagnostic",
    "Свидетельство смысла · без отдельной доли": "meaning_evidence",
    "Текст указанного такта цепочки": "chain_turn",
    "Только 0.4.1 · в 0.5 без вызова судьи": "historical_041_only",
    "Проверка перечня при отказе · вне основной доли отчётов": "diagnostic",
}

ALL_RB_METRICS = (
    "orch-not-in-scope",
    "orch-clarify-A",
    "orch-clarify-B",
    "orch-clarify-C",
    "orch-agent-choice",
    "orch-no-delegation",
    "local-no-template",
    "local-wrong-addressee",
    "local-handle-choice",
    "local-handle-args",
    "insp-fields",
    "insp-clarify",
    "insp-checklist",
    "cur-conflict",
    "cur-deny",
    "cur-fields",
    "e2e-expected-state",
)

DIAGNOSTIC_RB_SET = {"insp-checklist", "cur-deny", "cur-fields"}
DIAGNOSTIC_JUDGE_SET = {"judge-readability", "judge-orch-refusal", "judge-cur-summary", "judge-cur-deny"}


def repo_root():
    env_root = os.environ.get("STACKHAND_REPO_ROOT")
    if env_root:
        return os.path.abspath(env_root)
    return os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))


def _map_area(area_text):
    a = area_text.strip()
    if a == "Программа-минимум.":
        return "minimum", None
    if a == "1С и СУБД.":
        return "1c-db", None
    if "Системная проверка" in a:
        return "system", None
    if a == "Отдельный отчёт по цепочке.":
        return "minimum", None
    if "GPU" in a:
        return (
            "minimum",
            "GPU history excluded from 0.5 shares pending GPU metrics decision (§5.4/§7.5); one-shot GPU snapshot does not substitute for 24h history",
        )
    if "Расширение 2" in a:
        return (
            "minimum",
            "Hypervisor pve-01 belongs to extension-2 (hypervisors); excluded from both minimum and 1c-db portions and denominators",
        )
    if "Снят" in a:
        return (
            "system",
            "Retired in 0.5: pre-chat SSH verification replaces inspector/clarify/04 and insp-refusal",
        )
    return "minimum", None


def _parse_judge_blocks(vb_text):
    """Parse all LLM-judge blocks in a variant markdown block in exact document order."""
    # Find lines of form: **rubric_name** · purpose
    matches = list(re.finditer(r"(?m)^\*\*([a-zA-Z0-9_-]+)\*\*\s*·\s*(.+)$", vb_text))
    blocks = []
    for idx, m in enumerate(matches):
        rubric = m.group(1).strip()
        purpose_raw = m.group(2).strip()
        if rubric in KNOWN_SECTION_HEADINGS:
            continue
        start = m.end()
        end = matches[idx + 1].start() if idx + 1 < len(matches) else len(vb_text)
        body = vb_text[start:end].strip()

        m_goal = re.search(r"\*\*Цель\*\*\s*—\s*(.+)", body)
        m_assign = re.search(r"\*\*Задание\*\*\s*—\s*(.+)", body)
        goal = m_goal.group(1).strip() if m_goal else ""
        assignment = m_assign.group(1).strip() if m_assign else ""
        criteria = {}
        for cm in re.finditer(r"(?m)^(\d+)\.\s+(.+)$", body):
            criteria[cm.group(1)] = cm.group(2).strip()

        purpose = PURPOSE_MAP.get(purpose_raw, "diagnostic" if "Диагностическая" in purpose_raw else "primary_node")
        blocks.append(
            {
                "index": len(blocks) + 1,
                "rubric": rubric,
                "purpose_raw": purpose_raw,
                "purpose": purpose,
                "goal": goal,
                "assignment": assignment,
                "criteria": criteria,
            }
        )
    return blocks


def _extract_field(vb_text, field_name):
    m = re.search(r"\*\*%s\*\*\s*—\s*(.+)" % re.escape(field_name), vb_text)
    return m.group(1).strip() if m else ""


def _extract_rb_metrics(rb_text):
    found = []
    for metric in ALL_RB_METRICS:
        if re.search(r"(?<![a-zA-Z0-9-])%s(?![a-zA-Z0-9-])" % re.escape(metric), rb_text):
            found.append(metric)
    return found


def load_catalog():
    """Return dict ``path -> catalog_entry`` for all 189 entries across all 11 chapters."""
    eval_dir = os.path.join(repo_root(), "docs", "evaluation")
    entries = {}
    for ch in CHAPTERS:
        ch_path = os.path.join(eval_dir, ch)
        text = open(ch_path, encoding="utf-8").read()
        for blk in re.split(r"(?m)^## ", text)[1:]:
            lines = blk.splitlines()
            title = lines[0].strip()
            m_path = re.search(r"(?m)^`([^`]+)`\s*·\s*(.+)$", blk)
            if not m_path:
                continue
            path = m_path.group(1).strip()
            meta_line = m_path.group(2).strip()
            # Extract scenario codes from meta_line (before `[`)
            prefix_codes = meta_line.split("[")[0]
            cat_codes = re.findall(r"\b(?:MR-\d+[a-z]?|IN-\d+[a-z]?|X-[A-Z]+|SYS)\b", prefix_codes)

            variants = {}
            variant_order = []
            for vb in re.split(r"(?m)^### Вариант ", blk)[1:]:
                hdr = vb.splitlines()[0].strip()
                parts = [p.strip() for p in hdr.split("·")]
                vkey = parts[0]
                vkind = parts[1] if len(parts) > 1 else "node-isolate"
                area = _extract_field(vb, "Область")
                portion, exclude_reason = _map_area(area)
                if path == "chain/03":
                    portion = "system"
                state_input = _extract_field(vb, "Состояние и вход")
                what_check = _extract_field(vb, "Что проверяем")
                rb_text = _extract_field(vb, "RB")
                selection_text = _extract_field(vb, "Отбор реплики")
                boundaries = _extract_field(vb, "Границы зачёта")
                journal_diag_text = _extract_field(vb, "Диагностика по журналу")
                version_cond = _extract_field(vb, "Условия версии")
                judge_blocks = _parse_judge_blocks(vb)

                rb_metrics = _extract_rb_metrics(rb_text)
                diag_journal_metrics = _extract_rb_metrics(journal_diag_text)

                variants[vkey] = {
                    "key": vkey,
                    "target_kind": vkind,
                    "area": area,
                    "portion": portion,
                    "exclude_reason": exclude_reason,
                    "state_and_input": state_input,
                    "what_we_check": what_check,
                    "rb_text": rb_text,
                    "selection_text": selection_text,
                    "boundaries": boundaries,
                    "journal_diag_text": journal_diag_text,
                    "version_conditions": version_cond,
                    "rb_metrics": rb_metrics,
                    "journal_diag_metrics": diag_journal_metrics,
                    "judge_blocks": judge_blocks,
                }
                variant_order.append(vkey)

            entries[path] = {
                "path": path,
                "title": title,
                "chapter": ch,
                "catalog_codes": cat_codes,
                "variant_order": variant_order,
                "variants": variants,
            }
    return entries


def load_e02_examples():
    """Return dict ``case_id -> case`` from docs/sources/attachments/E/stackhand-E02-contract-examples.json."""
    p = os.path.join(repo_root(), "docs", "sources", "attachments", "E", "stackhand-E02-contract-examples.json")
    data = json.loads(open(p, encoding="utf-8").read())
    return {c["id"]: c for c in data["cases"]}
