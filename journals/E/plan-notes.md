# Group E — Plan Notes, Dependencies & Deferred Promises

## Completed Group E Roadmap (`E-F01` .. `E-F08`)
- **E-F01..E-F06:** Fully merged onto `main` (E01–E16 complete).
- **E-F07 Baseline (Merged `main@18c0867` / `CP4-baseline`):** Live paired `E17` Repeat-1 (`runs/e17-*`, Root manual audits `133/133` + `33/33` PASS) + `E18` (`runs/e18-release/`, `runs/e18-canary/` `40/40` `system`) + independent Group I `I12` cross-audit (**440/440 checks matched with 0 discrepancies**, **1,060/1,060 zero token drift**).
- **E-F08 (Stage 1 `2f21900` merged `main@70f17d8`; Stage 2 `47b20bf` Ready for merge):**
  - Fixed `E-BUG-6` (real `stackhand/agents/prompts/` + `--prompt-candidate`/`STACKHAND_PROMPT_CANDIDATE` + manifest `prompt_hashes` + `factor_diff`) and `E-BUG-5` (`merge_node_isolate_tool_calls`).
  - Executed 5-run live L40 screening shootout (`runs/exp-27b-{baseline-postfix,cand1-bookended,cand2-grounded,cand3-compact}` `24/24` each + `runs/exp-36moe-cand3-compact` `3/24` checkpointed strictly at `19:27:00 MSK`), `100%` HW GPU `nvidia_smi_l40_100ms`, `27/27` files 0 secrets / 0 DO-GPU public IPs, `151/151` `pytests/eval/`, `ruff` clean.
  - Published `runs/exp-screening-comparison.{json,md}` recommending `cand_3_compact_zeroshot` base (`RB 20/21 = 95.2%`, `-13.9%` prompt tokens) + 3 surgical groundedness cherry-picks from `cand_2_grounded` (`Judge 4/17 = 23.5%`, `fmt-schema 97.4%`).

## Immediate Remaining Endgame (`19:30–20:00 MSK`)
1. **`E-F09` Hygiene Refactoring Wave (on Root's signal):** Launch fresh `coder-agent` for the targeted ~5-min Group E hygiene cleanup (remove hardcoded `/Users/ppers/...` paths, clean up `mkdtemp()` leaks, consolidate `_as_text` & dead private helpers, full repo `pytest` + `ruff`).
2. **Joint ADR 008 + `RD-005` Canon Co-Sign (`docs/canon/decisions.md`):** Review & co-sign `canon-I-adr008` with Senior I and Root (`canon-reviewer`).
3. **Known Frozen v0.5 Dataset Backlog (Post-CP4):** 3 generated leaves (`clarify/03-c-connection-timeout`, `clarify/04-c-ssh-key-rejected`, `delegated/11-cafe-by-address`) have empty `"history": []` in `tests/` `input.json`; kept frozen to preserve `test_hash` invariance.

## Active Promises / Watchpoints
- [x] **P-E01..P-E03, P-E05:** Closed.
- [ ] **P-E04 (Trigger: only if Root requests RD-002 canon sync alongside ADR 008):** Check whether `docs/canon/design/sandbox.md` needs RD-002 alignment via `canon-reviewer`.
- [ ] **P-E06 (Trigger: post-ADR-008 full release sign-off):** Complete remaining repeats (`r=2..5`, `coverage_status="partial" -> "full"`) & post-ADR-008 model canary when authors schedule full 5-repeat budget (and optionally resume `exp-36moe-cand3-compact` remaining 21/24 variants).
