"""Tests for H07 JSONL parsing, event/periodic coverage, manifest readiness, and volume projection.

Covers ``H-P4-T01``, ``H-P4-T02``, ``H-P4-T03``, ``H-P4-T04``, ``H-P4-T05``,
``H-P4-T06``, ``H-P4-T07``, and ``H-P4-T08``.
"""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from stackhand.handles import (
    ALL_17_SOURCES,
    FileBoundary,
    HostObservationProfile,
    ObservedSourceFile,
    SourceFileBoundaries,
    WebProbeTargetSpec,
    WebSiteLogSpec,
    build_toolkit_manifest,
    evaluate_event_coverage,
    evaluate_periodic_coverage,
    is_archive_filename_for_src,
    parse_observation_stream,
    project_monthly_volume,
    verify_manifest_readiness,
)

LIVE_SAMPLES_FIXTURE = Path(__file__).resolve().parent / "fixtures" / "h07_live_samples.json"


def _jline(
    name: str,
    tags: dict[str, str],
    fields: dict[str, Any],
    timestamp: int,
) -> str:
    return json.dumps(
        {"name": name, "tags": tags, "fields": fields, "timestamp": timestamp},
        ensure_ascii=False,
    )


def _obs_file(
    path: str,
    lines: list[str],
    *,
    dev: int = 100,
    inode: int = 500,
    is_archive: bool = False,
) -> ObservedSourceFile:
    content = ("\n".join(lines) + ("\n" if lines else "")).encode("utf-8")
    return ObservedSourceFile(
        boundary=FileBoundary(
            path=path,
            exists=True,
            size_bytes=len(content),
            inode=inode,
            dev=dev,
            mtime_epoch=1793085000.0,
            content_sha256=hashlib.sha256(content).hexdigest(),
            is_archive=is_archive,
        ),
        content=content,
    )


