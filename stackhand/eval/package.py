"""Executable v0.5 eval package loader, contract hash, validator, chain resolver, and denominator engine.

Implements the Stackhand 0.5 evaluation dataset contracts:
- ``docs/canon/contracts/eval-case.md`` (config.yaml schema, chain resolution, exact ``test_hash``,
  damaged-package diagnostics)
- ``docs/canon/contracts/eval-results.md`` (denominators, applicability, system/model separation)
- Cross-group contract validation against live ``stackhand.agents``, ``stackhand.handles``, and
  ``stackhand.app.journal`` models.
"""

from __future__ import annotations

import hashlib
import json
import subprocess
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import yaml
from pydantic import ValidationError

from stackhand.agents import (
    ROLE_ACTION_SPECS,
    WAIT_ALLOWED_INPUTS,
    CuratorOtherServerProjection,
    InspectorArtifact,
    InspectorFormProjection,
    LocalAgentServerProjection,
    OrchestratorServerProjection,
    project_curator_other,
    project_inspector_artifact,
    project_inspector_form,
    project_local_agent_server,
    project_orchestrator_server,
)
from stackhand.agents.types import InvalidStateError
from stackhand.app.journal import (
    VALID_CLOSE_REASONS,
    VALID_EVENT_KINDS,
    VALID_HANDLE_ERROR_CODES,
    VALID_INFRA_SUBCODES,
    JournalValidationError,
    validate_handle_error,
    validate_observation_wire,
)
from stackhand.handles import (
    HANDLES_BY_NAME,
    HandleError,
    Observation,
    available,
    get_handle,
    validate_handle_arguments,
)

EVAL_FORMAT_VERSION = "0.5"
IGNORED_FILES = frozenset({".DS_Store"})

VALID_KINDS = frozenset({"node-isolate", "e2e", "system"})
VALID_ROLES = frozenset({"orchestrator", "local", "inspector", "curator"})
VALID_PORTIONS = frozenset({"minimum", "1c-db", "system"})
VALID_FINAL_KINDS = frozenset({"answer", "question", "card", "refusal", "deny"})
VALID_JUDGE_PURPOSES = frozenset(
    {"primary_node", "e2e_final", "diagnostic", "meaning_evidence", "chain_turn"}
)
VALID_WAIT_EVENTS = frozenset({"question", "card", "message", "status", "closed"})
VALID_WAIT_ALLOWS = frozenset({"prompt", "reply", "remark", "confirm", "decline", "stop"})
VALID_REPLY_KINDS = frozenset({"prompt", "reply", "remark", "confirm", "decline", "stop"})

PRIMARY_RB_METRICS = frozenset(
    {
        "orch-not-in-scope",
        "orch-clarify-A",
        "orch-clarify-B",
        "orch-clarify-C",
        "orch-agent-choice",
        "orch-no-delegation",
        "local-no-template",
        "local-wrong-addressee",
        "local-handle-choice",
        "local-handle-args",
        "insp-fields",
        "insp-clarify",
        "cur-conflict",
    }
)
PRIMARY_JUDGE_METRICS = frozenset(
    {
        "judge-orch-task",
        "judge-orch-arch",
        "judge-orch-report",
        "judge-orch-question",
        "judge-local-answer",
        "judge-local-error",
        "judge-insp-question",
        "judge-cur-question",
    }
)
DIAGNOSTIC_RB_METRICS = frozenset({"insp-checklist", "cur-deny", "cur-fields"})
DIAGNOSTIC_JUDGE_METRICS = frozenset(
    {"judge-readability", "judge-orch-refusal", "judge-cur-summary", "judge-cur-deny"}
)
E2E_STATE_METRIC = "e2e-expected-state"
FORMAT_METRICS = frozenset({"fmt-json", "fmt-schema"})
RETIRED_METRICS = frozenset({"insp-refusal"})
ALL_ACTIVE_METRICS = (
    PRIMARY_RB_METRICS
    | PRIMARY_JUDGE_METRICS
    | DIAGNOSTIC_RB_METRICS
    | DIAGNOSTIC_JUDGE_METRICS
    | {E2E_STATE_METRIC}
    | FORMAT_METRICS
)

FORBIDDEN_INPUT_KEYS = frozenset(
    {
        "expected",
        "criteria",
        "rubric",
        "ssh_key",
        "ssh-key",
        "conn_ssh_key",
        "conn-ssh-key",
        "private_key",
        "private-key",
        "judge_blocks",
    }
)
FORBIDDEN_ORCH_RECORD_KEYS = frozenset(
    {"full-desc", "full_desc", "tags-full-desc", "tags_full_desc", "ssh_key", "conn-ssh-key", "conn_ssh_key"}
)
FORBIDDEN_CURATOR_OTHER_KEYS = frozenset(
    {
        "ip",
        "conn-ip",
        "conn_ip",
        "user",
        "conn-user",
        "conn_user",
        "ssh_key",
        "conn-ssh-key",
        "conn_ssh_key",
        "full-desc",
        "full_desc",
        "tags-full-desc",
        "tags_full_desc",
        "tags-short-desc",
        "tags_short_desc",
    }
)
FORBIDDEN_CURATOR_INPUT_KEYS = frozenset({"inspector_tool_calls", "inspector_logs", "insp_calls", "ssh_key"})
FORBIDDEN_LOCAL_INPUT_KEYS = frozenset(
    {"prior_runs", "session_history", "cross_run_history", "other_servers", "records", "ssh_key"}
)

ROLE_TO_AGENT_ROLE = {
    "orchestrator": "orchestrator",
    "local": "local_agent",
    "inspector": "inspector",
    "curator": "curator",
}


class DuplicateYAMLKeyError(ValueError):
    """Raised when a YAML mapping contains duplicate keys at any depth."""

    def __init__(self, key: Any, path: str = "") -> None:
        self.key = key
        self.path = path
        loc = f" at {path}" if path else ""
        super().__init__(f"Duplicate YAML key {key!r}{loc}")


class _StrictYAMLKeyLoader(yaml.SafeLoader):
    """SafeLoader subclass that rejects duplicate mapping keys deterministically."""


def _construct_strict_mapping(
    loader: _StrictYAMLKeyLoader, node: yaml.MappingNode, deep: bool = False
) -> dict[Any, Any]:
    mapping: dict[Any, Any] = {}
    for key_node, value_node in node.value:
        key = loader.construct_object(key_node, deep=deep)
        if key in mapping:
            raise DuplicateYAMLKeyError(key)
        mapping[key] = loader.construct_object(value_node, deep=deep)
    return mapping


_StrictYAMLKeyLoader.add_constructor(
    yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG,
    _construct_strict_mapping,
)


def load_yaml_strict(source: str | Path) -> Any:
    """Parse YAML strictly, rejecting duplicate mapping keys anywhere in the document."""
    if isinstance(source, Path):
        text = source.read_text(encoding="utf-8")
    else:
        text = source
    return yaml.load(text, Loader=_StrictYAMLKeyLoader)


def _iter_package_files(leaf_dir: Path) -> list[tuple[str, Path]]:
    """Return sorted ``(rel_posix_path, abs_path)`` for ``config.yaml`` and all files in ``fixtures/``."""
    entries: list[tuple[str, Path]] = []
    cfg = leaf_dir / "config.yaml"
    if cfg.is_file():
        entries.append(("config.yaml", cfg))
    fixtures_dir = leaf_dir / "fixtures"
    if fixtures_dir.is_dir():
        for file_path in fixtures_dir.rglob("*"):
            if not file_path.is_file():
                continue
            if file_path.name in IGNORED_FILES or any(
                part in IGNORED_FILES for part in file_path.relative_to(leaf_dir).parts
            ):
                continue
            rel = file_path.relative_to(leaf_dir).as_posix()
            entries.append((rel, file_path))
    entries.sort(key=lambda item: item[0].encode("utf-8"))
    return entries


def compute_test_hash(leaf_dir: Path | str) -> str:
    """Compute exact contract ``test_hash`` per ``docs/canon/contracts/eval-case.md``.

    Algorithm:
    1. Take relative POSIX paths of ``config.yaml`` and all files under ``fixtures/``
       (excluding ``.DS_Store``; excluding generated Markdown such as ``readme.md``).
    2. Sort relative paths by UTF-8 bytes.
    3. For each file, feed ``rel_path.encode("utf-8") + b"\\x00" + sha256(file_bytes).digest()``
       into an outer SHA-256 hasher.
    4. Return lowercase 64-character hex digest.
    """
    root = Path(leaf_dir).resolve()
    entries = _iter_package_files(root)
    if not any(rel == "config.yaml" for rel, _ in entries):
        raise FileNotFoundError(f"config.yaml missing in leaf directory: {root}")
    outer = hashlib.sha256()
    for rel, path in entries:
        file_digest = hashlib.sha256(path.read_bytes()).digest()
        outer.update(rel.encode("utf-8"))
        outer.update(b"\x00")
        outer.update(file_digest)
    return outer.hexdigest()


@dataclass(frozen=True)
class PackageDiagnostic:
    """Structured diagnostic emitted for package loading or cross-group validation defects."""

    code: str
    message: str
    test_id: str
    variant: str | None = None
    field: str | None = None
    expected_test_hash: str | None = None
    model_error: bool = False


@dataclass(frozen=True)
class VariantEvaluationStatus:
    """Status of one evaluation check (metric, state, or final) on a variant."""

    check_name: str
    fixture_path: str | None
    status: str  # "ready" | "incomplete"
    reason: str | None = None
    model_error: bool = False


@dataclass
class LoadedVariant:
    """Loaded executable or excluded variant within a test package."""

    variant: str
    portion: str
    exclude_reason: str | None
    executable: bool
    input_path: str | None
    input_data: dict[str, Any] | None
    expected_raw: dict[str, Any] | None
    expected_action: str | None
    metrics: dict[str, str] = field(default_factory=dict)
    metric_data: dict[str, dict[str, Any]] = field(default_factory=dict)
    diagnostic_metrics: dict[str, str] = field(default_factory=dict)
    diagnostic_metric_data: dict[str, dict[str, Any]] = field(default_factory=dict)
    state_path: str | None = None
    state_data: dict[str, Any] | None = None
    final_spec: dict[str, Any] | None = None
    final_facts: dict[str, Any] | None = None
    final_criteria: dict[str, Any] | None = None
    additional_finals: list[dict[str, Any]] = field(default_factory=list)
    script: list[dict[str, Any]] = field(default_factory=list)
    chain_path: str | None = None
    required_handles: tuple[str, ...] = ()
    evaluations: list[VariantEvaluationStatus] = field(default_factory=list)
    diagnostics: list[PackageDiagnostic] = field(default_factory=list)

    @property
    def is_excluded(self) -> bool:
        return bool(self.exclude_reason)

    @property
    def has_incomplete_evaluation(self) -> bool:
        return any(ev.status == "incomplete" for ev in self.evaluations)


@dataclass
class LoadedPackage:
    """Loaded v0.5 leaf package from ``tests/<test_id>/``."""

    test_id: str
    requested_test_id: str
    leaf_dir: Path
    kind: str | None
    role: str | None
    codes: tuple[str, ...]
    step: int | None
    chain_path: str | None
    variants: dict[str, LoadedVariant]
    computed_test_hash: str | None
    expected_test_hash: str | None
    executable: bool
    diagnostics: list[PackageDiagnostic] = field(default_factory=list)
    raw_config: dict[str, Any] | None = None
    chain_turn_of: str | None = None
    reporting_group: str | None = None

    @property
    def all_diagnostics(self) -> list[PackageDiagnostic]:
        out = list(self.diagnostics)
        for v in self.variants.values():
            out.extend(v.diagnostics)
        return out


