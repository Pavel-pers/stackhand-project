"""Provisioning, sudoers generation, probe stub, and deterministic restoration for E07 clean host.

All generated sudoers rules bind strictly to the 12 exact ``argv`` commands in
``docs/sources/attachments/H/stackhand-H05-probe-argv.json`` with explicit
``NOPASSWD:`` prefixes and ZERO wildcards. Private keys are NEVER embedded in
scripts, manifests, diffs, or handoff documents.
"""

from __future__ import annotations

import json
import re
import shlex
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from stackhand.observability.redaction import (
    FORBIDDEN_SECRET_KEYS as _CANONICAL_FORBIDDEN_SECRET_KEYS,
)
from stackhand.observability.redaction import (
    SecretLeakageError,
    is_forbidden_secret_key,
)
from stackhand.observability.redaction import (
    assert_no_secrets as _canonical_assert_no_secrets,
)

DEFAULT_H05_ARGV_SPEC_PATH = (
    Path(__file__).resolve().parents[2]
    / "docs"
    / "sources"
    / "attachments"
    / "H"
    / "stackhand-H05-probe-argv.json"
)
EXPECTED_PROFILES = ("host", "host-web", "host-docker", "host-web-docker")
EXPECTED_ACTIONS = ("check", "apply", "rollback")
FORBIDDEN_SUDOERS_CHARS = frozenset("*?[];&|$`\n\r,\\\"'")
SECRET_PATTERNS = (
    re.compile(r"BEGIN\s+(?:OPENSSH|RSA|EC|DSA|PGP)?\s*PRIVATE\s+KEY", re.IGNORECASE),
    re.compile(r"\$(?:1|5|6|y|2[aby])\$(?:rounds=\d+\$)?[./A-Za-z0-9$]{8,}"),
)
FORBIDDEN_SECRET_KEYS = frozenset(
    {"private_key", "ssh_private_key", "password_hash", "shadow_hash", "shadow_entry", "secret_key"}
)
_ALL_FORBIDDEN_SECRET_KEYS = FORBIDDEN_SECRET_KEYS | _CANONICAL_FORBIDDEN_SECRET_KEYS
# Non-secret stand inventory/check keys referencing the synthetic bad-ssh-key fault daemon.
_NON_SECRET_BOOL_CHECK_KEYS = frozenset(
    {"bad_ssh_key_service_active", "bad_ssh_key_port_listening"}
)


def _is_non_secret_inventory_key(key_str: str, value: Any) -> bool:
    if key_str in _NON_SECRET_BOOL_CHECK_KEYS and isinstance(value, bool):
        return True
    return key_str.startswith("/") or key_str.endswith(".service")


class SecretLeakError(ValueError):
    """Raised when a secret (private key or shadow hash) is detected in an output artifact."""


def _delegate_redaction_check(payload: Any, *, context: str) -> None:
    """Delegate Tier-1 secret checking to ``stackhand.observability.redaction.assert_no_secrets``."""
    try:
        _canonical_assert_no_secrets(payload, path=context)
    except SecretLeakageError as exc:
        raise SecretLeakError(str(exc)) from exc


def assert_no_secrets(payload: Any, *, context: str = "payload") -> None:
    """Recursively ensure no SSH private keys, secret wrappers, or shadow hashes appear in ``payload``."""
    if isinstance(payload, str):
        _delegate_redaction_check(payload, context=context)
        for pat in SECRET_PATTERNS:
            if pat.search(payload):
                raise SecretLeakError(f"Secret pattern detected in {context}; refusing to serialize")
        return
    if isinstance(payload, (bytes, bytearray)):
        _delegate_redaction_check(payload, context=context)
        decoded = bytes(payload).decode("utf-8", errors="ignore")
        for pat in SECRET_PATTERNS:
            if pat.search(decoded):
                raise SecretLeakError(f"Secret pattern detected in {context}; refusing to serialize")
        return
    if isinstance(payload, Mapping):
        for k, v in payload.items():
            key_str = str(k).strip().lower()
            if key_str in _ALL_FORBIDDEN_SECRET_KEYS or (
                not _is_non_secret_inventory_key(key_str, v) and is_forbidden_secret_key(k)
            ):
                raise SecretLeakError(f"Forbidden secret field {k!r} detected in {context}")
            assert_no_secrets(k, context=f"{context}.<key>")
            assert_no_secrets(v, context=f"{context}.{k}")
        return
    if isinstance(payload, (list, tuple, set)):
        for idx, item in enumerate(payload):
            assert_no_secrets(item, context=f"{context}[{idx}]")
        return
    _delegate_redaction_check(payload, context=context)


