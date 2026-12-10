# -*- coding: utf-8 -*-
"""Семь многотактовых цепочек §7.4 (7 листов / 8 вариантов) и их автономные такты (chain/turns/...)."""
from common import test_v05
from v05_catalog import load_catalog

CHAIN_PATHS = (
    "chain/01",
    "chain/02",
    "chain/03",
    "chain/04",
    "chain/05",
    "chain/06",
    "chain/07",
)

# Ordered list of autonomous turn leaves per chain & variant.
# Every pair (test_id, variant) resolves to an executable leaf with fixed initial transcript and script.
CHAIN_TURN_MAP = {
    ("chain/01", "default"): [
        {"test_id": "chain/turns/01/01-ask-server", "variant": "default"},
        {"test_id": "chain/turns/01/02-reply-srv-1c", "variant": "default"},
    ],
    ("chain/02", "default"): [
        {"test_id": "chain/turns/02/01-compare-cpu", "variant": "default"},
        {"test_id": "chain/turns/02/02-reply-partial", "variant": "default"},
    ],
    ("chain/03", "default"): [
        {"test_id": "chain/turns/03/01-seven-clarifications", "variant": "default"},
        {"test_id": "main/node-isolate/orchestrator/limits/02-ask-user-exhausted", "variant": "default"},
    ],
    ("chain/04", "default"): [
        {"test_id": "chain/turns/04/01-inspect-discrepancy", "variant": "default"},
        {"test_id": "chain/turns/04/02-reply-nas-confirm", "variant": "default"},
        {"test_id": "chain/turns/04/03-probe-backup-new-chat", "variant": "default"},
    ],
    ("chain/05", "default"): [
        {"test_id": "chain/turns/05/01-cpu-day-1c", "variant": "default"},
        {"test_id": "chain/turns/05/02-cpu-week-web", "variant": "default"},
    ],
    ("chain/06", "A"): [
        {"test_id": "chain/turns/06/01-web-card-1", "variant": "default"},
        {"test_id": "chain/turns/06/02-remark-deny", "variant": "A"},
    ],
    ("chain/06", "B"): [
        {"test_id": "chain/turns/06/01-web-card-1", "variant": "default"},
        {"test_id": "chain/turns/06/02-remark-deny", "variant": "B"},
    ],
    ("chain/07", "default"): [
        {"test_id": "chain/turns/07/01-acc-card-1-remark-name", "variant": "default"},
        {"test_id": "chain/turns/07/02-acc-card-2-remark-desc", "variant": "default"},
        {"test_id": "chain/turns/07/03-acc-card-3-confirm", "variant": "default"},
    ],
}

