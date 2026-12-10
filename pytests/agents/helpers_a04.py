"""Shared real-integrating test helpers for Phase A-04 (A07, A08, A14).

Wires together ALL real merged stack components:
- Group I: real `ScriptedAttemptClient` (`I06`, with strict `.assert_complete()`), `TurnRunner`,
  `ContextBudgetGate`, `SessionCallBudget`, `make_scripted_tool_reply`, `make_scripted_raw_reply`.
- Group H: real local AsyncSSH/SFTP `FixtureHost`, real `Connection`, `HostReader.before_delegate`,
  real `HandleExecutor`, `HostRuntimeContext`, `available`, `Observation`, `HandleError`.
- Group U: real SQLite `ServerRepository`, `JournalStore`, `LangGraphSessionRunner`, `SessionManager`.
"""

from __future__ import annotations

import json
import shlex
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, date, datetime
from typing import Any

from langgraph.checkpoint.memory import InMemorySaver

from pytests.handles._ssh_fixture import FixtureHost
from stackhand.agents import ResolvedDelegateTarget
from stackhand.app.journal import JournalStore
from stackhand.app.schemas import (
    CreateSessionRequest,
    PromptInput,
    ReplyInput,
    SessionInputRequest,
)
from stackhand.app.servers import ServerRepository, TransportCredentials
from stackhand.app.sessions import SessionManager
from stackhand.handles import Connection, HostRuntimeContext
from stackhand.inference import (
    QWEN38_27B_PROFILE,
    ScriptedAttemptClient,
    ScriptedAttemptSnapshot,
    ScriptedProvenance,
    ScriptedStepInput,
)

from .helpers_a03 import get_real_qwen38_gate, make_sqlite_env, read_dispatch_validations, step_utc_clock


def make_i06_client(
    steps: Sequence[ScriptedStepInput],
    *,
    fixture_ref: str = "a04-scenario",
    seed: int = 42,
) -> ScriptedAttemptClient:
    """Create a strict I06 `ScriptedAttemptClient` pinned to Qwen3.8-27B config."""
    return ScriptedAttemptClient(
        steps,
        config=QWEN38_27B_PROFILE.to_model_config(seed=seed),
        provenance=ScriptedProvenance(
            leaf_version="0.4",
            fixture_ref=fixture_ref,
        ),
    )


def configure_host_now_resources(
    host: FixtureHost,
    *,
    cpu_busy_ticks: int = 24,
    cpu_total_ticks: int = 100,
    top_process: str = "worker",
    mem_total_kb: int = 8_388_608,
    mem_avail_kb: int = 4_194_304,
) -> None:
    """Populate real Linux `/proc/stat`, `/proc/meminfo`, and `ps` on `FixtureHost` for `host.now_resources`."""
    idle_delta = cpu_total_ticks - cpu_busy_ticks
    stat_1 = b"cpu  1000 0 0 1000 0 0 0 0 0 0\n"
    stat_2 = f"cpu  {1000 + cpu_busy_ticks} 0 0 {1000 + idle_delta} 0 0 0 0 0 0\n".encode()
    host.sequential_file_bytes["/proc/stat"] = [stat_1, stat_2]
    host.write_fixture_file(
        "/proc/meminfo",
        (
            f"MemTotal:       {mem_total_kb} kB\n"
            f"MemFree:        {mem_avail_kb // 2} kB\n"
            f"MemAvailable:   {mem_avail_kb} kB\n"
        ),
    )
    ps_cmd = shlex.join(
        ("/usr/bin/ps", "-eo", "pid=,comm=,%cpu=,%mem=,rss=,user=", "--sort=-%cpu", "--no-headers")
    )
    host.exact_commands[ps_cmd] = (
        0,
        (
            f"  4210 {top_process}          24.0  4.2 131072 www-data\n"
            "  1001 nginx           1.2  0.5  20480 www-data\n"
        ),
        "",
    )


