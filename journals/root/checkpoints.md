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

---

## Checkpoint 2 (CP2) — Full Backend, All 36 Handles, Live Telegraf Lifecycle, Real L40 GPU & React UI (`S00–S07`)
- **Timestamp:** 2026-12-10 09:16 MSK (`main` base `0a71740`)
- **Completed Phases on `main`:**
  - Group H: `H-P3` (`77bf38b`, live H05 12/12 cold Telegraf 1.40.4-1 installs 26.0–28.9 s + 12/12 clean rollbacks -> `RD-005` `120 s`/`60 s`), `H-P4` (`ddd71f7`, 17-`src` profiles + 6 stdlib collectors + live 4 MiB rotation + Ollama `v0.40.21` `$ref` inlining fix), `H-P5` (`6e3111f`, all **36/36 catalog handles** executable incl. 14 Type-A history), `H-P6` (`d314df9`, live `H13` `SystemToolkitInstaller` + `H14` `SystemServerRemover` 0-diff WITHOUT restore script)
  - Group A: `A-04` (`3accb4b`, delegation + per-invocation `local_agent` subgraph + `local_agent.md` + date/tz fix), `A-05` (`c033749`, `add_graph.py` + `inspector.md` + `curator.md`), `A-06` (`c60678f`, `A12` protected `install_toolkit` -> `save_server` boundary over `U-P5`)
  - Group I: `I-5` (`616f4c1`, live L40 Ollama `0.40.21` 0-char/0-tok diff `57,344==57,344` + `RD-006`), `I-6` Part 1 (`49f44e1`, deterministic `I11`/`I12` latency/GPU-cost `$0.50/h`/ADR-008 + `E05` CLI), post-`H-P4` live `$ref` re-check (`84c47cf`, **I09+I10 100% PASS** on `stackhand-qwen38-27b:q8`, 9/9 native tool calls accepted, 13/13 Phoenix traces, -764 tok/turn)
  - Group U: `U-P4` (`0f49844`, React 19/TS/Vite 6 SPA `S00–S07` + `H04PreflightChecker`), `U-P5` (`0d8da7a`, `U08` card consent UI + `U09` `InstallCommitCoordinator`), `U-P6` (`e8e31d0`, `U10` `ServerDeletionService` + `U11` all 12 §2.2 outcomes & zero-restart SQLite outage recovery)
  - Group E: `E-F04` (`d63ed44`, live 6-VPS stand + WireGuard `wg-stand` 8/8 IPs + 6 Stand `I` baselines `runs/e08-stand/` `overall_ok: true`), `E-F05` (`70ad65f`, `E16` recompute/compare + `E14` stand-free replay + live `srv-1c`/L40/Phoenix/Codex verification)

### 1. Automated Full-Stack 5-Group Integration Test (`pytests/integration/test_cp2_fullstack_two_paths.py`)
- **Scope:** Zero mocked cross-group boundaries — built React SPA (`frontend/dist`), FastAPI REST/SSE, file-backed SQLite, real `H04PreflightChecker` + `H04RightsRechecker`, real `A-05`/`A-06` `build_add_graph` (`insp.hardware`, `insp.volumes`, Curator Card rev 1 -> remark -> rev 2 -> confirm -> `install_toolkit` -> `save_server`), real `H-P6` `SystemToolkitInstaller` + `execute_installer_request` + 11/11 SFTP first-record verification, real `A-04` `build_work_graph` + `local_agent` + real `H-P5` Type-A `host.volumes_usage` & Type-B `host.now_resources` (`is_fixture=False`, `outcome="ok"`), positive feedback, `export_observations_bundle` (`is_complete=True`, `assert_no_secrets` PASS), real `U-P6` `ServerDeletionService` + real `H-P6` `SystemServerRemover` (`cleanup_outcome="cleaned"`, `telegraf_active=False`, 404 on detail, canonical IP immediately freed for fresh preflight).
- **Result:** **PASS (1.48s)**; full repo `pytest`: **766 passed, 0 failed, 0 skipped**; frontend Vitest: **28/28 passed**; `ruff check stackhand pytests`: **All checks passed!**

### 2. Live Real-Browser Playwright Chromium Simulation (Built React UI + Live FastAPI + Live L40 `stackhand-qwen38-27b:q8` + Live Read-Only SSH to `web-01` `64.23.177.230`)
- **Scenario (distinct from eval catalog):** Built React SPA (`frontend/dist`) served by live `uvicorn` backed by real SQLite, real `work_graph` + `local_agent`, real L40 `stackhand-qwen38-27b:q8` (`think="low"`, `seed=42`), real `H-P5` `HandleExecutor`, and real read-only SSH (`evalbot@64.23.177.230` `web-01` + unreachable `10.99.99.50` `db-legacy` `unsupported:db`).
- **Observed Results in Headless Chromium:**
  - `home_loaded=True`, `server_detail_and_zero_key_leak=True` (0 SSH key leaks in DOM or JSON network responses), `add_form_opened=True`, `page_errors=[]`, `network_key_leaks=[]`.
  - **Delete Unreachable Server (`S03`):** Clicking `Удалить` on `db-legacy` opened accessible `role="alertdialog"` (`"Удалить сервер db-legacy?"`, `"Нет"`/`"Да"`), confirming `"Да"` removed `10.99.99.50` from the list and displayed the exact Russian warning banner:
    > «Запись db-legacy удалена — Хост был недоступен при удалении; запись удалена из списка, но логгеры остались на сервере. При повторном добавлении этого адреса конфиги будут перезаписаны, либо удалите их вручную.»
  - **Live Query #1 (Passport Question, 0 SSH, 27.57 s):** *"Какие серверы у меня сейчас подключены и на каком из них крутится сайт example-trade.ru?"* -> Orchestrator answered directly from updated SQLite passport (correctly noting `db-legacy` had just been deleted!), 0 SSH, 0 handle names, 0 `<think>`, 👍 feedback persisted, UI collapsed cleanly to `Продолжить запрос`.
  - **Live Query #2 (Multi-Turn Continuation via `Продолжить запрос` -> Live L40 Orchestrator -> Local Agent -> Live AsyncSSH to `web-01`, 113.75 s):** *"Проверь прямо сейчас текущую загрузку CPU, памяти и самый ресурсоёмкий процесс на web-01."* -> Preserved full date+time+UTC (`10 декабря 2026 г., 06:13:23 UTC` — **CP1 prompt fix verified live!**), returned live `systemd` PID 18754 process telemetry (`0,3 % CPU`, `0,2 % RAM`, `9,9 МБ`), zero internal handle names/thinking/SSH keys!

### 3. Real Production Bugs Caught by CP2 Verification & Immediately Routed for CP3
1. **CRITICAL Real-Linux Bug (`HostSession.read_file` on `/proc/*` `st_size == 0`):** Live `web-01` run revealed that `asyncssh`'s unargumented `SFTPClientFile.read()` returns **0 bytes** on real Linux `procfs`/`sysfs` virtual files (`/proc/stat`, `/proc/meminfo`) because `stat().size == 0` (verified live on `web-01`: `read()` = `0 B`, chunked `read(16384)` = `1199 B` `/proc/stat` & `1419 B` `/proc/meminfo`). Routed directly to **Group H (`H-P7`)** for chunked `read_file` fix + regression test + live `clean-probe` verification.
2. **Cross-Group Manifest Default Seam (`U-P5` `build_default_manifest_spec` vs `H-P6` `manifest_to_install_spec`):** CP2 5-group test caught that `AddGraphDeps` default `v0.4-min` / `periodic` placeholder didn't match real `H-P6` `ToolkitManifest` `metric`/`event`/`v="1"`. Routed directly to **Group A (`A-07`)**, **Group U (`U-P7` `create_production_app`)**, and **Group E (`E-F06`)** to wire `manifest_to_install_spec(build_toolkit_manifest(...))` as the production default.
3. **Browser `/favicon.ico` 404 Console Error:** Caught in Chromium console (`1` 404 on `/favicon.ico`); routed to **Group U (`U-P7`)** to add inline SVG favicon in `frontend/index.html`.

### 4. Checkpoint Gate Decision
- **CP2 Status:** **PASSED** — full backend, all 36 handles, live Telegraf install/rollback/uninstall, real L40 `Qwen3.8-27B`, live 6-VPS stand, and React UI `S00–S07` all verified working together; all 3 real-world findings immediately routed into the in-flight final acceptance wave (`H-P7`, `A-07`, `U-P7`, `E-F06`). Pushing `main` to `origin/main`.

