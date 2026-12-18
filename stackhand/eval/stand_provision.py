"""Stand M/I/K/K-20 topology, WireGuard overlay, idempotent provisioning, baselines & verification (E08).

Implements ``docs/plans/E/E-F04.md`` (E08 / F04-T01) and ``docs/canon/design/sandbox.md``:
- Loads the 6 dedicated Ubuntu 22.04/24.04 stand VPSes (``bastion-svc``, ``web-01``, ``srv-1c``,
  ``acc-01``, ``gw-01``, ``cafe-05``) from ``infra/topology.json`` (or a custom live topology path).
- **CRITICAL GUARDRAIL:** Strictly forbids touching ``clean-probe`` by name or by ANY static or
  topology-defined ``public_ip`` / ``vpc_ip`` / ``stand_ip`` (reserved for Group H ``H05``/``H07`` trials).
- Generates Curve25519 WireGuard overlay keys/configs (``wg-stand``) bridging ``10.0.1.x`` and
  ``10.30.5.10`` over the topology's VPC ``/20`` subnet without leaking private keys into rendered artifacts.
- Renders auditable, idempotent Stand ``I`` ("before-add") provisioning scripts per host role with
  separate ``evalbot`` and ``eval-seed`` accounts, exact-argv ``visudo -cf`` sudoers, and
  ``telegraf`` strictly absent.
- Captures sanitized Stand ``I`` baselines (``before.json`` + ``manifest.json``) via ``probe_host``
  and verifies live SSH, WireGuard, role services, NFS, and ``bad-ssh`` failure endpoints.
"""

from __future__ import annotations

import asyncio
import base64
import copy
import hashlib
import ipaddress
import json
import os
import shlex
from collections.abc import Awaitable, Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

import asyncssh
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, NoEncryption, PrivateFormat, PublicFormat

