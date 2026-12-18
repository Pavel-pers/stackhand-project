"""Clean-host inventory, strict diff, audit, and SSH verification tooling (E07 / H05 / H07).

Supports:
- Local hermetic inventory capture (including sandboxed ``root_dir`` for ``F01-T05``)
- Remote Ubuntu 22.04/24.04 inventory capture over ``asyncssh`` with mandatory ``known_hosts`` verification
- Live privilege & key-separation verification matching H04/H05 preflight (``sudo -n -l``,
  ``sudo -n`` execution of all 12 exact argv commands, and negative checks)
- Strict identity-bound & completeness-checked comparison (rejecting foreign VM, image,
  snapshot, or scope manifest mismatches and incomplete inventories)
- Audit-preserving cleanup-before-restore recording (clean restore NEVER masks dirty cleanup)
"""

from __future__ import annotations

import argparse
import asyncio
import copy
import glob
import grp
import hashlib
import json
import os
import platform
import pwd
import shlex
import shutil
import stat
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import asyncssh

from stackhand.eval.probe_provisioning import (
    DEFAULT_H05_ARGV_SPEC_PATH,
    assert_no_secrets,
    iter_probe_commands,
    load_h05_probe_argv,
    render_h05_probe_stub,
    render_provision_script,
    render_restore_script,
    render_sudoers_file,
)

RESTORE_MECHANISM_RD002 = "deterministic-baseline-script-rd002"
REQUIRED_IDENTITY_FIELDS = (
    "vm_id",
    "image_id",
    "image_sha256",
    "snapshot_id",
    "scope_manifest_hash",
)
REQUIRED_CATEGORIES = ("paths", "packages", "unit_files", "services", "users", "groups")
REQUIRED_PATH_FILE_FIELDS = ("exists", "kind", "owner", "group", "mode", "size", "sha256")
REQUIRED_PATH_BASE_FIELDS = ("exists", "kind")

DEFAULT_PROBE_SCOPE: dict[str, Any] = {
    "version": "e07-h05-v1",
    "exclude_transient_unit_scopes": True,
    "paths": [
        "/etc/default/telegraf",
        "/etc/stackhand",
        "/etc/sudoers.d/stackhand-evalbot",
        "/etc/telegraf",
        "/usr/local/libexec/stackhand-h05-probe",
        "/var/lib/stackhand",
        "/var/log/stackhand",
        "/var/log/telegraf",
    ],
    "globs": [
        "/etc/apt/keyrings/influx*",
        "/etc/apt/sources.list.d/influx*",
        "/etc/systemd/system/stackhand*",
        "/etc/systemd/system/telegraf*",
        "/lib/systemd/system/telegraf*",
        "/usr/local/libexec/stackhand*",
        "/usr/share/keyrings/influx*",
    ],
    "categories": list(REQUIRED_CATEGORIES),
    "toolkit_absent_checks": {
        "paths": [
            "/etc/default/telegraf",
            "/etc/stackhand",
            "/etc/telegraf",
            "/var/lib/stackhand",
            "/var/log/stackhand",
            "/var/log/telegraf",
        ],
        "globs": [
            "/etc/apt/keyrings/influx*",
            "/etc/apt/sources.list.d/influx*",
            "/etc/systemd/system/stackhand*",
            "/etc/systemd/system/telegraf*",
            "/lib/systemd/system/telegraf*",
            "/usr/share/keyrings/influx*",
        ],
        "packages": ["telegraf"],
        "unit_prefixes": ["telegraf", "stackhand"],
        "users": ["telegraf"],
    },
}


