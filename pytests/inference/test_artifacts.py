"""Phase I-7 offline unit tests for artifact hygiene, Markdown upsert, /api/ps & refactoring."""

from __future__ import annotations

import ast
import asyncio
import json
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest

import stackhand.inference as inference_pkg
import stackhand.inference.context as context_mod
from stackhand.inference.baseline import (
    I12_README_MARKER,
    assert_adr008_artifact_clean,
    write_i12_adr008_artifacts,
)
from stackhand.inference.calibration import build_calibration_cases
from stackhand.inference.gpu_sampler import GPU_MEASUREMENT_SOURCE
from stackhand.inference.profiles import default_repo_root, get_build_profile
from stackhand.inference.stand import stand_check
from stackhand.inference.stand._artifacts import (
    assert_artifact_clean,
    find_first_section_marker_offset,
    parse_ollama_ps_entry,
    upsert_markdown_section,
)
from stackhand.inference.stand._common import (
    DEFAULT_STAND_REPORTS_DIR,
    collect_forbidden_public_ips,
    fetch_ollama_ps_for_tag,
    fetch_ollama_version_tags_ps,
    fmt_pct,
    fmt_usd,
    iso_utc,
    resolve_main_repo_root,
)
from stackhand.inference.stand.i11_runner import (
    I11_README_MARKER,
    assert_report_no_public_ips_or_secrets,
    collect_tracked_prompt_hashes,
    load_topology_coordinates,
    write_i11_report_artifacts,
)
from stackhand.inference.stand.stand_check import (
    I5_STAND_CHECK_README_END_MARKER,
    I5_STAND_CHECK_README_MARKER,
    _build_arg_parser,
    _fetch_ollama_ps,
    run_ssh_host_probe,
    write_stand_reports,
)
from stackhand.inference.types import (
    EXPECTED_TTFT_MEASURER_PREFIX,
    TtftMeasurement,
    parse_ttft_response_headers,
)
from stackhand.observability.redaction import SecretLeakageError
from stackhand.observability.ttft import (
    EXPECTED_TTFT_MEASURER_PREFIX as OBS_EXPECTED_TTFT_MEASURER_PREFIX,
)
from stackhand.observability.ttft import (
    TtftMeasurement as ObsTtftMeasurement,
)

REPO_ROOT = default_repo_root()
STAND_REPORTS_DIR = REPO_ROOT / DEFAULT_STAND_REPORTS_DIR


def _minimal_stand_report(*, run_label: str = "r1") -> dict[str, Any]:
    return {
        "schema_version": 1,
        "phase": "I-5",
        "started_at": f"2026-12-10T06:00:00Z-{run_label}",
        "finished_at": f"2026-12-10T06:05:00Z-{run_label}",
        "stand_config": {
            "env": "eval",
            "ollama_base_url": "http://127.0.0.1:11434",
            "tracing_enabled": False,
            "phoenix_otlp_endpoint": None,
            "seed": 42,
        },
        "client_versions": {"ollama": "0.6.5"},
        "execution_order": [],
        "compatible_candidates": [],
        "incompatible_candidates": {},
        "i6_comparable_pair_ready": False,
        "candidates": {},
    }


def _minimal_i11_report(*, duration_s: float = 123.4) -> dict[str, Any]:
    return {
        "schema_version": 1,
        "phase": "I-6-part-2a",
        "task_id": "I11",
        "executed_utc": {
            "started_at": "2026-12-10T08:40:00.000000Z",
            "finished_at": "2026-12-10T08:45:00.000000Z",
            "duration_s": duration_s,
        },
        "stand_config": {
            "env": "eval",
            "batch": 1,
            "ollama_base_url": "http://127.0.0.1:11434",
            "gpu_measurement_source": GPU_MEASUREMENT_SOURCE,
            "gpu_hourly_rate_usd": 0.50,
            "gpu_rate_source": "RD-003 (L40 48 GiB)",
            "prompts": {"minimal": "m", "typical": "t"},
            "seeds": {"minimal": [1001], "typical": [2001]},
        },
        "prompt_hashes": collect_tracked_prompt_hashes(REPO_ROOT),
        "candidates": {},
        "comparison": {},
    }


