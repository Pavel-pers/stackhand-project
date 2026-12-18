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

## ED-004 · Canon Alignment with RD-001 (`codex exec` Stand-Side Judge)
- **Date:** 2026-12-10
- **Branch / Merge:** `canon-E-codex-judge` (`204eaa3`) -> merged to `main@3a059d0` (independently `APPROVED` by `canon-reviewer`)
- **Decision:**
  - Updated all 10 Group E owned judge/eval documents (`docs/canon/prompts/judge.md`, `docs/canon/design/scoring.md`, `docs/canon/contracts/eval-results.md`, `docs/canon/design/runner.md`, `docs/evaluation/README.md`, `docs/evaluation/eval-catalog.md`, `docs/plans/E/E-F03.md`, `E-F05.md`, `E-F06.md`, `E-F07.md`) to standardize the 5-part stand-side judge configuration: `provider="codex-cli"`, actual runtime `codex_cli_version` (baseline `0.172.0`), model `gpt-6.2-astra`, `model_reasoning_effort="low"`, and order-insensitive normalized execution flags `--ephemeral --sandbox read-only --ignore-user-config --skip-git-repo-check`.
  - Explicitly mapped `codex exec` launch failure (non-zero exit / auth / timeout) to `недоступность судьи` and structured-output parse/schema validation failure to `непригодный ответ судьи` (both -> `незавершённая оценка`).
  - Zero cross-group changes; preserves exact binary rubric format, first-pass manual verification, stand-data-only boundary, and autonomous client Ollama contour.
- **Rationale:** Gives `E-F03..E-F07` an unambiguous, consistent, independently audited contract matching Root Decision `RD-001` and `infra/topology.json`.

## ED-005 · Executable v0.5 Package Layout, Autonomous Chain Turns & Strict Package Loader
- **Date:** 2026-12-10
- **Phase:** `E-F02` (`01d6762`)
- **Decision:**
  - Generate the complete executable `0.5` corpus from `tests/_generator/` into fresh empty output directories with **203 active leaves / 290 variants** (188 active catalog leaves / 274 variants + 15 autonomous chain-turn leaves / 16 variants under `tests/chain/turns/01..07/`) plus explicit `tests/migration.json` tracing all 160 original `0.4.1` leaves / 232 variants (159 active + 1 retired `inspector/clarify/04` A/B with `insp-refusal` removed) and all 44 new `0.5`/chain variants (`23 + 13 + 8`).
  - Keep `tests/_generator/common.py` baseline 21-handle `HANDLES` intact for `pytests/handles/test_catalog.py` compatibility while validating all `0.5` fixtures against the live 36-handle `stackhand.handles.CATALOG`, `stackhand.agents` projections, and `stackhand.app.journal` contracts.
  - Implement `stackhand/eval/package.py` with a custom duplicate-key-rejecting YAML loader (`load_yaml_strict`), exact `eval-case.md` SHA-256 `compute_test_hash`, non-fabricating damaged-package diagnostics (`load_test_package` keeping missing-expected-only variants executable with `incomplete` status and original `test_hash` from `inventory.jsonl`), `resolve_chain`, `validate_package_contracts`, `compute_denominators` (with missing-handle simulation), and `trace_v041_to_v05`.
  - Ignore macOS `.DS_Store` across all tree/hash walkers (`package.py`, `inventory.py`, `tests/_generator/`, `pytests/eval/test_inventory.py`).
- **Rationale:** Satisfies every `E-F02` invariant (`F02-T01..T13`), preserves all E01 regression traps (`F01-T01..T04`), and gives `E-F03..E-F07` and sibling groups A/H/U a single contract-verified package loader.

## ED-006 · Unified `stackhand-eval` Runner, Codex CLI Judge Isolation & Direct `I06` Wiring
- **Date:** 2026-12-10
- **Phase:** `E-F03` (`155550f`)
- **Decision:**
  - Implement `stackhand/eval/judge.py` (`CodexJudgeClient`) running local authenticated `codex exec` inside an isolated empty temporary working directory (`-C <empty_tmpdir>`) with exact `RD-001` flags (`--ephemeral --sandbox read-only --ignore-user-config --skip-git-repo-check -m gpt-6.2-astra -c model_reasoning_effort="low"`), dynamic runtime `codex --version` capture (`codex_cli_version`), normalized order-insensitive execution-flag comparability, single-pass UTF-8 JSON user payload construction, strict secret + `thinking` rejection, and dual-format (structured JSON + numbered Russian rubric) strict verdict validation.
  - Implement `stackhand/eval/scoring.py` scoring all 4 role RB metrics, Q18 tolerances, `(scope_kind, scope_id, model_call_id)` deduplicated `fmt-json`/`fmt-schema` (excluding `is_fixture=True`, preflight refusals, and failed sends), composite mandatory aggregation (proven `fail` ALWAYS dominates `incomplete`), and summary output separating primary, 7 diagnostic, `(handle, code, subcode)` `judge-local-error`, `system`, and `chain` sections.
  - Implement `stackhand/eval/runner.py` & `cli.py` (`stackhand-eval {run,score,judge-control-pair,verify-dataset}`) wiring `node-isolate` directly through real `stackhand.agents` (`A-01`/`A-02`), `stackhand.handles` (`H-P1`), `stackhand.inference` (`TurnRunner`, `OllamaAttempt`, `RunBuildIdentity`), and `stackhand.app.journal.JournalStore`, and wiring `system` directly to Group I's merged `stackhand.inference.scripted.ScriptedAttemptClient` (`I-4`) with zero custom queue duplication.
  - Keep standard `pytests/eval/` offline/deterministic while committing sanitized live verification proofs in `runs/e-f03-judge-control-pair/control-pair-report.json` and `runs/e-f03-live-node-isolate/`.
