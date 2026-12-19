"""Decode one Baseline native response while retaining the ordered work rows."""

from collections import Counter
from copy import deepcopy
from dataclasses import dataclass, replace
from typing import Any, Literal

from langchain_core.messages import AIMessage
from pydantic import ValidationError

from stackhand.baseline.catalog import TERMINAL_ACTIONS, WORK_HANDLES
from stackhand.inference.types import RAW_TOOL_CALLS_KEY, local_tool_call_ids


@dataclass(frozen=True)
class PlanCall:
    position: int
    call_id: str
    name: str | None
    arguments: dict[str, Any] | None
    error: str | None
    raw: Any


@dataclass(frozen=True)
class Plan:
    kind: Literal["terminal", "work", "invalid"]
    calls: tuple[PlanCall, ...] = ()
    error: str | None = None


def _scripted_rows(message: AIMessage) -> list[dict[str, Any]]:
    """Reconstruct native shape for test clients that supply decoded calls only."""
    decoded = [*message.tool_calls, *message.invalid_tool_calls]
    positions = local_tool_call_ids(message)
    if all(call.get("id") in positions for call in decoded):
        decoded.sort(key=lambda call: positions[call["id"]])
    return [
        {
            "id": call.get("id"),
            "function": {"name": call.get("name"), "arguments": call.get("args")},
        }
        for call in decoded
    ]


def _parse_row(position: int, raw: Any, call_id: str) -> PlanCall:
    function = raw.get("function") if isinstance(raw, dict) else None
    raw_name = function.get("name") if isinstance(function, dict) else None
    raw_arguments = function.get("arguments") if isinstance(function, dict) else None
    name = raw_name if isinstance(raw_name, str) and raw_name.strip() else None
    arguments = deepcopy(raw_arguments) if isinstance(raw_arguments, dict) else None
    error = None
    if name is None or arguments is None:
        error = "malformed_tool_call"
    elif name not in TERMINAL_ACTIONS and name not in WORK_HANDLES:
        error = "unknown_tool"
    return PlanCall(position, call_id, name, arguments, error, deepcopy(raw))


def parse_plan(
    message: AIMessage,
    *,
    model_call_id: str,
    terminal_only: bool = False,
) -> Plan:
    """Accept one dialogue action or an ordered batch of read candidates."""
    raw_calls = (
        message.additional_kwargs[RAW_TOOL_CALLS_KEY]
        if RAW_TOOL_CALLS_KEY in message.additional_kwargs
        else _scripted_rows(message)
    )
    if message.content:
        return Plan("invalid", error="unexpected_visible_text")
    if not isinstance(raw_calls, list) or not raw_calls:
        return Plan("invalid", error="missing_native_tool_calls")

    locals_by_position = {pos: call_id for call_id, pos in local_tool_call_ids(message).items()}
    ids = []
    for position, raw in enumerate(raw_calls):
        native_id = raw.get("id") if isinstance(raw, dict) else None
        if isinstance(native_id, str) and native_id.strip():
            ids.append(native_id)
        else:
            ids.append(locals_by_position.get(position, f"{model_call_id}:call:{position}"))
    counts = Counter(ids)
    reserved = set(ids)
    calls = []
    for position, (raw, call_id) in enumerate(zip(raw_calls, ids, strict=True)):
        if counts[call_id] == 1:
            calls.append(_parse_row(position, raw, call_id))
            continue
        replacement_id = f"{model_call_id}:duplicate:{position}"
        while replacement_id in reserved:
            replacement_id += ":"
        reserved.add(replacement_id)
        parsed = _parse_row(position, raw, replacement_id)
        calls.append(replace(parsed, error="duplicate_tool_call_id"))

    rows = tuple(calls)
    if any(call.name in TERMINAL_ACTIONS for call in rows):
        call = rows[0]
        if len(rows) != 1 or call.error is not None or call.arguments is None or call.name is None:
            return Plan("invalid", rows, "invalid_terminal_envelope")
        try:
            arguments = TERMINAL_ACTIONS[call.name].arguments.model_validate(call.arguments)
        except ValidationError:
            return Plan("invalid", rows, "invalid_terminal_arguments")
        if any(not value.strip() for value in arguments.model_dump().values()):
            return Plan("invalid", rows, "invalid_terminal_arguments")
        return Plan("terminal", rows)

    if terminal_only or not any(call.name is not None for call in rows):
        return Plan("invalid", rows, "expected_terminal_action" if terminal_only else "invalid_work_envelope")
    return Plan("work", rows)