def _minimal_i12_analysis(*, digest_prefix: str = "fc2c2411d9ff") -> dict[str, Any]:
    return {
        "schema_version": 1,
        "metadata": {
            "phase": "I-6-part-2b",
            "task_id": "I12",
            "author_interface": "группа I",
            "coauthor_slot": "группа E",
            "run_order_sets_accepted_model": False,
            "auto_rollback": False,
            "pricing": {"gpu_hourly_rate_usd": 0.50},
        },
        "reconciliation_audit": {
            "audit_passed": True,
            "matched_checks": 10,
            "total_checks": 10,
            "unexplained_discrepancy_count": 0,
        },
        "adr008_recommendation": {
            "preliminary_decision_status": "recommended_with_tradeoff",
            "strict_5_repeat_decision_status": "deferred",
            "recommended_model_tag": "stackhand-qwen38-27b:q8",
            "recommended_runtime_tag_digest": digest_prefix + ("0" * 52),
            "alternative_model_tag": "stackhand-qwen36-35b-a3b:q8-r38",
            "alternative_runtime_tag_digest": "80ca873daa26" + ("0" * 52),
            "excluded_incompatible_model_tag": "stackhand-qwen36-35b-a3b:q8",
        },
        "comparable_intersection_metrics": {
            "format_comparison": {
                "whole_leaf_exact_variant_set": {
                    "fmt_json": {"value_a": 0.948, "value_b": 0.826},
                    "fmt_schema": {"value_a": 0.948, "value_b": 0.818},
                }
            }
        },
        "tokens_gpu_and_cost": {
            "combined_e17_token_parity": {
                "exact_local_vs_server_matches": 100,
                "total_live_attempts": 100,
            },
            "e17_add_server_01_srv1c": {
                "candidate_a": {"gpu_seconds": 398.26},
                "candidate_b": {"gpu_seconds": 70.30},
            },
        },
    }


def test_upsert_markdown_section_paired_legacy_and_prepend_append() -> None:
    """Paired markers replace in-place; legacy single-marker blocks upgrade without clobbering siblings."""
    # 1. Paired <!-- X_START --> ... <!-- X_END --> replaces ONLY the middle block.
    doc = (
        "# Top\n\n"
        "<!-- MID_START -->\n\nOld middle\n\n<!-- MID_END -->\n\n"
        "# Bottom\n"
    )
    updated = upsert_markdown_section(doc, "<!-- MID_START -->", "New middle")
    assert updated == (
        "# Top\n\n"
        "<!-- MID_START -->\n\nNew middle\n\n<!-- MID_END -->\n\n"
        "# Bottom\n"
    )

    # 2. Legacy single-marker I11 block followed by legacy I12 block upgrades I11 WITHOUT clobbering I12.
    legacy = (
        "# Phase I-5 Keep Me\n\n"
        f"{I11_README_MARKER}\n\nOld I11 table\n\n"
        f"{I12_README_MARKER}\n\nKeep I12 verbatim.\n"
    )
    upgraded_i11 = upsert_markdown_section(
        legacy,
        I11_README_MARKER,
        f"{I11_README_MARKER}\n\nNew I11 table",
    )
    assert "# Phase I-5 Keep Me" in upgraded_i11
    assert "Old I11 table" not in upgraded_i11
    assert "New I11 table" in upgraded_i11
    assert f"{I12_README_MARKER}\n\nKeep I12 verbatim." in upgraded_i11
    assert upgraded_i11.count(I11_README_MARKER) == 1
    assert upgraded_i11.count("<!-- I11_LIVE_PATHS_SECTION_END -->") == 1
    assert upgraded_i11.count(I12_README_MARKER) == 1

    # 3. Legacy single-marker I12 at EOF upgrades cleanly without disturbing I-5 or I-11.
    upgraded_both = upsert_markdown_section(
        upgraded_i11,
        I12_README_MARKER,
        f"{I12_README_MARKER}\n\nUpdated I12 summary.",
    )
    assert "# Phase I-5 Keep Me" in upgraded_both
    assert "New I11 table" in upgraded_both
    assert "Keep I12 verbatim." not in upgraded_both
    assert "Updated I12 summary." in upgraded_both
    assert upgraded_both.count("<!-- I12_ADR008_SECTION_END -->") == 1

    # 4. Missing marker respects prepend_if_missing=True vs False and stays idempotent.
    prepended = upsert_markdown_section(
        "# Tail\n", "<!-- HEAD -->", "Header body", prepend_if_missing=True
    )
    assert prepended.startswith("<!-- HEAD -->\n\nHeader body\n\n<!-- HEAD_END -->\n\n# Tail\n")
    assert (
        upsert_markdown_section(
            prepended, "<!-- HEAD -->", "Header body", prepend_if_missing=True
        )
        == prepended
    )

    appended = upsert_markdown_section("# Head\n", "<!-- TAIL -->", "Tail body")
    assert appended == "# Head\n\n<!-- TAIL -->\n\nTail body\n\n<!-- TAIL_END -->\n"

    # 5. Invalid markers raise ValueError.
    with pytest.raises(ValueError, match="non-empty"):
        upsert_markdown_section("", "   ", "body")
    with pytest.raises(ValueError, match="distinct"):
        upsert_markdown_section("", "<!-- SAME -->", "body", end_marker="<!-- SAME -->")


