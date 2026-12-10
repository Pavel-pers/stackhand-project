"""Automated regression tests for E01 invariants preserved in the v0.5 eval release (F01-T01..T04)."""

from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path

import pytest

from stackhand.eval.inventory import (
    SLICE_05,
    build_eval_tree,
    load_inventory,
    load_registry,
    lookup_by_code,
    lookup_by_path,
    verify_eval_tree,
)
from stackhand.eval.package import IGNORED_FILES, compute_test_hash, trace_v041_to_v05

REPO_ROOT = Path(__file__).resolve().parents[2]
TESTS_DIR = REPO_ROOT / "tests"
GENERATOR_DIR = TESTS_DIR / "_generator"


def _hash_tree(root: Path, *, skip_dirs: tuple[str, ...] = ()) -> dict[str, str]:
    digests: dict[str, str] = {}
    for path in sorted(root.rglob("*")):
        rel_parts = path.relative_to(root).parts
        if any(part in skip_dirs or part in IGNORED_FILES for part in rel_parts):
            continue
        if path.is_file():
            digests[path.relative_to(root).as_posix()] = hashlib.sha256(path.read_bytes()).hexdigest()
    return digests


# ---------------------------------------------------------------------------
# F01-T01 & Invariants 1, 2, 4, 5 (preserved across 0.4.1 -> 0.5 migration)
# ---------------------------------------------------------------------------


def test_clean_build_reproducibility_f01_t01(tmp_path: Path) -> None:
    """Two clean builds into fresh empty directories MUST be byte-for-byte identical (ignoring .DS_Store)."""
    out1 = tmp_path / "build_a"
    out2 = tmp_path / "build_b"

    build_eval_tree(out1, generator_dir=GENERATOR_DIR)
    build_eval_tree(out2, generator_dir=GENERATOR_DIR)

    # Plant a .DS_Store in build_a and verify _hash_tree and compute_test_hash both ignore it cleanly
    (out1 / ".DS_Store").write_bytes(b"macos-finder-junk")
    (out1 / "main/node-isolate/local/answer-from-return/01-disk-usage/fixtures/.DS_Store").write_bytes(b"junk")

    hashes1 = _hash_tree(out1)
    hashes2 = _hash_tree(out2)
    assert hashes1 == hashes2
    assert (
        compute_test_hash(out1 / "main/node-isolate/local/answer-from-return/01-disk-usage")
        == compute_test_hash(out2 / "main/node-isolate/local/answer-from-return/01-disk-usage")
    )


def test_build_refuses_non_empty_output_dir(tmp_path: Path) -> None:
    """Invariant 1: building into a non-empty directory MUST fail to prevent duplicate _registry.jsonl appends."""
    out = tmp_path / "dirty"
    out.mkdir()
    (out / "_registry.jsonl").write_text('{"code":"SYS"}\n', encoding="utf-8")

    with pytest.raises(ValueError, match="not empty"):
        build_eval_tree(out, generator_dir=GENERATOR_DIR)


def test_repo_tests_tree_matches_fresh_generator_build(tmp_path: Path) -> None:
    """Invariant 1: committed tests/ generated files match a fresh build from tests/_generator/ byte-for-byte."""
    fresh = tmp_path / "fresh"
    build_eval_tree(fresh, generator_dir=GENERATOR_DIR)

    fresh_hashes = _hash_tree(fresh)
    repo_hashes = _hash_tree(TESTS_DIR, skip_dirs=("_generator",))
    assert repo_hashes == fresh_hashes