def _complete_host_web_docker_files(
    *,
    ts: int = 1793084400,
    include_gpu: bool = False,
    cpu_second_sample: bool = True,
    backup_ok: bool = True,
    empty_backup: bool = True,
    include_api_input: bool = True,
    docker_n_containers: int | None = 0,
) -> dict[str, list[ObservedSourceFile]]:
    files: dict[str, list[ObservedSourceFile]] = {
        "/var/log/stackhand/cpu.jsonl": [
            _obs_file(
                "/var/log/stackhand/cpu.jsonl",
                [
                    _jline(
                        "cpu",
                        {"cpu": "cpu-total", "kind": "metric", "src": "cpu", "v": "1"},
                        {"usage_idle": 76.0, "usage_active": 24.0}
                        if cpu_second_sample
                        else {"time_user": 120.5},  # 1st raw sample lacking percentage!
                        ts,
                    )
                ],
                inode=101,
            )
        ],
        "/var/log/stackhand/mem.jsonl": [
            _obs_file(
                "/var/log/stackhand/mem.jsonl",
                [
                    _jline(
                        "mem",
                        {"kind": "metric", "src": "mem", "v": "1"},
                        {"total": 4101832704, "used": 1000000000, "available": 3101832704, "used_percent": 24.4},
                        ts,
                    )
                ],
                inode=102,
            )
        ],
        "/var/log/stackhand/diskio.jsonl": [
            _obs_file(
                "/var/log/stackhand/diskio.jsonl",
                [
                    _jline(
                        "diskio",
                        {"kind": "metric", "name": "vda1", "src": "diskio", "v": "1"},
                        {"io_time": 120000, "read_bytes": 4096, "write_bytes": 8192},
                        ts,
                    )
                ],
                inode=103,
            )
        ],
        "/var/log/stackhand/process.jsonl": [
            _obs_file(
                "/var/log/stackhand/process.jsonl",
                [
                    _jline(
                        "procstat",
                        {"kind": "metric", "process_name": "python3", "src": "process", "v": "1"},
                        {
                            "pid": 4242,
                            "created_at": 1793000000000000000,
                            "cpu_usage": 12.5,
                            "memory_rss": 33554432,
                            "disk_read_bytes": 30000000,
                            "disk_write_bytes": 30000000,
                        },
                        ts,
                    )
                ],
                inode=104,
            )
        ],
        "/var/log/stackhand/volumes.jsonl": [
            _obs_file(
                "/var/log/stackhand/volumes.jsonl",
                [
                    _jline(
                        "disk",
                        {"device": "vda1", "path": "/", "kind": "metric", "src": "volumes", "v": "1"},
                        {"total": 107374182400, "used": 77309411328, "free": 30064771072, "used_percent": 72.0},
                        ts,
                    )
                ],
                inode=105,
            )
        ],
        "/var/log/stackhand/dirs.jsonl": [
            _obs_file(
                "/var/log/stackhand/dirs.jsonl",
                [
                    _jline(
                        "dirs",
                        {"dir": "/var/log", "kind": "metric", "src": "dirs", "v": "1"},
                        {"size_bytes": 26748474, "count": 40, "incomplete": False, "inaccessible_paths": "[]"},
                        ts,
                    )
                ],
                inode=106,
            )
        ],
        "/var/log/stackhand/jobs.jsonl": [
            _obs_file(
                "/var/log/stackhand/jobs.jsonl",
                [
                    _jline(
                        "jobs",
                        {"kind": "snapshot", "src": "jobs", "v": "1"},
                        {"jobs_count": 0, "jobs_json": "[]", "snapshot_complete": True},
                        ts,
                    )
                ],
                inode=107,
            )
        ],
        "/var/log/stackhand/job_runs.jsonl": [
            _obs_file(
                "/var/log/stackhand/job_runs.jsonl",
                [
                    _jline(
                        "coverage",
                        {"kind": "event", "src": "job_runs", "v": "1"},
                        {"record_class": "coverage", "state": "open", "from": ts, "through": ts, "position": "journald:eof"},
                        ts,
                    )
                ],
                inode=108,
            )
        ],
        "/var/log/stackhand/services.jsonl": [
            _obs_file(
                "/var/log/stackhand/services.jsonl",
                [
                    _jline(
                        "coverage",
                        {"kind": "event", "src": "services", "v": "1"},
                        {"record_class": "coverage", "state": "open", "from": ts, "through": ts, "position": "journald:c1"},
                        ts,
                    )
                ],
                inode=109,
            )
        ],
        "/var/log/stackhand/auth.jsonl": [
            _obs_file(
                "/var/log/stackhand/auth.jsonl",
                [
                    _jline(
                        "coverage",
                        {"kind": "event", "src": "auth", "v": "1"},
                        {"record_class": "coverage", "state": "open", "from": ts, "through": ts, "position": "journald:c1"},
                        ts,
                    )
                ],
                inode=110,
            )
        ],
        "/var/log/stackhand/log_errors.jsonl": [
            _obs_file(
                "/var/log/stackhand/log_errors.jsonl",
                [
                    _jline(
                        "coverage",
                        {"kind": "event", "src": "log_errors", "v": "1"},
                        {"record_class": "coverage", "state": "open", "from": ts, "through": ts, "position": "journald:c1"},
                        ts,
                    )
                ],
                inode=111,
            )
        ],
    }

    if include_gpu:
        files["/var/log/stackhand/gpu.jsonl"] = [
            _obs_file(
                "/var/log/stackhand/gpu.jsonl",
                [
                    _jline(
                        "nvidia_smi",
                        {"kind": "metric", "src": "gpu", "v": "1", "index": "0"},
                        {"utilization_gpu": 45.0, "memory_used": 10240, "memory_total": 49152},
                        ts,
                    )
                ],
                inode=112,
            )
        ]

    if backup_ok:
        files["/var/log/stackhand/backup_files.jsonl"] = [
            _obs_file(
                "/var/log/stackhand/backup_files.jsonl",
                [
                    _jline(
                        "backup_files",
                        {"kind": "snapshot", "src": "backup_files", "v": "1", "target": "/var/backups/pg"},
                        {
                            "status": "ok",
                            "file_count": 0 if empty_backup else 1,
                            "files_json": "[]"
                            if empty_backup
                            else json.dumps([{"name": "base.dump", "size_bytes": 1024, "mtime": ts - 3600}]),
                        },
                        ts,
                    )
                ],
                inode=113,
            )
        ]

    web_error_lines = [
        _jline(
            "coverage",
            {"kind": "event", "src": "web_errors", "v": "1", "site": "portal", "input": "front"},
            {"record_class": "coverage", "state": "open", "from": ts, "through": ts, "position": "file-17@0"},
            ts,
        ),
        # Duplicate second record for front (must NEVER satisfy api!)
        _jline(
            "coverage",
            {"kind": "event", "src": "web_errors", "v": "1", "site": "portal", "input": "front"},
            {"record_class": "coverage", "state": "open", "from": ts, "through": ts, "position": "file-17@0"},
            ts,
        ),
    ]
    if include_api_input:
        web_error_lines.append(
            _jline(
                "coverage",
                {"kind": "event", "src": "web_errors", "v": "1", "site": "portal", "input": "api"},
                {"record_class": "coverage", "state": "open", "from": ts, "through": ts, "position": "file-18@0"},
                ts,
            )
        )
    files["/var/log/stackhand/web_errors.jsonl"] = [
        _obs_file("/var/log/stackhand/web_errors.jsonl", web_error_lines, inode=114)
    ]

    files["/var/log/stackhand/web_probe.jsonl"] = [
        _obs_file(
            "/var/log/stackhand/web_probe.jsonl",
            [
                _jline(
                    "http_response",
                    {"kind": "metric", "src": "web_probe", "v": "1", "site": "portal", "target": "front"},
                    {"http_response_code": 200, "response_time": 0.015, "result_code": 0, "result_type": "success"},
                    ts,
                )
            ],
            inode=115,
        )
    ]

    docker_fields: dict[str, Any] = {"n_containers_running": 0, "n_containers_stopped": 0}
    if docker_n_containers is not None:
        docker_fields["n_containers"] = docker_n_containers
    files["/var/log/stackhand/container_resources.jsonl"] = [
        _obs_file(
            "/var/log/stackhand/container_resources.jsonl",
            [
                _jline(
                    "docker",
                    {"kind": "metric", "src": "container_resources", "v": "1"},
                    docker_fields,
                    ts,
                )
            ],
            inode=116,
        )
    ]

    files["/var/log/stackhand/container_events.jsonl"] = [
        _obs_file(
            "/var/log/stackhand/container_events.jsonl",
            [
                _jline(
                    "coverage",
                    {"kind": "event", "src": "container_events", "v": "1"},
                    {
                        "record_class": "coverage",
                        "state": "open",
                        "from": ts,
                        "through": ts,
                        "position": f"docker-events@{ts}",
                    },
                    ts,
                )
            ],
            inode=117,
        )
    ]
    return files


