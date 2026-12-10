# E07 Clean Probe Host Handoff — `clean-probe` (`164.92.107.75`)

> **Audience:** Group H (`H05` install/rollback timeout probe & `H07` Telegraf profile verification) and Group E (`E-F04`).
> **Security:** ZERO private keys or password hashes are included in this document or git. All runtime SSH keys live strictly under git-ignored `infra/keys/`.

## 1. Host Coordinates & Hardware Identity

| Field | Value |
|---|---|
| Hostname / Name | `clean-probe` |
| Public IP | `164.92.107.75` |
| VPC IP / Stand IP | `10.124.0.8` / `10.0.1.50` |
| OS Release | `Ubuntu 22.04.5 LTS` |
| Kernel | `5.15.0-204-generic` |
| Hardware (actual) | `2 vCPU`, `3.82 GiB RAM` (`4101832704 bytes`), `28.89 GiB root disk` (`31024283648 bytes`) |
| `vm_id` | `do-628282545-ef6d38742745` |
| `image_id` | `ubuntu-22.04-5.15.0-204-generic` |
| `image_sha256` | `f823f2c5ac45336c8fa76a63f6429f6193d12845e8521d60a1fcaee7e9e47a71` |
| `snapshot_id` | `rd002-baseline-08c2889ecafe6204` |
| `scope_manifest_hash` | `d2087be8f0cb65bd3a8cd354992c4634200a504f70374e879d52b05d46fb9447` |
| `restore_mechanism` | `deterministic-baseline-script-rd002` |
| Toolkit absent in baseline | `True` (`telegraf` strictly absent) |
| Baseline `nginx` / `docker` installed | `nginx`: `False`, `docker`: `False` (seed via `eval-seed` for `host-web`/`host-docker`/`host-web-docker` trials) |

## 2. SSH Accounts, Keys & Privilege Separation

| Account | Purpose | Local Key Path (git-ignored) | Public Key Fingerprint (SHA-256) | Groups / Privileges |
|---|---|---|---|---|
| `evalbot` | Application / H05 probe execution | `/Users/ppers/self-projects/stackhand-project/infra/keys/clean_probe_evalbot_ed25519` | `SHA256:0xvkSe74B4+d2k5/sj+teCZrvGJRAdKidtmF9n6PrIc` | Groups: `adm, evalbot, systemd-journal`; `NOPASSWD` sudoers ONLY for the 12 exact argv commands in `docs/sources/attachments/H/stackhand-H05-probe-argv.json` (NO wildcards, validated via `visudo -cf`) |
| `eval-seed` | Stand seeding, fault injection & deterministic baseline restoration | `/Users/ppers/self-projects/stackhand-project/infra/keys/clean_probe_eval_seed_ed25519` | `SHA256:PoHTZig4CWXzo8ii+4NZoxGN6qx5tZFHUozDihRweQA` | Separate ed25519 key; privileged seeding & deterministic baseline restoration |

- **Trusted `known_hosts` file (git-ignored):** `/Users/ppers/self-projects/stackhand-project/infra/keys/clean_probe_known_hosts` (SHA-256 fingerprint: `SHA256:lVGx0uRp4LR5fXykZKcgI7IlQE+RyJn9XsiDmVyOxuE`) (mandatory verification in `asyncssh`; `known_hosts=None` is forbidden).
- **Distinct keys verified:** `True`
- **Probe stub `/usr/local/libexec/stackhand-h05-probe`:** owner `root:root`, mode `755`.

## 3. Acceptance Evidence (`F01-T06` & `F01-T07`)

- **`F01-T06` Access & Baseline Capture (`runs/e07-clean-probe/access-check.json`, `manifest.json`, `before.json`):**
  - `evalbot` SSH + `eval-seed` SSH verified: `True`
  - All 12 `sudo -n -l -u root -- <argv>` preflight checks passed: `12/12`
  - All 12 `sudo -n -u root -- <argv>` root execution checks passed: `12/12`
  - All 3 negative checks (`sudo -n -l /usr/bin/true`, `sudo -n /usr/bin/true`, `sudo -n ... apply invalid-profile`) rejected with non-zero exit: `3/3`
  - Baseline inventory: `runs/e07-clean-probe/before.json` (covers all 6 categories: `paths`, `packages`, `unit_files`, `services`, `users`, `groups`; `toolkit_absent: true`).
- **`F01-T07` Controlled Mutation, Pre-Restore Diff & Deterministic Restoration (`cleanup-diff.json`, `restored.json`, `restore-diff.json`, `audit.json`, `post-restore-access-check.json`):**
  - `runs/e07-clean-probe/cleanup-diff.json`: `valid=True`, `verdict=dirty`, `control_check=True`, `total_changes=4` (captured **before** restoration; controlled stand check explicitly flagged, NEVER masked by clean restore).
  - `runs/e07-clean-probe/restore-diff.json`: `valid=True`, `verdict=clean`, `total_changes=0` (`restored.json` matches `before.json` with zero diff across all 6 categories).
  - Post-restore live SSH & 12-argv privilege re-verification (`runs/e07-clean-probe/post-restore-access-check.json`): `ok=True`.

## 4. Consumer Workflow for Group H (`H05` & `H07`)

1. **Mandatory audit ordering (RD-002):**
   - Always capture `cleanup-diff.json` **immediately after product uninstall/rollback and BEFORE running deterministic restoration**.
   - Never mask a dirty `cleanup-diff.json` verdict with a clean `restored.json == before.json` check (`record_cleanup_and_restore_audit` enforces this invariant).
2. **Per-profile seeding for `H05` (`host`, `host-web`, `host-docker`, `host-web-docker`):**
   - The E07 baseline keeps `telegraf` strictly absent and `evalbot` in `adm, evalbot, systemd-journal` (enabling read access to `/var/log/nginx` and journald).
   - For `host-web`, `host-docker`, and `host-web-docker` trials, Group H may use `eval-seed` to install/configure the target profile prerequisites (e.g., `nginx` with 2 distinct sites and/or `docker` Engine — keeping `telegraf` absent), then capture a profile-specific `before.json` via:
     ```bash
     .venv/bin/python -m stackhand.eval.probe_host capture-remote \
       --host 164.92.107.75 --user eval-seed \
       --key /Users/ppers/self-projects/stackhand-project/infra/keys/clean_probe_eval_seed_ed25519 --known-hosts /Users/ppers/self-projects/stackhand-project/infra/keys/clean_probe_known_hosts \
       --snapshot-id <profile-snapshot-id> --out runs/h05-<profile>/before.json
     ```
   - After uninstall/rollback, capture post-cleanup inventory and compare against the SAME profile `before.json` (`compare` command) before restoring:
     ```bash
     .venv/bin/python -m stackhand.eval.probe_host compare \
       runs/h05-<profile>/before.json runs/h05-<profile>/after-cleanup.json \
       --out runs/h05-<profile>/cleanup-diff.json
     ```
3. **Deterministic restoration back to baseline:**
   ```bash
   .venv/bin/python -m stackhand.eval.probe_host restore-remote \
     --host 164.92.107.75 --user eval-seed \
     --key /Users/ppers/self-projects/stackhand-project/infra/keys/clean_probe_eval_seed_ed25519 --known-hosts /Users/ppers/self-projects/stackhand-project/infra/keys/clean_probe_known_hosts \
     --before runs/e07-clean-probe/before.json
   ```