## CP3 — Full Zero-Mock Production Acceptance, 36 Handles, 7 Chains, System Suite & Live Browser Verification (2026-12-10 11:25 MSK)
- **Merged Phases Since CP2:** `U-P7` (FINAL Group U — `create_production_app`, `python -m stackhand.app`, `OPERATIONS.md`, `/favicon.ico`), `E-F06` (40/40 system PASS, 8/8 chains PASS, `E15` `admitted=true`, live 8-verdict Codex CLI spot-check audited by Root), `A-07` (FINAL Group A — `A17`/`A18`, `AD-016` auto-manifest, live L40 9/9 turns across 4 prompts PASS), `I-5b / RD-006` (`stackhand-qwen36-35b-a3b:q8-r38` `RENDERER qwen3.8` 100% protocol/VRAM/calibration/ADR-009 PASS -> `i6_comparable_pair_ready=True`), and `H-P7` (FINAL Group H — 36/36 handles, 3/3 H12 formal promotion, Linux `/proc/*` `st_size==0` chunked SFTP fix, WAN `insp.*` parallelization, `clean-probe` 0-diff released).
- **Automated Regression Suite:**
  - `LANGSMITH_TRACING=false .venv/bin/pytest -q` → **858 passed, 0 failed, 4 skipped** (the 4 skips are exclusively opt-in live L40 prompt tests already passed in `A-07`), duration `2m57s`.
  - `.venv/bin/ruff check stackhand pytests` → **All checks passed!**.
  - `cd frontend && npm test -- --run && npx tsc --noEmit` → **36 passed (5 test files)**, 0 TypeScript errors.
- **Zero-Mock Production Browser Acceptance (`python -m stackhand.app --env eval` + Headless Chromium + Live L40 `stackhand-qwen38-27b:q8` + Live `clean-probe` & `web-01`):**
  - Launched real production CLI (`python -m stackhand.app --env eval --host 127.0.0.1 --port 18083`, zero test shims, serving built `frontend/dist`) and drove all 3 real user paths in headless Chromium (`cp3_playwright_e2e.py`, `7m17s` total):
    1. **Shell & Hygiene:** `GET /favicon.ico` → `200`, `console_errors = []`, `page_errors = []`, `network_key_leaks = []`, `APP_LOG_ZERO_SECRET_CHECK: PASS`.
    2. **Live Path 1 — Add Server (`clean-probe` `164.92.107.75`):** Real SSH + install-rights preflight → live Inspector (`insp.*`) & Curator on L40 → card `Clean-Probe` (`2 ядра EPYC 9555P, 4 ГБ RAM`, `host`, `SSH-ключ: Скрыт`) → Confirm click → real `H13` Telegraf 1.40.4-1 install + first-record verification + SQLite commit (`44.87 s`) → appeared in `"Серверы"` detail view with 0 SSH key leaks.
    3. **Live Path 2 — Multi-Turn Working Chat:** Q1 passport (`16.99 s`, 0 SSH, cited both `web-01` and newly-added `Clean-Probe`, 👍 `"Полезно"` feedback recorded) → `"Продолжить запрос"` Q2 live SSH `host.now_resources` on `web-01` (`64.56 s`): **`Загрузка CPU: 0,2 %`, `Оперативная память: 14,06 % (использовано ≈ 549 МБ из 3,81 ГБ, свободно ≈ 3,30 ГБ)`** (confirming `H-P7` Linux `/proc/*` `st_size==0` fix live end-to-end in the browser!), exact date+time+UTC (`10 декабря 2026 г. в 08:21 UTC`), 0 internal handle names, 0 `<think>`.
    4. **Live Path 3 — Delete Server (`Clean-Probe`):** UI delete + `alertdialog` `"Да"` → real `H14` `SystemServerRemover` live uninstall (`14.87 s`, toast `"Запись Clean-Probe удалена"`, `cleanup_warning_present = false`). Post-run SSH check on `clean-probe`: `telegraf` `inactive`, `/var/log/stackhand`, `/etc/telegraf`, `/usr/local/lib/stackhand` all absent.
- **CP3 Status:** **PASSED** — All 3 core product groups (`U`, `A`, `H`) are 100% complete and verified end-to-end zero-mock in a real browser on live VPSes + L40 GPU, `E-F06` admission gate is GREEN (`40/40 system`, `8/8 chains`), and both L40 candidate builds (`stackhand-qwen38-27b:q8` and `stackhand-qwen36-35b-a3b:q8-r38`) are `i6_comparable_pair_ready=True` for CP4 (`I11 + E17 + E18 + ADR 008`). Pushing `main` to `origin/main`.

---

## CP4 & Final Release — Paired Baseline (`E17`/`I12`/`E18`), Realistic SMB Simulation, §8.2 Prompt Tuning, 5-Group Audit Refactoring & Canon ADR 008 (2026-12-10 19:56 MSK)
- **Merged Phases Since CP3:**
  - **CP4 Baseline & Release Gate (`18c0867`, pushed):** `I-6 Part 2a` (`I11` live 16 sessions/99 attempts, HW `nvidia_smi_l40_100ms`), `I-6 Part 2b` (`I12` independent reconciliation **`440/440`**, **`1060/1060`** live token parity, `models/inference/stand_reports/adr008_baseline_analysis.md`), `E-F07` (`runs/e17-qwen36-35b-a3b-r38/` 215/215 R1 + `runs/e17-qwen38-27b/` 60/215 whole-leaf R1 + `166/166` Root manual judge audit + `runs/e18-release/` + `runs/e18-canary/` **40/40 system PASS** + `6/6` Stand I clean).
  - **§8.2 Targeted Bugfix & Prompt Tuning Wave:** Two independent research briefs (Web Context-Engineering + E17 Failure Root-Cause) → `H-P8` (`deb7419`, `-46.3%` catalog JSON schema token diet + live `web.cert_expiry` Nginx/Apache auto-discovery), `A-E17-Opt` (`373cfd3`, fixed `context.py` raw-JSON rejection mimicry + 3 prompt candidates), `U-P8` (`dbdce6c`, safe React `AssistantText.tsx` `<strong>` bold rendering + `replay.py` transport-UUID flake fix `50/50`), `E-F08` (`70f17d8` & `17a1452`, `E-BUG-6`/`E-BUG-5` fixes + 5 live L40 screening runs `runs/exp-*` on 20 leaves/24 non-trivial variants: **`cand_3_compact_zeroshot` RB `20/21 = 95.2% (+23.8 pp)`, `-13.9%` prompt tok; `cand_2_grounded` Judge `4/17 = 23.5% (2×)`**; MoE early probe `3/3 = 100%`), `A-10` (`485066b`, promoted `cand_3_compact_zeroshot` + 3 `cand_2_grounded` rules + `delegate` completeness into default `stackhand/agents/prompts/*.md`, raw prompts `-25.6%`: `6,023 -> 4,479` tok, adopted public `installer.build_manifest_for_intent`).
  - **5-Group Per-Group Audit & Refactoring Wave (ALL 5 GROUPS + Root DONE):** `Root` (`8478929`, fixed `pyproject.toml:49` `stackhand-server` entrypoint, declared `requests>=2.31.0`, `.gitignore`), `H-P9` (`b350e02`, canonical timeout aliases, public `build_manifest_for_intent`, closed FD leaks, extracted `_lifecycle_fixture.py`), `A-09` (`74a4ed5`, unified scrubbed `_safe_journal_add_step`, deduplicated `dispatch_turn`/`work_graph`), `U-P9` (`47be4a7`, line-by-line secret scrubbing, `requestJson` `-425` LOC, moved `typecheck_client.ts`), `I-7` (`cdab834`, `_artifacts.py` `upsert_markdown_section`, scrubbed all real stand public IPs from Group I reports/tests), `E-F09` (`825f473`, 0 hardcoded `/Users/ppers` paths, 0 `mkdtemp` leaks, `_as_text` decoding, dead private removal, safe IP-map cache).
  - **Canon Publication (`9f3280d`):** Unanimous 4-way sign-off (`Senior H` + `Senior I` + `Senior E` + Independent `canon-reviewer` `APPROVED`) publishing `H05 / RD-005` (`120 s` / `60 s`) and `ADR 008` (baseline recommendation `stackhand-qwen38-27b:q8` + explicit speed/cost trade-off `stackhand-qwen36-35b-a3b:q8-r38` + §8.2 screening evidence + `auto_rollback=False`) in `docs/canon/decisions.md` & `docs/canon/traceability.md`.
- **Two-Pass Realistic SMB Browser User Simulation (`python -m stackhand.app`, Headless Chromium, Live L40 `stackhand-qwen38-27b:q8` + Live VPSes):**
  - **Pass 1 (pre-fix):** `U1` messy onboarding with inaccurate nginx/docker claim → Inspector caught absence live, Curator honored remark (`Стенд QA`, `по вторникам`), live `H13` Telegraf install + clean `H14` uninstall (`cleanup_outcome='cleaned'`). Caught 2 real UX/product bugs (`web.cert_expiry` empty when `ctx.https_sites={}`, literal `**bold**` asterisks) → immediately routed to Groups H & U!
  - **Pass 2 (post-fix + promoted `A-10` prompts):**
    - `U2` (`web-01` + `acc-01` morning check): crisp `<strong>` bold rendering verified visually in Chromium screenshot (`0` literal `**`), live CPU/RAM/dockerd telemetry (`web-01 0.0% / 15%`, `acc-01 54% / 15%`), exact UTC timestamp, `0` leaked handle names.
    - `U3` (mixed `restart nginx` + `web.cert_expiry` on `web-01`): clean read-only refusal of restart **AND** live `H-P8` auto-discovered TLS cert (`example-trade.ru`, `2027-12-10 03:32 UTC`, **`364 дня`**, `действителен`)!
    - `U4` (1C/PostgreSQL locks + `srv-1c` disks via S05 modal `"Прервать и отправить"`): cleanly refused unsupported PostgreSQL locks **AND** accurately distinguished live SSH reachability from missing volume history on clean `Stand I` `srv-1c` without inventing a single metric!
