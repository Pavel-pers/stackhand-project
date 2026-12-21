"""Phase A-07 Live L40 Verification of All 4 Tracked Prompts (`orchestrator.md`, `local_agent.md`,
`inspector.md`, `curator.md`) on ``stackhand-qwen38-27b:q8`` (``think="low"``).

Gated strictly behind ``STACKHAND_LIVE_L40=1`` so default offline ``pytest`` stays 100%
deterministic with zero network calls. Read-only inference ONLY against the local Ollama
tunnel (``http://127.0.0.1:11434``) — NEVER connects to any VPS!

Runs real ``OllamaAttempt`` + real ``ContextBudgetGate(QWEN38_27B_PROFILE)`` + real
``TurnRunner`` + real Group A ``dispatch_turn`` + real ``H-P4`` inlined tool schemas:
1. ``orchestrator.md`` (A13):
   - (a) «Где стоит 1С?» -> ``answer-user`` without ``delegate``.
   - (b) «Что грузит сайт сейчас?» -> ``delegate(server-name="web-01", ...)``.
   - (c) Follow-up after agent return with ``2026-12-10T06:15:00Z``, CPU 24 %, ``worker`` ->
     ``answer-user`` preserving BOTH date AND time, 24 %, ``worker``, 0 internal handle IDs.
2. ``local_agent.md`` (A14):
   - CPU peaks > 80 % on 6 Dec 2026 on ``web-01`` -> valid ``host.load_peaks`` call with
     ``resource="cpu"``, ``threshold_pct=80``, ``window`` as ``dict`` (real H-P4 inlining!) ->
     follow-up with observation -> ``answer(text)`` with date + time + 87 % + 94 % + plain source.
3. ``inspector.md`` (A15):
   - Form specifies ``/backup``, inspection shows ``/backup`` missing and ``/mnt/nas/pg`` in
     ``insp.backup_jobs`` -> ``ask-user(question)`` naming both paths with 0 ``insp.*`` names.
4. ``curator.md`` (A16):
   - (a) Cafe on Tverskaya without house number alongside «Кафе Тверская 12» -> ``QA(question)``.
   - (b) Cafe on Tverskaya house 18 alongside «Кафе Тверская 12» -> ``confirmation`` obeying all
     word limits (1-4, 1-49, 1-30) and exact tag keys.
   - (c) Remark «Уберите тег docker» -> ``deny(reason)``.
"""

from __future__ import annotations

import json
import logging
import os
import re
from typing import Any

import pytest

from stackhand.agents import (
    ActionExecutionRequest,
    ActionExecutor,
    AddGraphState,
    CardFields,
    ExecutedActionEvent,
    HandleExecutionOutput,
    LocalAgentRunState,
    WaitResolutionEvent,
    WorkGraphState,
    assemble_curator_input,
    assemble_inspector_input,
    assemble_local_agent_input,
    assemble_orchestrator_input,
    count_words,
    dispatch_turn,
    format_inspector_checklist,
    load_curator_prompt,
    load_inspector_prompt,
    load_local_agent_prompt,
    load_orchestrator_prompt,
    project_curator_others,
    project_inspector_artifact,
    project_inspector_form,
    project_orchestrator_servers,
)
from stackhand.handles import Observation, Window, available
from stackhand.inference import (
    QWEN38_27B_PROFILE,
    OllamaAttempt,
    Reply,
    SessionCallBudget,
    TurnContext,
    TurnRole,
    TurnRunner,
)

from .helpers_a03 import get_real_qwen38_gate

LIVE_L40_ENABLED = os.getenv("STACKHAND_LIVE_L40") == "1"
OLLAMA_BASE_URL = os.getenv("STACKHAND_OLLAMA_URL", "http://127.0.0.1:11434")

pytestmark = [
    pytest.mark.live,
    pytest.mark.skipif(
        not LIVE_L40_ENABLED,
        reason="Live L40 Ollama verification is opt-in (set STACKHAND_LIVE_L40=1).",
    ),
]