# ---------------------------------------------------------------------------
# H-P4-T01: Canon/E schema alignment & prehistory does not grant readiness
# ---------------------------------------------------------------------------


def test_h_p4_t01_canon_examples_parsing_and_prehistory_rejected() -> None:
    """H-P4-T01: canonical observation-source.md JSONL examples parse cleanly; malformed/unsupported flagged; prehistory rejected."""
    # Exact canonical examples from docs/canon/contracts/observation-source.md
    canon_lines = [
        '{"name":"cpu","tags":{"cpu":"cpu-total","kind":"metric","src":"cpu","v":"1"},"fields":{"usage_idle":76.0},"timestamp":1793084400}',
        '{"name":"coverage","tags":{"kind":"event","src":"web_errors","v":"1","site":"portal"},"fields":{"record_class":"coverage","state":"open","from":1793084400,"through":1793084400,"position":"file-17@0"},"timestamp":1793084400}',
        '{"name":"coverage","tags":{"kind":"event","src":"web_errors","v":"1","site":"portal"},"fields":{"record_class":"coverage","state":"advance","from":1793084400,"through":1793088000,"position":"file-17@0"},"timestamp":1793088000}',
        '{"name":"coverage","tags":{"kind":"event","src":"web_errors","v":"1","site":"portal"},"fields":{"record_class":"coverage","state":"gap","from":1793088000,"through":1793088000,"reason":"Продолжение файла после ротации не установлено."},"timestamp":1793088000}',
    ]
    res = parse_observation_stream(canon_lines)
    assert not res.issues
    assert len(res.observations) == 4
    cpu_obs = res.observations[0]
    assert cpu_obs.is_domain and cpu_obs.src == "cpu" and cpu_obs.fields["usage_idle"] == 76.0
    assert res.observations[1].is_coverage and res.observations[1].coverage_state == "open"
    assert res.observations[2].is_coverage and res.observations[2].coverage_state == "advance"
    assert res.observations[3].is_coverage and res.observations[3].coverage_state == "gap"

    # Malformed JSON, missing tags, invalid coverage, and unsupported version v="2"
    bad_lines = [
        "{not-json",
        json.dumps({"name": "cpu", "tags": {"kind": "metric", "src": "cpu"}, "fields": {"usage_idle": 50}, "timestamp": 1793084400}),
        json.dumps({"name": "cpu", "tags": {"kind": "metric", "src": "cpu", "v": "2"}, "fields": {"usage_idle": 50}, "timestamp": 1793084400}),
        json.dumps({"name": "coverage", "tags": {"kind": "event", "src": "auth", "v": "1"}, "fields": {"record_class": "coverage", "state": "gap", "from": 100, "through": 100}, "timestamp": 100}),
    ]
    bad_res = parse_observation_stream(bad_lines)
    assert len(bad_res.observations) == 0
    assert [i.kind for i in bad_res.issues] == [
        "malformed_json",
        "schema_error",
        "unsupported_version",
        "schema_error",
    ]

    # Prehistory present before boundary MUST NOT confirm readiness!
    manifest = build_toolkit_manifest(
        HostObservationProfile(tags=("host",), gpu_status="absent", backup_dirs=("/var/backups/pg",))
    )
    all_files = _complete_host_web_docker_files()
    # Mark every existing file as already present in pre-start boundaries (i.e. synthetic prehistory!)
    pre_boundaries = {
        src: SourceFileBoundaries(
            src=src,
            active_path=f"/var/log/stackhand/{src}.jsonl",
            active=all_files[f"/var/log/stackhand/{src}.jsonl"][0].boundary,
        )
        for src in manifest.active_sources
    }
    readiness = verify_manifest_readiness(manifest, pre_boundaries, all_files)
    assert readiness.ready is False
    assert len(readiness.evidences) == 0
    assert len(readiness.missing_entries) == len(manifest.entries)


# ---------------------------------------------------------------------------
# H-P4-T02: GPU absent vs unreadable detected GPU
# ---------------------------------------------------------------------------


