"""Tests for H07 profiles, versioned manifests, RD-005 constants, and Telegraf 1.40.x TOML generation.

Covers:
- All 17 canonical ``src`` (13 host + 2 web + 2 docker) and handle linkage
- RD-005 timeout constants (120 s install, 60 s rollback/uninstall)
- H-P4-T02: GPU absent vs nvidia/amd_rocm vs unreadable detected GPU
- H-P4-T08: 24h / 4MB rotation config and 7 vs 31 archives
- H-P4-T09: Four compositions (host, host+web, host+docker, host+web+docker) + unsupported:* tags
- Syntactically valid Telegraf TOML (parsed via stdlib ``tomllib``), zero foreign config modifications
"""

from __future__ import annotations

import tomllib

import pytest

from stackhand.handles import (
    ALL_17_SOURCES,
    DEFAULT_ARCHIVE_COUNT,
    DEFAULT_COLLECTORS_DIR,
    DEFAULT_CONFIG_DIR,
    DEFAULT_CURSOR_DIR,
    DEFAULT_LOG_DIR,
    DEFAULT_MANIFEST_PATH,
    DEFAULT_STATE_DIR,
    DEFAULT_SYSTEMD_UNIT,
    DEFAULT_TELEGRAF_DROPIN_PATH,
    DEFAULT_TELEGRAF_MAIN_CONF_PATH,
    HANDLES_BY_NAME,
    PINNED_TELEGRAF_VERSION,
    ROTATION_INTERVAL,
    ROTATION_MAX_SIZE,
    ROTATION_MAX_SIZE_BYTES,
    SHORT_ARCHIVE_COUNT,
    SHORT_ARCHIVE_SOURCES,
    SOURCES_BY_NAME,
    TOOLKIT_COLLECTORS_DIR,
    TOOLKIT_CONFIG_DIR,
    TOOLKIT_CURSOR_DIR,
    TOOLKIT_INSTALL_TIMEOUT_S,
    TOOLKIT_LOG_DIR,
    TOOLKIT_MANIFEST_PATH,
    TOOLKIT_ROLLBACK_TIMEOUT_S,
    TOOLKIT_STATE_DIR,
    TOOLKIT_SYSTEMD_UNIT,
    TOOLKIT_TELEGRAF_DROPIN_PATH,
    TOOLKIT_TELEGRAF_MAIN_CONF_PATH,
    TOOLKIT_UNINSTALL_TIMEOUT_S,
    TOOLKIT_VERSION,
    HostObservationProfile,
    ToolkitManifest,
    WebProbeTargetSpec,
    WebSiteLogSpec,
    build_toolkit_manifest,
    render_collectors_for_manifest,
    render_telegraf_config,
    rotation_archives_for_source,
)

EXPECTED_HOST_13 = frozenset(
    {
        "cpu",
        "mem",
        "diskio",
        "gpu",
        "process",
        "volumes",
        "dirs",
        "jobs",
        "job_runs",
        "backup_files",
        "services",
        "auth",
        "log_errors",
    }
)
EXPECTED_WEB_2 = frozenset({"web_errors", "web_probe"})
EXPECTED_DOCKER_2 = frozenset({"container_resources", "container_events"})


