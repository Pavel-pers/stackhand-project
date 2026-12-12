# Group I (Inference & Ollama Baseline) — Plan Notes & Watchpoints

## Peer Senior Coordinates
- Root: `fc8f1fcd-aebc-44e0-89e4-b377bc6c8a16`
- Senior A (Agents): `7b866296-d9ff-4079-a7cc-b0baba58fa9c`
- Senior H (Handles): `b6daab61-b7b4-481f-97a2-e34dc9023f53`
- Senior U (Interface): `848e266a-f518-46d9-a396-1b56b8155b2b`
- Senior E (Evaluation): `2a8a7af9-cb50-49e1-8d56-0dad1e73db67`

## Status Summary
- **ALL 6 Core Group I Phases (`I-1..I-6` / `I01..I12`) + Audit Refactor (`I-7`, `0b87201`) + `e19-a10` Independent `I12` Reconciliation (`I-8`, `c0cce5b`) COMPLETE!** (`219/219` in `pytests/inference/`, `1,117 passed` full repo, `ruff` & `mypy` 0 errors across 30 files, `729/729` Group I ↔ Group E cross-audit checks matched with `0` unexplained discrepancies, `0` real stand public IPs / SSH keys / `/Users/` paths across code/reports/tests).

## Remaining Deferred Triggers (Next GPU Window / Final Canon Update)
1. **Final Canon ADR 008 Update (`docs/canon/decisions.md` & `docs/canon/traceability.md`):** Group I (`группа I`) has signed off on the `e19-a10` reconciled numbers in `models/inference/stand_reports/adr008_e19_a10_analysis.{json,md}`. Ready for rapid read-only canon review/sign-off if Root opens a canon branch updating ADR 008 with `e19-a10` results.
2. **Next GPU Window (`--resume`):** Complete the remaining `29` R2 leaves on `qwen38-27b` (`26` `init/e2e`, `2` `chain/06`, `1` `chain/07`) plus `R3..R5` (`27B`) / `R2..R5` (`35B-MoE`), human spot-check Repeat-1 judge verdicts (`0/135` & `0/129`), and run blocking E18 release verification; Group I's `python -m stackhand.inference.baseline adr008` is ready to re-reconcile cleanly in minutes.
3. **Format-Validity Follow-Up (`< 99%` §3.1 target):** Both `27B` (`93.81%` R1 / `93.57%` R1+R2 `fmt-json`) and `35B-MoE` (`94.08%` `fmt-json`, `93.37%` `fmt-schema`) remain below `99%`; future single-variable tuning cycles (prompt/schema/constrained decoding) remain gated via `stackhand.inference.baseline`.

## Closed Watchpoints
- [x] `I-1..I-4` CP1 deliverables & cross-group handoffs (A, H, U, E) — CLOSED.
- [x] `I-5` + Post-`H-P4` + `I-5b / RD-006` live L40 verification (`qwen38-27b` & `qwen36-35b-a3b-r38`) — CLOSED.
- [x] `I-6` Parts 1, 2a (`I11`), 2b (`I12` `440/440` `e17` cross-audit & draft joint ADR 008) — CLOSED.
- [x] `I-7` audit refactoring (`_artifacts.py` upsert/sanitizer/ps parser, 0 real public stand IPs across code/reports/tests, targeted dedup & typing polish) — CLOSED (`0b87201`).
- [x] Earlier `canon-adr008-rd005` (`e17` + `§8.2`) read-only sign-off — CLOSED (`APPROVED`).
- [x] `I-8` independent `I12` reconciliation for `e19-a10` full paired R1 (`215/215`) + R2 leader (`186/215`) (`729/729` checks, `0` unexplained discrepancies, `2,473/2,473` live token parity, Invariant 6 partial GPU honesty, `adr008_e19_a10_analysis.{json,md}`) — **CLOSED (`c0cce5b`)!**
- [ ] **Trigger: Any SDK upgrade (`langchain-ollama`, `langchain-core`, `ollama`, `httpx`)** → Re-run `test_pinned_sdk_baseline_reproduces_four_loss_modes`.