def test_h_p4_t02_unreadable_gpu_blocks_readiness() -> None:
    """H-P4-T02: gpu absent -> ready=True; gpu detected but unreadable -> ready=False with gpu blocked."""
    files = _complete_host_web_docker_files(include_gpu=False)

    manifest_absent = build_toolkit_manifest(
        HostObservationProfile(
            tags=("host", "web", "docker"),
            gpu_status="absent",
            backup_dirs=("/var/backups/pg",),
            web_error_logs=(
                WebSiteLogSpec(site="portal", input_id="front", path="/var/log/nginx/front.log"),
                WebSiteLogSpec(site="portal", input_id="api", path="/var/log/nginx/api.log"),
            ),
            web_probe_targets=(WebProbeTargetSpec(site="portal", target="front", url="http://127.0.0.1:8080/health"),),
            docker_available=True,
        )
    )
    res_absent = verify_manifest_readiness(manifest_absent, {}, files)
    assert res_absent.ready is True
    assert not res_absent.blocked_entries
    assert "gpu" in {x.src for x in res_absent.excluded_sources}

    # Same files, but detected GPU whose counters cannot be read -> blocked!
    manifest_unreadable = build_toolkit_manifest(
        HostObservationProfile(
            tags=("host", "web", "docker"),
            gpu_status="unreadable",
            backup_dirs=("/var/backups/pg",),
            web_error_logs=(
                WebSiteLogSpec(site="portal", input_id="front", path="/var/log/nginx/front.log"),
                WebSiteLogSpec(site="portal", input_id="api", path="/var/log/nginx/api.log"),
            ),
            web_probe_targets=(WebProbeTargetSpec(site="portal", target="front", url="http://127.0.0.1:8080/health"),),
            docker_available=True,
        )
    )
    res_blocked = verify_manifest_readiness(manifest_unreadable, {}, files)
    assert res_blocked.ready is False
    assert [e.src for e in res_blocked.blocked_entries] == ["gpu"]
    assert "gpu" not in {x.src for x in res_blocked.excluded_sources}


# ---------------------------------------------------------------------------
# H-P4-T03: Renamed old archive of same version v="1" is rejected
# ---------------------------------------------------------------------------


def test_h_p4_t03_renamed_same_version_archive_rejected() -> None:
    """H-P4-T03: renaming an old v='1' file to archive name MUST NOT satisfy readiness."""
    manifest = build_toolkit_manifest(HostObservationProfile(tags=("host",), gpu_status="absent"))
    old_cpu = _obs_file(
        "/var/log/stackhand/cpu.jsonl",
        [_jline("cpu", {"cpu": "cpu-total", "kind": "metric", "src": "cpu", "v": "1"}, {"usage_idle": 80.0}, 1793084000)],
        dev=42,
        inode=999,
    )
    # Renamed to rotated archive (same inode AND even if copied to new inode with identical SHA-256)
    renamed_same_ino = ObservedSourceFile(
        boundary=FileBoundary(
            path="/var/log/stackhand/cpu.jsonl.2026-10-26",
            exists=True,
            size_bytes=old_cpu.boundary.size_bytes,
            inode=999,
            dev=42,
            content_sha256=old_cpu.boundary.content_sha256,
            is_archive=True,
        ),
        content=old_cpu.content,
    )
    copied_diff_ino = ObservedSourceFile(
        boundary=FileBoundary(
            path="/var/log/stackhand/cpu.jsonl.1",
            exists=True,
            size_bytes=old_cpu.boundary.size_bytes,
            inode=1001,
            dev=42,
            content_sha256=old_cpu.boundary.content_sha256,
            is_archive=True,
        ),
        content=old_cpu.content,
    )
    pre_bounds = {
        "cpu": SourceFileBoundaries(
            src="cpu",
            active_path="/var/log/stackhand/cpu.jsonl",
            active=old_cpu.boundary,
        )
    }
    files = _complete_host_web_docker_files()
    files["/var/log/stackhand/cpu.jsonl"] = [renamed_same_ino, copied_diff_ino]

    res_old = verify_manifest_readiness(manifest, pre_bounds, files)
    assert res_old.ready is False
    assert [e.src for e in res_old.missing_entries] == ["cpu"]

    # Now append a genuine new-instance line after the boundary -> ready!
    new_line = _jline(
        "cpu", {"cpu": "cpu-total", "kind": "metric", "src": "cpu", "v": "1"}, {"usage_idle": 71.5}, 1793084500
    )
    appended_bytes = old_cpu.content + (new_line + "\n").encode("utf-8")
    appended_cpu = ObservedSourceFile(
        boundary=FileBoundary(
            path="/var/log/stackhand/cpu.jsonl",
            exists=True,
            size_bytes=len(appended_bytes),
            inode=999,
            dev=42,
            content_sha256=hashlib.sha256(appended_bytes).hexdigest(),
        ),
        content=appended_bytes,
    )
    files["/var/log/stackhand/cpu.jsonl"] = [renamed_same_ino, appended_cpu]
    res_new = verify_manifest_readiness(manifest, pre_bounds, files)
    assert res_new.ready is True
    cpu_ev = next(ev for ev in res_new.evidences if ev.src == "cpu")
    assert cpu_ev.new_write is True
    assert cpu_ev.byte_offset == old_cpu.boundary.size_bytes
    assert cpu_ev.raw_record["fields"]["usage_idle"] == 71.5


# ---------------------------------------------------------------------------
# H-P4-T04: CPU 2nd sample, empty readable vs unreadable backup dir, empty Docker n_containers=0
# ---------------------------------------------------------------------------