def test_rd005_constants_and_all_17_canonical_sources() -> None:
    """Verify release constants, RD-005 timeouts, and exact 13 host + 2 web + 2 docker = 17 sources."""
    assert TOOLKIT_VERSION == "1"
    assert PINNED_TELEGRAF_VERSION == "1.40.4-1"
    assert TOOLKIT_INSTALL_TIMEOUT_S == 120.0
    assert TOOLKIT_ROLLBACK_TIMEOUT_S == 60.0
    assert TOOLKIT_UNINSTALL_TIMEOUT_S == 60.0
    assert ROTATION_INTERVAL == "24h"
    assert ROTATION_MAX_SIZE == "4MB"
    assert ROTATION_MAX_SIZE_BYTES == 4 * 1024 * 1024
    assert SHORT_ARCHIVE_SOURCES == frozenset({"process", "container_resources"})
    assert SHORT_ARCHIVE_COUNT == 7
    assert DEFAULT_ARCHIVE_COUNT == 31

    assert len(ALL_17_SOURCES) == 17
    assert len(SOURCES_BY_NAME) == 17

    by_profile: dict[str, set[str]] = {"host": set(), "web": set(), "docker": set()}
    for spec in ALL_17_SOURCES:
        by_profile[spec.profile].add(spec.src)
        assert spec.handles, f"{spec.src} must reference at least one catalog handle"
        for hname in spec.handles:
            assert hname in HANDLES_BY_NAME
            assert HANDLES_BY_NAME[hname].kind == "A"
        expected_arch = 7 if spec.src in SHORT_ARCHIVE_SOURCES else 31
        assert spec.rotation_max_archives == expected_arch
        assert rotation_archives_for_source(spec.src) == expected_arch

    assert by_profile["host"] == EXPECTED_HOST_13
    assert by_profile["web"] == EXPECTED_WEB_2
    assert by_profile["docker"] == EXPECTED_DOCKER_2


def test_h_p4_t02_gpu_absent_vs_unreadable_manifest() -> None:
    """H-P4-T02: confirmed GPU absence excludes gpu; unreadable detected GPU keeps gpu mandatory & blocked."""
    # 1. Confirmed absence -> excluded with explicit Russian reason
    absent_manifest = build_toolkit_manifest(HostObservationProfile(tags=("host",), gpu_status="absent"))
    assert "gpu" not in absent_manifest.active_sources
    assert "gpu" in absent_manifest.excluded_by_src
    assert "отсутств" in absent_manifest.excluded_by_src["gpu"].reason.lower()
    assert not absent_manifest.has_readiness_blockers
    parsed_absent = tomllib.loads(render_telegraf_config(absent_manifest))
    assert "nvidia_smi" not in parsed_absent["inputs"]
    assert "amd_rocm_smi" not in parsed_absent["inputs"]

    # 2. Unreadable detected GPU -> NOT excluded, stays mandatory & blocks readiness!
    unreadable_manifest = build_toolkit_manifest(
        HostObservationProfile(
            tags=("host",),
            gpu_status="unreadable",
            gpu_unreadable_reason="Обнаружен NVIDIA GPU, но nvidia-smi вернул ошибку доступа.",
        )
    )
    assert "gpu" in unreadable_manifest.active_sources
    assert "gpu" not in unreadable_manifest.excluded_by_src
    assert unreadable_manifest.has_readiness_blockers
    assert [e.src for e in unreadable_manifest.blocked_entries] == ["gpu"]
    gpu_entry = unreadable_manifest.entries_for_src("gpu")[0]
    assert gpu_entry.readiness_blocked is True
    assert gpu_entry.blocked_reason is not None and "nvidia-smi" in gpu_entry.blocked_reason
    # Rendered TOML remains valid and keeps gpu.jsonl output while commenting blocked input
    toml_unreadable = render_telegraf_config(unreadable_manifest)
    parsed_unreadable = tomllib.loads(toml_unreadable)
    assert "BLOCKED mandatory input: gpu" in toml_unreadable
    output_srcs = [o["tagpass"]["src"][0] for o in parsed_unreadable["outputs"]["file"]]
    assert "gpu" in output_srcs

    # 3. NVIDIA and AMD ROCm active GPU -> dedicated Telegraf input plugins
    nvidia_manifest = build_toolkit_manifest(HostObservationProfile(tags=("host",), gpu_status="nvidia"))
    assert not nvidia_manifest.has_readiness_blockers
    assert nvidia_manifest.entries_for_src("gpu")[0].telegraf_plugin == "inputs.nvidia_smi"
    parsed_nv = tomllib.loads(render_telegraf_config(nvidia_manifest))
    assert len(parsed_nv["inputs"]["nvidia_smi"]) == 1
    assert parsed_nv["inputs"]["nvidia_smi"][0]["tags"] == {"kind": "metric", "src": "gpu", "v": "1"}

    amd_manifest = build_toolkit_manifest(HostObservationProfile(tags=("host",), gpu_status="amd_rocm"))
    assert not amd_manifest.has_readiness_blockers
    assert amd_manifest.entries_for_src("gpu")[0].telegraf_plugin == "inputs.amd_rocm_smi"
    parsed_amd = tomllib.loads(render_telegraf_config(amd_manifest))
    assert len(parsed_amd["inputs"]["amd_rocm_smi"]) == 1
    assert parsed_amd["inputs"]["amd_rocm_smi"][0]["tags"] == {"kind": "metric", "src": "gpu", "v": "1"}


