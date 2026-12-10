"""Verification, build, and lookup tooling for the Stackhand eval test tree (E01).

Provides deterministic loading, lookup, clean-directory building, and strict
structural/cross-artifact verification of ``tests/inventory.jsonl``,
``tests/_registry.jsonl``, ``tests/SCENARIOS.md``, ``tests/scenarios.json``,
and leaf ``readme.md`` files for the ``0.4.1`` slice.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import re
import subprocess
import sys
from collections import Counter, defaultdict
from collections.abc import Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from stackhand.eval.package import (
    EVAL_FORMAT_VERSION,
    IGNORED_FILES,
    compute_test_hash,
    load_test_package,
)

SLICE_041 = "0.4.1"
SLICE_05 = EVAL_FORMAT_VERSION
VALID_SLICES = frozenset({SLICE_041, SLICE_05})
VALID_KINDS = frozenset({"node-isolate", "e2e", "system"})
VALID_ROLES = frozenset({"inspector", "curator", "orchestrator", "local"})
VALID_PRELIMINARY_PORTIONS = frozenset(
    {"minimum", "1c-db", "system", "deferred", "removed", "extension-2"}
)
VALID_PORTIONS = frozenset({"minimum", "1c-db", "system"})
VALID_CODE_PREFIXES = ("MR-", "IN-", "X-", "SYS")


@dataclass(frozen=True)
class VariantEntry:
    """Metadata and migration annotation for one ``(path, variant_key)`` pair."""

    key: str
    design_section: str
    preliminary_portion: str
    included: bool
    reason: str
    portion: str | None = None
    exclude_reason: str | None = None


@dataclass(frozen=True)
class InventoryRecord:
    """Single leaf record in ``tests/inventory.jsonl``."""

    slice: str
    path: str
    kind: str
    title: str
    codes: tuple[str, ...]
    expected: str
    rationale: str
    variants: tuple[VariantEntry, ...]
    role: str | None = None
    step: int | None = None
    test_hash: str | None = None
    chain: str | None = None
    chain_turn_of: str | None = None
    reporting_group: str | None = None


@dataclass(frozen=True)
class RegistryEntry:
    """Single ``(path, code)`` link row in ``tests/_registry.jsonl``."""

    code: str
    path: str
    title: str
    kind: str
    step: int | None = None


@dataclass(frozen=True)
class VerificationIssue:
    """Single defect detected by :func:`verify_eval_tree`."""

    issue_type: str
    message: str
    path: str | None = None
    code: str | None = None
    variant: str | None = None


@dataclass
class VerificationReport:
    """Result of verifying an eval tree."""

    ok: bool
    tests_dir: str
    issues: list[VerificationIssue] = field(default_factory=list)
    stats: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "tests_dir": self.tests_dir,
            "stats": self.stats,
            "issues": [asdict(i) for i in self.issues],
        }


def _is_valid_code_format(code: str) -> bool:
    if code == "SYS":
        return True
    return code.startswith(("MR-", "IN-", "X-")) and len(code) > 2


def _parse_variant(raw: Any) -> VariantEntry:
    if not isinstance(raw, dict):
        raise TypeError(f"Variant entry must be an object, got {type(raw).__name__}")
    return VariantEntry(
        key=str(raw.get("key", "")),
        design_section=str(raw.get("design_section", "")),
        preliminary_portion=str(raw.get("preliminary_portion", "")),
        included=raw.get("included") if isinstance(raw.get("included"), bool) else False,
        reason=str(raw.get("reason", "")),
        portion=raw.get("portion") if isinstance(raw.get("portion"), str) else None,
        exclude_reason=raw.get("exclude_reason") if isinstance(raw.get("exclude_reason"), str) else None,
    )


def _parse_inventory_record(raw: dict[str, Any]) -> InventoryRecord:
    variants_raw = raw.get("variants")
    if not isinstance(variants_raw, list):
        raise TypeError(f"Invalid variants list for path {raw.get('path')!r}")
    codes_raw = raw.get("codes")
    if not isinstance(codes_raw, list):
        raise TypeError(f"Invalid codes list for path {raw.get('path')!r}")
    return InventoryRecord(
        slice=str(raw.get("slice", "")),
        path=str(raw.get("path", "")),
        kind=str(raw.get("kind", "")),
        role=raw.get("role"),
        title=str(raw.get("title", "")),
        codes=tuple(str(c) for c in codes_raw),
        step=raw.get("step"),
        expected=str(raw.get("expected", "")),
        rationale=str(raw.get("rationale", "")),
        variants=tuple(_parse_variant(v) for v in variants_raw),
        test_hash=raw.get("test_hash") if isinstance(raw.get("test_hash"), str) else None,
        chain=raw.get("chain") if isinstance(raw.get("chain"), str) else None,
        chain_turn_of=raw.get("chain_turn_of") if isinstance(raw.get("chain_turn_of"), str) else None,
        reporting_group=raw.get("reporting_group") if isinstance(raw.get("reporting_group"), str) else None,
    )


def load_inventory(tests_dir: Path | str) -> list[InventoryRecord]:
    """Load all leaf records from ``<tests_dir>/inventory.jsonl``."""
    inv_path = Path(tests_dir) / "inventory.jsonl"
    records: list[InventoryRecord] = []
    with inv_path.open(encoding="utf-8") as fh:
        for lineno, line in enumerate(fh, start=1):
            stripped = line.strip()
            if not stripped:
                continue
            try:
                raw = json.loads(stripped)
            except json.JSONDecodeError as exc:
                raise ValueError(f"Invalid JSON in {inv_path}:{lineno}: {exc}") from exc
            if not isinstance(raw, dict):
                raise TypeError(f"Expected JSON object in {inv_path}:{lineno}")
            records.append(_parse_inventory_record(raw))
    return records


def load_registry(tests_dir: Path | str) -> list[RegistryEntry]:
    """Load all ``(path, code)`` link rows from ``<tests_dir>/_registry.jsonl``."""
    reg_path = Path(tests_dir) / "_registry.jsonl"
    entries: list[RegistryEntry] = []
    with reg_path.open(encoding="utf-8") as fh:
        for lineno, line in enumerate(fh, start=1):
            stripped = line.strip()
            if not stripped:
                continue
            try:
                raw = json.loads(stripped)
            except json.JSONDecodeError as exc:
                raise ValueError(f"Invalid JSON in {reg_path}:{lineno}: {exc}") from exc
            if not isinstance(raw, dict):
                raise TypeError(f"Expected JSON object in {reg_path}:{lineno}")
            entries.append(
                RegistryEntry(
                    code=str(raw["code"]),
                    path=str(raw["path"]),
                    title=str(raw["title"]),
                    kind=str(raw["kind"]),
                    step=raw.get("step"),
                )
            )
    return entries


def _resolve_records(
    source: Path | str | Sequence[InventoryRecord],
) -> Sequence[InventoryRecord]:
    if isinstance(source, (str, Path)):
        return load_inventory(source)
    return source


def lookup_by_path(
    source: Path | str | Sequence[InventoryRecord], path: str
) -> InventoryRecord | None:
    """Return the unique :class:`InventoryRecord` matching ``path`` (POSIX relative to ``tests/``)."""
    normalized = path.strip("/")
    for record in _resolve_records(source):
        if record.path == normalized:
            return record
    return None


def lookup_by_code(
    source: Path | str | Sequence[InventoryRecord], code: str
) -> list[InventoryRecord]:
    """Return all :class:`InventoryRecord` leaves linked to scenario ``code``."""
    target = code.strip()
    return [record for record in _resolve_records(source) if target in record.codes]


def build_eval_tree(
    out_dir: Path | str,
    *,
    generator_dir: Path | str | None = None,
    python_executable: str | None = None,
) -> Path:
    """Build the eval tree into a fresh empty ``out_dir`` using ``tests/_generator/build.py``."""
    out_path = Path(out_dir).resolve()
    if out_path.exists():
        if not out_path.is_dir():
            raise ValueError(f"Output path exists and is not a directory: {out_path}")
        if any(p.name not in IGNORED_FILES for p in out_path.iterdir()):
            raise ValueError(
                f"Output directory is not empty: {out_path}. "
                "Every build MUST target a new empty directory."
            )
    else:
        out_path.mkdir(parents=True, exist_ok=True)

    if generator_dir is None:
        gen_path = Path(__file__).resolve().parents[2] / "tests" / "_generator"
    else:
        gen_path = Path(generator_dir).resolve()
    build_script = gen_path / "build.py"
    if not build_script.is_file():
        raise FileNotFoundError(f"Generator build script not found: {build_script}")

    py = python_executable or sys.executable
    subprocess.run([py, str(build_script), str(out_path)], check=True)
    return out_path


def _discover_leaf_dirs(tests_root: Path) -> set[str]:
    leaves: set[str] = set()
    for top in ("init", "main", "system", "chain"):
        top_dir = tests_root / top
        if not top_dir.is_dir():
            continue
        for fname in ("config.yaml", "readme.md"):
            for marker in top_dir.rglob(fname):
                rel_parts = marker.relative_to(tests_root).parts
                if any(part in IGNORED_FILES for part in rel_parts):
                    continue
                rel_dir = marker.parent.relative_to(tests_root).as_posix()
                leaves.add(rel_dir)
    return leaves


def _load_generator_variant_meta(tests_root: Path) -> dict[str, list[dict[str, Any]]] | None:
    meta_path = tests_root / "_generator" / "inventory_meta.py"
    if not meta_path.is_file():
        return None
    spec = importlib.util.spec_from_file_location("_stackhand_inv_meta", meta_path)
    if spec is None or spec.loader is None:
        return None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    variants_by_path = getattr(module, "VARIANTS_BY_PATH", None)
    if isinstance(variants_by_path, dict):
        return variants_by_path
    return None


def _extract_explicit_readme_variants(readme_text: str) -> list[str]:
    """Extract explicitly labeled variants ('Вариант X' or '1. A —') from a leaf readme."""
    sections: dict[str, list[str]] = {}
    current: str | None = None
    for line in readme_text.splitlines():
        if line.startswith("## "):
            current = line[3:].strip()
            sections[current] = []
        elif current is not None:
            sections[current].append(line)

    vhod = "\n".join(sections.get("Вход", []))
    scen = "\n".join(sections.get("Сценарий", []))

    for text in (vhod, scen):
        found: list[str] = []
        for match in re.finditer(
            r"(?m)^(?:-\s*|\d+\.\s*)?(?:\*\*)?Вариант\s+([A-Z0-9]+)(?:\*\*)?(?:\s*[—:(–-]|\s|$)",
            text,
        ):
            key = match.group(1)
            if key not in found:
                found.append(key)
        if len(found) >= 2:
            return found

    for text in (scen, vhod):
        found = []
        for match in re.finditer(r"(?m)^\d+\.\s+([A-Z])\s*(?:—|\()", text):
            key = match.group(1)
            if key not in found:
                found.append(key)
        if len(found) >= 2:
            return found

    return []


def _extract_readme_codes(readme_text: str) -> list[str]:
    for line in readme_text.splitlines()[:8]:
        if line.startswith("Сценарий плана:"):
            return re.findall(r"\*\*([A-Z]+(?:-[A-Za-z0-9]+)?)\*\*", line)
    return []


def _extract_readme_sections(readme_text: str) -> dict[str, str]:
    sections: dict[str, list[str]] = {}
    current: str | None = None
    for line in readme_text.splitlines():
        if line.startswith("## "):
            current = line[3:].strip()
            sections[current] = []
        elif current is not None:
            sections[current].append(line)
    return {k: "\n".join(v).strip() for k, v in sections.items()}


def _verify_against_git_baseline(
    tests_root: Path,
    leaf_dirs: set[str],
    baseline_ref: str,
    repo_root: Path,
    issues: list[VerificationIssue],
    *,
    is_v05: bool = False,
) -> None:
    ls_proc = subprocess.run(
        ["git", "-C", str(repo_root), "ls-tree", "-r", "--name-only", baseline_ref, "--", "tests"],
        capture_output=True,
        text=True,
        check=False,
    )
    if ls_proc.returncode != 0:
        issues.append(
            VerificationIssue(
                issue_type="baseline_git_error",
                message=f"Could not inspect git baseline {baseline_ref}: {ls_proc.stderr.strip()}",
            )
        )
        return

    baseline_leaves: set[str] = set()
    for rel in ls_proc.stdout.splitlines():
        if rel.startswith("tests/") and rel.endswith("/readme.md"):
            leaf = rel[len("tests/") : -len("/readme.md")]
            if leaf.startswith(("init/", "main/", "system/")):
                baseline_leaves.add(leaf)

    if is_v05:
        mig_path = tests_root / "migration.json"
        retired_paths: set[str] = set()
        if mig_path.is_file():
            mig = json.loads(mig_path.read_text(encoding="utf-8"))
            for row in mig.get("v041_variants", []):
                if row.get("status") == "retired":
                    retired_paths.add(row["v041_path"])
        else:
            issues.append(
                VerificationIssue(
                    issue_type="missing_migration_manifest",
                    path="migration.json",
                    message="v0.5 tests tree requires migration.json for baseline traceability",
                )
            )
        accounted = leaf_dirs | retired_paths
        for missing_leaf in sorted(baseline_leaves - accounted):
            issues.append(
                VerificationIssue(
                    issue_type="baseline_missing_leaf",
                    path=missing_leaf,
                    message=f"Leaf from {baseline_ref} is neither active nor explicitly retired in 0.5: {missing_leaf}",
                )
            )
        for retired_still_active in sorted(retired_paths & leaf_dirs):
            issues.append(
                VerificationIssue(
                    issue_type="retired_leaf_active",
                    path=retired_still_active,
                    message=f"Retired 0.4.1 leaf must not remain active in 0.5: {retired_still_active}",
                )
            )
        return

    for missing_leaf in sorted(baseline_leaves - leaf_dirs):
        issues.append(
            VerificationIssue(
                issue_type="baseline_missing_leaf",
                path=missing_leaf,
                message=f"Leaf present in baseline {baseline_ref} is missing from tests tree: {missing_leaf}",
            )
        )
    for extra_leaf in sorted(leaf_dirs - baseline_leaves):
        issues.append(
            VerificationIssue(
                issue_type="baseline_extra_leaf",
                path=extra_leaf,
                message=f"Unexpected leaf not in baseline {baseline_ref}: {extra_leaf}",
            )
        )

    for leaf in sorted(baseline_leaves & leaf_dirs):
        show_proc = subprocess.run(
            ["git", "-C", str(repo_root), "show", f"{baseline_ref}:tests/{leaf}/readme.md"],
            capture_output=True,
            text=True,
            check=False,
        )
        if show_proc.returncode != 0:
            issues.append(
                VerificationIssue(
                    issue_type="baseline_git_error",
                    path=leaf,
                    message=f"Could not read baseline readme for {leaf}",
                )
            )
            continue
        base_secs = _extract_readme_sections(show_proc.stdout)
        cur_secs = _extract_readme_sections((tests_root / leaf / "readme.md").read_text(encoding="utf-8"))
        for sec_name in ("Ожидаемое поведение", "Эталон", "Основания"):
            if base_secs.get(sec_name) != cur_secs.get(sec_name):
                issues.append(
                    VerificationIssue(
                        issue_type="baseline_content_mismatch",
                        path=leaf,
                        message=f"Section {sec_name!r} of {leaf}/readme.md differs from {baseline_ref}",
                    )
                )


def verify_eval_tree(
    tests_dir: Path | str,
    *,
    baseline_ref: str | None = None,
    repo_root: Path | str | None = None,
) -> VerificationReport:
    """Verify full integrity and cross-artifact consistency of ``tests_dir``.

    Detects:
    - Missing or duplicate leaves (including uncoded leaves)
    - Missing, duplicate, or incomplete variant annotations
    - Duplicate ``(path, code)`` links, uncoded leaves leaked into ``_registry.jsonl``,
      or missing registry links
    - Mismatches across ``inventory.jsonl``, ``_registry.jsonl``, ``scenarios.json``,
      ``SCENARIOS.md``, and leaf ``readme.md`` files
    - Optional drift against a git baseline ref (e.g., ``dfce642``)
    """
    tests_root = Path(tests_dir).resolve()
    issues: list[VerificationIssue] = []

    inv_path = tests_root / "inventory.jsonl"
    reg_path = tests_root / "_registry.jsonl"
    scenarios_json_path = tests_root / "scenarios.json"
    scenarios_md_path = tests_root / "SCENARIOS.md"

    for required_file in (inv_path, reg_path, scenarios_json_path, scenarios_md_path):
        if not required_file.is_file():
            issues.append(
                VerificationIssue(
                    issue_type="missing_artifact",
                    path=required_file.name,
                    message=f"Required eval artifact is missing: {required_file.name}",
                )
            )
    if issues:
        return VerificationReport(ok=False, tests_dir=str(tests_root), issues=issues)

    # 1. Parse raw inventory.jsonl so we can catch exact malformed/missing fields per variant
    raw_records: list[dict[str, Any]] = []
    with inv_path.open(encoding="utf-8") as fh:
        for lineno, line in enumerate(fh, start=1):
            stripped = line.strip()
            if not stripped:
                continue
            try:
                obj = json.loads(stripped)
            except json.JSONDecodeError as exc:
                issues.append(
                    VerificationIssue(
                        issue_type="invalid_json",
                        path=f"inventory.jsonl:{lineno}",
                        message=f"Invalid JSON in inventory.jsonl line {lineno}: {exc}",
                    )
                )
                continue
            if not isinstance(obj, dict):
                issues.append(
                    VerificationIssue(
                        issue_type="invalid_record",
                        path=f"inventory.jsonl:{lineno}",
                        message=f"Expected JSON object in inventory.jsonl line {lineno}",
                    )
                )
                continue
            raw_records.append(obj)

    # Check UTF-8 sort order and unique paths in inventory.jsonl
    inv_by_path: dict[str, dict[str, Any]] = {}
    ordered_paths: list[str] = []
    for raw in raw_records:
        path = raw.get("path")
        if not isinstance(path, str) or not path:
            issues.append(
                VerificationIssue(
                    issue_type="missing_field",
                    message="Inventory record is missing a valid 'path'",
                )
            )
            continue
        ordered_paths.append(path)
        if path in inv_by_path:
            issues.append(
                VerificationIssue(
                    issue_type="duplicate_inventory_path",
                    path=path,
                    message=f"Duplicate path in inventory.jsonl: {path}",
                )
            )
        else:
            inv_by_path[path] = raw

    if ordered_paths != sorted(ordered_paths, key=lambda p: p.encode("utf-8")):
        issues.append(
            VerificationIssue(
                issue_type="inventory_unsorted",
                path="inventory.jsonl",
                message="inventory.jsonl is not sorted deterministically by UTF-8 path",
            )
        )

    # 2. Discover leaf directories on disk and cross-check with inventory.jsonl
    disk_leaves = _discover_leaf_dirs(tests_root)
    for missing_in_inv in sorted(disk_leaves - set(inv_by_path)):
        issues.append(
            VerificationIssue(
                issue_type="missing_inventory_leaf",
                path=missing_in_inv,
                message=f"Leaf directory exists on disk but is missing from inventory.jsonl: {missing_in_inv}",
            )
        )
    for missing_on_disk in sorted(set(inv_by_path) - disk_leaves):
        issues.append(
            VerificationIssue(
                issue_type="missing_leaf_directory",
                path=missing_on_disk,
                message=f"Leaf path listed in inventory.jsonl does not exist on disk: {missing_on_disk}",
            )
        )

    detected_slices = {str(r.get("slice", "")) for r in raw_records if isinstance(r, dict)}
    is_v05 = detected_slices == {SLICE_05}

    # Load generator variant metadata if present inside tests_dir
    gen_variant_meta = _load_generator_variant_meta(tests_root)
    if gen_variant_meta is not None:
        retired_in_meta = {
            p
            for p, vs in gen_variant_meta.items()
            if vs and all(v.get("preliminary_portion") == "removed" for v in vs)
        }
        expected_meta_leaves = set(gen_variant_meta) - (retired_in_meta if is_v05 else set())
        for missing_meta_leaf in sorted(expected_meta_leaves - set(inv_by_path)):
            issues.append(
                VerificationIssue(
                    issue_type="missing_inventory_leaf",
                    path=missing_meta_leaf,
                    message=f"Leaf declared in _generator/inventory_meta.py is missing from inventory.jsonl: {missing_meta_leaf}",
                )
            )

    # 3. Validate each leaf record & its variants
    inv_links: dict[tuple[str, str], dict[str, Any]] = {}
    for path, raw in inv_by_path.items():
        rec_slice = raw.get("slice")
        if rec_slice not in VALID_SLICES or (is_v05 and rec_slice != SLICE_05):
            issues.append(
                VerificationIssue(
                    issue_type="invalid_slice",
                    path=path,
                    message=f"Expected slice in {sorted(VALID_SLICES)}, got {rec_slice!r}",
                )
            )
        kind = raw.get("kind")
        if kind not in VALID_KINDS:
            issues.append(
                VerificationIssue(
                    issue_type="invalid_kind",
                    path=path,
                    message=f"Invalid kind {kind!r} for {path}",
                )
            )
        role = raw.get("role")
        if kind == "node-isolate":
            if role not in VALID_ROLES:
                issues.append(
                    VerificationIssue(
                        issue_type="invalid_role",
                        path=path,
                        message=f"node-isolate leaf {path} requires valid role, got {role!r}",
                    )
                )
        elif role is not None:
            issues.append(
                VerificationIssue(
                    issue_type="unexpected_role",
                    path=path,
                    message=f"Non-node-isolate leaf {path} must not define role {role!r}",
                )
            )

        for str_field in ("title", "expected", "rationale"):
            val = raw.get(str_field)
            if not isinstance(val, str) or not val.strip():
                issues.append(
                    VerificationIssue(
                        issue_type="missing_field",
                        path=path,
                        message=f"Missing or empty required field {str_field!r} for {path}",
                    )
                )

        if "step" in raw and raw["step"] is not None:
            step_val = raw["step"]
            if not isinstance(step_val, int) or isinstance(step_val, bool) or step_val <= 0:
                issues.append(
                    VerificationIssue(
                        issue_type="invalid_step",
                        path=path,
                        message=f"Invalid step value {step_val!r} for {path}",
                    )
                )

        codes = raw.get("codes")
        if not isinstance(codes, list):
            issues.append(
                VerificationIssue(
                    issue_type="invalid_codes",
                    path=path,
                    message=f"Field 'codes' must be a list for {path}",
                )
            )
            codes = []
        seen_leaf_codes: set[str] = set()
        for code in codes:
            if not isinstance(code, str) or not _is_valid_code_format(code):
                issues.append(
                    VerificationIssue(
                        issue_type="invalid_code",
                        path=path,
                        code=str(code),
                        message=f"Invalid scenario code {code!r} on {path}",
                    )
                )
                continue
            if code in seen_leaf_codes:
                issues.append(
                    VerificationIssue(
                        issue_type="duplicate_inventory_code",
                        path=path,
                        code=code,
                        message=f"Duplicate code {code!r} in inventory.jsonl for {path}",
                    )
                )
            seen_leaf_codes.add(code)
            inv_links[(path, code)] = raw

        # Validate variants
        variants = raw.get("variants")
        if not isinstance(variants, list) or not variants:
            issues.append(
                VerificationIssue(
                    issue_type="missing_variants",
                    path=path,
                    message=f"Leaf {path} has missing or empty 'variants' list",
                )
            )
            variants = []

        seen_vkeys: set[str] = set()
        for idx, var in enumerate(variants):
            if not isinstance(var, dict):
                issues.append(
                    VerificationIssue(
                        issue_type="invalid_variant",
                        path=path,
                        variant=str(idx),
                        message=f"Variant #{idx} on {path} is not a JSON object",
                    )
                )
                continue
            vkey = var.get("key")
            if not isinstance(vkey, str) or not vkey.strip():
                issues.append(
                    VerificationIssue(
                        issue_type="invalid_variant_annotation",
                        path=path,
                        variant=str(vkey) if vkey is not None else f"#{idx}",
                        message=f"Variant #{idx} on {path} is missing a valid 'key'",
                    )
                )
                continue
            if vkey in seen_vkeys:
                issues.append(
                    VerificationIssue(
                        issue_type="duplicate_variant",
                        path=path,
                        variant=vkey,
                        message=f"Duplicate variant key {vkey!r} on {path}",
                    )
                )
            seen_vkeys.add(vkey)

            for req_vfield in ("design_section", "preliminary_portion", "reason"):
                vval = var.get(req_vfield)
                if not isinstance(vval, str) or not vval.strip():
                    issues.append(
                        VerificationIssue(
                            issue_type="missing_variant_annotation",
                            path=path,
                            variant=vkey,
                            message=f"Variant {vkey!r} on {path} is missing non-empty {req_vfield!r}",
                        )
                    )
            portion = var.get("preliminary_portion")
            if isinstance(portion, str) and portion not in VALID_PRELIMINARY_PORTIONS:
                issues.append(
                    VerificationIssue(
                        issue_type="invalid_variant_portion",
                        path=path,
                        variant=vkey,
                        message=f"Variant {vkey!r} on {path} has invalid preliminary_portion {portion!r}",
                    )
                )
            if not isinstance(var.get("included"), bool):
                issues.append(
                    VerificationIssue(
                        issue_type="missing_variant_annotation",
                        path=path,
                        variant=vkey,
                        message=f"Variant {vkey!r} on {path} must have boolean 'included'",
                    )
                )

        # Cross-check v0.5 executable package, config.yaml, and contract test_hash
        if is_v05:
            rec_hash = raw.get("test_hash")
            leaf_path = tests_root / path
            cfg_file = leaf_path / "config.yaml"
            if not cfg_file.is_file():
                issues.append(
                    VerificationIssue(
                        issue_type="missing_config_yaml",
                        path=path,
                        message=f"v0.5 leaf {path} is missing config.yaml",
                    )
                )
            else:
                computed_hash = compute_test_hash(leaf_path)
                if not isinstance(rec_hash, str) or len(rec_hash) != 64:
                    issues.append(
                        VerificationIssue(
                            issue_type="missing_test_hash",
                            path=path,
                            message=f"v0.5 inventory record {path} missing valid 64-char test_hash",
                        )
                    )
                elif rec_hash != computed_hash:
                    issues.append(
                        VerificationIssue(
                            issue_type="test_hash_mismatch",
                            path=path,
                            message=f"inventory.jsonl test_hash ({rec_hash}) != computed ({computed_hash}) for {path}",
                        )
                    )
                pkg = load_test_package(tests_root, path, inventory_hashes={path: computed_hash})
                if not pkg.executable:
                    issues.append(
                        VerificationIssue(
                            issue_type="invalid_v05_package",
                            path=path,
                            message=f"v0.5 package {path} is not executable: {pkg.all_diagnostics}",
                        )
                    )
                else:
                    cfg_vkeys = set(pkg.variants.keys())
                    for missing_vk in sorted(cfg_vkeys - seen_vkeys):
                        issues.append(
                            VerificationIssue(
                                issue_type="missing_variant",
                                path=path,
                                variant=missing_vk,
                                message=f"Variant {missing_vk!r} in {path}/config.yaml is missing from inventory.jsonl",
                            )
                        )
                    for extra_vk in sorted(seen_vkeys - cfg_vkeys):
                        issues.append(
                            VerificationIssue(
                                issue_type="unexpected_variant",
                                path=path,
                                variant=extra_vk,
                                message=f"Variant {extra_vk!r} in inventory.jsonl is missing from {path}/config.yaml",
                            )
                        )

        # Cross-check leaf readme.md codes and explicit variant labels
        readme_file = tests_root / path / "readme.md"
        if readme_file.is_file():
            readme_text = readme_file.read_text(encoding="utf-8")
            readme_codes = _extract_readme_codes(readme_text)
            if readme_codes != codes:
                for extra_c in set(readme_codes) - set(codes):
                    issues.append(
                        VerificationIssue(
                            issue_type="readme_code_mismatch",
                            path=path,
                            code=extra_c,
                            message=f"Code {extra_c!r} in {path}/readme.md missing from inventory.jsonl",
                        )
                    )
                for extra_c in set(codes) - set(readme_codes):
                    issues.append(
                        VerificationIssue(
                            issue_type="readme_code_mismatch",
                            path=path,
                            code=extra_c,
                            message=f"Code {extra_c!r} in inventory.jsonl missing from {path}/readme.md",
                        )
                    )
            explicit_vars = _extract_explicit_readme_variants(readme_text)
            for req_vkey in explicit_vars:
                if req_vkey not in seen_vkeys:
                    issues.append(
                        VerificationIssue(
                            issue_type="missing_variant",
                            path=path,
                            variant=req_vkey,
                            message=f"Variant {req_vkey!r} declared in {path}/readme.md is missing from inventory.jsonl",
                        )
                    )

        # Cross-check against _generator/inventory_meta.py when available
        if gen_variant_meta is not None and path in gen_variant_meta:
            expected_vkeys = [v["key"] for v in gen_variant_meta[path]]
            for exp_vkey in expected_vkeys:
                already_reported = any(
                    i.issue_type == "missing_variant" and i.path == path and i.variant == exp_vkey
                    for i in issues
                )
                if exp_vkey not in seen_vkeys and not already_reported:
                    issues.append(
                        VerificationIssue(
                            issue_type="missing_variant",
                            path=path,
                            variant=exp_vkey,
                            message=f"Variant {exp_vkey!r} defined in _generator/inventory_meta.py is missing from inventory.jsonl for {path}",
                        )
                    )
            for extra_vkey in sorted(seen_vkeys - set(expected_vkeys)):
                issues.append(
                    VerificationIssue(
                        issue_type="unexpected_variant",
                        path=path,
                        variant=extra_vkey,
                        message=f"Unexpected variant {extra_vkey!r} in inventory.jsonl not present in _generator/inventory_meta.py for {path}",
                    )
                )

    # 4. Validate _registry.jsonl and cross-check with inventory.jsonl
    reg_entries: list[RegistryEntry] = []
    reg_link_counts: Counter[tuple[str, str]] = Counter()
    with reg_path.open(encoding="utf-8") as fh:
        for lineno, line in enumerate(fh, start=1):
            stripped = line.strip()
            if not stripped:
                continue
            try:
                raw_row = json.loads(stripped)
            except json.JSONDecodeError as exc:
                issues.append(
                    VerificationIssue(
                        issue_type="invalid_json",
                        path=f"_registry.jsonl:{lineno}",
                        message=f"Invalid JSON in _registry.jsonl line {lineno}: {exc}",
                    )
                )
                continue
            row = RegistryEntry(
                code=str(raw_row.get("code", "")),
                path=str(raw_row.get("path", "")),
                title=str(raw_row.get("title", "")),
                kind=str(raw_row.get("kind", "")),
                step=raw_row.get("step"),
            )
            reg_entries.append(row)
            key = (row.path, row.code)
            reg_link_counts[key] += 1
            if reg_link_counts[key] > 1:
                issues.append(
                    VerificationIssue(
                        issue_type="duplicate_registry_link",
                        path=row.path,
                        code=row.code,
                        message=f"Duplicate (path, code) link in _registry.jsonl: ({row.path}, {row.code})",
                    )
                )
            if not _is_valid_code_format(row.code):
                issues.append(
                    VerificationIssue(
                        issue_type="invalid_code",
                        path=row.path,
                        code=row.code,
                        message=f"Invalid scenario code {row.code!r} in _registry.jsonl for {row.path}",
                    )
                )

    reg_by_link: dict[tuple[str, str], RegistryEntry] = {(r.path, r.code): r for r in reg_entries}

    for (path, code), reg_row in sorted(reg_by_link.items()):
        if path not in inv_by_path:
            issues.append(
                VerificationIssue(
                    issue_type="registry_orphan_path",
                    path=path,
                    code=code,
                    message=f"_registry.jsonl references path {path} ({code}) missing from inventory.jsonl",
                )
            )
            continue
        inv_rec = inv_by_path[path]
        inv_codes = inv_rec.get("codes", [])
        if not inv_codes:
            issues.append(
                VerificationIssue(
                    issue_type="uncoded_leaf_in_registry",
                    path=path,
                    code=code,
                    message=f"Uncoded leaf {path} must not have a row in _registry.jsonl (found code {code})",
                )
            )
        elif code not in inv_codes:
            issues.append(
                VerificationIssue(
                    issue_type="extra_registry_link",
                    path=path,
                    code=code,
                    message=f"_registry.jsonl has link ({path}, {code}) not listed in inventory.jsonl",
                )
            )
        else:
            if inv_rec.get("kind") != reg_row.kind:
                issues.append(
                    VerificationIssue(
                        issue_type="registry_kind_mismatch",
                        path=path,
                        code=code,
                        message=f"Kind mismatch between inventory.jsonl ({inv_rec.get('kind')}) and _registry.jsonl ({reg_row.kind}) for {path}",
                    )
                )
            if inv_rec.get("step") != reg_row.step:
                issues.append(
                    VerificationIssue(
                        issue_type="registry_step_mismatch",
                        path=path,
                        code=code,
                        message=f"Step mismatch between inventory.jsonl ({inv_rec.get('step')}) and _registry.jsonl ({reg_row.step}) for {path} ({code})",
                    )
                )

    for path, code in sorted(set(inv_links) - set(reg_by_link)):
        issues.append(
            VerificationIssue(
                issue_type="missing_registry_link",
                path=path,
                code=code,
                message=f"Link ({path}, {code}) in inventory.jsonl is missing from _registry.jsonl",
            )
        )

    # 5. Cross-check scenarios.json and SCENARIOS.md against _registry.jsonl
    try:
        scenarios_data = json.loads(scenarios_json_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        issues.append(
            VerificationIssue(
                issue_type="invalid_json",
                path="scenarios.json",
                message=f"Invalid JSON in scenarios.json: {exc}",
            )
        )
        scenarios_data = []

    expected_by_code: dict[str, dict[str, list[Any]]] = defaultdict(
        lambda: {"e2e": [], "node_isolate": [], "system": []}
    )
    for row in reg_entries:
        if row.kind == "e2e":
            expected_by_code[row.code]["e2e"].append(row.path)
        elif row.kind == "node-isolate":
            expected_by_code[row.code]["node_isolate"].append({"path": row.path, "step": row.step})
        elif row.kind == "system":
            expected_by_code[row.code]["system"].append(row.path)

    for grp in expected_by_code.values():
        grp["e2e"].sort()
        grp["node_isolate"].sort(key=lambda item: ((item["step"] or 99), item["path"]))

    scenarios_codes: set[str] = set()
    scenarios_md_text = scenarios_md_path.read_text(encoding="utf-8")
    for entry in scenarios_data:
        code = entry.get("code")
        if not isinstance(code, str):
            continue
        scenarios_codes.add(code)
        exp = expected_by_code.get(code, {"e2e": [], "node_isolate": [], "system": []})
        if entry.get("e2e", []) != exp["e2e"]:
            issues.append(
                VerificationIssue(
                    issue_type="scenarios_json_mismatch",
                    path="scenarios.json",
                    code=code,
                    message=f"scenarios.json e2e list for {code} does not match _registry.jsonl",
                )
            )
        if entry.get("node_isolate", []) != exp["node_isolate"]:
            issues.append(
                VerificationIssue(
                    issue_type="scenarios_json_mismatch",
                    path="scenarios.json",
                    code=code,
                    message=f"scenarios.json node_isolate list for {code} does not match _registry.jsonl",
                )
            )
        if entry.get("system", []) != exp["system"]:
            issues.append(
                VerificationIssue(
                    issue_type="scenarios_json_mismatch",
                    path="scenarios.json",
                    code=code,
                    message=f"scenarios.json system list for {code} does not match _registry.jsonl",
                )
            )
        if f"| **{code}** |" not in scenarios_md_text:
            issues.append(
                VerificationIssue(
                    issue_type="scenarios_md_missing_code",
                    path="SCENARIOS.md",
                    code=code,
                    message=f"Code {code} missing from SCENARIOS.md table",
                )
            )

    for missing_code in sorted(set(expected_by_code) - scenarios_codes):
        issues.append(
            VerificationIssue(
                issue_type="scenarios_json_missing_code",
                path="scenarios.json",
                code=missing_code,
                message=f"Code {missing_code} from _registry.jsonl is missing from scenarios.json",
            )
        )

    # 6. Optional git baseline comparison (e.g. dfce642)
    if baseline_ref is not None:
        resolved_repo = Path(repo_root).resolve() if repo_root else tests_root.parent
        _verify_against_git_baseline(
            tests_root, disk_leaves, baseline_ref, resolved_repo, issues, is_v05=is_v05
        )

    # Compute summary stats
    kind_leaves: Counter[str] = Counter()
    kind_variants: Counter[str] = Counter()
    portion_counts: Counter[str] = Counter()
    uncoded_count = 0
    for raw in inv_by_path.values():
        k = str(raw.get("kind", "unknown"))
        kind_leaves[k] += 1
        vs = raw.get("variants") or []
        kind_variants[k] += len(vs)
        for v in vs:
            if isinstance(v, dict):
                portion_counts[str(v.get("preliminary_portion", "unknown"))] += 1
        if not raw.get("codes"):
            uncoded_count += 1

    stats = {
        "leaves": len(inv_by_path),
        "variants": sum(kind_variants.values()),
        "leaves_by_kind": dict(kind_leaves),
        "variants_by_kind": dict(kind_variants),
        "variants_by_portion": dict(portion_counts),
        "registry_links": len(reg_entries),
        "unique_codes": len({r.code for r in reg_entries}),
        "unique_coded_paths": len({r.path for r in reg_entries}),
        "uncoded_leaves": uncoded_count,
    }
    return VerificationReport(ok=len(issues) == 0, tests_dir=str(tests_root), issues=issues, stats=stats)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Stackhand eval inventory verifier & lookup CLI.")
    sub = parser.add_subparsers(dest="command", required=True)

    p_verify = sub.add_parser("verify", help="Verify an eval tests/ tree.")
    p_verify.add_argument("tests_dir", nargs="?", default="tests")
    p_verify.add_argument("--baseline-ref", default=None, help="Optional git ref (e.g. dfce642) to compare against.")
    p_verify.add_argument("--json", action="store_true", dest="as_json", help="Emit JSON report.")

    p_build = sub.add_parser("build", help="Build eval tree into a fresh empty directory.")
    p_build.add_argument("out_dir")
    p_build.add_argument("--generator-dir", default=None)

    p_lookup = sub.add_parser("lookup", help="Lookup leaf by path or code.")
    p_lookup.add_argument("tests_dir", nargs="?", default="tests")
    group = p_lookup.add_mutually_exclusive_group(required=True)
    group.add_argument("--path", default=None)
    group.add_argument("--code", default=None)

    args = parser.parse_args(argv)
    if args.command == "verify":
        report = verify_eval_tree(args.tests_dir, baseline_ref=args.baseline_ref)
        if args.as_json:
            print(json.dumps(report.to_dict(), ensure_ascii=False, indent=2))
        else:
            status = "OK" if report.ok else "FAILED"
            print(f"[{status}] {report.tests_dir} :: {report.stats}")
            for issue in report.issues:
                print(
                    f"  - {issue.issue_type} (path={issue.path}, code={issue.code}, variant={issue.variant}): "
                    f"{issue.message}"
                )
        return 0 if report.ok else 1

    if args.command == "build":
        out = build_eval_tree(args.out_dir, generator_dir=args.generator_dir)
        print(f"Built clean eval tree into {out}")
        return 0

    if args.command == "lookup":
        if args.path:
            rec = lookup_by_path(args.tests_dir, args.path)
            if rec is None:
                print(f"Not found: {args.path}", file=sys.stderr)
                return 1
            print(json.dumps(asdict(rec), ensure_ascii=False, indent=2))
            return 0
        recs = lookup_by_code(args.tests_dir, args.code)
        print(json.dumps([asdict(r) for r in recs], ensure_ascii=False, indent=2))
        return 0 if recs else 1

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