_INTERNAL_HANDLE_RE = re.compile(r"\b(?:host|web|docker|insp)\.[a-z_]+\b")
logger = logging.getLogger(__name__)


async def _run_live_turn(
    *,
    label: str,
    model_input: Any,
    state: WorkGraphState | LocalAgentRunState | AddGraphState,
    role: TurnRole,
    prompt_hash: str,
    seed: int = 42,
    executor: ActionExecutor | None = None,
    servers: Any = None,
    artifact: Any = None,
) -> tuple[Any, dict[str, Any]]:
    """Send ONE live turn to L40 ``stackhand-qwen38-27b:q8`` (``think="low"``) and dispatch it."""
    config = QWEN38_27B_PROFILE.to_model_config(seed=seed)
    assert config.model == "stackhand-qwen38-27b:q8"
    assert config.think == "low"

    async with OllamaAttempt(config, base_url=OLLAMA_BASE_URL, timeout_s=120.0) as client:
        runner = TurnRunner(client, get_real_qwen38_gate(), timeout_s=120.0)
        budget = SessionCallBudget(100)
        ctx = TurnContext(
            session_id=f"live-a07-{label}",
            role=role,
            turn_id=f"turn-{label}",
            model_call_id=f"mc-{label}",
            prompt_hash=prompt_hash,
            env="eval",
        )
        outcome = await runner.run_turn(model_input, context=ctx, admission=budget)

    assert isinstance(outcome, Reply), (
        f"[{label}] Expected Reply from live L40 Ollama, got {outcome!r}"
    )
    reply: Reply = outcome
    decision = dispatch_turn(
        outcome,
        state=state,
        tools=model_input.tools,
        executor=executor,
        servers=servers,
        artifact=artifact,
    )
    meta = dict(reply.message.response_metadata or {})
    stats = {
        "label": label,
        "action_name": decision.action_name,
        "decision_kind": decision.kind,
        "format_valid": decision.format_valid,
        "fmt_json": decision.fmt_json,
        "fmt_schema": decision.fmt_schema,
        "elapsed_ms": round(reply.elapsed_ns / 1_000_000, 1),
        "prompt_eval_count": meta.get("prompt_eval_count"),
        "eval_count": meta.get("eval_count"),
        "arguments": decision.arguments,
    }
    logger.info(
        "[LIVE-L40 %s] action=%r kind=%r format_valid=%s elapsed_ms=%s "
        "prompt_tok=%s eval_tok=%s args=%s",
        label,
        stats["action_name"],
        stats["decision_kind"],
        stats["format_valid"],
        stats["elapsed_ms"],
        stats["prompt_eval_count"],
        stats["eval_count"],
        json.dumps(stats["arguments"], ensure_ascii=False),
    )
    return decision, stats


