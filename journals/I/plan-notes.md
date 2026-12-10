# Group I (Inference & Ollama Baseline) — Plan Notes & Watchpoints

## Peer Senior Coordinates
- Root: `fc8f1fcd-aebc-44e0-89e4-b377bc6c8a16`
- Senior A (Agents): `7b866296-d9ff-4079-a7cc-b0baba58fa9c`
- Senior H (Handles): `b6daab61-b7b4-481f-97a2-e34dc9023f53`
- Senior U (Interface): `848e266a-f518-46d9-a396-1b56b8155b2b`
- Senior E (Evaluation): `2a8a7af9-cb50-49e1-8d56-0dad1e73db67`

## Status Summary
- **Phases `I-1..I-5`, Post-`H-P4`, `I-5b / RD-006`, `I-6 Part 1`, and `I-6 Part 2a` (`I11`, `3de1e31`, pending merge):** ALL COMPLETE!
- **Exclusive L40 slot:** Released cleanly (`3` pre-existing tags only, 0 mutations on `web-01`/`srv-1c`), ready for Group E `E17`!

## Only Remaining Milestone for Group I: Phase `I-6 Part 2b` (`I12` + Joint ADR 008)
- **Trigger: `I-6 Part 2a` merged to `main`** → Immediately notify **Senior E** with exact merged `stackhand.inference.gpu_sampler` API, `TurnRunner(gpu_sampler=...)`, both build manifest identities + 4-role tracked prompt hashes from `models/inference/stand_reports/i11_live_paths.json`, and the `WorkGraphDeps(journal=journal, observer=None)` wiring tip for `E17`!
- **Trigger: Group E finishes live `E17` comparable cycles (`runs/<id_a>/` for `qwen38-27b` & `runs/<id_b>/` for `qwen36-35b-a3b-r38`)** →
  1. Run `python -m stackhand.inference.baseline compare` over both live `E17` cycles + `I11` (`i11_live_paths.json`) & `I-5`/`I-5b` stand reports.
  2. Persist final §8.1 comparison table & ADR 008 report (`models/inference/stand_reports/adr008_baseline_comparison.{json,md}`).
  3. On a dedicated canon branch (`canon-I-adr008`), add the joint **ADR 008** decision entry to `docs/canon/decisions.md` (with Group I sign-off `"группа I"` and Group E co-author sign-off `"группа E"`), run independent `canon-reviewer` (`Model: "inherit"`), obtain explicit agreement from **Senior E** (and verify zero unexpected impact on A/H/U), and submit to **Root Agent** for final CP4 merge!

## Closed Watchpoints
- [x] `I-1..I-4` CP1 deliverables & peer handoffs — CLOSED.
- [x] `I-5` + Post-`H-P4` + `I-5b / RD-006` live L40 verification (`qwen38-27b` & `qwen36-35b-a3b-r38`) — CLOSED.
- [x] `I-6 Part 1` deterministic analyzer & `E05` CLI check — CLOSED.
- [x] `I-6 Part 2a` uniform hardware `HardwareGpuSampler` + live `I11` two-path measurements on both comparable builds (`16` sessions, `99` attempts, `100%` Phoenix & `U13↔I11` parity) — **CLOSED (`3de1e31`)!**
- [ ] **Trigger: Any SDK upgrade (`langchain-ollama`, `langchain-core`, `ollama`, `httpx`)** → Re-run `test_pinned_sdk_baseline_reproduces_four_loss_modes`.
