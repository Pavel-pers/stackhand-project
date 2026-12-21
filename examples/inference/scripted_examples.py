"""Executable scripted-model examples and reusable queue builders for Group A & Group E (I06).

Run directly with:
    LANGSMITH_TRACING=false python -m examples.inference.scripted_examples

Demonstrates:
1. Wiring `ScriptedAttemptClient` into `TurnRunner` + `ContextBudgetGate` + `SessionCallBudget`
   + `JournalStoreTurnObserver` (zero HTTP requests, identical `run_turn` / `ModelInput` seam).
2. Finalization via both `async with client:` and explicit `client.assert_complete()`.
3. Reusable queue builders for the exact scenarios needed by A17/A18 and E05/E11:
   - 3 consecutive invalid tool calls (`host.load_profile` with `window.start` list)
   - 10 consecutive over-quota calls (`tool_limit` streak verification)
   - Clarifying questions (`ask-user` for orchestrator/inspector and `QA` for curator)
   - Confirmation cards (`confirmation` revisions and `deny`)
   - Single `network` retry and `work` (100) / `add` (400) session call ceilings
"""

from __future__ import annotations

import asyncio
import copy
from typing import Any, Literal

from stackhand.inference.calibration import build_short_control_input
from stackhand.inference.context import ContextBudgetGate
from stackhand.inference.profiles import QWEN38_27B_PROFILE
from stackhand.inference.scripted import (
    ScriptedAttemptClient,
    ScriptedStep,
    make_scripted_failure,
    make_scripted_tool_reply,
)
from stackhand.inference.turn import (
    InMemoryTurnObserver,
    JournalStoreProtocol,
    JournalStoreTurnObserver,
    SessionCallBudget,
    SessionMode,
    TurnRunner,
)
from stackhand.inference.types import (
    ModelInput,
    Reply,
    ScriptedProvenance,
)

# Exact `host.load_profile` arguments pinned by `docs/plans/I/I-4-scripted.md` L38.
CANONICAL_VALID_LOAD_PROFILE_ARGS: dict[str, Any] = {
    "resource": "cpu",
    "step": "hour",
    "window": {
        "start": "2026-10-27T00:00:00Z",
        "end": "2026-10-28T00:00:00Z",
    },
}

CANONICAL_INVALID_LOAD_PROFILE_ARGS: dict[str, Any] = {
    "resource": "cpu",
    "step": "hour",
    "window": {
        "start": ["2026-10-27T00:00:00Z"],
        "end": "2026-10-28T00:00:00Z",
    },
}


# ---------------------------------------------------------------------------
# Reusable Scripted Queue Builders for Group A (A17/A18) & Group E (E05/E11)
# ---------------------------------------------------------------------------


def build_three_invalid_calls_queue(
    *,
    id_prefix: str = "invalid-lp",
) -> tuple[ScriptedStep, ...]:
    """Build 3 consecutive invalid `host.load_profile` replies with distinct IDs (I-4 Row 4).

    Each reply uses the exact erroneous `window.start = ["2026-10-27T00:00:00Z"]` shape so
    Group A's dispatcher rejects all three turns (0 executions -> `internal_error` on streak 3).
    """
    return tuple(
        ScriptedStep(
            outcome=make_scripted_tool_reply(
                "host.load_profile",
                copy.deepcopy(CANONICAL_INVALID_LOAD_PROFILE_ARGS),
                call_id=f"{id_prefix}-{idx}",
                thinking=f"Попытка #{idx} построить профиль CPU с неверным типом window.start.",
            ),
            fixture_ref=f"examples/three-invalid/step-{idx}.json",
            label=f"invalid-load-profile-{idx}",
        )
        for idx in range(1, 4)
    )