def test_exact_05_counts_and_dfce642_traceability_f01_t01() -> None:
    """F01-T01 preserved: exact v0.5 counts, UTF-8 ordering, confirm+probes kept, and 160-leaf dfce642 traceability."""
    report = verify_eval_tree(TESTS_DIR, baseline_ref="dfce642", repo_root=REPO_ROOT)
    assert report.ok, f"Unexpected verification issues: {report.issues}"

    # 188 active catalog leaves (159 active 0.4.1 + 13 v05-nodes + 9 v05-e2e-system + 7 chains)
    # + 15 autonomous chain-turn leaves = 203 active leaves in inventory.jsonl
    assert report.stats["leaves"] == 203
    assert report.stats["variants"] == 290

    records = load_inventory(TESTS_DIR)
    paths = [r.path for r in records]
    assert len(paths) == len(set(paths)) == 203
    assert paths == sorted(paths, key=lambda p: p.encode("utf-8"))

    # Unique (path, variant_key) pairs
    pairs = [(r.path, v.key) for r in records for v in r.variants]
    assert len(pairs) == len(set(pairs)) == 290

    # Confirmation-with-subsequent-probes leaves preserve their original leaf paths
    for confirm_probe_path in (
        "init/e2e/n-server-cafe/03-confirm-record-probes",
        "init/e2e/n-server-cafe/06-no-question-confirm-probe",
        "init/e2e/1c-site/02-confirm-record-probes",
        "init/e2e/1c-site/05-confirm-probes",
        "init/e2e/rewrite-short-desc/03-confirm-after-remarks-probe",
    ):
        rec = lookup_by_path(records, confirm_probe_path)
        assert rec is not None, f"Missing confirm+probe leaf: {confirm_probe_path}"
        assert rec.kind == "e2e"

    # Full 0.4.1 -> 0.5 baseline traceability against git dfce642
    trace = trace_v041_to_v05(TESTS_DIR, baseline_ref="dfce642", repo_root=REPO_ROOT)
    assert trace.ok, f"Traceability issues: {trace.issues}"
    assert trace.v041_leaves == 160
    assert trace.v041_variants == 232


def test_inventory_record_provenance_and_slice_scoping() -> None:
    """Invariant 4: every leaf and variant carries complete provenance and contract test_hash."""
    records = load_inventory(TESTS_DIR)
    assert len(records) == 203
    for rec in records:
        assert rec.slice == SLICE_05
        assert rec.kind in ("node-isolate", "e2e", "system")
        assert rec.test_hash is not None and len(rec.test_hash) == 64
        if rec.kind == "node-isolate":
            assert rec.role in ("inspector", "curator", "orchestrator", "local")
        else:
            assert rec.role is None
        assert rec.title.strip()
        assert rec.expected.strip()
        assert rec.rationale.strip()
        assert len(rec.variants) >= 1
        for var in rec.variants:
            assert var.key.strip()
            assert var.design_section.strip().startswith("§")
            assert var.preliminary_portion in ("minimum", "1c-db", "system", "deferred", "removed", "extension-2")
            assert var.portion in ("minimum", "1c-db", "system")
            assert isinstance(var.included, bool)
            assert var.reason.strip()


# ---------------------------------------------------------------------------
# F01-T02 & Invariant 3
# ---------------------------------------------------------------------------


def test_registry_scenarios_and_lookup_consistency_f01_t02() -> None:
    """F01-T02 preserved: 31 codes, uncoded leaves absent from registry, step=3 preserved, dual-code curator/summary."""
    records = load_inventory(TESTS_DIR)
    registry = load_registry(TESTS_DIR)

    unique_codes = {r.code for r in registry}
    unique_coded_paths = {r.path for r in registry}
    assert len(unique_codes) == 31
    assert len(registry) == 149
    assert len(unique_coded_paths) == 146

    # Uncoded leaves (incl. orchestrator/answered/02-04 and new 0.5 uncoded leaves) absent from _registry.jsonl
    uncoded = [r for r in records if len(r.codes) == 0]
    assert len(uncoded) == 57
    uncoded_paths = {r.path for r in uncoded}
    assert uncoded_paths.isdisjoint(unique_coded_paths)

    for answered_path in (
        "main/node-isolate/orchestrator/answered/02-architecture",
        "main/node-isolate/orchestrator/answered/03-server-info-1c",
        "main/node-isolate/orchestrator/answered/04-where-1c-and-dbms",
    ):
        rec = lookup_by_path(TESTS_DIR, answered_path)
        assert rec is not None
        assert rec.codes == ()
        assert answered_path in uncoded_paths

    # local/answer-from-return/07 preserves step=3 despite having no scenario code
    raw_path_size = lookup_by_path(TESTS_DIR, "main/node-isolate/local/answer-from-return/07-raw-path-size")
    assert raw_path_size is not None
    assert raw_path_size.codes == ()
    assert raw_path_size.step == 3

    # curator/summary/01-03 each appear ONCE in inventory.jsonl and link to BOTH IN-2a and X-FIELDS
    in2a_paths = {r.path for r in lookup_by_code(TESTS_DIR, "IN-2a")}
    xfields_paths = {r.path for r in lookup_by_code(TESTS_DIR, "X-FIELDS")}
    expected_summary_paths = {
        "init/node-isolate/curator/summary/01-srv-1c-from-artifact",
        "init/node-isolate/curator/summary/02-web-01-keeps-link-to-1c",
        "init/node-isolate/curator/summary/03-chatty-description",
    }
    assert xfields_paths == expected_summary_paths
    assert expected_summary_paths.issubset(in2a_paths)
    for summary_path in expected_summary_paths:
        matches = [r for r in records if r.path == summary_path]
        assert len(matches) == 1
        assert set(matches[0].codes) == {"IN-2a", "X-FIELDS"}
        reg_matches = [r.code for r in registry if r.path == summary_path]
        assert set(reg_matches) == {"IN-2a", "X-FIELDS"}

    # Lookup for unknown path/code returns None / empty
    assert lookup_by_path(records, "does/not/exist") is None
    assert lookup_by_code(records, "NO-SUCH-CODE") == []


