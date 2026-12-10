# Исходные материалы

[Документация](../README.md) · [Планы реализации](../plans/README.md) · [Карта источников](../SOURCES.json)

Для реализации используйте [канон](../canon/README.md) и файлы из [планов](../plans/README.md). Здесь собраны материалы, по которым можно воспроизвести прежние проверки и установить происхождение документов.

| Каталог | Содержимое |
|---|---|
| [attachments](attachments/) | Прототипы, фикстуры и патчи. Патчи сохранены как материалы проверок. |
| [github/tests](github/tests/) | Снимок тестов на [dfce642](https://github.com/Pavel-pers/stackhand-project/tree/dfce642a24a194bd2b0660eec7950277f1cf0d28/tests). Текущее дерево находится в [tests](../../tests/). |
| [pages](pages/) | Исходные выгрузки фаз H, E и U. В них сохранены ссылки и форматирование исходных страниц. |

## Как читать реестр

Названия в первой колонке соответствуют источнику. Ссылка в колонке «В репозитории» ведёт к местной копии или к документу с обновлёнными путями. Если файл доступен только в пространстве Stackhand, откройте указанную страницу и найдите вложение по имени. Для внешних материалов может потребоваться доступ к пространству.

В `SOURCES.json` пути указаны относительно `docs/`. В `links` можно найти файл по адресу без фрагмента. Поля `sha256` и `size` у локальных файлов относятся к текущему тексту, а `source_sha256` и `source_size` сохраняют исходные значения при изменении файла. Идентификаторы страниц и их родителей относятся к пространству Stackhand.

[Пример задания](../sample.md) и [восемь макетов](../mockups/README.md) переданы отдельно.

<a id="files-common"></a>

## Общие материалы

| Имя в источнике | В репозитории | Страница источника |
|---|---|---|
| stackhand-decomposition.md | [plans/decomposition.md](../plans/decomposition.md) | [stackhand](https://chatgpt.com/space/page_6b171fc67e708191af9f721f706698da) |
| stackhand-refactor-v0.4.zip | Только в пространстве | [stackhand](https://chatgpt.com/space/page_6b171fc67e708191af9f721f706698da) |
| stackhand-chat-v0.4.zip | Только в пространстве | [stackhand](https://chatgpt.com/space/page_6b171fc67e708191af9f721f706698da) |

<a id="files-a"></a>

<a id="evidence-a"></a>

## A · Агенты и оркестрация

Исходные материалы и протоколы проверок — [A · Агенты и оркестрация](https://chatgpt.com/space/page_070f9446845c8191b330dd718724eb3e) · [Рабочие материалы группы A · решения и проверки](https://chatgpt.com/space/page_631762ead350819187063de353c1eab5).

| Имя в источнике | В репозитории | Страница источника |
|---|---|---|
| a02_context_fixture.py | [sources/attachments/A/a02_context_fixture.py](attachments/A/a02_context_fixture.py) | [Рабочие материалы группы A · решения и проверки](https://chatgpt.com/space/page_631762ead350819187063de353c1eab5) |
| stackhand-a-interfaces.patch | [sources/attachments/A/stackhand-a-interfaces.patch](attachments/A/stackhand-a-interfaces.patch) | [Рабочие материалы группы A · решения и проверки](https://chatgpt.com/space/page_631762ead350819187063de353c1eab5) |

<a id="files-h"></a>

<a id="evidence-h"></a>

## H · Ручки и тулкиты

Исходные материалы и протоколы проверок — [H · Ручки и тулкиты](https://chatgpt.com/space/page_22550e105d6081918196b7f77cf2e7d4) · [Рабочие материалы группы H](https://chatgpt.com/space/page_680ddb85205881918c2b0fc80dbfdaed).

| Имя в источнике | В репозитории | Страница источника |
|---|---|---|
| Stackhand-H-plan.zip | Только в пространстве | [План реализации группы H](https://chatgpt.com/space/page_c9ef54ad0fc48191b86226a32213493b) |
| H-P1.md | [plans/H/H-P1.md](../plans/H/H-P1.md) | [План реализации группы H](https://chatgpt.com/space/page_c9ef54ad0fc48191b86226a32213493b) |
| H-P2.md | [plans/H/H-P2.md](../plans/H/H-P2.md) | [План реализации группы H](https://chatgpt.com/space/page_c9ef54ad0fc48191b86226a32213493b) |
| H-P3.md | [plans/H/H-P3.md](../plans/H/H-P3.md) | [План реализации группы H](https://chatgpt.com/space/page_c9ef54ad0fc48191b86226a32213493b) |
| H-P4.md | [plans/H/H-P4.md](../plans/H/H-P4.md) | [План реализации группы H](https://chatgpt.com/space/page_c9ef54ad0fc48191b86226a32213493b) |
| H-P5.md | [plans/H/H-P5.md](../plans/H/H-P5.md) | [План реализации группы H](https://chatgpt.com/space/page_c9ef54ad0fc48191b86226a32213493b) |
| H-P6.md | [plans/H/H-P6.md](../plans/H/H-P6.md) | [План реализации группы H](https://chatgpt.com/space/page_c9ef54ad0fc48191b86226a32213493b) |
| H-P7.md | [plans/H/H-P7.md](../plans/H/H-P7.md) | [План реализации группы H](https://chatgpt.com/space/page_c9ef54ad0fc48191b86226a32213493b) |
| stackhand-H05-probe-argv.json | [sources/attachments/H/stackhand-H05-probe-argv.json](attachments/H/stackhand-H05-probe-argv.json) | [Рабочие материалы группы H](https://chatgpt.com/space/page_680ddb85205881918c2b0fc80dbfdaed) |
| stackhand-H01-H04.patch | [sources/attachments/H/stackhand-H01-H04.patch](attachments/H/stackhand-H01-H04.patch) | [Рабочие материалы группы H](https://chatgpt.com/space/page_680ddb85205881918c2b0fc80dbfdaed) |
| stackhand-H-interfaces.zip | Только в пространстве | [Рабочие материалы группы H](https://chatgpt.com/space/page_680ddb85205881918c2b0fc80dbfdaed) |
| stackhand-H-A-bridge.zip | Только в пространстве | [Рабочие материалы группы H](https://chatgpt.com/space/page_680ddb85205881918c2b0fc80dbfdaed) |

<a id="files-i"></a>

<a id="evidence-i"></a>

## I · Инференс

Исходные материалы и протоколы проверок — [I · Инференс](https://chatgpt.com/space/page_805981f0a640819191c95eecd4e5995c).

| Имя в источнике | В репозитории | Страница источника |
|---|---|---|
| I-1-native.md | [plans/I/I-1-native.md](../plans/I/I-1-native.md) | [I · Инференс](https://chatgpt.com/space/page_805981f0a640819191c95eecd4e5995c) |
| I-2-context.md | [plans/I/I-2-context.md](../plans/I/I-2-context.md) | [I · Инференс](https://chatgpt.com/space/page_805981f0a640819191c95eecd4e5995c) |
| I-3-turn.md | [plans/I/I-3-turn.md](../plans/I/I-3-turn.md) | [I · Инференс](https://chatgpt.com/space/page_805981f0a640819191c95eecd4e5995c) |
| I-4-scripted.md | [plans/I/I-4-scripted.md](../plans/I/I-4-scripted.md) | [I · Инференс](https://chatgpt.com/space/page_805981f0a640819191c95eecd4e5995c) |
| I-5-stand.md | [plans/I/I-5-stand.md](../plans/I/I-5-stand.md) | [I · Инференс](https://chatgpt.com/space/page_805981f0a640819191c95eecd4e5995c) |
| I-6-baseline.md | [plans/I/I-6-baseline.md](../plans/I/I-6-baseline.md) | [I · Инференс](https://chatgpt.com/space/page_805981f0a640819191c95eecd4e5995c) |
| stackhand-group-i.patch | [sources/attachments/I/stackhand-group-i.patch](attachments/I/stackhand-group-i.patch) | [I · Инференс](https://chatgpt.com/space/page_805981f0a640819191c95eecd4e5995c) |
| stackhand-i-interfaces.zip | Только в пространстве | [I · Инференс](https://chatgpt.com/space/page_805981f0a640819191c95eecd4e5995c) |
| stackhand-i-native-check.zip | Только в пространстве | [I · Инференс](https://chatgpt.com/space/page_805981f0a640819191c95eecd4e5995c) |

<a id="files-u"></a>

<a id="evidence-u"></a>

## U · Интерфейс и наблюдаемость

Исходные материалы и протоколы проверок — [U · Интерфейс и наблюдаемость](https://chatgpt.com/space/page_30f0322ae7008191afe05bd462df46b9).

| Имя в источнике | В репозитории | Страница источника |
|---|---|---|
| Stackhand-U-Canon-Frontend-v1.zip | Только в пространстве | [U · Интерфейс и наблюдаемость](https://chatgpt.com/space/page_30f0322ae7008191afe05bd462df46b9) |
| Stackhand-U-Server-Read-Tests.zip | Только в пространстве | [U · Интерфейс и наблюдаемость](https://chatgpt.com/space/page_30f0322ae7008191afe05bd462df46b9) |
| u03-a12-public-adapter.zip | Только в пространстве | [U · Интерфейс и наблюдаемость](https://chatgpt.com/space/page_30f0322ae7008191afe05bd462df46b9) |
| stackhand-u-interfaces.zip | Только в пространстве | [U · Интерфейс и наблюдаемость](https://chatgpt.com/space/page_30f0322ae7008191afe05bd462df46b9) |
| u01_a02_projections.py | [sources/attachments/U/u01_a02_projections.py](attachments/U/u01_a02_projections.py) | [U · Интерфейс и наблюдаемость](https://chatgpt.com/space/page_30f0322ae7008191afe05bd462df46b9) |
| u03-session-contract.zip | Только в пространстве | [U · Интерфейс и наблюдаемость](https://chatgpt.com/space/page_30f0322ae7008191afe05bd462df46b9) |
| replay_fixture.py | [sources/attachments/U/replay_fixture.py](attachments/U/replay_fixture.py) | [U · Интерфейс и наблюдаемость](https://chatgpt.com/space/page_30f0322ae7008191afe05bd462df46b9) |
| replay_fixture.jsonl | [sources/attachments/U/replay_fixture.jsonl](attachments/U/replay_fixture.jsonl) | [U · Интерфейс и наблюдаемость](https://chatgpt.com/space/page_30f0322ae7008191afe05bd462df46b9) |
| Stackhand-U-plan.zip | Только в пространстве | [План реализации группы U](https://chatgpt.com/space/page_72d3f075f3d08191be87f8e3bc976e1a) |
| U-P1.md | [plans/U/U-P1.md](../plans/U/U-P1.md) | [План реализации группы U](https://chatgpt.com/space/page_72d3f075f3d08191be87f8e3bc976e1a) |
| U-P2.md | [plans/U/U-P2.md](../plans/U/U-P2.md) | [План реализации группы U](https://chatgpt.com/space/page_72d3f075f3d08191be87f8e3bc976e1a) |
| U-P3.md | [plans/U/U-P3.md](../plans/U/U-P3.md) | [План реализации группы U](https://chatgpt.com/space/page_72d3f075f3d08191be87f8e3bc976e1a) |
| U-P4.md | [plans/U/U-P4.md](../plans/U/U-P4.md) | [План реализации группы U](https://chatgpt.com/space/page_72d3f075f3d08191be87f8e3bc976e1a) |
| U-P5.md | [plans/U/U-P5.md](../plans/U/U-P5.md) | [План реализации группы U](https://chatgpt.com/space/page_72d3f075f3d08191be87f8e3bc976e1a) |
| U-P6.md | [plans/U/U-P6.md](../plans/U/U-P6.md) | [План реализации группы U](https://chatgpt.com/space/page_72d3f075f3d08191be87f8e3bc976e1a) |
| U-P7.md | [plans/U/U-P7.md](../plans/U/U-P7.md) | [План реализации группы U](https://chatgpt.com/space/page_72d3f075f3d08191be87f8e3bc976e1a) |

<a id="files-e"></a>

<a id="evidence-e"></a>

## E · Оценка и песочницы

Исходные материалы и протоколы проверок — [E · Eval и песочницы](https://chatgpt.com/space/page_57ad47c7ca5481918e7b87bb909ce14b) · [Рабочие материалы и решения группы E](https://chatgpt.com/space/page_6d1a5c814e148191b2f7546ab0ed3fef).

| Имя в источнике | В репозитории | Страница источника |
|---|---|---|
| scoring.md | [sources/attachments/E/scoring.md](attachments/E/scoring.md) | [E · Eval и песочницы](https://chatgpt.com/space/page_57ad47c7ca5481918e7b87bb909ce14b) |
| sandbox.md | [sources/attachments/E/sandbox.md](attachments/E/sandbox.md) | [E · Eval и песочницы](https://chatgpt.com/space/page_57ad47c7ca5481918e7b87bb909ce14b) |
| eval-catalog.md | [evaluation/eval-catalog.md](../evaluation/eval-catalog.md) | [eval-catalog.md](https://chatgpt.com/space/page_3f8c0c788bb081919ad36a9f6016c46d) |
| Stackhand-E-plan.zip | Только в пространстве | [План реализации группы E](https://chatgpt.com/space/page_3631c485fe348191851b6d96f98ab053) |
| E-F01.md | [plans/E/E-F01.md](../plans/E/E-F01.md) | [План реализации группы E](https://chatgpt.com/space/page_3631c485fe348191851b6d96f98ab053) |
| E-F02.md | [plans/E/E-F02.md](../plans/E/E-F02.md) | [План реализации группы E](https://chatgpt.com/space/page_3631c485fe348191851b6d96f98ab053) |
| E-F03.md | [plans/E/E-F03.md](../plans/E/E-F03.md) | [План реализации группы E](https://chatgpt.com/space/page_3631c485fe348191851b6d96f98ab053) |
| E-F04.md | [plans/E/E-F04.md](../plans/E/E-F04.md) | [План реализации группы E](https://chatgpt.com/space/page_3631c485fe348191851b6d96f98ab053) |
| E-F05.md | [plans/E/E-F05.md](../plans/E/E-F05.md) | [План реализации группы E](https://chatgpt.com/space/page_3631c485fe348191851b6d96f98ab053) |
| E-F06.md | [plans/E/E-F06.md](../plans/E/E-F06.md) | [План реализации группы E](https://chatgpt.com/space/page_3631c485fe348191851b6d96f98ab053) |
| E-F07.md | [plans/E/E-F07.md](../plans/E/E-F07.md) | [План реализации группы E](https://chatgpt.com/space/page_3631c485fe348191851b6d96f98ab053) |
| Архивный поиск · Stackhand-E.html | Только в пространстве | [Рабочие материалы и решения группы E](https://chatgpt.com/space/page_6d1a5c814e148191b2f7546ab0ed3fef) |
| Архивная выгрузка · ZIP | Только в пространстве | [Рабочие материалы и решения группы E](https://chatgpt.com/space/page_6d1a5c814e148191b2f7546ab0ed3fef) |
| stackhand-E01-v0.4.1.zip | Только в пространстве | [Рабочие материалы и решения группы E](https://chatgpt.com/space/page_6d1a5c814e148191b2f7546ab0ed3fef) |
| stackhand-E02-contract-examples.json | [sources/attachments/E/stackhand-E02-contract-examples.json](attachments/E/stackhand-E02-contract-examples.json) | [Рабочие материалы и решения группы E](https://chatgpt.com/space/page_6d1a5c814e148191b2f7546ab0ed3fef) |
| E-H12-acceptance.zip | Только в пространстве | [Рабочие материалы и решения группы E](https://chatgpt.com/space/page_6d1a5c814e148191b2f7546ab0ed3fef) |
| E-U02-replay.zip | Только в пространстве | [Рабочие материалы и решения группы E](https://chatgpt.com/space/page_6d1a5c814e148191b2f7546ab0ed3fef) |
| E07-clean-image-kit.zip | Только в пространстве | [Рабочие материалы и решения группы E](https://chatgpt.com/space/page_6d1a5c814e148191b2f7546ab0ed3fef) |
