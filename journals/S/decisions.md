# Group S — Decisions Log

## Standing Constraints (from Approved Plan `docs/plans/S/README.md`)
- **SD-001 (Separate Control Plane):** Sandbox runs strictly as an independent FastAPI + React SPA (`127.0.0.1:8090`, `stackhand/sandbox/`, `frontend-sandbox/`), never embedding mocks into Stackhand (`:8000`).
- **SD-002 (Protected Hosts & Anti-Lockout):** `clean-probe` and `bastion-svc` are never SSH-mutated; `/etc/ssh/sshd_config.d/10-stackhand-sandbox.conf` (`0644`, before `50-cloud-init.conf`) always passes `sshd -t` and preserves `root`, `eval-seed`, and `evalbot` in `AllowUsers`.
- **SD-003 (Eval-Only Stackhand Sync):** Live Stackhand reset uses `U-P10` (`GET /internal/sandbox/status` + `POST /internal/sandbox/reset`, strictly `env == "eval"`, `include_in_schema=False`). Direct SQLite fallback is strictly forbidden when `:8000` is alive in `--env client` (allowed ONLY when `:8000` is offline).
- **SD-004 (Relative Time Anchoring & 6 Logger Modes):** All 17 Type-A sources anchor to `now = apply_started_at` (UTC + `Europe/Moscow`), omit `tags.installation_id`, pass `validate_observation_line` + `parse_observation_stream`, and support all 6 `LoggerMode` values (`frozen_synthetic`, `live_telegraf`, `stale`, `empty`, `permission_denied`, `absent`).

## Phase `S-P1`–`S-P4` Decisions
- **SD-005 (`U-P10` Contract):** `GET /internal/sandbox/status` + `POST /internal/sandbox/reset` (with optional `inspected_at`).
- **SD-006 (`ApplyBackend` Interface):** `is_dry_run`, `precheck`, `apply`, `restore_stand_i`.
- **SD-007 (Pure-Python Deterministic OpenAPI/TS Export):** `stackhand/sandbox/openapi_export.py` -> `frontend-sandbox/src/api/{openapi.json,types.ts}`.
- **SD-008 (`Stand I` `bad-ssh` Targets Strictly in `stand_wg` Mode).**
- **SD-009 (HTTP `409` `stackhand_client_mode` Refusal for Live `--env client`).**
- **SD-010 (Zero Private Sibling Attribute Access — AST Verified).**
- **SD-011 (`CP-S1` Live Smoke Isolation in `stackhand/sandbox/smoke_cp_s1.py`).**
- **SD-012 (Worktree-Safe Built-SPA Test Guard in `pytests/sandbox/test_built_spa.py`).**
- **SD-013 (SSE + Automatic Job Polling Fallback in `frontend-sandbox/src/api/client.ts`).**
- **SD-014 (Applied vs Draft Revert Semantics per `S-P3-T02`).**
- **SD-015 (Backend-Authoritative Preset Catalog via `GET /api/presets`).**
- **SD-016 (Zero Hardcoded Public VPS IPs in Group S Sources & Tests).**
- **SD-017 (Sticky Flex-Shell Action Bar & Auto-Collapsed Completed Job Log — `CP-S2-F1`/`F3`).**

## Wave 2 Alignment (`S-P5`) Decisions
- **SD-018 (Single-Schema 17-Source Parity with `H-P12` & `E-F10` in `history_builder.py`):**
  - Derive every emitted `tags.kind` strictly via `_canonical_kind(src) -> SOURCES_BY_NAME[src].kind` (`9 metric`, `2 snapshot` [`jobs`, `backup_files`], `6 event`) and re-export `METRIC_SOURCES`, `SNAPSHOT_SOURCES`, `EVENT_SOURCES` from `stackhand.eval.history_gen`.
  - Emit 100% canonical Telegraf 1.40 & Group H v1 records across all 17 sources: batched `jobs` (`jobs_json`) and per-directory `backup_files` (`files_json`, empty & multi-dir + synced `ToolkitManifest` targets), `dirs` with both `tags.path` & `tags.dir`, `container_resources` using `docker` summary + `docker_container_{cpu,mem,blkio,net}`, `process` using canonical `procstat` (unix-ns `created_at`, zero raw `/proc` `read_bytes`/`write_bytes`), `web_probe` omitting `response_time`/`http_response_code` on failed connections, and aligned event measurement names + `event_ts` across all 6 event sources — while preserving zero `tags.installation_id`, non-empty `coverage` `position`, `apply_started_at` anchoring, all 6 `LoggerMode`s, and `sync_backup_path_with_passport`.
  - Rationale: closes External Audit Finding #3 end-to-end across all three layers (Group H live collectors/readers/readiness, Group E synthetic validator/generator, and Group S sandbox control plane) with zero schema divergence and zero API/OpenAPI drift.