def test_h_p4_t04_cpu_second_sample_backup_dir_and_empty_docker() -> None:
    """H-P4-T04: 1st CPU sample rejected, unreadable backup dir rejected, empty Docker requires n_containers=0."""
    manifest = build_toolkit_manifest(
        HostObservationProfile(
            tags=("host", "docker"),
            gpu_status="absent",
            backup_dirs=("/var/backups/pg",),
            docker_available=True,
        )
    )

    # 1st CPU sample without usage_* percentage -> NOT ready
    files_cpu1 = _complete_host_web_docker_files(cpu_second_sample=False)
    res_cpu1 = verify_manifest_readiness(manifest, {}, files_cpu1)
    assert res_cpu1.ready is False
    assert [e.src for e in res_cpu1.missing_entries] == ["cpu"]

    # Unreadable backup dir (no status="ok" snapshot) -> NOT ready
    files_no_bk = _complete_host_web_docker_files(backup_ok=False)
    res_no_bk = verify_manifest_readiness(manifest, {}, files_no_bk)
    assert res_no_bk.ready is False
    assert [e.src for e in res_no_bk.missing_entries] == ["backup_files"]

    # Empty Docker Engine with only n_containers_running=0 (missing n_containers) -> NOT ready!
    files_bad_dk = _complete_host_web_docker_files(docker_n_containers=None)
    res_bad_dk = verify_manifest_readiness(manifest, {}, files_bad_dk)
    assert res_bad_dk.ready is False
    assert [e.src for e in res_bad_dk.missing_entries] == ["container_resources"]

    # Empty readable backup dir (status="ok", file_count=0) + 2nd CPU sample + n_containers=0 -> READY!
    files_ok = _complete_host_web_docker_files(cpu_second_sample=True, backup_ok=True, empty_backup=True, docker_n_containers=0)
    res_ok = verify_manifest_readiness(manifest, {}, files_ok)
    assert res_ok.ready is True


# ---------------------------------------------------------------------------
# H-P4-T05, H-P4-T06, H-P4-T07: Event coverage, quiet open, multi-input, gaps & non-merging
# ---------------------------------------------------------------------------


def test_h_p4_t05_open_confirms_readiness_not_past_window() -> None:
    """H-P4-T05: coverage/open grants readiness at t0, excludes itself from domain count, leaves past unknown."""
    t0 = 1793084400
    parsed = parse_observation_stream(
        [
            _jline(
                "coverage",
                {"kind": "event", "src": "web_errors", "v": "1", "site": "portal", "input": "front"},
                {"record_class": "coverage", "state": "open", "from": t0, "through": t0, "position": "file-17@0"},
                t0,
            )
        ]
    )
    assert not parsed.issues

    # Past window [t0 - 3600, t0): completely unknown!
    past = evaluate_event_coverage(parsed.observations, t0 - 3600, t0, src="web_errors", site="portal", input_id="front")
    assert past.full_coverage is False
    assert past.covered_intervals == ()
    assert len(past.uncovered_intervals) == 1
    assert past.domain_events == ()
    assert len(past.coverage_records) == 1
    assert past.warnings

    # Contiguous advance spanning past window_end (timestamp >= window_end): full measured zero!
    parsed_adv = parse_observation_stream(
        [
            _jline(
                "coverage",
                {"kind": "event", "src": "web_errors", "v": "1", "site": "portal", "input": "front"},
                {"record_class": "coverage", "state": "open", "from": t0, "through": t0, "position": "file-17@0"},
                t0,
            ),
            _jline(
                "coverage",
                {"kind": "event", "src": "web_errors", "v": "1", "site": "portal", "input": "front"},
                {"record_class": "coverage", "state": "advance", "from": t0, "through": t0 + 3700, "position": "file-17@0"},
                t0 + 3700,
            ),
        ]
    )
    full_zero = evaluate_event_coverage(
        parsed_adv.observations,
        datetime.fromtimestamp(t0, tz=UTC),
        datetime.fromtimestamp(t0 + 3600, tz=UTC),
        src="web_errors",
        site="portal",
        input_id="front",
    )
    assert full_zero.full_coverage is True
    assert full_zero.domain_events == ()
    assert full_zero.uncovered_intervals == ()
    assert full_zero.gaps == ()
    assert full_zero.warnings == ()


def test_h_p4_t06_multi_input_site_separation_and_rotation_gap() -> None:
    """H-P4-T06: two evidences for input='front' NEVER satisfy input='api'; rotation gap breaks zero-error window."""
    manifest = build_toolkit_manifest(
        HostObservationProfile(
            tags=("host", "web"),
            gpu_status="absent",
            web_error_logs=(
                WebSiteLogSpec(site="portal", input_id="front", path="/var/log/nginx/front.log"),
                WebSiteLogSpec(site="portal", input_id="api", path="/var/log/nginx/api.log"),
            ),
            web_probe_targets=(WebProbeTargetSpec(site="portal", target="front", url="http://127.0.0.1:8080/health"),),
        )
    )
    # 2 evidences for front, 0 for api -> MUST NOT be ready!
    files_missing_api = _complete_host_web_docker_files(include_api_input=False)
    res_missing = verify_manifest_readiness(manifest, {}, files_missing_api)
    assert res_missing.ready is False
    assert [(e.src, e.site, e.input_id) for e in res_missing.missing_entries] == [("web_errors", "portal", "api")]

    # Adding api evidence -> ready, receipt includes both distinct inputs
    files_both = _complete_host_web_docker_files(include_api_input=True)
    res_ok = verify_manifest_readiness(manifest, {}, files_both)
    assert res_ok.ready is True
    web_err_receipts = [r for r in res_ok.receipt_records if r["src"] == "web_errors"]
    assert {(r["site"], r["input"]) for r in web_err_receipts} == {("portal", "front"), ("portal", "api")}