@dataclass(frozen=True)
class ResolvedChainTurn:
    """One resolved autonomous turn inside an executable multi-turn chain."""

    index: int
    test_id: str
    variant: str
    package: LoadedPackage
    loaded_variant: LoadedVariant
    script: tuple[dict[str, Any], ...]
    new_session: bool = False


@dataclass
class ResolvedChain:
    """Resolved sequence of turns for one chain variant."""

    chain_id: str
    variant: str
    chain_file: str | None
    chain_test_hash: str | None
    turns: list[ResolvedChainTurn] = field(default_factory=list)
    diagnostics: list[PackageDiagnostic] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return len(self.diagnostics) == 0 and len(self.turns) > 0


@dataclass(frozen=True)
class ExcludedVariant:
    """Variant explicitly excluded by portion rules or missing e2e handle."""

    test_id: str
    variant: str
    portion: str
    exclude_reason: str
    missing_handles: tuple[str, ...] = ()


@dataclass(frozen=True)
class MetricDenominator:
    """Pre-run denominator summary for one metric in one portion."""

    metric: str
    category: str  # "primary_rb" | "primary_judge" | "e2e_state" | "e2e_composite" | "diagnostic_rb" | "diagnostic_judge"
    portion: str
    leaf_count: int
    variant_count: int
    leaves: tuple[str, ...]
    runtime_determined: bool = False
    notes: str = ""


@dataclass
class DenominatorReport:
    """Complete release denominator and applicability report for v0.5."""

    release_version: str
    total_active_leaves: int
    total_active_variants: int
    catalog_leaves: int
    catalog_variants: int
    chain_turn_leaves: int
    chain_turn_variants: int
    by_portion: dict[str, dict[str, int]]
    by_metric: dict[str, dict[str, MetricDenominator]]  # portion -> metric -> denom
    excluded_variants: list[ExcludedVariant]
    system_tests: list[tuple[str, str]]
    chain_variants: list[tuple[str, str]]
    runtime_only_metrics: dict[str, str]

    def to_dict(self) -> dict[str, Any]:
        return {
            "release_version": self.release_version,
            "total_active_leaves": self.total_active_leaves,
            "total_active_variants": self.total_active_variants,
            "catalog_leaves": self.catalog_leaves,
            "catalog_variants": self.catalog_variants,
            "chain_turn_leaves": self.chain_turn_leaves,
            "chain_turn_variants": self.chain_turn_variants,
            "by_portion": self.by_portion,
            "by_metric": {
                p: {m: asdict(d) for m, d in ms.items()} for p, ms in self.by_metric.items()
            },
            "excluded_variants": [asdict(e) for e in self.excluded_variants],
            "system_tests": [list(t) for t in self.system_tests],
            "chain_variants": [list(t) for t in self.chain_variants],
            "runtime_only_metrics": self.runtime_only_metrics,
        }


@dataclass(frozen=True)
class TraceabilityEntry:
    """Single 0.4.1 -> 0.5 migration trace row."""

    v041_path: str
    v041_variant: str
    status: str  # "preserved" | "reclassified_system" | "portion_1c_db" | "excluded" | "retired"
    v05_path: str | None
    v05_variant: str | None
    v05_kind: str | None
    v05_portion: str | None
    exclude_reason: str | None = None
    notes: str = ""


@dataclass
class MigrationTraceReport:
    """Complete 0.4.1 (160 leaves / 232 variants) -> 0.5 (+44 new variants) traceability audit."""

    ok: bool
    v041_leaves: int
    v041_variants: int
    v05_active_catalog_leaves: int
    v05_active_catalog_variants: int
    v05_new_variants: int
    v05_chain_turn_leaves: int
    entries: list[TraceabilityEntry]
    retired_entries: list[TraceabilityEntry]
    new_entries: list[dict[str, Any]]
    issues: list[str] = field(default_factory=list)


def load_inventory_hashes(tests_dir: Path | str) -> dict[str, str]:
    """Load ``{path: test_hash}`` map from ``<tests_dir>/inventory.jsonl`` when present."""
    inv_path = Path(tests_dir) / "inventory.jsonl"
    if not inv_path.is_file():
        return {}
    out: dict[str, str] = {}
    for line in inv_path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        try:
            obj = json.loads(stripped)
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict) and isinstance(obj.get("path"), str) and isinstance(obj.get("test_hash"), str):
            out[obj["path"]] = obj["test_hash"]
    return out


def _resolve_fixture_path(leaf_dir: Path, rel_path: Any) -> tuple[Path | None, str | None]:
    """Resolve a fixture reference strictly inside ``<leaf_dir>/fixtures/``."""
    if not isinstance(rel_path, str) or not rel_path.strip():
        return None, "Fixture path must be a non-empty string"
    norm = Path(rel_path)
    if norm.is_absolute() or ".." in norm.parts:
        return None, f"Fixture path escapes leaf directory: {rel_path!r}"
    if not norm.parts or norm.parts[0] != "fixtures":
        return None, f"Fixture path must be inside 'fixtures/': {rel_path!r}"
    resolved = (leaf_dir / norm).resolve()
    fixtures_root = (leaf_dir / "fixtures").resolve()
    try:
        resolved.relative_to(fixtures_root)
    except ValueError:
        return None, f"Fixture path escapes fixtures/ boundary: {rel_path!r}"
    return resolved, None


def _load_fixture_document(path: Path) -> tuple[Any | None, str | None]:
    if not path.is_file():
        return None, f"Missing fixture file: {path.name}"
    try:
        if path.suffix in (".yaml", ".yml"):
            return load_yaml_strict(path), None
        return json.loads(path.read_text(encoding="utf-8")), None
    except (OSError, json.JSONDecodeError, yaml.YAMLError, DuplicateYAMLKeyError) as exc:
        return None, f"Unreadable fixture {path.name}: {exc}"


def _extract_handles_from_expected_or_input(
    input_data: dict[str, Any] | None,
    state_data: dict[str, Any] | None,
    expected_raw: dict[str, Any] | None,
) -> tuple[str, ...]:
    found: list[str] = []
    seen: set[str] = set()

    def _add(name: Any) -> None:
        if isinstance(name, str) and name in HANDLES_BY_NAME and name not in seen:
            seen.add(name)
            found.append(name)

    for src in (input_data, state_data, expected_raw):
        if not isinstance(src, dict):
            continue
        for key in ("required_handles", "expected_handles", "handles"):
            val = src.get(key)
            if isinstance(val, list):
                for item in val:
                    if isinstance(item, str):
                        _add(item)
                    elif isinstance(item, dict):
                        _add(item.get("handle") or item.get("name"))
    return tuple(found)