- **Final Release Gate Verification:**
  - `.venv/bin/ruff check stackhand pytests` → **All checks passed!**
  - `.venv/bin/mypy stackhand/agents stackhand/handles stackhand/inference stackhand/app` → **Success: no issues found in 72 source files!**
  - `frontend`: `tsc --noEmit` + `vite build` (`frontend/dist` rebuilt) + **`48/48` Vitest (7 files)**!
  - `.venv/bin/stackhand-server --help` → **PASS** (editable CLI verified!).
  - Hygiene & Security Gate: **0** `/Users/ppers` paths in `stackhand/`/`docs/canon/`/`runs/e07-clean-probe/`, **0** real SSH private key bytes in git, **0** public DO/GPU IPv4s in `docs/canon/`/`models/inference/stand_reports/`/`runs/exp-*`, `clean-probe` `telegraf` `inactive` & 0 `/var/log/stackhand` leftovers, `6/6` stand VPSes clean `Stand I`.
  - Full Python test suite: **`961 passed, 4 skipped, 0 failed`** (`3m47s`, the 4 skips are opt-in live L40 prompt tests) + **`48/48` Vitest** = **`1,009` passing automated tests, `0` failures** — ready for final `git push origin main`.

---

## Sandbox Party Checkpoint `CP-S1` — Live Verification of All Group S Mutators vs Real Group H Handles on 5 VPSes (2026-12-11 00:08 MSK)
- **Merged Phases Before `CP-S1`:** Group `S` validated plan (`b6ab3aa`), `A-11` (`f2db0d7`, `SessionBudgetRegistry.clear()`), `H-P10` (`1cab6e5`, `web.now_probe`/`web.access_excerpt` read-only auto-discovery + `${APACHE_LOG_DIR}` + `SystemToolkitInstaller.clear_runtime_state()`), `S-P1` (`da768d0`, 36-handle matrix, 4-stand presets, `:8090` API), `U-P10` (`3c51ceb`, eval-only `/internal/sandbox/{status,reset}`, 4-cache & 6-table atomic reset), `S-P2` (`345826d`, batched SSH mutators, 17 Type-A history builder, X.509 cert builder, Stackhand sync), and **`H-P11`** (`914110b`, bounded concurrent SFTP archive reads in `history.py`).
- **Real Infrastructure & Performance Findings Caught Live & Fixed During `CP-S1`:**
  1. **27 GiB Uncapped Docker Container Logs on `acc-01` & `cafe-05`:** Live `CP-S1` immediately caught `ENOSPC` from container logs left running since `E-F04`. Reclaimed 27 GiB on both VPSes and configured `/etc/docker/daemon.json` (`max-size=5m`, `max-file=2`).
  2. **Serial SFTP WAN Bottleneck in `stackhand/handles/history.py:657` (`H-P11`):** Reading 15 rotated JSONL archives sequentially over WAN (~375 ms RTT) took `>29 s` (hitting the 30s handle timeout), whereas `asyncio.gather` on the same SFTP session took `1.95 s` (**11× speedup**). Routed immediately to Group `H` (`H-P11`), merged (`914110b`), after which ALL 10 `srv-1c` Type-A handles passed under the strict 30s default timeout!
- **Live Verification Results (`run_cp_s1_live.py`, 5 real stand VPSes + live `stackhand.app --env eval` + real Group H `HandleExecutor` over `evalbot` AsyncSSH — 40/40 live invariants PASS):**
  - `apply_stand_m`: **12.36 s** (`4/4` VPS, `0` errors), live Stackhand synced without restart to exact 3 authorized servers (`acc-01`, `srv-1c`, `web-01`; `gw-01` excluded).
  - `web-01`: `web.cert_expiry` = **`5` days**, `web.now_probe` = **`HTTP 503`** (`http://127.0.0.1:80/`), `web.access_excerpt` = **`/price-import` `503`**, `web.errors` = **`status 503, count 19`**, `web.probes` = **`288/288`**, `host.log_excerpt` = **`CP_S1_MARKER_WEB_LOG_ERR`**, `host.path_size` = **`12,582,912 B` (`3` files)**, `insp.path_check` = **`/var/lib/docker` present & `/var/run/docker.sock` absent**.
  - `srv-1c`: **10/10** Type-A handles PASS under 30s (`host.volumes_usage` with `forecast_days`, `host.load_peaks`, `host.load_profile`, `host.dir_sizes`, `host.process_top`, `host.sched_jobs`, `host.backup_files` in `/mnt/nas/pg`, `host.service_events`, `host.auth_events`, `host.log_errors`).
  - `acc-01`: `host.now_resources` = **`cpu_pct: 35.53%`, `top_process: "cp-s1-worker"`** (`PR_SET_NAME`!), `host.now_inventory` PASS, `docker.now_containers` (`acc-api`, `acc-worker`, `redis`), `docker.log_excerpt` = **`CP_S1_OOM_KILLED_137`**, `docker.container_events` & `docker.container_resources` PASS.
  - `gw-01` (unauthorized + `absent`): `host.ssh_access` (`sandbox-ops` via `10-stackhand-sandbox.conf`), `host.load_peaks` = `source-missing` (`/var/log/stackhand` absent), `insp.{hardware,services_processes,ports,account_rights}` = **4/4 PASS**.
  - Stand `K` (`cafe-05` + 5 DB-only): `cafe-05` `docker.now_containers` (`kds`/`menu`/`orders`) PASS; Stackhand shows exact 5 DB-only neighbors (`cafe-05` unknown).
  - Fault modes & cleanup: `web-01` `stale` warning verified verbatim; `srv-1c` `permission_denied` returned exact `code='infra', subcode='permission-denied'`; `restore_stand_i` restored all 5 VPSes & cleared Stackhand to `0` servers in **`6.0 s`**; `wg-stand` verified intact on **5/5** VPSes (`clean-probe` untouched).
- **`CP-S1` Status:** **PASSED (40/40)** — launching Phase `S-P3` (`frontend-sandbox/` React 19 SPA).

---

## Sandbox Party Checkpoint `CP-S2` — Visual & UX Browser Inspection of `frontend-sandbox/` in Real Chromium (2026-12-11 00:32 MSK)
- **Merged Phase:** `S-P3` (`f051d7b` + `4734fcc`, `14/14` Vitest, `74/74` `pytests/sandbox`, `tsc --noEmit` + `vite build` 367ms).
- **Real Headless Chromium Verification (`cp_s2_visual_ux_audit.py` on live `python -m stackhand.sandbox --dry-run --port 18092` serving `frontend-sandbox/dist`):**
  - `console_errors = []`, `page_errors = []`, `failed_requests = []`, `secret_leaks = []`, `clean-probe` absent everywhere.
  - `horizontal_overflow = false` across ALL 5 checks (`1440×900` Stand M/K/K-20/Drawer AND `1024×768` narrow viewport).
  - Visually inspected all 8 screenshots (`01_stand_m`..`08_narrow_1024`) with a real user's eye. Strong foundation (crisp slate/indigo brand, 3-tab drawer, 6 logger mode radio cards, zero-secret `eval-seed` onboarding cheat-sheet with `pbcopy`).
- **6 Concrete UX / Visual Findings Routed to `S-P4`:**
  1. **`CP-S2-F1` (Critical — Layout overlap):** `.sb-action-bar` uses `position: fixed; bottom: 0`, visually slicing across cards/rows/job-log when page height exceeds 900px (`Stand K`, post-Apply). Switch to `position: sticky; bottom: 0` with proper `<main>` bottom spacing so it never overlaps content.
  2. **`CP-S2-F2` (High — Tile clickability):** Only the small `"Настроить"` button opens the drawer; make the entire live tile & DB-only row clickable (`cursor: pointer`, hover elevation, keyboard `Enter`/`Space`, `stopPropagation` on inner button).
  3. **`CP-S2-F3` (High — Post-Apply vertical density):** Completed Apply job log stays expanded (~300px tall) above server tiles, pushing all 4 VPS tiles below the fold. Auto-collapse completed-success job log into a crisp expandable bar (`"Журнал выполнения · Показать подробности ▾"`), keeping it expanded while running or on error.
  4. **`CP-S2-F4` (Medium — Russian role labels):** Tile footers & drawer subtitles show truncated raw English `topology.json` strings (`"Stand M/I web host..."`). Map stand hosts to clean Russian labels (`Веб-сервер Nginx / PHP`, `Сервер 1С + PostgreSQL`, `Docker-хост сервисов`, `WireGuard-шлюз`, `Мини-сервер кафе`).
  5. **`CP-S2-F5` (Medium — Honest live load badge):** Live tiles display `"CPU 8% · RAM 22%"` even when `load_worker_enabled == false`. Display muted `"Нагрузка: штатно"` when OFF and highlighted `"Воркер: CPU X% · RAM Y%"` when ON.
  6. **`CP-S2-F6` (Low — Russian pluralization & header polish):** Fix `"Показать все 21 записей"` → proper Russian pluralization (`21 запись`, `5 записей`), `"изменено 1 хост"` → `"изменён 1 хост"`, and keep header refresh button width stable during loading.
