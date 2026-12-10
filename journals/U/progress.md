# Group U — Progress Journal

**Owner:** Senior Agent U (`848e266a-f518-46d9-a396-1b56b8155b2b`)
**Scope:** Interface, Storage, Session API & Observability (`stackhand/app/`, `frontend/`, `pytests/app/`)
**Latest `main` synced:** `b350e02` (includes `U-P1..U-P8`, `A-01..A-07+`, `H-P1..H-P9`, `I-1..I-6 Part 2b`, `E-F01..E-F08 Stage 1`)

## Current Status
- **ALL GROUP U PHASES (`U-P1` .. `U-P9`) COMPLETE!**
- **Follow-up Phase `U-P9` (Audit-Driven Refactoring & Code Cleanliness):** **Complete (awaiting Root merge into `main`)**
- **`group-U-code` HEAD:** `4639f06a9787bea6773222504418e6dce6e4ed9b` (`4639f06`, synced on `main@8478929`, conflict-free with `main@b350e02`)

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
- **Code commit (`group-U-code`):** `4639f06` (synced on `main@8478929`, conflict-free with `main@b350e02`)
- **Delivered (`-425` net LOC across production files; `-132` excluding 293-line test relocation):**
  - **Unified secret scrubbing & public `materialize_known_hosts`:** Promoted hardened `scrub_secret_text` (with PEM + line-by-line >=8-char SSH key body scrubbing) in `stackhand/app/journal.py` and public `materialize_known_hosts` in `stackhand/app/preflight.py` (both re-exported in `stackhand/app/__init__.py`); replaced all 3 weaker/duplicate scrubbers (`preflight.py`, `api.py`, `removal.py`) and private imports (`install.py`); added 4 regression tests in `pytests/app/test_secret_scrubbing.py`.
  - **Clean `frontend/src/` tree:** Moved `frontend/src/api/typecheck_client.ts` -> `frontend/src/__tests__/api_typecheck.ts` (`"../api/types"`), updated `pytests/app/test_openapi_ts.py` to assert `tsc --noEmit --listFiles` actively compiles `api_typecheck.ts`, and confirmed zero test code bundled in freshly rebuilt `frontend/dist/` (`index-C9HcJNxf.js`, 302.37 kB).
  - **Deduplication & dead-code cleanup:** Fixed `HEXTEST_RE` -> `HEXTET_RE` in `frontend/src/utils/ip.ts`; extracted `StackhandApiClient.requestJson<T, E>` + `jsonPostInit` in `frontend/src/api/client.ts` (`-103` LOC) with 3 new Vitest suites (`frontend/src/__tests__/api_client.test.ts`); merged `_work_reader_from_hooks`/`_add_reader_from_hooks` -> `_open_reader_from_hooks` in `stackhand/app/production.py`; wired `TypeGuard[int]` `_is_non_neg_int` in `stackhand/app/metrics.py`; removed unused `PublicEventData` from `stackhand/app/api.py` (kept in `schemas.py` & `stackhand.app`); removed unused `refresh` icon from `frontend/src/components/Icons.tsx`; narrowed `test_production_acceptance_u15.py:746` to `(httpx.HTTPError, OSError)` and documented why the 11 remaining `# noqa: BLE001` tags are required under `.venv/bin/ruff 0.17.6`.
- **Verified checks (ALL PASS):**
  - Frontend: `tsc --noEmit` 0 errors, `npm run build` 0 errors, `vitest run` **7 files / 48 passed (48)**.
  - `ruff check stackhand/app pytests/app`: `All checks passed!`; `mypy stackhand/app pytests/app`: 0 issues across 37 source files.
  - `pytest pytests/app -v`: **123 passed**; full repo `pytest pytests/`: **927 passed, 4 skipped** (exit 0).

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
| U-P9 | Audit refactor & cleanliness | **Complete (pending Root merge)** | `4639f06` | *(this commit)* | 48/48 Vitest, 123/123 `pytests/app`, 927 passed full pytest, ruff+mypy clean |
