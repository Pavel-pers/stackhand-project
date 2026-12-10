"""Shared real-integration test helpers for Phase A-05 (A10, A11, A15, A16).

Wires together ALL real merged stack components:
- Group I: real `ScriptedAttemptClient` (`I06`, with `.assert_complete()`), `TurnRunner`,
  `ContextBudgetGate`, `SessionCallBudget`, `make_scripted_tool_reply`, `make_scripted_raw_reply`.
- Group H: real local AsyncSSH/SFTP `FixtureHost`, real `Connection`, `HostReader`,
  `HostReader.preflight`, `HostReader.recheck_install_rights`, real `HandleExecutor`,
  `HostRuntimeContext`, `available("inspector")`, `INSPECTOR_CHECKLIST`.
- Group U: real SQLite `ServerRepository`, `JournalStore`, `H04PreflightChecker`,
  `LangGraphSessionRunner(add_graph=build_add_graph(deps))`, `SessionManager`, and FastAPI `create_app`.
"""

from __future__ import annotations

import json
import shlex
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime
from typing import Any

from pytests.handles._ssh_fixture import FixtureHost, generate_test_cert_pem
from stackhand.agents import (
    DEFAULT_ADD_INSTALL_POLICIES,
    InspectorFormProjection,
)
from stackhand.app.preflight import H04PreflightChecker
from stackhand.app.schemas import (
    ConfirmInput,
    CreateSessionRequest,
    DeclineInput,
    RemarkInput,
    ReplyInput,
    SessionInputRequest,
    StopInput,
)
from stackhand.app.servers import ServerFormInput, TransportCredentials, validate_server_form
from stackhand.app.sessions import SessionManager
from stackhand.handles import (
    Connection,
    HostReader,
    HostRuntimeContext,
    InstallPolicy,
    ProfileInstallPolicies,
)
from stackhand.inference import (
    QWEN38_27B_PROFILE,
    ScriptedAttemptClient,
    ScriptedProvenance,
    ScriptedStepInput,
)

from .helpers_a03 import get_real_qwen38_gate, make_sqlite_env, read_dispatch_validations, step_utc_clock
from .helpers_a04 import assert_no_secret_leak, seed_server_for_fixture_host

HOST_INSTALL_STEP: tuple[str, ...] = DEFAULT_ADD_INSTALL_POLICIES.host.steps[0]
WEB_INSTALL_STEP: tuple[str, ...] = (
    DEFAULT_ADD_INSTALL_POLICIES.web.steps[0]
    if DEFAULT_ADD_INSTALL_POLICIES.web is not None
    else ("/usr/local/libexec/stackhand-h05-probe", "apply", "host-web")
)
DOCKER_INSTALL_STEP: tuple[str, ...] = (
    DEFAULT_ADD_INSTALL_POLICIES.docker.steps[0]
    if DEFAULT_ADD_INSTALL_POLICIES.docker is not None
    else ("/usr/local/libexec/stackhand-h05-probe", "apply", "host-docker")
)


def make_a05_client(
    steps: Sequence[ScriptedStepInput],
    *,
    fixture_ref: str = "a05-scenario",
    seed: int = 42,
) -> ScriptedAttemptClient:
    """Create a strict I06 `ScriptedAttemptClient` pinned to Qwen3.8-27B config."""
    return ScriptedAttemptClient(
        steps,
        config=QWEN38_27B_PROFILE.to_model_config(seed=seed),
        provenance=ScriptedProvenance(
            leaf_version="0.5",
            fixture_ref=fixture_ref,
        ),
    )


def allow_install_profiles(
    host: FixtureHost,
    profiles: Sequence[str] = ("host",),
    policies: ProfileInstallPolicies = DEFAULT_ADD_INSTALL_POLICIES,
) -> None:
    """Grant passwordless sudo on `FixtureHost` for the specified install profiles."""
    mapping: dict[str, InstallPolicy] = {str(k): v for k, v in policies.as_mapping().items()}
    for profile in profiles:
        policy = mapping.get(profile)
        if policy is not None:
            for step in policy.steps:
                host.allow_sudo_step(step)