- **`CP-S2` Status:** **COMPLETED WITH 6 ACTIONABLE UX FINDINGS** — dispatching final Phase `S-P4` to `Senior S`.

---

## Sandbox Party Checkpoint `CP-S3` — Final Live Two-Tab Browser E2E & Full Release Gate (2026-12-11 01:05 MSK)
- **Merged Final Phase:** `S-P4` (`74b6326` + `ca51659`, merged at `00dc8dd` / `688632e`) — closed ALL 6 `CP-S2` UX findings (`CP-S2-F1..F6`), added `GET /api/presets` (8 capability-scoped per-server incident presets + 4 validated Stand `M` demo scenarios, strictly draft-only), `DemoScenariosStrip.tsx`, `RestoreStandIDialog.tsx` (`role="alertdialog"` → `POST /api/restore-stand-i`), regenerated `openapi.json`/`types.ts`, and delivered `stackhand/sandbox/SANDBOX.md`.
- **Live Two-Tab Browser E2E (`cp_s3_two_tab_e2e.py` in headless Chromium `1440×900` driving BOTH live `stackhand.sandbox :18087` AND live `stackhand.app --env eval :18086` on L40 `stackhand-qwen38-27b:q8` + 5 live DO VPSes — EXIT CODE 0, ALL CHECKS PASS):**
  1. **Tab 1 — Sandbox (`:18087`) & Visual Closure of ALL 6 `CP-S2` Findings:**
     - Header live-detected Stackhand `eval готов` + L40 Ollama (`доступно: 3`) + `Ключи: OK`.
     - Verified `CP-S2-F1` (`position: sticky` action bar + `0` overlap at bottom scroll), `CP-S2-F2` (clicking whole `web-01` & `gw-01` tile bodies opens drawer), `CP-S2-F4` (clean Russian host roles: `Веб-сервер Nginx / PHP`, `Сервер 1С + PostgreSQL`, `Docker-хост сервисов`, `WireGuard-шлюз`), `CP-S2-F5` (honest muted `Нагрузка: штатно`), `CP-S2-F6` (Russian pluralization `"2 хоста"`).
     - Clicked 1-click preset `Истекающий TLS (5 дн.)` (`server-preset-web_expiring_tls`) on `web-01`; toggled `gw-01` to unauthorized + `logger_mode="absent"`; clicked `"Применить состояние"` → completed live on 4 VPSes + live Stackhand reset in **`11.77 s`**.
     - Header auto-refreshed to `3 серв.`; verified `CP-S2-F3` (completed job log auto-collapsed to 1-line `"Журнал выполнения · готово 7/7 | Показать подробности ▾"`).
  2. **Tab 2 — Live Stackhand (`:18086`, WITHOUT restart) + L40 `stackhand-qwen38-27b:q8`:**
     - `"Серверы"` immediately showed ONLY `web-01`, `srv-1c`, `acc-01` (`gw-01` absent).
     - Live Working Chat asked: *"Проверь прямо сейчас, сколько дней осталось у TLS-сертификата на web-01?"* → answered in `61.42 s`: **`Осталось: 5 дней`** (`example-trade.ru`, `2026-12-16 10:02:43 UTC`).
     - Manual `"Добавить сервер"` for unauthorized `gw-01` (`165.232.149.14`, user `eval-seed`, key `Скрыт`) passed real WAN `H04` SSH preflight and opened live `"Осматриваю сервер..."` session.
  3. **Tab 1 — Clean Stand `I` Restore via UI `alertdialog`:**
     - Clicked `"Вернуть стенд в чистый Stand I"` → `"Подтвердить откат в Stand I"` → purged all 5 live VPSes (`web-01`, `srv-1c`, `acc-01`, `gw-01`, `cafe-05`), auto-synced draft to Stand `I` (`TLS 364д`, all `Неизвестен` / `Без тулкита`), and reset live Stackhand `/servers` to `[]` (`0 серв.`) without restart.
  4. **Zero Errors & Zero Secret Leaks:** `console_errors = []`, `page_errors = []` on BOTH tabs; `0` SSH private key leaks in Sandbox DOM, Stackhand DOM, and Stackhand JSONL log; all 5 screenshots visually inspected.
- **Full Repository Release Gate & Infrastructure Hygiene:**
  - `pytest -q`: **1,077 passed, 4 skipped (opt-in live L40), 0 failed**.
  - `ruff check stackhand pytests`: **0 issues**.
  - `mypy`: **87 source files, 0 issues** (`72` in `agents/handles/inference/app` + `15` in `sandbox`).
  - `frontend`: `tsc --noEmit` + Vitest **`48/48` PASS (7 files)**; `frontend-sandbox`: `tsc --noEmit` + `vite build` + Vitest **`23/23` PASS (8 files)**.
  - Total automated suite: **1,148 passed, 0 failed**.
  - `clean-probe` (`164.92.107.75`): untouched (`telegraf=inactive`, `/var/log/stackhand=absent`, `/etc/stackhand=absent`).
  - All 5 stand VPSes: clean `Stand I` (`telegraf=inactive`, `/var/log/stackhand=absent`, `wg-stand=up`, disk `9–10%`).
  - Hygiene grep: `0` personal `/Users/` paths, `0` secret leaks in Group `S` code/docs.
- **`CP-S3` Status:** **PASSED 100%** — Sandbox Party («Песочница Stackhand», Group `S`) COMPLETE! Syncing all 12 worktrees and pushing `main` to `origin/main`.

---

## External Audit Fix Checkpoint — Findings #1, #2, #3 Closed Across Groups `H`, `E`, `S` (2026-12-11 23:18 MSK)
- **External Audit Findings Confirmed & Closed via Group Ownership:**
  1. **`H-P12` (`750dad8` + `33754e0`, merged at `eedb0d9`):**
     - Replaced raw `\n`-splitting on chunked HTTP bytes in `stackhand/handles/collectors.py` (`render_docker_events_execd_collector`) and `stackhand/handles/h05_probe_script.py` (`resp.fp.readline()`) with a strict incremental RFC 9112 `Transfer-Encoding: chunked` state-machine decoder (`_ChunkedStreamDecoder`).
     - Enforced strict coverage honesty: any chunk framing error, invalid UTF-8, invalid/non-dict JSON, or unexpected truncated stream logs to `stderr`, aborts the stream loop WITHOUT emitting `coverage/advance`, and unconditionally emits `coverage/gap`.
     - Added `path={dtag}` alongside `dir={dtag}` in `h05_probe_script.py` `dirs`, and hardened 17-source v1 parity across `observations.py`, `probe.py`, and `history.py` (`host.auth_events` outcome normalization, `docker_container_status`, `web.probes`).
     - Added real `AF_UNIX` subprocess tests (`pytests/handles/test_docker_events_chunked.py`) and 17-source v1 alignment tests (`pytests/handles/test_v1_schema_alignment.py`) -> **`206/206` `pytests/handles` PASS**.
  2. **`E-F10` (`5c85eb8` + `4b3c842`, merged at `b2d3583`):**
     - Closed chain/admission LLM-judge masking (`stackhand/eval/chains_runner.py`, `admission.py`): shared `_aggregate_chain_turns` helper wired across ALL 6 `RB + LLM-judge` chains (`chain/01`, `02`, `04`, `05`, `06` A/B, `07`; `chain/03` stays RB-only) plus `run_new_handles_verification` and `evaluate_baseline_admission` (`live_chain_01`). Failed or `incomplete` mandatory judge verdicts strictly fail/hold the turn, stop `last_proven_turn`, reduce `passed_turns`, populate `first_divergence`, and fail/hold the chain & admission gate (proven `fail` always dominates `incomplete`).
     - Unified `stackhand/eval/history_gen.py` validator & generator directly with `stackhand.handles.profiles.SOURCES_BY_NAME` (`9 metric`, `2 snapshot` [`jobs`, `backup_files`], `6 event`; exported `SNAPSHOT_SOURCES`), supporting real Telegraf 1.40 `inputs.docker`, `inputs.http_response` failed probes, `inputs.procstat`, and `dirs` `tags.path`/`tags.dir`.
     - Added `pytests/eval/test_telegraf_schema_parity.py` & expanded `test_chains_e13.py`/`test_admission_e15.py` -> **`172/172` `pytests/eval` PASS**.
  3. **`S-P5` (`958d0a9` + `99dc622`, merged at `1f346b3`):**
     - Aligned `stackhand/sandbox/history_builder.py` with the single canonical `H`/`E` Telegraf v1 schema (`_canonical_kind` from `SOURCES_BY_NAME`, `kind="snapshot"` + `jobs_json`/`files_json` for `jobs`/`backup_files`, `dir`+`path` for `dirs`, native Telegraf 1.40 `docker`/`docker_container_{cpu,mem,blkio,net}`, failed `web_probe` without `response_time`) -> **`80/80` `pytests/sandbox` PASS**, 0 OpenAPI drift.
