"""U03: Strict Pydantic v2 / OpenAPI schemas for Stackhand public REST and SSE protocol."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated, Any, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SecretStr,
    field_validator,
    model_validator,
)

from stackhand.agents.types import CloseReason, GraphMode, WaitKind
from stackhand.app.servers import (
    ServerValidationError,
    normalize_ip,
    validate_server_fields,
    validate_server_id,
    validate_tags,
)

# ---------------------------------------------------------------------------
# Internal validation helpers (aligned with U01 / session-api.md)
# ---------------------------------------------------------------------------


def _word_count(value: str) -> int:
    return len(value.split())


def _require_non_blank(value: str, label: str) -> str:
    if not value or not value.strip():
        raise ValueError(f"{label} must be a non-empty string.")
    return value


def _validate_canonical_ip_value(value: str) -> str:
    try:
        canonical = normalize_ip(value)
    except ServerValidationError as exc:
        raise ValueError(exc.message) from None
    if canonical != value:
        raise ValueError("IP address must be in canonical form.")
    return canonical


def _validate_short_tag_descriptions(
    tags: list[str],
    tags_short_desc: dict[str, str],
) -> dict[str, str]:
    try:
        clean_tags = validate_tags(tags)
    except ServerValidationError as exc:
        raise ValueError(exc.message) from None

    if set(tags_short_desc.keys()) != set(clean_tags):
        raise ValueError("tags_short_desc keys must exactly match tags.")

    validated: dict[str, str] = {}
    for tag in clean_tags:
        desc = tags_short_desc[tag]
        if not (1 <= _word_count(desc) <= 30):
            raise ValueError(f"Short description for tag {tag!r} must contain 1 to 30 words.")
        validated[tag] = desc
    return validated


# ---------------------------------------------------------------------------
# Strict Error Schemas
# ---------------------------------------------------------------------------


class ServerNotFoundErrorResponse(BaseModel):
    """Strict 404 body for server endpoints (`{"code": "server_not_found"}`)."""

    model_config = ConfigDict(extra="forbid")

    code: Literal["server_not_found"]


class ServerReadErrorResponse(BaseModel):
    """Strict 500 body for server GET endpoints (`{"code": "server_read_failed"}`)."""

    model_config = ConfigDict(extra="forbid")

    code: Literal["server_read_failed"]


class ErrorDetailResponse(BaseModel):
    """Structured error body for session, preflight, delete, and feedback endpoints."""

    model_config = ConfigDict(extra="forbid")

    code: Annotated[str, Field(min_length=1)]
    message: Annotated[str, Field(min_length=1)]


class ValidationFieldError(BaseModel):
    """Sanitized validation error item (never echoes raw input or secrets)."""

    model_config = ConfigDict(extra="forbid")

    loc: list[str]
    type: Annotated[str, Field(min_length=1)]
    msg: Annotated[str, Field(min_length=1)]


class ValidationErrorResponse(BaseModel):
    """Sanitized 422 response returned on schema validation errors."""

    model_config = ConfigDict(extra="forbid")

    code: Literal["validation_error"]
    message: Annotated[str, Field(min_length=1)]
    errors: list[ValidationFieldError]


# ---------------------------------------------------------------------------
# Server Endpoints (GET /servers, GET /servers/{server_id}, preflight, delete)
# ---------------------------------------------------------------------------


class ServerListItem(BaseModel):
    """Public list item for ``GET /servers`` (strictly 3 required non-null fields)."""

    model_config = ConfigDict(extra="forbid")

    server_id: Annotated[str, Field(min_length=1)]
    server_name: Annotated[str, Field(min_length=1)]
    ip: Annotated[str, Field(min_length=1)]

    @field_validator("server_id")
    @classmethod
    def _check_server_id(cls, value: str) -> str:
        try:
            return validate_server_id(value)
        except ServerValidationError as exc:
            raise ValueError(exc.message) from None

    @field_validator("server_name")
    @classmethod
    def _check_server_name(cls, value: str) -> str:
        if not (1 <= _word_count(value) <= 4):
            raise ValueError("server_name must contain 1 to 4 words.")
        return value

    @field_validator("ip")
    @classmethod
    def _check_ip(cls, value: str) -> str:
        return _validate_canonical_ip_value(value)


class ServerDetailResponse(BaseModel):
    """Public details for ``GET /servers/{server_id}`` (strictly 5 required non-null fields)."""

    model_config = ConfigDict(extra="forbid")

    server_name: Annotated[str, Field(min_length=1)]
    ip: Annotated[str, Field(min_length=1)]
    short_desc: Annotated[str, Field(min_length=1)]
    tags: Annotated[list[Annotated[str, Field(min_length=1)]], Field(min_length=1)]
    tags_short_desc: dict[str, Annotated[str, Field(min_length=1)]]

    @field_validator("server_name")
    @classmethod
    def _check_server_name(cls, value: str) -> str:
        if not (1 <= _word_count(value) <= 4):
            raise ValueError("server_name must contain 1 to 4 words.")
        return value

    @field_validator("ip")
    @classmethod
    def _check_ip(cls, value: str) -> str:
        return _validate_canonical_ip_value(value)

    @field_validator("short_desc")
    @classmethod
    def _check_short_desc(cls, value: str) -> str:
        if not (1 <= _word_count(value) <= 49):
            raise ValueError("short_desc must contain 1 to 49 words.")
        return value

    @field_validator("tags")
    @classmethod
    def _check_tags(cls, value: list[str]) -> list[str]:
        try:
            return validate_tags(value)
        except ServerValidationError as exc:
            raise ValueError(exc.message) from None

    @model_validator(mode="after")
    def _check_tag_descriptions(self) -> ServerDetailResponse:
        self.tags_short_desc = _validate_short_tag_descriptions(self.tags, self.tags_short_desc)
        return self


class PreflightRequest(BaseModel):
    """Request body for ``POST /servers/preflight``."""

    model_config = ConfigDict(extra="forbid")

    conn_ip: Annotated[str, Field(alias="conn-ip", min_length=1)]
    conn_user: Annotated[str, Field(alias="conn-user", min_length=1)]
    conn_ssh_key: Annotated[SecretStr, Field(alias="conn-ssh-key")]
    description: Annotated[str, Field(min_length=1)]
    server_name: str | None = None

    @field_validator("server_name")
    @classmethod
    def _check_server_name(cls, value: str | None) -> str | None:
        if value is not None and not 1 <= _word_count(value) <= 4:
            raise ValueError("Server name must contain between one and four words.")
        return value

    @field_validator("conn_ip")
    @classmethod
    def _check_conn_ip(cls, value: str) -> str:
        try:
            return normalize_ip(value)
        except ServerValidationError as exc:
            raise ValueError(exc.message) from None

    @field_validator("conn_user")
    @classmethod
    def _check_conn_user(cls, value: str) -> str:
        return _require_non_blank(value, "conn-user")

    @field_validator("conn_ssh_key")
    @classmethod
    def _check_conn_ssh_key(cls, value: SecretStr) -> SecretStr:
        if not value.get_secret_value().strip():
            raise ValueError("SSH key must be non-empty.")
        return value

    @field_validator("description")
    @classmethod
    def _check_description(cls, value: str) -> str:
        return _require_non_blank(value, "description")


class PreflightResponse(BaseModel):
    """Success response for ``POST /servers/preflight`` issuing a one-time admission."""

    model_config = ConfigDict(extra="forbid")

    admission_id: Annotated[str, Field(min_length=1)]
    operation_id: Annotated[str, Field(min_length=1)]
    ip: Annotated[str, Field(min_length=1)]
    user: Annotated[str, Field(min_length=1)]


ServerCleanupOutcome = Literal["cleaned", "partial", "host_unreachable", "failed"]


class DeleteServerResponse(BaseModel):
    """Success response for ``DELETE /servers/{server_id}``."""

    model_config = ConfigDict(extra="forbid")

    server_id: Annotated[str, Field(min_length=1)]
    server_name: Annotated[str, Field(min_length=1)]
    ip: Annotated[str, Field(min_length=1)]
    host_reachable: bool
    cleanup_outcome: ServerCleanupOutcome
    residual: list[str]
    warning: str | None


# ---------------------------------------------------------------------------
# Public Snapshot & SSE Event Schemas (shared between REST snapshot and SSE)
# ---------------------------------------------------------------------------

PublicSpeaker = Literal["user", "assistant", "system"]


class StatusEventData(BaseModel):
    """Transient status event (`event: status`); also exposed in ``current_status``."""

    model_config = ConfigDict(extra="forbid")

    kind: Literal["status"]
    text: Annotated[str, Field(min_length=1)]
    can_stop: bool


class QuestionEventData(BaseModel):
    """Question event opening a ``question`` wait (`event: question`)."""

    model_config = ConfigDict(extra="forbid")

    kind: Literal["question"]
    wait_id: Annotated[str, Field(min_length=1)]
    text: Annotated[str, Field(min_length=1)]
    options: list[Annotated[str, Field(min_length=1)]]


class CardEventData(BaseModel):
    """Confirmation card event opening a ``card`` wait (`event: card`)."""

    model_config = ConfigDict(extra="forbid")

    kind: Literal["card"]
    wait_id: Annotated[str, Field(min_length=1)]
    revision: Annotated[int, Field(ge=1, le=3)]
    server_name: Annotated[str, Field(min_length=1)]
    short_desc: Annotated[str, Field(min_length=1)]
    tags: Annotated[list[Annotated[str, Field(min_length=1)]], Field(min_length=1)]
    tags_short_desc: dict[str, Annotated[str, Field(min_length=1)]]
    consent_text: Annotated[str, Field(min_length=1)]

    @field_validator("server_name")
    @classmethod
    def _check_server_name(cls, value: str) -> str:
        if not (1 <= _word_count(value) <= 4):
            raise ValueError("server_name must contain 1 to 4 words.")
        return value

    @field_validator("short_desc")
    @classmethod
    def _check_short_desc(cls, value: str) -> str:
        if not (1 <= _word_count(value) <= 49):
            raise ValueError("short_desc must contain 1 to 49 words.")
        return value

    @field_validator("tags")
    @classmethod
    def _check_tags(cls, value: list[str]) -> list[str]:
        try:
            return validate_tags(value)
        except ServerValidationError as exc:
            raise ValueError(exc.message) from None

    @model_validator(mode="after")
    def _check_tag_descriptions(self) -> CardEventData:
        self.tags_short_desc = _validate_short_tag_descriptions(self.tags, self.tags_short_desc)
        return self


class MessageEventData(BaseModel):
    """Whole public message event (`event: message`)."""

    model_config = ConfigDict(extra="forbid")

    kind: Literal["message"]
    message_id: Annotated[str, Field(min_length=1)]
    speaker: PublicSpeaker
    text: Annotated[str, Field(min_length=1)]


class ClosedEventData(BaseModel):
    """Terminal session closure event (`event: closed`)."""

    model_config = ConfigDict(extra="forbid")

    kind: Literal["closed"]
    reason: CloseReason


PublicEventData = Annotated[
    StatusEventData | QuestionEventData | CardEventData | MessageEventData | ClosedEventData,
    Field(discriminator="kind"),
]


class PublicEventEnvelope(BaseModel):
    """Cursor-indexed public event `{seq, data}` shared by snapshots and SSE."""

    model_config = ConfigDict(extra="forbid")

    seq: Annotated[int, Field(ge=1)]
    data: PublicEventData


# ---------------------------------------------------------------------------
# Session Commands, Waits, Snapshots, Registry, and Feedback
# ---------------------------------------------------------------------------


class PendingWait(BaseModel):
    """Currently open user wait in a live session snapshot."""

    model_config = ConfigDict(extra="forbid")

    id: Annotated[str, Field(min_length=1)]
    kind: WaitKind


class CreateSessionRequest(BaseModel):
    """Request body for ``POST /sessions``."""

    model_config = ConfigDict(extra="forbid")

    mode: GraphMode
    command_id: Annotated[str, Field(min_length=1)]
    admission_id: Annotated[str, Field(min_length=1)] | None = None
    replace_session_id: Annotated[str, Field(min_length=1)] | None = None

    @field_validator("command_id")
    @classmethod
    def _check_command_id(cls, value: str) -> str:
        return _require_non_blank(value, "command_id")

    @field_validator("admission_id", "replace_session_id")
    @classmethod
    def _check_optional_ids(cls, value: str | None) -> str | None:
        if value is not None and not value.strip():
            raise ValueError("Identifier must be a non-empty string when provided.")
        return value


class CommandReceipt(BaseModel):
    """Idempotent acceptance receipt `{session_id, cursor}` for create and input commands."""

    model_config = ConfigDict(extra="forbid")

    session_id: Annotated[str, Field(min_length=1)]
    cursor: Annotated[int, Field(ge=0)]


class PromptInput(BaseModel):
    """Engineer prompt input addressing an open ``prompt`` wait."""

    model_config = ConfigDict(extra="forbid")

    kind: Literal["prompt"]
    wait_id: Annotated[str, Field(min_length=1)]
    text: Annotated[str, Field(min_length=1)]

    @field_validator("wait_id", "text")
    @classmethod
    def _check_non_blank(cls, value: str) -> str:
        return _require_non_blank(value, "field")


class ReplyInput(BaseModel):
    """Engineer reply addressing an open ``question`` wait."""

    model_config = ConfigDict(extra="forbid")

    kind: Literal["reply"]
    wait_id: Annotated[str, Field(min_length=1)]
    text: Annotated[str, Field(min_length=1)]

    @field_validator("wait_id", "text")
    @classmethod
    def _check_non_blank(cls, value: str) -> str:
        return _require_non_blank(value, "field")


class RemarkInput(BaseModel):
    """Engineer remark addressing an open ``card`` wait."""

    model_config = ConfigDict(extra="forbid")

    kind: Literal["remark"]
    wait_id: Annotated[str, Field(min_length=1)]
    text: Annotated[str, Field(min_length=1)]

    @field_validator("wait_id", "text")
    @classmethod
    def _check_non_blank(cls, value: str) -> str:
        return _require_non_blank(value, "field")


class ConfirmInput(BaseModel):
    """Engineer confirmation addressing an open ``card`` wait."""

    model_config = ConfigDict(extra="forbid")

    kind: Literal["confirm"]
    wait_id: Annotated[str, Field(min_length=1)]

    @field_validator("wait_id")
    @classmethod
    def _check_wait_id(cls, value: str) -> str:
        return _require_non_blank(value, "wait_id")


class DeclineInput(BaseModel):
    """Engineer decline addressing an open ``card`` wait."""

    model_config = ConfigDict(extra="forbid")

    kind: Literal["decline"]
    wait_id: Annotated[str, Field(min_length=1)]

    @field_validator("wait_id")
    @classmethod
    def _check_wait_id(cls, value: str) -> str:
        return _require_non_blank(value, "wait_id")


class StopInput(BaseModel):
    """Explicit Stop input (no ``wait_id`` or ``text`` permitted)."""

    model_config = ConfigDict(extra="forbid")

    kind: Literal["stop"]


SessionInputPayload = Annotated[
    PromptInput | ReplyInput | RemarkInput | ConfirmInput | DeclineInput | StopInput,
    Field(discriminator="kind"),
]


class SessionInputRequest(BaseModel):
    """Request body for ``POST /sessions/{sid}/input``."""

    model_config = ConfigDict(extra="forbid")

    command_id: Annotated[str, Field(min_length=1)]
    input: SessionInputPayload

    @field_validator("command_id")
    @classmethod
    def _check_command_id(cls, value: str) -> str:
        return _require_non_blank(value, "command_id")


class ChatRegistryEntryResponse(BaseModel):
    """Single session entry in ``GET /sessions``."""

    model_config = ConfigDict(extra="forbid")

    session_id: Annotated[str, Field(min_length=1)]
    mode: GraphMode
    title: Annotated[str, Field(min_length=1)]


class ChatRegistryResponse(BaseModel):
    """Response body for ``GET /sessions`` (`active_session_id` and `sessions` both required)."""

    model_config = ConfigDict(extra="forbid")

    active_session_id: Annotated[str, Field(min_length=1)] | None
    sessions: list[ChatRegistryEntryResponse]


class SessionSnapshotResponse(BaseModel):
    """Consistent session snapshot for ``GET /sessions/{sid}`` at position ``cursor``."""

    model_config = ConfigDict(extra="forbid")

    session_id: Annotated[str, Field(min_length=1)]
    mode: GraphMode
    cursor: Annotated[int, Field(ge=0)]
    pending: PendingWait | None
    can_stop: bool
    current_status: StatusEventData | None
    events: list[PublicEventEnvelope]
    closed: ClosedEventData | None


FeedbackRating = Literal["up", "down"]


class FeedbackRequest(BaseModel):
    """Request body for ``POST /sessions/{sid}/feedback``."""

    model_config = ConfigDict(extra="forbid")

    command_id: Annotated[str, Field(min_length=1)]
    message_id: Annotated[str, Field(min_length=1)]
    rating: FeedbackRating
    comment: str | None = None

    @field_validator("command_id", "message_id")
    @classmethod
    def _check_ids(cls, value: str) -> str:
        return _require_non_blank(value, "identifier")


class FeedbackResponse(BaseModel):
    """Deterministic idempotent response for ``POST /sessions/{sid}/feedback``."""

    model_config = ConfigDict(extra="forbid")

    session_id: Annotated[str, Field(min_length=1)]
    command_id: Annotated[str, Field(min_length=1)]
    message_id: Annotated[str, Field(min_length=1)]
    rating: FeedbackRating
    comment: str | None
    ts: Annotated[str, Field(min_length=1)]


# ---------------------------------------------------------------------------
# Internal Eval-Only Sandbox Schemas (U-P10, never exported to public OpenAPI)
# ---------------------------------------------------------------------------


class SandboxStatusResponse(BaseModel):
    """Response body for ``GET /internal/sandbox/status`` (eval-only, ``include_in_schema=False``)."""

    model_config = ConfigDict(extra="forbid")

    env: Literal["eval"]
    active_session_id: str | None
    protected_install: bool
    server_count: Annotated[int, Field(ge=0)]


class SandboxResetServerInput(BaseModel):
    """Validated server seed entry for ``POST /internal/sandbox/reset`` (full U01 passport rules)."""

    model_config = ConfigDict(extra="forbid")

    server_id: str | None = None
    server_name: str
    ip: str
    ssh_user: str = "evalbot"
    ssh_key: SecretStr | None = None
    short_desc: str
    full_desc: str
    tags: list[str]
    tags_short_desc: dict[str, str]
    tags_full_desc: dict[str, str]
    manifest_version: str = "1"
    operation_id: str | None = None
    inspected_at: datetime | None = None

    @field_validator("server_id")
    @classmethod
    def _check_server_id(cls, value: str | None) -> str | None:
        if value is None:
            return None
        try:
            return validate_server_id(value)
        except ServerValidationError as exc:
            raise ValueError(exc.message) from None

    @field_validator("server_name")
    @classmethod
    def _check_server_name(cls, value: str) -> str:
        if not (1 <= _word_count(value) <= 4):
            raise ValueError("server_name must contain 1 to 4 words.")
        return value

    @field_validator("ip")
    @classmethod
    def _check_ip(cls, value: str) -> str:
        try:
            return normalize_ip(value)
        except ServerValidationError as exc:
            raise ValueError(exc.message) from None

    @field_validator("ssh_user")
    @classmethod
    def _check_ssh_user(cls, value: str) -> str:
        return _require_non_blank(value, "ssh_user")

    @field_validator("ssh_key")
    @classmethod
    def _check_ssh_key(cls, value: SecretStr | None) -> SecretStr | None:
        if value is not None and not value.get_secret_value().strip():
            raise ValueError("SSH key must be non-empty.")
        return value

    @field_validator("short_desc")
    @classmethod
    def _check_short_desc(cls, value: str) -> str:
        if not (1 <= _word_count(value) <= 49):
            raise ValueError("short_desc must contain 1 to 49 words.")
        return value

    @field_validator("full_desc")
    @classmethod
    def _check_full_desc(cls, value: str) -> str:
        if _word_count(value) < 1:
            raise ValueError("full_desc must be non-empty.")
        return value

    @field_validator("tags")
    @classmethod
    def _check_tags(cls, value: list[str]) -> list[str]:
        try:
            return validate_tags(value)
        except ServerValidationError as exc:
            raise ValueError(exc.message) from None

    @field_validator("manifest_version")
    @classmethod
    def _check_manifest_version(cls, value: str) -> str:
        return _require_non_blank(value, "manifest_version")

    @field_validator("operation_id")
    @classmethod
    def _check_operation_id(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return _require_non_blank(value, "operation_id")

    @field_validator("inspected_at", mode="before")
    @classmethod
    def _reject_bool_inspected_at(cls, value: Any) -> Any:
        if isinstance(value, bool):
            raise TypeError("inspected_at must be an ISO-8601 datetime or None.")
        return value

    @field_validator("inspected_at", mode="after")
    @classmethod
    def _normalize_inspected_at_utc(cls, value: datetime | None) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None or value.utcoffset() is None:
            return value.replace(tzinfo=UTC)
        return value.astimezone(UTC)

    @model_validator(mode="after")
    def _check_full_u01_passport(self) -> SandboxResetServerInput:
        try:
            validated = validate_server_fields(
                server_name=self.server_name,
                short_desc=self.short_desc,
                full_desc=self.full_desc,
                tags=self.tags,
                tags_short_desc=self.tags_short_desc,
                tags_full_desc=self.tags_full_desc,
                conn_ip=self.ip,
                conn_user=self.ssh_user,
                ssh_key=self.ssh_key.get_secret_value() if self.ssh_key is not None else None,
            )
        except ServerValidationError as exc:
            raise ValueError(exc.message) from None
        self.ip = str(validated["conn_ip"])
        self.tags = list(validated["tags"])
        self.tags_short_desc = dict(validated["tags_short_desc"])
        self.tags_full_desc = dict(validated["tags_full_desc"])
        return self


class SandboxResetRequest(BaseModel):
    """Request body for ``POST /internal/sandbox/reset`` (eval-only, ``include_in_schema=False``)."""

    model_config = ConfigDict(extra="forbid")

    ssh_key: SecretStr | None = None
    servers: list[SandboxResetServerInput] = Field(default_factory=list)

    @field_validator("ssh_key")
    @classmethod
    def _check_top_level_ssh_key(cls, value: SecretStr | None) -> SecretStr | None:
        if value is not None and not value.get_secret_value().strip():
            raise ValueError("SSH key must be non-empty.")
        return value

    @model_validator(mode="after")
    def _check_servers_consistency(self) -> SandboxResetRequest:
        seen_ips: set[str] = set()
        seen_server_ids: set[str] = set()
        seen_operation_ids: set[str] = set()

        for idx, srv in enumerate(self.servers):
            effective_key = srv.ssh_key if srv.ssh_key is not None else self.ssh_key
            if effective_key is None or not effective_key.get_secret_value().strip():
                raise ValueError(
                    f"servers[{idx}].ssh_key or top-level ssh_key is required and must be non-empty."
                )

            if srv.ip in seen_ips:
                raise ValueError(f"Duplicate canonical IP address in servers[{idx}]: {srv.ip}.")
            seen_ips.add(srv.ip)

            if srv.server_id is not None:
                if srv.server_id in seen_server_ids:
                    raise ValueError(f"Duplicate server_id in servers[{idx}]: {srv.server_id}.")
                seen_server_ids.add(srv.server_id)

            if srv.operation_id is not None:
                if srv.operation_id in seen_operation_ids:
                    raise ValueError(f"Duplicate operation_id in servers[{idx}]: {srv.operation_id}.")
                seen_operation_ids.add(srv.operation_id)

        return self


class SandboxResetResponse(BaseModel):
    """Response body for ``POST /internal/sandbox/reset`` (eval-only, ``include_in_schema=False``)."""

    model_config = ConfigDict(extra="forbid")

    ok: Literal[True]
    env: Literal["eval"]
    cleared_tables: Annotated[int, Field(ge=0)]
    server_count: Annotated[int, Field(ge=0)]
    server_ids: list[str]


__all__ = [
    "CardEventData",
    "ChatRegistryEntryResponse",
    "ChatRegistryResponse",
    "CloseReason",
    "ClosedEventData",
    "CommandReceipt",
    "ConfirmInput",
    "CreateSessionRequest",
    "DeclineInput",
    "DeleteServerResponse",
    "ErrorDetailResponse",
    "FeedbackRating",
    "FeedbackRequest",
    "FeedbackResponse",
    "GraphMode",
    "MessageEventData",
    "PendingWait",
    "PreflightRequest",
    "PreflightResponse",
    "PromptInput",
    "PublicEventData",
    "PublicEventEnvelope",
    "PublicSpeaker",
    "QuestionEventData",
    "RemarkInput",
    "ReplyInput",
    "SandboxResetRequest",
    "SandboxResetResponse",
    "SandboxResetServerInput",
    "SandboxStatusResponse",
    "ServerCleanupOutcome",
    "ServerDetailResponse",
    "ServerListItem",
    "ServerNotFoundErrorResponse",
    "ServerReadErrorResponse",
    "SessionInputPayload",
    "SessionInputRequest",
    "SessionSnapshotResponse",
    "StatusEventData",
    "StopInput",
    "ValidationErrorResponse",
    "ValidationFieldError",
    "WaitKind",
]