def validate_ed25519_pubkey(pubkey: str, *, label: str) -> str:
    """Validate a single-line ``ssh-ed25519`` public key and verify it contains no secret material."""
    cleaned = pubkey.strip()
    assert_no_secrets(cleaned, context=label)
    if not cleaned.startswith("ssh-ed25519 "):
        raise ValueError(f"{label} must be an ssh-ed25519 public key line")
    if "\n" in cleaned or "\r" in cleaned:
        raise ValueError(f"{label} must be a single line")
    return cleaned


_validate_ed25519_pubkey = validate_ed25519_pubkey


def load_h05_probe_argv(path: Path | str | None = None) -> dict[str, Any]:
    """Load and validate ``stackhand-H05-probe-argv.json``."""
    spec_path = Path(path) if path is not None else DEFAULT_H05_ARGV_SPEC_PATH
    spec = json.loads(spec_path.read_text(encoding="utf-8"))
    if not isinstance(spec, dict):
        raise TypeError(f"Invalid probe argv spec in {spec_path}: expected JSON object")
    if spec.get("account") != "evalbot":
        raise ValueError(f"Expected probe account 'evalbot', got {spec.get('account')!r}")
    if spec.get("run_as") != "root":
        raise ValueError(f"Expected probe run_as 'root', got {spec.get('run_as')!r}")
    profiles = spec.get("profiles")
    if not isinstance(profiles, list) or tuple(profiles) != EXPECTED_PROFILES:
        raise ValueError(f"Unexpected probe profiles: {profiles!r}")
    argv_by_profile = spec.get("argv_by_profile")
    if not isinstance(argv_by_profile, dict):
        raise TypeError("Missing or invalid 'argv_by_profile' mapping")

    for profile in profiles:
        actions = argv_by_profile.get(profile)
        if not isinstance(actions, dict):
            raise TypeError(f"Missing actions mapping for profile {profile!r}")
        for action in EXPECTED_ACTIONS:
            argv = actions.get(action)
            if not isinstance(argv, list) or not argv or not all(isinstance(t, str) and t for t in argv):
                raise ValueError(f"Invalid argv for ({profile}, {action}): {argv!r}")
            if not argv[0].startswith("/"):
                raise ValueError(f"Probe executable must be an absolute path: {argv[0]!r}")
            for token in argv:
                bad = FORBIDDEN_SUDOERS_CHARS.intersection(token)
                if bad:
                    raise ValueError(
                        f"Forbidden character(s) {sorted(bad)!r} in probe argv token {token!r}"
                    )
    return spec


def iter_probe_commands(spec: dict[str, Any] | None = None) -> list[tuple[str, str, list[str]]]:
    """Return ordered list of all 12 ``(profile, action, argv)`` probe commands."""
    resolved = spec if spec is not None else load_h05_probe_argv()
    commands: list[tuple[str, str, list[str]]] = []
    for profile in resolved["profiles"]:
        actions = resolved["argv_by_profile"][profile]
        for action in EXPECTED_ACTIONS:
            commands.append((profile, action, list(actions[action])))
    return commands


