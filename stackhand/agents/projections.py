"""U01/A02 allowlist-only data projections, immutable InspectorArtifact, and CardFields.

All projections select strictly allowlisted fields and NEVER read `ssh_key`, `conn-ssh-key`,
or any unauthorized attribute (also preserving SQLAlchemy deferred_raiseload safety on U01).
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

from .serialization import count_words, dumps_model_json
from .types import InvalidStateError


def _require_non_empty_str(value: Any, field_name: str) -> str:
    if not isinstance(value, str) or not value:
        raise InvalidStateError(f"Field {field_name!r} must be a non-empty string")
    return value


def _require_tags(raw_tags: Any, *, require_host: bool = False) -> tuple[str, ...]:
    if not isinstance(raw_tags, (list, tuple)):
        raise InvalidStateError("Field 'tags' must be a list or tuple of strings")
    tags: list[str] = []
    seen: set[str] = set()
    for tag in raw_tags:
        if not isinstance(tag, str) or not tag:
            raise InvalidStateError("Every tag must be a non-empty string")
        if tag in seen:
            raise InvalidStateError(f"Duplicate tag {tag!r} in tags")
        seen.add(tag)
        tags.append(tag)
    if require_host and "host" not in seen:
        raise InvalidStateError("Tag 'host' is required")
    return tuple(tags)


def _require_str_map(raw_map: Any, field_name: str) -> dict[str, str]:
    if not isinstance(raw_map, Mapping):
        raise InvalidStateError(f"Field {field_name!r} must be a mapping of string to string")
    cleaned: dict[str, str] = {}
    for key, val in raw_map.items():
        if not isinstance(key, str) or not key:
            raise InvalidStateError(f"Keys in {field_name!r} must be non-empty strings")
        if not isinstance(val, str) or not val:
            raise InvalidStateError(f"Values in {field_name!r} must be non-empty strings")
        cleaned[key] = val
    return cleaned


def _read_field(source: Any, *candidates: str) -> Any:
    if isinstance(source, Mapping):
        for key in candidates:
            if key in source:
                return source[key]
        raise InvalidStateError(f"Missing required field (tried {candidates!r})")
    for attr in candidates:
        if "-" not in attr and hasattr(source, attr):
            return getattr(source, attr)
    raise InvalidStateError(f"Missing required attribute (tried {candidates!r})")


def _read_conn_field(source: Any, wire_key: str, attr_key: str) -> str:
    if isinstance(source, Mapping):
        if wire_key in source:
            return _require_non_empty_str(source[wire_key], wire_key)
        conn_info = source.get("conn-info")
        if isinstance(conn_info, Mapping) and wire_key in conn_info:
            return _require_non_empty_str(conn_info[wire_key], f"conn-info.{wire_key}")
        if attr_key in source:
            return _require_non_empty_str(source[attr_key], attr_key)
        raise InvalidStateError(f"Missing required connection field {wire_key!r}")
    for attr in (attr_key, wire_key):
        if hasattr(source, attr):
            return _require_non_empty_str(getattr(source, attr), attr)
    raise InvalidStateError(f"Missing required connection attribute {attr_key!r}")


@dataclass(frozen=True)
class OrchestratorServerProjection:
    """Allowlisted U01 brief server projection for the orchestrator (6 fields only)."""

    server_name: str
    ip: str
    user: str
    tags: tuple[str, ...]
    short_desc: str
    tags_short_desc: Mapping[str, str]

    def __post_init__(self) -> None:
        _require_non_empty_str(self.server_name, "server-name")
        _require_non_empty_str(self.ip, "ip")
        _require_non_empty_str(self.user, "user")
        _require_non_empty_str(self.short_desc, "short-desc")
        object.__setattr__(self, "tags", _require_tags(self.tags))
        object.__setattr__(
            self,
            "tags_short_desc",
            _require_str_map(self.tags_short_desc, "tags-short-desc"),
        )

    def to_wire_dict(self) -> dict[str, Any]:
        return {
            "server-name": self.server_name,
            "ip": self.ip,
            "user": self.user,
            "tags": list(self.tags),
            "short-desc": self.short_desc,
            "tags-short-desc": dict(self.tags_short_desc),
        }


@dataclass(frozen=True)
class LocalAgentServerProjection:
    """Allowlisted U01 full server projection for one local_agent run (2 fields only)."""

    full_desc: str
    tags_full_desc: Mapping[str, str]

    def __post_init__(self) -> None:
        _require_non_empty_str(self.full_desc, "full-desc")
        object.__setattr__(
            self,
            "tags_full_desc",
            _require_str_map(self.tags_full_desc, "tags-full-desc"),
        )

    def to_wire_dict(self) -> dict[str, Any]:
        return {
            "full-desc": self.full_desc,
            "tags-full-desc": dict(self.tags_full_desc),
        }


@dataclass(frozen=True)
class InspectorFormProjection:
    """Allowlisted admitted form projection for the inspector (3 fields; SSH key excluded)."""

    conn_ip: str
    conn_user: str
    description: str

    def __post_init__(self) -> None:
        _require_non_empty_str(self.conn_ip, "conn-ip")
        _require_non_empty_str(self.conn_user, "conn-user")
        _require_non_empty_str(self.description, "description")

    def to_wire_dict(self) -> dict[str, str]:
        return {
            "conn-ip": self.conn_ip,
            "conn-user": self.conn_user,
            "description": self.description,
        }


@dataclass(frozen=True)
class InspectorArtifact:
    """Immutable validated output of inspector `submit(full-desc, tags, tags-full-desc)`."""

    full_desc: str
    tags: tuple[str, ...]
    tags_full_desc: Mapping[str, str]
    artifact_version: str = ""
    submit_call_id: str | None = field(default=None, compare=False)

    def __post_init__(self) -> None:
        _require_non_empty_str(self.full_desc, "full-desc")
        tags = _require_tags(self.tags, require_host=True)
        tags_full_desc = _require_str_map(self.tags_full_desc, "tags-full-desc")
        if set(tags_full_desc.keys()) != set(tags):
            raise InvalidStateError(
                "Inspector artifact 'tags-full-desc' keys must match 'tags' exactly"
            )
        object.__setattr__(self, "tags", tags)
        object.__setattr__(self, "tags_full_desc", tags_full_desc)
        if not isinstance(self.artifact_version, str):
            raise InvalidStateError("InspectorArtifact.artifact_version must be a string")
        if not self.artifact_version:
            digest = hashlib.sha256(
                dumps_model_json(self.to_wire_dict()).encode("utf-8")
            ).hexdigest()[:16]
            object.__setattr__(self, "artifact_version", f"v1:{digest}")
        if self.submit_call_id is not None and (
            not isinstance(self.submit_call_id, str) or not self.submit_call_id.strip()
        ):
            raise InvalidStateError("InspectorArtifact.submit_call_id must be a non-empty string or None")

    def to_wire_dict(self) -> dict[str, Any]:
        return {
            "full-desc": self.full_desc,
            "tags": list(self.tags),
            "tags-full-desc": dict(self.tags_full_desc),
        }


@dataclass(frozen=True)
class CuratorOtherServerProjection:
    """Allowlisted neighbor summary for the curator (3 fields only)."""

    server_name: str
    tags: tuple[str, ...]
    short_desc: str

    def __post_init__(self) -> None:
        _require_non_empty_str(self.server_name, "server-name")
        _require_non_empty_str(self.short_desc, "short-desc")
        object.__setattr__(self, "tags", _require_tags(self.tags))

    def to_wire_dict(self) -> dict[str, Any]:
        return {
            "server-name": self.server_name,
            "tags": list(self.tags),
            "short-desc": self.short_desc,
        }


@dataclass(frozen=True)
class CardFields:
    """The 4 public confirmation card fields exposed to the session adapter (roles-context.md).

    `server_name`, `short_desc`, and `tags_short_desc` come from curator `confirmation`;
    `tags` comes verbatim from the inspector's `artifact` (including any `unsupported:*`).
    """

    server_name: str
    short_desc: str
    tags: tuple[str, ...]
    tags_short_desc: Mapping[str, str]

    def __post_init__(self) -> None:
        _require_non_empty_str(self.server_name, "server-name")
        _require_non_empty_str(self.short_desc, "short-desc")
        tags = _require_tags(self.tags, require_host=True)
        tags_short_desc = _require_str_map(self.tags_short_desc, "tags-short-desc")
        if set(tags_short_desc.keys()) != set(tags):
            raise InvalidStateError("Card 'tags-short-desc' keys must match 'tags' exactly")
        name_words = count_words(self.server_name)
        if not (1 <= name_words <= 4):
            raise InvalidStateError(f"Card 'server-name' must have 1..4 words, got {name_words}")
        short_words = count_words(self.short_desc)
        if not (1 <= short_words <= 49):
            raise InvalidStateError(f"Card 'short-desc' must have 1..49 words, got {short_words}")
        for tag, desc in tags_short_desc.items():
            desc_words = count_words(desc)
            if not (1 <= desc_words <= 30):
                raise InvalidStateError(
                    f"Card 'tags-short-desc[{tag!r}]' must have 1..30 words, got {desc_words}"
                )
        object.__setattr__(self, "tags", tags)
        object.__setattr__(self, "tags_short_desc", tags_short_desc)

    @classmethod
    def from_confirmation_and_artifact(
        cls,
        confirmation: Mapping[str, Any],
        artifact: InspectorArtifact,
    ) -> CardFields:
        """Build validated CardFields combining curator `confirmation` with `artifact.tags`."""
        return cls(
            server_name=_read_field(confirmation, "server-name", "server_name"),
            short_desc=_read_field(confirmation, "short-desc", "short_desc"),
            tags=artifact.tags,
            tags_short_desc=_read_field(confirmation, "tags-short-desc", "tags_short_desc"),
        )

    def to_wire_dict(self) -> dict[str, Any]:
        """Hyphenated canonical card field names (`server-name`, `short-desc`, `tags`, `tags-short-desc`)."""
        return {
            "server-name": self.server_name,
            "short-desc": self.short_desc,
            "tags": list(self.tags),
            "tags-short-desc": dict(self.tags_short_desc),
        }

    def to_public_dict(self) -> dict[str, Any]:
        """Public session-api.md card payload keys (`server_name`, `short_desc`, `tags`, `tags_short_desc`)."""
        return {
            "server_name": self.server_name,
            "short_desc": self.short_desc,
            "tags": list(self.tags),
            "tags_short_desc": dict(self.tags_short_desc),
        }


def project_orchestrator_server(record: Any) -> OrchestratorServerProjection:
    """Project one server record strictly to orchestrator's 6 allowlisted fields."""
    if isinstance(record, OrchestratorServerProjection):
        return record
    return OrchestratorServerProjection(
        server_name=_read_field(record, "server-name", "server_name"),
        ip=_read_conn_field(record, "ip", "conn_ip"),
        user=_read_conn_field(record, "user", "conn_user"),
        tags=_require_tags(_read_field(record, "tags")),
        short_desc=_read_field(record, "short-desc", "short_desc"),
        tags_short_desc=_require_str_map(
            _read_field(record, "tags-short-desc", "tags_short_desc"),
            "tags-short-desc",
        ),
    )