# ---------------------------------------------------------------------------
# F01-T03 & Invariant 5 (disputed README statements & variant annotations)
# ---------------------------------------------------------------------------


def test_disputed_readme_and_variant_annotations_f01_t03() -> None:
    """F01-T03 preserved: curator/deny/02 C stays IN-4 (no IN-3 link); main/e2e/info/01 A/B minimum, C excluded."""
    records = load_inventory(TESTS_DIR)
    registry = load_registry(TESTS_DIR)

    # 1. curator/deny/02 variant C preserves IN-4 and has NO IN-3 link
    deny02_path = "init/node-isolate/curator/deny/02-edit-outside-short-desc"
    deny02 = lookup_by_path(records, deny02_path)
    assert deny02 is not None
    assert deny02.codes == ("IN-4",)
    assert "IN-3" not in deny02.codes
    assert [v.key for v in deny02.variants] == ["A", "B", "C", "D"]
    assert all(r.code == "IN-4" for r in registry if r.path == deny02_path)
    assert deny02_path not in {r.path for r in lookup_by_code(records, "IN-3")}

    # Summary README clarifies IN-3 vs IN-4, X-FIELDS, and v0.5 release composition
    root_readme = (TESTS_DIR / "README.md").read_text(encoding="utf-8")
    assert "связан только с `IN-4` (связь с `IN-3` не создаётся)" in root_readme
    assert "код `X-FIELDS`" in root_readme and "curator/summary/01–03" in root_readme
    assert "0.5" in root_readme and "160 исходных листов" in root_readme

    # 2. main/e2e/info/01: A/B minimum (included), C excluded with GPU exclude_reason
    info01_path = "main/e2e/info/01-cpu-history-day-hour"
    info01 = lookup_by_path(records, info01_path)
    assert info01 is not None
    by_key = {v.key: v for v in info01.variants}
    assert set(by_key) == {"A", "B", "C"}
    assert by_key["A"].portion == "minimum" and by_key["A"].included is True and by_key["A"].exclude_reason is None
    assert by_key["B"].portion == "minimum" and by_key["B"].included is True and by_key["B"].exclude_reason is None
    assert by_key["C"].included is False and by_key["C"].exclude_reason is not None and "GPU" in by_key["C"].exclude_reason
    assert "host.load_profile" in info01.expected and "gpu" in info01.expected.lower()


# ---------------------------------------------------------------------------
# F01-T04 & Invariant 6 (defect-catching verifier)
# ---------------------------------------------------------------------------


def _copy_tests_tree(dst: Path, *, include_generator: bool = True) -> Path:
    ignore = shutil.ignore_patterns(".DS_Store") if include_generator else shutil.ignore_patterns("_generator", ".DS_Store")
    shutil.copytree(TESTS_DIR, dst, ignore=ignore)
    return dst


