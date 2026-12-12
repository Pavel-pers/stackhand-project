# Group I (Inference & Ollama Baseline) — Plan Notes & Watchpoints

## Peer Senior Coordinates
- Root: `fc8f1fcd-aebc-44e0-89e4-b377bc6c8a16`
- Senior A (Agents): `7b866296-d9ff-4079-a7cc-b0baba58fa9c`
- Senior H (Handles): `b6daab61-b7b4-481f-97a2-e34dc9023f53`
- Senior U (Interface): `848e266a-f518-46d9-a396-1b56b8155b2b`
- Senior E (Evaluation): `2a8a7af9-cb50-49e1-8d56-0dad1e73db67`

## Status Summary
- **ALL 6 Core Group I Phases (`I-1..I-6` / `I01..I12`) + Audit Refactor (`I-7`, `0b87201`) + `e19-a10` `I12` Reconciliations (`I-8` `c0cce5b` & closed `3/2/1` `I-9` `c3bb6c2`) COMPLETE!** (`220/220` in `pytests/inference/`, `1,117 passed` full repo, `ruff` & `mypy` 0 errors across 30 files, **`739/739`** Group I ↔ Group E cross-audit checks matched with `0` unexplained discrepancies, **`3,216/3,216`** exact live token parity across `3,220` sends, `0` real stand/GPU/VPS public IPs / SSH keys / `/Users/` paths across all Group I paths).

## Remaining Deferred Triggers (Governance & Next Single-Change §8.2 Cycle)
1. **Canon ADR 008 Refresh (`docs/canon/decisions.md` & `docs/canon/traceability.md`):** Group I (`группа I`) has explicitly signed off (`APPROVED`) on updating canon with the closed `3/2/1` (`490` obs) reconciled figures from `models/inference/stand_reports/adr008_e19_a10_analysis.{json,md}`. Ready for read-only canon diff verification if Root requests it.
2. **Governance / Release Gates (Non-Group-I, Transparently Surfaced):** Repeat-1 human judge spot-check (`0/135` on 27B, `0/129` on 35B), separate blocking E18 system-test run, and explicit project-author ADR 008 sign-off (`final_adr008_status=closed_3_2_1_pending_author_signoff`, `author_decision_ownership=pending_authors`, `auto_rollback=False`, `previous_accepted_build=None`; strict 5-repeat coverage consciously replaced by user-approved `3/2/1` scheme).
3. **Next Controlled Single-Change `§8.2` Experiment Cycle (Post-Author Review):** Both candidates remain below §3.1 `99%` format target (`27B` `93.2%`/`93.1%` across 2,220 ok turns; `35B` `94.1%`/`93.4%`), and `27B` minimal path `P95 = 202.40 s > 120 s` (`35B` `71.77 s ≤ 120 s`). Group I's `stackhand.inference.baseline` is ready to audit the next single-variable cycle (`constrained_decoding`, English prompt rules, or fallback models per `next-experiment.md`).

## Closed Watchpoints
- [x] `I-1..I-4` CP1 deliverables & cross-group handoffs (A, H, U, E) — CLOSED.
- [x] `I-5` + Post-`H-P4` + `I-5b / RD-006` live L40 verification (`qwen38-27b` & `qwen36-35b-a3b-r38`) — CLOSED.
- [x] `I-6` Parts 1, 2a (`I11`), 2b (`I12` `440/440` `e17` cross-audit & draft joint ADR 008) — CLOSED.
- [x] `I-7` audit refactoring (`_artifacts.py` upsert/sanitizer/ps parser, 0 real public stand IPs across code/reports/tests, targeted dedup & typing polish) — CLOSED (`0b87201`).
- [x] Earlier `canon-adr008-rd005` (`e17` + `§8.2`) read-only sign-off — CLOSED (`APPROVED`).
- [x] `I-8` independent `I12` reconciliation for `e19-a10` full paired R1 (`215/215`) + partial R2 leader (`186/215`) (`729/729` checks, `2,473/2,473` live token parity, merged & published in canon `566785b`) — CLOSED (`c0cce5b`).
- [x] `I-9` independent `I12` reconciliation for closed `e19-a10` `3/2/1` cycle (`489/489` planned + `1` extra append-only R2 = `490` obs on 27B, `215/215` R1 on 35B; `739/739` checks, `0` unexplained discrepancies, `3,216/3,216` exact token parity, Invariant 6 `2,222/2,224` HW GPU honesty, `Stand I` `5/5` clean, `0` real public IPs across all Group I paths) — **CLOSED (`c3bb6c2`)!**
- [ ] **Trigger: Any SDK upgrade (`langchain-ollama`, `langchain-core`, `ollama`, `httpx`)** → Re-run `test_pinned_sdk_baseline_reproduces_four_loss_modes`.
