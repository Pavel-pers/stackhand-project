"""S03. CLI entrypoint for Stackhand Sandbox Control Plane (``python -m stackhand.sandbox``)."""

from __future__ import annotations

import argparse
import os
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

import uvicorn

from stackhand.sandbox.api import create_sandbox_app
from stackhand.sandbox.engine import LiveApplyBackend
from stackhand.sandbox.jobs import ApplyBackend, DryRunApplyBackend
from stackhand.sandbox.status import DEFAULT_OLLAMA_URL, DEFAULT_STACKHAND_URL

DEFAULT_SANDBOX_HOST = "127.0.0.1"
DEFAULT_SANDBOX_PORT = 8090


@dataclass(frozen=True)
class SandboxLaunchConfig:
    """Validated CLI launch configuration for ``python -m stackhand.sandbox``."""

    host: str
    port: int
    stackhand_url: str
    stackhand_db: Path | None
    ollama_url: str
    topology: Path | None
    static_dir: Path | None
    dry_run: bool
    log_level: str


def build_arg_parser(environ: Mapping[str, str] | None = None) -> argparse.ArgumentParser:
    """Build the CLI argument parser for ``python -m stackhand.sandbox``."""
    env = environ if environ is not None else os.environ
    default_host = env.get("STACKHAND_SANDBOX_HOST", DEFAULT_SANDBOX_HOST)
    default_port = int(env.get("STACKHAND_SANDBOX_PORT", str(DEFAULT_SANDBOX_PORT)))
    default_stackhand_url = env.get("STACKHAND_URL", DEFAULT_STACKHAND_URL)
    default_stackhand_db = env.get("STACKHAND_DB")
    default_ollama_url = env.get("STACKHAND_OLLAMA_URL", DEFAULT_OLLAMA_URL)
    default_topology = env.get("STACKHAND_TOPOLOGY")
    default_static_dir = env.get("STACKHAND_SANDBOX_STATIC_DIR")

    parser = argparse.ArgumentParser(
        prog="python -m stackhand.sandbox",
        description="Launch the standalone Stackhand Sandbox Control Plane web service (:8090).",
    )
    parser.add_argument(
        "--host",
        default=default_host,
        help=f"Bind address (default: {DEFAULT_SANDBOX_HOST}).",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=default_port,
        help=f"Bind TCP port (default: {DEFAULT_SANDBOX_PORT}).",
    )
    parser.add_argument(
        "--stackhand-url",
        default=default_stackhand_url,
        help=f"Stackhand backend base URL (default: {DEFAULT_STACKHAND_URL}).",
    )
    parser.add_argument(
        "--stackhand-db",
        default=default_stackhand_db,
        help="Path to Stackhand SQLite database (used for offline SQLite fallback when Stackhand is stopped).",
    )
    parser.add_argument(
        "--ollama-url",
        default=default_ollama_url,
        help=f"Ollama base URL for read-only status display (default: {DEFAULT_OLLAMA_URL}).",
    )
    parser.add_argument(
        "--topology",
        default=default_topology,
        help="Path to stand topology JSON (default: infra/topology.json).",
    )
    parser.add_argument(
        "--static-dir",
        default=default_static_dir,
        help="Built React SPA directory (default: frontend-sandbox/dist when present).",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Run apply jobs in dry-run simulation mode without touching VPSes or Stackhand DB.",
    )
    parser.add_argument(
        "--log-level",
        default="info",
        choices=("critical", "error", "warning", "info", "debug"),
        help="Uvicorn log level (default: info).",
    )
    return parser


def parse_launch_config(
    argv: Sequence[str] | None = None,
    *,
    environ: Mapping[str, str] | None = None,
) -> SandboxLaunchConfig:
    """Parse and validate CLI arguments into ``SandboxLaunchConfig``."""
    parser = build_arg_parser(environ=environ)
    ns = parser.parse_args(list(argv) if argv is not None else None)
    if ns.port < 1 or ns.port > 65535:
        parser.error("--port must be between 1 and 65535")
    return SandboxLaunchConfig(
        host=str(ns.host),
        port=int(ns.port),
        stackhand_url=str(ns.stackhand_url),
        stackhand_db=Path(ns.stackhand_db) if ns.stackhand_db else None,
        ollama_url=str(ns.ollama_url),
        topology=Path(ns.topology) if ns.topology else None,
        static_dir=Path(ns.static_dir) if ns.static_dir else None,
        dry_run=bool(ns.dry_run),
        log_level=str(ns.log_level),
    )


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entrypoint for ``python -m stackhand.sandbox`` and ``stackhand-sandbox``."""
    cfg = parse_launch_config(argv)
    backend: ApplyBackend = (
        DryRunApplyBackend()
        if cfg.dry_run
        else LiveApplyBackend(
            stackhand_url=cfg.stackhand_url,
            stackhand_db=cfg.stackhand_db,
            topology_path=cfg.topology,
        )
    )
    app = create_sandbox_app(
        backend=backend,
        topology_path=cfg.topology,
        static_dir=cfg.static_dir,
        stackhand_url=cfg.stackhand_url,
        stackhand_db=cfg.stackhand_db,
        ollama_url=cfg.ollama_url,
        dry_run=cfg.dry_run,
    )
    uvicorn.run(app, host=cfg.host, port=cfg.port, log_level=cfg.log_level)
    return 0


__all__ = [
    "DEFAULT_SANDBOX_HOST",
    "DEFAULT_SANDBOX_PORT",
    "SandboxLaunchConfig",
    "build_arg_parser",
    "main",
    "parse_launch_config",
]


if __name__ == "__main__":
    raise SystemExit(main())
