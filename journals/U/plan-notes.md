# Group U — Plan Notes, Dependencies & Deferred Checks

## Peer Senior Roster (for direct coordination)
- Root: `fc8f1fcd-aebc-44e0-89e4-b377bc6c8a16`
- Senior A (Agents): `7b866296-d9ff-4079-a7cc-b0baba58fa9c`
- Senior H (Handles): `b6daab61-b7b4-481f-97a2-e34dc9023f53`
- Senior I (Inference): `6f5202fa-d593-43ad-b178-c29e9bc2c642`
- Senior E (Evaluation): `2a8a7af9-cb50-49e1-8d56-0dad1e73db67`

## Immediate Handovers Once `U-P4` Merges to `main`
- **Notify Senior A (`A-04`/`A-05`/`A-07`):** `LangGraphSessionRunner(recursion_limit=1000)` is merged on `main`, and `U-P4-T13` already verified real compiled `A-03` `build_work_graph` + `I-4` + `H-P2` + `U` end-to-end; `AddServerFormView` & `add` session entry are ready for `A-05` + `U-P5`!
- **Notify Senior H (`H-P3`..`H-P6`):** `H04PreflightChecker` (`stackhand/app/preflight.py`) is wired live onto `H-P2` `HostReader.preflight` & verified over loopback `AsyncSSH` (`U-P4-T10`/`T11`).

## Upcoming Phases & Notes
1. **Phase U-P5 (`U08`, `U09` — Card Consent UI, Single-Run Install & Atomic Commit/Reconciliation):**
   - Extends `AddSessionBody` in `frontend/src/components/ChatSessionView.tsx` with full interactive card revisions 1..3 (`Карточка сервера`, `Редакция N из 3`, `Подтвердить` / `Отправить возражение` toggle on `Возражение к карточке`, `Отказаться`, 3rd-card warning, compact prior revisions with objection quotes, protected install lock, `added` / `deny` / `last_card` / `install_failed` / `internal_error` outcomes, and archive add-chat rendering).
   - Implements full `U09` installation-to-DB commit & reconciliation orchestration (`ServerRepository.create_install_intent` -> `HostReader.recheck_install_rights` -> `ToolkitInstaller` -> strict `ready` receipt validation across all required sources/targets -> atomic `commit_server_from_intent` -> independent-connection `reconcile_commit` + compensation on proven absence + `unknown` preserving uncertainty without auto-cleanup).
   - External inputs (`docs/plans/U/U-P5.md`): `A-05` / `A-06` add-graph, `H13` (`H-P6`) + `H05` measured install timeout decision, and `clean-probe` VM (can verify `U-P5` contract/UI/reconciliation cleanly with scripted `ToolkitInstaller` / `A-05` if `H-P6` isn't merged yet, or directly with real `H13` & `A-05` once merged — confirm sequencing with Root!).
2. **Phase U-P6 (`U10`, `U11` — Server Deletion, Re-add & §2.2 Public Outcomes):**
   - Wires real `H14` `ServerRemover` (`H-P6`) into `DELETE /servers/{server_id}` + `ServerListView` delete flow + verifies every single §2.2 public outcome (`U-P6-T01`..`T18`).
3. **Phase U-P7 (`U15` — Full E2E Acceptance & Operator Guide):**
   - Closes all deferred stand checks on real DigitalOcean VMs + L40 Ollama + live Phoenix + compiled `A`/`H`/`I`/`E`/`U` stack, delivers operator runbook & pilot criteria agreement.

## Promises & Deferred Checks Tracking
| Check / Item | Deferred From | Status / Trigger to Revisit & Close | Target Phase | Owner |
|---|---|---|---|---|
| Real `A02` context assembly & `JournalStoreDispatchSink` | U-P1 | **CLOSED** (`A-02`, `main@e710eb4`) | — | Group U + A |
| Real `I08` `run_turn` telemetry into `JournalStore` | U-P1 | **CLOSED** (`I-3`, `main@e710eb4`) | — | Group U + I |
| Live Phoenix OTLP HTTP ingestion smoke (`127.0.0.1:6006`) | U-P1 | **CLOSED** (`U-P3`, `trace_id=a2913f9724b842af7307753f4c23dc86`) | — | Group U |
| Built React/Vite production static bundle served on single FastAPI `127.0.0.1` port | U-P3 | **CLOSED** (`U-P4`, `test_u_p4_t01_fastapi_serves_built_spa_with_rest_and_sse`) | — | Group U |
| Real `H04` `HostReader.preflight` wired into `POST /servers/preflight` (loopback `AsyncSSH`) | U-P2 | **CLOSED (local loopback AsyncSSH)** in `U-P4` (`H04PreflightChecker`, `U-P4-T10`) | — | Group U + H |
| Real compiled `A-03` `build_work_graph` + `I-4` + `H-P2` wired through `SessionManager` & `create_app` | U-P2 | **CLOSED (work graph + scripted model + loopback SSH)** in `U-P4` (`U-P4-T13`) | — | Group U + A + I + H |
| `DC-U-P4-T10-VM`: Live Ubuntu 22.04 DO stand VM `H04` preflight (real `nginx`, `/etc/sudoers.d/`, 5 s connect retry) | U-P4 | Stand VM deployment | U-P7 (`U15`) | Group U + H |
| `DC-U-P4-T13-LIVE`: Full working & add graphs with live L40 Ollama (`Qwen`) + `A-04`/`A-05` + stand VM | U-P4 | After `A-04`/`A-05`, `I-5`, stand VMs | U-P5 / U-P7 | Group U + A + H + I |
| Real `H13` `ToolkitInstaller` + `recheck_install_rights` + `U09` commit/reconciliation | U-P1 / U-P2 | After `H05` timeout & `H-P6` merge | U-P5 (`U09`) / U-P7 | Group U + H |
| Real `H14` `ServerRemover` (`DELETE /servers/{id}`) | U-P1 / U-P2 | After `H-P6` merge | U-P6 (`U10`) / U-P7 | Group U + H |
| Full multi-group stand e2e `U-P3-T12` / `F05-T08..T11` (`A-04` + `H` + `I-5` + `E-F04` + live Phoenix) | U-P3 | Stand integration with `A-04`, `H`, `I-5`, `E-F04` | E-F05 / U-P7 | Group U + E + I + A + H |
| Stand-scale long-lived SSE disconnect & real OS process-kill durability | U-P2 | Full stand assembly | U-P7 (`U15`) | Group U |