def build_ten_over_quota_calls_queue(
    *,
    handle_name: str = "host.now_resources",
    arguments: dict[str, Any] | None = None,
    id_prefix: str = "over-quota",
) -> tuple[ScriptedStep, ...]:
    """Build 10 consecutive valid-schema handle calls after quota exhaustion (A05 `tool_limit`).

    Every call is schema-valid (`format_valid=True`, `executed=False`), triggering 10
    consecutive quota refusals and closing the session with `tool_limit`.
    """
    args = {} if arguments is None else copy.deepcopy(arguments)
    return tuple(
        ScriptedStep(
            outcome=make_scripted_tool_reply(
                handle_name,
                copy.deepcopy(args),
                call_id=f"{id_prefix}-{idx}",
                thinking=f"Повторный валидный вызов {handle_name} сверх исчерпанной квоты ({idx}/10).",
            ),
            fixture_ref=f"examples/over-quota/step-{idx}.json",
            label=f"over-quota-{idx}",
        )
        for idx in range(1, 11)
    )


def build_clarifying_questions_queue(
    *,
    role: Literal["orchestrator", "curator"] = "orchestrator",
    question_count: int = 2,
    follow_with_answer: bool = True,
) -> tuple[ScriptedStep, ...]:
    """Build a scripted clarifying-questions queue (`ask-user` for orchestrator, `QA` for curator)."""
    if question_count < 1:
        raise ValueError("question_count must be >= 1")

    steps: list[ScriptedStep] = []
    if role == "orchestrator":
        for idx in range(1, question_count + 1):
            steps.append(
                ScriptedStep(
                    outcome=make_scripted_tool_reply(
                        "ask-user",
                        {"question": f"Уточните целевой сервер для проверки CPU (вопрос {idx})."},
                        call_id=f"ask-user-{idx}",
                        thinking=f"В записях несколько похожих серверов; задаю уточнение #{idx}.",
                    ),
                    fixture_ref=f"examples/questions/orch-ask-{idx}.json",
                    label=f"ask-user-{idx}",
                )
            )
        if follow_with_answer:
            steps.append(
                ScriptedStep(
                    outcome=make_scripted_tool_reply(
                        "answer-user",
                        {
                            "text": (
                                "На сервере web-01 по замеру 2026-10-27T07:00:00Z загрузка CPU "
                                "составляет 24 %."
                            )
                        },
                        call_id="answer-user-final",
                        thinking="После уточнения инженера возвращаю итоговый ответ.",
                    ),
                    fixture_ref="examples/questions/orch-answer.json",
                    label="answer-user-final",
                )
            )
        return tuple(steps)

    for idx in range(1, question_count + 1):
        steps.append(
            ScriptedStep(
                outcome=make_scripted_tool_reply(
                    "QA",
                    {
                        "question": (
                            f"Чем добавляемый сервер отличается от существующего web-01 (уточнение {idx})?"
                        )
                    },
                    call_id=f"curator-qa-{idx}",
                    thinking=f"Описания пересекаются с web-01; уточняю отличительный признак #{idx}.",
                ),
                fixture_ref=f"examples/questions/curator-qa-{idx}.json",
                label=f"curator-qa-{idx}",
            )
        )
    if follow_with_answer:
        steps.append(
            ScriptedStep(
                outcome=make_scripted_tool_reply(
                    "confirmation",
                    {
                        "server-name": "web-02 резерв",
                        "short-desc": "Резервный веб-сервер витрины заказов на Ubuntu 24.04.",
                        "tags-short-desc": {
                            "host": "Ubuntu 24.04 LTS, 4 vCPU, 8 ГБ RAM",
                            "web": "Nginx HTTPS резервной витрины shop.example",
                        },
                    },
                    call_id="curator-confirm-after-qa",
                    thinking="Отличие уточнено; формирую карточку подтверждения.",
                ),
                fixture_ref="examples/questions/curator-confirm.json",
                label="curator-confirm-after-qa",
            )
        )
    return tuple(steps)


