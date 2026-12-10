# Group H (Handles, Toolkits & Telegraf) — Plan Notes & Deferred Checks

## Peer Agent Coordinates
- Root: `fc8f1fcd-aebc-44e0-89e4-b377bc6c8a16`
- Senior A (Agents): `7b866296-d9ff-4079-a7cc-b0baba58fa9c`
- Senior I (Inference): `6f5202fa-d593-43ad-b178-c29e9bc2c642`
- Senior U (Interface): `848e266a-f518-46d9-a396-1b56b8155b2b`
- Senior E (Evaluation): `2a8a7af9-cb50-49e1-8d56-0dad1e73db67`

## Upcoming Phases & Cross-Group Dependencies
1. **H-P1 (Complete — awaiting merge to `main`):** Code at `group-H-code@6815854`. Immediately after Root merges `H-P1` into `main`, notify:
   - **Senior A** (A-01 / A-02 / A-03 consume `stackhand.handles` catalog, `available`, `tool_schema()`, `Observation`, `HandleError`, `checklist`). Already pre-aligned on exact schema & lookup contract!
   - **Senior I** (I-2 tokenizer integration against `Observation.bounded`, schema rendering in `I-1`/`I-2`).
   - **Senior E** (E-F02 validates fixture schemas & inspector checklist trajectory against `stackhand.handles`).
2. **H-P2 (Next after H-P1 merge):** Implements H04 AsyncSSH transport (`Connection`, `InstallPolicy`, `HostReader`), preflight/before_delegate, 12 `insp.*`, and 10 type B handles. Can be fully tested against an embedded local `asyncssh.SSHServer` / controlled fixture host without waiting for E-F01! Revisit `stackhand-H01-H04.patch` `ssh.py` and align with `docs/canon/contracts/toolkit-lifecycle.md` (including per-profile sudo policy checks and `H-P2-T01..T12`).
3. **H-P3 (Depends on H-P2 + E-F01):** Live clean-VM install probe on `clean-probe` (`164.92.107.75`) using E-F01 baseline inventory & non-API restore flow (RD-002). Must produce §11 timeout proposal for Root Agent decision (RD-003) BEFORE starting H-P4!
   - **Coordinated with Senior E (2026-12-10):** Agreed on `DEFAULT_PROBE_SCOPE` in `stackhand/eval/probe_host.py` (includes `/lib/systemd/system/telegraf*`, `/etc/systemd/system/telegraf*`, `/etc/systemd/system/stackhand*`, `/etc/default/telegraf`, `/var/log/telegraf`, `/etc/telegraf`, `/etc/stackhand`, `/var/log/stackhand`, `/var/lib/stackhand`, `/usr/local/libexec/stackhand*`, `/etc/sudoers.d/stackhand-evalbot`, `/etc/apt/sources.list.d/influx*`, `/etc/apt/keyrings/influx*`, `/usr/share/keyrings/influx*`); explicit `NOPASSWD:` sudoers for all 12 exact argv commands verified via both `sudo -n -l` and `sudo -n`; `evalbot` in `adm` & `systemd-journal` (with `docker` noted when Docker installed for `host-docker`/`host-web-docker`); root-owned `0755` stub at `/usr/local/libexec/stackhand-h05-probe` to be replaced by real H05 probe in H-P3; `eval-seed` prepares per-profile `nginx` (2 distinct sites) and `docker` Engine prior to profile `before.json`.
4. **H-P4 (Depends on H-P3 + Root §11 timeout decision):** Versioned manifests & Telegraf profiles for all 17 `src`, verified on live stand VMs.
5. **H-P5 (Depends on H-P2, H-P4):** All 14 type A history handles + integration of all 24 working handles (including 3 H12 additions).
6. **H-P6 (Depends on H-P3..H-P5):** System install, rollback, receipts, uninstall, re-add boundary.
7. **H-P7 (Depends on H-P1..H-P6, E-F04, A, I, U):** End-to-end live-data acceptance (H15), promoting H12 additions (`host.log_errors`, `host.ssh_access`, `web.cert_expiry`) to verified product catalog.

## Deferred Checks & Revisit Triggers
| Deferred Check | Phase Deferred From | Substitution Used | Explicit Trigger to Revisit & Close |
|---|---|---|---|
| Joint dispatch validation with Group A (`A03`/`A04`, `ToolMessage` wrapping, quotas 20/40, system error propagation) | H-P1 | Unit tests verify H's schemas, `model_validate`/`model_validate_json` strictness, `ValidationError` boundaries, and post-admission `invalid-param` separately | Revisit when Group A merges `A-02` (dispatcher) and close definitively in `H-P7` (`H-P7-T06`, `H-P7-T07`) |
| Real model tokenizer measurement for ~2,000-token truncation budget (`I-2`) | H-P1 | Deterministic synthetic token counter injected into `Observation.bounded(count_tokens, limit=2000)` | Verify against real Group I tokenizer in `H-P5` (if I-2 merged) and close definitively in `H-P7` (`H-P7-T08`) |
| Live SSH/SFTP execution & remote host metadata for semantic checks (`dir_type`, `log_type`, `unit`, `site`, `container`) | H-P1 | Context fixtures (`ValidationContext`) passed to `validate_handle_arguments` without SSH connection | Connect to live SSH reads in `H-P2` (type B + `insp.*`) and `H-P5` (type A), verify live in `H-P7` |
| Promotion of H12 additions (`host.log_errors`, `host.ssh_access`, `web.cert_expiry`) to live-verified production status | H-P1 | Schemas, descriptions, and semantic checks included in catalog for testability per `docs/plans/H/README.md` | Live-verified in `H-P2` (`host.ssh_access`, `web.cert_expiry`), `H-P5` (`host.log_errors`), and stand acceptance `H-P7` (`H-P7-T01`, `H-P7-T04`, `H-P7-T05`, `H-P7-T12`) |