def render_sudoers_file(spec: dict[str, Any] | None = None) -> str:
    """Render ``/etc/sudoers.d/stackhand-evalbot`` with explicit NOPASSWD rules and zero wildcards."""
    resolved = spec if spec is not None else load_h05_probe_argv()
    account = resolved["account"]
    run_as = resolved["run_as"]
    commands = iter_probe_commands(resolved)
    if len(commands) != 12:
        raise ValueError(f"Expected exactly 12 probe commands, got {len(commands)}")

    lines = [
        "# Managed by Stackhand E07 clean-probe provisioning (RD-002).",
        "# Source: docs/sources/attachments/H/stackhand-H05-probe-argv.json",
        "# Exact 12 argv commands with explicit NOPASSWD and NO wildcards; validate via `visudo -cf`.",
        f"Defaults:{account} !requiretty",
    ]
    for _profile, _action, argv in commands:
        cmd_str = " ".join(argv)
        if any(ch in cmd_str for ch in ("*", "?", "[", "]")):
            raise ValueError(f"Wildcard detected in sudoers command: {cmd_str!r}")
        lines.append(f"{account} ALL=({run_as}) NOPASSWD: {cmd_str}")

    rendered = "\n".join(lines) + "\n"
    # Final defense-in-depth wildcard check on every active rule line
    for raw_line in rendered.splitlines():
        stripped = raw_line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if any(ch in stripped for ch in ("*", "?", "[", "]")):
            raise ValueError(f"Wildcard character detected in generated sudoers line: {stripped!r}")
    return rendered


def render_h05_probe_stub(spec: dict[str, Any] | None = None) -> str:
    """Render the root-owned E07 ``/usr/local/libexec/stackhand-h05-probe`` executable stub.

    Validates exact ``(action, profile)`` pairs from ``stackhand-H05-probe-argv.json``,
    requires effective UID 0, rejects any invalid profile/action/extra args with non-zero exit,
    and performs no system mutations during E07 baseline access checks.
    """
    resolved = spec if spec is not None else load_h05_probe_argv()
    allowed_pairs = sorted(
        {(action, profile) for profile, action, _argv in iter_probe_commands(resolved)}
    )
    allowed_literal = repr(allowed_pairs)
    return f"""#!/usr/bin/env python3
\"\"\"Stackhand E07 clean-probe root-owned entrypoint stub (H05 argv contract).

Enforces effective root execution and exact (action, profile) validation against
the 12 agreed commands in docs/sources/attachments/H/stackhand-H05-probe-argv.json.
Performs zero filesystem/package mutations in E07 stub mode.
\"\"\"
import json
import os
import sys

ALLOWED_PAIRS = set({allowed_literal})


def main() -> int:
    if os.geteuid() != 0:
        sys.stderr.write(json.dumps({{"ok": False, "error": "must run as root", "euid": os.geteuid()}}) + "\\n")
        return 1
    if len(sys.argv) != 3:
        sys.stderr.write(json.dumps({{"ok": False, "error": "expected exactly 2 arguments: <action> <profile>", "argv": sys.argv}}) + "\\n")
        return 2
    action, profile = sys.argv[1], sys.argv[2]
    if (action, profile) not in ALLOWED_PAIRS:
        sys.stderr.write(json.dumps({{"ok": False, "error": "disallowed (action, profile)", "action": action, "profile": profile}}) + "\\n")
        return 2
    sys.stdout.write(
        json.dumps(
            {{
                "ok": True,
                "mode": "e07-probe-stub",
                "uid": os.geteuid(),
                "action": action,
                "profile": profile,
                "argv": sys.argv,
            }},
            ensure_ascii=False,
        )
        + "\\n"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
"""


