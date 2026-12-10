# Group U — Plan Notes, Dependencies & Deferred Checks

## Peer Senior Roster (for direct coordination)
- Root: `fc8f1fcd-aebc-44e0-89e4-b377bc6c8a16`
- Senior A (Agents): `7b866296-d9ff-4079-a7cc-b0baba58fa9c`
- Senior H (Handles): `b6daab61-b7b4-481f-97a2-e34dc9023f53`
- Senior I (Inference): `6f5202fa-d593-43ad-b178-c29e9bc2c642`
- Senior E (Evaluation): `2a8a7af9-cb50-49e1-8d56-0dad1e73db67`

## Immediate Handovers Once `U-P5` Merges to `main`
- **Notify Senior A (`A-06` / `A12`):** Share exact `stackhand.app.install` (`InstallCommitCoordinator`, `execute_confirmed_install`, `reconcile_interrupted_intent`, `validate_install_receipt`, `InstallManifestSpec`, `RequiredSourceSpec`, `H04RightsRechecker`, `DEFAULT_INSTALL_TIMEOUT_S = 120.0`, `DEFAULT_ROLLBACK_TIMEOUT_S = 60.0`) so `A-06` wires `A12` directly onto `U09` with zero adapters!
- **Notify Senior H (`H-P6` / `H13`, `H14`):** Share `ReconcilableToolkitInstaller`, `CompensationReceipt`, `validate_install_receipt`, and `DEFAULT_INSTALL_TIMEOUT_S = 120.0` / `DEFAULT_ROLLBACK_TIMEOUT_S = 60.0` / `DEFAULT_UNINSTALL_TIMEOUT_S = 60.0` (`RD-005`).

## Upcoming Phases & Notes
1. **Phase U-P6 (`U10`, `U11` — Server Deletion, Re-add & All §2.2 Public Outcomes):**
   - Read `docs/plans/U/U-P6.md`.
   - Implement/polish `U10` deletion by exact `server_id` (wired to real `H14` `ServerRemover` once `H-P6` merges, or cleanly protocol-tested + wired in `U-P7` if `H-P6` lands right after), unreachable-host warning + `server.deleted` journal entry, fresh re-add of same IP with new `server_id` & fresh inspection, stale-ID deletion rejection, and context isolation of future chats.
   - Verify EVERY SINGLE §2.2 public outcome (`U11`, checks `U-P6-T07`..`T18`) across API, journal, and React UI (question with options, out-of-scope refusal, `no-data-for-period`, partial answer on `infra`, quota/ceiling closures, Stop, `deny`, `last_card`, `install_failed` clean vs residual, `inspection_access_lost`, `internal_error`, archive fidelity without transient statuses or thinking, and card hiding full descriptions).
   - Use **RD-005** `DEFAULT_UNINSTALL_TIMEOUT_S = 60.0` for server deletion cleanup!
2. **Phase U-P7 (`U15` — End-to-End Acceptance & Operator Guide):**
   - Full cross-group acceptance of BOTH engineer paths (Add Server + Working Query + Delete reachable/unreachable + Re-add) on real DigitalOcean VMs + L40 Ollama + live Phoenix + compiled `A`/`H`/`I`/`E`/`U`, closing ALL deferred checks (`DC-U-P4-T10-VM`, `DC-U-P4-T13-LIVE`, `U-P5-T15` E07 VM, `U-P3-T12` full stand e2e, long-lived SSE reconnect & real OS process-kill durability), plus operator runbook & pilot criteria agreement.

## Promises & Deferred Checks Tracking
| Check / Item | Deferred From | Status / Trigger to Revisit & Close | Target Phase | Owner |
|---|---|---|---|---|
| Real `A02` context assembly & `JournalStoreDispatchSink` | U-P1 | **CLOSED** (`A-02`, `main@e710eb4`) | — | Group U + A |
| Real `I08` `run_turn` telemetry into `JournalStore` | U-P1 | **CLOSED** (`I-3`, `main@e710eb4`) | — | Group U + I |
| Live Phoenix OTLP HTTP ingestion (`127.0.0.1:6006`) + live L40 Ollama `I-5` (12/12 attempts) | U-P1 / U-P3 | **CLOSED** (`U-P3` + `I-5`, `main@a82e588`) | — | Group U + I |
| Built React/Vite production static bundle served on single FastAPI `127.0.0.1` port | U-P3 | **CLOSED** (`U-P4`, `main@4c7c1b8`) | — | Group U |
| Real `H04` `HostReader.preflight` & `recheck_install_rights` (loopback `AsyncSSH`) | U-P2 | **CLOSED (local loopback AsyncSSH)** in `U-P4` & `U-P5` | — | Group U + H |
| Real compiled `A-03`/`A-04` work graph + `LangGraphSessionRunner(recursion_limit=1000)` | U-P2 | **CLOSED (work graph + scripted model + 15/16 delegate)** in `U-P4` & `A-04` (`main@6ac1ce4`) | — | Group U + A |
| `DC-U-P4-T10-VM`: Live Ubuntu 22.04 DO stand VM `H04` preflight (real `nginx`, `/etc/sudoers.d/`, 5 s connect retry) | U-P4 | Stand VM deployment | U-P7 (`U15`) | Group U + H |
| `DC-U-P4-T13-LIVE`: Full working & add graphs with live L40 Ollama (`Qwen`) + `A-05`/`A-06` + stand VM | U-P4 | After `A-05`/`A-06`, stand VMs | U-P7 (`U15`) | Group U + A + H + I |
| `DC-U-P5-T15-VM`: Live E07 (`clean-probe`) VM two clean `U09` runs (`ready` -> `H14` uninstall -> diff; post-config failure -> rollback -> diff) with real `H-P6` (`H13`/`H14`) & `A-06` (`A12`) | U-P5 (local contract sim passed) | After `H-P6` & `A-06` merge | U-P7 (`U15`) | Group U + A + H + E |
| Real `H14` `ServerRemover` wired into `DELETE /servers/{id}` | U-P1 / U-P2 | After `H-P6` merge | U-P6 (`U10`) / U-P7 | Group U + H |
| Full multi-group stand e2e `U-P3-T12` / `F05-T08..T11` (`A-04` + `H` + `I-5` + `E-F04` + live Phoenix) | U-P3 | Stand integration with `E-F05` | E-F05 / U-P7 | Group U + E + I + A + H |
| Stand-scale long-lived SSE disconnect & real OS process-kill durability | U-P2 | Full stand assembly | U-P7 (`U15`) | Group U |
