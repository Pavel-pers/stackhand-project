Карта владельцев рабочих документов Stackhand. Для каждой строки указаны область определения и связанные задачи исходного `refactor/index.md`. Ссылки ведут к действующим текстам в пространстве. Чтобы использовать чужой контракт, возьмите его определения у владельца. Вопрос об изменении передайте через реестр стыков. [Дизайн v0.4](https://github.com/Pavel-pers/stackhand-project/blob/dfce642a24a194bd2b0660eec7950277f1cf0d28/docs/design_doc.md) · [Исходный комплект](https://chatgpt.com/space/page_6b171fc67e708191af9f721f706698da) · [Запросы между секциями](https://chatgpt.com/space/page_2758ce5bb05c8191a76212785f4215cc)

# Владельцы и границы документов

## A · Агенты

| Документ | Что определяет владелец | Задачи |
|---|---|---|
| [arch-agents.md](https://chatgpt.com/space/page_8623eaafc2108191b19dcb35465722b7) | Два пользовательских пути, границы компонентов и срок жизни состояния | A01, A02, A07, A10 |
| [contracts/roles-context.md](https://chatgpt.com/space/page_13d5f7013b308191b154220936bcad9e) | Собранный вход для клиента инференса и открытые поля карточки для адаптера | A01, A02, A10, A11 |
| [contracts/tool-dispatch.md](https://chatgpt.com/space/page_b8ba402f0f84819199435798d948b714) | Допуск одного нативного действия, результат проверки и разрешение физической отправки | A03, A04, A05, A06, A07, A08, A09 |
| [contracts/graph-session.md](https://chatgpt.com/space/page_3cbf07c7e60c8191bf71b9e9b7b25d40) | Ввод и результат сессии, согласие на редакцию и исход добавления | A06, A09, A12, A18 |
| [design/graphs.md](https://chatgpt.com/space/page_038850c603648191989b4affb402b594) | Внутренние узлы и переходы, делегирование, передача осмотра, квоты ролей и примеры графов | A06, A07, A08, A09, A10, A11, A12, A17, A18 |
| [design/context-assembly.md](https://chatgpt.com/space/page_b853e9b57b9481918377243f4b80db92) | Порядок сообщений каждой роли, источник задачи и история отклонённых попыток | A02, A04, A06 |
| [design/validation-feedback.md](https://chatgpt.com/space/page_5720d070438c8191b7ae8e2d6ed2b839) | Выбор первой ошибки, путь поля, дословные шаблоны, причины и рекомендации для модели | A03, A04, A05 |
| [design/retry-loop.md](https://chatgpt.com/space/page_b81fbe4b5f2881919bb655fbb1213dd1) | Исправление моделью, результат исполнения, сетевой повтор и условия остановки | A04, A05, A06 |
| [design/prompts/orchestrator.md](https://chatgpt.com/space/page_18bea6a37d448191ab292a83c0bca48f) | Промпт оркестратора рабочего запроса, one-shot и контрпример | A13 |
| [design/prompts/local-agent.md](https://chatgpt.com/space/page_cc29edb7929081918f98e783f88e0dad) | Промпт локального агента и завершение поручения | A14 |
| [design/prompts/inspector.md](https://chatgpt.com/space/page_32359198ba1481919612c78ff49ea785) | Промпт инспектора, сверка факта и вопрос пользователю | A15 |
| [design/prompts/curator.md](https://chatgpt.com/space/page_00e0d1ed82c481919f6fe551458b61fd) | Промпт куратора, различимость и карточка | A16 |

## Контракты, которые предоставляет группа A

Реализующая группа A отвечает за поведение на перечисленных границах. Входные схемы ручек определяет H, типы клиента модели — I, публичный API, журнал и хранение — U. Для E наблюдения доступны через события и результаты, опубликованные этими компонентами.

| Что предоставляет A | Потребитель | Какое наблюдение связывает стороны | Где определено |
|---|---|---|---|
| Вход роли для клиента инференса | I получает подготовленный A `ModelInput` | Поля и схемы соответствуют роли. История другого запуска, SSH-ключ и чужой thinking исключены. | [roles-context.md](https://chatgpt.com/space/page_13d5f7013b308191b154220936bcad9e) |
| Поля карточки | Адаптер U | Одна редакция содержит имя, краткое описание, теги осмотра и краткое описание для каждого тега. | [roles-context.md](https://chatgpt.com/space/page_13d5f7013b308191b154220936bcad9e) |
| Допуск нативного действия | На входе — ответ I и схемы H. Результат используют исполнитель, журнал U и оценка E. | Можно различить ошибку формы, отказ до исполнения и предметную ошибку исполненной ручки. | [tool-dispatch.md](https://chatgpt.com/space/page_b8ba402f0f84819199435798d948b714) |
| Допуск к физической отправке | Клиент I | Начатая попытка учитывается ровно один раз. Повтор запрашивает новый допуск, предзапросный отказ не расходует отправку. | [tool-dispatch.md](https://chatgpt.com/space/page_b8ba402f0f84819199435798d948b714) |
| Ввод и результат сессии | Адаптер U | Ответ относится к текущему ожиданию. Точный повтор принятой команды даёт прежнюю квитанцию в живом процессе. | [graph-session.md](https://chatgpt.com/space/page_3cbf07c7e60c8191bf71b9e9b7b25d40) |
| Согласие на редакцию и исход добавления | Установщик H, хранилище и адаптер U | Для принятой редакции разрешено одно начало установки. `added` требует `ready` своей операции и подтверждённой записи. | [graph-session.md](https://chatgpt.com/space/page_3cbf07c7e60c8191bf71b9e9b7b25d40) |

## H · Ручки и тулкиты

| Документ | Что определяет владелец | Задачи |
|---|---|---|
| [arch-handles.md](https://chatgpt.com/space/page_b3b8f64c9c548191a6155edc0686b1dc) | Путь от доступного тега до проверяемого факта на хосте | H01, H03, H07, H15 |
| [contracts/handles.md](https://chatgpt.com/space/page_05935cdd5fcc81918bb37a05342fc633) | Имена и параметры A/B/insp, семантика времени, обёртка, предметные ошибки и примеры | H01, H02, H03, H06, H11, H12 |
| [contracts/toolkit-lifecycle.md](https://chatgpt.com/space/page_bb01cf7c88748191a326f2537065323c) | Preflight, поддерживаемые теги, установка, проверка, отмена до старта, откат, удаление | H04, H05, H13, H14 |
| [contracts/observation-source.md](https://chatgpt.com/space/page_0eab7ddbb6f08191896217819307c929) | Вход для ручек и генератора E. Формат JSONL, идентичность источника, время и охват наблюдений. | H07, H08, H15 |
| [design/telegraf-profiles.md](https://chatgpt.com/space/page_4258ba0e4df481918025747e6df3e47a) | Источник, input, интервал, файл, вид ротации, доступная история и версия | H05, H07, H08, H13, H15 |
| [design/handle-implementations.md](https://chatgpt.com/space/page_920e83bd99ac8191b759bbd700f10a86) | Получение и проверка данных, Python-сводки для 21+3 рабочих и 12 инспекторских ручек | H04, H08, H09, H10, H11, H12, H15 |
| [design/prompts/handle-descriptions.md](https://chatgpt.com/space/page_87e554b5a6088191af8310db8e886a21) | Стиль описания назначения и аргументов ручек, примеры. Значения берутся из каталога | H06 |
| [design/handle-argument-errors.md](https://chatgpt.com/space/page_bad3f4e7f8688191840aa318c3ac4091) | Проверки значений после допуска для всех ручек, точные `comment` и `example`, исправление без подмены цели. | H01, H02, H06, H10, H11, H12 |

## I · Инференс

| Документ | Что определяет владелец | Задачи |
|---|---|---|
| [arch-inference.md](https://chatgpt.com/space/page_18d85ae82e2481918358d58773c329f1) | Граница движка, контекстное окно и сравнение моделей | I01, I04, I09, I12 |
| [contracts/inference-client.md](https://chatgpt.com/space/page_875cbe083e988191af3f957a461abdbe) | Сообщения, tool calls, thinking, учёт реальных попыток, ошибки и метаданные | I01, I02, I03, I05, I06, I07, I08 |
| [design/ollama-baseline.md](https://chatgpt.com/space/page_58849c1d865081918041b1b468edfef0) | Проверки сборки, токенизатор, эмпирические длины, лимиты и основания ADR 008 | I04, I05, I09, I10, I11, I12 |

## U · Интерфейс и наблюдаемость

| Документ | Что определяет владелец | Задачи |
|---|---|---|
| [arch-interface-obs.md](https://chatgpt.com/space/page_c862dff252e88191aab8ee8529f14ecf) | Оба пользовательских пути и размещение данных в двух средах | U01, U06, U12, U15 |
| [contracts/server-record.md](https://chatgpt.com/space/page_18f130c982ac8191bd3f693947b89a88) | Семь полей и дата, хранение, проекции, момент записи и исход удаления | U01, U07, U09, U10 |
| [contracts/session-api.md](https://chatgpt.com/space/page_e3b0ebc15e248191b59f22bf51d6dcb3) | REST для списка и просмотра сервера, протокол чата, ввод, SSE и история | U03, U04, U08, U11 |
| [contracts/journal.md](https://chatgpt.com/space/page_ea71267957c48191beae45fd38a73a5c) | События, корреляция, подмены, поля для SLI и данные replay | U02, U05, U13, U14 |
| [design/screens.md](https://chatgpt.com/space/page_55844032c6288191bf73da0110701af5) | Форма, карточка, список и просмотр серверов, рабочий и закрытый чат, индикация | U06, U07, U08, U10, U11 |
| [design/operations.md](https://chatgpt.com/space/page_b5aa4eeed7a08191a4cdeabd306ef6e0) | Развёртывание одного процесса, SSH-туннель, стендовые трейсы, SQL для SLI и пилот | U12, U13, U14, U15 |
| [design/frontend-shell.md](https://chatgpt.com/space/page_2b7065402ddc81918ade5592c5a183f9) | Оболочка, навигация, клавиатура, замена и адаптивный вид | U06, U07, U08 |
| [design/frontend-chat.md](https://chatgpt.com/space/page_84ea81a9541881919563e4ea6ebcdf9a) | Запрос, уточнения, продолжение, обратная связь и архив | U06, U11 |
| [design/frontend-servers.md](https://chatgpt.com/space/page_9aeb7aaf55a48191a1ea528894d40383) | Реестр, удаление, форма, карточка, редакции и установка | U07, U08, U09, U10 |
| [design/frontend-state.md](https://chatgpt.com/space/page_b81d3674f66881919a6e98d1f49c9ea0) | Действия React-клиента по REST, снимку и событиям SSE | U03, U04, U06, U08 |
| [design/frontend-scenarios.md](https://chatgpt.com/space/page_427bea0c68c88191810ca7dd2fbb6d82) | Проверка по восьми HTML, обеим веткам S06 и сквозным переходам | U06, U07, U08, U10, U11, U15 |

## E · Eval

| Документ | Что определяет владелец | Задачи |
|---|---|---|
| [arch-eval.md](https://chatgpt.com/space/page_b0e24b4385148191bf991986af966e53) | Уровни проверки, порции набора и решение о выпуске | E01, E05, E15, E18 |
| [contracts/eval-case.md](https://chatgpt.com/space/page_69fce84d9a648191b5542dd5d5028e65) | Постановка, фикстуры, порция, варианты, такты, цепочка и ожидаемые результаты | E01, E02, E03, E04, E05, E11, E13 |
| [contracts/eval-results.md](https://chatgpt.com/space/page_622159eeb7948191a6dd9926074de475) | Знаменатели метрик, рубрики, манифест, отчёт и правило регрессии | E06, E12, E16, E17, E18 |
| [design/sandbox.md](https://chatgpt.com/space/page_5a42ef1dcaa081919c8c89b762daa032) | Образы, засевы, синтетическая история, реальные события, очистка и сбор журнала | E07, E08, E09, E10, E14 |
| [design/runner.md](https://chatgpt.com/space/page_fe3aa3a2ffa08191a2a8e0c26cca137e) | Один CLI, генератор, скриптовый пользователь, 7 цепочек, replay и выпуск | E04, E05, E11, E12, E13, E14, E15, E16, E17, E18 |
| [design/prompts/judge.md](https://chatgpt.com/space/page_6db08905cf708191ae12e6cb1b7bd6aa) | Версионируемые инструкции стендового судьи и примеры бинарного вердикта | E06 |

## Общий чат · авторы

| Документ | Что определяет владелец | Задачи |
|---|---|---|
| [decisions.md](https://chatgpt.com/space/page_9d333d3a2c0c8191996f9161a8ee852f) | Журнал принятых решений проработки со ссылкой на §4.6 и замещаемое решение | I12, E18 |
| [TRACE.md](https://chatgpt.com/space/page_298ad6bbc970819183362000c74d499d) | Решение, требование, изменившийся документ, задача и приёмочный тест | E15, E18 |

# Какие контракты использует группа A

Автор записи — группа A. Архитектура описывает два пользовательских пути, контракты задают внешние границы, а дизайн — внутренние переходы и выбор действий ролей. Эти определения нужны U для интерфейса и E для ожидаемых исходов. Для следующих вопросов группа A использует определения смежных владельцев. Задачи, зависимости и ожидания от других групп собраны на [рабочей странице A](https://chatgpt.com/space/page_070f9446845c8191b330dd718724eb3e). Основания выбора и протоколы приёмки находятся в [материалах группы](https://chatgpt.com/space/page_631762ead350819187063de353c1eab5).

| Вопрос A | Документ владельца | Где используется у A |
|---|---|---|
| Какие данные получает роль и что видит инженер при ожидании или ошибке записи? | [U · Запись сервера](https://chatgpt.com/space/page_18f130c982ac8191bd3f693947b89a88), [U · API сессии](https://chatgpt.com/space/page_e3b0ebc15e248191b59f22bf51d6dcb3), [U · Журнал](https://chatgpt.com/space/page_ea71267957c48191beae45fd38a73a5c) | Проекции, interrupt/resume, наблюдаемый результат. |
| Какая ручка доступна роли, что она возвращает и когда установка допускает запись? | [H · Ручки](https://chatgpt.com/space/page_05935cdd5fcc81918bb37a05342fc633), [H · Описания для модели](https://chatgpt.com/space/page_87e554b5a6088191af8310db8e886a21), [H · Установка](https://chatgpt.com/space/page_bb01cf7c88748191a326f2537065323c) | Выбор действия, две роли чтения, исход установки. |
| Что считается попыткой обращения к модели, как вернуть результат вызова и учитывать окно? | [I · Клиент инференса](https://chatgpt.com/space/page_875cbe083e988191af3f957a461abdbe) | Сборка контекста и диспетчеризация. |
| Как предъявить сценарий и его наблюдаемый исход для приёмки? | [E · Постановка](https://chatgpt.com/space/page_69fce84d9a648191b5542dd5d5028e65), [E · Контракт результата](https://chatgpt.com/space/page_622159eeb7948191a6dd9926074de475) | Контрольные сценарии графов и ролевых промптов. |