def test_h_p4_t07_gap_then_open_never_merges_and_archive_dedup() -> None:
    """H-P4-T07: point-gap and interval-gap followed by new open stay non-contiguous; archive duplicates deduped."""
    t0 = 1793084400
    # Point-gap at t0+1800 followed immediately by new open at t0+1800 and advance to t0+3600
    lines_point_gap = [
        _jline("coverage", {"kind": "event", "src": "web_errors", "v": "1", "site": "portal", "input": "front"},
               {"record_class": "coverage", "state": "open", "from": t0, "through": t0, "position": "file-17@0"}, t0),
        _jline("coverage", {"kind": "event", "src": "web_errors", "v": "1", "site": "portal", "input": "front"},
               {"record_class": "coverage", "state": "advance", "from": t0, "through": t0 + 1800, "position": "file-17@0"}, t0 + 1800),
        _jline("coverage", {"kind": "event", "src": "web_errors", "v": "1", "site": "portal", "input": "front"},
               {"record_class": "coverage", "state": "gap", "from": t0 + 1800, "through": t0 + 1800, "reason": "Позиция файла утрачена при ротации."}, t0 + 1800),
        _jline("coverage", {"kind": "event", "src": "web_errors", "v": "1", "site": "portal", "input": "front"},
               {"record_class": "coverage", "state": "open", "from": t0 + 1800, "through": t0 + 1800, "position": "file-18@0"}, t0 + 1800),
        _jline("coverage", {"kind": "event", "src": "web_errors", "v": "1", "site": "portal", "input": "front"},
               {"record_class": "coverage", "state": "advance", "from": t0 + 1800, "through": t0 + 3600, "position": "file-18@0"}, t0 + 3600),
    ]
    parsed_pg = parse_observation_stream(lines_point_gap)
    cov_pg = evaluate_event_coverage(parsed_pg.observations, t0, t0 + 3600, src="web_errors", site="portal", input_id="front")
    assert cov_pg.full_coverage is False
    assert len(cov_pg.covered_intervals) == 2  # MUST remain 2 separate segments!
    assert len(cov_pg.gaps) == 1
    assert "ротац" in cov_pg.gaps[0].reason.lower()
    assert any("ротац" in w.lower() for w in cov_pg.warnings)

    # Unannounced crash without explicit gap: coverage stops at last confirmed advance boundary
    lines_crash = [
        _jline("coverage", {"kind": "event", "src": "container_events", "v": "1"},
               {"record_class": "coverage", "state": "open", "from": t0, "through": t0, "position": "docker-events@1"}, t0),
        _jline("coverage", {"kind": "event", "src": "container_events", "v": "1"},
               {"record_class": "coverage", "state": "advance", "from": t0, "through": t0 + 1200, "position": "docker-events@2"}, t0 + 1200),
        # Silent crash from t0+1200 to t0+2400, then fresh open
        _jline("coverage", {"kind": "event", "src": "container_events", "v": "1"},
               {"record_class": "coverage", "state": "open", "from": t0 + 2400, "through": t0 + 2400, "position": "docker-events@3"}, t0 + 2400),
        _jline("coverage", {"kind": "event", "src": "container_events", "v": "1"},
               {"record_class": "coverage", "state": "advance", "from": t0 + 2400, "through": t0 + 3600, "position": "docker-events@4"}, t0 + 3600),
    ]
    cov_crash = evaluate_event_coverage(parse_observation_stream(lines_crash).observations, t0, t0 + 3600)
    assert cov_crash.full_coverage is False
    assert len(cov_crash.uncovered_intervals) == 1
    assert cov_crash.uncovered_intervals[0].start == t0 + 1200
    assert cov_crash.uncovered_intervals[0].end == t0 + 2400

    # Archive deduplication: same source_pos counted once; two distinct events at same ts counted twice
    ev_lines = [
        _jline("log_error", {"kind": "event", "src": "log_errors", "v": "1"},
               {"priority": 3, "unit": "app", "message": "boom", "event_ts": t0 + 60, "cursor": "cur-1"}, t0 + 65),
        _jline("log_error", {"kind": "event", "src": "log_errors", "v": "1"},
               {"priority": 3, "unit": "app", "message": "boom", "event_ts": t0 + 60, "cursor": "cur-1"}, t0 + 65),
        _jline("log_error", {"kind": "event", "src": "log_errors", "v": "1"},
               {"priority": 3, "unit": "app", "message": "boom", "event_ts": t0 + 60, "cursor": "cur-2"}, t0 + 65),
        # Event at exact window_end is excluded by half-open [start, end)
        _jline("log_error", {"kind": "event", "src": "log_errors", "v": "1"},
               {"priority": 3, "unit": "app", "message": "boundary", "event_ts": t0 + 3600, "cursor": "cur-3"}, t0 + 3600),
    ]
    cov_dedup = evaluate_event_coverage(parse_observation_stream(ev_lines).observations, t0, t0 + 3600, src="log_errors")
    assert len(cov_dedup.domain_events) == 2