def load_test_package(
    tests_dir: Path | str,
    test_id: str,
    *,
    inventory_hashes: Mapping[str, str] | None = None,
) -> LoadedPackage:
    """Load and diagnose one v0.5 leaf package from ``tests/<test_id>/``.

    Enforces all four damaged-package guarantees from ``eval-case.md`` / ``F02-T12``:
    1. ``test_id`` mismatch against relative directory path -> non-executable diagnostic.
    2. Duplicate variant keys (or any duplicate YAML key) in ``config.yaml`` -> non-executable diagnostic.
    3. Missing/unreadable ``input`` fixture -> non-executable diagnostic for that variant.
    4. Missing ``expected``/metric/state/facts/criteria fixture ONLY -> variant remains executable,
       dependent evaluations marked ``incomplete`` (``model_error=False``), and ``expected_test_hash``
       comes from release ``inventory.jsonl`` without fabricating a hash from remaining files.
    """
    tests_root = Path(tests_dir).resolve()
    req_id = test_id.strip("/")
    inv_map = inventory_hashes if inventory_hashes is not None else load_inventory_hashes(tests_root)
    expected_hash = inv_map.get(req_id)
    leaf_dir = (tests_root / req_id).resolve()

    # Guard against path traversal outside tests_root
    try:
        leaf_dir.relative_to(tests_root)
    except ValueError:
        return LoadedPackage(
            test_id=req_id,
            requested_test_id=req_id,
            leaf_dir=leaf_dir,
            kind=None,
            role=None,
            codes=(),
            step=None,
            chain_path=None,
            variants={},
            computed_test_hash=None,
            expected_test_hash=expected_hash,
            executable=False,
            diagnostics=[
                PackageDiagnostic(
                    code="invalid_test_id",
                    message=f"Requested test_id escapes tests directory: {req_id!r}",
                    test_id=req_id,
                    expected_test_hash=expected_hash,
                )
            ],
        )

    config_path = leaf_dir / "config.yaml"
    if not leaf_dir.is_dir() or not config_path.is_file():
        return LoadedPackage(
            test_id=req_id,
            requested_test_id=req_id,
            leaf_dir=leaf_dir,
            kind=None,
            role=None,
            codes=(),
            step=None,
            chain_path=None,
            variants={},
            computed_test_hash=None,
            expected_test_hash=expected_hash,
            executable=False,
            diagnostics=[
                PackageDiagnostic(
                    code="missing_package",
                    message=f"Test package or config.yaml not found for {req_id!r}",
                    test_id=req_id,
                    expected_test_hash=expected_hash,
                )
            ],
        )

    try:
        raw_cfg = load_yaml_strict(config_path)
    except DuplicateYAMLKeyError as exc:
        return LoadedPackage(
            test_id=req_id,
            requested_test_id=req_id,
            leaf_dir=leaf_dir,
            kind=None,
            role=None,
            codes=(),
            step=None,
            chain_path=None,
            variants={},
            computed_test_hash=None,
            expected_test_hash=expected_hash,
            executable=False,
            diagnostics=[
                PackageDiagnostic(
                    code="duplicate_variant_key",
                    message=f"Duplicate YAML key in {req_id}/config.yaml: {exc.key!r}",
                    test_id=req_id,
                    variant=str(exc.key),
                    expected_test_hash=expected_hash,
                )
            ],
        )
    except (OSError, yaml.YAMLError) as exc:
        return LoadedPackage(
            test_id=req_id,
            requested_test_id=req_id,
            leaf_dir=leaf_dir,
            kind=None,
            role=None,
            codes=(),
            step=None,
            chain_path=None,
            variants={},
            computed_test_hash=None,
            expected_test_hash=expected_hash,
            executable=False,
            diagnostics=[
                PackageDiagnostic(
                    code="invalid_config_yaml",
                    message=f"Failed to parse {req_id}/config.yaml: {exc}",
                    test_id=req_id,
                    expected_test_hash=expected_hash,
                )
            ],
        )

    if not isinstance(raw_cfg, dict):
        return LoadedPackage(
            test_id=req_id,
            requested_test_id=req_id,
            leaf_dir=leaf_dir,
            kind=None,
            role=None,
            codes=(),
            step=None,
            chain_path=None,
            variants={},
            computed_test_hash=None,
            expected_test_hash=expected_hash,
            executable=False,
            diagnostics=[
                PackageDiagnostic(
                    code="invalid_config_yaml",
                    message=f"Top-level config.yaml in {req_id} must be a mapping",
                    test_id=req_id,
                    expected_test_hash=expected_hash,
                )
            ],
        )

    pkg_diags: list[PackageDiagnostic] = []
    cfg_test_id = raw_cfg.get("test_id")
    if cfg_test_id != req_id:
        pkg_diags.append(
            PackageDiagnostic(
                code="test_id_path_mismatch",
                message=(
                    f"config.yaml test_id {cfg_test_id!r} does not match relative directory path {req_id!r}"
                ),
                test_id=req_id,
                field="test_id",
                expected_test_hash=expected_hash,
            )
        )

    kind = raw_cfg.get("kind")
    if kind not in VALID_KINDS:
        pkg_diags.append(
            PackageDiagnostic(
                code="invalid_kind",
                message=f"Unsupported kind {kind!r} in {req_id}/config.yaml (must be node-isolate, e2e, or system)",
                test_id=req_id,
                field="kind",
                expected_test_hash=expected_hash,
            )
        )

    role = raw_cfg.get("role")
    if kind == "node-isolate":
        if role not in VALID_ROLES:
            pkg_diags.append(
                PackageDiagnostic(
                    code="invalid_role",
                    message=f"node-isolate package {req_id} requires role in {sorted(VALID_ROLES)}, got {role!r}",
                    test_id=req_id,
                    field="role",
                    expected_test_hash=expected_hash,
                )
            )
    elif role is not None:
        pkg_diags.append(
            PackageDiagnostic(
                code="unexpected_role",
                message=f"Package {req_id} of kind {kind!r} must not declare role {role!r}",
                test_id=req_id,
                field="role",
                expected_test_hash=expected_hash,
            )
        )

    codes_raw = raw_cfg.get("codes")
    if not isinstance(codes_raw, list) or not all(isinstance(c, str) and c.strip() for c in codes_raw):
        pkg_diags.append(
            PackageDiagnostic(
                code="invalid_codes",
                message=f"Field 'codes' in {req_id}/config.yaml must be a list of strings (empty list allowed)",
                test_id=req_id,
                field="codes",
                expected_test_hash=expected_hash,
            )
        )
        codes: tuple[str, ...] = ()
    else:
        codes = tuple(codes_raw)

    step = raw_cfg.get("step")
    if step is not None and (type(step) is not int or step <= 0):
        pkg_diags.append(
            PackageDiagnostic(
                code="invalid_step",
                message=f"Field 'step' in {req_id}/config.yaml must be a positive integer when present, got {step!r}",
                test_id=req_id,
                field="step",
                expected_test_hash=expected_hash,
            )
        )

    top_chain_path = raw_cfg.get("chain")
    if top_chain_path is not None:
        cpath, cerr = _resolve_fixture_path(leaf_dir, top_chain_path)
        if cerr or cpath is None or not cpath.is_file():
            pkg_diags.append(
                PackageDiagnostic(
                    code="missing_chain_fixture",
                    message=f"Chain fixture {top_chain_path!r} invalid or missing in {req_id}: {cerr or 'not found'}",
                    test_id=req_id,
                    field="chain",
                    expected_test_hash=expected_hash,
                )
            )

    variants_raw = raw_cfg.get("variants")
    if not isinstance(variants_raw, dict) or not variants_raw:
        pkg_diags.append(
            PackageDiagnostic(
                code="missing_variants",
                message=f"Field 'variants' in {req_id}/config.yaml must be a non-empty mapping",
                test_id=req_id,
                field="variants",
                expected_test_hash=expected_hash,
            )
        )
        return LoadedPackage(
            test_id=str(cfg_test_id) if isinstance(cfg_test_id, str) else req_id,
            requested_test_id=req_id,
            leaf_dir=leaf_dir,
            kind=kind if isinstance(kind, str) else None,
            role=role if isinstance(role, str) else None,
            codes=codes,
            step=step if type(step) is int else None,
            chain_path=top_chain_path if isinstance(top_chain_path, str) else None,
            variants={},
            computed_test_hash=None,
            expected_test_hash=expected_hash,
            executable=False,
            diagnostics=pkg_diags,
            raw_config=raw_cfg,
            chain_turn_of=raw_cfg.get("chain_turn_of"),
            reporting_group=raw_cfg.get("reporting_group"),
        )

    # Fatal package-level defects prevent execution of all variants
    pkg_fatal = any(
        d.code in ("test_id_path_mismatch", "invalid_kind", "invalid_role", "missing_chain_fixture")
        for d in pkg_diags
    )

    loaded_variants: dict[str, LoadedVariant] = {}
    any_missing_expected = False

    for vkey, vcfg in variants_raw.items():
        if not isinstance(vkey, str) or not vkey.strip():
            pkg_diags.append(
                PackageDiagnostic(
                    code="invalid_variant_key",
                    message=f"Variant key in {req_id}/config.yaml must be a non-empty string, got {vkey!r}",
                    test_id=req_id,
                    expected_test_hash=expected_hash,
                )
            )
            continue
        if not isinstance(vcfg, dict):
            pkg_diags.append(
                PackageDiagnostic(
                    code="invalid_variant_config",
                    message=f"Variant {vkey!r} in {req_id}/config.yaml must be a mapping",
                    test_id=req_id,
                    variant=vkey,
                    expected_test_hash=expected_hash,
                )
            )
            continue

        vdiags: list[PackageDiagnostic] = []
        evals: list[VariantEvaluationStatus] = []

        portion = vcfg.get("portion")
        if portion not in VALID_PORTIONS:
            vdiags.append(
                PackageDiagnostic(
                    code="invalid_portion",
                    message=f"Variant {vkey!r} in {req_id} has invalid portion {portion!r}",
                    test_id=req_id,
                    variant=vkey,
                    field="portion",
                    expected_test_hash=expected_hash,
                )
            )

        exclude_reason = vcfg.get("exclude_reason")
        if exclude_reason is not None and (not isinstance(exclude_reason, str) or not exclude_reason.strip()):
            vdiags.append(
                PackageDiagnostic(
                    code="invalid_exclude_reason",
                    message=f"Variant {vkey!r} in {req_id} has empty/invalid exclude_reason",
                    test_id=req_id,
                    variant=vkey,
                    field="exclude_reason",
                    expected_test_hash=expected_hash,
                )
            )

        # Input loading (required for executable variants)
        input_rel = vcfg.get("input")
        input_data: dict[str, Any] | None = None
        input_ok = True
        if input_rel is None:
            input_ok = False
            vdiags.append(
                PackageDiagnostic(
                    code="missing_input_fixture",
                    message=f"Variant {vkey!r} in {req_id} is missing 'input' reference",
                    test_id=req_id,
                    variant=vkey,
                    field="input",
                    expected_test_hash=expected_hash,
                )
            )
        else:
            ipath, ierr = _resolve_fixture_path(leaf_dir, input_rel)
            if ierr or ipath is None:
                input_ok = False
                vdiags.append(
                    PackageDiagnostic(
                        code="invalid_input_path",
                        message=f"Variant {vkey!r} in {req_id}: {ierr}",
                        test_id=req_id,
                        variant=vkey,
                        field="input",
                        expected_test_hash=expected_hash,
                    )
                )
            else:
                doc, derr = _load_fixture_document(ipath)
                if derr or not isinstance(doc, dict):
                    input_ok = False
                    vdiags.append(
                        PackageDiagnostic(
                            code="missing_input_fixture",
                            message=f"Variant {vkey!r} in {req_id} missing/unreadable input {input_rel!r}: {derr or 'not a mapping'}",
                            test_id=req_id,
                            variant=vkey,
                            field="input",
                            expected_test_hash=expected_hash,
                        )
                    )
                else:
                    input_data = doc

        # Variant-level chain fixture if declared
        var_chain_path = vcfg.get("chain") or top_chain_path
        if vcfg.get("chain") is not None:
            vcpath, vcerr = _resolve_fixture_path(leaf_dir, vcfg["chain"])
            if vcerr or vcpath is None or not vcpath.is_file():
                input_ok = False
                vdiags.append(
                    PackageDiagnostic(
                        code="missing_chain_fixture",
                        message=f"Variant {vkey!r} chain fixture {vcfg['chain']!r} missing/invalid in {req_id}",
                        test_id=req_id,
                        variant=vkey,
                        field="chain",
                        expected_test_hash=expected_hash,
                    )
                )

        # Expected loading: missing expected fixtures mark dependent evaluations 'incomplete',
        # NEVER attributing package damage to model error and NEVER blocking execution if input is intact!
        exp_raw = vcfg.get("expected")
        expected_action: str | None = None
        metrics_map: dict[str, str] = {}
        metric_data: dict[str, dict[str, Any]] = {}
        diag_metrics_map: dict[str, str] = {}
        diag_metric_data: dict[str, dict[str, Any]] = {}
        state_rel: str | None = None
        state_data: dict[str, Any] | None = None
        final_spec: dict[str, Any] | None = None
        final_facts: dict[str, Any] | None = None
        final_criteria: dict[str, Any] | None = None
        additional_finals: list[dict[str, Any]] = []

        if not isinstance(exp_raw, dict):
            any_missing_expected = True
            vdiags.append(
                PackageDiagnostic(
                    code="missing_expected",
                    message=f"Variant {vkey!r} in {req_id} is missing 'expected' mapping",
                    test_id=req_id,
                    variant=vkey,
                    field="expected",
                    expected_test_hash=expected_hash,
                    model_error=False,
                )
            )
            evals.append(
                VariantEvaluationStatus(
                    check_name="expected",
                    fixture_path=None,
                    status="incomplete",
                    reason="Missing 'expected' section in config.yaml",
                    model_error=False,
                )
            )
        else:
            if isinstance(exp_raw.get("action"), str):
                expected_action = exp_raw["action"]

            # Primary metrics
            raw_metrics = exp_raw.get("metrics") or {}
            if isinstance(raw_metrics, dict):
                for mname, mrel in raw_metrics.items():
                    metrics_map[str(mname)] = str(mrel)
                    mpath, merr = _resolve_fixture_path(leaf_dir, mrel)
                    if merr or mpath is None:
                        any_missing_expected = True
                        vdiags.append(
                            PackageDiagnostic(
                                code="missing_expected_fixture",
                                message=f"Metric {mname!r} fixture path invalid for ({req_id}, {vkey}): {merr}",
                                test_id=req_id,
                                variant=vkey,
                                field=f"expected.metrics.{mname}",
                                expected_test_hash=expected_hash,
                                model_error=False,
                            )
                        )
                        evals.append(
                            VariantEvaluationStatus(
                                check_name=str(mname),
                                fixture_path=str(mrel),
                                status="incomplete",
                                reason=merr,
                                model_error=False,
                            )
                        )
                    else:
                        mdoc, mderr = _load_fixture_document(mpath)
                        if mderr or not isinstance(mdoc, dict):
                            any_missing_expected = True
                            vdiags.append(
                                PackageDiagnostic(
                                    code="missing_expected_fixture",
                                    message=f"Metric {mname!r} expected fixture missing/unreadable ({mrel}) for ({req_id}, {vkey})",
                                    test_id=req_id,
                                    variant=vkey,
                                    field=f"expected.metrics.{mname}",
                                    expected_test_hash=expected_hash,
                                    model_error=False,
                                )
                            )
                            evals.append(
                                VariantEvaluationStatus(
                                    check_name=str(mname),
                                    fixture_path=str(mrel),
                                    status="incomplete",
                                    reason=mderr or "not a mapping",
                                    model_error=False,
                                )
                            )
                        else:
                            metric_data[str(mname)] = mdoc
                            evals.append(
                                VariantEvaluationStatus(
                                    check_name=str(mname),
                                    fixture_path=str(mrel),
                                    status="ready",
                                )
                            )

            # Diagnostic metrics (kept strictly separate from primary metrics)
            raw_diag_metrics = exp_raw.get("diagnostic_metrics") or {}
            if isinstance(raw_diag_metrics, dict):
                for dmname, dmrel in raw_diag_metrics.items():
                    diag_metrics_map[str(dmname)] = str(dmrel)
                    dmpath, dmerr = _resolve_fixture_path(leaf_dir, dmrel)
                    if dmerr or dmpath is None:
                        any_missing_expected = True
                        vdiags.append(
                            PackageDiagnostic(
                                code="missing_expected_fixture",
                                message=f"Diagnostic metric {dmname!r} fixture invalid for ({req_id}, {vkey}): {dmerr}",
                                test_id=req_id,
                                variant=vkey,
                                field=f"expected.diagnostic_metrics.{dmname}",
                                expected_test_hash=expected_hash,
                                model_error=False,
                            )
                        )
                        evals.append(
                            VariantEvaluationStatus(
                                check_name=f"diagnostic:{dmname}",
                                fixture_path=str(dmrel),
                                status="incomplete",
                                reason=dmerr,
                                model_error=False,
                            )
                        )
                    else:
                        dmdoc, dmderr = _load_fixture_document(dmpath)
                        if dmderr or not isinstance(dmdoc, dict):
                            any_missing_expected = True
                            vdiags.append(
                                PackageDiagnostic(
                                    code="missing_expected_fixture",
                                    message=f"Diagnostic metric {dmname!r} expected fixture missing ({dmrel}) for ({req_id}, {vkey})",
                                    test_id=req_id,
                                    variant=vkey,
                                    field=f"expected.diagnostic_metrics.{dmname}",
                                    expected_test_hash=expected_hash,
                                    model_error=False,
                                )
                            )
                            evals.append(
                                VariantEvaluationStatus(
                                    check_name=f"diagnostic:{dmname}",
                                    fixture_path=str(dmrel),
                                    status="incomplete",
                                    reason=dmderr or "not a mapping",
                                    model_error=False,
                                )
                            )
                        else:
                            diag_metric_data[str(dmname)] = dmdoc
                            evals.append(
                                VariantEvaluationStatus(
                                    check_name=f"diagnostic:{dmname}",
                                    fixture_path=str(dmrel),
                                    status="ready",
                                )
                            )

            # State fixture
            if exp_raw.get("state") is not None:
                state_rel = str(exp_raw["state"])
                spath, serr = _resolve_fixture_path(leaf_dir, state_rel)
                if serr or spath is None:
                    any_missing_expected = True
                    vdiags.append(
                        PackageDiagnostic(
                            code="missing_expected_fixture",
                            message=f"State fixture path invalid for ({req_id}, {vkey}): {serr}",
                            test_id=req_id,
                            variant=vkey,
                            field="expected.state",
                            expected_test_hash=expected_hash,
                            model_error=False,
                        )
                    )
                    evals.append(
                        VariantEvaluationStatus(
                            check_name="expected.state",
                            fixture_path=state_rel,
                            status="incomplete",
                            reason=serr,
                            model_error=False,
                        )
                    )
                else:
                    sdoc, sderr = _load_fixture_document(spath)
                    if sderr or not isinstance(sdoc, dict):
                        any_missing_expected = True
                        vdiags.append(
                            PackageDiagnostic(
                                code="missing_expected_fixture",
                                message=f"State fixture missing/unreadable ({state_rel}) for ({req_id}, {vkey})",
                                test_id=req_id,
                                variant=vkey,
                                field="expected.state",
                                expected_test_hash=expected_hash,
                                model_error=False,
                            )
                        )
                        evals.append(
                            VariantEvaluationStatus(
                                check_name="expected.state",
                                fixture_path=state_rel,
                                status="incomplete",
                                reason=sderr or "not a mapping",
                                model_error=False,
                            )
                        )
                    else:
                        state_data = sdoc
                        evals.append(
                            VariantEvaluationStatus(
                                check_name="expected.state",
                                fixture_path=state_rel,
                                status="ready",
                            )
                        )

            # Final fixture (mandatory for e2e)
            if isinstance(exp_raw.get("final"), dict):
                final_spec = dict(exp_raw["final"])
                facts_rel = final_spec.get("facts")
                final_ok = True
                if facts_rel is not None:
                    fpath, ferr = _resolve_fixture_path(leaf_dir, facts_rel)
                    if ferr or fpath is None:
                        any_missing_expected = True
                        final_ok = False
                        vdiags.append(
                            PackageDiagnostic(
                                code="missing_expected_fixture",
                                message=f"Final facts path invalid for ({req_id}, {vkey}): {ferr}",
                                test_id=req_id,
                                variant=vkey,
                                field="expected.final.facts",
                                expected_test_hash=expected_hash,
                                model_error=False,
                            )
                        )
                    else:
                        fdoc, fderr = _load_fixture_document(fpath)
                        if fderr or not isinstance(fdoc, dict):
                            any_missing_expected = True
                            final_ok = False
                            vdiags.append(
                                PackageDiagnostic(
                                    code="missing_expected_fixture",
                                    message=f"Final facts fixture missing/unreadable ({facts_rel}) for ({req_id}, {vkey})",
                                    test_id=req_id,
                                    variant=vkey,
                                    field="expected.final.facts",
                                    expected_test_hash=expected_hash,
                                    model_error=False,
                                )
                            )
                        else:
                            final_facts = fdoc
                crit_rel = final_spec.get("criteria")
                if crit_rel is not None:
                    crpath, crerr = _resolve_fixture_path(leaf_dir, crit_rel)
                    if crerr or crpath is None:
                        any_missing_expected = True
                        final_ok = False
                        vdiags.append(
                            PackageDiagnostic(
                                code="missing_expected_fixture",
                                message=f"Final criteria path invalid for ({req_id}, {vkey}): {crerr}",
                                test_id=req_id,
                                variant=vkey,
                                field="expected.final.criteria",
                                expected_test_hash=expected_hash,
                                model_error=False,
                            )
                        )
                    else:
                        cdoc, cderr = _load_fixture_document(crpath)
                        if cderr or not isinstance(cdoc, dict):
                            any_missing_expected = True
                            final_ok = False
                            vdiags.append(
                                PackageDiagnostic(
                                    code="missing_expected_fixture",
                                    message=f"Final criteria fixture missing/unreadable ({crit_rel}) for ({req_id}, {vkey})",
                                    test_id=req_id,
                                    variant=vkey,
                                    field="expected.final.criteria",
                                    expected_test_hash=expected_hash,
                                    model_error=False,
                                )
                            )
                        else:
                            final_criteria = cdoc
                evals.append(
                    VariantEvaluationStatus(
                        check_name="expected.final",
                        fixture_path=str(facts_rel or crit_rel or ""),
                        status="ready" if final_ok else "incomplete",
                        reason=None if final_ok else "Missing final facts or criteria fixture",
                        model_error=False,
                    )
                )

            # Optional additional_finals (e.g., confirm + multiple probe replies)
            if isinstance(exp_raw.get("additional_finals"), list):
                for idx, af in enumerate(exp_raw["additional_finals"]):
                    if not isinstance(af, dict):
                        continue
                    af_copy = dict(af)
                    af_ok = True
                    for af_field in ("facts", "criteria"):
                        af_rel = af.get(af_field)
                        if af_rel is None:
                            continue
                        afp, aferr = _resolve_fixture_path(leaf_dir, af_rel)
                        if aferr or afp is None:
                            any_missing_expected = True
                            af_ok = False
                        else:
                            afdoc, afderr = _load_fixture_document(afp)
                            if afderr or not isinstance(afdoc, dict):
                                any_missing_expected = True
                                af_ok = False
                            else:
                                af_copy[f"_{af_field}_data"] = afdoc
                    additional_finals.append(af_copy)
                    if not af_ok:
                        vdiags.append(
                            PackageDiagnostic(
                                code="missing_expected_fixture",
                                message=f"Additional final #{idx} fixture missing for ({req_id}, {vkey})",
                                test_id=req_id,
                                variant=vkey,
                                field=f"expected.additional_finals[{idx}]",
                                expected_test_hash=expected_hash,
                                model_error=False,
                            )
                        )
                        evals.append(
                            VariantEvaluationStatus(
                                check_name=f"expected.additional_finals[{idx}]",
                                fixture_path=str(af.get("facts") or af.get("criteria") or ""),
                                status="incomplete",
                                reason="Missing additional final fixture",
                                model_error=False,
                            )
                        )

        script_raw = vcfg.get("script")
        script_list: list[dict[str, Any]] = []
        if script_raw is not None:
            if isinstance(script_raw, list) and all(isinstance(s, dict) for s in script_raw):
                script_list = [dict(s) for s in script_raw]
            else:
                input_ok = False
                vdiags.append(
                    PackageDiagnostic(
                        code="invalid_script",
                        message=f"Variant {vkey!r} in {req_id} has malformed 'script' (must be list of objects)",
                        test_id=req_id,
                        variant=vkey,
                        field="script",
                        expected_test_hash=expected_hash,
                    )
                )

        req_handles = _extract_handles_from_expected_or_input(input_data, state_data, exp_raw)
        var_executable = (not pkg_fatal) and input_ok and (portion in VALID_PORTIONS)

        loaded_variants[vkey] = LoadedVariant(
            variant=vkey,
            portion=str(portion) if isinstance(portion, str) else "",
            exclude_reason=exclude_reason if isinstance(exclude_reason, str) else None,
            executable=var_executable,
            input_path=str(input_rel) if isinstance(input_rel, str) else None,
            input_data=input_data,
            expected_raw=exp_raw if isinstance(exp_raw, dict) else None,
            expected_action=expected_action,
            metrics=metrics_map,
            metric_data=metric_data,
            diagnostic_metrics=diag_metrics_map,
            diagnostic_metric_data=diag_metric_data,
            state_path=state_rel,
            state_data=state_data,
            final_spec=final_spec,
            final_facts=final_facts,
            final_criteria=final_criteria,
            additional_finals=additional_finals,
            script=script_list,
            chain_path=str(var_chain_path) if isinstance(var_chain_path, str) else None,
            required_handles=req_handles,
            evaluations=evals,
            diagnostics=vdiags,
        )

    # Compute test_hash ONLY when package has no missing files / fatal defects.
    # Per eval-case.md / F02-T12: NEVER fabricate a replacement test_hash from remaining fragments!
    has_missing_input = any(
        d.code in ("missing_input_fixture", "invalid_input_path", "missing_chain_fixture")
        for v in loaded_variants.values()
        for d in v.diagnostics
    )
    computed_hash: str | None = None
    if not pkg_fatal and not any_missing_expected and not has_missing_input:
        computed_hash = compute_test_hash(leaf_dir)

    pkg_executable = (not pkg_fatal) and any(v.executable for v in loaded_variants.values())
    return LoadedPackage(
        test_id=str(cfg_test_id) if isinstance(cfg_test_id, str) else req_id,
        requested_test_id=req_id,
        leaf_dir=leaf_dir,
        kind=kind if isinstance(kind, str) else None,
        role=role if isinstance(role, str) else None,
        codes=codes,
        step=step if type(step) is int else None,
        chain_path=top_chain_path if isinstance(top_chain_path, str) else None,
        variants=loaded_variants,
        computed_test_hash=computed_hash,
        expected_test_hash=expected_hash,
        executable=pkg_executable,
        diagnostics=pkg_diags,
        raw_config=raw_cfg,
        chain_turn_of=raw_cfg.get("chain_turn_of"),
        reporting_group=raw_cfg.get("reporting_group"),
    )


