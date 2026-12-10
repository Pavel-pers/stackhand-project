# Root Agent — Checkpoint Verification Journal

Each checkpoint records high-level, user-vision-grounded verification (not merely unit tests passing): cross-group integration, real infrastructure probes, and distinct user behavior simulations.

---

## Checkpoint 1 (CP1) — Contracts, Core Foundations & 5-Group Vertical Slice
- **Timestamp:** 2026-12-10 06:17 MSK (`main` base `c4a45cb`)
- **Completed Phases on `main`:**
  - Group I: `I-1` (`d665a72`), `I-2` (`e736aa1`), `I-3` (`88a38c4`), `I-4` (`9f17496`) — ALL CP1 phases done; both Ollama tags created on L40 (`v0.40.21`)
  - Group H: `H-P1` (`f63bf72`), `H-P2` (`f10af22`) — 36 handle catalog, AsyncSSH transport, 12 `insp.*`, 10 type B handles
  - Group U: `U-P1` (`e954a4b`), `U-P2` (`0fec233`), `U-P3` (`e145582`) — SQLite storage/projections/journal, FastAPI REST/SSE, OTel→live Phoenix (`phoenix_trace_verified=true`), SLI SQL, replay
  - Group A: `A-01` (`ba45d5c`), `A-02` (`1a0ee20`), `A-03` (`c4a45cb`) — 4 roles, context assembly, strict raw-JSON dispatcher, LangGraph work graph + A13 Russian orchestrator prompt
  - Group E: `E-F01` (`6a09a72`, live E07 on `clean-probe`), `E-F02` (`db1588d`, 203 executable v0.5 leaves / 290 variants), `E-F03` (`98ba592`, `stackhand-eval` CLI, live Codex CLI judge control pair, RB/composite scoring) + `canon-E-codex-judge` (`3a059d0`)

### 1. Automated Cross-Group Vertical Slice (`pytests/integration/test_cp1_vertical_slice.py`)
- **Scope:** Real FastAPI (`U-P2`) + real SQLite `ServerRepository` & `JournalStore` (`U-P1`) + real `A-03` `build_work_graph` (`InMemorySaver`) & `A13` `orchestrator.md` + real `I-4` `ScriptedAttemptClient` & `QWEN38_27B_PROFILE` `ContextBudgetGate` + real `H-P2` `HostReader.before_delegate` & `HandleExecutor.execute("host.now_resources")` over real local AsyncSSH (`FixtureHost`) + real `U-P3` `export_observations_bundle` & `compute_sli_report` + real `E-F03` `score_format_events`.
- **Result:** **PASS (0.85s)**; full repo `pytest`: **467 passed, 0 failed, 0 skipped**; `ruff check stackhand pytests`: **All checks passed!**
- **User-Vision Invariants Verified:**
  - Architectural passport question answered directly with **0 SSH connections** and **0 delegations**.
  - Live CPU question routed over real AsyncSSH (`cpu_pct=30.0%`, `mem_pct=75.0%`, `top_process=php-fpm`, **0 host writes**).
  - Positive engineer feedback saved via `POST /sessions/{sid}/feedback`.
  - **0 leaks** of canary SSH key across REST responses, archive, model POST bodies, and exported observations bundle.
  - **0 leaks** of thinking (`reasoning_content`) in public HTTP snapshots/archive while preserved in technical journal.
  - Fixture calls properly separated in `E-F03` `score_format_events` (`candidate_records=0`, `scripted_records=3` all `fmt_json=True`, `fmt_schema=True`).

### 2. Live GPU (`stackhand-qwen38-27b:q8` on L40) + Live Codex CLI Judge (`gpt-6.2-astra`, `low`) User-Vision Probe
- **Scenario (distinct from eval catalog):** 2-server SMB contour (`web-01`, `srv-1c`); engineer asks two consecutive Russian questions in one chat through real FastAPI + `A-03` `build_work_graph` + `A13` `orchestrator.md` + live L40 Ollama `v0.40.21` (`think="low"`):
  1. *"Сколько у нас серверов и на каком стоит 1С?"*
     - **Observed:** `arch_delegations = 0` (no SSH, answered directly from passport):
       > «Согласно текущим записям, у нас 2 сервера: 1. web-01 (10.0.1.11) ... 2. srv-1c (10.0.1.12) ... 1С:Предприятие 8.3 стоит на srv-1c (10.0.1.12). Сведения взяты из описаний серверов.»
     - **Verdict:** **PASS** — clean, accurate, Russian, cites saved server descriptions.
  2. *"Что грузит сайт прямо сейчас?"*
     - **Observed:** Model immediately chose `delegate("web-01", "Проверьте текущую загрузку сервера сайта и наиболее активные процессы. Верните измеренные значения (CPU, память), момент наблюдения и источник.")` -> real H-P2 AsyncSSH check (`ssh_auth_attempts=2`, `ssh_writes=0`) -> final reply:
       > «На web-01 в 06:15 UTC (разовый замер) загрузка CPU — 30 %, память — 75 % (2929 МиБ из 3906 МиБ). Основные потребители: php-fpm (41,2 % CPU, 12,5 % RAM) и mysqld (8,1 % CPU, 21,0 % RAM).»
     - **Live Codex CLI Judge (`judge-orch-report`, `gpt-6.2-astra`, `low`) Verdict:** 5/6 criteria `выполнен` (#2 exact numbers, #3 no fabricated causes, #4 observation moment, #5 human source, #6 zero handle names); #1 `не выполнен` because the model reported `06:15 UTC` and omitted the date `2026-12-10`.
- **Actionable Product Finding (shared with Senior A):** Real LLM + Codex judge caught a real UX gap — orchestrator shortened `2026-12-10T06:15:00Z` to `06:15 UTC` (losing the date, which matters when an engineer later reads chat history). Passed to Senior A as a prompt-refinement note for `orchestrator.md` (`A13`) before CP3/baseline!

### 3. Checkpoint Gate Decision
- **CP1 Status:** **PASSED** — all 5 groups integrated cleanly on `main`, 467/467 tests green, live L40 inference + live Phoenix + live `clean-probe` E07 + live Codex judge all operational. Pushing `main` to `origin/main`.
