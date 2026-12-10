# Group H (Handles, Toolkits & Telegraf) — Plan Notes & Deferred Checks

## Peer Agent Coordinates
- Root: `fc8f1fcd-aebc-44e0-89e4-b377bc6c8a16`
- Senior A (Agents): `7b866296-d9ff-4079-a7cc-b0baba58fa9c`
- Senior I (Inference): `6f5202fa-d593-43ad-b178-c29e9bc2c642`
- Senior U (Interface): `848e266a-f518-46d9-a396-1b56b8155b2b`
- Senior E (Evaluation): `2a8a7af9-cb50-49e1-8d56-0dad1e73db67`

## Upcoming Phases & Cross-Group Dependencies
1. **H-P1 (Merged `eb2e0c4`):** Consumed directly by `A-01`, `A-02`, `U-P1`, `I-2`, and `E-F02`.
2. **H-P2 (Merged `84b2c21`):** Consumed live by `U-P4` (`H04PreflightChecker` over loopback AsyncSSH) and `A-04` (`before_delegate`, `HandleExecutor`).
3. **H-P3 (Complete — awaiting Root merge & §11 timeout decision at `group-H-code@e3bc893`):**
   - Live `N=3` × 4 profiles (`12/12`) cold-cache trials of `telegraf 1.40.4-1` + live `H-P3-T05..T08` complete on `clean-probe` (`164.92.107.75`); evidence saved under `runs/h05-clean-probe/` (101 files, 0 secrets); `clean-probe` restored to exact E07 baseline (`paths`/`packages`/`unit_files`/`users`/`groups` 0 diffs, original stub restored, `verify_probe_access` 12/12 + 12/12 + 3/3 PASS).
   - Proposed §11 install timeout: **`90 s` (or `120 s` conservative)** (HD-007).
   - **Explicit gate:** Do NOT launch `H-P4` until Root merges `H-P3` and fixes the §11 timeout decision (RD-003)!
4. **H-P4 (Next after Root merges H-P3 & locks §11 timeout):** Versioned production Telegraf profiles & manifests for all 17 `src`, live JSONL observations, `coverage/open`/`advance`/`gap` proofs, rotation checks (24h / 4 MiB, 7 vs 31 archives), and disk volume projections (20–50 MB/month target). Reuse H-P3's live lessons (`select.select` journald shutdown, direct `inputs.exec` paths, pipelined SFTP boundary/evidence checks, `clean-probe` E07 baseline).
5. **H-P5 (Depends on H-P2, H-P4):** All 14 type A history handles + integration of all 24 working handles (including 3 H12 additions). Wire `stackhand.inference.load_text_token_counter("qwen38-27b" | "qwen36-35b-a3b")` (`I-2`, `main@3a059d0`) directly into `Observation.bounded(count_tokens=..., limit=2000)`.
6. **H-P6 (Depends on H-P3..H-P5):** System install, rollback, receipts, uninstall, re-add boundary.
   - **Merged Group U boundary protocols (`U-P2`, `main@0fec233`, `stackhand.app.graph_adapter`):** align directly with `ToolkitInstaller` / `InstallReceipt` (`operation_id`, `server_id`, `outcome`, `records`, `applied`, `residual`, `failure_step`), `ServerRemover` / `ServerRemovalResult` (`host_reachable`, `cleanup_outcome`, `residual`, `warning`), and `PreflightChecker` / `PreflightCheckResult` (wrapping `H-P2` `HostReader.preflight`).
7. **H-P7 (Depends on H-P1..H-P6, E-F04, A, I, U):** End-to-end live-data acceptance (H15), promoting H12 additions (`host.log_errors`, `host.ssh_access`, `web.cert_expiry`) to verified product catalog.

## Deferred Checks & Revisit Triggers
| Deferred Check | Phase Deferred From | Substitution Used | Explicit Trigger to Revisit & Close |
|---|---|---|---|
| Joint dispatch validation with Group A (`A03`/`A04`, `ToolMessage` wrapping, quotas 20/40, system error propagation) | H-P1 | Unit tests in H-P1 verified H schemas & `validate_handle_arguments`; **partially closed in `A-02` (`main@e710eb4`)** where Group A live-tested dispatcher & strict schema validator directly against `stackhand.handles` | Close final live e2e dispatch check in `H-P7` (`H-P7-T06`, `H-P7-T07`) |
| Real model tokenizer measurement for ~2,000-token truncation budget (`I-2`) | H-P1 | Deterministic synthetic token counter injected into `Observation.bounded(count_tokens, limit=2000)` | Verify against real Group I tokenizer in `H-P5` (if I-2 merged) and close definitively in `H-P7` (`H-P7-T08`) |
| Live SSH/SFTP execution & remote host checks (22 H-P2 handles + `evalbot` sudoers) | H-P2 | Embedded local AsyncSSH in H-P2; **live `evalbot` SSH/SFTP/sudoers (12/12) + Telegraf install/rollback CLOSED in `H-P3` on `clean-probe`** | Live 17-`src` profiles in `H-P4`, live 14 type A history handles in `H-P5`, and full 36-handle live stand acceptance in `H-P7` |
| Promotion of H12 additions (`host.log_errors`, `host.ssh_access`, `web.cert_expiry`) to live-verified production status | H-P1 / H-P2 | `host.ssh_access` & `web.cert_expiry` implemented & verified on controlled SSH/X.509 fixtures in `H-P2`; `host.log_errors` schema/validation in `H-P1` | Implement `host.log_errors` in `H-P5` and close live stand promotion in `H-P7` (`H-P7-T01`, `H-P7-T04`, `H-P7-T05`, `H-P7-T12`) |
