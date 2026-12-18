# Group H (Handles, Toolkits & Telegraf) — Decisions Log

## HD-001 · Phase H-P1 Module Structure & Public API (`stackhand/handles/`)
- **Date:** 2026-12-10
- **Phase:** H-P1
- **Context:** Sibling groups A (context assembly A-01, tool dispatch A-02), I (schema binding & token counter), and E (fixture validation & trajectory checks) need a single authoritative Python package for all 36 handles, strict Pydantic models/schemas, semantic validation, wire wrappers, and inspector checklist.
- **Decision:** Organize H-P1 cleanly into four focused modules under `stackhand/handles/` with clean re-exports in `stackhand/handles/__init__.py`:
  - `catalog.py`: single source of truth for all 36 `Handle` specs (14 A + 10 B + 12 `insp.*`, including H12 additions `host.log_errors`, `host.ssh_access`, `web.cert_expiry`), `available(role, tags)`, `get_handle(name)`, `Arguments`, `Window`, `IsoDatetimeStr`, and canonical call examples.
  - `results.py`: `Observation`, `HandleError`, `HandleResult`, `InfraSubcode`, `no_data`, `infra_error`, `invalid_param`, and `Observation.bounded(count_tokens, limit=2000)` supporting both ranked/tabular rows and excerpt objects (`source`, `window`, `lines`, optional `site`).
  - `validation.py`: post-admission semantic argument validation implementing all 9 exact dictionary rows and per-handle check order from `docs/canon/design/handle-argument-errors.md`.
  - `checklist.py`: H03 inspector checklist linking verifiable claims, tags (`host`, `web`, `docker`, `unsupported:*`), `insp.*` handles, and admissible facts/limitations for `submit`, plus order-independent trajectory evaluation for E.
- **Rationale:** Matches canon boundaries cleanly, eliminates prototype-only test files (`tests/handles/inspection_checklist.py` in old patch), and keeps H04 SSH transport cleanly deferred to H-P2.

