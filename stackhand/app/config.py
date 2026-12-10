"""U12: Client vs stand runtime configuration and secret-scrubbing structured JSON file logging."""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator, model_validator

from stackhand.app.db import utc_now_iso
from stackhand.app.journal import assert_no_secrets, redact_secrets

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8000
DEFAULT_OLLAMA_BASE_URL = "http://127.0.0.1:11434"
DEFAULT_PHOENIX_OTLP_ENDPOINT = "http://127.0.0.1:6006/v1/traces"
DEFAULT_GPU_HOURLY_RATE_USD = 0.50  # RD-003 default stand GPU hourly rate

_STANDARD_LOG_RECORD_ATTRS = frozenset(
    {
        "args",
        "asctime",
        "created",
        "exc_info",
        "exc_text",
        "filename",
        "funcName",
        "levelname",
        "levelno",
        "lineno",
        "module",
        "msecs",
        "message",
        "msg",
        "name",
        "pathname",
        "process",
        "processName",
        "relativeCreated",
        "stack_info",
        "taskName",
        "thread",
        "threadName",
    }
)


class AppRuntimeConfig(BaseModel):
    """Validated runtime configuration separating client and stand (``eval``) environments.

    Invariants (``docs/canon/design/operations.md``, ``U-P3``):
    - Single uvicorn/FastAPI process defaults to ``127.0.0.1`` (SSH port-forward access).
    - ``env='client'`` strictly forbids OpenTelemetry tracing, Phoenix OTLP endpoints, and
      external judge export.
    - ``env='eval'`` permits stand OTel → Arize Phoenix tracing and external stand evaluation.
    - ``gpu_hourly_rate_usd`` defaults to ``0.50`` per RD-003 and remains configurable.
    """

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    env: Literal["client", "eval"]
    host: str = DEFAULT_HOST
    port: int = Field(default=DEFAULT_PORT, ge=0, le=65535)
    db_url: str = "sqlite:///stackhand.db"
    static_dir: Path | None = None
    log_file: Path | None = None
    ollama_base_url: str = DEFAULT_OLLAMA_BASE_URL
    tracing_enabled: bool = False
    phoenix_otlp_endpoint: str | None = None
    phoenix_api_key: SecretStr | None = None
    service_name: str = "stackhand-backend"
    gpu_hourly_rate_usd: float = Field(default=DEFAULT_GPU_HOURLY_RATE_USD, ge=0.0)
    external_judge_allowed: bool = False

    @model_validator(mode="before")
    @classmethod
    def _apply_env_defaults_and_strict_types(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data
        updated = dict(data)
        if "port" in updated and isinstance(updated["port"], bool):
            raise ValueError("port must be an integer, not bool.")
        if "gpu_hourly_rate_usd" in updated and isinstance(updated["gpu_hourly_rate_usd"], bool):
            raise ValueError("gpu_hourly_rate_usd must be a number, not bool.")
        if updated.get("env") == "eval" and updated.get("external_judge_allowed") is None:
            updated["external_judge_allowed"] = True
        elif updated.get("env") == "client" and updated.get("external_judge_allowed") is None:
            updated["external_judge_allowed"] = False
        return updated

    @field_validator("host", "db_url", "ollama_base_url", "service_name")
    @classmethod
    def _require_non_blank(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("Configuration string field must be non-empty.")
        return stripped

    @field_validator("db_url")
    @classmethod
    def _validate_sqlite_url(cls, value: str) -> str:
        if not value.lower().startswith("sqlite:"):
            raise ValueError(f"Expected sqlite db_url, got {value!r}.")
        return value

    @field_validator("ollama_base_url")
    @classmethod
    def _validate_http_url(cls, value: str) -> str:
        lower = value.lower()
        if not lower.startswith(("http://", "https://")):
            raise ValueError(f"Expected http:// or https:// URL, got {value!r}.")
        return value

    @model_validator(mode="after")
    def _enforce_environment_boundaries(self) -> Self:
        if self.env == "client":
            if self.tracing_enabled:
                raise ValueError(
                    "Client environment forbids OpenTelemetry tracing (tracing_enabled must be False)."
                )
            if self.phoenix_otlp_endpoint is not None:
                raise ValueError(
                    "Client environment forbids configuring phoenix_otlp_endpoint."
                )
            if self.phoenix_api_key is not None:
                raise ValueError(
                    "Client environment forbids configuring phoenix_api_key."
                )
            if self.external_judge_allowed:
                raise ValueError(
                    "Client environment forbids external_judge_allowed=True; customer data stays local."
                )
            return self

        # Stand (`eval`) environment
        if self.tracing_enabled and self.phoenix_otlp_endpoint is None:
            self.phoenix_otlp_endpoint = DEFAULT_PHOENIX_OTLP_ENDPOINT

        if self.phoenix_otlp_endpoint is not None:
            endpoint = self.phoenix_otlp_endpoint.strip()
            if not endpoint or not (
                endpoint.lower().startswith("http://") or endpoint.lower().startswith("https://")
            ):
                raise ValueError(
                    f"phoenix_otlp_endpoint must be a valid http:// or https:// URL, got {endpoint!r}."
                )
            self.phoenix_otlp_endpoint = endpoint

        return self


def build_client_config(
    *,
    host: str = DEFAULT_HOST,
    port: int = DEFAULT_PORT,
    db_url: str = "sqlite:///stackhand.db",
    static_dir: str | Path | None = None,
    log_file: str | Path | None = None,
    ollama_base_url: str = DEFAULT_OLLAMA_BASE_URL,
    service_name: str = "stackhand-backend",
    gpu_hourly_rate_usd: float = DEFAULT_GPU_HOURLY_RATE_USD,
) -> AppRuntimeConfig:
    """Build a hardened client-environment runtime configuration (zero tracing / external export)."""
    return AppRuntimeConfig(
        env="client",
        host=host,
        port=port,
        db_url=db_url,
        static_dir=Path(static_dir) if static_dir is not None else None,
        log_file=Path(log_file) if log_file is not None else None,
        ollama_base_url=ollama_base_url,
        tracing_enabled=False,
        phoenix_otlp_endpoint=None,
        service_name=service_name,
        gpu_hourly_rate_usd=gpu_hourly_rate_usd,
        external_judge_allowed=False,
    )


def build_stand_config(
    *,
    host: str = DEFAULT_HOST,
    port: int = DEFAULT_PORT,
    db_url: str = "sqlite:///stackhand-stand.db",
    static_dir: str | Path | None = None,
    log_file: str | Path | None = None,
    ollama_base_url: str = DEFAULT_OLLAMA_BASE_URL,
    tracing_enabled: bool = True,
    phoenix_otlp_endpoint: str | None = DEFAULT_PHOENIX_OTLP_ENDPOINT,
    phoenix_api_key: SecretStr | str | None = None,
    service_name: str = "stackhand-backend-eval",
    gpu_hourly_rate_usd: float = DEFAULT_GPU_HOURLY_RATE_USD,
    external_judge_allowed: bool = True,
) -> AppRuntimeConfig:
    """Build a stand (``eval``) runtime configuration for I-5/E-F04/Phoenix tracing."""
    secret_key: SecretStr | None
    if isinstance(phoenix_api_key, SecretStr):
        secret_key = phoenix_api_key
    elif isinstance(phoenix_api_key, str) and phoenix_api_key.strip():
        secret_key = SecretStr(phoenix_api_key.strip())
    else:
        secret_key = None
    return AppRuntimeConfig(
        env="eval",
        host=host,
        port=port,
        db_url=db_url,
        static_dir=Path(static_dir) if static_dir is not None else None,
        log_file=Path(log_file) if log_file is not None else None,
        ollama_base_url=ollama_base_url,
        tracing_enabled=tracing_enabled,
        phoenix_otlp_endpoint=phoenix_otlp_endpoint if tracing_enabled else None,
        phoenix_api_key=secret_key if tracing_enabled else None,
        service_name=service_name,
        gpu_hourly_rate_usd=gpu_hourly_rate_usd,
        external_judge_allowed=external_judge_allowed,
    )


def _json_safe_value(value: Any) -> Any:
    """Convert redacted values into strictly JSON-serializable primitives."""
    cleaned = redact_secrets(value)
    if cleaned is None or isinstance(cleaned, (str, int, float, bool)):
        return cleaned
    if isinstance(cleaned, Path):
        return str(cleaned)
    if isinstance(cleaned, dict):
        return {str(k): _json_safe_value(v) for k, v in cleaned.items()}
    if isinstance(cleaned, (list, tuple, set, frozenset)):
        return [_json_safe_value(item) for item in cleaned]
    return str(redact_secrets(str(cleaned)))


class SecretScrubbingJsonFormatter(logging.Formatter):
    """Single-line UTF-8 JSON log formatter that scrubs all SSH keys before serialization."""

    def format(self, record: logging.LogRecord) -> str:
        raw_msg = record.getMessage()
        parsed_payload: dict[str, Any] | None = None
        if raw_msg.startswith("{") and raw_msg.endswith("}"):
            try:
                loaded = json.loads(raw_msg)
                if isinstance(loaded, dict):
                    parsed_payload = loaded
            except ValueError:
                parsed_payload = None

        entry: dict[str, Any] = {
            "ts": utc_now_iso(),
            "level": record.levelname,
            "logger": record.name,
            "event": "app.log",
        }

        if parsed_payload is not None:
            sanitized_msg_dict = _json_safe_value(parsed_payload)
            assert isinstance(sanitized_msg_dict, dict)
            entry.update(sanitized_msg_dict)
            if "ts" not in sanitized_msg_dict or not sanitized_msg_dict["ts"]:
                entry["ts"] = utc_now_iso()
            entry["level"] = str(sanitized_msg_dict.get("level") or record.levelname)
            entry["logger"] = record.name
            entry["event"] = str(sanitized_msg_dict.get("event") or "app.log")
        else:
            entry["message"] = str(redact_secrets(raw_msg))

        # Merge any custom structured fields attached via `extra={...}`.
        for key, val in record.__dict__.items():
            if key in _STANDARD_LOG_RECORD_ATTRS or key.startswith("_"):
                continue
            sanitized_pair = redact_secrets({key: val})
            if key not in sanitized_pair:
                continue
            entry[key] = _json_safe_value(sanitized_pair[key])

        if record.exc_info is not None:
            exc_text = self.formatException(record.exc_info)
            entry["exception"] = str(redact_secrets(exc_text))

        # Final defensive assertion before serialization to disk.
        assert_no_secrets(entry)
        return json.dumps(entry, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def close_logger_handlers(logger: logging.Logger) -> None:
    """Flush, close, and detach all handlers attached to ``logger``."""
    for handler in list(logger.handlers):
        try:
            handler.flush()
        finally:
            handler.close()
            logger.removeHandler(handler)


def configure_json_file_logger(
    log_file: str | Path,
    *,
    logger_name: str = "stackhand.app",
    level: int = logging.INFO,
) -> logging.Logger:
    """Create/reconfigure a dedicated UTF-8 JSON-lines file logger with secret scrubbing.

    Compatible with ``JournalStore(..., fallback_logger=logger)`` when SQLite is unavailable.
    """
    path = Path(log_file)
    path.parent.mkdir(parents=True, exist_ok=True)

    logger = logging.getLogger(logger_name)
    close_logger_handlers(logger)
    logger.setLevel(level)
    logger.propagate = False

    handler = logging.FileHandler(path, mode="a", encoding="utf-8")
    handler.setLevel(level)
    handler.setFormatter(SecretScrubbingJsonFormatter())
    logger.addHandler(handler)
    return logger


__all__ = [
    "DEFAULT_GPU_HOURLY_RATE_USD",
    "DEFAULT_HOST",
    "DEFAULT_OLLAMA_BASE_URL",
    "DEFAULT_PHOENIX_OTLP_ENDPOINT",
    "DEFAULT_PORT",
    "AppRuntimeConfig",
    "SecretScrubbingJsonFormatter",
    "build_client_config",
    "build_stand_config",
    "close_logger_handlers",
    "configure_json_file_logger",
]