- **Root Cross-Layer Parity & Full Release Gate on `main`:**
  - `runs/h05-clean-probe/**/repeat-*-samples.json`: **168/168 valid (0 rejected)**.
  - `pytests/handles/fixtures/h07_live_samples.json`: **33/33 valid (0 rejected)**.
  - Sandbox Stand `M` bundles (`web-01`, `srv-1c`, `acc-01`, `gw-01`): **97,528/97,528 valid** against `E` validator, `H` parser, and `H` canonical kinds.
  - Full repo `pytest -q`: **1,112 passed, 5 skipped, 0 failed**.
  - `ruff check stackhand pytests`: **0 issues**; `mypy`: **87 source files, 0 issues** (`72` + `15`).
  - `frontend` Vitest: **48/48 passed**; `frontend-sandbox` Vitest: **23/23 passed** (**1,183 automated tests** passing, 0 failed).
  - Verified new GPU L40 host `ubuntu@69.19.140.228` (`NVIDIA L40 46 GiB`, Ollama models present).

---

## Eval Catch-Up Checkpoint (`e19-a10` — Variant 1, 15h GPU Window: `01:40–16:40 MSK`, Completed `16:25 MSK`)
- **Hardware & Environment:** New GPU host `NVIDIA L40 (46 GiB VRAM)` (`Ollama 0.40.21`, Phoenix HTTP 200), 6 DO stand VPSes (`clean-probe` strictly untouched), `codex-cli 0.172.0` (`gpt-6.2-astra`, `low`), production `main` (`A-10` prompts + `H-P8..P12` + `E-F08..F11` + `S-P5`), preserving archived `runs/e17-*` / `runs/e18-*` untouched.
- **Bonus Live Bug Caught & Fixed Mid-Run (`E-F11`, `1b7fef1` + `dfedc60`):**
  - Caught while inspecting live `e19-a10-qwen36-35b-a3b-r38` R1: `baseline_executors.py` / `results.py` did not reconcile `chain_report` with judge verdicts after `--phase judge` / `recompute` (and `chain/07` T3 confirm-only card turn had been dropped). Senior E delivered `E-F11` on CPU in parallel (0 GPU loss), adding shared `reconcile_chain_report_with_judge`, explicit `turn`/`mandatory` flags, and `chain/07` T3 confirm-card judging (`1,115/1,115` pytest green).
- **Completed Live Eval Artifacts (`ZERO_SECRET_IP_PATH_LEAKS_OK`):**
  1. **`runs/e19-a10-admission/`** (`admitted=True`, `release_blocked=False`, `release_incomplete=False`): `40/40` system PASS, `8/8` chains PASS, live `live_chain_01` under strict `E-F10` judge gate **`2/2 PASS`** (both `chain/01-t1-question` and `chain/01-t2-report` `pass`).
  2. **`runs/e19-a10-qwen36-35b-a3b-r38/`** (**full R1 `215/215`**, `996/996` HW GPU coverage, `series_digest_integrity=True`, `129/129` judge ledger): Primary RB `84/111 (75.7%)`, Primary Judge `14/105 (13.3%)`, `e2e` `4/37 (10.8%; 4/36 paired)`, `e2e-expected-state` `25/37 (67.6%)`, `chains` `0/8` (strict `E-F11`), `fmt-json` `937/996 (94.08%)`, `fmt-schema` `930/996 (93.37%)`, minimal path `P50/P95 = 61.60 / 71.77 s <= 120 s`, GPU `1.437 h ($0.72)`.
  3. **`runs/e19-a10-qwen38-27b/`** (**R1 Leader — `401` live units**: **full R1 `215/215`** + **R2 `186/215`** via `--p4-first`, `1,479/1,481` HW GPU coverage, `series_digest_integrity=True`, `135/135` R1 judge ledger):
     - **Paired R1 (`215/215`):** Primary RB **`86/111 (77.5%)`**, Primary Judge **`23/105 (21.9%, +8.6 pp / 1.64×)`**, `e2e` **`6/36 (16.7%)`**, `e2e-expected-state` **`28/36` (`77.8%` confirmed, 1 timeout)**, `chains` **`3/8 (37.5%)`** (`06[A,B]`, `07` 3/3), `fmt-json`/`fmt-schema` `924/985 (93.81%)`, known GPU `≥ 5.597 h (≥ $2.80)`.
     - **Leader R2 (`186/215`: all `155/155` `node_isolate` + all `26/26` `working_e2e` + `5/8` `chains`, 0 timeouts):** Primary RB **`85/111 (76.6%)`**, Primary Judge `15/90 (16.7%)`, `e2e` **`4/22 (18.2%)`**, `e2e-expected-state` **`18/22 (81.8%)`**, `chains` `1/5 (20.0%)`, GPU `2.763 h ($1.38, 493/493)`.
     - **Combined R1+R2 (`401` units):** RB `171/222 (77.0%)`, Judge `38/195 (19.5%)`, `e2e` `10/58 (17.2%)`, `chains` `4/13 (30.8%)`, minimal path `P50/P95 = 106.56 / 203.64 s (n=13)`, known GPU `8.360 h ($4.18)`.
  4. **`runs/e19-a10-release/`** & **`runs/e19-a10-canary/`**: `adr008-evidence.{json,md}`, `kt4-budgets.{json,md}` (`2,477` live calls across 4 roles), `next-experiment.{json,md}`, `compare-{27b,35b}-vs-e17.json`.
  5. **Independent Group I `I12` Reconciliation (`I-8`, `c0cce5b` + `d6c2370`):** `models/inference/stand_reports/adr008_e19_a10_analysis.{json,md}` — **`729/729` checks matched (`0` unexplained discrepancies)**, **`2,473/2,473` exact live token parity**, `3.89×` full-R1 speed/cost ratio (`35B-MoE` vs `27B`), `1,117 passed, 5 skipped, 0 failed` full repo pytest, `ruff` + `mypy` (87 files) clean, explicit Group I ADR 008 sign-off!
  6. **Canon Publication (`APPROVED` by independent `Canon Reviewer` + signed off by Group I & Group E):** Updated `docs/canon/decisions.md` (ADR 008 `e19-a10` section) and `docs/canon/traceability.md`.
  7. **Infrastructure Hygiene (`runs/e19-a10-stand-cleanup-audit.json`):** `5/5` live stand VPSes restored to clean `Stand I` (`ok: true`, `exit_status: 0`); `clean-probe` verified 100% untouched (`telegraf=inactive`, `/var/log/stackhand=absent`, `/etc/stackhand=absent`).
  8. **Honest Remaining Debt (ready for `--resume` in next GPU window):** `29` remaining R2 leaves (`3 chains + 26 add_server_e2e`) + `R3..R5` for `27B`, `R2..R5` for `35B-MoE`, and human review of R1 spot-check ledgers (`135` + `129` verdicts).







---

## Eval Catch-Up Extension (`e19-a10` Closed `3/2/1` Repeat Scheme for `27B`, Completed `2026-12-12 23:53–00:35 MSK`)
- **Hardware & Schedule Pivot:** Resumed `runs/e19-a10-qwen38-27b/` on replacement L40 GPU host (`Ollama 0.40.21`, identical `stackhand-qwen38-27b:q8` digest `fc2c2411…`, Phoenix HTTP 200, `clean-probe` untouched), adopting the user-approved **`3/2/1` repeat scheme** (`154` tests / `489` planned runs: `R1=215`, `R2=199`, `R3=75`; `35B-MoE` kept at `215/215` R1 per explicit user decision).
- **Completed Live Dataset (`ZERO_SECRET_IP_PATH_LEAKS_OK`):**
  - `runs/e19-a10-qwen38-27b/`: **`490` live observations** (`489/489` planned `3/2/1` + `1` extra append-only R2 `init/e2e/1c-site/02-confirm-record-probes[default]` completed prior to switching and reported separately per §3.6), `pending_judge_units=0`, `series_digest_integrity=True`, **`2,222/2,224` HW GPU samples** (`100%` HW GPU coverage on all new R2/R3 calls; `total_cost_usd=None` per Invariant 6, known lower bound `45,050.99 s / 12.514 h / ≥ $6.26`):
    - **R1 (`215/215`):** RB `86/111 (77.5%)`, Judge `23/105 (21.9%)`, `e2e` `6/36 (16.7%)`, `e2e-expected-state` `28/36` (`77.8%`, 1 timeout), Chains `3/8 (37.5%)`, known GPU `≥ 5.597 h / ≥ $2.80`.
    - **R2 (`199` planned + `1` extra):** RB `85/111 (76.6%)`, Judge `22/102 (21.6%; 21/101 + 1/1)`, `e2e` `7/29 (24.1%; 6/28 + 1/1)`, `e2e-expected-state` `23/29 (79.3%)`, Chains **`4/8 (50.0%)`** (`01`, `06[A,B]`, `07`), HW GPU `4.105 h / $2.05` (`100%`).
    - **R3 (`75/75`):** RB `14/23 (60.9%)`, Judge `13/50 (26.0%)`, `e2e` `3/28 (10.7%)`, `e2e-expected-state` `19/28 (67.9%)`, Chains `0/8 (0.0%)`, HW GPU `2.811 h / $1.41` (`100%`).
    - **Combined (`490` obs):** RB `185/245 (75.5%, inc=6)`, Judge `58/257 (22.6%)`, `e2e` `16/93 (17.2%)`, `e2e-expected-state` `70/93 eval (75.3%; н/д 70/94, inc=1)`, Chains **`7/24 (29.2%)`**, `fmt-json`/`fmt-schema` `2,070/2,220 (93.2%)` / `2,066/2,220 (93.1%)`, minimal path `P50/P95 = 101.61 / 202.40 s (n=16)`.