- **Rationale:** Guarantees reproducible CI runs without network flakiness while proving real live end-to-end integration with both `codex-cli 0.172.0` (`gpt-6.2-astra`) and live L40 Ollama (`stackhand-qwen38-27b:q8`).

## ED-007 · 6-VPS Stand `I` Architecture, `clean-probe` Guardrail & Live Provisioning Fixes
- **Date:** 2026-12-10
- **Phase:** `E-F04` (`d63ed44`)
- **Decision:**
  - Implement `stackhand/eval/stand_provision.py`, `history_gen.py`, and `sandbox.py` managing the 6 dedicated stand VPSes (`bastion-svc`, `web-01`, `srv-1c`, `acc-01`, `gw-01`, `cafe-05`) over Curve25519 WireGuard overlay `wg-stand` (`10.0.1.x` / `10.30.5.10` + `gpu-l40` `10.0.1.250`) while programmatically forbidding `clean-probe` (`164.92.107.75` / `10.124.0.8` / `10.0.1.50`, `ForbiddenStandHostError`) across every topology/provisioning/verification entrypoint.
  - Patch all 4 real-world Ubuntu 22.04 provisioning findings with regression tests: (1) `install -d /etc/exports.d` on `bastion-svc`, (2) single-quoted `<<'SQL'` heredocs on `srv-1c` preventing bash `$$` PID expansion, (3) `systemctl restart php8.1-fpm nginx` on `web-01` so HTTPS 443 binds cleanly after replacing `sites-enabled/default`, and (4) utility-host `toolkit_absent_checks` scoping on `bastion-svc` so `stackhand-bad-ssh-key.service` remains tracked in `paths`/`unit_files`/`services` without false-positive toolkit detection while preserving strict `DEFAULT_PROBE_SCOPE` on all 5 monitored hosts.
  - Enforce strict GPU-only temporary handle override (`TemporaryGpuOverride`, exclusively `host.now_resources` on `acc-01`, `Observation.wire()`, `is_fixture=True`, guaranteed `__exit__` cleanup) and mandatory pre-cleanup journal export via stdlib `sqlite3.Connection.backup` + real `U-P3` `stackhand.app.replay.export_observations_bundle` before any host/DB reset.
- **Rationale:** Delivers a reproducible, live-verified 6-VPS stand with zero secrets in git (`runs/e08-stand/`) and cleanly isolates stand preparation failures from product defects.

## ED-008 · Reproducible Result Recomputation, Cross-Cycle Comparability & Live-Caught Judge/System Fixes
- **Date:** 2026-12-10
- **Phase:** `E-F05` (`70ad65f`)
- **Decision:**
  - Implement `stackhand/eval/results.py` (`E16`) providing full manifest assembly/validation (all 4 production prompt SHA-256s, Group I `RunBuildIdentity`, `RD-001` 5-part Codex judge config, `RD-003` `$0.50/h` GPU rate strictly from measured GPU time), idempotent event ingestion, conflict/foreign-session isolation, deterministic recomputation (`stackhand-eval recompute`) verified on clean clones without git-ignored `observations/`, and strict common-intersection cross-cycle comparison (`stackhand-eval compare`) with exact §3.1 / `> 5 pp` signals (zero diagnostic alerts, `auto_rollback=False`).
  - Implement `stackhand/eval/replay.py` (`E14`) wrapping real `U-P3` `ReplayedHandleExecutor` + `extract_replay_from_bundle`, manifest compatibility diffing, handoff-chain first-divergence localization -> `_registry.jsonl` `node-isolate` mapping + Phoenix `trace_id`/`span_id`, and stand-free `local_agent` replay (`reader=None`, 0 SSH, `is_fixture=True`, immutable bundle) including `HandleError.wire()` and pre-agent SSH `delegate` `infra` refusals (`run_id=None`).
  - Harden `stackhand/eval/judge.py` (`_parse_binary_decision` / `_parse_summary_decision`) to strip Markdown bold/emphasis/trailing period (`**незачёт**.`) observed on live `gpt-6.2-astra` responses, and wire persistent `WorkGraphState` session proxy in `runner.py::run_system_i06_scenario` so `LocalAgentRunState` accumulates `consecutive_quota_refusal` to 10 and closes cleanly with `tool_limit`.
- **Rationale:** Closes `E16` and `E14` with live end-to-end Phoenix-correlated & stand-free replay proof (`runs/e-f05-live-replay/`) while preventing live judge formatting quirks from causing spurious `invalid_judge_response` verdicts in `E-F06`/`E-F07`.

