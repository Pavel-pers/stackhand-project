"""Pure leaf lifecycle contract types shared between Group H and Group U (zero ``stackhand.app`` imports).

Defines the exact immutable value objects and validators for:
- ``docs/canon/contracts/toolkit-lifecycle.md`` (``InstallReceipt``, ``CompensationReceipt``,
  ``InstallManifestSpec``, ``RequiredSourceSpec``, ``ReceiptOutcome``, ``CompensationOutcome``)
- H14 server cleanup (``ServerRemovalResult``, ``ServerCleanupOutcome``)
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal, Protocol, runtime_checkable

ReceiptOutcome = Literal["ready", "failed_clean", "failed_residual", "unknown"]
CompensationOutcome = Literal["cleaned", "partial", "unknown"]
ServerCleanupOutcome = Literal["cleaned", "partial", "host_unreachable", "failed"]

_VALID_RECEIPT_OUTCOMES = frozenset({"ready", "failed_clean", "failed_residual", "unknown"})
_VALID_COMPENSATION_OUTCOMES = frozenset({"cleaned", "partial", "unknown"})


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
        return {
            "manifest_version": self.manifest_version,
            "supported_tags": list(self.supported_tags),
            "required_sources": [spec.to_dict() for spec in self.required_sources],
        }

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
        return cls(
            manifest_version=manifest_version,
            supported_tags=tuple(str(t) for t in raw_tags),
            required_sources=tuple(RequiredSourceSpec.from_dict(item) for item in raw_sources),
        )


@dataclass(frozen=True)
class InstallReceipt:
    """Typed installer receipt aligned with docs/canon/contracts/toolkit-lifecycle.md."""

    operation_id: str
    server_id: str
    outcome: ReceiptOutcome
    records: tuple[dict[str, Any], ...] = ()
    applied: tuple[str, ...] = ()
    residual: tuple[str, ...] = ()
    failure_step: str | None = None
    warning: str | None = None


@dataclass(frozen=True)
class CompensationReceipt:
    """Result of compensating/rolling back ONLY the resources owned by one failed commit operation."""

    outcome: CompensationOutcome
    residual: tuple[str, ...] = ()
    detail: str = ""

    def __post_init__(self) -> None:
        if self.outcome not in _VALID_COMPENSATION_OUTCOMES:
            raise ValueError(f"Invalid compensation outcome: {self.outcome!r}.")


@dataclass(frozen=True)
class ServerRemovalResult:
    """Outcome of H14 host cleanup during server deletion."""

    host_reachable: bool
    cleanup_outcome: ServerCleanupOutcome
    residual: tuple[str, ...] = ()
    warning: str | None = None


@runtime_checkable
class TransportCredentialsLike(Protocol):
    """Structural protocol satisfied by backend SSH transport credentials (e.g. ``TransportCredentials``)."""

    @property
    def ip(self) -> str: ...

    @property
    def user(self) -> str: ...

    def get_ssh_key(self) -> str: ...


@runtime_checkable
class InstallIntentLike(Protocol):
    """Structural protocol satisfied by persisted install intents (e.g. ``InstallIntent``)."""

    @property
    def operation_id(self) -> str: ...

    @property
    def server_id(self) -> str: ...

    @property
    def manifest_version(self) -> str: ...

    @property
    def tags(self) -> Sequence[str]: ...


@runtime_checkable
class RightsRecheckResultLike(Protocol):
    """Structural protocol satisfied by pre-mutation rights recheck results."""

    @property
    def ok(self) -> bool: ...

    @property
    def detail(self) -> str: ...


@runtime_checkable
class RightsRecheckerLike(Protocol):
    """Structural protocol satisfied by pre-mutation rights recheckers."""

    async def recheck(
        self,
        credentials: Any,
        supported_tags: Sequence[str],
    ) -> RightsRecheckResultLike: ...


__all__ = [
    "CompensationOutcome",
    "CompensationReceipt",
    "InstallIntentLike",
    "InstallManifestSpec",
    "InstallReceipt",
    "ReceiptOutcome",
    "RequiredSourceSpec",
    "RightsRecheckResultLike",
    "RightsRecheckerLike",
    "ServerCleanupOutcome",
    "ServerRemovalResult",
    "TransportCredentialsLike",
]