def build_confirmation_cards_queue(
    *,
    revisions: int = 2,
    end_with_deny: bool = False,
) -> tuple[ScriptedStep, ...]:
    """Build a curator queue of `confirmation` card revisions (and optional `deny` closure)."""
    if revisions < 0:
        raise ValueError("revisions must be >= 0")

    steps: list[ScriptedStep] = []
    for rev in range(1, revisions + 1):
        steps.append(
            ScriptedStep(
                outcome=make_scripted_tool_reply(
                    "confirmation",
                    {
                        "server-name": f"web-shop-{rev}",
                        "short-desc": f"Веб-сервер витрины заказов (редакция карточки {rev}).",
                        "tags-short-desc": {
                            "host": "Ubuntu 24.04 LTS, 4 vCPU, 8 ГБ RAM",
                            "web": f"Nginx HTTPS витрины shop.example, редакция {rev}",
                        },
                    },
                    call_id=f"card-rev-{rev}",
                    thinking=f"Готовлю редакцию #{rev} карточки подтверждения.",
                ),
                fixture_ref=f"examples/cards/confirmation-rev-{rev}.json",
                label=f"confirmation-rev-{rev}",
            )
        )
    if end_with_deny:
        steps.append(
            ScriptedStep(
                outcome=make_scripted_tool_reply(
                    "deny",
                    {
                        "reason": (
                            "Запрос на изменение технических фактов выходит за пределы "
                            "редактирования названия и краткого описания карточки."
                        )
                    },
                    call_id="curator-deny-1",
                    thinking="Инженер попросил изменить технические факты осмотра — отклоняю через deny.",
                ),
                fixture_ref="examples/cards/deny.json",
                label="curator-deny",
            )
        )
    return tuple(steps)


def build_network_retry_and_ceiling_queue(
    *,
    mode: SessionMode = "work",
    variant: Literal["valid", "invalid_schema", "network_to_timeout"] = "valid",
) -> tuple[ScriptedStep, ...]:
    """Build queues for `network` retry and `work` (100) / `add` (400) session call ceilings.

    - `variant="valid"`: `[Failure("network"), Reply(valid answer-user / confirmation)]`
    - `variant="invalid_schema"`: `[Reply(invalid schema answer-user / confirmation)]`
    - `variant="network_to_timeout"`: `[Failure("network"), Failure("timeout")]`
    """
    if mode not in ("work", "add"):
        raise ValueError(f"Unsupported session mode {mode!r}")

    if variant == "network_to_timeout":
        return (
            ScriptedStep(
                outcome=make_scripted_failure(
                    "network",
                    "ECONNRESET during attempt 1",
                    elapsed_ns=12_000,
                ),
                fixture_ref=f"examples/ceiling/{mode}-attempt-1-network.json",
                label=f"{mode}-network",
            ),
            ScriptedStep(
                outcome=make_scripted_failure(
                    "timeout",
                    "Overall 120s attempt deadline exceeded on retry",
                    elapsed_ns=120_000_000_000,
                ),
                fixture_ref=f"examples/ceiling/{mode}-attempt-2-timeout.json",
                label=f"{mode}-timeout",
            ),
        )

    if mode == "work":
        if variant == "valid":
            reply = make_scripted_tool_reply(
                "answer-user",
                {"text": "На сервере web-01 загрузка CPU 24 % по замеру 2026-10-27T07:00:00Z."},
                call_id="work-ceiling-valid",
                thinking="Потолочный ход work: формирую валидный answer-user.",
            )
        else:
            reply = make_scripted_tool_reply(
                "answer-user",
                {"text": 42},  # schema error: text must be string
                call_id="work-ceiling-invalid",
                thinking="Потолочный ход work: намеренная ошибка типа text.",
            )
    else:
        if variant == "valid":
            reply = make_scripted_tool_reply(
                "confirmation",
                {
                    "server-name": "web-01",
                    "short-desc": "Веб-сервер портала компании на Ubuntu 24.04.",
                    "tags-short-desc": {"host": "Ubuntu 24.04 LTS, 4 vCPU, 8 ГБ RAM"},
                },
                call_id="add-ceiling-valid",
                thinking="Потолочный ход add: формирую валидную карточку confirmation.",
            )
        else:
            reply = make_scripted_tool_reply(
                "confirmation",
                {"server-name": "web-01"},  # schema error: missing short-desc & tags-short-desc
                call_id="add-ceiling-invalid",
                thinking="Потолочный ход add: намеренная ошибка схемы confirmation.",
            )

    if variant == "valid":
        return (
            ScriptedStep(
                outcome=make_scripted_failure(
                    "network",
                    "Transient network drop before retry",
                    elapsed_ns=8_000,
                ),
                fixture_ref=f"examples/ceiling/{mode}-retry-1-network.json",
                label=f"{mode}-retry-network",
            ),
            ScriptedStep(
                outcome=reply,
                fixture_ref=f"examples/ceiling/{mode}-retry-2-valid.json",
                label=f"{mode}-retry-valid",
            ),
        )

    return (
        ScriptedStep(
            outcome=reply,
            fixture_ref=f"examples/ceiling/{mode}-invalid-schema.json",
            label=f"{mode}-invalid-schema",
        ),
    )


