# Group U — Plan Notes, Dependencies & Deferred Checks

## Peer Senior Roster (for direct coordination)
- Root: `fc8f1fcd-aebc-44e0-89e4-b377bc6c8a16`
- Senior A (Agents): `7b866296-d9ff-4079-a7cc-b0baba58fa9c`
- Senior H (Handles): `b6daab61-b7b4-481f-97a2-e34dc9023f53`
- Senior I (Inference): `6f5202fa-d593-43ad-b178-c29e9bc2c642`
- Senior E (Evaluation): `2a8a7af9-cb50-49e1-8d56-0dad1e73db67`

## Immediate Handovers Once `U-P6` Merges to `main`
- **Notify Senior A (`A-06`/`A-07`):** `U-P6` (`ServerDeletionService`, `InstallCommitCoordinator.compensate_install` stale-ID/foreign-IP guard, SQLite outage zero-restart recovery) is merged on `main`, and `U-P6` already verified live integration against merged `A-03`/`A-04` `build_work_graph` AND `A-05` `build_add_graph` (`U-P6-T07..T11`, `T13`, `T14`) — ready for `A-07` (`A18` delete+readd context check)!
- **Notify Senior H (`H-P6`/`H-P7`):** `ServerDeletionService` (`stackhand/app/removal.py`) with RD-005 `60 s` `uninstall_timeout_s` and pluggable `ServerRemover` (`supported_tags` pass-through) is merged on `main` — ready for `H-P6`/`H-P7` `H14` drop-in!
- **Notify Senior E (`E-F05`/`E-F06`):** `U10` (`ServerDeletionService`, `F06-T18`) and `U11` (`F06-T07` SQLite outage + zero-restart recovery + all §2.2 outcomes) are merged on `main`!

## Final Phase — `U-P7` (`U15` End-to-End Acceptance & Operator Guide)
- **Wait for / verify dependencies before starting `U-P7`:**
  - Group A: `A-06` (`A12`) & `A-07` (`A17`/`A18`) merged on `main`
  - Group H: `H-P5` (Type-A log-reader handles), `H-P6` (`H13`/`H14` installer & remover), `H-P7` (`H15`) merged on `main`
  - Group I: `I-5` merged (`main@a82e588`), `I-6` Part 1 merged (`main@d6dd5ad`)
  - Group E: `E-F04` merged (`main@ad923dd`), `E-F05`/`E-F06` as ready
- **Scope of `U-P7` (`docs/plans/U/U-P7.md`):**
  1. Wire production `H-P6` (`H13` installer & `H14` remover), `H-P5` Type-A handles, and `A-06`/`A-07` production `build_work_graph` + `build_add_graph` into the single-process `create_app(...)` assembly!
  2. Close ALL remaining deferred stand checks (`U-P7-T01`..`T18`): both engineer paths (Add Server + Working Query + Delete reachable/unreachable + Re-add) on real DigitalOcean VMs + L40 Ollama + live Phoenix, real OS process-kill & long-lived SSE reconnect durability, and operator runbook (model/prompt update & rollback, journal/SLI inspection, support escalation, toolkit refresh via delete+readd, pilot baseline/target criteria).

## Promises & Deferred Checks Tracking
| Check / Item | Deferred From | Status / Trigger to Revisit & Close | Target Phase | Owner |
|---|---|---|---|---|
| Real `A02` context assembly & `JournalStoreDispatchSink` | U-P1 | **CLOSED** (`A-02`, `main@e710eb4`) | — | Group U + A |
| Real `I08` `run_turn` telemetry into `JournalStore` | U-P1 | **CLOSED** (`I-3`, `main@e710eb4`) | — | Group U + I |
| Live Phoenix OTLP HTTP ingestion (`127.0.0.1:6006`) + live L40 Ollama `I-5` (12/12) + `I-6` R-7/GPU parity | U-P1 / U-P3 | **CLOSED** (`U-P3` + `I-5` + `I-6` Part 1) | — | Group U + I |
| Built React/Vite production static bundle served on single FastAPI `127.0.0.1` port | U-P3 | **CLOSED** (`U-P4`, `main@4c7c1b8`) | — | Group U |
| Real `H04` `HostReader.preflight` & `recheck_install_rights` (loopback `AsyncSSH`) | U-P2 | **CLOSED (local loopback AsyncSSH)** in `U-P4` & `U-P5` | — | Group U + H |
| Real compiled `A-03`/`A-04` `build_work_graph` + `A-05` `build_add_graph` verified through `SessionManager` & `create_app` | U-P2 | **CLOSED (scripted model + loopback SSH)** in `U-P4` & `U-P6` | — | Group U + A |
| `DC-U-P4-T10-VM`: Live Ubuntu 22.04 DO stand VM `H04` preflight (real `nginx`, `/etc/sudoers.d/`, 5 s connect retry) | U-P4 | Stand assembly (`U-P7`) | U-P7 (`U15`) | Group U + H |
| `DC-U-P4-T13-LIVE`: Full working & add graphs with live L40 Ollama (`Qwen`) + `A-06`/`A-07` + stand VM | U-P4 | After `A-06`/`A-07` & `H-P5`/`H-P6` merge | U-P7 (`U15`) | Group U + A + H + I |
| `DC-U-P5-T15-VM`: Live E07 (`clean-probe`) VM two clean `U09` runs (`ready` -> `H14` uninstall -> diff; post-config failure -> rollback -> diff) with real `H-P6` & `A-06` | U-P5 | After `H-P6` & `A-06` merge | U-P7 (`U15`) | Group U + A + H + E |
| `DC-U-P6-H14-VM`: Live stand VM `H14` deletion & re-add inventory audit (`U-P6-T02`, `T03`, `T06`) + real `H-P5` Type-A handles (`T07`, `T08`) | U-P6 (offline contract doubles verified) | After `H-P5` & `H-P6` merge | U-P7 (`U15`) | Group U + H + E |
| Full multi-group stand e2e `U-P3-T12` / `F05-T08..T11` (`A-04` + `H-P5` + `I-5` + `E-F04` + live Phoenix) | U-P3 | Stand integration with `E-F05` | E-F05 / U-P7 | Group U + E + I + A + H |
| Stand-scale long-lived SSE disconnect & real OS process-kill durability | U-P2 | Full stand assembly | U-P7 (`U15`) | Group U |