## ED-009 · Real `H13`/`H14` Sandboxed Host Harness, Hard Release Blocking & Live Stand Cloud-Init Finding
- **Date:** 2026-12-10
- **Phase:** `E-F06` (`74b2849`)
- **Decision:**
  - Implement `stackhand/eval/system_suite.py` (`E11`), `chains_runner.py` (`E13`), and `admission.py` (`E15`) wired directly to real `H-P5` (all 36 handles), real `H-P6` (`SystemToolkitInstaller` + `SystemServerRemover` with `manifest_version="1"` & `manifest_to_install_spec(build_toolkit_manifest(...))`), real `A-03..A-06` (`work_graph`, `add_graph`, `A12`), real `U-P1..U-P7` (`SessionManager`, `InstallCommitCoordinator`, `ServerDeletionService`, real TCP uvicorn SSE reconnect), and real `I-4` `ScriptedAttemptClient` (`candidate_denominator=0`, `scripted_model_turns=241`).
  - Use `SandboxedH13H14Host` executing real `stackhand.handles.installer_script.execute_installer_request` + `InstallerRuntime` against isolated `host_root` directories for deterministic, zero-mock `F06-T04`, `F06-T08`, `F06-T09` (`clean` & `residual`), `F06-T13` (Chain #4), `F06-T15` (Chain #6), `F06-T16` (Chain #7), and `F06-T18` (`delete`/`readd`) without mutating live VPS baselines or touching `clean-probe`.
  - Enforce hard `E15` baseline admission rules (`system_failed > 0` -> `release_blocked=True, admitted=False`; incomplete mandatory system -> `release_incomplete=True, admitted=False`; deduplicate `chain/03` <-> `orchestrator/limits/02` under `obs-shared-question-limit-02-chain03`) and generate secret-free `runs/e-f06-admission/judge-spot-check.md` for Root CP3 first-pass manual judge verification.
  - Record and escalate real-world live stand finding: DigitalOcean Ubuntu 22.04 creates `/etc/ssh/sshd_config.d/50-cloud-init.conf` mode `0600 root:root`, causing non-root `evalbot` live `host.ssh_access` calls to return `infra/permission-denied` — flagged to Root & Senior H for resolution before `E-F07`.
- **Rationale:** Guarantees all 40 system variants and all 7 multi-turn chains execute production code paths end-to-end with zero systemic failures (`admitted=true`) while transparently surfacing real stand permission edges before baseline cycles.

## ED-010 · Staged Crash-Safe `E17` Baseline Orchestrator, Strict `batch=1` HW GPU Sampling & `E18` Release Gate
- **Date:** 2026-12-10
- **Phase:** `E-F07` (`336281a` -> `ae8e3f9` -> `2d004e2` -> `2446ead`)
- **Decision:**
  - Close both CP2/CP3 findings with regression tests: (1) enforce `chmod 0644 /etc/ssh/sshd_config.d/50-cloud-init.conf` in `stackhand/eval/stand_provision.py` across all 6 stand hosts, and (2) attach a compact non-secret `available_servers` passport (`name`, `ip`, `short_description`, overlay IPs only) to `judge-orch-report` `Материал` across `judge.py`, `runner.py`, `chains_runner.py`, `replay.py`, and `baseline_cycle.py`.
  - Implement crash-safe, resumable `E17` orchestration in `stackhand/eval/baseline_cycle.py` & `baseline_executors.py` covering all 4 stages (`add_server_e2e`, `working_e2e`, `node_isolate`, `chains`) with incremental `flush+fsync` `observations.jsonl`, `--resume` manifest/digest compatibility guard (`ResumeCompatibilityError`), decoupled `--phase infer | judge | all` with off-GPU `ThreadPoolExecutor` Codex CLI judging, and honest `planned_repeats=5` / `coverage_status="partial"|"full"` tracking.
  - Guarantee strict `batch=1` hardware GPU attribution (`nvidia_smi_l40_100ms`, `$0.50/h` `RD-003`) by passing one shared `asyncio.Lock()` (`shared_gpu_slot`) into `TurnRunner(..., gpu_sampler=HardwareGpuSampler.for_ssh(...), slot=gpu_slot)` with `use_unit_interval_fallback=False`, `WorkGraphDeps(journal=journal, observer=None)` (avoiding nested `CompositeTurnObserver` duplication), and `max_gap_ns=5s` (eliminating WAN SSH jitter gaps -> `1,060/1,060` 100% HW GPU coverage, zero client `elapsed` substitution).
  - Enforce zero-secret and zero-DO/GPU-public-IP hygiene (`assert_no_public_ips_or_secrets`) across all persisted `runs/e17-*` & `runs/e18-*` files, using stand overlay IPs (`10.0.1.x` / `10.30.5.10`) everywhere above the SSH transport layer, and serialize `small_class_breakdown[metric]["by_leaf"]` in `stackhand/eval/release_gate.py` as a list of `{"test_id": ..., "repeats": ...}` records so canon leaf paths containing `"ssh-key"` never collide with secret-key audits.
- **Rationale:** Enables reproducible, zero-idle-GPU pipelined live baseline runs (`E17`) and deterministic `E18` release/ADR-008/KT-4/§8.2 verification with 100% hardware GPU fidelity and spotless secret/IP hygiene (`53.04 MB` raw / `7.36 MB` gz).

## ED-011 · First-Pass Manual Audit Remediations & Surgical Re-Run Protocol (`E-F07` Stage 2)
- **Date:** 2026-12-10
- **Phase:** `E-F07` (`745fed6`, `3c6d8a8`, `73e3e5b`)
- **Decision:**
  - Act on Root Agent's mandatory first-pass manual audit (`F07-T04`) + read-only CPU diagnostics to fix 4 genuine harness/scorer bugs without softening any genuine model failure or Codex judge criterion:
    1. Hydrate `delegate_result`, `wait_resolution`, and `user_context` `history` entries (`44` `node-isolate` leaves) across `_build_orchestrator_state`, `_build_curator_state`, and `_build_inspector_state` in `runner.py` (including pre-baseline `JournalStore` escalation links for `orch-clarify-B/C`).
    2. Raise inspector `max_node_steps` from `8` to `25` (within `design_doc.md`'s 40-handle limit) so `insp-fields` is not truncated before `submit`.
    3. Include actual accepted `delegate` (`server-name`, `prompt`) + matching server record in `judge-orch-task` `facts_and_material` and populate non-empty `facts_and_material` on all `chains` entries (`0/133` & `0/33` empty materials).
    4. Support `server-name ∈ {a, b}` set notation in `scoring.py` `orch-agent-choice`.
  - Apply fixes cleanly to BOTH candidates with zero duplicate records: reload `e17-qwen38-27b` before `node_isolate` (Step A, running whole-leaf metric-stratified round-robin `--p4-first --infer-concurrency 1` after observing dense-27B `5.7×` slowdown on `#1 add_server_e2e`: `398.26 s` vs `70.30 s`) and surgically re-run ONLY the `45` affected `node_isolate` items on `e17-qwen36-35b-a3b-r38` (Step B) with identical `seed = f(test_id, 1)`.
  - Preserve `tests/` dataset immutability (`test_hash` 100% unchanged) and document the 3 frozen v0.5 generated leaves with empty `"history": []` (`clarify/03-c-connection-timeout`, `clarify/04-c-ssh-key-rejected`, `delegated/11-cafe-by-address`) transparently in `runs/e18-release/adr008-evidence.md`.
- **Rationale:** Proves the value of `F07-T04` first-pass manual auditing by eliminating harness distortion across all 22 primary metrics while keeping candidate quality findings (`fmt-json` `94.8%` vs `82.6%` on intersection, `2.5–5.7×` speed trade-off, `< 99%` §8.2 constrained-decoding trigger) 100% unvarnished and apples-to-apples.

## ED-012 · Wave `E-F08` Runner Fixes (`E-BUG-6`/`E-BUG-5`) & Live L40 24-Variant Screening Shootout
- **Date:** 2026-12-10
- **Phase:** `E-F08` (Stage 1 `2f21900` merged `main@70f17d8`; Stage 2 `47b20bf`)
- **Decision:**
  - Fix `E-BUG-6` in `stackhand/eval/runner.py` (and defaults across `baseline_cycle.py`, `baseline_executors.py`, `chains_runner.py`, `admission.py`, `replay.py`, `cli.py`) to load real production role prompts from `stackhand/agents/prompts/{orchestrator,local_agent,inspector,curator}.md` via `load_instruction_file` (instead of stale `docs/canon/prompts/`), adding `--prompt-candidate` > `STACKHAND_PROMPT_CANDIDATE`, loud `PromptCandidateNotFoundError`, `manifest.json` 4-role SHA-256 `prompt_hashes`, and automatic `factor_diff` / `single_factor_clean` detection in `compare_cycles` / `compare_e18_cycles`.
  - Fix `E-BUG-5` via shared `merge_node_isolate_tool_calls` (merging newly executed `tool.finished` retry observations into judge `evidence` across BOTH direct runner & decoupled `infer -> judge`, deduplicating by `call_id` and sanitizing secrets/`thinking`).
  - Add `--screening-slice [all|axis1|axis2|axis3]` (`20` clean non-trivial leaves / `24` variants across 3 axes, `01-cafe-same-as-n` strictly variant `A` only, `0` changes to `tests/` so `test_hash` & `deterministic_seed` stay 100% identical to `runs/e17-*`, honest `slice_name` + `coverage_status="partial"`).
  - Execute pipelined live L40 shootout (`runs/exp-*`, `100%` HW GPU `nvidia_smi_l40_100ms`, `$0.50/h`, hard L40 release at `19:27:00 MSK`, `27/27` files `assert_no_public_ips_or_secrets` PASS) and publish `runs/exp-screening-comparison.{json,md}` recommending **`cand_3_compact_zeroshot` as primary winner base** (`RB 20/21 = 95.2%` [`+23.8 pp`], Axis 1 `5/5`, Axis 2 `9/9`, Combined `23/38 = 60.5%`, `-13.9%` prompt tokens) paired with **3 surgical groundedness rules cherry-picked from `cand_2_grounded`** (highest Codex Judge `4/17 = 23.5%` & `fmt-schema 97.4%`), while empirically rejecting `cand_1_bookended` (`+18.8%` tokens, `fmt-json 93.0%`, `0` RB gain).
- **Rationale:** Gives Senior A & Root Agent ironclad, single-factor-clean empirical proof (`excluded_non_comparable=0`, `single_factor_clean=True`) for prompt promotion without mutating frozen `tests/` hashes or leaking secrets/public IPs.

## ED-013 · Wave `E-F09` Final Audit Cleanliness & Joint ADR 008 Canon Co-Sign
- **Date:** 2026-12-10
- **Phase:** `E-F09` (`14be15b` / `98c548c`) + `canon-adr008-rd005` (`0eba454`, merged `main@9f3280d`)
- **Decision:**
  - Eliminate all hardcoded personal `/Users/ppers/...` paths across `stackhand/eval/` (`stand_provision.py`, `replay.py`, `admission.py`, `probe_provisioning.py`), `pytests/eval/`, and `runs/e07-clean-probe/handoff.md` in favor of portable `REPO_ROOT / "infra" / "keys"` (with optional `STACKHAND_STAND_KEYS_DIR` env override) and relative `infra/keys/...` references (`0` matches verified).
  - Convert all 12 unreclaimed `tempfile.mkdtemp()` sites (`system_suite.py` [3], `chains_runner.py` [5], `admission.py` [3], `replay.py` [1]) to `tempfile.TemporaryDirectory()` / `_work_dir_scope` context managers with guaranteed `engine.dispose()` before directory cleanup while preserving caller-provided `work_dir` untouched (`0` raw `mkdtemp` calls remaining).
  - Add safe `_as_text(stream: str | bytes | None) -> str` decoding (`UTF-8` with `errors="replace"`) in `probe_host.py` and `stand_provision.py` for all `asyncssh` stdout/stderr narrowing.
  - Delete confirmed 0-caller dead symbols (`_sha256_json` in `results.py`, `_parse_sse_text` in `system_suite.py`, `VALID_CODE_PREFIXES` in `inventory.py`) and add `(resolved_path, st_mtime_ns, st_size)`-keyed caching with fresh `dict` copy isolation & delete/change eviction to `load_forbidden_public_ip_map` in `baseline_cycle.py`.
  - Formally review and co-sign `canon-adr008-rd005` (`docs/canon/decisions.md:92-122` & `docs/canon/traceability.md:147-157`) as Group E co-author (`APPROVED`, merged `main@9f3280d`).
- **Rationale:** Leaves the Group E evaluation package portable, leak-free, lint-clean, and 100% consistent with canonical ADR 008 / `RD-005` documentation while keeping frozen `tests/`, `runs/e17-*`, `runs/e18-*`, and `runs/exp-*` artifacts completely untouched.

## ED-014 · Audit Fix Wave `E-F10`: Mandatory Chain LLM-Judge Gating & Canonical Group H / Telegraf v1 Schema Parity
- **Date:** 2026-12-11
- **Phase:** `E-F10` (`867def0` / `5c85eb8`)
- **Decision:**
  - **Finding #2 (`stackhand/eval/chains_runner.py`, `admission.py`):** Implement a single shared turn/verdict aggregation helper (`_ChainTurnOutcomeSpec` / `_aggregate_chain_turns`) and wire `judge_client: JudgeClientProtocol | None = None` across all 6 `RB + LLM-judge` chains defined in `docs/evaluation/chains.md` (`chain/01` t1+t2, `chain/02` t1+t2, `chain/04` t1+t3, `chain/05` t1+t2, `chain/06` A/B t2 `final` 2 criteria, `chain/07` t3 `final` 2 criteria; `chain/03` remains RB-only), `run_chain_variant`, `run_all_chains`, and `run_new_handles_verification`. Enforce strict composite precedence (`fail > incomplete > pass`): any failing or incomplete mandatory judge verdict flips turn `passed=False`, excludes it from `passed_turns`, caps `last_proven_turn`, records `first_divergence` (`turn_k:judge_fail:...` / `turn_k:judge_incomplete:...`), never fabricates a judge call when candidate reply is absent, and forbids `"pass"` on live runs with `judge_client=None` (`status="incomplete"`, `judge_unavailable`). Update `evaluate_baseline_admission` so failed or incomplete executed `live_chain_01` (including legacy `status="pass"` with failing `judge_verdicts`) records `blocking_reasons` / `incomplete_reasons` and prevents `admitted=True`.
  - **Finding #3 (`stackhand/eval/history_gen.py`, `stackhand/eval/__init__.py`, `system_suite.py`, `baseline_executors.py`):** Derive `METRIC_SOURCES` (9), `SNAPSHOT_SOURCES = frozenset({"jobs", "backup_files"})` (2), `EVENT_SOURCES` (6), `SUPPORTED_SOURCES` (17), and `OBSERVATION_KINDS` directly from `stackhand.handles.profiles.SOURCES_BY_NAME` (single source of truth shared with Group H) and export `SNAPSHOT_SOURCES` from `stackhand.eval.history_gen` and `stackhand.eval`. Align both `validate_observation_line` and `generate_synthetic_history` with canonical Group H v1 & Telegraf 1.40 formats across all 17 sources (`jobs` & `backup_files` `kind="snapshot"` with JSON list validation, `dirs` `tags.path`/`tags.dir`, `process` Telegraf `procstat` fields while rejecting raw `/proc` `read_bytes`/`write_bytes`, `log_errors`, failed `web_probe` without `response_time`, and `docker` + `docker_container_{cpu,mem,status,blkio,net}`), verified 168/168 against real `runs/h05-clean-probe/**/repeat-*-samples.json`, 33/33 against `h07_live_samples.json`, and 17/17 synthetic sources through E validator, H parser/readiness, and all 14 real `HandleExecutor` Type-A handles.
  - Keep frozen `tests/` and historical `runs/` directories (`runs/e17-*`, `runs/e18-*`, `runs/exp-*`, `runs/e-f06-admission/`) strictly untouched.
- **Rationale:** Closes both critical external audit defects so broken chain answers can never be masked as passing/admitted, and guarantees 100% single-schema parity between live Telegraf 1.40, Group H collectors/readers, and Group E synthetic history generation/validation.

## ED-015 · Follow-Up Wave `E-F11`: Baseline Chain Judge Reconciliation Across `infer`, `judge`, and `recompute`
- **Date:** 2026-12-12
- **Phase:** `E-F11` (`1b7fef1`)
- **Decision:**
  - Implement a single pure, non-mutating, idempotent helper `reconcile_chain_report_with_judge(record)` (plus canonical `CHAIN_MANDATORY_JUDGE_TURNS` aligned 1:1 with `docs/evaluation/chains.md` and `CHAIN_JUDGE_TURN_FALLBACK` + regex turn fallback for legacy pre-fix `observations.jsonl` records) in `stackhand/eval/results.py` and re-export from `stackhand/eval/baseline_cycle.py` & `stackhand/eval/__init__.py`.
  - Wire `reconcile_chain_report_with_judge` consistently across all three lifecycle stages:
    1. `stackhand/eval/baseline_executors.py` (`build_chains_executor` / `--phase infer`): attach explicit `"turn"` and `"mandatory"` (`True` for canonical `docs/evaluation/chains.md` targets, `False` for diagnostic intermediate card checks on `chain/04` T2, `chain/06` T1, `chain/07` T1/T2), preserve per-turn `rb_passed`/`rb_reason`, fix confirm-only `chain/07` Turn 3 3rd-card extraction (`judge-chain-t3-card`, falling back to `cur_norm_all` when `confirm` emits no new `confirmation` event in `turn_new_events`), and emit `status="incomplete"` + `first_divergence="turn_{k}:pending_judge:{metric}"` whenever mandatory judge tasks remain pending (while keeping RB `"fail"` as `"fail"` and RB-only `chain/03` as `"pass"`).
    2. `stackhand/eval/baseline_cycle.py` (`_execute_one` & `_evaluate_pending_judge_record` / `--phase judge`): propagate `"turn"` & `"mandatory"` into `judge_results` & `metric_observations` and reconcile `chain_report` before persisting `observations.jsonl`.
    3. `stackhand/eval/results.py` (`ingest_observations` -> `recompute_reproducible_summary`, `recompute_e18_summary`, `stackhand-eval recompute`): reconcile every chain observation deterministically so even already-recorded pre-fix `observations.jsonl` files (such as live `e19-a10-qwen36-35b-a3b-r38`, where judge verdicts without explicit `mandatory=False` gate their mapped turns) immediately yield honest `summary.json["chains"]` (`fail > incomplete > pass`).
- **Rationale:** Closes the decoupled baseline-runner sibling of Audit Finding #2 across all three stages (`infer`, `judge`, `recompute`) without mutating frozen `runs/e17-*`/`e18-*` directories or requiring re-inference on L40.

## ED-016 · Wave `E-F12` (`RD-007`): Official `3/2/1` Working Repeat Strategy, Equal-Weight Scoring & Canon Alignment
- **Date:** 2026-12-12
- **Phase:** `E-F12` (`76dcd93` code + `group-E-docs` canon)
- **Decision:**
  - **Canon Alignment (`APPROVED` by independent read-only reviewer after B1–B3 & M1–M3):** Establish two canonical repeat profiles under `RD-007` across `docs/canon/architecture/evaluation.md`, `docs/canon/contracts/eval-results.md`, `docs/canon/design/scoring.md`, `docs/canon/design/runner.md`, `docs/evaluation/eval-catalog.md`, `docs/evaluation/README.md`, `docs/canon/README.md`, and the new in-repo 154-test registry `docs/evaluation/repeat-schedule-3-2-1.md`:
    1. Working profile **`3/2/1`** (`489` planned runs: `R1=215, R2=199, R3=75`, `-54.5%` vs `1,075`, with optional pre-start `--promote-to-3x` up to `521` runs for affected `1×`/`2×` tests) for model comparison and single-factor change checks;
    2. Final release profile **`5×`** (`1,075` runs + mandatory blocking `system` suite) retained as CLI default (`--repeat-schedule 5x`) for 100% backward compatibility and final release sign-off.
  - **Manifest & Runner Contract (`stackhand/eval/repeat_schedule.py`, `baseline_cycle.py`, `cli.py`):** Persist all 7 pre-start schedule fields (`repeat_schedule`, `repeat_schedule_version="1"`, `repeat_schedule_hash`, `promoted_to_3x`, `repeats_by_test_id`, `planned_runs_by_repeat`, `planned_units_total`) before execution; escape only the 2 `*ssh-key*` dict keys in `repeats_by_test_id` via `hash:<sha256>` (mirroring `manifest["seeds"]`) while hashing canonical raw `test_id -> int` and providing transparent `decode_manifest_repeats_by_test_id` / `infer_schedule_from_manifest` (inferring `"5x"` on legacy pre-`E-F12` manifests); enforce strict `--resume` schedule/hash/promotion compatibility (`ResumeCompatibilityError`).
  - **Equal-Weight Scoring, `R1` Slice, `extra_observations` Isolation & Unified Comparison (`results.py`, `release_gate.py`):**
    - Add `equal_weight_metrics` (exact §3.4 mean of per-test scheduled pass rates `p_i = passed_repeats_i / k_i`, with secret-safe `by_test: list[dict]` carrying raw per-repeat `repeat_outcomes` for small classes), `r1_only_slice` (dedicated Repeat-1 `215`-variant slice), `extra_observations` (strictly excluding unscheduled/escalated observations from ALL scheduled metric aggregates `primary_metrics`, `e2e_metrics`, `diagnostic_metrics`, `format_metrics`, `chains`, `equal_weight_metrics`, `r1_only_slice` while preserving zero regression on archived legacy `5x` runs where `extra_observations.count == 0`), and schedule-aware `coverage` (`coverage_status="complete"` iff `scheduled_completed_units == planned_units_total and pending_judge_units == 0 and not is_partial_slice`, with `completed_units = scheduled_completed_units + extra_unscheduled_units`).
    - Extend `compare_cycles`, `compare_with_references`, and `compare_e18_cycles` with `equal_weight_comparison`, `r1_only_comparison`, and `schedule_diff` so `3-2-1` vs `5x` cycles are always compared under one unified methodology on exact `(test_id, variant, repeat, seed)` intersection.
  - Synced exact JSON/CLI/doc-anchor contract with Senior I (`I-10`) prior to code edits (both Group E and Group I canon independently `APPROVED`, `220/220` `pytests/inference` passing with zero regressions).
- **Rationale:** Cuts routine baseline/experiment GPU cost by ~56% (`~35.2 -> ~15.3` L40 GPU-hours for a 2-model comparison) while preserving all 154 tests / 215 variants, preventing `3×` tests from outweighing `1×`/`2×` tests inside metrics, isolating unscheduled/escalated runs cleanly, and retaining `5×` + system checks as the uncompromised final release gate.

## ED-017 · Wave `E-F13` (`RD-008`): Ubuntu 24.04 Stand/Clean-Probe Provisioning Compatibility & Final `3/2/1` Canon Sync
- **Date:** 2026-12-18
- **Phase:** `E-F13` (`ce49e90` code + `group-E-docs` canon)
- **Decision:**
  - **Task 1 — Ubuntu 24.04 Stand & Clean-Probe Provisioning (`stackhand/eval/stand_provision.py`, `probe_provisioning.py`, `probe_host.py`, `__init__.py`):**
    1. Support both Ubuntu `22.04` and `24.04` (`SUPPORTED_UBUNTU_VERSIONS = ("22.04", "24.04")`) in stand & clean-probe provisioning scripts (including `/run/sshd` creation / `ExecStartPre` for Ubuntu 24.04 socket-activated `ssh` and idempotent `chmod 0644 /etc/ssh/sshd_config.d/50-cloud-init.conf`).
    2. Derive `bastion-svc` NFS export VPC `/20` CIDRs dynamically via `derive_vpc_cidr(vpc_ip, prefixlen=20)` alongside `10.0.1.0/24` (works identically for `10.100.0.7` -> `10.100.0.0/20` and committed `10.124.0.7` -> `10.124.0.0/20` without touching `infra/topology.json`).
    3. Replace hardcoded `php8.1-fpm` on `web-01` with meta-packages `php-fpm php-mysql php-cli` and runtime `PHP_VER`/`PHP_FPM_SVC`/`PHP_FPM_SOCK` detection (supporting both Ubuntu 22.04 PHP 8.1 and Ubuntu 24.04 PHP 8.3 cleanly).
    4. Guard dynamic `clean-probe` public/VPC/stand IPs extracted from any loaded runtime topology (`extract_clean_probe_ips`, `StandTopology.forbidden_clean_probe_ips`, `WireGuardOverlayConfig.forbidden_clean_probe_ips`, `assert_not_clean_probe(..., extra_forbidden_ips=..., topology=...)`) without mutable module globals.
  - **Task 2 — `RD-008` Canon Sync (`APPROVED` first-pass by independent read-only reviewer across all 8 files):**
    - Updated `docs/canon/architecture/evaluation.md`, `docs/canon/contracts/eval-results.md`, `docs/canon/design/runner.md`, `docs/canon/design/scoring.md`, `docs/evaluation/repeat-schedule-3-2-1.md`, `docs/evaluation/README.md`, `docs/evaluation/eval-catalog.md`, and `journals/E/plan-notes.md` (`P-E06`) to align 100% with `docs/canon/decisions.md#rd-008`: `3/2/1` (`489` runs on open `0.5`) is the single final profile for both evaluation and release (no separate `5×` cycle; `--repeat-schedule 5x` kept only for backward compatibility; blocking `system` + install/rollback audit + Package-E self-check remain mandatory; `O-06` evaluates leader `stackhand-qwen38-27b:q8` only; absent closed/holdout split in `0.5` is honestly disclosed as open/`partial`; R1 manual spot-check ledger exported `0/N` awaiting authors without blocking `O-06`/`O-07`).
- **Rationale:** Immediately unblocks live provisioning of the 7 Ubuntu 24.04.5 LTS DO VPSes (`infra/keys/topology-live.json`) while keeping committed `infra/topology.json` and zero-public-IP/zero-secret guarantees intact, and brings all Group E canon into 100% consistency with `RD-008` ahead of Group O (`O-01..O-07`).

## ED-018 · Wave `E-F14` (`O-06` Strict Evaluation, `O-07` Full-Key R1 Ledger & `OD-002`/`O-04` Alignment)
- **Date:** 2026-12-18
- **Phase:** `E-F14` (`95c93e7` code, merged with `main@d04446e`)
- **Decision:**
  - **1. Strict `O-06` Leader-Only & Custom/Closed `3/2/1` Pre-Send Guards (`repeat_schedule.py`, `baseline_cycle.py`, `cli.py`):**
    - Add `load_custom_repeat_registry` (`load_yaml_strict`, strict `type(v) is int`, bounds `1..3` in `3-2-1`), extend `resolve_repeat_schedule(..., custom_repeats_by_test_id, registry_version)` while keeping open `0.5` hashes (`489`/`521`/`1075`) 100% intact, and add `HoldoutContaminationReport` / `check_holdout_contamination` rejecting ID/hash/near-duplicate leakage from open `0.5` and blocking `--resume` on multiplicity drift.
    - Add `--o06-leader-only` (`O06PreSendValidationError`, `validate_o06_request_payload`, `validate_o06_pre_send_config`) verifying leader `qwen38-27b` (`stackhand-qwen38-27b:q8`), explicit `--repeat-schedule`, no `--verify-pair`, `temperature > 0` (rejecting booleans), strict `type(seed) is int` (`0 != False`, `11.0 != 11`), all 7 manifest schedule fields, non-empty `repeats_by_test_id`, and recomputed SHA-256 `repeat_schedule_hash` BEFORE the first HTTP POST (both fresh start and `--resume`), while preserving CLI default `"5x"` for non-`O-06` callers.
  - **2. SQLite Plan-vs-Fact Conflict Quarantine & 3 Orthogonal Completeness Axes (`results.py`, `release_gate.py`):**
    - Implement `audit_plan_vs_fact_sqlite` (`PlanVsFactAuditResult`) using in-memory SQLite temp tables (`GROUP BY test_id, variant, repeat HAVING COUNT(*) > 1` BEFORE dict conversion + two-way `EXCEPT` on `(test_id, variant, repeat, test_hash, seed)`) so conflicting duplicates are never silently overwritten — BOTH records are quarantined in `conflicts` and excluded from confirmed counts.
    - Separate three orthogonal statuses (`coverage_status`, `outcome_completeness`, `evidence_completeness` + `completeness_axes`), isolate `extra_observations` and diagnostic/replay-only records from schedule completion, and enforce independent `list_system_variants()` (`40` mandatory variants, rejecting borrowed `run_id`, blocking release on any failed `system`, `extra_5x_cycle_required=False`) in `evaluate_release_canary`.
  - **3. Strict Judge/Rubric Revalidation, Broken-Chain Zero-Judge Guard & Raw Scope Completeness (`results.py`, `baseline_cycle.py`):**
    - Harden `_revalidate_judge_payload` to verify `instruction_hash`, `rubric_hash`, and authoritative pinned rubric criteria (never trusting shrunk nested `expected_criteria`), preserve strict E2E composite precedence (`fail > incomplete > pass` across state vs text), suppress judge dispatch after `_broken_chain_cutoff_turn` on broken chains (`0` fabricated judge calls), and harden `verify_scope_completeness` against stripped raw `event_id`/`seq`, seq gaps, or `extraction_complete=False` (even when `session.closed` is present).
  - **4. Strict v2 Format Scoring (`scoring.py`, `results.py`) & `O-04` Part 1 Alignment:**
    - Extend `score_format_events(..., model_dispatch_validations=None, schema_version=1)` so v2 reads strictly from `model_dispatch_validations.json`/`.jsonl` (auto-loaded in `results.py` when present), strictly preserves `None` without inferring from `tool.finished`/`tool.rejected`/output/neighbor flags, supports `linked_event_id=None`, counts `model_limit` delegate calls from original validation rows, and localizes conflicting fields by `(scope_kind, scope_id, model_call_id)`.
  - **5. Equal-Weight Spread, Absolute §3.1 Signals, Honest GPU/TTFT & Clock Isolation (`results.py`, `scoring.py`):**
    - Add `compute_fixed_sample_repeat_spread` (strictly fixed sample across repeats; `single_repeat` -> `None`), `evaluate_o06_absolute_signals` (`target_met` / `below_target_no_alert` / `absolute_alert` / `unknown` / `diagnostic_no_alert`, `auto_rollback=False`), zero GPU double-counting on `session.closed` + honest lower-bound `total_cost_usd=None` on missing GPU samples + honest per-call TTFT `None`, and strict separation of scenario `ts` from `observed_at_utc` (`payload["original_timing"]["observed_at_utc"]`, `filter_events_by_observed_window`).
  - **6. Full 11-Field R1 Manual Verification Ledger (`baseline_cycle.py`, `release_gate.py`):**
    - Add `build_r1_full_key` / `build_r1_review_key`, keeping `judge_verdict` strictly separated from `human_review`, detecting duplicate review marks (`duplicate_review_keys`) without inflating `unique_verified_count`.
  - **7. `OD-002` `SafeLogRecord` Forward-Compat (`system_suite.py:3984`, `pytests/eval/test_results.py`):**
    - Support Group U `O-01` `system.error.fallback` `reason_code` alongside legacy `cause` (`bool(r.get("reason_code") or r.get("cause"))`) and `O-01` `session_duration_ns`, verified green across `209/209` `pytests/eval`, `260/260` `pytests/inference`, and `68/68` `pytests/observability`.
- **Rationale:** Satisfies all Group E `O-06` (`O-06-T01..T10`) and `O-07` (`O-07-T03,T04,T05,T09`) strict honesty invariants, remains 100% backward-compatible with archived `runs/e17-*`/`e19-a10-*` and frozen `tests/`, and aligns seamlessly with merged Group U/A/H/I/O `OD-002` contracts ahead of Wave `E-F15`.














