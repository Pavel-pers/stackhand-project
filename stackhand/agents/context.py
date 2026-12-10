"""A02. Deterministic assembly of ModelInput(messages, tools) for one logical model turn."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from copy import deepcopy
from dataclasses import dataclass
from typing import Any

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage, ToolMessage

from .actions import role_action_schemas
from .roles import ROLE_SPECS
from .serialization import dumps_model_json
from .state import (
    AddGraphState,
    DeliveredReplyEvent,
    ExecutedActionEvent,
    LocalAgentRunState,
    RejectedAttemptEvent,
    RoleHistoryEvent,
    SubsequentPromptEvent,
    WaitResolutionEvent,
    WorkGraphState,
)
from .types import (
    CloseReason,
    ContextAssemblyError,
    CuratorBranch,
    FormNotAdmittedError,
    HandleCatalogProtocol,
    HandleCatalogSource,
    HandleSpecProtocol,
    ModelInput,
    RoleName,
    normalize_working_handle_families,
)

FIXED_RULES_BLOCK: str = (
    "Текущую задачу задаёт запрос инженера, поручение оркестратора или этап добавления сервера. "
    "Учитывай последующие ответы и замечания инженера в пределах своей роли. "
    "Описания серверов и результаты чтений служат источниками фактов. "
    "Отметки графа описывают ход задачи. Отклонённая попытка не выполнялась. "
    "При исправлении следуй последней системной диагностике, сохрани цель текущей задачи и "
    "подтверждённые факты."
)

LIMITS_PREFIX: str = "Осталось попыток — "
CURATOR_AFTER_THIRD_CARD_NOTE: str = (
    "Доступны deny и confirmation. Новая карточка не показывается."
)
REJECTED_ACTION_MARKER: str = "[Граф] Предыдущее действие отклонено до исполнения."
REJECTED_TAIL_INSTRUCTION: str = (
    "Верни ровно один нативный вызов инструмента без текста в ответе."
)
_RAW_CALLS_KEY: str = "ollama_tool_calls"
_LOCAL_CALL_IDS_KEY: str = "ollama_local_tool_call_ids"


def _escape_control_chars(text: str) -> str:
    """Escape `<`, `>`, and `&` so embedded text cannot forge template control tags."""
    return (
        text.replace("&", "\\u0026")
        .replace("<", "\\u003c")
        .replace(">", "\\u003e")
    )


def _sanitize_action_name(name: str) -> str:
    """Sanitize an action name for non-JSON summary text (no `<`, `>`, `&`, `{`, `}`)."""
    return (
        _escape_control_chars(name)
        .replace("{", "\\u007b")
        .replace("}", "\\u007d")
    )


def format_rejected_attempt_summary(event: RejectedAttemptEvent) -> str:
    """Format a rejected model attempt as plain Russian text without JSON or raw arguments.

    Prevents thinking/MoE models from echoing raw `{"arguments":...,"count":...,"name":...}`
    JSON into subsequent `AIMessage.content` turns (the `call_count_zero` cascade root cause),
    while never leaking invalid argument values, extra keys, or secrets.
    """
    if event.count == 0:
        return (
            "Отклонённый ход: модель вернула текст без нативного вызова инструмента "
            "(действие не выполнено)."
        )
    if event.count > 1:
        return (
            f"Отклонённый ход: получено несколько вызовов инструментов — {event.count} "
            "(ни один не выполнен)."
        )
    if event.name is None:
        return (
            "Отклонённый ход: указано нераспознанное или недоступное действие "
            "(действие не выполнено)."
        )
    safe_name = _sanitize_action_name(event.name)
    if event.arguments is None:
        return (
            f"Отклонённый ход: действие {safe_name} с некорректными аргументами "
            "(действие не выполнено)."
        )
    return (
        f"Отклонённый ход: действие {safe_name} с невалидными аргументами "
        "(действие не выполнено)."
    )


def format_tail_rejection_marker(active_diagnostic: str | None) -> str:
    """Build the tail `HumanMessage` marker for the latest rejected attempt.

    When `active_diagnostic` is empty/None, returns exact `REJECTED_ACTION_MARKER`.
    When `active_diagnostic` is active, starts with exact `REJECTED_ACTION_MARKER` and appends
    a compact diagnostic summary (excluding bulky `Схема аргументов — {...}`) plus an explicit
    native-call reminder so the rejection reason sits right at the generation cursor without
    accumulating stale diagnostics in history.
    """
    if active_diagnostic is None or not active_diagnostic.strip():
        return REJECTED_ACTION_MARKER

    raw_lines = [line.strip() for line in active_diagnostic.splitlines() if line.strip()]
    has_named_invalid = any(line.startswith("Действие — ") for line in raw_lines)
    brief_lines: list[str] = []

    for line in raw_lines:
        if line.startswith("Схема аргументов — "):
            continue
        if has_named_invalid:
            if line.startswith(("Действие — ", "Поле — ", "Причина — ", "Исправление — ")):
                brief_lines.append(_escape_control_chars(line))
        else:
            if (
                (line.startswith("Действие ") and line.endswith("отклонено. Лимит исчерпан."))
                or line.startswith(("Причина — ", "Исправление — ", "Доступные действия — "))
            ):
                brief_lines.append(_escape_control_chars(line))

    if not brief_lines:
        # Fallback for custom/non-canonical diagnostic strings (e.g. unit-test fixtures).
        for line in raw_lines:
            if line.startswith("Схема аргументов — "):
                continue
            brief_lines.append(_escape_control_chars(line))
            if len(brief_lines) >= 4:
                break

    if not brief_lines:
        return REJECTED_ACTION_MARKER

    return "\n".join((REJECTED_ACTION_MARKER, *brief_lines, REJECTED_TAIL_INSTRUCTION))


@dataclass(frozen=True)
class InstructionTemplate:
    """Versioned static role instruction template (optional wrapper for journal hashing)."""

    role: RoleName
    text: str
    version_hash: str

    def __post_init__(self) -> None:
        if not isinstance(self.text, str) or not self.text.strip():
            raise ContextAssemblyError("InstructionTemplate.text must be a non-empty string")
        if not isinstance(self.version_hash, str) or not self.version_hash.strip():
            raise ContextAssemblyError("InstructionTemplate.version_hash must be a non-empty string")


def _extract_instruction(role: RoleName, instruction: str | InstructionTemplate) -> str:
    if isinstance(instruction, InstructionTemplate):
        if instruction.role != role:
            raise ContextAssemblyError(
                f"Instruction template role {instruction.role!r} does not match active role {role!r}"
            )
        return instruction.text
    if not isinstance(instruction, str) or not instruction.strip():
        raise ContextAssemblyError("Role instruction must be a non-empty string")
    return instruction


def _validate_native_tool_schema(schema: Any) -> tuple[str, dict[str, Any]]:
    if not isinstance(schema, Mapping):
        raise ContextAssemblyError(f"Tool schema must be a mapping, got {type(schema).__name__}")
    if schema.get("type") != "function":
        raise ContextAssemblyError(f"Tool schema must have type='function', got {schema.get('type')!r}")
    fn = schema.get("function")
    if not isinstance(fn, Mapping):
        raise ContextAssemblyError("Tool schema must contain a 'function' mapping")
    name = fn.get("name")
    if not isinstance(name, str) or not name:
        raise ContextAssemblyError("Tool schema function.name must be a non-empty string")
    params = fn.get("parameters")
    if not isinstance(params, Mapping):
        raise ContextAssemblyError(f"Tool schema {name!r} must contain a 'parameters' mapping")
    return name, deepcopy(dict(schema))


def _coerce_handle_schemas(raw: Any) -> list[dict[str, Any]]:
    items: Sequence[Any]
    if isinstance(raw, Mapping):
        items = list(raw.values())
    elif isinstance(raw, Sequence) and not isinstance(raw, (str, bytes)):
        items = raw
    else:
        raise ContextAssemblyError(
            f"Handle catalog returned unsupported collection type: {type(raw).__name__}"
        )

    result: list[dict[str, Any]] = []
    for item in items:
        if isinstance(item, HandleSpecProtocol):
            result.append(item.tool_schema())
        elif isinstance(item, Mapping):
            result.append(dict(item))
        else:
            raise ContextAssemblyError(
                f"Handle catalog entry must be HandleSpecProtocol or schema dict, got {type(item).__name__}"
            )
    return result


def _query_handle_catalog(
    handle_catalog: HandleCatalogSource,
    role: RoleName,
    tags: Sequence[str],
) -> list[dict[str, Any]]:
    if isinstance(handle_catalog, HandleCatalogProtocol):
        return _coerce_handle_schemas(handle_catalog.schemas_for(role, tuple(tags)))
    if callable(handle_catalog):
        schemas = _coerce_handle_schemas(handle_catalog(role, tuple(tags)))
        if not schemas and role == "local_agent":
            # Compatibility bridge for H01 callables accepting legacy 'local' role key.
            schemas = _coerce_handle_schemas(handle_catalog("local", tuple(tags)))
        return schemas
    raise ContextAssemblyError(
        "handle_catalog must implement HandleCatalogProtocol or be a callable(role, tags)"
    )


def build_system_message(
    role: RoleName,
    instruction: str | InstructionTemplate,
    limits: Mapping[str, int],
    *,
    curator_branch: CuratorBranch = "initial",
    active_diagnostic: str | None = None,
) -> SystemMessage:
    """Build the single leading SystemMessage per context-assembly.md.

    Top-level parts `[instruction, FIXED_RULES_BLOCK, limits_block, diagnostic?]` are joined
    with `"\\n\\n"`. Inside `limits_block`, curator `after_third_card_remark` appends the
    branch notice line with a single `"\\n"`. Empty/None diagnostic is omitted.
    """
    spec = ROLE_SPECS[role]
    instruction_text = _extract_instruction(role, instruction)

    expected_keys = set(spec.limit_prompt_keys)
    actual_keys = set(limits.keys())
    if actual_keys != expected_keys:
        raise ContextAssemblyError(
            f"Limits keys for role {role!r} must be {sorted(expected_keys)!r}, "
            f"got {sorted(actual_keys)!r}"
        )
    cleaned_limits: dict[str, int] = {}
    for key in spec.limit_prompt_keys:
        val = limits[key]
        if type(val) is not int or val < 0:
            raise ContextAssemblyError(
                f"Limit value for {role!r}.{key!r} must be a non-negative int, got {val!r}"
            )
        cleaned_limits[key] = val

    limits_block = f"{LIMITS_PREFIX}{dumps_model_json(cleaned_limits)}"
    if role == "curator" and curator_branch == "after_third_card_remark":
        limits_block = f"{limits_block}\n{CURATOR_AFTER_THIRD_CARD_NOTE}"

    parts: list[str] = [instruction_text, FIXED_RULES_BLOCK, limits_block]
    if active_diagnostic is not None:
        if not isinstance(active_diagnostic, str):
            raise ContextAssemblyError("active_diagnostic must be str or None")
        if active_diagnostic:
            parts.append(active_diagnostic)
    return SystemMessage(content="\n\n".join(parts))


def build_tools(
    role: RoleName,
    *,
    tags: Sequence[str] = (),
    handle_catalog: HandleCatalogSource | None = None,
    curator_branch: CuratorBranch = "initial",
) -> tuple[dict[str, Any], ...]:
    """Build deterministic full native tool schemas for the active role, branch, and server tags.

    Numeric quota exhaustion never removes tool schemas. Only curator's `after_third_card_remark`
    branch narrows role actions from `(QA, confirmation, deny)` to `(confirmation, deny)`.
    """
    spec = ROLE_SPECS[role]
    tools: list[dict[str, Any]] = []
    seen_names: set[str] = set()

    if spec.uses_handle_catalog:
        if handle_catalog is None:
            raise ContextAssemblyError(f"Role {role!r} requires a handle_catalog")
        raw_handle_schemas = _query_handle_catalog(
            handle_catalog,
            role,
            tags if role == "local_agent" else (),
        )
        allowed_families: frozenset[str] = (
            frozenset({"insp"})
            if role == "inspector"
            else normalize_working_handle_families(tags)
        )
        for schema in raw_handle_schemas:
            name, validated_schema = _validate_native_tool_schema(schema)
            family, sep, _ = name.partition(".")
            if not sep or family not in allowed_families:
                raise ContextAssemblyError(
                    f"Handle {name!r} is not permitted for role {role!r} with allowed families "
                    f"{sorted(allowed_families)!r}"
                )
            if name in seen_names:
                raise ContextAssemblyError(f"Duplicate handle tool schema name: {name!r}")
            seen_names.add(name)
            tools.append(validated_schema)

    for action_schema in role_action_schemas(role, curator_branch=curator_branch):
        name, validated_schema = _validate_native_tool_schema(action_schema)
        if name in seen_names:
            raise ContextAssemblyError(f"Tool name collision between handle and action: {name!r}")
        seen_names.add(name)
        tools.append(validated_schema)

    return tuple(tools)


def _build_executed_ai_message(
    *,
    call_id: str,
    name: str,
    arguments: Mapping[str, Any],
    thinking: str | None,
    raw_ollama_tool_calls: tuple[dict[str, Any], ...] | None,
    local_tool_call_ids: Mapping[str, int] | None,
) -> AIMessage:
    additional_kwargs: dict[str, Any] = {}
    if thinking is not None:
        additional_kwargs["reasoning_content"] = thinking
    if raw_ollama_tool_calls is not None:
        additional_kwargs[_RAW_CALLS_KEY] = [deepcopy(item) for item in raw_ollama_tool_calls]
    if local_tool_call_ids is not None:
        additional_kwargs[_LOCAL_CALL_IDS_KEY] = dict(local_tool_call_ids)
    return AIMessage(
        content="",
        tool_calls=[
            {
                "name": name,
                "args": deepcopy(dict(arguments)),
                "id": call_id,
                "type": "tool_call",
            }
        ],
        invalid_tool_calls=[],
        additional_kwargs=additional_kwargs,
    )


def project_history_events(
    events: Sequence[RoleHistoryEvent],
    *,
    active_diagnostic: str | None = None,
) -> list[BaseMessage]:
    """Project ordered role history events into LangChain messages per context-assembly.md."""
    messages: list[BaseMessage] = []
    last_index = len(events) - 1
    for idx, event in enumerate(events):
        if isinstance(event, SubsequentPromptEvent):
            messages.append(
                HumanMessage(
                    content=(
                        f"[Инженер · prompt · {event.received_at}]\n"
                        f"{dumps_model_json({'prompt': event.text})}"
                    )
                )
            )
        elif isinstance(event, ExecutedActionEvent):
            messages.append(
                _build_executed_ai_message(
                    call_id=event.call_id,
                    name=event.name,
                    arguments=event.arguments,
                    thinking=event.thinking,
                    raw_ollama_tool_calls=event.raw_ollama_tool_calls,
                    local_tool_call_ids=event.local_tool_call_ids,
                )
            )
            messages.append(
                ToolMessage(
                    content=event.result_content,
                    name=event.name,
                    tool_call_id=event.call_id,
                )
            )
        elif isinstance(event, WaitResolutionEvent):
            messages.append(
                _build_executed_ai_message(
                    call_id=event.call_id,
                    name=event.action_name,
                    arguments=event.action_arguments,
                    thinking=event.thinking,
                    raw_ollama_tool_calls=event.raw_ollama_tool_calls,
                    local_tool_call_ids=event.local_tool_call_ids,
                )
            )
            messages.append(
                ToolMessage(
                    content=f"[Инженер · {event.input_kind} · {event.received_at}]\n{event.text}",
                    name=event.action_name,
                    tool_call_id=event.call_id,
                )
            )
        elif isinstance(event, DeliveredReplyEvent):
            additional_kwargs: dict[str, Any] = {}
            if event.thinking is not None:
                additional_kwargs["reasoning_content"] = event.thinking
            messages.append(
                AIMessage(
                    content=event.text,
                    tool_calls=[],
                    invalid_tool_calls=[],
                    additional_kwargs=additional_kwargs,
                )
            )
        elif isinstance(event, RejectedAttemptEvent):
            additional_kwargs = {}
            if event.thinking is not None:
                additional_kwargs["reasoning_content"] = event.thinking
            messages.append(
                AIMessage(
                    content=format_rejected_attempt_summary(event),
                    tool_calls=[],
                    invalid_tool_calls=[],
                    additional_kwargs=additional_kwargs,
                )
            )
            marker = (
                format_tail_rejection_marker(active_diagnostic)
                if idx == last_index
                else REJECTED_ACTION_MARKER
            )
            messages.append(HumanMessage(content=marker))
        else:
            raise ContextAssemblyError(f"Unsupported history event type: {type(event).__name__}")
    return messages


def assemble_orchestrator_input(
    state: WorkGraphState,
    *,
    instruction: str | InstructionTemplate,
) -> ModelInput:
    """Assemble deterministic `ModelInput(messages, tools)` for an orchestrator turn."""
    if state.closed_reason is not None:
        raise ContextAssemblyError(
            f"Cannot assemble orchestrator ModelInput for closed session ({state.closed_reason})"
        )
    if state.wait is not None:
        raise ContextAssemblyError(
            f"Cannot assemble orchestrator ModelInput while wait {state.wait.wait_kind!r} is open"
        )

    system_message = build_system_message(
        "orchestrator",
        instruction,
        state.quotas.to_prompt_limits(),
        active_diagnostic=state.active_diagnostic,
    )
    task_payload = {
        "prompt": state.initial_prompt,
        "servers": [server.to_wire_dict() for server in state.servers],
    }
    task_message = HumanMessage(
        content=(
            f"[Инженер · prompt · {state.initial_prompt_received_at}]\n"
            f"{dumps_model_json(task_payload)}"
        )
    )
    history_messages = project_history_events(
        state.history,
        active_diagnostic=state.active_diagnostic,
    )
    tools = build_tools("orchestrator")
    return ModelInput(
        messages=(system_message, task_message, *history_messages),
        tools=tools,
    )


def assemble_local_agent_input(
    run_state: LocalAgentRunState,
    *,
    instruction: str | InstructionTemplate,
    handle_catalog: HandleCatalogSource,
    session_closed_reason: CloseReason | None = None,
) -> ModelInput:
    """Assemble deterministic `ModelInput(messages, tools)` for one local_agent run turn."""
    if session_closed_reason is not None:
        raise ContextAssemblyError(
            f"Cannot assemble local_agent ModelInput for closed session ({session_closed_reason})"
        )

    system_message = build_system_message(
        "local_agent",
        instruction,
        run_state.quotas.to_prompt_limits(),
        active_diagnostic=run_state.active_diagnostic,
    )
    task_payload = {
        "prompt": run_state.prompt,
        "server": run_state.server_projection.to_wire_dict(),
    }
    task_message = HumanMessage(
        content=f"[Поручение оркестратора]\n{dumps_model_json(task_payload)}"
    )
    history_messages = project_history_events(
        run_state.history,
        active_diagnostic=run_state.active_diagnostic,
    )
    tools = build_tools(
        "local_agent",
        tags=run_state.server_tags,
        handle_catalog=handle_catalog,
    )
    return ModelInput(
        messages=(system_message, task_message, *history_messages),
        tools=tools,
    )


def assemble_inspector_input(
    state: AddGraphState,
    *,
    instruction: str | InstructionTemplate,
    handle_catalog: HandleCatalogSource,
) -> ModelInput:
    """Assemble deterministic `ModelInput(messages, tools)` for an inspector turn.

    Refuses with `FormNotAdmittedError` when the onboarding form was not admitted by preflight.
    """
    if state.preflight_status != "admitted" or state.admitted_form is None:
        raise FormNotAdmittedError(
            f"Cannot assemble inspector ModelInput for form with preflight_status="
            f"{state.preflight_status!r}"
        )
    if state.closed_reason is not None:
        raise ContextAssemblyError(
            f"Cannot assemble inspector ModelInput for closed session ({state.closed_reason})"
        )
    if state.wait is not None:
        raise ContextAssemblyError(
            f"Cannot assemble inspector ModelInput while wait {state.wait.wait_kind!r} is open"
        )
    if state.active_role != "inspector":
        raise ContextAssemblyError(
            f"Cannot assemble inspector ModelInput when active_role={state.active_role!r}"
        )

    system_message = build_system_message(
        "inspector",
        instruction,
        state.inspector_quotas.to_prompt_limits(),
        active_diagnostic=state.inspector_active_diagnostic,
    )
    form_json = dumps_model_json(state.admitted_form.to_wire_dict())
    task_message = HumanMessage(
        content=f"[Форма]\n{form_json}\n\n[Чек-лист]\n{state.checklist}"
    )
    history_messages = project_history_events(
        state.inspector_history,
        active_diagnostic=state.inspector_active_diagnostic,
    )
    tools = build_tools("inspector", handle_catalog=handle_catalog)
    return ModelInput(
        messages=(system_message, task_message, *history_messages),
        tools=tools,
    )


def assemble_curator_input(
    state: AddGraphState,
    *,
    instruction: str | InstructionTemplate,
) -> ModelInput:
    """Assemble deterministic `ModelInput(messages, tools)` for a curator turn."""
    if state.preflight_status != "admitted":
        raise FormNotAdmittedError(
            f"Cannot assemble curator ModelInput for form with preflight_status="
            f"{state.preflight_status!r}"
        )
    if state.closed_reason is not None:
        raise ContextAssemblyError(
            f"Cannot assemble curator ModelInput for closed session ({state.closed_reason})"
        )
    if state.wait is not None:
        raise ContextAssemblyError(
            f"Cannot assemble curator ModelInput while wait {state.wait.wait_kind!r} is open"
        )
    if state.active_role != "curator":
        raise ContextAssemblyError(
            f"Cannot assemble curator ModelInput when active_role={state.active_role!r}"
        )
    if state.artifact is None:
        raise ContextAssemblyError("Cannot assemble curator ModelInput without accepted artifact")

    system_message = build_system_message(
        "curator",
        instruction,
        state.curator_quotas.to_prompt_limits(),
        curator_branch=state.curator_branch,
        active_diagnostic=state.curator_active_diagnostic,
    )
    task_payload = {
        "artifact": state.artifact.to_wire_dict(),
        "others": [other.to_wire_dict() for other in state.others],
    }
    task_message = HumanMessage(content=f"[Осмотр]\n{dumps_model_json(task_payload)}")
    history_messages = project_history_events(
        state.curator_history,
        active_diagnostic=state.curator_active_diagnostic,
    )
    tools = build_tools("curator", curator_branch=state.curator_branch)
    return ModelInput(
        messages=(system_message, task_message, *history_messages),
        tools=tools,
    )


def assemble_model_input(
    state: WorkGraphState | LocalAgentRunState | AddGraphState,
    *,
    instruction: str | InstructionTemplate,
    handle_catalog: HandleCatalogSource | None = None,
    session_closed_reason: CloseReason | None = None,
) -> ModelInput:
    """Unified A02 dispatcher assembling `ModelInput(messages, tools)` for any active role state."""
    if isinstance(state, WorkGraphState):
        return assemble_orchestrator_input(state, instruction=instruction)
    if isinstance(state, LocalAgentRunState):
        if handle_catalog is None:
            raise ContextAssemblyError("local_agent context assembly requires handle_catalog")
        return assemble_local_agent_input(
            state,
            instruction=instruction,
            handle_catalog=handle_catalog,
            session_closed_reason=session_closed_reason,
        )
    if isinstance(state, AddGraphState):
        if state.preflight_status != "admitted":
            raise FormNotAdmittedError(
                f"Cannot assemble onboarding ModelInput when preflight_status="
                f"{state.preflight_status!r}"
            )
        if state.active_role == "inspector":
            if handle_catalog is None:
                raise ContextAssemblyError("inspector context assembly requires handle_catalog")
            return assemble_inspector_input(
                state,
                instruction=instruction,
                handle_catalog=handle_catalog,
            )
        return assemble_curator_input(state, instruction=instruction)
    raise ContextAssemblyError(f"Unsupported state type: {type(state).__name__}")


__all__ = [
    "CURATOR_AFTER_THIRD_CARD_NOTE",
    "FIXED_RULES_BLOCK",
    "LIMITS_PREFIX",
    "REJECTED_ACTION_MARKER",
    "REJECTED_TAIL_INSTRUCTION",
    "InstructionTemplate",
    "assemble_curator_input",
    "assemble_inspector_input",
    "assemble_local_agent_input",
    "assemble_model_input",
    "assemble_orchestrator_input",
    "build_system_message",
    "build_tools",
    "format_rejected_attempt_summary",
    "format_tail_rejection_marker",
    "project_history_events",
]
