# Group I (Inference & Ollama Baseline) — Plan Notes & Watchpoints

## Peer Senior Coordinates
- Root: `fc8f1fcd-aebc-44e0-89e4-b377bc6c8a16`
- Senior A (Agents): `7b866296-d9ff-4079-a7cc-b0baba58fa9c`
- Senior H (Handles): `b6daab61-b7b4-481f-97a2-e34dc9023f53`
- Senior U (Interface): `848e266a-f518-46d9-a396-1b56b8155b2b`
- Senior E (Evaluation): `2a8a7af9-cb50-49e1-8d56-0dad1e73db67`

## Status Summary
- **ALL Group I Phases (`I-1..I-10`) COMPLETE!** (`225/225` in `pytests/inference/`, `1,122 passed` full repo, `ruff` & `mypy` 0 errors across 30 files, Group I canon `docs/canon/design/ollama-baseline.md` updated for `RD-007` / `E-F12` and **`VERDICT: APPROVED`** by independent read-only Canon Reviewer, `baseline.py` 100% parity-aligned with `E-F12` while keeping archived `e17` & `e19-a10` [`739/739`, `3,216/3,216` token parity] untouched, `0` real stand/GPU/VPS public IPs / SSH keys / personal paths across all Group I paths).

## Remaining Deferred Triggers (Post-Merge & Next Single-Change §8.2 Cycle)
1. **Cross-Group Smoke Once `E-F12` Merges to `main`:** Run Group I's `stackhand.inference.baseline` reconciliation against live `E-F12` `3-2-1` manifest/summary fixtures once `group-E-code` merges into `main`.
2. **Governance / Release Gates (Non-Group-I, Transparently Surfaced):** Repeat-1 human judge spot-check (`0/135` on 27B, `0/129` on 35B), separate blocking E18 system-test run, and explicit project-author ADR 008 sign-off (`final_adr008_status=closed_3_2_1_pending_author_signoff`, `author_decision_ownership=pending_authors`, `auto_rollback=False`, `previous_accepted_build=None`; final pre-release verification requires full `5×` `1 075` runs + blocking system checks per `RD-007`).
3. **Next Controlled Single-Change `§8.2` Experiment Cycle (in `3/2/1` per `RD-007`):** Both candidates remain below §3.1 `99%` format target (`27B` `93.2%`/`93.1%` across 2,220 ok turns; `35B` `94.1%`/`93.4%`), and `27B` minimal path `P95 = 202.40 s > 120 s` (`35B` `71.77 s ≤ 120 s`). Group I's `stackhand.inference.baseline` is ready to audit the next single-variable `3/2/1` cycle (`constrained_decoding`, English prompt rules, or fallback models per `next-experiment.md`).

## Closed Watchpoints
- [x] `I-1..I-4` CP1 deliverables & cross-group handoffs (A, H, U, E) — CLOSED.
- [x] `I-5` + Post-`H-P4` + `I-5b / RD-006` live L40 verification (`qwen38-27b` & `qwen36-35b-a3b-r38`) — CLOSED.
- [x] `I-6` Parts 1, 2a (`I11`), 2b (`I12` `440/440` `e17` cross-audit & draft joint ADR 008) — CLOSED.
- [x] `I-7` audit refactoring (`_artifacts.py` upsert/sanitizer/ps parser, 0 real public stand IPs across code/reports/tests, targeted dedup & typing polish) — CLOSED (`0b87201`).
- [x] `I-8` & `I-9` independent `I12` reconciliations for `e19-a10` (`729/729` -> closed `3/2/1` `490` obs `739/739`, `3,216/3,216` exact token parity, published in canon `8734584`) — CLOSED (`c0cce5b`, `c3bb6c2`).
- [x] `I-10` official `RD-007` / `E-F12` `3/2/1` strategy adoption in `docs/canon/design/ollama-baseline.md` (independent read-only Canon Reviewer **`VERDICT: APPROVED`**) and `stackhand/inference/baseline.py` (`53fce6a`, `225/225` inference tests, `1,122` repo tests, `ruff`/`mypy` clean) — **CLOSED!**
- [ ] **Trigger: Any SDK upgrade (`langchain-ollama`, `langchain-core`, `ollama`, `httpx`)** → Re-run `test_pinned_sdk_baseline_reproduces_four_loss_modes`.
