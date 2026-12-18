# Планы реализации

В семи группах 45 фаз. Внутри каждой строки задания идут по порядку. Номера задач в [декомпозиции](decomposition.md) указывают на требования. Например, U01 и U02 входят в одну фазу U-P1.

| Группа и план | Задачи | Файлы фаз |
|---|---|---|
| [A · Агенты и оркестрация](A/README.md) | [A01–A18](decomposition.md#a) | [A-01](A/A-01.md) · [A-02](A/A-02.md) · [A-03](A/A-03.md) · [A-04](A/A-04.md) · [A-05](A/A-05.md) · [A-06](A/A-06.md) · [A-07](A/A-07.md) |
| [H · Ручки и тулкиты](H/README.md) | [H01–H15](decomposition.md#h) | [H-P1](H/H-P1.md) · [H-P2](H/H-P2.md) · [H-P3](H/H-P3.md) · [H-P4](H/H-P4.md) · [H-P5](H/H-P5.md) · [H-P6](H/H-P6.md) · [H-P7](H/H-P7.md) |
| [I · Инференс](I/README.md) | [I01–I12](decomposition.md#i) | [I-1-native](I/I-1-native.md) · [I-2-context](I/I-2-context.md) · [I-3-turn](I/I-3-turn.md) · [I-4-scripted](I/I-4-scripted.md) · [I-5-stand](I/I-5-stand.md) · [I-6-baseline](I/I-6-baseline.md) |
| [U · Интерфейс и наблюдаемость](U/README.md) | [U01–U15](decomposition.md#u) | [U-P1](U/U-P1.md) · [U-P2](U/U-P2.md) · [U-P3](U/U-P3.md) · [U-P4](U/U-P4.md) · [U-P5](U/U-P5.md) · [U-P6](U/U-P6.md) · [U-P7](U/U-P7.md) |
| [E · Оценка и песочницы](E/README.md) | [E01–E18](decomposition.md#e) | [E-F01](E/E-F01.md) · [E-F02](E/E-F02.md) · [E-F03](E/E-F03.md) · [E-F04](E/E-F04.md) · [E-F05](E/E-F05.md) · [E-F06](E/E-F06.md) · [E-F07](E/E-F07.md) |
| [S · Песочница Stackhand](S/README.md) | S01–S12 | [S-P1](S/S-P1.md) · [S-P2](S/S-P2.md) · [S-P3](S/S-P3.md) · [S-P4](S/S-P4.md) |
| [O · Наблюдаемость и разбор провалов](O/README.md) | [O-01–O-07](decomposition.md#o) | [O-01](O/O-01.md) · [O-02](O/O-02.md) · [O-03](O/O-03.md) · [O-04](O/O-04.md) · [O-05](O/O-05.md) · [O-06](O/O-06.md) · [O-07](O/O-07.md) |

## Межгрупповые зависимости

- [Стыки групп](decomposition.md#handovers) и [порядок интеграции](decomposition.md#order) показывают, какие результаты нужны соседям.
- [Протокол E07 и H05](../evaluation/installation-probe.md) связывает подготовку образа с замером установки.
- [Карта проверок U](U/README.md#карта-приёмочных-проверок) связывает 15 задач с 104 проверками. Для интерфейса используйте [макеты S00–S07](../mockups/README.md).

[Как выдать задание](../START.md) · [Карта канона](../canon/README.md) · [Документация](../README.md)
