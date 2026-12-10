# Group U — Progress Journal

**Owner:** Senior Agent U (`848e266a-f518-46d9-a396-1b56b8155b2b`)
**Scope:** Interface, Storage, Session API & Observability (`stackhand/app/`, `frontend/`, `pytests/app/`)
**Latest `main` synced:** `e710eb4` (includes `I-1..I-3`, `H-P1..H-P2`, `U-P1..U-P2`, `A-01..A-02`, `E-F01..E-F02`)

## Current Phase
- **Phase:** `U-P3` (Two environments `U12`, SLI SQL/latency/GPU-cost `U13`, and pre-cleanup observations export & offline replay `U14`)
- **Status:** **Complete (awaiting Root merge into `main`)**
- **`group-U-code` HEAD:** `0c3d11db18101faaa957d4a081abbe5e0bd84d2b` (`0c3d11d`, direct fast-forward on `main@e710eb4`)
- **Next Phase:** `U-P4` (React/TS/Vite workspace chat, server list/detail & add form wired to real `H04` preflight — U06, U07) — ready to launch once Root merges `U-P3` and gives go-ahead.

## Completed Phases

### Phase `U-P1` — Server Records, Technical Journal & Public Chat History (`U01`, `U02`, `U05`)
- **Merged on `main`:** `4f3fd0e` (code `867e927`, docs `5eb067b`; 151/151 repo tests green).
- **Live cross-group closures achieved on `main@e710eb4`:**
  - `A-02` (`fdc647a`): `JournalStoreDispatchSink` & `ServerRepository`/`ServerRow(deferred_raiseload=True)` allowlist projections live-verified.
  - `I-3` (`0c9dc73`): `JournalStoreTurnObserver` live-verified against `JournalStore` + `ev` view + `SLI_SQL_QUERY`.

### Phase `U-P2` — Public REST/SSE API, Background Sessions & OpenAPI→TS Client Types (`U03`, `U04`)
- **Merged on `main`:** `dc498df` (code `64e5569`, docs `ec07aae`; 287/287 repo tests green, `tsc --noEmit` 0 errors, `ruff` & `mypy` clean).

### Phase `U-P3` — Two Environments, OTel→Phoenix Telemetry, SLI/Resource Metrics & Offline Replay (`U12`, `U13`, `U14`)
- **Code commit (`group-U-code`):** `0c3d11d` (direct on `main@e710eb4`)
- **Delivered:**
  - `stackhand/app/config.py` — `AppRuntimeConfig`, `build_client_config`, `build_stand_config` (strictly blocking tracing/Phoenix/external judge in `env="client"`, default `gpu_hourly_rate_usd=0.50` per RD-003), `SecretScrubbingJsonFormatter`, `configure_json_file_logger`.
  - `stackhand/app/telemetry.py` — `TelemetryRecorder` (strict no-op/0-exporter in client mode; isolated `TracerProvider` + `trace_model_call`/`trace_tool_call` yielding `TraceSpanContext(trace_id, span_id)` in stand mode; pre-serialization secret scrubbing on attributes & exceptions; `check_phoenix_otlp_smoke` CLI probe).
  - `stackhand/app/api.py` — Backward-compatible `create_app(..., config=..., static_dir=..., telemetry=...)` mounting Starlette `StaticFiles(html=True)` after API routes on the same single `127.0.0.1` uvicorn port.
  - `stackhand/app/metrics.py` — `compute_sli_report` (verbatim `operations.md` SQL over `ev` with UTC `[from, to)`, `env`, `series_id`, fixture exclusion, independent per-metric `NULL` incompleteness), `compute_latency_stats` (separate `sessions`, `model_physical_attempts`, `model_logical_calls`, and `minimal_work_path` with `P95 <= 120 s` budget applied ONLY to minimal prompt→answer), `compute_resource_stats` (role input lengths + measured-only GPU hours/cost with coverage).
  - `stackhand/app/replay.py` — `export_observations_bundle` / `save_observations_bundle` / `load_observations_bundle` (blocking `env="client"`, verifying `seq` contiguity & completeness), `extract_replay_from_bundle`, `ReplayedHandleExecutor` (validating directly against real `stackhand.handles.results.Observation` / `HandleError`, zero SSH), `diagnose_turn_divergence` (MR-1e `45 %` vs `81 %` localization), `compare_manifest_identities`.
  - `stackhand/app/db.py`, `journal.py`, `__init__.py` — Added `series_id` column/index & extended `ev` view, strengthened secret-key scrubbing, clean re-exports.
- **Verified checks:**
  - ALL 11 mandatory local checks `U-P3-T01` .. `U-P3-T11` PASS (`pytests/app`: 49/49; full `pytests/`: 395/395; `ruff`: clean; `mypy`: 0 issues across 25 files; `tsc --noEmit`: 0 errors).
  - **`U-P3-T12` live Arize Phoenix OTLP HTTP smoke PASS:** `python -m stackhand.app.telemetry --phoenix-smoke` against `http://127.0.0.1:6006/v1/traces` returned `healthz=200`, `otlp_http=[200, 200]`, `trace_id=a2913f9724b842af7307753f4c23dc86`, `phoenix_trace_verified=True` (queried back & confirmed indexed inside live Phoenix on L40!). Full multi-group stand e2e `T12` with `A-04`+`H`+`I-5`+`E-F04` explicitly deferred to `E-F05`/`U-P7`.

## Phase Roadmap & Status
| Phase | Tasks | Status | Code Commit | Docs Commit | Notes |
|---|---|---|---|---|---|
| U-P1 | U01, U02, U05 | **Merged** | `867e927` | `5eb067b` | Merged `main@4f3fd0e`; all T01–T12 PASS |
| U-P2 | U03, U04 | **Merged** | `64e5569` | `ec07aae` | Merged `main@dc498df`; all T01–T16 PASS |
| U-P3 | U12, U13, U14 | Complete (pending Root merge) | `0c3d11d` | *(this commit)* | All T01–T11 + live Phoenix OTLP smoke PASS; 395/395 full `pytests/` |
| U-P4 | U06, U07 | Pending | — | — | React workspace chat, server list/detail & add form (+ real H04 preflight) |
| U-P5 | U08, U09 | Pending | — | — | Card consent, single-run install & DB commit/reconcile (+ real H13) |
| U-P6 | U10, U11 | Pending | — | — | Server deletion, re-add, all §2.2 public outcomes (+ real H14) |
| U-P7 | U15 | Pending | — | — | Full end-to-end acceptance & operator guide |