def test_evaluate_periodic_coverage_full_and_gapped() -> None:
    """Verify periodic coverage detects full coverage vs mid-window sample gap."""
    t0 = 1793084400
    # 5-minute samples across 15 minutes [t0, t0 + 900)
    full_lines = [
        _jline("cpu", {"kind": "metric", "src": "cpu", "v": "1"}, {"usage_idle": 80.0}, ts)
        for ts in (t0, t0 + 300, t0 + 600)
    ]
    res_full = evaluate_periodic_coverage(
        parse_observation_stream(full_lines).observations, t0, t0 + 900, expected_step_s=300
    )
    assert res_full.full_coverage is True
    assert res_full.gaps == ()

    # Missing middle sample -> gap > 450 s
    gapped_lines = [
        _jline("cpu", {"kind": "metric", "src": "cpu", "v": "1"}, {"usage_idle": 80.0}, ts)
        for ts in (t0, t0 + 900, t0 + 1200)
    ]
    res_gap = evaluate_periodic_coverage(
        parse_observation_stream(gapped_lines).observations, t0, t0 + 1500, expected_step_s=300
    )
    assert res_gap.full_coverage is False
    assert len(res_gap.gaps) == 1
    assert res_gap.gaps[0].start == t0 and res_gap.gaps[0].end == t0 + 900


# ---------------------------------------------------------------------------
# H-P4-T08: Monthly volume & rotation depth projection (24h vs 4 MiB)
# ---------------------------------------------------------------------------


def test_h_p4_t08_volume_projection_time_vs_size_threshold() -> None:
    """H-P4-T08: low rate triggers 24h rotation (full 31d/7d depth); high rate triggers 4 MiB and caps depth < archives."""
    # Measured over 1 hour (3600 s):
    # - cpu: 3000 bytes/hour -> ~72 KB/day -> time_24h limited -> 31 archives = 31.0 days depth
    # - process: 512 KiB/hour -> 12 MiB/day (> 4 MiB/day!) -> size_4mib limited -> 7 archives = 7 * (4/12) = 2.33 days < 7!
    # - web_errors: 2 MiB/hour -> 48 MiB/day -> size_4mib limited -> 31 archives = 31 * (4/48) = 2.58 days < 31!
    proj = project_monthly_volume(
        {
            "cpu": 3_000,
            "process": 512 * 1024,
            "web_errors": 2 * 1024 * 1024,
        },
        elapsed_seconds=3600.0,
    )

    cpu_p = proj.by_src["cpu"]
    assert cpu_p.max_archives == 31
    assert cpu_p.limiting_threshold == "time_24h"
    assert cpu_p.estimated_depth_days == pytest.approx(31.0)
    assert cpu_p.depth_less_than_archive_days is False

    proc_p = proj.by_src["process"]
    assert proc_p.max_archives == 7
    assert proc_p.limiting_threshold == "size_4mib"
    assert proc_p.estimated_depth_days == pytest.approx(7.0 * (4.0 / 12.0), rel=1e-4)
    assert proc_p.depth_less_than_archive_days is True
    assert proc_p.estimated_depth_days < 7.0

    web_p = proj.by_src["web_errors"]
    assert web_p.max_archives == 31
    assert web_p.limiting_threshold == "size_4mib"
    assert web_p.depth_less_than_archive_days is True
    assert web_p.estimated_depth_days < 31.0

    # Typical quiet host (~30 MB/month) sits squarely inside 20–50 MB/month target range
    quiet_host = project_monthly_volume(
        {"cpu": 25_000, "mem": 25_000, "process": 950_000},  # ~1 MB/day = ~30 MB/month
        elapsed_seconds=86_400.0,
    )
    assert quiet_host.within_target_range is True
    assert quiet_host.below_target_ceiling is True
    assert 20.0 <= quiet_host.total_mb_per_month <= 50.0