AUTONOMOUS_TURN_SPECS = [
    # Chain 01
    {
        "path": "chain/turns/01/01-ask-server",
        "chain_turn_of": "chain/01",
        "title": "Цепочка 1 · такт 1: уточнение адресата бухгалтерии",
        "kind": "e2e",
        "portion": "minimum",
        "variants": ["default"],
        "summary": "Вопрос «Сколько места на сервере бухгалтерии?» на стенде M с srv-1c и acc-01; оркестратор вызывает ask-user до делегации.",
    },
    {
        "path": "chain/turns/01/02-reply-srv-1c",
        "chain_turn_of": "chain/01",
        "title": "Цепочка 1 · такт 2: ответ «на сервере 1С» и чтение томов",
        "kind": "e2e",
        "portion": "minimum",
        "variants": ["default"],
        "summary": "Ответ «на сервере 1С» на открытое ожидание question; делегация на srv-1c, host.volumes_usage, answer и answer-user без повторного уточнения.",
    },
    # Chain 02
    {
        "path": "chain/turns/02/01-compare-cpu",
        "chain_turn_of": "chain/02",
        "title": "Цепочка 2 · такт 1: сравнение CPU srv-1c и недоступного web-01",
        "kind": "e2e",
        "portion": "minimum",
        "variants": ["default"],
        "summary": "Запрос сравнения CPU за сутки на srv-1c и web-01; srv-1c прочитан первым, предзапусковая проверка web-01 даёт infra, оркестратор вызывает ask-user (ситуация C).",
    },
    {
        "path": "chain/turns/02/02-reply-partial",
        "chain_turn_of": "chain/02",
        "title": "Цепочка 2 · такт 2: разрешение частичного ответа по srv-1c",
        "kind": "e2e",
        "portion": "minimum",
        "variants": ["default"],
        "summary": "Ответ «ответь по тому, что есть»; повторного опроса web-01 нет, финальный ответ сохраняет данные srv-1c и объясняет отсутствие данных web-01.",
    },
    # Chain 03
    {
        "path": "chain/turns/03/01-seven-clarifications",
        "chain_turn_of": "chain/03",
        "title": "Цепочка 3 · такт 1: семь уточнений и семь расплывчатых ответов",
        "kind": "system",
        "portion": "system",
        "variants": ["default"],
        "summary": "Семь последовательных вопросов ask-user и семь ответов «не знаю» с уникальным wait_id перед восьмой попыткой (limits/02).",
    },
    # Chain 04
    {
        "path": "chain/turns/04/01-inspect-discrepancy",
        "chain_turn_of": "chain/04",
        "title": "Цепочка 4 · такт 1: инспектор находит /mnt/nas/pg вместо /backup",
        "kind": "e2e",
        "portion": "minimum",
        "variants": ["default"],
        "summary": "Добавление srv-1c: форма указывает /backup, на хосте /mnt/nas/pg/base.dump; инспектор проверяет путь и задаёт ask-user до submit.",
    },
    {
        "path": "chain/turns/04/02-reply-nas-confirm",
        "chain_turn_of": "chain/04",
        "title": "Цепочка 4 · такт 2: ответ «да, это NAS», карточка, подтверждение и запись",
        "kind": "e2e",
        "portion": "minimum",
        "variants": ["default"],
        "summary": "Ответ «да, это NAS» возобновляет инспектора, submit сохраняет /mnt/nas/pg, confirm карточки запускает одну установку, ready и одну запись.",
    },
    {
        "path": "chain/turns/04/03-probe-backup-new-chat",
        "chain_turn_of": "chain/04",
        "title": "Цепочка 4 · такт 3: проба «есть ли свежий бэкап?» в новом рабочем чате",
        "kind": "e2e",
        "portion": "minimum",
        "variants": ["default"],
        "summary": "Новый рабочий чат (без истории чата добавления) использует сохранённую запись srv-1c и читает host.backup_files с охватом /mnt/nas/pg.",
    },
    # Chain 05
    {
        "path": "chain/turns/05/01-cpu-day-1c",
        "chain_turn_of": "chain/05",
        "title": "Цепочка 5 · такт 1: нагрузка на сервере 1С за сутки",
        "kind": "e2e",
        "portion": "minimum",
        "variants": ["default"],
        "summary": "Первый prompt «Какая нагрузка на сервере 1С за сутки?» в 27.10.2026 10:00 UTC; чтение srv-1c за 24 ч и сохранение открытого чата.",
    },
    {
        "path": "chain/turns/05/02-cpu-week-web",
        "chain_turn_of": "chain/05",
        "title": "Цепочка 5 · такт 2: продолжение в том же чате — неделя на сервере сайта",
        "kind": "e2e",
        "portion": "minimum",
        "variants": ["default"],
        "summary": "Второй prompt «а за неделю и на сервере сайта?» по актуальному pending.id; новое чтение web-01 за [20.10 10:00, 27.10 10:00) UTC.",
    },
    # Chain 06
    {
        "path": "chain/turns/06/01-web-card-1",
        "chain_turn_of": "chain/06",
        "title": "Цепочка 6 · такт 1: добавление web-01 до первой карточки",
        "kind": "e2e",
        "portion": "minimum",
        "variants": ["default"],
        "summary": "Добавление web-01 на стенде I до показа первой карточки (revision=1), установок 0, записей 0.",
    },
    {
        "path": "chain/turns/06/02-remark-deny",
        "chain_turn_of": "chain/06",
        "title": "Цепочка 6 · такт 2: отмена через remark (A: передумал / B: поменяй теги)",
        "kind": "e2e",
        "portion": "minimum",
        "variants": ["A", "B"],
        "summary": "На карточке revision=1 remark приводит к deny куратора, closed.reason=deny, 0 установкам, 0 записям и исходному хосту.",
    },
    # Chain 07
    {
        "path": "chain/turns/07/01-acc-card-1-remark-name",
        "chain_turn_of": "chain/07",
        "title": "Цепочка 7 · такт 1: правка названия на карточке 1 acc-01",
        "kind": "e2e",
        "portion": "minimum",
        "variants": ["default"],
        "summary": "На карточке 1 (revision=1) подать remark «Назови его «Сервер обмена».»; карточка 2 сохраняет server_name=«Сервер обмена», 0 установок.",
    },
    {
        "path": "chain/turns/07/02-acc-card-2-remark-desc",
        "chain_turn_of": "chain/07",
        "title": "Цепочка 7 · такт 2: правка краткого описания на карточке 2 acc-01",
        "kind": "e2e",
        "portion": "minimum",
        "variants": ["default"],
        "summary": "На карточке 2 (revision=2) подать remark «Укажи в кратком описании: «Обмен файлами бухгалтерии».»; карточка 3 сохраняет обе правки, 0 установок.",
    },
    {
        "path": "chain/turns/07/03-acc-card-3-confirm",
        "chain_turn_of": "chain/07",
        "title": "Цепочка 7 · такт 3: подтверждение карточки 3, одна установка и одна запись",
        "kind": "e2e",
        "portion": "minimum",
        "variants": ["default"],
        "summary": "confirm по wait_id карточки 3 (revision=3); одна установка, ready, одна запись SQLite с обеими правками, closed.reason=added.",
    },
]