- **Independent Cross-Group Verification & Canon Publication:**
  - **Group E (`e154f08`, `PASS`):** `17/17` bit-exact `recompute_reproducible_summary`, `19/19` files clean on `assert_no_public_ips_or_secrets`, `32/32` metrics matched, `3,220` KT-4 calls exact, `24/24` `E-F11` chain reconciliations verified.
  - **Group I (`I-9`, `c3bb6c2` + `4b88257`, `APPROVED`):** `models/inference/stand_reports/adr008_e19_a10_analysis.{json,md}` — **`739/739` checks matched (`0` unexplained discrepancies)**, **`3,216/3,216` exact live token parity**, `220/220` `pytests/inference`, full repo pytest + `ruff` + `mypy` clean.
  - **Stand Hygiene (`runs/e19-a10-stand-cleanup-audit.json`):** `5/5` stand VPSes restored to clean `Stand I` (`exit_status=0, ok=True`); `clean-probe` verified untouched (`telegraf=inactive`, `log=absent`, `etc=absent`).
  - **Canon ADR 008:** Updated `docs/canon/{decisions,traceability}.md` with closed `3/2/1` reconciled evidence (`closed_3_2_1_pending_author_signoff` / `pending_authors`, `auto_rollback=False`), reviewed & approved by independent `Canon Reviewer`.

---

## Canon & Runner Modernization Checkpoint (`RD-007` — `E-F12` + `I-10`, Completed `2026-12-13`)
- **Decision (`RD-007`):** Officially adopted the **`3/2/1` working repeat schedule** (`154` tests, `215` variants: `R1=215, R2=199, R3=75` -> `489` runs per model; `521` with all 9 remaining `1×` add-server E2E promoted via `--promote-to-3x`) and **equal-weight per-test scoring**, while explicitly preserving full **`5×` (`1,075` runs) + blocking system checks** for final release verification and as the backward-compatible default.
- **Multi-Group Delivery & Independent Canon Reviews:**
  - **Group E (`E-F12`, `2ac3c82` + `76dcd93`):** Updated 7 canon/eval docs + created canonical in-repo `docs/evaluation/repeat-schedule-3-2-1.md` (passed 2-round independent read-only canon review -> `APPROVED`), implemented `stackhand/eval/repeat_schedule.py`, `--repeat-schedule {5x,3-2-1}`, `--promote-to-3x`, 7-field manifest fixation, `equal_weight_metrics`, `r1_only_slice`, strict `extra_observations` isolation, and unified `compare` (`181/181` `pytests/eval`, `0` edits to frozen `tests/` or archived `runs/`).
  - **Group I (`I-10`, `9c09e47` + `53fce6a`):** Aligned `docs/canon/design/ollama-baseline.md` (passed 2-round independent read-only canon review -> `APPROVED`) and extended `stackhand/inference/baseline.py` (`RepeatScheduleSpec`, `extract_manifest_repeat_schedule`, `compute_equal_weight_metrics`, `partition_scheduled_and_extra_observations`, `build_schedule_diff`; `225/225` `pytests/inference`, `0` regression on archived `739/739` `e19-a10` & `440/440` `e17`).
  - **Cross-Group Verification:** Exact bit-for-bit SHA-256 `repeat_schedule_hash` parity verified between Group E and Group I across `5x` (`1,075`), `3-2-1` (`489`), and `3-2-1 + 9 promoted` (`521`); `docs/canon/{decisions,traceability}.md` updated with `RD-007` and verified by cross-canon independent review; full repo `ruff`, `mypy` (87 files), and `pytest` green; zero `/Users/` paths, public IPs, or secrets.

---

## Observability Batch Offline Checkpoints `CP-O1` & `CP-O2` (`RD-008`, `main@511f6d7`, Completed `2026-12-18 23:47 MSK`)
- **Scope:** Full cross-group implementation and acceptance verification of Group `O` (`O-01..O-07`, 77 checks) across all 6 owning groups (`O`, `U`, `A`, `H`, `I`, `E`) ahead of live GPU execution (`I-12b`, live Phoenix tree parity, 489-run `O-06` leader `Qwen3.8-27B` `3/2/1`, and `O-07` publication).
- **Infrastructure & Stand TTFT Prep:**
  - Provisioned and verified 6-VPS Ubuntu 24.04.5 LTS stand (`E-F13`, `ok: true`, Stand I baselines captured in git-ignored `infra/keys/stand-live-baselines/`) plus separate `clean-probe` baseline (`infra/keys/clean-probe-live-baseline/`).
  - Built patched stand `Ollama v0.40.21` (`e0e73013` / `llama.cpp b12973`) emitting 5 `CLOCK_MONOTONIC` TTFT response headers while keeping `stream=false` JSON byte-identical; verified live on L40 (`100%` CUDA VRAM `30.9/46 GiB`, warm TTFT `211.29 ms`, Run 1 `4/4` roles `195–234 ms` + `4/4` live-intercepted negative modes) and persisted binaries persistently on `/mnt/storage/work/ollama-ttft/` prior to upstream L40 outage.
  - Verified live local `codex-cli 0.172.0` (`gpt-6.2-astra`, `low`) `judge-control-pair` (`ok: true`, `control_pass=pass`, `control_fail=fail [3]`).
- **Headless Chromium Visual & Functional Audit of `/operator` (`O-05`) & `/` Isolation:**
  - Verified live FastAPI serving freshly rebuilt `frontend/dist` (`U-P12` + `U-P13`): `0` console errors, `0` page errors, `0` external/CDN requests, `Cache-Control: no-store`, 3 crisp local Apache ECharts `SVGRenderer` SVGs (`P95 = 31.9 с` cleanly inside chart bounds after `U-P13` visual polish), interactive trace drilldown drawer (`Трейс задачи`), live WAL 2nd-connection refresh (`rows 2 -> 3`, `n=3`), and strict `/` user-chat isolation (`chat_has_operator_link = false`).
- **`CP-O1` (`bd49dfb` + `63f18f4`, 35/35 Offline Checks `O-01-T01..O-03-T13` + 3 Hypothesis `03e` Suites + 36-Handle H15 Span Parity — 5 Genuine Cross-Group Bugs Closed):**
  1. `O-03-T11` (`A-13`): interrupted `delegate` TOOL span now preserves `stackhand.closed_event_id == session.closed.event_id` with `0` synthetic `tool.finished`.
  2. `O-03-T13` (`U-P12`): `TelemetryRecorder.start_tool_span` & `JournalStore._finalize_telemetry_after_append` stamp `stackhand.turn_id` and terminal `stackhand.event_id` across all 36 H15 handles.
  3. `O-02-T09` (`bd49dfb` / `OD-006`): closed 30-code `TTFT_MISSING_REASONS` allowlist aligns Group I & Group O/U spans verbatim across all 3 negative TTFT modes.
  4. `O-01-T02` (`U-P13` + `A-14` + `H-P15`): `add` session strictly separates `preflight_operation_id` from minted `install_operation_id` (`op-install-*`).
  5. `O-03-T12` (`U-P13`): `ReplayToolRecord.wire_content()` returns persisted raw `wire_str` byte-for-byte.
- **`CP-O2` (`bce1fe3` + `377a372`, Joint `O-04 || O-05 -> O-06 -> O-07` Reconciliation — 6 Additional Genuine Cross-Group Bugs Closed, 11 Total Pre-GPU):**
  1. Peer Bug #1 (`I-14@50b245e`): `validate_strict_manifest_schedule_and_params` accepts quantization metadata in `model.version` (`"Q8_0"`) when `model.model_tag` matches `expected_model_tag` (audited across all 4 `build_reproducible_manifest` call patterns over 154 v0.5 leaves).
  2. Peer Bug #2 (`E-F16@e97aa55`): `results.py::_extract_measured_gpu_seconds` and `baseline_cycle.py::GpuSamplerHook.enrich_model_events` aligned 1-to-1 with `metrics.py` & `I-13` (`active_gpu_time_ns` + `gpu_complete=False -> None`, 18-case 3-way parity matrix).
  3. Group O Bugs #3–#5 (`bce1fe3`): `failures.py` aligned with real `E-F14` nested `cost_and_latency` + `manifest.model`, strict v2 `model_dispatch_validations` + post-wipe resolvable `FailureEvidenceRef` pointers, and real `E-F14` 11-field R1 manual verification ledger keys.
  4. Peer Bug #6 (`E-F17@2626a37`): `run_system_i06_scenario`, `run_node_isolate_variant`, and `baseline_executors.py` propagate `ModelConfig` `seed` (incl. `seed=0` & non-42), `model_tag`, and `sampling_params` into exported v2 `manifest.json`, plus fixed latent `stream` attribute bug in `strict_replay.py`.
