# Group I (Inference & Ollama Baseline) — Decisions Log

## Inherited Canon & Root Decisions
- **Canon (2026-12-09, reviewed):** `docs/canon/architecture/inference.md`, `docs/canon/contracts/inference-client.md`, `docs/canon/design/ollama-baseline.md`.
- **Archive prototype note (2026-12-08):** `docs/sources/attachments/I/stackhand-group-i.patch` documented 4 loss modes in `langchain-ollama==1.2.0` / `langchain-core==1.9.2` / `ollama==0.6.5` / `httpx==0.28.1` (call ID replaced by UUID, string `'["cpu"]'` coerced to list, `tool_name` dropped on `ToolMessage` wire serialization, `additionalProperties: false` dropped from JSON Schema). Also note archive prototype retried both `network` and `timeout`, whereas current canon (`inference-client.md`, `I-3-turn.md`, `design_doc.md §4.2`) strictly retries ONLY `network` once and treats `timeout` (120s total deadline), `http`, and `protocol` as non-retryable terminal `Failure`s.
- **Root RD-003:** GPU hourly rate fixed at `$0.50/hour` (L40 48 GiB VRAM) for I11/E16 cost reporting.
- **Root RD-004:** Group I owns `stackhand/inference/`, `models/inference/`, `pytests/inference/`.

## Group I Implementation Decisions
- *(ID-001 pending Phase I-1 completion: exact public module exports & signatures in `stackhand/inference/` to share with Seniors A, H, U, E.)*
