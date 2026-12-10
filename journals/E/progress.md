# Group E (Evaluation, Sandboxes & Release Verification) — Progress Log

## Current Status
- **Active Phase:** `E-F09` (Final Audit Cleanliness & Hygiene Wave) **COMPLETE & Ready for Final Merge into `main`**
- **Latest `main` merged in `coder-E` & `senior-E`:** `9f3280d` (includes merged `E-F08`, `A-10` promoted prompts, and co-signed `canon-adr008-rd005`)
- **Latest `group-E-code` commit:** `98c548cabe94a539652039b7fca241564f814b75` (`98c548c`; feature commit `14be15b`)
- **Active Branch (`senior-E`):** `group-E-docs`
- **Live Infrastructure State:** L40 GPU **100% idle & released**; all **6/6 stand VPSes** clean `Stand I`; `clean-probe` untouched; **0 active subagents**.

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
| `E-F08` | Stage 1 (`2f21900` -> `70f17d8`) + Stage 2 (`47b20bf` -> `17a1452`) | **Merged (`main@17a1452`)** | `47b20bf` | `6652d5f` | `E-BUG-6`/`E-BUG-5` + `--screening-slice` (20 leaves/24 vars) + live 5-run L40 shootout (`cand_3_compact_zeroshot` RB `20/21 = 95.2%` [`+23.8 pp`], `-13.9%` tok; `cand_2_grounded` Judge `4/17 = 23.5%`, `fmt-schema 97.4%`; promoted into `stackhand/agents/prompts/*.md` in `A-10`) | `canon-adr008-rd005` co-signed `APPROVED` by Group E & merged into `main@9f3280d` |
| `E-F09` | Final audit hygiene wave | **Ready for merge** | `98c548c` (`14be15b`) | current commit | **0 `/Users/ppers` paths** (`stackhand/eval`, `pytests/eval`, `runs/e07-clean-probe`), **0 raw `mkdtemp()` leaks** (12/12 converted to auto-reclaimed `TemporaryDirectory` / `_work_dir_scope`), safe `asyncssh` `_as_text` in `probe_host.py`/`stand_provision.py`, 3 confirmed dead symbols deleted (`_sha256_json`, `_parse_sse_text`, `VALID_CODE_PREFIXES`), mtime/size-cached `load_forbidden_public_ip_map`; **`ruff` clean**, **`159/159` `pytests/eval`**, **`799/799` non-eval (`4 skipped`)** | Strictly 12 allowed files; `tests/`, `runs/e17-*`, `runs/e18-*`, `runs/exp-*` untouched |
