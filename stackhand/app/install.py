"""U09: Atomic install intent, strict receipt validation, commit, independent reconciliation & compensation.

Designed as the clean backend boundary for Group A (A-06 / A12) and Group H (H-P6 / H13).
Enforces docs/canon/contracts/toolkit-lifecycle.md, server-record.md, graph-session.md,
and docs/canon/design/operations.md.
"""

from __future__ import annotations

import asyncio
import inspect
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any, Literal, Protocol, runtime_checkable

from stackhand.app.db import normalize_utc_timestamp
from stackhand.app.graph_adapter import InstallReceipt, ToolkitInstaller
from stackhand.app.journal import (
    INTERNAL_ERROR_USER_MESSAGE,
    JournalStorageError,
    JournalStore,
    redact_secrets,
    scrub_secret_text,
)
from stackhand.app.preflight import (
    DEFAULT_MIN_INSTALL_POLICIES,
    ReaderFactory,
    materialize_known_hosts,
)
from stackhand.app.servers import (
    CommittedServerReceipt,
    DuplicateServerIPError,
    InstallIntent,
    IntentMismatchError,
    ServerError,
    ServerRepository,
    StorageUnavailableError,
    TransportCredentials,
    validate_tags,
)
from stackhand.handles.catalog import normalize_tags
from stackhand.handles.profiles import ToolkitManifest
from stackhand.handles.ssh import (
    Connection,
    HostReader,
    InstallPolicy,
    ProfileInstallPolicies,
    TransportFailure,
)
from stackhand.observability.contracts import is_replay_sentinel_credentials

ReceiptOutcome = Literal["ready", "failed_clean", "failed_residual", "unknown"]
InstallCloseReason = Literal["added", "install_failed", "internal_error"]
CompensationOutcome = Literal["cleaned", "partial", "unknown"]

# Authoritative §11 toolkit lifecycle timeouts (RD-005), strictly decoupled from the 30 s read timeout.
DEFAULT_INSTALL_TIMEOUT_S: float = 120.0
DEFAULT_ROLLBACK_TIMEOUT_S: float = 60.0
DEFAULT_UNINSTALL_TIMEOUT_S: float = 60.0

_VALID_RECEIPT_OUTCOMES = frozenset({"ready", "failed_clean", "failed_residual", "unknown"})
_VALID_COMPENSATION_OUTCOMES = frozenset({"cleaned", "partial", "unknown"})


# ---------------------------------------------------------------------------
# Exceptions
# ---------------------------------------------------------------------------


class UnsettledCommitTransactionError(ServerError):
    """Raised when the original SQLite commit transaction outcome is still in-flight/unsettled.

    Signals ``InstallCommitCoordinator`` that auto-compensation MUST NOT run because the
    unsettled transaction could still commit the server row.
    """

    def __init__(self, detail: str = "Commit transaction is still unsettled/in-flight.") -> None:
        self.detail = detail
        super().__init__(detail)


# ---------------------------------------------------------------------------
# Strict Manifest & Receipt Evidence Value Objects
# ---------------------------------------------------------------------------


def _require_non_empty_str(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label} must be a non-empty string.")
    return value


def _optional_non_empty_str(value: Any, label: str) -> str | None:
    if value is None:
        return None
    return _require_non_empty_str(value, label)


@dataclass(frozen=True)
class RequiredSourceSpec:
    """Mandatory observation source required for a verified ``ready`` install receipt."""

    profile: str
    src: str
    kind: str
    v: str
    site: str | None = None
    target: str | None = None
    input: str | None = None

    def __post_init__(self) -> None:
        _require_non_empty_str(self.profile, "profile")
        if self.profile.startswith("unsupported:"):
            raise ValueError(f"Mandatory install source cannot reference unsupported tag {self.profile!r}.")
        _require_non_empty_str(self.src, "src")
        _require_non_empty_str(self.kind, "kind")
        _require_non_empty_str(self.v, "v")
        _optional_non_empty_str(self.site, "site")
        _optional_non_empty_str(self.target, "target")
        _optional_non_empty_str(self.input, "input")

    def describe(self) -> str:
        base = f"{self.profile}/{self.src}/{self.kind}/{self.v}"
        qualifiers: list[str] = []
        if self.site is not None:
            qualifiers.append(f"site={self.site}")
        if self.target is not None:
            qualifiers.append(f"target={self.target}")
        if self.input is not None:
            qualifiers.append(f"input={self.input}")
        if qualifiers:
            return f"{base}[{','.join(qualifiers)}]"
        return base

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "profile": self.profile,
            "src": self.src,
            "kind": self.kind,
            "v": self.v,
        }
        if self.site is not None:
            data["site"] = self.site
        if self.target is not None:
            data["target"] = self.target
        if self.input is not None:
            data["input"] = self.input
        return data

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> RequiredSourceSpec:
        if not isinstance(raw, Mapping):
            raise TypeError("RequiredSourceSpec entry must be a mapping.")
        return cls(
            profile=_require_non_empty_str(raw.get("profile"), "profile"),
            src=_require_non_empty_str(raw.get("src"), "src"),
            kind=_require_non_empty_str(raw.get("kind"), "kind"),
            v=_require_non_empty_str(raw.get("v"), "v"),
            site=_optional_non_empty_str(raw.get("site"), "site"),
            target=_optional_non_empty_str(raw.get("target"), "target"),
            input=_optional_non_empty_str(raw.get("input"), "input"),
        )


@dataclass(frozen=True)
class InstallManifestSpec:
    """Exact persisted manifest composition bound to an ``InstallIntent`` before host mutation.

    ``supported_tags`` MUST contain ``"host"`` and MUST NOT contain any ``unsupported:*`` tag.
    """

    manifest_version: str
    supported_tags: tuple[str, ...]
    required_sources: tuple[RequiredSourceSpec, ...]
    baseline_toolkit_manifest: ToolkitManifest | None = None

    def __post_init__(self) -> None:
        _require_non_empty_str(self.manifest_version, "manifest_version")
        if not isinstance(self.supported_tags, tuple) or not self.supported_tags:
            raise ValueError("supported_tags must be a non-empty tuple of supported tags.")
        seen_tags: set[str] = set()
        for tag in self.supported_tags:
            _require_non_empty_str(tag, "supported_tags entry")
            if tag.startswith("unsupported:"):
                raise ValueError(f"supported_tags must not include unsupported tag {tag!r}.")
            if tag in seen_tags:
                raise ValueError(f"Duplicate tag {tag!r} in supported_tags.")
            seen_tags.add(tag)
        if "host" not in seen_tags:
            raise ValueError("supported_tags must always include 'host'.")

        if not isinstance(self.required_sources, tuple) or not self.required_sources:
            raise ValueError("required_sources must contain at least one mandatory observation source.")

        full_keys: set[tuple[str, str, str, str, str | None, str | None, str | None]] = set()
        group_counts: dict[tuple[str, str, str, str, str | None, str | None], list[RequiredSourceSpec]] = {}
        for spec in self.required_sources:
            if not isinstance(spec, RequiredSourceSpec):
                raise TypeError("Every required_sources entry must be a RequiredSourceSpec.")
            if spec.profile not in seen_tags:
                raise ValueError(
                    f"RequiredSourceSpec profile {spec.profile!r} is not in supported_tags {self.supported_tags!r}."
                )
            full_key = (spec.profile, spec.src, spec.kind, spec.v, spec.site, spec.target, spec.input)
            if full_key in full_keys:
                raise ValueError(f"Duplicate RequiredSourceSpec entry: {spec.describe()}.")
            full_keys.add(full_key)

            group_key = (spec.profile, spec.src, spec.kind, spec.v, spec.site, spec.target)
            group_counts.setdefault(group_key, []).append(spec)

        # Per toolkit-lifecycle.md: multiple sources sharing profile/src/kind/v + site/target MUST specify input.
        for specs in group_counts.values():
            if len(specs) > 1 and any(s.input is None for s in specs):
                raise ValueError(
                    "Multiple mandatory sources sharing profile/src/kind/v and site/target "
                    "must each specify a distinct non-empty 'input'."
                )

    def to_install_spec_dict(self) -> dict[str, Any]:
        """Serialize into the JSON payload stored in ``InstallIntent.install_spec``."""
        data = {
            "manifest_version": self.manifest_version,
            "supported_tags": list(self.supported_tags),
            "required_sources": [spec.to_dict() for spec in self.required_sources],
        }
        if self.baseline_toolkit_manifest is not None:
            data["baseline_toolkit_manifest"] = self.baseline_toolkit_manifest.to_dict()
        return data

    @classmethod
    def from_install_spec_dict(
        cls,
        raw: Mapping[str, Any],
        *,
        fallback_manifest_version: str | None = None,
    ) -> InstallManifestSpec:
        if not isinstance(raw, Mapping):
            raise TypeError("install_spec must be a mapping.")
        version = raw.get("manifest_version", fallback_manifest_version)
        manifest_version = _require_non_empty_str(version, "manifest_version")
        raw_tags = raw.get("supported_tags")
        if not isinstance(raw_tags, Sequence) or isinstance(raw_tags, (str, bytes)):
            raise TypeError("install_spec.supported_tags must be a sequence of strings.")
        raw_sources = raw.get("required_sources")
        if not isinstance(raw_sources, Sequence) or isinstance(raw_sources, (str, bytes)):
            raise TypeError("install_spec.required_sources must be a sequence of source objects.")
        raw_manifest = raw.get("baseline_toolkit_manifest")
        if raw_manifest is not None and not isinstance(raw_manifest, Mapping):
            raise TypeError("install_spec.baseline_toolkit_manifest must be a mapping.")
        return cls(
            manifest_version=manifest_version,
            supported_tags=tuple(str(t) for t in raw_tags),
            required_sources=tuple(RequiredSourceSpec.from_dict(item) for item in raw_sources),
            baseline_toolkit_manifest=(
                ToolkitManifest.from_dict(raw_manifest) if raw_manifest is not None else None
            ),
        )