def project_orchestrator_servers(
    records: Iterable[Any],
) -> tuple[OrchestratorServerProjection, ...]:
    """Project an ordered sequence of server records for orchestrator context."""
    return tuple(project_orchestrator_server(record) for record in records)


def project_local_agent_server(record: Any) -> LocalAgentServerProjection:
    """Project one server record strictly to local_agent's 2 full fields."""
    if isinstance(record, LocalAgentServerProjection):
        return record
    return LocalAgentServerProjection(
        full_desc=_read_field(record, "full-desc", "full_desc"),
        tags_full_desc=_require_str_map(
            _read_field(record, "tags-full-desc", "tags_full_desc"),
            "tags-full-desc",
        ),
    )


def project_inspector_form(form: Any) -> InspectorFormProjection:
    """Project an admitted onboarding form strictly to 3 fields, physically excluding SSH keys."""
    if isinstance(form, InspectorFormProjection):
        return form
    return InspectorFormProjection(
        conn_ip=_read_field(form, "conn-ip", "conn_ip", "ip"),
        conn_user=_read_field(form, "conn-user", "conn_user", "user"),
        description=_read_field(form, "description"),
    )


def project_inspector_artifact(artifact: Any) -> InspectorArtifact:
    """Project and validate an inspector submit artifact strictly to its 3 fields (+ version metadata)."""
    if isinstance(artifact, InspectorArtifact):
        return artifact
    raw_version = (
        artifact.get("artifact_version", "")
        if isinstance(artifact, Mapping)
        else getattr(artifact, "artifact_version", "")
    )
    raw_submit_call_id = (
        artifact.get("submit_call_id")
        if isinstance(artifact, Mapping)
        else getattr(artifact, "submit_call_id", None)
    )
    return InspectorArtifact(
        full_desc=_read_field(artifact, "full-desc", "full_desc"),
        tags=_require_tags(_read_field(artifact, "tags"), require_host=True),
        tags_full_desc=_require_str_map(
            _read_field(artifact, "tags-full-desc", "tags_full_desc"),
            "tags-full-desc",
        ),
        artifact_version=str(raw_version) if isinstance(raw_version, str) else "",
        submit_call_id=(
            str(raw_submit_call_id)
            if isinstance(raw_submit_call_id, str) and raw_submit_call_id.strip()
            else None
        ),
    )


def project_curator_other(record: Any) -> CuratorOtherServerProjection:
    """Project one existing neighbor server strictly to curator's 3 allowlisted fields."""
    if isinstance(record, CuratorOtherServerProjection):
        return record
    return CuratorOtherServerProjection(
        server_name=_read_field(record, "server-name", "server_name"),
        tags=_require_tags(_read_field(record, "tags")),
        short_desc=_read_field(record, "short-desc", "short_desc"),
    )


def project_curator_others(
    records: Iterable[Any],
) -> tuple[CuratorOtherServerProjection, ...]:
    """Project existing neighbor servers for curator context (empty tuple allowed)."""
    return tuple(project_curator_other(record) for record in records)


__all__ = [
    "CardFields",
    "CuratorOtherServerProjection",
    "InspectorArtifact",
    "InspectorFormProjection",
    "LocalAgentServerProjection",
    "OrchestratorServerProjection",
    "project_curator_other",
    "project_curator_others",
    "project_inspector_artifact",
    "project_inspector_form",
    "project_local_agent_server",
    "project_orchestrator_server",
    "project_orchestrator_servers",
]
