# Group S — Plan Notes & Deferred Promises

## Cross-Group Coordination Contacts
- **Senior E (Eval & Stands — tight link):** `2a8a7af9-cb50-49e1-8d56-0dad1e73db67`
- **Senior I (Inference — tight link):** `6f5202fa-d593-43ad-b178-c29e9bc2c642`
- **Senior H (Handles & Toolkit):** `b6daab61-b7b4-481f-97a2-e34dc9023f53`
- **Senior U (Interface & DB):** `848e266a-f518-46d9-a396-1b56b8155b2b`
- **Senior A (Agents):** `7b866296-d9ff-4079-a7cc-b0baba58fa9c`

## Completed Milestones
- **`A-11`, `H-P10`, `U-P10`, `H-P11`, `S-P1`, `S-P2`, `S-P3`:** merged on `main@da1dd2d`.
- **Root `CP-S1`:** PASSED 40/40 live across all 5 target VPSes (`6994921`).
- **Root `CP-S2`:** Chromium visual/UX audit completed (`da1dd2d`), ALL 6 findings (`CP-S2-F1..F6`) closed & verified in `S-P4`.
- **`S-P4` (FINAL phase):** completed on `group-S-code` @ `74b6326`, ready for Root merge & final live **`CP-S3`**.

## Open Promises & Triggers
1. **Final Gate — Root Live Two-Tab E2E Checkpoint `CP-S3`:**
   - Root merges `S-P4`, rebuilds `frontend-sandbox/dist` (`cd frontend-sandbox && npm ci && npm run build`), and runs full live two-tab E2E (`Sandbox :8090` + `Stackhand :8000` on L40 `qwen38-27b`: edit `web-01` + unauthorized `gw-01` -> Apply -> live Stackhand diagnostics + manual Add Server via `eval-seed`), then triggers «Вернуть стенд в чистый Stand I» and pushes `main`.
   - Senior S stands by for any immediate hotfix if `CP-S3` uncovers anything during live L40 / two-tab verification.
2. **All Group S phase deliverables (`S-P1`..`S-P4`, `S01`..`S12`) are complete — 0 open Group S technical debt!**
