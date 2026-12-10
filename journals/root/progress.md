# Root Agent — Progress Log

## 2026-12-10 04:28 (CP0 — Start)
- Base revision: `505dfd9` (`main`).
- Pre-flight verified:
  - Local macOS: Python 3.12/3.13/3.14, `uv`, Node 25, `npm`, `playwright`, `codex-cli 0.172.0` (`gpt-6.2-astra`, `low` reasoning effort verified clean).
  - GPU L40 (`ubuntu@62.169.158.50`): NVIDIA L40 48 GiB VRAM, 28 vCPU, 56 GiB RAM, `/dev/vdc` (196 GiB ext4) mounted at `/mnt/storage` (64 GiB free). **DONE:** Ollama `v0.40.21` running (`OLLAMA_NUM_PARALLEL=1`, `OLLAMA_MAX_LOADED_MODELS=1`, `OLLAMA_MODELS=/mnt/storage/ollama`), both pinned GGUFs SHA-256 verified AND created as Ollama tags:
    - `stackhand-qwen38-27b:q8` (`digest=fc2c2411d9ff75b1c256321f77b6bbfd0a6048cb44fe19b2fba4d959d94d486b`, capabilities `completion/tools/thinking`)
    - `stackhand-qwen36-35b-a3b:q8` (`digest=1f00a0f1fdfef84a3b7d908077681ef7f2c15a9c19b1c6f262b1f36e6e951af1`, capabilities `completion/tools/thinking`)
    - Arize Phoenix container running (HTTP 200), persistent SSH tunnel active (`127.0.0.1:11434`, `127.0.0.1:6006`, `127.0.0.1:4317`).
  - 7 DigitalOcean Ubuntu 22.04 VPSes verified reachable over SSH from local and L40; roles assigned in `infra/topology.json`.
- Setting up shared Python 3.12 project skeleton (`pyproject.toml`, `stackhand/`, `pytests/`, `journals/`), creating 10 git worktrees (5 coder + 5 docs-only senior), and launching Seniors A, H, I, U, E.

## Group Status Matrix
| Group | Senior Conversation ID | Current Phase | Last Merged Commit | Notes |
|---|---|---|---|---|
| A | `7b866296-d9ff-4079-a7cc-b0baba58fa9c` | A-07 (launching) | `c60678f` | **A-06 merged**; launching final acceptance `A-07` (`A17`/`A18` with real `H-P5`/`H-P6` & `U-P6`) |
| H | `b6daab61-b7b4-481f-97a2-e34dc9023f53` | H-P7 (launching — `clean-probe` lock) | `d314df9` | **H-P6 merged** (`H13`/`H14` `SystemToolkitInstaller` + `SystemServerRemover` + live `clean-probe` install/fault-rollback/reconcile/uninstall/re-add 0-diff, 157 handles tests!) |
| I | `6f5202fa-d593-43ad-b178-c29e9bc2c642` | Standing by for CP4 `I-6` Part 2 / ADR 008 | `84c47cf` | **Post-`H-P4` live L40 re-check merged** (`I09 + I10 = 100% PASS`, 9/9 tool calls accepted, 13/13 Phoenix traces, -764 tok/turn saved, 171 inference tests!) |
| U | `848e266a-f518-46d9-a396-1b56b8155b2b` | U-P7 (launching) | `e8e31d0` | **U-P6 merged**; launching final acceptance `U-P7` (`U15` full assembly + operator runbook/pilot guide) |
| E | `2a8a7af9-cb50-49e1-8d56-0dad1e73db67` | E-F06 (in progress — 6 stand VPSes) | `70ad65f` | **E-F05 merged**; running `E-F06` (full system suite + 7 chains + baseline admission; `H-P6` now live on `main`!) |