def configure_docker_fixture(
    host: FixtureHost,
    *,
    container_id: str = "abcdef1234567890",
    container_name: str = "api",
    image: str = "registry.local/api:v2",
    status: str = "Up 3 hours",
    state: str = "running",
    log_lines: Sequence[str] = (
        "2026-12-07T09:15:00.000000000Z INFO startup image=v2",
        "2026-12-07T09:30:12.000000000Z ERROR upstream timeout on /v2/orders",
    ),
) -> None:
    """Configure real `docker ps`, `docker inspect`, and `docker logs` outputs on `FixtureHost`."""
    ps_cmd = shlex.join(("/usr/bin/docker", "ps", "-a", "--no-trunc", "--format", "{{json .}}"))
    ps_row = json.dumps(
        {
            "ID": container_id,
            "Names": container_name,
            "Image": image,
            "Status": status,
            "State": state,
        },
        ensure_ascii=False,
    )
    host.exact_commands[ps_cmd] = (0, ps_row + "\n", "")

    inspect_cmd = shlex.join(
        ("/usr/bin/docker", "inspect", "--format", "{{.Id}}\t{{.Name}}", "--", container_name)
    )
    host.exact_commands[inspect_cmd] = (0, f"{container_id}\t/{container_name}\n", "")

    log_stdout = "\n".join(log_lines) + "\n"

    def _router(cmd: str) -> tuple[int, str, str]:
        if cmd.startswith("/usr/bin/docker logs "):
            return 0, log_stdout, ""
        return 127, "", f"command not found: {cmd}\n"

    host.command_router = _router


def seed_server_for_fixture_host(
    repo: ServerRepository,
    host: FixtureHost,
    *,
    operation_id: str,
    session_id: str,
    server_id: str,
    server_name: str,
    ip: str,
    short_desc: str,
    full_desc: str,
    tags: Sequence[str] = ("host",),
    tags_short_desc: Mapping[str, str] | None = None,
    tags_full_desc: Mapping[str, str] | None = None,
    override_ssh_key: str | None = None,
    override_user: str | None = None,
) -> str:
    """Commit a server record in `ServerRepository` storing `host`'s real SSH private key."""
    key_pem = (
        override_ssh_key
        if override_ssh_key is not None
        else host.user_key.export_private_key().decode("utf-8")
    )
    resolved_tags = list(tags)
    short_map = (
        dict(tags_short_desc)
        if tags_short_desc is not None
        else {t: f"Кратко по тегу {t}" for t in resolved_tags}
    )
    full_map = (
        dict(tags_full_desc)
        if tags_full_desc is not None
        else {t: f"Подробное описание тега {t}" for t in resolved_tags}
    )
    intent = repo.create_install_intent(
        operation_id=operation_id,
        session_id=session_id,
        card_revision=1,
        manifest_version="v0.4-min",
        conn_ip=ip,
        conn_user=override_user if override_user is not None else host.allowed_user,
        ssh_key=key_pem,
        server_name=server_name,
        short_desc=short_desc,
        full_desc=full_desc,
        tags=resolved_tags,
        tags_short_desc=short_map,
        tags_full_desc=full_map,
        inspected_on=date(2026, 12, 1),
        server_id=server_id,
    )
    committed = repo.commit_server_from_intent(
        intent.operation_id,
        intent.server_id,
        ready_verified=True,
    )
    return committed.server_id


def make_fixture_connection_factory(
    hosts_by_ip: Mapping[str, FixtureHost],
    *,
    port_overrides_by_ip: Mapping[str, int] | None = None,
    recorded_targets: list[tuple[str, str]] | None = None,
) -> Callable[[ResolvedDelegateTarget, TransportCredentials], Connection]:
    """Map canonical server IP -> real local `FixtureHost` AsyncSSH endpoint using `ServerRepository` creds."""

    def _factory(target: ResolvedDelegateTarget, creds: TransportCredentials) -> Connection:
        if recorded_targets is not None:
            recorded_targets.append((target.server_id or "", creds.ip))
        host = hosts_by_ip[creds.ip]
        port = (
            port_overrides_by_ip[creds.ip]
            if port_overrides_by_ip is not None and creds.ip in port_overrides_by_ip
            else host.port
        )
        return Connection(
            host="127.0.0.1",
            user=creds.user,
            private_key=creds.get_ssh_key(),
            known_hosts=str(host.known_hosts_path),
            port=port,
        )

    return _factory