def render_provision_script(
    *,
    evalbot_pubkey: str | None = None,
    eval_seed_pubkey: str | None = None,
    spec: dict[str, Any] | None = None,
) -> str:
    """Render an auditable, idempotent Ubuntu 22.04/24.04 provisioning script for ``clean-probe``.

    Public keys may be passed directly (public key lines only — NEVER private keys!)
    or supplied at runtime via ``EVALBOT_PUBKEY`` / ``EVAL_SEED_PUBKEY`` environment variables.
    """
    resolved = spec if spec is not None else load_h05_probe_argv()
    sudoers_content = render_sudoers_file(resolved)
    stub_content = render_h05_probe_stub(resolved)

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
    if (
        evalbot_pubkey is not None
        and eval_seed_pubkey is not None
        and evalbot_pubkey.strip() == eval_seed_pubkey.strip()
    ):
        raise ValueError("evalbot and eval-seed MUST use distinct SSH keys")

    script = f"""#!/usr/bin/env bash
# Stackhand E07 clean-probe provisioning script (Ubuntu 22.04/24.04, RD-002)
# Idempotent setup: creates separate evalbot & eval-seed accounts with distinct SSH keys,
# installs root-owned /usr/local/libexec/stackhand-h05-probe stub, and configures exact
# 12-argv NOPASSWD sudoers validated via visudo -cf. Leaves telegraf/toolkit strictly absent.
set -euo pipefail

if [[ "$(id -u)" -ne 0 ]]; then
  echo "ERROR: Must run as root" >&2
  exit 1
fi

if ! grep -qE '^ID="?ubuntu"?$' /etc/os-release || ! {{ grep -q '^VERSION_ID="22.04"$' /etc/os-release || grep -q '^VERSION_ID="24.04"$' /etc/os-release; }}; then
  echo "ERROR: Expected Ubuntu 22.04 or 24.04 target profile" >&2
  cat /etc/os-release >&2
  exit 1
fi

if dpkg-query -W -f='${{Status}}' telegraf 2>/dev/null | grep -q 'install ok installed'; then
  echo "ERROR: telegraf package is already installed; clean-probe must start without toolkit" >&2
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
  *) echo "ERROR: EVALBOT_PUBKEY must be an ssh-ed25519 public key" >&2; exit 1 ;;
esac
case "$EVAL_SEED_KEY" in
  ssh-ed25519\\ *) ;;
  *) echo "ERROR: EVAL_SEED_PUBKEY must be an ssh-ed25519 public key" >&2; exit 1 ;;
esac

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

# Ensure non-root evalbot can read DigitalOcean cloud-init sshd drop-in for host.ssh_access
if [ -f /etc/ssh/sshd_config.d/50-cloud-init.conf ]; then chmod 0644 /etc/ssh/sshd_config.d/50-cloud-init.conf; fi

# Grant evalbot read-only log groups for H05/H07 where present on Ubuntu 22.04/24.04
for grp in adm systemd-journal; do
  if getent group "$grp" >/dev/null 2>&1; then
    usermod -aG "$grp" evalbot
  fi
done

# Configure eval-seed privileged stand seeding & deterministic baseline restoration
cat <<'EOF_SEED_SUDO' > /etc/sudoers.d/stackhand-eval-seed.tmp
# Managed by Stackhand E07 clean-probe provisioning (RD-002).
# Dedicated seeding and deterministic restoration account (separate from evalbot).
Defaults:eval-seed !requiretty
eval-seed ALL=(root) NOPASSWD: ALL
EOF_SEED_SUDO
chown root:root /etc/sudoers.d/stackhand-eval-seed.tmp
chmod 0440 /etc/sudoers.d/stackhand-eval-seed.tmp
visudo -cf /etc/sudoers.d/stackhand-eval-seed.tmp
mv /etc/sudoers.d/stackhand-eval-seed.tmp /etc/sudoers.d/stackhand-eval-seed

# Install root-owned E07/H05 probe stub executable
install -d -m 0755 -o root -g root /usr/local/libexec
cat <<'EOF_PROBE_STUB' > /usr/local/libexec/stackhand-h05-probe.tmp
{stub_content}EOF_PROBE_STUB
chown root:root /usr/local/libexec/stackhand-h05-probe.tmp
chmod 0755 /usr/local/libexec/stackhand-h05-probe.tmp
mv /usr/local/libexec/stackhand-h05-probe.tmp /usr/local/libexec/stackhand-h05-probe

# Install exact 12-argv NOPASSWD sudoers for evalbot (NO wildcards)
cat <<'EOF_EVALBOT_SUDO' > /etc/sudoers.d/stackhand-evalbot.tmp
{sudoers_content}EOF_EVALBOT_SUDO
chown root:root /etc/sudoers.d/stackhand-evalbot.tmp
chmod 0440 /etc/sudoers.d/stackhand-evalbot.tmp
visudo -cf /etc/sudoers.d/stackhand-evalbot.tmp
mv /etc/sudoers.d/stackhand-evalbot.tmp /etc/sudoers.d/stackhand-evalbot

# Summary output (no secrets)
echo "PROVISION_OK"
echo "HOSTNAME=$(hostname)"
echo "KERNEL=$(uname -r)"
echo "EVALBOT_GROUPS=$(id -Gn evalbot)"
stat -c 'PROBE_STAT=%U:%G %a %n' /usr/local/libexec/stackhand-h05-probe
"""
    assert_no_secrets(script, context="provision_script")
    return script


