# Group H (Handles, Toolkits & Telegraf) — Plan Notes & Deferred Checks

## Peer Agent Coordinates
- Root: `fc8f1fcd-aebc-44e0-89e4-b377bc6c8a16`
- Senior A (Agents): `7b866296-d9ff-4079-a7cc-b0baba58fa9c`
- Senior I (Inference): `6f5202fa-d593-43ad-b178-c29e9bc2c642`
- Senior U (Interface): `848e266a-f518-46d9-a396-1b56b8155b2b`
- Senior E (Evaluation): `2a8a7af9-cb50-49e1-8d56-0dad1e73db67`

## Upcoming Phases & Cross-Group Dependencies
1. **H-P1 (Merged `eb2e0c4`):** Already consumed directly by `A-01`, `U-P1`, `I-2`, and `E-F02`.
2. **H-P2 (Complete — awaiting merge to `main` at `group-H-code@143eb6e`):** Implements H04 AsyncSSH transport (`Connection`, `InstallPolicy`, `ProfileInstallPolicies`, `HostReader`), `preflight`/`recheck_install_rights`/`before_delegate`, 12 `insp.*`, 10 type B handles, and `HandleExecutor`. Immediately after Root merges `H-P2` into `main`, notify:
   - **Senior U** (`U07` form preflight via `Connection` + `HostReader.preflight(...)`, directly accepts `TransportCredentials.get_ssh_key() -> str`).
   - **Senior A** (`A-04`/`A-05` via `HostReader.before_delegate()`, `recheck_install_rights()`, and `HandleExecutor.execute(...)`).
   - **Merged sibling interfaces available on `main` (2026-12-10):**
     - `A-01` (`stackhand.agents`) imports `stackhand.handles.available`, `Observation.wire()`, `HandleError.wire()` with zero adapters.
     - `U-P1` (`stackhand.app.servers`) merged `TransportCredentials` (`.get_ssh_key() -> str`, `ServerRepository.get_transport_credentials`, `get_intent_transport_credentials`, `form_to_transport_credentials`) and install-intent/reconcile/delete APIs (for `H-P6`), and verified live wire compatibility with `Observation.wire()` / `HandleError.wire()`.
     - `I-2` (`main@3a059d0`, `stackhand.inference`) merged `load_text_token_counter("qwen38-27b" | "qwen36-35b-a3b") -> Callable[[str], int]` (SHA-256-verified GGUF vocab, zero chat template wrapping), already tested directly against `stackhand.handles.Observation.bounded(count_tokens=counter, limit=2000)` in `pytests/inference/test_context_budget.py`! Ready for direct use in `H-P5` and `H-P7`.
3. **H-P3 (Unblocked once H-P2 merges — E-F01 handoff READY!):** Live clean-VM install probe on `clean-probe` (`164.92.107.75`) using E-F01 baseline inventory & non-API restore flow (RD-002). Must produce §11 timeout proposal for Root Agent decision (RD-003) BEFORE starting H-P4!
   - **E-F01 Handoff Merged on `main` (2026-12-10):**
     - Handoff guide & artifacts: `runs/e07-clean-probe/handoff.md`, `manifest.json`, `before.json`, `access-check.json`, `post-restore-access-check.json`, `cleanup-diff.json`, `restored.json`, `restore-diff.json`, `audit.json`.
     - Host profile: `164.92.107.75`, Ubuntu 22.04.5 LTS, kernel `5.15.0-204-generic`, 2 vCPU, 3.82 GiB RAM, 28.89 GiB disk, `vm_id=do-628282545-ef6d38742745`, `snapshot_id=rd002-baseline-08c2889ecafe6204`. `telegraf`, `nginx`, `docker` absent in E07 baseline; `evalbot` groups `['adm', 'evalbot', 'systemd-journal']`; 12/12 `sudo -n -l` and `sudo -n` PASS; `/usr/local/libexec/stackhand-h05-probe` (`root:root 0755`) placeholder stub installed.
     - Git-ignored SSH keys & pinned host keys: `/Users/ppers/self-projects/stackhand-project/infra/keys/clean_probe_evalbot_ed25519`, `clean_probe_eval_seed_ed25519`, `clean_probe_known_hosts`.
     - Reusable API & CLI: `stackhand.eval.probe_host` (`DEFAULT_PROBE_SCOPE`, `capture_remote_inventory`, `verify_probe_access`, `compare_inventories`, `record_cleanup_and_restore_audit`, `restore_remote_to_baseline`, `python -m stackhand.eval.probe_host`).
     - In `H-P3`: deploy real H05 probe at `/usr/local/libexec/stackhand-h05-probe` via `eval-seed`, seed `nginx` (2 distinct sites/access logs) and `docker` per profile, capture each profile's fresh `before.json`, measure install + first-record arrival + rollback + `cleanup-diff.json` BEFORE restore!
4. **H-P4 (Depends on H-P3 + Root §11 timeout decision):** Versioned manifests & Telegraf profiles for all 17 `src`, verified on live stand VMs.
5. **H-P5 (Depends on H-P2, H-P4):** All 14 type A history handles + integration of all 24 working handles (including 3 H12 additions).
6. **H-P6 (Depends on H-P3..H-P5):** System install, rollback, receipts, uninstall, re-add boundary.
7. **H-P7 (Depends on H-P1..H-P6, E-F04, A, I, U):** End-to-end live-data acceptance (H15), promoting H12 additions (`host.log_errors`, `host.ssh_access`, `web.cert_expiry`) to verified product catalog.

## Deferred Checks & Revisit Triggers
| Deferred Check | Phase Deferred From | Substitution Used | Explicit Trigger to Revisit & Close |
|---|---|---|---|
| Joint dispatch validation with Group A (`A03`/`A04`, `ToolMessage` wrapping, quotas 20/40, system error propagation) | H-P1 | Unit tests verify H's schemas, `model_validate`/`model_validate_json` strictness, `ValidationError` boundaries, and post-admission `invalid-param` separately | Revisit when Group A merges `A-02` (dispatcher) and close definitively in `H-P7` (`H-P7-T06`, `H-P7-T07`) |
| Real model tokenizer measurement for ~2,000-token truncation budget (`I-2`) | H-P1 | Deterministic synthetic token counter injected into `Observation.bounded(count_tokens, limit=2000)` | Verify against real Group I tokenizer in `H-P5` (if I-2 merged) and close definitively in `H-P7` (`H-P7-T08`) |
| Live SSH/SFTP execution & remote host checks (22 H-P2 handles + `evalbot` sudoers) | H-P2 | Embedded in-process `asyncssh.SSHServer` + SFTP server on `127.0.0.1:0` with real ed25519 keys, `known_hosts`, and controlled Linux/web/docker/X.509 fixtures (`clean-probe` untouched during H-P2) | Verify live `evalbot` SSH/sudoers in `H-P3` on `clean-probe`, live 14 type A history handles in `H-P5`, and full 36-handle live stand acceptance in `H-P7` |
| Promotion of H12 additions (`host.log_errors`, `host.ssh_access`, `web.cert_expiry`) to live-verified production status | H-P1 / H-P2 | `host.ssh_access` & `web.cert_expiry` implemented & verified on controlled SSH/X.509 fixtures in `H-P2`; `host.log_errors` schema/validation in `H-P1` | Implement `host.log_errors` in `H-P5` and close live stand promotion in `H-P7` (`H-P7-T01`, `H-P7-T04`, `H-P7-T05`, `H-P7-T12`) |
