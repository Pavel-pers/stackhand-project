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
4. **H-P4 (Merged `a385461`):** Live L40 Ollama `$ref` fix verified 100% PASS in `main@6cc32b9` (9/9 tool calls accepted, -764 tokens/turn); Seniors I & E notified.
5. **H-P5 (Merged `28abfdf`):** All 36/36 catalog handles live in `HandleExecutor`; Seniors A, U, E notified.
6. **H-P6 (Complete — awaiting Root merge at `group-H-code@d314df9`):** Production `SystemToolkitInstaller` (`H13`) & `SystemServerRemover` (`H14`) directly conforming to `U-P5`/`U-P6`/`A-06` protocols (`765/765` repo tests green, `157/157` `pytests/handles`, live-verified on `clean-probe` with `0`-diff uninstall & E07 baseline intact). Immediately after Root merges `H-P6` into `main`, notify Seniors **A** (`A-07`), **U** (`U-P7`), and **E** (`E-F06` live `H13`/`H14` leg)!
7. **H-P7 (Next & FINAL phase after H-P6 merge & CP2):** `H15` end-to-end live-data acceptance (`H-P7-T01..T12`) across live stand hosts (`E-F04`), full 36-handle live ledger (promoting H12 `host.log_errors`, `host.ssh_access`, `web.cert_expiry` to verified production status!), real Group I `load_text_token_counter` + Ollama render check (`H-P7-T08`), joint Group A dispatcher (`H-P7-T06`/`T07`), Group U session/journal/confirm-retry/uninstall (`H-P7-T09`..`T11`), and clean stand sample/inventory handoff to Group E!

## Deferred Checks & Revisit Triggers
| Deferred Check | Phase Deferred From | Substitution Used | Explicit Trigger to Revisit & Close |
|---|---|---|---|
| Joint dispatch validation with Group A (`A03`/`A04`, `ToolMessage` wrapping, quotas 20/40, system error propagation) | H-P1 | Unit tests in H-P1 verified H schemas & `validate_handle_arguments`; **partially closed in `A-02` (`main@e710eb4`)** where Group A live-tested dispatcher & strict schema validator directly against `stackhand.handles` | Close final live e2e dispatch check in `H-P7` (`H-P7-T06`, `H-P7-T07`) |
| Real model tokenizer measurement for ~2,000-token truncation budget (`I-2`) | H-P1 | **Verified in `H-P5`** against both real `stackhand.inference.load_text_token_counter("qwen38-27b")` and `"qwen36-35b-a3b"` on live summaries & excerpts (`<= 2000` tokens, `truncated=True`) | Close final live stand check in `H-P7` (`H-P7-T08`) |
| Live SSH/SFTP execution & remote host checks (all 36 handles + installer/remover) | H-P2 / H-P5 | Embedded local AsyncSSH in H-P2/H-P5; **live `evalbot` SSH/SFTP/sudoers (12/12), Telegraf 17-`src` profiles, 4 MiB rotation, AND live `H13`/`H14` install/rollback/reconcile/re-add/uninstall (`0`-diff) CLOSED on `clean-probe` in `H-P3`/`H-P4`/`H-P6`** | Close full 36-handle live stand acceptance & H12 promotion in `H-P7` (`H-P7-T01..T12`) |
| Promotion of H12 additions (`host.log_errors`, `host.ssh_access`, `web.cert_expiry`) to live-verified production status | H-P1 / H-P2 | `host.ssh_access` & `web.cert_expiry` implemented & verified on controlled SSH/X.509 fixtures in `H-P2`; `host.log_errors` schema/validation in `H-P1` | Implement `host.log_errors` in `H-P5` and close live stand promotion in `H-P7` (`H-P7-T01`, `H-P7-T04`, `H-P7-T05`, `H-P7-T12`) |
