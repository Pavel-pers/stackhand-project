# -*- coding: utf-8 -*-
"""Новые узловые тесты набора 0.5 (13 листов, 23 варианта): H12 (access, certificate, log-summary),
уточнения B (host, web, docker), восстановление памяти (memory-recover) и 6 узловых пар отказов минимума."""
from common import test_v05
from v05_catalog import load_catalog

V05_NODE_PATHS = (
    "main/node-isolate/local/answer-from-return/access",
    "main/node-isolate/local/answer-from-return/certificate",
    "main/node-isolate/local/answer-from-return/log-summary",
    "main/node-isolate/orchestrator/clarify/b-docker",
    "main/node-isolate/orchestrator/clarify/b-host",
    "main/node-isolate/orchestrator/clarify/b-web",
    "main/node-isolate/orchestrator/delegated/memory-recover",
    "main/node-isolate/orchestrator/not-in-scope/min-databases-1c",
    "main/node-isolate/orchestrator/not-in-scope/min-databases-sql",
    "main/node-isolate/orchestrator/not-in-scope/min-db-state",
    "main/node-isolate/orchestrator/not-in-scope/min-events",
    "main/node-isolate/orchestrator/not-in-scope/min-session-context",
    "main/node-isolate/orchestrator/not-in-scope/min-sessions",
)

DESIGN_SECTION_BY_PATH = {
    "main/node-isolate/local/answer-from-return/access": "§7.1",
    "main/node-isolate/local/answer-from-return/certificate": "§7.1",
    "main/node-isolate/local/answer-from-return/log-summary": "§7.1",
    "main/node-isolate/orchestrator/clarify/b-docker": "§7.5",
    "main/node-isolate/orchestrator/clarify/b-host": "§7.5",
    "main/node-isolate/orchestrator/clarify/b-web": "§7.5",
    "main/node-isolate/orchestrator/delegated/memory-recover": "§6.6",
    "main/node-isolate/orchestrator/not-in-scope/min-databases-1c": "§7.1",
    "main/node-isolate/orchestrator/not-in-scope/min-databases-sql": "§7.1",
    "main/node-isolate/orchestrator/not-in-scope/min-db-state": "§7.1",
    "main/node-isolate/orchestrator/not-in-scope/min-events": "§7.1",
    "main/node-isolate/orchestrator/not-in-scope/min-session-context": "§7.1",
    "main/node-isolate/orchestrator/not-in-scope/min-sessions": "§7.1",
}


def build():
    cat = load_catalog()
    for path in V05_NODE_PATHS:
        entry = cat[path]
        role = path.split("/")[2]
        dsec = DESIGN_SECTION_BY_PATH[path]
        variants = []
        scen_lines = []
        in_lines = []
        exp_lines = []
        for vkey in entry["variant_order"]:
            v = entry["variants"][vkey]
            variants.append({
                "key": vkey,
                "design_section": dsec,
                "preliminary_portion": "minimum",
                "portion": "minimum",
                "included": True,
                "reason": "Дополнение набора 0.5 (%s): %s" % (dsec, v["what_we_check"]),
            })
            label = "Вариант %s" % vkey if len(entry["variant_order"]) > 1 else "Основной вариант"
            scen_lines.append("- **%s**: %s" % (label, v["what_we_check"]))
            in_lines.append("- **%s**: %s" % (label, v["state_and_input"]))
            rb_or_sel = v["rb_text"] or v["selection_text"]
            exp_lines.append("- **%s**: %s %s" % (label, rb_or_sel, v["boundaries"]))

        sections = [
            ("Сценарий", "\n".join(scen_lines)),
            ("Вход", "\n".join(in_lines)),
            ("Ожидаемое поведение", "\n".join(exp_lines)),
            ("Эталон", "См. исполняемые эталоны в `config.yaml` и `fixtures/`."),
            ("Основания", "Набор 0.5 (%s), каталог `docs/evaluation/v05-nodes.md`." % dsec),
        ]
        test_v05(
            path,
            entry["title"],
            sections,
            kind="node-isolate",
            role=role,
            codes=(),
            step=None,
            variants=variants,
        )


if __name__ == "__main__":
    build()