def test_h_p4_t08_rotation_config_and_archive_counts() -> None:
    """H-P4-T08: every outputs.file sets 24h / 4MB and exact 7 vs 31 rotation_max_archives."""
    profile = HostObservationProfile(
        tags=("host", "web", "docker"),
        gpu_status="nvidia",
        backup_dirs=("/var/backups/pg",),
        web_error_logs=(
            WebSiteLogSpec(site="portal", input_id="front", path="/var/log/nginx/front.access.log"),
        ),
        web_probe_targets=(
            WebProbeTargetSpec(site="portal", target="portal-http", url="http://127.0.0.1:8080/health"),
        ),
        docker_available=True,
    )
    manifest = build_toolkit_manifest(profile)
    assert len(manifest.active_sources) == 17
    assert len(manifest.excluded) == 0

    toml_text = render_telegraf_config(manifest)
    parsed = tomllib.loads(toml_text)
    file_outputs = parsed["outputs"]["file"]
    assert len(file_outputs) == 17

    by_src = {out["tagpass"]["src"][0]: out for out in file_outputs}
    assert set(by_src) == set(SOURCES_BY_NAME)
    for src, out in by_src.items():
        assert out["files"] == [f"/var/log/stackhand/{src}.jsonl"]
        assert out["data_format"] == "json"
        assert out["use_batch_format"] is False
        assert out["json_timestamp_units"] == "1s"
        assert out["rotation_interval"] == "24h"
        assert out["rotation_max_size"] == "4MB"
        expected_archives = 7 if src in ("process", "container_resources") else 31
        assert out["rotation_max_archives"] == expected_archives


