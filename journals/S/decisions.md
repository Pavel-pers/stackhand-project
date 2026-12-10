# Group S — Decisions Log

## Standing Constraints (from Approved Plan `docs/plans/S/README.md`)
- **SD-001 (Separate Control Plane):** Sandbox runs strictly as an independent FastAPI + React SPA (`127.0.0.1:8090`, `stackhand/sandbox/`, `frontend-sandbox/`), never embedding mocks into Stackhand (`:8000`).
- **SD-002 (Protected Hosts & Anti-Lockout):** `clean-probe` and `bastion-svc` are never SSH-mutated; `/etc/ssh/sshd_config.d/10-stackhand-sandbox.conf` (`0644`, before `50-cloud-init.conf`) always passes `sshd -t` and preserves `root`, `eval-seed`, and `evalbot` in `AllowUsers`.
- **SD-003 (Eval-Only Stackhand Sync):** Live Stackhand reset uses `U-P10` (`GET /internal/sandbox/status` + `POST /internal/sandbox/reset`, strictly `env == "eval"`, `include_in_schema=False`). Direct SQLite fallback is strictly forbidden when `:8000` is alive in `--env client` (allowed ONLY when `:8000` is offline).
- **SD-004 (Relative Time Anchoring & 6 Logger Modes):** All 17 Type-A sources anchor to `now = apply_started_at` (UTC + `Europe/Moscow`), omit `tags.installation_id`, pass `validate_observation_line` + `parse_observation_stream`, and support all 6 `LoggerMode` values (`frozen_synthetic`, `live_telegraf`, `stale`, `empty`, `permission_denied`, `absent`).

## Phase `S-P1`–`S-P3` Decisions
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

## Phase `S-P4` Decisions
- **SD-015 (Backend-Authoritative Preset Catalog via `GET /api/presets`):**
  - `StandDemoPreset` carries a complete backend-built `desired_state: SandboxDesiredState` validated against `validate_desired_state(...)` for the requested `connection_mode`, while `ServerIncidentPreset` declares explicit `required_capabilities` (`supports_live_ssh`, `supports_web`, `supports_docker`, `supports_1c`) and structured `live_patch` / `history_patch` / `reset_to_default`.
  - Frontend strictly filters server presets by `server.capabilities` and applies both server and stand presets strictly to the **draft** (0 automatic `/api/apply` calls).
  - Rationale: guarantees 100% U01 validity and zero impossible scenarios (e.g., Docker/Web presets on `gw-01`) with single-source-of-truth definitions shared between Python and TypeScript.
- **SD-016 (Zero Hardcoded Public VPS IPs in Group S Sources & Tests):**
  - `DEFAULT_BASTION_IPS` in `stackhand/sandbox/models.py` retains RFC1918 bastion stand/VPC IPs statically while `_collect_forbidden_ips` loads `bastion-svc`'s public IP dynamically from `infra/topology.json`; frontend Vitest fixtures use RFC 5737 TEST-NET-3 (`203.0.113.11..15`).
  - Automated `pytests/sandbox/test_presets_and_hygiene.py::test_zero_leak_hygiene_across_group_s_sources` enforces 0 private key markers, 0 `/Users/` paths, and 0 real public VPS IPs across all Group S sources and `SANDBOX.md`.
- **SD-017 (Sticky Flex-Shell Action Bar & Auto-Collapsed Completed Job Log — `CP-S2-F1`/`F3`):**
  - `.sb-action-bar` uses `position: sticky; bottom: 0` inside a `min-height: 100vh` flex column shell (never overlapping tiles/rows/logs), and `ApplyProgressPanel` auto-collapses the step log on `completed` while staying open during `pending`/`running` or on `failed`/`partial_failure`.