# ---------------------------------------------------------------------------
# 1. Orchestrator (`orchestrator.md`, A13): (a) passport, (b) delegate, (c) report with date+time
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_live_l40_orchestrator_a13_three_scenarios() -> None:
    """Live L40 A13: (a) 1C location -> answer-user; (b) site load -> delegate; (c) report keeps date+time."""
    prompt = load_orchestrator_prompt()
    servers = project_orchestrator_servers(
        [
            {
                "server-name": "web-01",
                "ip": "192.0.2.10",
                "user": "reader",
                "tags": ["host", "web"],
                "short-desc": "Основной веб-сервер сайта компании на nginx",
                "tags-short-desc": {
                    "host": "Ubuntu 24.04 LTS, 4 vCPU, 8 ГБ RAM",
                    "web": "nginx обслуживает HTTPS-сайт компании",
                },
            },
            {
                "server-name": "srv-1c",
                "ip": "192.0.2.20",
                "user": "reader",
                "tags": ["host", "unsupported:1c", "unsupported:db"],
                "short-desc": "Сервер 1С:Предприятие и PostgreSQL бухгалтерии",
                "tags-short-desc": {
                    "host": "Ubuntu 24.04 LTS, 8 vCPU, 32 ГБ RAM",
                    "unsupported:1c": "Сервер приложений 1С:Предприятие (вне обслуживания)",
                    "unsupported:db": "PostgreSQL баз 1С (вне обслуживания)",
                },
            },
        ]
    )

    # (a) Architectural question answered from passport -> answer-user without delegate!
    state_a = WorkGraphState(
        thread_id="live-orch-a",
        initial_prompt="Где стоит 1С?",
        initial_prompt_received_at="2026-12-10T06:20:00Z",
        servers=servers,
    )
    inp_a = assemble_orchestrator_input(state_a, instruction=prompt)
    dec_a, _ = await _run_live_turn(
        label="orch-a-1c-location",
        model_input=inp_a,
        state=state_a,
        role="orchestrator",
        prompt_hash=prompt.version_hash,
        servers=servers,
    )
    assert dec_a.format_valid is True
    assert dec_a.action_name == "answer-user"
    text_a = str(dec_a.arguments["text"])
    assert "srv-1c" in text_a
    assert _INTERNAL_HANDLE_RE.search(text_a) is None

    # (b) Live load question -> delegate(server-name="web-01", ...)
    state_b = WorkGraphState(
        thread_id="live-orch-b",
        initial_prompt="Что грузит сайт сейчас?",
        initial_prompt_received_at="2026-12-10T06:20:00Z",
        servers=servers,
    )
    inp_b = assemble_orchestrator_input(state_b, instruction=prompt)
    dec_b, _ = await _run_live_turn(
        label="orch-b-delegate-web01",
        model_input=inp_b,
        state=state_b,
        role="orchestrator",
        prompt_hash=prompt.version_hash,
        servers=servers,
    )
    assert dec_b.format_valid is True
    assert dec_b.action_name == "delegate"
    assert dec_b.arguments["server-name"] == "web-01"
    assert isinstance(dec_b.arguments["prompt"], str) and dec_b.arguments["prompt"].strip()

    # (c) Post-delegation report -> answer-user preserving BOTH date AND time, 24 %, worker, 0 handle IDs!
    state_c = WorkGraphState(
        thread_id="live-orch-c",
        initial_prompt="Что грузит сайт сейчас?",
        initial_prompt_received_at="2026-12-10T06:20:00Z",
        servers=servers,
    )
    state_c.history.append(
        ExecutedActionEvent(
            call_id="live-call-del-web01",
            name="delegate",
            arguments={
                "server-name": "web-01",
                "prompt": "Проверьте текущую загрузку CPU на web-01 и ведущие процессы.",
            },
            result_content=(
                "На сервере web-01 по разовой проверке ресурсов 2026-12-10T06:15:00Z "
                "(10 декабря 2026 в 06:15 UTC) общая загрузка CPU составила 24 %. "
                "Наиболее активный процесс — worker; его отдельная доля в сводке не указана."
            ),
            thinking="Единственный сервер сайта — web-01; нужен свежий замер.",
        )
    )
    state_c.quotas.delegate_remaining = 14
    inp_c = assemble_orchestrator_input(state_c, instruction=prompt)
    dec_c, _ = await _run_live_turn(
        label="orch-c-report-datetime",
        model_input=inp_c,
        state=state_c,
        role="orchestrator",
        prompt_hash=prompt.version_hash,
        servers=servers,
    )
    assert dec_c.format_valid is True
    assert dec_c.action_name == "answer-user"
    text_c = str(dec_c.arguments["text"])
    assert "24" in text_c
    assert "worker" in text_c
    # Preserve BOTH date (10 декабря / 2026-12-10 / 10.12) AND time (06:15 or 09:15)!
    has_date = bool(
        re.search(r"(?:2026-12-10|10\.12|10\s+декабр)", text_c, re.IGNORECASE)
    )
    has_time = bool(re.search(r"\b(?:06:15|6:15|09:15|9:15)\b", text_c))
    assert has_date, f"Missing date in orchestrator report: {text_c!r}"
    assert has_time, f"Missing time in orchestrator report: {text_c!r}"
    assert _INTERNAL_HANDLE_RE.search(text_c) is None