- **Verification Gate (`main@511f6d7`):**
  - `pytests/observability/`: **`113 passed, 1 skipped`** (1 gated live-stand Phoenix test); 9-file CP-O2 Cross-Group Matrix: **`187 passed, 1 skipped, 0 failed`**.
  - `stackhand-eval system-suite`: **`40/40 passed`**; `stackhand-eval chains`: **`all_passed: true`**; `stackhand-eval baseline --o06-leader-only --candidate qwen38-27b --repeat-schedule 3-2-1 --plan-only`: **`215/199/75 = 489` runs**.
  - `ruff check stackhand pytests` (0 errors), `mypy` (100 non-eval files, 0 errors), `frontend` Vitest (`53/53`), `0` secret/IP/path leaks. Ready for fresh live `clean-probe` install/rollback audit and live replacement-GPU `O-06` + `O-07`!

---

## Observability Batch Final Live Release Checkpoint `CP-O3` — Live `O-06` (`489/489`), `/operator` Tester Inspector (`U-P14..U-P16`), `I-15` Reconciliation, `O-07` Reports & Canon `APPROVED` (`main@c67d3c7`, Completed `2026-12-19 20:07 MSK`)
- **Merged Waves Since `CP-O2`:**
  - **`O-Hotfix-2` (`d5e5662`):** Public prose IPv4/secret sanitizer in `stackhand/observability/failures.py` without weakening `safe_log.py` or `scan_public_markdown_for_leaks`.
  - **`E-F19` (`9370160`):** `E-F19a` consecutive infrastructure-outage circuit breaker (`InfrastructureOutageError`, threshold=2) following mid-R2 upstream L40 outage; `E-F19b` live `add_initial`/`work_initial`/`wait_prompt` snapshots & receipts in `baseline_executors.py`; `E-F19c` `155/155` live `node_isolate` wire key-order parity in `strict_replay.py`.
  - **`O-Hotfix-3` (`e437698`) & `O-Hotfix-4` (`3a6c8c9`):** Arize Phoenix `22.3.0` Relay Global ID deep-link helpers (`resolve_phoenix_project_node_id`, `PhoenixFetchResult.span_node_ids`, `build_phoenix_trace_url` using `?selectedSpanNodeId=`) + synced `pytests/observability/test_cp_o2_acceptance.py`.
  - **`U-P14` + `U-P15` + `U-P16` (`ad38301` → `433d772`):** Full-width `/operator/traces/<trace_id>` inspector replacing cramped sidebar, grouped Russian Enum Legends above both tables, default «Ключевые шаги» filter + category/role/error chips + expand all, Direct User Override `UD-020` exposing full unredacted tester diagnostics (`thinking`, `model_output`, `model_input_messages`, `tool_args`/`result`/`wire_str`/`error`, `first_problem`, `message_content`/cards, `task_digest`) with PEM-only scrubbing while keeping `/overview`, `/requests`, safe logs, OTel spans, and `/` chat minimized; 2-round headless Chromium visual & functional review (`1440×900` & `1280×800`) fixing 4 micro-defects (`0 px` overflow, `0` console/page/HTTP errors, `/` isolation verified).
  - **Group I Wave `I-15` (`I12`, `a30d09b`):** Independent reconciliation of completed `489/489` `O-06` (`stackhand/inference/o06_reconciliation.py`, `models/inference/stand_reports/o06_27b_reconciliation.{json,md}`): **`audit_passed=True` (`2,801/2,801` checks matched across all 10 `summary.json` sections, `0` unexplained discrepancies, `303/303` `pytests/inference`)**.
  - **Group O `O-07` (`c715d35` → `af17831` → `c67d3c7`):** Rendered `runs/o06-qwen38-27b/{design_9_4_9_5.md,failures/index.md,failures/*.md (333),incidents/INC-O06-00{1,2,3}.md}` (`verify_rendered_o07_bundle`: `ok=True`, `333/333` docs, `912/912` facts, `672/672` relative links, `0` leaks), committed all 9 light zero-leak O-06 JSON/MD reports while preserving heavy local raw artifacts (`observations.jsonl`, `bundles/`, `sandbox_work/`, `operator_journal.sqlite`) intact on disk, and published `docs/design_doc.md` §9.4–9.5 + `docs/canon/{decisions,traceability}.md`.
- **Live `O-06` Execution Summary (`runs/o06-qwen38-27b/` — Leader `stackhand-qwen38-27b:q8`, Open Dataset `0.5`, `3/2/1`):**
  - **Coverage & Integrity:** `489/489` (`R1=215, R2=199, R3=75`, `extra=0`, `pending_judge=0`, single digest `fc2c2411…`, `series_digest_integrity=True`, `auto_rollback=False`), `2,158` physical sends (`2,156 ok`, `2 timeout`, `0` preflight rejections, `0` unterminated, `320` Codex CLI `gpt-6.2-astra` `low` judge calls), `2,156/2,156` exact `local input_tokens == server prompt_eval_count` (`21,761,545` in / `858,435` out).
  - **Live Server TTFT & HW GPU:** Server `CLOCK_MONOTONIC` TTFT `2,156/2,158` (`99.91%`, `100%` of `ok` sends): `min 0.170 s`, **`P50 1.794 s`**, **`P95 11.365 s`**, `max 83.238 s` (`0` engine-duration substitutes). HW GPU (`nvidia_smi_l40_100ms`): `2,158/2,158` attempts = **`42,191.41 s` (`11.720 h`, `$5.86` at `$0.50/h`)**; unit-level Invariant-6 honesty: `488/489` complete, `total_cost_usd=None` due to `1` runtime timeout (`chain/03` R1 `err-210`; R2 `667.5 s` & R3 `796.7 s` succeeded).
  - **Quality & Forensics:** `fmt-json` `2,008/2,156 (93.14%)`, `fmt-schema` `2,004/2,156 (92.95%)`, `minimal_work_path` `P50=101.13 s / P95=152.28 s (n=16)`, R1 manual judge ledger exported (`137/137`, `0/137` awaiting human authors). `3` Google SRE postmortems written: `INC-O06-001` (`chain/03` R1 `1200 s` timeout / Ollama overlap), `INC-O06-002` (trace-proven frozen v0.5 fixture defect across `11/16` `orchestrator/report/*` dirs = `20/78 = 25.64%` of `judge-orch-report`), `INC-O06-003` (stand Docker stderr JSON log growth).
  - **Live `O-04` Replay, Phoenix `22.3.0`, Canary & Stand Cleanup:** `4/4` live R2/R3 stages (`add_server_e2e`, `working_e2e`, `node_isolate`, `chains` — `112/112` Phoenix Relay spans `UHJvamVjdDox`) + `155/155` live R1 `node_isolate` replayed strictly offline (`matched, full_replay_verified=True`); `40/40` `system-suite`; live `clean-probe` canary `cleanliness_proven=True` (`0-diff` clean rollback) & `residual_diagnostic_verified=True` (`chattr +i` detected, `release_blocked=False`); `5/5` stand VPSes restored cleanly to Stand `I` (`runs/o06-stand-cleanup-audit.json`); `clean-probe` verified untouched.
  - **Unified Interactive `/operator` DB:** Built local `runs/o06-qwen38-27b/operator_journal.sqlite` (`212 MiB`, `148/148` live E2E/chain journals merged -> `158` requests, `22,295` events, `1,607` MDV) served read-only on `http://127.0.0.1:8088/operator`.
- **Independent Canon Review & Full Repository Gate:**
  - **Independent Read-Only Canon Reviewer (`research`):** Pass 1 (`CHANGES_REQUESTED`, 5 surgical defects + 3 polish items) → patched by Senior Group O (`c8ec096`) + light O-06 reports committed (`af17831`) → Pass 2 on `main@c67d3c7`: **`APPROVED`** (`1,524/1,524` tracked relative links valid, `0` broken, `0` untracked, `0` leaks).
  - **Full Automated Gate (`main@c715d35` → `c67d3c7`):** `ruff check stackhand pytests` (**0 issues**), `mypy` (**101 typed source files, 0 issues**), `frontend` Vitest (**`63/63` passed** across 8 files), full Python `pytest pytests/ -q -W ignore` (**100% passed, 0 failed**, only expected live-stand skips).
- **`CP-O3` Status:** **PASSED 100%** — Observability Batch (`RD-008`, Group `O` `O-01..O-07` + cross-group upgrades `U`, `A`, `H`, `I`, `E`) COMPLETE! Syncing all 14 git worktrees and pushing final `main` to `origin/main`.

