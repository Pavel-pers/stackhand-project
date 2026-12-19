"""Native schemas for Baseline's read-only catalog and dialogue actions."""

from collections.abc import Mapping
from types import MappingProxyType

from stackhand.agents.actions import ROLE_ACTION_SPECS, RoleActionSpec
from stackhand.handles.catalog import CATALOG, Handle

WORK_HANDLES: Mapping[str, Handle] = MappingProxyType(
    {handle.name: handle for handle in CATALOG if handle.role == "local" and handle.kind in ("A", "B")}
)
TERMINAL_ACTIONS: Mapping[str, RoleActionSpec] = MappingProxyType(
    {name: ROLE_ACTION_SPECS["orchestrator"][name] for name in ("answer-user", "ask-user", "reject")}
)


def working_tools() -> tuple[dict, ...]:
    """Expose a fresh schema for each working handle without mutating the shared catalog."""
    tools = []
    for handle in WORK_HANDLES.values():
        schema = handle.tool_schema()
        parameters = schema["function"]["parameters"]
        parameters["properties"]["server_id"] = {
            "type": "string",
            "minLength": 1,
            "description": "Точный идентификатор сервера из текущего реестра.",
        }
        parameters["required"] = [*parameters.get("required", ()), "server_id"]
        tools.append(schema)
    return tuple(tools)


def terminal_tools() -> tuple[dict, ...]:
    """Expose only the dialogue actions available in both Baseline phases."""
    return tuple(action.tool_schema() for action in TERMINAL_ACTIONS.values())