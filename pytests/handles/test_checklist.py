"""Tests for H03: inspector onboarding checklist, unsupported markers, and trajectory evaluation."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from stackhand.handles import (
    INSPECTOR_CHECKLIST,
    ExpectedCall,
    available,
    checklist_for_inspection,
    evaluate_trajectory,
    expected_checks,
    unsupported_tags_for_components,
)
from stackhand.handles.checklist import ObservedCallInput

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_checklist_structure_and_catalog_alignment() -> None:
    """Invariant 7: all 6 categories from architecture/handles.md cover all 12 insp.* handles."""
    assert len(INSPECTOR_CHECKLIST) == 6

    all_handles = [h for item in INSPECTOR_CHECKLIST for h in item.handles]
    assert len(all_handles) == len(set(all_handles)) == 12
    assert set(all_handles) == set(available("inspector"))

    # Verify categories & handles match the 6-row table in docs/canon/architecture/handles.md
    arch_md = (REPO_ROOT / "docs/canon/architecture/handles.md").read_text(encoding="utf-8")
    table_section = arch_md.split("## Что инспектор проверяет до карточки")[1]
    canon_rows: list[tuple[str, set[str]]] = []
    for line in table_section.splitlines():
        stripped = line.strip()
        if not stripped.startswith("|") or stripped.startswith(("| Что проверяем", "|---")):
            continue
        cols = [c.strip() for c in stripped.strip("|").split("|")]
        if len(cols) >= 3:
            handles_in_row = set(re.findall(r"insp\.[a-z_]+", cols[1]))
            if handles_in_row:
                canon_rows.append((cols[0], handles_in_row))

    assert len(canon_rows) == 6
    impl_rows = [(item.category, set(item.handles)) for item in INSPECTOR_CHECKLIST]
    assert impl_rows == canon_rows

    # Unsupported markers for 1C and DB are explicitly anchored in the checklist
    markers = {m for item in INSPECTOR_CHECKLIST for m in item.unsupported_markers}
    assert {"unsupported:1c", "unsupported:db"} <= markers


def test_expected_checks_with_site_docker_paths_and_1c_db() -> None:
    """H-P1-T09: server with site, docker, multiple paths, and 1C/DB yields exact expected checks."""
    host_only = expected_checks(tags=["host"], declared_paths=[])
    assert host_only == frozenset(
        {
            ExpectedCall("insp.hardware"),
            ExpectedCall("insp.os_packages"),
            ExpectedCall("insp.services_processes"),
            ExpectedCall("insp.ports"),
            ExpectedCall("insp.volumes"),
            ExpectedCall("insp.scheduler"),
            ExpectedCall("insp.backup_jobs"),
            ExpectedCall("insp.account_rights"),
        }
    )

    # Description with site (web/nginx), containers (docker), multiple declared paths, and 1C + DB
    tags = ["host", "web/nginx", "docker", "unsupported:1c", "unsupported:db"]
    paths = ["/backup/pg", "/var/www/site"]
    checks = expected_checks(tags=tags, declared_paths=paths)

    # 7 host + 1 account_rights + 2 web + 1 docker + 2 declared paths = 13 calls covering all 12 insp.* handles
    assert len(checks) == 13
    assert {c.handle for c in checks} == set(available("inspector"))
    assert ExpectedCall("insp.web_sites") in checks
    assert ExpectedCall("insp.web_logs") in checks
    assert ExpectedCall("insp.docker_containers") in checks
    assert ExpectedCall("insp.account_rights") in checks
    assert ExpectedCall("insp.path_check", "/backup/pg") in checks
    assert ExpectedCall("insp.path_check", "/var/www/site") in checks
    assert ExpectedCall("insp.path_check", "/backup/pg").to_arguments() == {"path": "/backup/pg"}
    assert ExpectedCall("insp.hardware").to_arguments() == {}

    # Adding 1C / DB / legacy unsupported tags MUST NOT add any extra insp.* handle
    without_unsupported = expected_checks(tags=["host", "web/nginx", "docker"], declared_paths=paths)
    with_legacy_tags = expected_checks(
        tags=["host", "web/apache", "docker", "1c/cluster", "db/pg", "unsupported:provider-hv"],
        declared_paths=paths,
    )
    assert checks == without_unsupported == with_legacy_tags

    # checklist_for_inspection reflects active categories only
    host_items = checklist_for_inspection(["host"])
    assert {item.tag_family for item in host_items} == {"host", "universal"}
    web_items = checklist_for_inspection(["web/nginx", "unsupported:1c"])
    assert {item.tag_family for item in web_items} == {"host", "universal", "web"}
    full_items = checklist_for_inspection(tags, paths)
    assert len(full_items) == 6

    # 1C and DB components map to visible unsupported markers without touching supported tags
    assert unsupported_tags_for_components(["host", "web/nginx", "docker", "1С", "PostgreSQL"]) == frozenset(
        {"unsupported:1c", "unsupported:db"}
    )
    assert unsupported_tags_for_components(["1c/cluster", "db/mysql", "unsupported:provider-hv"]) == frozenset(
        {"unsupported:1c", "unsupported:db", "unsupported:provider-hv"}
    )

    # Empty path rejected
    with pytest.raises(ValueError):
        expected_checks(tags=["host"], declared_paths=[""])


def test_evaluate_trajectory_order_independence_and_gaps() -> None:
    """H-P1-T09: independent reads pass in any order; missing checks, wrong paths, and invalid handles caught."""
    tags = ["host", "web/nginx", "unsupported:db"]
    paths = ["/backup/pg", "/var/www/site"]
    expected = expected_checks(tags=tags, declared_paths=paths)

    # Order 1: forward list of (handle, dict_args) tuples
    ordered_calls = [(call.handle, call.to_arguments()) for call in sorted(expected, key=lambda c: (c.handle, c.path or ""))]
    eval_forward = evaluate_trajectory(ordered_calls, tags=tags, declared_paths=paths)
    assert eval_forward.complete is True
    assert eval_forward.missing == frozenset()
    assert eval_forward.extra == frozenset()
    assert eval_forward.invalid_handles == frozenset()
    assert eval_forward.matched == expected

    # Order 2: reversed order using mixed ExpectedCall and (handle, path_or_none) formats
    reversed_calls = [
        call if idx % 2 == 0 else (call.handle, call.path)
        for idx, call in enumerate(reversed(list(expected)))
    ]
    eval_reversed = evaluate_trajectory(reversed_calls, tags=tags, declared_paths=paths)
    assert eval_reversed == eval_forward

    # Missing web_logs + checked wrong path (/backup instead of /backup/pg)
    incomplete_calls = list(expected - {ExpectedCall("insp.web_logs"), ExpectedCall("insp.path_check", "/backup/pg")})
    incomplete_calls.append(ExpectedCall("insp.path_check", "/backup"))
    eval_incomplete = evaluate_trajectory(incomplete_calls, tags=tags, declared_paths=paths)
    assert eval_incomplete.complete is False
    assert eval_incomplete.missing == frozenset(
        {ExpectedCall("insp.web_logs"), ExpectedCall("insp.path_check", "/backup/pg")}
    )
    assert eval_incomplete.extra == frozenset({ExpectedCall("insp.path_check", "/backup")})
    assert eval_incomplete.invalid_handles == frozenset()

    # Non-inspector handle in trajectory is flagged in invalid_handles and marks complete=False
    with_local_handle: list[ObservedCallInput] = [*list(expected), ("host.now_resources", {})]
    eval_invalid = evaluate_trajectory(with_local_handle, tags=tags, declared_paths=paths)
    assert eval_invalid.complete is False
    assert eval_invalid.missing == frozenset()
    assert eval_invalid.invalid_handles == frozenset({"host.now_resources"})