def test_h_p4_t01_and_t08_live_clean_probe_samples_and_archive_naming() -> None:
    """H-P4-T01 + H-P4-T08: verify anonymized live Telegraf 1.40.4-1 samples (16/17 src, gpu excluded) & rotation naming."""
    assert LIVE_SAMPLES_FIXTURE.is_file(), f"Missing live samples fixture: {LIVE_SAMPLES_FIXTURE}"
    raw_text = LIVE_SAMPLES_FIXTURE.read_text(encoding="utf-8")
    # Zero secrets or raw droplet IPs in saved fixture
    assert "198.51.100.207" not in raw_text
    assert "PRIVATE KEY" not in raw_text

    payload = json.loads(raw_text)
    assert payload["telegraf_version"] == "1.40.4-1"
    assert payload["toolkit_version"] == "1"
    assert set(payload["excluded_on_vm"]) == {"gpu"}

    sources: dict[str, list[dict[str, Any]]] = payload["sources"]
    expected_16 = {spec.src for spec in ALL_17_SOURCES if spec.src != "gpu"}
    assert set(sources) == expected_16

    files_by_src: dict[str, list[ObservedSourceFile]] = {}
    for idx, (src, records) in enumerate(sorted(sources.items()), start=1):
        assert len(records) >= 1, f"{src}: expected >= 1 live sample"
        lines = [json.dumps(r, ensure_ascii=False) for r in records]
        parsed = parse_observation_stream(lines)
        assert not parsed.issues, f"{src}: live sample parse issues: {parsed.issues}"
        assert len(parsed.observations) == len(records)
        assert all(obs.src == src and obs.v == "1" for obs in parsed.observations)
        files_by_src[src] = [_obs_file(f"/var/log/stackhand/{src}.jsonl", lines, inode=900 + idx)]

    # Verify manifest readiness passes end-to-end on the real live Telegraf 1.40.4-1 samples!
    manifest = build_toolkit_manifest(
        HostObservationProfile(
            tags=("host", "web/nginx", "docker"),
            gpu_status="absent",
            watched_dirs=("/var/log", "/etc/stackhand"),
            backup_dirs=("/var/backups/h07-test", "/var/backups/h07-empty"),
            web_error_logs=(
                WebSiteLogSpec(site="portal", input_id="front", path="/var/log/nginx/h07-portal-front.access.log"),
                WebSiteLogSpec(site="portal", input_id="api", path="/var/log/nginx/h07-portal-api.access.log"),
            ),
            web_probe_targets=(
                WebProbeTargetSpec(site="portal", target="portal-front", url="http://127.0.0.1:18081/health"),
                WebProbeTargetSpec(site="portal", target="portal-api", url="http://127.0.0.1:18082/health"),
            ),
            docker_available=True,
        )
    )
    readiness = verify_manifest_readiness(manifest, {}, files_by_src)
    assert readiness.ready is True, f"Missing live evidences: {[e.entry_id for e in readiness.missing_entries]}"
    assert len(readiness.evidences) == len(manifest.entries) == 19

    # Spot-check live captured domain & coverage artifacts
    web_obs = parse_observation_stream([json.dumps(r) for r in sources["web_errors"]]).observations
    assert any(o.is_coverage and o.coverage_state == "open" and o.input_id == "front" and (o.coverage_position or "").endswith("@0") for o in web_obs)
    assert any(o.is_domain and o.input_id == "api" and o.fields.get("status") == 502 for o in web_obs)
    assert any(o.is_coverage and o.coverage_state == "gap" and o.input_id == "front" for o in web_obs)

    log_obs = parse_observation_stream([json.dumps(r) for r in sources["log_errors"]]).observations
    assert any(o.is_domain and o.fields.get("priority") == 3 for o in log_obs)

    ctr_obs = parse_observation_stream([json.dumps(r) for r in sources["container_events"]]).observations
    assert any(o.is_domain and o.fields.get("action") == "create" for o in ctr_obs)

    # Verify Telegraf 1.40.4-1 native rotated archive naming (<src>.<YYYY-MM-DD>-<unix>.jsonl) & suffix naming
    assert is_archive_filename_for_src("rot_test.2026-12-10-1796876736.jsonl", "rot_test") is True
    assert is_archive_filename_for_src("cpu.2026-12-10-1796876736.jsonl", "cpu") is True
    assert is_archive_filename_for_src("cpu.jsonl.1", "cpu") is True
    assert is_archive_filename_for_src("cpu.jsonl", "cpu") is False
    assert is_archive_filename_for_src("cpu_extra.jsonl", "cpu") is False
    assert is_archive_filename_for_src("process.2026-12-10-1796876736.jsonl", "cpu") is False


def test_h_p4_t01_group_e_synthetic_history_compat() -> None:
    """H-P4-T01 cross-group check: Group E synthetic history parses cleanly & prehistory never grants readiness."""
    from stackhand.eval.history_gen import (
        AuthEventSpec,
        ScenarioSpec,
        ScheduledJobSpec,
        generate_synthetic_history,
    )

    t0 = datetime(2026, 10, 27, 7, 0, tzinfo=UTC)
    bundle = generate_synthetic_history(
        ScenarioSpec(
            scenario_id="h-p4-t01-compat",
            host_name="srv-1c",
            history_hours=2,
            scheduled_jobs=(
                ScheduledJobSpec(
                    job_name="backup_1c",
                    cron_expr="0 2 * * *",
                    command="/usr/local/bin/backup_1c.sh",
                    moscow_hour=2,
                    moscow_minute=0,
                    days_back=2,
                    backup_dir="/backup/pg",
                ),
            ),
            auth_events=(
                AuthEventSpec(
                    offset_seconds=-1800,
                    result="success",
                    user="admin",
                    remote_ip="10.0.1.99",
                    method="publickey",
                ),
            ),
        ),
        t0=t0,
    )

    assert bundle.jsonl_by_src, "Group E generator produced empty history"
    total_parsed = 0
    files_by_src: dict[str, list[ObservedSourceFile]] = {}
    pre_boundaries: dict[str, SourceFileBoundaries] = {}

    for idx, (src, lines) in enumerate(sorted(bundle.jsonl_by_src.items()), start=1):
        res = parse_observation_stream(lines)
        assert not res.issues, f"Group E synthetic {src} failed H07 parser: {res.issues}"
        assert len(res.observations) == len(lines)
        total_parsed += len(res.observations)
        obs_file = _obs_file(f"/var/log/stackhand/{src}.jsonl", list(lines), inode=1200 + idx)
        files_by_src[src] = [obs_file]
        pre_boundaries[src] = SourceFileBoundaries(
            src=src,
            active_path=f"/var/log/stackhand/{src}.jsonl",
            active=obs_file.boundary,
        )

    assert total_parsed > 0
    # Synthetic prehistory captured before start boundary MUST NEVER grant toolkit readiness!
    manifest = build_toolkit_manifest(HostObservationProfile(tags=("host",), gpu_status="absent"))
    readiness = verify_manifest_readiness(manifest, pre_boundaries, files_by_src)
    assert readiness.ready is False
    assert len(readiness.evidences) == 0
