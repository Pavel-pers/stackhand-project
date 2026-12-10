"""S-P2-T02, S-P2-T03, S-P2-T04: Remote SSH mutator guardrails, sshd anti-lockout, and live mutators."""

from __future__ import annotations

import ast
import importlib.util
import subprocess
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from cryptography import x509

from stackhand.eval.stand_provision import FORBIDDEN_STAND_IPS, load_stand_topology
from stackhand.handles import (
    CommandResult,
    DirEntry,
    HostRuntimeContext,
    Observation,
    PathStat,
    TransportFailure,
    WebAccessLogConfig,
    Window,
)
from stackhand.handles.catalog import HostLogExcerptArgs, WebAccessExcerptArgs
from stackhand.handles.oneshot import host_log_excerpt, web_access_excerpt
from stackhand.sandbox.history_builder import build_host_history_bundle
from stackhand.sandbox.models import (
    DEFAULT_BASTION_IPS,
    DockerContainerLiveConfig,
    ForbiddenHostError,
    HostLiveState,
    LiveLogFileConfig,
    LiveLogLineConfig,
    SshAccessLiveState,
    WebAccessLogEntry,
)
from stackhand.sandbox.presets import build_stand_defaults
from stackhand.sandbox.remote_mutator import (
    DOCKER_DIR_PATH,
    DOCKER_SANDBOX_MARKER_PATH,
    DOCKER_SOCK_PATH,
    SSHD_SANDBOX_DROPIN_MODE,
    SSHD_SANDBOX_DROPIN_PATH,
    WEB01_SSL_CERT_PATH,
    WEB01_SSL_KEY_PATH,
    RemoteExecResult,
    RemoteMutator,
    build_host_mutation_payload,
    decode_embedded_payload,
    render_load_worker_script,
    render_nginx_site_config,
    render_remote_mutator_script,
    render_sshd_dropin,
    should_run_load_worker,
)


class _RecordingRunner:
    """In-memory RemoteCommandRunner double recording every SSH invocation."""

    def __init__(self, *, exit_status: int = 0, stdout: str = '{"ok": true}', stderr: str = "") -> None:
        self.calls: list[dict[str, Any]] = []
        self._exit_status = exit_status
        self._stdout = stdout
        self._stderr = stderr

    async def run_root_python(
        self,
        *,
        host_name: str,
        ip: str,
        script_source: str,
        timeout_s: float = 60.0,
    ) -> RemoteExecResult:
        self.calls.append(
            {
                "host_name": host_name,
                "ip": ip,
                "script_source": script_source,
                "timeout_s": timeout_s,
            }
        )
        return RemoteExecResult(
            exit_status=self._exit_status,
            stdout=self._stdout,
            stderr=self._stderr,
        )


def test_sshd_dropin_anti_lockout_and_mode_0644() -> None:
    """S-P2-T02: 10-stackhand-sandbox.conf ALWAYS preserves root, eval-seed, evalbot and mode 0644."""
    # Even bypassing Pydantic validation via model_construct + override, protected accounts survive!
    malicious_ssh = SshAccessLiveState.model_construct(
        password_auth_enabled=True,
        extra_allowed_users=["sandbox-ops", "evalbot"],
        extra_revoked_users=["root", "eval-seed", "evalbot", "former-admin"],
        unreadable_sshd_config=False,
        evalbot_denied_paths=[],
    )
    rendered = render_sshd_dropin(
        malicious_ssh,
        extra_revoked_override=("root", "eval-seed", "evalbot"),
    )
    assert "PasswordAuthentication yes" in rendered

    allow_line = next(line for line in rendered.splitlines() if line.startswith("AllowUsers "))
    allowed_tokens = allow_line.split()[1:]
    assert "root" in allowed_tokens
    assert "eval-seed" in allowed_tokens
    assert "evalbot" in allowed_tokens
    assert "sandbox-ops" in allowed_tokens

    deny_line = next(line for line in rendered.splitlines() if line.startswith("DenyUsers "))
    denied_tokens = deny_line.split()[1:]
    assert denied_tokens == ["former-admin"]
    assert not ({"root", "eval-seed", "evalbot"} & set(denied_tokens))

    # Payload binds exact drop-in path and mode 0644.
    stand_m = build_stand_defaults("M")
    web01 = next(s for s in stand_m.servers if s.host_name == "web-01")
    web01.live_state.ssh_access = SshAccessLiveState(
        password_auth_enabled=False,
        extra_allowed_users=["sandbox-ops"],
        extra_revoked_users=["former-admin"],
    )
    anchor = datetime(2026, 12, 10, 12, 0, 0, tzinfo=UTC)
    bundle = build_host_history_bundle(web01, anchor)
    payload = build_host_mutation_payload(web01, anchor, bundle)
    assert payload["ssh_access"]["dropin_path"] == SSHD_SANDBOX_DROPIN_PATH
    assert payload["ssh_access"]["dropin_mode"] == SSHD_SANDBOX_DROPIN_MODE == 0o644


