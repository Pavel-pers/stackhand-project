"""S-P1-T01: 36-handle coverage matrix synced 1-to-1 with H catalog and 17 Type-A sources."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from stackhand.handles.catalog import HANDLES_BY_NAME
from stackhand.handles.profiles import ALL_17_SOURCES
from stackhand.sandbox.api import create_sandbox_app
from stackhand.sandbox.matrix import build_handles_matrix


def test_matrix_matches_h_catalog_exactly_36_handles() -> None:
    """Matrix covers all 36 H handles (14 A, 10 B, 12 insp) and all 17 Type-A sources."""
    matrix = build_handles_matrix()

    assert matrix.total == 36
    assert len(matrix.entries) == 36
    assert matrix.counts_by_kind == {"A": 14, "B": 10, "insp": 12}

    matrix_names = {entry.handle_name for entry in matrix.entries}
    assert matrix_names == set(HANDLES_BY_NAME.keys())

    # Every entry's role/tag/kind matches H catalog and has Russian summary.
    all_linked_sources: set[str] = set()
    for entry in matrix.entries:
        h = HANDLES_BY_NAME[entry.handle_name]
        assert entry.role == h.role
        assert entry.tag == h.tag_family
        expected_kind = "insp" if h.kind == "inspection" else h.kind
        assert entry.kind == expected_kind
        assert entry.summary_ru.strip()

        if entry.kind == "A":
            assert entry.ui_section == "history"
            assert entry.mutability == "mutable"
            assert entry.control_paths
            assert entry.sources
            all_linked_sources.update(entry.sources)
        elif entry.mutability == "mutable":
            assert entry.ui_section == "live"
            assert entry.control_paths

    # All 17 canonical Type-A sources from profiles.py must be represented.
    expected_17_sources = {spec.src for spec in ALL_17_SOURCES}
    assert all_linked_sources == expected_17_sources


def test_matrix_readonly_host_facts_marked_honestly() -> None:
    """host.now_inventory(hardware|os) and insp.hardware are marked read_only_host_fact."""
    matrix = build_handles_matrix()
    by_name = {entry.handle_name: entry for entry in matrix.entries}

    now_inv = by_name["host.now_inventory"]
    assert now_inv.mutability == "read_only_host_fact"
    assert now_inv.ui_section == "readonly"
    assert now_inv.read_only_sections == ["hardware", "os"]
    assert now_inv.read_only_reason is not None and len(now_inv.read_only_reason.strip()) >= 15

    insp_hw = by_name["insp.hardware"]
    assert insp_hw.mutability == "read_only_host_fact"
    assert insp_hw.ui_section == "readonly"
    assert "cpu" in insp_hw.read_only_sections
    assert "gpu" in insp_hw.read_only_sections
    assert insp_hw.read_only_reason is not None and len(insp_hw.read_only_reason.strip()) >= 15


def test_matrix_detects_catalog_divergence() -> None:
    """build_handles_matrix fails fast if HANDLES_BY_NAME drops or adds a handle."""
    subset = {k: v for k, v in HANDLES_BY_NAME.items() if k != "web.cert_expiry"}
    with pytest.raises(RuntimeError, match="diverged"):
        build_handles_matrix(handles_by_name=subset)


def test_handles_matrix_api_endpoint() -> None:
    """GET /api/handles-matrix returns the exact validated 36-handle matrix over HTTP."""
    app = create_sandbox_app()
    with TestClient(app) as client:
        resp = client.get("/api/handles-matrix")
    assert resp.status_code == 200
    body = resp.json()
    assert body["total"] == 36
    assert body["counts_by_kind"] == {"A": 14, "B": 10, "insp": 12}
    by_name = {item["handle_name"]: item for item in body["entries"]}
    assert by_name["host.now_inventory"]["mutability"] == "read_only_host_fact"
    assert by_name["host.now_inventory"]["read_only_sections"] == ["hardware", "os"]
    assert by_name["insp.hardware"]["mutability"] == "read_only_host_fact"
