# Group S — Plan Notes & Deferred Promises

## Cross-Group Coordination Contacts
- **Senior E (Eval & Stands — tight link):** `2a8a7af9-cb50-49e1-8d56-0dad1e73db67`
- **Senior I (Inference — tight link):** `6f5202fa-d593-43ad-b178-c29e9bc2c642`
- **Senior H (Handles & Toolkit):** `b6daab61-b7b4-481f-97a2-e34dc9023f53`
- **Senior U (Interface & DB):** `848e266a-f518-46d9-a396-1b56b8155b2b`
- **Senior A (Agents):** `7b866296-d9ff-4079-a7cc-b0baba58fa9c`

## Completed Milestones
- **`A-11`, `H-P10`, `U-P10`, `H-P11`, `S-P1`, `S-P2`:** merged on `main@6994921`.
- **Root `CP-S1`:** PASSED 40/40 live across all 5 target VPSes (`6994921`).
- **`S-P3` (`frontend-sandbox/`):** completed on `group-S-code` @ `f051d7b`, ready for Root merge & `CP-S2`.

## Open Promises & Triggers
1. **Immediate Next Gate — Root Visual/UX Checkpoint `CP-S2`:**
   - Root merges `S-P3`, runs `cd frontend-sandbox && npm ci && npm run build`, serves `127.0.0.1:8090`, and inspects in headless Chromium at `1440×900` & `1024×768`.
   - Record every concrete visual/UX/structural finding from Root's `CP-S2` report and close 100% of them in `S-P4` (`S10`).
2. **Final Phase — `S-P4` (`S10`–`S12`):**
   - Close all `CP-S2` findings with tests/rebuild.
   - Add capability-scoped 1-click incident presets + stand demo presets (`stackhand/sandbox/presets.py`, `GET /api/presets` in `api.py`, regenerate `frontend-sandbox/src/api/{openapi.json,types.ts}`, integrate into `ServerConfigDrawer` & main workspace — mutating draft only!).
   - Wire confirmation dialog + «Вернуть стенд в чистый Stand I» button (`POST /api/restore-stand-i` — already wired in `client.ts` as `restoreStandI`!).
   - Write `stackhand/sandbox/SANDBOX.md` (with 0 secrets and 0 personal `/Users/<user>` paths).
   - Full regression across backend + both frontends (`frontend-sandbox/` and read-only verification of `frontend/`).
3. **Final Live E2E Gate — Root `CP-S3`:**
   - Coordinate L40 usage with **Senior I** and clean Stand I reset with **Senior E** as needed during `CP-S3`.
4. **Root Tooling Registration (optional/pending Root):**
   - `pyproject.toml`: `[project.scripts]` `stackhand-sandbox = "stackhand.sandbox.__main__:main"`.
