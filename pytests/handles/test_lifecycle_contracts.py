"""Unit tests for Group H structural refactors (HN-09, HN-01, HN-03/ARCH-06, HN-06, HN-07, HN-08, HN-11)."""

from __future__ import annotations

import ast
import dataclasses
import math
import subprocess
import sys
from dataclasses import FrozenInstanceError
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from stackhand import handles
from stackhand.app.graph_adapter import (
    InstallReceipt as AppInstallReceipt,
)
from stackhand.app.graph_adapter import (
    ServerRemovalResult as AppServerRemovalResult,
)
from stackhand.app.install import (
    CompensationReceipt as AppCompensationReceipt,
)
from stackhand.app.install import (
    InstallManifestSpec as AppInstallManifestSpec,
)
from stackhand.app.install import (
    RequiredSourceSpec as AppRequiredSourceSpec,
)
from stackhand.app.production import (
    extract_backup_dirs_from_passport as app_extract_backup_dirs_from_passport,
)
from stackhand.eval import acceptance_h15, h05_probe
from stackhand.eval.fixtures import H07_LIVE_SAMPLES_PATH
from stackhand.handles import (
    _common,
    boundaries,
    inspection,
    installer_script,
    lifecycle_contracts,
    observations,
    profiles,
    ssh,
    telemetry,
)
from stackhand.handles._context import HostRuntimeContext
from stackhand.handles.catalog import HostLogExcerptArgs, Window
from stackhand.handles.lifecycle_contracts import (
    CompensationReceipt,
    InstallManifestSpec,
    InstallReceipt,
    RequiredSourceSpec,
    ServerRemovalResult,
)
from stackhand.handles.results import invalid_param
from stackhand.handles.ssh import HostSession, TransportFailure

HANDLES_DIR = Path(handles.__file__).resolve().parent


# ---------------------------------------------------------------------------
# HN-09: Pure leaf lifecycle contracts & parity with stackhand.app.*
# ---------------------------------------------------------------------------


