# Group E (Evaluation, Sandboxes & Release Verification) — Progress Log

## Current Status
- **Active Phase:** `E-F08` (Runner Audit Fixes `E-BUG-6`/`E-BUG-5` + Live L40 Prompt/Catalog Screening Shootout) **COMPLETE & Ready for Merge**
- **Latest `main` merged in `coder-E` & `senior-E`:** `cdab834`
- **Latest `group-E-code` commit:** `47b20bf58b53a7476a514488d8d758a780feed7f` (`47b20bf`)
- **Active Branch (`senior-E`):** `group-E-docs`
- **Live Infrastructure State:** L40 GPU **released strictly at `19:27:00 MSK`** (`0` GPU calls after cutoff); all **6/6 stand VPSes** clean `Stand I`; `clean-probe` untouched.

## Phase History
| Phase | Tasks | Status | `group-E-code` Commit | `group-E-docs` Commit | Verified | Deferred / Notes |
|---|---|---|---|---|---|---|
| `E-F01` | E01, E07 | **Merged (`main@fab4475`)** | `a7c759f` | `3c56ed1` | `F01-T01..T07` PASS incl. live `clean-probe` (`164.92.107.75`) | Zero deferred checks |
| `canon-E-codex-judge` | RD-001 | **Merged (`main@3a059d0`)** | — | `204eaa3` | 10 Group E docs aligned to `codex exec`; `APPROVED` by `canon-reviewer` | Zero cross-group impact |
| `E-F02` | E02, E03, E04 | **Merged (`main@e710eb4`)** | `01d6762` | `b0b361b` | `F02-T01..T13` + E01 regressions PASS | Zero local deferred checks |
| `E-F03` | E05, E06, E12 | **Merged (`main@f9ce38c`)** | `155550f` | `75cfa73` | `F03-T01..T12` PASS; LIVE `codex exec` control pair & LIVE Ollama `node-isolate` verified | Multi-VM stand in `E-F04`/`E-F06` |
| `E-F04` | E08, E09, E10 | **Merged (`main@ad923dd`)** | `d63ed44` | `099f65f` | `F04-T01..T08` PASS; ALL 6 stand VPSes + `wg-stand` live-verified (`runs/e08-stand/`, `clean-probe` untouched) | Real `H13`/`H14` wired in `E-F06` |
| `E-F05` | E16, E14 | **Merged (`main@28abfdf`)** | `70ad65f` | `35c2cae` | `F05-T01..T11` PASS; LIVE `srv-1c`/Ollama/Phoenix/Codex + stand-free replay verified | `H-P5` Type-A handles now live |
| `E-F06` | E11, E13, E15 | **Merged (`main@3689941` / `8364c94`)** | `74b2849` | `8364c94` | `F06-T01..T21` PASS (**786/786** repo tests), 40/40 `system`, 8/8 chains, CP3 admission + 8-verdict Root manual audit PASSED | `50-cloud-init.conf` `0644` & `judge-orch-report` passport closed in `E-F07` |
| `E-F07` | E17, E18 | **Merged (`main@18c0867` / `CP4-baseline`)** | `2446ead` | `6570952` | `F07-T01..T12` PASS (**895/895** repo tests, **142/142** eval), live paired `E17` Repeat-1 (`133/133` + `33/33` Root audits PASS), `runs/e18-release/` & `runs/e18-canary/` (40/40 `system`) | `I12` independent cross-audit matched 440/440 checks with 0 discrepancies |
| `E-F08` | Stage 1 (`2f21900` merged `70f17d8`) + Stage 2 (`47b20bf`) | **Ready for merge** | `47b20bf` | current commit | `E-BUG-6` (`stackhand/agents/prompts/` + `--prompt-candidate`), `E-BUG-5` (`merge_node_isolate_tool_calls`), `--screening-slice` (`20` leaves / `24` variants), **151/151** `pytests/eval/`, `ruff` clean, **27/27 `runs/exp-*` files 0 secrets & 0 DO/GPU public IPs (~12.4 MB)**; **LIVE 5-run L40 shootout (`100%` HW GPU `nvidia_smi_l40_100ms`, `$0.50/h`):** `cand_3_compact_zeroshot` **RB `20/21 (95.2%, +23.8 pp)`**, Combined `23/38 (60.5%)`, `-13.9%` prompt tokens; `cand_2_grounded` highest Judge **`4/17 (23.5%)`** & `fmt-schema 97.4%`; `exp-36moe-cand3-compact` checkpointed cleanly at `19:27:00 MSK` (`3/3` 100% format/RB/judge) | Clear hybrid winner recommendation (`cand_3_compact_zeroshot` base + 3 surgical `cand_2_grounded` rules) in `runs/exp-screening-comparison.{json,md}`; next: `E-F09` hygiene wave & joint ADR 008 canon co-sign |
