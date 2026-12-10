# Group H (Handles, Toolkits & Telegraf) — Plan Notes & Deferred Checks

## Peer Agent Coordinates
- Root: `fc8f1fcd-aebc-44e0-89e4-b377bc6c8a16`
- Senior A (Agents): `7b866296-d9ff-4079-a7cc-b0baba58fa9c`
- Senior I (Inference): `6f5202fa-d593-43ad-b178-c29e9bc2c642`
- Senior U (Interface): `848e266a-f518-46d9-a396-1b56b8155b2b`
- Senior E (Evaluation): `2a8a7af9-cb50-49e1-8d56-0dad1e73db67`

## Phase Completion & Cross-Group Handoff Summary
All 10 Group H phases (`H-P1`–`H-P10` / `H01`–`H15` + Axis C + Audit Refactoring + Sandbox Web Discovery & Reset) are **100% COMPLETE**:
1. **H-P1 (Merged `eb2e0c4`):** 36-handle catalog, strict Pydantic schemas, Russian descriptions, semantic validation (`9`-row exact dictionary), `Observation`/`HandleError`, inspector checklist. Consumed by `A`, `I`, `U`, `E`.
2. **H-P2 (Merged `84b2c21`):** AsyncSSH `HostReader`, `preflight`, `before_delegate`, 12 `insp.*`, 10 Type-B handles, `HandleExecutor`. Consumed by `U` (`H04PreflightChecker`) and `A` (`before_delegate`, `HandleExecutor`).
3. **H-P3 (Merged `6ac1ce4`):** Live `H05` probe on `clean-probe` (`12/12` cold repeats, `0`-diff rollback); Root locked **`RD-005` (`120 s` install / `60 s` rollback & uninstall)**.
4. **H-P4 (Merged `a385461`):** Production 17-`src` Telegraf `1.40.4-1` profiles, 6 stdlib collectors, `observations.py`, live 4 MiB rotation & disk footprint (`journals/H/h07-profiles-report.md`), plus Ollama `v0.40.21` `$ref` inlining fix (live-verified 9/9 PASS on L40, -764 tokens/turn).
5. **H-P5 (Merged `28abfdf`):** Unified Type-A history engine (`history.py`) reading both live Telegraf 1.40 rotated archives and Group E `history_gen.py`; all **36/36** handles executable in `HandleExecutor`; real Group I `load_text_token_counter` verified.
6. **H-P6 (Merged `0a71740`):** Production `SystemToolkitInstaller` (`H13`) & `SystemServerRemover` (`H14`) directly conforming to `stackhand.app` protocols (`U-P5`/`U-P6`/`A-06`), verified live on `clean-probe` (`0`-diff rollback/uninstall, re-add boundary isolation).
7. **H-P7 (Merged `1c1a9c6`):** `H15` 36-handle live acceptance ledger (`pytests/handles/fixtures/h15_acceptance_ledger.json`), formal H12 promotion (`host.log_errors`, `host.ssh_access`, `web.cert_expiry`), 14 offline tests covering all `H-P7-T01..T12` (`own` + `joint` A/I/U/E), critical real-Linux `procfs`/`sysfs` `st_size == 0` chunked-SFTP fix + WAN inspection parallelization, and spotless release of `clean-probe` in 0-diff E07 baseline.
8. **H-P8 (Merged `7536d9ac` + `0d52424b`):** Axis C Schema Token Diet (**`-4,345` tok / `-46.3%`** on 24 `local` schemas, **`-4,327` tok / `-40.6%`** per rendered turn under both `qwen38-27b` & `qwen36-35b-a3b`, **0 structural schema diffs**), 4 `E17`-grounded description guards, and read-only Nginx/Apache auto-discovery fallback in `web_cert_expiry` when `ctx.https_sites` is empty.
9. **H-P9 (Merged `6d0a485c` + `7aee6e24`):** Audit-driven refactoring & cleanliness — all 9 `DEFAULT_*` path constants in `profiles.py` aliased to canonical `TOOLKIT_*` from standalone `installer_script.py`, public `SystemToolkitInstaller.build_manifest_for_intent(intent)` exposed for Group A, 2 FD leaks & 6× Influx escaping cleaned in `collectors.py`, `_scan_web_config_dirs` extracted in `inspection.py`, `h05_probe_script.py` deduped, `history.py` at 0 `PLW2901` & 0 `# type: ignore`, and `LifecycleFixtureHost` extracted to `pytests/handles/_lifecycle_fixture.py` with 4-name re-exports.
10. **H-P10 (Complete at `group-H-code@143cb025`, awaiting Root merge):** Prerequisite for Group S (`S-P2`) & Group U (`U-P10`) — read-only auto-discovery fallbacks for `web.now_probe` (`http://127.0.0.1:<http_port>/`) & `web.access_excerpt` (`kind == "access"`), Apache `${APACHE_LOG_DIR}` → `/var/log/apache2` expansion in `inspection.py`, and public `SystemToolkitInstaller.clear_runtime_state()` clearing all 5 runtime state dicts. Ready immediately for `S-P2` & `U-P10`!

