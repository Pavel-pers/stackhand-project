# Group I (Inference & Ollama Baseline) — Progress Log

## Current Status
- **Active Phase:** `I-5` (`docs/plans/I/I-5-stand.md`, live L40 Ollama `0.40.21` stand verification & I10 long context) — **READY FOR MERGE TO `main`** (awaiting Root merge & Root direction on Phase `I-6` / ADR 008 gate!)
- **Base `main` revision merged into `group-I-code` & `group-I-docs`:** `7956566` (includes `A-04`, `U-P4`, `E-F03`, `H-P2`)
- **Active coder:** None (both Phase I-5 coder and Main Sync coder retired via `manage_subagents(Action="kill")`)
- **Code branch (`group-I-code`) commit:** `616f4c1` (`616f4c18856a944eab6467db0ec3f1d1565c7ebd`, merging `9fbf319` + `main@7956566`)
- **Docs branch (`group-I-docs`) commit:** pending commit of this update

## Phase History
| Phase | Tasks | Status | Code Commit | Docs Commit | Verified | Deferred / Trigger |
|---|---|---|---|---|---|---|
| I-1 | I01–I03 | Merged (`2493df8`) | `82a1e6f` | `0391718` | All 7 invariants & 9 acceptance rows (`45 passed`). Live L40 checks closed in I-5 (`Qwen3.8-27B` PASS; `Qwen3.6-35B-A3B` INCOMPATIBLE). | SDK 4-loss re-check → any SDK bump. |
| I-2 | I04–I05 (local) | Merged (`867f027`) | `4394072` | `0dbeda7` | Both Modelfiles, `SHA256SUMS`, Ollama `0.40.21` renderers, verified GGUF tokenizer, `57344`/`57345` gates, H02 counter (`231 passed`). Live L40 calibration closed in I-5 (`0-char diff`, `0-token delta` on `short` & `57344`!). | None (closed in I-5). |
| I-3 | I05, I07–I08 | Merged (`e710eb4`) | `ea946b1` | `da8c7f9` | `TurnRunner`/`run_turn`, two-phase A06 admission, single `network` retry, Stop, `RunBuildIdentity`, `JournalStoreTurnObserver` (`307 passed`). Live A06 graph verified in `A-03` (`c4a45cb`). | None. |
| I-4 | I06 + interfaces | Merged (`de44c12`) | `faaad11` | `ea0587b` | `ScriptedAttemptClient`, `ScriptedProvenance`, `scripted_examples`, all 6 invariants & 12 rows (`402 passed`). A06 live-graph check closed by `A-03` (`c4a45cb`). | Full `E05` CLI check (`I-4` Row 12) → re-verify in `I-6` (explicitly listed in `I-6-baseline.md` Row «Интеграция E05»). |
| I-5 | I04–I05 (stand), I09–I10 | Ready for merge | `616f4c1` | current | Live L40 Ollama `0.40.21` verification of BOTH pinned tags (`stackhand-qwen38-27b:q8` **COMPATIBLE**; `stackhand-qwen36-35b-a3b:q8` **INCOMPATIBLE** under `RENDERER qwen3.5` — no named `low`, drops thinking after `[Граф]` & user `prompt`), 0-char render diff & 0-token `prompt_eval_count` delta on 12/12 live calls (`short`, `57344`, I10 up to `54,539`), `57345` 0-POST refusal, 100% 64k VRAM fit for both models, 12/12 live Arize Phoenix OTel traces indexed, I10 catalog parity + 26-tool agent progression + long add-server curator isolation, persisted reports in `models/inference/stand_reports/`, `513 passed` full repo (`154` in `pytests/inference/`), `ruff`/`mypy` clean. | **Gate for I-6:** `i6_comparable_pair_ready=False` due to `Qwen3.6-35B-A3B` incompatibility under `RENDERER qwen3.5` (awaiting Root direction). Also flagged `$ref: "#/$defs/Window"` Ollama `qwen3.5` parser stringification to Senior H (fix scheduled for `H-P4`). |
| I-6 | I11–I12 | Next (CP4) | — | — | — | Needs Root decision on single-compatible-model vs alternate-candidate I-6 scope + Group H `$ref` fix (`H-P4`) + E15–E17 comparable runs |
