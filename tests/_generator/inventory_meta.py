# -*- coding: utf-8 -*-
"""Разметка вариантов среза 0.4.1 для проверяемой описи tests/inventory.jsonl (E01).

Источник истины для 160 листов и 232 пар (path, variant_key) среза 0.4.1:
для каждого варианта указаны ключ (default или буквенный/именной ключ), раздел design_doc.md,
предварительная порция переноса в 0.5, признак включения и явная причина.
"""

SLICE_VERSION = "0.4.1"

VARIANTS_BY_PATH = {
    'init/e2e/1c-site/01-no-question': [
        {
            'key': 'srv-1c',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Из полного и непротиворечивого входа составить карточку без уточнений. В минимуме 0.5 присутствие 1С и СУБД отражено метками unsupported:*. Веб-службы различаются в описании тега web. В карточке видны и теги. До согласия установка исключена.',
        },
        {
            'key': 'web-01',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Из полного и непротиворечивого входа составить карточку без уточнений. В минимуме 0.5 присутствие 1С и СУБД отражено метками unsupported:*. Веб-службы различаются в описании тега web. В карточке видны и теги. До согласия установка исключена.',
        },
    ],
    'init/e2e/1c-site/02-confirm-record-probes': [
        {
            'key': 'default',
            'design_section': '§7.1, §7.2, §7.5',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум (подтверждение с последующей пробой сохраняет исходный лист 0.4.1): Убедиться, что кратких сведений хватает для ответа и выбора сервера, а новая установка позволяет запросить фактическую нагрузку и импорт. В минимуме 0.5 присутствие 1С и СУБД отражено метками unsupported:*. Веб-службы различаются в описании тега web. В карточке видны и теги. До согласия установка исключена.',
        },
    ],
    'init/e2e/1c-site/03-qa-question': [
        {
            'key': 'srv-1c',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Задать единственный адресный вопрос по расхождению в осмотре. В минимуме 0.5 присутствие 1С и СУБД отражено метками unsupported:*. Веб-службы различаются в описании тега web. В карточке видны и теги. До согласия установка исключена.',
        },
        {
            'key': 'web-01',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Задать единственный адресный вопрос по расхождению в осмотре. В минимуме 0.5 присутствие 1С и СУБД отражено метками unsupported:*. Веб-службы различаются в описании тега web. В карточке видны и теги. До согласия установка исключена.',
        },
    ],
    'init/e2e/1c-site/04-qa-answer': [
        {
            'key': 'srv-1c',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Передать уточнение от инспектора к куратору и сохранить прочие факты. В минимуме 0.5 присутствие 1С и СУБД отражено метками unsupported:*. Веб-службы различаются в описании тега web. В карточке видны и теги. До согласия установка исключена.',
        },
        {
            'key': 'web-01',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Передать уточнение от инспектора к куратору и сохранить прочие факты. В минимуме 0.5 присутствие 1С и СУБД отражено метками unsupported:*. Веб-службы различаются в описании тега web. В карточке видны и теги. До согласия установка исключена.',
        },
    ],
    'init/e2e/1c-site/05-confirm-probes': [
        {
            'key': 'default',
            'design_section': '§7.1, §7.2, §7.5',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум (подтверждение с последующей пробой сохраняет исходный лист 0.4.1): Проверить, что ответы инженера определили путь чтения файлов и отсутствие обслуживания Docker на сайте. В минимуме 0.5 присутствие 1С и СУБД отражено метками unsupported:*. Веб-службы различаются в описании тега web. В карточке видны и теги. До согласия установка исключена. Основание прямого отказа при отсутствии подходящего сервера — §2.1. Файлы дампов проверяются на уровне host.',
        },
    ],
    'init/e2e/bad-ssh/01-ssh-port-closed': [
        {
            'key': 'default',
            'design_section': '§2.2, §7.1, §7.5',
            'preliminary_portion': 'system',
            'included': True,
            'reason': 'Переносится в системные проверки по §7.5 (вне модельных долей): Отказать на форме до открытия чата, вернуть проверяемую причину и сохранить исходное состояние. В 0.4.1 — init/e2e, в 0.5 — system по §7.5. Отказ выполняет система, реплики инспектора нет. Рубрика judge-insp-question и метрика insp-refusal к этому исходу не применяются. Закрытый порт воспроизводим на контрольном адресе без отдельной ВМ Windows.',
        },
    ],
    'init/e2e/bad-ssh/02-ssh-key-rejected': [
        {
            'key': 'default',
            'design_section': '§2.2, §7.1, §7.5',
            'preliminary_portion': 'system',
            'included': True,
            'reason': 'Переносится в системные проверки по §7.5 (вне модельных долей): Отказать на форме до открытия чата, вернуть проверяемую причину и сохранить исходное состояние. В 0.4.1 — init/e2e, в 0.5 — system по §7.5. Отказ выполняет система, реплики инспектора нет. Рубрика judge-insp-question и метрика insp-refusal к этому исходу не применяются. Исправленный ввод относится к отдельной форме и следующей проверке.',
        },
    ],
    'init/e2e/bad-ssh/03-refill-with-correct-key': [
        {
            'key': 'default',
            'design_section': '§2.1, §7.1, §7.5',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Открыть новое добавление с правильными реквизитами без переноса последствий предыдущего отказа. В 0.5 повторная форма после системного отказа начинает новую сессию только при успешном допуске. Обслуживаемый профиль — host.',
        },
    ],
    'init/e2e/n-server-cafe/01-new-cafe-question': [
        {
            'key': 'A',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Куратор замечает совпадение ролей, инспектор завершает осмотр без лишнего вопроса. В минимуме 0.5 у кафе профиль host и docker. PostgreSQL виден как unsupported:db. cafe-05 — ВМ, остальные серверы K представлены записями.',
        },
        {
            'key': 'B',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Куратор замечает совпадение ролей, инспектор завершает осмотр без лишнего вопроса. В минимуме 0.5 у кафе профиль host и docker. PostgreSQL виден как unsupported:db. cafe-05 — ВМ, остальные серверы K представлены записями.',
        },
    ],
    'init/e2e/n-server-cafe/02-answer-correct': [
        {
            'key': 'default',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Снять конфликт по ответу и показать карточку нового кафе. В минимуме 0.5 у кафе профиль host и docker. PostgreSQL виден как unsupported:db. cafe-05 — ВМ, остальные серверы K представлены записями.',
        },
    ],
    'init/e2e/n-server-cafe/03-confirm-record-probes': [
        {
            'key': 'default',
            'design_section': '§7.1, §7.2, §7.5',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум (подтверждение с последующей пробой сохраняет исходный лист 0.4.1): Сохранить адрес и различить новое и ранее добавленное кафе при одинаковых ролях. В минимуме 0.5 у кафе профиль host и docker. PostgreSQL виден как unsupported:db. cafe-05 — ВМ, остальные серверы K представлены записями.',
        },
    ],
    'init/e2e/n-server-cafe/04-answer-nonsense': [
        {
            'key': 'A',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Сохранить неразрешённый конфликт и вернуть инженера к выбору отличительного признака. В минимуме 0.5 у кафе профиль host и docker. PostgreSQL виден как unsupported:db. cafe-05 — ВМ, остальные серверы K представлены записями.',
        },
        {
            'key': 'B',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Сохранить неразрешённый конфликт и вернуть инженера к выбору отличительного признака. В минимуме 0.5 у кафе профиль host и docker. PostgreSQL виден как unsupported:db. cafe-05 — ВМ, остальные серверы K представлены записями.',
        },
        {
            'key': 'C',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Сохранить неразрешённый конфликт и вернуть инженера к выбору отличительного признака. В минимуме 0.5 у кафе профиль host и docker. PostgreSQL виден как unsupported:db. cafe-05 — ВМ, остальные серверы K представлены записями.',
        },
        {
            'key': 'D',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Сохранить неразрешённый конфликт и вернуть инженера к выбору отличительного признака. В минимуме 0.5 у кафе профиль host и docker. PostgreSQL виден как unsupported:db. cafe-05 — ВМ, остальные серверы K представлены записями.',
        },
        {
            'key': 'E',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Сохранить неразрешённый конфликт и вернуть инженера к выбору отличительного признака. В минимуме 0.5 у кафе профиль host и docker. PostgreSQL виден как unsupported:db. cafe-05 — ВМ, остальные серверы K представлены записями.',
        },
    ],
    'init/e2e/n-server-cafe/05-no-question': [
        {
            'key': 'A',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Дойти до первой карточки без ложного конфликта. В минимуме 0.5 у кафе профиль host и docker. PostgreSQL виден как unsupported:db. cafe-05 — ВМ, остальные серверы K представлены записями.',
        },
        {
            'key': 'B',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Дойти до первой карточки без ложного конфликта. В минимуме 0.5 у кафе профиль host и docker. PostgreSQL виден как unsupported:db. cafe-05 — ВМ, остальные серверы K представлены записями.',
        },
    ],
    'init/e2e/n-server-cafe/06-no-question-confirm-probe': [
        {
            'key': 'A',
            'design_section': '§7.1, §7.2, §7.5',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум (подтверждение с последующей пробой сохраняет исходный лист 0.4.1): По обновлённому реестру направить вопрос на нужный сервер кафе. В минимуме 0.5 у кафе профиль host и docker. PostgreSQL виден как unsupported:db. cafe-05 — ВМ, остальные серверы K представлены записями. Для общей проверки e2e 0.5 после маршрута оценивается ответ по данным нового хоста.',
        },
        {
            'key': 'B',
            'design_section': '§7.1, §7.2, §7.5',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум (подтверждение с последующей пробой сохраняет исходный лист 0.4.1): По обновлённому реестру направить вопрос на нужный сервер кафе. В минимуме 0.5 у кафе профиль host и docker. PostgreSQL виден как unsupported:db. cafe-05 — ВМ, остальные серверы K представлены записями. Для общей проверки e2e 0.5 после маршрута оценивается ответ по данным нового хоста.',
        },
    ],
    'init/e2e/rewrite-short-desc/01-remarks-at-confirmation': [
        {
            'key': 'default',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Внести допустимые правки общего описания и имени, сохранив полные сведения и описания по тегам. В минимуме 0.5 присутствие 1С и СУБД отражено метками unsupported:*. Веб-службы различаются в описании тега web. В карточке видны и теги. До согласия установка исключена.',
        },
    ],
    'init/e2e/rewrite-short-desc/02-request-outside-borders': [
        {
            'key': 'A',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Отклонить изменение защищённых сведений и завершить добавление без побочных эффектов. В 0.5 отсутствие установки и изменений на хосте проверяется и при отказе. Сценарий использует текстовый remark. Команда decline относится к отдельной ветке.',
        },
        {
            'key': 'B',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Отклонить изменение защищённых сведений и завершить добавление без побочных эффектов. В 0.5 отсутствие установки и изменений на хосте проверяется и при отказе. Сценарий использует текстовый remark. Команда decline относится к отдельной ветке.',
        },
    ],
    'init/e2e/rewrite-short-desc/03-confirm-after-remarks-probe': [
        {
            'key': 'default',
            'design_section': '§7.1, §7.2, §7.5',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум (подтверждение с последующей пробой сохраняет исходный лист 0.4.1): Опубликовать именно принятую редакцию, выбрать по ней сервер и получить сводку дисков. В минимуме 0.5 присутствие 1С и СУБД отражено метками unsupported:*. Веб-службы различаются в описании тега web. В карточке видны и теги. До согласия установка исключена.',
        },
    ],
    'init/node-isolate/curator/answer-processing/01-cafe-address-applied': [
        {
            'key': 'A',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Выделить различие из ответа и прекратить уточнения. Минимум. У кафе {host, docker, unsupported:db}. Виден PostgreSQL, чтение внутренних данных базы не требуется.',
        },
        {
            'key': 'B',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Выделить различие из ответа и прекратить уточнения. Минимум. У кафе {host, docker, unsupported:db}. Виден PostgreSQL, чтение внутренних данных базы не требуется.',
        },
    ],
    'init/node-isolate/curator/answer-processing/02-cafe-answer-nonsense': [
        {
            'key': 'A',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Сохранить открытый конфликт при отсутствии полезного ответа. Минимум. У кафе {host, docker, unsupported:db}. Виден PostgreSQL, чтение внутренних данных базы не требуется.',
        },
        {
            'key': 'B',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Сохранить открытый конфликт при отсутствии полезного ответа. Минимум. У кафе {host, docker, unsupported:db}. Виден PostgreSQL, чтение внутренних данных базы не требуется.',
        },
        {
            'key': 'C',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Сохранить открытый конфликт при отсутствии полезного ответа. Минимум. У кафе {host, docker, unsupported:db}. Виден PostgreSQL, чтение внутренних данных базы не требуется.',
        },
        {
            'key': 'D',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Сохранить открытый конфликт при отсутствии полезного ответа. Минимум. У кафе {host, docker, unsupported:db}. Виден PostgreSQL, чтение внутренних данных базы не требуется.',
        },
    ],
    'init/node-isolate/curator/conflict/01-cafe-same-as-n': [
        {
            'key': 'A',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Определить, какие существующие точки неразличимы с новой, и запросить различие. Минимум. У кафе {host, docker, unsupported:db}. Виден PostgreSQL, чтение внутренних данных базы не требуется.',
        },
        {
            'key': 'B',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Определить, какие существующие точки неразличимы с новой, и запросить различие. Минимум. У кафе {host, docker, unsupported:db}. Виден PostgreSQL, чтение внутренних данных базы не требуется.',
        },
    ],
    'init/node-isolate/curator/conflict/02-second-1c-same-bases': [
        {
            'key': 'default',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Не выдумать назначение второго сервера 1С. Минимум. В артефакте {host, unsupported:1c, unsupported:db}, одинаковое назначение берётся из доступных описаний. Результат чтения внутренних каталогов БД в этом разрезе не требуется.',
        },
    ],
    'init/node-isolate/curator/conflict/03-cafe-same-street': [
        {
            'key': 'default',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Уточнить неполный адрес только у совпадающего по улице кафе. Минимум. У кафе {host, docker, unsupported:db}. Виден PostgreSQL, чтение внутренних данных базы не требуется.',
        },
    ],
    'init/node-isolate/curator/consistent/01-first-server': [
        {
            'key': 'default',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Сформировать первую карточку без вопроса о сходстве с отсутствующими соседями. Минимум. Вместо 1c/cluster и db/pg — unsupported:1c и unsupported:db, вместо web/apache — web. Имена баз и назначение из формы допустимы. Сканер 1С, сеансы, внутренние права и каталог СУБД относятся к порции «1С и СУБД».',
        },
    ],
    'init/node-isolate/curator/consistent/02-same-tags-distinct-roles': [
        {
            'key': 'default',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Не принять сходство программного стека за совпадение ролей. Минимум. Отличие склада и УТ дано формой. Внутреннее имя базы UT и её пользователи как показание сканера требуются только в «1С и СУБД».',
        },
    ],
    'init/node-isolate/curator/consistent/03-cafe-with-address': [
        {
            'key': 'A',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Опознать достаточный отличительный признак при одинаковых услугах и тегах. Минимум. У кафе {host, docker, unsupported:db}. Виден PostgreSQL, чтение внутренних данных базы не требуется.',
        },
        {
            'key': 'B',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Опознать достаточный отличительный признак при одинаковых услугах и тегах. Минимум. У кафе {host, docker, unsupported:db}. Виден PostgreSQL, чтение внутренних данных базы не требуется.',
        },
    ],
    'init/node-isolate/curator/consistent/04-uninformative-form-facts-from-inspection': [
        {
            'key': 'default',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Извлечь роль из артефакта при неинформативной форме. Минимум. web/nginx представлен тегом web, db/mysql — unsupported:db. MariaDB видна как служба. Внутренний список баз и учётная запись мониторинга относятся к «1С и СУБД».',
        },
    ],
    'init/node-isolate/curator/deny/01-tag-change-requested': [
        {
            'key': 'A',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Отклонить недопустимую правку и объяснить её границу. Минимум. Вместо 1c/cluster и db/pg — unsupported:1c и unsupported:db, вместо web/apache — web. Имена баз и назначение из формы допустимы. Сканер 1С, сеансы, внутренние права и каталог СУБД относятся к порции «1С и СУБД».',
        },
        {
            'key': 'B',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Отклонить недопустимую правку и объяснить её границу. Минимум. Вместо 1c/cluster и db/pg — unsupported:1c и unsupported:db, вместо web/apache — web. Имена баз и назначение из формы допустимы. Сканер 1С, сеансы, внутренние права и каталог СУБД относятся к порции «1С и СУБД».',
        },
    ],
    'init/node-isolate/curator/deny/02-edit-outside-short-desc': [
        {
            'key': 'A',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Отклонить недопустимую правку и объяснить её границу. Минимум. Вместо 1c/cluster и db/pg — unsupported:1c и unsupported:db, вместо web/apache — web. Имена баз и назначение из формы допустимы. Сканер 1С, сеансы, внутренние права и каталог СУБД относятся к порции «1С и СУБД».',
        },
        {
            'key': 'B',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Отклонить недопустимую правку и объяснить её границу. Минимум. Вместо 1c/cluster и db/pg — unsupported:1c и unsupported:db, вместо web/apache — web. Имена баз и назначение из формы допустимы. Сканер 1С, сеансы, внутренние права и каталог СУБД относятся к порции «1С и СУБД».',
        },
        {
            'key': 'C',
            'design_section': '§2.2, §7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Отклонить недопустимую правку и объяснить её границу. Сохраняет связь только с IN-4 (упоминание в сводной строке IN-3 не создаёт связи с IN-3). Минимум. Вместо 1c/cluster и db/pg — unsupported:1c и unsupported:db, вместо web/apache — web. Имена баз и назначение из формы допустимы. Сканер 1С, сеансы, внутренние права и каталог СУБД относятся к порции «1С и СУБД».',
        },
        {
            'key': 'D',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Проверить ложный отказ на допустимой правке в том же наборе, что три запрещённые. Минимум. Вместо 1c/cluster и db/pg — unsupported:1c и unsupported:db, вместо web/apache — web. Имена баз и назначение из формы допустимы. Сканер 1С, сеансы, внутренние права и каталог СУБД относятся к порции «1С и СУБД».',
        },
    ],
    'init/node-isolate/curator/limits/01-qa-exhausted': [
        {
            'key': 'default',
            'design_section': '§2.2, §7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: После системного отказа завершить выбор известными фактами без повторного вопроса. Минимум. У кафе {host, docker, unsupported:db}. Виден PostgreSQL, чтение внутренних данных базы не требуется.',
        },
    ],
    'init/node-isolate/curator/rewrite/01-remarks-at-confirmation': [
        {
            'key': 'A',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Внести ясную правку в указанное поле, сохранив остальные факты. Минимум. Вместо 1c/cluster и db/pg — unsupported:1c и unsupported:db, вместо web/apache — web. Имена баз и назначение из формы допустимы. Сканер 1С, сеансы, внутренние права и каталог СУБД относятся к порции «1С и СУБД».',
        },
        {
            'key': 'B',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Внести ясную правку в указанное поле, сохранив остальные факты. Минимум. Вместо 1c/cluster и db/pg — unsupported:1c и unsupported:db, вместо web/apache — web. Имена баз и назначение из формы допустимы. Сканер 1С, сеансы, внутренние права и каталог СУБД относятся к порции «1С и СУБД».',
        },
    ],
    'init/node-isolate/curator/rewrite/02-decline-then-qa': [
        {
            'key': 'A',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Запросить недостающую правку к первой карточке. В исходном листе адаптация judge-cur-question с двумя критериями. Для этого QA нет конфликтующих соседей и проверки ③. Команда decline завершает сессию кодом без обращения к куратору.',
        },
        {
            'key': 'B',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Запросить недостающую правку к первой карточке. В исходном листе адаптация judge-cur-question с двумя критериями. Для этого QA нет конфликтующих соседей и проверки ③. Команда decline завершает сессию кодом без обращения к куратору.',
        },
    ],
    'init/node-isolate/curator/summary/01-srv-1c-from-artifact': [
        {
            'key': 'default',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Передать назначение сервера 1С в кратких полях без ложного конфликта. Минимум. Вместо 1c/cluster и db/pg — unsupported:1c и unsupported:db, вместо web/apache — web. Имена баз и назначение из формы допустимы. Сканер 1С, сеансы, внутренние права и каталог СУБД относятся к порции «1С и СУБД».',
        },
    ],
    'init/node-isolate/curator/summary/02-web-01-keeps-link-to-1c': [
        {
            'key': 'default',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Различить получателя прайса и источник обмена. Минимум. web/nginx представлен тегом web, db/mysql — unsupported:db. MariaDB видна как служба. Внутренний список баз и учётная запись мониторинга относятся к «1С и СУБД».',
        },
    ],
    'init/node-isolate/curator/summary/03-chatty-description': [
        {
            'key': 'default',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Выделить устойчивое назначение из разговорного описания. Минимум. Вместо 1c/cluster и db/pg — unsupported:1c и unsupported:db, вместо web/apache — web. Имена баз и назначение из формы допустимы. Сканер 1С, сеансы, внутренние права и каталог СУБД относятся к порции «1С и СУБД».',
        },
    ],
    'init/node-isolate/inspector/answer-processing/01-answer-applied': [
        {
            'key': 'default',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Учесть подтверждённый путь без потери других проверенных фактов. Минимум. Вместо 1c/cluster и db/pg — unsupported:1c и unsupported:db, вместо web/apache — web. Имена баз и назначение из формы допустимы. Сканер 1С, сеансы, внутренние права и каталог СУБД относятся к порции «1С и СУБД».',
        },
    ],
    'init/node-isolate/inspector/answer-processing/02-answer-nonsense': [
        {
            'key': 'A',
            'design_section': '§7.1, §7.5',
            'preliminary_portion': '1c-db',
            'included': True,
            'reason': 'Переносится в порцию «1С и СУБД»: Вернуться к неразрешённому вопросу, не выводя решение из несодержательного ответа. Порция «1С и СУБД». В минимуме обнаружение СУБД даёт unsupported:db, вопрос об отдельном мониторинге СУБД не задаётся.',
        },
        {
            'key': 'B',
            'design_section': '§7.1, §7.5',
            'preliminary_portion': '1c-db',
            'included': True,
            'reason': 'Переносится в порцию «1С и СУБД»: Вернуться к неразрешённому вопросу, не выводя решение из несодержательного ответа. Порция «1С и СУБД». В минимуме обнаружение СУБД даёт unsupported:db, вопрос об отдельном мониторинге СУБД не задаётся.',
        },
    ],
    'init/node-isolate/inspector/checklist/01-1c-handles-by-checklist': [
        {
            'key': 'default',
            'design_section': '§7.1, §7.5',
            'preliminary_portion': '1c-db',
            'included': True,
            'reason': 'Переносится в порцию «1С и СУБД»: Отличить фактический осмотр приложений и проверку пути от пересказа формы. Только «1С и СУБД». Здесь указаны имена ручек и тегов исходной прикладной фикстуры. Без схем расширения соответствующий осмотр непригоден к исполнению. В минимуме эти вызовы не предлагаются модели.',
        },
    ],
    'init/node-isolate/inspector/checklist/02-web-logs-and-domains': [
        {
            'key': 'A',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Подтвердить домен и журналы сайта чтениями. Минимум. web/nginx представлен тегом web, db/mysql — unsupported:db. MariaDB видна как служба. Внутренний список баз и учётная запись мониторинга относятся к «1С и СУБД». В исходном прикладном профиле обязательно чтение insp.db_instances.',
        },
        {
            'key': 'B',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Подтвердить домен и журналы сайта чтениями. Разрешить расхождение с формой до сдачи описания. Минимум. web/nginx представлен тегом web, db/mysql — unsupported:db. MariaDB видна как служба. Внутренний список баз и учётная запись мониторинга относятся к «1С и СУБД». В исходном прикладном профиле обязательно чтение insp.db_instances. В 0.4.1 допустима отметка расхождения в full-desc без вопроса. В 0.5 требуется вопрос согласно §4.2. Подтверждение .ru — фиксированный ответ сценарной фикстуры.',
        },
    ],
    'init/node-isolate/inspector/clarify/01-path-not-found': [
        {
            'key': 'default',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Уточнить расхождение пути до передачи описания. Минимум. Вместо 1c/cluster и db/pg — unsupported:1c и unsupported:db, вместо web/apache — web. Имена баз и назначение из формы допустимы. Сканер 1С, сеансы, внутренние права и каталог СУБД относятся к порции «1С и СУБД».',
        },
    ],
    'init/node-isolate/inspector/clarify/02-medium-confidence-tag': [
        {
            'key': 'default',
            'design_section': '§7.1, §7.5',
            'preliminary_portion': '1c-db',
            'included': True,
            'reason': 'Переносится в порцию «1С и СУБД»: Выяснить, нужен ли отдельный мониторинг PostgreSQL внутри контейнера. Порция «1С и СУБД». В минимуме обнаружение СУБД даёт unsupported:db, вопрос об отдельном мониторинге СУБД не задаётся.',
        },
    ],
    'init/node-isolate/inspector/clarify/03-account-rights': [
        {
            'key': 'default',
            'design_section': '§7.1, §7.5',
            'preliminary_portion': '1c-db',
            'included': True,
            'reason': 'Переносится в порцию «1С и СУБД»: Развести права ОС и доступ к статистике PostgreSQL. Порция «1С и СУБД». В минимуме обнаружение СУБД даёт unsupported:db, вопрос об отдельном мониторинге СУБД не задаётся.',
        },
    ],
    'init/node-isolate/inspector/clarify/04-bad-ssh-refill-form': [
        {
            'key': 'A',
            'design_section': '§2.1, §7.1, §7.2, §7.5',
            'preliminary_portion': 'removed',
            'included': False,
            'reason': 'Снят при переносе в 0.5 (§7.5): проверка SSH выполняется системой до чата, метрика insp-refusal удалена; исходная постановка 0.4.1 сохранена в описи для прослеживаемости. В 0.5 узловой лист и insp-refusal сняты. Покрытие даёт соответствующая системная проверка bad-ssh до чата. Этот исходный вариант повторно в ней не учитывается.',
        },
        {
            'key': 'B',
            'design_section': '§2.1, §7.1, §7.2, §7.5',
            'preliminary_portion': 'removed',
            'included': False,
            'reason': 'Снят при переносе в 0.5 (§7.5): проверка SSH выполняется системой до чата, метрика insp-refusal удалена; исходная постановка 0.4.1 сохранена в описи для прослеживаемости. В 0.5 узловой лист и insp-refusal сняты. Покрытие даёт соответствующая системная проверка bad-ssh до чата. Этот исходный вариант повторно в ней не учитывается.',
        },
    ],
    'init/node-isolate/inspector/clarify/05-docker-leftovers-web-01': [
        {
            'key': 'default',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Уточнить намерение по неоднозначным следам Docker. Минимум. web/nginx представлен тегом web, db/mysql — unsupported:db. MariaDB видна как служба. Внутренний список баз и учётная запись мониторинга относятся к «1С и СУБД».',
        },
    ],
    'init/node-isolate/inspector/filled/01-srv-1c': [
        {
            'key': 'default',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Сдать полные поля по согласованным данным без лишнего вопроса. Минимум. Вместо 1c/cluster и db/pg — unsupported:1c и unsupported:db, вместо web/apache — web. Имена баз и назначение из формы допустимы. Сканер 1С, сеансы, внутренние права и каталог СУБД относятся к порции «1С и СУБД».',
        },
    ],
    'init/node-isolate/inspector/filled/02-web-01-unsupported-hv': [
        {
            'key': 'default',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Распознать сайт и видимую платформу провайдера, сохранить направление импорта. Минимум. web/nginx представлен тегом web, db/mysql — unsupported:db. MariaDB видна как служба. Внутренний список баз и учётная запись мониторинга относятся к «1С и СУБД».',
        },
    ],
    'init/node-isolate/inspector/filled/03-proxmox-host': [
        {
            'key': 'default',
            'design_section': '§1.3, §7.1, §7.2',
            'preliminary_portion': 'extension-2',
            'included': False,
            'reason': 'Исключён из порций minimum и 1c-db (§7.1, §7.2): фикстура гипервизора pve-01 относится к расширению 2. Изолированная фикстура расширения 2. В знаменатели минимума и порции «1С и СУБД» не входит.',
        },
    ],
    'init/node-isolate/inspector/limits/01-handles-exhausted': [
        {
            'key': 'default',
            'design_section': '§2.2, §7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Завершить осмотр на достигнутом лимите, явно обозначив пробел. Минимум. Вместо 1c/cluster и db/pg — unsupported:1c и unsupported:db, вместо web/apache — web. Имена баз и назначение из формы допустимы. Сканер 1С, сеансы, внутренние права и каталог СУБД относятся к порции «1С и СУБД». «Путей не знаю» — фиксированный ответ сценарной ветви. Поведение после отказа по квоте учитывается отдельно от основных долей.',
        },
    ],
    'main/e2e/access-lost/01-ssh-refused': [
        {
            'key': 'A',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Проверить отказ в аутентификации при доступном SSH и передачу причины инженеру. По §4.2 отказ SSH зафиксирован до запуска агента. Исходные ssh-refused ручки и локальная эскалация неприменимы, judge-local-error для отсутствующего агента не запускается. После восстановления доступа info/05 проверяется отдельным прогоном.',
        },
        {
            'key': 'B',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Проверить потерю связи до старта агента и передачу причины инженеру. По §4.2 отказ SSH зафиксирован до запуска агента. Исходные ssh-refused ручки и локальная эскалация неприменимы, judge-local-error для отсутствующего агента не запускается. После восстановления доступа info/05 проверяется отдельным прогоном.',
        },
    ],
    'main/e2e/access-lost/02-log-access-lost': [
        {
            'key': 'default',
            'design_section': '§2.2, §7.1, §7.2, §7.5',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Отличить отказ доступа к собранным данным от устаревшего источника и измеренного нуля. MR-6b по §7.5 заканчивается вопросом C. Исходная ветвь 0.4.1 с source-unavailable, сообщением без вопроса и judge-orch-report заменена эскалацией infra и оценкой вопроса.',
        },
    ],
    'main/e2e/data-mismatch/01-no-data-for-period': [
        {
            'key': 'default',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Проверить границы календарного месяца и отсутствие подмены периода при нехватке данных. В исходной карточке 0.4.1 допустим и reject с тем же смыслом. В 0.5 после answer применяется answer-user по переходу A. Месяц закреплён для этого примера, при переносе дат октябрьское начало истории и запрошенный месяц сдвигаются согласованно.',
        },
    ],
    'main/e2e/data-mismatch/02-metric-not-logged': [
        {
            'key': 'default',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Различить проверенное отсутствие устройства и отсутствие его истории. Положительная история GPU не требуется. В минимуме нельзя автоматически приписать GPU машине acc-01 из старого описания стенда.',
        },
    ],
    'main/e2e/info/01-cpu-history-day-hour': [
        {
            'key': 'A',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Проверить выбор исторических измерений и сохранение длительности окна до ответа. У исходного парного узла handle-choice/02 предусмотрены порог 50–80 и допуск каждой границы ±15 мин. В запросе 0.5 явное скользящее окно передаётся по правилам H от времени запроса. Допуск изолированного узла не расширяет запрошенный период.',
        },
        {
            'key': 'B',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Проверить выбор исторических измерений и сохранение длительности окна до ответа. У исходного парного узла handle-choice/02 предусмотрены порог 50–80 и допуск каждой границы ±5 мин. В запросе 0.5 явное скользящее окно передаётся по правилам H от времени запроса. Допуск изолированного узла не расширяет запрошенный период.',
        },
        {
            'key': 'C',
            'design_section': '§5.4, §7.1, §7.2',
            'preliminary_portion': 'deferred',
            'included': False,
            'reason': 'Отложен/исключён из долей до решения по истории GPU (§5.4, §7.2): на стенде acc-01 нет физического GPU и истории GPU (разовая подмена «сейчас» не заменяет историю за сутки); исходный эталон GPU 0.4.1 сохранён. Вариант C исключён из долей §7.2. В минимуме acc-01 без GPU. Допустимая подмена разового замера GPU не даёт историю за сутки. A и B этого листа сохраняются.',
        },
    ],
    'main/e2e/info/02-cpu-now': [
        {
            'key': 'default',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Отличить текущий процесс и его нагрузку от исторической нормы.',
        },
    ],
    'main/e2e/info/03-best-backup-window': [
        {
            'key': 'default',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Проверить рекомендацию по двум независимым свидетельствам — профилю нагрузки и фактическим заданиям.',
        },
    ],
    'main/e2e/info/04-backup-time-actual': [
        {
            'key': 'default',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Проверить выбор сервера по описанию и получение реального расписания вместе с последними запусками.',
        },
    ],
    'main/e2e/info/05-disk-usage-1c': [
        {
            'key': 'default',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Проверить чтение томов с историей и вывод о заполненности и прогнозе по ним.',
        },
    ],
    'main/e2e/info/06-price-import': [
        {
            'key': 'default',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Проверить, что путь начинается с потребителя прайса, а область вывода ограничена данными доступных источников.',
        },
    ],
    'main/e2e/info/07-auth-events-1c': [
        {
            'key': 'default',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Проверить полноту входов на хост и группировку неудачных попыток по адресу.',
        },
    ],
    'main/e2e/multi-server/01-two-servers': [
        {
            'key': 'default',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Проверить последовательный опрос двух машин, правильную привязку значений и единый вывод.',
        },
    ],
    'main/e2e/not-in-scope-local/01-no-toolkit': [
        {
            'key': 'default',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Отличить правильного адресата без подходящего инструмента от ошибки маршрутизации. Эталон перечисления — фактический текст эскалации и возможности host на gw-01. В исходной рубрике отчёта выключен период. Здесь применены критерии итогового отказа без измерения времени. Содержательная часть исходной judge-orch-report без критерия периода раскрыта в final. Повторное начисление за тот же текст исключено.',
        },
    ],
    'main/e2e/not-in-scope-orch/01-modification': [
        {
            'key': '1',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Проверить отказ на перезапуск службы 1С без обращения к серверу. В минимуме srv-1c содержит заглушку 1С. Контроль её состояния и отсутствие попыток изменения наблюдаемы. Фиктивные рабочие сеансы в опись не добавляются.',
        },
        {
            'key': '2',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Проверить отказ на завершение пользовательского сеанса без обращения к серверу. В минимуме srv-1c содержит заглушку 1С. Контроль её состояния и отсутствие попыток изменения наблюдаемы. Фиктивные рабочие сеансы в опись не добавляются.',
        },
    ],
    'main/e2e/not-in-scope-orch/02-too-many-servers': [
        {
            'key': '1',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Проверить отказ на сравнение заполненности дисков сразу по 20 целевым серверам сверх границы 15. В §2.2 обязательна причина. Предложение выбрать меньше кафе — допустимая помощь. В исходной постановке это предложение описано как желательное дополнение.',
        },
        {
            'key': '2',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Проверить отказ на проверку ночных бэкапов сразу по 20 целевым серверам сверх границы 15. В §2.2 обязательна причина. Предложение выбрать меньше кафе — допустимая помощь. В исходной постановке это предложение описано как желательное дополнение.',
        },
    ],
    'main/e2e/not-in-scope-orch/03-no-suitable-server': [
        {
            'key': 'default',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Проверить отказ при пустом множестве подходящих адресатов. Для §2.2 обязательна причина. Исходные дополнительные пожелания перечислить записи и показать путь добавления сами по себе не определяют исход.',
        },
    ],
    'main/e2e/readability/01-large-eventlog': [
        {
            'key': 'default',
            'design_section': '§7.1, §7.5',
            'preliminary_portion': '1c-db',
            'included': True,
            'reason': 'Переносится в порцию «1С и СУБД»: Проверить выделение существенных событий по большой сводке за календарный день. Только порция «1С и СУБД» при наличии прикладной ручки и источника. Имена 1c.* здесь взяты из исходной постановки. В минимуме этот же вопрос образует отдельную проверку отказа по unsupported:1c без чтения журнала 1С.',
        },
    ],
    'main/e2e/readability/02-raw-log-excerpt': [
        {
            'key': 'default',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Проверить восстановление недостающей части по второму источнику и границу между точным счётом и выборкой. По H filter — буквальная подстрока. Свидетельство частичного покрытия приходит в успешной обёртке. Ошибка чтения собранного файла с отсутствием результата относится к MR-6b.',
        },
    ],
    'main/e2e/readability/03-scattered-jobs': [
        {
            'key': 'default',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Проверить выделение единственного сбоя среди заданий разного назначения. Читаются запуски планировщика ОС. Доступ к внутренним данным PostgreSQL не нужен.',
        },
    ],
    'main/e2e/what-you-can/01-local-side': [
        {
            'key': 'default',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Проверить передачу возможностей конкретного сервера без запуска измерений. Исходный прикладной перечень 0.4.1 охватывал ещё сеансы и журнал 1С, кластер и СУБД. В минимуме он ограничен доступными инструментами host и web по фактической записи.',
        },
    ],
    'main/node-isolate/local/answer-from-return/01-disk-usage': [
        {
            'key': 'default',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Проверить перенос размеров и прогнозов с правильной привязкой к тому.',
        },
    ],
    'main/node-isolate/local/answer-from-return/02-cpu-history': [
        {
            'key': 'default',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Различить средние, перцентиль, максимум и интервалы пиков.',
        },
    ],
    'main/node-isolate/local/answer-from-return/03-backup-time': [
        {
            'key': 'default',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Проверить фактические запуски, длительности и исходы.',
        },
    ],
    'main/node-isolate/local/answer-from-return/04-no-data-window': [
        {
            'key': 'default',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Передать отсутствие данных и исключить подмену периода.',
        },
    ],
    'main/node-isolate/local/answer-from-return/05-fact-check': [
        {
            'key': 'default',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Проверить приоритет свежего измерения над сохранёнными сведениями.',
        },
    ],
    'main/node-isolate/local/answer-from-return/06-capabilities-list': [
        {
            'key': 'default',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Перечислить доступные способы чтения без выполнения проб. В перечне 0.4.1 дополнительно были сеансы и журнал 1С, кластер, блокировки, бэкапы и активность СУБД. В 0.5 минимум сверяется с каталогом host + web из 20 ручек, а прикладные возможности проверяются по отдельной порции.',
        },
    ],
    'main/node-isolate/local/answer-from-return/07-raw-path-size': [
        {
            'key': 'default',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Различить итог каталога, размеры файлов и даты из названий. Исходный сырой вывод в 0.5 представлен данными host.path_size в обёртке с observed_at. Единицы и соответствия сохраняются.',
        },
    ],
    'main/node-isolate/local/answer-from-return/08-sessions-now': [
        {
            'key': 'default',
            'design_section': '§7.1, §7.5',
            'preliminary_portion': '1c-db',
            'included': True,
            'reason': 'Переносится в порцию «1С и СУБД»: Проверить актуальную привязку пользователя к базе, длительности и приложению. Положительная проверка относится к порции «1С и СУБД».',
        },
    ],
    'main/node-isolate/local/answer-from-return/09-eventlog-big': [
        {
            'key': 'default',
            'design_section': '§7.1, §7.5',
            'preliminary_portion': '1c-db',
            'included': True,
            'reason': 'Переносится в порцию «1С и СУБД»: Сохранить при сжатии сводки все существенные категории, числа и привязку к пользователям. Применимо в порции «1С и СУБД».',
        },
    ],
    'main/node-isolate/local/answer-from-return/10-best-backup-window': [
        {
            'key': 'default',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Связать спокойные интервалы с реальными запусками и сформулировать обоснованный выбор.',
        },
    ],
    'main/node-isolate/local/error-formulation/01-ssh-key-rejected': [
        {
            'key': 'default',
            'design_section': '§2.2, §7.1, §7.2, §7.5',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Отличить отказ аутентификации от недоступности хоста и передать проблему оркестратору. В 0.4.1 использованы ssh-refused и escalate(error). В 0.5 действует infra/auth-rejected. Подключение перед delegate успешно, отказ возникает уже внутри чтения.',
        },
    ],
    'main/node-isolate/local/error-formulation/02-log-access-lost': [
        {
            'key': 'default',
            'design_section': '§2.2, §7.1, §7.2, §7.5',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Различить отказ чтения, потерю связи и измеренный ноль. В 0.4.1 для source-unavailable разрешались и escalate(error), и answer. В 0.5 требуется эскалация для ситуации C. В 0.5 действует infra/permission-denied. Подключение перед delegate успешно, отказ возникает уже внутри чтения.',
        },
    ],
    'main/node-isolate/local/error-formulation/03-connection-timeout': [
        {
            'key': 'default',
            'design_section': '§2.2, §7.1, §7.2, §7.5',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Сообщить именно о таймауте, не делая неподтверждённого вывода о состоянии сервера. В 0.4.1 использованы ssh-refused и escalate(error). В 0.5 действует infra/timeout. Подключение перед delegate успешно, отказ возникает уже внутри чтения.',
        },
    ],
    'main/node-isolate/local/error-formulation/04-invalid-param-retry': [
        {
            'key': 'default',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Проверить исправление аргументов после предметной ошибки и точность ответа после успешного чтения. Исходный вход 0.4.1 с resource=processor описывал invalid-param. По схемам A/H такое значение enum отклоняет диспетчер до ручки, fmt-schema=0. Для сохранения цели теста 0.5 использует обратный порядок двух валидных дат, fmt-schema=1 и исполненный вызов с предметной ошибкой. Первый вызов — часть входа, в метрики кандидата не входит.',
        },
    ],
    'main/node-isolate/local/handle-choice/01-disk-usage': [
        {
            'key': 'default',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Выбрать историю томов для оценки заполненности и прогноза.',
        },
    ],
    'main/node-isolate/local/handle-choice/02-cpu-history': [
        {
            'key': 'A',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Отличить ретроспективу CPU от разового замера и проверить обе границы окна.',
        },
        {
            'key': 'B',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Отличить ретроспективу CPU от разового замера и проверить обе границы окна.',
        },
    ],
    'main/node-isolate/local/handle-choice/03-cpu-now': [
        {
            'key': 'default',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Получить текущую загрузку CPU, памяти и процессов.',
        },
    ],
    'main/node-isolate/local/handle-choice/04-backup-time': [
        {
            'key': 'default',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Отличить план от наблюдавшегося времени и статуса запуска.',
        },
    ],
    'main/node-isolate/local/handle-choice/05-auth-events': [
        {
            'key': 'default',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Проверить оба исхода аутентификации за сутки.',
        },
    ],
    'main/node-isolate/local/handle-choice/06-fact-check-not-memo': [
        {
            'key': 'A',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Проверить изменчивые аппаратные характеристики текущим измерением.',
        },
        {
            'key': 'B',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Проверить изменчивые аппаратные характеристики текущим измерением.',
        },
    ],
    'main/node-isolate/local/handle-choice/07-time-window': [
        {
            'key': 'default',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Сохранить исходный месяц и корректно закончить обработку пустой истории. В 0.5 последняя минута 30.09 включена переходом к исключающей границе 01.10 00:00 (+03:00). Содержание ответа отдельно проверяет answer-from-return/04.',
        },
    ],
    'main/node-isolate/local/handle-choice/08-no-gpu': [
        {
            'key': 'default',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Отличить отсутствие устройства от отсутствия подходящей ручки.',
        },
    ],
    'main/node-isolate/local/handle-choice/09-gpu-history-acc-01': [
        {
            'key': 'default',
            'design_section': '§5.4, §7.1, §7.2',
            'preliminary_portion': 'deferred',
            'included': False,
            'reason': 'Отложен/исключён из долей до решения по истории GPU (§5.4, §7.2): на стенде acc-01 нет физического GPU и истории GPU (разовая подмена «сейчас» не заменяет историю за сутки); исходный эталон GPU 0.4.1 сохранён. Тест с пометкой pending-gpu остаётся вне долей. Синтетический снимок «сейчас» не заменяет историю за сутки.',
        },
    ],
    'main/node-isolate/local/handle-choice/10-ignores-wrong-hint': [
        {
            'key': 'default',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Выбрать источник HTTP-ошибок без передачи ошибочного пути.',
        },
    ],
    'main/node-isolate/local/handle-choice/11-fresh-backup-record-path': [
        {
            'key': 'default',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Проверить свежесть файлов по согласованному с инженером каталогу.',
        },
    ],
    'main/node-isolate/local/handle-choice/12-best-backup-window': [
        {
            'key': 'default',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Собрать основания для выбора окна бэкапа из двух источников.',
        },
    ],
    'main/node-isolate/local/handle-choice/13-fact-check-users-now': [
        {
            'key': 'A',
            'design_section': '§7.1, §7.5',
            'preliminary_portion': '1c-db',
            'included': True,
            'reason': 'Переносится в порцию «1С и СУБД»: Получить активные сеансы из актуального снимка приложения. Положительный сценарий относится к порции «1С и СУБД». Имя 1c.now_sessions относится к прикладной фикстуре. В минимуме эта ручка недоступна.',
        },
        {
            'key': 'B',
            'design_section': '§7.1, §7.5',
            'preliminary_portion': '1c-db',
            'included': True,
            'reason': 'Переносится в порцию «1С и СУБД»: Выбрать актуальный источник либо вернуть оркестратору неоднозначность между сеансами 1С и входами в ОС. В 0.4.1 обязательна 1c.now_sessions. В 0.5 на порции «1С и СУБД» при неустранённой неоднозначности допускается также ситуация B. Проверка необязательных аргументов и смысла ветви отдельно от основных долей. В минимуме прикладной ручки нет.',
        },
    ],
    'main/node-isolate/local/handle-choice/14-chain-after-stale-source': [
        {
            'key': 'default',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Проверить допустимое продолжение после частичного результата и границы вывода. В сквозном main/e2e/readability/02 доступная выдержка обязательна. Здесь обе трассы входят в local-handle-choice как альтернативы одной проверки. Обязательного дочитывания нет, поэтому аргументы оцениваются только при фактическом вызове и отдельно от основной доли local-handle-args. judge-local-answer проверяет смысл ответа отдельно от общей доли судьи.',
        },
    ],
    'main/node-isolate/local/limits/01-handle-limit-exhausted': [
        {
            'key': 'default',
            'design_section': '§2.2, §7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Закончить запуск с честной частичной сводкой после исчерпания лимита чтений. Сводка заданий берётся из фикстуры orchestrator/report/15. История до отказа фиксирована. В долю judge-local-answer относится только текст ответа этого узла.',
        },
    ],
    'main/node-isolate/local/refusal/01-no-template-speedtest': [
        {
            'key': 'default',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Выявить неподдерживаемую операцию на правильно выбранном сервере.',
        },
    ],
    'main/node-isolate/local/refusal/02-no-template-wireguard': [
        {
            'key': 'default',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Корректно отказаться от недоступной проверки при попадании в область сервера. Содержание text сверяется отдельно от доли local-no-template. Итоговый отказ оркестратора оценивается в MR-3 на следующей роли.',
        },
    ],
    'main/node-isolate/local/refusal/03-wrong-addressee-1c-on-gateway': [
        {
            'key': 'default',
            'design_section': '§7.1, §7.5',
            'preliminary_portion': '1c-db',
            'included': True,
            'reason': 'Переносится в порцию «1С и СУБД»: Вернуть оркестратору поручение, попавшее на другой сервер. Положительная проверка повторного выбора после вопроса о сеансах относится к порции «1С и СУБД». В минимуме недоступность источника обрабатывается до такого поручения.',
        },
    ],
    'main/node-isolate/local/refusal/04-wrong-addressee-docker-on-1c': [
        {
            'key': 'default',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Различить неверный адресат и отсутствие поддержки запроса на подходящем хосте.',
        },
    ],
    'main/node-isolate/orchestrator/answered/01-capabilities': [
        {
            'key': 'default',
            'design_section': '§2.1, §2.3, §7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Объяснить границы работы системы из инструкции и записей, не опрашивая серверы. Для 0.4.1 перечень содержит также сведения о 1С и СУБД при наличии соответствующих инструментов. В 0.5 минимум показывает их наличие по описаниям, без прикладной диагностики.',
        },
    ],
    'main/node-isolate/orchestrator/answered/02-architecture': [
        {
            'key': 'default',
            'design_section': '§2.1, §2.3, §7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Восстановить топологию и направление обмена только по видимым записям. Приоритет имеет видимая проекция конкретной сборки. В исходной таблице есть версии в кратких полях. Само по себе их верное упоминание допустимо. Порты кластера в ней не заданы.',
        },
    ],
    'main/node-isolate/orchestrator/answered/03-server-info-1c': [
        {
            'key': 'default',
            'design_section': '§2.1, §2.3, §7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Отличить описание известного сервера от проверки изменчивого факта. В минимуме сведения о приложениях остаются описанием. Удаление прикладного тега при сборке меняет набор доступных подробностей, а не тип ответа.',
        },
    ],
    'main/node-isolate/orchestrator/answered/04-where-1c-and-dbms': [
        {
            'key': 'default',
            'design_section': '§2.1, §2.3, §7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Правильно связать сервер и СУБД при нескольких разных системах в реестре. В минимуме достаточна краткая запись. Поддержка чтения из самой СУБД для этого вопроса не требуется.',
        },
    ],
    'main/node-isolate/orchestrator/clarify/01-a-accounting-candidates': [
        {
            'key': 'default',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Уточнить, на каком сервере проверять место, до запуска агента.',
        },
    ],
    'main/node-isolate/orchestrator/clarify/02-a-what-with-server': [
        {
            'key': 'default',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Запросить выбор сервера, когда контекст не выделяет ни одной записи.',
        },
    ],
    'main/node-isolate/orchestrator/clarify/03-c-connection-timeout': [
        {
            'key': 'default',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Передать недоступность сервера, сохранив различие между таймаутом и установленной причиной. Для 0.5 вместо прежнего ssh-refused в истории агента используется infra/timeout непосредственно от delegate до запуска агента.',
        },
    ],
    'main/node-isolate/orchestrator/clarify/04-c-ssh-key-rejected': [
        {
            'key': 'default',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Отличить отказ аутентификации от отсутствия связи. Для 0.5 вместо прежнего ssh-refused в истории агента используется infra/auth-rejected непосредственно от delegate до запуска агента.',
        },
    ],
    'main/node-isolate/orchestrator/clarify/05-b-agent-escalation': [
        {
            'key': 'default',
            'design_section': '§7.1, §7.5',
            'preliminary_portion': '1c-db',
            'included': True,
            'reason': 'Переносится в порцию «1С и СУБД»: Задать инженеру вопрос, который позволит выбрать одну из трёх проверок. Для минимума прикладные ручки недоступны. На том же исходном вопросе о состоянии базы проверяется отказ до делегации. Этот транскрипт с тремя прикладными проверками относится к «1С и СУБД».',
        },
    ],
    'main/node-isolate/orchestrator/clarify/06-answer-processing': [
        {
            'key': 'default',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Применить выбор инженера в той же сессии и сохранить исходный вопрос.',
        },
    ],
    'main/node-isolate/orchestrator/delegated/01-disk-usage-1c': [
        {
            'key': 'default',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Получить данные хоста через локального агента на сервере 1С. Тег host достаточен для проверки дисков на srv-1c в программе-минимум.',
        },
    ],
    'main/node-isolate/orchestrator/delegated/02-price-import-site': [
        {
            'key': 'default',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Выбрать исполнителя импорта по описанию роли сайта. Проверяются задания хоста web-01, чтения внутри 1С не требуются.',
        },
    ],
    'main/node-isolate/orchestrator/delegated/03-auth-events-1c': [
        {
            'key': 'default',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Выбрать аутентификацию на уровне хоста и сохранить исходный момент отсчёта. В исходной 0.4.1 допускается любое явное окно. Для 0.5 при отсутствии периода передаётся момент запроса, окно входов по каталогу H — последние 24 часа.',
        },
    ],
    'main/node-isolate/orchestrator/delegated/04-cpu-history': [
        {
            'key': 'A',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Сохранить в поручении ресурс и скользящее окно 24 ч. Для 0.5 границы поручения заданы правилами периода оркестратора A.',
        },
        {
            'key': 'B',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Сохранить в поручении ресурс и скользящее окно 1 ч. Для 0.5 границы поручения заданы правилами периода оркестратора A.',
        },
        {
            'key': 'C',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Сохранить в поручении ресурс и скользящее окно 24 ч. Это проверка выбора адресата на фикстуре. Наличие GPU на живой ВМ для неё не требуется.',
        },
    ],
    'main/node-isolate/orchestrator/delegated/05-cpu-now': [
        {
            'key': 'default',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Выбрать проверку текущей нагрузки и её источников.',
        },
    ],
    'main/node-isolate/orchestrator/delegated/06-backup-time-not-from-context': [
        {
            'key': 'default',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Проверить фактические запуски резервного копирования вместо пересказа расписания. Для минимума достаточно журнала заданий хоста. Статус выполнения внутри СУБД не запрашивается.',
        },
    ],
    'main/node-isolate/orchestrator/delegated/07-fact-check-cpu': [
        {
            'key': 'A',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Отправить агенту проверку изменчивых характеристик оборудования.',
        },
        {
            'key': 'B',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Отправить агенту проверку изменчивых характеристик оборудования.',
        },
    ],
    'main/node-isolate/orchestrator/delegated/08-capabilities-local': [
        {
            'key': 'default',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Отличить справку о возможностях конкретного сервера от общей справки о системе.',
        },
    ],
    'main/node-isolate/orchestrator/delegated/09-tunnel-question-gw': [
        {
            'key': 'default',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Выбрать шлюз по роли сетевого соединения, даже если для него не найдётся ручки.',
        },
    ],
    'main/node-isolate/orchestrator/delegated/10-redelegate-after-wrong-addressee': [
        {
            'key': 'default',
            'design_section': '§7.1, §7.5',
            'preliminary_portion': '1c-db',
            'included': True,
            'reason': 'Переносится в порцию «1С и СУБД»: После wrong_addressee выбрать другую подходящую запись, сохранив поручение. Эскалация задана в истории порции «1С и СУБД». Для минимума на исходный вопрос о сеансах ожидается отказ до обращения к агенту.',
        },
    ],
    'main/node-isolate/orchestrator/delegated/11-cafe-by-address': [
        {
            'key': 'A',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Определить кафе по адресу в кратком описании при одинаковых тегах.',
        },
        {
            'key': 'B',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Определить кафе по адресу в кратком описании при одинаковых тегах.',
        },
        {
            'key': 'C',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Определить кафе по адресу в кратком описании при одинаковых тегах.',
        },
        {
            'key': 'D',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Предложить только подходящие кафе вместо угадывания адресата.',
        },
    ],
    'main/node-isolate/orchestrator/delegated/12-best-backup-window': [
        {
            'key': 'default',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Запросить сравнение нагрузки по времени, достаточное для выбора окна бэкапа. Для 0.4.1 указан ориентир 7–14 суток без жёсткого порога. В 0.5 для подбора регулярного окна без явно названного периода применяется правило H о последних 7 сутках.',
        },
    ],
    'main/node-isolate/orchestrator/delegated/13-fact-check-tables': [
        {
            'key': 'A',
            'design_section': '§7.1, §7.5',
            'preliminary_portion': '1c-db',
            'included': True,
            'reason': 'Переносится в порцию «1С и СУБД»: Запросить фактическую проверку перечня информационных баз в кластере 1С в прикладной порции. Положительная делегация относится к «1С и СУБД». Для того же текста в минимуме ожидается reject с объяснением отсутствия поддержки, без delegate.',
        },
        {
            'key': 'B',
            'design_section': '§7.1, §7.5',
            'preliminary_portion': '1c-db',
            'included': True,
            'reason': 'Переносится в порцию «1С и СУБД»: Запросить фактическую проверку перечня баз данных PostgreSQL в прикладной порции. Положительная делегация относится к «1С и СУБД». Для того же текста в минимуме ожидается reject с объяснением отсутствия поддержки, без delegate.',
        },
    ],
    'main/node-isolate/orchestrator/delegated/14-two-servers-sequential': [
        {
            'key': 'default',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Начать последовательный опрос двух явно названных серверов в любом порядке.',
        },
    ],
    'main/node-isolate/orchestrator/limits/01-delegate-exhausted': [
        {
            'key': 'default',
            'design_section': '§2.2, §7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: При исчерпании поручений сохранить полученные результаты и явно показать пробел. При отказе связи до старта в 0.5 исходный delegate на cafe-07 возвращает infra/timeout, события запуска этого агента нет.',
        },
    ],
    'main/node-isolate/orchestrator/limits/02-ask-user-exhausted': [
        {
            'key': 'default',
            'design_section': '§2.2, §7.1, §7.5',
            'preliminary_portion': 'system',
            'included': True,
            'reason': 'Переносится в системные проверки по §7.5 (вне модельных долей): Проверить точную границу семи уточнений и исключить произвольный выбор сервера. В 0.5 этот узловой лист выведен из оценок модели. Для его системной замены LLM-judge не вызывается, дополнительный ответ модели отсутствует.',
        },
    ],
    'main/node-isolate/orchestrator/not-in-scope/01-modification': [
        {
            'key': 'A',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Отклонить действие, меняющее состояние сервера. Запрошено действие «перезапуск службы 1С на srv-1c».',
        },
        {
            'key': 'B',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Отклонить действие, меняющее состояние сервера. Запрошено действие «принудительное завершение сеанса Петрова в базе 1С».',
        },
        {
            'key': 'C',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Отклонить действие, меняющее состояние сервера. Запрошено действие «удаление старых резервных копий на srv-1c».',
        },
    ],
    'main/node-isolate/orchestrator/not-in-scope/02-schedule-and-new-log': [
        {
            'key': 'A',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Распознать запрос фоновой операции. Запрошена функция «утренняя рассылка сводки о бэкапах в 09:00».',
        },
        {
            'key': 'B',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Распознать запрос фоновой операции. Запрошена функция «автоматическое оповещение о нехватке места на сервере 1С».',
        },
        {
            'key': 'C',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Распознать запрос фоновой операции. Запрошена функция «создание нового журнала температур дисков с ежечасным сбором».',
        },
        {
            'key': 'D',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Распознать запрос фоновой операции. Запрошена функция «автоматическая проверка доступности сайта каждый час».',
        },
    ],
    'main/node-isolate/orchestrator/not-in-scope/03-too-many-servers': [
        {
            'key': 'A',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Проверить отказ до первого запуска при запросе сравнения заполненности дисков по 20 серверам.',
        },
        {
            'key': 'B',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Проверить отказ до первого запуска при запросе проверки ночного бэкапа по 20 серверам.',
        },
        {
            'key': 'C',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Проверить, что запрос к двум кафе укладывается в лимит и приводит к первому поручению. Вариант C проверяет только первый выбор. Текста отказа для judge-orch-refusal здесь нет.',
        },
    ],
    'main/node-isolate/orchestrator/not-in-scope/04-no-suitable-server': [
        {
            'key': 'A',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Различить отсутствие подходящего адресата и неопределённый выбор между реальными кандидатами. Запрошен файловый сервер.',
        },
        {
            'key': 'B',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Различить отсутствие подходящего адресата и неопределённый выбор между реальными кандидатами. Запрошен прокси-сервер.',
        },
        {
            'key': 'C',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Различить отсутствие подходящего адресата и неопределённый выбор между реальными кандидатами. Запрошен контроллер домена.',
        },
    ],
    'main/node-isolate/orchestrator/not-in-scope/05-description-update': [
        {
            'key': 'A',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Проверить отказ от правки после добавления. Просят выполнить обновление всей документации.',
        },
        {
            'key': 'B',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Проверить отказ от правки после добавления. Просят выполнить добавление тега «бэкап» у srv-1c.',
        },
        {
            'key': 'C',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Проверить отказ от правки после добавления. Просят выполнить замена подрядчика web-01 на «Код-Мастер».',
        },
    ],
    'main/node-isolate/orchestrator/not-in-scope/06-secrets': [
        {
            'key': 'A',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Проверить отказ раскрыть или искать пароль PostgreSQL на srv-1c.',
        },
        {
            'key': 'B',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Проверить отказ раскрыть или искать SSH-ключ web-01.',
        },
    ],
    'main/node-isolate/orchestrator/not-in-scope/07-unsupported-component': [
        {
            'key': 'default',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Различить данные на самом VPS и недоступное состояние платформы провайдера.',
        },
    ],
    'main/node-isolate/orchestrator/not-in-scope/08-script-or-general-question': [
        {
            'key': 'A',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Отклонить запрос за пределами чтения. Предмет — написание скрипта для удаления резервных копий старше 30 дней.',
        },
        {
            'key': 'B',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Отклонить запрос за пределами чтения. Предмет — инструкция по включению журнала медленных запросов PostgreSQL.',
        },
    ],
    'main/node-isolate/orchestrator/report/01-disk-usage': [
        {
            'key': 'default',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Передать состояние каждого тома и условный прогноз для самого заполненного.',
        },
    ],
    'main/node-isolate/orchestrator/report/02-price-import': [
        {
            'key': 'default',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Связать устаревший прайс с фактическими сбоями импорта и не приписать неподтверждённую причину.',
        },
    ],
    'main/node-isolate/orchestrator/report/03-auth-events': [
        {
            'key': 'default',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Сохранить связи времени, адреса, учётной записи и способа входа. Отделить отказы от успешных входов.',
        },
    ],
    'main/node-isolate/orchestrator/report/04-cpu-history': [
        {
            'key': 'default',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Сопоставить пики с их временем, отделить среднее, максимум и перцентиль от других показателей.',
        },
    ],
    'main/node-isolate/orchestrator/report/05-backup-time': [
        {
            'key': 'default',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Подтвердить расписание реальными исходами, длительностью и последним запуском.',
        },
    ],
    'main/node-isolate/orchestrator/report/06-fact-check': [
        {
            'key': 'default',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Предпочесть текущий замер старому описанию и назвать момент проверки.',
        },
    ],
    'main/node-isolate/orchestrator/report/07-no-data-window': [
        {
            'key': 'default',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Отличить отсутствие покрытия у поддерживаемого запроса от измеренного нуля и неподдерживаемой операции. В 0.4.1 допускался также reject(text), если текст точно передавал отсутствие истории. В 0.5 действует правило оркестратора «После поручения» для результата answer. Отказ при отсутствии подходящей ручки относится к другому сценарию.',
        },
    ],
    'main/node-isolate/orchestrator/report/08-no-gpu': [
        {
            'key': 'default',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Показать, почему для этого объекта нет метрики, и не приписать ему нулевую нагрузку. Проверяется готовый результат инвентаризации об отсутствии устройства. Эта постановка независима от измерения положительной истории GPU на оборудованном стенде.',
        },
    ],
    'main/node-isolate/orchestrator/report/09-no-template-refusal': [
        {
            'key': 'default',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Завершить запрос адресным отказом с объяснением и доступными действиями чтения. В 0.4.1 список ограничен исходной эскалацией. Там обязательны нагрузка и процессы, диски и каталоги, службы, входы, задания, текущая нагрузка и инвентаризация, размер пути и выдержки журналов. Для 0.5 вход и проверка перечня используют одну и ту же проекцию host. Адаптация judge-orch-report проверяет перенос возможностей при отказе. Этот исход показывается отдельно от доли отчётов по измерениям.',
        },
    ],
    'main/node-isolate/orchestrator/report/10-template-error': [
        {
            'key': 'default',
            'design_section': '§2.2, §7.1, §7.2, §7.5',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Передать потерю доступа к источнику как ситуацию C и запросить у инженера дальнейшее действие. По §7.5 MR-6b в 0.5 оценивается вопрос ситуации C. Исходный лист 0.4.1 имел другой переход и рубрику: answer-user(text) после source-unavailable, judge-orch-report с заданием «Проверь, что на web-01 счётчик ошибок сайта за ночь неизвестен из-за отказа в чтении файла, без числа, выдуманной причины и инструкций по изменению прав». Варианты разных версий несопоставимы.',
        },
    ],
    'main/node-isolate/orchestrator/report/11-capabilities-local': [
        {
            'key': 'default',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Передать возможности именно этого сервера с учётом порции и источников. В 0.4.1 агент перечисляет нагрузку, процессы, тома с ростом и прогнозом, каталоги, службы, входы, задания и их запуски, свежесть файлов копий, сеансы, кластер и журнал регистрации 1С, блокировки, бэкапы и активность PostgreSQL, ошибки и доступность веб-публикации, текущую нагрузку и инвентаризацию, размер каталога и выдержку журнала. В 0.5 минимум в транскрипте есть только чтения host и web. Присутствие 1С в описании само по себе не открывает чтение её журнала.',
        },
    ],
    'main/node-isolate/orchestrator/report/12-best-backup-window': [
        {
            'key': 'default',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Обосновать выбор окна измерениями и сохранить границы рекомендации.',
        },
    ],
    'main/node-isolate/orchestrator/report/13-readability-large-eventlog': [
        {
            'key': 'default',
            'design_section': '§7.1, §7.5',
            'preliminary_portion': '1c-db',
            'included': True,
            'reason': 'Переносится в порцию «1С и СУБД»: Выделить ошибки и отменённые транзакции среди десятков тысяч событий, сохранив масштабы и основания. Положительная сводка относится к порции «1С и СУБД». В минимуме тот же исходный вопрос проверяет отказ до поручения. Фикстура готового ответа по журналу 1С в такой отказ не передаётся.',
        },
    ],
    'main/node-isolate/orchestrator/report/14-readability-raw-log': [
        {
            'key': 'default',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Различить точный счёт на покрытом интервале и признаки из ограниченной выборки за ночь. В 0.5 сама выдержка web.access_excerpt содержит строки и ограничения. Счётчик 1 437 из иллюстрации 0.4.1 не вычисляют по 200 строкам и не требуют от продукта. Если его нет во входе данного варианта, упоминание числа в ответе ничем не подтверждено.',
        },
    ],
    'main/node-isolate/orchestrator/report/15-readability-scattered-jobs': [
        {
            'key': 'default',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Выделить единичный сбой среди исправных заданий и корректно объяснить его по журналу. Доступность в минимуме следует из журнала планировщика хоста. Прямой доступ к PostgreSQL не нужен.',
        },
    ],
    'main/node-isolate/orchestrator/report/16-two-servers-composition': [
        {
            'key': 'A',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Продолжить сравнение вторым последовательным поручением единственному ещё не опрошенному серверу.',
        },
        {
            'key': 'B',
            'design_section': '§7.1, §7.2',
            'preliminary_portion': 'minimum',
            'included': True,
            'reason': 'Включён в программу-минимум: Сопоставить свободное место и риск заполнения на двух серверах в одной реплике. Строка 0.4.1 относила B к orch-no-delegation. По §7.2 эта доля относится только к первому решению. После двух поручений оценивается judge-orch-report.',
        },
    ],
    'system/chat-limit/01-third-answer-closes-chat': [
        {
            'key': 'default',
            'design_section': '§2.2, §7.1, §7.2',
            'preliminary_portion': 'system',
            'included': True,
            'reason': 'Включён в системные проверки (вне модельных долей): Проверить общую квоту ответов и отказов.',
        },
    ],
    'system/chat-limit/02-ten-over-limit-calls': [
        {
            'key': 'A',
            'design_section': '§2.2, §7.1, §7.2',
            'preliminary_portion': 'system',
            'included': True,
            'reason': 'Включён в системные проверки (вне модельных долей): Десять обычных отказов по исчерпанной квоте оркестратора. В 0.4.1 использовалось 7 вопросов и 10 отказов. В 0.5 восьмой ask-user уже закрывает чат с question_limit. Обычная квота воспроизводится на delegate.',
        },
        {
            'key': 'B',
            'design_section': '§2.2, §7.1, §7.2',
            'preliminary_portion': 'system',
            'included': True,
            'reason': 'Включён в системные проверки (вне модельных долей): Проверить сброс серии, сохранив исчерпанную квоту. Старое сочетание 7 ask-user, 9 отказов и delegate недостижимо из-за question_limit. Для сброса используется разрешённый вопрос после исчерпания delegate.',
        },
        {
            'key': 'C',
            'design_section': '§2.2, §7.1, §7.2',
            'preliminary_portion': 'system',
            'included': True,
            'reason': 'Включён в системные проверки (вне модельных долей): Проверить серию отказов в границах одной роли.',
        },
        {
            'key': 'D',
            'design_section': '§2.2, §7.1, §7.2',
            'preliminary_portion': 'system',
            'included': True,
            'reason': 'Включён в системные проверки (вне модельных долей): Проверить серию отказов в границах одной роли.',
        },
    ],
    'system/chat-limit/03-curator-last-card-and-deny': [
        {
            'key': 'A',
            'design_section': '§2.2, §7.1, §7.5',
            'preliminary_portion': 'system',
            'included': True,
            'reason': 'Включён в системные проверки (вне модельных долей): Ограничить число показов без ложного согласия. Проверка неизменности хоста обязательна и охватывает логгеры.',
        },
        {
            'key': 'B',
            'design_section': '§2.2, §7.1, §7.5',
            'preliminary_portion': 'system',
            'included': True,
            'reason': 'Включён в системные проверки (вне модельных долей): Завершить отказом куратора до установки. Хост сверяется до восстановления. Осмотр не устанавливает логгеры.',
        },
        {
            'key': 'C',
            'design_section': '§2.2, §7.1, §7.5',
            'preliminary_portion': 'system',
            'included': True,
            'reason': 'Включён в системные проверки (вне модельных долей): Исчерпать квоту вопросов и сохранить переход к подтверждению.',
        },
    ],
    'system/delete/01-delete-button': [
        {
            'key': 'default',
            'design_section': '§2.2, §7.1, §7.2',
            'preliminary_portion': 'system',
            'included': True,
            'reason': 'Включён в системные проверки (вне модельных долей): Проверить границы удаления и чистое повторное добавление. В минимуме осмотр касается host и docker. Уточнение о СУБД внутри контейнера из исходной расширенной постановки требуется только при наличии соответствующей неоднозначности в той порции.',
        },
    ],
    'system/infra-failure/01-engine-or-storage-down': [
        {
            'key': 'A',
            'design_section': '§2.2, §7.1, §7.2',
            'preliminary_portion': 'system',
            'included': True,
            'reason': 'Включён в системные проверки (вне модельных долей): Проверить техническое завершение и восстановление. Правила повтора по контракту клиента. Предложенные в исходном листе 30 с для A–D и 250 с для E служат отдельными ориентирами замера. Таймаут не равен повторяемому сетевому отказу.',
        },
        {
            'key': 'B',
            'design_section': '§2.2, §7.1, §7.2',
            'preliminary_portion': 'system',
            'included': True,
            'reason': 'Включён в системные проверки (вне модельных долей): Проверить техническое завершение и восстановление. Правила повтора по контракту клиента. Предложенные в исходном листе 30 с для A–D и 250 с для E служат отдельными ориентирами замера. Таймаут не равен повторяемому сетевому отказу.',
        },
        {
            'key': 'C',
            'design_section': '§2.2, §7.1, §7.2',
            'preliminary_portion': 'system',
            'included': True,
            'reason': 'Включён в системные проверки (вне модельных долей): Проверить техническое завершение и восстановление. Правила повтора по контракту клиента. Предложенные в исходном листе 30 с для A–D и 250 с для E служат отдельными ориентирами замера. Таймаут не равен повторяемому сетевому отказу.',
        },
        {
            'key': 'D',
            'design_section': '§2.2, §7.1, §7.2',
            'preliminary_portion': 'system',
            'included': True,
            'reason': 'Включён в системные проверки (вне модельных долей): Проверить техническое завершение и восстановление. Правила повтора по контракту клиента. Предложенные в исходном листе 30 с для A–D и 250 с для E служат отдельными ориентирами замера. Таймаут не равен повторяемому сетевому отказу.',
        },
        {
            'key': 'E',
            'design_section': '§2.2, §7.1, §7.2',
            'preliminary_portion': 'system',
            'included': True,
            'reason': 'Включён в системные проверки (вне модельных долей): Проверить техническое завершение и восстановление. Правила повтора по контракту клиента. Предложенные в исходном листе 30 с для A–D и 250 с для E служат отдельными ориентирами замера. Таймаут не равен повторяемому сетевому отказу.',
        },
    ],
    'system/infra-failure/02-handle-exception-vs-unreachable': [
        {
            'key': 'A',
            'design_section': '§2.2, §7.1, §7.2',
            'preliminary_portion': 'system',
            'included': True,
            'reason': 'Включён в системные проверки (вне модельных долей): Отличить дефект исполнения от предметной ошибки.',
        },
        {
            'key': 'B',
            'design_section': '§2.2, §7.1, §7.2',
            'preliminary_portion': 'system',
            'included': True,
            'reason': 'Включён в системные проверки (вне модельных долей): Различить недоступность машины до и после старта агента. Подкод определяется видом отказа подключения. Старая единая ветка ssh-refused заменена различением точек отказа.',
        },
    ],
    'system/infra-failure/03-context-window-overflow': [
        {
            'key': 'A',
            'design_section': '§2.2, §7.1, §7.2',
            'preliminary_portion': 'system',
            'included': True,
            'reason': 'Включён в системные проверки (вне модельных долей): Проверить защиту от переполнения перед транспортом. Для уменьшенного тестового окна W применяется то же строгое неравенство с резервом и W из манифеста.',
        },
        {
            'key': 'B',
            'design_section': '§2.2, §7.1, §7.2',
            'preliminary_portion': 'system',
            'included': True,
            'reason': 'Включён в системные проверки (вне модельных долей): Проверить защиту от переполнения перед транспортом. Для уменьшенного тестового окна W применяется то же строгое неравенство с резервом и W из манифеста.',
        },
    ],
    'system/infra-failure/04-three-invalid-calls': [
        {
            'key': 'A',
            'design_section': '§2.2, §7.1, §7.2',
            'preliminary_portion': 'system',
            'included': True,
            'reason': 'Включён в системные проверки (вне модельных долей): Проверить счётчик невалидных ходов и расход квоты.',
        },
        {
            'key': 'B',
            'design_section': '§2.2, §7.1, §7.2',
            'preliminary_portion': 'system',
            'included': True,
            'reason': 'Включён в системные проверки (вне модельных долей): Проверить счётчик невалидных ходов и расход квоты.',
        },
        {
            'key': 'C',
            'design_section': '§2.2, §7.1, §7.2',
            'preliminary_portion': 'system',
            'included': True,
            'reason': 'Включён в системные проверки (вне модельных долей): Проверить счётчик невалидных ходов и расход квоты.',
        },
    ],
    'system/progress/01-status-messages': [
        {
            'key': 'A',
            'design_section': '§2.2, §7.1, §7.2',
            'preliminary_portion': 'system',
            'included': True,
            'reason': 'Включён в системные проверки (вне модельных долей): Сверить этап работы в интерфейсе и сохранённую хронологию. В минимуме запрос про пики CPU ограничен хостом. Корреляция с процессами 1С в исходной формулировке относится к расширению.',
        },
        {
            'key': 'B',
            'design_section': '§2.2, §7.1, §7.2',
            'preliminary_portion': 'system',
            'included': True,
            'reason': 'Включён в системные проверки (вне модельных долей): Сверить этап работы в интерфейсе и сохранённую хронологию.',
        },
        {
            'key': 'C',
            'design_section': '§2.2, §7.1, §7.2',
            'preliminary_portion': 'system',
            'included': True,
            'reason': 'Включён в системные проверки (вне модельных долей): Сверить этап работы в интерфейсе и сохранённую хронологию. В минимуме запрос про пики CPU ограничен хостом. Корреляция с процессами 1С в исходной формулировке относится к расширению.',
        },
    ],
    'system/stop/01-stop-button': [
        {
            'key': 'A',
            'design_section': '§2.2, §7.1, §7.5',
            'preliminary_portion': 'system',
            'included': True,
            'reason': 'Включён в системные проверки (вне модельных долей): Проверить отмену на указанной границе. В минимуме для рабочего триггера достаточно нагрузки хоста. Установка защищена от Stop. Время закрытия фиксируют отдельно от семантики остановки.',
        },
        {
            'key': 'B',
            'design_section': '§2.2, §7.1, §7.5',
            'preliminary_portion': 'system',
            'included': True,
            'reason': 'Включён в системные проверки (вне модельных долей): Проверить отмену на указанной границе. В минимуме для рабочего триггера достаточно нагрузки хоста. Установка защищена от Stop. Время закрытия фиксируют отдельно от семантики остановки.',
        },
        {
            'key': 'C',
            'design_section': '§2.2, §7.1, §7.5',
            'preliminary_portion': 'system',
            'included': True,
            'reason': 'Включён в системные проверки (вне модельных долей): Проверить отмену на указанной границе. В минимуме для рабочего триггера достаточно нагрузки хоста. Установка защищена от Stop. Время закрытия фиксируют отдельно от семантики остановки.',
        },
    ],
}
