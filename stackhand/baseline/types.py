"""Data passed between the Baseline runtime and the shared application services."""

from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Literal

from stackhand.handles.catalog import Arguments
from stackhand.handles.results import HandleResult

Architecture = Literal["agentic", "baseline"]
MAX_HANDLES_PER_SERVER = 20
# Existing work quota allows fifteen delegations with at most twenty reads each.
MAX_HANDLES_PER_SESSION = 15 * MAX_HANDLES_PER_SERVER


@dataclass(frozen=True)
class ServerDescription:
    server_id: str
    name: str
    description: str
    ip: str


ServerRegistry = Callable[[], Sequence[ServerDescription]]
ReadHandle = Callable[[str, str, Arguments, Callable[[], None]], Awaitable[HandleResult]]


@dataclass(frozen=True)
class ToolResult:
    """One model-visible result, including rejected calls in a valid plan."""

    call_id: str
    name: str
    server_id: str | None
    data: Mapping[str, object]
