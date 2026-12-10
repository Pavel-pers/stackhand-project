# Group I (Inference & Ollama Baseline) — Plan Notes & Watchpoints

## Peer Senior Coordinates
- Root: `fc8f1fcd-aebc-44e0-89e4-b377bc6c8a16`
- Senior A (Agents): `7b866296-d9ff-4079-a7cc-b0baba58fa9c`
- Senior H (Handles): `b6daab61-b7b4-481f-97a2-e34dc9023f53`
- Senior U (Interface): `848e266a-f518-46d9-a396-1b56b8155b2b`
- Senior E (Evaluation): `2a8a7af9-cb50-49e1-8d56-0dad1e73db67`

## Status Summary
- **Phases `I-1..I-5`, Post-`H-P4` Live I10 100% PASS, `I-6` Part 1 (`baseline.py`), and `I-5b / RD-006` (`qwen36-35b-a3b-r38`, `9ca134b`, pending merge):** ALL COMPLETE!
- **L40 Stand Tags Ready for CP4:** `stackhand-qwen38-27b:q8` (`fc2c2411...`) and `stackhand-qwen36-35b-a3b:q8-r38` (`80ca873d...`) — both 100% protocol/renderer/calibration/VRAM verified (`i6_comparable_pair_ready=True`), zero junk tags on L40!

## Remaining Live CP4 Work (Final Milestone for Group I!)
- **Trigger #2 — CP4 Ready (`I-6` Part 2: Live `I11` + `E17` Comparison & Joint ADR 008):**
  1. Receive live `runs/<id>/` cycles from CP4 (`E17` / `I11`) comparing **`stackhand-qwen38-27b:q8`** vs **`stackhand-qwen36-35b-a3b:q8-r38`** on the exact same «Программа-минимум» v0.5 portion & seeds, with uniform measured GPU occupancy and `$0.50/h` (`RD-003`).
  2. Run `python -m stackhand.inference.baseline compare` over both cycles + I11 minimal (4-call) & typical (5–7 call) path latencies and GPU cost, paying close attention to the exact trade-off discovered in `I-5b`: **~3.5–12× MoE speed advantage vs `Qwen3.6-35B-A3B`'s terminal-`answer` `call_count_zero` (`fmt-json`) drop (and whether A's retry-diagnostic loop recovers it cleanly vs `Qwen3.8-27B`'s ~100% first-turn compliance!)**.
  3. Draft the joint **ADR 008** entry in `docs/canon/decisions.md` (with Group I sign-off `"группа I"` and Group E co-author sign-off `"группа E"`) on a dedicated canon branch (`canon-I-adr008`), run independent `canon-reviewer` (`Model: "inherit"`), obtain explicit agreement from **Senior E** (and verify zero impact on A/H/U), and submit to **Root Agent** for final merge!

## Closed Watchpoints
- [x] `I-1..I-4` CP1 deliverables & peer handoffs — CLOSED.
- [x] `I-4` live A06 & `E05` CLI checks — CLOSED (`A-03` & `I-6` Part 1).
- [x] `I-5` + Post-`H-P4` live L40 `stackhand-qwen38-27b:q8` 100% PASS — CLOSED (`84c47cf`).
- [x] `I-5b / RD-006` controlled `RENDERER qwen3.8` single-variable verification of `stackhand-qwen36-35b-a3b:q8-r38` — **CLOSED (`9ca134b`)!**
- [ ] **Trigger: `I-5b` merged to `main`** → Notify **Senior E** of `QWEN36_35B_A3B_R38_PROFILE` (`stackhand-qwen36-35b-a3b:q8-r38`, `digest=80ca873d...`, `i6_comparable_pair_ready=True`) and the unvarnished terminal-`answer` `call_count_zero` finding for CP4 `E17`!
- [ ] **Trigger: Any SDK upgrade (`langchain-ollama`, `langchain-core`, `ollama`, `httpx`)** → Re-run `test_pinned_sdk_baseline_reproduces_four_loss_modes`.
