"""Shared leaf helpers and protocols for ``baseline_cycle`` and ``baseline_executors`` (EV-04).

Breaks the ``baseline_cycle <-> baseline_executors`` circular import by owning the shared
public-IP scrubbing/caching helpers, concurrency predicate, GPU sampler protocol/factories,
and execution-item types imported by both modules.
"""

from __future__ import annotations

import json
import stat
from collections.abc import Awaitable, Callable, Iterable, Mapping
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Literal, Protocol, runtime_checkable

from stackhand.app.journal import assert_no_secrets
from stackhand.eval.holdout import is_holdout_test_id
from stackhand.eval.sandbox import StandName
from stackhand.inference import RunBuildIdentity, TurnRunner

DEFAULT_TOPOLOGY_JSON_PATH = Path("infra/topology.json")

ExecutionStage = Literal["add_server_e2e", "working_e2e", "node_isolate", "chains"]


@dataclass(frozen=True)
class BaselineExecutionItem:
    """Single scheduled ``(test_id, variant, repeat)`` unit in an E17 baseline cycle."""

    stage: ExecutionStage
    order_index: int
    test_id: str
    test_hash: str
    variant: str
    repeat: int
    seed: int
    kind: Literal["e2e", "node-isolate", "chain"]
    stand: StandName | None
    role: str | None
    metrics: tuple[str, ...]
    diagnostic_metrics: tuple[str, ...]

    @property
    def unit_key(self) -> tuple[str, str, int]:
        return (self.test_id, self.variant, self.repeat)

    def to_dict(self) -> dict[str, Any]:
        return {
            **asdict(self),
            "metrics": list(self.metrics),
            "diagnostic_metrics": list(self.diagnostic_metrics),
        }


# Executor callback protocol for running one (test_id, variant, repeat) during --phase infer.
# Returns a dict containing at minimum:
#   session_id, new_events, completeness, metric_observations, pending_judge_tasks,
#   e2e_broken_before_final (bool), chain_report (optional), system_outcome (optional),
#   available_servers (optional list of server dicts for judge-orch-report passport).
ItemExecutorFn = Callable[
    [BaselineExecutionItem, RunBuildIdentity, Mapping[str, str], Mapping[str, str]],
    Awaitable[dict[str, Any]] | dict[str, Any],
]


@runtime_checkable
class GpuSamplerProtocol(Protocol):
    """Structural protocol identical to Group I's ``stackhand.inference.GpuSamplerProtocol``."""

    def measure_interval(self, start_monotonic_ns: int, end_monotonic_ns: int) -> Any: ...


_FORBIDDEN_PUBLIC_IP_MAP_CACHE: dict[tuple[str, int, int], dict[str, str]] = {}


def _evict_forbidden_ip_cache_for_path(resolved_str: str) -> None:
    for stale_key in [k for k in _FORBIDDEN_PUBLIC_IP_MAP_CACHE if k[0] == resolved_str]:
        _FORBIDDEN_PUBLIC_IP_MAP_CACHE.pop(stale_key, None)