def resolve_chain(
    tests_dir: Path | str,
    test_id: str,
    variant: str = "default",
    *,
    inventory_hashes: Mapping[str, str] | None = None,
) -> ResolvedChain:
    """Resolve all ordered ``{test_id, variant}`` turns of a chain configuration."""
    tests_root = Path(tests_dir).resolve()
    inv_map = inventory_hashes if inventory_hashes is not None else load_inventory_hashes(tests_root)
    pkg = load_test_package(tests_root, test_id, inventory_hashes=inv_map)
    diags: list[PackageDiagnostic] = list(pkg.all_diagnostics)

    if variant not in pkg.variants:
        diags.append(
            PackageDiagnostic(
                code="unknown_chain_variant",
                message=f"Variant {variant!r} not found in chain package {test_id!r}",
                test_id=test_id,
                variant=variant,
                expected_test_hash=pkg.expected_test_hash,
            )
        )
        return ResolvedChain(
            chain_id=test_id,
            variant=variant,
            chain_file=None,
            chain_test_hash=pkg.computed_test_hash or pkg.expected_test_hash,
            diagnostics=diags,
        )

    lvar = pkg.variants[variant]
    chain_rel = lvar.chain_path or pkg.chain_path
    if not chain_rel:
        diags.append(
            PackageDiagnostic(
                code="missing_chain_reference",
                message=f"Chain package ({test_id}, {variant}) has no 'chain' fixture reference",
                test_id=test_id,
                variant=variant,
                expected_test_hash=pkg.expected_test_hash,
            )
        )
        return ResolvedChain(
            chain_id=test_id,
            variant=variant,
            chain_file=None,
            chain_test_hash=pkg.computed_test_hash or pkg.expected_test_hash,
            diagnostics=diags,
        )

    cpath, cerr = _resolve_fixture_path(pkg.leaf_dir, chain_rel)
    if cerr or cpath is None:
        diags.append(
            PackageDiagnostic(
                code="invalid_chain_path",
                message=f"Chain fixture invalid for ({test_id}, {variant}): {cerr}",
                test_id=test_id,
                variant=variant,
            )
        )
        return ResolvedChain(
            chain_id=test_id,
            variant=variant,
            chain_file=chain_rel,
            chain_test_hash=pkg.computed_test_hash or pkg.expected_test_hash,
            diagnostics=diags,
        )

    doc, derr = _load_fixture_document(cpath)
    if derr or not isinstance(doc, list) or not doc:
        diags.append(
            PackageDiagnostic(
                code="invalid_chain_fixture",
                message=f"Chain fixture {chain_rel} must be a non-empty ordered list of {{test_id, variant}} pairs: {derr}",
                test_id=test_id,
                variant=variant,
            )
        )
        return ResolvedChain(
            chain_id=test_id,
            variant=variant,
            chain_file=chain_rel,
            chain_test_hash=pkg.computed_test_hash or pkg.expected_test_hash,
            diagnostics=diags,
        )

    turns: list[ResolvedChainTurn] = []
    for idx, entry in enumerate(doc):
        if not isinstance(entry, dict) or set(entry.keys()) != {"test_id", "variant"}:
            diags.append(
                PackageDiagnostic(
                    code="invalid_chain_pair",
                    message=f"Chain entry #{idx} in ({test_id}, {variant}) must have exact keys {{'test_id', 'variant'}}, got {entry!r}",
                    test_id=test_id,
                    variant=variant,
                )
            )
            continue
        t_id = entry["test_id"]
        t_var = entry["variant"]
        t_pkg = load_test_package(tests_root, str(t_id), inventory_hashes=inv_map)
        if not t_pkg.executable or str(t_var) not in t_pkg.variants:
            diags.append(
                PackageDiagnostic(
                    code="unresolved_chain_turn",
                    message=f"Chain turn #{idx} ({t_id}, {t_var}) could not be resolved as executable",
                    test_id=test_id,
                    variant=variant,
                )
            )
            diags.extend(t_pkg.all_diagnostics)
            continue
        t_lvar = t_pkg.variants[str(t_var)]
        if not t_lvar.executable:
            diags.append(
                PackageDiagnostic(
                    code="non_executable_chain_turn",
                    message=f"Chain turn #{idx} ({t_id}, {t_var}) is not executable",
                    test_id=test_id,
                    variant=variant,
                )
            )
            diags.extend(t_lvar.diagnostics)
            continue
        new_sess = bool(
            isinstance(t_lvar.input_data, dict)
            and (
                t_lvar.input_data.get("new_session") is True
                or (
                    isinstance(t_lvar.input_data.get("session"), dict)
                    and t_lvar.input_data["session"].get("new_session") is True
                )
            )
        )
        turns.append(
            ResolvedChainTurn(
                index=idx,
                test_id=str(t_id),
                variant=str(t_var),
                package=t_pkg,
                loaded_variant=t_lvar,
                script=tuple(t_lvar.script),
                new_session=new_sess,
            )
        )

    return ResolvedChain(
        chain_id=test_id,
        variant=variant,
        chain_file=chain_rel,
        chain_test_hash=pkg.computed_test_hash or pkg.expected_test_hash,
        turns=turns,
        diagnostics=diags,
    )


