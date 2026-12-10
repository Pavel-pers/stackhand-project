# Group E (Evaluation, Sandboxes & Release Verification) — Progress Log

## Current Status
- **Active Phase:** `E-F05` **COMPLETE** (awaiting Root merge into `main` before starting `E-F06`)
- **Latest `main` merged in `coder-E`:** `4d5ef7c`
- **Latest `group-E-code` commit:** `70ad65fdbccc93c9065db7aeb113869a225e3efa` (`70ad65f`)
- **Active Branch (`senior-E`):** `group-E-docs`

## Phase History
| Phase | Tasks | Status | `group-E-code` Commit | `group-E-docs` Commit | Verified | Deferred / Notes |
|---|---|---|---|---|---|---|
| `E-F01` | E01, E07 | **Merged (`main@fab4475`)** | `a7c759f` | `3c56ed1` | `F01-T01..T07` PASS incl. live `clean-probe` (`164.92.107.75`) | Zero deferred checks |
| `canon-E-codex-judge` | RD-001 | **Merged (`main@3a059d0`)** | — | `204eaa3` | 10 Group E docs aligned to `codex exec`; `APPROVED` by `canon-reviewer` | Zero cross-group impact |
| `E-F02` | E02, E03, E04 | **Merged (`main@e710eb4`)** | `01d6762` | `b0b361b` | `F02-T01..T13` + E01 regressions PASS | Zero local deferred checks |
| `E-F03` | E05, E06, E12 | **Merged (`main@f9ce38c`)** | `155550f` | `75cfa73` | `F03-T01..T12` PASS; LIVE `codex exec` control pair & LIVE Ollama `node-isolate` verified | Multi-VM stand in `E-F04`/`E-F06` |
| `E-F04` | E08, E09, E10 | **Merged (`main@ad923dd`)** | `d63ed44` | `099f65f` | `F04-T01..T08` PASS; ALL 6 stand VPSes + `wg-stand` live-verified (`runs/e08-stand/`, `clean-probe` untouched) | `P-E05`: live Telegraf (`H-P5`) & H13 installer (`H-P6`) legs |
| `E-F05` | E16, E14 | **Ready for merge** | `70ad65f` | pending commit | **All 11 acceptance tests (`F05-T01..T11`) PASS** — **724/724 full repo `pytests/` pass** (99/99 `pytests/eval/`), `ruff check` clean; **LIVE `main/e2e/info/05-disk-usage-1c` on `srv-1c` + L40 Ollama (`fmt=5/5`) + L40 Phoenix (`trace_id=07b3f515...`, indexed!) + live Codex CLI judge + stand-free replay (0 SSH after SQLite delete!) + `system/chat-limit/02` C via `ScriptedAttemptClient` verified!** | Live `F05-T08` used transparent read-only `insp_volumes` bridge for `host.volumes_usage` pending `H-P5` merge |
| `E-F06` | E11, E13, E15 | Next | — | — | — | System suite, all 7 chains, baseline admission (will close `P-E05` once `H-P5`/`H-P6` & `A-06`/`A-07` land) |
| `E-F07` | E17, E18 | Not started | — | — | — | Two comparable baseline cycles on L40 + ADR 008 & release canary |