def test_all_three_readme_writers_preserve_sibling_sections(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Re-running stand_check, i11_runner, or baseline NEVER clobbers sibling README sections."""
    # Patch heavy ADR008 markdown renderer to a lightweight clean stub for this README-upsert test.
    monkeypatch.setattr(
        "stackhand.inference.baseline.render_i12_adr008_markdown",
        lambda _analysis: "# Synthetic ADR 008\n",
    )

    out_dir = tmp_path / "stand_reports"
    out_dir.mkdir(parents=True)
    readme_path = out_dir / "README.md"

    # Start with legacy unmarked Phase I-5 + legacy single-marker I11 + legacy single-marker I12.
    readme_path.write_text(
        "# Phase I-5 Live L40 Ollama `0.40.21` Stand Verification Protocol (I04/I05, I09, I10)\n\n"
        "Old unmarked I-5 body.\n\n"
        f"{I11_README_MARKER}\n\nLegacy I11 sentinel body.\n\n"
        f"{I12_README_MARKER}\n\nLegacy I12 sentinel body.\n",
        encoding="utf-8",
    )

    # 1) Re-running write_stand_reports upgrades I-5 to paired markers and preserves I11 & I12.
    write_stand_reports(_minimal_stand_report(run_label="runA"), out_dir)
    after_i5 = readme_path.read_text(encoding="utf-8")
    assert after_i5.count(I5_STAND_CHECK_README_MARKER) == 1
    assert after_i5.count(I5_STAND_CHECK_README_END_MARKER) == 1
    assert after_i5.count("# Phase I-5 Live L40 Ollama") == 1
    assert "2026-12-10T06:00:00Z-runA" in after_i5
    assert "Old unmarked I-5 body." not in after_i5
    assert "Legacy I11 sentinel body." in after_i5
    assert "Legacy I12 sentinel body." in after_i5

    # Insert a hand-authored supplemental section between I5_END and I11 (like RD-006 in repo README).
    with_supplemental = after_i5.replace(
        I5_STAND_CHECK_README_END_MARKER,
        f"{I5_STAND_CHECK_README_END_MARKER}\n\n## Supplemental Manual Note\n\nMust survive re-runs.",
        1,
    )
    readme_path.write_text(with_supplemental, encoding="utf-8")

    # 2) Re-running write_i11_report_artifacts upgrades I11 and preserves I-5, Supplemental & I12.
    write_i11_report_artifacts(_minimal_i11_report(duration_s=555.5), out_dir)
    after_i11 = readme_path.read_text(encoding="utf-8")
    assert "2026-12-10T06:00:00Z-runA" in after_i11
    assert "## Supplemental Manual Note\n\nMust survive re-runs." in after_i11
    assert "555.5 s" in after_i11
    assert "Legacy I11 sentinel body." not in after_i11
    assert "Legacy I12 sentinel body." in after_i11
    assert after_i11.count(I11_README_MARKER) == 1
    assert after_i11.count("<!-- I11_LIVE_PATHS_SECTION_END -->") == 1

    # 3) Re-running write_i12_adr008_artifacts upgrades I12 and preserves I-5, Supplemental & I11.
    write_i12_adr008_artifacts(_minimal_i12_analysis(digest_prefix="aaaaaaaaaaaa"), out_dir)
    after_i12 = readme_path.read_text(encoding="utf-8")
    assert "2026-12-10T06:00:00Z-runA" in after_i12
    assert "## Supplemental Manual Note\n\nMust survive re-runs." in after_i12
    assert "555.5 s" in after_i12
    assert "aaaaaaaaaaaa" in after_i12
    assert "Legacy I12 sentinel body." not in after_i12
    assert after_i12.count(I12_README_MARKER) == 1
    assert after_i12.count("<!-- I12_ADR008_SECTION_END -->") == 1

    # 4) Re-running write_stand_reports AGAIN preserves Supplemental, I11 & I12 verbatim!
    write_stand_reports(_minimal_stand_report(run_label="runB"), out_dir)
    after_i5_again = readme_path.read_text(encoding="utf-8")
    assert "2026-12-10T06:00:00Z-runB" in after_i5_again
    assert "2026-12-10T06:00:00Z-runA" not in after_i5_again
    assert "## Supplemental Manual Note\n\nMust survive re-runs." in after_i5_again
    assert "555.5 s" in after_i5_again
    assert "aaaaaaaaaaaa" in after_i12
    assert "aaaaaaaaaaaa" in after_i5_again
    assert after_i5_again.count(I5_STAND_CHECK_README_MARKER) == 1
    assert after_i5_again.count(I11_README_MARKER) == 1
    assert after_i5_again.count(I12_README_MARKER) == 1


def test_assert_artifact_clean_and_backwards_compatible_wrappers() -> None:
    """Canonical sanitizer and thin wrappers reject secrets, global IPs, and personal paths."""
    clean_payload = {
        "loopback": "http://127.0.0.1:11434",
        "overlay": "10.0.1.11",
        "version": "8.3.24.1548",
        "path": "models/inference/stand_reports/README.md",
    }
    assert_artifact_clean(clean_payload)
    assert_report_no_public_ips_or_secrets(clean_payload)
    assert_adr008_artifact_clean(clean_payload)

    # Secrets / PEM keys rejected across canonical + wrappers.
    pem_payload = {"key": "-----BEGIN OPENSSH PRIVATE KEY-----\nabc\n-----END OPENSSH PRIVATE KEY-----"}
    with pytest.raises((SecretLeakageError, ValueError)):
        assert_artifact_clean(pem_payload)
    with pytest.raises(SecretLeakageError):
        assert_report_no_public_ips_or_secrets(pem_payload)
    with pytest.raises((SecretLeakageError, ValueError)):
        assert_adr008_artifact_clean(pem_payload)

    # Truncated PEM header caught even if assert_no_secrets did not match full block.
    with pytest.raises((SecretLeakageError, ValueError)):
        assert_artifact_clean("BEGIN RSA PRIVATE KEY")

    # Global public IPv4 (synthetic example.com 93.184.216.34) rejected by default.
    with pytest.raises(ValueError, match="public IP"):
        assert_artifact_clean({"host": "ssh:ubuntu@93.184.216.34"})
    with pytest.raises(ValueError, match="public IP"):
        assert_report_no_public_ips_or_secrets({"host": "93.184.216.34"})
    with pytest.raises(ValueError, match="public IP"):
        assert_adr008_artifact_clean({"host": "93.184.216.34"})

    # Explicit forbidden_public_ips catches even non-global RFC 5737 test IP.
    with pytest.raises(ValueError, match="raw external public IP"):
        assert_artifact_clean({"host": "203.0.113.10"}, forbidden_public_ips=("203.0.113.10",))
    # Opting out of global IP scan allows synthetic global IP when not in forbidden_public_ips.
    assert_artifact_clean({"host": "93.184.216.34"}, check_public_ips=False)

    # Personal filesystem paths rejected when check_personal_paths=True, allowed when False.
    for bad_path in ("/Users/alice/work/repo", "/home/bob/repo", r"C:\Users\alice\repo"):
        with pytest.raises(ValueError, match="personal filesystem path"):
            assert_artifact_clean({"p": bad_path})
        assert_artifact_clean({"p": bad_path}, check_personal_paths=False)


def test_write_stand_reports_rejects_public_ip_and_personal_path(tmp_path: Path) -> None:
    """stand_check.write_stand_reports enforces assert_artifact_clean before writing to disk."""
    bad_ip_report = _minimal_stand_report()
    bad_ip_report["probe_source"] = "ssh:ubuntu@93.184.216.34"
    with pytest.raises(ValueError, match="public IP"):
        write_stand_reports(bad_ip_report, tmp_path / "ip_out")
    assert not (tmp_path / "ip_out" / "stand_verification_report.json").exists()

    bad_path_report = _minimal_stand_report()
    bad_path_report["note"] = "/Users/alice/private/key"
    with pytest.raises(ValueError, match="personal filesystem path"):
        write_stand_reports(bad_path_report, tmp_path / "path_out")
    assert not (tmp_path / "path_out" / "stand_verification_report.json").exists()


def test_all_persisted_stand_reports_clean_and_no_real_stand_ips() -> None:
    """Every persisted file under models/inference/stand_reports/ passes assert_artifact_clean."""
    topo = load_topology_coordinates(REPO_ROOT)
    forbidden_ips = topo["forbidden_public_ips"]

    report_files = sorted(p for p in STAND_REPORTS_DIR.iterdir() if p.is_file())
    assert len(report_files) >= 8
    for path in report_files:
        text = path.read_text(encoding="utf-8")
        assert_artifact_clean(
            text,
            forbidden_public_ips=forbidden_ips,
            context=path.name,
        )
        if path.suffix == ".json":
            parsed = json.loads(text)
            assert_artifact_clean(
                parsed,
                forbidden_public_ips=forbidden_ips,
                context=f"{path.name}:json",
            )

    readme_text = (STAND_REPORTS_DIR / "README.md").read_text(encoding="utf-8")
    assert readme_text.count(I5_STAND_CHECK_README_MARKER) == 1
    assert readme_text.count(I5_STAND_CHECK_README_END_MARKER) == 1
    assert readme_text.count(I11_README_MARKER) == 1
    assert readme_text.count("<!-- I11_LIVE_PATHS_SECTION_END -->") == 1
    assert readme_text.count(I12_README_MARKER) == 1
    assert readme_text.count("<!-- I12_ADR008_SECTION_END -->") == 1
    assert "## Supplemental `RD-006`" in readme_text

    # Empty .gitkeep was removed as part of Phase I-7 hygiene.
    assert not (REPO_ROOT / "models/inference/.gitkeep").exists()


def test_stand_check_cli_help_and_ssh_probe_source_sanitized(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """CLI help contains no global IP, and run_ssh_host_probe always records 'ssh:gpu-host'."""
    help_text = _build_arg_parser().format_help()
    assert "ubuntu@<gpu-host>" in help_text
    assert_artifact_clean(help_text, context="stand_check_cli_help")

    profile = get_build_profile("qwen38-27b")

    class _FakeProc:
        def __init__(self, rc: int, out: bytes, err: bytes = b"") -> None:
            self.returncode = rc
            self._out = out
            self._err = err

        async def communicate(self) -> tuple[bytes, bytes]:
            return self._out, self._err

    async def _fake_ok_exec(*_args: Any, **_kwargs: Any) -> _FakeProc:
        return _FakeProc(0, b"NVIDIA L40, 1200, 46068\n---STAT---\n28595758336\n")

    monkeypatch.setattr(asyncio, "create_subprocess_exec", _fake_ok_exec)
    ok_res = asyncio.run(
        run_ssh_host_probe(profile, False, ssh_target="ubuntu@93.184.216.34")
    )
    assert ok_res.probe_source == "ssh:gpu-host"
    assert ok_res.gpu_name == "NVIDIA L40"
    assert "93.184.216.34" not in json.dumps(ok_res.to_dict())

    async def _fake_err_exec(*_args: Any, **_kwargs: Any) -> _FakeProc:
        return _FakeProc(255, b"", b"connection refused")

    monkeypatch.setattr(asyncio, "create_subprocess_exec", _fake_err_exec)
    err_res = asyncio.run(
        run_ssh_host_probe(profile, False, ssh_target="ubuntu@93.184.216.34")
    )
    assert err_res.probe_source == "ssh:gpu-host"
    assert err_res.error is not None

    async def _fake_boom_exec(*_args: Any, **_kwargs: Any) -> _FakeProc:
        raise OSError("ssh unavailable")

    monkeypatch.setattr(asyncio, "create_subprocess_exec", _fake_boom_exec)
    boom_res = asyncio.run(
        run_ssh_host_probe(profile, False, ssh_target="ubuntu@93.184.216.34")
    )
    assert boom_res.probe_source == "ssh:gpu-host"
    assert boom_res.error is not None


def test_parse_ollama_ps_entry_strict_ints_and_vram_fit() -> None:
    """parse_ollama_ps_entry enforces strict int (rejecting bool & negatives) and size_vram >= size."""
    gib = 1024**3

    # Exact 100% VRAM fit
    exact = parse_ollama_ps_entry(
        {
            "name": "stackhand-qwen38-27b:q8",
            "digest": "abc",
            "size": 30 * gib,
            "size_vram": 30 * gib,
            "context_length": 65536,
            "expires_at": "2026-12-10T09:00:00Z",
        },
        expected_tag="stackhand-qwen38-27b:q8",
    )
    assert exact["matches_tag"] is True
    assert exact["full_vram_fit"] is True
    assert exact["cpu_offload_bytes"] == 0
    assert exact["size_gib"] == 30.0
    assert exact["size_vram_gib"] == 30.0
    assert exact["context_length"] == 65536

    # size_vram > size still counts as full VRAM fit with 0 CPU offload
    over = parse_ollama_ps_entry(
        {"model": "stackhand-qwen38-27b:q8", "size": 1000, "size_vram": 1200},
        expected_tag="stackhand-qwen38-27b:q8",
    )
    assert over["matches_tag"] is True
    assert over["full_vram_fit"] is True
    assert over["cpu_offload_bytes"] == 0

    # Partial CPU offload
    partial = parse_ollama_ps_entry(
        {"name": "other:tag", "size": 1000, "size_vram": 600},
        expected_tag="stackhand-qwen38-27b:q8",
    )
    assert partial["matches_tag"] is False
    assert partial["full_vram_fit"] is False
    assert partial["cpu_offload_bytes"] == 400

    # Zero size is not a valid full VRAM fit
    zero = parse_ollama_ps_entry({"name": "m", "size": 0, "size_vram": 0})
    assert zero["full_vram_fit"] is False
    assert zero["cpu_offload_bytes"] == 0

    # Strict type(x) is int rejects bool (True/False) and negative ints!
    bool_entry = parse_ollama_ps_entry(
        {"name": "m", "size": True, "size_vram": True, "context_length": False}
    )
    assert bool_entry["size_bytes"] is None
    assert bool_entry["size_vram_bytes"] is None
    assert bool_entry["size_gib"] is None
    assert bool_entry["size_vram_gib"] is None
    assert bool_entry["cpu_offload_bytes"] is None
    assert bool_entry["full_vram_fit"] is None
    assert bool_entry["context_length"] is None

    neg_entry = parse_ollama_ps_entry(
        {"name": "m", "size": -10, "size_vram": 10, "context_length": -1}
    )
    assert neg_entry["size_bytes"] is None
    assert neg_entry["full_vram_fit"] is None
    assert neg_entry["context_length"] is None

    # End-to-end check through stand_check._fetch_ollama_ps with MockTransport.
    async def _run_fetch() -> dict[str, Any]:
        transport = httpx.MockTransport(
            lambda _req: httpx.Response(
                200,
                json={
                    "models": [
                        {
                            "name": "stackhand-qwen38-27b:q8",
                            "size": True,
                            "size_vram": False,
                            "context_length": True,
                        }
                    ]
                },
            )
        )
        async with httpx.AsyncClient(
            base_url="http://127.0.0.1:11434", transport=transport
        ) as client:
            return await _fetch_ollama_ps(client, "stackhand-qwen38-27b:q8")

    snap = asyncio.run(_run_fetch())
    assert snap["loaded"] is True
    assert snap["size_bytes"] is None
    assert snap["size_vram_bytes"] is None
    assert snap["full_vram_fit"] is None
    assert snap["context_length"] is None


def test_build_calibration_cases_think_override_sentinel() -> None:
    """build_calibration_cases supports _UNSET default and explicit False/True/str/None overrides."""
    assert not hasattr(stand_check, "_build_cases_with_optional_think")

    default_cases = build_calibration_cases("qwen38-27b", seed=42, repo_root=REPO_ROOT)
    assert default_cases["short"].config.think == "low"
    assert default_cases["short"].prepared.payload["think"] == "low"

    false_cases = build_calibration_cases(
        "qwen38-27b", seed=42, think_override=False, repo_root=REPO_ROOT
    )
    assert false_cases["short"].config.think is False
    assert false_cases["short"].prepared.payload["think"] is False
    assert false_cases["boundary_ok_57344"].input_tokens == 57344
    assert false_cases["boundary_overflow_57345"].input_tokens == 57345

    true_cases = build_calibration_cases(
        "qwen36-35b-a3b", seed=42, think_override=True, repo_root=REPO_ROOT
    )
    assert true_cases["short"].config.think is True
    assert true_cases["short"].prepared.payload["think"] is True

    none_cases = build_calibration_cases(
        "qwen38-27b", seed=42, think_override=None, repo_root=REPO_ROOT
    )
    assert none_cases["short"].config.think is None
    assert "think" not in none_cases["short"].prepared.payload


def test_package_lazy_getattr_caches_in_module_dict() -> None:
    """IN-03: PEP 562 lazy facade resolves curated exports, caches in __dict__, and prunes stand/baseline."""
    for attr in ("TurnRunner", "HardwareGpuSampler", "GPU_MEASUREMENT_SOURCE"):
        inference_pkg.__dict__.pop(attr, None)
        assert attr not in inference_pkg.__dict__

        first = getattr(inference_pkg, attr)
        assert attr in inference_pkg.__dict__
        assert inference_pkg.__dict__[attr] is first
        assert getattr(inference_pkg, attr) is first

    assert set(inference_pkg.__all__) == set(inference_pkg._LAZY_EXPORTS)
    assert set(inference_pkg.__all__).issubset(set(dir(inference_pkg)))
    assert "HardwareGpuSampler" in inference_pkg.__all__
    assert "GPU_MEASUREMENT_SOURCE" in inference_pkg.__all__

    # Pruned baseline / stand-only / unreferenced symbols are no longer exposed at package root.
    for removed in (
        "compute_percentile",
        "run_o02_t09_live_verification",
        "build_o06_reconciliation",
        "serialize_model_input",
    ):
        assert removed not in inference_pkg.__all__
        with pytest.raises(AttributeError):
            getattr(inference_pkg, removed)


def test_default_repo_root_env_override_and_remediation_hint(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """IN-08: default_repo_root honors STACKHAND_REPO_ROOT and emits remediation hint if missing."""
    # Valid override containing models/inference/
    custom_root = tmp_path / "custom_repo"
    (custom_root / "models" / "inference").mkdir(parents=True)
    monkeypatch.setenv("STACKHAND_REPO_ROOT", str(custom_root))
    assert default_repo_root() == custom_root.resolve()

    # Invalid override missing models/inference/ fails loudly with clear remediation hint.
    empty_root = tmp_path / "empty_repo"
    empty_root.mkdir()
    monkeypatch.setenv("STACKHAND_REPO_ROOT", str(empty_root))
    with pytest.raises(FileNotFoundError, match=r"STACKHAND_REPO_ROOT.*models/inference/"):
        default_repo_root()


def test_context_runtime_separation_and_bk07_ttft_reexport() -> None:
    """IN-06 & BK-07: context.py stays pure runtime; types.py re-exports canonical observability TTFT."""
    assert not hasattr(context_mod, "CONTROL_TOOLS")
    assert not hasattr(context_mod, "ControlInputCase")
    assert not hasattr(context_mod, "build_short_control_input")
    assert not hasattr(context_mod, "build_exact_token_control_input")
    assert not hasattr(context_mod, "build_calibration_cases")
    assert hasattr(context_mod, "ContextBudgetGate")
    assert hasattr(context_mod, "ContextBudgetResult")
    assert hasattr(context_mod, "check_context_budget")

    # BK-07: identical class & prefix re-exported from stackhand.observability.ttft
    assert TtftMeasurement is ObsTtftMeasurement
    assert EXPECTED_TTFT_MEASURER_PREFIX == OBS_EXPECTED_TTFT_MEASURER_PREFIX == "ollama_"
    parsed = parse_ttft_response_headers(
        {
            "X-Stackhand-Attempt-Id": "att-1",
            "X-Stackhand-Ttft-Start-Monotonic-Ns": "100",
            "X-Stackhand-Ttft-First-Token-Monotonic-Ns": "250",
            "X-Stackhand-Ttft-Clock": "linux_clock_monotonic",
            "X-Stackhand-Ttft-Measurer": "other_measurer",
        },
        expected_attempt_id="att-1",
        required_measurer_prefix=EXPECTED_TTFT_MEASURER_PREFIX,
    )
    assert parsed.ttft_ns is None
    assert parsed.missing_reason == "unrecognized_measurer"


def test_stand_common_and_section_marker_helpers() -> None:
    """IN-05 & IN-10: shared stand helpers, section-marker scan, and Ollama probe consolidation."""
    text = "# Header\n\nIntro\n<!-- SECTION_ONE -->\nBody\n"
    offset = find_first_section_marker_offset(text)
    assert offset is not None
    assert text[offset:].startswith("<!-- SECTION_ONE -->")
    assert find_first_section_marker_offset("Plain markdown without markers") is None

    assert fmt_pct(0.12345) == "12.35%"
    assert fmt_pct(None) == "n/a"
    assert fmt_pct(None, none_label="None") == "None"
    assert fmt_usd(0.5, 2) == "$0.50"
    assert fmt_usd(None) == "n/a"
    assert fmt_usd(True) == "n/a"
    assert iso_utc(datetime(2026, 12, 21, 10, 20, 30, 123456, tzinfo=UTC)) == (
        "2026-12-21T10:20:30.123456Z"
    )
    assert resolve_main_repo_root(REPO_ROOT).is_dir()
    assert isinstance(collect_forbidden_public_ips(REPO_ROOT), tuple)

    async def _probe() -> tuple[Any, Any]:
        def _handler(request: httpx.Request) -> httpx.Response:
            if request.url.path == "/api/version":
                return httpx.Response(200, json={"version": "0.40.21"})
            if request.url.path == "/api/tags":
                return httpx.Response(
                    200,
                    json={
                        "models": [
                            {
                                "name": "stackhand-qwen38-27b:q8",
                                "digest": "abc123",
                                "size": 1000,
                            }
                        ]
                    },
                )
            if request.url.path == "/api/ps":
                return httpx.Response(
                    200,
                    json={
                        "models": [
                            {
                                "name": "stackhand-qwen38-27b:q8",
                                "digest": "abc123",
                                "size": 1000,
                                "size_vram": 1000,
                                "context_length": 65536,
                            }
                        ]
                    },
                )
            return httpx.Response(404)

        transport = httpx.MockTransport(_handler)
        async with httpx.AsyncClient(base_url="http://127.0.0.1:11434", transport=transport) as c:
            probe = await fetch_ollama_version_tags_ps(c, "stackhand-qwen38-27b:q8", include_ps=True)
            ps = await fetch_ollama_ps_for_tag(c, "stackhand-qwen38-27b:q8")
            return probe, ps

    probe_snap, ps_snap = asyncio.run(_probe())
    assert probe_snap.ollama_version == "0.40.21"
    assert probe_snap.runtime_tag_digest == "abc123"
    assert probe_snap.ps is not None
    assert probe_snap.ps.loaded is True
    assert ps_snap.loaded is True
    assert ps_snap.entry is not None
    assert ps_snap.entry["full_vram_fit"] is True


def test_stand_artifacts_common_baseline_and_o06_decoupled_from_app_agents_handles() -> None:
    """IN-01 & IN-10: _artifacts, _common, baseline & o06_reconciliation never pull app/agents/handles/o02."""
    script = (
        "import sys\n"
        "import stackhand.inference.stand._artifacts\n"
        "import stackhand.inference.stand._common\n"
        "import stackhand.inference.baseline\n"
        "import stackhand.inference.stand.o06_reconciliation\n"
        "forbidden = [\n"
        "    m for m in sys.modules\n"
        "    if m.startswith(('stackhand.app', 'stackhand.agents', 'stackhand.handles',\n"
        "                     'stackhand.inference.stand.o02_t09_live',\n"
        "                     'stackhand.inference.stand.i11_runner',\n"
        "                     'stackhand.inference.stand.stand_check'))\n"
        "]\n"
        "assert not forbidden, f'Unexpected heavy imports: {forbidden}'\n"
    )
    proc = subprocess.run(
        [sys.executable, "-c", script],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        check=False,
        timeout=30.0,
    )
    assert proc.returncode == 0, f"stderr:\n{proc.stderr}\nstdout:\n{proc.stdout}"


def test_cold_import_inference_types_has_no_heavy_deps() -> None:
    """IN-03: cold `import stackhand.inference.types` never pulls httpx/sqlalchemy/langgraph/asyncssh/app."""
    script = (
        "import sys\n"
        "import stackhand.inference.types\n"
        "forbidden = [\n"
        "    m for m in sys.modules\n"
        "    if m.startswith(('httpx', 'sqlalchemy', 'langgraph', 'asyncssh', 'stackhand.app'))\n"
        "]\n"
        "assert not forbidden, f'Unexpected heavy imports: {forbidden}'\n"
    )
    proc = subprocess.run(
        [sys.executable, "-c", script],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        check=False,
        timeout=30.0,
    )
    assert proc.returncode == 0, f"stderr:\n{proc.stderr}\nstdout:\n{proc.stdout}"


def test_in04_core_modules_zero_app_imports_and_direct_turn_observer(
    inference_repo_root: Path,
    qwen38_gate: Any,
    sqlite_journal_store: Any,
) -> None:
    """IN-04 & conftest: core inference modules have zero stackhand.app imports and direct TurnObserver."""
    from stackhand.inference.turn import (
        JournalStoreTurnObserver,
        ModelFinishedRecord,
        ModelPreflightRecord,
        ModelStartedRecord,
    )

    core_files = (
        "client.py",
        "codec.py",
        "context.py",
        "profiles.py",
        "renderer.py",
        "tokenizer.py",
        "turn.py",
        "types.py",
        "gpu_sampler.py",
        "scripted.py",
        "calibration.py",
    )
    for fname in core_files:
        path = inference_repo_root / "stackhand" / "inference" / fname
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert not alias.name.startswith("stackhand.app"), (
                        f"Forbidden stackhand.app import in {fname}: {alias.name}"
                    )
            elif isinstance(node, ast.ImportFrom):
                mod = node.module or ""
                assert not mod.startswith("stackhand.app"), (
                    f"Forbidden stackhand.app import in {fname}: from {mod}"
                )

    assert not hasattr(JournalStoreTurnObserver, "_try_append_event")
    assert qwen38_gate.profile.candidate_id == "qwen38-27b"

    # Verify direct JournalStoreTurnObserver calls + _TracingJournalProxy-style last_model_span propagation.
    sqlite_journal_store.open_session("sess-in04", mode="work", ts="2026-12-21T00:00:00Z")

    class _ProxyStore:
        def __init__(self, inner: Any) -> None:
            self._inner = inner
            self.last_model_span: tuple[str, str] | None = (
                "0123456789abcdef0123456789abcdef",
                "0123456789abcdef",
            )

        def __getattr__(self, name: str) -> Any:
            return getattr(self._inner, name)

    proxy = _ProxyStore(sqlite_journal_store)
    obs = JournalStoreTurnObserver(proxy)
    obs.on_preflight(
        ModelPreflightRecord(
            ts="2026-12-21T00:00:01.000000Z",
            scope_kind="session",
            scope_id="sess-in04",
            session_id="sess-in04",
            env="eval",
            role="orchestrator",
            turn_id="t-1",
            model_call_id="mc-pf-1",
            sent=False,
            reason="context_overflow",
            input_tokens=57345,
            attempts_sent=0,
            reserve=8192,
            context_limit=65536,
            request_body_sha256="a" * 64,
        )
    )
    obs.on_started(
        ModelStartedRecord(
            ts="2026-12-21T00:00:02.000000Z",
            scope_kind="session",
            scope_id="sess-in04",
            session_id="sess-in04",
            env="eval",
            role="local_agent",
            turn_id="t-2",
            model_call_id="mc-run-1",
            attempt_no=1,
            model_input={"messages": [], "tools": []},
            sent_http_json={"model": "stackhand-qwen38-27b:q8"},
            request_body_sha256="b" * 64,
            model="stackhand-qwen38-27b:q8",
            model_hash="h" * 64,
            prompt_hash="p" * 64,
            input_tokens=120,
            input_length=120,
            attempt_id="att-in04-1",
        )
    )
    obs.on_finished(
        ModelFinishedRecord(
            ts="2026-12-21T00:00:03.000000Z",
            scope_kind="session",
            scope_id="sess-in04",
            session_id="sess-in04",
            env="eval",
            role="local_agent",
            turn_id="t-2",
            model_call_id="mc-run-1",
            attempt_no=1,
            status="ok",
            elapsed_ns=500_000_000,
            expected_tool=True,
            request_body_sha256="b" * 64,
            attempt_id="att-in04-1",
            ttft_ns=42_000_000,
            ttft_clock="linux_clock_monotonic",
            ttft_measurer="ollama_http_first_chunk",
            gpu_ns=1_800_000_000,
            active_gpu_time_ns=1_800_000_000,
            gpu_complete=True,
            gpu_rate_usd_per_hour=0.5,
            gpu_rate_source="RD-003",
        )
    )

    pf = sqlite_journal_store.list_events(scope_kind="session", scope_id="sess-in04", kind="model.preflight")
    st = sqlite_journal_store.list_events(scope_kind="session", scope_id="sess-in04", kind="model.started")
    fn = sqlite_journal_store.list_events(scope_kind="session", scope_id="sess-in04", kind="model.finished")
    assert len(pf) == 1 and pf[0].payload["request_body_sha256"] == "a" * 64
    assert len(st) == 1 and st[0].payload["attempt_id"] == "att-in04-1"
    assert st[0].payload["request_body_sha256"] == "b" * 64
    assert len(fn) == 1
    assert fn[0].trace_id == "0123456789abcdef0123456789abcdef"
    assert fn[0].span_id == "0123456789abcdef"
    assert fn[0].payload["attempt_id"] == "att-in04-1"
    assert fn[0].payload["request_body_sha256"] == "b" * 64
    assert fn[0].payload["ttft_ns"] == 42_000_000
    assert fn[0].payload["gpu_cost_usd"] == pytest.approx(0.00025)
