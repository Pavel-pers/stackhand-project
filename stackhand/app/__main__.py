"""CLI entrypoint for launching the Stackhand production server (`python -m stackhand.app`)."""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

import uvicorn

from stackhand.app.config import (
    DEFAULT_GPU_HOURLY_RATE_USD,
    DEFAULT_HOST,
    DEFAULT_OLLAMA_BASE_URL,
    DEFAULT_PHOENIX_OTLP_ENDPOINT,
    DEFAULT_PORT,
    AppRuntimeConfig,
    build_client_config,
    build_stand_config,
    build_uvicorn_log_config,
)
from stackhand.app.db import utc_now_iso
from stackhand.app.production import (
    DEFAULT_PRODUCTION_MANIFEST_VERSION,
    DEFAULT_PRODUCTION_MODEL_NAME,
    DEFAULT_PRODUCTION_RECURSION_LIMIT,
    DEFAULT_PRODUCTION_SEED,
    create_production_app,
    resolve_default_static_dir,
)
from stackhand.observability.safe_log import SafeLogRecord, emit_safe_log


@dataclass(frozen=True)
class ParsedCliLaunch:
    """Validated CLI launch specification for ``python -m stackhand.app``."""

    config: AppRuntimeConfig
    model_name: str
    known_hosts: str | None
    ssh_port: int
    seed: int
    manifest_version: str
    recursion_limit: int
    check_config: bool
    log_level: str
    phoenix_base_url: str | None = None


def _normalize_db_url(raw_db: str | None, *, env: Literal["client", "eval"]) -> str:
    if raw_db is None or not raw_db.strip():
        return "sqlite:///stackhand-stand.db" if env == "eval" else "sqlite:///stackhand.db"
    stripped = raw_db.strip()
    if stripped.lower().startswith("sqlite:"):
        return stripped
    resolved = Path(stripped).expanduser().resolve()
    return f"sqlite:///{resolved}"