def _walk_forbidden_keys(obj: Any, forbidden: frozenset[str], prefix: str = "") -> list[str]:
    hits: list[str] = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            loc = f"{prefix}.{k}" if prefix else str(k)
            if k in forbidden:
                hits.append(loc)
            hits.extend(_walk_forbidden_keys(v, forbidden, loc))
    elif isinstance(obj, list):
        for i, item in enumerate(obj):
            hits.extend(_walk_forbidden_keys(item, forbidden, f"{prefix}[{i}]"))
    return hits


def _validate_wire_result(
    result_obj: Any,
    *,
    test_id: str,
    variant: str,
    field_path: str,
    diags: list[PackageDiagnostic],
) -> None:
    if not isinstance(result_obj, dict):
        diags.append(
            PackageDiagnostic(
                code="invalid_handle_result",
                message=f"Handle result at {field_path} must be a JSON object",
                test_id=test_id,
                variant=variant,
                field=field_path,
            )
        )
        return
    if "code" in result_obj:
        try:
            err = HandleError.model_validate(result_obj)
            validate_handle_error(json.loads(err.wire()))
        except (ValidationError, JournalValidationError, ValueError) as exc:
            diags.append(
                PackageDiagnostic(
                    code="invalid_handle_error",
                    message=f"Invalid HandleError at {field_path}: {exc}",
                    test_id=test_id,
                    variant=variant,
                    field=field_path,
                )
            )
    else:
        try:
            obs = Observation.model_validate(result_obj)
            validate_observation_wire(json.loads(obs.wire()))
        except (ValidationError, JournalValidationError, ValueError) as exc:
            diags.append(
                PackageDiagnostic(
                    code="invalid_observation_wire",
                    message=f"Invalid Observation at {field_path}: {exc}",
                    test_id=test_id,
                    variant=variant,
                    field=field_path,
                )
            )


def _validate_handle_call_entry(
    entry: Mapping[str, Any],
    *,
    role: str,
    portion: str,
    server_tags: Sequence[str] | None,
    test_id: str,
    variant: str,
    field_path: str,
    diags: list[PackageDiagnostic],
) -> None:
    call_id = entry.get("call_id")
    if not isinstance(call_id, str) or not call_id.strip():
        diags.append(
            PackageDiagnostic(
                code="missing_call_id",
                message=f"Handle call at {field_path} requires non-empty call_id for U02 linkage",
                test_id=test_id,
                variant=variant,
                field=f"{field_path}.call_id",
            )
        )

    handle_name = entry.get("handle") or entry.get("name")
    args = entry.get("arguments")
    if not isinstance(handle_name, str) or not handle_name.strip():
        diags.append(
            PackageDiagnostic(
                code="missing_handle_name",
                message=f"Handle call at {field_path} missing handle name",
                test_id=test_id,
                variant=variant,
                field=f"{field_path}.handle",
            )
        )
        return
    if not isinstance(args, dict):
        diags.append(
            PackageDiagnostic(
                code="invalid_handle_arguments",
                message=f"Handle call {handle_name!r} at {field_path} must have dict arguments",
                test_id=test_id,
                variant=variant,
                field=f"{field_path}.arguments",
            )
        )
        return

    deliberate_invalid = bool(entry.get("expect_invalid_param") or entry.get("expect_schema_invalid"))
    if handle_name in HANDLES_BY_NAME:
        spec = get_handle(handle_name)
        if not deliberate_invalid:
            try:
                parsed = spec.arguments.model_validate(args)
                parsed_json = spec.arguments.model_validate_json(json.dumps(args, ensure_ascii=False))
                if parsed != parsed_json:
                    raise ValueError("JSON round-trip mismatch")
                sem_err = validate_handle_arguments(handle_name, parsed)
                if sem_err is not None and not (
                    isinstance(entry.get("result"), dict) and entry["result"].get("code") == "invalid-param"
                ):
                    raise ValueError(f"Semantic validation failed: {sem_err.comment}")
            except (ValidationError, ValueError) as exc:
                diags.append(
                    PackageDiagnostic(
                        code="invalid_handle_arguments",
                        message=f"Handle {handle_name!r} arguments failed H01 validation at {field_path}: {exc}",
                        test_id=test_id,
                        variant=variant,
                        field=f"{field_path}.arguments",
                    )
                )
        if server_tags is not None and role == "local":
            allowed_handles = available("local", list(server_tags))
            if handle_name not in allowed_handles and not entry.get("expect_disallowed_handle"):
                diags.append(
                    PackageDiagnostic(
                        code="handle_not_available_for_tags",
                        message=(
                            f"Handle {handle_name!r} at {field_path} is not available for tags {list(server_tags)!r}"
                        ),
                        test_id=test_id,
                        variant=variant,
                        field=f"{field_path}.handle",
                    )
                )
    elif portion == "minimum" and not entry.get("extension_handle"):
        diags.append(
            PackageDiagnostic(
                code="unknown_minimum_handle",
                message=f"Handle {handle_name!r} at {field_path} is not in H01 CATALOG for minimum portion",
                test_id=test_id,
                variant=variant,
                field=f"{field_path}.handle",
            )
        )

    if "result" in entry and entry["result"] is not None:
        _validate_wire_result(
            entry["result"],
            test_id=test_id,
            variant=variant,
            field_path=f"{field_path}.result",
            diags=diags,
        )


def _validate_script_commands(
    script: Sequence[dict[str, Any]],
    *,
    test_id: str,
    variant: str,
    diags: list[PackageDiagnostic],
) -> None:
    for idx, step in enumerate(script):
        wait = step.get("wait")
        reply = step.get("reply")
        if not isinstance(wait, dict):
            diags.append(
                PackageDiagnostic(
                    code="invalid_script_wait",
                    message=f"script[{idx}].wait must be a mapping",
                    test_id=test_id,
                    variant=variant,
                    field=f"script[{idx}].wait",
                )
            )
            continue
        if not isinstance(reply, dict):
            diags.append(
                PackageDiagnostic(
                    code="invalid_script_reply",
                    message=f"script[{idx}].reply must be a mapping",
                    test_id=test_id,
                    variant=variant,
                    field=f"script[{idx}].reply",
                )
            )
            continue

        rkind = reply.get("kind")
        if rkind not in VALID_REPLY_KINDS:
            diags.append(
                PackageDiagnostic(
                    code="invalid_reply_kind",
                    message=f"script[{idx}].reply.kind {rkind!r} invalid (expected one of {sorted(VALID_REPLY_KINDS)})",
                    test_id=test_id,
                    variant=variant,
                    field=f"script[{idx}].reply.kind",
                )
            )
            continue

        if rkind in ("prompt", "reply", "remark"):
            rtext = reply.get("text")
            if not isinstance(rtext, str) or not rtext.strip():
                diags.append(
                    PackageDiagnostic(
                        code="missing_reply_text",
                        message=f"script[{idx}].reply of kind {rkind!r} requires non-empty text",
                        test_id=test_id,
                        variant=variant,
                        field=f"script[{idx}].reply.text",
                    )
                )

        allows = wait.get("allows")
        event = wait.get("event")
        if allows is None and event is None:
            diags.append(
                PackageDiagnostic(
                    code="invalid_script_wait",
                    message=f"script[{idx}].wait must specify 'allows' or 'event'",
                    test_id=test_id,
                    variant=variant,
                    field=f"script[{idx}].wait",
                )
            )
            continue

        if allows is not None and allows not in VALID_WAIT_ALLOWS:
            diags.append(
                PackageDiagnostic(
                    code="invalid_script_wait",
                    message=f"script[{idx}].wait.allows {allows!r} invalid",
                    test_id=test_id,
                    variant=variant,
                    field=f"script[{idx}].wait.allows",
                )
            )
        if event is not None and event not in VALID_WAIT_EVENTS:
            diags.append(
                PackageDiagnostic(
                    code="invalid_script_wait",
                    message=f"script[{idx}].wait.event {event!r} invalid",
                    test_id=test_id,
                    variant=variant,
                    field=f"script[{idx}].wait.event",
                )
            )

        # Cross-check against Group A WAIT_ALLOWED_INPUTS when wait specifies a wait kind
        wait_kind = None
        if event == "card":
            wait_kind = "card"
            rev = wait.get("revision")
            if rev is not None and (type(rev) is not int or rev <= 0):
                diags.append(
                    PackageDiagnostic(
                        code="invalid_card_revision",
                        message=f"script[{idx}].wait.revision must be a positive int, got {rev!r}",
                        test_id=test_id,
                        variant=variant,
                        field=f"script[{idx}].wait.revision",
                    )
                )
        elif event == "question":
            wait_kind = "question"
        elif allows == "prompt":
            wait_kind = "prompt"

        if wait_kind is not None and rkind not in WAIT_ALLOWED_INPUTS[wait_kind]:
            diags.append(
                PackageDiagnostic(
                    code="incompatible_wait_reply",
                    message=(
                        f"script[{idx}] reply.kind={rkind!r} not allowed for wait_kind={wait_kind!r} "
                        f"(allowed: {sorted(WAIT_ALLOWED_INPUTS[wait_kind])})"
                    ),
                    test_id=test_id,
                    variant=variant,
                    field=f"script[{idx}]",
                )
            )