from stackhand.eval.probe_host import (
    DEFAULT_PROBE_SCOPE,
    RESTORE_MECHANISM_RD002,
    build_probe_manifest,
    capture_remote_inventory,
    compute_scope_manifest_hash,
    write_sanitized_json,
)
from stackhand.eval.probe_provisioning import (
    assert_no_secrets,
    load_h05_probe_argv,
    render_h05_probe_stub,
    render_sudoers_file,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_TOPOLOGY_PATH = REPO_ROOT / "infra" / "topology.json"

# Canonical git-ignored key locations for the 6 stand VPSes (RD-002; never committed to git).
_STAND_KEYS_DIR_ENV = os.environ.get("STACKHAND_STAND_KEYS_DIR", "").strip()
DEFAULT_STAND_KEYS_DIR = (
    Path(_STAND_KEYS_DIR_ENV).expanduser()
    if _STAND_KEYS_DIR_ENV
    else REPO_ROOT / "infra" / "keys"
)
DEFAULT_EVALBOT_KEY_PATH = DEFAULT_STAND_KEYS_DIR / "evalbot_ed25519"
DEFAULT_EVAL_SEED_KEY_PATH = DEFAULT_STAND_KEYS_DIR / "eval_seed_ed25519"
DEFAULT_KNOWN_HOSTS_PATH = DEFAULT_STAND_KEYS_DIR / "stand_known_hosts"

# Strict stand host allowlist & clean-probe exclusion guardrail.
STAND_HOST_NAMES: tuple[str, ...] = (
    "bastion-svc",
    "web-01",
    "srv-1c",
    "acc-01",
    "gw-01",
    "cafe-05",
)
STAND_M_CORE_HOSTS: tuple[str, ...] = ("web-01", "srv-1c", "acc-01", "gw-01")
SUPPORTED_UBUNTU_VERSIONS: tuple[str, ...] = ("22.04", "24.04")
FORBIDDEN_STAND_HOSTS: frozenset[str] = frozenset({"clean-probe"})
FORBIDDEN_STAND_IPS: frozenset[str] = frozenset({"164.92.107.75", "10.124.0.8", "10.0.1.50"})

# Stand network & bad-ssh constants aligned with tests/init/README.md & bad-ssh fixtures.
STAND_WG_INTERFACE = "wg-stand"
STAND_WG_PORT = 51820
STAND_GPU_WG_IP = "10.0.1.250"
BAD_SSH_CLOSED_STAND_IP = "10.0.1.20"
BAD_SSH_KEY_STAND_IP = "10.0.1.21"
BAD_SSH_CLOSED_PUBLIC_PORT = 2222
BAD_SSH_KEY_PUBLIC_PORT = 2223
NFS_EXPORT_ROOT = "/srv/nas"
NFS_EXPORT_PG_DIR = "/srv/nas/pg"
SRV_1C_NFS_MOUNT = "/mnt/nas"
SRV_1C_NAS_PG_DIR = "/mnt/nas/pg"
SRV_1C_LOCAL_BACKUP_DIR = "/backup/pg"

StandHostRole = Literal["bastion-svc", "web-01", "srv-1c", "acc-01", "gw-01", "cafe-05"]

HOST_TAGS_BY_NAME: dict[str, tuple[str, ...]] = {
    "web-01": ("host", "web/nginx", "unsupported:db", "unsupported:provider-hv"),
    "srv-1c": ("host", "web/apache", "unsupported:1c", "unsupported:db"),
    "acc-01": ("host", "docker"),
    "gw-01": ("host",),
    "cafe-05": ("host", "unsupported:db", "docker"),
    "bastion-svc": ("utility",),
}


class ForbiddenStandHostError(PermissionError):
    """Raised whenever stand provisioning/verification attempts to touch ``clean-probe``."""


class StandTopologyError(ValueError):
    """Raised when ``infra/topology.json`` is missing required stand host definitions."""


def derive_vpc_cidr(vpc_ip: str, *, prefixlen: int = 20) -> str:
    """Derive the canonical VPC network CIDR (default ``/20``) containing ``vpc_ip``."""
    return str(ipaddress.ip_network(f"{vpc_ip.strip()}/{prefixlen}", strict=False))


def extract_clean_probe_ips(raw_topology: Mapping[str, Any]) -> frozenset[str]:
    """Extract static ``FORBIDDEN_STAND_IPS`` plus any ``clean-probe`` IPs from a raw topology dict."""
    ips: set[str] = set(FORBIDDEN_STAND_IPS)
    vps_hosts = raw_topology.get("vps_hosts")
    if isinstance(vps_hosts, Mapping):
        for host_key, entry in vps_hosts.items():
            if str(host_key).strip().lower() not in FORBIDDEN_STAND_HOSTS:
                continue
            if isinstance(entry, Mapping):
                for ip_field in ("public_ip", "vpc_ip", "stand_ip"):
                    val = entry.get(ip_field)
                    if isinstance(val, str) and val.strip():
                        ips.add(val.strip())
    return frozenset(ips)


def assert_not_clean_probe(
    host_name: str | None = None,
    *ips: str | None,
    extra_forbidden_ips: Iterable[str] | None = None,
    topology: StandTopology | None = None,
) -> None:
    """Enforce hard guardrail forbidding any operation against ``clean-probe`` (static + topology IPs)."""
    forbidden_ips: set[str] = set(FORBIDDEN_STAND_IPS)
    if topology is not None:
        forbidden_ips.update(topology.forbidden_clean_probe_ips)
    if extra_forbidden_ips is not None:
        for raw_forbidden in extra_forbidden_ips:
            cleaned_forbidden = str(raw_forbidden).strip()
            if cleaned_forbidden:
                forbidden_ips.add(cleaned_forbidden)

    if host_name is not None:
        cleaned_name = host_name.strip()
        normalized = cleaned_name.lower()
        if normalized in FORBIDDEN_STAND_HOSTS or cleaned_name in forbidden_ips or normalized in forbidden_ips:
            raise ForbiddenStandHostError(
                f"Target {host_name!r} is strictly forbidden for Group E stand operations: "
                "clean-probe is reserved for Group H H05/H07 probes."
            )
    for raw_ip in ips:
        if raw_ip is None:
            continue
        cleaned = raw_ip.strip()
        if cleaned in forbidden_ips or cleaned.lower() in FORBIDDEN_STAND_HOSTS:
            raise ForbiddenStandHostError(
                f"Address {cleaned!r} belongs to clean-probe and is strictly forbidden "
                "for Group E 6-VPS stand provisioning/verification."
            )


@dataclass(frozen=True)
class StandHostSpec:
    """One of the 6 Ubuntu 22.04/24.04 stand VPSes from a stand topology JSON file."""

    name: StandHostRole
    public_ip: str
    vpc_ip: str
    stand_ip: str
    admin_user: str
    role: str
    tags: tuple[str, ...] = field(default_factory=tuple)

    def __post_init__(self) -> None:
        assert_not_clean_probe(self.name, self.public_ip, self.vpc_ip, self.stand_ip)
        if self.name not in STAND_HOST_NAMES:
            raise StandTopologyError(f"Unsupported stand host {self.name!r}; expected one of {STAND_HOST_NAMES}")


@dataclass(frozen=True)
class GpuClientSpec:
    """GPU controller host (``gpu-l40``) connecting to the stand via ``bastion-svc``."""

    name: str
    public_ip: str
    ssh_user: str
    stand_ip: str = STAND_GPU_WG_IP


@dataclass(frozen=True)
class StandTopology:
    """Validated 6-VPS stand topology strictly excluding ``clean-probe``."""

    hosts: dict[str, StandHostSpec]
    gpu_client: GpuClientSpec
    source_path: Path
    excluded_hosts: tuple[str, ...] = ("clean-probe",)
    forbidden_clean_probe_ips: frozenset[str] = FORBIDDEN_STAND_IPS

    def __post_init__(self) -> None:
        combined_forbidden = FORBIDDEN_STAND_IPS | frozenset(self.forbidden_clean_probe_ips)
        object.__setattr__(self, "forbidden_clean_probe_ips", combined_forbidden)
        for host in self.hosts.values():
            assert_not_clean_probe(
                host.name,
                host.public_ip,
                host.vpc_ip,
                host.stand_ip,
                extra_forbidden_ips=combined_forbidden,
            )

    def get_host(self, name: str) -> StandHostSpec:
        assert_not_clean_probe(name, extra_forbidden_ips=self.forbidden_clean_probe_ips)
        if name not in self.hosts:
            raise StandTopologyError(
                f"Unknown stand host {name!r}; available 6 stand hosts: {list(self.hosts)}"
            )
        host = self.hosts[name]
        assert_not_clean_probe(
            host.name,
            host.public_ip,
            host.vpc_ip,
            host.stand_ip,
            extra_forbidden_ips=self.forbidden_clean_probe_ips,
        )
        return host

    def ordered_hosts(self) -> tuple[StandHostSpec, ...]:
        return tuple(self.hosts[name] for name in STAND_HOST_NAMES)

    def core_stand_m_hosts(self) -> tuple[StandHostSpec, ...]:
        return tuple(self.hosts[name] for name in STAND_M_CORE_HOSTS)

    def to_sanitized_dict(self) -> dict[str, Any]:
        doc: dict[str, Any] = {
            "source_path": str(self.source_path),
            "excluded_hosts": list(self.excluded_hosts),
            "forbidden_ips": sorted(FORBIDDEN_STAND_IPS | self.forbidden_clean_probe_ips),
            "gpu_client": {
                "name": self.gpu_client.name,
                "public_ip": self.gpu_client.public_ip,
                "ssh_user": self.gpu_client.ssh_user,
                "stand_ip": self.gpu_client.stand_ip,
            },
            "stand_hosts": {
                h.name: {
                    "public_ip": h.public_ip,
                    "vpc_ip": h.vpc_ip,
                    "stand_ip": h.stand_ip,
                    "admin_user": h.admin_user,
                    "role": h.role,
                    "tags": list(h.tags),
                }
                for h in self.ordered_hosts()
            },
            "bad_ssh_endpoints": {
                "closed_tcp_22_stand_ip": BAD_SSH_CLOSED_STAND_IP,
                "bad_key_ssh_stand_ip": BAD_SSH_KEY_STAND_IP,
                "bastion_closed_public_port": BAD_SSH_CLOSED_PUBLIC_PORT,
                "bastion_bad_key_public_port": BAD_SSH_KEY_PUBLIC_PORT,
            },
        }
        assert_no_secrets(doc, context="stand_topology")
        return doc


def load_stand_topology(
    path: Path | str | None = None,
    *,
    requested_hosts: Sequence[str] | None = None,
) -> StandTopology:
    """Load the 6 stand VPSes from a topology JSON file and strictly reject ``clean-probe``."""
    if requested_hosts is not None:
        for req in requested_hosts:
            assert_not_clean_probe(req)

    topo_path = Path(path) if path is not None else DEFAULT_TOPOLOGY_PATH
    raw = json.loads(topo_path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise StandTopologyError(f"Topology file {topo_path} must be a JSON object")

    vps_hosts = raw.get("vps_hosts")
    if not isinstance(vps_hosts, dict):
        raise StandTopologyError(f"Topology file {topo_path} missing 'vps_hosts' mapping")

    forbidden_ips = extract_clean_probe_ips(raw)
    if requested_hosts is not None:
        for req in requested_hosts:
            assert_not_clean_probe(req, extra_forbidden_ips=forbidden_ips)

    hosts: dict[str, StandHostSpec] = {}
    for name in STAND_HOST_NAMES:
        entry = vps_hosts.get(name)
        if not isinstance(entry, dict):
            raise StandTopologyError(f"Topology file {topo_path} missing required stand host {name!r}")
        pub_ip = str(entry["public_ip"])
        vpc_ip = str(entry["vpc_ip"])
        stand_ip = str(entry["stand_ip"])
        assert_not_clean_probe(name, pub_ip, vpc_ip, stand_ip, extra_forbidden_ips=forbidden_ips)
        spec = StandHostSpec(
            name=name,  # type: ignore[arg-type]
            public_ip=pub_ip,
            vpc_ip=vpc_ip,
            stand_ip=stand_ip,
            admin_user=str(entry.get("admin_user", "root")),
            role=str(entry.get("role", "")),
            tags=HOST_TAGS_BY_NAME.get(name, ("host",)),
        )
        hosts[name] = spec

    gpu_raw = raw.get("gpu_host") or {}
    gpu_client = GpuClientSpec(
        name=str(gpu_raw.get("name", "gpu-l40")),
        public_ip=str(gpu_raw.get("public_ip", "62.169.158.50")),
        ssh_user=str(gpu_raw.get("ssh_user", "ubuntu")),
        stand_ip=STAND_GPU_WG_IP,
    )
    assert_not_clean_probe(
        gpu_client.name,
        gpu_client.public_ip,
        gpu_client.stand_ip,
        extra_forbidden_ips=forbidden_ips,
    )
    return StandTopology(
        hosts=hosts,
        gpu_client=gpu_client,
        source_path=topo_path,
        forbidden_clean_probe_ips=forbidden_ips,
    )


# ---------------------------------------------------------------------------
# WireGuard Key & Overlay Config Generator (Curve25519 / X25519)
# ---------------------------------------------------------------------------


def generate_wireguard_keypair() -> tuple[str, str]:
    """Generate a standard WireGuard Curve25519 ``(private_key_b64, public_key_b64)`` pair."""
    priv = X25519PrivateKey.generate()
    priv_bytes = priv.private_bytes(Encoding.Raw, PrivateFormat.Raw, NoEncryption())
    pub_bytes = priv.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
    return (
        base64.b64encode(priv_bytes).decode("ascii"),
        base64.b64encode(pub_bytes).decode("ascii"),
    )


@dataclass(frozen=True)
class WireGuardPeerSpec:
    """WireGuard overlay peer specification (private key never emitted unless explicitly requested)."""

    name: str
    stand_ip: str
    address_cidr: str
    allowed_ips_on_hub: tuple[str, ...]
    public_key: str
    _private_key: str = field(repr=False)
    is_hub: bool = False
    endpoint_for_spokes: str | None = None
    endpoint_for_gpu: str | None = None

    def get_private_key(self) -> str:
        return self._private_key


@dataclass(frozen=True)
class WireGuardOverlayConfig:
    """Complete ``wg-stand`` hub-and-spoke overlay across the 6 VPSes + ``gpu-l40``."""

    interface: str
    listen_port: int
    hub: WireGuardPeerSpec
    peers: dict[str, WireGuardPeerSpec]
    forbidden_clean_probe_ips: frozenset[str] = FORBIDDEN_STAND_IPS

    def public_summary(self) -> dict[str, Any]:
        """Return secret-free public key and routing summary for manifests and plans."""
        summary = {
            "interface": self.interface,
            "listen_port": self.listen_port,
            "hub": self.hub.name,
            "hub_vpc_endpoint": self.hub.endpoint_for_spokes,
            "hub_public_endpoint": self.hub.endpoint_for_gpu,
            "peers": {
                name: {
                    "stand_ip": p.stand_ip,
                    "address_cidr": p.address_cidr,
                    "allowed_ips_on_hub": list(p.allowed_ips_on_hub),
                    "public_key": p.public_key,
                    "is_hub": p.is_hub,
                }
                for name, p in sorted(self.peers.items())
            },
        }
        assert_no_secrets(summary, context="wireguard_public_summary")
        return summary


def generate_wireguard_overlay(
    topology: StandTopology,
    *,
    interface: str = STAND_WG_INTERFACE,
    listen_port: int = STAND_WG_PORT,
) -> WireGuardOverlayConfig:
    """Generate a hub-and-spoke ``wg-stand`` overlay for the 6 stand VPSes + ``gpu-l40``."""
    bastion = topology.get_host("bastion-svc")
    hub_priv, hub_pub = generate_wireguard_keypair()
    hub = WireGuardPeerSpec(
        name=bastion.name,
        stand_ip=bastion.stand_ip,
        address_cidr=f"{bastion.stand_ip}/24",
        allowed_ips_on_hub=(
            f"{bastion.stand_ip}/32",
            f"{BAD_SSH_CLOSED_STAND_IP}/32",
            f"{BAD_SSH_KEY_STAND_IP}/32",
        ),
        public_key=hub_pub,
        _private_key=hub_priv,
        is_hub=True,
        endpoint_for_spokes=f"{bastion.vpc_ip}:{listen_port}",
        endpoint_for_gpu=f"{bastion.public_ip}:{listen_port}",
    )

    peers: dict[str, WireGuardPeerSpec] = {bastion.name: hub}
    for host in topology.ordered_hosts():
        if host.name == "bastion-svc":
            continue
        priv, pub = generate_wireguard_keypair()
        cidr = f"{host.stand_ip}/32" if host.name == "cafe-05" else f"{host.stand_ip}/24"
        peers[host.name] = WireGuardPeerSpec(
            name=host.name,
            stand_ip=host.stand_ip,
            address_cidr=cidr,
            allowed_ips_on_hub=(f"{host.stand_ip}/32",),
            public_key=pub,
            _private_key=priv,
            is_hub=False,
        )

    gpu_priv, gpu_pub = generate_wireguard_keypair()
    gpu_peer = WireGuardPeerSpec(
        name=topology.gpu_client.name,
        stand_ip=topology.gpu_client.stand_ip,
        address_cidr=f"{topology.gpu_client.stand_ip}/24",
        allowed_ips_on_hub=(f"{topology.gpu_client.stand_ip}/32",),
        public_key=gpu_pub,
        _private_key=gpu_priv,
        is_hub=False,
    )
    peers[gpu_peer.name] = gpu_peer

    return WireGuardOverlayConfig(
        interface=interface,
        listen_port=listen_port,
        hub=hub,
        peers=peers,
        forbidden_clean_probe_ips=topology.forbidden_clean_probe_ips,
    )


def render_wireguard_config(
    peer_name: str,
    overlay: WireGuardOverlayConfig,
    *,
    include_private_key: bool = False,
) -> str:
    """Render ``/etc/wireguard/<interface>.conf`` for a peer.

    By default ``include_private_key=False`` emits ``${WG_PRIVATE_KEY}`` so auditable/logged
    configs NEVER contain private key material.
    """
    assert_not_clean_probe(peer_name, extra_forbidden_ips=overlay.forbidden_clean_probe_ips)
    if peer_name not in overlay.peers:
        raise StandTopologyError(f"Unknown WireGuard peer {peer_name!r}")
    peer = overlay.peers[peer_name]
    priv_value = peer.get_private_key() if include_private_key else "${WG_PRIVATE_KEY}"

    if peer.is_hub:
        lines = [
            f"# Stackhand Stand WireGuard Hub ({peer.name}) — {overlay.interface}",
            "[Interface]",
            f"Address = {peer.address_cidr}, {BAD_SSH_CLOSED_STAND_IP}/32, {BAD_SSH_KEY_STAND_IP}/32",
            f"ListenPort = {overlay.listen_port}",
            f"PrivateKey = {priv_value}",
            "SaveConfig = false",
            "PostUp = sysctl -w net.ipv4.ip_forward=1 >/dev/null",
            "",
        ]
        for other_name in sorted(overlay.peers):
            other = overlay.peers[other_name]
            if other.is_hub:
                continue
            lines.extend(
                [
                    f"# Peer: {other.name} ({other.stand_ip})",
                    "[Peer]",
                    f"PublicKey = {other.public_key}",
                    f"AllowedIPs = {', '.join(other.allowed_ips_on_hub)}",
                    "",
                ]
            )
    else:
        endpoint = (
            overlay.hub.endpoint_for_gpu
            if peer.name not in STAND_HOST_NAMES
            else overlay.hub.endpoint_for_spokes
        )
        lines = [
            f"# Stackhand Stand WireGuard Spoke ({peer.name}) — {overlay.interface}",
            "[Interface]",
            f"Address = {peer.address_cidr}",
            f"PrivateKey = {priv_value}",
            "SaveConfig = false",
            "",
            f"# Hub: {overlay.hub.name} ({overlay.hub.stand_ip})",
            "[Peer]",
            f"PublicKey = {overlay.hub.public_key}",
            f"Endpoint = {endpoint}",
            "AllowedIPs = 10.0.1.0/24, 10.30.5.0/24",
            "PersistentKeepalive = 25",
            "",
        ]

    rendered = "\n".join(lines)
    if not include_private_key:
        assert_no_secrets(rendered, context=f"wireguard_config:{peer_name}")
    return rendered


# ---------------------------------------------------------------------------
# Auditable Idempotent Provisioning Scripts per Stand Host (Stand I Baseline)
# ---------------------------------------------------------------------------


def _validate_ed25519_pubkey(pubkey: str, *, label: str) -> str:
    cleaned = pubkey.strip()
    assert_no_secrets(cleaned, context=label)
    if not cleaned.startswith("ssh-ed25519 "):
        raise ValueError(f"{label} must be an ssh-ed25519 public key line")
    if "\n" in cleaned or "\r" in cleaned:
        raise ValueError(f"{label} must be a single line")
    return cleaned


def _render_common_stand_preamble(
    *,
    host: StandHostSpec,
    evalbot_pubkey: str | None,
    eval_seed_pubkey: str | None,
    extra_evalbot_groups: Sequence[str] = (),
    wg_config_template: str | None = None,
    argv_spec: dict[str, Any] | None = None,
) -> str:
    resolved_spec = argv_spec if argv_spec is not None else load_h05_probe_argv()
    sudoers_content = render_sudoers_file(resolved_spec)
    stub_content = render_h05_probe_stub(resolved_spec)

    if (
        evalbot_pubkey is not None
        and eval_seed_pubkey is not None
        and evalbot_pubkey.strip() == eval_seed_pubkey.strip()
    ):
        raise ValueError("evalbot and eval-seed MUST use distinct SSH keys")

    evalbot_key_expr = (
        shlex.quote(_validate_ed25519_pubkey(evalbot_pubkey, label="evalbot_pubkey"))
        if evalbot_pubkey is not None
        else '"${EVALBOT_PUBKEY:?Set EVALBOT_PUBKEY to evalbot ssh-ed25519 public key}"'
    )
    eval_seed_key_expr = (
        shlex.quote(_validate_ed25519_pubkey(eval_seed_pubkey, label="eval_seed_pubkey"))
        if eval_seed_pubkey is not None
        else '"${EVAL_SEED_PUBKEY:?Set EVAL_SEED_PUBKEY to eval-seed ssh-ed25519 public key}"'
    )

    groups_list = ["adm", "systemd-journal", *extra_evalbot_groups]
    groups_shell = " ".join(shlex.quote(g) for g in dict.fromkeys(groups_list))

    wg_block = ""
    if wg_config_template is not None:
        assert_no_secrets(wg_config_template, context=f"wg_template:{host.name}")
        wg_block = f"""
# Configure WireGuard overlay interface ({STAND_WG_INTERFACE}) using runtime WG_PRIVATE_KEY
if [[ -n "${{WG_PRIVATE_KEY:-}}" ]]; then
  apt-get install -y --no-install-recommends wireguard-tools iproute2
  install -d -m 0700 -o root -g root /etc/wireguard
  cat <<'EOF_WG_TMPL' > /etc/wireguard/{STAND_WG_INTERFACE}.conf.tmpl
{wg_config_template}EOF_WG_TMPL
  python3 -c '
import os, pathlib
tmpl = pathlib.Path("/etc/wireguard/{STAND_WG_INTERFACE}.conf.tmpl").read_text(encoding="utf-8")
key = os.environ["WG_PRIVATE_KEY"].strip()
out = tmpl.replace("${{WG_PRIVATE_KEY}}", key)
dest = pathlib.Path("/etc/wireguard/{STAND_WG_INTERFACE}.conf")
dest.write_text(out, encoding="utf-8")
os.chmod(dest, 0o600)
'
  rm -f /etc/wireguard/{STAND_WG_INTERFACE}.conf.tmpl
  systemctl enable wg-quick@{STAND_WG_INTERFACE} >/dev/null 2>&1 || true
  systemctl restart wg-quick@{STAND_WG_INTERFACE}
fi
"""

    return f"""#!/usr/bin/env bash
# Stackhand E08 Stand Provisioning Script — {host.name} ({host.stand_ip} / VPC {host.vpc_ip})
# Role: {host.role}
# Target baseline: Stand I ("before-add") — Ubuntu 22.04/24.04, telegraf STRICTLY ABSENT,
# distinct evalbot & eval-seed SSH keys, exact-argv visudo-validated sudoers.
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive

if [[ "$(id -u)" -ne 0 ]]; then
  echo "ERROR: Must run as root" >&2
  exit 1
fi

if ! grep -qE '^ID="?ubuntu"?$' /etc/os-release || ! {{ grep -q '^VERSION_ID="22.04"$' /etc/os-release || grep -q '^VERSION_ID="24.04"$' /etc/os-release; }}; then
  echo "ERROR: Expected Ubuntu 22.04 or 24.04 target host" >&2
  cat /etc/os-release >&2
  exit 1
fi

if dpkg-query -W -f='${{Status}}' telegraf 2>/dev/null | grep -q 'install ok installed'; then
  echo "ERROR: telegraf is already installed on {host.name}; Stand I baseline requires telegraf absent" >&2
  exit 1
fi

EVALBOT_KEY={evalbot_key_expr}
EVAL_SEED_KEY={eval_seed_key_expr}

if [[ "$EVALBOT_KEY" == "$EVAL_SEED_KEY" ]]; then
  echo "ERROR: evalbot and eval-seed MUST use distinct SSH keys" >&2
  exit 1
fi

case "$EVALBOT_KEY" in
  ssh-ed25519\\ *) ;;
  *) echo "ERROR: EVALBOT_PUBKEY must be ssh-ed25519" >&2; exit 1 ;;
esac
case "$EVAL_SEED_KEY" in
  ssh-ed25519\\ *) ;;
  *) echo "ERROR: EVAL_SEED_PUBKEY must be ssh-ed25519" >&2; exit 1 ;;
esac

hostnamectl set-hostname {shlex.quote(host.name)} || true
if ! grep -qE '\\b{host.name}\\b' /etc/hosts; then
  printf '127.0.1.1 %s\\n' {shlex.quote(host.name)} >> /etc/hosts
fi

ensure_account() {{
  local acct="$1"
  local pubkey="$2"
  if ! id "$acct" >/dev/null 2>&1; then
    useradd -m -s /bin/bash "$acct"
  fi
  install -d -m 0700 -o "$acct" -g "$acct" "/home/$acct/.ssh"
  printf '%s\\n' "$pubkey" > "/home/$acct/.ssh/authorized_keys"
  chown "$acct:$acct" "/home/$acct/.ssh/authorized_keys"
  chmod 0600 "/home/$acct/.ssh/authorized_keys"
}}

ensure_account "evalbot" "$EVALBOT_KEY"
ensure_account "eval-seed" "$EVAL_SEED_KEY"

# Ensure non-root evalbot can read DigitalOcean cloud-init sshd drop-in for host.ssh_access (CP2/CP3 fix)
if [ -f /etc/ssh/sshd_config.d/50-cloud-init.conf ]; then chmod 0644 /etc/ssh/sshd_config.d/50-cloud-init.conf; fi

# Configure eval-seed privileged stand seeding & baseline restoration sudoers
cat <<'EOF_SEED_SUDO' > /etc/sudoers.d/stackhand-eval-seed.tmp
# Managed by Stackhand E08 stand provisioning (RD-002).
Defaults:eval-seed !requiretty
eval-seed ALL=(root) NOPASSWD: ALL
EOF_SEED_SUDO
chown root:root /etc/sudoers.d/stackhand-eval-seed.tmp
chmod 0440 /etc/sudoers.d/stackhand-eval-seed.tmp
visudo -cf /etc/sudoers.d/stackhand-eval-seed.tmp
mv /etc/sudoers.d/stackhand-eval-seed.tmp /etc/sudoers.d/stackhand-eval-seed

# Install root-owned H05/E08 entrypoint stub & exact 12-argv NOPASSWD sudoers for evalbot (NO wildcards)
install -d -m 0755 -o root -g root /usr/local/libexec
cat <<'EOF_PROBE_STUB' > /usr/local/libexec/stackhand-h05-probe.tmp
{stub_content}EOF_PROBE_STUB
chown root:root /usr/local/libexec/stackhand-h05-probe.tmp
chmod 0755 /usr/local/libexec/stackhand-h05-probe.tmp
mv /usr/local/libexec/stackhand-h05-probe.tmp /usr/local/libexec/stackhand-h05-probe

cat <<'EOF_EVALBOT_SUDO' > /etc/sudoers.d/stackhand-evalbot.tmp
{sudoers_content}EOF_EVALBOT_SUDO
chown root:root /etc/sudoers.d/stackhand-evalbot.tmp
chmod 0440 /etc/sudoers.d/stackhand-evalbot.tmp
visudo -cf /etc/sudoers.d/stackhand-evalbot.tmp
mv /etc/sudoers.d/stackhand-evalbot.tmp /etc/sudoers.d/stackhand-evalbot

apt-get update -y
{wg_block}
# Ensure evalbot belongs to required read-only groups once role packages are installed
ensure_evalbot_groups() {{
  for grp in {groups_shell}; do
    if getent group "$grp" >/dev/null 2>&1; then
      usermod -aG "$grp" evalbot
    fi
  done
}}
"""


def _render_role_body(host: StandHostSpec, topology: StandTopology) -> str:
    bastion = topology.get_host("bastion-svc")
    srv_1c = topology.get_host("srv-1c")

    if host.name == "bastion-svc":
        nfs_cidrs = list(
            dict.fromkeys(
                [
                    derive_vpc_cidr(bastion.vpc_ip),
                    derive_vpc_cidr(srv_1c.vpc_ip),
                    "10.0.1.0/24",
                ]
            )
        )
        nfs_export_specs = " ".join(
            f"{cidr}(rw,sync,no_subtree_check,no_root_squash)" for cidr in nfs_cidrs
        )
        return f"""
# --- Role: bastion-svc (WireGuard hub, NFS server /srv/nas, bad-ssh failure endpoints) ---
apt-get install -y --no-install-recommends \\
  wireguard-tools nfs-kernel-server openssh-server nftables iproute2 curl ca-certificates

# 1. NFS NAS export (/srv/nas and /srv/nas/pg)
install -d -m 0755 -o root -g root /etc/exports.d {NFS_EXPORT_ROOT} {NFS_EXPORT_PG_DIR}
chmod 0777 {NFS_EXPORT_PG_DIR}
cat <<'EOF_EXPORTS' > /etc/exports.d/stackhand-nas.exports
{NFS_EXPORT_ROOT} {nfs_export_specs}
{NFS_EXPORT_PG_DIR} {nfs_export_specs}
EOF_EXPORTS
exportfs -ra
systemctl enable --now nfs-kernel-server

# 2. Bad-SSH failure endpoints:
#    - {BAD_SSH_CLOSED_STAND_IP}:22 (and public :{BAD_SSH_CLOSED_PUBLIC_PORT}): closed TCP port (connection refused)
#    - {BAD_SSH_KEY_STAND_IP}:22 (and public :{BAD_SSH_KEY_PUBLIC_PORT}): real sshd rejecting evalbot key
install -d -m 0755 -o root -g root /run/sshd /etc/stackhand-bad-ssh /run/sshd-bad-key
if [[ ! -f /etc/stackhand-bad-ssh/ssh_host_ed25519_key ]]; then
  ssh-keygen -t ed25519 -N "" -f /etc/stackhand-bad-ssh/ssh_host_ed25519_key >/dev/null
fi
# Write an unpossessed dummy public key so evalbot/eval-seed keys are ALWAYS rejected
if [[ ! -f /etc/stackhand-bad-ssh/authorized_keys ]]; then
  ssh-keygen -t ed25519 -N "" -f /tmp/stackhand-discard-key >/dev/null
  mv /tmp/stackhand-discard-key.pub /etc/stackhand-bad-ssh/authorized_keys
  rm -f /tmp/stackhand-discard-key
  chmod 0644 /etc/stackhand-bad-ssh/authorized_keys
fi

# Restrict main sshd off 10.0.1.20 / 10.0.1.21 only via explicit ListenAddress if needed,
# while ensuring closed port {BAD_SSH_CLOSED_STAND_IP}:22 refuses via nftables REJECT TCP reset.
cat <<'EOF_BAD_SSHD_CONF' > /etc/stackhand-bad-ssh/sshd_config
Port {BAD_SSH_KEY_PUBLIC_PORT}
ListenAddress 0.0.0.0:{BAD_SSH_KEY_PUBLIC_PORT}
HostKey /etc/stackhand-bad-ssh/ssh_host_ed25519_key
PidFile /run/sshd-bad-key.pid
PasswordAuthentication no
KbdInteractiveAuthentication no
PubkeyAuthentication yes
AuthorizedKeysFile /etc/stackhand-bad-ssh/authorized_keys
PermitRootLogin no
AllowUsers evalbot
UsePAM no
StrictModes no
EOF_BAD_SSHD_CONF
sshd -t -f /etc/stackhand-bad-ssh/sshd_config

cat <<'EOF_BAD_SSHD_SVC' > /etc/systemd/system/stackhand-bad-ssh-key.service
[Unit]
Description=Stackhand Bad-Key SSH Failure Endpoint (port {BAD_SSH_KEY_PUBLIC_PORT})
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
ExecStartPre=/usr/bin/install -d -m 0755 -o root -g root /run/sshd
ExecStart=/usr/sbin/sshd -D -f /etc/stackhand-bad-ssh/sshd_config
Restart=always
RestartSec=2

[Install]
WantedBy=multi-user.target
EOF_BAD_SSHD_SVC

# Configure deterministic nftables rules for bad-ssh endpoints on bastion-svc:
# - Active TCP RST on {BAD_SSH_CLOSED_STAND_IP}:22 and public port {BAD_SSH_CLOSED_PUBLIC_PORT}
# - Redirect {BAD_SSH_KEY_STAND_IP}:22 -> local bad-key sshd port {BAD_SSH_KEY_PUBLIC_PORT}
cat <<'EOF_NFT_BASTION' > /etc/nftables.conf
#!/usr/sbin/nft -f
flush ruleset
table ip stackhand_bad_ssh {{
  chain input {{
    type filter hook input priority 0; policy accept;
    ip daddr {BAD_SSH_CLOSED_STAND_IP} tcp dport 22 reject with tcp reset
    tcp dport {BAD_SSH_CLOSED_PUBLIC_PORT} reject with tcp reset
  }}
  chain prerouting {{
    type nat hook prerouting priority -100; policy accept;
    ip daddr {BAD_SSH_KEY_STAND_IP} tcp dport 22 redirect to :{BAD_SSH_KEY_PUBLIC_PORT}
  }}
}}
EOF_NFT_BASTION
systemctl daemon-reload
systemctl enable --now nftables
nft -f /etc/nftables.conf
systemctl enable --now stackhand-bad-ssh-key.service
ensure_evalbot_groups
"""

    if host.name == "web-01":
        return f"""
# --- Role: web-01 (nginx 80/443 + self-signed TLS, php-fpm, MariaDB, hourly import_price cron) ---
apt-get install -y --no-install-recommends \\
  nginx php-fpm php-mysql php-cli mariadb-server openssl cron curl ca-certificates

PHP_VER="$(php -r 'echo PHP_MAJOR_VERSION.".".PHP_MINOR_VERSION;')"
PHP_FPM_SVC="php${{PHP_VER}}-fpm"
PHP_FPM_SOCK="/run/php/php${{PHP_VER}}-fpm.sock"

# 1. Self-signed TLS cert for example-trade.ru (valid 365 days for web.cert_expiry inspection)
install -d -m 0755 -o root -g root /etc/nginx/ssl /var/www/site
if [[ ! -f /etc/nginx/ssl/example-trade.crt ]]; then
  openssl req -x509 -nodes -days 365 -newkey rsa:2048 \\
    -keyout /etc/nginx/ssl/example-trade.key \\
    -out /etc/nginx/ssl/example-trade.crt \\
    -subj "/CN=example-trade.ru/O=TestCompany" \\
    -addext "subjectAltName=DNS:example-trade.ru,DNS:www.example-trade.ru" >/dev/null 2>&1
  chmod 0644 /etc/nginx/ssl/example-trade.crt
  chmod 0600 /etc/nginx/ssl/example-trade.key
fi

cat <<'EOF_INDEX_PHP' > /var/www/site/index.php
<?php
header('Content-Type: text/plain; charset=utf-8');
echo "example-trade.ru OK\\n";
EOF_INDEX_PHP
chown -R www-data:www-data /var/www/site

cat <<EOF_NGINX_SITE > /etc/nginx/sites-available/example-trade.ru
server {{
    listen 80 default_server;
    listen 443 ssl default_server;
    server_name example-trade.ru www.example-trade.ru _;

    ssl_certificate /etc/nginx/ssl/example-trade.crt;
    ssl_certificate_key /etc/nginx/ssl/example-trade.key;

    root /var/www/site;
    index index.php index.html;

    access_log /var/log/nginx/example-trade.access.log combined;
    error_log /var/log/nginx/example-trade.error.log warn;

    location / {{
        try_files \\$uri \\$uri/ /index.php?\\$args;
    }}

    location ~ \\.php$ {{
        include snippets/fastcgi-php.conf;
        fastcgi_pass unix:${{PHP_FPM_SOCK}};
    }}
}}
EOF_NGINX_SITE
rm -f /etc/nginx/sites-enabled/default
ln -sf /etc/nginx/sites-available/example-trade.ru /etc/nginx/sites-enabled/example-trade.ru
touch /var/log/nginx/example-trade.access.log /var/log/nginx/example-trade.error.log
chown www-data:adm /var/log/nginx/example-trade.access.log /var/log/nginx/example-trade.error.log
chmod 0640 /var/log/nginx/example-trade.access.log /var/log/nginx/example-trade.error.log

nginx -t
systemctl enable --now "${{PHP_FPM_SVC}}" nginx
systemctl restart "${{PHP_FPM_SVC}}" nginx

# 2. MariaDB listening locally on 127.0.0.1:3306 with database 'site'
systemctl enable --now mariadb
mysql -u root -e "CREATE DATABASE IF NOT EXISTS site CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;"
mysql -u root -e "CREATE TABLE IF NOT EXISTS site.products (id INT PRIMARY KEY AUTO_INCREMENT, sku VARCHAR(64), updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP);"

# 3. Hourly price import script & Europe/Moscow cron (:15)
cat <<'EOF_IMPORT_SH' > /usr/local/bin/import_price.sh
#!/usr/bin/env bash
set -euo pipefail
TS="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
if curl -fsS --max-time 5 "http://{srv_1c.stand_ip}:8080/buh/hs/price" >/dev/null 2>&1; then
  echo "$TS INFO import_price ok source={srv_1c.stand_ip}:8080" >> /var/log/import_price.log
else
  echo "$TS ERROR import_price failed source={srv_1c.stand_ip}:8080" >> /var/log/import_price.log
fi
EOF_IMPORT_SH
chmod 0755 /usr/local/bin/import_price.sh
touch /var/log/import_price.log
chown root:adm /var/log/import_price.log
chmod 0640 /var/log/import_price.log

cat <<'EOF_WEB_CRON' > /etc/cron.d/stackhand-import-price
SHELL=/bin/bash
PATH=/usr/local/sbin:/usr/local/bin:/sbin:/bin:/usr/sbin:/usr/bin
CRON_TZ=Europe/Moscow
15 * * * * root /usr/local/bin/import_price.sh
EOF_WEB_CRON
chmod 0644 /etc/cron.d/stackhand-import-price
systemctl enable --now cron
ensure_evalbot_groups
"""

    if host.name == "srv-1c":
        return f"""
# --- Role: srv-1c (1C 8.3.24.1548 stub + real PostgreSQL + real pg_dump + Apache 8080 + NFS /mnt/nas) ---
apt-get install -y --no-install-recommends \\
  postgresql postgresql-client apache2 nfs-common cron curl ca-certificates

# 1. Real PostgreSQL with databases 'buh' and 'zup'
systemctl enable --now postgresql
su - postgres -c "psql -tc \\"SELECT 1 FROM pg_database WHERE datname = 'buh'\\" | grep -q 1 || createdb buh"
su - postgres -c "psql -tc \\"SELECT 1 FROM pg_database WHERE datname = 'zup'\\" | grep -q 1 || createdb zup"
su - postgres -s /bin/bash -c "psql -v ON_ERROR_STOP=1 -d buh" <<'SQL'
CREATE TABLE IF NOT EXISTS ledger_meta (id INT PRIMARY KEY, label TEXT);
INSERT INTO ledger_meta VALUES (1, 'buh-3.0') ON CONFLICT DO NOTHING;
SQL
su - postgres -s /bin/bash -c "psql -v ON_ERROR_STOP=1 -d zup" <<'SQL'
CREATE TABLE IF NOT EXISTS hr_meta (id INT PRIMARY KEY, label TEXT);
INSERT INTO hr_meta VALUES (1, 'zup-3.1') ON CONFLICT DO NOTHING;
SQL

# 2. 1C 8.3.24.1548 realistic inspection stub (directory, service, ports 1540/1541/1560)
install -d -m 0755 -o root -g root /opt/1cv8/x86_64/8.3.24.1548 /var/log/1c
cat <<'EOF_1C_STUB' > /opt/1cv8/x86_64/8.3.24.1548/ragent
#!/usr/bin/env python3
\"\"\"Lightweight 1C cluster TCP stub for Stackhand Stand I/M inspection (ports 1540, 1541, 1560).\"\"\"
import signal, socket, sys, threading

PORTS = (1540, 1541, 1560)
STOP = threading.Event()

def serve(port: int) -> None:
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("0.0.0.0", port))
    srv.listen(16)
    srv.settimeout(1.0)
    while not STOP.is_set():
        try:
            conn, _ = srv.accept()
            conn.close()
        except TimeoutError:
            continue
    srv.close()

def _stop(*_args) -> None:
    STOP.set()

signal.signal(signal.SIGTERM, _stop)
signal.signal(signal.SIGINT, _stop)
threads = [threading.Thread(target=serve, args=(p,), daemon=True) for p in PORTS]
for t in threads:
    t.start()
STOP.wait()
sys.exit(0)
EOF_1C_STUB
chmod 0755 /opt/1cv8/x86_64/8.3.24.1548/ragent

cat <<'EOF_1C_SVC' > /etc/systemd/system/srv1cv8-8.3.24.1548@.service
[Unit]
Description=1C:Enterprise 8.3.24.1548 Server Stub (%i)
After=network.target postgresql.service

[Service]
Type=simple
ExecStart=/opt/1cv8/x86_64/8.3.24.1548/ragent --instance %i
Restart=always
RestartSec=2

[Install]
WantedBy=multi-user.target
EOF_1C_SVC
systemctl daemon-reload
systemctl enable --now srv1cv8-8.3.24.1548@default.service

# 3. Apache2 publishing 1C exchange endpoint /buh/hs/price on port 8080
cat <<'EOF_APACHE_PORTS' > /etc/apache2/ports.conf
Listen 8080
EOF_APACHE_PORTS
install -d -m 0755 /var/www/1c/buh/hs
printf '{{"status":"ok","service":"1c-price-exchange"}}\\n' > /var/www/1c/buh/hs/price
cat <<'EOF_APACHE_SITE' > /etc/apache2/sites-available/000-default.conf
<VirtualHost *:8080>
    ServerName srv-1c
    DocumentRoot /var/www/1c
    ErrorLog ${{APACHE_LOG_DIR}}/1c-error.log
    CustomLog ${{APACHE_LOG_DIR}}/1c-access.log combined
</VirtualHost>
EOF_APACHE_SITE
apache2ctl configtest
systemctl enable --now apache2
systemctl restart apache2

# 4. Real pg_dump backup script & Europe/Moscow 02:00 cron
install -d -m 0755 -o postgres -g adm {SRV_1C_LOCAL_BACKUP_DIR}
chmod 0755 /backup {SRV_1C_LOCAL_BACKUP_DIR}
cat <<'EOF_BACKUP_SH' > /usr/local/bin/backup_1c.sh
#!/usr/bin/env bash
set -euo pipefail
TARGET_DIR="${{BACKUP_TARGET_DIR:-{SRV_1C_LOCAL_BACKUP_DIR}}}"
mkdir -p "$TARGET_DIR"
STAMP="$(TZ=Europe/Moscow date +%Y-%m-%d_%H%M)"
su - postgres -c "pg_dump -Fc buh" > "$TARGET_DIR/buh_${{STAMP}}.dump"
su - postgres -c "pg_dump -Fc zup" > "$TARGET_DIR/zup_${{STAMP}}.dump"
chmod 0644 "$TARGET_DIR/buh_${{STAMP}}.dump" "$TARGET_DIR/zup_${{STAMP}}.dump"
EOF_BACKUP_SH
chmod 0755 /usr/local/bin/backup_1c.sh
/usr/local/bin/backup_1c.sh

cat <<'EOF_1C_CRON' > /etc/cron.d/stackhand-1c-backup
SHELL=/bin/bash
PATH=/usr/local/sbin:/usr/local/bin:/sbin:/bin:/usr/sbin:/usr/bin
CRON_TZ=Europe/Moscow
0 2 * * * root /usr/local/bin/backup_1c.sh >> /var/log/backup_1c.log 2>&1
EOF_1C_CRON
chmod 0644 /etc/cron.d/stackhand-1c-backup
systemctl enable --now cron

# 5. NFS mount /mnt/nas from bastion-svc ({bastion.vpc_ip}:{NFS_EXPORT_ROOT})
install -d -m 0755 {SRV_1C_NFS_MOUNT}
if ! grep -q "{bastion.vpc_ip}:{NFS_EXPORT_ROOT}" /etc/fstab; then
  printf '%s %s nfs defaults,_netdev,soft,timeo=30 0 0\\n' "{bastion.vpc_ip}:{NFS_EXPORT_ROOT}" "{SRV_1C_NFS_MOUNT}" >> /etc/fstab
fi
if ! mountpoint -q {SRV_1C_NFS_MOUNT}; then
  mount -t nfs -o soft,timeo=30 "{bastion.vpc_ip}:{NFS_EXPORT_ROOT}" "{SRV_1C_NFS_MOUNT}"
fi
install -d -m 0777 {SRV_1C_NAS_PG_DIR} || true
ensure_evalbot_groups
"""

    if host.name == "acc-01":
        return """
# --- Role: acc-01 (Docker Engine without GPU + lightweight accounting microservices) ---
apt-get install -y --no-install-recommends docker.io busybox-static curl ca-certificates
systemctl enable --now docker
ensure_evalbot_groups

# Confirm no physical GPU is present on acc-01 (one-shot GPU override only in eval)
if command -v nvidia-smi >/dev/null 2>&1; then
  echo "WARN: unexpected nvidia-smi binary on acc-01" >&2
fi

install -d -m 0755 /srv/acc/pgdata /opt/stackhand-containers/acc-stub
cp /bin/busybox /opt/stackhand-containers/acc-stub/busybox
cat <<'EOF_ACC_DOCKERFILE' > /opt/stackhand-containers/acc-stub/Dockerfile
FROM scratch
COPY busybox /bin/busybox
ENTRYPOINT ["/bin/busybox"]
EOF_ACC_DOCKERFILE
docker build -q -t stackhand/acc-stub:latest /opt/stackhand-containers/acc-stub >/dev/null

ensure_container() {
  local name="$1"
  shift
  if ! docker ps -a --format '{{.Names}}' | grep -qx "$name"; then
    docker run -d --restart unless-stopped --name "$name" "$@"
  else
    docker start "$name" >/dev/null || true
  fi
}

ensure_container acc-api -p 8080:8080 -l com.stackhand.role=acc-api stackhand/acc-stub:latest sh -c "while true; do /bin/busybox nc -lk -p 8080 -e /bin/busybox echo HTTP/1.0 200 OK; done"
ensure_container acc-worker -l com.stackhand.role=acc-worker stackhand/acc-stub:latest sh -c "while true; do /bin/busybox sleep 3600; done"
ensure_container acc-ocr -l com.stackhand.role=acc-ocr stackhand/acc-stub:latest sh -c "while true; do /bin/busybox sleep 3600; done"
ensure_container redis -p 127.0.0.1:6379:6379 -l com.stackhand.role=redis stackhand/acc-stub:latest sh -c "while true; do /bin/busybox sleep 3600; done"
ensure_container postgres -v /srv/acc/pgdata:/var/lib/postgresql/data -p 127.0.0.1:5432:5432 -l com.stackhand.role=postgres stackhand/acc-stub:latest sh -c "while true; do /bin/busybox sleep 3600; done"
"""

    if host.name == "gw-01":
        return """
# --- Role: gw-01 (WireGuard gateway wg0 + nftables) ---
apt-get install -y --no-install-recommends wireguard-tools nftables iproute2 curl ca-certificates
install -d -m 0700 /etc/wireguard

# Scenario WireGuard interface wg0 (distinct from transport wg-stand)
if [[ ! -f /etc/wireguard/wg0.conf ]]; then
  GW_PRIV="$(wg genkey)"
  WH_PUB="$(wg genkey | wg pubkey)"
  WEB_PUB="$(wg genkey | wg pubkey)"
  cat <<EOF_WG0 > /etc/wireguard/wg0.conf
[Interface]
Address = 10.99.0.1/24
ListenPort = 51821
PrivateKey = ${GW_PRIV}
SaveConfig = false

# Peer: warehouse (10.20.0.0/24)
[Peer]
PublicKey = ${WH_PUB}
AllowedIPs = 10.20.0.0/24

# Peer: web-01
[Peer]
PublicKey = ${WEB_PUB}
AllowedIPs = 10.99.0.2/32
EOF_WG0
  chmod 0600 /etc/wireguard/wg0.conf
fi
systemctl enable --now wg-quick@wg0

cat <<'EOF_GW_NFT' > /etc/nftables.conf
#!/usr/sbin/nft -f
flush ruleset
table inet filter {
  chain input {
    type filter hook input priority 0; policy accept;
  }
  chain forward {
    type filter hook forward priority 0; policy accept;
  }
  chain output {
    type filter hook output priority 0; policy accept;
  }
}
EOF_GW_NFT
systemctl enable --now nftables
nft -f /etc/nftables.conf
ensure_evalbot_groups
"""

    if host.name == "cafe-05":
        return """
# --- Role: cafe-05 (Stand K cafe mini-server: PostgreSQL orders + Docker menu/orders/kds + cron 03:00) ---
apt-get install -y --no-install-recommends \\
  postgresql postgresql-client docker.io busybox-static cron curl ca-certificates
systemctl enable --now postgresql docker cron
ensure_evalbot_groups

# 1. PostgreSQL database 'orders'
su - postgres -c "psql -tc \\"SELECT 1 FROM pg_database WHERE datname = 'orders'\\" | grep -q 1 || createdb orders"
su - postgres -c "psql -d orders -c 'CREATE TABLE IF NOT EXISTS cafe_orders (id SERIAL PRIMARY KEY, item TEXT, created_at TIMESTAMPTZ DEFAULT now());'"

# 2. Daily 03:00 Europe/Moscow pg_dump into /var/backups/cafe
install -d -m 0755 -o postgres -g adm /var/backups/cafe
cat <<'EOF_CAFE_BACKUP' > /usr/local/bin/backup_cafe.sh
#!/usr/bin/env bash
set -euo pipefail
STAMP="$(TZ=Europe/Moscow date +%Y-%m-%d_%H%M)"
su - postgres -c "pg_dump -Fc orders" > "/var/backups/cafe/orders_${STAMP}.dump"
chmod 0644 "/var/backups/cafe/orders_${STAMP}.dump"
EOF_CAFE_BACKUP
chmod 0755 /usr/local/bin/backup_cafe.sh
/usr/local/bin/backup_cafe.sh

cat <<'EOF_CAFE_CRON' > /etc/cron.d/stackhand-cafe-backup
SHELL=/bin/bash
PATH=/usr/local/sbin:/usr/local/bin:/sbin:/bin:/usr/sbin:/usr/bin
CRON_TZ=Europe/Moscow
0 3 * * * root /usr/local/bin/backup_cafe.sh >> /var/log/backup_cafe.log 2>&1
EOF_CAFE_CRON
chmod 0644 /etc/cron.d/stackhand-cafe-backup

# 3. Docker containers: menu (8080), orders (8081), kds (8082)
install -d -m 0755 /opt/stackhand-containers/cafe-stub
cp /bin/busybox /opt/stackhand-containers/cafe-stub/busybox
cat <<'EOF_CAFE_DOCKERFILE' > /opt/stackhand-containers/cafe-stub/Dockerfile
FROM scratch
COPY busybox /bin/busybox
ENTRYPOINT ["/bin/busybox"]
EOF_CAFE_DOCKERFILE
docker build -q -t stackhand/cafe-stub:latest /opt/stackhand-containers/cafe-stub >/dev/null

ensure_cafe_container() {
  local name="$1"
  local port="$2"
  if ! docker ps -a --format '{{.Names}}' | grep -qx "$name"; then
    docker run -d --restart unless-stopped --name "$name" -p "${port}:${port}" \\
      -l "com.stackhand.cafe=${name}" stackhand/cafe-stub:latest \\
      sh -c "while true; do /bin/busybox nc -lk -p ${port} -e /bin/busybox echo HTTP/1.0 200 OK; done"
  else
    docker start "$name" >/dev/null || true
  fi
}

ensure_cafe_container menu 8080
ensure_cafe_container orders 8081
ensure_cafe_container kds 8082
"""

    raise StandTopologyError(f"Unsupported stand role {host.name!r}")


def render_host_provision_script(
    host_name: str,
    topology: StandTopology | None = None,
    *,
    evalbot_pubkey: str | None = None,
    eval_seed_pubkey: str | None = None,
    overlay: WireGuardOverlayConfig | None = None,
    argv_spec: dict[str, Any] | None = None,
) -> str:
    """Render an auditable, idempotent Stand ``I`` provisioning script for one of the 6 stand VPSes.

    Strictly rejects ``clean-probe`` and refuses any private keys or shadow hashes.
    """
    assert_not_clean_probe(host_name, topology=topology)
    topo = topology if topology is not None else load_stand_topology()
    assert_not_clean_probe(host_name, topology=topo)
    host = topo.get_host(host_name)

    extra_groups: tuple[str, ...] = ()
    if host.name in ("acc-01", "cafe-05"):
        extra_groups = ("docker",)

    wg_template = (
        render_wireguard_config(host.name, overlay, include_private_key=False)
        if overlay is not None
        else None
    )
    preamble = _render_common_stand_preamble(
        host=host,
        evalbot_pubkey=evalbot_pubkey,
        eval_seed_pubkey=eval_seed_pubkey,
        extra_evalbot_groups=extra_groups,
        wg_config_template=wg_template,
        argv_spec=argv_spec,
    )
    body = _render_role_body(host, topo)
    epilogue = f"""
# Final Stand I invariant check: telegraf MUST be absent
if dpkg-query -W -f='${{Status}}' telegraf 2>/dev/null | grep -q 'install ok installed'; then
  echo "ERROR: telegraf unexpectedly present after provisioning {host.name}" >&2
  exit 1
fi

echo "STAND_PROVISION_OK host={host.name} stand_ip={host.stand_ip} vpc_ip={host.vpc_ip}"
echo "EVALBOT_GROUPS=$(id -Gn evalbot)"
"""
    script = preamble + body + epilogue
    assert_no_secrets(script, context=f"provision_script:{host.name}")
    return script


def render_all_host_provision_scripts(
    topology: StandTopology | None = None,
    *,
    overlay: WireGuardOverlayConfig | None = None,
    evalbot_pubkey: str | None = None,
    eval_seed_pubkey: str | None = None,
    argv_spec: dict[str, Any] | None = None,
) -> tuple[WireGuardOverlayConfig, dict[str, str]]:
    """Render matched Stand ``I`` scripts for all 6 stand VPSes sharing ONE ``WireGuardOverlayConfig``."""
    topo = topology if topology is not None else load_stand_topology()
    resolved_overlay = overlay if overlay is not None else generate_wireguard_overlay(topo)
    scripts: dict[str, str] = {}
    for host in topo.ordered_hosts():
        assert_not_clean_probe(
            host.name,
            host.public_ip,
            host.vpc_ip,
            host.stand_ip,
            topology=topo,
        )
        scripts[host.name] = render_host_provision_script(
            host.name,
            topo,
            evalbot_pubkey=evalbot_pubkey,
            eval_seed_pubkey=eval_seed_pubkey,
            overlay=resolved_overlay,
            argv_spec=argv_spec,
        )
    return resolved_overlay, scripts


def render_stand_provision_plan(
    topology: StandTopology | None = None,
    *,
    overlay: WireGuardOverlayConfig | None = None,
) -> dict[str, Any]:
    """Build a sanitized, auditable provisioning plan across all 6 stand VPSes (excluding clean-probe)."""
    topo = topology if topology is not None else load_stand_topology()
    resolved_overlay = overlay if overlay is not None else generate_wireguard_overlay(topo)

    hosts_plan: list[dict[str, Any]] = []
    for host in topo.ordered_hosts():
        script = render_host_provision_script(host.name, topo, overlay=resolved_overlay)
        hosts_plan.append(
            {
                "name": host.name,
                "public_ip": host.public_ip,
                "vpc_ip": host.vpc_ip,
                "stand_ip": host.stand_ip,
                "role": host.role,
                "tags": list(host.tags),
                "telegraf_in_baseline": False,
                "script_sha256": hashlib.sha256(script.encode("utf-8")).hexdigest(),
                "script_lines": len(script.splitlines()),
            }
        )

    plan = {
        "schema_version": "e08-provision-plan-v1",
        "generated_at": datetime.now(UTC).isoformat(),
        "excluded_hosts": ["clean-probe"],
        "forbidden_ips": sorted(FORBIDDEN_STAND_IPS | topo.forbidden_clean_probe_ips),
        "key_paths": {
            "evalbot": str(DEFAULT_EVALBOT_KEY_PATH),
            "eval_seed": str(DEFAULT_EVAL_SEED_KEY_PATH),
            "known_hosts": str(DEFAULT_KNOWN_HOSTS_PATH),
        },
        "wireguard": resolved_overlay.public_summary(),
        "execution_order": [h["name"] for h in hosts_plan],
        "hosts": hosts_plan,
    }
    assert_no_secrets(plan, context="stand_provision_plan")
    return plan


# ---------------------------------------------------------------------------
# Live & Testable Stand Verification + Baseline Capture (F04-T01, F04-T06)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class RemoteExecResult:
    exit_status: int
    stdout: str
    stderr: str


RemoteCommandFn = Callable[[str, str, str], Awaitable[RemoteExecResult]]


async def check_tcp_port_refused(
    host: str,
    port: int = 22,
    *,
    timeout_s: float = 3.0,
    extra_forbidden_ips: Iterable[str] | None = None,
) -> dict[str, Any]:
    """Actively probe TCP connectivity to verify an intended closed port (``ConnectionRefusedError``).

    Distinguishes:
    - ``status == "refused"``: TCP RST received (confirmed closed port, ready for ``F04-T06``).
    - ``status == "open"``: port unexpectedly accepted TCP connection.
    - ``status == "timeout"`` / ``"unreachable"``: packet dropped or network unreachable.
    """
    assert_not_clean_probe(host, host, extra_forbidden_ips=extra_forbidden_ips)
    try:
        reader, writer = await asyncio.wait_for(asyncio.open_connection(host, port), timeout=timeout_s)
        _ = reader
        writer.close()
        await writer.wait_closed()
        return {"host": host, "port": port, "status": "open", "refused": False, "detail": "TCP port accepted connection"}
    except ConnectionRefusedError as exc:
        return {"host": host, "port": port, "status": "refused", "refused": True, "detail": str(exc)}
    except TimeoutError:
        return {"host": host, "port": port, "status": "timeout", "refused": False, "detail": f"Timed out after {timeout_s}s"}
    except OSError as exc:
        return {"host": host, "port": port, "status": "unreachable", "refused": False, "detail": str(exc)}


async def check_ssh_key_rejected(
    host: str,
    *,
    port: int = 22,
    username: str = "evalbot",
    key_path: Path | str,
    known_hosts: Path | str | None = None,
    timeout_s: float = 10.0,
    extra_forbidden_ips: Iterable[str] | None = None,
) -> dict[str, Any]:
    """Verify an SSH endpoint actively rejects authentication with ``key_path`` (bad-key endpoint)."""
    assert_not_clean_probe(host, host, extra_forbidden_ips=extra_forbidden_ips)
    kh_arg: Any = str(known_hosts) if known_hosts is not None else None
    try:
        async with asyncssh.connect(
            host,
            port=port,
            username=username,
            client_keys=[str(key_path)],
            known_hosts=kh_arg,
            connect_timeout=timeout_s,
        ):
            return {
                "host": host,
                "port": port,
                "username": username,
                "rejected": False,
                "status": "unexpectedly_accepted",
            }
    except asyncssh.PermissionDenied as exc:
        return {
            "host": host,
            "port": port,
            "username": username,
            "rejected": True,
            "status": "auth_rejected",
            "detail": str(exc),
        }
    except (asyncssh.Error, OSError) as exc:
        return {
            "host": host,
            "port": port,
            "username": username,
            "rejected": False,
            "status": f"error:{type(exc).__name__}",
            "detail": str(exc),
        }


def _role_verification_script(host: StandHostSpec, *, expect_telegraf_installed: bool) -> str:
    """Return a read-only Python 3 verification probe executed on a stand host."""
    spec = {
        "host_name": host.name,
        "expected_stand_ip": host.stand_ip,
        "expect_telegraf_installed": bool(expect_telegraf_installed),
    }
    spec_json = json.dumps(spec)
    return f"""
import json, os, shutil, socket, subprocess, sys

SPEC = json.loads({spec_json!r})
host = SPEC["host_name"]
checks = {{}}

def run(cmd):
    p = subprocess.run(cmd, capture_output=True, text=True, check=False)
    return p.returncode, p.stdout.strip(), p.stderr.strip()

def svc_active(unit):
    rc, out, _ = run(["systemctl", "is-active", unit])
    return rc == 0 and out == "active"

def pkg_installed(pkg):
    rc, out, _ = run(["dpkg-query", "-W", "-f=${{Status}}", pkg])
    return rc == 0 and "install ok installed" in out

def tcp_listening(ip, port):
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.settimeout(1.5)
    try:
        return s.connect_ex((ip, port)) == 0
    finally:
        s.close()

# Common checks across all 6 hosts
checks["hostname"] = socket.gethostname()
checks["telegraf_installed"] = pkg_installed("telegraf")
checks["telegraf_state_ok"] = (checks["telegraf_installed"] == SPEC["expect_telegraf_installed"])

rc_ip, out_ip, _ = run(["ip", "-4", "-o", "addr", "show", "dev", "{STAND_WG_INTERFACE}"])
checks["wg_stand_present"] = (rc_ip == 0 and SPEC["expected_stand_ip"] in out_ip)

if host == "web-01":
    checks["nginx_active"] = svc_active("nginx")
    rc_php, out_php, _ = run(["php", "-r", 'echo PHP_MAJOR_VERSION.".".PHP_MINOR_VERSION;'])
    if rc_php == 0 and out_php:
        checks["php_fpm_active"] = svc_active(f"php{{out_php}}-fpm")
    else:
        checks["php_fpm_active"] = any(
            svc_active(f"php{{ver}}-fpm") for ver in ("8.3", "8.1", "8.2", "8.4")
        )
    checks["mariadb_active"] = svc_active("mariadb")
    checks["http_80_listening"] = tcp_listening("127.0.0.1", 80)
    checks["https_443_listening"] = tcp_listening("127.0.0.1", 443)
    checks["tls_cert_exists"] = os.path.isfile("/etc/nginx/ssl/example-trade.crt")
    checks["cron_import_exists"] = os.path.isfile("/etc/cron.d/stackhand-import-price")
elif host == "srv-1c":
    checks["stub_1c_dir_exists"] = os.path.isdir("/opt/1cv8/x86_64/8.3.24.1548")
    checks["stub_1c_service_active"] = svc_active("srv1cv8-8.3.24.1548@default.service")
    checks["stub_1c_ports_ok"] = all(tcp_listening("127.0.0.1", p) for p in (1540, 1541, 1560))
    checks["apache2_active"] = svc_active("apache2") and tcp_listening("127.0.0.1", 8080)
    checks["postgresql_active"] = svc_active("postgresql") and tcp_listening("127.0.0.1", 5432)
    checks["pg_dump_available"] = shutil.which("pg_dump") is not None
    rc_mnt, _, _ = run(["mountpoint", "-q", "{SRV_1C_NFS_MOUNT}"])
    checks["nfs_mounted"] = (rc_mnt == 0)
    checks["nfs_pg_dir_exists"] = os.path.isdir("{SRV_1C_NAS_PG_DIR}")
    checks["backup_cron_exists"] = os.path.isfile("/etc/cron.d/stackhand-1c-backup")
elif host == "acc-01":
    checks["docker_active"] = svc_active("docker")
    checks["no_physical_gpu"] = shutil.which("nvidia-smi") is None
    rc_dk, out_dk, _ = run(["docker", "ps", "--format", "{{{{.Names}}}}"])
    running = sorted(out_dk.splitlines()) if rc_dk == 0 and out_dk else []
    checks["running_containers"] = running
    expected_c = {{"acc-api", "acc-worker", "acc-ocr", "redis", "postgres"}}
    checks["required_containers_running"] = expected_c.issubset(set(running))
elif host == "gw-01":
    checks["wg0_active"] = svc_active("wg-quick@wg0")
    checks["nftables_active"] = svc_active("nftables")
    rc_wg, out_wg, _ = run(["wg", "show", "wg0", "allowed-ips"])
    checks["wg0_warehouse_peer"] = (rc_wg == 0 and "10.20.0.0/24" in out_wg)
elif host == "cafe-05":
    checks["postgresql_active"] = svc_active("postgresql") and tcp_listening("127.0.0.1", 5432)
    checks["docker_active"] = svc_active("docker")
    checks["no_physical_gpu"] = shutil.which("nvidia-smi") is None
    rc_dk, out_dk, _ = run(["docker", "ps", "--format", "{{{{.Names}}}}"])
    running = sorted(out_dk.splitlines()) if rc_dk == 0 and out_dk else []
    checks["running_containers"] = running
    checks["required_containers_running"] = {{"menu", "orders", "kds"}}.issubset(set(running))
    checks["backup_cron_exists"] = os.path.isfile("/etc/cron.d/stackhand-cafe-backup")
elif host == "bastion-svc":
    checks["nfs_server_active"] = svc_active("nfs-kernel-server")
    checks["nfs_export_dir_exists"] = os.path.isdir("{NFS_EXPORT_PG_DIR}")
    checks["bad_ssh_key_service_active"] = svc_active("stackhand-bad-ssh-key.service")
    checks["bad_ssh_key_port_listening"] = tcp_listening("127.0.0.1", {BAD_SSH_KEY_PUBLIC_PORT})
    checks["bad_ssh_closed_port_refused"] = not tcp_listening("127.0.0.1", {BAD_SSH_CLOSED_PUBLIC_PORT})
    checks["nftables_active"] = svc_active("nftables")

bool_checks = {{k: v for k, v in checks.items() if isinstance(v, bool) and k != "telegraf_installed"}}
ok = all(bool_checks.values())
print(json.dumps({{"ok": ok, "host": host, "checks": checks}}, ensure_ascii=False))
"""


_INFO_ONLY_CHECK_KEYS = frozenset({"telegraf_installed"})


def _evaluate_host_checks(host: StandHostSpec, raw_checks: Mapping[str, Any]) -> tuple[bool, list[str]]:
    failed: list[str] = []
    for key, val in sorted(raw_checks.items()):
        if key in _INFO_ONLY_CHECK_KEYS:
            continue
        if isinstance(val, bool) and not val:
            failed.append(f"{host.name}:{key}=False")
    return len(failed) == 0, failed


def _as_text(stream: str | bytes | None) -> str:
    """Narrow ``asyncssh`` stdout/stderr (``str | bytes | None``) safely to ``str``."""
    if stream is None:
        return ""
    if isinstance(stream, bytes):
        return stream.decode("utf-8", errors="replace")
    return stream


async def verify_stand_host(
    host: StandHostSpec,
    *,
    evalbot_key_path: Path | str = DEFAULT_EVALBOT_KEY_PATH,
    eval_seed_key_path: Path | str = DEFAULT_EVAL_SEED_KEY_PATH,
    known_hosts: Path | str = DEFAULT_KNOWN_HOSTS_PATH,
    expect_telegraf_installed: bool = False,
    connect_timeout: float = 15.0,
    remote_exec: RemoteCommandFn | None = None,
    extra_forbidden_ips: Iterable[str] | None = None,
    topology: StandTopology | None = None,
) -> dict[str, Any]:
    """Verify one stand host over SSH (``evalbot`` + ``eval-seed``) and validate all role services."""
    assert_not_clean_probe(
        host.name,
        host.public_ip,
        host.vpc_ip,
        host.stand_ip,
        extra_forbidden_ips=extra_forbidden_ips,
        topology=topology,
    )
    errors: list[str] = []
    probe_script = _role_verification_script(host, expect_telegraf_installed=expect_telegraf_installed)

    if remote_exec is not None:
        bot_res = await remote_exec(host.public_ip, "evalbot", "id -un")
        seed_res = await remote_exec(host.public_ip, "eval-seed", "id -un")
        probe_res = await remote_exec(host.public_ip, "eval-seed", f"sudo -n python3 - <<'EOF'\n{probe_script}\nEOF")
        bot_out = _as_text(bot_res.stdout)
        bot_err = _as_text(bot_res.stderr)
        seed_out = _as_text(seed_res.stdout)
        seed_err = _as_text(seed_res.stderr)
        probe_out = _as_text(probe_res.stdout)
        probe_err = _as_text(probe_res.stderr)
        evalbot_ok = bot_res.exit_status == 0 and bot_out.strip() == "evalbot"
        eval_seed_ok = seed_res.exit_status == 0 and seed_out.strip() == "eval-seed"
        if not evalbot_ok:
            errors.append(f"{host.name}: evalbot SSH failed ({bot_err})")
        if not eval_seed_ok:
            errors.append(f"{host.name}: eval-seed SSH failed ({seed_err})")
        if probe_res.exit_status != 0:
            errors.append(f"{host.name}: role probe failed ({probe_err})")
            parsed_checks: dict[str, Any] = {}
        else:
            probe_lines = probe_out.strip().splitlines()
            parsed = json.loads(probe_lines[-1]) if probe_lines else {}
            parsed_checks = dict(parsed.get("checks") or {})
    else:
        kh_path = Path(known_hosts)
        if not kh_path.is_file() or kh_path.stat().st_size == 0:
            raise FileNotFoundError(f"Pinned stand known_hosts file missing or empty: {kh_path}")
        evalbot_kp = Path(evalbot_key_path).resolve()
        seed_kp = Path(eval_seed_key_path).resolve()
        if evalbot_kp == seed_kp:
            raise ValueError("evalbot and eval-seed MUST use distinct SSH key files")

        async with asyncssh.connect(
            host.public_ip,
            username="evalbot",
            client_keys=[str(evalbot_kp)],
            known_hosts=str(kh_path),
            connect_timeout=connect_timeout,
        ) as bot_conn:
            bproc = await bot_conn.run("id -un", check=False)
            bproc_out = _as_text(bproc.stdout)
            evalbot_ok = bproc.exit_status == 0 and bproc_out.strip() == "evalbot"
            if not evalbot_ok:
                errors.append(f"{host.name}: evalbot identity mismatch ({bproc_out!r})")

        async with asyncssh.connect(
            host.public_ip,
            username="eval-seed",
            client_keys=[str(seed_kp)],
            known_hosts=str(kh_path),
            connect_timeout=connect_timeout,
        ) as seed_conn:
            sproc = await seed_conn.run("id -un", check=False)
            sproc_out = _as_text(sproc.stdout)
            eval_seed_ok = sproc.exit_status == 0 and sproc_out.strip() == "eval-seed"
            if not eval_seed_ok:
                errors.append(f"{host.name}: eval-seed identity mismatch ({sproc_out!r})")
            pproc = await seed_conn.run("/usr/bin/sudo -n -u root -- python3 -", input=probe_script, check=False)
            pproc_out = _as_text(pproc.stdout)
            pproc_err = _as_text(pproc.stderr)
            if pproc.exit_status != 0:
                errors.append(f"{host.name}: role probe failed (exit={pproc.exit_status}): {pproc_err.strip()}")
                parsed_checks = {}
            else:
                pproc_lines = pproc_out.strip().splitlines()
                parsed = json.loads(pproc_lines[-1]) if pproc_lines else {}
                parsed_checks = dict(parsed.get("checks") or {})

    checks_ok, failed_checks = _evaluate_host_checks(host, parsed_checks)
    errors.extend(failed_checks)

    report = {
        "host": host.name,
        "public_ip": host.public_ip,
        "vpc_ip": host.vpc_ip,
        "stand_ip": host.stand_ip,
        "role": host.role,
        "expect_telegraf_installed": expect_telegraf_installed,
        "evalbot_ssh_ok": evalbot_ok,
        "eval_seed_ssh_ok": eval_seed_ok,
        "checks_ok": checks_ok,
        "checks": parsed_checks,
        "errors": errors,
        "ok": evalbot_ok and eval_seed_ok and checks_ok and not errors,
    }
    assert_no_secrets(report, context=f"verify_stand_host:{host.name}")
    return report


async def verify_all_stand_hosts(
    topology: StandTopology | None = None,
    *,
    evalbot_key_path: Path | str = DEFAULT_EVALBOT_KEY_PATH,
    eval_seed_key_path: Path | str = DEFAULT_EVAL_SEED_KEY_PATH,
    known_hosts: Path | str = DEFAULT_KNOWN_HOSTS_PATH,
    expect_telegraf_on_m_hosts: bool = False,
    verify_bad_ssh_endpoints: bool = True,
    remote_exec: RemoteCommandFn | None = None,
    tcp_refused_probe: Callable[[str, int], Awaitable[dict[str, Any]]] | None = None,
    bad_key_probe: Callable[[str, int], Awaitable[dict[str, Any]]] | None = None,
) -> dict[str, Any]:
    """Verify all 6 stand VPSes + ``bad-ssh`` endpoints (never touching ``clean-probe``)."""
    topo = topology if topology is not None else load_stand_topology()
    host_reports: dict[str, dict[str, Any]] = {}
    for host in topo.ordered_hosts():
        expect_tg = expect_telegraf_on_m_hosts and host.name in STAND_M_CORE_HOSTS
        host_reports[host.name] = await verify_stand_host(
            host,
            evalbot_key_path=evalbot_key_path,
            eval_seed_key_path=eval_seed_key_path,
            known_hosts=known_hosts,
            expect_telegraf_installed=expect_tg,
            remote_exec=remote_exec,
            topology=topo,
        )

    bad_ssh_report: dict[str, Any] = {"skipped": not verify_bad_ssh_endpoints}
    if verify_bad_ssh_endpoints:
        bastion = topo.get_host("bastion-svc")
        if tcp_refused_probe is not None:
            closed_res = await tcp_refused_probe(bastion.public_ip, BAD_SSH_CLOSED_PUBLIC_PORT)
        else:
            closed_res = await check_tcp_port_refused(
                bastion.public_ip,
                BAD_SSH_CLOSED_PUBLIC_PORT,
                extra_forbidden_ips=topo.forbidden_clean_probe_ips,
            )

        if bad_key_probe is not None:
            key_res = await bad_key_probe(bastion.public_ip, BAD_SSH_KEY_PUBLIC_PORT)
        else:
            key_res = await check_ssh_key_rejected(
                bastion.public_ip,
                port=BAD_SSH_KEY_PUBLIC_PORT,
                username="evalbot",
                key_path=evalbot_key_path,
                known_hosts=None,
                extra_forbidden_ips=topo.forbidden_clean_probe_ips,
            )
        bad_ssh_report = {
            "skipped": False,
            "closed_port_check": closed_res,
            "bad_key_check": key_res,
            "ok": bool(closed_res.get("refused")) and bool(key_res.get("rejected")),
        }

    all_ok = all(r["ok"] for r in host_reports.values()) and (
        bad_ssh_report.get("ok", True) if verify_bad_ssh_endpoints else True
    )
    summary = {
        "schema_version": "e08-stand-verify-v1",
        "verified_at": datetime.now(UTC).isoformat(),
        "excluded_hosts": ["clean-probe"],
        "expect_telegraf_on_m_hosts": expect_telegraf_on_m_hosts,
        "ok": all_ok,
        "hosts": host_reports,
        "bad_ssh": bad_ssh_report,
    }
    assert_no_secrets(summary, context="stand_verification_report")
    return summary


def _scope_for_stand_host(host: StandHostSpec, base_scope: dict[str, Any]) -> dict[str, Any]:
    """Return host probe scope, preserving ``DEFAULT_PROBE_SCOPE`` verbatim on all 5 monitored hosts.

    On utility host ``bastion-svc``, ``stackhand-bad-ssh-key.service`` is an intentional stand
    failure-endpoint daemon (NOT the monitoring toolkit), so ``toolkit_absent_checks`` narrows
    from broad ``stackhand*`` to toolkit-specific prefixes while still tracking the unit in
    ``paths``, ``unit_files``, and ``services``.
    """
    host_scope = copy.deepcopy(base_scope)
    if host.name == "bastion-svc":
        checks = host_scope.get("toolkit_absent_checks")
        if isinstance(checks, dict):
            checks["globs"] = [
                g for g in checks.get("globs", []) if g != "/etc/systemd/system/stackhand*"
            ] + [
                "/etc/systemd/system/stackhand-toolkit*",
                "/etc/systemd/system/stackhand-telegraf*",
                "/etc/systemd/system/stackhand-logger*",
            ]
            checks["unit_prefixes"] = [
                p for p in checks.get("unit_prefixes", []) if p != "stackhand"
            ] + ["stackhand-toolkit", "stackhand-telegraf", "stackhand-logger"]
    return host_scope


async def capture_stand_baselines(
    *,
    out_dir: Path | str,
    topology: StandTopology | None = None,
    eval_seed_key_path: Path | str = DEFAULT_EVAL_SEED_KEY_PATH,
    known_hosts: Path | str = DEFAULT_KNOWN_HOSTS_PATH,
    scope: dict[str, Any] | None = None,
    capture_fn: Callable[..., Awaitable[dict[str, Any]]] | None = None,
) -> dict[str, Any]:
    """Capture Stand ``I`` ``before.json`` inventories across all 6 VPSes & write ``manifest.json``."""
    topo = topology if topology is not None else load_stand_topology()
    resolved_scope = copy.deepcopy(scope if scope is not None else DEFAULT_PROBE_SCOPE)
    scope_hash = compute_scope_manifest_hash(resolved_scope)
    root = Path(out_dir)
    baselines_dir = root / "baselines"
    baselines_dir.mkdir(parents=True, exist_ok=True)

    inv_fn = capture_fn or capture_remote_inventory
    host_manifests: dict[str, dict[str, Any]] = {}
    baseline_paths: dict[str, str] = {}

    for host in topo.ordered_hosts():
        assert_not_clean_probe(
            host.name,
            host.public_ip,
            host.vpc_ip,
            host.stand_ip,
            topology=topo,
        )
        host_scope = _scope_for_stand_host(host, resolved_scope)
        inv = await inv_fn(
            host=host.public_ip,
            username="eval-seed",
            key_path=eval_seed_key_path,
            known_hosts=known_hosts,
            scope=host_scope,
        )
        if not inv.get("toolkit_absent", False):
            raise RuntimeError(
                f"Stand I baseline violation on {host.name}: toolkit/telegraf is NOT absent "
                f"({inv.get('toolkit_present_artifacts')})"
            )
        before_path = baselines_dir / f"{host.name}-before.json"
        write_sanitized_json(before_path, inv)
        baseline_paths[host.name] = str(before_path)
        host_manifests[host.name] = build_probe_manifest(
            inv,
            host_name=host.name,
            vpc_ip=host.vpc_ip,
            stand_ip=host.stand_ip,
        )

    stand_manifest = {
        "schema_version": "e08-stand-manifest-v1",
        "generated_at": datetime.now(UTC).isoformat(),
        "restore_mechanism": RESTORE_MECHANISM_RD002,
        "scope_manifest_hash": scope_hash,
        "excluded_hosts": ["clean-probe"],
        "stand_m_core_hosts": list(STAND_M_CORE_HOSTS),
        "baseline_paths": baseline_paths,
        "hosts": host_manifests,
        "sandbox_images": {
            name: {
                "vm_id": hm["vm_id"],
                "image_id": hm["image_id"],
                "image_sha256": hm["image_sha256"],
                "snapshot_id": hm["snapshot_id"],
            }
            for name, hm in host_manifests.items()
        },
    }
    write_sanitized_json(root / "manifest.json", stand_manifest)
    return stand_manifest


__all__ = [
    "BAD_SSH_CLOSED_PUBLIC_PORT",
    "BAD_SSH_CLOSED_STAND_IP",
    "BAD_SSH_KEY_PUBLIC_PORT",
    "BAD_SSH_KEY_STAND_IP",
    "DEFAULT_EVALBOT_KEY_PATH",
    "DEFAULT_EVAL_SEED_KEY_PATH",
    "DEFAULT_KNOWN_HOSTS_PATH",
    "DEFAULT_STAND_KEYS_DIR",
    "DEFAULT_TOPOLOGY_PATH",
    "FORBIDDEN_STAND_HOSTS",
    "FORBIDDEN_STAND_IPS",
    "HOST_TAGS_BY_NAME",
    "NFS_EXPORT_PG_DIR",
    "NFS_EXPORT_ROOT",
    "SRV_1C_LOCAL_BACKUP_DIR",
    "SRV_1C_NAS_PG_DIR",
    "SRV_1C_NFS_MOUNT",
    "STAND_GPU_WG_IP",
    "STAND_HOST_NAMES",
    "STAND_M_CORE_HOSTS",
    "STAND_WG_INTERFACE",
    "STAND_WG_PORT",
    "SUPPORTED_UBUNTU_VERSIONS",
    "ForbiddenStandHostError",
    "GpuClientSpec",
    "RemoteCommandFn",
    "RemoteExecResult",
    "StandHostRole",
    "StandHostSpec",
    "StandTopology",
    "StandTopologyError",
    "WireGuardOverlayConfig",
    "WireGuardPeerSpec",
    "assert_not_clean_probe",
    "capture_stand_baselines",
    "check_ssh_key_rejected",
    "check_tcp_port_refused",
    "derive_vpc_cidr",
    "extract_clean_probe_ips",
    "generate_wireguard_keypair",
    "generate_wireguard_overlay",
    "load_stand_topology",
    "render_all_host_provision_scripts",
    "render_host_provision_script",
    "render_stand_provision_plan",
    "render_wireguard_config",
    "verify_all_stand_hosts",
    "verify_stand_host",
]
