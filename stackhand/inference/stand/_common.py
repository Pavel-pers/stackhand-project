"""Shared lightweight helpers for Group I stand verification & reconciliation modules.

Keeps Ollama HTTP probing, repo/worktree resolution, topology public-IP extraction, shared
stand constants, and formatting helpers in a single lightweight module with ZERO imports of
``stackhand.app``, ``stackhand.agents``, ``stackhand.handles``, or OpenTelemetry.
"""

from __future__ import annotations

import json
import subprocess
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, TypeGuard

import httpx

from stackhand.inference.profiles import default_repo_root
from stackhand.inference.stand._artifacts import parse_ollama_ps_entry

DEFAULT_STAND_REPORTS_DIR: Path = Path("models/inference/stand_reports")
DEFAULT_O02_T09_JSON_FILENAME: str = "o02_t09_live_ttft_report.json"
EXPECTED_QWEN38_TAG_DIGEST: str = (
    "fc2c2411d9ff75b1c256321f77b6bbfd0a6048cb44fe19b2fba4d959d94d486b"
)


def _is_number(value: Any) -> TypeGuard[int | float]:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def iso_utc(dt: datetime) -> str:
    """Format ``dt`` as canonical microsecond-precision UTC ISO-8601 string."""
    return dt.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def fmt_pct(val: Any, digits: int = 2, *, none_label: str = "n/a") -> str:
    """Format a ``[0, 1]`` ratio as a percentage string, or ``none_label`` when missing."""
    if not _is_number(val):
        return none_label
    return f"{float(val) * 100.0:.{digits}f}%"


def fmt_usd(val: Any, digits: int = 6, *, none_label: str = "n/a") -> str:
    """Format a USD numeric amount with ``digits`` decimal places, or ``none_label`` when missing."""
    if not _is_number(val):
        return none_label
    return f"${float(val):.{digits}f}"


def resolve_main_repo_root(repo_root: Path | None = None) -> Path:
    """Resolve the main repository root when executing from inside a git worktree."""
    resolved = repo_root if repo_root is not None else default_repo_root()
    try:
        proc = subprocess.run(
            ["git", "-C", str(resolved), "rev-parse", "--git-common-dir"],
            check=True,
            capture_output=True,
            text=True,
            timeout=5.0,
        )
        common_raw = proc.stdout.strip()
        if common_raw:
            common_path = Path(common_raw)
            if not common_path.is_absolute():
                common_path = (resolved / common_path).resolve()
            if common_path.name == ".git":
                return common_path.parent
    except (OSError, subprocess.SubprocessError):
        return resolved
    return resolved


def _extract_public_ips_from_topology(path: Path) -> set[str]:
    ips: set[str] = set()
    if not path.is_file():
        return ips
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ips
    if not isinstance(raw, Mapping):
        return ips

    gpu_host = raw.get("gpu_host")
    if isinstance(gpu_host, Mapping):
        pub = gpu_host.get("public_ip")
        if isinstance(pub, str) and pub.strip():
            ips.add(pub.strip())

    vps_hosts = raw.get("vps_hosts")
    if isinstance(vps_hosts, Mapping):
        for entry in vps_hosts.values():
            if isinstance(entry, Mapping):
                pub = entry.get("public_ip")
                if isinstance(pub, str) and pub.strip():
                    ips.add(pub.strip())
    return ips


def collect_forbidden_public_ips(repo_root: Path | None = None) -> tuple[str, ...]:
    """Gather all stand public IPs from tracked ``infra/topology.json`` and optional local live overlay."""
    root = repo_root if repo_root is not None else default_repo_root()
    ips: set[str] = set()
    ips.update(_extract_public_ips_from_topology(root / "infra" / "topology.json"))

    main_root = resolve_main_repo_root(root)
    for base in (root, main_root):
        ips.update(_extract_public_ips_from_topology(base / "infra" / "keys" / "topology-live.json"))
    return tuple(sorted(ips))


@dataclass(frozen=True)
class OllamaPsSnapshot:
    """Result of querying Ollama ``/api/ps`` for one target model tag."""

    loaded: bool
    loaded_models: tuple[Any, ...]
    entry: dict[str, Any] | None


@dataclass(frozen=True)
class OllamaProbeSnapshot:
    """Result of probing Ollama ``/api/version``, ``/api/tags``, and optionally ``/api/ps``."""

    ollama_version: str
    tag_entry: dict[str, Any] | None
    runtime_tag_digest: str | None
    ps: OllamaPsSnapshot | None = None


async def fetch_ollama_ps_for_tag(
    client: httpx.AsyncClient,
    model_tag: str,
) -> OllamaPsSnapshot:
    """Query Ollama ``/api/ps`` and extract the parsed entry matching ``model_tag`` (if loaded)."""
    resp = await client.get("/api/ps")
    resp.raise_for_status()
    data = resp.json()
    models = data.get("models") if isinstance(data, Mapping) else None
    loaded_models: list[Any] = []
    matched_entry: dict[str, Any] | None = None
    if isinstance(models, list):
        for item in models:
            if not isinstance(item, Mapping):
                continue
            loaded_models.append(item.get("name"))
            if matched_entry is None:
                parsed = parse_ollama_ps_entry(item, expected_tag=model_tag)
                if parsed.get("matches_tag"):
                    matched_entry = parsed
    return OllamaPsSnapshot(
        loaded=matched_entry is not None,
        loaded_models=tuple(loaded_models),
        entry=matched_entry,
    )


async def fetch_ollama_version_tags_ps(
    client: httpx.AsyncClient,
    model_tag: str,
    *,
    include_ps: bool = True,
) -> OllamaProbeSnapshot:
    """Query Ollama ``/api/version``, ``/api/tags``, and optionally ``/api/ps`` for ``model_tag``."""
    ver_resp = await client.get("/api/version")
    ver_resp.raise_for_status()
    ver_data = ver_resp.json()
    ollama_version = (
        str(ver_data.get("version") or "").strip() if isinstance(ver_data, Mapping) else ""
    )

    tags_resp = await client.get("/api/tags")
    tags_resp.raise_for_status()
    tags_data = tags_resp.json()
    models_raw = tags_data.get("models", []) if isinstance(tags_data, Mapping) else []
    tag_entry: dict[str, Any] | None = None
    if isinstance(models_raw, list):
        for item in models_raw:
            if isinstance(item, Mapping) and (
                item.get("name") == model_tag or item.get("model") == model_tag
            ):
                tag_entry = dict(item)
                break

    raw_digest = tag_entry.get("digest") if tag_entry is not None else None
    runtime_tag_digest = (
        raw_digest.strip() if isinstance(raw_digest, str) and raw_digest.strip() else None
    )

    ps_snapshot = await fetch_ollama_ps_for_tag(client, model_tag) if include_ps else None
    return OllamaProbeSnapshot(
        ollama_version=ollama_version,
        tag_entry=tag_entry,
        runtime_tag_digest=runtime_tag_digest,
        ps=ps_snapshot,
    )


__all__ = [
    "DEFAULT_O02_T09_JSON_FILENAME",
    "DEFAULT_STAND_REPORTS_DIR",
    "EXPECTED_QWEN38_TAG_DIGEST",
    "OllamaProbeSnapshot",
    "OllamaPsSnapshot",
    "collect_forbidden_public_ips",
    "fetch_ollama_ps_for_tag",
    "fetch_ollama_version_tags_ps",
    "fmt_pct",
    "fmt_usd",
    "iso_utc",
    "resolve_main_repo_root",
]