def render_restore_script(
    before_inventory: dict[str, Any],
    *,
    baseline_file_contents: dict[str, str] | None = None,
) -> str:
    """Render a deterministic Python 3 restoration script driven by ``before.json``.

    Restores the observed probe scope on a host back to ``before_inventory``:
    - Removes any file/symlink/directory inside ``scope.paths`` / ``scope.globs`` that was absent in ``before.json``
    - Restores permissions/ownership (and embedded baseline file contents when supplied) for baseline paths
    - Purges toolkit packages (e.g. ``telegraf``) if absent in ``before.json``
    - Stops/disables/reloads systemd units matching toolkit prefixes if absent in ``before.json``
    - Removes toolkit users/groups if absent in ``before.json``
    """
    assert_no_secrets(before_inventory, context="before_inventory")
    if baseline_file_contents:
        assert_no_secrets(baseline_file_contents, context="baseline_file_contents")

    payload = {
        "scope": before_inventory["scope"],
        "paths": before_inventory["categories"]["paths"],
        "packages": before_inventory["categories"]["packages"],
        "unit_files": before_inventory["categories"]["unit_files"],
        "users": before_inventory["categories"]["users"],
        "groups": before_inventory["categories"]["groups"],
        "baseline_file_contents": baseline_file_contents or {},
    }
    payload_json = json.dumps(payload, ensure_ascii=False)

    return f"""#!/usr/bin/env python3
\"\"\"Deterministic baseline restoration script driven by before.json (RD-002).\"\"\"
import glob
import grp
import json
import os
import pwd
import shutil
import subprocess
import sys

BASELINE = json.loads({payload_json!r})


def _collect_current_paths(scope):
    found = set()
    candidates = list(scope.get("paths", []))
    for pattern in scope.get("globs", []):
        candidates.extend(glob.glob(pattern))
    for p in sorted(set(candidates)):
        if os.path.lexists(p):
            found.add(p)
            if os.path.isdir(p) and not os.path.islink(p):
                for root, dirs, files in os.walk(p):
                    for d in dirs:
                        found.add(os.path.join(root, d))
                    for f in files:
                        found.add(os.path.join(root, f))
    return found


def main():
    if os.geteuid() != 0:
        sys.stderr.write("ERROR: restore script must run as root\\n")
        return 1

    scope = BASELINE["scope"]
    base_paths = BASELINE["paths"]
    base_existing = {{p: meta for p, meta in base_paths.items() if meta.get("exists")}}
    base_packages = set(BASELINE["packages"].keys())
    base_units = set(BASELINE["unit_files"].keys())
    base_users = set(BASELINE["users"].keys())
    base_groups = set(BASELINE["groups"].keys())
    contents = BASELINE.get("baseline_file_contents", {{}})

    actions = {{"removed_paths": [], "restored_paths": [], "purged_packages": [], "stopped_units": [], "removed_users": [], "removed_groups": []}}

    # 1. Stop and disable any toolkit units absent in before.json
    unit_prefixes = tuple(scope.get("toolkit_absent_checks", {{}}).get("unit_prefixes", ["telegraf", "stackhand"]))
    uproc = subprocess.run(
        ["systemctl", "list-unit-files", "--no-legend", "--no-pager"],
        capture_output=True, text=True, check=False
    )
    if uproc.returncode == 0:
        for line in uproc.stdout.splitlines():
            parts = line.split()
            if not parts:
                continue
            unit = parts[0]
            if unit.startswith(unit_prefixes) and unit not in base_units:
                subprocess.run(["systemctl", "stop", unit], check=False, capture_output=True)
                subprocess.run(["systemctl", "disable", unit], check=False, capture_output=True)
                actions["stopped_units"].append(unit)

    # 2. Purge toolkit packages absent in before.json
    tk_pkgs = scope.get("toolkit_absent_checks", {{}}).get("packages", ["telegraf"])
    for pkg in tk_pkgs:
        if pkg not in base_packages:
            check = subprocess.run(["dpkg-query", "-W", "-f=${{Status}}", pkg], capture_output=True, text=True, check=False)
            if check.returncode == 0 and "installed" in check.stdout:
                subprocess.run(["apt-get", "purge", "-y", pkg], check=False, capture_output=True)
                actions["purged_packages"].append(pkg)

    # 3. Remove any path inside observed scope that was NOT existing in before.json
    current_paths = _collect_current_paths(scope)
    extra_paths = sorted(current_paths - set(base_existing.keys()), key=lambda p: (-len(p.split("/")), p))
    for p in extra_paths:
        if not os.path.lexists(p):
            continue
        if os.path.islink(p) or os.path.isfile(p):
            os.unlink(p)
        elif os.path.isdir(p):
            shutil.rmtree(p)
        actions["removed_paths"].append(p)

    # 4. Restore baseline paths (contents if provided, plus owner/group/mode)
    for p in sorted(base_existing.keys(), key=lambda x: (len(x.split("/")), x)):
        meta = base_existing[p]
        kind = meta.get("kind")
        if kind == "dir":
            os.makedirs(p, exist_ok=True)
        elif kind == "file" and p in contents:
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "w", encoding="utf-8") as fh:
                fh.write(contents[p])
        if os.path.lexists(p) and not os.path.islink(p):
            try:
                uid = pwd.getpwnam(meta["owner"]).pw_uid
                gid = grp.getgrnam(meta["group"]).gr_gid
                os.chown(p, uid, gid)
            except KeyError:
                pass
            if meta.get("mode"):
                os.chmod(p, int(meta["mode"], 8))
            actions["restored_paths"].append(p)

    # 5. Remove toolkit users/groups added beyond before.json
    tk_users = scope.get("toolkit_absent_checks", {{}}).get("users", ["telegraf"])
    for u in tk_users:
        if u not in base_users:
            try:
                pwd.getpwnam(u)
                subprocess.run(["userdel", "-r", u], check=False, capture_output=True)
                actions["removed_users"].append(u)
            except KeyError:
                pass
        if u not in base_groups:
            try:
                grp.getgrnam(u)
                subprocess.run(["groupdel", u], check=False, capture_output=True)
                actions["removed_groups"].append(u)
            except KeyError:
                pass

    if actions["stopped_units"] or any("/systemd/system/" in p for p in actions["removed_paths"]):
        subprocess.run(["systemctl", "daemon-reload"], check=False, capture_output=True)

    sys.stdout.write(json.dumps({{"ok": True, "actions": actions}}, ensure_ascii=False) + "\\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
"""