## HD-002 · ISO-8601 Aware Datetime Input Type Preserving Original Offsets
- **Date:** 2026-12-10
- **Phase:** H-P1
- **Context:** `docs/canon/contracts/handles.md`, `docs/canon/design/handle-implementations.md`, and `docs/canon/design/handle-argument-errors.md` require:
  1. Strict rejection of Unix timestamps (numbers and digit strings), naive dates/datetimes, non-existent calendar dates, and non-string types at schema validation level.
  2. JSON Schema emitting `{"type": "string", "format": "date-time"}` (compatible with A's `validation-feedback.md`).
  3. Identical strict validation whether A calls `model_validate(dict_from_json)` or `model_validate_json(raw_json)`.
  4. Reversed-window error `example` MUST preserve exact original strings & offsets (`Z` stays `Z`, `+03:00` stays `+03:00`).
  5. `Window` schema validation MUST NOT reject `start >= end`, because order comparison belongs to post-admission semantic validation (`handle-argument-errors.md#как-выбирается-результат`).
- **Decision:** Represent input ISO-8601 datetimes as validated `StrictStr` (`IsoDatetimeStr`) with `json_schema_extra={"format": "date-time"}` and an `AfterValidator` enforcing strict ISO-8601 date-time syntax with mandatory timezone (`Z`/`z` or `±HH:MM`) and valid calendar date/time, plus helper methods on `Window` (`start_dt`, `end_dt`, `start_utc`, `end_utc`, `from_datetimes`).
- **Rationale:** Avoids Pydantic v2 `strict=True` Python-mode vs JSON-mode `AwareDatetime` divergence, prevents `isoformat()` from rewriting `Z` to `+00:00`, guarantees Unix timestamps (`1700000000` / `"1700000000"`) fail schema validation, and keeps `start >= end` strictly in the post-admission semantic layer as mandated by `tool-dispatch.md` & `handle-argument-errors.md`.

## HD-003 · Excerpt-Aware Bounded Truncation (~2000 Token Budget)
- **Date:** 2026-12-10
- **Phase:** H-P1
- **Context:** The prototype `Observation.bounded()` in `stackhand-H01-H04.patch` sliced `self.data[:size]`, which on a single-source log excerpt (`data=[{"source": ..., "window": ..., "lines": [...]}]`) would drop the entire source entry (`data=[]`), violating `H-P1-T08` and `docs/canon/contracts/handles.md` (requiring whole lines, preserved `source` and `window` inside `data`, preserved `observed_at` and `warnings`, and `truncated=true`).
- **Decision:** `Observation.bounded(count_tokens, limit=2000)` handles both:
  1. Excerpt payloads (items with `"source"`, `"window"`, `"lines"` list of strings): preserves each source wrapper (`source`, `window`, optional `site`) and trims whole strings from `lines` (keeping whole lines in original chronological order, never slicing mid-line) until the complete serialized `wire()` payload fits within `limit`, setting `truncated=True`.
  2. Tabular/ranked payloads: binary-searches the maximum prefix of whole `data` items fitting within `limit`, preserving `period`/`observed_at`, `warnings`, and setting `truncated=True`.
- **Rationale:** Guarantees engineers and models never lose source/window attribution or get broken half-lines under budget pressure, and never confuse truncated output (`truncated=True`) with measured zero (`truncated=False`).

## HD-004 · Explicit Non-Recursive `wire()` Field Exclusion & Pure Russian Emitted JSON Schemas
- **Date:** 2026-12-10
- **Phase:** H-P1
- **Context:** During H-P1 implementation & Senior review:
  1. Using Pydantic `model_dump_json(exclude_none=True)` recursively strips `None` values inside nested `Observation.data` dicts (corrupting valid payload fields such as `{"http_status": null}` or `{"forecast_days": null}`).
  2. English Python class docstrings on `Arguments`/`Window` leaked into Pydantic's emitted JSON Schema `"description"` fields (which are passed verbatim to the Russian-speaking LLM!).
- **Decision:**
  1. `Observation.wire()` uses explicit top-level `exclude={"period"} if self.period is None else {"observed_at"}`, and `HandleError.wire()` uses `exclude={"subcode"} if self.subcode is None else None`, guaranteeing nested `null` values inside `data` survive intact while unused top-level fields remain omitted.
  2. All model/nested schema descriptions emitted by `Handle.tool_schema()` (`Arguments`, `Window`, and all 36 parameter models) are strictly Russian (enforced by an automated test in `pytests/handles/test_catalog.py`).
- **Rationale:** Preserves exact wire semantics for downstream consumers (`web.now_probe`, `host.volumes_usage`, Group A/E replay) and keeps the LLM tool schema context cleanly localized in Russian per `docs/canon/prompts/handle-descriptions.md`.

## HD-005 · Phase H-P2 Architecture: AsyncSSH Transport, Read-Only Operations & Execution Registry
- **Date:** 2026-12-10
- **Phase:** H-P2
- **Context:** Phase H-P2 delivers H04 (SSH/SFTP transport + form preflight + `before_delegate`), H10 (all 12 `insp.*`), and H09 + type B part of H11/H12 (all 10 type B handles including `host.ssh_access` and `web.cert_expiry`), while preserving clean extensibility for H-P5 (14 type A handles) and H-P6 (installer/uninstall).
- **Decision:** Structure H-P2 cleanly across four new modules under `stackhand/handles/`:
  - `ssh.py`: `Connection` (`repr=False` on `private_key`, mandatory `known_hosts`), `InstallPolicy`, `CommandResult`, `PathStat`, `TransportFailure`, `HostReader` (AsyncSSH with 2-attempt 5s connect retry, no retry after mid-session `infra`, `before_delegate`, profile-aware `preflight` + post-inspection `recheck_install_rights` verifying passwordless root execution without trusting cached credentials or list-only sudo, fixed read-only SFTP/argv operations with zero remote writes and zero shell injection).
  - `inspection.py`: All 12 read-only `insp.*` handle implementations returning `Observation(observed_at=...)` or `HandleError`.
  - `oneshot.py`: All 10 type B handle implementations (`host.now_resources` with two `/proc/stat` snapshots, `host.now_inventory`, `host.path_size`, `host.log_excerpt`, `web.now_probe`, `web.access_excerpt`, `docker.now_containers`, `docker.log_excerpt`, `host.ssh_access`, `web.cert_expiry` via `cryptography.x509` leaf cert parsing).
  - `executor.py`: `HostRuntimeContext` (backend-supplied target sites/logs/certs/backup paths outside model args), `HandleExecutor` & `execute_handle` registry binding all 22 implemented H-P2 handles (extensible in H-P5 for 14 type A handles) to the single `CATALOG`, enforcing per-handle timeout (default 30s, overridable), post-admission semantic validation, `Observation.bounded(count_tokens, limit=2000)`, `TransportFailure` → `HandleError(code="infra")`, and unfiltered propagation of unexpected Python exceptions as system errors.
- **Rationale:** Separates transport, inspection reads, one-shot working reads, and catalog-bound execution cleanly for Group U (`preflight`), Group A (`before_delegate` + `execute_handle`), and future phases H-P3..H-P7 without exposing any arbitrary command execution primitive.

## HD-006 · Phase H-P3 Two-Stage Live Probe Design (H05 on `clean-probe`)
- **Date:** 2026-12-10
- **Phase:** H-P3
- **Context:** Phase H-P3 (H05) must measure real InfluxData Telegraf installation, first-record arrival for all mandatory periodic + silent event inputs across all 4 profiles (`host`, `host-web`, `host-docker`, `host-web-docker`), clean rollback, and partial-failure rollback on `clean-probe` (`164.92.107.75`), while strictly respecting `evalbot`'s 12-command `NOPASSWD` sudoers, Root's approval gate for root-owned deployment, and E-F01's pre-restore `cleanup-diff.json` audit contract.
- **Decision:**
  1. Execute H-P3 in two gated stages under one phase coder:
     - **Stage A (Local, zero remote touches):** Implement `stackhand/handles/probe.py` (12 verbatim argv definitions, pre-launch file boundary capture, first-record & distinct-site/input JSONL verifier, monotonic timing runner, cleanup/identity audit integration with `stackhand.eval.probe_host`, timeout recommendation calculator) + `stackhand/handles/h05_probe_script.py` (self-contained root-owned `/usr/local/libexec/stackhand-h05-probe` script installing pinned official InfluxData Telegraf, writing profile Telegraf configs + minimal fixed `execd` coverage-open collectors, recording pre-existing package/user/group/file state before mutating, supporting `eval-seed`-injected fault markers outside `evalbot` argv for `H-P3-T06`, and reversing strictly own changes including probe-created `telegraf` user/group on `rollback`) + comprehensive local unit tests covering `H-P3-T01`..`T08` (`pytests/handles/test_h05_probe.py`).
     - **Gate:** Escalate to Root Agent for approval of the root-owned `/usr/local/libexec/stackhand-h05-probe` deployment and artifact output directory (`runs/h05-clean-probe/`).
     - **Stage B (Live on `clean-probe`, `164.92.107.75`):** After Root approval, deploy probe via `eval-seed`, seed per-profile prerequisite services (`nginx` with 2 distinct sites/access logs; `docker` Engine) for `host-web`/`host-docker`/`host-web-docker`, capture each profile's fresh `before.json`, run repeated live timed trials (`H-P3-T02`, `T05`, `T06`, `T07` — always recording `cleanup-diff.json` BEFORE any restore, and restoring `clean-probe` to clean baseline at the end!), and produce the measured H05 timeout proposal for Root's §11 decision (RD-003).
- **Rationale:** Ensures zero untested mutations on the shared `clean-probe` VM, preserves exact `evalbot` 12-command sudoers compliance (no wildcards or extra flags), prevents `telegraf` deb `useradd` residue in `cleanup-diff.json`, and gives Root full auditability before root-owned script deployment.

## HD-007 · H05 Empirical §11 Toolkit Install Timeout Recommendation & Live Findings
- **Date:** 2026-12-10
- **Phase:** H-P3
- **Context:** 12 cold-cache live trials (`N=3` × 4 profiles) of official InfluxData `telegraf 1.40.4-1` on `clean-probe` (`164.92.107.75`, Ubuntu 22.04.5 LTS, 2 vCPU, 3.82 GiB RAM) measured end-to-end readiness (install start → last mandatory first record on disk incl. 2nd `cpu` sample & `coverage/open`) of `26.00–28.88 s` (`host` max `28.09 s`, `host-web` max `27.95 s`, `host-docker` max `28.88 s`, `host-web-docker` max `26.84 s`), with clean rollback taking `11.78–17.53 s` (`12/12` `0`-diff `cleanup-diff.json`). However, the initial pre-CDN-warm diagnostic run spent `30.21 s` on `install_packages` alone (×2.3 network jitter vs `12.42–13.61 s` steady cold-cache).
- **Decision / Proposal to Root (§11 / RD-003):** Recommend locking the production toolkit installation timeout to **`90 s` (or conservative `120 s`)** — strictly separate from the `30 s` regular handle timeout, covering ~3×–4× the measured `28.88 s` cold-cache maximum and absorbing cold-mirror apt download jitter, 2nd CPU sample wait (`5 s`), and flush latency on slower client networks without false `unknown` timeouts. Also recommend a separate rollback/uninstall timeout of **`60 s`** (covering ~3.4× the `17.53 s` measured maximum).
- **Engineering lessons carried directly into H-P4 / H-P6:**
  1. Keep single-session pipelined SFTP first-record polling (`asyncio.gather` over unconfirmed sources) to cut WAN check latency from ~30s to ~2s.
  2. Always use non-blocking `select.select` + immediate child `terminate()` in `execd` `journalctl` collectors so `systemctl stop telegraf` never stalls 10s waiting for `SIGKILL`.
  3. Always pass direct script paths in Telegraf 1.40 `inputs.exec` (avoiding `DeprecationWarning`) and always scope `systemctl reset-failed telegraf.service` strictly to our own unit.
  4. Keep lazy import of `stackhand.eval.probe_host` inside `probe.py` to avoid `handles -> eval -> agents -> handles` import cycles.

## HD-008 · Ollama `v0.40.21` `$ref` Inlining in `Handle.tool_schema()` & Phase H-P4 17-`src` Telegraf Profiles
- **Date:** 2026-12-10
- **Phase:** H-P4
- **Context:**
  1. Live L40 Ollama `v0.40.21` verification in Group I (`I-5`) proved `qwen3.5` XML tool parsing reads `ToolProperty.Type` (and iterates `prop.AnyOf`) without dereferencing JSON Schema `$ref`, causing Pydantic's `"$ref": "#/$defs/Window"` to yield stringified JSON on all 17+ windowed handles (including `host.log_errors.window`).
  2. Root locked `RD-005` (`install_timeout_s = 120.0`, `rollback_timeout_s = 60.0`, `uninstall_timeout_s = 60.0`), unblocking H-P4 (H07) for all 17 canonical Telegraf `src` sources (`13 host + 2 web + 2 docker`), production manifests, `coverage/open`/`advance`/`gap` event readers, and rotation/volume verification.
- **Decision:**
  1. Recursively inline all `#/$defs/...` `$ref` nodes (including inside `anyOf` branches) and strip top-level `$defs` inside `Handle.tool_schema()` (`stackhand/handles/catalog.py`), preserving Russian field descriptions, `additionalProperties: false`, `required`, and `anyOf` (100% compatible with Group A's strict dispatcher and Ollama `v0.40.21`!).
  2. Structure H-P4 cleanly into three reusable modules under `stackhand/handles/` (directly feeding H-P5 history readers and H-P6 installer/uninstaller):
     - `profiles.py`: `TOOLKIT_VERSION = "1"`, `PINNED_TELEGRAF_VERSION = "1.40.4-1"`, `RD-005` timeout constants (`120.0` / `60.0` / `60.0`), all 17 canonical `src` specs (`HOST` 13 + `WEB` 2 + `DOCKER` 2), `HostObservationEnvironment`, `ToolkitManifest`, `SourceManifestEntry`, `ExcludedSource`, `build_toolkit_manifest(...)`, `render_telegraf_config(manifest)`.
     - `collectors.py`: production stdlib Python 3.10+ `exec`/`execd` collector renderers (`stackhand-dirs.py`, `stackhand-jobs.py`, `stackhand-backup-files.py`, `stackhand-journal-execd.py`, `stackhand-web-errors-execd.py`, `stackhand-docker-events-execd.py`) with real cursor/inode/offset continuity, `coverage/open`/`advance`/`gap`, non-blocking `SIGTERM` shutdown, and strict separation of empty readable backup dir vs unreadable backup dir.
     - `observations.py`: `ParsedObservation`, `CoverageSegment`, `CoverageGap`, `CoverageEvaluation`, `VolumeProjection`, `parse_observation_line`, `evaluate_event_coverage`, `evaluate_periodic_coverage`, `verify_manifest_readiness`, `project_monthly_volume`.
- **Rationale:** Fixes live L40 Ollama tool-calling interoperability across the entire product immediately (live-verified on L40 `stackhand-qwen38-27b:q8` in `main@6cc32b9`: 9/9 tool calls accepted including required `host.load_peaks.window` and optional `anyOf` `host.log_errors.window`, 0-char render diff, and -764 tokens saved per local-agent turn!), establishes one single source of truth for all 17 `src` schemas/manifests/collectors/coverage rules shared by H-P4, H-P5, H-P6, and Group E, and keeps all edits strictly within `stackhand/handles/` and `pytests/handles/`.

## HD-009 · Telegraf `1.40.4-1` Live Profile Findings & Dual-Format Compatibility with `history_gen.py`
- **Date:** 2026-12-10
- **Phase:** H-P4
- **Context:** Live verification of all 4 profile compositions (`host`, `host+web`, `host+docker`, `host+web+docker`) on `clean-probe` (`164.92.107.75`) with official `telegraf 1.40.4-1` and cross-checking against merged `stackhand/eval/history_gen.py` revealed three critical production facts:
  1. Telegraf `1.39+/1.40.4-1` deprecates flat `commands = ["/path"]` in `[[inputs.exec]]` and requires nested `commands = [["/path"]]` (verified live: `0` warnings).
  2. Telegraf `1.40.4-1` `outputs.file` rotation names archived files `<src>.<YYYY-MM-DD>-<unix>.jsonl` (inserting timestamp BEFORE `.jsonl`, e.g., `rot_test.2026-12-10-1796876736.jsonl`), NOT `<src>.jsonl.1`.
  3. Live H07 collectors emit `jobs` and `backup_files` with `tags.kind="snapshot"` and batched `jobs_json`/`files_json`, whereas Group E's `history_gen.py` currently emits row-per-item `jobs`/`backup_files` with `kind in {"metric", "event"}`.
- **Decision:**
  1. Standardized `is_archive_filename_for_src(filename, src)` in `profiles.py` (accepting both Telegraf 1.40 `<src>.<ts>.jsonl` AND `<src>.jsonl.*` archival formats) and wired it into `probe.py` (and upcoming H-P5/H-P6).
  2. Kept `collectors.py` aligned with `history_gen.py` field aliases (`tags.path` + `dir` in `dirs`, `fields.service` + `unit` in `log_errors`, `fields.result`/`remote_ip` in `auth`, `fields.started_at` in `job_runs`), and in **H-P5** (`host.sched_jobs`, `host.backup_files`) the history reader will accept **both** live batched `kind="snapshot"` records AND `history_gen.py` row-per-item records so the exact same Python code reads both live Telegraf logs and Group E synthetic histories seamlessly!
  3. Documented steady-state disk footprint (`~85–107 MiB` on disk with `7`/`31` archive caps; `~40–60 MiB/month` across 15 non-`procstat` sources + `~21 MiB` 7-day retained `procstat` on ~45 processes) in `journals/H/h07-profiles-report.md`.
- **Rationale:** Prevents silent archive misses in H-P5/H-P6, guarantees zero Telegraf deprecation warnings on Ubuntu 22.04, and ensures 100% single-code-path compatibility across live Telegraf output and Group E's synthetic history corpus.

## HD-010 · Phase H-P5 Architecture: Unified Type-A History Engine & Full 36-Handle Executor
- **Date:** 2026-12-10
- **Phase:** H-P5
- **Context:** Phase H-P5 completes H08 and all 24 working handles (H11 + H12), making all 36 catalog handles executable through `HandleExecutor` over `HostReader` while reading both live `Telegraf 1.40.4-1` rotated JSONL files (`<src>.<YYYY-MM-DD>-<unix>.jsonl`) and Group E `stackhand.eval.history_gen` synthetic histories through the exact same reader code.
- **Decision:**
  1. Add `stackhand/handles/history.py` containing:
     - Shared SFTP rotated-file reader (`load_source_observations`) discovering `<src>.jsonl` + up to `7`/`31` archives via `is_archive_filename_for_src`, enforcing installation boundaries (`HostRuntimeContext.log_dir` / `installation_id` / `install_started_at` / pre-install file boundaries), deduplicating rotated `source_pos`/`cursor`, distinguishing `infra/source-missing`, `infra/permission-denied`, partial malformed/unsupported-version warnings, `no-data-for-period` (with earliest known record), and full-coverage measured zero.
     - All **14 Type-A history handle implementations** (`host.load_peaks`, `host.load_profile`, `host.volumes_usage`, `host.dir_sizes`, `host.process_top`, `host.service_events`, `host.auth_events`, `host.sched_jobs`, `host.backup_files`, `host.log_errors`, `web.errors`, `web.probes`, `docker.container_events`, `docker.container_resources`) faithfully implementing every formula and edge case from `docs/canon/design/handle-implementations.md`, `docs/canon/contracts/handles.md`, and `docs/canon/design/handle-argument-errors.md` (including dual-format batched `snapshot` + row-per-item support for `jobs` & `backup_files` per HD-009).
  2. Extend `HostRuntimeContext` (`_context.py`) with optional history fields (`log_dir="/var/log/stackhand"`, `installation_id`, `install_started_at`, `observed_units`, `source_expected_steps`) without breaking any existing H-P2 callers!
  3. Register all 14 Type-A handles in `IMPLEMENTED_HANDLES` (`executor.py`) so `HandleExecutor` executes ALL **36/36** canonical handles (`14 A + 10 B + 12 insp.*`), and verify bounded truncation directly against Group I's real `load_text_token_counter` (`qwen38-27b` & `qwen36-35b-a3b`)!
- **Rationale:** Completes the full read-only handle surface for Groups A (`A-04`/`A-07`), E (`E-F05`), and H (`H-P6`/`H-P7`) with zero breaking changes to H-P2 callers and verified real-tokenizer bounding.

## HD-011 · Phase H-P6 Architecture: System Toolkit Installer, Receipts, Reconciliation & Uninstaller (`H13`–`H14`)
- **Date:** 2026-12-10
- **Phase:** H-P6
- **Context:** Phase H-P6 delivers production Linux installation, reverse rollback, first-record receipt verification, post-crash/disconnect reconciliation & post-commit-failure compensation (`H13`), plus clean/unreachable/partial uninstall and re-add history boundary isolation (`H14`), plugging directly into Group U's `InstallCommitCoordinator` (`U-P5`), `ServerDeletionService` (`U-P6`), and Group A's `add_graph` (`A-06`).
- **Decision:** Implement two focused modules under `stackhand/handles/`:
  1. `installer_script.py`: self-contained stdlib Python 3.10+ host lifecycle helper (`/usr/local/libexec/stackhand-toolkit`, `root:root 0755`, or JSON-manifest stdin protocol over sudo/root SSH) tracking strict ownership `(operation_id, server_id, manifest_version, tags, applied_steps, preexisting, pre_install_boundaries, state, failure_step)` in `/var/lib/stackhand/instance.json`, stopping any owned prior instance before capturing post-stop file boundaries on re-add, refusing mutations when another active/unknown operation owns the host, reversing strictly own steps idempotently while preserving pre-existing packages/users/logs, and keeping old-instance delayed cleanup/compensation strictly harmless to a re-added instance.
  2. `lifecycle.py`:
     - `SystemToolkitInstaller` conforming directly to `stackhand.app.graph_adapter.ToolkitInstaller` and `stackhand.app.install.ReconcilableToolkitInstaller` (`install`, `reconcile_install`, `compensate_install`) with `RD-005` timeouts (`120.0 s` install / `60.0 s` rollback), pre-mutation `recheck_install_rights` (returning `failed_clean` on revoked rights with zero host changes), single-execution guard per `(operation_id, server_id)`, pipelined SFTP `verify_manifest_readiness` enforcing `profile/src/kind/v` + `site`/`target`/`input` + `new_write=True` + empty `residual`, and strict `unknown` return on timeout/disconnect without auto-reinstall or auto-cleanup.
     - `SystemServerRemover` conforming directly to `stackhand.app.graph_adapter.ServerRemover` (`remove(..., tags=...) -> ServerRemovalResult`) with `RD-005` `60.0 s` uninstall timeout, returning explicit `host_reachable`, `cleanup_outcome` (`clean` / `partial` / `unreachable`), `residual`, and Russian `warning`, using the installed manifest version's uninstall steps and never affecting a re-added `server_id`.
- **Rationale:** Zero adapter glue with `U-P5`/`U-P6`/`A-06`, enforces every ownership/boundary/receipt safety invariant from `docs/canon/contracts/toolkit-lifecycle.md`, and reuses `profiles.py`, `collectors.py`, `observations.py`, `ssh.py`, and `history.py` as one coherent production pipeline.

## HD-012 · SFTP-Only Rotated-File Boundary Fix (`probe.py`) & Exact `stackhand.app` Protocol Alignment
- **Date:** 2026-12-10
- **Phase:** H-P6
- **Context:** During live `H-P6-T11` re-add verification on `clean-probe` (`164.92.107.75`) and direct integration against `U-P5`/`U-P6` (`stackhand/app/{schemas,graph_adapter,install,removal}.py`), two concrete details were resolved:
  1. `stackhand/app/schemas.py` defines exact wire literals `ServerCleanupOutcome = Literal["cleaned", "partial", "host_unreachable", "failed"]` and `CompensationOutcome = Literal["cleaned", "partial", "unknown"]`, and `stackhand/app/install.py` + `stackhand/agents/add_graph.py` validate `isinstance(..., InstallReceipt / CompensationReceipt / ServerRemovalResult)`.
  2. In `probe.py::extract_new_bytes_beyond_boundary`, when reading via SFTP-only (`cur_ino is None`), matching solely by `pre.path == current.boundary.path` could misclassify a brand-new rotated file at byte 0 as a continuation of the pre-rotation file even when `pre.content_sha256` proved they were different files.
- **Decision:**
  1. `SystemToolkitInstaller` and `SystemServerRemover` construct and return exact `InstallReceipt`, `CompensationReceipt`, and `ServerRemovalResult` instances (via lazy factory imports preventing circular imports) with exact `cleaned`/`partial`/`host_unreachable`/`failed` & `cleaned`/`partial`/`unknown` literals, achieving zero-adapter `isinstance` compatibility with `U-P5`, `U-P6`, and `A-06`.
  2. Tightened `extract_new_bytes_beyond_boundary` line 528 to `if pre.path == current.boundary.path and pre.content_sha256 is None:`, ensuring SFTP-only history readers (`H-P5`) accurately read byte 0 of fresh post-rotation files while still excluding pre-boundary archives by `(dev, inode)` and `content_sha256`.
- **Rationale:** Verified live on `clean-probe` (`live-srv-1` → `live-srv-2` re-add with seeded 99% CPU archive + `OLD_SRV1_LIVE_SENTINEL` strictly excluded while fresh `live-srv-2` metrics & errors surfaced cleanly via `H-P5` `HandleExecutor` over `evalbot` SFTP).

## HD-013 · Hybrid Pipelined + Chunked SFTP Reads for Linux `procfs`/`sysfs` (`st_size == 0`) & WAN Inspection Parallelization (`ssh.py`, `inspection.py`)
- **Date:** 2026-12-10
- **Phase:** H-P7
- **Context:**
  1. Root's live CP2 Playwright + Ubuntu 22.04 `web-01` + L40 Qwen3.8-27B run discovered that `asyncssh`'s unargumented `await remote_file.read()` inspects `fstat().st_size` to schedule parallel reads and immediately returns `b""` on Linux `procfs`/`sysfs` virtual files (`/proc/stat`, `/proc/meminfo`, `/proc/cpuinfo`, `/proc/mounts`, `/sys/*`) whose `st_size == 0`, breaking `host.now_resources` and `insp.hardware` on real Linux hosts.
  2. Live WAN acceptance on `clean-probe` also exposed sequential SFTP/SSH RTT accumulation inside `collect_scheduler_jobs`, `insp_backup_jobs`, and `insp_account_rights`, risking the 30 s per-handle timeout on higher-latency client links.
- **Decision:**
  1. Audited every SFTP read in `stackhand/handles/` (all flow through `HostSession.read_file`) and rewrote `HostSession.read_file` with a hybrid strategy:
     - When `max_bytes is not None`: pass explicit `size=max_bytes` to `remote_file.read(max_bytes)` (`block_size=32768, max_requests=64`; `asyncssh` reassembles across `block_size` boundaries up to `min(EOF, max_bytes)` even when `st_size == 0`, avoiding an extra `fstat` RTT).
     - When `max_bytes is None`: inspect `remote_file.stat().size`; when `size > 0`, perform fast pipelined `remote_file.read(fstat_size)` (`block_size=32768, max_requests=64`); when `size == 0`, `size is None`, or `SFTPError`, run an explicit 64 KiB (`65536` B) chunked EOF loop until `not chunk`.
  2. Added `asyncio.Lock` to `HostSession._ensure_sftp` and negotiated `compression_algs=("zlib@openssh.com", "zlib", "none")` in `asyncssh.connect`.
  3. Parallelized independent read-only SFTP/SSH calls in `collect_scheduler_jobs`, `insp_backup_jobs`, and `insp_account_rights` (`stackhand/handles/inspection.py`).
  4. Added virtual `st_size == 0` SFTP simulation (`zero_size_stat_paths`) in `pytests/handles/_ssh_fixture.py` + regression test `test_procfs_zero_st_size_chunked_sftp_read_and_handles` (`pytests/handles/test_ssh.py`), and verified live on `clean-probe` (`host.now_resources`: `cpu_pct=1.26%`, `mem_pct=15.74%`, `mem_total_bytes=4101832704`; `insp.hardware`: `cpu_cores=2`, `mem_total_bytes=4101832704`; `/proc/kallsyms` > 1 MiB `seq_file` with `max_bytes=100_000` returning exact `100,000` clean bytes).
- **Rationale:** Guarantees 100% accurate `/proc` and `/sys` reads on real Linux hosts while preserving fast pipelined WAN SFTP throughput for multi-megabyte JSONL history archives and keeping all 12 `insp.*` handles comfortably inside the 30 s handle timeout.

## HD-014 · `H15` Acceptance Ledger & Formal Promotion of H12 Additions (`host.log_errors`, `host.ssh_access`, `web.cert_expiry`)
- **Date:** 2026-12-10
- **Phase:** H-P7
- **Context:** Phase `H-P7` (`H15`) closes Group H by verifying all 36 handles against real `Telegraf 1.40.4-1` / real Ubuntu 22.04 data, formally promoting the 3 H12 additions (`host.log_errors`, `host.ssh_access`, `web.cert_expiry`) from draft/fixture status to verified production status, and clarifying `host.ssh_access` behavior when cloud-init restricts `/etc/ssh/sshd_config.d/50-cloud-init.conf` to `0600 root:root` (flagged jointly with Senior E during live DigitalOcean Ubuntu 22.04 runs).
- **Decision:**
  1. Introduce `stackhand/handles/acceptance.py` (`H15AcceptanceLedger`, `HandleVerificationEntry`, `H12PromotionRecord`, `toolkit_owned_file_inventory`, `assert_no_ledger_secrets`) backed by sanitized live artifact `pytests/handles/fixtures/h15_acceptance_ledger.json` and 14 offline contract tests in `pytests/handles/test_acceptance_h15.py`.
  2. Require all 5 independent gates (`full`, `empty`, `partial_or_boundary`, `error`, `live`) to pass before `H12PromotionRecord.promoted=True` is accepted; all three H12 handles (`host.log_errors`, `host.ssh_access`, `web.cert_expiry`) met 5/5 gates and are formally promoted to verified production status.
  3. Confirm that `host.ssh_access` returning `HandleError(code="infra", subcode="permission-denied")` when `/etc/ssh/sshd_config.d/50-cloud-init.conf` is `0600 root:root` under non-root `evalbot` is exact canonical behavior (`docs/canon/contracts/handles.md` L155, `docs/canon/design/handle-argument-errors.md` L76): silently skipping an unreadable `Include` file would risk falsifying SSH access policy. Verified both branches live on `clean-probe` (`0600` → `infra/permission-denied`; `0644` → `h15anna` `permitted`, `h15igor` excluded; restored to `0600`).
- **Rationale:** Gives Group E, Group A, Group U, and CP3/CP4 a machine-validated, secret-free 36-handle acceptance ledger and canonical toolkit file inventory (`33` paths excluding `PROTECTED_PATHS`) with zero hidden substitutions.

## HD-015 · Axis C Schema Token Diet & 4 `E17`-Grounded Handle Description Guards (`catalog.py`)
- **Date:** 2026-12-10
- **Phase:** H-P8
- **Context:** Live `E17` evaluation and failure root-cause analysis showed all 36 handles are functionally sufficient, but `_inline_local_refs` repeated verbose ~80-word `Window` / `Window.start` / `Window.end` and shared parameter descriptions across ~15 windowed `local` handles (`9,384` compact JSON tokens / `10,670` rendered prompt tokens per turn on `qwen38-27b` & `qwen36-35b-a3b`), diluting model attention, while 4 specific `E17` misinterpretations (`web.cert_expiry.site=""`, `host.volumes_usage.last_snapshot` vs `period.end`, `host.sched_jobs` `exit_code`/duration scope, and `web.errors.top_url` share) could be guarded directly in tool descriptions.
- **Decision:** Apply the Schema Token Diet and 4 Russian `E17` clarifications **by default** in `stackhand/handles/catalog.py` (0 external test regressions across `pytests/inference`, `pytests/agents`, `pytests/app`, `pytests/eval`, `pytests/integration`):
  1. Compress `Window.start`/`Window.end` to crisp 1-line Russian constraints (`48` chars each) and tighten `_WINDOW_24H_DESC`, `_WINDOW_7D_DESC`, `_WINDOW_EXCERPT_DESC`, `_FILTER_DESC`, `_MAX_LINES_DESC`, and parameter/function prose while preserving 100% structural JSON Schema parity (`0` diffs across all 36 handles when `description` is stripped), pure Russian descriptions, zero `$ref`/`$defs`, and `docs/canon/prompts/handle-descriptions.md` line 74 (each `window` description states its default period).
  2. Add the 4 targeted Russian guards on `web.cert_expiry.site`, `host.volumes_usage`, `host.sched_jobs`, and `web.errors`.
  3. Lock in the savings with `test_schema_token_diet_and_concise_window_descriptions` (`<= 5,500` tokens across 24 `local` schemas under both GGUF tokenizers; actual **`5,039` tokens**, saving **`-4,345` tok / `-46.3%`** compact JSON and **`-4,327` tok / `-40.6%`** per rendered turn!).
- **Rationale:** Cuts ~4.3K tokens of redundant tool-schema noise from EVERY `local`-agent turn without changing any contract or schema structure, directly boosting 27B/35B-A3B attention budget and latency while preventing 4 concrete `E17` failure modes.

## HD-016 · `web.cert_expiry` Read-Only Nginx/Apache Auto-Discovery Fallback (`oneshot.py`, `executor.py`)
- **Date:** 2026-12-10
- **Phase:** H-P8
- **Context:** Live browser user simulation `U3` on `web-01` (`python -m stackhand.app`) caught that `web.cert_expiry` returned empty `data=[]` on a live HTTPS Nginx server (`example-trade.ru`) because `ctx.https_sites` in `production.py` is empty (especially across app restarts) and `web_cert_expiry` only inspected `ctx.https_sites`.
- **Decision:**
  1. Keep behavior and pre-SSH `site=` validation 100% unchanged whenever `ctx.https_sites` is non-empty.
  2. When `ctx.https_sites` is empty, pass `configured_https_sites=None` in `HandleExecutor.execute` so `web_cert_expiry` runs `_discover_https_sites(session)` inside the **same** read-only SSH/SFTP session, reusing `stackhand/handles/inspection.py::collect_web_configs` (plus `_parse_nginx_config` fallback for `/etc/nginx/nginx.conf`) to extract `ssl_certificate` / `SSLCertificateFile` and `server_name` / `ServerName` / `ServerAlias` with clean deduplication and alias resolution.
  3. If 0 HTTPS sites exist on the host, still return `Observation(data=[])`; if `site=` does not match any discovered site/alias, return canonical `HandleError(code="invalid-param")` citing a real discovered site in `example` (when available).
- **Rationale:** Makes `web.cert_expiry` work out-of-the-box on any real SMB Nginx/Apache server even without persisted `https_sites` metadata, with zero shell execution, zero writes, and zero regressions on fixture/eval suites.

## HD-017 · Phase H-P9 Audit-Driven Refactoring: Single Source of Toolkit Paths, Public `build_manifest_for_intent`, Collector FD Safety & Typing Cleanliness
- **Date:** 2026-12-10
- **Phase:** H-P9
- **Context:** An independent audit of `stackhand/handles/` identified four concrete maintainability/correctness issues: (1) path-constant drift between `profiles.py` (`toolkit-manifest.json`, `stackhand-v1.conf`) and canonical `installer_script.py` (`manifest.json`, `stackhand.conf`); (2) Group A reaching into private `_manifest_builder`/`_build_manifest_for_intent` on `SystemToolkitInstaller`; (3) two unclosed `open(path, ...).read()` calls and 6× duplicated Influx escaping in `collectors.py`; and (4) minor duplication/typing clutter across `inspection.py`, `h05_probe_script.py`, `history.py`, and `test_lifecycle.py`.
- **Decision:**
  1. Keep `installer_script.py` 100% untouched & standalone pure-stdlib (verified via `PYTHONPATH="" python -S -I` AST + execution) and make `profiles.py` import and alias all 9 canonical `TOOLKIT_*` constants as `DEFAULT_*` (and `h05_probe_script.py` import the 5 `INFLUXDATA_*` constants, substituted as `repr(...)` literals when rendering the standalone remote script).
  2. Expose public `SystemToolkitInstaller.build_manifest_for_intent(self, intent: InstallIntent) -> ToolkitManifest` in `lifecycle.py` for Group A (`add_graph.py`).
  3. Fix both FD leaks in `collectors.py` with `with open(...) as fh:` and extract `_INFLUX_ESCAPE_SNIPPET`.
  4. Extract `_scan_web_config_dirs` (`inspection.py`), remove dead `WebSiteSpec`/`Literal` (`h05_probe_script.py`), eliminate 2 `PLW2901` shadows + all 7 `# type: ignore` annotations (`history.py`), and extract `LifecycleFixtureHost` to `pytests/handles/_lifecycle_fixture.py` with 4-name backwards-compatible re-exports in `test_lifecycle.py`. Do NOT split monoliths `history.py` or `installer_script.py`.
- **Rationale:** Eliminates real path drift and collector FD leaks, exposes a clean public cross-group boundary for Group A, keeps `installer_script.py` self-contained for remote Linux hosts, and passes all 926 repo tests (`179/179` handles, `17/17` U15) with zero lint/mypy warnings.

## HD-018 · Phase H-P10 Read-Only Web Discovery Fallbacks (`web.now_probe`, `web.access_excerpt`), `${APACHE_LOG_DIR}` Expansion & `SystemToolkitInstaller.clear_runtime_state()`
- **Date:** 2026-12-10
- **Phase:** H-P10
- **Context:** Group S (`S-P2` Sandbox) and Group U (`U-P10` sandbox runtime reset) require: (1) `web.now_probe` and `web.access_excerpt` to work out-of-the-box on live Nginx/Apache servers (e.g. `web-01` `:80`, `srv-1c` `:8080` with Apache `CustomLog ${APACHE_LOG_DIR}/1c-access.log`) even when `ctx.web_targets` / `ctx.web_access_logs` are empty after a process restart or sandbox reset; (2) a clean public method on `SystemToolkitInstaller` to reset in-memory runtime caches without touching private `_` attributes.
- **Decision:**
  1. In `stackhand/handles/inspection.py`, expand `${APACHE_LOG_DIR}` → `/var/log/apache2` (stripping surrounding quotes) for `CustomLog` / `ErrorLog` before the leading-`/` check so Debian/Ubuntu Apache logs resolve cleanly in both `insp.web_logs` and `web.access_excerpt`.
  2. In `stackhand/handles/oneshot.py`, reuse `_collect_web_configs_with_nginx_fallback(session)` (matching `H-P8`'s `_discover_https_sites` pattern) inside the same read-only SSH/SFTP session:
     - `web_now_probe`: when `ctx.web_targets` is empty, discover active local HTTP targets (`http://127.0.0.1:<http_port>/`, preferring plain HTTP ports over SSL ports to avoid missing `/etc/hosts` DNS & self-signed TLS failures without `-k`, deduplicating by local port, falling back to `https://127.0.0.1:<port>/` only on HTTPS-only hosts, and raising `source-missing` only if 0 sites/ports exist).
     - `web_access_excerpt`: when `ctx.web_access_logs` is empty, discover deduplicated `kind == "access"` logs (including expanded `${APACHE_LOG_DIR}` logs and `/etc/nginx/nginx.conf` global `http { access_log ...; }` fallback), raising `source-missing` only if 0 access logs exist.
     - Both handles preserve 100% existing behavior when `ctx` is populated.
  3. In `stackhand/handles/lifecycle.py`, add `SystemToolkitInstaller.clear_runtime_state(self) -> None` clearing all 5 mutable runtime dicts (`_op_locks`, `_confirmed_receipts`, `_metadata_by_server`, `_metadata_by_op`, `_install_start_counts`).
- **Rationale:** Completes out-of-the-box zero-mock web handle operation across all 3 Type-B web handles (`web.cert_expiry`, `web.now_probe`, `web.access_excerpt`) and exposes a clean public lifecycle reset API for `U-P10` & `S-P2` with zero schema changes and 183/183 passing handle tests.

## HD-019 · Phase H-P11 Bounded Concurrent SFTP Archive Reads in `load_source_observations` (`history.py`)
- **Date:** 2026-12-10
- **Phase:** H-P11
- **Context:** Live `CP-S1` testing on DigitalOcean WAN (`srv-1c` & `web-01`, ~375 ms RTT) showed sequential `session.read_file(entry.path)` across 15 rotated archives (`volumes.jsonl` + `.1..14`) took ~29–32 s and hit the 30 s per-handle timeout, whereas `asyncio.gather` over the same SFTP session read all 14 files in `1.95 s` (11× speedup).
- **Decision:** In `stackhand/handles/history.py::load_source_observations`, read all files in `selected` concurrently using `asyncio.gather` bounded by `asyncio.Semaphore(_MAX_CONCURRENT_SOURCE_READS)` (`8`), capturing per-file `TransportFailure` inside the worker, and then process `zip(selected, read_results, strict=True)` strictly sequentially in original `selected` order so fatal `_is_fatal_transport` re-raises, warnings, `files_read`, `all_obs`, `all_record_files`, and `all_issues` remain 100% deterministically identical.
- **Rationale:** Eliminates WAN multi-archive handle timeouts (~11× speedup) without sacrificing deterministic ordering, error semantics, or SFTP channel fairness (protected by `asyncio.Semaphore(8)` + `HostSession._ensure_sftp`'s `asyncio.Lock`).

## HD-020 · Phase H-P12 RFC 9112 Incremental Chunked HTTP Decoding & Coverage Honesty in Docker Events Collectors (`collectors.py`, `h05_probe_script.py`)
- **Date:** 2026-12-11
- **Phase:** H-P12
- **Context:** External audit Finding #1 confirmed that `render_docker_events_execd_collector` (`collectors.py`) split raw HTTP chunked bytes on `\n` without decoding RFC 9112 framing (silently dropping events split across HTTP chunks while still emitting `coverage/advance`!), and `h05_probe_script.py` used `resp.fp.readline()` bypassing `http.client` chunked decoding.
- **Decision:** Embed a strict pure-stdlib incremental RFC 9112 HTTP/1.1 chunked state-machine decoder (`_ChunkedStreamDecoder` + `_StreamDecodeError`) in BOTH rendered Docker events scripts (`collectors.py` and `h05_probe_script.py`):
  1. Decode chunk sizes (strict hex + optional `;chunk-ext`), exact chunk bodies, `\r\n` terminators, and `0`-size trailers into a dedicated `payload_buf`; decode UTF-8 strictly ONLY on complete `\n`-terminated NDJSON lines.
  2. Defer periodic `coverage/advance` while any partial chunk or incomplete line is buffered.
  3. On ANY framing error, invalid UTF-8, invalid JSON, non-`dict` JSON, or unexpected EOF with incomplete chunk/fragment, log a diagnostic to `sys.stderr`, abort the stream loop immediately, close the socket, and unconditionally emit `coverage/gap` with a clear Russian decode-loss reason — NEVER silently dropping or emitting `coverage/advance` after a broken frame.
- **Rationale:** Upholds Stackhand's core honesty guarantee (*never certify 0 events when an event could have been lost*) across arbitrary HTTP/1.1 chunk fragmentation, multibyte UTF-8 splits, and corrupt Engine streams, verified end-to-end with real subprocesses over local `AF_UNIX` sockets.

## HD-021 · Phase H-P12 E/H 17-Source Canonical v1 Schema Alignment (`h05_probe_script.py`, `observations.py`, `probe.py`, `history.py`)
- **Date:** 2026-12-11
- **Phase:** H-P12
- **Context:** External audit Finding #3 aligned Group E's `history_gen.py` to Group H's canonical v1 schema (`SOURCES_BY_NAME`: `9 metric`, `2 snapshot` [`jobs`, `backup_files`], `6 event`), requiring Group H to eliminate probe/production tag drift (`dirs` missing `path=` in `h05_probe_script.py`) and audit all 17 sources across `observations.py` and `history.py`.
- **Decision:**
  1. Align `h05_probe_script.py::_render_dirs_collector` to emit both `dir=` and `path=` in sorted ILP tag order matching `collectors.py:135`.
  2. Normalize `host.auth_events` (`history.py`) via `_normalize_auth_outcome` across `fields`/`tags` (`result`/`outcome`, mapping `"success"`/`"accepted"`/`"ok"`/`"succeeded"` → `"success"` and `"failed"`/`"failure"`/`"fail"`/`"denied"`/`"rejected"`/`"invalid"` → `"failed"`).
  3. Harden `docker_container_status` readiness (bool/string-only fields) in `observations.py`/`probe.py`, prefer `network="total"`/`device="total"` rows & `cpu_usage`/`mem_usage` fallbacks in `docker.container_resources`, and align minor field/tag fallbacks across `host.sched_jobs`, `host.backup_files`, `host.load_peaks`, and `web.probes`, locked by `pytests/handles/test_v1_schema_alignment.py`.
- **Rationale:** Guarantees seamless single-path compatibility between `h05_probe_script.py`, live Telegraf `1.40.4-1` + `collectors.py`, Group E's canonical v1 generator, and all 14 Type-A handles in `history.py`.

## HD-022 · Phase H-P13 WAN Performance Optimization Without Relaxing 30 s Timeout (`ssh.py`, `history.py`)
- **Date:** 2026-12-13
- **Phase:** H-P13
- **Context:** Live Stand M WAN hotspot testing (SSH connect ~3.8 s, RTT ~500–700 ms) caused `host.load_peaks` on `web-01` (`31.38 s`, 4 sequential aux SFTP waves = 32 files + 32 `fstat` RTTs) and `docker.container_resources` on `acc-01` (`22.83 s`, downloading all 8 files = 11.2 MiB for a ~28 h window) to exceed or approach the canonical `30 s` handle timeout.
- **Decision:** Keep the canonical `30 s` handle timeout 100% untouched and apply three provably contract-equivalent WAN optimizations:
  1. **Parallel multi-source loading (`history.py`):** Load auxiliary sources (`mem`/`diskio`/`gpu`/`process`) in `host.load_peaks` (over the narrow peak span `[min_peak_start, max_peak_end + 1.0)` with safe left margin) and `jobs` + `job_runs` in `host.sched_jobs` concurrently via `asyncio.gather(..., return_exceptions=True)` with coalesced single `list_dir` (`_dir_lock`), preserving exact deterministic warning and fatal-error order.
  2. **Skip redundant `fstat` on immutable rotated archives + 128 KiB pipelining + zero-truncation tail drain (`ssh.py`):** Add backwards-compatible `known_size: int | None = None` to `HostSession.read_file` and raise SFTP pipelining to `block_size=131072, max_requests=64` (verified to reassemble cleanly when OpenSSH caps READ replies at 32 KiB/64 KiB). Pass `known_size=entry.size_bytes` ONLY for immutable regular rotated archives (`is_archive=True`); active files (`known_size=None`) keep `fstat()` and drain any newly appended tail bytes to EOF; `/proc/*` `st_size == 0` stays on chunked EOF reads; external `read_file` mocks without `known_size` remain compatible via `_session_accepts_known_size`.
  3. **Provably-equivalent newest-to-oldest windowed archive reading (`history.py::load_source_observations`):** Add optional `window_start_ts`, `window_end_ts`, `safety_margin_s` (default `None` = full read for `host.volumes_usage`, `host.dir_sizes`, `host.backup_files`, `jobs` snapshot). Wave 1 reads `active` + 2 newest archives concurrently (subsequent waves = 4 archives), stopping early ONLY when all 3 conditions hold: uniform class 1 or 2 ordered rotation keys, oldest read file succeeded with `>= 1` valid post-filter observation and `min_boundary_ts <= window_start_ts - effective_margin_s` (`>= max(safety_margin_s, step_s * 2, 3600 s)` for periodic/counter sources), and `>= 1` post-filter domain observation in `[window_start_ts, window_end_ts)` (plus in-session full-read fallback before returning `no_data` for exact `earliest_available_ts`).
- **Rationale:** Slashes WAN RTTs and multi-megabyte archive transfers for `host.load_peaks` and `docker.container_resources` well inside the 30 s budget while proving 100% bit-for-bit `Observation.wire()` / `HandleError.wire()` equivalence against full 8-file reading across all 1,138 repo tests.

## HD-023 · Phase H-P14 `O-03` Handle Observability (`OD-002`) & `04.6` Replay Sentinel Guard (`telemetry.py`, `results.py`, `ssh.py`, `history.py`, `oneshot.py`, `executor.py`, `lifecycle.py`)
- **Date:** 2026-12-18
- **Phase:** H-P14
- **Context:** Group O's `O-03` (`03.2`, `03.3`, `03.5`, `T02`, `T03`, `T05`, `T13`) and frozen cross-group contract `OD-002` require Group H to expose: (1) per-attempt SSH connection telemetry (`attempt_no`, connect-only monotonic `duration_ns`, bounded safe `outcome`, `terminates_retry`, `error_code`) without leaking secrets or creating OTel spans inside `ssh.py`; (2) non-wire structured coverage & source metadata distinguishing full-coverage measured zero vs `no-data-for-period` vs coverage gap vs truncation and preserving Type-B excerpt `window`+`observed_at` when `lines=[]`, without modifying `Observation.wire()` or `HandleError.wire()`; (3) pre-execution `invalid-param` consistency (`source_kind="validation"`, `pre_execution_invalid_param=True`, 0 SSH calls); and (4) `04.6` immediate rejection of in-memory `ReplaySentinelCredentials` on live SSH/toolkit paths.
- **Decision:**
  1. Introduce `stackhand/handles/telemetry.py` (re-exported in `stackhand/handles/__init__.py`) defining `SshConnectAttempt`, `SafeCoverageBounds`, `HandleTelemetryMeta` (carrying both `SafeCoverageBounds` and exact `OD-002` flat fields `tool_class`, `source_kind`, `observed_at`, `window_start`, `window_end`, `coverage_known`, `full_coverage`, `covered_intervals`, `uncovered_intervals`, `gap_count`, `missing_reason`, `pre_execution_invalid_param`, `is_empty_result`, `ssh_attempts`), `HandleExecutionOutcome`, and `ContextVar`-backed `collect_ssh_attempts()` + `attempt_observer` hooks on `HostReader`.
  2. Attach `HandleTelemetryMeta` to `Observation` and `HandleError` strictly via Pydantic v2 `PrivateAttr` (excluded from `wire()`, `model_dump()`, `model_json_schema()`, and wire equality), synced across `Observation.bounded()`, and additionally exposed via `HandleExecutor.execute_with_telemetry(...)`.
  3. Capture `CoverageEvaluation` **before** filtering in `web.errors` and all 14 Type-A handles, and preserve `requested_window` + `observed_at` on Type-B empty excerpts (`lines=[]`).
  4. Enforce duck-typed `_reject_replay_sentinel(obj)` (`getattr(..., "is_replay_sentinel", False) is True`, zero import coupling to `stackhand.observability`) in `Connection`, `HostReader`, `HandleExecutor`, `AsyncSSHScriptExecutor`, `SystemToolkitInstaller`, and `SystemServerRemover` raising `ValueError` with 0 SSH/install actions.
- **Rationale:** Satisfies `O-03` & `OD-002` verbatim across Groups H, O, A, U, and E with zero schema/wire drift, zero secret leakage (verified against 10 injected sentinels), and 229/229 green handle tests + 631 green `agents`/`app`/`eval` tests.