def build_default_manifest_spec(
    manifest_version: str,
    tags: Sequence[str],
    *,
    required_sources: Sequence[RequiredSourceSpec] | None = None,
) -> InstallManifestSpec:
    """Build a valid ``InstallManifestSpec`` from validated card tags (filtering out ``unsupported:*``)."""
    clean_tags = validate_tags(tags)
    supported = tuple(tag for tag in clean_tags if not tag.startswith("unsupported:"))
    if required_sources is not None:
        sources = tuple(required_sources)
    else:
        sources = (
            RequiredSourceSpec(
                profile="host",
                src="cpu",
                kind="periodic",
                v=manifest_version,
            ),
        )
    return InstallManifestSpec(
        manifest_version=manifest_version,
        supported_tags=supported,
        required_sources=sources,
    )


@dataclass(frozen=True)
class InstallEvidenceRecord:
    """Validated first-write evidence item from ``InstallReceipt.records``."""

    profile: str
    src: str
    kind: str
    v: str
    observed: str
    new_write: bool
    site: str | None = None
    target: str | None = None
    input: str | None = None

    @classmethod
    def parse(cls, raw: Mapping[str, Any]) -> InstallEvidenceRecord:
        if not isinstance(raw, Mapping):
            raise TypeError("Evidence record must be a mapping.")
        profile = _require_non_empty_str(raw.get("profile"), "record.profile")
        src = _require_non_empty_str(raw.get("src"), "record.src")
        kind = _require_non_empty_str(raw.get("kind"), "record.kind")
        v = _require_non_empty_str(raw.get("v"), "record.v")

        raw_observed = raw.get("observed")
        if not isinstance(raw_observed, str) or not raw_observed.strip():
            raise ValueError("record.observed must be a non-empty timezone-aware ISO-8601 string.")
        normalized_observed = normalize_utc_timestamp(raw_observed)

        raw_new_write = raw.get("new_write")
        if type(raw_new_write) is not bool:
            raise ValueError("record.new_write must be a strict boolean.")

        site = _optional_non_empty_str(raw.get("site"), "record.site")
        target = _optional_non_empty_str(raw.get("target"), "record.target")
        input_id = _optional_non_empty_str(raw.get("input"), "record.input")

        return cls(
            profile=profile,
            src=src,
            kind=kind,
            v=v,
            observed=normalized_observed,
            new_write=raw_new_write,
            site=site,
            target=target,
            input=input_id,
        )


@dataclass(frozen=True)
class InstallReceiptValidationResult:
    """Strict validation verdict for an ``InstallReceipt`` against its persisted ``InstallIntent``."""

    valid: bool
    effective_outcome: ReceiptOutcome
    reason: str | None = None
    missing_sources: tuple[str, ...] = ()
    needs_reconciliation: bool = False
    mandatory_inputs: tuple[dict[str, Any], ...] = ()