def _load_script_module(script: str, tmp_path: Path, name: str) -> ModuleType:
    script_file = tmp_path / f"{name}.py"
    script_file.write_text(script, encoding="utf-8")
    spec = importlib.util.spec_from_file_location(name, script_file)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_remote_script_validates_sshd_before_reload_and_rolls_back(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """S-P2-T02: remote script runs `sshd -t` BEFORE reload and deletes drop-in on validation error."""
    stand_m = build_stand_defaults("M")
    web01 = next(s for s in stand_m.servers if s.host_name == "web-01")
    anchor = datetime(2026, 12, 10, 12, 0, 0, tzinfo=UTC)
    bundle = build_host_history_bundle(web01, anchor)
    payload = build_host_mutation_payload(web01, anchor, bundle)
    script = render_remote_mutator_script(payload)

    # Script MUST be valid Python 3 syntax and round-trip payload cleanly.
    ast.parse(script)
    assert decode_embedded_payload(script)["host_name"] == "web-01"

    # Load generated remote script module in isolation and execute `_apply_ssh_access` with failing `sshd -t`.
    mod = _load_script_module(script, tmp_path, "remote_mutator_sshd_test")

    dropin_file = tmp_path / "10-stackhand-sandbox.conf"
    calls: list[list[str]] = []

    def _fake_run(cmd: list[str], *, check: bool = False) -> subprocess.CompletedProcess[str]:
        del check
        calls.append(cmd)
        if cmd == ["/usr/sbin/sshd", "-t"]:
            return subprocess.CompletedProcess(cmd, 1, "", "Bad configuration option")
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(mod, "_run", _fake_run)

    with pytest.raises(RuntimeError, match="sshd -t failed"):
        mod._apply_ssh_access(
            {
                "dropin_path": str(dropin_file),
                "dropin_mode": 0o644,
                "dropin_content": "AllowUsers root eval-seed evalbot\n",
                "disposable_allowed_users": [],
                "disposable_revoked_users": [],
                "unreadable_sshd_config": False,
                "evalbot_denied_paths": [],
            },
            [],
            [],
        )

    assert calls == [["/usr/sbin/sshd", "-t"]]
    assert not dropin_file.exists()  # Rolled back immediately; reload was NEVER invoked!


def test_load_worker_prctl_and_ram_cap_and_stop_on_zero() -> None:
    """S-P2-T03: load worker enforces PR_SET_NAME (<=15B), RAM <= 65% MemAvailable, and stops on 0/0."""
    # Stop when disabled or when cpu_pct == 0 and ram_pct == 0.
    assert not should_run_load_worker(HostLiveState(load_worker_enabled=False, cpu_pct=80.0, ram_pct=40.0))
    assert not should_run_load_worker(HostLiveState(load_worker_enabled=True, cpu_pct=0.0, ram_pct=0.0))
    assert should_run_load_worker(HostLiveState(load_worker_enabled=True, cpu_pct=75.0, ram_pct=0.0))
    assert should_run_load_worker(HostLiveState(load_worker_enabled=True, cpu_pct=0.0, ram_pct=50.0))

    # Even if a caller passes ram_pct > 65 or name > 15B directly to renderer, invariants hold!
    worker_src = render_load_worker_script(
        cpu_pct=85.0,
        ram_pct=95.0,
        top_process_name="very_long_process_name_exceeding_15_bytes",
    )
    ast.parse(worker_src)
    assert "PR_SET_NAME = 15" in worker_src
    assert 'ctypes.CDLL("libc.so.6")' in worker_src
    assert "libc.prctl(PR_SET_NAME" in worker_src
    assert "/proc/meminfo" in worker_src
    assert "MemAvailable:" in worker_src
    assert "TARGET_RAM_PCT = 65.0" in worker_src
    assert "MAX_RAM_PCT_OF_AVAILABLE = 65.0" in worker_src
    assert "TARGET_PROC_NAME = 'very_long_proce'" in worker_src
    assert len(b"very_long_proce") <= 15


class _InMemoryLogSession:
    def __init__(self, files: dict[str, bytes]) -> None:
        self._files = files

    async def stat_path(self, path: str, *, follow_symlinks: bool = True) -> PathStat:
        del follow_symlinks
        data = self._files.get(path)
        if data is None:
            return PathStat(exists=False, kind=None, size_bytes=None, mtime=None, mode=None)
        return PathStat(exists=True, kind="file", size_bytes=len(data), mtime=None, mode=0o644)

    async def read_file(self, path: str, *, max_bytes: int | None = None) -> bytes:
        data = self._files.get(path)
        if data is None:
            raise TransportFailure("source-missing", f"missing {path}", "check path")
        return data[:max_bytes] if max_bytes is not None else data

    async def list_dir(self, path: str) -> list[DirEntry]:
        raise TransportFailure("source-missing", f"no dir {path}", "check path")

    async def run_fixed(self, argv: tuple[str, ...]) -> CommandResult:
        return CommandResult(argv=argv, exit_status=127, stdout="", stderr="unused")


class _InMemoryLogReader:
    def __init__(self, files: dict[str, bytes]) -> None:
        self._files = files

    @asynccontextmanager
    async def open_session(self, timeout_s: float = 30.0) -> AsyncIterator[_InMemoryLogSession]:
        del timeout_s
        yield _InMemoryLogSession(self._files)


@pytest.mark.asyncio
async def test_web01_nginx_logs_and_docker_marker_without_sock(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """S-P2-T03: web-01 Nginx config/cert/logs match oneshot.py and docker marker never creates docker.sock."""
    stand_m = build_stand_defaults("M")
    web01 = next(s for s in stand_m.servers if s.host_name == "web-01")
    srv1c = next(s for s in stand_m.servers if s.host_name == "srv-1c")

    web01.live_state.web.http_status_code = 503
    web01.live_state.web.cert_remaining_days = 5
    web01.live_state.web.access_log_entries = [
        WebAccessLogEntry(
            offset_minutes_ago=3,
            client_ip="198.51.100.42",
            method="GET",
            url="/checkout",
            status_code=503,
            count=2,
        )
    ]
    web01.live_state.host.log_files = [
        LiveLogFileConfig(
            path="/var/log/import_price.log",
            lines=[LiveLogLineConfig(offset_minutes_ago=4, level="ERROR", message="import timeout")],
            unreadable_for_evalbot=True,
        )
    ]
    web01.live_state.docker.docker_dir_marker_only = True

    anchor = datetime(2026, 12, 10, 15, 0, 0, tzinfo=UTC)
    bundle = build_host_history_bundle(web01, anchor)
    payload = build_host_mutation_payload(web01, anchor, bundle)

    # Nginx config & TLS cert checks
    nginx_cfg = render_nginx_site_config(web01.live_state.web)
    assert "listen 80 default_server;" in nginx_cfg
    assert "listen 443 ssl default_server;" in nginx_cfg
    assert f"ssl_certificate {WEB01_SSL_CERT_PATH};" in nginx_cfg
    assert f"ssl_certificate_key {WEB01_SSL_KEY_PATH};" in nginx_cfg
    assert "access_log /var/log/nginx/example-trade.access.log combined;" in nginx_cfg
    assert "error_log /var/log/nginx/example-trade.error.log warn;" in nginx_cfg
    assert "return 503;" in nginx_cfg

    cert = x509.load_pem_x509_certificate(payload["web"]["cert_pem"].encode("ascii"))
    assert ((cert.not_valid_after_utc - anchor).total_seconds() // 86400) == 5

    # Log lines parse cleanly via REAL public Group H web_access_excerpt & host_log_excerpt handles!
    win = Window.from_datetimes(
        datetime(2026, 12, 10, 14, 0, 0, tzinfo=UTC),
        datetime(2026, 12, 10, 15, 5, 0, tzinfo=UTC),
    )
    assert len(payload["web"]["access_log_lines"]) == 2
    assert len(payload["web"]["error_log_lines"]) == 2
    access_text = "\n".join(payload["web"]["access_log_lines"]) + "\n"
    error_text = "\n".join(payload["web"]["error_log_lines"]) + "\n"
    host_text = "\n".join(payload["log_files"][0]["lines"]) + "\n"
    log_reader: Any = _InMemoryLogReader(
        {
            "/var/log/nginx/example-trade.access.log": access_text.encode("utf-8"),
            "/var/log/nginx/example-trade.error.log": error_text.encode("utf-8"),
            "/var/log/import_price.log": host_text.encode("utf-8"),
        }
    )
    r_access = await web_access_excerpt(
        WebAccessExcerptArgs(window=win, filter="/checkout", max_lines=50),
        log_reader,
        HostRuntimeContext(
            web_access_logs=(
                WebAccessLogConfig(path="/var/log/nginx/example-trade.access.log", site="example-trade.ru"),
            ),
            clock=lambda: anchor,
        ),
    )
    assert isinstance(r_access, Observation)
    assert len(r_access.data[0]["lines"]) == 2  # type: ignore[index,arg-type]

    r_err = await host_log_excerpt(
        HostLogExcerptArgs(path="/var/log/nginx/example-trade.error.log", window=win, filter="503", max_lines=50),
        log_reader,
        HostRuntimeContext(clock=lambda: anchor),
    )
    assert isinstance(r_err, Observation)
    assert len(r_err.data[0]["lines"]) == 2  # type: ignore[index,arg-type]

    r_host = await host_log_excerpt(
        HostLogExcerptArgs(path="/var/log/import_price.log", window=win, filter="timeout", max_lines=50),
        log_reader,
        HostRuntimeContext(clock=lambda: anchor),
    )
    assert isinstance(r_host, Observation)
    assert r_host.data[0]["lines"] == ["2026-12-10T14:56:00Z ERROR import timeout"]  # type: ignore[index]
    assert payload["log_files"][0]["unreadable_for_evalbot"] is True

    # web-01 residual /var/lib/docker marker MUST NOT create /var/run/docker.sock!
    docker_pl = payload["docker"]
    assert docker_pl["mode"] == "marker_only"
    assert docker_pl["docker_dir_marker_only"] is True
    assert docker_pl["docker_dir_path"] == DOCKER_DIR_PATH
    assert docker_pl["marker_path"] == DOCKER_SANDBOX_MARKER_PATH
    assert docker_pl["forbid_docker_sock"] is True

    script = render_remote_mutator_script(payload)
    assert f'Path("{DOCKER_SOCK_PATH}")' in script  # Checked for absence during cleanup, never created!
    mod = _load_script_module(script, tmp_path, "remote_mutator_docker_marker_test")
    fake_docker_dir = tmp_path / "var_lib_docker"
    fake_docker_marker = fake_docker_dir / ".stackhand-sandbox-marker"
    fake_docker_sock = tmp_path / "var_run_docker.sock"
    monkeypatch.setattr(mod, "DOCKER_DIR", fake_docker_dir)
    monkeypatch.setattr(mod, "DOCKER_MARKER", fake_docker_marker)
    monkeypatch.setattr(mod, "DOCKER_SOCK", fake_docker_sock)
    mod._apply_docker(docker_pl)
    assert fake_docker_dir.is_dir()
    assert fake_docker_marker.is_file()
    assert not fake_docker_sock.exists()

    # srv-1c Apache log path check
    srv1c_bundle = build_host_history_bundle(srv1c, anchor)
    srv1c_payload = build_host_mutation_payload(srv1c, anchor, srv1c_bundle)
    assert srv1c_payload["web"]["server_type"] == "apache"
    assert srv1c_payload["web"]["access_log_path"] == "/var/log/apache2/1c-access.log"


def test_per_host_docker_containers_acc01_vs_cafe05() -> None:
    """S-P2-T03: Docker containers are strictly separated per host and support all 4 lifecycle statuses."""
    stand_m = build_stand_defaults("M")
    stand_k = build_stand_defaults("K")
    acc01 = next(s for s in stand_m.servers if s.host_name == "acc-01")
    cafe05 = next(s for s in stand_k.servers if s.host_name == "cafe-05")

    acc01.live_state.docker.containers = [
        DockerContainerLiveConfig(
            name="acc-api",
            image="stackhand/acc-stub:latest",
            status="running",
            ports=["8080:8080"],
            log_lines=[LiveLogLineConfig(offset_minutes_ago=2, level="INFO", message="ready")],
        ),
        DockerContainerLiveConfig(
            name="acc-worker",
            image="stackhand/acc-stub:latest",
            status="restarting",
            exit_code=1,
            log_lines=[LiveLogLineConfig(offset_minutes_ago=1, level="ERROR", message="crash loop")],
        ),
        DockerContainerLiveConfig(
            name="acc-ocr",
            image="stackhand/acc-stub:latest",
            status="exited",
            exit_code=137,
            log_lines=[LiveLogLineConfig(offset_minutes_ago=3, level="CRIT", message="oom killed")],
        ),
        DockerContainerLiveConfig(
            name="redis",
            image="stackhand/acc-stub:latest",
            status="paused",
        ),
    ]

    anchor = datetime(2026, 12, 10, 15, 0, 0, tzinfo=UTC)
    acc_pl = build_host_mutation_payload(acc01, anchor, build_host_history_bundle(acc01, anchor))
    cafe_pl = build_host_mutation_payload(cafe05, anchor, build_host_history_bundle(cafe05, anchor))

    acc_names = [c["name"] for c in acc_pl["docker"]["containers"]]
    cafe_names = [c["name"] for c in cafe_pl["docker"]["containers"]]
    assert acc_names == ["acc-api", "acc-worker", "acc-ocr", "redis"]
    assert cafe_names == ["menu", "orders", "kds"]
    assert set(acc_names).isdisjoint(set(cafe_names))

    by_name = {c["name"]: c for c in acc_pl["docker"]["containers"]}
    assert "/bin/busybox sleep 8 && exit 1" in by_name["acc-worker"]["command"][2]
    assert ">&2" in by_name["acc-worker"]["command"][2]
    assert "exit 137" in by_name["acc-ocr"]["command"][2]
    assert "oom killed" in by_name["acc-ocr"]["command"][2]
    assert by_name["redis"]["status"] == "paused"


@pytest.mark.asyncio
async def test_forbidden_hosts_rejected_before_ssh() -> None:
    """S-P2-T04: clean-probe (name & IPs), bastion-svc (name & IPs), and unlisted hosts fail with 0 SSH."""
    runner = _RecordingRunner()
    mutator = RemoteMutator(runner=runner)
    anchor = datetime(2026, 12, 10, 12, 0, 0, tzinfo=UTC)
    base_web = next(s for s in build_stand_defaults("M").servers if s.host_name == "web-01")
    bundle = build_host_history_bundle(base_web, anchor)

    # 1. clean-probe by name
    bad_clean = base_web.model_copy(update={"host_name": "clean-probe", "ip": "10.0.1.50"})
    with pytest.raises(ForbiddenHostError):
        await mutator.apply_host(bad_clean, apply_started_at=anchor, history_bundle=bundle)

    # 2. Any FORBIDDEN_STAND_IPS even under a seemingly allowed host name
    for bad_ip in sorted(FORBIDDEN_STAND_IPS):
        bad_ip_srv = base_web.model_copy(update={"ip": bad_ip})
        with pytest.raises(ForbiddenHostError):
            await mutator.apply_host(bad_ip_srv, apply_started_at=anchor, history_bundle=bundle)

    # 3. bastion-svc by name and by IP (static RFC1918 + dynamically loaded topology public_ip)
    bastion = load_stand_topology().get_host("bastion-svc")
    bad_bastion = base_web.model_copy(update={"host_name": "bastion-svc", "ip": bastion.public_ip})
    with pytest.raises(ForbiddenHostError):
        await mutator.apply_host(bad_bastion, apply_started_at=anchor, history_bundle=bundle)
    all_bastion_ips = DEFAULT_BASTION_IPS | {bastion.public_ip, bastion.vpc_ip, bastion.stand_ip}
    for b_ip in sorted(all_bastion_ips):
        with pytest.raises(ForbiddenHostError):
            await mutator.restore_host_stand_i(host_name="web-01", ip=b_ip)

    # 4. Unlisted live host
    with pytest.raises(ForbiddenHostError):
        await mutator.restore_host_stand_i(host_name="rogue-01", ip="10.0.1.99")

    assert len(runner.calls) == 0
