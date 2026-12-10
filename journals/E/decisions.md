# Group E — Technical & Contract Decisions

## ED-001 · E01 Inventory Schema & Verifier Module Location
- **Date:** 2026-12-10
- **Phase:** `E-F01`
- **Decision:**
  - Extend `tests/_generator/` to generate `tests/inventory.jsonl` alongside `tests/_registry.jsonl`, `tests/SCENARIOS.md`, `tests/scenarios.json`, leaf `readme.md`, and summary READMEs from a single deterministic build into a fresh empty output directory.
  - Keep `tests/inventory.jsonl` strictly one JSON object per relative leaf `path` (160 lines for slice `0.4.1`), sorted deterministically by UTF-8 `path`, with `slice: "0.4.1"`, `path`, `kind`, `role` (where `node-isolate`), `title`, `codes` (sorted unique list; `[]` for uncoded leaves), `step` (optional positive int when defined by generator), `expected` (expected action/state), `rationale` (original justification), and `variants` (list/ordered map keyed by variant key with `key`, `design_section`, `preliminary_portion`, `included`, `reason`).
  - Place reusable inventory loading, lookup (`lookup_by_path`, `lookup_by_code`), and verification (`verify_eval_tree`) utilities in `stackhand/eval/inventory.py` so `E-F02` and `E-F03` consume one canonical library without duplicating parsers.
- **Rationale:** Ensures zero test loss during the `0.4.1 -> 0.5` migration (`E-F02`), preserves exact separation between unique leaves (160) vs code links (144 across 141 paths), and enforces byte-for-byte reproducibility.

## ED-002 · E07 Clean-Host Inventory, Diff & Non-API Deterministic Restoration (aligned with RD-002)
- **Date:** 2026-12-10
- **Phase:** `E-F01`
- **Decision:**
  - Implement clean-host capture, validation, diffing, and manifest serialization in `stackhand/eval/probe_host.py`, supporting both local hermetic execution (`F01-T05`) and remote SSH capture via `asyncssh` with trusted `known_hosts` verification (`F01-T06`, `F01-T07`, H05).
  - Bind every host inventory snapshot to: `vm_id` (`/etc/machine-id`), `host_name`, `host_address` (public + vpc + stand IPs), `image_id`, `image_sha256`, `snapshot_id` (baseline state identifier derived from verified clean baseline manifest under RD-002), `scope_manifest_hash`, actual hardware (`vcpu`, `memory_bytes`, `disk_bytes`), `os_release`, `kernel`, `stage`, and `schema_version`.
  - Capture all 6 required host categories: `paths` (exists, kind, owner, group, mode, size, sha256, symlink_target across scoped toolkit/probe roots — coordinated with Senior H to include `/lib/systemd/system/telegraf*`, `/etc/systemd/system/{telegraf,stackhand}*`, `/etc/default/telegraf`, `/var/log/telegraf`, `/etc/telegraf`, `/etc/stackhand`, `/var/log/stackhand`, `/var/lib/stackhand`, `/usr/local/libexec/stackhand*`, `/etc/sudoers.d/stackhand-evalbot`, `/etc/apt/{sources.list.d,keyrings}/influx*`, `/usr/share/keyrings/influx*`), `packages` (full dpkg inventory), `unit_files`, `services`, `users`, and `groups`, plus explicit `toolkit_absent` verification.
  - Strictly separate accounts on `clean-probe` (`164.92.107.75`): `evalbot` (in `adm`/`systemd-journal` groups for read access; restricted explicit `NOPASSWD:` sudoers ONLY for the exact 12 `stackhand-H05-probe-argv.json` commands, no wildcards, verified via BOTH `sudo -n -l -u root -- <argv>` matching H04/H05 preflight and `sudo -n -u root -- <argv>`, plus negative checks) and `eval-seed` (separate SSH keypair and seeding/restoration access). Private keys live solely in git-ignored `infra/keys/` and never appear in any manifest, inventory, or report.
  - Enforce RD-002 audit discipline: `cleanup-diff.json` MUST be computed and saved BEFORE any restoration script runs; a clean `restored.json == before.json` check never clears or overrides a dirty `cleanup-diff.json` verdict.
- **Rationale:** Satisfies `E-F01` invariants 5–7, `docs/canon/design/sandbox.md`, `docs/evaluation/installation-probe.md`, `H-P3` (`H05`/`H07`), and Root Decision `RD-002`.

## ED-003 · E07 Live Verification Refinements (`clean-probe` Real-World Catches)
- **Date:** 2026-12-10
- **Phase:** `E-F01`
- **Decision:**
  - Exclude ephemeral systemd PAM login scopes (`session-*.scope`, state `transient`) via explicit `exclude_transient_unit_scopes: true` bound into `DEFAULT_PROBE_SCOPE` and `scope_manifest_hash`, preventing false positives across SSH sessions while retaining full tracking of all persistent/installed systemd unit files (`telegraf*`, `stackhand*`, `nginx*`, `docker*`).
  - Refine `assert_no_secrets` forbidden key names to allow standard POSIX `/etc/group` entry `"shadow"` (`gid=42`) while strictly rejecting `"shadow_hash"`, `"shadow_entry"`, `"password_hash"`, `"private_key"`, crypt hashes, and PEM/OpenSSH private key headers.
  - Load `tests/_generator/inventory_meta.py` by relative file path inside `tests/_generator/common.py` so external `importlib.util.spec_from_file_location` imports (used by Group H's `pytests/handles/test_catalog.py`) work cleanly without mutating `sys.path`.
  - Record actual measured `clean-probe` DigitalOcean VM resources faithfully (`2 vCPU, 3.82 GiB RAM, 28.89 GiB disk`, Ubuntu 22.04.5 LTS, kernel `5.15.0-204-generic`, `vm_id=do-628282545-ef6d38742745`, `snapshot_id=rd002-baseline-08c2889ecafe6204`) rather than hardcoding the nominal 40 GiB Multipass profile.
- **Rationale:** Ensures zero false positives/negatives during real SSH runs by E and H while maintaining strict contract fidelity and cross-group test compatibility.