def build_arg_parser(environ: Mapping[str, str] | None = None) -> argparse.ArgumentParser:
    """Build the CLI argument parser honoring ``STACKHAND_*`` environment defaults."""
    env_map = environ if environ is not None else os.environ
    default_env = env_map.get("STACKHAND_ENV", "client")
    default_host = env_map.get("STACKHAND_HOST", DEFAULT_HOST)
    default_port = int(env_map.get("STACKHAND_PORT", str(DEFAULT_PORT)))
    default_db = env_map.get("STACKHAND_DB")
    default_static = env_map.get("STACKHAND_STATIC_DIR")
    default_log_file = env_map.get("STACKHAND_LOG_FILE")
    default_ollama = env_map.get("STACKHAND_OLLAMA_URL", DEFAULT_OLLAMA_BASE_URL)
    default_model = env_map.get("STACKHAND_MODEL", DEFAULT_PRODUCTION_MODEL_NAME)
    default_kh = env_map.get("STACKHAND_KNOWN_HOSTS")
    default_phoenix = env_map.get("STACKHAND_PHOENIX_ENDPOINT")
    default_phoenix_base = env_map.get("STACKHAND_PHOENIX_BASE_URL")
    default_gpu_rate = float(
        env_map.get("STACKHAND_GPU_HOURLY_RATE_USD", str(DEFAULT_GPU_HOURLY_RATE_USD))
    )
    default_ssh_port = int(env_map.get("STACKHAND_SSH_PORT", "22"))
    default_seed = int(env_map.get("STACKHAND_SEED", str(DEFAULT_PRODUCTION_SEED)))

    parser = argparse.ArgumentParser(
        prog="python -m stackhand.app",
        description="Launch the Stackhand FastAPI + React SPA + LangGraph production backend.",
    )
    parser.add_argument(
        "--env",
        choices=("client", "eval"),
        default=default_env,
        help="Runtime environment: 'client' (local only, 0 tracing) or 'eval' (stand OTLP tracing).",
    )
    parser.add_argument(
        "--host",
        default=default_host,
        help=f"Bind address (default: {DEFAULT_HOST} for SSH port-forward access).",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=default_port,
        help=f"Bind TCP port (default: {DEFAULT_PORT}).",
    )
    parser.add_argument(
        "--db",
        default=default_db,
        help="SQLite file path or sqlite:/// URL (default: sqlite:///stackhand.db).",
    )
    parser.add_argument(
        "--static-dir",
        default=default_static,
        help="Built React SPA directory (defaults to <repo>/frontend/dist when present).",
    )
    parser.add_argument(
        "--no-static",
        action="store_true",
        help="Disable mounting the built React SPA static files.",
    )
    parser.add_argument(
        "--log-file",
        default=default_log_file,
        help="Path to secret-scrubbed JSON-lines application log file.",
    )
    parser.add_argument(
        "--ollama-url",
        default=default_ollama,
        help=f"Ollama base URL (default: {DEFAULT_OLLAMA_BASE_URL}).",
    )
    parser.add_argument(
        "--model",
        default=default_model,
        help=f"Ollama model tag (default: {DEFAULT_PRODUCTION_MODEL_NAME}).",
    )
    parser.add_argument(
        "--known-hosts",
        default=default_kh,
        help="Path to trusted SSH known_hosts file required for managed host verification.",
    )
    parser.add_argument(
        "--phoenix-endpoint",
        default=default_phoenix,
        help=(
            "Arize Phoenix OTLP HTTP traces endpoint (eval mode only; "
            f"default in eval: {DEFAULT_PHOENIX_OTLP_ENDPOINT})."
        ),
    )
    parser.add_argument(
        "--phoenix-base-url",
        default=default_phoenix_base,
        help=(
            "Optional explicit Arize Phoenix HTTP/HTTPS base URL for Operator UI trace deep links "
            "(eval mode only; defaults to deriving from --phoenix-endpoint)."
        ),
    )
    parser.add_argument(
        "--no-tracing",
        action="store_true",
        help="Disable OpenTelemetry tracing in eval mode (client mode always disables tracing).",
    )
    parser.add_argument(
        "--gpu-rate",
        type=float,
        default=default_gpu_rate,
        help=f"Stand GPU hourly rate in USD for U13 cost reports (default: {DEFAULT_GPU_HOURLY_RATE_USD}).",
    )
    parser.add_argument(
        "--ssh-port",
        type=int,
        default=default_ssh_port,
        help="Default SSH port for managed Linux hosts (default: 22).",
    )
    parser.add_argument(
        "--seed",
        type=int,
        default=default_seed,
        help=f"Deterministic generation seed for Ollama requests (default: {DEFAULT_PRODUCTION_SEED}).",
    )
    parser.add_argument(
        "--manifest-version",
        default=DEFAULT_PRODUCTION_MANIFEST_VERSION,
        help=f"Active toolkit catalog manifest version (default: {DEFAULT_PRODUCTION_MANIFEST_VERSION}).",
    )
    parser.add_argument(
        "--recursion-limit",
        type=int,
        default=DEFAULT_PRODUCTION_RECURSION_LIMIT,
        help=f"LangGraph recursion limit per session invocation (default: {DEFAULT_PRODUCTION_RECURSION_LIMIT}).",
    )
    parser.add_argument(
        "--log-level",
        default="info",
        choices=("critical", "error", "warning", "info", "debug"),
        help="Uvicorn log level (default: info).",
    )
    parser.add_argument(
        "--check-config",
        action="store_true",
        help="Validate configuration and print non-secret JSON summary without starting uvicorn.",
    )
    return parser