def validate_install_receipt(
    receipt: InstallReceipt,
    *,
    expected_operation_id: str,
    expected_server_id: str,
    manifest_spec: InstallManifestSpec,
) -> InstallReceiptValidationResult:
    """Strictly validate an installer receipt per ``docs/canon/contracts/toolkit-lifecycle.md``.

    Enforces:
    - Exact match of non-empty ``operation_id`` and ``server_id`` against the persisted intent.
    - Valid ``outcome`` enum value.
    - Valid non-empty string elements in ``applied`` and ``residual``.
    - ``failed_clean``: non-empty ``failure_step`` and empty ``residual``.
    - ``failed_residual``: non-empty ``failure_step`` and non-empty ``residual``.
    - ``ready``: ``failure_step is None``, empty ``residual``, every record parses with strict bool
      ``new_write`` and timezone-aware ``observed``, and EVERY ``RequiredSourceSpec`` in
      ``manifest_spec`` has a matching ``new_write is True`` record for exact
      ``(profile, src, kind, v, site, target, input)`` with zero cross-site or duplicate-input
      substitution.
    - Foreign, contradictory, or incomplete receipts ALWAYS downgrade to ``effective_outcome="unknown"``
      and ``needs_reconciliation=True`` (never permitting commit or auto-cleanup).
    """
    if (
        not isinstance(receipt.operation_id, str)
        or not receipt.operation_id.strip()
        or not isinstance(receipt.server_id, str)
        or not receipt.server_id.strip()
        or receipt.operation_id != expected_operation_id
        or receipt.server_id != expected_server_id
    ):
        return InstallReceiptValidationResult(
            valid=False,
            effective_outcome="unknown",
            reason="receipt_identity_mismatch",
            needs_reconciliation=True,
        )

    if receipt.outcome not in _VALID_RECEIPT_OUTCOMES:
        return InstallReceiptValidationResult(
            valid=False,
            effective_outcome="unknown",
            reason="invalid_receipt_outcome",
            needs_reconciliation=True,
        )

    # Validate applied and residual sequences contain only non-empty strings.
    for seq_name, seq_val in (("applied", receipt.applied), ("residual", receipt.residual)):
        if isinstance(seq_val, (str, bytes)) or not isinstance(seq_val, Sequence):
            return InstallReceiptValidationResult(
                valid=False,
                effective_outcome="unknown",
                reason=f"invalid_{seq_name}_type",
                needs_reconciliation=True,
            )
        if any(not isinstance(item, str) or not item.strip() for item in seq_val):
            return InstallReceiptValidationResult(
                valid=False,
                effective_outcome="unknown",
                reason=f"invalid_{seq_name}_element",
                needs_reconciliation=True,
            )

    if receipt.outcome == "unknown":
        if receipt.failure_step is not None and (
            not isinstance(receipt.failure_step, str) or not receipt.failure_step.strip()
        ):
            return InstallReceiptValidationResult(
                valid=False,
                effective_outcome="unknown",
                reason="invalid_failure_step",
                needs_reconciliation=True,
            )
        return InstallReceiptValidationResult(
            valid=True,
            effective_outcome="unknown",
            reason="installer_reported_unknown",
            needs_reconciliation=True,
        )

    if receipt.outcome == "failed_clean":
        if not isinstance(receipt.failure_step, str) or not receipt.failure_step.strip():
            return InstallReceiptValidationResult(
                valid=False,
                effective_outcome="unknown",
                reason="failed_clean_missing_failure_step",
                needs_reconciliation=True,
            )
        if len(receipt.residual) > 0:
            return InstallReceiptValidationResult(
                valid=False,
                effective_outcome="unknown",
                reason="failed_clean_has_residual",
                needs_reconciliation=True,
            )
        return InstallReceiptValidationResult(
            valid=True,
            effective_outcome="failed_clean",
            reason=None,
            needs_reconciliation=False,
        )

    if receipt.outcome == "failed_residual":
        if not isinstance(receipt.failure_step, str) or not receipt.failure_step.strip():
            return InstallReceiptValidationResult(
                valid=False,
                effective_outcome="unknown",
                reason="failed_residual_missing_failure_step",
                needs_reconciliation=True,
            )
        if len(receipt.residual) == 0:
            return InstallReceiptValidationResult(
                valid=False,
                effective_outcome="unknown",
                reason="failed_residual_empty_residual",
                needs_reconciliation=True,
            )
        return InstallReceiptValidationResult(
            valid=True,
            effective_outcome="failed_residual",
            reason=None,
            needs_reconciliation=False,
        )

    # receipt.outcome == "ready"
    if receipt.failure_step is not None:
        return InstallReceiptValidationResult(
            valid=False,
            effective_outcome="unknown",
            reason="ready_must_omit_failure_step",
            needs_reconciliation=True,
        )
    if len(receipt.residual) > 0:
        return InstallReceiptValidationResult(
            valid=False,
            effective_outcome="unknown",
            reason="ready_has_non_empty_residual",
            needs_reconciliation=True,
        )
    if isinstance(receipt.records, (str, bytes)) or not isinstance(receipt.records, Sequence):
        return InstallReceiptValidationResult(
            valid=False,
            effective_outcome="unknown",
            reason="invalid_records_type",
            needs_reconciliation=True,
        )

    parsed_records: list[InstallEvidenceRecord] = []
    for raw_record in receipt.records:
        try:
            parsed_records.append(InstallEvidenceRecord.parse(raw_record))
        except (ValueError, TypeError):
            return InstallReceiptValidationResult(
                valid=False,
                effective_outcome="unknown",
                reason="malformed_evidence_record",
                needs_reconciliation=True,
            )

    missing: list[str] = []
    mandatory_inputs: list[dict[str, Any]] = []
    for req in manifest_spec.required_sources:
        matched_fresh = next(
            (
                rec
                for rec in parsed_records
                if rec.new_write is True
                and rec.profile == req.profile
                and rec.src == req.src
                and rec.kind == req.kind
                and rec.v == req.v
                and rec.site == req.site
                and rec.target == req.target
                and (req.input is None or rec.input == req.input)
            ),
            None,
        )
        matched_stale = (
            None
            if matched_fresh is not None
            else next(
                (
                    rec
                    for rec in parsed_records
                    if rec.profile == req.profile
                    and rec.src == req.src
                    and rec.kind == req.kind
                    and rec.v == req.v
                    and rec.site == req.site
                    and rec.target == req.target
                    and (req.input is None or rec.input == req.input)
                ),
                None,
            )
        )
        chosen = matched_fresh if matched_fresh is not None else matched_stale
        is_matched = matched_fresh is not None
        mandatory_inputs.append(
            {
                "profile": req.profile,
                "src": req.src,
                "kind": req.kind,
                "v": req.v,
                "site": req.site,
                "target": req.target,
                "input": req.input,
                "observed": chosen.observed if chosen is not None else None,
                "new_write": chosen.new_write if chosen is not None else None,
                "matched": is_matched,
            }
        )
        if not is_matched:
            missing.append(req.describe())

    if missing:
        return InstallReceiptValidationResult(
            valid=False,
            effective_outcome="unknown",
            reason="missing_required_evidence",
            missing_sources=tuple(missing),
            needs_reconciliation=True,
            mandatory_inputs=tuple(mandatory_inputs),
        )

    return InstallReceiptValidationResult(
        valid=True,
        effective_outcome="ready",
        reason=None,
        missing_sources=(),
        needs_reconciliation=False,
        mandatory_inputs=tuple(mandatory_inputs),
    )


# ---------------------------------------------------------------------------
# Rights Recheck, Reconciliation & Compensation Protocols / Outcomes
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class RightsRecheckResult:
    """Outcome of pre-install rights re-verification before the first host change."""

    ok: bool
    detail: str = ""
    code: str | None = None


@runtime_checkable
class RightsRechecker(Protocol):
    """Protocol for pre-install rights re-check (wraps H-P2 ``HostReader.recheck_install_rights``)."""

    async def recheck(
        self,
        credentials: TransportCredentials,
        supported_tags: Sequence[str],
    ) -> RightsRecheckResult: ...


class H04RightsRechecker:
    """Production rights re-checker wrapping H04 ``Connection`` + ``HostReader.recheck_install_rights``."""

    def __init__(
        self,
        *,
        known_hosts: str | Path | Sequence[str] | None,
        policies: ProfileInstallPolicies | Mapping[str, InstallPolicy] | None = None,
        port: int = 22,
        timeout_s: float = 30.0,
        retry_delay_s: float = 5.0,
        reader_factory: ReaderFactory | None = None,
        connection_resolver: Callable[[TransportCredentials], Connection] | None = None,
    ) -> None:
        if isinstance(port, bool) or not isinstance(port, int) or not (1 <= port <= 65535):
            raise ValueError("port must be an integer between 1 and 65535.")
        if isinstance(timeout_s, bool) or not isinstance(timeout_s, (int, float)) or timeout_s <= 0:
            raise ValueError("timeout_s must be a positive number.")
        if isinstance(retry_delay_s, bool) or not isinstance(retry_delay_s, (int, float)) or retry_delay_s < 0:
            raise ValueError("retry_delay_s must be a non-negative number.")

        self.known_hosts = known_hosts
        self.policies: ProfileInstallPolicies | Mapping[str, InstallPolicy] = (
            policies if policies is not None else DEFAULT_MIN_INSTALL_POLICIES
        )
        self.port = port
        self.timeout_s = float(timeout_s)
        self.retry_delay_s = float(retry_delay_s)
        self._reader_factory: ReaderFactory = reader_factory or (
            lambda conn, delay: HostReader(conn, retry_delay_s=delay)
        )
        self._connection_resolver = connection_resolver

    async def recheck(
        self,
        credentials: TransportCredentials,
        supported_tags: Sequence[str],
    ) -> RightsRecheckResult:
        """Re-check exact passwordless install rights for ``supported_tags`` before host mutation."""
        raw_key = credentials.get_ssh_key()
        with materialize_known_hosts(self.known_hosts) as known_hosts_path:
            if known_hosts_path is None:
                return RightsRecheckResult(
                    ok=False,
                    code="untrusted_host_key",
                    detail="Проверка ключа хоста не настроена: отсутствует known_hosts.",
                )
            try:
                connection = (
                    self._connection_resolver(credentials)
                    if self._connection_resolver is not None
                    else Connection(
                        host=credentials.ip,
                        user=credentials.user,
                        private_key=raw_key,
                        known_hosts=known_hosts_path,
                        port=self.port,
                    )
                )
            except (ValueError, TypeError) as exc:
                return RightsRecheckResult(
                    ok=False,
                    code="invalid_connection",
                    detail=scrub_secret_text(str(exc), raw_secret=raw_key),
                )

            reader = self._reader_factory(connection, self.retry_delay_s)
            try:
                await reader.recheck_install_rights(
                    supported_tags,
                    self.policies,
                    timeout_s=self.timeout_s,
                )
            except TransportFailure as exc:
                return RightsRecheckResult(
                    ok=False,
                    code=exc.error.subcode,
                    detail=scrub_secret_text(exc.error.comment, raw_secret=raw_key),
                )
            except (ValueError, TypeError) as exc:
                return RightsRecheckResult(
                    ok=False,
                    code="recheck_failed",
                    detail=scrub_secret_text(str(exc), raw_secret=raw_key),
                )

        return RightsRecheckResult(ok=True, detail="", code=None)


@dataclass(frozen=True)
class CompensationReceipt:
    """Result of compensating/rolling back ONLY the resources owned by one failed commit operation."""

    outcome: CompensationOutcome
    residual: tuple[str, ...] = ()
    detail: str = ""

    def __post_init__(self) -> None:
        if self.outcome not in _VALID_COMPENSATION_OUTCOMES:
            raise ValueError(f"Invalid compensation outcome: {self.outcome!r}.")