@pytest.mark.parametrize("include_generator", [True, False])
def test_verifier_detects_mutations_f01_t04(tmp_path: Path, include_generator: bool) -> None:
    """F01-T04 preserved: removing uncoded leaf, duplicating link, deleting variant, or mutating fixture MUST be caught."""
    # Case 1: Remove an uncoded leaf from inventory.jsonl
    copy1 = _copy_tests_tree(tmp_path / f"copy1_gen_{include_generator}", include_generator=include_generator)
    target_uncoded = "main/node-isolate/orchestrator/answered/02-architecture"
    inv1 = copy1 / "inventory.jsonl"
    kept_lines = [
        line for line in inv1.read_text(encoding="utf-8").splitlines()
        if json.loads(line)["path"] != target_uncoded
    ]
    inv1.write_text("\n".join(kept_lines) + "\n", encoding="utf-8")

    rep1 = verify_eval_tree(copy1)
    assert not rep1.ok
    assert any(
        i.issue_type == "missing_inventory_leaf" and i.path == target_uncoded
        for i in rep1.issues
    ), f"Expected missing_inventory_leaf for {target_uncoded}, got {rep1.issues}"

    # Case 2: Duplicate a (path, code) link in _registry.jsonl
    copy2 = _copy_tests_tree(tmp_path / f"copy2_gen_{include_generator}", include_generator=include_generator)
    reg2 = copy2 / "_registry.jsonl"
    reg_lines = reg2.read_text(encoding="utf-8").splitlines()
    dup_line = next(line for line in reg_lines if json.loads(line)["code"] == "IN-2a")
    dup_obj = json.loads(dup_line)
    reg2.write_text("\n".join(reg_lines + [dup_line]) + "\n", encoding="utf-8")

    rep2 = verify_eval_tree(copy2)
    assert not rep2.ok
    assert any(
        i.issue_type == "duplicate_registry_link"
        and i.path == dup_obj["path"]
        and i.code == dup_obj["code"]
        for i in rep2.issues
    ), f"Expected duplicate_registry_link for ({dup_obj['path']}, {dup_obj['code']}), got {rep2.issues}"

    # Case 3a: Delete variant C from main/e2e/info/01-cpu-history-day-hour
    copy3a = _copy_tests_tree(tmp_path / f"copy3a_gen_{include_generator}", include_generator=include_generator)
    target_var_path = "main/e2e/info/01-cpu-history-day-hour"
    inv3a = copy3a / "inventory.jsonl"
    updated_lines = []
    for line in inv3a.read_text(encoding="utf-8").splitlines():
        rec = json.loads(line)
        if rec["path"] == target_var_path:
            rec["variants"] = [v for v in rec["variants"] if v["key"] != "C"]
        updated_lines.append(json.dumps(rec, ensure_ascii=False))
    inv3a.write_text("\n".join(updated_lines) + "\n", encoding="utf-8")

    rep3a = verify_eval_tree(copy3a)
    assert not rep3a.ok
    assert any(
        i.issue_type == "missing_variant"
        and i.path == target_var_path
        and i.variant == "C"
        for i in rep3a.issues
    ), f"Expected missing_variant for ({target_var_path}, C), got {rep3a.issues}"

    # Case 3b: Delete variant annotation field (reason) on a variant
    copy3b = _copy_tests_tree(tmp_path / f"copy3b_gen_{include_generator}", include_generator=include_generator)
    inv3b = copy3b / "inventory.jsonl"
    updated_lines_b = []
    for line in inv3b.read_text(encoding="utf-8").splitlines():
        rec = json.loads(line)
        if rec["path"] == target_var_path:
            for v in rec["variants"]:
                if v["key"] == "C":
                    v["reason"] = ""
        updated_lines_b.append(json.dumps(rec, ensure_ascii=False))
    inv3b.write_text("\n".join(updated_lines_b) + "\n", encoding="utf-8")

    rep3b = verify_eval_tree(copy3b)
    assert not rep3b.ok
    assert any(
        i.issue_type == "missing_variant_annotation"
        and i.path == target_var_path
        and i.variant == "C"
        for i in rep3b.issues
    ), f"Expected missing_variant_annotation for ({target_var_path}, C), got {rep3b.issues}"

    # Case 4: Mutate a fixture file without updating test_hash in inventory.jsonl -> caught!
    copy4 = _copy_tests_tree(tmp_path / f"copy4_gen_{include_generator}", include_generator=include_generator)
    mr1e_facts = copy4 / "main/node-isolate/local/answer-from-return/01-disk-usage/fixtures/disk-facts.json"
    mr1e_facts.write_text(mr1e_facts.read_text(encoding="utf-8") + "\n", encoding="utf-8")
    rep4 = verify_eval_tree(copy4)
    assert not rep4.ok
    assert any(
        i.issue_type == "test_hash_mismatch"
        and i.path == "main/node-isolate/local/answer-from-return/01-disk-usage"
        for i in rep4.issues
    )
