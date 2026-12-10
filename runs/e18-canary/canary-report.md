# Release Canary — `e18-canary`

- **Статус canary:** `ready_for_author_release_decision`
- **Релиз заблокирован (`release_blocked`):** `False`
- **Незавершённость canary (`canary_incomplete`):** `False`
- **Статус выбора модели ADR 008:** `pending_authors`
- **Автоматический откат (`auto_rollback`):** `False`

## 1. Системный набор (`system`, E11)
- **Итого:** 40/40 passed, failed=0, incomplete=0
- **Блокировка выпуска по `system`:** `False`

## 2. Ворота сбоя установки (`clean` vs `residual`, Group H `toolkit_owned_file_inventory`)
- **Опись Group H:** предоставлена=`True`, канонических путей=`34`
- **Вариант `clean`:** проверен=`True`, пройден=`True`, чистота доказана=`True`, остатки=`[]`
- **Вариант `residual`:** проверен=`True`, диагностика подтверждена=`True`, удержанный путь=`/etc/telegraf/telegraf.d/stackhand.conf`, доказывает чистый откат=`False`, снимает провал clean=`False`

## 3. Регрессионная самопроверка пакета E (отдельно от долей качества кандидата)
- **Отделена от качества кандидатов:** `True`
- **Все проверки пакета E пройдены:** `True`
- **Отбор датасета (E15):** `{'ok': True, 'tree_ok': True, 'active_leaves': 203, 'active_variants': 290}`
- **Привязка версий и целостность digest:** `{'ok': True, 'manifest_ok': True, 'manifest_missing_fields': [], 'manifest_errors': [], 'single_digest_ok': True, 'digest_violations': []}`
- **Воспроизводимость долей и сигналов:** `{'ok': True}`
- **Примечание:** Результаты регрессионной самопроверки пакета E показаны отдельно от долей качества кандидата: низкая доля качества при верном измерении сама по себе не означает дефект пакета E.

## 4. Связь с циклами baseline E17 и ручной сверкой первого прохода
- **decision_status:** pending_authors
- **post_adr008_full_model_canary_note:** После фиксации выбора модели авторами в ADR 008 потребуется финальный прогон выбранной модели на полном применимом наборе + повтор ручной сверки первого прохода.
- **e17_qwen36_35b_a3b_r38:** `{"coverage": "215/215 Repeat 1", "root_first_pass_manual_audit": "PASSED (133/133 verdicts, 0 empty materials)", "summary_path": "runs/e17-qwen36-35b-a3b-r38/summary.json", "spot_check_path": "runs/e17-qwen36-35b-a3b-r38/judge-spot-check-r1.md"}`
- **e17_qwen38_27b:** `{"coverage": "60/215 whole-leaf Repeat 1 checkpoint", "root_first_pass_manual_audit": "PASSED (33/33 verdicts, 0 empty materials)", "summary_path": "runs/e17-qwen38-27b/summary.json", "spot_check_path": "runs/e17-qwen38-27b/judge-spot-check-r1.md"}`
- **toolkit_inventory_canonical_paths:** 34
- **h05_live_clean_probe_rollback_proof:** runs/h05-clean-probe/t06-fault-rollback.json (cleanup_verdict=clean, total_changes=0)
- **e17_post_run_stand_cleanup_audit:** runs/e17-stand-cleanup-audit.json (6/6 Stand I clean)

