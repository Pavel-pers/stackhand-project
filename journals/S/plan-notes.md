# Group S — Plan Notes & Deferred Promises

## Cross-Group Coordination Contacts
- **Senior E (Eval & Stands — tight link):** `2a8a7af9-cb50-49e1-8d56-0dad1e73db67`
- **Senior I (Inference — tight link):** `6f5202fa-d593-43ad-b178-c29e9bc2c642`
- **Senior H (Handles & Toolkit — `H-P10` prereq):** `b6daab61-b7b4-481f-97a2-e34dc9023f53`
- **Senior U (Interface & DB — `U-P10` prereq):** `848e266a-f518-46d9-a396-1b56b8155b2b`
- **Senior A (Agents — `A-11` prereq):** `7b866296-d9ff-4079-a7cc-b0baba58fa9c`

## Upstream Prerequisite Status (for `S-P2`)
- **`A-11` (`SessionBudgetRegistry.clear()`):** MERGED into `main` (`4c484b8`).
- **`H-P10` (`web.now_probe`/`web.access_excerpt` auto-discovery, `${APACHE_LOG_DIR}`, `SystemToolkitInstaller.clear_runtime_state()`):** MERGED into `main` (`f316e2b`).
- **`U-P10` (`GET /internal/sandbox/status` + `POST /internal/sandbox/reset`):** Contract locked with Senior U (`SD-005`, incl. optional `inspected_at`); awaiting `U-P10` merge into `main` before starting `S-P2`.

## Open Promises & Triggers
1. **Before starting `S-P2`:**
   - Confirm `S-P1` and `U-P10` are both merged on `main`.
   - Implement `LiveApplyBackend` (`history_builder.py`, `cert_builder.py`, `remote_mutator.py`, `stackhand_sync.py`, `engine.py`) + `POST /api/restore-stand-i` and re-export `frontend-sandbox/src/api/{openapi.json,types.ts}`.
   - Add direct `POST /api/apply` invalid-U01-passport `422` (0 jobs created) test alongside `S-P2` API tests (currently `validate_desired_state` is exercised on `POST /api/validate` for U01 and `POST /api/apply` for `403`/concurrency).
   - Coordinate with **Senior E** before touching live VPSes in `S-P2-T11` / `CP-S1` to keep the shared 6 VPS clean and `clean-probe` / `wg-stand` untouched.
2. **Note for Root (`pyproject.toml` / tooling):**
   - Root owns `pyproject.toml` (`[project.scripts]` `stackhand-sandbox = "stackhand.sandbox.__main__:main"`, `.gitignore` for `frontend-sandbox/{node_modules,dist,.vite}/`, and optionally mypy override for `stackhand.eval.*` so plain `.venv/bin/mypy stackhand/sandbox` exits 0 without `--follow-imports=silent`).
3. **Checkpoint Gates:**
   - Close all `CP-S1` live VPS/handle findings before `S-P3`.
   - Close all `CP-S2` Chromium visual/UX findings in `S-P4`.
   - Coordinate L40 usage with **Senior I** for `CP-S3`.
