# -*- coding: utf-8 -*-
"""Новые сквозные и системные тесты набора 0.5 (9 листов, 13 вариантов):
память (stale-backup, wrong-role, readd), пара отказа e2e (min-eventlog),
и системные границы (access-lost, install-failure clean/residual, insufficient-rights,
delete/unreachable, model-budget/cap 4 варианта)."""
from common import test_v05
from v05_catalog import load_catalog

V05_E2E_SYSTEM_PATHS = (
    "main/e2e/memory/stale-backup",
    "main/e2e/memory/wrong-role",
    "main/e2e/not-in-scope-orch/min-eventlog",
    "system/add/access-lost",
    "system/add/install-failure",
    "system/add/insufficient-rights",
    "system/delete/unreachable",
    "system/memory/readd",
    "system/model-budget/cap",
)

DESIGN_SECTION_BY_PATH = {
    "main/e2e/memory/stale-backup": "§6.6",
    "main/e2e/memory/wrong-role": "§6.6",
    "main/e2e/not-in-scope-orch/min-eventlog": "§7.1",
    "system/add/access-lost": "§7.5",
    "system/add/install-failure": "§7.5",
    "system/add/insufficient-rights": "§2.1–2.2",
    "system/delete/unreachable": "§2.2",
    "system/memory/readd": "§6.6",
    "system/model-budget/cap": "§2.2, §7.5",
}


def build():
    cat = load_catalog()
    for path in V05_E2E_SYSTEM_PATHS:
        entry = cat[path]
        dsec = DESIGN_SECTION_BY_PATH[path]
        kind = "system" if path.startswith("system/") else "e2e"
        codes = ("SYS",) if kind == "system" else ()
        variants = []
        scen_lines = []
        in_lines = []
        exp_lines = []
        for vkey in entry["variant_order"]:
            v = entry["variants"][vkey]
            portion = "system" if kind == "system" else "minimum"
            variants.append({
                "key": vkey,
                "design_section": dsec,
                "preliminary_portion": portion,
                "portion": portion,
                "included": True,
                "reason": "Дополнение набора 0.5 (%s): %s" % (dsec, v["what_we_check"]),
            })
            label = "Вариант %s" % vkey if len(entry["variant_order"]) > 1 else "Основной вариант"
            scen_lines.append("- **%s**: %s" % (label, v["what_we_check"]))
            in_lines.append("- **%s**: %s" % (label, v["state_and_input"]))
            exp_lines.append("- **%s**: %s %s" % (label, v["rb_text"], v["boundaries"]))

        sections = [
            ("Сценарий", "\n".join(scen_lines)),
            ("Вход", "\n".join(in_lines)),
            ("Ожидаемое поведение", "\n".join(exp_lines)),
            ("Эталон", "См. исполняемые эталоны в `config.yaml` и `fixtures/`."),
            ("Основания", "Набор 0.5 (%s), каталог `docs/evaluation/v05-e2e-system.md`." % dsec),
        ]
        test_v05(
            path,
            entry["title"],
            sections,
            kind=kind,
            role=None,
            codes=codes,
            step=None,
            variants=variants,
        )


if __name__ == "__main__":
    build()