def _validate_role_input(
    role: str,
    portion: str,
    inp: dict[str, Any],
    *,
    test_id: str,
    variant: str,
    diags: list[PackageDiagnostic],
) -> None:
    # 1. Universal leakage check: NO expected/criteria/ssh_key anywhere in role input!
    leaks = _walk_forbidden_keys(inp, FORBIDDEN_INPUT_KEYS)
    for loc in leaks:
        diags.append(
            PackageDiagnostic(
                code="input_data_leakage",
                message=f"Forbidden key leaked into role input at {loc!r}",
                test_id=test_id,
                variant=variant,
                field=f"input.{loc}",
            )
        )

    if role == "orchestrator":
        records = inp.get("records")
        if not isinstance(records, list):
            diags.append(
                PackageDiagnostic(
                    code="missing_orchestrator_records",
                    message="Orchestrator input must contain 'records' list",
                    test_id=test_id,
                    variant=variant,
                    field="input.records",
                )
            )
        else:
            for idx, rec in enumerate(records):
                if not isinstance(rec, dict):
                    diags.append(
                        PackageDiagnostic(
                            code="invalid_orchestrator_record",
                            message=f"Orchestrator record #{idx} must be a dict",
                            test_id=test_id,
                            variant=variant,
                            field=f"input.records[{idx}]",
                        )
                    )
                    continue
                extra_forbidden = set(rec.keys()) & FORBIDDEN_ORCH_RECORD_KEYS
                if extra_forbidden:
                    diags.append(
                        PackageDiagnostic(
                            code="orchestrator_projection_leak",
                            message=f"Orchestrator record #{idx} exposes forbidden fields {sorted(extra_forbidden)}",
                            test_id=test_id,
                            variant=variant,
                            field=f"input.records[{idx}]",
                        )
                    )
                try:
                    proj = project_orchestrator_server(rec)
                    assert isinstance(proj, OrchestratorServerProjection)
                    if set(rec.keys()) != set(proj.to_wire_dict().keys()):
                        extra = set(rec.keys()) - set(proj.to_wire_dict().keys())
                        if extra:
                            diags.append(
                                PackageDiagnostic(
                                    code="orchestrator_projection_extra_fields",
                                    message=f"Orchestrator record #{idx} has non-allowlisted fields {sorted(extra)}",
                                    test_id=test_id,
                                    variant=variant,
                                    field=f"input.records[{idx}]",
                                )
                            )
                except InvalidStateError as exc:
                    diags.append(
                        PackageDiagnostic(
                            code="invalid_orchestrator_projection",
                            message=f"Orchestrator record #{idx} failed A02 projection: {exc}",
                            test_id=test_id,
                            variant=variant,
                            field=f"input.records[{idx}]",
                        )
                    )

        # Validate any prior delegation handle errors attached to orchestrator history
        for hidx, hev in enumerate(inp.get("history") or []):
            if isinstance(hev, dict) and isinstance(hev.get("error"), dict):
                _validate_wire_result(
                    hev["error"],
                    test_id=test_id,
                    variant=variant,
                    field_path=f"input.history[{hidx}].error",
                    diags=diags,
                )

    elif role == "local":
        for bad_k in FORBIDDEN_LOCAL_INPUT_KEYS:
            if bad_k in inp:
                diags.append(
                    PackageDiagnostic(
                        code="local_isolation_leak",
                        message=f"Local agent input must not contain cross-invocation or orchestrator key {bad_k!r}",
                        test_id=test_id,
                        variant=variant,
                        field=f"input.{bad_k}",
                    )
                )
        srv = inp.get("server")
        if not isinstance(srv, dict):
            diags.append(
                PackageDiagnostic(
                    code="missing_local_server",
                    message="Local agent input must contain 'server' full projection",
                    test_id=test_id,
                    variant=variant,
                    field="input.server",
                )
            )
        else:
            try:
                proj_l = project_local_agent_server(srv)
                assert isinstance(proj_l, LocalAgentServerProjection)
                extra = set(srv.keys()) - set(proj_l.to_wire_dict().keys())
                if extra:
                    diags.append(
                        PackageDiagnostic(
                            code="local_projection_extra_fields",
                            message=f"Local server projection exposes non-allowlisted fields {sorted(extra)}",
                            test_id=test_id,
                            variant=variant,
                            field="input.server",
                        )
                    )
            except InvalidStateError as exc:
                diags.append(
                    PackageDiagnostic(
                        code="invalid_local_projection",
                        message=f"Local server failed A02 projection: {exc}",
                        test_id=test_id,
                        variant=variant,
                        field="input.server",
                    )
                )

        tags = inp.get("tags")
        tag_seq = tags if isinstance(tags, list) else None
        for idx, tc in enumerate(inp.get("tool_calls") or []):
            if isinstance(tc, dict):
                _validate_handle_call_entry(
                    tc,
                    role="local",
                    portion=portion,
                    server_tags=tag_seq,
                    test_id=test_id,
                    variant=variant,
                    field_path=f"input.tool_calls[{idx}]",
                    diags=diags,
                )
        for idx, tr in enumerate(inp.get("handle_fixtures") or []):
            if isinstance(tr, dict):
                _validate_handle_call_entry(
                    tr,
                    role="local",
                    portion=portion,
                    server_tags=tag_seq,
                    test_id=test_id,
                    variant=variant,
                    field_path=f"input.handle_fixtures[{idx}]",
                    diags=diags,
                )

    elif role == "inspector":
        form_obj = inp.get("form")
        if not isinstance(form_obj, dict):
            diags.append(
                PackageDiagnostic(
                    code="missing_inspector_form",
                    message="Inspector input must contain 'form' projection",
                    test_id=test_id,
                    variant=variant,
                    field="input.form",
                )
            )
        else:
            try:
                proj_f = project_inspector_form(form_obj)
                assert isinstance(proj_f, InspectorFormProjection)
                extra = set(form_obj.keys()) - set(proj_f.to_wire_dict().keys())
                if extra:
                    diags.append(
                        PackageDiagnostic(
                            code="inspector_form_extra_fields",
                            message=f"Inspector form exposes non-allowlisted fields {sorted(extra)}",
                            test_id=test_id,
                            variant=variant,
                            field="input.form",
                        )
                    )
            except InvalidStateError as exc:
                diags.append(
                    PackageDiagnostic(
                        code="invalid_inspector_form",
                        message=f"Inspector form failed A02 projection: {exc}",
                        test_id=test_id,
                        variant=variant,
                        field="input.form",
                    )
                )
        for idx, tc in enumerate(inp.get("tool_calls") or []):
            if isinstance(tc, dict):
                _validate_handle_call_entry(
                    tc,
                    role="inspector",
                    portion=portion,
                    server_tags=None,
                    test_id=test_id,
                    variant=variant,
                    field_path=f"input.tool_calls[{idx}]",
                    diags=diags,
                )
        for idx, tr in enumerate(inp.get("handle_fixtures") or []):
            if isinstance(tr, dict):
                _validate_handle_call_entry(
                    tr,
                    role="inspector",
                    portion=portion,
                    server_tags=None,
                    test_id=test_id,
                    variant=variant,
                    field_path=f"input.handle_fixtures[{idx}]",
                    diags=diags,
                )

    elif role == "curator":
        for bad_k in FORBIDDEN_CURATOR_INPUT_KEYS:
            if bad_k in inp:
                diags.append(
                    PackageDiagnostic(
                        code="curator_isolation_leak",
                        message=f"Curator input must not expose raw inspector log/secret field {bad_k!r}",
                        test_id=test_id,
                        variant=variant,
                        field=f"input.{bad_k}",
                    )
                )
        art = inp.get("artifact")
        if not isinstance(art, dict):
            diags.append(
                PackageDiagnostic(
                    code="missing_curator_artifact",
                    message="Curator input must contain 'artifact'",
                    test_id=test_id,
                    variant=variant,
                    field="input.artifact",
                )
            )
        else:
            try:
                proj_a = project_inspector_artifact(art)
                assert isinstance(proj_a, InspectorArtifact)
                extra = set(art.keys()) - set(proj_a.to_wire_dict().keys())
                if extra:
                    diags.append(
                        PackageDiagnostic(
                            code="curator_artifact_extra_fields",
                            message=f"Curator artifact exposes non-allowlisted fields {sorted(extra)}",
                            test_id=test_id,
                            variant=variant,
                            field="input.artifact",
                        )
                    )
            except InvalidStateError as exc:
                diags.append(
                    PackageDiagnostic(
                        code="invalid_curator_artifact",
                        message=f"Curator artifact failed A02 validation: {exc}",
                        test_id=test_id,
                        variant=variant,
                        field="input.artifact",
                    )
                )
        others = inp.get("others")
        if not isinstance(others, list):
            diags.append(
                PackageDiagnostic(
                    code="missing_curator_others",
                    message="Curator input must contain 'others' list",
                    test_id=test_id,
                    variant=variant,
                    field="input.others",
                )
            )
        else:
            for idx, other in enumerate(others):
                if not isinstance(other, dict):
                    continue
                bad_o = set(other.keys()) & FORBIDDEN_CURATOR_OTHER_KEYS
                if bad_o:
                    diags.append(
                        PackageDiagnostic(
                            code="curator_other_projection_leak",
                            message=f"Curator neighbor #{idx} exposes forbidden fields {sorted(bad_o)}",
                            test_id=test_id,
                            variant=variant,
                            field=f"input.others[{idx}]",
                        )
                    )
                try:
                    proj_o = project_curator_other(other)
                    assert isinstance(proj_o, CuratorOtherServerProjection)
                    extra = set(other.keys()) - set(proj_o.to_wire_dict().keys())
                    if extra:
                        diags.append(
                            PackageDiagnostic(
                                code="curator_other_extra_fields",
                                message=f"Curator neighbor #{idx} has extra fields {sorted(extra)}",
                                test_id=test_id,
                                variant=variant,
                                field=f"input.others[{idx}]",
                            )
                        )
                except InvalidStateError as exc:
                    diags.append(
                        PackageDiagnostic(
                            code="invalid_curator_other",
                            message=f"Curator neighbor #{idx} failed A02 projection: {exc}",
                            test_id=test_id,
                            variant=variant,
                            field=f"input.others[{idx}]",
                        )
                    )
        # Ensure no raw insp.* calls appear in curator history
        for hidx, hev in enumerate(inp.get("history") or []):
            if isinstance(hev, dict):
                nm = str(hev.get("name") or hev.get("action") or "")
                if nm.startswith("insp.") or nm == "submit":
                    diags.append(
                        PackageDiagnostic(
                            code="curator_inspector_history_leak",
                            message=f"Curator history[{hidx}] leaked inspector call {nm!r}",
                            test_id=test_id,
                            variant=variant,
                            field=f"input.history[{hidx}]",
                        )
                    )


