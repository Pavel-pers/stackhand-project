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




