"""Shared infrastructure guardrails and forbidden-target enforcement for Stackhand Sandbox.

Single source of truth for:
- ``ALLOWED_LIVE_VPS_HOSTS`` (the 5 mutable stand VPSes, in canonical order)
- ``FORBIDDEN_MUTABLE_HOSTS`` (``clean-probe`` and ``bastion-svc``)
- ``PROTECTED_SSH_ACCOUNTS`` (``root``, ``eval-seed``, ``evalbot``)
- ``DEFAULT_BASTION_IPS`` (static RFC1918 bastion-svc VPC/stand IPs)
- ``collect_forbidden_ips(...)`` and ``assert_allowed_live_target(...)`` with
  canonical IPv4/IPv6 normalization via ``stackhand.app.servers.normalize_ip``.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from pathlib import Path

from stackhand.app.servers import ServerValidationError, normalize_ip
from stackhand.eval.stand_provision import (
    DEFAULT_TOPOLOGY_PATH,
    FORBIDDEN_STAND_HOSTS,
    FORBIDDEN_STAND_IPS,
    ForbiddenStandHostError,
    StandTopology,
    assert_not_clean_probe,
)

ALLOWED_LIVE_VPS_HOSTS: tuple[str, ...] = ("web-01", "srv-1c", "acc-01", "gw-01", "cafe-05")
FORBIDDEN_MUTABLE_HOSTS: frozenset[str] = frozenset({"clean-probe", "bastion-svc"})
PROTECTED_SSH_ACCOUNTS: tuple[str, ...] = ("root", "eval-seed", "evalbot")

# Static RFC1918 bastion-svc VPC/stand IPs (extended dynamically with public_ip from infra/topology.json).
DEFAULT_BASTION_IPS: frozenset[str] = frozenset({"10.124.0.7", "10.0.1.40"})


class SandboxError(Exception):
    """Base exception for Stackhand Sandbox Control Plane."""


class ForbiddenHostError(SandboxError, PermissionError):
    """Raised when a forbidden host (clean-probe, bastion-svc, or unlisted live VPS) is targeted."""

    def __init__(self, message: str, *, host: str | None = None, ip: str | None = None) -> None:
        self.host = host
        self.ip = ip
        super().__init__(message)


def _expand_ip_variants(raw_ip: str | None) -> list[str]:
    """Return ``[stripped]`` plus its canonical ``normalize_ip`` form when valid and distinct."""
    if not isinstance(raw_ip, str):
        return []
    cleaned = raw_ip.strip()
    if not cleaned:
        return []
    variants = [cleaned]
    try:
        canonical = normalize_ip(cleaned)
        if canonical != cleaned:
            variants.append(canonical)
    except ServerValidationError:
        pass
    return variants


def collect_forbidden_ips(
    *,
    topology: StandTopology | None = None,
    topology_path: Path | str | None = None,
) -> tuple[frozenset[str], frozenset[str]]:
    """Return ``(clean_probe_ips, bastion_ips)`` combining static guardrails and topology.json."""
    clean_probe_ips: set[str] = set()
    for raw_ip in FORBIDDEN_STAND_IPS:
        clean_probe_ips.update(_expand_ip_variants(raw_ip))

    bastion_ips: set[str] = set()
    for raw_ip in DEFAULT_BASTION_IPS:
        bastion_ips.update(_expand_ip_variants(raw_ip))

    if topology is not None and "bastion-svc" in topology.hosts:
        bastion = topology.get_host("bastion-svc")
        for raw_ip in (bastion.public_ip, bastion.vpc_ip, bastion.stand_ip):
            bastion_ips.update(_expand_ip_variants(raw_ip))

    raw_path = (
        Path(topology_path)
        if topology_path is not None
        else (topology.source_path if topology is not None else DEFAULT_TOPOLOGY_PATH)
    )
    if raw_path.is_file():
        try:
            raw = json.loads(raw_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raw = None
        if isinstance(raw, dict) and isinstance(raw.get("vps_hosts"), dict):
            vps_hosts = raw["vps_hosts"]
            for key, target_set in (("clean-probe", clean_probe_ips), ("bastion-svc", bastion_ips)):
                entry = vps_hosts.get(key)
                if isinstance(entry, dict):
                    for ip_field in ("public_ip", "vpc_ip", "stand_ip"):
                        val = entry.get(ip_field)
                        if isinstance(val, str):
                            target_set.update(_expand_ip_variants(val))

    return frozenset(clean_probe_ips), frozenset(bastion_ips)


def assert_allowed_live_target(
    host_name: str,
    *ips: str | None,
    topology: StandTopology | None = None,
    topology_path: Path | str | None = None,
    extra_names: Sequence[str] = (),
    require_live_allowlist: bool = True,
    forbidden_ips: tuple[frozenset[str], frozenset[str]] | None = None,
) -> None:
    """Enforce hard infrastructure guardrails BEFORE validating or opening any SSH connection.

    Strictly forbids ``clean-probe`` and ``bastion-svc`` (by name or canonicalized IPv4/IPv6),
    and—when ``require_live_allowlist=True``—rejects any host outside ``ALLOWED_LIVE_VPS_HOSTS``
    (``web-01``, ``srv-1c``, ``acc-01``, ``gw-01``, ``cafe-05``).
    """
    candidate_names: list[str] = []
    for raw_name in (host_name, *extra_names):
        if isinstance(raw_name, str):
            norm_name = raw_name.strip().lower()
            if norm_name and norm_name not in candidate_names:
                candidate_names.append(norm_name)

    candidate_ips: list[str] = []
    seen_ips: set[str] = set()
    for raw_ip in ips:
        for variant in _expand_ip_variants(raw_ip):
            if variant not in seen_ips:
                seen_ips.add(variant)
                candidate_ips.append(variant)

    first_ip = candidate_ips[0] if candidate_ips else None
    clean_probe_ips, bastion_ips = (
        forbidden_ips
        if forbidden_ips is not None
        else collect_forbidden_ips(topology=topology, topology_path=topology_path)
    )

    # 1. clean-probe guardrail via Group E assert_not_clean_probe + topology clean-probe IPs
    names_to_probe = candidate_names or [host_name.strip().lower()]
    for name in names_to_probe:
        try:
            assert_not_clean_probe(name, *candidate_ips)
        except ForbiddenStandHostError as exc:
            raise ForbiddenHostError(
                f"Хост {host_name!r} (clean-probe) строго запрещён для операций песочницы "
                "(эталонная ВМ зарезервирована за группой H).",
                host=host_name,
                ip=first_ip,
            ) from exc
        if name in FORBIDDEN_STAND_HOSTS:
            raise ForbiddenHostError(
                "Хост clean-probe строго запрещён для операций песочницы.",
                host=host_name,
                ip=first_ip,
            )

    for ip_val in candidate_ips:
        if ip_val in clean_probe_ips:
            raise ForbiddenHostError(
                f"Адрес {ip_val} принадлежит эталонной ВМ clean-probe и строго запрещён в песочнице.",
                host=host_name,
                ip=ip_val,
            )

    # 2. bastion-svc guardrail (WireGuard hub / NFS / bad-ssh utility VM is never a mutable target)
    if "bastion-svc" in candidate_names:
        raise ForbiddenHostError(
            "Хост bastion-svc (WireGuard-хаб и NFS-узел стенда) запрещён как мутируемая цель песочницы.",
            host=host_name,
            ip=first_ip,
        )

    for ip_val in candidate_ips:
        if ip_val in bastion_ips:
            raise ForbiddenHostError(
                f"Адрес {ip_val} принадлежит служебному узлу bastion-svc и запрещён как цель песочницы.",
                host=host_name,
                ip=ip_val,
            )

    # 3. Explicit 5-host live VPS allowlist
    if require_live_allowlist and host_name not in ALLOWED_LIVE_VPS_HOSTS:
        allowed_str = ", ".join(sorted(ALLOWED_LIVE_VPS_HOSTS))
        raise ForbiddenHostError(
            f"Целевой хост {host_name!r} не входит в разрешённый список живых VPS ({allowed_str}).",
            host=host_name,
            ip=first_ip,
        )


__all__ = [
    "ALLOWED_LIVE_VPS_HOSTS",
    "DEFAULT_BASTION_IPS",
    "FORBIDDEN_MUTABLE_HOSTS",
    "PROTECTED_SSH_ACCOUNTS",
    "ForbiddenHostError",
    "SandboxError",
    "assert_allowed_live_target",
    "collect_forbidden_ips",
]
