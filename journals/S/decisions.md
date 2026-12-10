# Group S — Decisions Log

## Standing Constraints (from Approved Plan `docs/plans/S/README.md`)
- **SD-001 (Separate Control Plane):** Sandbox runs strictly as an independent FastAPI + React SPA (`127.0.0.1:8090`, `stackhand/sandbox/`, `frontend-sandbox/`), never embedding mocks into Stackhand (`:8000`).
- **SD-002 (Protected Hosts & Anti-Lockout):** `clean-probe` and `bastion-svc` are never SSH-mutated; `/etc/ssh/sshd_config.d/10-stackhand-sandbox.conf` (`0644`, before `50-cloud-init.conf`) always passes `sshd -t` and preserves `root`, `eval-seed`, and `evalbot` in `AllowUsers`.
- **SD-003 (Eval-Only Stackhand Sync):** Live Stackhand reset uses `U-P10` (`GET /internal/sandbox/status` + `POST /internal/sandbox/reset`, strictly `env == "eval"`, `include_in_schema=False`). Direct SQLite fallback is strictly forbidden when `:8000` is alive in `--env client` (allowed ONLY when `:8000` is offline).
- **SD-004 (Relative Time Anchoring & 6 Logger Modes):** All 17 Type-A sources anchor to `now = apply_started_at` (UTC + `Europe/Moscow`), omit `tags.installation_id`, pass `validate_observation_line` + `parse_observation_stream`, and support all 6 `LoggerMode` values (`frozen_synthetic`, `live_telegraf`, `stale`, `empty`, `permission_denied`, `absent`).

## Phase `S-P1` & `S-P2` Decisions
- **SD-005 (`U-P10` Internal Sandbox API Contract — Agreed with Senior U & Verified in `CP-S1`):** `GET /internal/sandbox/status` + `POST /internal/sandbox/reset` (with optional `inspected_at`).
- **SD-006 (`ApplyBackend` Precheck + Streaming + Restore Interface):** `is_dry_run`, `precheck`, `apply`, `restore_stand_i`.
- **SD-007 (Pure-Python Deterministic TypeScript Contract Generation):** `stackhand/sandbox/openapi_export.py` -> `frontend-sandbox/src/api/{openapi.json,types.ts}`.
- **SD-008 (`Stand I` `bad-ssh` Targets Strictly in `stand_wg` Mode).**
- **SD-009 (HTTP `409` Code `stackhand_client_mode` for Live `--env client` Refusal).**
- **SD-010 (Zero Private Sibling Attribute Access — Verified by AST Audit).**
- **SD-011 (`CP-S1` Live Smoke Isolation in `stackhand/sandbox/smoke_cp_s1.py`).**

## Phase `S-P3` Decisions
- **SD-012 (Worktree-Safe Built-SPA Test Guard):**
  - `pytests/sandbox/test_built_spa.py` executes full HTTP serving assertions against real `frontend-sandbox/dist/` whenever `frontend-sandbox/dist/index.html` exists (`coder-S`, `main` after `npm run build`), and calls `pytest.skip(...)` with exact build instructions if absent in unbuilt sibling worktrees.
  - Rationale: avoids breaking sibling groups' `pytest pytests/` runs when gitignored `frontend-sandbox/dist/` is not built in their worktree, while giving full real-bundle verification whenever built.
- **SD-013 (SSE + Automatic Job Polling Fallback in `frontend-sandbox/src/api/client.ts`):**
  - `subscribeJobEvents` streams real-time `event: step` and `event: complete` frames over `EventSource` and transparently falls back to polling `GET /api/jobs/{jobId}` on SSE disconnect/error.
  - Rationale: guarantees resilient Apply progress reporting and completion banners even across local proxy hiccups or browser background tab throttling.
- **SD-014 (Applied vs Draft Revert Semantics per `S-P3-T02`):**
  - «Отменить правки» restores the draft to `applied_state` (including its `stand_id`) whenever a stand has been applied, or to current stand defaults if nothing applied yet; «Сбросить к дефолтам стенда» always reloads pristine defaults of the currently viewed stand.
  - Rationale: gives engineers unambiguous control when inspecting another stand's draft while a live stand is deployed.
