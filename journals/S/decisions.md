# Group S — Decisions Log

## Standing Constraints (from Approved Plan `docs/plans/S/README.md`)
- **SD-001 (Separate Control Plane):** Sandbox runs strictly as an independent FastAPI + React SPA (`127.0.0.1:8090`, `stackhand/sandbox/`, `frontend-sandbox/`), never embedding mocks into Stackhand (`:8000`).
- **SD-002 (Protected Hosts & Anti-Lockout):** `clean-probe` and `bastion-svc` are never SSH-mutated; `/etc/ssh/sshd_config.d/10-stackhand-sandbox.conf` (`0644`, before `50-cloud-init.conf`) always passes `sshd -t` and preserves `root`, `eval-seed`, and `evalbot` in `AllowUsers`.
- **SD-003 (Eval-Only Stackhand Sync):** Live Stackhand reset uses `U-P10` (`GET /internal/sandbox/status` + `POST /internal/sandbox/reset`, strictly `env == "eval"`, `include_in_schema=False`). Direct SQLite fallback is strictly forbidden when `:8000` is alive in `--env client` (allowed ONLY when `:8000` is offline).
- **SD-004 (Relative Time Anchoring & 6 Logger Modes):** All 17 Type-A sources anchor to `now = apply_started_at` (UTC + `Europe/Moscow`), omit `tags.installation_id`, pass `validate_observation_line` + `parse_observation_stream`, and support all 6 `LoggerMode` values (`frozen_synthetic`, `live_telegraf`, `stale`, `empty`, `permission_denied`, `absent`).

## Phase `S-P1` Decisions
- **SD-005 (`U-P10` Internal Sandbox API Contract — Agreed with Senior U):**
  - `GET /internal/sandbox/status` -> `{"env": "eval", "active_session_id": str | null, "protected_install": bool, "server_count": int}`.
  - `POST /internal/sandbox/reset` accepts `{"ssh_key": SecretStr | null, "servers": [{"server_id"?, "server_name", "ip", "ssh_user" (default "evalbot"), "ssh_key"?, "short_desc", "full_desc", "tags", "tags_short_desc", "tags_full_desc", "manifest_version" (default "1"), "operation_id"?, "inspected_at"?: datetime | null}]}`.
  - Verified live in `S-P2` against real `stackhand.app.api.create_app(env="eval"|"client")`.
- **SD-006 (`ApplyBackend` Precheck + Streaming Interface):**
  - `stackhand.sandbox.jobs.ApplyBackend` exposes `is_dry_run`, `async def precheck(state)`, `async def apply(state, *, job_id, emit)`, and (added in `S-P2`) `async def restore_stand_i(connection_mode, *, job_id, emit)`.
- **SD-007 (Pure-Python Deterministic TypeScript Contract Generation):**
  - `stackhand/sandbox/openapi_export.py` deterministically regenerates `frontend-sandbox/src/api/{openapi.json,types.ts}`, validated via `tsc --noEmit --strict`.
- **SD-008 (`Stand I` `bad-ssh` Targets Strictly in `stand_wg` Mode):**
  - `bad-ssh` (`10.0.1.20`/`10.0.1.21`) included only when `connection_mode == "stand_wg"`.

## Phase `S-P2` Decisions
- **SD-009 (HTTP `409` Code for Live `--env client` Refusal):**
  - `StackhandClientModeError` maps to HTTP `409` with `code="stackhand_client_mode"` and clear Russian diagnostic (`CLIENT_MODE_DIAGNOSTIC`) during Step-0 precheck, blocking both SSH mutations and silent SQLite fallback.
  - Rationale: distinguishes `client_mode` refusal cleanly from `protected_install` (`protected_phase`) and active-job conflict (`apply_in_progress`) for `S-P3` UI messaging.
- **SD-010 (Zero Private Sibling Attribute Access):**
  - Verified by AST audit across all of `stackhand/sandbox/` and `pytests/sandbox/`: `extract_backup_dirs_from_passport` imported from public `stackhand.app.production`; `TransportCredentials.get_ssh_key()` used publicly; 0 `_`-prefixed imports/attributes from sibling packages.
- **SD-011 (`CP-S1` Live Smoke Isolation):**
  - `stackhand/sandbox/smoke_cp_s1.py` encapsulates safe live 5-VPS `CP-S1` execution (`assert_smoke_targets_safe`, `check_wg_stand_intact`, `build_cp_s1_verification_plan`, `run_cp_s1_smoke`) so automated `pytest pytests/sandbox` never mutates live VPSes while giving Root an immediately runnable `CP-S1` harness.
