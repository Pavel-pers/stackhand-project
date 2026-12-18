# Wave `I-12` — Живая 4-ролевая верификация `O-02-T09` TTFT на стенде Ollama `0.40.21` + Phoenix `22.3.0`

- **Статус (`overall_passed`):** `True` (`roles=4/4`, `faults=4/4`, `phoenix=4/4`)
- **Выполнено (UTC):** `2026-12-18T21:34:57.494887Z` → `2026-12-18T21:38:44.017124Z` (`226.522 s`)
- **Run / Series ID:** `7d0b824dc2` / `o02-t09-live-7d0b824dc2`
- **Стенд (`U12`):** `env=eval`, `batch=1` (строго последовательный прогон), `ollama=http://127.0.0.1:11434`, `phoenix_otlp=http://127.0.0.1:6006/v1/traces`
- **Параметры генерации:** `model=stackhand-qwen38-27b:q8`, `seed=42`, `think='low'`, `num_ctx=65536`, `num_predict=8192`, `temperature=1.0`, `top_p=0.95`, `top_k=20`, `stream=False`

## 1. Идентичность стенда и размещение в VRAM (L40)

- **Ollama `/api/version`:** `0.40.21` (ожидалось `0.40.21`, match=`True`)
- **Тег и дайджест (`/api/tags`):** `stackhand-qwen38-27b:q8`, digest `fc2c2411d9ff75b1c256321f77b6bbfd0a6048cb44fe19b2fba4d959d94d486b` (match=`True`, runner=`llamacpp`)
- **VRAM (`/api/ps`):** `size_vram=31912288583` / `size=31912288583` байт (`29.72` / `29.72` GiB, `cpu_offload_bytes=0`, `full_vram_fit=True`, `context_length=65536`)
- **Arize Phoenix `/healthz`:** HTTP `200`, версия `22.3.0`, healthy=`True`
- **Ожидаемый контракт TTFT:** `clock=linux_clock_monotonic`, `measurer=ollama_0.40.21_llamacpp_b12973_v1`

## 2. 4-ролевой паритет Control vs TTFT-Instrumented (`build_i10_four_role_reference_inputs`)

| Role | Local / Server Tokens | HTTP | `body_sha256` Match | Control Leak | `ttft_ms` (`ttft_ns`) | `prompt_eval_ms` | `elapsed_ms` | Thinking (C/I) | Tool Call Arg Types (Control → Instrumented) | Eval Tok (C/I) | Phoenix Span | Passed |
|---|---:|---:|---|---|---:|---:|---:|---|---|---:|---|---|
| `orchestrator` | `2881 == 2881` (drift=0) | `200/200` | `True` | `0` | `257.766` (`257765750`) | `238.653` | `18246.930` | `True/True` (600/600 ch) | `delegate(server-name:str, prompt:str)` (exact) | `404/404` | `True` | **`True`** |
| `local_agent` | `7317 == 7317` (drift=0) | `200/200` | `True` | `0` | `221.903` (`221902933`) | `199.692` | `11320.977` | `True/True` (267/267 ch) | `host.load_peaks(resource:str, threshold_pct:int, window:dict)` (exact) | `235/235` | `True` | **`True`** |
| `inspector` | `3138 == 3138` (drift=0) | `200/200` | `True` | `0` | `204.156` (`204155554`) | `191.631` | `13764.554` | `True/True` (550/550 ch) | `insp.hardware(dict); insp.os_packages(dict); insp.services_processes(dict); insp.ports(dict); insp.volumes(dict); insp.scheduler(dict); insp.backup_jobs(dict); insp.path_check(path:str); insp.account_rights(dict)` (exact) | `298/298` | `True` | **`True`** |
| `curator` | `1929 == 1929` (drift=0) | `200/200` | `True` | `0` | `201.085` (`201084789`) | `190.507` | `20017.271` | `True/True` (1200/1200 ch) | `QA(question:str)` (exact) | `450/450` | `True` | **`True`** |

### Детали `CLOCK_MONOTONIC` и SQLite `JournalStore` (Step B)

| Role | `attempt_id` | `ttft_start_monotonic_ns` | `ttft_first_token_monotonic_ns` | `ttft_ns` | `ttft_clock` | `ttft_measurer` | SQLite Round-Trip | `trace_id` (prefix) | `span_id` |
|---|---|---:|---:|---:|---|---|---|---|---|
| `orchestrator` | `att-ee8d66aaf6d79766eacb26f48e1959fc` | `248569796225` | `248827561975` | `257765750` | `linux_clock_monotonic` | `ollama_0.40.21_llamacpp_b12973_v1` | `True` | `c8018caaa498…` | `3598ea6b2c1db184` |
| `local_agent` | `att-cce78fb642d34d57ffbb876302876dd9` | `283069980954` | `283291883887` | `221902933` | `linux_clock_monotonic` | `ollama_0.40.21_llamacpp_b12973_v1` | `True` | `a900b7099eb2…` | `51d5975356d9d372` |
| `inspector` | `att-ae511e5efadc3bbcc4727429ea5af793` | `311342057384` | `311546212938` | `204155554` | `linux_clock_monotonic` | `ollama_0.40.21_llamacpp_b12973_v1` | `True` | `5c7961434a2a…` | `024216fea6438d58` |
| `curator` | `att-22dc50c1fa87bcd480b054c71e3700bb` | `347669495099` | `347870579888` | `201084789` | `linux_clock_monotonic` | `ollama_0.40.21_llamacpp_b12973_v1` | `True` | `4493869ebb69…` | `215f893043e30b9e` |

## 3. Живые негативные fault-injection проверки (`O-02-T09`, 4 режима на реальных HTTP 200 ответах L40)

| Fault Mode | Target Header | Upstream All-5 TTFT (`ms`) | HTTP | Parsed `ttft_ns` | `ttft_missing_reason` | Real `prompt_eval_ms` / `total_ms` (no subst.) | SQLite Persisted | Passed |
|---|---|---:|---:|---|---|---:|---|---|
| `fault_missing_first_token_mark` | `X-Stackhand-Ttft-First-Token-Monotonic-Ns` (`strip`) | `True` (`464.422`) | `200` | `None` | `missing_first_token_mark` | `180.436` / `17170.436` | `True` | **`True`** |
| `fault_missing_start_mark` | `X-Stackhand-Ttft-Start-Monotonic-Ns` (`strip`) | `True` (`202.870`) | `200` | `None` | `missing_start_mark` | `183.692` / `16944.195` | `True` | **`True`** |
| `fault_mismatched_attempt_id` | `X-Stackhand-Attempt-Id` (`replace`) | `True` (`185.240`) | `200` | `None` | `attempt_id_mismatch` | `174.702` / `16975.879` | `True` | **`True`** |
| `fault_incompatible_clock` | `X-Stackhand-Ttft-Clock` (`replace`) | `True` (`185.333`) | `200` | `None` | `incompatible_clock` | `173.812` / `16914.950` | `True` | **`True`** |

## 4. Верификация индексации спанов в Arize Phoenix и сводка SQLite

- **Phoenix REST (`/v1/projects/default/spans`):** `query_ok=True`, `traces=4/4`, `spans=4/4`, `poll_rounds=1`, `passed=True`
- **События SQLite `JournalStore`:** `{"model.finished": 8, "model.started": 8, "session.closed": 8, "session.opened": 8}`
- **Санитизация:** отчёт проверен через `assert_artifact_clean` — 0 сырых текстов промптов/thinking/аргументов, 0 публичных IP, 0 персональных локальных путей, 0 SSH-ключей и секретов.