## Merged Phase Log
- `d665a72` (2026-12-10 04:53): **I-1** merged (`stackhand/inference/{types,codec,client}.py`, 45 tests passing on `main`, ruff + mypy clean).
- `f63bf72` (2026-12-10 04:56): **H-P1** merged (`stackhand/handles/{catalog,results,validation,checklist}.py`, 40 new / 85 total tests passing on `main`, ruff + mypy clean).
- `e954a4b` (2026-12-10 05:00): **U-P1** merged (`stackhand/app/{db,servers,journal,examples}.py`, 19 new / 104 total tests passing on `main`, ruff + mypy clean).
- `ba45d5c` (2026-12-10 05:02): **A-01** merged (`stackhand/agents/{types,roles,actions,projections,state,context,serialization}.py`, 47 new / 151 total tests passing on `main`, ruff + mypy clean).
- `6a09a72` (2026-12-10 05:04): **E-F01** merged (`tests/_generator/` + `stackhand/eval/{inventory,probe_host,probe_provisioning}.py` + live `runs/e07-clean-probe/`, 24 new / 175 total tests passing on `main`, ruff clean).
- `e736aa1` (2026-12-10 05:13): **I-2** merged (`models/inference/` Modelfiles + `stackhand/inference/{profiles,renderer,tokenizer,context}.py`, 56 new / 231 total tests passing on `main`, ruff + mypy clean; both tags created on L40).
- `3a059d0` (2026-12-10 05:14): `canon-E-codex-judge` merged (Group E RD-001 Codex CLI judge update, audited & approved by `canon-reviewer`).
- `f10af22` (2026-12-10 05:23): **H-P2** merged (`stackhand/handles/{ssh,_context,inspection,oneshot,executor}.py`, 38 new / 269 total tests passing on `main`, ruff + mypy clean).
- `0fec233` (2026-12-10 05:27): **U-P2** merged (`stackhand/app/{schemas,graph_adapter,sessions,api,openapi_export}.py` + `frontend/src/api/`, 18 new / 287 total tests passing on `main`, `tsc --noEmit` + ruff + mypy clean).
- `db1588d` (2026-12-10 05:33): **E-F02** merged (executable v0.5 dataset: 203 leaves / 290 variants + `stackhand/eval/package.py`, 13 new / 300 total tests passing on `main`, ruff clean).
- `1a0ee20` (2026-12-10 05:34): **A-02** merged (`stackhand/agents/{schema_validation,feedback,dispatch,executor}.py`, 63 new / 363 total tests passing on `main`, closed `DC-A01-02b`, ruff + mypy clean).
- `88a38c4` (2026-12-10 05:34): **I-3** merged (`stackhand/inference/turn.py` + `RunBuildIdentity`, 20 new / 383 total tests passing on `main`, ruff + mypy clean).
- `e145582` (2026-12-10 05:56): **U-P3** merged (`stackhand/app/{config,telemetry,metrics,replay}.py`, 12 new / 395 total tests passing on `main` + live L40 Phoenix OTLP verified, ruff + mypy clean).
- `9f17496` (2026-12-10 05:57): **I-4** merged (`stackhand/inference/{scripted,scripted_examples}.py`, 19 new / 414 total tests passing on `main`, ruff + mypy clean).
- `98ba592` (2026-12-10 06:07): **E-F03** merged (`stackhand/eval/{judge,scoring,runner,cli}.py` + live Codex control-pair & live Ollama `node-isolate`, 18 new / 432 total tests passing on `main`, ruff clean).
- `c4a45cb` (2026-12-10 06:08): **A-03** merged (`stackhand/agents/{prompts/orchestrator.md,runtime.py,work_graph.py}`, 34 new / 466 total tests passing on `main`, ruff + mypy clean).
- **CP1 PASSED (2026-12-10 06:18):** Added 5-group vertical-slice test (`pytests/integration/test_cp1_vertical_slice.py`, **467 passed**), ran live L40 `stackhand-qwen38-27b:q8` + live Codex CLI judge probe (logged in `journals/root/checkpoints.md`), pushed `main` to `origin/main` (`f58b031`).
- `0f49844` (2026-12-10 06:30): **U-P4** merged (`frontend/` React 19/TS/Vite 6 UI matching S00–S07 + `stackhand/app/preflight.py` `H04PreflightChecker` + `recursion_limit=1000`, Vitest 13/13 + **473 Python tests passed**, ruff + mypy clean).
- `3accb4b` / `7956566` (2026-12-10 06:39): **A-04** merged (`stackhand/agents/{local_agent.py,prompts/local_agent.md,work_graph.py}` + 26 new tests / **499 Python tests passed**, real `H-P2` delegation + per-invocation `local_agent` subgraph + 4 escalations + CP1 date/tz prompt fix, ruff + mypy clean).
- `77bf38b` / `f082643` (2026-12-10 06:41): **H-P3** merged (`stackhand/handles/{probe,h05_probe_script}.py` + `runs/h05-clean-probe/` 101 secret-free files, 12/12 live cold-cache Telegraf 1.40.4-1 installs 26.00–28.88 s & 12/12 clean rollbacks, live `T06..T08` PASS; `RD-005` resolved §11 timeout = `120 s` install / `60 s` rollback).
- `616f4c1` / `18712df` (2026-12-10 06:46): **I-5** merged (`stackhand/inference/{renderer,stand_check}.py` + `models/inference/stand_reports/` + 14 offline tests; live L40 Ollama `0.40.21`: 0-char render diff & 0-token delta `57,344==57,344`, 12/12 Phoenix traces indexed, `stackhand-qwen38-27b:q8` COMPATIBLE 29.72/48 GiB, `stackhand-qwen36-35b-a3b:q8` stock `qwen3.5` INCOMPATIBLE 35.33/48 GiB; `RD-006` logged).
- `d63ed44` / `099f65f` (2026-12-10 06:54): **E-F04** merged (`stackhand/eval/{stand_provision,history_gen,sandbox}.py` + `runs/e08-stand/` 12 secret-free files, 30 new / 85 eval tests, live 6-VPS stand verified `overall_ok: true` incl. `bad-ssh` public+WG & NFS seed/audit/restore roundtrip).
- `0d8da7a` / `fa18ab4` (2026-12-10 07:00): **U-P5** merged (`stackhand/app/install.py` `InstallCommitCoordinator` + `H04RightsRechecker` + RD-005 `120 s`/`60 s` timeouts, `frontend/src/components/CardReviewPanel.tsx` S04/S06/S07 card consent UI, 24 new / 70 app tests, 21/21 Vitest, ruff + mypy clean).
- `49f44e1` / `bc99b23` (2026-12-10 07:08): **I-6 Part 1** merged (`stackhand/inference/baseline.py` deterministic `I11`/`I12` latency/GPU-cost `$0.50/h`/comparability/ADR-008 analyzer + `E05` CLI integration, 14 new / 168 inference tests, ruff + mypy clean).
- `c033749` / `693e269` (2026-12-10 07:13): **A-05** merged (`stackhand/agents/add_graph.py`, `prompts/{inspector,curator}.md`, `Window` inlining compat, 31 new / 201 agents tests, ruff + mypy clean).
- `e8e31d0` / `372a590` (2026-12-10 07:32): **U-P6** merged (`stackhand/app/removal.py` `ServerDeletionService`, zero-restart SQLite/engine outage recovery, `U10` delete/re-add & `U11` all 12 §2.2 outcomes, 31 new / 101 app tests, 28/28 Vitest, ruff + mypy clean).
- `ddd71f7` / `26e0b2b` (2026-12-10 07:38): **H-P4** merged (`stackhand/handles/{profiles,collectors,observations,catalog}.py` — 17-`src` Telegraf profiles, 6 stdlib collectors, coverage/volume engine, live 4 MiB rotation & `16/17` `src` ready on `clean-probe`, Ollama `v0.40.21` `$ref` inlining fix, 27 new / 119 handles tests, ruff + mypy clean).
- `c60678f` / `c3073bf` (2026-12-10 07:52): **A-06** merged (`stackhand/agents/add_graph.py` `A12` protected `install_toolkit`->`save_server` boundary over `U-P5` + `RD-005` `120 s`/`60 s` timeouts, `local_agent.py` `type_a_handler` precedence guard, 35 new / 236 agents tests, ruff + mypy clean).
- `84c47cf` / `e3e0c24` (2026-12-10 08:03): **I-5 post-`H-P4` live `$ref` re-check** merged (`stackhand/inference/stand_check.py`, `models/inference/stand_reports/` — `stackhand-qwen38-27b:q8` **I09+I10 100% PASS** on L40: `host.load_peaks` & `host.log_errors` `window` parsed natively as `dict`, 0-char/0-tok diff, 13/13 Phoenix traces, -764 tok/turn saved, 171 inference tests, ruff + mypy clean).
- `6e3111f` / `27df0be` (2026-12-10 08:06): **H-P5** merged (`stackhand/handles/{history,executor,_context}.py` — ALL 14 Type-A history handles -> **36/36 handles executable**, dual Telegraf 1.40 + `history_gen` reader, real Group I GGUF tokenizers <=2000 tok, 22 new / 141 handles tests, ruff + mypy clean).
- `70ad65f` / `35c2cae` (2026-12-10 08:07): **E-F05** merged (`stackhand/eval/{results,replay,cli,runner,judge}.py` + `runs/e-f05-live-replay/` 8 secret-free files, `E16` recompute/compare + `E14` stand-free replay + live `srv-1c`/L40 Qwen3.8/Phoenix `07b3f515...`/Codex verification, 14 new / 99 eval tests, ruff clean).
- `d314df9` / `46e186d` (2026-12-10 08:47): **H-P6** merged (`stackhand/handles/{installer_script,lifecycle}.py` — production `H13` `SystemToolkitInstaller` + `H14` `SystemServerRemover` + `ToolkitInstanceMetadata` + live `clean-probe` install/fault-rollback/reconcile/uninstall/re-add 0-diff WITHOUT restore script, 16 new / 157 handles tests, ruff + mypy clean). ALL CP2 PHASES MERGED!