def configure_inspection_host(
    host: FixtureHost,
    *,
    packages: Sequence[tuple[str, str]] = (("openssh-server", "8.9p1"),),
    services_lines: Sequence[str] = ("ssh.service loaded active running OpenBSD Secure Shell server",),
    ports_lines: Sequence[str] = ('tcp LISTEN 0 128 0.0.0.0:22 0.0.0.0:* users:(("sshd",pid=101,fd=3))',),
    cron_backup_line: str | None = None,
    backup_files: Mapping[str, bytes | str] | None = None,
    nginx_dump: str | None = None,
    nginx_active: bool = False,
    web_log_files: Mapping[str, str] | None = None,
    docker_active: bool = False,
    docker_containers: Sequence[Mapping[str, Any]] | None = None,
    allowed_profiles: Sequence[str] = ("host",),
    policies: ProfileInstallPolicies = DEFAULT_ADD_INSTALL_POLICIES,
) -> None:
    """Populate realistic Linux inspection files & read-only command outputs on `FixtureHost`."""
    host.write_fixture_file(
        "/proc/cpuinfo",
        (
            "processor\t: 0\nmodel name\t: Intel Xeon E5-2680\n\n"
            "processor\t: 1\nmodel name\t: Intel Xeon E5-2680\n"
        ),
    )
    host.write_fixture_file(
        "/proc/meminfo",
        "MemTotal:       8192000 kB\nMemAvailable:   6144000 kB\nSwapTotal:      2048000 kB\n",
    )
    host.write_fixture_file(
        "/etc/os-release",
        'PRETTY_NAME="Ubuntu 22.04.5 LTS"\nID=ubuntu\nVERSION_ID="22.04"\n',
    )
    host.write_fixture_file("/proc/mounts", "/dev/vda1 / ext4 rw,relatime 0 0\n")
    host.write_fixture_file("/etc/ssh/sshd_config", "PermitRootLogin no\nPasswordAuthentication no\n")
    host.write_fixture_file("/var/log/syslog", "2026-12-08T08:00:00Z host kernel: ok\n")
    host.write_fixture_file("/var/log/auth.log", "2026-12-08T08:00:00Z sshd: ok\n")

    if cron_backup_line is not None:
        host.write_fixture_file("/etc/cron.d/nightly-backup", cron_backup_line.rstrip("\n") + "\n")

    if backup_files is not None:
        for path, content in backup_files.items():
            host.write_fixture_file(
                path,
                content,
                mtime=datetime(2026, 12, 8, 2, 0, 0, tzinfo=UTC),
            )

    if web_log_files is not None:
        for path, content in web_log_files.items():
            host.write_fixture_file(
                path,
                content,
                mtime=datetime(2026, 12, 8, 7, 45, 0, tzinfo=UTC),
            )

    host.exact_commands["/usr/bin/lsblk -J -b -o NAME,SIZE,TYPE,MODEL,ROTA,MOUNTPOINT"] = (
        0,
        json.dumps(
            {
                "blockdevices": [
                    {
                        "name": "vda",
                        "size": 80_000_000_000,
                        "type": "disk",
                        "model": "VirtIO",
                        "rota": False,
                        "mountpoint": "/",
                    }
                ]
            }
        ),
        "",
    )
    host.exact_commands["/usr/bin/lspci"] = (0, "00:00.0 Host bridge: QEMU\n", "")
    host.exact_commands["/usr/bin/systemd-detect-virt"] = (0, "kvm\n", "")
    host.exact_commands["/usr/bin/uname -r"] = (0, "5.15.0-119-generic\n", "")
    host.exact_commands["/usr/bin/dpkg-query -W '-f=${Package}\t${Version}\n'"] = (
        0,
        "".join(f"{pkg}\t{ver}\n" for pkg, ver in packages),
        "",
    )
    host.exact_commands[
        "/usr/bin/systemctl list-units --type=service --all --no-pager --no-legend --plain"
    ] = (0, "\n".join(services_lines) + "\n", "")
    host.exact_commands["/usr/bin/ps -eo pid=,ppid=,user=,stat=,comm=,args= --no-headers"] = (
        0,
        "101 1 root Ss sshd /usr/sbin/sshd -D\n",
        "",
    )
    host.exact_commands["/usr/bin/ss -tulnpH"] = (0, "\n".join(ports_lines) + "\n", "")
    host.exact_commands["/usr/bin/df -B1 -P -T"] = (
        0,
        (
            "Filesystem Type 1B-blocks Used Available Capacity Mounted on\n"
            "/dev/vda1 ext4 80000000000 20000000000 60000000000 25% /\n"
        ),
        "",
    )
    host.exact_commands[
        "/usr/bin/systemctl list-timers --all --no-pager --no-legend --plain"
    ] = (0, "Tue 2026-12-08 08:00:00 UTC 1h left n/a n/a logrotate.timer logrotate.service\n", "")

    host.exact_commands["/usr/bin/systemctl is-active nginx"] = (
        (0, "active\n", "") if nginx_active else (3, "inactive\n", "")
    )
    host.exact_commands["/usr/bin/systemctl is-active apache2"] = (3, "inactive\n", "")
    host.exact_commands["/usr/bin/systemctl is-active httpd"] = (3, "inactive\n", "")
    host.exact_commands["/usr/bin/systemctl is-active docker"] = (
        (0, "active\n", "") if docker_active else (3, "inactive\n", "")
    )

    if nginx_dump is not None:
        host.exact_commands["/usr/sbin/nginx -T"] = (0, nginx_dump, "")
        cert_pem = generate_test_cert_pem(
            "portal.example.com",
            datetime(2026, 1, 1, 0, 0, 0, tzinfo=UTC),
            datetime(2027, 1, 1, 0, 0, 0, tzinfo=UTC),
        )
        host.write_fixture_file("/etc/ssl/certs/portal.pem", cert_pem)

    if docker_containers is not None:
        ps_lines = []
        inspect_rows = []
        ids = []
        for idx, c in enumerate(docker_containers, start=1):
            cid = str(c.get("id", f"111122223333444{idx}"))
            ids.append(cid)
            ps_lines.append(
                json.dumps(
                    {
                        "ID": cid,
                        "Names": str(c.get("name", f"app-{idx}")),
                        "Image": str(c.get("image", "app:latest")),
                        "Status": str(c.get("status", "Up 2 days")),
                        "State": str(c.get("state", "running")),
                    },
                    ensure_ascii=False,
                )
            )
            inspect_rows.append(
                json.dumps(
                    {
                        "Id": cid,
                        "Name": "/" + str(c.get("name", f"app-{idx}")),
                        "Mounts": list(c.get("mounts", [])),
                        "HostConfig": {"DeviceRequests": []},
                    },
                    ensure_ascii=False,
                )
            )
        host.exact_commands[
            shlex.join(("/usr/bin/docker", "ps", "-a", "--no-trunc", "--format", "{{json .}}"))
        ] = (0, "\n".join(ps_lines) + ("\n" if ps_lines else ""), "")
        if ids:
            host.exact_commands[
                shlex.join(("/usr/bin/docker", "inspect", "--format", "{{json .}}", "--", *ids))
            ] = (0, "\n".join(inspect_rows) + "\n", "")

    allow_install_profiles(host, allowed_profiles, policies=policies)


