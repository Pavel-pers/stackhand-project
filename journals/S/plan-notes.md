# Group S — Plan Notes & Deferred Promises

## Cross-Group Coordination Contacts
- **Senior E (Eval & Stands — tight link):** `2a8a7af9-cb50-49e1-8d56-0dad1e73db67`
- **Senior I (Inference — tight link):** `6f5202fa-d593-43ad-b178-c29e9bc2c642`
- **Senior H (Handles & Toolkit — `H-P10` merged):** `b6daab61-b7b4-481f-97a2-e34dc9023f53`
- **Senior U (Interface & DB — `U-P10` merged):** `848e266a-f518-46d9-a396-1b56b8155b2b`
- **Senior A (Agents — `A-11` merged):** `7b866296-d9ff-4079-a7cc-b0baba58fa9c`

## Upstream Prerequisite Status
- **`A-11`**, **`H-P10`**, **`U-P10`**, and **`S-P1`:** ALL merged on `main@3c51ceb` and exercised directly in `S-P2` integration tests.

## Open Promises & Triggers
1. **Immediate Next Gate — Root Live Checkpoint `CP-S1`:**
   - Root merges `S-P2` and runs live `CP-S1` across the 5 target VPSes (`web-01`, `srv-1c`, `acc-01`, `gw-01`, `cafe-05`) using real Group H `HandleExecutor` handles + `stackhand.sandbox.smoke_cp_s1`, confirming `clean-probe` and `wg-stand` untouched.
   - If Root reports any live VPS/handle discrepancy from `CP-S1`, fix it cleanly before or at the start of `S-P3`.
2. **Next Phase — `S-P3` (`frontend-sandbox/` React 19 + TS + Vite 6 + Vitest):**
   - Build completely isolated SPA in `frontend-sandbox/` against `frontend-sandbox/src/api/{openapi.json,types.ts}` (zero edits to `frontend/`).
   - Remember to check whether npm packages for `frontend-sandbox/` need Root environment approval before `npm install` (or if Root pre-installs / approves during `S-P3` kickoff).
   - Ensure `frontend-sandbox/dist` builds cleanly and is served by `stackhand.sandbox` at `127.0.0.1:8090` with 0 console/404 errors (incl. SVG favicon).
3. **Checkpoint Gates After `S-P3`:**
   - Close all `CP-S2` Chromium visual/UX findings in `S-P4` + add capability-scoped 1-click presets (`GET /api/presets`) + Stand I reset button (`POST /api/restore-stand-i`) + `stackhand/sandbox/SANDBOX.md`.
   - Coordinate L40 usage with **Senior I** and shared VPS hygiene with **Senior E** for `CP-S3`.
4. **Root Tooling Registrations (pending Root):**
   - `pyproject.toml`: `[project.scripts]` `stackhand-sandbox = "stackhand.sandbox.__main__:main"`, optional mypy override for `stackhand.eval.*`.
   - `.gitignore`: `frontend-sandbox/{node_modules,dist,.vite}/` before `S-P3` commits.
