"""U01: SQLite server storage, install intents, commit reconciliation, and role projections."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from ipaddress import ip_address
from typing import Any, Literal
from uuid import uuid4

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SecretStr,
    ValidationError,
    field_validator,
    model_validator,
)
from sqlalchemy import JSON, Date, Engine, ForeignKey, Integer, String, Text, delete, func, select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Mapped, Session, mapped_column

from stackhand.app.db import (
    Base,
    immediate_transaction,
    normalize_utc_timestamp,
    open_independent_session,
    utc_now_iso,
)
from stackhand.observability.contracts import is_replay_sentinel_credentials

VALID_INTENT_STATUSES = frozenset(
    {"pending", "committed", "failed_clean", "failed_residual", "unknown", "aborted"}
)
ReconciliationStatus = Literal[
    "owned_committed",
    "absent",
    "foreign_conflict",
    "storage_unavailable",
]


# ---------------------------------------------------------------------------
# Exceptions
# ---------------------------------------------------------------------------


class ServerError(Exception):
    """Base error for U01 server storage operations."""


class ServerNotFoundError(ServerError, LookupError):
    """Raised when no committed current server record exists for an exact server_id."""

    def __init__(self, server_id: str) -> None:
        self.server_id = server_id
        super().__init__(f"Server record not found: {server_id!r}")


class IntentNotFoundError(ServerError, LookupError):
    """Raised when an install intent cannot be found for an operation_id."""

    def __init__(self, operation_id: str) -> None:
        self.operation_id = operation_id
        super().__init__(f"Install intent not found: {operation_id!r}")


class AmbiguousServerNameError(ServerError):
    """Raised when multiple current servers share a server_name without IP disambiguation."""

    def __init__(self, server_name: str, count: int) -> None:
        self.server_name = server_name
        self.count = count
        super().__init__(f"Multiple servers ({count}) share server_name {server_name!r}; IP is required.")


class DuplicateServerIPError(ServerError):
    """Raised when a canonical IP already exists among current committed server records."""

    def __init__(self, canonical_ip: str) -> None:
        self.canonical_ip = canonical_ip
        super().__init__(f"Server with canonical IP {canonical_ip!r} already exists.")


class RetiredServerIdError(ServerError):
    """Raised when attempting to allocate or reuse a previously allocated/retired server_id."""

    def __init__(self, server_id: str) -> None:
        self.server_id = server_id
        super().__init__(f"server_id {server_id!r} was already allocated and cannot be reused.")


class ServerValidationError(ServerError, ValueError):
    """Raised when server form, draft, or record fields violate U01 constraints.

    Messages never include raw secret values.
    """

    def __init__(self, code: str, message: str, *, field: str | None = None) -> None:
        self.code = code
        self.message = message
        self.field = field
        super().__init__(message)


class IntentMismatchError(ServerError):
    """Raised when commit/intent arguments disagree or ready precondition is not satisfied."""


class ServerReadError(ServerError):
    """Base class for U01 read failures (maps to HTTP 500 server_read_failed in U03)."""


class ServerDataCorruptionError(ServerReadError):
    """Raised when a persisted SQLite server row violates U01 field/schema invariants on read."""

    def __init__(self, message: str = "Stored server record failed schema validation.") -> None:
        super().__init__(message)


class StorageUnavailableError(ServerReadError):
    """Raised when SQLite cannot be reached, queried, or committed."""

    def __init__(self, message: str = "SQLite storage is unavailable.") -> None:
        super().__init__(message)


# ---------------------------------------------------------------------------
# Validation Helpers (U01)
# ---------------------------------------------------------------------------


def _word_count(value: str) -> int:
    return len(value.split())


def normalize_ip(raw_ip: str) -> str:
    """Validate and canonicalize an IPv4 or IPv6 address.

    Rejects empty strings, whitespace, invalid addresses, and IPv6 zone IDs (``%...``).
    """
    if not isinstance(raw_ip, str) or not raw_ip:
        raise ServerValidationError("invalid_ip", "IP-адрес обязателен.", field="conn-ip")
    if raw_ip != raw_ip.strip() or any(ch.isspace() for ch in raw_ip):
        raise ServerValidationError(
            "invalid_ip", "IP-адрес не должен содержать пробельные символы.", field="conn-ip"
        )
    if "%" in raw_ip:
        raise ServerValidationError(
            "invalid_ip_zone_id",
            "IPv6-адрес не должен содержать идентификатор сетевого интерфейса.",
            field="conn-ip",
        )
    try:
        parsed = ip_address(raw_ip)
    except ValueError as exc:
        raise ServerValidationError("invalid_ip", "Некорректный IP-адрес.", field="conn-ip") from exc
    if getattr(parsed, "scope_id", None) is not None:
        raise ServerValidationError(
            "invalid_ip_zone_id",
            "IPv6-адрес не должен содержать идентификатор сетевого интерфейса.",
            field="conn-ip",
        )
    return parsed.compressed


def validate_server_id(server_id: str) -> str:
    """Validate opaque ``server_id`` rules from session-api.md / server-record.md."""
    if not isinstance(server_id, str) or not server_id or not server_id.strip():
        raise ServerValidationError("invalid_server_id", "server_id must be a non-empty string.", field="server_id")
    if "/" in server_id or server_id in (".", ".."):
        raise ServerValidationError(
            "invalid_server_id", "server_id must not contain '/' or equal '.' or '..'.", field="server_id"
        )
    if any(ord(ch) < 32 for ch in server_id):
        raise ServerValidationError(
            "invalid_server_id", "server_id must not contain control characters.", field="server_id"
        )
    return server_id


def validate_tags(tags: Sequence[str]) -> list[str]:
    """Validate server tags: non-empty list of unique non-empty strings containing ``host``."""
    if not isinstance(tags, Sequence) or isinstance(tags, (str, bytes)):
        raise ServerValidationError("invalid_tags", "tags must be a sequence of strings.", field="tags")
    result: list[str] = []
    seen: set[str] = set()
    for tag in tags:
        if not isinstance(tag, str) or not tag or tag != tag.strip() or any(ch.isspace() for ch in tag):
            raise ServerValidationError(
                "invalid_tags", "Every tag must be a non-empty string without whitespace.", field="tags"
            )
        if tag == "unsupported:":
            raise ServerValidationError(
                "invalid_tags", "unsupported:* tag must include a component label.", field="tags"
            )
        if tag in seen:
            raise ServerValidationError("duplicate_tags", "tags must not contain duplicates.", field="tags")
        seen.add(tag)
        result.append(tag)
    if "host" not in seen:
        raise ServerValidationError("missing_host_tag", "Tag 'host' is required.", field="tags")
    return result


def _validate_short_tag_map(
    tags: Sequence[str],
    tags_short_desc: Mapping[str, str],
) -> dict[str, str]:
    if not isinstance(tags_short_desc, Mapping):
        raise ServerValidationError(
            "invalid_tags_short_desc", "tags_short_desc must be a mapping.", field="tags_short_desc"
        )
    tag_set = set(tags)
    keys = set(tags_short_desc.keys())
    if keys != tag_set:
        raise ServerValidationError(
            "tag_map_mismatch",
            "tags_short_desc keys must exactly match tags.",
            field="tags_short_desc",
        )
    validated: dict[str, str] = {}
    for key in tags:
        val = tags_short_desc[key]
        if not isinstance(val, str) or not (1 <= _word_count(val) <= 30):
            raise ServerValidationError(
                "invalid_tag_short_desc_length",
                f"Short description for tag {key!r} must contain 1 to 30 words.",
                field="tags_short_desc",
            )
        validated[key] = val
    return validated


def _validate_full_tag_map(
    tags: Sequence[str],
    tags_full_desc: Mapping[str, str],
) -> dict[str, str]:
    if not isinstance(tags_full_desc, Mapping):
        raise ServerValidationError(
            "invalid_tags_full_desc", "tags_full_desc must be a mapping.", field="tags_full_desc"
        )
    tag_set = set(tags)
    keys = set(tags_full_desc.keys())
    if keys != tag_set:
        raise ServerValidationError(
            "tag_map_mismatch",
            "tags_full_desc keys must exactly match tags.",
            field="tags_full_desc",
        )
    validated: dict[str, str] = {}
    for key in tags:
        val = tags_full_desc[key]
        if not isinstance(val, str) or _word_count(val) < 1:
            raise ServerValidationError(
                "invalid_tag_full_desc",
                f"Full description for tag {key!r} must be non-empty.",
                field="tags_full_desc",
            )
        validated[key] = val
    return validated


def validate_server_fields(
    *,
    server_name: str,
    short_desc: str,
    full_desc: str,
    tags: Sequence[str],
    tags_short_desc: Mapping[str, str],
    tags_full_desc: Mapping[str, str],
    conn_ip: str | None = None,
    conn_user: str | None = None,
    ssh_key: str | None = None,
    inspected_on: date | None = None,
) -> dict[str, Any]:
    """Validate all U01 server description fields, tag maps, and optional conn/date fields."""
    if not isinstance(server_name, str) or not (1 <= _word_count(server_name) <= 4):
        raise ServerValidationError(
            "invalid_server_name", "server_name must contain 1 to 4 words.", field="server_name"
        )
    if not isinstance(short_desc, str) or not (1 <= _word_count(short_desc) <= 49):
        raise ServerValidationError(
            "invalid_short_desc", "short_desc must contain 1 to 49 words.", field="short_desc"
        )
    if not isinstance(full_desc, str) or _word_count(full_desc) < 1:
        raise ServerValidationError("invalid_full_desc", "full_desc must be non-empty.", field="full_desc")

    clean_tags = validate_tags(tags)
    clean_short_map = _validate_short_tag_map(clean_tags, tags_short_desc)
    clean_full_map = _validate_full_tag_map(clean_tags, tags_full_desc)

    result: dict[str, Any] = {
        "server_name": server_name,
        "short_desc": short_desc,
        "full_desc": full_desc,
        "tags": clean_tags,
        "tags_short_desc": clean_short_map,
        "tags_full_desc": clean_full_map,
    }

    if conn_ip is not None:
        result["conn_ip"] = normalize_ip(conn_ip)
    if conn_user is not None:
        if not isinstance(conn_user, str) or not conn_user.strip():
            raise ServerValidationError("invalid_conn_user", "conn_user must be non-empty.", field="conn-user")
        result["conn_user"] = conn_user
    if ssh_key is not None and (not isinstance(ssh_key, str) or not ssh_key.strip()):
        raise ServerValidationError("invalid_ssh_key", "SSH key must be non-empty.", field="conn-ssh-key")
    if inspected_on is not None:
        if type(inspected_on) is not date:
            raise ServerValidationError(
                "invalid_inspected_on", "inspected_on must be a calendar date.", field="inspected_on"
            )
        result["inspected_on"] = inspected_on

    return result


def _validate_stored_canonical_ip(raw_ip: Any) -> str:
    if not isinstance(raw_ip, str):
        raise ServerDataCorruptionError("Stored IP address is invalid.")
    try:
        canonical = normalize_ip(raw_ip)
    except ServerValidationError as exc:
        raise ServerDataCorruptionError("Stored IP address failed canonical validation.") from exc
    if canonical != raw_ip:
        raise ServerDataCorruptionError("Stored IP address is not in canonical form.")
    return canonical


# ---------------------------------------------------------------------------
# Pydantic Models & Value Objects
# ---------------------------------------------------------------------------


def sanitize_validation_errors(exc: ValidationError) -> list[dict[str, Any]]:
    """Strip raw input values and context from Pydantic ValidationError so secrets never leak."""
    sanitized: list[dict[str, Any]] = []
    for err in exc.errors(include_url=False, include_context=False, include_input=False):
        loc = [str(part) for part in err.get("loc", ())]
        field = loc[-1] if loc else ""
        msg = "Invalid SSH key field." if "ssh" in field.lower() else str(err.get("msg", "Invalid field."))
        sanitized.append({"loc": loc, "type": str(err.get("type", "value_error")), "msg": msg})
    return sanitized


class ServerFormInput(BaseModel):
    """Validated onboarding form input (`conn-ip`, `conn-user`, `conn-ssh-key`, `description`)."""

    model_config = ConfigDict(extra="forbid")

    ip: str = Field(alias="conn-ip")
    user: str = Field(alias="conn-user")
    ssh_key: SecretStr = Field(alias="conn-ssh-key")
    description: str

    @field_validator("ip")
    @classmethod
    def _validate_ip(cls, value: str) -> str:
        return normalize_ip(value)

    @field_validator("user")
    @classmethod
    def _validate_user(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("SSH user must be non-empty.")
        return value

    @field_validator("ssh_key")
    @classmethod
    def _validate_ssh_key(cls, value: SecretStr) -> SecretStr:
        if not value.get_secret_value().strip():
            raise ValueError("SSH key must be non-empty.")
        return value

    @field_validator("description")
    @classmethod
    def _validate_description(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Description must be non-empty.")
        return value


def validate_server_form(raw_payload: Mapping[str, Any]) -> ServerFormInput:
    """Safely validate onboarding form data without ever leaking ``conn-ssh-key`` into errors."""
    if not isinstance(raw_payload, Mapping):
        raise ServerValidationError("invalid_form", "Форма должна быть объектом JSON.")
    try:
        return ServerFormInput.model_validate(raw_payload)
    except ValidationError as exc:
        errors = sanitize_validation_errors(exc)
        first = errors[0] if errors else {"loc": [], "type": "value_error", "msg": "Проверьте поля формы."}
        field_name = ".".join(first["loc"]) if first["loc"] else None
        if field_name == "conn-ip":
            raw_ip_val = raw_payload.get("conn-ip")
            if isinstance(raw_ip_val, str) and "%" in raw_ip_val:
                code = "invalid_ip_zone_id"
                msg = "IPv6-адрес не должен содержать идентификатор сетевого интерфейса."
            else:
                code = "invalid_ip"
                msg = "Проверьте IP-адрес."
        elif field_name == "conn-ssh-key":
            code = "invalid_ssh_key"
            msg = "Проверьте SSH-ключ."
        else:
            code = "invalid_form"
            msg = "Проверьте поля формы."
        raise ServerValidationError(code, msg, field=field_name) from None


class CardDraft(BaseModel):
    """Confirmation card draft supporting both Group A hyphenated and U03 snake_case keys."""

    model_config = ConfigDict(extra="forbid")

    server_name: str
    short_desc: str
    tags: list[str]
    tags_short_desc: dict[str, str]

    @model_validator(mode="before")
    @classmethod
    def _normalize_aliases(cls, data: Any) -> Any:
        if isinstance(data, cls):
            return data.to_public_dict()
        if not isinstance(data, Mapping):
            raise TypeError("Card draft must be a mapping.")

        alias_pairs = (
            ("server_name", "server-name"),
            ("short_desc", "short-desc"),
            ("tags_short_desc", "tags-short-desc"),
        )
        normalized = dict(data)
        for snake_key, hyphen_key in alias_pairs:
            has_snake = snake_key in normalized
            has_hyphen = hyphen_key in normalized
            if has_snake and has_hyphen:
                raise ValueError(f"Provide either {snake_key!r} or {hyphen_key!r}, not both.")
            if has_hyphen:
                normalized[snake_key] = normalized.pop(hyphen_key)
        return normalized

    @field_validator("server_name")
    @classmethod
    def _validate_server_name(cls, value: str) -> str:
        if not (1 <= _word_count(value) <= 4):
            raise ValueError("server_name must contain 1 to 4 words.")
        return value

    @field_validator("short_desc")
    @classmethod
    def _validate_short_desc(cls, value: str) -> str:
        if not (1 <= _word_count(value) <= 49):
            raise ValueError("short_desc must contain 1 to 49 words.")
        return value

    @field_validator("tags")
    @classmethod
    def _validate_tags(cls, value: list[str]) -> list[str]:
        return validate_tags(value)

    @model_validator(mode="after")
    def _validate_tag_descriptions(self) -> CardDraft:
        self.tags_short_desc = _validate_short_tag_map(self.tags, self.tags_short_desc)
        return self

    def to_public_dict(self) -> dict[str, Any]:
        """Return U03 public API representation (snake_case)."""
        return {
            "server_name": self.server_name,
            "short_desc": self.short_desc,
            "tags": list(self.tags),
            "tags_short_desc": dict(self.tags_short_desc),
        }

    def to_graph_dict(self) -> dict[str, Any]:
        """Return Group A ``CardFields`` representation (hyphenated keys per roles-context.md)."""
        return {
            "server-name": self.server_name,
            "short-desc": self.short_desc,
            "tags": list(self.tags),
            "tags-short-desc": dict(self.tags_short_desc),
        }


def validate_card_draft(draft: CardDraft | Mapping[str, Any]) -> CardDraft:
    """Validate a confirmation card draft from either Group A (hyphenated) or U03 (snake_case)."""
    if isinstance(draft, CardDraft):
        return draft
    if not isinstance(draft, Mapping):
        raise ServerValidationError("invalid_card_draft", "Card draft must be a mapping.")
    try:
        return CardDraft.model_validate(draft)
    except ValidationError as exc:
        errors = sanitize_validation_errors(exc)
        if errors:
            first = errors[0]
            loc = first.get("loc", [])
            field_name = ".".join(str(part) for part in loc) if loc else None
            msg = str(first.get("msg", "Invalid confirmation card draft."))
        else:
            field_name = None
            msg = "Invalid confirmation card draft."
        raise ServerValidationError("invalid_card_draft", msg, field=field_name) from None


def build_confirmation_card(draft: CardDraft | Mapping[str, Any]) -> dict[str, Any]:
    """Validate card draft bounds/tags and return the U03 public confirmation card fields."""
    return validate_card_draft(draft).to_public_dict()


def build_inspector_projection(form: ServerFormInput) -> dict[str, str]:
    """Build the Inspector role projection from a validated onboarding form (excludes SSH key)."""
    canonical_ip = normalize_ip(form.ip)
    return {
        "conn-ip": canonical_ip,
        "conn-user": form.user,
        "description": form.description,
    }


@dataclass(frozen=True)
class TransportCredentials:
    """SSH transport credentials with strict key redaction in string representations."""

    ip: str
    user: str
    _ssh_key: SecretStr
    server_id: str | None = None
    operation_id: str | None = None

    def __post_init__(self) -> None:
        if is_replay_sentinel_credentials(self._ssh_key):
            raise TypeError("ReplaySentinelCredentials cannot be wrapped in TransportCredentials.")

    def get_ssh_key(self) -> str:
        """Return the raw SSH private key exclusively for the SSH transport layer."""
        return self._ssh_key.get_secret_value()

    def __repr__(self) -> str:
        return (
            f"TransportCredentials(ip={self.ip!r}, user={self.user!r}, "
            f"server_id={self.server_id!r}, operation_id={self.operation_id!r}, "
            f"ssh_key='***REDACTED***')"
        )

    __str__ = __repr__


def form_to_transport_credentials(
    form: ServerFormInput,
    *,
    operation_id: str | None = None,
) -> TransportCredentials:
    """Extract SSH transport credentials directly from a validated onboarding form."""
    return TransportCredentials(
        ip=normalize_ip(form.ip),
        user=form.user,
        _ssh_key=form.ssh_key,
        server_id=None,
        operation_id=operation_id,
    )


@dataclass(frozen=True)
class InstallIntent:
    """Public/non-secret view of a persisted install intent (never contains ssh_key)."""

    operation_id: str
    session_id: str
    server_id: str
    card_revision: int
    manifest_version: str
    ip: str
    user: str
    server_name: str
    short_desc: str
    full_desc: str
    tags: tuple[str, ...]
    tags_short_desc: dict[str, str]
    tags_full_desc: dict[str, str]
    inspected_on: date
    install_spec: dict[str, Any] | None
    status: str
    created_at: str
    updated_at: str


@dataclass(frozen=True)
class CommittedServerReceipt:
    """Receipt returned after an atomic ready-gated server commit."""

    server_id: str
    operation_id: str
    manifest_version: str
    ip: str
    server_name: str
    created_at: str


@dataclass(frozen=True)
class CommitReconciliationResult:
    """Result of independent-connection reconciliation after uncertain commit outcome."""

    status: ReconciliationStatus
    server_id: str
    operation_id: str
    manifest_version: str | None
    can_compensate: bool
    needs_reconciliation: bool
    observed_server_id: str | None = None
    observed_operation_id: str | None = None


@dataclass(frozen=True)
class DeletedServerSnapshot:
    """Metadata returned upon deleting a server record by exact server_id."""

    server_id: str
    operation_id: str
    manifest_version: str
    server_name: str
    ip: str
    tags: tuple[str, ...]


@dataclass(frozen=True)
class ServerLifecycleMeta:
    """Non-secret lifecycle metadata for uninstall/reconciliation flows."""

    server_id: str
    operation_id: str
    manifest_version: str
    server_name: str
    ip: str
    tags: tuple[str, ...]
    inspected_on: date


@dataclass(frozen=True)
class ResolvedServerRef:
    """Internal runtime server target resolved for orchestrator delegation."""

    server_id: str
    server_name: str
    ip: str
    tags: tuple[str, ...]


@dataclass(frozen=True)
class LocalAgentProjection:
    """Local agent server projection separating prompt payload from runtime handle-filtering tags."""

    server_id: str
    full_desc: str
    tags: tuple[str, ...]
    tags_full_desc: dict[str, str]

    def prompt_payload(self) -> dict[str, Any]:
        """Return exact U01/A02 prompt fields for the local agent."""
        return {
            "full-desc": self.full_desc,
            "tags-full-desc": dict(self.tags_full_desc),
        }


# ---------------------------------------------------------------------------
# SQLAlchemy 2.x ORM Tables
# ---------------------------------------------------------------------------


class AllocatedServerIdRow(Base):
    """Permanent append-only ledger of every allocated server_id (deleted IDs are never reused)."""

    __tablename__ = "allocated_server_ids"

    server_id: Mapped[str] = mapped_column(String, primary_key=True)
    allocated_at: Mapped[str] = mapped_column(String(32), nullable=False)
    retired_at: Mapped[str | None] = mapped_column(String(32), nullable=True)


class InstallIntentRow(Base):
    """Persisted install intent created before host changes; invisible to server read queries."""

    __tablename__ = "install_intents"

    operation_id: Mapped[str] = mapped_column(String, primary_key=True)
    session_id: Mapped[str] = mapped_column(String, nullable=False, index=True)
    server_id: Mapped[str] = mapped_column(
        String,
        ForeignKey("allocated_server_ids.server_id"),
        unique=True,
        nullable=False,
    )
    card_revision: Mapped[int] = mapped_column(Integer, nullable=False)
    manifest_version: Mapped[str] = mapped_column(String, nullable=False)
    conn_ip: Mapped[str] = mapped_column(String, nullable=False)
    conn_user: Mapped[str] = mapped_column(String, nullable=False)
    ssh_key: Mapped[str] = mapped_column(Text, nullable=False, deferred=True, deferred_raiseload=True)
    server_name: Mapped[str] = mapped_column(String, nullable=False)
    short_desc: Mapped[str] = mapped_column(Text, nullable=False)
    full_desc: Mapped[str] = mapped_column(Text, nullable=False)
    tags: Mapped[list[str]] = mapped_column(JSON, nullable=False)
    tags_short_desc: Mapped[dict[str, str]] = mapped_column(JSON, nullable=False)
    tags_full_desc: Mapped[dict[str, str]] = mapped_column(JSON, nullable=False)
    inspected_on: Mapped[date] = mapped_column(Date, nullable=False)
    install_spec: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="pending")
    created_at: Mapped[str] = mapped_column(String(32), nullable=False)
    updated_at: Mapped[str] = mapped_column(String(32), nullable=False)


class ServerRow(Base):
    """Committed current server record (one row per canonical IP regardless of SSH account)."""

    __tablename__ = "servers"

    server_id: Mapped[str] = mapped_column(
        String,
        ForeignKey("allocated_server_ids.server_id"),
        primary_key=True,
    )
    operation_id: Mapped[str] = mapped_column(String, unique=True, nullable=False)
    manifest_version: Mapped[str] = mapped_column(String, nullable=False)
    session_id: Mapped[str | None] = mapped_column(String, nullable=True)
    server_name: Mapped[str] = mapped_column(String, nullable=False)
    conn_ip: Mapped[str] = mapped_column(String, unique=True, nullable=False)
    conn_user: Mapped[str] = mapped_column(String, nullable=False)
    ssh_key: Mapped[str] = mapped_column(Text, nullable=False, deferred=True, deferred_raiseload=True)
    short_desc: Mapped[str] = mapped_column(Text, nullable=False)
    full_desc: Mapped[str] = mapped_column(Text, nullable=False)
    tags: Mapped[list[str]] = mapped_column(JSON, nullable=False)
    tags_short_desc: Mapped[dict[str, str]] = mapped_column(JSON, nullable=False)
    tags_full_desc: Mapped[dict[str, str]] = mapped_column(JSON, nullable=False)
    inspected_on: Mapped[date] = mapped_column(Date, nullable=False)
    created_at: Mapped[str] = mapped_column(String(32), nullable=False)


# ---------------------------------------------------------------------------
# Repository Implementation
# ---------------------------------------------------------------------------


def _validate_curator_artifact(artifact: Mapping[str, Any]) -> dict[str, Any]:
    if not isinstance(artifact, Mapping):
        raise ServerValidationError("invalid_artifact", "Curator artifact must be a mapping.")
    allowed_keys = {"full-desc", "tags", "tags-full-desc"}
    extra_keys = set(artifact.keys()) - allowed_keys
    missing_keys = allowed_keys - set(artifact.keys())
    if extra_keys or missing_keys:
        raise ServerValidationError(
            "invalid_artifact",
            "Curator artifact must contain exactly 'full-desc', 'tags', and 'tags-full-desc'.",
        )
    full_desc = artifact["full-desc"]
    if not isinstance(full_desc, str) or _word_count(full_desc) < 1:
        raise ServerValidationError("invalid_full_desc", "full-desc must be non-empty.", field="full-desc")
    clean_tags = validate_tags(artifact["tags"])
    clean_full_map = _validate_full_tag_map(clean_tags, artifact["tags-full-desc"])
    return {
        "full-desc": full_desc,
        "tags": clean_tags,
        "tags-full-desc": clean_full_map,
    }


def _row_to_install_intent(row: Any) -> InstallIntent:
    return InstallIntent(
        operation_id=row.operation_id,
        session_id=row.session_id,
        server_id=row.server_id,
        card_revision=row.card_revision,
        manifest_version=row.manifest_version,
        ip=row.conn_ip,
        user=row.conn_user,
        server_name=row.server_name,
        short_desc=row.short_desc,
        full_desc=row.full_desc,
        tags=tuple(row.tags),
        tags_short_desc=dict(row.tags_short_desc),
        tags_full_desc=dict(row.tags_full_desc),
        inspected_on=row.inspected_on,
        install_spec=dict(row.install_spec) if row.install_spec is not None else None,
        status=row.status,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def _resolve_inspection_timestamps(
    *,
    inspected_on: date | None,
    inspected_at: datetime | str | None,
) -> tuple[date, str]:
    """Normalize optional ``inspected_at`` to fixed-width UTC ISO and resolve ``inspected_on``."""
    if inspected_at is not None:
        if isinstance(inspected_at, datetime):
            dt_utc = (
                inspected_at.replace(tzinfo=UTC)
                if inspected_at.tzinfo is None or inspected_at.utcoffset() is None
                else inspected_at.astimezone(UTC)
            )
            ts_iso = normalize_utc_timestamp(dt_utc)
        elif isinstance(inspected_at, str):
            try:
                ts_iso = normalize_utc_timestamp(inspected_at)
            except ValueError as exc:
                raise ServerValidationError(
                    "invalid_inspected_at",
                    "inspected_at must be a valid ISO-8601 datetime with timezone.",
                    field="inspected_at",
                ) from exc
            dt_utc = datetime.fromisoformat(ts_iso)
        else:
            raise ServerValidationError(
                "invalid_inspected_at",
                "inspected_at must be a datetime, ISO-8601 string, or None.",
                field="inspected_at",
            )
        resolved_date = inspected_on if inspected_on is not None else dt_utc.date()
        return resolved_date, ts_iso

    if inspected_on is None:
        raise ServerValidationError(
            "invalid_inspected_on",
            "inspected_on must be a calendar date.",
            field="inspected_on",
        )
    return inspected_on, utc_now_iso()


def _normalize_optional_created_at(created_at: datetime | str | None) -> str:
    if created_at is None:
        return utc_now_iso()
    if isinstance(created_at, datetime):
        dt_utc = (
            created_at.replace(tzinfo=UTC)
            if created_at.tzinfo is None or created_at.utcoffset() is None
            else created_at.astimezone(UTC)
        )
        return normalize_utc_timestamp(dt_utc)
    if isinstance(created_at, str):
        try:
            return normalize_utc_timestamp(created_at)
        except ValueError as exc:
            raise ServerValidationError(
                "invalid_created_at",
                "created_at must be a valid ISO-8601 datetime with timezone.",
                field="created_at",
            ) from exc
    raise ServerValidationError(
        "invalid_created_at",
        "created_at must be a datetime, ISO-8601 string, or None.",
        field="created_at",
    )


class ServerRepository:
    """SQLAlchemy 2.x repository implementing U01 storage, transactions, and strict projections."""

    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    @property
    def engine(self) -> Engine:
        return self._engine

    # ------------------------------------------------------------------
    # Duplicate check & lifecycle writes
    # ------------------------------------------------------------------

    def count_servers(self) -> int:
        """Return the number of currently committed server records (never selects ``ssh_key``)."""
        try:
            with Session(self._engine, expire_on_commit=False) as session:
                total = session.execute(select(func.count(ServerRow.server_id))).scalar_one()
                return int(total)
        except (SQLAlchemyError, OSError) as exc:
            raise StorageUnavailableError() from exc

    def check_duplicate_ip(self, raw_ip: str) -> bool:
        """Return True if a committed current server already owns canonical ``raw_ip``."""
        canonical_ip = normalize_ip(raw_ip)
        try:
            with Session(self._engine, expire_on_commit=False) as session:
                found = session.execute(
                    select(ServerRow.server_id).where(ServerRow.conn_ip == canonical_ip)
                ).first()
                return found is not None
        except (SQLAlchemyError, OSError) as exc:
            raise StorageUnavailableError() from exc

    def create_install_intent_in_session(
        self,
        session: Session,
        *,
        operation_id: str,
        session_id: str,
        card_revision: int,
        manifest_version: str,
        conn_ip: str,
        conn_user: str,
        ssh_key: str | SecretStr,
        server_name: str,
        short_desc: str,
        full_desc: str,
        tags: Sequence[str],
        tags_short_desc: Mapping[str, str],
        tags_full_desc: Mapping[str, str],
        inspected_on: date | None = None,
        inspected_at: datetime | str | None = None,
        server_id: str | None = None,
        install_spec: Mapping[str, Any] | None = None,
    ) -> InstallIntent:
        """Stage a reserved ``server_id`` and install intent inside an existing SQLAlchemy transaction."""
        if not isinstance(operation_id, str) or not operation_id.strip():
            raise ServerValidationError("invalid_operation_id", "operation_id must be non-empty.")
        if not isinstance(session_id, str) or not session_id.strip():
            raise ServerValidationError("invalid_session_id", "session_id must be non-empty.")
        if not isinstance(card_revision, int) or isinstance(card_revision, bool) or card_revision < 1:
            raise ServerValidationError("invalid_card_revision", "card_revision must be an integer >= 1.")
        if not isinstance(manifest_version, str) or not manifest_version.strip():
            raise ServerValidationError("invalid_manifest_version", "manifest_version must be non-empty.")

        resolved_inspected_on, now = _resolve_inspection_timestamps(
            inspected_on=inspected_on,
            inspected_at=inspected_at,
        )
        if is_replay_sentinel_credentials(ssh_key):
            raise TypeError("ReplaySentinelCredentials cannot be persisted in ServerRepository.")
        raw_key = ssh_key.get_secret_value() if isinstance(ssh_key, SecretStr) else ssh_key
        validated = validate_server_fields(
            server_name=server_name,
            short_desc=short_desc,
            full_desc=full_desc,
            tags=tags,
            tags_short_desc=tags_short_desc,
            tags_full_desc=tags_full_desc,
            conn_ip=conn_ip,
            conn_user=conn_user,
            ssh_key=raw_key,
            inspected_on=resolved_inspected_on,
        )
        canonical_ip: str = validated["conn_ip"]
        spec_dict = dict(install_spec) if install_spec is not None else None
        chosen_server_id = validate_server_id(server_id) if server_id is not None else f"srv-{uuid4().hex}"

        existing = session.execute(
            select(
                InstallIntentRow.operation_id,
                InstallIntentRow.session_id,
                InstallIntentRow.server_id,
                InstallIntentRow.card_revision,
                InstallIntentRow.manifest_version,
                InstallIntentRow.conn_ip,
                InstallIntentRow.conn_user,
                InstallIntentRow.server_name,
                InstallIntentRow.short_desc,
                InstallIntentRow.full_desc,
                InstallIntentRow.tags,
                InstallIntentRow.tags_short_desc,
                InstallIntentRow.tags_full_desc,
                InstallIntentRow.inspected_on,
                InstallIntentRow.install_spec,
                InstallIntentRow.status,
                InstallIntentRow.created_at,
                InstallIntentRow.updated_at,
            ).where(InstallIntentRow.operation_id == operation_id)
        ).first()
        if existing is not None:
            same_target = (
                existing.session_id == session_id
                and (server_id is None or existing.server_id == chosen_server_id)
                and existing.card_revision == card_revision
                and existing.manifest_version == manifest_version
                and existing.conn_ip == canonical_ip
                and existing.conn_user == validated["conn_user"]
                and existing.server_name == validated["server_name"]
                and existing.short_desc == validated["short_desc"]
                and existing.full_desc == validated["full_desc"]
                and list(existing.tags) == validated["tags"]
                and dict(existing.tags_short_desc) == validated["tags_short_desc"]
                and dict(existing.tags_full_desc) == validated["tags_full_desc"]
                and existing.inspected_on == validated["inspected_on"]
                and existing.install_spec == spec_dict
            )
            if not same_target:
                raise IntentMismatchError(
                    f"Install intent {operation_id!r} already exists with different attributes."
                )
            return _row_to_install_intent(existing)

        # Reject duplicate canonical IP among current committed servers.
        dup_ip = session.execute(
            select(ServerRow.server_id).where(ServerRow.conn_ip == canonical_ip)
        ).first()
        if dup_ip is not None:
            raise DuplicateServerIPError(canonical_ip)

        # Enforce permanent server_id non-reuse via allocated_server_ids ledger.
        existing_id = session.execute(
            select(AllocatedServerIdRow.server_id).where(
                AllocatedServerIdRow.server_id == chosen_server_id
            )
        ).first()
        if existing_id is not None:
            raise RetiredServerIdError(chosen_server_id)

        session.add(
            AllocatedServerIdRow(
                server_id=chosen_server_id,
                allocated_at=now,
                retired_at=None,
            )
        )
        session.add(
            InstallIntentRow(
                operation_id=operation_id,
                session_id=session_id,
                server_id=chosen_server_id,
                card_revision=card_revision,
                manifest_version=manifest_version,
                conn_ip=canonical_ip,
                conn_user=validated["conn_user"],
                ssh_key=raw_key,
                server_name=validated["server_name"],
                short_desc=validated["short_desc"],
                full_desc=validated["full_desc"],
                tags=validated["tags"],
                tags_short_desc=validated["tags_short_desc"],
                tags_full_desc=validated["tags_full_desc"],
                inspected_on=validated["inspected_on"],
                install_spec=spec_dict,
                status="pending",
                created_at=now,
                updated_at=now,
            )
        )
        session.flush()
        return InstallIntent(
            operation_id=operation_id,
            session_id=session_id,
            server_id=chosen_server_id,
            card_revision=card_revision,
            manifest_version=manifest_version,
            ip=canonical_ip,
            user=validated["conn_user"],
            server_name=validated["server_name"],
            short_desc=validated["short_desc"],
            full_desc=validated["full_desc"],
            tags=tuple(validated["tags"]),
            tags_short_desc=dict(validated["tags_short_desc"]),
            tags_full_desc=dict(validated["tags_full_desc"]),
            inspected_on=validated["inspected_on"],
            install_spec=dict(spec_dict) if spec_dict is not None else None,
            status="pending",
            created_at=now,
            updated_at=now,
        )

    def create_install_intent(
        self,
        *,
        operation_id: str,
        session_id: str,
        card_revision: int,
        manifest_version: str,
        conn_ip: str,
        conn_user: str,
        ssh_key: str | SecretStr,
        server_name: str,
        short_desc: str,
        full_desc: str,
        tags: Sequence[str],
        tags_short_desc: Mapping[str, str],
        tags_full_desc: Mapping[str, str],
        inspected_on: date | None = None,
        inspected_at: datetime | str | None = None,
        server_id: str | None = None,
        install_spec: Mapping[str, Any] | None = None,
    ) -> InstallIntent:
        """Reserve a future ``server_id`` and persist an install intent invisible to server reads."""
        try:
            with immediate_transaction(self._engine) as session:
                return self.create_install_intent_in_session(
                    session,
                    operation_id=operation_id,
                    session_id=session_id,
                    card_revision=card_revision,
                    manifest_version=manifest_version,
                    conn_ip=conn_ip,
                    conn_user=conn_user,
                    ssh_key=ssh_key,
                    server_name=server_name,
                    short_desc=short_desc,
                    full_desc=full_desc,
                    tags=tags,
                    tags_short_desc=tags_short_desc,
                    tags_full_desc=tags_full_desc,
                    inspected_on=inspected_on,
                    inspected_at=inspected_at,
                    server_id=server_id,
                    install_spec=install_spec,
                )
        except (DuplicateServerIPError, RetiredServerIdError, IntentMismatchError, ServerValidationError):
            raise
        except IntegrityError as exc:
            raise StorageUnavailableError("Integrity violation while saving install intent.") from exc
        except (SQLAlchemyError, OSError) as exc:
            raise StorageUnavailableError() from exc

    def get_install_intent(self, operation_id: str) -> InstallIntent:
        """Read non-secret metadata of a persisted install intent (never selects ``ssh_key``)."""
        try:
            with Session(self._engine, expire_on_commit=False) as session:
                row = session.execute(
                    select(
                        InstallIntentRow.operation_id,
                        InstallIntentRow.session_id,
                        InstallIntentRow.server_id,
                        InstallIntentRow.card_revision,
                        InstallIntentRow.manifest_version,
                        InstallIntentRow.conn_ip,
                        InstallIntentRow.conn_user,
                        InstallIntentRow.server_name,
                        InstallIntentRow.short_desc,
                        InstallIntentRow.full_desc,
                        InstallIntentRow.tags,
                        InstallIntentRow.tags_short_desc,
                        InstallIntentRow.tags_full_desc,
                        InstallIntentRow.inspected_on,
                        InstallIntentRow.install_spec,
                        InstallIntentRow.status,
                        InstallIntentRow.created_at,
                        InstallIntentRow.updated_at,
                    ).where(InstallIntentRow.operation_id == operation_id)
                ).first()
                if row is None:
                    raise IntentNotFoundError(operation_id)
                return _row_to_install_intent(row)
        except IntentNotFoundError:
            raise
        except (SQLAlchemyError, OSError) as exc:
            raise StorageUnavailableError() from exc

    def update_install_intent_status(self, operation_id: str, status: str) -> None:
        """Update install intent status (e.g. ``failed_clean``, ``failed_residual``, ``unknown``)."""
        if status not in VALID_INTENT_STATUSES:
            raise ServerValidationError("invalid_intent_status", f"Unsupported intent status {status!r}.")
        try:
            with immediate_transaction(self._engine) as session:
                intent = session.execute(
                    select(InstallIntentRow).where(InstallIntentRow.operation_id == operation_id)
                ).scalar_one_or_none()
                if intent is None:
                    raise IntentNotFoundError(operation_id)
                intent.status = status
                intent.updated_at = utc_now_iso()
        except (IntentNotFoundError, ServerValidationError):
            raise
        except (SQLAlchemyError, OSError) as exc:
            raise StorageUnavailableError() from exc

    def commit_server_from_intent_in_session(
        self,
        session: Session,
        operation_id: str,
        server_id: str,
        *,
        ready_verified: bool = True,
        created_at: datetime | str | None = None,
    ) -> CommittedServerReceipt:
        """Stage a ready-gated server commit inside an existing transaction without committing it.

        Callers can inspect isolation or roll back before commit; normal callers should
        use ``commit_server_from_intent``.
        """
        if not ready_verified:
            raise IntentMismatchError("Server record cannot be committed before installer reports 'ready'.")

        intent_row = session.execute(
            select(
                InstallIntentRow.operation_id,
                InstallIntentRow.session_id,
                InstallIntentRow.server_id,
                InstallIntentRow.manifest_version,
                InstallIntentRow.conn_ip,
                InstallIntentRow.conn_user,
                InstallIntentRow.ssh_key,
                InstallIntentRow.server_name,
                InstallIntentRow.short_desc,
                InstallIntentRow.full_desc,
                InstallIntentRow.tags,
                InstallIntentRow.tags_short_desc,
                InstallIntentRow.tags_full_desc,
                InstallIntentRow.inspected_on,
                InstallIntentRow.status,
            ).where(InstallIntentRow.operation_id == operation_id)
        ).first()
        if intent_row is None:
            raise IntentNotFoundError(operation_id)
        if intent_row.server_id != server_id:
            raise IntentMismatchError(
                f"Intent {operation_id!r} targets server_id {intent_row.server_id!r}, not {server_id!r}."
            )

        # Idempotent check if already committed by this exact (server_id, operation_id).
        existing_server = session.execute(
            select(
                ServerRow.server_id,
                ServerRow.operation_id,
                ServerRow.manifest_version,
                ServerRow.conn_ip,
                ServerRow.server_name,
                ServerRow.created_at,
            ).where(ServerRow.server_id == server_id)
        ).first()
        if existing_server is not None:
            if existing_server.operation_id != operation_id:
                raise IntentMismatchError("server_id is already owned by a different operation.")
            return CommittedServerReceipt(
                server_id=existing_server.server_id,
                operation_id=existing_server.operation_id,
                manifest_version=existing_server.manifest_version,
                ip=existing_server.conn_ip,
                server_name=existing_server.server_name,
                created_at=existing_server.created_at,
            )

        if intent_row.status != "pending":
            raise IntentMismatchError(
                f"Install intent {operation_id!r} cannot be committed from status {intent_row.status!r}."
            )

        # Ensure server_id was never retired.
        alloc = session.execute(
            select(AllocatedServerIdRow.server_id, AllocatedServerIdRow.retired_at).where(
                AllocatedServerIdRow.server_id == server_id
            )
        ).first()
        if alloc is None or alloc.retired_at is not None:
            raise RetiredServerIdError(server_id)

        # Re-validate all 7 fields + inspected_on + canonical IP on commit.
        validated = validate_server_fields(
            server_name=intent_row.server_name,
            short_desc=intent_row.short_desc,
            full_desc=intent_row.full_desc,
            tags=intent_row.tags,
            tags_short_desc=intent_row.tags_short_desc,
            tags_full_desc=intent_row.tags_full_desc,
            conn_ip=intent_row.conn_ip,
            conn_user=intent_row.conn_user,
            ssh_key=intent_row.ssh_key,
            inspected_on=intent_row.inspected_on,
        )
        canonical_ip: str = validated["conn_ip"]

        # Check canonical IP uniqueness among current committed servers.
        dup_ip = session.execute(
            select(ServerRow.server_id).where(ServerRow.conn_ip == canonical_ip)
        ).first()
        if dup_ip is not None:
            raise DuplicateServerIPError(canonical_ip)

        now = _normalize_optional_created_at(created_at)
        session.add(
            ServerRow(
                server_id=server_id,
                operation_id=operation_id,
                manifest_version=intent_row.manifest_version,
                session_id=intent_row.session_id,
                server_name=validated["server_name"],
                conn_ip=canonical_ip,
                conn_user=validated["conn_user"],
                ssh_key=intent_row.ssh_key,
                short_desc=validated["short_desc"],
                full_desc=validated["full_desc"],
                tags=validated["tags"],
                tags_short_desc=validated["tags_short_desc"],
                tags_full_desc=validated["tags_full_desc"],
                inspected_on=validated["inspected_on"],
                created_at=now,
            )
        )
        intent_obj = session.get(InstallIntentRow, operation_id)
        if intent_obj is not None:
            intent_obj.status = "committed"
            intent_obj.updated_at = now
        session.flush()

        return CommittedServerReceipt(
            server_id=server_id,
            operation_id=operation_id,
            manifest_version=intent_row.manifest_version,
            ip=canonical_ip,
            server_name=validated["server_name"],
            created_at=now,
        )

    def commit_server_from_intent(
        self,
        operation_id: str,
        server_id: str,
        *,
        ready_verified: bool = True,
        created_at: datetime | str | None = None,
    ) -> CommittedServerReceipt:
        """Atomically commit a server row from its install intent after installer ``ready``."""
        try:
            with immediate_transaction(self._engine) as session:
                return self.commit_server_from_intent_in_session(
                    session,
                    operation_id,
                    server_id,
                    ready_verified=ready_verified,
                    created_at=created_at,
                )
        except (
            IntentNotFoundError,
            IntentMismatchError,
            DuplicateServerIPError,
            RetiredServerIdError,
            ServerValidationError,
        ):
            raise
        except IntegrityError as exc:
            raise DuplicateServerIPError("<duplicate>") from exc
        except (SQLAlchemyError, OSError) as exc:
            raise StorageUnavailableError() from exc

    def reconcile_commit(
        self,
        operation_id: str,
        server_id: str,
        *,
        conn_ip: str | None = None,
    ) -> CommitReconciliationResult:
        """Reconcile commit outcome through a brand-new independent SQLite connection.

        Never confuses a foreign operation at the same IP with own success, and never
        authorizes host cleanup when ownership is ambiguous or storage is unavailable.
        """
        candidate_ips: list[str] = []
        if conn_ip is not None:
            candidate_ips.append(normalize_ip(conn_ip))
        try:
            with open_independent_session(self._engine) as session:
                by_id = session.execute(
                    select(
                        ServerRow.server_id,
                        ServerRow.operation_id,
                        ServerRow.manifest_version,
                        ServerRow.conn_ip,
                    ).where(ServerRow.server_id == server_id)
                ).first()
                if by_id is not None:
                    if by_id.operation_id == operation_id:
                        return CommitReconciliationResult(
                            status="owned_committed",
                            server_id=by_id.server_id,
                            operation_id=by_id.operation_id,
                            manifest_version=by_id.manifest_version,
                            can_compensate=False,
                            needs_reconciliation=False,
                            observed_server_id=by_id.server_id,
                            observed_operation_id=by_id.operation_id,
                        )
                    return CommitReconciliationResult(
                        status="foreign_conflict",
                        server_id=server_id,
                        operation_id=operation_id,
                        manifest_version=by_id.manifest_version,
                        can_compensate=False,
                        needs_reconciliation=True,
                        observed_server_id=by_id.server_id,
                        observed_operation_id=by_id.operation_id,
                    )

                by_op = session.execute(
                    select(
                        ServerRow.server_id,
                        ServerRow.operation_id,
                        ServerRow.manifest_version,
                    ).where(ServerRow.operation_id == operation_id)
                ).first()
                if by_op is not None:
                    return CommitReconciliationResult(
                        status="foreign_conflict",
                        server_id=server_id,
                        operation_id=operation_id,
                        manifest_version=by_op.manifest_version,
                        can_compensate=False,
                        needs_reconciliation=True,
                        observed_server_id=by_op.server_id,
                        observed_operation_id=by_op.operation_id,
                    )

                # Check whether a foreign operation owns a server at the same canonical IP.
                intent_ip_row = session.execute(
                    select(InstallIntentRow.conn_ip).where(InstallIntentRow.operation_id == operation_id)
                ).first()
                if intent_ip_row is not None and intent_ip_row.conn_ip not in candidate_ips:
                    candidate_ips.insert(0, intent_ip_row.conn_ip)

                for check_ip in candidate_ips:
                    by_ip = session.execute(
                        select(
                            ServerRow.server_id,
                            ServerRow.operation_id,
                            ServerRow.manifest_version,
                        ).where(ServerRow.conn_ip == check_ip)
                    ).first()
                    if by_ip is not None:
                        return CommitReconciliationResult(
                            status="foreign_conflict",
                            server_id=server_id,
                            operation_id=operation_id,
                            manifest_version=by_ip.manifest_version,
                            can_compensate=False,
                            needs_reconciliation=True,
                            observed_server_id=by_ip.server_id,
                            observed_operation_id=by_ip.operation_id,
                        )

                return CommitReconciliationResult(
                    status="absent",
                    server_id=server_id,
                    operation_id=operation_id,
                    manifest_version=None,
                    can_compensate=True,
                    needs_reconciliation=False,
                )
        except (SQLAlchemyError, OSError):
            return CommitReconciliationResult(
                status="storage_unavailable",
                server_id=server_id,
                operation_id=operation_id,
                manifest_version=None,
                can_compensate=False,
                needs_reconciliation=True,
            )

    def delete_server(self, server_id: str) -> DeletedServerSnapshot:
        """Delete a current server by exact ``server_id`` and retire that ID permanently."""
        try:
            with immediate_transaction(self._engine) as session:
                row = session.execute(
                    select(
                        ServerRow.server_id,
                        ServerRow.operation_id,
                        ServerRow.manifest_version,
                        ServerRow.server_name,
                        ServerRow.conn_ip,
                        ServerRow.tags,
                    ).where(ServerRow.server_id == server_id)
                ).first()
                if row is None:
                    raise ServerNotFoundError(server_id)

                snapshot = DeletedServerSnapshot(
                    server_id=row.server_id,
                    operation_id=row.operation_id,
                    manifest_version=row.manifest_version,
                    server_name=row.server_name,
                    ip=row.conn_ip,
                    tags=tuple(row.tags),
                )
                session.execute(delete(ServerRow).where(ServerRow.server_id == server_id))
                alloc = session.get(AllocatedServerIdRow, server_id)
                if alloc is not None:
                    alloc.retired_at = utc_now_iso()
                return snapshot
        except ServerNotFoundError:
            raise
        except (SQLAlchemyError, OSError) as exc:
            raise StorageUnavailableError() from exc

    def is_server_id_retired(self, server_id: str) -> bool:
        """Return True iff ``server_id`` was allocated and permanently retired by deletion."""
        try:
            with Session(self._engine, expire_on_commit=False) as session:
                row = session.execute(
                    select(AllocatedServerIdRow.retired_at).where(
                        AllocatedServerIdRow.server_id == server_id
                    )
                ).first()
                return row is not None and row.retired_at is not None
        except (SQLAlchemyError, OSError) as exc:
            raise StorageUnavailableError() from exc

    def get_server_lifecycle_meta(self, server_id: str) -> ServerLifecycleMeta:
        """Read non-secret installation/lifecycle metadata by exact ``server_id``."""
        try:
            with Session(self._engine, expire_on_commit=False) as session:
                row = session.execute(
                    select(
                        ServerRow.server_id,
                        ServerRow.operation_id,
                        ServerRow.manifest_version,
                        ServerRow.server_name,
                        ServerRow.conn_ip,
                        ServerRow.tags,
                        ServerRow.inspected_on,
                    ).where(ServerRow.server_id == server_id)
                ).first()
                if row is None:
                    raise ServerNotFoundError(server_id)
                return ServerLifecycleMeta(
                    server_id=row.server_id,
                    operation_id=row.operation_id,
                    manifest_version=row.manifest_version,
                    server_name=row.server_name,
                    ip=_validate_stored_canonical_ip(row.conn_ip),
                    tags=tuple(validate_tags(row.tags)),
                    inspected_on=row.inspected_on,
                )
        except ServerNotFoundError:
            raise
        except (ServerValidationError, ValueError, TypeError) as exc:
            raise ServerDataCorruptionError() from exc
        except (SQLAlchemyError, OSError) as exc:
            raise StorageUnavailableError() from exc

    # ------------------------------------------------------------------
    # Strict Column-Level Role & API Projections (ssh_key excluded!)
    # ------------------------------------------------------------------

    def list_orchestrator_projections(self) -> list[dict[str, Any]]:
        """Select only orchestrator-allowed columns across current committed servers."""
        try:
            with Session(self._engine, expire_on_commit=False) as session:
                rows = session.execute(
                    select(
                        ServerRow.server_name,
                        ServerRow.conn_ip,
                        ServerRow.conn_user,
                        ServerRow.tags,
                        ServerRow.short_desc,
                        ServerRow.tags_short_desc,
                    ).order_by(ServerRow.created_at, ServerRow.server_id)
                ).all()
        except (ValueError, TypeError) as exc:
            raise ServerDataCorruptionError() from exc
        except (SQLAlchemyError, OSError) as exc:
            raise StorageUnavailableError() from exc

        result: list[dict[str, Any]] = []
        for row in rows:
            try:
                canonical_ip = _validate_stored_canonical_ip(row.conn_ip)
                if not isinstance(row.server_name, str) or not (1 <= _word_count(row.server_name) <= 4):
                    raise ServerDataCorruptionError()
                if not isinstance(row.conn_user, str) or not row.conn_user.strip():
                    raise ServerDataCorruptionError()
                if not isinstance(row.short_desc, str) or not (1 <= _word_count(row.short_desc) <= 49):
                    raise ServerDataCorruptionError()
                clean_tags = validate_tags(row.tags)
                clean_short_map = _validate_short_tag_map(clean_tags, row.tags_short_desc)
            except (ServerValidationError, TypeError, ValueError) as exc:
                raise ServerDataCorruptionError() from exc
            result.append(
                {
                    "server-name": row.server_name,
                    "ip": canonical_ip,
                    "user": row.conn_user,
                    "tags": clean_tags,
                    "short-desc": row.short_desc,
                    "tags-short-desc": clean_short_map,
                }
            )
        return result

    def resolve_server_for_delegate(
        self,
        server_name: str,
        canonical_ip: str | None = None,
    ) -> ResolvedServerRef:
        """Resolve an orchestrator delegation target to internal ``server_id``, ``ip``, ``tags``."""
        norm_ip = normalize_ip(canonical_ip) if canonical_ip is not None else None
        try:
            with Session(self._engine, expire_on_commit=False) as session:
                stmt = select(
                    ServerRow.server_id,
                    ServerRow.server_name,
                    ServerRow.conn_ip,
                    ServerRow.tags,
                ).where(ServerRow.server_name == server_name)
                if norm_ip is not None:
                    stmt = stmt.where(ServerRow.conn_ip == norm_ip)
                rows = session.execute(stmt).all()
        except (ValueError, TypeError) as exc:
            raise ServerDataCorruptionError() from exc
        except (SQLAlchemyError, OSError) as exc:
            raise StorageUnavailableError() from exc

        if not rows:
            raise ServerNotFoundError(f"{server_name}:{norm_ip}" if norm_ip else server_name)
        if len(rows) > 1:
            raise AmbiguousServerNameError(server_name, len(rows))

        row = rows[0]
        try:
            return ResolvedServerRef(
                server_id=validate_server_id(row.server_id),
                server_name=row.server_name,
                ip=_validate_stored_canonical_ip(row.conn_ip),
                tags=tuple(validate_tags(row.tags)),
            )
        except (ServerValidationError, TypeError, ValueError) as exc:
            raise ServerDataCorruptionError() from exc

    def resolve_server_by_id(self, server_id: str) -> ResolvedServerRef:
        """Resolve a current server by exact ``server_id`` (no fallback to name/IP)."""
        try:
            with Session(self._engine, expire_on_commit=False) as session:
                row = session.execute(
                    select(
                        ServerRow.server_id,
                        ServerRow.server_name,
                        ServerRow.conn_ip,
                        ServerRow.tags,
                    ).where(ServerRow.server_id == server_id)
                ).first()
        except (ValueError, TypeError) as exc:
            raise ServerDataCorruptionError() from exc
        except (SQLAlchemyError, OSError) as exc:
            raise StorageUnavailableError() from exc

        if row is None:
            raise ServerNotFoundError(server_id)
        try:
            return ResolvedServerRef(
                server_id=validate_server_id(row.server_id),
                server_name=row.server_name,
                ip=_validate_stored_canonical_ip(row.conn_ip),
                tags=tuple(validate_tags(row.tags)),
            )
        except (ServerValidationError, TypeError, ValueError) as exc:
            raise ServerDataCorruptionError() from exc

    def get_local_agent_projection(self, server_id: str) -> LocalAgentProjection:
        """Select only local-agent columns (``full_desc``, ``tags``, ``tags_full_desc``) by exact ID."""
        try:
            with Session(self._engine, expire_on_commit=False) as session:
                row = session.execute(
                    select(
                        ServerRow.server_id,
                        ServerRow.full_desc,
                        ServerRow.tags,
                        ServerRow.tags_full_desc,
                    ).where(ServerRow.server_id == server_id)
                ).first()
        except (ValueError, TypeError) as exc:
            raise ServerDataCorruptionError() from exc
        except (SQLAlchemyError, OSError) as exc:
            raise StorageUnavailableError() from exc

        if row is None:
            raise ServerNotFoundError(server_id)
        try:
            if not isinstance(row.full_desc, str) or _word_count(row.full_desc) < 1:
                raise ServerDataCorruptionError()
            clean_tags = validate_tags(row.tags)
            clean_full_map = _validate_full_tag_map(clean_tags, row.tags_full_desc)
        except (ServerValidationError, TypeError, ValueError) as exc:
            raise ServerDataCorruptionError() from exc

        return LocalAgentProjection(
            server_id=row.server_id,
            full_desc=row.full_desc,
            tags=tuple(clean_tags),
            tags_full_desc=clean_full_map,
        )

    def build_inspector_projection(self, form: ServerFormInput) -> dict[str, str]:
        """Return Inspector projection from current onboarding form."""
        return build_inspector_projection(form)

    def build_curator_projection(self, artifact: Mapping[str, Any]) -> dict[str, Any]:
        """Build Curator input selecting only ``(server_name, tags, short_desc)`` from neighbors."""
        clean_artifact = _validate_curator_artifact(artifact)
        try:
            with Session(self._engine, expire_on_commit=False) as session:
                rows = session.execute(
                    select(
                        ServerRow.server_name,
                        ServerRow.tags,
                        ServerRow.short_desc,
                    ).order_by(ServerRow.created_at, ServerRow.server_id)
                ).all()
        except (ValueError, TypeError) as exc:
            raise ServerDataCorruptionError() from exc
        except (SQLAlchemyError, OSError) as exc:
            raise StorageUnavailableError() from exc

        others: list[dict[str, Any]] = []
        for row in rows:
            try:
                if not isinstance(row.server_name, str) or not (1 <= _word_count(row.server_name) <= 4):
                    raise ServerDataCorruptionError()
                if not isinstance(row.short_desc, str) or not (1 <= _word_count(row.short_desc) <= 49):
                    raise ServerDataCorruptionError()
                clean_tags = validate_tags(row.tags)
            except (ServerValidationError, TypeError, ValueError) as exc:
                raise ServerDataCorruptionError() from exc
            others.append(
                {
                    "server-name": row.server_name,
                    "tags": clean_tags,
                    "short-desc": row.short_desc,
                }
            )
        return {"artifact": clean_artifact, "others": others}

    def build_confirmation_card(self, draft: CardDraft | Mapping[str, Any]) -> dict[str, Any]:
        """Validate card draft and return public confirmation card fields."""
        return build_confirmation_card(draft)

    def list_servers_public(self) -> list[dict[str, str]]:
        """Public ``GET /servers`` projection selecting only ``(server_id, server_name, conn_ip)``."""
        try:
            with Session(self._engine, expire_on_commit=False) as session:
                rows = session.execute(
                    select(
                        ServerRow.server_id,
                        ServerRow.server_name,
                        ServerRow.conn_ip,
                    ).order_by(ServerRow.created_at, ServerRow.server_id)
                ).all()
        except (ValueError, TypeError) as exc:
            raise ServerDataCorruptionError() from exc
        except (SQLAlchemyError, OSError) as exc:
            raise StorageUnavailableError() from exc

        items: list[dict[str, str]] = []
        for row in rows:
            try:
                sid = validate_server_id(row.server_id)
                if not isinstance(row.server_name, str) or not (1 <= _word_count(row.server_name) <= 4):
                    raise ServerDataCorruptionError()
                canonical_ip = _validate_stored_canonical_ip(row.conn_ip)
            except (ServerValidationError, TypeError, ValueError) as exc:
                raise ServerDataCorruptionError() from exc
            items.append(
                {
                    "server_id": sid,
                    "server_name": row.server_name,
                    "ip": canonical_ip,
                }
            )
        return items

    def get_server_public(self, server_id: str) -> dict[str, Any]:
        """Public ``GET /servers/{server_id}`` projection strictly by exact ``server_id``.

        Never falls back to IP, server_name, install_intents, or chat archive.
        """
        try:
            with Session(self._engine, expire_on_commit=False) as session:
                row = session.execute(
                    select(
                        ServerRow.server_name,
                        ServerRow.conn_ip,
                        ServerRow.short_desc,
                        ServerRow.tags,
                        ServerRow.tags_short_desc,
                    ).where(ServerRow.server_id == server_id)
                ).first()
        except (ValueError, TypeError) as exc:
            raise ServerDataCorruptionError() from exc
        except (SQLAlchemyError, OSError) as exc:
            raise StorageUnavailableError() from exc

        if row is None:
            raise ServerNotFoundError(server_id)

        try:
            if not isinstance(row.server_name, str) or not (1 <= _word_count(row.server_name) <= 4):
                raise ServerDataCorruptionError()
            canonical_ip = _validate_stored_canonical_ip(row.conn_ip)
            if not isinstance(row.short_desc, str) or not (1 <= _word_count(row.short_desc) <= 49):
                raise ServerDataCorruptionError()
            clean_tags = validate_tags(row.tags)
            clean_short_map = _validate_short_tag_map(clean_tags, row.tags_short_desc)
        except (ServerValidationError, TypeError, ValueError) as exc:
            raise ServerDataCorruptionError() from exc

        return {
            "server_name": row.server_name,
            "ip": canonical_ip,
            "short_desc": row.short_desc,
            "tags": clean_tags,
            "tags_short_desc": clean_short_map,
        }

    # ------------------------------------------------------------------
    # Transport-Only Queries (the ONLY reads selecting ssh_key!)
    # ------------------------------------------------------------------

    def get_transport_credentials(self, server_id: str) -> TransportCredentials:
        """Fetch SSH credentials strictly for the SSH transport of the selected server."""
        try:
            with Session(self._engine, expire_on_commit=False) as session:
                row = session.execute(
                    select(
                        ServerRow.server_id,
                        ServerRow.operation_id,
                        ServerRow.conn_ip,
                        ServerRow.conn_user,
                        ServerRow.ssh_key,
                    ).where(ServerRow.server_id == server_id)
                ).first()
        except (SQLAlchemyError, OSError) as exc:
            raise StorageUnavailableError() from exc

        if row is None:
            raise ServerNotFoundError(server_id)
        try:
            canonical_ip = _validate_stored_canonical_ip(row.conn_ip)
            if not isinstance(row.conn_user, str) or not row.conn_user.strip():
                raise ServerDataCorruptionError()
            if not isinstance(row.ssh_key, str) or not row.ssh_key.strip():
                raise ServerDataCorruptionError()
        except (ServerValidationError, TypeError, ValueError) as exc:
            raise ServerDataCorruptionError() from exc

        return TransportCredentials(
            ip=canonical_ip,
            user=row.conn_user,
            _ssh_key=SecretStr(row.ssh_key),
            server_id=row.server_id,
            operation_id=row.operation_id,
        )

    def get_intent_transport_credentials(self, operation_id: str) -> TransportCredentials:
        """Fetch SSH credentials for an install/reconcile operation from ``install_intents``."""
        try:
            with Session(self._engine, expire_on_commit=False) as session:
                row = session.execute(
                    select(
                        InstallIntentRow.operation_id,
                        InstallIntentRow.server_id,
                        InstallIntentRow.conn_ip,
                        InstallIntentRow.conn_user,
                        InstallIntentRow.ssh_key,
                    ).where(InstallIntentRow.operation_id == operation_id)
                ).first()
        except (SQLAlchemyError, OSError) as exc:
            raise StorageUnavailableError() from exc

        if row is None:
            raise IntentNotFoundError(operation_id)
        try:
            canonical_ip = _validate_stored_canonical_ip(row.conn_ip)
            if not isinstance(row.conn_user, str) or not row.conn_user.strip():
                raise ServerDataCorruptionError()
            if not isinstance(row.ssh_key, str) or not row.ssh_key.strip():
                raise ServerDataCorruptionError()
        except (ServerValidationError, TypeError, ValueError) as exc:
            raise ServerDataCorruptionError() from exc

        return TransportCredentials(
            ip=canonical_ip,
            user=row.conn_user,
            _ssh_key=SecretStr(row.ssh_key),
            server_id=row.server_id,
            operation_id=row.operation_id,
        )
