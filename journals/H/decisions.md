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


