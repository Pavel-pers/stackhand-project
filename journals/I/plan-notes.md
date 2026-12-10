# Group I (Inference & Ollama Baseline) — Plan Notes & Watchpoints

## Peer Senior Coordinates
- Root: `fc8f1fcd-aebc-44e0-89e4-b377bc6c8a16`
- Senior A (Agents): `7b866296-d9ff-4079-a7cc-b0baba58fa9c`
- Senior H (Handles): `b6daab61-b7b4-481f-97a2-e34dc9023f53`
- Senior U (Interface): `848e266a-f518-46d9-a396-1b56b8155b2b`
- Senior E (Evaluation): `2a8a7af9-cb50-49e1-8d56-0dad1e73db67`

## Current Phase & Roadmap
1. **I-1..I-4 (CP1) — ALL MERGED (`2493df8`, `867f027`, `e710eb4`, `de44c12`).**
2. **I-5 (`I-5-stand.md`, CP2) — DONE (pending merge, `616f4c1`):** All 5 invariants & all 10 acceptance rows executed live on L40 Ollama `0.40.21` + offline tests (`513/513` repo tests green).
   - **Proactive peer notifications already sent:**
     - Senior A notified (`DC-A01-01` & `DC-A03-01` formally closed).
     - Senior H notified of Ollama `0.40.21` `PARSER qwen3.5` `$ref` bug (both required `window` AND optional `anyOf` `host.log_errors.window`); Senior H confirmed recursive `$ref` inlining in `H-P4`.
   - **Post-merge notification:** Notify Senior E (`2a8a7af9-cb50-49e1-8d56-0dad1e73db67`) & Senior U (`848e266a-f518-46d9-a396-1b56b8155b2b`) of persisted live L40 stand protocols in `models/inference/stand_reports/` (including verified `runtime_tag_digest`s, `build_hash`es, 12/12 Phoenix traces, and `Qwen3.6-35B-A3B` incompatibility verdict).
3. **I-6 (`I-6-baseline.md`, CP4) — NEXT (gated on Root decision + CP3/E15–E17):**
   - **Key Root Decision Needed Before I-6 Live Cycles:** `I-5` proved `stackhand-qwen38-27b:q8` is 100% baseline-compatible, while `stackhand-qwen36-35b-a3b:q8` is incompatible under `RENDERER qwen3.5` (no named `low`, drops pre-clarification thinking), leaving `i6_comparable_pair_ready=False` per `I-5-stand.md` «Ориентир». Note `Qwen3.6-35B-A3B` Q8 fits 100% in L40 VRAM (`35.33 GiB`) and is ~4x faster (`3.59s` vs `13.87s` short; `15.52s` vs `65.14s` @ 57k!). Await Root's architectural decision:
     - Option A: Proceed with `Qwen3.8-27B` as the sole baseline-compatible candidate under ADR 008 (recording `Qwen3.6-35B-A3B` incompatibility as the decisive evidence per `ollama-baseline.md` & `I-5-stand.md`), OR
     - Option B: Root authorizes a separate configuration/cycle testing `Qwen3.6-35B-A3B` with `RENDERER qwen3.8` (or a different second candidate), which would first require a fresh I-2 Modelfile + I-5 stand check before I-6 comparison.
   - **Ready to build locally in I-6 immediately if Root wants parallel prep:** The deterministic `I-6` analyzer/calculator module (local acceptance rows 1–5 of `I-6-baseline.md`: retry deduplication, percentile calculation with missing-end handling, GPU-second cost at `$0.50/h` RD-003 / custom rate / missing-rate / partial coverage, series comparability validator rejecting mixed digest / differing seeds / rubrics, AND closing the `I-4`/`I-6` `E05` CLI integration check against merged `stackhand.eval.runner`!).
   - **Re-check `I10` `first_turn` once Group H merges `H-P4` recursive `$ref` inlining** to confirm `host.load_peaks.window` parses cleanly as JSON `dict` (`format_valid=True`) on live `stackhand-qwen38-27b:q8`!

## Deferred Checks & Triggers
- [x] **Trigger: I-1/I-2 live L40 stand checks** → **CLOSED in I-5 (`616f4c1`)** (`models/inference/stand_reports/`).
- [x] **Trigger: Group A merges `A-03` (live LangGraph A06 loop)** → **CLOSED by `A-03` (`c4a45cb`)** + verified in `513/513` repo test run.
- [ ] **Trigger: I-5 merged to `main`** → Notify Senior E & Senior U of persisted live L40 protocols (`models/inference/stand_reports/`), verified digests, and `Qwen3.6-35B-A3B` incompatibility.
- [ ] **Trigger: Group H merges `H-P4` (recursive `$ref` inlining in `Handle.tool_schema()`)** → Re-run live `host.load_peaks` / `host.log_errors` smoke check on `stackhand-qwen38-27b:q8` to confirm `window` parses natively as `dict` (`format_valid=True`) before full E17/I-6 baseline runs.
- [ ] **Trigger: Group E merges `E-F03` (`E05` CLI runner — ALREADY on `main`!)** → Close `I-4` Row 12 / `I-6` Row «Интеграция E05» (`system` mode `[network, reply]` + missing fixture -> `incomplete`) via real E05 CLI in Phase `I-6`!
- [ ] **Trigger: Root decision on `Qwen3.6-35B-A3B` & completion of `E15`–`E17` / `U13`** → Execute `I-6` live I11/I12 comparable metrics + joint ADR 008 entry in `docs/canon/decisions.md` (via canon branch + `canon-reviewer` + Senior E agreement + Root merge).
- [ ] **Trigger: Any SDK upgrade (`langchain-ollama`, `langchain-core`, `ollama`, `httpx`)** → Re-run `test_pinned_sdk_baseline_reproduces_four_loss_modes`.