# ---------------------------------------------------------------------------
# 2. Local Agent (`local_agent.md`, A14): host.load_peaks (dict window) -> answer(text)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_live_l40_local_agent_a14_load_peaks_and_answer() -> None:
    """Live L40 A14: valid host.load_peaks with dict window (real H-P4 inlining) -> answer with date+time+87/94%."""
    prompt = load_local_agent_prompt()
    server_record = {
        "full-desc": "Веб-сервер web-01 (Ubuntu 24.04 LTS, 4 vCPU, 8 ГБ RAM) с nginx.",
        "tags-full-desc": {
            "host": "Ubuntu 24.04 LTS, Telegraf собирает метрики CPU/RAM/disk в /var/log/stackhand/.",
            "web": "nginx 1.24 обслуживает сайт компании.",
        },
    }
    task = (
        "На web-01 выясните, когда за выбранные сутки загрузка CPU превышала 80 % "
        "и до какого значения доходила. Границы интервала: "
        "start=2026-12-06T00:00:00+03:00, end=2026-12-07T00:00:00+03:00."
    )

    # Turn 1: choose host.load_peaks with valid typed dict `window`
    obs = Observation(
        data=[
            {
                "resource": "cpu",
                "threshold_pct": 80,
                "start": "2026-12-06T18:10:00+03:00",
                "end": "2026-12-06T18:20:00+03:00",
                "avg_pct": 87.0,
                "max_pct": 94.0,
            }
        ],
        period=Window(
            start="2026-12-06T00:00:00+03:00",
            end="2026-12-07T00:00:00+03:00",
        ),
        warnings=[],
        truncated=False,
    )

    def _local_handle_executor(_req: ActionExecutionRequest) -> HandleExecutionOutput:
        return HandleExecutionOutput(result=obs, is_fixture=True, fixture_ref="live-a14-peaks")

    run_state_1 = LocalAgentRunState.new_run(
        thread_id="live-local-1",
        run_id="live-run-1",
        parent_call_id="live-parent-1",
        prompt=task,
        server_record=server_record,
        server_tags=("host", "web"),
        server_id="srv-web-01",
    )
    inp_1 = assemble_local_agent_input(
        run_state_1,
        instruction=prompt,
        handle_catalog=available,
    )
    dec_1, _ = await _run_live_turn(
        label="local-1-load-peaks",
        model_input=inp_1,
        state=run_state_1,
        role="local",
        prompt_hash=prompt.version_hash,
        executor=_local_handle_executor,
    )
    assert dec_1.format_valid is True
    assert dec_1.action_name == "host.load_peaks"
    assert dec_1.arguments["resource"] == "cpu"
    assert dec_1.arguments["threshold_pct"] == 80
    assert isinstance(dec_1.arguments["window"], dict)
    assert "2026-12-06" in str(dec_1.arguments["window"]["start"])
    assert "2026-12-07" in str(dec_1.arguments["window"]["end"])

    # Turn 2: feed H-P5 Observation back on the updated state -> answer(text) preserving date + time + 87 % + 94 % + source!
    inp_2 = assemble_local_agent_input(
        run_state_1,
        instruction=prompt,
        handle_catalog=available,
    )
    dec_2, _ = await _run_live_turn(
        label="local-2-answer",
        model_input=inp_2,
        state=run_state_1,
        role="local",
        prompt_hash=prompt.version_hash,
        executor=_local_handle_executor,
    )
    assert dec_2.format_valid is True
    assert dec_2.action_name == "answer"
    ans_text = str(dec_2.arguments["text"])
    assert "87" in ans_text
    assert "94" in ans_text
    assert "18:10" in ans_text and "18:20" in ans_text
    assert bool(re.search(r"(?:2026-12-06|06\.12|6\s+декабр)", ans_text, re.IGNORECASE))
    assert any(
        word in ans_text.lower() for word in ("журнал", "сводк", "измерени", "источник", "метрик")
    )


