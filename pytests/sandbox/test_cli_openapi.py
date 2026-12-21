"""S-P1-T08: CLI `python -m stackhand.sandbox --help` and deterministic OpenAPI/TS contract export."""

from __future__ import annotations

import json
import re
import subprocess
import sys
import textwrap
from pathlib import Path

from stackhand.sandbox.__main__ import parse_launch_config
from stackhand.sandbox.openapi_export import (
    DEFAULT_OPENAPI_OUTPUT,
    DEFAULT_TYPES_OUTPUT,
    build_openapi_schema,
    export_contracts,
    export_openapi_schema,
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
        "--log-level",
    ):
        assert flag in proc.stdout
    assert "S-P1" not in proc.stdout
    assert "S-P2" not in proc.stdout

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


def _extract_sandbox_api_route_templates(ts_text: str) -> set[str]:
    """Extract normalized OpenAPI-style path templates from ``SANDBOX_API_ROUTES`` in ``types.ts``."""
    block_match = re.search(
        r"export const SANDBOX_API_ROUTES = \{(.*?)\} as const;",
        ts_text,
        re.DOTALL,
    )
    assert block_match is not None, "SANDBOX_API_ROUTES block not found in types.ts"
    block = block_match.group(1)

    def _camel_to_snake(name: str) -> str:
        return re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", name).lower()

    routes: set[str] = set()
    for raw_lit in re.findall(r'"(/api/[^"]+)"|`(/api/[^`]+)`', block):
        template = raw_lit[0] or raw_lit[1]
        template = template.split("?", 1)[0]
        template = re.sub(
            r"\$\{encodeURIComponent\(([A-Za-z0-9_]+)\)\}",
            lambda m: "{" + _camel_to_snake(m.group(1)) + "}",
            template,
        )
        routes.add(template)
    return routes


def test_openapi_json_and_typescript_export_idempotent_and_valid(tmp_path: Path) -> None:
    """OpenAPI JSON & TS contract cover all 11 routes, export cleanly, and match committed artifacts."""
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

    # Verify every OpenAPI path has a corresponding SANDBOX_API_ROUTES entry (1-to-1)
    assert _extract_sandbox_api_route_templates(ts_text) == paths

    # Re-exporting via export_openapi_schema & export_contracts is byte-for-byte identical
    # and matches committed frontend-sandbox/src/api/*
    openapi_only = tmp_path / "openapi_only.json"
    export_openapi_schema(openapi_only)
    assert openapi_only.read_text(encoding="utf-8") == DEFAULT_OPENAPI_OUTPUT.read_text(encoding="utf-8")

    export_contracts(openapi_path=openapi_tmp, types_path=types_tmp)
    assert DEFAULT_OPENAPI_OUTPUT.is_file()
    assert DEFAULT_TYPES_OUTPUT.is_file()
    assert openapi_tmp.read_text(encoding="utf-8") == DEFAULT_OPENAPI_OUTPUT.read_text(encoding="utf-8")
    assert types_tmp.read_text(encoding="utf-8") == DEFAULT_TYPES_OUTPUT.read_text(encoding="utf-8")


def test_sandbox_package_lazy_import_hygiene() -> None:
    """SB-06: PEP 562 lazy `stackhand.sandbox` does not eagerly pull `asyncssh`/`fastapi`/`handles`."""
    script = textwrap.dedent(
        """
        import sys
        import stackhand.sandbox as sb

        submods = [m for m in sys.modules if m.startswith("stackhand.sandbox.")]
        assert not submods, f"Unexpected eager sandbox submodules: {submods}"
        for forbidden in ("asyncssh", "fastapi", "stackhand.handles", "stackhand.eval"):
            assert forbidden not in sys.modules, f"Unexpected eager import: {forbidden}"
        assert set(sb.__all__).issubset(set(dir(sb)))
        assert set(sb.__all__).issubset(set(sb._EXPORT_TO_MODULE))
        try:
            getattr(sb, "_nonexistent_sandbox_symbol")
        except AttributeError:
            pass
        else:
            raise AssertionError("Expected AttributeError for unknown attribute")

        from stackhand.sandbox import CertBundle, build_self_signed_cert

        assert CertBundle is not None and callable(build_self_signed_cert)
        for forbidden in ("asyncssh", "fastapi", "stackhand.handles", "stackhand.eval"):
            assert forbidden not in sys.modules, f"Light lazy attr pulled {forbidden}"
        """
    )
    proc = subprocess.run(
        [sys.executable, "-W", "error", "-c", script],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr

    openapi_proc = subprocess.run(
        [
            sys.executable,
            "-W",
            "error::DeprecationWarning",
            "-c",
            "import stackhand.sandbox.openapi_export",
        ],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        check=False,
    )
    assert openapi_proc.returncode == 0, openapi_proc.stderr
