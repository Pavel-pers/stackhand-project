"""Bridge the independent Baseline runner to the shared session manager."""

from collections.abc import Mapping
from typing import Any, Protocol

from stackhand.agents.roles import get_role_spec
from stackhand.agents.runtime import ANSWER_LIMIT_USER_MESSAGE, QUESTION_LIMIT_USER_MESSAGE
from stackhand.app.graph_adapter import (
    GraphCompletedResult,
    GraphInterruptResult,
    GraphMode,
    GraphStepResult,
    SessionRuntimeContext,
    ThreadExecutionStats,
    make_wait_id,
)
from stackhand.app.journal import redact_secrets
from stackhand.handles.catalog import Arguments
from stackhand.inference.turn import JournalStoreTurnObserver, TurnContext

from .planning import Plan, PlanCall
from .runtime import BaselineRuntime, Conversation
from .types import ToolResult

WORK_QUOTAS = get_role_spec("orchestrator")


class Onboarding(Protocol):
    def close_session(self, session_id: str) -> None: ...

    async def start(self, runtime: SessionRuntimeContext) -> GraphStepResult: ...

    async def resume(
        self, graph_input: Mapping[str, Any], runtime: SessionRuntimeContext,
    ) -> GraphStepResult: ...


class BaselineSessionRunner:
    def __init__(self, work: BaselineRuntime, onboarding: Onboarding | None) -> None:
        self._work = work
        self._onboarding = onboarding
        self._session_id: str | None = None
        self._conversation: Conversation | None = None
        self._stats: ThreadExecutionStats | None = None
        self._questions = 0
        self._answers = 0

    def reset_runtime_state(self) -> None:
        if self._session_id is not None:
            self.close_session(self._session_id)
        self._session_id = None
        self._conversation = None
        self._stats = None
        self._questions = 0
        self._answers = 0

    def close_session(self, session_id: str) -> None:
        if self._onboarding is not None:
            self._onboarding.close_session(session_id)
        if self._session_id == session_id:
            self._conversation = None
            self._session_id = None

    def get_thread_stats(self, session_id: str) -> ThreadExecutionStats:
        if self._stats is not None and self._stats.thread_id == session_id:
            return self._stats
        return ThreadExecutionStats(thread_id=session_id)

    async def start(
        self, *, session_id: str, mode: GraphMode, initial_state: Mapping[str, Any],
        runtime: SessionRuntimeContext,
    ) -> GraphStepResult:
        self.reset_runtime_state()
        self._session_id = session_id
        self._stats = ThreadExecutionStats(thread_id=session_id, starts=1)
        if mode == "add":
            if self._onboarding is None:
                raise RuntimeError("This Baseline runner only supports working sessions.")
            return await self._onboarding.start(runtime)
        self._conversation = Conversation()
        return await self._reply(initial_state["prompts"][0], runtime)

    async def resume(
        self, *, session_id: str, mode: GraphMode, graph_input: Mapping[str, Any],
        runtime: SessionRuntimeContext,
    ) -> GraphStepResult:
        if session_id != self._session_id or self._stats is None:
            raise RuntimeError("Baseline session is no longer active.")
        self._stats.resumes += 1
        if mode == "add":
            if self._onboarding is None:
                raise RuntimeError("This Baseline runner only supports working sessions.")
            return await self._onboarding.resume(graph_input, runtime)
        return await self._reply(graph_input["text"], runtime)

    async def _reply(self, text: str, runtime: SessionRuntimeContext) -> GraphStepResult:
        assert self._conversation is not None
        def correlation(context: TurnContext, call: PlanCall, server_id: str | None) -> dict[str, Any]:
            return {
                "call_id": f"{context.model_call_id}-tool-{call.position}",
                "role": "baseline",
                "turn_id": context.turn_id,
                "model_call_id": context.model_call_id,
                "server_id": server_id,
            }

        def on_start(context: TurnContext, call: PlanCall, server_id: str, name: str, args: Arguments) -> None:
            runtime.journal.record_tool_started(
                runtime.session_id, name=name, args=redact_secrets(args.model_dump(mode="json")),
                **correlation(context, call, server_id),
            )

        def on_result(context: TurnContext, call: PlanCall, result: ToolResult, started: bool) -> None:
            keys = correlation(context, call, result.server_id)
            if not started:
                runtime.journal.record_tool_rejected(
                    runtime.session_id, name=call.name if call.error is None else None,
                    reason=str(result.data["code"]), format_valid=call.error is None,
                    **keys,
                )
                return
            data = redact_secrets(result.data)
            failed = "code" in data
            runtime.journal.record_tool_finished(
                runtime.session_id, name=result.name, args=redact_secrets(call.arguments or {}),
                outcome="error" if failed else "ok",
                error=data if failed else None, result=None if failed else data, **keys,
            )

        def on_plan(context: TurnContext, plan: Plan, results: list[ToolResult]) -> None:
            json_valid = plan.kind != "invalid" or plan.error == "invalid_terminal_arguments"
            schema_valid = plan.kind != "invalid" and not any(
                call.error for call in plan.calls
            ) and not any(result.data.get("code") in {"invalid_arguments", "invalid_server_id"}
                          for result in results)
            runtime.journal.record_dispatch_validation(
                scope_id=runtime.session_id, model_call_id=context.model_call_id,
                fmt_json=json_valid, fmt_schema=schema_valid,
                format_valid=json_valid and schema_valid,
            )

        response = await self._work.reply(
            self._conversation, text, session_id=runtime.session_id,
            observer=JournalStoreTurnObserver(runtime.journal),
            env=runtime.journal.env, on_tool_start=on_start, on_tool_result=on_result, on_plan=on_plan,
        )
        if response.kind == "question":
            if self._questions >= WORK_QUOTAS.quota_for_key("ask-user").limit:
                return GraphCompletedResult(close_reason="question_limit", final_message=QUESTION_LIMIT_USER_MESSAGE)
            self._questions += 1
            return GraphInterruptResult(
                wait_kind="question", wait_id=make_wait_id("question"),
                payload={"text": response.text, "role": "baseline"},
            )
        if response.kind == "model_limit":
            return GraphCompletedResult(close_reason="model_limit", final_message=response.text)
        if response.kind == "error":
            self._conversation = None
            return GraphCompletedResult(close_reason="internal_error", final_message=response.text)
        self._answers += 1
        if self._answers >= WORK_QUOTAS.quota_for_key("answer-user+reject").limit:
            return GraphCompletedResult(
                close_reason="answer_limit", final_message=ANSWER_LIMIT_USER_MESSAGE,
                assistant_reply_before_close=response.text, assistant_role="baseline",
            )
        return GraphInterruptResult(
            wait_kind="prompt", wait_id=make_wait_id("prompt"),
            payload={"reply_text": response.text, "role": "baseline"},
        )