@runtime_checkable
class ReconcilableToolkitInstaller(ToolkitInstaller, Protocol):
    """Extended H13 installer protocol supporting exact-operation reconciliation and typed compensation."""

    async def reconcile_install(
        self,
        *,
        intent: InstallIntent,
        credentials: TransportCredentials,
    ) -> InstallReceipt: ...

    async def compensate_install(
        self,
        *,
        intent: InstallIntent,
        credentials: TransportCredentials,
    ) -> CompensationReceipt: ...


@dataclass(frozen=True)
class InstallFlowOutcome:
    """Complete typed U09 result returned to the ``add`` graph / A12 after card confirmation."""

    close_reason: InstallCloseReason
    user_message: str
    operation_id: str
    server_id: str
    manifest_version: str
    server_committed: bool
    needs_reconciliation: bool
    compensated: bool
    compensation_outcome: str | None
    residual: tuple[str, ...]
    failure_step: str | None
    host_touched: bool


@dataclass(frozen=True)
class PostRestartReconciliationOutcome:
    """Result of post-restart reconciliation over a persisted ``InstallIntent`` (NEVER restarts install)."""

    operation_id: str
    server_id: str
    manifest_version: str
    db_status: str
    host_receipt_outcome: str | None
    resolved_outcome: InstallCloseReason
    needs_reconciliation: bool
    install_started: bool = False


CommitHook = Callable[
    [ServerRepository, InstallIntent],
    CommittedServerReceipt | Awaitable[CommittedServerReceipt],
]


# ---------------------------------------------------------------------------
# InstallCommitCoordinator (U09 State Machine)
# ---------------------------------------------------------------------------


def _scrub_for_credentials(text: str, credentials: TransportCredentials | None) -> str:
    raw_key = credentials.get_ssh_key() if credentials is not None else None
    return scrub_secret_text(text, raw_secret=raw_key)


def _format_failed_clean_message(warning: str | None, *, detail: str | None = None) -> str:
    if warning and warning.strip():
        return warning.strip()
    if detail and detail.strip():
        return f"Установка компонентов мониторинга не выполнена: {detail.strip()} Сервер не добавлен."
    return "Установка компонентов мониторинга не выполнена. Изменения отменены, сервер не добавлен."


def _format_failed_residual_message(warning: str | None, residual: Sequence[str]) -> str:
    if warning and warning.strip():
        return warning.strip()
    remnants = ", ".join(residual) if residual else "компоненты тулкита"
    return (
        "Установка компонентов мониторинга не завершена, сервер не добавлен. "
        f"Предупреждение: на хосте остались компоненты ({remnants})."
    )


