# Group E (Evaluation, Sandboxes & Release Verification) — Progress Log

## Current Status
- **Active Phase:** `E-F06` **COMPLETE** (awaiting Root merge into `main` & CP3 sign-off before final Phase `E-F07`)
- **Latest `main` merged in `coder-E`:** `63ac3dd`
- **Latest `group-E-code` commit:** `74b28494cab01426ed1fcd345f4da36eca2eeae4` (`74b2849`)
- **Active Branch (`senior-E`):** `group-E-docs`

## Phase History
| Phase | Tasks | Status | `group-E-code` Commit | `group-E-docs` Commit | Verified | Deferred / Notes |
|---|---|---|---|---|---|---|
| `E-F01` | E01, E07 | **Merged (`main@fab4475`)** | `a7c759f` | `3c56ed1` | `F01-T01..T07` PASS incl. live `clean-probe` (`164.92.107.75`) | Zero deferred checks |
| `canon-E-codex-judge` | RD-001 | **Merged (`main@3a059d0`)** | — | `204eaa3` | 10 Group E docs aligned to `codex exec`; `APPROVED` by `canon-reviewer` | Zero cross-group impact |
| `E-F02` | E02, E03, E04 | **Merged (`main@e710eb4`)** | `01d6762` | `b0b361b` | `F02-T01..T13` + E01 regressions PASS | Zero local deferred checks |
| `E-F03` | E05, E06, E12 | **Merged (`main@f9ce38c`)** | `155550f` | `75cfa73` | `F03-T01..T12` PASS; LIVE `codex exec` control pair & LIVE Ollama `node-isolate` verified | Multi-VM stand in `E-F04`/`E-F06` |
| `E-F04` | E08, E09, E10 | **Merged (`main@ad923dd`)** | `d63ed44` | `099f65f` | `F04-T01..T08` PASS; ALL 6 stand VPSes + `wg-stand` live-verified (`runs/e08-stand/`, `clean-probe` untouched) | Real `H13`/`H14` wired in `E-F06` |
| `E-F05` | E16, E14 | **Merged (`main@28abfdf`)** | `70ad65f` | `35c2cae` | `F05-T01..T11` PASS; LIVE `srv-1c`/Ollama/Phoenix/Codex + stand-free replay verified | `H-P5` Type-A handles now live |
| `E-F06` | E11, E13, E15 | **Ready for merge** | `74b2849` | pending commit | **All 21 acceptance checks (`F06-T01..T21`) PASS** — **786/786 full repo `pytests/` pass**, `ruff check` clean; **40/40 `system` variants PASS (`0` failed)** + **8/8 chain variants PASS** wired directly to real `H-P5` (36 handles), real `H-P6` (`H13`/`H14`), real `A-03..A-06`, real `U-P1..U-P7`, real `I-4` `ScriptedAttemptClient`; **LIVE CP3 admission & 8-verdict Codex CLI `judge-spot-check.md` saved in `runs/e-f06-admission/`!** | Flagged live DigitalOcean `/etc/ssh/sshd_config.d/50-cloud-init.conf` (`0600 root:root`) permission finding on `web-01`/`srv-1c` for Root/H review before `E-F07` |
| `E-F07` | E17, E18 | Next (Final) | — | — | — | Comparable baseline runs on L40 + joint `I12`/ADR 008 selection & release canary |