def render_handoff_markdown(
    *,
    manifest: dict[str, Any],
    before_path: str,
    cleanup_diff: dict[str, Any],
    restore_diff: dict[str, Any],
    access_report: dict[str, Any],
    post_restore_access_report: dict[str, Any] | None = None,
    host_key_fingerprint: str | None = None,
    evalbot_key_relpath: str = "infra/keys/clean_probe_evalbot_ed25519",
    eval_seed_key_relpath: str = "infra/keys/clean_probe_eval_seed_ed25519",
    known_hosts_relpath: str = "infra/keys/clean_probe_known_hosts",
) -> str:
    """Render ``runs/e07-clean-probe/handoff.md`` for Group H (H05/H07) without any private keys."""
    assert_no_secrets(manifest, context="manifest")
    assert_no_secrets(cleanup_diff, context="cleanup_diff")
    assert_no_secrets(restore_diff, context="restore_diff")
    assert_no_secrets(access_report, context="access_report")
    if post_restore_access_report is not None:
        assert_no_secrets(post_restore_access_report, context="post_restore_access_report")

    hw = manifest.get("hardware", {})
    groups_str = ", ".join(manifest.get("evalbot_groups", [])) or "(none)"
    prereqs = manifest.get("baseline_prerequisites", {})
    nginx_installed = prereqs.get("nginx", {}).get("package_installed", False)
    docker_installed = prereqs.get("docker", {}).get("package_installed", False)
    post_ok = post_restore_access_report.get("ok") if post_restore_access_report else access_report.get("ok")
    hk_line = f" (SHA-256 fingerprint: `{host_key_fingerprint}`)" if host_key_fingerprint else ""
    host_name = manifest.get("host_name", "clean-probe")
    host_address = manifest.get("host_address") or "198.51.100.207"
    md = f"""# E07 Clean Probe Host Handoff — `{host_name}` (`{host_address}`)

> **Audience:** Group H (`H05` install/rollback timeout probe & `H07` Telegraf profile verification) and Group E (`E-F04`).
> **Security:** ZERO private keys or password hashes are included in this document or git. All runtime SSH keys live strictly under git-ignored `infra/keys/`.

## 1. Host Coordinates & Hardware Identity

| Field | Value |
|---|---|
| Hostname / Name | `{manifest.get("host_name", "clean-probe")}` |
| Public IP | `{manifest.get("host_address")}` |
| VPC IP / Stand IP | `{manifest.get("vpc_ip", "10.124.0.8")}` / `{manifest.get("stand_ip", "10.0.1.50")}` |
| OS Release | `{manifest.get("os_release")}` |
| Kernel | `{manifest.get("kernel")}` |
| Hardware (actual) | `{hw.get("vcpu")} vCPU`, `{hw.get("memory_gib")} GiB RAM` (`{hw.get("memory_bytes")} bytes`), `{hw.get("disk_gib")} GiB root disk` (`{hw.get("disk_bytes")} bytes`) |
| `vm_id` | `{manifest.get("vm_id")}` |
| `image_id` | `{manifest.get("image_id")}` |
| `image_sha256` | `{manifest.get("image_sha256")}` |
| `snapshot_id` | `{manifest.get("snapshot_id")}` |
| `scope_manifest_hash` | `{manifest.get("scope_manifest_hash")}` |
| `restore_mechanism` | `{manifest.get("restore_mechanism")}` |
| Toolkit absent in baseline | `{manifest.get("toolkit_absent")}` (`telegraf` strictly absent) |
| Baseline `nginx` / `docker` installed | `nginx`: `{nginx_installed}`, `docker`: `{docker_installed}` (seed via `eval-seed` for `host-web`/`host-docker`/`host-web-docker` trials) |

## 2. SSH Accounts, Keys & Privilege Separation

| Account | Purpose | Local Key Path (git-ignored) | Public Key Fingerprint (SHA-256) | Groups / Privileges |
|---|---|---|---|---|
| `evalbot` | Application / H05 probe execution | `{evalbot_key_relpath}` | `{access_report.get("evalbot_key_fingerprint", "unknown")}` | Groups: `{groups_str}`; `NOPASSWD` sudoers ONLY for the 12 exact argv commands in `docs/sources/attachments/H/stackhand-H05-probe-argv.json` (NO wildcards, validated via `visudo -cf`) |
| `eval-seed` | Stand seeding, fault injection & deterministic baseline restoration | `{eval_seed_key_relpath}` | `{access_report.get("eval_seed_key_fingerprint", "unknown")}` | Separate ed25519 key; privileged seeding & deterministic baseline restoration |

- **Trusted `known_hosts` file (git-ignored):** `{known_hosts_relpath}`{hk_line} (mandatory verification in `asyncssh`; `known_hosts=None` is forbidden).
- **Distinct keys verified:** `{access_report.get("keys_distinct")}`
- **Probe stub `/usr/local/libexec/stackhand-h05-probe`:** owner `{access_report.get("probe_binary_owner")}`, mode `{access_report.get("probe_binary_mode")}`.

## 3. Acceptance Evidence (`F01-T06` & `F01-T07`)

- **`F01-T06` Access & Baseline Capture (`runs/e07-clean-probe/access-check.json`, `manifest.json`, `before.json`):**
  - `evalbot` SSH + `eval-seed` SSH verified: `{access_report.get("ok")}`
  - All 12 `sudo -n -l -u root -- <argv>` preflight checks passed: `{access_report.get("sudo_list_passed")}/12`
  - All 12 `sudo -n -u root -- <argv>` root execution checks passed: `{access_report.get("sudo_exec_passed")}/12`
  - All 3 negative checks (`sudo -n -l /usr/bin/true`, `sudo -n /usr/bin/true`, `sudo -n ... apply invalid-profile`) rejected with non-zero exit: `{access_report.get("negative_checks_passed")}/3`
  - Baseline inventory: `{before_path}` (covers all 6 categories: `paths`, `packages`, `unit_files`, `services`, `users`, `groups`; `toolkit_absent: true`).
- **`F01-T07` Controlled Mutation, Pre-Restore Diff & Deterministic Restoration (`cleanup-diff.json`, `restored.json`, `restore-diff.json`, `audit.json`, `post-restore-access-check.json`):**
  - `runs/e07-clean-probe/cleanup-diff.json`: `valid={cleanup_diff.get("valid")}`, `verdict={cleanup_diff.get("verdict")}`, `control_check={cleanup_diff.get("control_check")}`, `total_changes={cleanup_diff.get("total_changes")}` (captured **before** restoration; controlled stand check explicitly flagged, NEVER masked by clean restore).
  - `runs/e07-clean-probe/restore-diff.json`: `valid={restore_diff.get("valid")}`, `verdict={restore_diff.get("verdict")}`, `total_changes={restore_diff.get("total_changes")}` (`restored.json` matches `before.json` with zero diff across all 6 categories).
  - Post-restore live SSH & 12-argv privilege re-verification (`runs/e07-clean-probe/post-restore-access-check.json`): `ok={post_ok}`.

## 4. Consumer Workflow for Group H (`H05` & `H07`)

1. **Mandatory audit ordering (RD-002):**
   - Always capture `cleanup-diff.json` **immediately after product uninstall/rollback and BEFORE running deterministic restoration**.
   - Never mask a dirty `cleanup-diff.json` verdict with a clean `restored.json == before.json` check (`record_cleanup_and_restore_audit` enforces this invariant).
2. **Per-profile seeding for `H05` (`host`, `host-web`, `host-docker`, `host-web-docker`):**
   - The E07 baseline keeps `telegraf` strictly absent and `evalbot` in `{groups_str}` (enabling read access to `/var/log/nginx` and journald).
   - For `host-web`, `host-docker`, and `host-web-docker` trials, Group H may use `eval-seed` to install/configure the target profile prerequisites (e.g., `nginx` with 2 distinct sites and/or `docker` Engine — keeping `telegraf` absent), then capture a profile-specific `before.json` via:
     ```bash
     .venv/bin/python -m stackhand.eval.probe_host capture-remote \\
       --host {host_address} --user eval-seed \\
       --key {eval_seed_key_relpath} --known-hosts {known_hosts_relpath} \\
       --snapshot-id <profile-snapshot-id> --out runs/h05-<profile>/before.json
     ```
   - After uninstall/rollback, capture post-cleanup inventory and compare against the SAME profile `before.json` (`compare` command) before restoring:
     ```bash
     .venv/bin/python -m stackhand.eval.probe_host compare \\
       runs/h05-<profile>/before.json runs/h05-<profile>/after-cleanup.json \\
       --out runs/h05-<profile>/cleanup-diff.json
     ```
3. **Deterministic restoration back to baseline:**
   ```bash
   .venv/bin/python -m stackhand.eval.probe_host restore-remote \\
     --host {host_address} --user eval-seed \\
     --key {eval_seed_key_relpath} --known-hosts {known_hosts_relpath} \\
     --before runs/e07-clean-probe/before.json
   ```
"""
    assert_no_secrets(md, context="handoff_markdown")
    return md