class InstallCommitCoordinator:
    """Coordinates U09 intent persistence, rights recheck, single install, atomic commit & reconciliation."""

    def __init__(
        self,
        *,
        servers: ServerRepository,
        journal: JournalStore,
        installer: ToolkitInstaller,
        rights_rechecker: RightsRechecker | None = None,
        commit_hook: CommitHook | None = None,
        install_timeout_s: float = DEFAULT_INSTALL_TIMEOUT_S,
        rollback_timeout_s: float = DEFAULT_ROLLBACK_TIMEOUT_S,
    ) -> None:
        if (
            isinstance(install_timeout_s, bool)
            or not isinstance(install_timeout_s, (int, float))
            or install_timeout_s <= 0
        ):
            raise ValueError("install_timeout_s must be a positive number.")
        if (
            isinstance(rollback_timeout_s, bool)
            or not isinstance(rollback_timeout_s, (int, float))
            or rollback_timeout_s <= 0
        ):
            raise ValueError("rollback_timeout_s must be a positive number.")
        self._servers = servers
        self._journal = journal
        self._installer = installer
        self._rights_rechecker = rights_rechecker
        self._commit_hook = commit_hook
        self._install_timeout_s = float(install_timeout_s)
        self._rollback_timeout_s = float(rollback_timeout_s)

    @property
    def install_timeout_s(self) -> float:
        return self._install_timeout_s

    @property
    def rollback_timeout_s(self) -> float:
        return self._rollback_timeout_s

    # ------------------------------------------------------------------
    # Safe Journaling Helpers (never leak SSH keys, fallback on DB outage)
    # ------------------------------------------------------------------

    def _safe_add_step(
        self,
        *,
        scope_kind: str,
        scope_id: str,
        step: str,
        outcome: str,
        details: Mapping[str, Any] | None = None,
        operation_id: str | None = None,
        server_id: str | None = None,
        credentials: TransportCredentials | None = None,
    ) -> None:
        clean_details: dict[str, Any] | None = None
        if details is not None:
            clean_details = {}
            for key, val in details.items():
                if isinstance(val, str):
                    clean_details[key] = _scrub_for_credentials(val, credentials)
                else:
                    clean_details[key] = redact_secrets(val)
        try:
            self._journal.record_add_step(
                scope_kind=scope_kind,
                scope_id=scope_id,
                step=step,
                outcome=outcome,
                details=clean_details,
                operation_id=operation_id,
                server_id=server_id,
            )
        except JournalStorageError as exc:
            self._journal.record_system_error_safe(
                scope_kind=scope_kind,
                scope_id=scope_id,
                step=step,
                detail=f"Failed to record add.step ({step}={outcome}): {exc}",
                exception_type=type(exc).__name__,
                needs_reconciliation=True,
                context={
                    "operation_id": operation_id,
                    "server_id": server_id,
                    "step": step,
                    "outcome": outcome,
                    "details": clean_details,
                },
                close_session=False,
            )

    def _safe_system_error(
        self,
        *,
        scope_kind: str,
        scope_id: str,
        step: str,
        detail: str,
        exception_type: str | None = None,
        needs_reconciliation: bool = False,
        context: Mapping[str, Any] | None = None,
        credentials: TransportCredentials | None = None,
    ) -> None:
        safe_detail = _scrub_for_credentials(detail, credentials)
        safe_ctx: dict[str, Any] | None = None
        if context is not None:
            safe_ctx = {}
            for key, val in context.items():
                if isinstance(val, str):
                    safe_ctx[key] = _scrub_for_credentials(val, credentials)
                else:
                    safe_ctx[key] = redact_secrets(val)
        self._journal.record_system_error_safe(
            scope_kind=scope_kind,
            scope_id=scope_id,
            step=step,
            detail=safe_detail,
            exception_type=exception_type,
            needs_reconciliation=needs_reconciliation,
            context=safe_ctx,
            close_session=False,
        )

    def _safe_update_intent_status(self, operation_id: str, status: str) -> None:
        try:
            self._servers.update_install_intent_status(operation_id, status)
        except ServerError:
            # Storage may already be unavailable; diagnostics are logged separately.
            return

    # ------------------------------------------------------------------
    # Installer Capability Adapters (backward-compatible with U-P2 stubs)
    # ------------------------------------------------------------------

    async def _reconcile_host_install(
        self,
        *,
        intent: InstallIntent,
        credentials: TransportCredentials,
    ) -> InstallReceipt | None:
        reconcile_fn = getattr(self._installer, "reconcile_install", None)
        if not callable(reconcile_fn):
            return None
        result = reconcile_fn(intent=intent, credentials=credentials)
        if inspect.isawaitable(result):
            result = await asyncio.wait_for(result, timeout=self._rollback_timeout_s)
        if not isinstance(result, InstallReceipt):
            return None
        return result

    async def _compensate_host_install(
        self,
        *,
        intent: InstallIntent,
        credentials: TransportCredentials,
    ) -> CompensationReceipt:
        async def _run_comp() -> CompensationReceipt:
            typed_fn = getattr(self._installer, "compensate_install", None)
            if callable(typed_fn):
                res = typed_fn(intent=intent, credentials=credentials)
                if inspect.isawaitable(res):
                    res = await res
                if isinstance(res, CompensationReceipt):
                    return CompensationReceipt(
                        outcome=res.outcome,
                        residual=tuple(res.residual),
                        detail=_scrub_for_credentials(res.detail, credentials),
                    )
                return CompensationReceipt(
                    outcome="unknown",
                    detail="Installer returned unexpected compensation receipt type.",
                )

            raw_outcome, raw_residual = await self._installer.compensate(
                intent=intent,
                credentials=credentials,
            )
            norm_outcome: CompensationOutcome = (
                raw_outcome if raw_outcome in _VALID_COMPENSATION_OUTCOMES else "unknown"  # type: ignore[assignment]
            )
            return CompensationReceipt(
                outcome=norm_outcome,
                residual=tuple(str(item) for item in raw_residual),
                detail="",
            )

        try:
            return await asyncio.wait_for(_run_comp(), timeout=self._rollback_timeout_s)
        except TimeoutError:
            return CompensationReceipt(
                outcome="unknown",
                residual=(),
                detail=f"Compensation timed out after {self._rollback_timeout_s:g}s.",
            )
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 — compensation faults map cleanly to unknown outcome
            return CompensationReceipt(
                outcome="unknown",
                residual=(),
                detail=_scrub_for_credentials(str(exc) or type(exc).__name__, credentials),
            )

    async def _execute_commit(self, intent: InstallIntent) -> CommittedServerReceipt:
        if self._commit_hook is not None:
            result = self._commit_hook(self._servers, intent)
            if inspect.isawaitable(result):
                return await result
            return result
        return self._servers.commit_server_from_intent(
            intent.operation_id,
            intent.server_id,
            ready_verified=True,
        )

    # ------------------------------------------------------------------
    # Primary Flow: Confirmed Card -> Intent -> Rights -> Install -> Commit
    # ------------------------------------------------------------------

    async def execute_confirmed_install(
        self,
        *,
        operation_id: str,
        session_id: str,
        card_revision: int,
        manifest_spec: InstallManifestSpec,
        credentials: TransportCredentials,
        server_name: str,
        short_desc: str,
        full_desc: str,
        tags: Sequence[str],
        tags_short_desc: Mapping[str, str],
        tags_full_desc: Mapping[str, str],
        inspected_on: date,
        server_id: str | None = None,
    ) -> InstallFlowOutcome:
        """Execute the full U09 confirmed-installation and atomic-commit state machine."""
        if is_replay_sentinel_credentials(credentials):
            raise TypeError(
                "ReplaySentinelCredentials cannot be used for live host toolkit installation."
            )
        # Cards retain the confirmed tags while toolkit manifests can use profile names.
        clean_tags = validate_tags(tags)
        card_supported = {tag for tag in clean_tags if not tag.startswith("unsupported:")}
        manifest_profiles = set(manifest_spec.supported_tags)
        if card_supported != manifest_profiles and not (
            normalize_tags(card_supported) == manifest_profiles
            and all(
                tag == "host" or normalize_tags((tag,)) != {"host"}
                for tag in card_supported
            )
        ):
            self._safe_system_error(
                scope_kind="session",
                scope_id=session_id,
                step="intent_saved",
                detail=(
                    f"Manifest supported_tags {manifest_spec.supported_tags!r} do not match "
                    f"confirmed card supported tags {sorted(card_supported)!r}."
                ),
                needs_reconciliation=False,
                context={"operation_id": operation_id, "card_revision": card_revision},
                credentials=credentials,
            )
            return InstallFlowOutcome(
                close_reason="internal_error",
                user_message=INTERNAL_ERROR_USER_MESSAGE,
                operation_id=operation_id,
                server_id=server_id or "",
                manifest_version=manifest_spec.manifest_version,
                server_committed=False,
                needs_reconciliation=False,
                compensated=False,
                compensation_outcome=None,
                residual=(),
                failure_step="intent_saved",
                host_touched=False,
            )

        # 1. Persist InstallIntent BEFORE touching the host.
        try:
            intent = self._servers.create_install_intent(
                operation_id=operation_id,
                session_id=session_id,
                card_revision=card_revision,
                manifest_version=manifest_spec.manifest_version,
                conn_ip=credentials.ip,
                conn_user=credentials.user,
                ssh_key=credentials.get_ssh_key(),
                server_name=server_name,
                short_desc=short_desc,
                full_desc=full_desc,
                tags=clean_tags,
                tags_short_desc=tags_short_desc,
                tags_full_desc=tags_full_desc,
                inspected_on=inspected_on,
                server_id=server_id,
                install_spec=manifest_spec.to_install_spec_dict(),
            )
        except Exception as exc:  # noqa: BLE001 — intent persistence failure aborts BEFORE host mutation
            self._safe_system_error(
                scope_kind="session",
                scope_id=session_id,
                step="intent_saved",
                detail=_scrub_for_credentials(str(exc) or type(exc).__name__, credentials),
                exception_type=type(exc).__name__,
                needs_reconciliation=False,
                context={
                    "operation_id": operation_id,
                    "server_id": server_id,
                    "card_revision": card_revision,
                    "manifest_version": manifest_spec.manifest_version,
                },
                credentials=credentials,
            )
            return InstallFlowOutcome(
                close_reason="internal_error",
                user_message=INTERNAL_ERROR_USER_MESSAGE,
                operation_id=operation_id,
                server_id=server_id or "",
                manifest_version=manifest_spec.manifest_version,
                server_committed=False,
                needs_reconciliation=False,
                compensated=False,
                compensation_outcome=None,
                residual=(),
                failure_step="intent_saved",
                host_touched=False,
            )

        self._safe_add_step(
            scope_kind="session",
            scope_id=session_id,
            step="intent_saved",
            outcome="saved",
            details={
                "card_revision": intent.card_revision,
                "manifest_version": intent.manifest_version,
                "supported_tags": list(manifest_spec.supported_tags),
                "required_sources": [spec.describe() for spec in manifest_spec.required_sources],
            },
            operation_id=intent.operation_id,
            server_id=intent.server_id,
            credentials=credentials,
        )

        # 2. Re-check install rights BEFORE first host change.
        if self._rights_rechecker is not None:
            try:
                recheck = await self._rights_rechecker.recheck(credentials, manifest_spec.supported_tags)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 — failed pre-mutation rights check leaves host clean
                recheck = RightsRecheckResult(
                    ok=False,
                    code="recheck_error",
                    detail=_scrub_for_credentials(str(exc) or type(exc).__name__, credentials),
                )

            safe_detail = _scrub_for_credentials(recheck.detail, credentials)
            self._safe_add_step(
                scope_kind="session",
                scope_id=session_id,
                step="recheck_rights",
                outcome="ok" if recheck.ok else "failed_clean",
                details={
                    "supported_tags": list(manifest_spec.supported_tags),
                    "code": recheck.code,
                    "detail": safe_detail,
                },
                operation_id=intent.operation_id,
                server_id=intent.server_id,
                credentials=credentials,
            )
            if not recheck.ok:
                self._safe_update_intent_status(intent.operation_id, "failed_clean")
                return InstallFlowOutcome(
                    close_reason="install_failed",
                    user_message=_format_failed_clean_message(None, detail=safe_detail),
                    operation_id=intent.operation_id,
                    server_id=intent.server_id,
                    manifest_version=intent.manifest_version,
                    server_committed=False,
                    needs_reconciliation=False,
                    compensated=False,
                    compensation_outcome=None,
                    residual=(),
                    failure_step="recheck_rights",
                    host_touched=False,
                )
        else:
            self._safe_add_step(
                scope_kind="session",
                scope_id=session_id,
                step="recheck_rights",
                outcome="ok",
                details={
                    "supported_tags": list(manifest_spec.supported_tags),
                    "mode": "unconfigured_passthrough",
                },
                operation_id=intent.operation_id,
                server_id=intent.server_id,
                credentials=credentials,
            )

        # 3. Run installer AT MOST ONCE (never retried on failure or uncertainty!).
        self._safe_add_step(
            scope_kind="session",
            scope_id=session_id,
            step="install",
            outcome="started",
            details={
                "card_revision": intent.card_revision,
                "manifest_version": intent.manifest_version,
                "supported_tags": list(manifest_spec.supported_tags),
            },
            operation_id=intent.operation_id,
            server_id=intent.server_id,
            credentials=credentials,
        )

        try:
            receipt = await asyncio.wait_for(
                self._installer.install(intent=intent, credentials=credentials),
                timeout=self._install_timeout_s,
            )
        except TimeoutError:
            receipt = InstallReceipt(
                operation_id=intent.operation_id,
                server_id=intent.server_id,
                outcome="unknown",
                failure_step="install_timeout",
                warning=f"Install timed out after {self._install_timeout_s:g}s.",
            )
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 — lost response / transport crash -> unknown -> reconcile
            receipt = InstallReceipt(
                operation_id=intent.operation_id,
                server_id=intent.server_id,
                outcome="unknown",
                failure_step="install_exception",
                warning=_scrub_for_credentials(str(exc) or type(exc).__name__, credentials),
            )

        # 4. Strict receipt validation & exact-operation reconciliation on unknown/invalid receipts.
        validation = validate_install_receipt(
            receipt,
            expected_operation_id=intent.operation_id,
            expected_server_id=intent.server_id,
            manifest_spec=manifest_spec,
        )

        if validation.effective_outcome == "unknown":
            self._safe_add_step(
                scope_kind="session",
                scope_id=session_id,
                step="install",
                outcome="unknown",
                details={
                    "reported_outcome": receipt.outcome,
                    "reason": validation.reason,
                    "missing_sources": list(validation.missing_sources),
                    "failure_step": receipt.failure_step,
                },
                operation_id=intent.operation_id,
                server_id=intent.server_id,
                credentials=credentials,
            )

            try:
                reconciled_receipt = await self._reconcile_host_install(
                    intent=intent,
                    credentials=credentials,
                )
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 — reconcile transport error preserves uncertainty
                reconciled_receipt = None
                self._safe_add_step(
                    scope_kind="session",
                    scope_id=session_id,
                    step="install_reconcile",
                    outcome="unknown",
                    details={
                        "reason": "reconcile_exception",
                        "detail": _scrub_for_credentials(str(exc) or type(exc).__name__, credentials),
                    },
                    operation_id=intent.operation_id,
                    server_id=intent.server_id,
                    credentials=credentials,
                )

            if reconciled_receipt is not None:
                reconciled_validation = validate_install_receipt(
                    reconciled_receipt,
                    expected_operation_id=intent.operation_id,
                    expected_server_id=intent.server_id,
                    manifest_spec=manifest_spec,
                )
                self._safe_add_step(
                    scope_kind="session",
                    scope_id=session_id,
                    step="install_reconcile",
                    outcome=reconciled_validation.effective_outcome,
                    details={
                        "valid": reconciled_validation.valid,
                        "reason": reconciled_validation.reason,
                        "missing_sources": list(reconciled_validation.missing_sources),
                        "failure_step": reconciled_receipt.failure_step,
                        "residual": list(reconciled_receipt.residual),
                    },
                    operation_id=intent.operation_id,
                    server_id=intent.server_id,
                    credentials=credentials,
                )
                receipt = reconciled_receipt
                validation = reconciled_validation
            else:
                self._safe_add_step(
                    scope_kind="session",
                    scope_id=session_id,
                    step="install_reconcile",
                    outcome="unknown",
                    details={"reason": "reconcile_unavailable_or_unconfirmed"},
                    operation_id=intent.operation_id,
                    server_id=intent.server_id,
                    credentials=credentials,
                )

        if validation.effective_outcome == "failed_clean":
            self._safe_update_intent_status(intent.operation_id, "failed_clean")
            self._safe_add_step(
                scope_kind="session",
                scope_id=session_id,
                step="install",
                outcome="failed_clean",
                details={
                    "failure_step": receipt.failure_step,
                    "applied": list(receipt.applied),
                    "residual": [],
                },
                operation_id=intent.operation_id,
                server_id=intent.server_id,
                credentials=credentials,
            )
            return InstallFlowOutcome(
                close_reason="install_failed",
                user_message=_format_failed_clean_message(
                    _scrub_for_credentials(receipt.warning, credentials) if receipt.warning else None
                ),
                operation_id=intent.operation_id,
                server_id=intent.server_id,
                manifest_version=intent.manifest_version,
                server_committed=False,
                needs_reconciliation=False,
                compensated=False,
                compensation_outcome=None,
                residual=(),
                failure_step=receipt.failure_step,
                host_touched=True,
            )

        if validation.effective_outcome == "failed_residual":
            self._safe_update_intent_status(intent.operation_id, "failed_residual")
            self._safe_add_step(
                scope_kind="session",
                scope_id=session_id,
                step="install",
                outcome="failed_residual",
                details={
                    "failure_step": receipt.failure_step,
                    "applied": list(receipt.applied),
                    "residual": list(receipt.residual),
                },
                operation_id=intent.operation_id,
                server_id=intent.server_id,
                credentials=credentials,
            )
            safe_warning = (
                _scrub_for_credentials(receipt.warning, credentials) if receipt.warning else None
            )
            return InstallFlowOutcome(
                close_reason="install_failed",
                user_message=_format_failed_residual_message(safe_warning, receipt.residual),
                operation_id=intent.operation_id,
                server_id=intent.server_id,
                manifest_version=intent.manifest_version,
                server_committed=False,
                needs_reconciliation=False,
                compensated=False,
                compensation_outcome=None,
                residual=tuple(receipt.residual),
                failure_step=receipt.failure_step,
                host_touched=True,
            )

        if validation.effective_outcome != "ready":
            # Remaining uncertainty: NEVER commit, NEVER auto-clean, NEVER retry install!
            self._safe_update_intent_status(intent.operation_id, "unknown")
            self._safe_system_error(
                scope_kind="session",
                scope_id=session_id,
                step="install_reconcile",
                detail=(
                    f"Install outcome remained uncertain ({validation.reason}); "
                    "commit and automatic cleanup skipped pending manual reconciliation."
                ),
                needs_reconciliation=True,
                context={
                    "operation_id": intent.operation_id,
                    "server_id": intent.server_id,
                    "reason": validation.reason,
                    "missing_sources": list(validation.missing_sources),
                    "failure_step": receipt.failure_step,
                },
                credentials=credentials,
            )
            return InstallFlowOutcome(
                close_reason="internal_error",
                user_message=INTERNAL_ERROR_USER_MESSAGE,
                operation_id=intent.operation_id,
                server_id=intent.server_id,
                manifest_version=intent.manifest_version,
                server_committed=False,
                needs_reconciliation=True,
                compensated=False,
                compensation_outcome=None,
                residual=tuple(receipt.residual),
                failure_step=receipt.failure_step,
                host_touched=True,
            )

        # Validated `ready`!
        self._safe_add_step(
            scope_kind="session",
            scope_id=session_id,
            step="install",
            outcome="ready",
            details={
                "applied": list(receipt.applied),
                "records_count": len(receipt.records),
                "residual": [],
            },
            operation_id=intent.operation_id,
            server_id=intent.server_id,
            credentials=credentials,
        )

        # 5. Atomic SQLite commit (with canonical IP uniqueness re-check inside commit_server_from_intent).
        try:
            await self._execute_commit(intent)
        except UnsettledCommitTransactionError as exc:
            # Original transaction is still in-flight/unsettled -> NEVER auto-clean!
            self._safe_add_step(
                scope_kind="session",
                scope_id=session_id,
                step="commit_reconcile",
                outcome="unsettled_transaction",
                details={
                    "commit_tx_finished": False,
                    "needs_reconciliation": True,
                    "detail": exc.detail,
                },
                operation_id=intent.operation_id,
                server_id=intent.server_id,
                credentials=credentials,
            )
            self._safe_system_error(
                scope_kind="session",
                scope_id=session_id,
                step="commit_reconcile",
                detail=exc.detail,
                exception_type=type(exc).__name__,
                needs_reconciliation=True,
                context={
                    "operation_id": intent.operation_id,
                    "server_id": intent.server_id,
                    "commit_tx_finished": False,
                },
                credentials=credentials,
            )
            return InstallFlowOutcome(
                close_reason="internal_error",
                user_message=INTERNAL_ERROR_USER_MESSAGE,
                operation_id=intent.operation_id,
                server_id=intent.server_id,
                manifest_version=intent.manifest_version,
                server_committed=False,
                needs_reconciliation=True,
                compensated=False,
                compensation_outcome=None,
                residual=(),
                failure_step="commit",
                host_touched=True,
            )
        except (StorageUnavailableError, DuplicateServerIPError, IntentMismatchError, ServerError) as exc:
            # 6. Finished transaction with lost confirmation or commit failure ->
            #    reconcile via brand-new independent SQLite connection!
            reconciled = self._servers.reconcile_commit(
                intent.operation_id,
                intent.server_id,
                conn_ip=intent.ip,
            )
            self._safe_add_step(
                scope_kind="session",
                scope_id=session_id,
                step="commit_reconcile",
                outcome=reconciled.status,
                details={
                    "can_compensate": reconciled.can_compensate,
                    "needs_reconciliation": reconciled.needs_reconciliation,
                    "observed_server_id": reconciled.observed_server_id,
                    "observed_operation_id": reconciled.observed_operation_id,
                    "commit_error_type": type(exc).__name__,
                },
                operation_id=intent.operation_id,
                server_id=intent.server_id,
                credentials=credentials,
            )

            if reconciled.status == "owned_committed":
                self._safe_add_step(
                    scope_kind="session",
                    scope_id=session_id,
                    step="commit",
                    outcome="reconciled_committed",
                    details={"manifest_version": reconciled.manifest_version},
                    operation_id=intent.operation_id,
                    server_id=intent.server_id,
                    credentials=credentials,
                )
                return InstallFlowOutcome(
                    close_reason="added",
                    user_message=f"Сервер «{intent.server_name}» добавлен в список. Логгеры установлены.",
                    operation_id=intent.operation_id,
                    server_id=intent.server_id,
                    manifest_version=intent.manifest_version,
                    server_committed=True,
                    needs_reconciliation=False,
                    compensated=False,
                    compensation_outcome=None,
                    residual=(),
                    failure_step=None,
                    host_touched=True,
                )

            if reconciled.status == "absent" and reconciled.can_compensate:
                self._safe_update_intent_status(intent.operation_id, "aborted")
                comp = await self._compensate_host_install(intent=intent, credentials=credentials)
                self._safe_add_step(
                    scope_kind="session",
                    scope_id=session_id,
                    step="commit_compensate",
                    outcome=comp.outcome,
                    details={
                        "residual": list(comp.residual),
                        "detail": comp.detail,
                    },
                    operation_id=intent.operation_id,
                    server_id=intent.server_id,
                    credentials=credentials,
                )
                comp_needs_reconcile = comp.outcome != "cleaned" or len(comp.residual) > 0
                self._safe_system_error(
                    scope_kind="session",
                    scope_id=session_id,
                    step="commit_compensate",
                    detail=(
                        f"Commit failed and row confirmed absent; compensation outcome={comp.outcome}"
                        + (f", residual={list(comp.residual)}" if comp.residual else "")
                    ),
                    exception_type=type(exc).__name__,
                    needs_reconciliation=comp_needs_reconcile,
                    context={
                        "operation_id": intent.operation_id,
                        "server_id": intent.server_id,
                        "compensation_outcome": comp.outcome,
                        "residual": list(comp.residual),
                    },
                    credentials=credentials,
                )
                return InstallFlowOutcome(
                    close_reason="internal_error",
                    user_message=INTERNAL_ERROR_USER_MESSAGE,
                    operation_id=intent.operation_id,
                    server_id=intent.server_id,
                    manifest_version=intent.manifest_version,
                    server_committed=False,
                    needs_reconciliation=comp_needs_reconcile,
                    compensated=True,
                    compensation_outcome=comp.outcome,
                    residual=comp.residual,
                    failure_step="commit",
                    host_touched=True,
                )

            # foreign_conflict OR storage_unavailable -> ZERO compensation, needs_reconciliation=True!
            if reconciled.status == "foreign_conflict":
                self._safe_update_intent_status(intent.operation_id, "unknown")
            self._safe_system_error(
                scope_kind="session",
                scope_id=session_id,
                step="commit_reconcile",
                detail=(
                    f"Commit reconciliation returned {reconciled.status}; "
                    "automatic host compensation blocked pending reconciliation."
                ),
                exception_type=type(exc).__name__,
                needs_reconciliation=True,
                context={
                    "operation_id": intent.operation_id,
                    "server_id": intent.server_id,
                    "reconcile_status": reconciled.status,
                    "observed_server_id": reconciled.observed_server_id,
                    "observed_operation_id": reconciled.observed_operation_id,
                },
                credentials=credentials,
            )
            return InstallFlowOutcome(
                close_reason="internal_error",
                user_message=INTERNAL_ERROR_USER_MESSAGE,
                operation_id=intent.operation_id,
                server_id=intent.server_id,
                manifest_version=intent.manifest_version,
                server_committed=False,
                needs_reconciliation=True,
                compensated=False,
                compensation_outcome=None,
                residual=(),
                failure_step="commit",
                host_touched=True,
            )

        self._safe_add_step(
            scope_kind="session",
            scope_id=session_id,
            step="commit",
            outcome="committed",
            details={"manifest_version": intent.manifest_version},
            operation_id=intent.operation_id,
            server_id=intent.server_id,
            credentials=credentials,
        )
        return InstallFlowOutcome(
            close_reason="added",
            user_message=f"Сервер «{intent.server_name}» добавлен в список. Логгеры установлены.",
            operation_id=intent.operation_id,
            server_id=intent.server_id,
            manifest_version=intent.manifest_version,
            server_committed=True,
            needs_reconciliation=False,
            compensated=False,
            compensation_outcome=None,
            residual=(),
            failure_step=None,
            host_touched=True,
        )

    # ------------------------------------------------------------------
    # Post-Restart Reconciliation (U-P5-T14) — ZERO Fresh Install Starts!
    # ------------------------------------------------------------------

    async def reconcile_interrupted_intent(
        self,
        operation_id: str,
        *,
        commit_if_ready: bool = True,
    ) -> PostRestartReconciliationOutcome:
        """Reconcile a persisted ``InstallIntent`` after process restart without ever restarting install."""
        intent = self._servers.get_install_intent(operation_id)
        if intent.install_spec is not None:
            manifest_spec = InstallManifestSpec.from_install_spec_dict(
                intent.install_spec,
                fallback_manifest_version=intent.manifest_version,
            )
        else:
            manifest_spec = build_default_manifest_spec(intent.manifest_version, intent.tags)

        db_res = self._servers.reconcile_commit(
            intent.operation_id,
            intent.server_id,
            conn_ip=intent.ip,
        )
        self._safe_add_step(
            scope_kind="operation",
            scope_id=intent.operation_id,
            step="commit_reconcile",
            outcome=db_res.status,
            details={
                "post_restart": True,
                "observed_server_id": db_res.observed_server_id,
                "observed_operation_id": db_res.observed_operation_id,
            },
            operation_id=intent.operation_id,
            server_id=intent.server_id,
        )

        if db_res.status == "owned_committed":
            return PostRestartReconciliationOutcome(
                operation_id=intent.operation_id,
                server_id=intent.server_id,
                manifest_version=intent.manifest_version,
                db_status=db_res.status,
                host_receipt_outcome=None,
                resolved_outcome="added",
                needs_reconciliation=False,
                install_started=False,
            )

        if db_res.status in ("foreign_conflict", "storage_unavailable"):
            self._safe_system_error(
                scope_kind="operation",
                scope_id=intent.operation_id,
                step="commit_reconcile",
                detail=(
                    f"Post-restart reconciliation observed {db_res.status} for "
                    f"operation_id={intent.operation_id}, server_id={intent.server_id}."
                ),
                needs_reconciliation=True,
                context={
                    "operation_id": intent.operation_id,
                    "server_id": intent.server_id,
                    "db_status": db_res.status,
                    "observed_server_id": db_res.observed_server_id,
                    "observed_operation_id": db_res.observed_operation_id,
                },
            )
            return PostRestartReconciliationOutcome(
                operation_id=intent.operation_id,
                server_id=intent.server_id,
                manifest_version=intent.manifest_version,
                db_status=db_res.status,
                host_receipt_outcome=None,
                resolved_outcome="internal_error",
                needs_reconciliation=True,
                install_started=False,
            )

        # db_res.status == "absent": reconcile host traces for THIS exact (operation_id, server_id).
        credentials = self._servers.get_intent_transport_credentials(intent.operation_id)
        try:
            host_receipt = await self._reconcile_host_install(intent=intent, credentials=credentials)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 — reconcile failure keeps uncertainty without retrying install
            self._safe_system_error(
                scope_kind="operation",
                scope_id=intent.operation_id,
                step="install_reconcile",
                detail=_scrub_for_credentials(str(exc) or type(exc).__name__, credentials),
                exception_type=type(exc).__name__,
                needs_reconciliation=True,
                context={
                    "operation_id": intent.operation_id,
                    "server_id": intent.server_id,
                    "post_restart": True,
                },
                credentials=credentials,
            )
            return PostRestartReconciliationOutcome(
                operation_id=intent.operation_id,
                server_id=intent.server_id,
                manifest_version=intent.manifest_version,
                db_status=db_res.status,
                host_receipt_outcome="unknown",
                resolved_outcome="internal_error",
                needs_reconciliation=True,
                install_started=False,
            )

        if host_receipt is None:
            self._safe_update_intent_status(intent.operation_id, "unknown")
            return PostRestartReconciliationOutcome(
                operation_id=intent.operation_id,
                server_id=intent.server_id,
                manifest_version=intent.manifest_version,
                db_status=db_res.status,
                host_receipt_outcome="unknown",
                resolved_outcome="internal_error",
                needs_reconciliation=True,
                install_started=False,
            )

        validation = validate_install_receipt(
            host_receipt,
            expected_operation_id=intent.operation_id,
            expected_server_id=intent.server_id,
            manifest_spec=manifest_spec,
        )
        self._safe_add_step(
            scope_kind="operation",
            scope_id=intent.operation_id,
            step="install_reconcile",
            outcome=validation.effective_outcome,
            details={
                "post_restart": True,
                "valid": validation.valid,
                "reason": validation.reason,
                "missing_sources": list(validation.missing_sources),
                "failure_step": host_receipt.failure_step,
                "residual": list(host_receipt.residual),
            },
            operation_id=intent.operation_id,
            server_id=intent.server_id,
            credentials=credentials,
        )

        if validation.effective_outcome == "ready":
            if commit_if_ready:
                try:
                    await self._execute_commit(intent)
                    self._safe_add_step(
                        scope_kind="operation",
                        scope_id=intent.operation_id,
                        step="commit",
                        outcome="reconciled_committed",
                        details={"post_restart": True},
                        operation_id=intent.operation_id,
                        server_id=intent.server_id,
                        credentials=credentials,
                    )
                    return PostRestartReconciliationOutcome(
                        operation_id=intent.operation_id,
                        server_id=intent.server_id,
                        manifest_version=intent.manifest_version,
                        db_status="owned_committed",
                        host_receipt_outcome="ready",
                        resolved_outcome="added",
                        needs_reconciliation=False,
                        install_started=False,
                    )
                except ServerError as exc:
                    self._safe_system_error(
                        scope_kind="operation",
                        scope_id=intent.operation_id,
                        step="commit_reconcile",
                        detail=_scrub_for_credentials(str(exc) or type(exc).__name__, credentials),
                        exception_type=type(exc).__name__,
                        needs_reconciliation=True,
                        context={
                            "operation_id": intent.operation_id,
                            "server_id": intent.server_id,
                            "post_restart": True,
                        },
                        credentials=credentials,
                    )
                    return PostRestartReconciliationOutcome(
                        operation_id=intent.operation_id,
                        server_id=intent.server_id,
                        manifest_version=intent.manifest_version,
                        db_status=db_res.status,
                        host_receipt_outcome="ready",
                        resolved_outcome="internal_error",
                        needs_reconciliation=True,
                        install_started=False,
                    )
            return PostRestartReconciliationOutcome(
                operation_id=intent.operation_id,
                server_id=intent.server_id,
                manifest_version=intent.manifest_version,
                db_status=db_res.status,
                host_receipt_outcome="ready",
                resolved_outcome="internal_error",
                needs_reconciliation=True,
                install_started=False,
            )

        if validation.effective_outcome in ("failed_clean", "failed_residual"):
            self._safe_update_intent_status(intent.operation_id, validation.effective_outcome)
            return PostRestartReconciliationOutcome(
                operation_id=intent.operation_id,
                server_id=intent.server_id,
                manifest_version=intent.manifest_version,
                db_status=db_res.status,
                host_receipt_outcome=validation.effective_outcome,
                resolved_outcome="install_failed",
                needs_reconciliation=False,
                install_started=False,
            )

        self._safe_update_intent_status(intent.operation_id, "unknown")
        return PostRestartReconciliationOutcome(
            operation_id=intent.operation_id,
            server_id=intent.server_id,
            manifest_version=intent.manifest_version,
            db_status=db_res.status,
            host_receipt_outcome="unknown",
            resolved_outcome="internal_error",
            needs_reconciliation=True,
            install_started=False,
        )

    async def compensate_install(
        self,
        *,
        operation_id: str,
        server_id: str,
    ) -> CompensationReceipt | None:
        """Guarded compensation for a specific ``(operation_id, server_id)`` intent.

        Refuses (returns ``None``, ZERO installer calls) whenever:
        - the intent does not match ``server_id``,
        - the intent was already committed or ``server_id`` has been permanently retired, or
        - independent ``reconcile_commit`` observes ``owned_committed``, ``foreign_conflict``
          (e.g. a re-added server now owns the same canonical IP), or ``storage_unavailable``.
        """
        intent = self._servers.get_install_intent(operation_id)
        if intent.server_id != server_id:
            self._safe_add_step(
                scope_kind="operation",
                scope_id=operation_id,
                step="compensate",
                outcome="skipped_intent_mismatch",
                details={"expected_server_id": intent.server_id, "requested_server_id": server_id},
                operation_id=operation_id,
                server_id=server_id,
            )
            return None

        if intent.status == "committed" or self._servers.is_server_id_retired(server_id):
            self._safe_add_step(
                scope_kind="operation",
                scope_id=operation_id,
                step="compensate",
                outcome="skipped_retired_or_committed",
                details={"intent_status": intent.status},
                operation_id=operation_id,
                server_id=server_id,
            )
            return None

        db_res = self._servers.reconcile_commit(
            intent.operation_id,
            intent.server_id,
            conn_ip=intent.ip,
        )
        if db_res.status != "absent" or not db_res.can_compensate:
            self._safe_add_step(
                scope_kind="operation",
                scope_id=operation_id,
                step="compensate",
                outcome=f"skipped_{db_res.status}",
                details={
                    "observed_server_id": db_res.observed_server_id,
                    "observed_operation_id": db_res.observed_operation_id,
                },
                operation_id=operation_id,
                server_id=server_id,
            )
            return None

        credentials = self._servers.get_intent_transport_credentials(intent.operation_id)
        receipt = await self._compensate_host_install(intent=intent, credentials=credentials)
        self._safe_add_step(
            scope_kind="operation",
            scope_id=operation_id,
            step="compensate",
            outcome=receipt.outcome,
            details={
                "residual": list(receipt.residual),
                "detail": receipt.detail,
            },
            operation_id=operation_id,
            server_id=server_id,
            credentials=credentials,
        )
        return receipt


__all__ = [
    "DEFAULT_INSTALL_TIMEOUT_S",
    "DEFAULT_ROLLBACK_TIMEOUT_S",
    "DEFAULT_UNINSTALL_TIMEOUT_S",
    "CommitHook",
    "CompensationOutcome",
    "CompensationReceipt",
    "H04RightsRechecker",
    "InstallCloseReason",
    "InstallCommitCoordinator",
    "InstallEvidenceRecord",
    "InstallFlowOutcome",
    "InstallManifestSpec",
    "InstallReceiptValidationResult",
    "PostRestartReconciliationOutcome",
    "ReceiptOutcome",
    "ReconcilableToolkitInstaller",
    "RequiredSourceSpec",
    "RightsRecheckResult",
    "RightsRechecker",
    "UnsettledCommitTransactionError",
    "build_default_manifest_spec",
    "validate_install_receipt",
]
