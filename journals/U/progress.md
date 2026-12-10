# Group U — Progress Journal

**Owner:** Senior Agent U (`848e266a-f518-46d9-a396-1b56b8155b2b`)
**Scope:** Interface, Storage, Session API & Observability (`stackhand/app/`, `frontend/`, `pytests/app/`)
**Latest `main` synced:** `da768d0` (includes `U-P1..U-P9`, `A-01..A-11`, `H-P1..H-P10`, `I-1..I-6 Part 2b`, `E-F01..E-F09`, `S-P1`)

## Current Status
- **ALL GROUP U PHASES (`U-P1` .. `U-P10`) COMPLETE!**
- **Wave `U-P10` (Eval-Only Internal Sandbox Status & Atomic Reset for Group S `S-P2`):** **Complete (awaiting Root merge into `main`)**
- **`group-U-code` HEAD:** `f37ac889d62c6d055464b30779acdac0e516ba87` (`f37ac88`, direct fast-forward on `main@da768d0`)

## Completed Phases

### Phase `U-P1` — Server Records, Technical Journal & Public Chat History (`U01`, `U02`, `U05`)
- **Merged on `main`:** `4f3fd0e` (code `867e927`, docs `5eb067b`; `U-P1-T01..T12` PASS).

### Phase `U-P2` — Public REST/SSE API, Background Sessions & OpenAPI→TS Client Types (`U03`, `U04`)
- **Merged on `main`:** `dc498df` (code `64e5569`, docs `ec07aae`; `U-P2-T01..T16` PASS).

### Phase `U-P3` — Two Environments, OTel→Phoenix Telemetry, SLI/Resource Metrics & Offline Replay (`U12`, `U13`, `U14`)
- **Merged on `main`:** `de44c12` (code `0c3d11d`, docs `0f32388`; `U-P3-T01..T11` + live Phoenix OTLP smoke PASS; `I-5` verified 12/12 live L40 Ollama attempts indexed in Phoenix; `I-6` Part 1 verified bit-for-bit R-7 & GPU-cost parity).

### Phase `U-P4` — React/TS/Vite Workspace Chat, Servers, Add Form & Real `H04` Preflight (`U06`, `U07`)
- **Merged on `main`:** `4c7c1b8` (code `fdb92d2`, docs `ee50509`; `U-P4-T01..T13` PASS).

### Phase `U-P5` — Card Consent UI (`U08`) & Atomic Install/Commit/Reconciliation (`U09`)
- **Merged on `main`:** `8d5f9e1` (code `0d8da7a`, docs `fa18ab4`; `U-P5-T01..T14` + `T15` sim PASS; RD-005 `120 s`/`60 s` timeouts locked).

### Phase `U-P6` — Server Deletion, Re-Add (`U10`) & Complete §2.2 Public Outcomes (`U11`)
- **Merged on `main`:** merged onto `main` (`e8e31d0`, `372a590`; `U-P6-T01..T18` PASS; 101 `pytests/app` + 28 Vitest).

### Phase `U-P7` — Production Assembly, Full U15 Acceptance & Operator Runbook / Pilot Guide (`U15`)
- **Merged on `main`:** code `1105682`, docs `afdce1b` (`U-P7-T01..T18` PASS; `create_production_app`, `python -m stackhand.app`, `stackhand/app/OPERATIONS.md`, live Phoenix trace `ad5f6d88...`, `SIGKILL` subprocess durability, `/favicon.ico` 200).

### Phase `U-P8` — Live Chromium UX Inline `**bold**` Rendering & `replay.py` / `test_u_p7_t16` UUID Flake Fix
- **Merged on `main`:** code `5b01f77`, docs `ddd9ea4` (`AssistantText.tsx` safe pure-React `**bold**` renderer, `replay.py` `_strip_transport_ids_for_search`, 45/45 Vitest, 50/50 stress check on `test_u_p7_t16`).

### Phase `U-P9` — Audit-Driven Surgical Refactoring & Code Cleanliness
- **Merged on `main`:** code `4639f06`, docs `a2cc660` (`-425` net production LOC, unified `scrub_secret_text` + `materialize_known_hosts`, `api_typecheck.ts` relocation, `requestJson<T, E>`, 48/48 Vitest, 123/123 `pytests/app`).