def validate_package_contracts(package: LoadedPackage) -> list[PackageDiagnostic]:
    """Validate an already loaded v0.5 package against Group A, H, U, and eval-case contracts."""
    diags: list[PackageDiagnostic] = list(package.all_diagnostics)
    if not package.executable or package.kind is None:
        return diags

    for vkey, lvar in package.variants.items():
        if not lvar.executable or lvar.input_data is None:
            continue

        # 1. Input contract check by kind/role
        if package.kind == "node-isolate" and package.role is not None:
            _validate_role_input(
                package.role,
                lvar.portion,
                lvar.input_data,
                test_id=package.test_id,
                variant=vkey,
                diags=diags,
            )
        else:
            # e2e / system input checks: no expected/criteria leaked, valid stand/operation
            leaks = _walk_forbidden_keys(lvar.input_data, frozenset({"expected", "criteria", "rubric"}))
            for loc in leaks:
                diags.append(
                    PackageDiagnostic(
                        code="input_data_leakage",
                        message=f"Forbidden expected/criteria key in {package.kind} input at {loc!r}",
                        test_id=package.test_id,
                        variant=vkey,
                        field=f"input.{loc}",
                    )
                )
            if package.kind == "e2e" and lvar.input_data.get("hardware_from_live_inventory") is not True:
                diags.append(
                    PackageDiagnostic(
                        code="missing_live_inventory_flag",
                        message="e2e input must explicitly state hardware_from_live_inventory=true (never hardcoded VM legend)",
                        test_id=package.test_id,
                        variant=vkey,
                        field="input.hardware_from_live_inventory",
                    )
                )

        # 2. Expected contract checks
        # Retired metric check
        all_v_metrics = set(lvar.metrics) | set(lvar.diagnostic_metrics)
        retired_hits = all_v_metrics & RETIRED_METRICS
        if retired_hits:
            diags.append(
                PackageDiagnostic(
                    code="retired_metric_present",
                    message=f"Retired 0.4.1 metric(s) {sorted(retired_hits)} must not appear in 0.5 package",
                    test_id=package.test_id,
                    variant=vkey,
                )
            )

        # Validate expected.action against Group A ROLE_ACTION_SPECS when role is known
        if package.kind == "node-isolate" and package.role and lvar.expected_action:
            agent_role = ROLE_TO_AGENT_ROLE[package.role]
            allowed_role_actions = set(ROLE_ACTION_SPECS[agent_role].keys())
            if lvar.expected_action not in allowed_role_actions and lvar.expected_action != "handle_call":
                diags.append(
                    PackageDiagnostic(
                        code="invalid_expected_action",
                        message=(
                            f"expected.action {lvar.expected_action!r} not in allowed actions "
                            f"{sorted(allowed_role_actions)} for role {package.role!r}"
                        ),
                        test_id=package.test_id,
                        variant=vkey,
                        field="expected.action",
                    )
                )

        # Validate no historical judge blocks leaked into any metric/diagnostic fixture
        for mname, mdoc in list(lvar.metric_data.items()) + list(lvar.diagnostic_metric_data.items()):
            purpose = mdoc.get("purpose")
            if purpose is not None and purpose not in VALID_JUDGE_PURPOSES:
                diags.append(
                    PackageDiagnostic(
                        code="invalid_judge_purpose",
                        message=f"Metric {mname!r} has invalid/historical purpose {purpose!r}",
                        test_id=package.test_id,
                        variant=vkey,
                        field=f"expected.metrics.{mname}.purpose",
                    )
                )
            # Check error code/subcode consistency if specified
            if mdoc.get("error_code") is not None and mdoc["error_code"] not in VALID_HANDLE_ERROR_CODES:
                diags.append(
                    PackageDiagnostic(
                        code="invalid_error_code",
                        message=f"Invalid error_code {mdoc['error_code']!r} in {mname}",
                        test_id=package.test_id,
                        variant=vkey,
                    )
                )
            if mdoc.get("infra_subcode") is not None and mdoc["infra_subcode"] not in VALID_INFRA_SUBCODES:
                diags.append(
                    PackageDiagnostic(
                        code="invalid_infra_subcode",
                        message=f"Invalid infra_subcode {mdoc['infra_subcode']!r} in {mname}",
                        test_id=package.test_id,
                        variant=vkey,
                    )
                )

        # Validate state close_reason and U02 event kinds
        if isinstance(lvar.state_data, dict):
            cr = lvar.state_data.get("closed_reason")
            if isinstance(cr, str) and cr not in VALID_CLOSE_REASONS:
                diags.append(
                    PackageDiagnostic(
                        code="invalid_close_reason",
                        message=f"Invalid U02 closed_reason {cr!r} in expected.state",
                        test_id=package.test_id,
                        variant=vkey,
                        field="expected.state.closed_reason",
                    )
                )
            for ev_k in lvar.state_data.get("expected_journal_events") or []:
                if isinstance(ev_k, str) and ev_k not in VALID_EVENT_KINDS:
                    diags.append(
                        PackageDiagnostic(
                            code="invalid_journal_event_kind",
                            message=f"Invalid U02 event kind {ev_k!r} in expected.state",
                            test_id=package.test_id,
                            variant=vkey,
                            field="expected.state.expected_journal_events",
                        )
                    )

        # For e2e: BOTH expected.state AND expected.final are mandatory and separated!
        if package.kind == "e2e":
            if lvar.state_data is None:
                diags.append(
                    PackageDiagnostic(
                        code="e2e_missing_expected_state",
                        message="e2e variant MUST define expected.state",
                        test_id=package.test_id,
                        variant=vkey,
                        field="expected.state",
                    )
                )
            if lvar.final_spec is None:
                diags.append(
                    PackageDiagnostic(
                        code="e2e_missing_expected_final",
                        message="e2e variant MUST define expected.final separately from expected.state",
                        test_id=package.test_id,
                        variant=vkey,
                        field="expected.final",
                    )
                )
            else:
                f_role = lvar.final_spec.get("role")
                f_kind = lvar.final_spec.get("kind")
                if f_role not in VALID_ROLES:
                    diags.append(
                        PackageDiagnostic(
                            code="invalid_final_role",
                            message=f"expected.final.role {f_role!r} invalid",
                            test_id=package.test_id,
                            variant=vkey,
                            field="expected.final.role",
                        )
                    )
                if f_kind not in VALID_FINAL_KINDS:
                    diags.append(
                        PackageDiagnostic(
                            code="invalid_final_kind",
                            message=f"expected.final.kind {f_kind!r} invalid",
                            test_id=package.test_id,
                            variant=vkey,
                            field="expected.final.kind",
                        )
                    )
                if lvar.final_facts is None:
                    diags.append(
                        PackageDiagnostic(
                            code="missing_final_facts",
                            message="expected.final MUST reference readable facts fixture",
                            test_id=package.test_id,
                            variant=vkey,
                            field="expected.final.facts",
                        )
                    )
                if not lvar.final_spec.get("rubric") and lvar.final_criteria is None:
                    diags.append(
                        PackageDiagnostic(
                            code="missing_final_rubric_or_criteria",
                            message="expected.final MUST specify rubric ID or leaf criteria fixture",
                            test_id=package.test_id,
                            variant=vkey,
                            field="expected.final",
                        )
                    )
                if lvar.state_path and lvar.final_spec.get("facts") == lvar.state_path:
                    diags.append(
                        PackageDiagnostic(
                            code="state_final_not_separated",
                            message="expected.state and expected.final.facts must be separate files",
                            test_id=package.test_id,
                            variant=vkey,
                        )
                    )

        # For system: must have expected.state and MUST NOT have primary model metrics or judge calls
        if package.kind == "system":
            if lvar.state_data is None:
                diags.append(
                    PackageDiagnostic(
                        code="system_missing_expected_state",
                        message="system variant MUST define expected.state",
                        test_id=package.test_id,
                        variant=vkey,
                        field="expected.state",
                    )
                )
            leaked_model_metrics = set(lvar.metrics) & (PRIMARY_RB_METRICS | PRIMARY_JUDGE_METRICS)
            if leaked_model_metrics:
                diags.append(
                    PackageDiagnostic(
                        code="system_has_model_metrics",
                        message=f"system variant must stay outside model shares, found {sorted(leaked_model_metrics)}",
                        test_id=package.test_id,
                        variant=vkey,
                    )
                )
            if lvar.final_spec is not None:
                diags.append(
                    PackageDiagnostic(
                        code="system_has_final_judge",
                        message="system variant must not invoke LLM-judge via expected.final",
                        test_id=package.test_id,
                        variant=vkey,
                    )
                )

        # 3. Script validation
        if lvar.script:
            _validate_script_commands(
                lvar.script, test_id=package.test_id, variant=vkey, diags=diags
            )

    return diags


def _discover_config_test_ids(tests_root: Path) -> list[str]:
    ids: list[str] = []
    for top in ("init", "main", "system", "chain", "holdout"):
        top_dir = tests_root / top
        if not top_dir.is_dir():
            continue
        for cfg in top_dir.rglob("config.yaml"):
            rel = cfg.parent.relative_to(tests_root).as_posix()
            ids.append(rel)
    ids.sort(key=lambda p: p.encode("utf-8"))
    return ids


def _metric_category(metric: str) -> str:
    if metric in PRIMARY_RB_METRICS:
        return "primary_rb"
    if metric in PRIMARY_JUDGE_METRICS:
        return "primary_judge"
    if metric == E2E_STATE_METRIC:
        return "e2e_state"
    if metric == "e2e-composite":
        return "e2e_composite"
    if metric in DIAGNOSTIC_RB_METRICS:
        return "diagnostic_rb"
    if metric in DIAGNOSTIC_JUDGE_METRICS:
        return "diagnostic_judge"
    return "other"


