# Предложение следующего эксперимента (§8.2)

- **Эксперимент назначен:** `да`
- **Реализован в E18:** `нет` (`implemented=False`)
- **Основание:** Наблюдаются подтверждённые нарушения или недостигнутые цели §3.1; предложены однофакторные кандидаты §8.2 для выбора авторами.

## 1. Ограничение формата вызова / constrained decoding (§8.2 #2)
- **Один фактор (`factor_count=1`):** `constrained_decoding`
- **Целевая метрика:** `fmt-json`
- **Исходное наблюдение:** `{"run_id": "e17-qwen38-27b", "metric": "fmt-json", "observed_value": 0.94, "target": 0.99, "absolute_alert": 0.97, "all_affected_candidates": [{"run_id": "e17-qwen38-27b", "metric": "fmt-json", "observed_value": 0.94, "target": 0.99, "absolute_alert": 0.97}, {"run_id": "e17-qwen38-27b", "metric": "fmt-schema", "observed_value": 0.94, "target": 0.99, "absolute_alert": 0.97}, {"run_id": "e17-qwen36-35b-a3b-r38", "metric": "fmt-json", "observed_value": 0.908791, "target": 0.99, "absolute_alert": 0.97, "confirmed_only": true, "numerator": 827, "evaluated": 910}, {"run_id": "e17-qwen36-35b-a3b-r38", "metric": "fmt-schema", "observed_value": 0.906593, "target": 0.99, "absolute_alert": 0.97, "confirmed_only": true, "numerator": 825, "evaluated": 910}]}`
- **Протокол до/после:** `stackhand-eval` (тот же runner, изменение конфигурации `constrained_decoding=enabled`, 5 повторов, те же seed)

## 2. Английские инструкции ролей с сохранением русских ответов пользователю (§8.2 #3)
- **Один фактор (`factor_count=1`):** `english_instructions_with_russian_replies`
- **Целевая метрика:** `cur-conflict`
- **Исходное наблюдение:** `{"run_id": "e17-qwen38-27b", "primary_trigger": {"run_id": "e17-qwen38-27b", "metric": "cur-conflict", "observed_value": 0.75, "target": 0.9, "absolute_alert": 0.8}, "all_unmet_russian_targets": [{"run_id": "e17-qwen38-27b", "metric": "cur-conflict", "observed_value": 0.75, "target": 0.9, "absolute_alert": 0.8}, {"run_id": "e17-qwen38-27b", "metric": "e2e", "observed_value": 0.0, "target": 0.9, "absolute_alert": 0.8}, {"run_id": "e17-qwen38-27b", "metric": "insp-clarify", "observed_value": 0.6666666666666666, "target": 0.9, "absolute_alert": 0.8}, {"run_id": "e17-qwen38-27b", "metric": "judge-local-answer", "observed_value": 0.0, "target": 0.95, "absolute_alert": 0.9}, {"run_id": "e17-qwen38-27b", "metric": "local-wrong-addressee", "observed_value": 0.0, "target": 0.9, "absolute_alert": 0.8}, {"run_id": "e17-qwen38-27b", "metric": "orch-agent-choice", "observed_value": 0.6, "target": 0.95, "absolute_alert": 0.9}, {"run_id": "e17-qwen38-27b", "metric": "orch-not-in-scope", "observed_value": 0.6, "target": 0.9, "absolute_alert": 0.8}]}`
- **Протокол до/после:** `stackhand-eval` (тот же runner, изменение конфигурации `prompt_language=en_instructions_ru_replies`, 5 повторов, те же seed)

## 3. Запасные модели Gemma 4 31B / T-pro-it-2.0 (§8.2 #4)
- **Один фактор (`factor_count=1`):** `fallback_model_candidate`
- **Целевая метрика:** `cur-conflict`
- **Исходное наблюдение:** `{"both_qwen_failed_russian": true, "failed_candidates": [{"run_id": "e17-qwen38-27b", "below_section_3_1_alerts": [{"metric": "cur-conflict", "value": 0.75, "absolute_alert": 0.8}, {"metric": "e2e", "value": 0.0, "absolute_alert": 0.8}, {"metric": "insp-clarify", "value": 0.6666666666666666, "absolute_alert": 0.8}, {"metric": "judge-local-answer", "value": 0.0, "absolute_alert": 0.9}, {"metric": "local-wrong-addressee", "value": 0.0, "absolute_alert": 0.8}, {"metric": "orch-agent-choice", "value": 0.6, "absolute_alert": 0.9}, {"metric": "orch-not-in-scope", "value": 0.6, "absolute_alert": 0.8}]}, {"run_id": "e17-qwen36-35b-a3b-r38", "below_section_3_1_alerts": [{"metric": "cur-conflict", "value": 0.7142857142857143, "absolute_alert": 0.8}, {"metric": "e2e", "value": 0.1388888888888889, "absolute_alert": 0.8}, {"metric": "insp-clarify", "value": 0.2857142857142857, "absolute_alert": 0.8}, {"metric": "judge-local-answer", "value": 0.07692307692307693, "absolute_alert": 0.9}, {"metric": "local-wrong-addressee", "value": 0.0, "absolute_alert": 0.8}, {"metric": "orch-agent-choice", "value": 0.6, "absolute_alert": 0.9}, {"metric": "orch-clarify-A", "value": 0.3333333333333333, "absolute_alert": 0.8}, {"metric": "orch-clarify-B", "value": 0.6666666666666666, "absolute_alert": 0.8}, {"metric": "orch-not-in-scope", "value": 0.6, "absolute_alert": 0.8}]}]}`
- **Протокол до/после:** `stackhand-eval` (тот же runner, изменение конфигурации `model_profile=gemma4-31b_or_t-pro-it-2.0`, 5 повторов, те же seed)

