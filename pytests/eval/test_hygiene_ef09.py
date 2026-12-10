"""Regression tests for Wave E-F09 Group E audit cleanliness & hygiene."""

from __future__ import annotations

import ast
import inspect
import json
import os
import tempfile
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

from stackhand.eval import (
    admission,
    baseline_cycle,
    chains_runner,
    inventory,
    probe_host,
    probe_provisioning,
    replay,
    results,
    stand_provision,
    system_suite,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
FORBIDDEN_PERSONAL_PREFIX = "/Users/" + "ppers"


# ---------------------------------------------------------------------------
# 1. Zero hardcoded personal paths & portable repo-relative defaults
# ---------------------------------------------------------------------------


def test_zero_hardcoded_personal_paths_and_portable_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    """Zero personal ``/Users/...`` paths exist across eval code, tests, or E07 handoff."""
    scan_roots = (
        REPO_ROOT / "stackhand" / "eval",
        REPO_ROOT / "pytests" / "eval",
        REPO_ROOT / "runs" / "e07-clean-probe",
    )
    offenders: list[str] = []
    for root in scan_roots:
        for path in sorted(root.rglob("*")):
            if not path.is_file() or "__pycache__" in path.parts or path.suffix == ".pyc":
                continue
            text = path.read_text(encoding="utf-8", errors="replace")
            if FORBIDDEN_PERSONAL_PREFIX in text:
                offenders.append(str(path.relative_to(REPO_ROOT)))
    assert offenders == [], f"Found hardcoded personal paths in: {offenders}"

    # Verify portable repo-relative defaults in stand_provision, replay, admission, probe_provisioning
    if not os.environ.get("STACKHAND_STAND_KEYS_DIR", "").strip():
        assert stand_provision.DEFAULT_STAND_KEYS_DIR == REPO_ROOT / "infra" / "keys"
    assert stand_provision.DEFAULT_EVALBOT_KEY_PATH.parent == stand_provision.DEFAULT_STAND_KEYS_DIR
    assert stand_provision.DEFAULT_EVAL_SEED_KEY_PATH.parent == stand_provision.DEFAULT_STAND_KEYS_DIR
    assert stand_provision.DEFAULT_KNOWN_HOSTS_PATH.parent == stand_provision.DEFAULT_STAND_KEYS_DIR

    for fn in (
        replay.run_live_e2e_disk_usage_and_replay,
        admission.run_live_f06_admission,
    ):
        sig = inspect.signature(fn)
        assert sig.parameters["evalbot_key_path"].default == stand_provision.DEFAULT_EVALBOT_KEY_PATH
        assert sig.parameters["known_hosts_path"].default == stand_provision.DEFAULT_KNOWN_HOSTS_PATH
        for key_param in ("evalbot_key_path", "known_hosts_path"):
            default_path = Path(sig.parameters[key_param].default)
            if not os.environ.get("STACKHAND_STAND_KEYS_DIR", "").strip():
                assert default_path.is_relative_to(REPO_ROOT)

    handoff_sig = inspect.signature(probe_provisioning.render_handoff_markdown)
    assert handoff_sig.parameters["evalbot_key_relpath"].default == "infra/keys/clean_probe_evalbot_ed25519"
    assert handoff_sig.parameters["eval_seed_key_relpath"].default == "infra/keys/clean_probe_eval_seed_ed25519"
    assert handoff_sig.parameters["known_hosts_relpath"].default == "infra/keys/clean_probe_known_hosts"


# ---------------------------------------------------------------------------
# 2. Safe asyncssh stdout/stderr narrowing (_as_text)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "helper",
    [probe_host._as_text, stand_provision._as_text],
    ids=["probe_host._as_text", "stand_provision._as_text"],
)
def test_as_text_handles_str_bytes_non_utf8_and_none(helper: Any) -> None:
    """``_as_text`` safely narrows ``str | bytes | None`` without raising ``UnicodeDecodeError``."""
    assert helper("hello\n") == "hello\n"
    assert helper("привет") == "привет"
    assert helper(b"evalbot\n") == "evalbot\n"
    assert helper(b"bad\xff\xfebytes") == "bad\ufffd\ufffdbytes"
    assert helper(None) == ""


@dataclass
class _BytesAsyncProc:
    exit_status: int
    stdout: str | bytes | None = None
    stderr: str | bytes | None = None