def parse_runtime_args(
    argv: Sequence[str] | None = None,
    *,
    environ: Mapping[str, str] | None = None,
) -> ParsedCliLaunch:
    """Parse CLI arguments and build a strictly validated ``AppRuntimeConfig``."""
    env_map = environ if environ is not None else os.environ
    parser = build_arg_parser(env_map)
    ns = parser.parse_args(list(argv) if argv is not None else None)

    env: Literal["client", "eval"] = ns.env
    db_url = _normalize_db_url(ns.db, env=env)

    resolved_static: Path | None
    if ns.no_static:
        resolved_static = None
    elif ns.static_dir is not None and str(ns.static_dir).strip():
        resolved_static = Path(str(ns.static_dir)).expanduser().resolve()
        if not resolved_static.is_dir():
            parser.error(f"--static-dir does not exist or is not a directory: {resolved_static}")
    else:
        resolved_static = resolve_default_static_dir()

    phoenix_base_url: str | None = None
    if env == "client":
        if ns.phoenix_endpoint is not None and str(ns.phoenix_endpoint).strip():
            parser.error("--phoenix-endpoint is forbidden when --env=client.")
        if ns.phoenix_base_url is not None and str(ns.phoenix_base_url).strip():
            parser.error("--phoenix-base-url is forbidden when --env=client.")
        config = build_client_config(
            host=ns.host,
            port=ns.port,
            db_url=db_url,
            static_dir=resolved_static,
            log_file=Path(ns.log_file).expanduser().resolve() if ns.log_file else None,
            ollama_base_url=ns.ollama_url,
            gpu_hourly_rate_usd=ns.gpu_rate,
        )
    else:
        tracing_enabled = not bool(ns.no_tracing)
        phoenix_endpoint = (
            str(ns.phoenix_endpoint).strip()
            if ns.phoenix_endpoint is not None and str(ns.phoenix_endpoint).strip()
            else (DEFAULT_PHOENIX_OTLP_ENDPOINT if tracing_enabled else None)
        )
        if ns.phoenix_base_url is not None and str(ns.phoenix_base_url).strip():
            from stackhand.observability.phoenix import normalize_phoenix_base_url

            try:
                phoenix_base_url = normalize_phoenix_base_url(str(ns.phoenix_base_url))
            except ValueError as exc:
                parser.error(f"Invalid --phoenix-base-url: {exc}")
        phoenix_api_key = env_map.get("PHOENIX_API_KEY") if tracing_enabled else None
        config = build_stand_config(
            host=ns.host,
            port=ns.port,
            db_url=db_url,
            static_dir=resolved_static,
            log_file=Path(ns.log_file).expanduser().resolve() if ns.log_file else None,
            ollama_base_url=ns.ollama_url,
            tracing_enabled=tracing_enabled,
            phoenix_otlp_endpoint=phoenix_endpoint,
            phoenix_api_key=phoenix_api_key,
            gpu_hourly_rate_usd=ns.gpu_rate,
        )

    known_hosts = str(Path(ns.known_hosts).expanduser().resolve()) if ns.known_hosts else None
    return ParsedCliLaunch(
        config=config,
        model_name=str(ns.model).strip(),
        known_hosts=known_hosts,
        ssh_port=int(ns.ssh_port),
        seed=int(ns.seed),
        manifest_version=str(ns.manifest_version).strip(),
        recursion_limit=int(ns.recursion_limit),
        check_config=bool(ns.check_config),
        log_level=str(ns.log_level),
        phoenix_base_url=phoenix_base_url,
    )


def format_non_secret_config_summary(launch: ParsedCliLaunch) -> dict[str, Any]:
    """Build a strictly non-secret configuration summary suitable for ``--check-config`` and logs."""
    cfg = launch.config
    return {
        "env": cfg.env,
        "host": cfg.host,
        "port": cfg.port,
        "db_url": cfg.db_url,
        "static_dir": str(cfg.static_dir) if cfg.static_dir is not None else None,
        "log_file": str(cfg.log_file) if cfg.log_file is not None else None,
        "ollama_base_url": cfg.ollama_base_url,
        "model": launch.model_name,
        "known_hosts": launch.known_hosts,
        "ssh_port": launch.ssh_port,
        "manifest_version": launch.manifest_version,
        "recursion_limit": launch.recursion_limit,
        "tracing_enabled": cfg.tracing_enabled,
        "phoenix_otlp_endpoint": cfg.phoenix_otlp_endpoint,
        "phoenix_base_url": launch.phoenix_base_url,
        "external_judge_allowed": cfg.external_judge_allowed,
        "gpu_hourly_rate_usd": cfg.gpu_hourly_rate_usd,
    }


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entrypoint for ``python -m stackhand.app``."""
    launch = parse_runtime_args(argv)
    summary = format_non_secret_config_summary(launch)
    if launch.check_config:
        print(json.dumps(summary, ensure_ascii=False, indent=2))
        return 0

    app = create_production_app(
        config=launch.config,
        known_hosts=launch.known_hosts,
        model_name=launch.model_name,
        seed=launch.seed,
        ssh_port=launch.ssh_port,
        manifest_version=launch.manifest_version,
        recursion_limit=launch.recursion_limit,
        phoenix_base_url=launch.phoenix_base_url,
    )
    bundle = app.state.production
    if bundle.app_logger is not None:
        cfg = launch.config
        emit_safe_log(
            bundle.app_logger,
            logging.INFO,
            SafeLogRecord(
                observed_at_utc=utc_now_iso(),
                level="INFO",
                env=cfg.env,
                logger=bundle.app_logger.name,
                event="app.started",
                scope_kind="process",
                unbound=True,
                tracing_enabled=cfg.tracing_enabled,
                phoenix_configured=cfg.phoenix_otlp_endpoint is not None,
                external_judge_allowed=cfg.external_judge_allowed,
                port=cfg.port if cfg.port >= 1 else None,
            ),
        )
        for handler in bundle.app_logger.handlers:
            handler.flush()

    uvicorn.run(
        app,
        host=launch.config.host,
        port=launch.config.port,
        log_level=launch.log_level,
        log_config=build_uvicorn_log_config(
            env=launch.config.env,
            log_level=launch.log_level,
            log_file=launch.config.log_file,
        ),
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