def make_fixed_host_context(
    observed_at: datetime = datetime(2026, 12, 7, 10, 0, 0, tzinfo=UTC),
) -> Callable[[ResolvedDelegateTarget], HostRuntimeContext]:
    """Return a deterministic `HostRuntimeContext` factory with zero CPU sleep for fast tests."""

    def _factory(target: ResolvedDelegateTarget) -> HostRuntimeContext:
        _ = target
        return HostRuntimeContext(
            clock=lambda: observed_at,
            cpu_sample_interval_s=0.0,
        )

    return _factory


async def run_work_prompt(
    mgr: SessionManager,
    prompt_text: str,
    *,
    open_cmd: str = "cmd-open",
    prompt_cmd: str = "cmd-p1",
) -> str:
    """Open a work session, submit the initial engineer prompt, and await background completion."""
    created = await mgr.create_session(CreateSessionRequest(command_id=open_cmd, mode="work"))
    sid = created.session_id
    snap0 = await mgr.get_snapshot(sid)
    assert snap0.pending is not None and snap0.pending.kind == "prompt"
    await mgr.submit_input(
        sid,
        SessionInputRequest(
            command_id=prompt_cmd,
            input=PromptInput(kind="prompt", wait_id=snap0.pending.id, text=prompt_text),
        ),
    )
    await mgr.wait_for_background_step(sid)
    return sid


async def send_work_reply(
    mgr: SessionManager,
    session_id: str,
    reply_text: str,
    *,
    cmd_id: str = "cmd-reply-1",
) -> None:
    """Submit a `reply` to an open question wait and await background completion."""
    snap = await mgr.get_snapshot(session_id)
    assert snap.pending is not None and snap.pending.kind == "question"
    await mgr.submit_input(
        session_id,
        SessionInputRequest(
            command_id=cmd_id,
            input=ReplyInput(kind="reply", wait_id=snap.pending.id, text=reply_text),
        ),
    )
    await mgr.wait_for_background_step(session_id)


def assert_no_secret_leak(
    secret_markers: Sequence[str],
    *,
    snapshots: Sequence[ScriptedAttemptSnapshot],
    journal: JournalStore,
    session_id: str,
    checkpointer: InMemorySaver | None = None,
) -> None:
    """Assert ZERO secret key fragments appear in model inputs, HTTP JSON, journal, or checkpoints."""
    for snap in snapshots:
        body_text = snap.prepared.body.decode("utf-8", errors="replace")
        for marker in secret_markers:
            assert marker not in body_text, f"Secret marker leaked into ModelInput HTTP body #{snap.index}"
            for msg in snap.messages:
                assert marker not in str(msg.content), f"Secret leaked into message #{snap.index}"

    all_events = journal.list_events(scope_kind="session", scope_id=session_id)
    for ev in all_events:
        dumped = json.dumps(ev.payload, ensure_ascii=False)
        for marker in secret_markers:
            assert marker not in dumped, f"Secret leaked into journal event {ev.kind} (seq={ev.seq})"

    if checkpointer is not None:
        cp_repr = repr(checkpointer.storage.get(session_id, {}))
        for marker in secret_markers:
            assert marker not in cp_repr, "Secret leaked into LangGraph InMemorySaver checkpoint"


def snapshot_messages(snap: Any, *, speaker: str | None = None) -> list[str]:
    """Extract message texts from a `SessionSnapshot` (handles typed Pydantic `EventData`)."""
    out: list[str] = []
    for ev in snap.events:
        data = ev.data
        if getattr(data, "kind", None) != "message":
            continue
        if speaker is not None and getattr(data, "speaker", None) != speaker:
            continue
        out.append(str(data.text))
    return out


def snapshot_questions(snap: Any) -> list[str]:
    """Extract question texts from a `SessionSnapshot`."""
    return [str(ev.data.text) for ev in snap.events if getattr(ev.data, "kind", None) == "question"]


__all__ = [
    "assert_no_secret_leak",
    "configure_docker_fixture",
    "configure_host_now_resources",
    "get_real_qwen38_gate",
    "make_fixed_host_context",
    "make_fixture_connection_factory",
    "make_i06_client",
    "make_sqlite_env",
    "read_dispatch_validations",
    "run_work_prompt",
    "seed_server_for_fixture_host",
    "send_work_reply",
    "snapshot_messages",
    "snapshot_questions",
    "step_utc_clock",
]