def compute_denominators(
    tests_dir: Path | str,
    *,
    available_handles: Iterable[str] | None = None,
) -> DenominatorReport:
    """Compute pre-run denominators and applicability across the v0.5 release.

    - Explicitly excludes ``kind: system`` from all model quality shares.
    - Separates standalone catalog tests from ``chain`` reports and autonomous ``chain/turns`` leaves.
    - Separates pre-run known leaf/variant denominators from runtime-determined pass rates and
      ``fmt-json``/``fmt-schema`` model-turn counts.
    - When ``available_handles`` is provided, simulates missing e2e handle implementations and
      records ``ExcludedVariant(test_id, variant, portion, exclude_reason, missing_handles)``.
    """
    tests_root = Path(tests_dir).resolve()
    inv_hashes = load_inventory_hashes(tests_root)
    avail_set = frozenset(available_handles) if available_handles is not None else None

    all_ids = _discover_config_test_ids(tests_root)
    by_portion: dict[str, Counter[str]] = defaultdict(Counter)
    metric_leaves: dict[str, dict[str, set[str]]] = defaultdict(lambda: defaultdict(set))
    metric_variants: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    excluded: list[ExcludedVariant] = []
    system_tests: list[tuple[str, str]] = []
    chain_variants: list[tuple[str, str]] = []

    total_active_leaves = 0
    total_active_variants = 0
    catalog_leaves = 0
    catalog_variants = 0
    chain_turn_leaves = 0
    chain_turn_variants = 0

    for tid in all_ids:
        pkg = load_test_package(tests_root, tid, inventory_hashes=inv_hashes)
        total_active_leaves += 1
        total_active_variants += len(pkg.variants)

        if pkg.chain_turn_of:
            chain_turn_leaves += 1
            chain_turn_variants += len(pkg.variants)
            continue

        catalog_leaves += 1
        catalog_variants += len(pkg.variants)

        is_chain = pkg.reporting_group == "chain" or tid.startswith("chain/")
        if is_chain:
            for vkey in pkg.variants:
                chain_variants.append((tid, vkey))
                by_portion["chain"]["variants"] += 1
            by_portion["chain"]["leaves"] += 1
            continue

        seen_portion_leaf: set[str] = set()
        for vkey, lvar in pkg.variants.items():
            if lvar.is_excluded:
                excluded.append(
                    ExcludedVariant(
                        test_id=tid,
                        variant=vkey,
                        portion=lvar.portion,
                        exclude_reason=lvar.exclude_reason or "",
                    )
                )
                continue

            # Simulate missing e2e handle availability if requested (F02-T03)
            if pkg.kind == "e2e" and avail_set is not None and lvar.required_handles:
                missing = tuple(sorted(h for h in lvar.required_handles if h not in avail_set))
                if missing:
                    excluded.append(
                        ExcludedVariant(
                            test_id=tid,
                            variant=vkey,
                            portion=lvar.portion,
                            exclude_reason=(
                                f"Required e2e handle(s) not implemented in target version: {', '.join(missing)}"
                            ),
                            missing_handles=missing,
                        )
                    )
                    continue

            if pkg.kind == "system":
                system_tests.append((tid, vkey))
                by_portion["system"]["variants"] += 1
                if "system" not in seen_portion_leaf:
                    by_portion["system"]["leaves"] += 1
                    seen_portion_leaf.add("system")
                continue

            # Model-scored leaf (node-isolate or e2e) in portion ("minimum" or "1c-db")
            portion = lvar.portion
            by_portion[portion]["variants"] += 1
            if portion not in seen_portion_leaf:
                by_portion[portion]["leaves"] += 1
                seen_portion_leaf.add(portion)
            by_portion[portion][f"variants_{pkg.kind}"] += 1

            if pkg.kind == "node-isolate":
                for mname in lvar.metrics:
                    metric_leaves[portion][mname].add(tid)
                    metric_variants[portion][mname] += 1
                for dmname in lvar.diagnostic_metrics:
                    # Only the 7 official diagnostic metrics form separate diagnostic shares;
                    # field meaning evidence gives per-field evidence without creating a new share.
                    if dmname in DIAGNOSTIC_RB_METRICS or dmname in DIAGNOSTIC_JUDGE_METRICS:
                        metric_leaves[portion][dmname].add(tid)
                        metric_variants[portion][dmname] += 1
            elif pkg.kind == "e2e":
                metric_leaves[portion][E2E_STATE_METRIC].add(tid)
                metric_variants[portion][E2E_STATE_METRIC] += 1
                metric_leaves[portion]["e2e-composite"].add(tid)
                metric_variants[portion]["e2e-composite"] += 1
                # Official diagnostic rubrics on e2e final texts stay in diagnostic shares;
                # node-level link diagnostics (e.g. judge-local-error, judge-orch-task) NEVER
                # enter node-isolate primary denominators (eval-results.md).
                for dmname in lvar.diagnostic_metrics:
                    if dmname in DIAGNOSTIC_JUDGE_METRICS:
                        metric_leaves[portion][dmname].add(tid)
                        metric_variants[portion][dmname] += 1

    by_metric: dict[str, dict[str, MetricDenominator]] = {}
    for portion, mmap in sorted(metric_leaves.items()):
        by_metric[portion] = {}
        for mname, leaf_set in sorted(mmap.items()):
            sorted_leaves = tuple(sorted(leaf_set, key=lambda p: p.encode("utf-8")))
            by_metric[portion][mname] = MetricDenominator(
                metric=mname,
                category=_metric_category(mname),
                portion=portion,
                leaf_count=len(sorted_leaves),
                variant_count=metric_variants[portion][mname],
                leaves=sorted_leaves,
                runtime_determined=False,
            )

    runtime_only = {
        "pass_rates": "Pass rates (numerator / denominator) are determined only during eval execution.",
        "fmt-json": "Denominator equals runtime logical model turns (scope_kind, scope_id, model_call_id) expecting a tool call with a received reply.",
        "fmt-schema": "Denominator equals runtime logical model turns (scope_kind, scope_id, model_call_id) expecting a tool call with a received reply.",
        "conditional_branches": "Observation count for optional conditional branches is determined at runtime.",
    }

    return DenominatorReport(
        release_version=EVAL_FORMAT_VERSION,
        total_active_leaves=total_active_leaves,
        total_active_variants=total_active_variants,
        catalog_leaves=catalog_leaves,
        catalog_variants=catalog_variants,
        chain_turn_leaves=chain_turn_leaves,
        chain_turn_variants=chain_turn_variants,
        by_portion={k: dict(v) for k, v in sorted(by_portion.items())},
        by_metric=by_metric,
        excluded_variants=excluded,
        system_tests=system_tests,
        chain_variants=chain_variants,
        runtime_only_metrics=runtime_only,
    )


def trace_v041_to_v05(
    tests_dir: Path | str,
    *,
    baseline_ref: str | None = "dfce642",
    repo_root: Path | str | None = None,
) -> MigrationTraceReport:
    """Verify full traceability of all 160 original 0.4.1 leaves / 232 variants plus 44 new 0.5 variants."""
    tests_root = Path(tests_dir).resolve()
    mig_path = tests_root / "migration.json"
    issues: list[str] = []
    if not mig_path.is_file():
        return MigrationTraceReport(
            ok=False,
            v041_leaves=0,
            v041_variants=0,
            v05_active_catalog_leaves=0,
            v05_active_catalog_variants=0,
            v05_new_variants=0,
            v05_chain_turn_leaves=0,
            entries=[],
            retired_entries=[],
            new_entries=[],
            issues=[f"Missing migration manifest: {mig_path}"],
        )

    mig = json.loads(mig_path.read_text(encoding="utf-8"))
    inv_hashes = load_inventory_hashes(tests_root)

    entries: list[TraceabilityEntry] = []
    retired: list[TraceabilityEntry] = []
    v041_leaf_set: set[str] = set()
    for row in mig.get("v041_variants", []):
        entry = TraceabilityEntry(
            v041_path=row["v041_path"],
            v041_variant=row["v041_variant"],
            status=row["status"],
            v05_path=row.get("v05_path"),
            v05_variant=row.get("v05_variant"),
            v05_kind=row.get("v05_kind"),
            v05_portion=row.get("v05_portion"),
            exclude_reason=row.get("exclude_reason"),
            notes=row.get("notes", ""),
        )
        v041_leaf_set.add(entry.v041_path)
        entries.append(entry)
        if entry.status == "retired":
            retired.append(entry)
            if entry.v041_path in inv_hashes:
                issues.append(f"Retired leaf {entry.v041_path} must not be active in inventory.jsonl")
        else:
            if not entry.v05_path or entry.v05_path not in inv_hashes:
                issues.append(f"Migrated 0.4.1 leaf missing from 0.5 inventory: {entry.v041_path}")
            else:
                pkg = load_test_package(tests_root, entry.v05_path, inventory_hashes=inv_hashes)
                if entry.v05_variant not in pkg.variants:
                    issues.append(
                        f"Migrated variant ({entry.v05_path}, {entry.v05_variant}) missing from config.yaml"
                    )

    # Check git baseline dfce642 if requested
    if baseline_ref is not None:
        resolved_repo = Path(repo_root).resolve() if repo_root else tests_root.parent
        ls_proc = subprocess.run(
            ["git", "-C", str(resolved_repo), "ls-tree", "-r", "--name-only", baseline_ref, "--", "tests"],
            capture_output=True,
            text=True,
            check=False,
        )
        if ls_proc.returncode == 0:
            git_leaves = {
                rel[len("tests/") : -len("/readme.md")]
                for rel in ls_proc.stdout.splitlines()
                if rel.startswith("tests/")
                and rel.endswith("/readme.md")
                and rel[len("tests/") :].startswith(("init/", "main/", "system/"))
            }
            if git_leaves != v041_leaf_set:
                missing = sorted(git_leaves - v041_leaf_set)
                extra = sorted(v041_leaf_set - git_leaves)
                if missing:
                    issues.append(f"0.4.1 leaves from {baseline_ref} missing in migration.json: {missing}")
                if extra:
                    issues.append(f"Unknown 0.4.1 leaves in migration.json not in {baseline_ref}: {extra}")
        else:
            issues.append(f"Could not inspect baseline git ref {baseline_ref}: {ls_proc.stderr.strip()}")

    new_entries = list(mig.get("v05_new_variants", []))
    for nrow in new_entries:
        np = nrow.get("v05_path")
        nv = nrow.get("v05_variant")
        if not np or np not in inv_hashes:
            issues.append(f"New 0.5 entry missing from inventory.jsonl: {np}")
        else:
            pkg = load_test_package(tests_root, np, inventory_hashes=inv_hashes)
            if nv not in pkg.variants:
                issues.append(f"New 0.5 variant ({np}, {nv}) missing from config.yaml")

    denom = compute_denominators(tests_root)
    return MigrationTraceReport(
        ok=len(issues) == 0,
        v041_leaves=len(v041_leaf_set),
        v041_variants=len(entries),
        v05_active_catalog_leaves=denom.catalog_leaves,
        v05_active_catalog_variants=denom.catalog_variants,
        v05_new_variants=len(new_entries),
        v05_chain_turn_leaves=denom.chain_turn_leaves,
        entries=entries,
        retired_entries=retired,
        new_entries=new_entries,
        issues=issues,
    )


__all__ = [
    "ALL_ACTIVE_METRICS",
    "DIAGNOSTIC_JUDGE_METRICS",
    "DIAGNOSTIC_RB_METRICS",
    "E2E_STATE_METRIC",
    "EVAL_FORMAT_VERSION",
    "FORBIDDEN_INPUT_KEYS",
    "FORMAT_METRICS",
    "IGNORED_FILES",
    "PRIMARY_JUDGE_METRICS",
    "PRIMARY_RB_METRICS",
    "RETIRED_METRICS",
    "VALID_FINAL_KINDS",
    "VALID_JUDGE_PURPOSES",
    "VALID_KINDS",
    "VALID_PORTIONS",
    "VALID_ROLES",
    "DenominatorReport",
    "DuplicateYAMLKeyError",
    "ExcludedVariant",
    "LoadedPackage",
    "LoadedVariant",
    "MetricDenominator",
    "MigrationTraceReport",
    "PackageDiagnostic",
    "ResolvedChain",
    "ResolvedChainTurn",
    "TraceabilityEntry",
    "VariantEvaluationStatus",
    "compute_denominators",
    "compute_test_hash",
    "load_inventory_hashes",
    "load_test_package",
    "load_yaml_strict",
    "resolve_chain",
    "trace_v041_to_v05",
    "validate_package_contracts",
]
