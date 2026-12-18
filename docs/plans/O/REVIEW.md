# Протокол ревью и опытов по модулям группы O

[План группы O](README.md) · [Переиспользование](REUSE.md) · [Выбор OSS](OSS.md)

Настоящий файл фиксирует локальные проверки интеграции и приёмки модулей группы O в репозитории Stackhand (исходный внешний протокол предпланового ревью в поставке планов отсутствовал и заменён проверяемыми протоколами в репозитории и отчётах контрольных точек `journals/root/checkpoints.md`).

<a id="oss-probes"></a>

## Локальные опыты и сверки OSS

Результаты проверок прототипов из [OSS.md](OSS.md) (категория «Проверить»: `01c arize-phoenix-client`, `02e llama.cpp/Ollama TTFT`, `02f nvidia-ml-py`, `03f pytest-testinfra`, `04d bagit`, `05b AG Grid Community`, `06a RapidFuzz`) и контрпримеров `O-06` (сверка уникальности `(test_id, variant, repeat)` и двусторонний `EXCEPT` в SQLite) фиксируются в журналах группы O ([journals/O/decisions.md](../../../journals/O/decisions.md), [journals/O/progress.md](../../../journals/O/progress.md)) и в автоматических тестах `pytests/` соответствующих фаз.