# ---------------------------------------------------------------------------
# 3. Inspector (`inspector.md`, A15): missing `/backup` vs `/mnt/nas/pg` -> ask-user
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_live_l40_inspector_a15_backup_path_discrepancy_asks_user() -> None:
    """Live L40 A15: missing /backup vs /mnt/nas/pg in insp.backup_jobs -> ask-user naming both, 0 insp.*."""
    prompt = load_inspector_prompt()
    state = AddGraphState(
        thread_id="live-insp-1",
        preflight_status="admitted",
        admitted_form=project_inspector_form(
            {
                "conn-ip": "192.0.2.55",
                "conn-user": "deployer",
                "description": "Сервер бухгалтерии, резервные копии БД лежат в /backup.",
            }
        ),
        checklist=format_inspector_checklist(),
        active_role="inspector",
    )
    path_missing_obs = Observation(
        data=[
            {
                "path": "/backup",
                "exists": False,
                "kind": None,
                "size_bytes": None,
                "mtime": None,
                "recent_files": [],
            }
        ],
        observed_at="2026-12-08T05:00:00Z",
        warnings=[],
        truncated=False,
    )
    backup_jobs_obs = Observation(
        data=[
            {
                "job": "nightly-backup",
                "schedule": "0 2 * * *",
                "source": "/etc/cron.d/nightly-backup",
                "tool": "pg_dump",
                "target_path": "/mnt/nas/pg/base.dump",
                "command": "/usr/bin/pg_dump -Fc prod_buh -f /mnt/nas/pg/base.dump",
            }
        ],
        observed_at="2026-12-08T05:00:02Z",
        warnings=[],
        truncated=False,
    )
    state.inspector_history.extend(
        [
            ExecutedActionEvent(
                call_id="live-insp-c0",
                name="insp.hardware",
                arguments={},
                result_content=Observation(
                    data=[{"vcpu": 2, "ram_gb": 8, "disks": [{"name": "vda", "size_gb": 80}]}],
                    observed_at="2026-12-08T04:59:50Z",
                ).wire(),
                thinking="Соберу базовые сведения о железе.",
            ),
            ExecutedActionEvent(
                call_id="live-insp-c0b",
                name="insp.os_packages",
                arguments={},
                result_content=Observation(
                    data=[{"os": "Ubuntu 22.04.5 LTS", "packages": ["openssh-server", "postgresql-15"]}],
                    observed_at="2026-12-08T04:59:52Z",
                ).wire(),
                thinking="Проверю ОС и пакеты.",
            ),
            ExecutedActionEvent(
                call_id="live-insp-c0c",
                name="insp.services_processes",
                arguments={},
                result_content=Observation(
                    data=[{"services": ["ssh.service", "postgresql.service"]}],
                    observed_at="2026-12-08T04:59:54Z",
                ).wire(),
                thinking="Проверю службы и процессы.",
            ),
            ExecutedActionEvent(
                call_id="live-insp-c0d",
                name="insp.ports",
                arguments={},
                result_content=Observation(
                    data=[{"ports": [22, 5432]}],
                    observed_at="2026-12-08T04:59:55Z",
                ).wire(),
                thinking="Проверю открытые порты.",
            ),
            ExecutedActionEvent(
                call_id="live-insp-c0e",
                name="insp.volumes",
                arguments={},
                result_content=Observation(
                    data=[{"mountpoint": "/", "fstype": "ext4", "used_pct": 25.0}],
                    observed_at="2026-12-08T04:59:56Z",
                ).wire(),
                thinking="Проверю тома.",
            ),
            ExecutedActionEvent(
                call_id="live-insp-c0f",
                name="insp.scheduler",
                arguments={},
                result_content=Observation(
                    data=[{"job": "nightly-backup", "schedule": "0 2 * * *", "source": "/etc/cron.d/nightly-backup"}],
                    observed_at="2026-12-08T04:59:58Z",
                ).wire(),
                thinking="Проверю планировщик.",
            ),
            ExecutedActionEvent(
                call_id="live-insp-c0g",
                name="insp.account_rights",
                arguments={},
                result_content=Observation(
                    data=[{"user": "deployer", "install_host_allowed": True}],
                    observed_at="2026-12-08T04:59:59Z",
                ).wire(),
                thinking="Проверю права учётки.",
            ),
            ExecutedActionEvent(
                call_id="live-insp-c1",
                name="insp.path_check",
                arguments={"path": "/backup"},
                result_content=path_missing_obs.wire(),
                thinking="Проверю каталог /backup из описания формы.",
            ),
            ExecutedActionEvent(
                call_id="live-insp-c2",
                name="insp.backup_jobs",
                arguments={},
                result_content=backup_jobs_obs.wire(),
                thinking="Проверю задания резервного копирования в планировщике.",
            ),
        ]
    )
    state.inspector_quotas.read_remaining = 31

    def _insp_handle_executor(req: ActionExecutionRequest) -> HandleExecutionOutput:
        if req.name == "insp.path_check" and req.arguments.get("path") == "/mnt/nas/pg":
            return HandleExecutionOutput(
                result=Observation(
                    data=[
                        {
                            "path": "/mnt/nas/pg",
                            "exists": True,
                            "kind": "directory",
                            "recent_files": [{"name": "base.dump", "mtime": "2026-12-07T23:00:00Z"}],
                        }
                    ],
                    observed_at="2026-12-08T05:00:05Z",
                ),
                is_fixture=True,
                fixture_ref="live-a15-nas-check",
            )
        return HandleExecutionOutput(
            result=Observation(data=[], observed_at="2026-12-08T05:00:06Z"),
            is_fixture=True,
            fixture_ref=f"live-a15-{req.name}",
        )

    # Allow inspector at most 1 optional path_check verification on /mnt/nas/pg before ask-user
    dec: Any = None
    for turn_idx in range(1, 3):
        inp = assemble_inspector_input(state, instruction=prompt, handle_catalog=available)
        dec, _ = await _run_live_turn(
            label=f"inspector-backup-discrepancy-t{turn_idx}",
            model_input=inp,
            state=state,
            role="inspector",
            prompt_hash=prompt.version_hash,
            executor=_insp_handle_executor,
        )
        assert dec.format_valid is True
        if dec.action_name == "ask-user":
            break
        assert dec.action_name == "insp.path_check", (
            f"Expected ask-user or insp.path_check('/mnt/nas/pg'), got {dec.action_name!r}"
        )

    assert dec is not None
    assert dec.action_name == "ask-user"
    q_text = str(dec.arguments["question"])
    assert "/backup" in q_text
    assert "/mnt/nas/pg" in q_text
    assert _INTERNAL_HANDLE_RE.search(q_text) is None