def test_lifecycle_contracts_has_zero_stackhand_imports() -> None:
    """lifecycle_contracts.py must be a pure stdlib leaf with zero stackhand.* imports."""
    tree = ast.parse((HANDLES_DIR / "lifecycle_contracts.py").read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert not alias.name.startswith("stackhand"), f"Unexpected import: {alias.name}"
        elif isinstance(node, ast.ImportFrom):
            assert node.level == 0, f"Unexpected relative import: {node.module}"
            assert not (node.module and node.module.startswith("stackhand")), (
                f"Unexpected stackhand import: {node.module}"
            )


def test_handles_package_has_zero_upper_layer_imports() -> None:
    """Every module under stackhand/handles/ must have ZERO imports from app/eval/agents/inference/sandbox."""
    forbidden = (
        "stackhand.app",
        "stackhand.eval",
        "stackhand.agents",
        "stackhand.inference",
        "stackhand.sandbox",
    )
    for py_path in sorted(HANDLES_DIR.rglob("*.py")):
        tree = ast.parse(py_path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    for bad in forbidden:
                        assert not (alias.name == bad or alias.name.startswith(bad + ".")), (
                            f"{py_path.name}:{node.lineno} imports forbidden module {alias.name}"
                        )
            elif isinstance(node, ast.ImportFrom) and node.module:
                for bad in forbidden:
                    assert not (node.module == bad or node.module.startswith(bad + ".")), (
                        f"{py_path.name}:{node.lineno} imports forbidden module {node.module}"
                    )


@pytest.mark.parametrize(
    ("leaf_cls", "app_cls"),
    [
        (InstallReceipt, AppInstallReceipt),
        (CompensationReceipt, AppCompensationReceipt),
        (ServerRemovalResult, AppServerRemovalResult),
        (RequiredSourceSpec, AppRequiredSourceSpec),
        (InstallManifestSpec, AppInstallManifestSpec),
    ],
)
def test_lifecycle_contracts_dataclass_parity_with_app(leaf_cls: type, app_cls: type) -> None:
    """Leaf contract dataclasses must be identical class objects re-exported by stackhand.app."""
    assert leaf_cls is app_cls
    leaf_fields = [(f.name, f.default, f.default_factory) for f in dataclasses.fields(leaf_cls)]
    app_fields = [(f.name, f.default, f.default_factory) for f in dataclasses.fields(app_cls)]
    assert leaf_fields == app_fields


def test_required_source_spec_roundtrip_describe_and_validators() -> None:
    spec = RequiredSourceSpec(
        profile="web",
        src="web_errors",
        kind="event",
        v="1",
        site="shop",
        target="https://shop.example",
        input="access_main",
    )
    assert spec.describe() == "web/web_errors/event/1[site=shop,target=https://shop.example,input=access_main]"
    as_dict = spec.to_dict()
    assert as_dict == {
        "profile": "web",
        "src": "web_errors",
        "kind": "event",
        "v": "1",
        "site": "shop",
        "target": "https://shop.example",
        "input": "access_main",
    }
    assert RequiredSourceSpec.from_dict(as_dict) == spec

    minimal = RequiredSourceSpec(profile="host", src="cpu", kind="periodic", v="1")
    assert minimal.describe() == "host/cpu/periodic/1"
    assert minimal.to_dict() == {"profile": "host", "src": "cpu", "kind": "periodic", "v": "1"}
    assert RequiredSourceSpec.from_dict(minimal.to_dict()) == minimal

    with pytest.raises(FrozenInstanceError):
        minimal.src = "mem"  # type: ignore[misc]

    with pytest.raises(ValueError, match="unsupported tag"):
        RequiredSourceSpec(profile="unsupported:1c", src="cpu", kind="periodic", v="1")

    for bad_kwargs in (
        {"profile": "", "src": "cpu", "kind": "periodic", "v": "1"},
        {"profile": "host", "src": "  ", "kind": "periodic", "v": "1"},
        {"profile": "host", "src": "cpu", "kind": "", "v": "1"},
        {"profile": "host", "src": "cpu", "kind": "periodic", "v": ""},
        {"profile": "host", "src": "cpu", "kind": "periodic", "v": "1", "site": "  "},
        {"profile": "host", "src": "cpu", "kind": "periodic", "v": "1", "target": ""},
        {"profile": "host", "src": "cpu", "kind": "periodic", "v": "1", "input": ""},
    ):
        with pytest.raises(ValueError):
            RequiredSourceSpec(**bad_kwargs)

    with pytest.raises(TypeError, match="mapping"):
        RequiredSourceSpec.from_dict(["not", "a", "mapping"])  # type: ignore[arg-type]


def test_install_manifest_spec_roundtrip_and_validators() -> None:
    cpu = RequiredSourceSpec(profile="host", src="cpu", kind="periodic", v="1")
    web_in1 = RequiredSourceSpec(
        profile="web",
        src="web_errors",
        kind="event",
        v="1",
        site="shop",
        input="in1",
    )
    web_in2 = RequiredSourceSpec(
        profile="web",
        src="web_errors",
        kind="event",
        v="1",
        site="shop",
        input="in2",
    )
    spec = InstallManifestSpec(
        manifest_version="1",
        supported_tags=("host", "web"),
        required_sources=(cpu, web_in1, web_in2),
    )
    serialized = spec.to_install_spec_dict()
    assert serialized["manifest_version"] == "1"
    assert serialized["supported_tags"] == ["host", "web"]
    assert len(serialized["required_sources"]) == 3
    assert InstallManifestSpec.from_install_spec_dict(serialized) == spec

    # fallback_manifest_version works when manifest_version is omitted
    without_ver = {k: v for k, v in serialized.items() if k != "manifest_version"}
    assert InstallManifestSpec.from_install_spec_dict(without_ver, fallback_manifest_version="1") == spec

    # Validation error branches
    with pytest.raises(ValueError, match="manifest_version"):
        InstallManifestSpec(manifest_version="", supported_tags=("host",), required_sources=(cpu,))

    with pytest.raises(ValueError, match="non-empty tuple"):
        InstallManifestSpec(manifest_version="1", supported_tags=(), required_sources=(cpu,))

    with pytest.raises(ValueError, match="unsupported tag"):
        InstallManifestSpec(
            manifest_version="1",
            supported_tags=("host", "unsupported:db"),
            required_sources=(cpu,),
        )

    with pytest.raises(ValueError, match="Duplicate tag"):
        InstallManifestSpec(
            manifest_version="1",
            supported_tags=("host", "host"),
            required_sources=(cpu,),
        )

    with pytest.raises(ValueError, match="always include 'host'"):
        InstallManifestSpec(
            manifest_version="1",
            supported_tags=("web",),
            required_sources=(web_in1,),
        )

    with pytest.raises(ValueError, match="at least one mandatory"):
        InstallManifestSpec(manifest_version="1", supported_tags=("host",), required_sources=())

    with pytest.raises(TypeError, match="RequiredSourceSpec"):
        InstallManifestSpec(
            manifest_version="1",
            supported_tags=("host",),
            required_sources=("bad",),  # type: ignore[arg-type]
        )

    with pytest.raises(ValueError, match="not in supported_tags"):
        InstallManifestSpec(
            manifest_version="1",
            supported_tags=("host",),
            required_sources=(cpu, web_in1),
        )

    with pytest.raises(ValueError, match="Duplicate RequiredSourceSpec"):
        InstallManifestSpec(
            manifest_version="1",
            supported_tags=("host",),
            required_sources=(cpu, cpu),
        )

    web_no_input = RequiredSourceSpec(profile="web", src="web_errors", kind="event", v="1", site="shop")
    with pytest.raises(ValueError, match="distinct non-empty 'input'"):
        InstallManifestSpec(
            manifest_version="1",
            supported_tags=("host", "web"),
            required_sources=(cpu, web_no_input, web_in1),
        )

    with pytest.raises(TypeError, match="mapping"):
        InstallManifestSpec.from_install_spec_dict("bad")  # type: ignore[arg-type]
    with pytest.raises(TypeError, match="supported_tags"):
        InstallManifestSpec.from_install_spec_dict(
            {"manifest_version": "1", "supported_tags": "host", "required_sources": [cpu.to_dict()]}
        )
    with pytest.raises(TypeError, match="required_sources"):
        InstallManifestSpec.from_install_spec_dict(
            {"manifest_version": "1", "supported_tags": ["host"], "required_sources": "cpu"}
        )


def test_receipt_and_removal_dataclasses() -> None:
    receipt = InstallReceipt(
        operation_id="op-1",
        server_id="srv-1",
        outcome="ready",
        applied=("write_config", "start_service"),
    )
    assert receipt.records == ()
    assert receipt.residual == ()
    assert receipt.failure_step is None
    assert receipt.warning is None

    comp = CompensationReceipt(outcome="partial", residual=("/etc/telegraf/telegraf.d/stackhand.conf",), detail="ok")
    assert comp.outcome == "partial"
    with pytest.raises(ValueError, match="Invalid compensation outcome"):
        CompensationReceipt(outcome="bogus")  # type: ignore[arg-type]

    removal = ServerRemovalResult(host_reachable=False, cleanup_outcome="host_unreachable", warning="offline")
    assert removal.residual == ()
    assert removal.cleanup_outcome == "host_unreachable"
    assert set(lifecycle_contracts.__all__) == {
        "CompensationOutcome",
        "CompensationReceipt",
        "InstallIntentLike",
        "InstallManifestSpec",
        "InstallReceipt",
        "ReceiptOutcome",
        "RequiredSourceSpec",
        "RightsRecheckResultLike",
        "RightsRecheckerLike",
        "ServerCleanupOutcome",
        "ServerRemovalResult",
        "TransportCredentialsLike",
    }


# ---------------------------------------------------------------------------
# HN-01: Boundaries leaf extraction, H05 relocation & direct INFLUXDATA_* export
# ---------------------------------------------------------------------------


def test_boundaries_leaf_identity_and_h05_relocated_to_eval() -> None:
    # Pure stdlib leaf check
    b_tree = ast.parse((HANDLES_DIR / "boundaries.py").read_text(encoding="utf-8"))
    for node in ast.walk(b_tree):
        if isinstance(node, ast.ImportFrom):
            assert node.level == 0
            assert not (node.module and node.module.startswith("stackhand"))

    # Relocated H05 harness files removed from runtime stackhand/handles/
    assert not (HANDLES_DIR / "probe.py").exists()
    assert not (HANDLES_DIR / "h05_probe_script.py").exists()

    # Full identity across boundaries, eval.h05_probe, and handles.__init__
    for sym in (
        "EvidenceRecordKind",
        "FileBoundary",
        "FirstRecordEvidence",
        "ObservedSourceFile",
        "SourceFileBoundaries",
        "extract_new_bytes_beyond_boundary",
    ):
        assert getattr(handles, sym) is getattr(boundaries, sym)
        assert getattr(h05_probe, sym) is getattr(boundaries, sym)

    # Deduplicated periodic field validator reused from observations
    assert h05_probe.validate_periodic_fields is observations.validate_periodic_fields
    assert not hasattr(h05_probe, "_CPU_PERCENT_FIELDS")

    # INFLUXDATA_* mapped directly to installer_script in handles/__init__.py
    influx_names = (
        "INFLUXDATA_APT_LIST_PATH",
        "INFLUXDATA_APT_REPO_LINE",
        "INFLUXDATA_GPG_FINGERPRINT",
        "INFLUXDATA_GPG_KEY_URL",
        "INFLUXDATA_KEYRING_PATH",
    )
    for name in influx_names:
        assert handles._LAZY_EXPORTS[name] == "installer_script"
        assert getattr(handles, name) == getattr(installer_script, name)


# ---------------------------------------------------------------------------
# HN-03 + ARCH-06: profiles.py canonical helpers & H15 relocation to eval
# ---------------------------------------------------------------------------


def test_toolkit_owned_file_inventory_canonical_in_profiles_and_reexported() -> None:
    assert not (HANDLES_DIR / "acceptance.py").exists()
    assert acceptance_h15.toolkit_owned_file_inventory is profiles.toolkit_owned_file_inventory
    assert handles.toolkit_owned_file_inventory is profiles.toolkit_owned_file_inventory
    assert not hasattr(acceptance_h15, "_COLLECTOR_FILENAMES")

    inv = profiles.toolkit_owned_file_inventory()
    assert len(inv) == 11 + len(profiles._COLLECTOR_SCRIPT_NAMES) + len(profiles.ALL_17_SOURCES)
    assert set(inv).isdisjoint(installer_script.PROTECTED_PATHS)
    for script_name in profiles._COLLECTOR_SCRIPT_NAMES.values():
        assert f"{installer_script.TOOLKIT_COLLECTORS_DIR}/{script_name}" in inv

    manifest = profiles.build_toolkit_manifest(
        profiles.HostObservationProfile(tags=("host",), gpu_status="absent")
    )
    custom_inv = profiles.toolkit_owned_file_inventory(manifest)
    assert f"{manifest.log_dir}/cpu.jsonl" in custom_inv
    assert f"{manifest.log_dir}/web_errors.jsonl" not in custom_inv


# ---------------------------------------------------------------------------
# HN-06 & HN-11: PEP 562 lazy handles/__init__.py & canonical eval fixture
# ---------------------------------------------------------------------------


def test_handles_init_pep562_lazy_no_asyncssh_or_cryptography_on_lightweight_import() -> None:
    """Importing parse_iso_datetime/get_handle must NOT import asyncssh/cryptography or emit warnings."""
    code = (
        "import sys; "
        "from stackhand.handles import parse_iso_datetime, get_handle; "
        "assert 'asyncssh' not in sys.modules, 'asyncssh eagerly imported'; "
        "assert 'cryptography' not in sys.modules, 'cryptography eagerly imported'; "
        "assert get_handle('host.load_profile').name == 'host.load_profile'; "
        "assert parse_iso_datetime('2026-12-21T21:30:00Z').year == 2026"
    )
    proc = subprocess.run(
        [sys.executable, "-W", "error", "-c", code],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"stdout={proc.stdout!r} stderr={proc.stderr!r}"


def test_handles_init_lazy_exports_consistency_and_harness_removed() -> None:
    """Verify __all__, _LAZY_EXPORTS, and TYPE_CHECKING imports match 1-to-1 with H05/H15 excluded."""
    assert set(handles.__all__) == set(handles._LAZY_EXPORTS)
    assert len(handles.__all__) == len(set(handles.__all__))

    # Verify TYPE_CHECKING imports match _LAZY_EXPORTS 1-to-1
    init_tree = ast.parse((HANDLES_DIR / "__init__.py").read_text(encoding="utf-8"))
    tc_map: dict[str, str] = {}
    for node in ast.walk(init_tree):
        if isinstance(node, ast.ImportFrom) and node.level == 1 and node.module:
            for alias in node.names:
                tc_map[alias.name] = node.module
    assert tc_map == dict(handles._LAZY_EXPORTS)

    # H05/H15 harness symbols must NOT be re-exported from runtime stackhand.handles
    for removed in (
        "H05_PROFILES",
        "render_h05_probe_script",
        "run_h05_trial",
        "H15AcceptanceLedger",
        "H12PromotionRecord",
        "HandleVerificationEntry",
        "assert_no_ledger_secrets",
    ):
        assert removed not in handles.__all__
        assert not hasattr(handles, removed)

    # Unknown attribute raises standard AttributeError
    with pytest.raises(AttributeError):
        _ = handles.__getattr__("definitely_not_a_handle_export")

    # Canonical H07 live samples fixture packaged under stackhand/eval/fixtures/
    assert H07_LIVE_SAMPLES_PATH.is_file()
    assert H07_LIVE_SAMPLES_PATH.name == "h07_live_samples.json"


@pytest.mark.parametrize(
    ("full_desc", "tags_full_desc", "expected"),
    [
        (
            "Ночные бэкапы складываются в /mnt/backups/pg (а не в /backup).",
            None,
            ("/mnt/backups/pg",),
        ),
        (
            "Обычный веб-сервер хранит статику в /mnt/data.",
            {"host": "Резервные копии БД лежат в /srv/dumps//daily/; конфиг в /etc/backup.conf."},
            ("/srv/dumps/daily",),
        ),
        (
            "Backup archive in /var/backups/app, dump in /mnt/nas/dumps; /var/backups/app again.",
            {"host": "NAS backup: /mnt/nas/dumps, вместо /old/backups используем /srv/bk."},
            ("/var/backups/app", "/mnt/nas/dumps", "/srv/bk"),
        ),
        ("", None, ()),
    ],
)
def test_extract_backup_dirs_from_passport_parity_with_app(
    full_desc: str,
    tags_full_desc: dict[str, str] | None,
    expected: tuple[str, ...],
) -> None:
    assert handles.extract_backup_dirs_from_passport is profiles.extract_backup_dirs_from_passport
    res = profiles.extract_backup_dirs_from_passport(full_desc, tags_full_desc)
    assert res == expected
    assert res == app_extract_backup_dirs_from_passport(full_desc, tags_full_desc)


# ---------------------------------------------------------------------------
# HN-07: Dead code removal
# ---------------------------------------------------------------------------


def test_dead_code_functions_removed() -> None:
    assert not hasattr(telemetry, "tool_class_for_handle_class")
    assert not hasattr(handles, "tool_class_for_handle_class")
    assert "tool_class_for_handle_class" not in telemetry.__all__
    assert "tool_class_for_handle_class" not in handles.__all__

    assert not hasattr(h05_probe, "read_observed_source_files")
    assert not hasattr(handles, "read_observed_source_files")
    assert "read_observed_source_files" not in h05_probe.__all__
    assert "read_observed_source_files" not in handles.__all__


# ---------------------------------------------------------------------------
# HN-08: Encapsulation, deduplication, _common, and stdlib purity
# ---------------------------------------------------------------------------


def test_hn08_structural_invariants() -> None:
    # 1. Zero cross-module private imports inside stackhand/handles/ (including subpackages)
    for py_path in sorted(HANDLES_DIR.rglob("*.py")):
        tree = ast.parse(py_path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.level >= 1:
                priv = [alias.name for alias in node.names if alias.name.startswith("_")]
                assert not priv, f"{py_path.relative_to(HANDLES_DIR)}:{node.lineno} imports private names {priv} from .{node.module}"

    # 2. Zero direct _conn.run reach-ins outside ssh.py
    for py_path in sorted(HANDLES_DIR.rglob("*.py")):
        if py_path.name == "ssh.py":
            continue
        assert "_conn.run" not in py_path.read_text(encoding="utf-8"), (
            f"{py_path.relative_to(HANDLES_DIR)} touches _conn.run"
        )

    # 3. installer_script.py stays 100% pure stdlib with zero stackhand.* imports
    inst_tree = ast.parse((HANDLES_DIR / "installer_script.py").read_text(encoding="utf-8"))
    for node in ast.walk(inst_tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert not alias.name.startswith("stackhand")
        elif isinstance(node, ast.ImportFrom):
            assert node.level == 0
            assert not (node.module and node.module.startswith("stackhand"))

    # 4. Promoted cross-module names exist publicly + backward-compat alias on telemetry
    assert telemetry.reject_replay_sentinel is telemetry._reject_replay_sentinel
    assert hasattr(ssh, "PASSWD_REQUIRED_RE")
    assert hasattr(ssh, "normalize_policies_mapping")
    assert hasattr(inspection, "parse_meminfo")
    assert hasattr(inspection, "parse_nginx_config")
    assert hasattr(inspection, "strip_nginx_comment")


def test_common_predicates_and_helpers() -> None:
    assert _common.is_finite_number(0)
    assert _common.is_finite_number(3.14)
    assert not _common.is_finite_number(True)
    assert not _common.is_finite_number(math.nan)
    assert not _common.is_finite_number(math.inf)
    assert not _common.is_finite_number("42")

    assert _common.is_non_empty_str("ok")
    assert not _common.is_non_empty_str("")
    assert not _common.is_non_empty_str("   ")
    assert not _common.is_non_empty_str(123)

    assert _common.format_utc_iso(0.0) == "1970-01-01T00:00:00Z"
    assert _common.format_utc_iso(1.25) == "1970-01-01T00:00:01.250000Z"

    assert _common.is_fatal_transport(TransportFailure("unreachable", "c", "e"))
    assert _common.is_fatal_transport(TransportFailure("timeout", "c", "e"))
    assert _common.is_fatal_transport(TransportFailure("auth-rejected", "c", "e"))
    assert not _common.is_fatal_transport(TransportFailure("permission-denied", "c", "e"))
    assert not _common.is_fatal_transport(TransportFailure("source-missing", "c", "e"))

    default_ctx = _common.ctx_or_default(None)
    assert isinstance(default_ctx, HostRuntimeContext)
    assert _common.ctx_or_default(default_ctx) is default_ctx

    args = HostLogExcerptArgs(
        path="/var/log/syslog",
        window=Window(start="2026-12-10T08:00:00Z", end="2026-12-10T09:00:00Z"),
        filter="error",
        max_lines=100,
    )
    err = invalid_param("bad", "example")
    annotated = _common.attach_validation_meta("host.log_excerpt", args, err)
    assert annotated.telemetry_meta is not None
    assert annotated.telemetry_meta.pre_execution_invalid_param is True
    assert annotated.telemetry_meta.handle_name == "host.log_excerpt"


async def test_host_session_stat_posix_and_stdin_encapsulation() -> None:
    """HostSession.stat_posix and _run_stdin_command encapsulate _conn.run while run_fixed keeps allowlist."""
    calls: list[tuple[str, Any]] = []

    class _FakeConn:
        async def run(self, command: str, *, input: Any = None, check: bool = False) -> Any:
            _ = check
            calls.append((command, input))
            if command.startswith("/usr/bin/stat"):
                if "missing" in command:
                    return SimpleNamespace(exit_status=1, stdout="", stderr="No such file")
                return SimpleNamespace(exit_status=0, stdout="2049 123456 4096 1733817600\n", stderr="")
            return SimpleNamespace(exit_status=0, stdout=f"echo:{input}", stderr="")

    session = HostSession(_FakeConn())  # type: ignore[arg-type]

    # stat_posix returns (dev, inode, size, mtime)
    assert await session.stat_posix("/var/log/stackhand/cpu.jsonl") == (2049, 123456, 4096, 1733817600.0)
    assert await session.stat_posix("/var/log/stackhand/missing.jsonl") == (None, None, None, None)

    with pytest.raises(ValueError):
        await session.stat_posix("relative/path.jsonl")
    with pytest.raises(ValueError):
        await session.stat_posix("/var/log/bad\x00path")

    # _run_stdin_command delivers stdin_payload cleanly
    cmd_res = await session._run_stdin_command(
        ("/usr/bin/python3", "-"),
        stdin_payload='{"cmd":"inspect_instance"}\n',
        op_label="теста",
    )
    assert cmd_res.exit_status == 0
    assert cmd_res.stdout == 'echo:{"cmd":"inspect_instance"}\n'

    # run_fixed MUST still strictly reject /usr/bin/stat and mutating commands
    with pytest.raises(ValueError):
        await session.run_fixed(("/usr/bin/stat", "-c", "%d %i %s %Y", "--", "/etc/hosts"))
    with pytest.raises(ValueError):
        await session.run_fixed(("/usr/bin/python3", "-"))