def load_forbidden_public_ip_map(
    topology_path: Path | str = DEFAULT_TOPOLOGY_JSON_PATH,
) -> dict[str, str]:
    """Load mapping ``{real_public_ip: safe_stand_overlay_or_label}`` from ``infra/topology.json`` (Seam B)."""
    p = Path(topology_path)
    try:
        resolved = p.resolve()
        resolved_str = str(resolved)
        st = resolved.stat()
    except OSError:
        try:
            _evict_forbidden_ip_cache_for_path(str(p.resolve()))
        except OSError:
            pass
        return {}
    if not stat.S_ISREG(st.st_mode):
        _evict_forbidden_ip_cache_for_path(resolved_str)
        return {}
    cache_key = (resolved_str, st.st_mtime_ns, st.st_size)
    cached = _FORBIDDEN_PUBLIC_IP_MAP_CACHE.get(cache_key)
    if cached is not None:
        return dict(cached)
    try:
        doc = json.loads(resolved.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        _evict_forbidden_ip_cache_for_path(resolved_str)
        return {}
    mapping: dict[str, str] = {}
    gpu = doc.get("gpu_host")
    if isinstance(gpu, Mapping) and isinstance(gpu.get("public_ip"), str) and gpu["public_ip"].strip():
        mapping[gpu["public_ip"].strip()] = str(gpu.get("name") or "gpu-l40")
    vps = doc.get("vps_hosts")
    if isinstance(vps, Mapping):
        for name, entry in vps.items():
            if not isinstance(entry, Mapping):
                continue
            pub = entry.get("public_ip")
            if isinstance(pub, str) and pub.strip():
                mapping[pub.strip()] = str(entry.get("stand_ip") or name)
    _evict_forbidden_ip_cache_for_path(resolved_str)
    _FORBIDDEN_PUBLIC_IP_MAP_CACHE[cache_key] = mapping
    return dict(mapping)


def scrub_public_ips(obj: Any, ip_map: Mapping[str, str]) -> Any:
    """Replace any accidental real DigitalOcean/GPU public IP occurrences with stand overlay IPs."""
    if not ip_map:
        return obj
    if isinstance(obj, str):
        out = obj
        for pub, repl in ip_map.items():
            if pub in out:
                out = out.replace(pub, repl)
        return out
    if isinstance(obj, list):
        return [scrub_public_ips(x, ip_map) for x in obj]
    if isinstance(obj, tuple):
        return [scrub_public_ips(x, ip_map) for x in obj]
    if isinstance(obj, Mapping):
        return {str(k): scrub_public_ips(v, ip_map) for k, v in obj.items()}
    return obj


def assert_no_public_ips_or_secrets(
    payload: Any,
    *,
    forbidden_public_ips: Iterable[str] | None = None,
    topology_path: Path | str = DEFAULT_TOPOLOGY_JSON_PATH,
    path: str = "$",
) -> None:
    """Enforce Seam B: ZERO secrets AND ZERO real DigitalOcean/GPU public IPs in persisted E17 artifacts."""
    assert_no_secrets(payload, path=path)
    forbidden = (
        tuple(str(ip).strip() for ip in forbidden_public_ips if str(ip).strip())
        if forbidden_public_ips is not None
        else tuple(load_forbidden_public_ip_map(topology_path).keys())
    )
    if not forbidden:
        return
    serialized = payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False)
    for pub_ip in forbidden:
        if pub_ip in serialized:
            raise ValueError(
                f"Forbidden real public IP {pub_ip!r} leaked into persisted E17 artifact ({path})!"
            )


_MUTATING_ADD_E2E_IDS: frozenset[str] = frozenset(
    {
        "init/e2e/1c-site/02-confirm-record-probes",
        "init/e2e/1c-site/05-confirm-probes",
        "init/e2e/n-server-cafe/03-confirm-record-probes",
        "init/e2e/n-server-cafe/06-no-question-confirm-probe",
        "init/e2e/rewrite-short-desc/03-confirm-after-remarks-probe",
    }
)


def is_readonly_concurrent_item(item: Any) -> bool:
    """Return True ONLY for read-only SSH items safe to overlap while L40 GPU is serialized by ``gpu_slot``."""
    stage = str(getattr(item, "stage", "") or "")
    tid = str(getattr(item, "test_id", "") or "")
    if is_holdout_test_id(tid):
        return False
    if stage == "working_e2e":
        return tid != "main/e2e/access-lost/02-log-access-lost"
    if stage == "add_server_e2e":
        return tid not in _MUTATING_ADD_E2E_IDS
    return False


def discover_hardware_gpu_sampler() -> tuple[type[Any] | None, str | None]:
    """Return Group I's ``HardwareGpuSampler`` & ``GPU_MEASUREMENT_SOURCE``."""
    import stackhand.inference as inf_pkg

    return inf_pkg.HardwareGpuSampler, inf_pkg.GPU_MEASUREMENT_SOURCE


def create_turn_runner_with_optional_gpu_sampler(
    attempt_client: Any,
    context_gate: Any,
    *,
    gpu_sampler: GpuSamplerProtocol | None = None,
    gpu_rate_usd_per_hour: float | None = None,
    gpu_rate_source: str | None = None,
    **kwargs: Any,
) -> TurnRunner:
    """Instantiate ``TurnRunner`` forwarding ``gpu_sampler`` & GPU rate provenance directly."""
    return TurnRunner(
        attempt_client,
        context_gate,
        gpu_sampler=gpu_sampler,
        gpu_rate_usd_per_hour=gpu_rate_usd_per_hour,
        gpu_rate_source=gpu_rate_source,
        **kwargs,
    )


__all__ = [
    "DEFAULT_TOPOLOGY_JSON_PATH",
    "_FORBIDDEN_PUBLIC_IP_MAP_CACHE",
    "_MUTATING_ADD_E2E_IDS",
    "BaselineExecutionItem",
    "ExecutionStage",
    "GpuSamplerProtocol",
    "ItemExecutorFn",
    "_evict_forbidden_ip_cache_for_path",
    "assert_no_public_ips_or_secrets",
    "create_turn_runner_with_optional_gpu_sampler",
    "discover_hardware_gpu_sampler",
    "is_readonly_concurrent_item",
    "load_forbidden_public_ip_map",
    "scrub_public_ips",
]
