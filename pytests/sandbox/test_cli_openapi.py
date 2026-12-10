"""S-P1-T08: CLI `python -m stackhand.sandbox --help` and deterministic OpenAPI/TS contract export."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from stackhand.sandbox.__main__ import parse_launch_config
from stackhand.sandbox.openapi_export import (
    DEFAULT_OPENAPI_OUTPUT,
    DEFAULT_TYPES_OUTPUT,
    build_openapi_schema,
    export_contracts,
    generate_typescript_types,
)

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_cli_help_and_argument_parsing() -> None:
    """`python -m stackhand.sandbox --help` succeeds and exposes all required CLI flags."""
    proc = subprocess.run(
        [sys.executable, "-m", "stackhand.sandbox", "--help"],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    for flag in (
        "--host",
        "--port",
        "--stackhand-url",
        "--stackhand-db",
        "--ollama-url",
        "--topology",
        "--static-dir",
        "--dry-run",
    ):
        assert flag in proc.stdout

    cfg_default = parse_launch_config([], environ={})
    assert cfg_default.host == "127.0.0.1"
    assert cfg_default.port == 8090
    assert cfg_default.stackhand_url == "http://127.0.0.1:8000"
    assert cfg_default.ollama_url == "http://127.0.0.1:11434"
    assert cfg_default.dry_run is False

    cfg_custom = parse_launch_config(
        [
            "--host",
            "127.0.0.1",
            "--port",
            "8091",
            "--stackhand-url",
            "http://127.0.0.1:8001",
            "--stackhand-db",
            "stand.sqlite3",
            "--ollama-url",
            "http://127.0.0.1:11435",
            "--topology",
            "infra/topology.json",
            "--static-dir",
            "frontend-sandbox/dist",
            "--dry-run",
        ],
        environ={},
    )
    assert cfg_custom.port == 8091
    assert cfg_custom.stackhand_db == Path("stand.sqlite3")
    assert cfg_custom.topology == Path("infra/topology.json")
    assert cfg_custom.static_dir == Path("frontend-sandbox/dist")
    assert cfg_custom.dry_run is True


def test_openapi_json_and_typescript_export_idempotent_and_valid(tmp_path: Path) -> None:
    """OpenAPI JSON & TS contract cover all 9 routes, export cleanly, and match committed artifacts."""
    schema = build_openapi_schema()
    assert schema["openapi"].startswith("3.")
    paths = set(schema["paths"].keys())
    expected_paths = {
        "/api/stands",
        "/api/stands/{stand_id}/defaults",
        "/api/handles-matrix",
        "/api/presets",
        "/api/status",
        "/api/state",
        "/api/validate",
        "/api/apply",
        "/api/restore-stand-i",
        "/api/jobs/{job_id}",
        "/api/jobs/{job_id}/events",
    }
    assert expected_paths.issubset(paths)

    schemas = schema["components"]["schemas"]
    for model_name in (
        "SandboxDesiredState",
        "ServerSandboxConfig",
        "LiveStateConfig",
        "HistoryStateConfig",
        "ServerPassportConfig",
        "OnboardingHint",
        "ServerCapabilities",
        "ServerIncidentPreset",
        "StandDemoPreset",
        "PresetsCatalogResponse",
        "ValidationResponse",
        "ApplyJobState",
        "ApplyStepEvent",
        "AppliedStateSnapshot",
        "SandboxStatusResponse",
        "HandlesMatrixResponse",
        "StandsListResponse",
    ):
        assert model_name in schemas

    # Export into tmp_path via CLI module and verify clean exit + deterministic JSON & TS
    openapi_tmp = tmp_path / "openapi.json"
    types_tmp = tmp_path / "types.ts"
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "stackhand.sandbox.openapi_export",
            "--openapi-out",
            str(openapi_tmp),
            "--types-out",
            str(types_tmp),
        ],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    assert "RuntimeWarning" not in proc.stderr

    parsed_tmp = json.loads(openapi_tmp.read_text(encoding="utf-8"))
    assert parsed_tmp == schema

    ts_text = types_tmp.read_text(encoding="utf-8")
    assert ts_text == generate_typescript_types(schema)
    for ts_symbol in (
        "export type StandId",
        "export type LoggerMode",
        "export type PresetCategory",
        "export interface SandboxDesiredState",
        "export interface ServerSandboxConfig",
        "export interface ServerIncidentPreset",
        "export interface StandDemoPreset",
        "export interface PresetsCatalogResponse",
        "export interface ApplyJobState",
        "export interface ApplyStepEvent",
        "export interface AppliedStateSnapshot",
        "export interface HandlesMatrixResponse",
        "export interface SandboxStatusResponse",
        "export const SANDBOX_API_ROUTES",
    ):
        assert ts_symbol in ts_text

    # Re-exporting twice is byte-for-byte identical and matches committed frontend-sandbox/src/api/*
    export_contracts(openapi_path=openapi_tmp, types_path=types_tmp)
    assert DEFAULT_OPENAPI_OUTPUT.is_file()
    assert DEFAULT_TYPES_OUTPUT.is_file()
    assert openapi_tmp.read_text(encoding="utf-8") == DEFAULT_OPENAPI_OUTPUT.read_text(encoding="utf-8")
    assert types_tmp.read_text(encoding="utf-8") == DEFAULT_TYPES_OUTPUT.read_text(encoding="utf-8")