@pytest.mark.parametrize(
    ("composition", "tags", "with_web", "with_docker", "expected_active", "expected_excluded"),
    [
        (
            "host",
            ("host", "unsupported:1c", "unsupported:db"),
            False,
            False,
            EXPECTED_HOST_13 - {"gpu"},
            {"gpu"} | EXPECTED_WEB_2 | EXPECTED_DOCKER_2,
        ),
        (
            "host+web",
            ("host", "web/nginx", "unsupported:db"),
            True,
            False,
            (EXPECTED_HOST_13 - {"gpu"}) | EXPECTED_WEB_2,
            {"gpu"} | EXPECTED_DOCKER_2,
        ),
        (
            "host+docker",
            ("host", "docker", "unsupported:1c"),
            False,
            True,
            (EXPECTED_HOST_13 - {"gpu"}) | EXPECTED_DOCKER_2,
            {"gpu"} | EXPECTED_WEB_2,
        ),
        (
            "host+web+docker",
            ("host", "web/nginx", "docker", "unsupported:1c", "unsupported:db"),
            True,
            True,
            (EXPECTED_HOST_13 - {"gpu"}) | EXPECTED_WEB_2 | EXPECTED_DOCKER_2,
            {"gpu"},
        ),
    ],
)
def test_h_p4_t09_four_compositions_cover_all_17_sources(
    composition: str,
    tags: tuple[str, ...],
    with_web: bool,
    with_docker: bool,
    expected_active: frozenset[str],
    expected_excluded: frozenset[str],
) -> None:
    """H-P4-T09: verify exact 17-source partition, TOML outputs/frequencies, and round-trip manifest."""
    web_logs = (
        (
            WebSiteLogSpec(site="portal", input_id="front", path="/var/log/nginx/portal-front.access.log"),
            WebSiteLogSpec(site="portal", input_id="api", path="/var/log/nginx/portal-api.access.log"),
        )
        if with_web
        else ()
    )
    web_targets = (
        (
            WebProbeTargetSpec(site="portal", target="portal-front", url="http://127.0.0.1:18081/health"),
            WebProbeTargetSpec(site="portal", target="portal-api", url="http://127.0.0.1:18082/health"),
        )
        if with_web
        else ()
    )

    profile = HostObservationProfile(
        tags=tags,
        has_block_devices=True,
        gpu_status="absent",
        watched_dirs=("/var/log", "/etc"),
        backup_dirs=("/var/backups/h07",),
        web_error_logs=web_logs,
        web_probe_targets=web_targets,
        docker_available=with_docker,
    )
    manifest = build_toolkit_manifest(profile)

    # Exact partition of all 17 canonical sources
    active_set = set(manifest.active_sources)
    excluded_set = set(manifest.excluded_by_src)
    assert active_set == expected_active, f"{composition}: active mismatch"
    assert excluded_set == expected_excluded, f"{composition}: excluded mismatch"
    assert active_set.isdisjoint(excluded_set)
    assert (active_set | excluded_set) == set(SOURCES_BY_NAME)
    assert not manifest.has_readiness_blockers

    # Unsupported tags never add loggers
    for t in tags:
        if t.startswith("unsupported:"):
            assert t in manifest.ignored_unsupported_tags
    assert all(t in ("host", "web", "docker") for t in manifest.tags)

    # Every excluded source has a non-empty Russian reason
    for excl in manifest.excluded:
        assert excl.reason.strip()

    # Manifest never owns foreign service configs
    for owned in manifest.owned_paths:
        assert not owned.startswith(("/etc/nginx", "/etc/apache2", "/etc/crontab", "/etc/ssh", "/etc/docker"))

    # JSON / dict round-trip exact equality
    round_tripped = ToolkitManifest.from_json(manifest.to_json())
    assert round_tripped == manifest

    # Rendered TOML parses cleanly and matches canonical intervals & outputs
    toml_text = render_telegraf_config(manifest)
    parsed = tomllib.loads(toml_text)
    assert parsed["agent"]["interval"] == "5m"
    assert parsed["agent"]["flush_interval"] == "10s"
    assert parsed["agent"]["precision"] == "1s"
    assert parsed["agent"]["round_interval"] is False

    # Canonical frequencies
    assert parsed["inputs"]["cpu"][0]["interval"] == "5m"
    assert parsed["inputs"]["mem"][0]["interval"] == "5m"
    assert parsed["inputs"]["diskio"][0]["interval"] == "5m"
    assert parsed["inputs"]["procstat"][0]["interval"] == "5m"
    assert parsed["inputs"]["disk"][0]["interval"] == "1h"

    exec_by_cmd = {item["commands"][0][0]: item for item in parsed["inputs"]["exec"]}
    assert exec_by_cmd["/usr/local/libexec/stackhand/stackhand-dirs.py"]["interval"] == "24h"
    assert exec_by_cmd["/usr/local/libexec/stackhand/stackhand-jobs.py"]["interval"] == "1h"
    assert exec_by_cmd["/usr/local/libexec/stackhand/stackhand-backup-files.py"]["interval"] == "1h"
    # Direct executable array-of-arrays syntax in inputs.exec (Telegraf 1.39+/1.40+ without DeprecationWarning)
    for exec_block in parsed["inputs"]["exec"]:
        assert "command" not in exec_block
        assert isinstance(exec_block["commands"], list) and len(exec_block["commands"]) == 1
        argv_entry = exec_block["commands"][0]
        assert isinstance(argv_entry, list) and len(argv_entry) == 1
        assert argv_entry[0].startswith("/usr/local/libexec/stackhand/")
        assert " " not in argv_entry[0]

    # Outputs match active sources 1:1
    file_outputs = parsed["outputs"]["file"]
    assert {o["tagpass"]["src"][0] for o in file_outputs} == active_set

    # Web inputs & multi-log collector
    if with_web:
        probes = parsed["inputs"]["http_response"]
        assert len(probes) == 2
        assert {p["tags"]["target"] for p in probes} == {"portal-front", "portal-api"}
        assert all(p["interval"] == "5m" for p in probes)
        assert any(
            "/usr/local/libexec/stackhand/stackhand-web-errors-execd.py" in item["command"]
            for item in parsed["inputs"]["execd"]
        )
    else:
        assert "http_response" not in parsed["inputs"]

    # Docker inputs
    if with_docker:
        assert len(parsed["inputs"]["docker"]) == 1
        assert parsed["inputs"]["docker"][0]["interval"] == "5m"
        assert any(
            "/usr/local/libexec/stackhand/stackhand-docker-events-execd.py" in item["command"]
            for item in parsed["inputs"]["execd"]
        )
    else:
        assert "docker" not in parsed["inputs"]

    # Collector script set matches manifest.collector_scripts
    rendered_scripts = render_collectors_for_manifest(manifest)
    assert set(rendered_scripts) == set(manifest.collector_scripts)