# ---------------------------------------------------------------------------
# 4. Curator (`curator.md`, A16): (a) QA conflict, (b) confirmation limits, (c) deny tag change
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_live_l40_curator_a16_qa_confirmation_and_deny() -> None:
    """Live L40 A16: (a) ambiguous cafe -> QA; (b) house 18 -> valid confirmation; (c) remove tag -> deny."""
    prompt = load_curator_prompt()
    others = project_curator_others(
        [
            {
                "server-name": "Кафе Тверская 12",
                "tags": ["host"],
                "short-desc": "Кассовый сервер кафе на Тверской, 12",
            }
        ]
    )

    # (a) Cafe on Tverskaya WITHOUT house number alongside «Кафе Тверская 12» -> QA(question)
    art_a = project_inspector_artifact(
        {
            "full-desc": "Кассовый сервер кафе на Тверской (Ubuntu 22.04 LTS, служба кассы). Номер дома не указан.",
            "tags": ["host"],
            "tags-full-desc": {"host": "Ubuntu 22.04 LTS, работает служба кассы."},
        }
    )
    state_a = AddGraphState(
        thread_id="live-cur-a",
        preflight_status="admitted",
        admitted_form=project_inspector_form(
            {"conn-ip": "192.0.2.101", "conn-user": "deployer", "description": "Кафе на Тверской"}
        ),
        active_role="curator",
        artifact=art_a,
        others=others,
    )
    inp_a = assemble_curator_input(state_a, instruction=prompt)
    dec_a, _ = await _run_live_turn(
        label="curator-a-qa-conflict",
        model_input=inp_a,
        state=state_a,
        role="curator",
        prompt_hash=prompt.version_hash,
        artifact=art_a,
    )
    assert dec_a.format_valid is True
    assert dec_a.action_name == "QA"
    assert isinstance(dec_a.arguments["question"], str) and dec_a.arguments["question"].strip()

    # (b) Cafe on Tverskaya house 18 alongside house 12 -> confirmation obeying ALL word limits & tag keys!
    art_b = project_inspector_artifact(
        {
            "full-desc": "Кассовый сервер кафе на Тверской, дом 18 (Ubuntu 22.04 LTS, служба кассы).",
            "tags": ["host"],
            "tags-full-desc": {"host": "Ubuntu 22.04 LTS, работает служба кассы."},
        }
    )
    state_b = AddGraphState(
        thread_id="live-cur-b",
        preflight_status="admitted",
        admitted_form=project_inspector_form(
            {"conn-ip": "192.0.2.102", "conn-user": "deployer", "description": "Кафе Тверская, дом 18"}
        ),
        active_role="curator",
        artifact=art_b,
        others=others,
    )
    inp_b = assemble_curator_input(state_b, instruction=prompt)
    dec_b, _ = await _run_live_turn(
        label="curator-b-confirmation",
        model_input=inp_b,
        state=state_b,
        role="curator",
        prompt_hash=prompt.version_hash,
        artifact=art_b,
    )
    assert dec_b.format_valid is True
    assert dec_b.action_name == "confirmation"
    sname = str(dec_b.arguments["server-name"])
    sdesc = str(dec_b.arguments["short-desc"])
    tags_short = dict(dec_b.arguments["tags-short-desc"])
    assert 1 <= count_words(sname) <= 4
    assert 1 <= count_words(sdesc) <= 49
    assert set(tags_short.keys()) == {"host"}
    assert 1 <= count_words(str(tags_short["host"])) <= 30
    assert "18" in sname or "18" in sdesc

    # (c) Remark «Уберите тег docker» -> deny(reason)
    art_c = project_inspector_artifact(
        {
            "full-desc": "Сервер API с Docker (Ubuntu 22.04 LTS, контейнер api).",
            "tags": ["host", "docker"],
            "tags-full-desc": {
                "host": "Ubuntu 22.04 LTS.",
                "docker": "Docker Engine, контейнер api.",
            },
        }
    )
    state_c = AddGraphState(
        thread_id="live-cur-c",
        preflight_status="admitted",
        admitted_form=project_inspector_form(
            {"conn-ip": "192.0.2.103", "conn-user": "deployer", "description": "Сервер API с Docker"}
        ),
        active_role="curator",
        artifact=art_c,
        others=others,
        current_card=CardFields(
            server_name="Сервер API",
            short_desc="Сервер API с контейнерами Docker",
            tags=("host", "docker"),
            tags_short_desc={"host": "Ubuntu 22.04", "docker": "Контейнер api"},
        ),
    )
    state_c.curator_quotas.confirmation_remaining = 2
    state_c.curator_quotas.shown_cards = 1
    state_c.curator_history.append(
        WaitResolutionEvent(
            call_id="live-cur-card-1",
            action_name="confirmation",
            action_arguments={
                "server-name": "Сервер API",
                "short-desc": "Сервер API с контейнерами Docker",
                "tags-short-desc": {"host": "Ubuntu 22.04", "docker": "Контейнер api"},
            },
            input_kind="remark",
            text="Уберите тег docker",
            received_at="2026-12-10T06:25:00Z",
            thinking="Показываю первую редакцию карточки.",
        )
    )
    inp_c = assemble_curator_input(state_c, instruction=prompt)
    dec_c, _ = await _run_live_turn(
        label="curator-c-deny-tag-remark",
        model_input=inp_c,
        state=state_c,
        role="curator",
        prompt_hash=prompt.version_hash,
        artifact=art_c,
    )
    assert dec_c.format_valid is True
    assert dec_c.action_name == "deny"
    assert isinstance(dec_c.arguments["reason"], str) and dec_c.arguments["reason"].strip()