### Wave `U-P10` — Eval-Only Internal Sandbox Status & Atomic Reset Endpoints (Prerequisite for Group S `S-P2`)
- **Code commit (`group-U-code`):** `f37ac88` (direct fast-forward on `main@da768d0`, includes `A-11`, `H-P10`, `S-P1`)
- **Delivered:**
  - `stackhand/app/api.py` & `stackhand/app/schemas.py` — Registered strictly when `effective_env == "eval"` (both `include_in_schema=False`, before `StaticFiles` mount; `404` in `--env client`, zero drift in `frontend/openapi.json`):
    - `GET /internal/sandbox/status` -> `SandboxStatusResponse` (`env`, `active_session_id`, `protected_install`, `server_count`).
    - `POST /internal/sandbox/reset` -> `SandboxResetResponse` (`ok`, `env`, `cleared_tables=6`, `server_count`, `server_ids`) accepting `SandboxResetRequest` (`ssh_key: SecretStr | None`, `servers: list[SandboxResetServerInput]` with optional `server_id`, per-server `ssh_key`, `manifest_version`, `operation_id`, `inspected_at` UTC normalization). Pre-validates all U01 rules (`422`) before mutating anything; rejects `409 protected_phase` when `protected_install=True`; cancels active background task & closes SSE queues cleanly before wiping; wipes all 6 SQLite tables in FK-safe order (`feedback_records`, `model_dispatch_validations`, `journal_events`, `servers`, `install_intents`, `allocated_server_ids`) + re-seeds servers atomically in one `immediate_transaction` via `ServerRepository` (preserving WAL file inode). Hardened `_sanitize_request_validation_errors` recursively scrubs raw secret strings across top-level & nested `servers[*].ssh_key`.
  - `stackhand/app/{sessions,graph_adapter,servers,production,__init__}.py` — Added public `SessionManager.get_sandbox_status_state()`, `reset_guard()`, `reset_runtime_state()`, `LangGraphSessionRunner.reset_runtime_state()`, `ServerRepository.count_servers()` & same-transaction `create_install_intent_in_session` / `inspected_at` support, `ResettableBudgetRegistry` protocol, and end-to-end wiring of all 4 public cache-reset hooks (`SessionManager`, `LangGraphSessionRunner`, `SystemToolkitInstaller.clear_runtime_state()`, `SessionBudgetRegistry.clear()`) in `create_production_app(...)` with zero private `_` access on Groups H or A.
  - `pytests/app/test_sandbox_internal_u10.py` *(new, 30 tests)* — Full coverage of client `404`/OpenAPI invariance, status states, 6-table atomic wipe+seed & rollback, all 4 public cache resets, `409 protected_phase`, SSE/task cancellation, 17-case `422` pre-validation, secret hygiene across `200/409/422/500`/journal/logs, and `create_production_app` eval/client wiring.
- **Verified checks (ALL PASS):**
  - `ruff check stackhand/app pytests/app`: `All checks passed!`; `mypy stackhand/app pytests/app`: 0 issues across 38 source files.
  - `pytest pytests/app/test_sandbox_internal_u10.py pytests/app/test_openapi_ts.py`: **32 passed**.
  - `pytest pytests/app`: **153 passed** (0 failed).
  - Full repo `pytest -q pytests/`: exit `0` (**100% pass**, 0 failed, 4 pre-existing non-U skips).

## Complete Phase Roadmap
| Phase | Tasks | Status | Code Commit | Docs Commit | Notes |
|---|---|---|---|---|---|
| U-P1 | U01, U02, U05 | **Merged** | `867e927` | `5eb067b` | All T01–T12 PASS |
| U-P2 | U03, U04 | **Merged** | `64e5569` | `ec07aae` | All T01–T16 PASS |
| U-P3 | U12, U13, U14 | **Merged** | `0c3d11d` | `0f32388` | T01–T11 + live Phoenix smoke PASS |
| U-P4 | U06, U07 | **Merged** | `fdb92d2` | `ee50509` | All T01–T13 PASS |
| U-P5 | U08, U09 | **Merged** | `0d8da7a` | `fa18ab4` | T01–T14 + T15 sim PASS |
| U-P6 | U10, U11 | **Merged** | `e8e31d0` | `372a590` | All T01–T18 PASS |
| U-P7 | U15 | **Merged** | `1105682` | `afdce1b` | All T01–T18 PASS; zero-mock production app + runbook |
| U-P8 | UX `**bold**` & `replay.py` flake | **Merged** | `5b01f77` | `ddd9ea4` | 45/45 Vitest, 50/50 stress, 905 passed full pytest |
| U-P9 | Audit refactor & cleanliness | **Merged** | `4639f06` | `a2cc660` | 48/48 Vitest, 123/123 `pytests/app`, 927 passed full pytest |
| U-P10 | Eval-only sandbox status & reset | **Complete (pending Root merge)** | `f37ac88` | *(this commit)* | 30 new tests, 153/153 `pytests/app`, full `pytests/` 100% green, OpenAPI byte-identical |