def compute_scope_manifest_hash(scope: dict[str, Any]) -> str:
    """Return canonical SHA-256 hex digest of a probe scope manifest."""
    canonical = json.dumps(scope, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def write_sanitized_json(path: Path | str, payload: Any) -> Path:
    """Write JSON to ``path`` after verifying zero private keys or password hashes exist."""
    assert_no_secrets(payload, context=str(path))
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return target


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _owner_name(uid: int) -> str:
    try:
        return pwd.getpwuid(uid).pw_name
    except KeyError:
        return str(uid)


def _group_name(gid: int) -> str:
    try:
        return grp.getgrgid(gid).gr_name
    except KeyError:
        return str(gid)


def _inspect_single_path(fs_path: Path) -> dict[str, Any]:
    if not fs_path.exists() and not fs_path.is_symlink():
        return {
            "exists": False,
            "kind": "absent",
            "owner": None,
            "group": None,
            "mode": None,
            "size": None,
            "sha256": None,
            "symlink_target": None,
        }
    st = os.lstat(fs_path)
    mode_oct = f"{stat.S_IMODE(st.st_mode):04o}"
    owner = _owner_name(st.st_uid)
    group = _group_name(st.st_gid)
    if stat.S_ISLNK(st.st_mode):
        return {
            "exists": True,
            "kind": "symlink",
            "owner": owner,
            "group": group,
            "mode": mode_oct,
            "size": st.st_size,
            "sha256": None,
            "symlink_target": os.readlink(fs_path),
        }
    if stat.S_ISDIR(st.st_mode):
        return {
            "exists": True,
            "kind": "dir",
            "owner": owner,
            "group": group,
            "mode": mode_oct,
            "size": st.st_size,
            "sha256": None,
            "symlink_target": None,
        }
    if stat.S_ISREG(st.st_mode):
        return {
            "exists": True,
            "kind": "file",
            "owner": owner,
            "group": group,
            "mode": mode_oct,
            "size": st.st_size,
            "sha256": _sha256_file(fs_path),
            "symlink_target": None,
        }
    return {
        "exists": True,
        "kind": "other",
        "owner": owner,
        "group": group,
        "mode": mode_oct,
        "size": st.st_size,
        "sha256": None,
        "symlink_target": None,
    }


def _to_fs_path(logical_path: str, root_dir: Path | None) -> Path:
    if root_dir is None:
        return Path(logical_path)
    return root_dir / logical_path.lstrip("/")


def _to_logical_path(fs_path: Path, root_dir: Path | None) -> str:
    if root_dir is None:
        return fs_path.as_posix()
    rel = fs_path.relative_to(root_dir).as_posix()
    return "/" + rel.lstrip("/")


def _collect_local_paths(scope: dict[str, Any], root_dir: Path | None) -> dict[str, dict[str, Any]]:
    result: dict[str, dict[str, Any]] = {}
    candidate_logical: set[str] = set(scope.get("paths", []))

    for pattern in scope.get("globs", []):
        if root_dir is None:
            for match in glob.glob(pattern):
                candidate_logical.add(Path(match).as_posix())
        else:
            mapped_pattern = str(root_dir / pattern.lstrip("/"))
            for match in glob.glob(mapped_pattern):
                candidate_logical.add(_to_logical_path(Path(match), root_dir))

    for logical in sorted(candidate_logical):
        fs_path = _to_fs_path(logical, root_dir)
        entry = _inspect_single_path(fs_path)
        result[logical] = entry
        if entry["exists"] and entry["kind"] == "dir":
            for dirpath, dirnames, filenames in os.walk(fs_path):
                dirnames.sort()
                filenames.sort()
                cur = Path(dirpath)
                for name in dirnames + filenames:
                    child_fs = cur / name
                    child_logical = _to_logical_path(child_fs, root_dir)
                    if child_logical not in result:
                        result[child_logical] = _inspect_single_path(child_fs)

    return dict(sorted(result.items()))


def evaluate_toolkit_absent(
    categories: dict[str, Any], scope: dict[str, Any]
) -> tuple[bool, list[str]]:
    """Verify whether Stackhand/Telegraf toolkit artifacts are absent from captured categories."""
    checks = scope.get("toolkit_absent_checks", {})
    present: list[str] = []

    paths_map = categories.get("paths", {})
    for tk_path in checks.get("paths", []):
        entry = paths_map.get(tk_path)
        if isinstance(entry, dict) and entry.get("exists"):
            present.append(f"path:{tk_path}")

    # Check any path matching toolkit globs
    tk_globs = checks.get("globs", [])
    for path_key, entry in sorted(paths_map.items()):
        if not (isinstance(entry, dict) and entry.get("exists")):
            continue
        for pat in tk_globs:
            if Path(path_key).match(pat.lstrip("/")):
                marker = f"path:{path_key}"
                if marker not in present:
                    present.append(marker)

    packages_map = categories.get("packages", {})
    for pkg in checks.get("packages", []):
        if pkg in packages_map:
            present.append(f"package:{pkg}")

    unit_prefixes = tuple(checks.get("unit_prefixes", []))
    for unit_name in sorted(categories.get("unit_files", {})):
        if unit_name.startswith(unit_prefixes):
            present.append(f"unit_file:{unit_name}")
    for svc_name in sorted(categories.get("services", {})):
        if svc_name.startswith(unit_prefixes):
            present.append(f"service:{svc_name}")

    users_map = categories.get("users", {})
    for usr in checks.get("users", []):
        if usr in users_map:
            present.append(f"user:{usr}")

    return len(present) == 0, present


def capture_local_inventory(
    *,
    vm_id: str,
    image_id: str,
    image_sha256: str,
    snapshot_id: str,
    host_address: str = "127.0.0.1",
    root_dir: Path | str | None = None,
    scope: dict[str, Any] | None = None,
    os_release: str | None = None,
    kernel: str | None = None,
    hardware: dict[str, Any] | None = None,
    packages: dict[str, Any] | None = None,
    unit_files: dict[str, Any] | None = None,
    services: dict[str, Any] | None = None,
    users: dict[str, Any] | None = None,
    groups: dict[str, Any] | None = None,
    evalbot_groups: list[str] | None = None,
    restore_mechanism: str = RESTORE_MECHANISM_RD002,
) -> dict[str, Any]:
    """Capture a host inventory locally (optionally sandboxed inside ``root_dir`` for F01-T05)."""
    resolved_scope = copy.deepcopy(scope if scope is not None else DEFAULT_PROBE_SCOPE)
    scope_hash = compute_scope_manifest_hash(resolved_scope)
    resolved_root = Path(root_dir).resolve() if root_dir is not None else None

    disk_target = resolved_root if resolved_root is not None else Path("/")
    disk_usage = shutil.disk_usage(disk_target)
    resolved_hw = hardware or {
        "vcpu": os.cpu_count() or 1,
        "memory_bytes": 0,
        "memory_gib": 0.0,
        "disk_bytes": disk_usage.total,
        "disk_gib": round(disk_usage.total / (1024**3), 2),
    }

    paths_data = _collect_local_paths(resolved_scope, resolved_root)
    categories: dict[str, Any] = {
        "paths": paths_data,
        "packages": dict(sorted((packages or {}).items())),
        "unit_files": dict(sorted((unit_files or {}).items())),
        "services": dict(sorted((services or {}).items())),
        "users": dict(sorted((users or {}).items())),
        "groups": dict(sorted((groups or {}).items())),
    }

    # Ensure users category never holds password/shadow hashes
    for uname, umeta in categories["users"].items():
        if isinstance(umeta, dict):
            assert_no_secrets(umeta, context=f"users.{uname}")

    toolkit_absent, toolkit_present = evaluate_toolkit_absent(categories, resolved_scope)

    inventory = {
        "schema_version": "e07-inventory-v1",
        "captured_at": datetime.now(UTC).isoformat(),
        "host_address": host_address,
        "vm_id": vm_id,
        "image_id": image_id,
        "image_sha256": image_sha256,
        "snapshot_id": snapshot_id,
        "scope_manifest_hash": scope_hash,
        "restore_mechanism": restore_mechanism,
        "os_release": os_release or f"{platform.system()} {platform.release()}",
        "kernel": kernel or platform.release(),
        "hardware": resolved_hw,
        "evalbot_groups": sorted(evalbot_groups or []),
        "toolkit_absent": toolkit_absent,
        "toolkit_present_artifacts": toolkit_present,
        "scope": resolved_scope,
        "categories": categories,
    }
    assert_no_secrets(inventory, context="local_inventory")
    return inventory


def _validate_inventory_completeness(inv: Any, *, label: str) -> list[str]:
    reasons: list[str] = []
    if not isinstance(inv, dict):
        return [f"{label}: inventory must be a JSON object"]

    for field in REQUIRED_IDENTITY_FIELDS:
        val = inv.get(field)
        if not isinstance(val, str) or not val.strip():
            reasons.append(f"{label}: missing or empty required identity field '{field}'")

    cats = inv.get("categories")
    if not isinstance(cats, dict):
        reasons.append(f"{label}: missing required 'categories' object")
        return reasons

    for cat_name in REQUIRED_CATEGORIES:
        if cat_name not in cats or not isinstance(cats[cat_name], dict):
            reasons.append(f"{label}: missing or invalid required category '{cat_name}'")

    # Validate path entries completeness (owners, modes, hashes for regular files)
    paths_map = cats.get("paths")
    if isinstance(paths_map, dict):
        for pkey, entry in paths_map.items():
            if not isinstance(entry, dict):
                reasons.append(f"{label}: malformed path entry for '{pkey}'")
                continue
            for req in REQUIRED_PATH_BASE_FIELDS:
                if req not in entry:
                    reasons.append(f"{label}: path '{pkey}' missing required field '{req}'")
            if entry.get("exists") is True:
                req_fields = (
                    REQUIRED_PATH_FILE_FIELDS
                    if entry.get("kind") == "file"
                    else ("exists", "kind", "owner", "group", "mode")
                )
                for req in req_fields:
                    if entry.get(req) is None:
                        reasons.append(
                            f"{label}: existing path '{pkey}' missing required field '{req}'"
                        )

    return reasons


def _diff_mapping(before_map: dict[str, Any], after_map: dict[str, Any]) -> dict[str, Any]:
    added: dict[str, Any] = {}
    removed: dict[str, Any] = {}
    changed: dict[str, Any] = {}

    all_keys = sorted(set(before_map) | set(after_map))
    for key in all_keys:
        in_before = key in before_map
        in_after = key in after_map
        if not in_before and in_after:
            added[key] = after_map[key]
        elif in_before and not in_after:
            removed[key] = before_map[key]
        elif before_map[key] != after_map[key]:
            bval = before_map[key]
            aval = after_map[key]
            if isinstance(bval, dict) and isinstance(aval, dict):
                field_diffs: dict[str, Any] = {}
                for fkey in sorted(set(bval) | set(aval)):
                    if bval.get(fkey) != aval.get(fkey):
                        field_diffs[fkey] = {"before": bval.get(fkey), "after": aval.get(fkey)}
                changed[key] = field_diffs
            else:
                changed[key] = {"before": bval, "after": aval}

    return {"added": added, "removed": removed, "changed": changed}


def compare_inventories(
    before: dict[str, Any],
    after: dict[str, Any],
    *,
    control_check: bool = False,
) -> dict[str, Any]:
    """Compare ``before`` and ``after`` host inventories with strict identity & completeness checks.

    Returns ``valid=False`` (and ``clean=False``, ``verdict="invalid"``) whenever:
    - Any required identity field (``vm_id``, ``image_id``, ``image_sha256``, ``snapshot_id``,
      ``scope_manifest_hash``) is missing or mismatches between ``before`` and ``after``; OR
    - Any of the 6 required categories or required per-entry fields is missing/malformed.
    """
    assert_no_secrets(before, context="before_inventory")
    assert_no_secrets(after, context="after_inventory")

    invalid_reasons: list[str] = []
    invalid_reasons.extend(_validate_inventory_completeness(before, label="before"))
    invalid_reasons.extend(_validate_inventory_completeness(after, label="after"))

    # Identity binding check (even if other fields are incomplete, surface all mismatches)
    if isinstance(before, dict) and isinstance(after, dict):
        for field in REQUIRED_IDENTITY_FIELDS:
            bval = before.get(field)
            aval = after.get(field)
            if (
                isinstance(bval, str)
                and isinstance(aval, str)
                and bval.strip()
                and aval.strip()
                and bval != aval
            ):
                invalid_reasons.append(
                    f"identity mismatch on '{field}': before={bval!r} != after={aval!r}"
                )

    if invalid_reasons:
        return {
            "schema_version": "e07-diff-v1",
            "compared_at": datetime.now(UTC).isoformat(),
            "valid": False,
            "clean": False,
            "verdict": "invalid",
            "control_check": bool(control_check),
            "invalid_reasons": invalid_reasons,
            "total_changes": None,
            "identity": {
                "before": {f: before.get(f) for f in REQUIRED_IDENTITY_FIELDS}
                if isinstance(before, dict)
                else {},
                "after": {f: after.get(f) for f in REQUIRED_IDENTITY_FIELDS}
                if isinstance(after, dict)
                else {},
            },
            "changes_by_category": {},
        }

    changes_by_category: dict[str, Any] = {}
    total_changes = 0
    for cat_name in REQUIRED_CATEGORIES:
        cat_diff = _diff_mapping(before["categories"][cat_name], after["categories"][cat_name])
        cat_count = len(cat_diff["added"]) + len(cat_diff["removed"]) + len(cat_diff["changed"])
        total_changes += cat_count
        changes_by_category[cat_name] = {
            "change_count": cat_count,
            **cat_diff,
        }

    is_clean = total_changes == 0
    return {
        "schema_version": "e07-diff-v1",
        "compared_at": datetime.now(UTC).isoformat(),
        "valid": True,
        "clean": is_clean,
        "verdict": "clean" if is_clean else "dirty",
        "control_check": bool(control_check),
        "invalid_reasons": [],
        "total_changes": total_changes,
        "identity": {f: before[f] for f in REQUIRED_IDENTITY_FIELDS},
        "host_address": before.get("host_address"),
        "restore_mechanism": before.get("restore_mechanism", RESTORE_MECHANISM_RD002),
        "changes_by_category": changes_by_category,
    }


def record_cleanup_and_restore_audit(
    before: dict[str, Any],
    after_cleanup: dict[str, Any],
    after_restore: dict[str, Any],
    *,
    out_dir: Path | str,
    control_check: bool = False,
) -> dict[str, Any]:
    """Persist ``cleanup-diff.json`` BEFORE restoration verdict; clean restore NEVER masks dirty cleanup."""
    out_path = Path(out_dir)
    out_path.mkdir(parents=True, exist_ok=True)

    # Step 1: Capture and write cleanup-diff.json FIRST
    cleanup_diff = compare_inventories(before, after_cleanup, control_check=control_check)
    cleanup_diff_path = write_sanitized_json(out_path / "cleanup-diff.json", cleanup_diff)

    # Step 2: Persist restored.json and restore-diff.json separately
    restored_path = write_sanitized_json(out_path / "restored.json", after_restore)
    restore_diff = compare_inventories(before, after_restore, control_check=False)
    restore_diff_path = write_sanitized_json(out_path / "restore-diff.json", restore_diff)

    # Cleanup verdict is strictly derived from cleanup_diff and NEVER altered by restore_diff
    return {
        "cleanup_verdict": cleanup_diff["verdict"],
        "cleanup_valid": cleanup_diff["valid"],
        "cleanup_clean": cleanup_diff["clean"],
        "control_check": bool(control_check),
        "restore_verdict": restore_diff["verdict"],
        "restore_valid": restore_diff["valid"],
        "restore_clean": restore_diff["clean"],
        "artifacts": {
            "cleanup_diff": str(cleanup_diff_path),
            "restored": str(restored_path),
            "restore_diff": str(restore_diff_path),
        },
        "cleanup_diff": cleanup_diff,
        "restore_diff": restore_diff,
    }


def build_probe_manifest(
    before_inventory: dict[str, Any],
    *,
    host_name: str = "clean-probe",
    vpc_ip: str = "10.124.0.8",
    stand_ip: str = "10.0.1.50",
    access_report: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build ``manifest.json`` binding host resources, OS/kernel, VM/image/snapshot IDs, and scope."""
    assert_no_secrets(before_inventory, context="before_inventory")
    if access_report is not None:
        assert_no_secrets(access_report, context="access_report")

    packages = before_inventory.get("categories", {}).get("packages", {})
    services = before_inventory.get("categories", {}).get("services", {})
    unit_files = before_inventory.get("categories", {}).get("unit_files", {})
    baseline_prereqs = {
        "telegraf": {
            "package_installed": "telegraf" in packages,
            "unit_present": any(u.startswith("telegraf") for u in unit_files),
            "service_present": any(s.startswith("telegraf") for s in services),
        },
        "nginx": {
            "package_installed": "nginx" in packages or "nginx-core" in packages,
            "package_version": packages.get("nginx") or packages.get("nginx-core"),
            "service_state": services.get("nginx.service"),
        },
        "docker": {
            "package_installed": any(p in packages for p in ("docker.io", "docker-ce", "docker-ce-cli")),
            "package_version": packages.get("docker-ce") or packages.get("docker.io"),
            "service_state": services.get("docker.service"),
        },
    }

    manifest: dict[str, Any] = {
        "schema_version": "e07-manifest-v1",
        "generated_at": datetime.now(UTC).isoformat(),
        "host_name": host_name,
        "host_address": before_inventory["host_address"],
        "vpc_ip": vpc_ip,
        "stand_ip": stand_ip,
        "vm_id": before_inventory["vm_id"],
        "image_id": before_inventory["image_id"],
        "image_sha256": before_inventory["image_sha256"],
        "snapshot_id": before_inventory["snapshot_id"],
        "scope_manifest_hash": before_inventory["scope_manifest_hash"],
        "restore_mechanism": before_inventory.get("restore_mechanism", RESTORE_MECHANISM_RD002),
        "os_release": before_inventory["os_release"],
        "kernel": before_inventory["kernel"],
        "hardware": before_inventory["hardware"],
        "evalbot_groups": before_inventory.get("evalbot_groups", []),
        "toolkit_absent": before_inventory["toolkit_absent"],
        "baseline_prerequisites": baseline_prereqs,
        "scope": before_inventory["scope"],
    }
    if access_report is not None:
        manifest["access_verification"] = {
            "ok": access_report.get("ok"),
            "keys_distinct": access_report.get("keys_distinct"),
            "evalbot_key_fingerprint": access_report.get("evalbot_key_fingerprint"),
            "eval_seed_key_fingerprint": access_report.get("eval_seed_key_fingerprint"),
            "probe_binary_owner": access_report.get("probe_binary_owner"),
            "probe_binary_mode": access_report.get("probe_binary_mode"),
            "sudo_list_passed": access_report.get("sudo_list_passed"),
            "sudo_exec_passed": access_report.get("sudo_exec_passed"),
            "negative_checks_passed": access_report.get("negative_checks_passed"),
        }
    assert_no_secrets(manifest, context="probe_manifest")
    return manifest


# ---------------------------------------------------------------------------
# Remote AsyncSSH operations (mandatory known_hosts verification)
# ---------------------------------------------------------------------------

_REMOTE_COLLECTOR_SCRIPT = r"""
import glob
import grp
import hashlib
import json
import os
import pwd
import shutil
import stat
import subprocess
import sys

SCOPE = json.loads(sys.argv[1])


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def owner_name(uid):
    try:
        return pwd.getpwuid(uid).pw_name
    except KeyError:
        return str(uid)


def group_name(gid):
    try:
        return grp.getgrgid(gid).gr_name
    except KeyError:
        return str(gid)


def inspect_path(p):
    if not os.path.lexists(p):
        return {
            "exists": False,
            "kind": "absent",
            "owner": None,
            "group": None,
            "mode": None,
            "size": None,
            "sha256": None,
            "symlink_target": None,
        }
    st = os.lstat(p)
    mode_oct = "%04o" % stat.S_IMODE(st.st_mode)
    own = owner_name(st.st_uid)
    grp_n = group_name(st.st_gid)
    if stat.S_ISLNK(st.st_mode):
        return {
            "exists": True,
            "kind": "symlink",
            "owner": own,
            "group": grp_n,
            "mode": mode_oct,
            "size": st.st_size,
            "sha256": None,
            "symlink_target": os.readlink(p),
        }
    if stat.S_ISDIR(st.st_mode):
        return {
            "exists": True,
            "kind": "dir",
            "owner": own,
            "group": grp_n,
            "mode": mode_oct,
            "size": st.st_size,
            "sha256": None,
            "symlink_target": None,
        }
    if stat.S_ISREG(st.st_mode):
        return {
            "exists": True,
            "kind": "file",
            "owner": own,
            "group": grp_n,
            "mode": mode_oct,
            "size": st.st_size,
            "sha256": sha256_file(p),
            "symlink_target": None,
        }
    return {
        "exists": True,
        "kind": "other",
        "owner": own,
        "group": grp_n,
        "mode": mode_oct,
        "size": st.st_size,
        "sha256": None,
        "symlink_target": None,
    }


def collect_paths():
    out = {}
    candidates = set(SCOPE.get("paths", []))
    for pat in SCOPE.get("globs", []):
        for m in glob.glob(pat):
            candidates.add(m)
    for p in sorted(candidates):
        entry = inspect_path(p)
        out[p] = entry
        if entry["exists"] and entry["kind"] == "dir":
            for root, dirs, files in os.walk(p):
                dirs.sort()
                files.sort()
                for name in dirs + files:
                    child = os.path.join(root, name)
                    if child not in out:
                        out[child] = inspect_path(child)
    return dict(sorted(out.items()))


def collect_packages():
    proc = subprocess.run(
        ["dpkg-query", "-W", "-f=${Package}\t${Version}\t${Status}\n"],
        capture_output=True, text=True, check=False
    )
    pkgs = {}
    for line in proc.stdout.splitlines():
        parts = line.split("\t")
        if len(parts) == 3 and "install ok installed" in parts[2]:
            pkgs[parts[0]] = parts[1]
    return dict(sorted(pkgs.items()))


def collect_unit_files():
    proc = subprocess.run(
        ["systemctl", "list-unit-files", "--no-legend", "--no-pager"],
        capture_output=True, text=True, check=False
    )
    exclude_transient = bool(SCOPE.get("exclude_transient_unit_scopes", True))
    units = {}
    for line in proc.stdout.splitlines():
        parts = line.split()
        if len(parts) >= 2:
            unit_name, state = parts[0], parts[1]
            # Exclude ephemeral systemd PAM login scopes (e.g. session-20.scope transient)
            if exclude_transient and state == "transient" and unit_name.endswith(".scope"):
                continue
            units[unit_name] = state
    return dict(sorted(units.items()))


def collect_services():
    proc = subprocess.run(
        ["systemctl", "list-units", "--type=service", "--all", "--no-legend", "--no-pager", "--plain"],
        capture_output=True, text=True, check=False
    )
    svcs = {}
    for line in proc.stdout.splitlines():
        parts = line.split(None, 4)
        if len(parts) >= 4:
            svcs[parts[0]] = {"load": parts[1], "active": parts[2], "sub": parts[3]}
    return dict(sorted(svcs.items()))


def collect_users():
    # Strictly reads /etc/passwd via pwd.getpwall(); NEVER touches /etc/shadow
    users = {}
    for entry in pwd.getpwall():
        users[entry.pw_name] = {
            "uid": entry.pw_uid,
            "gid": entry.pw_gid,
            "home": entry.pw_dir,
            "shell": entry.pw_shell,
        }
    return dict(sorted(users.items()))


def collect_groups():
    groups = {}
    for entry in grp.getgrall():
        groups[entry.gr_name] = {
            "gid": entry.gr_gid,
            "members": sorted(entry.gr_mem),
        }
    return dict(sorted(groups.items()))


def read_text(path):
    try:
        with open(path, encoding="utf-8") as fh:
            return fh.read().strip()
    except OSError:
        return ""


def collect_host_meta():
    os_rel = {}
    for line in read_text("/etc/os-release").splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            os_rel[k] = v.strip('"')
    pretty_os = os_rel.get("PRETTY_NAME", "Ubuntu 22.04")
    kernel = os.uname().release
    vcpu = os.cpu_count() or 1
    mem_bytes = 0
    for line in read_text("/proc/meminfo").splitlines():
        if line.startswith("MemTotal:"):
            mem_bytes = int(line.split()[1]) * 1024
            break
    disk_bytes = shutil.disk_usage("/").total
    machine_id = read_text("/etc/machine-id")
    cloud_instance_id = read_text("/var/lib/cloud/data/instance-id")
    vm_id = f"do-{cloud_instance_id}-{machine_id[:12]}" if cloud_instance_id else f"host-{machine_id}"
    image_build = read_text("/etc/cloud/build.info")
    image_id = f"{os_rel.get('ID', 'ubuntu')}-{os_rel.get('VERSION_ID', '22.04')}-{kernel}"
    image_basis = json.dumps(
        {"os_release": os_rel, "kernel": kernel, "cloud_build_info": image_build},
        sort_keys=True,
    )
    image_sha256 = hashlib.sha256(image_basis.encode("utf-8")).hexdigest()
    evalbot_groups = []
    try:
        ev = pwd.getpwnam("evalbot")
        evalbot_groups.append(grp.getgrgid(ev.pw_gid).gr_name)
        for g in grp.getgrall():
            if "evalbot" in g.gr_mem and g.gr_name not in evalbot_groups:
                evalbot_groups.append(g.gr_name)
    except KeyError:
        pass
    return {
        "os_release": pretty_os,
        "kernel": kernel,
        "vm_id": vm_id,
        "image_id": image_id,
        "image_sha256": image_sha256,
        "evalbot_groups": sorted(evalbot_groups),
        "hardware": {
            "vcpu": vcpu,
            "memory_bytes": mem_bytes,
            "memory_gib": round(mem_bytes / (1024 ** 3), 2),
            "disk_bytes": disk_bytes,
            "disk_gib": round(disk_bytes / (1024 ** 3), 2),
        },
    }


result = {
    "meta": collect_host_meta(),
    "categories": {
        "paths": collect_paths(),
        "packages": collect_packages(),
        "unit_files": collect_unit_files(),
        "services": collect_services(),
        "users": collect_users(),
        "groups": collect_groups(),
    },
}
sys.stdout.write(json.dumps(result, ensure_ascii=False) + "\n")
"""


def _require_known_hosts(known_hosts: Path | str | None) -> str:
    if known_hosts is None:
        raise ValueError("Mandatory known_hosts file path is required; known_hosts=None is forbidden.")
    kh_path = Path(known_hosts)
    if not kh_path.is_file() or kh_path.stat().st_size == 0:
        raise FileNotFoundError(f"Trusted known_hosts file does not exist or is empty: {kh_path}")
    return str(kh_path)


def _key_fingerprint(key_path: Path | str) -> str:
    kp = Path(key_path)
    if not kp.is_file():
        raise FileNotFoundError(f"SSH key file not found: {kp}")
    pub_candidate = Path(f"{kp}.pub")
    if pub_candidate.is_file():
        pub = asyncssh.read_public_key(str(pub_candidate))
        return pub.get_fingerprint("sha256")
    priv = asyncssh.read_private_key(str(kp))
    return priv.get_fingerprint("sha256")


def _as_text(stream: str | bytes | None) -> str:
    """Narrow ``asyncssh`` stdout/stderr (``str | bytes | None``) safely to ``str``."""
    if stream is None:
        return ""
    if isinstance(stream, bytes):
        return stream.decode("utf-8", errors="replace")
    return stream


async def capture_remote_inventory(
    *,
    host: str,
    username: str,
    key_path: Path | str,
    known_hosts: Path | str,
    port: int = 22,
    scope: dict[str, Any] | None = None,
    snapshot_id: str | None = None,
    use_sudo: bool = True,
    connect_timeout: float = 15.0,
) -> dict[str, Any]:
    """Capture full 6-category host inventory remotely via ``asyncssh`` with ``known_hosts`` verification."""
    kh = _require_known_hosts(known_hosts)
    resolved_scope = copy.deepcopy(scope if scope is not None else DEFAULT_PROBE_SCOPE)
    scope_hash = compute_scope_manifest_hash(resolved_scope)
    scope_json = json.dumps(resolved_scope, ensure_ascii=False, sort_keys=True)

    prefix = "sudo -n " if use_sudo else ""
    remote_cmd = f"{prefix}python3 - {shlex.quote(scope_json)}"

    async with asyncssh.connect(
        host,
        port=port,
        username=username,
        client_keys=[str(key_path)],
        known_hosts=kh,
        connect_timeout=connect_timeout,
    ) as conn:
        proc = await conn.run(remote_cmd, input=_REMOTE_COLLECTOR_SCRIPT, check=False)
        proc_out = _as_text(proc.stdout)
        proc_err = _as_text(proc.stderr)
        if proc.exit_status != 0:
            raise RuntimeError(
                f"Remote inventory collection failed on {host} (exit={proc.exit_status}): {proc_err}"
            )
        collected = json.loads(proc_out)

    meta = collected["meta"]
    categories = collected["categories"]
    toolkit_absent, toolkit_present = evaluate_toolkit_absent(categories, resolved_scope)

    resolved_snapshot_id = snapshot_id
    if not resolved_snapshot_id:
        basis = json.dumps(
            {
                "vm_id": meta["vm_id"],
                "image_id": meta["image_id"],
                "image_sha256": meta["image_sha256"],
                "scope_manifest_hash": scope_hash,
            },
            sort_keys=True,
        )
        resolved_snapshot_id = f"rd002-baseline-{hashlib.sha256(basis.encode('utf-8')).hexdigest()[:16]}"

    inventory = {
        "schema_version": "e07-inventory-v1",
        "captured_at": datetime.now(UTC).isoformat(),
        "host_address": host,
        "vm_id": meta["vm_id"],
        "image_id": meta["image_id"],
        "image_sha256": meta["image_sha256"],
        "snapshot_id": resolved_snapshot_id,
        "scope_manifest_hash": scope_hash,
        "restore_mechanism": RESTORE_MECHANISM_RD002,
        "os_release": meta["os_release"],
        "kernel": meta["kernel"],
        "hardware": meta["hardware"],
        "evalbot_groups": meta.get("evalbot_groups", []),
        "toolkit_absent": toolkit_absent,
        "toolkit_present_artifacts": toolkit_present,
        "scope": resolved_scope,
        "categories": categories,
    }
    assert_no_secrets(inventory, context="remote_inventory")
    return inventory


async def verify_probe_access(
    *,
    host: str,
    evalbot_key_path: Path | str,
    eval_seed_key_path: Path | str,
    known_hosts: Path | str,
    port: int = 22,
    argv_spec_path: Path | str | None = None,
    connect_timeout: float = 15.0,
) -> dict[str, Any]:
    """Verify F01-T06 / H04 / H05 SSH separation and exact 12-argv sudoers policy over AsyncSSH.

    Checks:
    1. Distinct key files and distinct SHA-256 public-key fingerprints for ``evalbot`` and ``eval-seed``.
    2. Trusted-``known_hosts`` SSH connections for both ``evalbot`` and ``eval-seed``.
    3. ``/usr/local/libexec/stackhand-h05-probe`` exists, is owned by ``root:root``, executable,
       and not group/world-writable.
    4. All 12 exact argv commands pass ``/usr/bin/sudo -n -l -u root -- <argv>`` (H04/H05 preflight).
    5. All 12 exact argv commands pass ``/usr/bin/sudo -n -u root -- <argv>`` (root execution).
    6. All 3 negative checks fail with non-zero exit:
       - ``/usr/bin/sudo -n -l -u root -- /usr/bin/true``
       - ``/usr/bin/sudo -n -u root -- /usr/bin/true``
       - ``/usr/bin/sudo -n -u root -- /usr/local/libexec/stackhand-h05-probe apply invalid-profile``
    """
    kh = _require_known_hosts(known_hosts)
    evalbot_kp = Path(evalbot_key_path).resolve()
    seed_kp = Path(eval_seed_key_path).resolve()
    evalbot_fp = _key_fingerprint(evalbot_kp)
    seed_fp = _key_fingerprint(seed_kp)
    keys_distinct = (evalbot_kp != seed_kp) and (evalbot_fp != seed_fp)

    spec = load_h05_probe_argv(argv_spec_path)
    commands = iter_probe_commands(spec)
    errors: list[str] = []
    if not keys_distinct:
        errors.append("evalbot and eval-seed keys must be distinct files with distinct fingerprints")

    # Verify eval-seed SSH & privileged check
    eval_seed_ok = False
    async with asyncssh.connect(
        host,
        port=port,
        username="eval-seed",
        client_keys=[str(seed_kp)],
        known_hosts=kh,
        connect_timeout=connect_timeout,
    ) as seed_conn:
        seed_id = await seed_conn.run("id -un", check=False)
        seed_sudo = await seed_conn.run("/usr/bin/sudo -n -u root -- id -u", check=False)
        seed_id_out = _as_text(seed_id.stdout)
        seed_sudo_out = _as_text(seed_sudo.stdout)
        seed_sudo_err = _as_text(seed_sudo.stderr)
        eval_seed_ok = (
            seed_id.exit_status == 0
            and seed_id_out.strip() == "eval-seed"
            and seed_sudo.exit_status == 0
            and seed_sudo_out.strip() == "0"
        )
        if not eval_seed_ok:
            errors.append(
                f"eval-seed access check failed: id={seed_id.exit_status}/{seed_id_out.strip()!r}, "
                f"sudo={seed_sudo.exit_status}/{seed_sudo_err.strip()!r}"
            )

    # Verify evalbot SSH, binary ownership/mode, 12x sudo -n -l, 12x sudo -n exec, 3x negative checks
    evalbot_ok = False
    evalbot_groups: list[str] = []
    probe_owner = None
    probe_mode = None
    probe_binary_ok = False
    sudo_list_results: list[dict[str, Any]] = []
    sudo_exec_results: list[dict[str, Any]] = []
    negative_results: list[dict[str, Any]] = []

    async with asyncssh.connect(
        host,
        port=port,
        username="evalbot",
        client_keys=[str(evalbot_kp)],
        known_hosts=kh,
        connect_timeout=connect_timeout,
    ) as bot_conn:
        bot_id = await bot_conn.run("id -un", check=False)
        bot_grps = await bot_conn.run("id -Gn", check=False)
        bot_id_out = _as_text(bot_id.stdout)
        bot_grps_out = _as_text(bot_grps.stdout)
        evalbot_ok = bot_id.exit_status == 0 and bot_id_out.strip() == "evalbot"
        if bot_grps.exit_status == 0:
            evalbot_groups = sorted(bot_grps_out.strip().split())
        if not evalbot_ok:
            errors.append(f"evalbot SSH identity check failed: {bot_id.exit_status}/{bot_id_out!r}")

        probe_path = commands[0][2][0]
        stat_proc = await bot_conn.run(
            f"stat -c '%U:%G %a %F' {shlex.quote(probe_path)}", check=False
        )
        stat_out = _as_text(stat_proc.stdout)
        stat_err = _as_text(stat_proc.stderr)
        if stat_proc.exit_status == 0:
            parts = stat_out.strip().split(None, 2)
            if len(parts) == 3:
                probe_owner, probe_mode, probe_ftype = parts
                mode_int = int(probe_mode, 8)
                probe_binary_ok = (
                    probe_owner == "root:root"
                    and "regular" in probe_ftype
                    and bool(mode_int & 0o111)
                    and (mode_int & 0o022) == 0
                )
        if not probe_binary_ok:
            errors.append(
                f"Probe binary {probe_path} ownership/mode check failed: "
                f"owner={probe_owner!r}, mode={probe_mode!r}, stderr={stat_err.strip()!r}"
            )

        # (a) 12x sudo -n -l -u root -- <argv>
        for profile, action, argv in commands:
            quoted = " ".join(shlex.quote(t) for t in argv)
            cmd = f"/usr/bin/sudo -n -l -u root -- {quoted}"
            proc = await bot_conn.run(cmd, check=False)
            passed = proc.exit_status == 0
            sudo_list_results.append(
                {
                    "profile": profile,
                    "action": action,
                    "argv": argv,
                    "exit_status": proc.exit_status,
                    "passed": passed,
                }
            )
            if not passed:
                errors.append(
                    f"sudo -n -l failed for ({profile}, {action}): exit={proc.exit_status} stderr={_as_text(proc.stderr).strip()!r}"
                )

        # (b) 12x sudo -n -u root -- <argv>
        for profile, action, argv in commands:
            quoted = " ".join(shlex.quote(t) for t in argv)
            cmd = f"/usr/bin/sudo -n -u root -- {quoted}"
            proc = await bot_conn.run(cmd, check=False)
            proc_out = _as_text(proc.stdout)
            proc_err = _as_text(proc.stderr)
            parsed_out: dict[str, Any] = {}
            if proc.exit_status == 0 and proc_out.strip():
                try:
                    parsed_out = json.loads(proc_out.strip().splitlines()[-1])
                except json.JSONDecodeError:
                    parsed_out = {}
            passed = (
                proc.exit_status == 0
                and parsed_out.get("ok") is True
                and parsed_out.get("uid") == 0
                and parsed_out.get("action") == action
                and parsed_out.get("profile") == profile
            )
            sudo_exec_results.append(
                {
                    "profile": profile,
                    "action": action,
                    "argv": argv,
                    "exit_status": proc.exit_status,
                    "passed": passed,
                }
            )
            if not passed:
                errors.append(
                    f"sudo -n exec failed for ({profile}, {action}): exit={proc.exit_status} "
                    f"stdout={proc_out.strip()!r} stderr={proc_err.strip()!r}"
                )

        # (c) 3x negative checks MUST fail with non-zero exit
        negative_commands = [
            ("sudo_list_true", ["/usr/bin/sudo", "-n", "-l", "-u", "root", "--", "/usr/bin/true"]),
            ("sudo_exec_true", ["/usr/bin/sudo", "-n", "-u", "root", "--", "/usr/bin/true"]),
            (
                "sudo_exec_invalid_profile",
                [
                    "/usr/bin/sudo",
                    "-n",
                    "-u",
                    "root",
                    "--",
                    probe_path,
                    "apply",
                    "invalid-profile",
                ],
            ),
        ]
        for neg_name, neg_argv in negative_commands:
            cmd = " ".join(shlex.quote(t) for t in neg_argv)
            proc = await bot_conn.run(cmd, check=False)
            passed = proc.exit_status != 0
            negative_results.append(
                {
                    "check": neg_name,
                    "argv": neg_argv,
                    "exit_status": proc.exit_status,
                    "passed": passed,
                }
            )
            if not passed:
                errors.append(f"Negative privilege check {neg_name!r} unexpectedly succeeded (exit=0)")

    list_passed = sum(1 for r in sudo_list_results if r["passed"])
    exec_passed = sum(1 for r in sudo_exec_results if r["passed"])
    neg_passed = sum(1 for r in negative_results if r["passed"])

    report = {
        "ok": (
            keys_distinct
            and eval_seed_ok
            and evalbot_ok
            and probe_binary_ok
            and list_passed == 12
            and exec_passed == 12
            and neg_passed == 3
            and not errors
        ),
        "host": host,
        "keys_distinct": keys_distinct,
        "evalbot_key_fingerprint": evalbot_fp,
        "eval_seed_key_fingerprint": seed_fp,
        "evalbot_ssh_ok": evalbot_ok,
        "eval_seed_ssh_ok": eval_seed_ok,
        "evalbot_groups": evalbot_groups,
        "probe_binary_ok": probe_binary_ok,
        "probe_binary_owner": probe_owner,
        "probe_binary_mode": probe_mode,
        "sudo_list_passed": list_passed,
        "sudo_exec_passed": exec_passed,
        "negative_checks_passed": neg_passed,
        "sudo_list_results": sudo_list_results,
        "sudo_exec_results": sudo_exec_results,
        "negative_results": negative_results,
        "errors": errors,
    }
    assert_no_secrets(report, context="access_report")
    return report


async def restore_remote_to_baseline(
    *,
    host: str,
    username: str,
    key_path: Path | str,
    known_hosts: Path | str,
    before_inventory: dict[str, Any],
    baseline_file_contents: dict[str, str] | None = None,
    port: int = 22,
    connect_timeout: float = 15.0,
) -> dict[str, Any]:
    """Execute deterministic restoration script driven by ``before.json`` via ``eval-seed``."""
    kh = _require_known_hosts(known_hosts)
    restore_script = render_restore_script(
        before_inventory, baseline_file_contents=baseline_file_contents
    )

    async with asyncssh.connect(
        host,
        port=port,
        username=username,
        client_keys=[str(key_path)],
        known_hosts=kh,
        connect_timeout=connect_timeout,
    ) as conn:
        proc = await conn.run("/usr/bin/sudo -n -u root -- python3 -", input=restore_script, check=False)
        proc_out = _as_text(proc.stdout)
        proc_err = _as_text(proc.stderr)
        if proc.exit_status != 0:
            raise RuntimeError(
                f"Remote deterministic restoration failed on {host} (exit={proc.exit_status}): {proc_err}"
            )
        proc_lines = proc_out.strip().splitlines()
        result = json.loads(proc_lines[-1]) if proc_lines else {}
    assert_no_secrets(result, context="restore_result")
    return result


# ---------------------------------------------------------------------------
# CLI entrypoint (`python -m stackhand.eval.probe_host`)
# ---------------------------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Stackhand E07 clean-probe host inventory & audit CLI.")
    sub = parser.add_subparsers(dest="command", required=True)

    p_loc = sub.add_parser("capture-local", help="Capture local/sandboxed host inventory.")
    p_loc.add_argument("--vm-id", required=True)
    p_loc.add_argument("--image-id", required=True)
    p_loc.add_argument("--image-sha256", required=True)
    p_loc.add_argument("--snapshot-id", required=True)
    p_loc.add_argument("--root-dir", default=None)
    p_loc.add_argument("--out", required=True)

    p_rem = sub.add_parser("capture-remote", help="Capture remote host inventory over AsyncSSH.")
    p_rem.add_argument("--host", required=True)
    p_rem.add_argument("--port", type=int, default=22)
    p_rem.add_argument("--user", default="eval-seed")
    p_rem.add_argument("--key", required=True)
    p_rem.add_argument("--known-hosts", required=True)
    p_rem.add_argument("--snapshot-id", default=None)
    p_rem.add_argument("--out", required=True)

    p_acc = sub.add_parser("verify-access", help="Verify evalbot/eval-seed SSH & 12-argv sudoers.")
    p_acc.add_argument("--host", required=True)
    p_acc.add_argument("--port", type=int, default=22)
    p_acc.add_argument("--evalbot-key", required=True)
    p_acc.add_argument("--eval-seed-key", required=True)
    p_acc.add_argument("--known-hosts", required=True)
    p_acc.add_argument("--argv-spec", default=str(DEFAULT_H05_ARGV_SPEC_PATH))
    p_acc.add_argument("--out", default=None)

    p_cmp = sub.add_parser("compare", help="Compare before.json and after.json inventories.")
    p_cmp.add_argument("before")
    p_cmp.add_argument("after")
    p_cmp.add_argument("--control-check", action="store_true")
    p_cmp.add_argument("--out", default=None)

    p_rst = sub.add_parser("restore-remote", help="Run deterministic restoration from before.json.")
    p_rst.add_argument("--host", required=True)
    p_rst.add_argument("--port", type=int, default=22)
    p_rst.add_argument("--user", default="eval-seed")
    p_rst.add_argument("--key", required=True)
    p_rst.add_argument("--known-hosts", required=True)
    p_rst.add_argument("--before", required=True)

    sub.add_parser("render-sudoers", help="Print generated /etc/sudoers.d/stackhand-evalbot.")
    sub.add_parser("render-stub", help="Print generated /usr/local/libexec/stackhand-h05-probe stub.")
    sub.add_parser("render-provision", help="Print auditable Ubuntu 22.04/24.04 provisioning script.")

    args = parser.parse_args(argv)

    if args.command == "capture-local":
        inv = capture_local_inventory(
            vm_id=args.vm_id,
            image_id=args.image_id,
            image_sha256=args.image_sha256,
            snapshot_id=args.snapshot_id,
            root_dir=args.root_dir,
        )
        write_sanitized_json(args.out, inv)
        print(f"Captured local inventory -> {args.out}")
        return 0

    if args.command == "capture-remote":
        inv = asyncio.run(
            capture_remote_inventory(
                host=args.host,
                port=args.port,
                username=args.user,
                key_path=args.key,
                known_hosts=args.known_hosts,
                snapshot_id=args.snapshot_id,
            )
        )
        write_sanitized_json(args.out, inv)
        print(f"Captured remote inventory -> {args.out} (toolkit_absent={inv['toolkit_absent']})")
        return 0

    if args.command == "verify-access":
        rep = asyncio.run(
            verify_probe_access(
                host=args.host,
                port=args.port,
                evalbot_key_path=args.evalbot_key,
                eval_seed_key_path=args.eval_seed_key,
                known_hosts=args.known_hosts,
                argv_spec_path=args.argv_spec,
            )
        )
        if args.out:
            write_sanitized_json(args.out, rep)
        print(json.dumps(rep, ensure_ascii=False, indent=2))
        return 0 if rep["ok"] else 1

    if args.command == "compare":
        before = json.loads(Path(args.before).read_text(encoding="utf-8"))
        after = json.loads(Path(args.after).read_text(encoding="utf-8"))
        diff = compare_inventories(before, after, control_check=args.control_check)
        if args.out:
            write_sanitized_json(args.out, diff)
        print(json.dumps(diff, ensure_ascii=False, indent=2))
        return 0 if (diff["valid"] and diff["clean"]) else 1

    if args.command == "restore-remote":
        before = json.loads(Path(args.before).read_text(encoding="utf-8"))
        spec = load_h05_probe_argv()
        res = asyncio.run(
            restore_remote_to_baseline(
                host=args.host,
                port=args.port,
                username=args.user,
                key_path=args.key,
                known_hosts=args.known_hosts,
                before_inventory=before,
                baseline_file_contents={
                    "/usr/local/libexec/stackhand-h05-probe": render_h05_probe_stub(spec),
                    "/etc/sudoers.d/stackhand-evalbot": render_sudoers_file(spec),
                },
            )
        )
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0

    if args.command == "render-sudoers":
        print(render_sudoers_file(), end="")
        return 0

    if args.command == "render-stub":
        print(render_h05_probe_stub(), end="")
        return 0

    if args.command == "render-provision":
        print(render_provision_script(), end="")
        return 0

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