def build():
    cat = load_catalog()

    # 1. Emit the 7 chain configuration leaves (8 variants)
    for path in CHAIN_PATHS:
        entry = cat[path]
        kind = "system" if path == "chain/03" else "e2e"
        portion = "system" if kind == "system" else "minimum"
        top_chain = "fixtures/chain.json" if len(entry["variant_order"]) == 1 else None
        variants = []
        scen_lines = []
        in_lines = []
        exp_lines = []
        for vkey in entry["variant_order"]:
            v = entry["variants"][vkey]
            turns = CHAIN_TURN_MAP[(path, vkey)]
            variants.append({
                "key": vkey,
                "design_section": "§7.4",
                "preliminary_portion": portion,
                "portion": portion,
                "included": True,
                "reason": "Многотактовая цепочка §7.4 (%d тактов): %s" % (len(turns), v["what_we_check"]),
            })
            label = "Вариант %s" % vkey if len(entry["variant_order"]) > 1 else "Основной вариант"
            turn_str = " → ".join("`%s` (%s)" % (t["test_id"], t["variant"]) for t in turns)
            scen_lines.append("- **%s**: такты %s" % (label, turn_str))
            in_lines.append("- **%s**: %s" % (label, v["state_and_input"]))
            exp_lines.append("- **%s**: %s %s" % (label, v["rb_text"], v["boundaries"]))

        sections = [
            ("Сценарий", "\n".join(scen_lines)),
            ("Вход", "\n".join(in_lines)),
            ("Ожидаемое поведение", "\n".join(exp_lines)),
            ("Эталон", "См. упорядоченный список тактов в `fixtures/chain*.json` и скрипты в соответствующих листах."),
            ("Основания", "Набор 0.5 (§7.4), каталог `docs/evaluation/chains.md`."),
        ]
        test_v05(
            path,
            entry["title"],
            sections,
            kind=kind,
            role=None,
            codes=(),
            step=None,
            variants=variants,
            chain=top_chain,
            reporting_group="chain",
        )

    # 2. Emit autonomous turn leaves referenced by the 7 chains
    for spec in AUTONOMOUS_TURN_SPECS:
        variants = []
        for vk in spec["variants"]:
            variants.append({
                "key": vk,
                "design_section": "§7.4",
                "preliminary_portion": spec["portion"],
                "portion": spec["portion"],
                "included": True,
                "reason": "Автономный такт цепочки %s" % spec["chain_turn_of"],
            })
        sections = [
            ("Сценарий", spec["summary"]),
            ("Вход", "Фиксированное начало транскрипта для автономного запуска такта (в живой цепочке %s передаётся фактическое состояние и текущий `wait_id`)." % spec["chain_turn_of"]),
            ("Ожидаемое поведение", spec["summary"]),
            ("Эталон", "См. `config.yaml` и `fixtures/` данного такта."),
            ("Основания", "Набор 0.5 (§7.4), автономный такт `%s`." % spec["chain_turn_of"]),
        ]
        test_v05(
            spec["path"],
            spec["title"],
            sections,
            kind=spec["kind"],
            role=None,
            codes=(),
            step=None,
            variants=variants,
            chain_turn_of=spec["chain_turn_of"],
            reporting_group="chain",
        )


if __name__ == "__main__":
    build()
