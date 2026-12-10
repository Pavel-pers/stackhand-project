# Group H — Phase H-P7 (`H15`) Final Live Acceptance Report

- **Date:** 2026-12-10
- **Code Commit (`group-H-code`):** `d82ebb76b8dea932de0449dcb2ea912b6629e1e2` (merged cleanly with `main@307068bd`)
- **Artifact Ledger:** `pytests/handles/fixtures/h15_acceptance_ledger.json` (0 secrets, 0 real public IPs, passes `H15AcceptanceLedger.validate_complete_36()` and `assert_no_ledger_secrets()`)
- **Offline Regression Suite:** `pytests/handles/test_acceptance_h15.py` (14 deterministic offline tests, 0 network calls, 0 skips) + `pytests/handles/test_ssh.py` (`test_procfs_zero_st_size_chunked_sftp_read_and_handles`)

## 1. Own Group H Checks (`H-P7-T01..T05`, `H-P7-T12`)

| Check ID | Live Proof on `clean-probe` (Ubuntu 22.04 + `Telegraf 1.40.4-1`) | Offline Test | Outcome |
|---|---|---|---|
| **H-P7-T01** | `systemd-run --unit=stackhand-h15-t01.service` emitting `<3>H15_ERR_LIVE` & `<4>H15_WARN_LIVE` → `host.log_errors` (only prio 3, unit & timestamps exact, prio 4 & rotation duplicates excluded) + `host.log_excerpt` (`/var/log/syslog`) | `test_own_h_p7_t01_journal_log_errors_and_excerpt` | **PASS** |
| **H-P7-T02** | HTTP `502` on `portal`, stopped `telegraf.service`, second HTTP `502` → `web.errors` (`count=1`, `warnings=2` marking gap) + `web.access_excerpt` (1 line `/err502` inside gap, no fake full-window total) | `test_own_h_p7_t02_web_errors_gap_and_access_excerpt` | **PASS** |
| **H-P7-T03** | `docker restart h15-live-ctr` → `docker.container_events` grouped strictly by `container_id` (restart + gap recorded) + `docker.log_excerpt` (`H15_DOCKER_ALIVE` stdout lines) | `test_own_h_p7_t03_docker_events_by_id_and_log_excerpt` | **PASS** |
| **H-P7-T04** | Leaf X.509 PEM `/etc/nginx/ssl/h15-portal.crt` → `web.cert_expiry` (`remaining_days=29`, `remaining_seconds=2591687`); `site="unknown-site"` → `invalid-param`; empty/boundary/error paths verified | `test_own_h_p7_t04_web_cert_expiry_full_empty_boundary_and_errors` | **PASS** |
| **H-P7-T05** | `host.ssh_access({})` at `0600 50-cloud-init.conf` → canonical `infra/permission-denied`; at `0644` → `h15anna` `permitted` with 0 prior logins in `host.auth_events`, `h15igor` (`nologin`) excluded (`0600` restored) | `test_own_h_p7_t05_ssh_access_vs_auth_events_full_empty_mixed_and_errors` | **PASS** |
| **H-P7-T12** | All **36/36** handles (`12 insp.*` pre-install + `14 Type-A` + `10 Type-B` post-install) + `16/16` live non-GPU Telegraf sources parsed by `parse_observation_line` + GPU honest `no-data-for-period` (`marked_substitution`) + same `HandleExecutor` parity against Group E `generate_synthetic_history` | `test_own_h_p7_t12_ledger_36_handles_h12_promotion_and_same_reader_parity` | **PASS** |

## 2. Joint Cross-Group Checks (`H-P7-T06..T11`)