## Deferred Checks — ALL CLOSED (0 Open)
| Deferred Check | Phase Deferred From | Resolution & Closing Evidence | Status |
|---|---|---|---|
| Joint dispatch validation with Group A (`A03`/`A04`, `ToolMessage` wrapping, quotas 20/40, system error propagation) | H-P1 | Closed in `A-02` (`main@e710eb4`), `A-07` (`main@68b70c2`), and `H-P7` (`H-P7-T06`, `H-P7-T07` in `pytests/handles/test_acceptance_h15.py` against real `dispatch_turn`/`adispatch_turn` + `HandleExecutor` + `JournalStore`) | **CLOSED** |
| Real model tokenizer measurement for ~2,000-token truncation budget (`I-2`) & Ollama render parity | H-P1 | Closed in `H-P5` & `H-P7` (`H-P7-T08` verified against real `prepare_request`, `render_prepared_request`, and `load_text_token_counter` for both `QWEN38_27B_PROFILE` / `qwen3.8` and `QWEN36_35B_A3B_PROFILE` / `qwen3.5`, `<= 2000` tokens, 0 `$ref`/`$defs`, journal parity) | **CLOSED** |
| Live SSH/SFTP execution & remote host checks (all 36 handles + installer/remover + `/proc/*` on real Linux) | H-P2 / H-P5 | Closed across `H-P3`/`H-P4`/`H-P6` and `H-P7` on live Ubuntu 22.04 `clean-probe`: all 36/36 handles verified live (`h15_acceptance_ledger.json`), 16/16 live non-GPU `Telegraf 1.40.4-1` sources parsed, `procfs` `st_size == 0` fixed & verified live (`host.now_resources` & `insp.hardware` non-null), `H13`/`H14` install/fault-rollback/uninstall verified with `0` diff | **CLOSED** |
| Promotion of H12 additions (`host.log_errors`, `host.ssh_access`, `web.cert_expiry`) to live-verified production status | H-P1 / H-P2 | Closed in `H-P7` (`H-P7-T01`, `H-P7-T04`, `H-P7-T05`, `H-P7-T12`): all 3 handles passed 5/5 gates (`full`, `empty`, `partial_or_boundary`, `error`, `live`) and recorded `promoted=True` in `pytests/handles/fixtures/h15_acceptance_ledger.json` | **CLOSED** |

## Known Operational Notes for CP3 / CP4 & Peer Groups
- **GPU substitution on CPU-only VMs:** `clean-probe` has no physical GPU (`nvidia-smi` absent), so `gpu` history honestly returns `no-data-for-period` (explicitly marked as `marked_substitution` in `h15_acceptance_ledger.json` and covered synthetically in unit/E tests).
- **`/etc/ssh/sshd_config.d/50-cloud-init.conf` (`0600 root:root`) on DigitalOcean Ubuntu 22.04:** Under non-root `evalbot`, `host.ssh_access` canonically returns `HandleError(code="infra", subcode="permission-denied")` (`docs/canon/contracts/handles.md` L155); stand hosts expecting `permitted`/`undetermined` rows under `evalbot` should set `0644` on that non-secret include file (communicated to Senior E).
- **`clean-probe` handoff:** Exclusive lock released; VM verified at `0` changes vs `pre_h_p7` E07 baseline (`verify_probe_access` `12/12 + 12/12 + 3/3` PASS, 1714-byte E07 stub intact).
