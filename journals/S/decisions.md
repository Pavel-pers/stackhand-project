# Group S — Decisions Log

## Standing Constraints (from Approved Plan `docs/plans/S/README.md`)
- **SD-001 (Separate Control Plane):** Sandbox runs strictly as an independent FastAPI + React SPA (`127.0.0.1:8090`, `stackhand/sandbox/`, `frontend-sandbox/`), never embedding mocks into Stackhand (`:8000`).
- **SD-002 (Protected Hosts & Anti-Lockout):** `clean-probe` and `bastion-svc` are never SSH-mutated; `/etc/ssh/sshd_config.d/10-stackhand-sandbox.conf` (`0644`, before `50-cloud-init.conf`) always passes `sshd -t` and preserves `root`, `eval-seed`, and `evalbot` in `AllowUsers`.
- **SD-003 (Eval-Only Stackhand Sync):** Live Stackhand reset uses `U-P10` (`GET /internal/sandbox/status` + `POST /internal/sandbox/reset`, strictly `env == "eval"`, `include_in_schema=False`). Direct SQLite fallback is strictly forbidden when `:8000` is alive in `--env client` (allowed ONLY when `:8000` is offline).
- **SD-004 (Relative Time Anchoring & 6 Logger Modes):** All 17 Type-A sources anchor to `now = apply_started_at` (UTC + `Europe/Moscow`), omit `tags.installation_id`, pass `validate_observation_line` + `parse_observation_stream`, and support all 6 `LoggerMode` values (`frozen_synthetic`, `live_telegraf`, `stale`, `empty`, `permission_denied`, `absent`).

## Phase `S-P1` Decisions
- **SD-005 (`U-P10` Internal Sandbox API Contract — Agreed with Senior U):**
  - `GET /internal/sandbox/status` (registered strictly when `env == "eval"`, `include_in_schema=False`, `404` in `--env client`) returns:
    `{"env": "eval", "active_session_id": str | null, "protected_install": bool, "server_count": int}`.
  - `POST /internal/sandbox/reset` accepts:
    `{"ssh_key": SecretStr | null, "servers": [{"server_id"?, "server_name", "ip", "ssh_user" (default "evalbot"), "ssh_key"?, "short_desc", "full_desc", "tags", "tags_short_desc", "tags_full_desc", "manifest_version" (default "1"), "operation_id"?, "inspected_at"?: datetime | null}]}`.
  - Status codes: `404` in `--env client`, `409` (`{"code": "protected_phase", "message": "..."}`) on `protected_install=True`, `422` on U01/IP/missing-key errors, `200` `{"ok": true, "env": "eval", "cleared_tables": 6, "server_count": int, "server_ids": [str, ...]}`.
  - Rationale: aligns `S-P1` (`status.py`) and `S-P2` (`stackhand_sync.py`) 1-to-1 with `U-P10` without private attribute coupling.
- **SD-006 (`ApplyBackend` Precheck + Streaming Interface for `S-P2`):**
  - `stackhand.sandbox.jobs.ApplyBackend` exposes `is_dry_run`, `async def precheck(state)` (raises `ApplyConflictError` -> HTTP `409` before job creation for Step-0 `protected_install` guards), and `async def apply(state, *, job_id, emit) -> ApplyResult`.
  - Rationale: lets `S-P2` plug `LiveApplyBackend` cleanly into `JobManager` and `/api/apply` without changing `S-P1` job/SSE machinery.
- **SD-007 (Pure-Python Deterministic TypeScript Contract Generation):**
  - `stackhand/sandbox/openapi_export.py` generates both `frontend-sandbox/src/api/openapi.json` and strict-TS `frontend-sandbox/src/api/types.ts` directly from the FastAPI OpenAPI schema in pure Python (zero extra npm dependencies required in `S-P1`, verified via `tsc --noEmit --strict`).
  - Rationale: enables `S-P1` to deliver a verified TS contract ahead of `frontend-sandbox/` initialization in `S-P3`, and keeps re-export in `S-P2`/`S-P4` instant and deterministic.
- **SD-008 (`Stand I` `bad-ssh` Targets Strictly in `stand_wg` Mode):**
  - `build_stand_defaults("I", connection_mode="public")` returns only the 4 live VPS (`web-01`, `srv-1c`, `acc-01`, `gw-01`); `connection_mode="stand_wg"` adds the 2 `bad-ssh` virtual targets (`10.0.1.20`, `10.0.1.21`, `host_kind="virtual_target"`, `capabilities.stand_wg_only=True`).
  - Rationale: `10.0.1.20`/`10.0.1.21` exist only on the WireGuard stand network (`README.md` §1, `S-P1-T04`) and should not confuse users in `public` mode.