@pytest.mark.asyncio
async def test_asyncssh_bytes_and_none_streams_narrowed_cleanly(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``probe_host`` and ``stand_provision`` handle ``bytes`` and ``None`` SSH streams cleanly."""
    kh = tmp_path / "known_hosts"
    kh.write_text("127.0.0.1 ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIMockHostKey\n", encoding="utf-8")
    k_bot = tmp_path / "evalbot_key"
    k_seed = tmp_path / "eval_seed_key"
    k_bot.write_text("mock-bot", encoding="utf-8")
    k_seed.write_text("mock-seed", encoding="utf-8")

    class _FakeProbeConn:
        async def run(self, cmd: str, input: str | None = None, check: bool = False) -> _BytesAsyncProc:
            _ = (input, check)
            if "python3 -" in cmd:
                return _BytesAsyncProc(exit_status=1, stdout=None, stderr=b"err:\xffbad-utf8\n")
            return _BytesAsyncProc(exit_status=0, stdout=b"ok\n", stderr=None)

    @asynccontextmanager
    async def _fake_probe_connect(*args: Any, **kwargs: Any):
        _ = (args, kwargs)
        yield _FakeProbeConn()

    monkeypatch.setattr(probe_host.asyncssh, "connect", _fake_probe_connect)
    with pytest.raises(RuntimeError, match="err:\ufffdbad-utf8"):
        await probe_host.capture_remote_inventory(
            host="10.0.1.50",
            username="eval-seed",
            key_path=k_seed,
            known_hosts=kh,
        )

    class _FakeStandConn:
        def __init__(self, username: str) -> None:
            self.username = username

        async def run(self, cmd: str, input: str | None = None, check: bool = False) -> _BytesAsyncProc:
            _ = (input, check)
            if cmd == "id -un":
                return _BytesAsyncProc(exit_status=0, stdout=f"{self.username}\n".encode(), stderr=None)
            return _BytesAsyncProc(
                exit_status=0,
                stdout=json.dumps({"checks": {"wg_up": True}}).encode("utf-8") + b"\n",
                stderr=None,
            )

    @asynccontextmanager
    async def _fake_stand_connect(*args: Any, **kwargs: Any):
        _ = args
        yield _FakeStandConn(str(kwargs.get("username", "")))

    monkeypatch.setattr(stand_provision.asyncssh, "connect", _fake_stand_connect)
    host = stand_provision.StandHostSpec(
        name="gw-01",
        role="gw-01",
        public_ip="203.0.113.10",
        vpc_ip="10.124.0.10",
        stand_ip="10.0.1.1",
        admin_user="root",
    )
    report = await stand_provision.verify_stand_host(
        host,
        evalbot_key_path=k_bot,
        eval_seed_key_path=k_seed,
        known_hosts=kh,
    )
    assert report["evalbot_ssh_ok"] is True
    assert report["eval_seed_ssh_ok"] is True
    assert report["checks"] == {"wg_up": True}


# ---------------------------------------------------------------------------
# 3. Safe mtime/size-aware IP-map caching in baseline_cycle.py
# ---------------------------------------------------------------------------


def test_load_forbidden_public_ip_map_caches_invalidates_and_isolates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``load_forbidden_public_ip_map`` caches reads, isolates returned copies, and invalidates on disk change."""
    topo = tmp_path / "topology.json"
    topo.write_text(
        json.dumps(
            {
                "gpu_host": {"name": "gpu-l40", "public_ip": "198.51.100.10"},
                "vps_hosts": {
                    "web-01": {"public_ip": "198.51.100.11", "stand_ip": "10.0.1.11"},
                },
            }
        ),
        encoding="utf-8",
    )
    resolved_topo = topo.resolve()

    read_calls = 0
    orig_read_text = Path.read_text

    def _counting_read_text(self: Path, *args: Any, **kwargs: Any) -> str:
        nonlocal read_calls
        if self.resolve() == resolved_topo:
            read_calls += 1
        return orig_read_text(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", _counting_read_text)

    # First read populates cache; second read hits cache without re-reading disk
    first = baseline_cycle.load_forbidden_public_ip_map(topo)
    assert first == {"198.51.100.10": "gpu-l40", "198.51.100.11": "10.0.1.11"}
    assert read_calls == 1

    # Mutating caller's dict MUST NOT corrupt the cache
    first["203.0.113.99"] = "poison"
    second = baseline_cycle.load_forbidden_public_ip_map(topo)
    assert second == {"198.51.100.10": "gpu-l40", "198.51.100.11": "10.0.1.11"}
    assert "203.0.113.99" not in second
    assert read_calls == 1

    # Same-size mutation with bumped mtime_ns MUST invalidate immediately
    prev_mtime_ns = resolved_topo.stat().st_mtime_ns
    topo.write_text(
        json.dumps(
            {
                "gpu_host": {"name": "gpu-l40", "public_ip": "198.51.100.20"},
                "vps_hosts": {
                    "web-01": {"public_ip": "198.51.100.11", "stand_ip": "10.0.1.11"},
                },
            }
        ),
        encoding="utf-8",
    )
    os.utime(resolved_topo, ns=(prev_mtime_ns + 1_000_000, prev_mtime_ns + 1_000_000))

    third = baseline_cycle.load_forbidden_public_ip_map(topo)
    assert third == {"198.51.100.20": "gpu-l40", "198.51.100.11": "10.0.1.11"}
    assert read_calls == 2

    # Different-size mutation also invalidates cleanly
    topo.write_text(
        json.dumps(
            {
                "gpu_host": {"name": "gpu-l40", "public_ip": "198.51.100.20"},
                "vps_hosts": {
                    "web-01": {"public_ip": "198.51.100.11", "stand_ip": "10.0.1.11"},
                    "srv-1c": {"public_ip": "198.51.100.12", "stand_ip": "10.0.1.12"},
                },
            }
        ),
        encoding="utf-8",
    )
    fourth = baseline_cycle.load_forbidden_public_ip_map(topo)
    assert fourth["198.51.100.12"] == "10.0.1.12"
    assert read_calls == 3

    # Deleting file evicts cache and returns empty dict
    topo.unlink()
    assert baseline_cycle.load_forbidden_public_ip_map(topo) == {}


# ---------------------------------------------------------------------------
# 4. Dead private cleanup & zero unreclaimed mkdtemp() leaks
# ---------------------------------------------------------------------------


def test_dead_symbols_removed() -> None:
    """Verified zero-caller dead symbols are absent from their modules."""
    assert not hasattr(results, "_sha256_json")
    assert not hasattr(system_suite, "_parse_sse_text")
    assert not hasattr(inventory, "VALID_CODE_PREFIXES")


def test_no_raw_mkdtemp_calls_in_eval_package() -> None:
    """Zero raw ``mkdtemp()`` calls remain in ``stackhand/eval/``."""
    eval_root = REPO_ROOT / "stackhand" / "eval"
    offenders: list[str] = []
    for py_file in sorted(eval_root.glob("*.py")):
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                func = node.func
                if (isinstance(func, ast.Attribute) and func.attr == "mkdtemp") or (
                    isinstance(func, ast.Name) and func.id == "mkdtemp"
                ):
                    offenders.append(f"{py_file.name}:{node.lineno}")
    assert offenders == [], f"Unreclaimed mkdtemp() calls found: {offenders}"


@pytest.mark.asyncio
async def test_tempdirs_reclaimed_when_work_dir_omitted_and_preserved_when_provided(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Auto-created temp directories are reclaimed on return; explicit ``work_dir`` is preserved."""
    created_paths: list[Path] = []
    orig_temp_dir = tempfile.TemporaryDirectory

    class _TrackingTemporaryDirectory(orig_temp_dir):  # type: ignore[misc,valid-type]
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            super().__init__(*args, **kwargs)
            created_paths.append(Path(self.name))

    monkeypatch.setattr(tempfile, "TemporaryDirectory", _TrackingTemporaryDirectory)

    # 1. system_suite.run_system_variant with work_dir=None (fast unknown-id path + real variant)
    res_sys = await system_suite.run_system_variant(
        system_suite.SystemVariantSpec(
            test_id="system/chat-limit/01-third-answer-closes-chat",
            variant="default",
            test_hash="0" * 64,
            acceptance_id="F06-T02",
            title="third answer closes chat",
        ),
        work_dir=None,
    )
    assert res_sys.status == "pass"

    # 2. chains_runner.run_chain06_decline_button_branch with work_dir=None
    res_decline = await chains_runner.run_chain06_decline_button_branch(work_dir=None)
    assert res_decline["passed"] is True

    # Every auto-created TemporaryDirectory MUST be reclaimed already
    assert len(created_paths) >= 2
    leaked = [str(p) for p in created_paths if p.exists()]
    assert leaked == [], f"Leaked temporary directories: {leaked}"

    # 3. Caller-provided work_dir MUST NOT be deleted
    caller_dir = tmp_path / "caller_owned_workdir"
    res_decline_owned = await chains_runner.run_chain06_decline_button_branch(work_dir=caller_dir)
    assert res_decline_owned["passed"] is True
    assert caller_dir.is_dir()