| Check ID | Groups | Verified Integration Path | Offline / Live Test | Outcome |
|---|---|---|---|---|
| **H-P7-T06** | A + H + U | `dispatch_turn` + `Handle.tool_schema()` + `JournalStore`: `step="minute"` rejected pre-execution (`0` calls, `tool.rejected`, Russian diagnostic with `step` + `["hour","day"]`, no `ToolMessage`) → fixed `step="hour"` succeeds | `test_joint_h_p7_t06_dispatch_rejects_step_minute_then_fixes_to_hour` | **PASS** |
| **H-P7-T07** | A + H + U | `adispatch_turn` + `HandleExecutor` + `JournalStore`: swapped tz-aware window (`+03:00` / `Z`) → `0` SFTP reads, verbatim `invalid-param` `ToolMessage` preserving offsets → fixed window reads & succeeds | `test_joint_h_p7_t07_swapped_window_returns_invalid_param_zero_sftp_then_fixes` | **PASS** |
| **H-P7-T08** | I + H + U + A | `prepare_request` + `render_prepared_request` + `load_text_token_counter` on **both** `QWEN38_27B_PROFILE` (`qwen3.8`) and `QWEN36_35B_A3B_PROFILE` (`qwen3.5`) + `Observation.bounded(..., limit=2000)` + `extract_replay_tool_record`: `0` `$ref`/`$defs`, `<= 2000` tokens, exact whole-line/warning/`truncated=true` parity | `test_joint_h_p7_t08_schema_render_token_budget_and_journal_parity` | **PASS** |
| **H-P7-T09** | U + A + H | `SessionManager` + `build_add_graph` + `SystemToolkitInstaller`: lost `confirm` reply redelivered with same `command_id` & `wait_id` → original receipt, `total_install_starts == 1`, 1 SQLite row, 1 closing reply | `test_joint_h_p7_t09_lost_confirm_reply_idempotent_single_install_and_commit` | **PASS** |
| **H-P7-T10** | A + I + U + H + E | Two-path `add_graph` → fresh work chat without SQLite reset (`build_work_graph` + `SessionManager` → live SSH/SFTP `HandleExecutor` against `clean-probe` + offline replay via `extract_replay_tool_record`) | Live on `clean-probe` + `test_joint_h_p7_t10_add_then_fresh_work_chat_and_offline_replay` | **PASS** |
| **H-P7-T11** | U + H | (a) Live install fault (`/run/stackhand-toolkit-fault-after-config`) → `failed_clean`, 0 SQLite rows, `toolkit_absent=True`; (b) unreachable server delete (`ServerDeletionService` + `SystemServerRemover`) → row deleted, Russian warning shown & journaled, chat archive preserved | Live on `clean-probe` + `test_joint_h_p7_t11_install_fault_rollback_and_unreachable_server_delete` | **PASS** |

## 3. Formal Promotion of H12 Additions
| Handle | Full | Empty | Partial / Boundary | Error | Live (`clean-probe`) | Promoted |
|---|---|---|---|---|---|---|
| `host.log_errors` | PASS | PASS | PASS | PASS | PASS | **`True`** |
| `host.ssh_access` | PASS | PASS | PASS | PASS | PASS | **`True`** |
| `web.cert_expiry` | PASS | PASS | PASS | PASS | PASS | **`True`** |

## 4. Real-Linux `procfs`/`sysfs` (`st_size == 0`) Fix Verification (`HD-013`)
- **Live `clean-probe` `host.now_resources`:** `cpu_pct=1.26%`, `mem_pct=15.74%`, `mem_total_bytes=4101832704`, `top_processes=10` (zero warnings!).
- **Live `clean-probe` `insp.hardware`:** `cpu_cores=2`, `mem_total_bytes=4101832704`.
- **Live `clean-probe` `/proc/kallsyms` (> 1 MiB `seq_file`, `st_size == 0`):** `read_file(..., max_bytes=100_000)` returned exact `100,000` clean ASCII bytes.
- **Automated Regression:** `test_procfs_zero_st_size_chunked_sftp_read_and_handles` in `pytests/handles/test_ssh.py` covers `st_size == 0` multi-chunk (`102,000` B), `max_bytes`, `host.now_resources`, and `insp.hardware`.

## 5. `clean-probe` Restoration & Exclusive Lock Release
- `SystemServerRemover.remove(...)` → `cleanup_outcome="cleaned"`, `residual=()`.
- `compare_inventories(pre_h_p7, post_h_p7)`: `valid=True, clean=True, total_changes=0` across all 6 categories (`paths`, `packages`, `unit_files`, `services`, `users`, `groups`).
- `toolkit_absent=True`; `verify_probe_access`: `12/12` `sudo -n -l` + `12/12` `sudo -n exec` + `3/3` negative **PASS**; E07 stub `/usr/local/libexec/stackhand-h05-probe` (`1714` B, SHA-256 `304d446f...ae850`) intact; `/etc/ssh/sshd_config.d/50-cloud-init.conf` restored to `0600`.
- **Exclusive `clean-probe` lock is RELEASED.**