def test_docker_tag_with_unavailable_engine_blocks_readiness_and_optional_exclusions() -> None:
    """Confirm docker tag without accessible Engine blocks readiness, while absent block/backup/scheduler exclude."""
    blocked_docker = build_toolkit_manifest(
        HostObservationProfile(
            tags=("host", "docker"),
            has_block_devices=False,
            watched_dirs=(),
            has_scheduler=False,
            has_job_runs_source=False,
            backup_dirs=(),
            has_services_source=False,
            has_auth_source=False,
            has_log_errors_source=False,
            docker_available=False,
        )
    )
    assert blocked_docker.has_readiness_blockers
    assert {e.src for e in blocked_docker.blocked_entries} == {"container_resources", "container_events"}
    for src in ("diskio", "gpu", "dirs", "jobs", "job_runs", "backup_files", "services", "auth", "log_errors"):
        assert src in blocked_docker.excluded_by_src
    # fast_startup overrides periodic intervals for rapid readiness checks
    fast_toml = tomllib.loads(render_telegraf_config(blocked_docker, fast_startup=True))
    assert fast_toml["agent"]["interval"] == "5s"
    assert fast_toml["agent"]["flush_interval"] == "2s"
    assert fast_toml["inputs"]["disk"][0]["interval"] == "5s"


def test_default_paths_match_canonical_installer_constants() -> None:
    """All ``DEFAULT_*`` constants in ``profiles.py`` must alias canonical ``TOOLKIT_*`` paths (zero drift)."""
    assert DEFAULT_LOG_DIR == TOOLKIT_LOG_DIR == "/var/log/stackhand"
    assert DEFAULT_COLLECTORS_DIR == TOOLKIT_COLLECTORS_DIR == "/usr/local/libexec/stackhand"
    assert DEFAULT_STATE_DIR == TOOLKIT_STATE_DIR == "/var/lib/stackhand"
    assert DEFAULT_CURSOR_DIR == TOOLKIT_CURSOR_DIR == "/var/lib/stackhand/cursors"
    assert DEFAULT_CONFIG_DIR == TOOLKIT_CONFIG_DIR == "/etc/stackhand"
    assert DEFAULT_MANIFEST_PATH == TOOLKIT_MANIFEST_PATH == "/etc/stackhand/manifest.json"
    assert DEFAULT_TELEGRAF_MAIN_CONF_PATH == TOOLKIT_TELEGRAF_MAIN_CONF_PATH == "/etc/telegraf/telegraf.conf"
    assert DEFAULT_TELEGRAF_DROPIN_PATH == TOOLKIT_TELEGRAF_DROPIN_PATH == "/etc/telegraf/telegraf.d/stackhand.conf"
    assert DEFAULT_SYSTEMD_UNIT == TOOLKIT_SYSTEMD_UNIT == "telegraf.service"

    manifest = build_toolkit_manifest(HostObservationProfile(tags=("host",), gpu_status="absent"))
    assert manifest.manifest_path == TOOLKIT_MANIFEST_PATH
    assert manifest.telegraf_config_path == TOOLKIT_TELEGRAF_DROPIN_PATH
    assert TOOLKIT_MANIFEST_PATH in manifest.owned_paths
    assert TOOLKIT_TELEGRAF_DROPIN_PATH in manifest.owned_paths