# ---------------------------------------------------------------------------
# End-to-End Runnable Integration Example (TurnRunner + Journal + assert_complete)
# ---------------------------------------------------------------------------


async def run_basic_scripted_turn_example(
    *,
    gate: ContextBudgetGate | None = None,
    journal_store: JournalStoreProtocol | None = None,
) -> dict[str, Any]:
    """Run a full scripted turn (`network -> valid answer-user`) through `TurnRunner`.

    Demonstrates exact setup for Group A & Group E:
    - `ScriptedProvenance` binding leaf version and fixture reference
    - `ScriptedAttemptClient` plugged into `TurnRunner` + `ContextBudgetGate` + `SessionCallBudget`
    - Optional `JournalStoreTurnObserver` writing SQLite `model.started`/`model.finished`
    - Finalization via both `async with client:` and explicit `client.assert_complete()`
    """
    resolved_gate = gate if gate is not None else ContextBudgetGate(QWEN38_27B_PROFILE)
    config = QWEN38_27B_PROFILE.to_model_config(seed=42)
    provenance = ScriptedProvenance(
        leaf_version="0.5",
        fixture_ref="examples/network-retry-answer-user.json",
        test_id="system/examples/network-retry",
        variant="default",
    )
    steps = build_network_retry_and_ceiling_queue(mode="work", variant="valid")
    budget = SessionCallBudget.for_mode("work")
    observer: InMemoryTurnObserver | JournalStoreTurnObserver = (
        JournalStoreTurnObserver(journal_store)
        if journal_store is not None
        else InMemoryTurnObserver()
    )

    model_input: ModelInput = build_short_control_input()

    async with ScriptedAttemptClient(steps, config=config, provenance=provenance) as client:
        runner = TurnRunner(
            client,
            resolved_gate,
            admission=budget,
            observer=observer,
        )
        ctx = client.bind_context(
            session_id="sess-example-basic",
            role="orchestrator",
            turn_id="turn-1",
            model_call_id="mc-example-1",
        )
        outcome = await runner.run_turn(model_input, context=ctx)
        assert isinstance(outcome, Reply)
        assert budget.used == 2
        assert len(client.snapshots) == 2
        assert client.snapshots[0].prepared.body == client.snapshots[1].prepared.body
        client.assert_complete()

    return {
        "session_id": "sess-example-basic",
        "attempts_sent": budget.used,
        "snapshots": len(client.snapshots),
        "remaining": client.remaining,
        "http_requests": client.http_requests_count,
        "reply_tool": outcome.message.tool_calls[0]["name"],
    }


