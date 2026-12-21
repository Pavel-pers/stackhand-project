"""Common domain types, protocols, exceptions, and I01 ModelInput bridge for Group A."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from typing import Any, Literal, Protocol, runtime_checkable

from stackhand.inference import ModelInput

GraphMode = Literal["work", "add"]
RoleName = Literal["orchestrator", "local_agent", "inspector", "curator"]
HistoryScope = Literal["session", "run", "inspection", "curation"]
WaitKind = Literal["prompt", "question", "card"]
UserInputKind = Literal["prompt", "reply", "remark", "confirm", "decline", "stop"]
CuratorBranch = Literal["initial", "after_third_card_remark"]
PreflightStatus = Literal["pending", "admitted", "rejected"]
EscalationKind = Literal["no_template", "wrong_addressee", "infra", "ambiguous"]
HandleFamily = Literal["host", "web", "docker", "insp"]
CloseReason = Literal[
    "added",
    "deny",
    "last_card",
    "install_failed",
    "inspection_access_lost",
    "answer_limit",
    "question_limit",
    "tool_limit",
    "model_limit",
    "stopped",
    "new_chat",
    "internal_error",
]

WEB_COMPATIBLE_TAGS: frozenset[str] = frozenset({"web", "web/nginx", "web/apache"})


class AgentsError(Exception):
    """Base error for Group A domain and context assembly invariants."""


class ContextAssemblyError(AgentsError):
    """Raised when a ModelInput cannot legally be constructed from the given state."""


class FormNotAdmittedError(ContextAssemblyError):
    """Raised when attempting to build an onboarding ModelInput before form admission."""


class InvalidRoleTransitionError(AgentsError):
    """Raised on an invalid role, graph mode, wait target, or transition configuration."""


class InvalidStateError(AgentsError):
    """Raised when graph state or event invariants are violated."""


@runtime_checkable
class HandleSpecProtocol(Protocol):
    """Minimal H01 handle specification needed by Group A context assembly and dispatch."""

    @property
    def name(self) -> str: ...

    def tool_schema(self) -> dict[str, Any]: ...


@runtime_checkable
class HandleCatalogProtocol(Protocol):
    """Catalog provider returning deterministic native function schemas for a role and server tags."""

    def schemas_for(
        self,
        role: RoleName,
        tags: Sequence[str] = (),
    ) -> Sequence[dict[str, Any]]: ...


HandleLookupCallable = Callable[
    [str, Sequence[str]],
    Mapping[str, HandleSpecProtocol] | Sequence[HandleSpecProtocol | dict[str, Any]],
]
HandleCatalogSource = HandleCatalogProtocol | HandleLookupCallable


def normalize_working_handle_families(tags: Iterable[str]) -> frozenset[HandleFamily]:
    """Resolve supported H01 working handle families from server tags.

    `host` is always present for any onboarded Linux server.
    `web`, `web/nginx`, and `web/apache` enable `web` (H01 decision).
    `docker` enables `docker`.
    `unsupported:*` and unknown tags add zero handle families.
    """
    families: set[HandleFamily] = {"host"}
    for tag in tags:
        if tag in WEB_COMPATIBLE_TAGS:
            families.add("web")
        elif tag == "docker":
            families.add("docker")
    return frozenset(families)


__all__ = [
    "WEB_COMPATIBLE_TAGS",
    "AgentsError",
    "CloseReason",
    "ContextAssemblyError",
    "CuratorBranch",
    "EscalationKind",
    "FormNotAdmittedError",
    "GraphMode",
    "HandleCatalogProtocol",
    "HandleCatalogSource",
    "HandleFamily",
    "HandleLookupCallable",
    "HandleSpecProtocol",
    "HistoryScope",
    "InvalidRoleTransitionError",
    "InvalidStateError",
    "ModelInput",
    "PreflightStatus",
    "RoleName",
    "UserInputKind",
    "WaitKind",
    "normalize_working_handle_families",
]