---

## Holdout E2E Readiness Checkpoint `CP-HO1` — 8 Real-User Holdout Scenarios (`tests_holdout/`, `holdout-e2e-v1`) & Live 5-VPS Non-GPU Verification (`E-F20` + `E-F20b` + `E-F20c`, Completed `2026-12-19 22:55 MSK`)
- **Scope:** Design & implement 8 real-user closed holdout E2E scenarios across 7 user-approved axes in git-tracked `tests_holdout/` (0 bytes touched in frozen `tests/` `0.5`) + full holdout planner/CLI/runner/replay/release-gate/reporting support, fully verified offline AND empirically live on the 5 real stand VPSes prior to GPU provisioning.
- **Merged Waves (`group-E-code` + `group-E-docs`, 0 edits needed in Groups `I` or `O`):**
  - `E-F20` (`aa064b7` + `23f9822`): `tests_holdout/` (`43` files, `HO-01`..`HO-07B`: `7 working_e2e` + `1 add_server_e2e`, `repeats.yaml` `holdout-e2e-v1`, `3×` -> `24` planned runs `R1=8, R2=8, R3=8`), `stackhand/eval/holdout.py`, CLI `--split {main,closed_holdout,holdout}` & `--holdout-tests-dir`/`--holdout-run-dir`, fail-closed `check_holdout_contamination`, strict v2 `O-04` replay, `O-07` `closed_holdout` + `PublicHoldoutOutcomeRow` firewall, `release_gate` `closed_split_status`, `docs/evaluation/holdout-e2e.md` + Group E canon (`APPROVED`).
  - `E-F20b` (`df22348` + `e03ad54`) & `E-F20c` (`c024229` + `505272e`): Root live-stand audit caught & closed **7 real live-VPS traps** before GPU execution: (1) added DB-only retail point `cafe-02` in `HO-07A` for genuine ambiguity; (2) live-safe `final-facts.json` for Type-B/OS handles; (3) Nginx `default_server` on `web-01`; (4) pre-baked `stackhand/acc-stub:latest` + `docker stop -t 0`/write `$LOGPATH`/`docker start` on `acc-01`; (5) idempotent `/backup/pg/*.dump` stash/restore on `srv-1c`; (6) live wall clock for `HO-07B` `H13` post-confirm probe + `cpu_sample_interval_s=0.5` in live mode.
- **Empirical Live 5-VPS Non-GPU Verification (`infra/keys/topology-live.json`, `clean-probe` untouched):**
  - Executed `apply_holdout_live_stand_setup` → real Group `H` `HandleExecutor` (`evalbot` AsyncSSH) → `teardown_holdout_live_stand` across **ALL 8 holdout scenarios**: **`25 / 25` live handle calls `OK`** (`web.cert_expiry` = exact `5` days, `web.now_probe` = `HTTP 503` `0.3 ms`, `web.access_excerpt` `/checkout` `503`, `docker.log_excerpt` `MemoryError #9412` & `exit 137`, `host.path_size("/backup/pg")` = exact `58 GiB / 12 files`, 6-hour gap warning on `acc-01`, `wg-quick@wg0` + `host.ssh_access` boundary warning on `gw-01`, real Docker `kds`/`orders`/`menu` & `[]` web sites on `cafe-05`).
  - Post-teardown integrity verified: `web-01` `example-trade.ru` + `nginx -t` OK; `srv-1c` all 4 original `/backup/pg/*.dump` restored intact; `acc-01` `billing-worker` removed.
- **Automated Gate (`main`):** `git diff a4233a5..HEAD -- tests/` = `0` bytes; `check_holdout_contamination` = `ok=True`; CLI `stackhand-eval baseline --o06-leader-only --split holdout --repeat-schedule 3-2-1 --plan-only` = `closed_holdout / holdout-e2e-v1 / 24 runs / repeat_schedule_hash=a0acde84…` (100% Group I parity); `ruff` clean; `mypy` (101 files) clean; `13/13` `test_holdout_e2e.py`; `406` eval+observability + `29` strict schedule tests green; `0` secrets/public IPs/`/Users/` paths.
- **`CP-HO1` Status:** **PASSED 100%** — Ready for live `stackhand-qwen38-27b:q8` 24-run holdout evaluation the moment GPU is provisioned!

---

## Live Closed Holdout Completion Checkpoint `CP-HO2` — `24/24` Live `27B` Holdout, `I-16` (`529/529`), `O-07-Holdout`, Canon `APPROVED`, `closed_split_status="complete"` & GPU `HIBERNATED` (Completed `2026-12-20 03:18 MSK`)
- **Live Holdout Execution (`runs/o06-holdout-qwen38-27b/`, `stackhand-qwen38-27b:q8`, `holdout-e2e-v1`, `2h 10m`):**
  - **Coverage & Integrity:** `24/24` completed (`R1=8, R2=8, R3=8`, `extra=0`, `pending_judge_units=0`, `coverage_status="complete"`, `holdout_contamination_report.ok=True`, `series_digest_integrity.valid=True`, single digest `fc2c2411…`, `repeat_schedule_hash=a0acde84…`).
  - **100% Telemetry (`219/219` sends, `0` timeouts/errors, `18` Codex judge calls):** `2,101,032` input / `106,215` output tokens (`219/219` exact `local==server` parity); server `CLOCK_MONOTONIC` TTFT `219/219` (`min 0.556 s`, `P50 2.153 s`, `P95 11.661 s`, `max 15.911 s`); HW GPU `nvidia_smi_l40_100ms` `219/219` attempt + `24/24` unit (`5,175.22 s`, `1.438 h`, **`$0.72`** at `$0.50/h`, non-null `total_cost_usd`).
  - **Quality & Release Gate:** `e2e-expected-state 15/24 (62.50%)`, final `e2e 0/24 (0.00%)`, `fmt-json` & `fmt-schema 197/219 (89.95%)`, `3` §3.1 absolute alerts (`auto_rollback=False`); `evaluate_release_canary(..., holdout_run_dir=...)` -> **`closed_split_status="complete"`** (`holdout_verification.status="complete"`, `release_blocked=False`, `reasons=[]`); `O-07` `PublicHoldoutOutcomeRow` firewall `8/8` accepted (`HO-01..HO-07B`), `0` rejected; `7/7` holdout R1 judge verdicts exported locally (`0/7` awaiting authors).
- **Replay, Phoenix, Reconciliation & Canon Review:**
  - **Strict `O-04` Offline Replay (`o04-offline-replay-verification.json`):** **`24/24` `matched, full_replay_verified=True`**.
  - **Live Arize Phoenix `22.3.0` (`phoenix-live-verification.json`):** **`24/24` traces, `674` Relay spans** (`UHJvamVjdDox`, `24/24` valid Relay URLs).
  - **Group I Wave `I-16` (`c22c164` + `246267f`):** Independent `I12` reconciliation (`models/inference/stand_reports/o06_27b_holdout_reconciliation.{json,md}`): **`audit_passed=True` (`529/529` checks across 13 sections, `219/219` cryptographic bundle-wire & token parity, `0` unexplained discrepancies, `0` leaks across 968 raw holdout prose snippets, `308/308` `pytests/inference`)**.
  - **Group O Wave `O-07-Holdout` (`954fe40`) & Independent Canon Reviewer Pass 3:** Updated `docs/design_doc.md` §9.4–9.5 & `docs/canon/{decisions,traceability}.md` under strict `O-07 07.6` disclosure firewall -> first-pass **`APPROVED`** (`0` defects, `0` leaks across 218 holdout strings, `235/235` links valid).
- **Stand Hygiene & GPU Hibernation:**
  - `5/5` working stand VPSes restored cleanly to Stand `I` (`runs/o06-holdout-stand-cleanup-audit.json`, disks `7–10%`); `clean-probe` verified untouched (`TELEGRAF=inactive`, `LOG=absent`, `ETC=absent`).
  - SSH tunnel stopped cleanly; Hyperstack GPU VM `creative-tesla` (`id=1208035`) safely hibernated via official `GET /v1/core/virtual-machines/1208035/hibernate` (never deleted!) and confirmed in terminal **`HIBERNATED`** state.
- **Parallel Untrusted `origin/baseline` Audit & Judging (Local-Only `runs/baseline-qwen38-27b-r1-judged-by-main/`):**
  - Read-only audit confirmed intact `tests/` & matched 52 R1 E2E slice (`add_server_e2e` 26 + `working_e2e` 26, identical `stackhand-qwen38-27b:q8` digest `fc2c2411…`); `main`'s trusted Codex judge evaluated all `26` pending baseline units -> `main` outperforms single-agent `origin/baseline` on both `add_server_e2e` (`5/26` vs `0/26`, where baseline lacks Inspector+Curator pipeline) and pure `working_e2e` (`4/26 [15.38%]` vs `1/26 [3.85%]`; `e2e-expected-state` `20/26` vs `16/26`).
- **`CP-HO2` Status:** **PASSED 100%** — Syncing all 14 git worktrees and pushing final `main` to `origin/main`!