def make_add_connection_factory(
    host: FixtureHost,
    *,
    port_override: int | None = None,
) -> Callable[[InspectorFormProjection, TransportCredentials], Connection]:
    """Map admitted form credentials to local `FixtureHost` AsyncSSH endpoint."""

    def _factory(form: InspectorFormProjection, creds: TransportCredentials) -> Connection:
        _ = form
        return Connection(
            host="127.0.0.1",
            user=creds.user,
            private_key=creds.get_ssh_key(),
            known_hosts=str(host.known_hosts_path),
            port=port_override if port_override is not None else host.port,
        )

    return _factory


def make_add_host_context_factory(
    observed_at: datetime = datetime(2026, 12, 8, 8, 0, 0, tzinfo=UTC),
    policies: ProfileInstallPolicies | Mapping[str, InstallPolicy] = DEFAULT_ADD_INSTALL_POLICIES,
) -> Callable[[InspectorFormProjection], HostRuntimeContext]:
    """Deterministic `HostRuntimeContext` factory for onboarding inspection handles."""

    def _factory(form: InspectorFormProjection) -> HostRuntimeContext:
        _ = form
        return HostRuntimeContext(
            clock=lambda: observed_at,
            cpu_sample_interval_s=0.0,
            install_policies=policies,
        )

    return _factory


def make_fixture_preflight_checker(
    host: FixtureHost,
    *,
    policies: InstallPolicy | ProfileInstallPolicies | Mapping[str, InstallPolicy] = DEFAULT_ADD_INSTALL_POLICIES,
    applicable_tags: Sequence[str] | None = None,
    port_override: int | None = None,
    retry_delay_s: float = 0.01,
    timeout_s: float = 10.0,
) -> H04PreflightChecker:
    """Build real U-P4 `H04PreflightChecker` targeting a local `FixtureHost`."""

    def _reader_factory(conn: Connection, delay: float) -> HostReader:
        mapped = Connection(
            host="127.0.0.1",
            user=conn.user,
            private_key=conn.private_key,
            known_hosts=conn.known_hosts,
            port=port_override if port_override is not None else host.port,
        )
        return HostReader(mapped, retry_delay_s=delay)

    return H04PreflightChecker(
        known_hosts=str(host.known_hosts_path),
        policies=policies,
        applicable_tags=applicable_tags,
        port=port_override if port_override is not None else host.port,
        timeout_s=timeout_s,
        retry_delay_s=retry_delay_s,
        reader_factory=_reader_factory,
    )