async def run_all_examples() -> dict[str, Any]:
    """Execute all five scripted queue patterns and a SQLite `JournalStoreTurnObserver` demo."""
    from stackhand.app.db import create_schema, create_sqlite_engine
    from stackhand.app.journal import JournalStore

    gate = ContextBudgetGate(QWEN38_27B_PROFILE)
    config = QWEN38_27B_PROFILE.to_model_config(seed=42)
    sample_input = build_short_control_input()

    # 1. SQLite JournalStoreTurnObserver demo (`network -> Reply`)
    engine = create_sqlite_engine("sqlite://")
    create_schema(engine)
    store = JournalStore(engine, env="eval")
    store.open_session("sess-example-basic", mode="work")
    try:
        basic_summary = await run_basic_scripted_turn_example(gate=gate, journal_store=store)
        journal_events = store.list_events(scope_kind="session", scope_id="sess-example-basic")
        model_events = [ev for ev in journal_events if ev.kind.startswith("model.")]
        assert len(model_events) == 4  # started/finished x2
        assert all(ev.is_fixture is True for ev in model_events)
    finally:
        engine.dispose()

    # 2. Drain each reusable queue builder via `TurnRunner` + `async with client:`
    pattern_counts: dict[str, int] = {}
    patterns: tuple[tuple[str, tuple[ScriptedStep, ...], SessionMode, int], ...] = (
        ("three_invalid_calls", build_three_invalid_calls_queue(), "work", 0),
        ("ten_over_quota_calls", build_ten_over_quota_calls_queue(), "work", 0),
        ("clarifying_questions_orch", build_clarifying_questions_queue(role="orchestrator"), "work", 0),
        ("clarifying_questions_curator", build_clarifying_questions_queue(role="curator"), "add", 0),
        ("confirmation_cards_and_deny", build_confirmation_cards_queue(revisions=2, end_with_deny=True), "add", 0),
        ("work_ceiling_100", build_network_retry_and_ceiling_queue(mode="work", variant="invalid_schema"), "work", 99),
        ("add_ceiling_400", build_network_retry_and_ceiling_queue(mode="add", variant="network_to_timeout"), "add", 398),
    )

    for name, queue_steps, mode, initial_used in patterns:
        budget = SessionCallBudget.for_mode(mode, used=initial_used)
        obs = InMemoryTurnObserver()
        prov = ScriptedProvenance(leaf_version="0.5", fixture_ref=f"examples/{name}.json")
        async with ScriptedAttemptClient(queue_steps, config=config, provenance=prov) as client:
            runner = TurnRunner(client, gate, admission=budget, observer=obs)
            turn_idx = 0
            while client.remaining > 0:
                turn_idx += 1
                ctx = client.bind_context(
                    session_id=f"sess-ex-{name}",
                    role="orchestrator" if mode == "work" else "curator",
                    turn_id=f"turn-{turn_idx}",
                )
                await runner.run_turn(sample_input, context=ctx)
        pattern_counts[name] = client.consumed_count

    return {
        "basic_journal_demo": basic_summary,
        "patterns_consumed": pattern_counts,
    }


def main() -> None:
    """CLI entrypoint for `python -m examples.inference.scripted_examples`."""
    summary = asyncio.run(run_all_examples())
    print("Stackhand I06 scripted model examples completed cleanly (0 HTTP calls):")
    basic = summary["basic_journal_demo"]
    print(
        f"  - journal retry demo: attempts={basic['attempts_sent']}, "
        f"snapshots={basic['snapshots']}, reply_tool={basic['reply_tool']}, "
        f"http_requests={basic['http_requests']}"
    )
    for pattern, count in summary["patterns_consumed"].items():
        print(f"  - pattern {pattern}: consumed={count} step(s), remaining=0")


if __name__ == "__main__":
    main()


__all__ = [
    "CANONICAL_INVALID_LOAD_PROFILE_ARGS",
    "CANONICAL_VALID_LOAD_PROFILE_ARGS",
    "build_clarifying_questions_queue",
    "build_confirmation_cards_queue",
    "build_network_retry_and_ceiling_queue",
    "build_ten_over_quota_calls_queue",
    "build_three_invalid_calls_queue",
    "main",
    "run_all_examples",
    "run_basic_scripted_turn_example",
]