async def admit_and_start_add_session(
    mgr: SessionManager,
    host: FixtureHost,
    *,
    conn_ip: str = "192.0.2.50",
    conn_user: str | None = None,
    description: str = "Сервер для проверки",
    operation_id: str = "op-add-1",
    create_cmd: str = "cmd-open-add",
    replace_session_id: str | None = None,
    applicable_profiles: tuple[str, ...] = ("host",),
    ssh_key_override: str | None = None,
) -> tuple[str, str]:
    """Register a preflight admission and open an `add` session via `SessionManager`."""
    raw_key = (
        ssh_key_override
        if ssh_key_override is not None
        else host.user_key.export_private_key().decode("utf-8")
    )
    form: ServerFormInput = validate_server_form(
        {
            "conn-ip": conn_ip,
            "conn-user": conn_user or host.allowed_user,
            "conn-ssh-key": raw_key,
            "description": description,
        }
    )
    admission = await mgr.register_admission(
        operation_id=operation_id,
        form=form,
        applicable_profiles=applicable_profiles,
    )
    receipt = await mgr.create_session(
        CreateSessionRequest(
            command_id=create_cmd,
            mode="add",
            admission_id=admission.admission_id,
            replace_session_id=replace_session_id,
        )
    )
    await mgr.wait_for_background_step(receipt.session_id)
    return receipt.session_id, raw_key


async def send_add_reply(
    mgr: SessionManager,
    session_id: str,
    text: str,
    *,
    cmd_id: str,
) -> None:
    """Submit a `reply` to an open inspector/curator question and await background step."""
    snap = await mgr.get_snapshot(session_id)
    assert snap.pending is not None and snap.pending.kind == "question"
    await mgr.submit_input(
        session_id,
        SessionInputRequest(
            command_id=cmd_id,
            input=ReplyInput(kind="reply", wait_id=snap.pending.id, text=text),
        ),
    )
    await mgr.wait_for_background_step(session_id)


async def send_add_remark(
    mgr: SessionManager,
    session_id: str,
    text: str,
    *,
    cmd_id: str,
) -> None:
    """Submit a `remark` to an open confirmation card and await background step."""
    snap = await mgr.get_snapshot(session_id)
    assert snap.pending is not None and snap.pending.kind == "card"
    await mgr.submit_input(
        session_id,
        SessionInputRequest(
            command_id=cmd_id,
            input=RemarkInput(kind="remark", wait_id=snap.pending.id, text=text),
        ),
    )
    await mgr.wait_for_background_step(session_id)


async def send_add_confirm(
    mgr: SessionManager,
    session_id: str,
    *,
    cmd_id: str,
    wait_background: bool = True,
) -> str:
    """Submit `confirm` for the currently open card wait_id and return that wait_id."""
    snap = await mgr.get_snapshot(session_id)
    assert snap.pending is not None and snap.pending.kind == "card"
    wait_id = snap.pending.id
    await mgr.submit_input(
        session_id,
        SessionInputRequest(
            command_id=cmd_id,
            input=ConfirmInput(kind="confirm", wait_id=wait_id),
        ),
    )
    if wait_background:
        await mgr.wait_for_background_step(session_id)
    return wait_id


async def send_add_decline(
    mgr: SessionManager,
    session_id: str,
    *,
    cmd_id: str,
) -> None:
    """Submit `decline` for the currently open card wait_id."""
    snap = await mgr.get_snapshot(session_id)
    assert snap.pending is not None and snap.pending.kind == "card"
    await mgr.submit_input(
        session_id,
        SessionInputRequest(
            command_id=cmd_id,
            input=DeclineInput(kind="decline", wait_id=snap.pending.id),
        ),
    )


async def send_add_stop(
    mgr: SessionManager,
    session_id: str,
    *,
    cmd_id: str,
) -> None:
    """Submit `stop` on an active pre-consent add session."""
    await mgr.submit_input(
        session_id,
        SessionInputRequest(
            command_id=cmd_id,
            input=StopInput(kind="stop"),
        ),
    )


__all__ = [
    "DOCKER_INSTALL_STEP",
    "HOST_INSTALL_STEP",
    "WEB_INSTALL_STEP",
    "admit_and_start_add_session",
    "allow_install_profiles",
    "assert_no_secret_leak",
    "configure_inspection_host",
    "get_real_qwen38_gate",
    "make_a05_client",
    "make_add_connection_factory",
    "make_add_host_context_factory",
    "make_fixture_preflight_checker",
    "make_sqlite_env",
    "read_dispatch_validations",
    "seed_server_for_fixture_host",
    "send_add_confirm",
    "send_add_decline",
    "send_add_remark",
    "send_add_reply",
    "send_add_stop",
    "step_utc_clock",
]
