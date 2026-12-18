"""Phase O-04 Part 1: Strict offline replay bundle, integrity verifier, and isolation guardrails.

Implements ``docs/plans/O/O-04.md`` (items 1–4, 8, ``04.1``, ``04.4``, ``04.7``),
``docs/plans/O/OSS.md`` (``04a``–``04d``), and ``docs/plans/O/REUSE.md`` (``04.1``, ``04.4``, ``04.7``):

1. Strict multi-file replay bundle (``schema_version == 2``) with BagIt-style single-listing
   SHA-256 + byte-size ``bundle_inventory.json``, independent external ``BundleRegistryAnchor``,
   strict duplicate-key-rejecting JSON parsing (``loads_json_strict``), full-scope ``seq``
   continuity verification before ``target_trace_id`` selection, ``trace_tree.json`` structural
   verification, NULL-preserving ``model_dispatch_validations.json`` checks, clock separation,
   legacy v1/partial inspect-only detection, and 12-axis strict manifest compatibility.
2. Semantic JSON vs raw UTF-8 byte comparator (``compare_json_and_raw_bytes``) and ordered
   step-by-step replay execution comparator (``compare_replay_execution``) halting on the
   first divergence (including key-order byte diffs before consuming the next model response),
   tracking queue overruns / unconsumed leftovers, preserving original verdict independence,
   and self-auditing rendered reports against secret/PII leakage.
3. Zero-external-call ``ReplayIsolationGuard`` lazily patching the 5 live external boundaries
   (Ollama HTTP, Codex judge, AsyncSSH, SystemToolkitInstaller/Remover, OTLP exporter) with
   counters incremented before raising so swallowed exceptions never hide violations, plus
   deterministic finite ``StrictSequenceClock`` and ``StrictReplayIdQueue``.

IMPORTANT IMPORT FIREWALL:
This module intentionally avoids eager top-level imports of ``openinference``, ``phoenix``,
``opentelemetry``, ``markdown_it``, ``stackhand.app``, ``stackhand.eval``,
``stackhand.inference``, ``stackhand.handles``, and ``asyncssh``. Runtime patch targets and
``verify_span_tree`` are imported lazily only when those helpers execute.
"""

from __future__ import annotations

import hashlib
import importlib
import json
import re
from collections import defaultdict
from collections.abc import Iterator, Mapping, Sequence
from contextlib import ExitStack
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from types import MappingProxyType, TracebackType
from typing import Any, Literal, NoReturn, Self, TypeGuard
from unittest.mock import AsyncMock, Mock, patch

from stackhand.observability.contracts import (
    SpanTreeVerificationResult,
    SpanTriple,
    is_replay_sentinel_credentials,
    is_safe_technical_id,
)
from stackhand.observability.pointer import strict_json_equal
from stackhand.observability.safe_log import contains_secret_or_forbidden_material

# ---------------------------------------------------------------------------
# Constants, Literals & Exceptions
# ---------------------------------------------------------------------------

BUNDLE_SCHEMA_VERSION: Literal[2] = 2

STRICT_BUNDLE_REQUIRED_FILES: tuple[str, ...] = (
    "manifest.json",
    "events.json",
    "completeness.json",
    "trace_tree.json",
    "state_snapshots.json",
    "model_dispatch_validations.json",
    "receipts.json",
    "clocks.json",
)
_STRICT_REQUIRED_SET: frozenset[str] = frozenset(STRICT_BUNDLE_REQUIRED_FILES)

INVENTORY_FILENAME: str = "bundle_inventory.json"

ExternalBoundaryKind = Literal[
    "model_http",
    "codex_judge",
    "ssh_connect",
    "toolkit_installer",
    "otlp_exporter",
]
EXTERNAL_BOUNDARY_KINDS: tuple[ExternalBoundaryKind, ...] = (
    "model_http",
    "codex_judge",
    "ssh_connect",
    "toolkit_installer",
    "otlp_exporter",
)

BundleTier = Literal["strict_v2", "legacy_partial", "invalid"]
RawVsSemanticStatus = Literal[
    "exact_match",
    "key_order_or_formatting_diff",
    "semantic_mismatch",
    "invalid_json",
]
DivergenceKind = Literal[
    "none",
    "state_read",
    "state_field",
    "transition",
    "request_body_hash",
    "wire_str_raw_bytes",
    "wire_str_semantic",
    "tool_calls_raw_bytes",
    "tool_calls_semantic",
    "dispatch_validation",
    "final_reply",
    "outcome",
    "step_count_mismatch",
    "queue_overrun",
    "queue_unconsumed",
    "missing_step",
]

_HEX64_RE = re.compile(r"^[0-9a-f]{64}$")

# Protected stand replay bundles legitimately preserve wire_str / raw_ollama_tool_calls_json /
# result_content / fixture_ref, so bundle-level secret scanning targets credentials & SSH keys.
_BUNDLE_FORBIDDEN_SECRET_KEYS: frozenset[str] = frozenset(
    {
        "ssh_key",
        "conn_ssh_key",
        "private_key",
        "ssh_private_key",
        "client_key",
        "phoenix_api_key",
        "api_key",
        "authorization",
        "password",
        "passwd",
        "passphrase",
        "ssh_passphrase",
        "secret",
        "bearer_token",
        "access_token",
        "auth_token",
    }
)
_BUNDLE_FORBIDDEN_KEY_SUBSTRINGS: tuple[str, ...] = (
    "ssh_key",
    "private_key",
    "api_key",
    "phoenix_api_key",
    "password",
    "passphrase",
    "authorization",
)
_PEM_OR_OPENSSH_RE = re.compile(
    r"-----BEGIN [A-Z0-9 ]*(?:PRIVATE|OPENSSH) KEY-----|"
    r"-----END [A-Z0-9 ]*(?:PRIVATE|OPENSSH) KEY-----|"
    r"OPENSSH PRIVATE KEY",
    re.IGNORECASE,
)
_SSH_PUBLIC_KEY_RE = re.compile(r"\b(?:ssh-rsa|ssh-ed25519|ecdsa-sha2-nistp\d+)\s+[A-Za-z0-9+/=]{16,}")
_AUTH_SCHEME_RE = re.compile(r"\b(?:bearer|basic)\s+[A-Za-z0-9._~+/=-]{6,}", re.IGNORECASE)

_NO_REPLY_FAILURE_KINDS: frozenset[str] = frozenset(
    {"network", "timeout", "transport", "transport_error", "cancelled", "not_sent", "preflight_rejected"}
)


class ReplayBundleError(ValueError):
    """Base error raised for malformed or invalid offline replay bundles."""


class DuplicateJsonKeyError(ReplayBundleError):
    """Raised when a JSON object contains duplicate keys at any nesting depth."""

    def __init__(self, *, key: str, source: str = "<json>") -> None:
        self.key = key
        self.source = source
        super().__init__(f"Duplicate JSON key {key!r} detected in {source}.")


class ClientBundleExportForbiddenError(ReplayBundleError, PermissionError):
    """Raised when attempting to export or verify a ``env='client'`` replay bundle."""


class BundleSecretLeakError(ReplayBundleError):
    """Raised when SSH keys, PEM blocks, or secret credentials are detected in bundle/report data."""


class ExternalBoundaryViolationError(RuntimeError):
    """Raised immediately when offline replay attempts to cross a forbidden live boundary."""

    def __init__(
        self,
        *,
        boundary: ExternalBoundaryKind,
        attempt_count: int,
        target: str = "",
    ) -> None:
        self.boundary: ExternalBoundaryKind = boundary
        self.attempt_count: int = int(attempt_count)
        self.target: str = target
        msg = (
            f"Offline replay blocked forbidden external call on boundary={boundary!r} "
            f"(attempt_count={self.attempt_count})."
        )
        super().__init__(msg)


class ReplayClockExhaustedError(RuntimeError):
    """Raised when a deterministic ``StrictSequenceClock`` has no remaining recorded ticks."""


class ReplayIdQueueExhaustedError(RuntimeError):
    """Raised when a deterministic ``StrictReplayIdQueue`` has no remaining recorded IDs."""


class ReplayIdPurposeMismatchError(ReplayBundleError):
    """Raised when a caller requests an ID with a purpose mismatching ``StrictReplayIdQueue``."""


class ReplayQueueUnconsumedError(ReplayBundleError):
    """Raised when a deterministic replay queue finishes with unconsumed leftover entries."""


# ---------------------------------------------------------------------------
# Strict JSON Parsing, Canonical Encoding & Secret Defense
# ---------------------------------------------------------------------------


def _reject_json_constant(token: str) -> NoReturn:
    raise ReplayBundleError(f"Non-standard JSON constant {token!r} is forbidden.")


def loads_json_strict(raw_text: str | bytes, *, source_name: str = "<json>") -> Any:
    """Parse UTF-8 JSON strictly, rejecting duplicate object keys at any nesting depth and NaN/Infinity."""
    if isinstance(raw_text, (bytes, bytearray)):
        try:
            text = bytes(raw_text).decode("utf-8")
        except UnicodeDecodeError as exc:
            raise ReplayBundleError(f"Invalid UTF-8 bytes in {source_name}.") from exc
    elif isinstance(raw_text, str):
        text = raw_text
    else:
        raise TypeError(f"loads_json_strict expects str or bytes, got {type(raw_text).__name__}.")

    def _no_duplicate_keys_hook(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        obj: dict[str, Any] = {}
        for key, value in pairs:
            if key in obj:
                raise DuplicateJsonKeyError(key=key, source=source_name)
            obj[key] = value
        return obj

    try:
        return json.loads(
            text,
            object_pairs_hook=_no_duplicate_keys_hook,
            parse_constant=_reject_json_constant,
        )
    except DuplicateJsonKeyError:
        raise
    except ReplayBundleError:
        raise
    except ValueError as exc:
        raise ReplayBundleError(f"Invalid JSON in {source_name}: {exc}") from exc


def _canonical_json_bytes(payload: Any) -> bytes:
    """Encode ``payload`` deterministically as UTF-8 JSON while preserving exact embedded string values."""
    try:
        serialized = json.dumps(
            payload,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        )
    except (TypeError, ValueError) as exc:
        raise ReplayBundleError(f"Payload cannot be canonically serialized to JSON: {exc}") from exc
    return (serialized + "\n").encode("utf-8")


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _is_bundle_forbidden_secret_key(key: Any) -> bool:
    if not isinstance(key, str):
        return False
    norm = key.strip().lower().replace("-", "_").replace(".", "_")
    if norm in _BUNDLE_FORBIDDEN_SECRET_KEYS:
        return True
    return any(sub in norm for sub in _BUNDLE_FORBIDDEN_KEY_SUBSTRINGS)


def _string_has_bundle_secret(text: str, *, raw_secrets: Sequence[str] = ()) -> bool:
    if _PEM_OR_OPENSSH_RE.search(text):
        return True
    if _SSH_PUBLIC_KEY_RE.search(text):
        return True
    if _AUTH_SCHEME_RE.search(text):
        return True
    for raw_secret in raw_secrets:
        if not isinstance(raw_secret, str) or not raw_secret:
            continue
        if len(raw_secret) >= 8 and raw_secret in text:
            return True
        stripped = raw_secret.strip()
        if len(stripped) >= 8 and stripped in text:
            return True
        for line in raw_secret.splitlines():
            frag = line.strip()
            if len(frag) >= 8 and frag in text:
                return True
    return False


def _find_bundle_secret_violation(
    value: Any,
    *,
    path: str = "$",
    raw_secrets: Sequence[str] = (),
) -> str | None:
    """Recursively scan stand replay bundle payloads for SSH keys, PEM blocks, and secret credentials."""
    if value is None or isinstance(value, (bool, int, float)):
        return None
    if is_replay_sentinel_credentials(value):
        return None
    cls_name = type(value).__name__
    if cls_name in ("SecretStr", "SecretBytes", "TransportCredentials") or hasattr(value, "get_secret_value"):
        return f"secret_object:{path}"
    if isinstance(value, str):
        if _string_has_bundle_secret(value, raw_secrets=raw_secrets):
            return f"secret_value:{path}"
        return None
    if isinstance(value, (bytes, bytearray)):
        decoded = bytes(value).decode("utf-8", errors="replace")
        if _string_has_bundle_secret(decoded, raw_secrets=raw_secrets):
            return f"secret_bytes:{path}"
        return None
    if isinstance(value, Mapping):
        for k, v in value.items():
            if _is_bundle_forbidden_secret_key(k):
                return f"forbidden_secret_key:{path}.{k}"
            if isinstance(k, str) and _string_has_bundle_secret(k, raw_secrets=raw_secrets):
                return f"secret_key_text:{path}"
            found = _find_bundle_secret_violation(v, path=f"{path}.{k}", raw_secrets=raw_secrets)
            if found is not None:
                return found
        return None
    if isinstance(value, Sequence):
        for idx, item in enumerate(value):
            found = _find_bundle_secret_violation(item, path=f"{path}[{idx}]", raw_secrets=raw_secrets)
            if found is not None:
                return found
        return None
    return None


def _assert_no_bundle_secrets(
    value: Any,
    *,
    label: str = "$",
    raw_secrets: Sequence[str] = (),
) -> None:
    violation = _find_bundle_secret_violation(value, path=label, raw_secrets=raw_secrets)
    if violation is not None:
        raise BundleSecretLeakError(
            f"Forbidden secret or SSH credential material detected in replay bundle ({violation})."
        )


def _deep_freeze_json(value: Any) -> Any:
    """Convert JSON-compatible containers into immutable Python copies for safe verification returns."""
    if isinstance(value, Mapping):
        return MappingProxyType({str(k): _deep_freeze_json(v) for k, v in value.items()})
    if isinstance(value, list):
        return tuple(_deep_freeze_json(item) for item in value)
    return value


def _to_plain_json(value: Any) -> Any:
    """Convert MappingProxyType / tuple trees back into plain JSON-serializable dicts & lists."""
    if isinstance(value, Mapping):
        return {str(k): _to_plain_json(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_to_plain_json(item) for item in value]
    return value


def _is_strict_int(value: Any) -> TypeGuard[int]:
    return type(value) is int


def _is_valid_hex64(value: Any) -> TypeGuard[str]:
    return isinstance(value, str) and bool(_HEX64_RE.fullmatch(value))


def _as_mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


# ---------------------------------------------------------------------------
# Manifest Compatibility Checking (O-04 item 4 / O-04-T06)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ManifestFieldMismatch:
    """Single manifest compatibility discrepancy between original bundle and replay runtime."""

    field: str
    expected: Any
    actual: Any
    reason: Literal["value_mismatch", "type_mismatch", "missing_in_expected", "missing_in_actual"]


@dataclass(frozen=True)
class ManifestCompatibilityResult:
    """Strict 12-axis compatibility result comparing bundle manifest against runtime conditions."""

    compatible: bool
    incompatible_fields: tuple[str, ...]
    incompatible_axes: tuple[str, ...]
    mismatches: tuple[ManifestFieldMismatch, ...]
    stochastic_sampling: bool
    note: str


def _first_present(sources: Sequence[Mapping[str, Any]], keys: Sequence[str]) -> tuple[bool, Any]:
    for src in sources:
        for key in keys:
            if key in src and src[key] is not None:
                return True, src[key]
    return False, None


def _extract_manifest_axes(raw: Mapping[str, Any]) -> dict[str, Any]:
    """Normalize flat v2, U ``ManifestIdentity`` (``build.*``), and E16 nested manifest layouts."""
    build = _as_mapping(raw.get("build"))
    model = _as_mapping(raw.get("model"))
    judge = _as_mapping(raw.get("judge"))
    build_judge = _as_mapping(build.get("judge_config"))

    axes: dict[str, Any] = {}

    _, axes["graph_revision"] = _first_present((raw, build), ("graph_revision", "git_revision"))
    _, axes["dataset_version"] = _first_present((raw, build), ("dataset_version",))
    _, axes["dataset_hash"] = _first_present((raw, build), ("dataset_hash",))
    _, axes["model_name"] = _first_present((raw, build, model), ("model_name", "name"))
    _, axes["model_hash"] = _first_present(
        (raw, build, model),
        (
            "model_hash",
            "runtime_tag_digest",
            "model_digest",
            "verified_gguf_sha256",
            "expected_gguf_sha256",
            "gguf_sha256",
        ),
    )
    _, axes["ollama_version"] = _first_present((raw, build, model), ("ollama_version",))
    _, axes["modelfile_hash"] = _first_present((raw, build, model), ("modelfile_hash", "modelfile_sha256"))
    _, axes["sampling_params"] = _first_present((raw, build, model), ("sampling_params", "parameters"))
    _, axes["prompt_hashes"] = _first_present((raw, build), ("prompt_hashes", "role_prompt_hashes"))
    _, axes["stand_image_ids"] = _first_present((raw, build), ("stand_image_ids", "sandbox_images"))
    _, axes["judge_version"] = _first_present(
        (raw, judge, build_judge),
        ("judge_version", "codex_cli_version", "version"),
    )
    _, axes["judge_rubric_hashes"] = _first_present(
        (raw, judge, build_judge),
        ("judge_rubric_hashes", "rubric_hashes"),
    )
    return axes


def _mismatch_reason(expected: Any, actual: Any) -> Literal["value_mismatch", "type_mismatch"]:
    if type(expected) is not type(actual):
        return "type_mismatch"
    if (
        isinstance(expected, Mapping)
        and isinstance(actual, Mapping)
        and expected.keys() == actual.keys()
        and any(type(expected[k]) is not type(actual[k]) for k in expected)
    ):
        return "type_mismatch"
    return "value_mismatch"


def check_manifest_compatibility(
    expected_manifest: Mapping[str, Any],
    runtime_manifest: Mapping[str, Any],
) -> ManifestCompatibilityResult:
    """Compare bundle manifest against replay runtime manifest across all 12 compatibility axes.

    Uses ``strict_json_equal`` so JSON type drift (e.g. ``0`` vs ``False``, ``11`` vs ``11.0``)
    in ``sampling_params`` or nested maps is explicitly detected and reported.
    """
    exp_axes = _extract_manifest_axes(expected_manifest)
    act_axes = _extract_manifest_axes(runtime_manifest)

    ordered_axes: tuple[str, ...] = (
        "graph_revision",
        "dataset_version",
        "dataset_hash",
        "model_name",
        "model_hash",
        "ollama_version",
        "modelfile_hash",
        "sampling_params",
        "prompt_hashes",
        "stand_image_ids",
        "judge_version",
        "judge_rubric_hashes",
    )
    mapping_axes: frozenset[str] = frozenset(
        {"sampling_params", "prompt_hashes", "stand_image_ids", "judge_rubric_hashes"}
    )

    mismatches: list[ManifestFieldMismatch] = []
    incompatible_axes_list: list[str] = []

    for axis in ordered_axes:
        exp_val = _to_plain_json(exp_axes[axis])
        act_val = _to_plain_json(act_axes[axis])
        if exp_val is None and act_val is None:
            continue
        if axis in mapping_axes and isinstance(exp_val, dict) and isinstance(act_val, dict):
            axis_had_diff = False
            for subkey in sorted(set(exp_val.keys()) | set(act_val.keys())):
                in_exp = subkey in exp_val
                in_act = subkey in act_val
                if not in_exp:
                    mismatches.append(
                        ManifestFieldMismatch(
                            field=f"{axis}.{subkey}",
                            expected=None,
                            actual=act_val[subkey],
                            reason="missing_in_expected",
                        )
                    )
                    axis_had_diff = True
                elif not in_act:
                    mismatches.append(
                        ManifestFieldMismatch(
                            field=f"{axis}.{subkey}",
                            expected=exp_val[subkey],
                            actual=None,
                            reason="missing_in_actual",
                        )
                    )
                    axis_had_diff = True
                elif not strict_json_equal(exp_val[subkey], act_val[subkey]):
                    mismatches.append(
                        ManifestFieldMismatch(
                            field=f"{axis}.{subkey}",
                            expected=exp_val[subkey],
                            actual=act_val[subkey],
                            reason=_mismatch_reason(exp_val[subkey], act_val[subkey]),
                        )
                    )
                    axis_had_diff = True
            if axis_had_diff:
                incompatible_axes_list.append(axis)
        else:
            if exp_val is None:
                mismatches.append(
                    ManifestFieldMismatch(
                        field=axis,
                        expected=None,
                        actual=act_val,
                        reason="missing_in_expected",
                    )
                )
                incompatible_axes_list.append(axis)
            elif act_val is None:
                mismatches.append(
                    ManifestFieldMismatch(
                        field=axis,
                        expected=exp_val,
                        actual=None,
                        reason="missing_in_actual",
                    )
                )
                incompatible_axes_list.append(axis)
            elif not strict_json_equal(exp_val, act_val):
                mismatches.append(
                    ManifestFieldMismatch(
                        field=axis,
                        expected=exp_val,
                        actual=act_val,
                        reason=_mismatch_reason(exp_val, act_val),
                    )
                )
                incompatible_axes_list.append(axis)

    temp_val: float | None = None
    rt_sampling = act_axes.get("sampling_params")
    if isinstance(rt_sampling, Mapping):
        raw_t = rt_sampling.get("temperature")
        if isinstance(raw_t, (int, float)) and not isinstance(raw_t, bool):
            temp_val = float(raw_t)
    stochastic = temp_val is not None and temp_val > 0.0

    incompatible_fields = tuple(m.field for m in mismatches)
    incompatible_axes = tuple(incompatible_axes_list)
    if not mismatches:
        note = (
            "Manifests match across all verified axes (stochastic sampling temperature > 0)."
            if stochastic
            else "Manifests match exactly across all verified axes."
        )
    else:
        note = f"Incompatible manifest field(s) ({len(mismatches)}): " + ", ".join(incompatible_fields) + "."
    return ManifestCompatibilityResult(
        compatible=not mismatches,
        incompatible_fields=incompatible_fields,
        incompatible_axes=incompatible_axes,
        mismatches=tuple(mismatches),
        stochastic_sampling=stochastic,
        note=note,
    )


# ---------------------------------------------------------------------------
# Multi-File Bundle Writer, Directory Digest, Immutability & Registry Anchor
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class BundleInventoryEntry:
    """Single file entry in ``bundle_inventory.json`` (BagIt-style strict single listing)."""

    path: str
    sha256: str
    size_bytes: int


@dataclass(frozen=True)
class BundleWriteResult:
    """Summary returned by ``write_strict_replay_bundle`` including independent anchor hash."""

    bundle_dir: Path
    bundle_id: str
    schema_version: int
    inventory_path: Path
    inventory_sha256: str
    file_entries: tuple[BundleInventoryEntry, ...]


@dataclass(frozen=True)
class BundleImmutabilityResult:
    """Result comparing pre-replay and post-replay bundle directory SHA-256 digests."""

    unchanged: bool
    added_files: tuple[str, ...]
    removed_files: tuple[str, ...]
    modified_files: tuple[str, ...]


class BundleRegistryAnchor:
    """Immutable external registry mapping ``bundle_id``/``trace_id`` to expected ``inventory_sha256``.

    Stored outside the bundle directory so tampering a bundle file AND recomputing its local
    ``bundle_inventory.json`` is always caught by comparing against the independent anchor hash.
    """

    def __init__(self, anchors: Mapping[str, str] | None = None) -> None:
        cleaned: dict[str, str] = {}
        if anchors is not None:
            for key, digest in anchors.items():
                if not isinstance(key, str) or not key.strip():
                    raise ReplayBundleError("BundleRegistryAnchor keys must be non-empty strings.")
                if not _is_valid_hex64(digest):
                    raise ReplayBundleError(
                        f"BundleRegistryAnchor digest for {key!r} must be 64 lowercase hex chars."
                    )
                cleaned[key.strip()] = digest
        self._entries: Mapping[str, str] = MappingProxyType(dict(sorted(cleaned.items())))

    @property
    def entries(self) -> Mapping[str, str]:
        return self._entries

    def get(self, key: str) -> str | None:
        return self._entries.get(key)

    def __contains__(self, key: object) -> bool:
        return key in self._entries

    def __getitem__(self, key: str) -> str:
        return self._entries[key]

    def __len__(self) -> int:
        return len(self._entries)

    def __iter__(self) -> Iterator[str]:
        return iter(self._entries)

    def with_anchor(self, key: str, inventory_sha256: str) -> BundleRegistryAnchor:
        """Return a new ``BundleRegistryAnchor`` with ``key -> inventory_sha256`` registered."""
        updated = dict(self._entries)
        updated[key] = inventory_sha256
        return BundleRegistryAnchor(updated)

    def verify(self, key: str, actual_inventory_sha256: str) -> bool:
        """Return True iff ``key`` is anchored and matches ``actual_inventory_sha256`` exactly."""
        expected = self._entries.get(key)
        return expected is not None and expected == actual_inventory_sha256

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": BUNDLE_SCHEMA_VERSION,
            "hash_algorithm": "sha256",
            "anchors": dict(self._entries),
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> BundleRegistryAnchor:
        if not isinstance(data, Mapping):
            raise ReplayBundleError("BundleRegistryAnchor payload must be a JSON object.")
        if data.get("hash_algorithm", "sha256") != "sha256":
            raise ReplayBundleError("BundleRegistryAnchor only supports hash_algorithm='sha256'.")
        raw_anchors = data.get("anchors")
        if not isinstance(raw_anchors, Mapping):
            raise ReplayBundleError("BundleRegistryAnchor requires an 'anchors' object.")
        return cls(raw_anchors)

    def save(self, path: str | Path) -> Path:
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(_canonical_json_bytes(self.to_dict()))
        return target

    @classmethod
    def load(cls, path: str | Path) -> BundleRegistryAnchor:
        target = Path(path)
        raw_bytes = target.read_bytes()
        parsed = loads_json_strict(raw_bytes, source_name=target.name)
        return cls.from_dict(parsed)


def compute_bundle_directory_digest(bundle_dir: str | Path) -> dict[str, str]:
    """Compute a sorted relative-POSIX-path -> SHA-256 hex mapping for every file in ``bundle_dir``."""
    root = Path(bundle_dir)
    if not root.is_dir():
        raise FileNotFoundError(f"Bundle directory does not exist: {root}")
    paths: list[tuple[str, Path]] = []
    for entry in root.rglob("*"):
        if entry.is_file():
            rel = entry.relative_to(root).as_posix()
            paths.append((rel, entry))
    paths.sort(key=lambda pair: pair[0].encode("utf-8"))
    return {rel: _sha256_bytes(file_path.read_bytes()) for rel, file_path in paths}


def verify_bundle_immutability(
    before_digest: Mapping[str, str],
    after_digest: Mapping[str, str],
) -> BundleImmutabilityResult:
    """Verify that replay left all original bundle files untouched (zero adds/removes/edits)."""
    before_keys = set(before_digest.keys())
    after_keys = set(after_digest.keys())
    added = tuple(sorted(after_keys - before_keys))
    removed = tuple(sorted(before_keys - after_keys))
    modified = tuple(sorted(k for k in (before_keys & after_keys) if before_digest[k] != after_digest[k]))
    return BundleImmutabilityResult(
        unchanged=not (added or removed or modified),
        added_files=added,
        removed_files=removed,
        modified_files=modified,
    )


def write_strict_replay_bundle(
    bundle_dir: str | Path,
    *,
    manifest: Mapping[str, Any],
    events: Sequence[Mapping[str, Any]],
    completeness: Mapping[str, Any],
    trace_tree: Mapping[str, Any],
    state_snapshots: Sequence[Mapping[str, Any]],
    model_dispatch_validations: Sequence[Mapping[str, Any]],
    receipts: Sequence[Mapping[str, Any]] = (),
    clocks: Mapping[str, Any],
    bundle_id: str | None = None,
    raw_secrets: Sequence[str] = (),
    overwrite: bool = False,
) -> BundleWriteResult:
    """Write a strict v2 8-file offline replay bundle plus single-listing ``bundle_inventory.json``.

    Enforces pre-write fail-closed guards:
    - Refuses ``env == 'client'`` in manifest, completeness, or any event (``ClientBundleExportForbiddenError``).
    - Scans all payloads for SSH keys, PEM blocks, Bearer tokens, and secret keys (``BundleSecretLeakError``).
    - Preserves exact embedded strings (``wire_str``, ``raw_ollama_tool_calls_json``) verbatim.
    - Returns ``inventory_sha256`` for external anchoring in ``BundleRegistryAnchor``.
    """
    manifest_dict = _to_plain_json(manifest)
    completeness_dict = _to_plain_json(completeness)
    trace_tree_dict = _to_plain_json(trace_tree)
    clocks_dict = _to_plain_json(clocks)
    events_list = [_to_plain_json(ev) for ev in events]
    snapshots_list = [_to_plain_json(snap) for snap in state_snapshots]
    validations_list = [_to_plain_json(row) for row in model_dispatch_validations]
    receipts_list = [_to_plain_json(rcpt) for rcpt in receipts]

    # 1. Hard client-environment guard BEFORE touching disk.
    manifest_env = manifest_dict.get("env")
    completeness_env = completeness_dict.get("env", manifest_env)
    if manifest_env == "client" or completeness_env == "client":
        raise ClientBundleExportForbiddenError(
            "Exporting an env='client' replay bundle is strictly forbidden."
        )
    for idx, ev in enumerate(events_list):
        if isinstance(ev, Mapping) and ev.get("env") == "client":
            raise ClientBundleExportForbiddenError(
                f"Refusing to export replay bundle containing env='client' event at index {idx}."
            )
    if manifest_env != "eval":
        raise ReplayBundleError(
            f"Strict replay bundle requires manifest.env == 'eval', got {manifest_env!r}."
        )
    if completeness_env != "eval":
        raise ReplayBundleError(
            f"Strict replay bundle requires completeness.env == 'eval', got {completeness_env!r}."
        )

    # Validate / stamp schema_version == 2.
    existing_schema = manifest_dict.get("schema_version")
    if existing_schema is not None and (
        not _is_strict_int(existing_schema) or existing_schema != BUNDLE_SCHEMA_VERSION
    ):
        raise ReplayBundleError(
            f"Strict replay bundle requires schema_version={BUNDLE_SCHEMA_VERSION}, got {existing_schema!r}."
        )
    manifest_dict["schema_version"] = BUNDLE_SCHEMA_VERSION
    completeness_dict.setdefault("env", "eval")

    resolved_bundle_id = (
        bundle_id or str(manifest_dict.get("bundle_id") or manifest_dict.get("run_id") or "").strip()
    )
    if not resolved_bundle_id:
        raise ReplayBundleError(
            "Strict replay bundle requires a non-empty bundle_id (or manifest['bundle_id'/'run_id'])."
        )
    manifest_dict.setdefault("bundle_id", resolved_bundle_id)

    payload_map: dict[str, Any] = {
        "manifest.json": manifest_dict,
        "events.json": events_list,
        "completeness.json": completeness_dict,
        "trace_tree.json": trace_tree_dict,
        "state_snapshots.json": snapshots_list,
        "model_dispatch_validations.json": validations_list,
        "receipts.json": receipts_list,
        "clocks.json": clocks_dict,
    }

    # 2. Pre-write secret / SSH key scan across ALL 8 files.
    for fname, payload in payload_map.items():
        _assert_no_bundle_secrets(payload, label=fname, raw_secrets=raw_secrets)

    # 3. Pre-serialize all 8 files in memory so serialization errors leave zero partial writes.
    encoded_files: dict[str, bytes] = {
        fname: _canonical_json_bytes(payload_map[fname])
        for fname in sorted(STRICT_BUNDLE_REQUIRED_FILES, key=lambda p: p.encode("utf-8"))
    }

    entries: list[BundleInventoryEntry] = []
    for fname, raw_bytes in encoded_files.items():
        entries.append(
            BundleInventoryEntry(
                path=fname,
                sha256=_sha256_bytes(raw_bytes),
                size_bytes=len(raw_bytes),
            )
        )

    inventory_payload = {
        "schema_version": BUNDLE_SCHEMA_VERSION,
        "bundle_id": resolved_bundle_id,
        "env": "eval",
        "hash_algorithm": "sha256",
        "files": [
            {"path": entry.path, "sha256": entry.sha256, "size_bytes": entry.size_bytes} for entry in entries
        ],
    }
    inventory_bytes = _canonical_json_bytes(inventory_payload)
    inventory_sha256 = _sha256_bytes(inventory_bytes)

    target_dir = Path(bundle_dir)
    if target_dir.exists():
        if not target_dir.is_dir():
            raise ReplayBundleError(f"Bundle target path is not a directory: {target_dir}")
        if any(target_dir.iterdir()) and not overwrite:
            raise FileExistsError(
                f"Bundle directory {target_dir} is non-empty; pass overwrite=True to replace."
            )
    else:
        target_dir.mkdir(parents=True, exist_ok=True)

    for fname, raw_bytes in encoded_files.items():
        (target_dir / fname).write_bytes(raw_bytes)
    inventory_path = target_dir / INVENTORY_FILENAME
    inventory_path.write_bytes(inventory_bytes)

    return BundleWriteResult(
        bundle_dir=target_dir,
        bundle_id=resolved_bundle_id,
        schema_version=BUNDLE_SCHEMA_VERSION,
        inventory_path=inventory_path,
        inventory_sha256=inventory_sha256,
        file_entries=tuple(entries),
    )


# ---------------------------------------------------------------------------
# Strict Bundle Loader & Pre-Graph Verifier (04.1 / O-04 items 1–4 / T06, T08)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ClockSnapshotMetadata:
    """Separated scenario clock ticks vs original wall/monotonic timing measurements (O-04 item 3)."""

    scenario_ticks: tuple[Mapping[str, Any], ...]
    observed_at_utc: str | None
    duration_ns: int | None
    wait_ns: int | None
    minimal_e2e_ns: int | None
    clock_source: str | None
    raw_clocks: Mapping[str, Any]


@dataclass(frozen=True)
class DispatchValidationIssue:
    """Missing, conflicting, or malformed ``model_dispatch_validations`` record."""

    code: Literal[
        "missing_mandatory_validation",
        "conflicting_validation",
        "invalid_nullable_flag",
        "unlinked_event",
    ]
    scope_kind: str
    scope_id: str
    model_call_id: str
    detail: str


@dataclass(frozen=True)
class BundleVerificationIssue:
    """Structured pre-graph verification failure entry."""

    code: str
    file: str | None = None
    detail: str = ""


@dataclass(frozen=True)
class VerifiedReplayBundle:
    """Verified immutable v2 offline replay bundle approved for graph replay."""

    bundle_dir: Path
    schema_version: int
    bundle_id: str
    inventory_sha256: str
    target_trace_id: str | None
    manifest: Mapping[str, Any]
    events: tuple[Mapping[str, Any], ...]
    target_events: tuple[Mapping[str, Any], ...]
    completeness: Mapping[str, Any]
    trace_tree: Mapping[str, Any]
    state_snapshots: tuple[Mapping[str, Any], ...]
    model_dispatch_validations: tuple[Mapping[str, Any], ...]
    receipts: tuple[Mapping[str, Any], ...]
    clocks: ClockSnapshotMetadata
    directory_digest: Mapping[str, str]


@dataclass(frozen=True)
class BundleVerificationResult:
    """Comprehensive pre-graph verification verdict for a replay bundle directory."""

    ok: bool
    full_replay_verified: bool
    bundle_tier: BundleTier
    inspect_only: bool
    bundle: VerifiedReplayBundle | None
    inventory_sha256: str | None
    missing_files: tuple[str, ...]
    extra_files: tuple[str, ...]
    checksum_mismatches: tuple[str, ...]
    errors: tuple[str, ...]
    error_codes: tuple[str, ...]
    issues: tuple[BundleVerificationIssue, ...]
    manifest_compatibility: ManifestCompatibilityResult | None
    span_tree_verification: SpanTreeVerificationResult | None
    dispatch_validation_issues: tuple[DispatchValidationIssue, ...]
    dispatch_validation_complete: bool
    directory_digest: Mapping[str, str]


def _normalize_trace_tree_map(trace_tree_obj: Any) -> dict[str, Mapping[str, Any]] | None:
    """Normalize ``trace_tree.json`` into ``{trace_id: trace_entry}``."""
    if not isinstance(trace_tree_obj, Mapping):
        return None
    if isinstance(trace_tree_obj.get("traces"), list):
        out: dict[str, Mapping[str, Any]] = {}
        for item in trace_tree_obj["traces"]:
            if not isinstance(item, Mapping):
                return None
            tid = item.get("trace_id")
            if not isinstance(tid, str) or not tid.strip():
                return None
            if tid in out:
                return None
            out[tid] = item
        return out
    if isinstance(trace_tree_obj.get("trace_id"), str) and trace_tree_obj["trace_id"].strip():
        return {trace_tree_obj["trace_id"]: trace_tree_obj}
    return None


def _is_received_model_reply_event(event: Mapping[str, Any]) -> bool:
    """Return True iff ``event`` represents a received model reply requiring dispatch validation."""
    kind = event.get("kind")
    if kind not in ("model.finished", "model.reply", "model.response"):
        return False
    payload = _as_mapping(event.get("payload"))
    if payload.get("reply_received") is False or payload.get("has_reply") is False:
        return False
    if event.get("reply_received") is False or event.get("has_reply") is False:
        return False
    for key in ("outcome", "status", "failure_kind", "error_kind"):
        raw_val = payload.get(key, event.get(key))
        if isinstance(raw_val, str) and raw_val.strip().lower() in _NO_REPLY_FAILURE_KINDS:
            return False
    return True


def _extract_model_call_id(event: Mapping[str, Any]) -> str | None:
    top = event.get("model_call_id")
    if isinstance(top, str) and top.strip():
        return top.strip()
    payload = event.get("payload")
    if isinstance(payload, Mapping):
        nested = payload.get("model_call_id")
        if isinstance(nested, str) and nested.strip():
            return nested.strip()
    return None


def _extract_event_trace_id(event: Mapping[str, Any]) -> str | None:
    top = event.get("trace_id")
    if isinstance(top, str) and top.strip():
        return top.strip()
    payload = event.get("payload")
    if isinstance(payload, Mapping):
        nested = payload.get("trace_id")
        if isinstance(nested, str) and nested.strip():
            return nested.strip()
    return None


def _extract_event_parent_call_id(event: Mapping[str, Any]) -> str | None:
    top = event.get("parent_call_id")
    if isinstance(top, str) and top.strip():
        return top.strip()
    payload = event.get("payload")
    if isinstance(payload, Mapping):
        nested = payload.get("parent_call_id")
        if isinstance(nested, str) and nested.strip():
            return nested.strip()
    return None


def _parse_and_validate_clocks(
    clocks_obj: Any,
    issues: list[BundleVerificationIssue],
) -> ClockSnapshotMetadata | None:
    if not isinstance(clocks_obj, Mapping):
        issues.append(
            BundleVerificationIssue(
                code="invalid_clocks_schema",
                file="clocks.json",
                detail="clocks.json must be a JSON object.",
            )
        )
        return None

    raw_ticks = clocks_obj.get("scenario_ticks")
    if not isinstance(raw_ticks, list):
        issues.append(
            BundleVerificationIssue(
                code="invalid_clocks_schema",
                file="clocks.json",
                detail="clocks.json must contain a 'scenario_ticks' list.",
            )
        )
        return None

    ticks: list[Mapping[str, Any]] = []
    for idx, tick in enumerate(raw_ticks):
        if not isinstance(tick, Mapping):
            issues.append(
                BundleVerificationIssue(
                    code="invalid_clocks_schema",
                    file="clocks.json",
                    detail=f"scenario_ticks[{idx}] must be an object with 'ts' and 'source'.",
                )
            )
            continue
        ts_val = tick.get("ts")
        src_val = tick.get("source", tick.get("clock_source"))
        if not isinstance(ts_val, str) or not ts_val.strip():
            issues.append(
                BundleVerificationIssue(
                    code="invalid_clocks_schema",
                    file="clocks.json",
                    detail=f"scenario_ticks[{idx}].ts must be a non-empty ISO timestamp string.",
                )
            )
        if not isinstance(src_val, str) or not src_val.strip():
            issues.append(
                BundleVerificationIssue(
                    code="invalid_clocks_schema",
                    file="clocks.json",
                    detail=f"scenario_ticks[{idx}].source must be a non-empty clock source.",
                )
            )
        ticks.append(_deep_freeze_json(tick))

    orig_timing: Mapping[str, Any] = (
        clocks_obj["original_timing"]
        if isinstance(clocks_obj.get("original_timing"), Mapping)
        else clocks_obj
    )

    observed_at_utc = orig_timing.get("observed_at_utc")
    if observed_at_utc is not None and not isinstance(observed_at_utc, str):
        issues.append(
            BundleVerificationIssue(
                code="invalid_clocks_schema",
                file="clocks.json",
                detail="observed_at_utc must be a string or null.",
            )
        )
        observed_at_utc = None

    ns_values: dict[str, int | None] = {}
    for ns_field in ("duration_ns", "wait_ns", "minimal_e2e_ns"):
        raw_ns = orig_timing.get(ns_field)
        if raw_ns is None:
            ns_values[ns_field] = None
        elif _is_strict_int(raw_ns) and raw_ns >= 0:
            ns_values[ns_field] = raw_ns
        else:
            issues.append(
                BundleVerificationIssue(
                    code="invalid_clocks_schema",
                    file="clocks.json",
                    detail=f"{ns_field} must be a non-negative integer or null.",
                )
            )
            ns_values[ns_field] = None

    raw_source = clocks_obj.get("clock_source")
    clock_source = raw_source if isinstance(raw_source, str) else None
    return ClockSnapshotMetadata(
        scenario_ticks=tuple(ticks),
        observed_at_utc=observed_at_utc,
        duration_ns=ns_values["duration_ns"],
        wait_ns=ns_values["wait_ns"],
        minimal_e2e_ns=ns_values["minimal_e2e_ns"],
        clock_source=clock_source,
        raw_clocks=_deep_freeze_json(clocks_obj),
    )


def _check_legacy_partial_bundle(
    root: Path,
    actual_disk_files: set[str],
    dir_digest: dict[str, str],
    *,
    allow_legacy_partial: bool,
    raw_secrets: Sequence[str],
) -> BundleVerificationResult | None:
    """Detect legacy v1 / partial bundles (missing ``bundle_inventory.json`` or ``schema_version == 1``)."""
    manifest_path = root / "manifest.json"
    if not manifest_path.is_file():
        return None

    has_inventory = INVENTORY_FILENAME in actual_disk_files
    has_legacy_jsonl = "observations.jsonl" in actual_disk_files

    try:
        manifest_obj = loads_json_strict(manifest_path.read_bytes(), source_name="manifest.json")
    except DuplicateJsonKeyError as exc:
        if has_inventory:
            return None
        issue = BundleVerificationIssue(
            code="duplicate_json_key",
            file="manifest.json",
            detail=str(exc),
        )
        return _failed_verification(
            bundle_tier="invalid",
            inspect_only=False,
            issues=[issue],
            dir_digest=dir_digest,
        )
    except ReplayBundleError as exc:
        if has_inventory:
            return None
        issue = BundleVerificationIssue(
            code="invalid_json",
            file="manifest.json",
            detail=str(exc),
        )
        return _failed_verification(
            bundle_tier="invalid",
            inspect_only=False,
            issues=[issue],
            dir_digest=dir_digest,
        )

    if not isinstance(manifest_obj, Mapping):
        return None

    schema_ver = manifest_obj.get("schema_version")
    is_legacy_v1 = (
        (schema_ver == 1 and _is_strict_int(schema_ver))
        or (not has_inventory and has_legacy_jsonl)
        or (not has_inventory and schema_ver is None)
    )
    if not is_legacy_v1:
        return None

    # NEVER allow inspect_only on client or secret-leaking bundles.
    if manifest_obj.get("env") == "client":
        issue = BundleVerificationIssue(
            code="client_env_forbidden",
            file="manifest.json",
            detail="Client-environment bundle is strictly forbidden even for partial inspection.",
        )
        return _failed_verification(
            bundle_tier="invalid",
            inspect_only=False,
            issues=[issue],
            dir_digest=dir_digest,
        )
    if _find_bundle_secret_violation(manifest_obj, path="manifest.json", raw_secrets=raw_secrets):
        issue = BundleVerificationIssue(
            code="secret_material_detected",
            file="manifest.json",
            detail="Secret or SSH credential material detected in manifest.json.",
        )
        return _failed_verification(
            bundle_tier="invalid",
            inspect_only=False,
            issues=[issue],
            dir_digest=dir_digest,
        )

    # Scan any other present JSON files for client env or secrets before allowing inspect_only.
    for rel_file in sorted(actual_disk_files):
        if rel_file == "manifest.json":
            continue
        file_bytes = (root / rel_file).read_bytes()
        decoded = file_bytes.decode("utf-8", errors="replace")
        if _string_has_bundle_secret(decoded, raw_secrets=raw_secrets):
            issue = BundleVerificationIssue(
                code="secret_material_detected",
                file=rel_file,
                detail=f"Secret or SSH credential material detected in {rel_file}.",
            )
            return _failed_verification(
                bundle_tier="invalid",
                inspect_only=False,
                issues=[issue],
                dir_digest=dir_digest,
            )
        if rel_file.endswith(".json"):
            try:
                parsed_sidecar = loads_json_strict(file_bytes, source_name=rel_file)
            except ReplayBundleError:
                continue
            if isinstance(parsed_sidecar, Mapping) and parsed_sidecar.get("env") == "client":
                issue = BundleVerificationIssue(
                    code="client_env_forbidden",
                    file=rel_file,
                    detail=f"Client-environment data detected in {rel_file}.",
                )
                return _failed_verification(
                    bundle_tier="invalid",
                    inspect_only=False,
                    issues=[issue],
                    dir_digest=dir_digest,
                )

    missing = tuple(
        sorted(f for f in (*STRICT_BUNDLE_REQUIRED_FILES, INVENTORY_FILENAME) if f not in actual_disk_files)
    )
    issue = BundleVerificationIssue(
        code="legacy_partial_bundle",
        file="manifest.json",
        detail=(
            f"Legacy v1/partial bundle (schema_version={schema_ver!r}) cannot be verified for full "
            f"offline replay; missing strict v2 file(s): {', '.join(missing) or 'none'}."
        ),
    )
    return _failed_verification(
        bundle_tier="legacy_partial" if allow_legacy_partial else "invalid",
        inspect_only=allow_legacy_partial,
        missing_files=missing,
        issues=[issue],
        dir_digest=dir_digest,
    )


def _failed_verification(
    *,
    bundle_tier: BundleTier,
    inspect_only: bool,
    issues: Sequence[BundleVerificationIssue],
    dir_digest: Mapping[str, str],
    inventory_sha256: str | None = None,
    missing_files: Sequence[str] = (),
    extra_files: Sequence[str] = (),
    checksum_mismatches: Sequence[str] = (),
    manifest_compatibility: ManifestCompatibilityResult | None = None,
    span_tree_verification: SpanTreeVerificationResult | None = None,
    dispatch_validation_issues: Sequence[DispatchValidationIssue] = (),
    dispatch_validation_complete: bool = False,
) -> BundleVerificationResult:
    dedup_codes = tuple(dict.fromkeys(issue.code for issue in issues))
    errors = tuple(
        f"[{issue.code}] {issue.file + ': ' if issue.file else ''}{issue.detail}" for issue in issues
    )
    return BundleVerificationResult(
        ok=False,
        full_replay_verified=False,
        bundle_tier=bundle_tier,
        inspect_only=inspect_only,
        bundle=None,
        inventory_sha256=inventory_sha256,
        missing_files=tuple(sorted(set(missing_files))),
        extra_files=tuple(sorted(set(extra_files))),
        checksum_mismatches=tuple(sorted(set(checksum_mismatches))),
        errors=errors,
        error_codes=dedup_codes,
        issues=tuple(issues),
        manifest_compatibility=manifest_compatibility,
        span_tree_verification=span_tree_verification,
        dispatch_validation_issues=tuple(dispatch_validation_issues),
        dispatch_validation_complete=dispatch_validation_complete,
        directory_digest=MappingProxyType(dict(dir_digest)),
    )


def load_and_verify_replay_bundle(
    bundle_dir: str | Path,
    *,
    target_trace_id: str | None = None,
    expected_inventory_sha256: str | None = None,
    registry_anchor: BundleRegistryAnchor | None = None,
    runtime_manifest: Mapping[str, Any] | None = None,
    allow_legacy_partial: bool = True,
    raw_secrets: Sequence[str] = (),
) -> BundleVerificationResult:
    """Verify a strict v2 offline replay bundle completely BEFORE entering any replay graph.

    Never returns a verified ``bundle`` on any integrity, anchor, schema, duplicate-key,
    client-env, secret-leak, full-scope ``seq``, trace-tree, dispatch-validation, clock,
    or manifest-compatibility failure.
    """
    root = Path(bundle_dir)
    if not root.is_dir():
        return _failed_verification(
            bundle_tier="invalid",
            inspect_only=False,
            issues=[
                BundleVerificationIssue(
                    code="bundle_dir_missing",
                    detail=f"Bundle directory does not exist: {root}",
                )
            ],
            dir_digest={},
        )

    dir_digest = compute_bundle_directory_digest(root)
    actual_disk_files = set(dir_digest.keys())

    # 1. Check legacy v1 / partial bundle before strict inventory parsing.
    legacy_result = _check_legacy_partial_bundle(
        root,
        actual_disk_files,
        dir_digest,
        allow_legacy_partial=allow_legacy_partial,
        raw_secrets=raw_secrets,
    )
    if legacy_result is not None:
        return legacy_result

    issues: list[BundleVerificationIssue] = []
    missing_files: list[str] = []
    extra_files: list[str] = []
    checksum_mismatches: list[str] = []

    # 2. Verify bundle_inventory.json presence, strict JSON, single-listing rule & registry anchor.
    inventory_path = root / INVENTORY_FILENAME
    if not inventory_path.is_file():
        missing_files.append(INVENTORY_FILENAME)
        missing_files.extend(f for f in STRICT_BUNDLE_REQUIRED_FILES if f not in actual_disk_files)
        issues.append(
            BundleVerificationIssue(
                code="missing_inventory",
                file=INVENTORY_FILENAME,
                detail="Strict v2 bundle requires bundle_inventory.json.",
            )
        )
        return _failed_verification(
            bundle_tier="invalid",
            inspect_only=False,
            missing_files=missing_files,
            issues=issues,
            dir_digest=dir_digest,
        )

    inv_bytes = inventory_path.read_bytes()
    actual_inventory_sha256 = _sha256_bytes(inv_bytes)

    try:
        inv_obj = loads_json_strict(inv_bytes, source_name=INVENTORY_FILENAME)
    except DuplicateJsonKeyError as exc:
        issues.append(
            BundleVerificationIssue(
                code="duplicate_json_key",
                file=INVENTORY_FILENAME,
                detail=str(exc),
            )
        )
        return _failed_verification(
            bundle_tier="invalid",
            inspect_only=False,
            inventory_sha256=actual_inventory_sha256,
            issues=issues,
            dir_digest=dir_digest,
        )
    except ReplayBundleError as exc:
        issues.append(
            BundleVerificationIssue(
                code="invalid_json",
                file=INVENTORY_FILENAME,
                detail=str(exc),
            )
        )
        return _failed_verification(
            bundle_tier="invalid",
            inspect_only=False,
            inventory_sha256=actual_inventory_sha256,
            issues=issues,
            dir_digest=dir_digest,
        )

    if not isinstance(inv_obj, Mapping):
        issues.append(
            BundleVerificationIssue(
                code="invalid_inventory_schema",
                file=INVENTORY_FILENAME,
                detail="bundle_inventory.json root must be a JSON object.",
            )
        )
        return _failed_verification(
            bundle_tier="invalid",
            inspect_only=False,
            inventory_sha256=actual_inventory_sha256,
            issues=issues,
            dir_digest=dir_digest,
        )

    inv_env = inv_obj.get("env")
    if inv_env == "client":
        issues.append(
            BundleVerificationIssue(
                code="client_env_forbidden",
                file=INVENTORY_FILENAME,
                detail="bundle_inventory.json declares env='client', which is forbidden.",
            )
        )
    elif inv_env != "eval":
        issues.append(
            BundleVerificationIssue(
                code="invalid_env",
                file=INVENTORY_FILENAME,
                detail=f"bundle_inventory.json must declare env='eval', got {inv_env!r}.",
            )
        )

    inv_schema = inv_obj.get("schema_version")
    if not _is_strict_int(inv_schema) or inv_schema != BUNDLE_SCHEMA_VERSION:
        issues.append(
            BundleVerificationIssue(
                code="unsupported_schema_version",
                file=INVENTORY_FILENAME,
                detail=f"Expected schema_version={BUNDLE_SCHEMA_VERSION}, got {inv_schema!r}.",
            )
        )

    if inv_obj.get("hash_algorithm") != "sha256":
        issues.append(
            BundleVerificationIssue(
                code="invalid_inventory_schema",
                file=INVENTORY_FILENAME,
                detail="bundle_inventory.json must use hash_algorithm='sha256'.",
            )
        )

    inv_bundle_id = inv_obj.get("bundle_id")
    if not isinstance(inv_bundle_id, str) or not inv_bundle_id.strip():
        issues.append(
            BundleVerificationIssue(
                code="invalid_inventory_schema",
                file=INVENTORY_FILENAME,
                detail="bundle_inventory.json must contain a non-empty bundle_id.",
            )
        )
        inv_bundle_id = ""

    # 3. Independent external registry anchor check (catches re-checksummed tampering!).
    resolved_expected_anchor = expected_inventory_sha256
    if resolved_expected_anchor is None and registry_anchor is not None:
        if target_trace_id is not None and target_trace_id in registry_anchor:
            resolved_expected_anchor = registry_anchor[target_trace_id]
        elif inv_bundle_id and inv_bundle_id in registry_anchor:
            resolved_expected_anchor = registry_anchor[inv_bundle_id]
        else:
            issues.append(
                BundleVerificationIssue(
                    code="registry_anchor_missing",
                    file=INVENTORY_FILENAME,
                    detail="Bundle/trace ID not found in provided independent BundleRegistryAnchor.",
                )
            )
    if resolved_expected_anchor is not None and actual_inventory_sha256 != resolved_expected_anchor:
        issues.append(
            BundleVerificationIssue(
                code="inventory_anchor_mismatch",
                file=INVENTORY_FILENAME,
                detail=(
                    f"bundle_inventory.json SHA-256 ({actual_inventory_sha256[:16]}...) does not "
                    f"match independent registry anchor ({resolved_expected_anchor[:16]}...)."
                ),
            )
        )

    # 4. Validate inventory entries (strict single listing) and exact file-set + checksum parity.
    raw_files = inv_obj.get("files")
    inv_entries: dict[str, BundleInventoryEntry] = {}
    if not isinstance(raw_files, list):
        issues.append(
            BundleVerificationIssue(
                code="invalid_inventory_schema",
                file=INVENTORY_FILENAME,
                detail="bundle_inventory.json 'files' must be a list.",
            )
        )
    else:
        for idx, item in enumerate(raw_files):
            if not isinstance(item, Mapping):
                issues.append(
                    BundleVerificationIssue(
                        code="invalid_inventory_schema",
                        file=INVENTORY_FILENAME,
                        detail=f"files[{idx}] must be an object.",
                    )
                )
                continue
            rel_path = item.get("path")
            sha_hex = item.get("sha256")
            size_val = item.get("size_bytes")
            if (
                not isinstance(rel_path, str)
                or not rel_path
                or rel_path.startswith("/")
                or ".." in Path(rel_path).parts
                or rel_path == INVENTORY_FILENAME
            ):
                issues.append(
                    BundleVerificationIssue(
                        code="invalid_inventory_path",
                        file=INVENTORY_FILENAME,
                        detail=f"Invalid inventory path at files[{idx}]: {rel_path!r}.",
                    )
                )
                continue
            if rel_path in inv_entries:
                issues.append(
                    BundleVerificationIssue(
                        code="duplicate_inventory_entry",
                        file=INVENTORY_FILENAME,
                        detail=f"File {rel_path!r} is listed more than once in bundle_inventory.json.",
                    )
                )
                continue
            if not _is_valid_hex64(sha_hex):
                issues.append(
                    BundleVerificationIssue(
                        code="invalid_inventory_schema",
                        file=rel_path,
                        detail=f"Invalid sha256 digest for {rel_path!r}.",
                    )
                )
                continue
            if not _is_strict_int(size_val) or size_val < 0:
                issues.append(
                    BundleVerificationIssue(
                        code="invalid_inventory_schema",
                        file=rel_path,
                        detail=f"Invalid size_bytes for {rel_path!r}.",
                    )
                )
                continue
            inv_entries[rel_path] = BundleInventoryEntry(path=rel_path, sha256=sha_hex, size_bytes=size_val)

    disk_data_files = actual_disk_files - {INVENTORY_FILENAME}
    listed_paths = set(inv_entries.keys())

    for req in STRICT_BUNDLE_REQUIRED_FILES:
        if req not in disk_data_files:
            missing_files.append(req)
            issues.append(
                BundleVerificationIssue(
                    code="missing_required_file",
                    file=req,
                    detail=f"Required strict bundle file {req!r} is missing from disk.",
                )
            )
        if req not in listed_paths:
            issues.append(
                BundleVerificationIssue(
                    code="missing_inventory_listing",
                    file=req,
                    detail=f"Required strict bundle file {req!r} is missing from bundle_inventory.json.",
                )
            )

    for listed_missing in sorted(listed_paths - disk_data_files):
        if listed_missing not in missing_files:
            missing_files.append(listed_missing)
            issues.append(
                BundleVerificationIssue(
                    code="missing_inventory_file",
                    file=listed_missing,
                    detail=f"Inventory-listed file {listed_missing!r} is missing from disk.",
                )
            )

    for extra in sorted(disk_data_files - listed_paths):
        extra_files.append(extra)
        issues.append(
            BundleVerificationIssue(
                code="unexpected_extra_file",
                file=extra,
                detail=f"Unexpected extra file {extra!r} found on disk outside bundle_inventory.json.",
            )
        )

    for extra_listed in sorted(listed_paths - _STRICT_REQUIRED_SET):
        extra_files.append(extra_listed)
        issues.append(
            BundleVerificationIssue(
                code="unexpected_inventory_file",
                file=extra_listed,
                detail=f"Unexpected non-contract file {extra_listed!r} listed in bundle_inventory.json.",
            )
        )

    # Verify raw file byte size + SHA-256 and parse every present required file strictly.
    raw_file_bytes: dict[str, bytes] = {}
    parsed_files: dict[str, Any] = {}
    for fname in STRICT_BUNDLE_REQUIRED_FILES:
        fpath = root / fname
        if not fpath.is_file():
            continue
        content_bytes = fpath.read_bytes()
        raw_file_bytes[fname] = content_bytes
        entry = inv_entries.get(fname)
        if entry is not None:
            actual_sha = _sha256_bytes(content_bytes)
            if actual_sha != entry.sha256 or len(content_bytes) != entry.size_bytes:
                checksum_mismatches.append(fname)
                issues.append(
                    BundleVerificationIssue(
                        code="checksum_mismatch",
                        file=fname,
                        detail=(
                            f"Checksum/size mismatch for {fname}: expected "
                            f"sha256={entry.sha256[:16]}... size={entry.size_bytes}, "
                            f"got sha256={actual_sha[:16]}... size={len(content_bytes)}."
                        ),
                    )
                )
        try:
            parsed_files[fname] = loads_json_strict(content_bytes, source_name=fname)
        except DuplicateJsonKeyError as exc:
            issues.append(
                BundleVerificationIssue(
                    code="duplicate_json_key",
                    file=fname,
                    detail=str(exc),
                )
            )
        except ReplayBundleError as exc:
            issues.append(
                BundleVerificationIssue(
                    code="invalid_json",
                    file=fname,
                    detail=str(exc),
                )
            )

    # 5. Client-environment & secret scans across ALL parsed files.
    for fname, payload in parsed_files.items():
        violation = _find_bundle_secret_violation(payload, path=fname, raw_secrets=raw_secrets)
        if violation is not None:
            issues.append(
                BundleVerificationIssue(
                    code="secret_material_detected",
                    file=fname,
                    detail=f"Forbidden secret/SSH credential material detected ({violation}).",
                )
            )

    manifest_obj = parsed_files.get("manifest.json")
    events_obj = parsed_files.get("events.json")
    completeness_obj = parsed_files.get("completeness.json")
    trace_tree_obj = parsed_files.get("trace_tree.json")
    snapshots_obj = parsed_files.get("state_snapshots.json")
    validations_obj = parsed_files.get("model_dispatch_validations.json")
    receipts_obj = parsed_files.get("receipts.json")
    clocks_obj = parsed_files.get("clocks.json")

    if isinstance(manifest_obj, Mapping):
        if manifest_obj.get("env") == "client":
            issues.append(
                BundleVerificationIssue(
                    code="client_env_forbidden",
                    file="manifest.json",
                    detail="manifest.json declares env='client', which is forbidden.",
                )
            )
        elif manifest_obj.get("env") != "eval":
            issues.append(
                BundleVerificationIssue(
                    code="invalid_env",
                    file="manifest.json",
                    detail=f"manifest.json requires env='eval', got {manifest_obj.get('env')!r}.",
                )
            )
        m_schema = manifest_obj.get("schema_version")
        if not _is_strict_int(m_schema) or m_schema != BUNDLE_SCHEMA_VERSION:
            issues.append(
                BundleVerificationIssue(
                    code="unsupported_schema_version",
                    file="manifest.json",
                    detail=f"manifest.json requires schema_version={BUNDLE_SCHEMA_VERSION}, got {m_schema!r}.",
                )
            )
    elif "manifest.json" in parsed_files:
        issues.append(
            BundleVerificationIssue(
                code="invalid_manifest_schema",
                file="manifest.json",
                detail="manifest.json must be a JSON object.",
            )
        )

    if isinstance(completeness_obj, Mapping):
        if completeness_obj.get("env") == "client":
            issues.append(
                BundleVerificationIssue(
                    code="client_env_forbidden",
                    file="completeness.json",
                    detail="completeness.json declares env='client', which is forbidden.",
                )
            )
        elif completeness_obj.get("env") != "eval":
            issues.append(
                BundleVerificationIssue(
                    code="invalid_env",
                    file="completeness.json",
                    detail=f"completeness.json requires env='eval', got {completeness_obj.get('env')!r}.",
                )
            )
    elif "completeness.json" in parsed_files:
        issues.append(
            BundleVerificationIssue(
                code="invalid_completeness_schema",
                file="completeness.json",
                detail="completeness.json must be a JSON object.",
            )
        )

    # Validate array containers for snapshots and receipts.
    if "state_snapshots.json" in parsed_files and not isinstance(snapshots_obj, list):
        issues.append(
            BundleVerificationIssue(
                code="invalid_snapshots_schema",
                file="state_snapshots.json",
                detail="state_snapshots.json must be a JSON list.",
            )
        )
    if "receipts.json" in parsed_files and not isinstance(receipts_obj, list):
        issues.append(
            BundleVerificationIssue(
                code="invalid_receipts_schema",
                file="receipts.json",
                detail="receipts.json must be a JSON list.",
            )
        )

    # 6. Full-scope seq continuity, event_id uniqueness, and completeness bounds BEFORE trace selection.
    events_list: list[Mapping[str, Any]] = []
    events_by_id: dict[str, Mapping[str, Any]] = {}
    events_by_scope: dict[tuple[str, str], list[Mapping[str, Any]]] = defaultdict(list)

    if "events.json" in parsed_files:
        if not isinstance(events_obj, list):
            issues.append(
                BundleVerificationIssue(
                    code="invalid_events_schema",
                    file="events.json",
                    detail="events.json must be a JSON list of event objects.",
                )
            )
        else:
            for idx, ev in enumerate(events_obj):
                if not isinstance(ev, Mapping):
                    issues.append(
                        BundleVerificationIssue(
                            code="invalid_events_schema",
                            file="events.json",
                            detail=f"events[{idx}] must be a JSON object.",
                        )
                    )
                    continue
                if ev.get("env") == "client":
                    issues.append(
                        BundleVerificationIssue(
                            code="client_env_forbidden",
                            file="events.json",
                            detail=f"events[{idx}] declares env='client', which is forbidden.",
                        )
                    )
                ev_id = ev.get("event_id")
                scope_kind = ev.get("scope_kind")
                scope_id = ev.get("scope_id")
                seq = ev.get("seq")
                kind = ev.get("kind")
                if (
                    not isinstance(ev_id, str)
                    or not ev_id.strip()
                    or not isinstance(scope_kind, str)
                    or not scope_kind.strip()
                    or not isinstance(scope_id, str)
                    or not scope_id.strip()
                    or not _is_strict_int(seq)
                    or seq < 1
                    or not isinstance(kind, str)
                    or not kind.strip()
                ):
                    issues.append(
                        BundleVerificationIssue(
                            code="invalid_event_record",
                            file="events.json",
                            detail=f"events[{idx}] missing valid event_id/scope_kind/scope_id/seq/kind.",
                        )
                    )
                    continue
                if ev_id in events_by_id:
                    code = (
                        "duplicate_event_id"
                        if strict_json_equal(_to_plain_json(events_by_id[ev_id]), _to_plain_json(ev))
                        else "duplicate_event_id_conflict"
                    )
                    issues.append(
                        BundleVerificationIssue(
                            code=code,
                            file="events.json",
                            detail=f"Duplicate event_id {ev_id!r} detected in events.json.",
                        )
                    )
                else:
                    events_by_id[ev_id] = ev
                events_list.append(ev)
                events_by_scope[(scope_kind, scope_id)].append(ev)

    # Verify completeness.json extraction_verified and full-scope seq continuity across ALL scopes.
    declared_scopes: dict[tuple[str, str], Mapping[str, Any]] = {}
    if isinstance(completeness_obj, Mapping):
        if completeness_obj.get("extraction_verified") is not True:
            issues.append(
                BundleVerificationIssue(
                    code="extraction_unverified",
                    file="completeness.json",
                    detail="completeness.json requires extraction_verified === true.",
                )
            )
        raw_scopes = completeness_obj.get("scopes")
        if not isinstance(raw_scopes, list) or not raw_scopes:
            issues.append(
                BundleVerificationIssue(
                    code="invalid_completeness_schema",
                    file="completeness.json",
                    detail="completeness.json must include a non-empty 'scopes' list.",
                )
            )
        else:
            for idx, sc in enumerate(raw_scopes):
                if not isinstance(sc, Mapping):
                    issues.append(
                        BundleVerificationIssue(
                            code="invalid_completeness_schema",
                            file="completeness.json",
                            detail=f"scopes[{idx}] must be an object.",
                        )
                    )
                    continue
                sk = sc.get("scope_kind")
                sid = sc.get("scope_id")
                if not isinstance(sk, str) or not sk.strip() or not isinstance(sid, str) or not sid.strip():
                    issues.append(
                        BundleVerificationIssue(
                            code="invalid_completeness_schema",
                            file="completeness.json",
                            detail=f"scopes[{idx}] missing scope_kind/scope_id.",
                        )
                    )
                    continue
                key = (sk, sid)
                if key in declared_scopes:
                    issues.append(
                        BundleVerificationIssue(
                            code="duplicate_completeness_scope",
                            file="completeness.json",
                            detail=f"Duplicate scope {key!r} in completeness.json.",
                        )
                    )
                    continue
                declared_scopes[key] = sc
                if "extraction_verified" in sc and sc.get("extraction_verified") is not True:
                    issues.append(
                        BundleVerificationIssue(
                            code="extraction_unverified",
                            file="completeness.json",
                            detail=f"Scope {key!r} is not extraction_verified.",
                        )
                    )

    all_scope_keys = sorted(set(events_by_scope.keys()) | set(declared_scopes.keys()))
    for scope_key in all_scope_keys:
        sc_events = events_by_scope.get(scope_key, [])
        sc_meta = declared_scopes.get(scope_key)
        if sc_meta is None:
            issues.append(
                BundleVerificationIssue(
                    code="undeclared_scope",
                    file="completeness.json",
                    detail=f"Events for scope {scope_key!r} are missing from completeness.json.",
                )
            )
        if not sc_events:
            issues.append(
                BundleVerificationIssue(
                    code="completeness_scope_missing",
                    file="events.json",
                    detail=f"Scope {scope_key!r} declared in completeness.json has zero events.",
                )
            )
            continue

        # Check duplicate seq across the ENTIRE scope before trace filtering!
        seen_seqs: set[int] = set()
        dup_seqs: set[int] = set()
        for ev in sc_events:
            seq_num = int(ev["seq"])
            if seq_num in seen_seqs:
                dup_seqs.add(seq_num)
            seen_seqs.add(seq_num)
        if dup_seqs:
            issues.append(
                BundleVerificationIssue(
                    code="duplicate_seq",
                    file="events.json",
                    detail=(
                        f"Duplicate seq {sorted(dup_seqs)} in scope {scope_key!r} "
                        "(checked across full scope prior to target trace selection)."
                    ),
                )
            )

        sorted_sc = sorted(sc_events, key=lambda e: (int(e["seq"]), str(e["event_id"])))
        actual_seqs = [int(e["seq"]) for e in sorted_sc]

        exp_start = 1
        exp_end = actual_seqs[-1]
        if sc_meta is not None:
            if "seq_start" in sc_meta and _is_strict_int(sc_meta["seq_start"]):
                exp_start = int(sc_meta["seq_start"])
            if "seq_end" in sc_meta and _is_strict_int(sc_meta["seq_end"]):
                exp_end = int(sc_meta["seq_end"])
            elif "last_seq" in sc_meta and _is_strict_int(sc_meta["last_seq"]):
                exp_end = int(sc_meta["last_seq"])

            exp_count = sc_meta.get("event_count")
            if _is_strict_int(exp_count) and len(sorted_sc) != exp_count:
                issues.append(
                    BundleVerificationIssue(
                        code="completeness_count_mismatch",
                        file="completeness.json",
                        detail=(f"Scope {scope_key!r} expected {exp_count} events, found {len(sorted_sc)}."),
                    )
                )
            exp_first_id = sc_meta.get("first_event_id")
            if isinstance(exp_first_id, str) and sorted_sc[0]["event_id"] != exp_first_id:
                issues.append(
                    BundleVerificationIssue(
                        code="completeness_boundary_mismatch",
                        file="completeness.json",
                        detail=(
                            f"Scope {scope_key!r} first_event_id mismatch: expected {exp_first_id!r}, "
                            f"got {sorted_sc[0]['event_id']!r}."
                        ),
                    )
                )
            exp_last_id = sc_meta.get("last_event_id")
            if isinstance(exp_last_id, str) and sorted_sc[-1]["event_id"] != exp_last_id:
                issues.append(
                    BundleVerificationIssue(
                        code="completeness_boundary_mismatch",
                        file="completeness.json",
                        detail=(
                            f"Scope {scope_key!r} last_event_id mismatch: expected {exp_last_id!r}, "
                            f"got {sorted_sc[-1]['event_id']!r}."
                        ),
                    )
                )

        expected_seq_range = list(range(exp_start, exp_end + 1))
        if not dup_seqs and actual_seqs != expected_seq_range:
            missing_seqs = sorted(set(expected_seq_range) - set(actual_seqs))
            extra_seqs = sorted(set(actual_seqs) - set(expected_seq_range))
            issues.append(
                BundleVerificationIssue(
                    code="seq_gap",
                    file="events.json",
                    detail=(
                        f"Non-contiguous seq in scope {scope_key!r}: "
                        f"missing={missing_seqs} unexpected={extra_seqs}."
                    ),
                )
            )

    # 7. Verify target_trace_id & trace_tree.json via lazily imported verify_span_tree.
    span_tree_result: SpanTreeVerificationResult | None = None
    trace_map = _normalize_trace_tree_map(trace_tree_obj) if "trace_tree.json" in parsed_files else None
    if "trace_tree.json" in parsed_files and trace_map is None:
        issues.append(
            BundleVerificationIssue(
                code="invalid_trace_tree_schema",
                file="trace_tree.json",
                detail="trace_tree.json must define trace_id/spans or a non-duplicate 'traces' list.",
            )
        )

    events_by_trace: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
    for ev in events_list:
        ev_tid = _extract_event_trace_id(ev)
        if ev_tid is not None:
            events_by_trace[ev_tid].append(ev)

    if target_trace_id is not None:
        in_tree = trace_map is not None and target_trace_id in trace_map
        in_events = target_trace_id in events_by_trace
        if not in_tree or not in_events:
            issues.append(
                BundleVerificationIssue(
                    code="unknown_trace_id",
                    file="trace_tree.json" if not in_tree else "events.json",
                    detail=(
                        f"Requested target_trace_id={target_trace_id!r} not found in "
                        f"{'trace_tree.json' if not in_tree else 'events.json'}."
                    ),
                )
            )

    if trace_map is not None:
        # Lazy import preserves client import firewall (avoids eager httpx/phoenix imports).
        from stackhand.observability.phoenix import verify_span_tree

        tids_to_verify = (
            [target_trace_id]
            if (target_trace_id is not None and target_trace_id in trace_map)
            else sorted(trace_map.keys())
        )
        for tid in tids_to_verify:
            t_entry = trace_map[tid]
            raw_spans = t_entry.get("spans")
            if not isinstance(raw_spans, list) or not raw_spans:
                issues.append(
                    BundleVerificationIssue(
                        code="invalid_trace_tree_schema",
                        file="trace_tree.json",
                        detail=f"Trace {tid!r} must have a non-empty 'spans' list.",
                    )
                )
                continue

            observed_triples: list[SpanTriple] = []
            span_event_ids: set[str] = set()
            for s_idx, sp in enumerate(raw_spans):
                if not isinstance(sp, Mapping):
                    issues.append(
                        BundleVerificationIssue(
                            code="invalid_trace_tree_schema",
                            file="trace_tree.json",
                            detail=f"Trace {tid!r} spans[{s_idx}] must be an object.",
                        )
                    )
                    continue
                sp_tid = sp.get("trace_id", tid)
                sp_id = sp.get("span_id")
                parent_id = sp.get("parent_span_id", sp.get("parent_id"))
                if not isinstance(sp_tid, str) or not isinstance(sp_id, str) or not sp_id.strip():
                    issues.append(
                        BundleVerificationIssue(
                            code="invalid_trace_tree_schema",
                            file="trace_tree.json",
                            detail=f"Trace {tid!r} spans[{s_idx}] missing trace_id/span_id.",
                        )
                    )
                    continue
                if parent_id is not None and not isinstance(parent_id, str):
                    issues.append(
                        BundleVerificationIssue(
                            code="invalid_trace_tree_schema",
                            file="trace_tree.json",
                            detail=f"Trace {tid!r} spans[{s_idx}] parent_span_id must be str or null.",
                        )
                    )
                    continue
                observed_triples.append(SpanTriple(trace_id=sp_tid, span_id=sp_id, parent_span_id=parent_id))

                linked_ev_id = sp.get("event_id")
                if isinstance(linked_ev_id, str) and linked_ev_id.strip():
                    span_event_ids.add(linked_ev_id)
                    if linked_ev_id not in events_by_id:
                        issues.append(
                            BundleVerificationIssue(
                                code="trace_tree_event_missing",
                                file="events.json",
                                detail=(
                                    f"Span {sp_id!r} in trace_tree.json references deleted/missing "
                                    f"event_id={linked_ev_id!r}."
                                ),
                            )
                        )
                    else:
                        ev_rec = events_by_id[linked_ev_id]
                        if "parent_call_id" in sp:
                            ev_pcid = _extract_event_parent_call_id(ev_rec)
                            if sp.get("parent_call_id") != ev_pcid:
                                issues.append(
                                    BundleVerificationIssue(
                                        code="parent_call_id_mismatch",
                                        file="trace_tree.json",
                                        detail=(
                                            f"Span {sp_id!r} parent_call_id={sp.get('parent_call_id')!r} "
                                            f"disagrees with event {linked_ev_id!r} ({ev_pcid!r})."
                                        ),
                                    )
                                )

            # Derive expected spans from events if events carry span_id; else self-verify observed tree.
            ev_triples_by_sid: dict[str, SpanTriple] = {}
            for ev in events_by_trace.get(tid, ()):
                ev_sid = ev.get("span_id")
                if isinstance(ev_sid, str) and ev_sid.strip():
                    ev_psid = ev.get("parent_span_id")
                    ev_triples_by_sid.setdefault(
                        ev_sid,
                        SpanTriple(
                            trace_id=tid,
                            span_id=ev_sid,
                            parent_span_id=ev_psid if isinstance(ev_psid, str) else None,
                        ),
                    )
            expected_triples = list(ev_triples_by_sid.values()) if ev_triples_by_sid else observed_triples
            tree_check = verify_span_tree(expected_triples, observed_triples, trace_id=tid)
            if span_tree_result is None or tid == target_trace_id:
                span_tree_result = tree_check
            if not tree_check.ok:
                issues.append(
                    BundleVerificationIssue(
                        code="trace_tree_invalid",
                        file="trace_tree.json",
                        detail=(
                            f"Span tree verification failed for trace {tid!r}: "
                            f"roots={len(tree_check.root_span_ids)} "
                            f"missing={len(tree_check.missing_span_ids)} "
                            f"extra={len(tree_check.extra_span_ids)} "
                            f"parent_mismatches={len(tree_check.parent_mismatches)} "
                            f"dups={len(tree_check.duplicate_span_ids)} "
                            f"cycles={len(tree_check.cycle_span_ids)} "
                            f"unreachable={len(tree_check.unreachable_span_ids)}."
                        ),
                    )
                )

    # 8. Verify model_dispatch_validations.json preserving NULL cleanly (never coerce to 0!).
    dispatch_issues: list[DispatchValidationIssue] = []
    validations_list: list[Mapping[str, Any]] = []
    validations_by_key: dict[tuple[str, str, str], Mapping[str, Any]] = {}

    if "model_dispatch_validations.json" in parsed_files:
        if not isinstance(validations_obj, list):
            issues.append(
                BundleVerificationIssue(
                    code="invalid_dispatch_validations_schema",
                    file="model_dispatch_validations.json",
                    detail="model_dispatch_validations.json must be a JSON list.",
                )
            )
        else:
            for idx, row in enumerate(validations_obj):
                if not isinstance(row, Mapping):
                    issues.append(
                        BundleVerificationIssue(
                            code="invalid_dispatch_validations_schema",
                            file="model_dispatch_validations.json",
                            detail=f"model_dispatch_validations[{idx}] must be an object.",
                        )
                    )
                    continue
                sk = str(row.get("scope_kind") or "").strip()
                sid = str(row.get("scope_id") or "").strip()
                mcid = str(row.get("model_call_id") or "").strip()
                if not sk or not sid or not mcid:
                    issues.append(
                        BundleVerificationIssue(
                            code="invalid_dispatch_validations_schema",
                            file="model_dispatch_validations.json",
                            detail=f"Row {idx} missing scope_kind/scope_id/model_call_id.",
                        )
                    )
                    continue
                validations_list.append(row)

                # Validate nullable 0/1 flags without coercing None -> 0!
                for flag_name in ("format_valid", "fmt_json", "fmt_schema", "executed"):
                    val = row.get(flag_name)
                    if val is None:
                        continue
                    if not _is_strict_int(val) or val not in (0, 1):
                        dispatch_issues.append(
                            DispatchValidationIssue(
                                code="invalid_nullable_flag",
                                scope_kind=sk,
                                scope_id=sid,
                                model_call_id=mcid,
                                detail=f"{flag_name} must be 0, 1, or null; got {val!r}.",
                            )
                        )

                mdv_key = (sk, sid, mcid)
                if mdv_key in validations_by_key:
                    dispatch_issues.append(
                        DispatchValidationIssue(
                            code="conflicting_validation",
                            scope_kind=sk,
                            scope_id=sid,
                            model_call_id=mcid,
                            detail=f"Duplicate/conflicting validation row for {mdv_key!r}.",
                        )
                    )
                else:
                    validations_by_key[mdv_key] = row

                linked_ev = row.get("linked_event_id")
                if linked_ev is not None and (
                    not isinstance(linked_ev, str) or linked_ev not in events_by_id
                ):
                    dispatch_issues.append(
                        DispatchValidationIssue(
                            code="unlinked_event",
                            scope_kind=sk,
                            scope_id=sid,
                            model_call_id=mcid,
                            detail=f"linked_event_id={linked_ev!r} not found in events.json.",
                        )
                    )

            # Check every received model reply event has mandatory validation row.
            for ev in events_list:
                if not _is_received_model_reply_event(ev):
                    continue
                ev_mcid = _extract_model_call_id(ev)
                if ev_mcid is None:
                    continue
                ev_key = (str(ev["scope_kind"]), str(ev["scope_id"]), ev_mcid)
                matched_row = validations_by_key.get(ev_key)
                if matched_row is None:
                    dispatch_issues.append(
                        DispatchValidationIssue(
                            code="missing_mandatory_validation",
                            scope_kind=ev_key[0],
                            scope_id=ev_key[1],
                            model_call_id=ev_mcid,
                            detail=(
                                f"Missing mandatory model_dispatch_validations row for received "
                                f"model reply {ev['event_id']!r} ({ev_key!r}); NULL not coerced."
                            ),
                        )
                    )
                else:
                    linked_ev = matched_row.get("linked_event_id")
                    if linked_ev is not None and linked_ev != ev["event_id"]:
                        dispatch_issues.append(
                            DispatchValidationIssue(
                                code="conflicting_validation",
                                scope_kind=ev_key[0],
                                scope_id=ev_key[1],
                                model_call_id=ev_mcid,
                                detail=(
                                    f"linked_event_id={linked_ev!r} does not match received "
                                    f"model reply event_id={ev['event_id']!r}."
                                ),
                            )
                        )

    dispatch_complete = len(dispatch_issues) == 0 and "model_dispatch_validations.json" in parsed_files
    for d_issue in dispatch_issues:
        issues.append(
            BundleVerificationIssue(
                code=f"dispatch_{d_issue.code}",
                file="model_dispatch_validations.json",
                detail=d_issue.detail,
            )
        )

    # 9. Verify clocks.json separation.
    clocks_meta = _parse_and_validate_clocks(clocks_obj, issues) if "clocks.json" in parsed_files else None

    # 10. Manifest compatibility check across all 12 axes.
    manifest_compat: ManifestCompatibilityResult | None = None
    if runtime_manifest is not None and isinstance(manifest_obj, Mapping):
        manifest_compat = check_manifest_compatibility(manifest_obj, runtime_manifest)
        if not manifest_compat.compatible:
            issues.append(
                BundleVerificationIssue(
                    code="manifest_incompatible",
                    file="manifest.json",
                    detail=manifest_compat.note,
                )
            )

    if issues or clocks_meta is None or not isinstance(manifest_obj, Mapping):
        return _failed_verification(
            bundle_tier="invalid",
            inspect_only=False,
            inventory_sha256=actual_inventory_sha256,
            missing_files=missing_files,
            extra_files=extra_files,
            checksum_mismatches=checksum_mismatches,
            issues=issues,
            manifest_compatibility=manifest_compat,
            span_tree_verification=span_tree_result,
            dispatch_validation_issues=dispatch_issues,
            dispatch_validation_complete=dispatch_complete,
            dir_digest=dir_digest,
        )

    sorted_all_events = tuple(
        _deep_freeze_json(ev)
        for ev in sorted(
            events_list,
            key=lambda e: (str(e["scope_kind"]), str(e["scope_id"]), int(e["seq"]), str(e["event_id"])),
        )
    )
    if target_trace_id is not None:
        target_ev_tuple = tuple(
            ev for ev in sorted_all_events if _extract_event_trace_id(ev) == target_trace_id
        )
    else:
        target_ev_tuple = sorted_all_events

    verified_bundle = VerifiedReplayBundle(
        bundle_dir=root,
        schema_version=BUNDLE_SCHEMA_VERSION,
        bundle_id=inv_bundle_id,
        inventory_sha256=actual_inventory_sha256,
        target_trace_id=target_trace_id,
        manifest=_deep_freeze_json(manifest_obj),
        events=sorted_all_events,
        target_events=target_ev_tuple,
        completeness=_deep_freeze_json(completeness_obj),
        trace_tree=_deep_freeze_json(trace_tree_obj),
        state_snapshots=tuple(_deep_freeze_json(s) for s in (snapshots_obj or ())),
        model_dispatch_validations=tuple(_deep_freeze_json(r) for r in validations_list),
        receipts=tuple(_deep_freeze_json(r) for r in (receipts_obj or ())),
        clocks=clocks_meta,
        directory_digest=MappingProxyType(dict(dir_digest)),
    )

    return BundleVerificationResult(
        ok=True,
        full_replay_verified=True,
        bundle_tier="strict_v2",
        inspect_only=False,
        bundle=verified_bundle,
        inventory_sha256=actual_inventory_sha256,
        missing_files=(),
        extra_files=(),
        checksum_mismatches=(),
        errors=(),
        error_codes=(),
        issues=(),
        manifest_compatibility=manifest_compat,
        span_tree_verification=span_tree_result,
        dispatch_validation_issues=(),
        dispatch_validation_complete=True,
        directory_digest=MappingProxyType(dict(dir_digest)),
    )


# ---------------------------------------------------------------------------
# Semantic JSON vs Raw Byte Comparator & First-Divergence Report (04.4 / T07)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class RawVsSemanticComparison:
    """Separates semantic JSON equality from exact UTF-8 byte parity (``04.4`` MR-1e)."""

    label: str
    semantic_equal: bool
    raw_bytes_equal: bool
    expected_sha256: str
    actual_sha256: str
    expected_byte_len: int
    actual_byte_len: int
    status: RawVsSemanticStatus
    detail_code: str | None = None

    def to_safe_dict(self) -> dict[str, Any]:
        return {
            "label": self.label,
            "semantic_equal": self.semantic_equal,
            "raw_bytes_equal": self.raw_bytes_equal,
            "expected_sha256": self.expected_sha256,
            "actual_sha256": self.actual_sha256,
            "expected_byte_len": self.expected_byte_len,
            "actual_byte_len": self.actual_byte_len,
            "status": self.status,
            "detail_code": self.detail_code,
        }


def compare_json_and_raw_bytes(
    *,
    expected_raw: str | bytes,
    actual_raw: str | bytes,
    label: str = "payload",
) -> RawVsSemanticComparison:
    """Compare raw JSON wire strings both semantically (``strict_json_equal``) and byte-for-byte."""
    exp_bytes = expected_raw.encode("utf-8") if isinstance(expected_raw, str) else bytes(expected_raw)
    act_bytes = actual_raw.encode("utf-8") if isinstance(actual_raw, str) else bytes(actual_raw)

    exp_sha = _sha256_bytes(exp_bytes)
    act_sha = _sha256_bytes(act_bytes)
    raw_equal = exp_bytes == act_bytes

    try:
        exp_parsed = loads_json_strict(exp_bytes, source_name=f"{label}:expected")
        act_parsed = loads_json_strict(act_bytes, source_name=f"{label}:actual")
    except DuplicateJsonKeyError:
        return RawVsSemanticComparison(
            label=label,
            semantic_equal=False,
            raw_bytes_equal=raw_equal,
            expected_sha256=exp_sha,
            actual_sha256=act_sha,
            expected_byte_len=len(exp_bytes),
            actual_byte_len=len(act_bytes),
            status="invalid_json",
            detail_code="duplicate_json_key",
        )
    except ReplayBundleError:
        return RawVsSemanticComparison(
            label=label,
            semantic_equal=False,
            raw_bytes_equal=raw_equal,
            expected_sha256=exp_sha,
            actual_sha256=act_sha,
            expected_byte_len=len(exp_bytes),
            actual_byte_len=len(act_bytes),
            status="invalid_json",
            detail_code="invalid_json",
        )

    sem_equal = strict_json_equal(exp_parsed, act_parsed)
    status: RawVsSemanticStatus
    if sem_equal and raw_equal:
        status = "exact_match"
    elif sem_equal:
        status = "key_order_or_formatting_diff"
    else:
        status = "semantic_mismatch"

    return RawVsSemanticComparison(
        label=label,
        semantic_equal=sem_equal,
        raw_bytes_equal=raw_equal,
        expected_sha256=exp_sha,
        actual_sha256=act_sha,
        expected_byte_len=len(exp_bytes),
        actual_byte_len=len(act_bytes),
        status=status,
        detail_code=None if status == "exact_match" else status,
    )


@dataclass(frozen=True)
class RecordedStepExpectation:
    """Recorded execution expectation for one ordered step of an offline replay."""

    step_index: int
    step_id: str
    node_name: str | None = None
    transition_to: str | None = None
    state_reads: Mapping[str, Any] = field(default_factory=dict)
    state_writes: Mapping[str, Any] = field(default_factory=dict)
    request_body_sha256: str | None = None
    wire_str: str | None = None
    raw_ollama_tool_calls_json: str | None = None
    dispatch_validation: Mapping[str, Any] | None = None
    final_reply: str | None = None
    outcome: str | None = None
    consumes_model_response: bool = False
    consumes_tool_response: bool = False


@dataclass(frozen=True)
class ObservedReplayStep:
    """Observed step emitted by an offline replay execution."""

    step_index: int
    step_id: str
    node_name: str | None = None
    transition_to: str | None = None
    state_reads: Mapping[str, Any] = field(default_factory=dict)
    state_writes: Mapping[str, Any] = field(default_factory=dict)
    request_body_sha256: str | None = None
    wire_str: str | None = None
    raw_ollama_tool_calls_json: str | None = None
    dispatch_validation: Mapping[str, Any] | None = None
    final_reply: str | None = None
    outcome: str | None = None
    consumes_model_response: bool = False
    consumes_tool_response: bool = False


@dataclass(frozen=True)
class QueueUsageSummary:
    """Accounting of recorded vs observed model and tool queue consumption."""

    expected_model_calls: int
    observed_model_calls: int
    extra_model_calls: int
    unconsumed_model_entries: int
    expected_tool_calls: int
    observed_tool_calls: int
    extra_tool_calls: int
    unconsumed_tool_entries: int

    @property
    def balanced(self) -> bool:
        return (
            self.extra_model_calls == 0
            and self.unconsumed_model_entries == 0
            and self.extra_tool_calls == 0
            and self.unconsumed_tool_entries == 0
        )

    def to_safe_dict(self) -> dict[str, int | bool]:
        return {
            "expected_model_calls": self.expected_model_calls,
            "observed_model_calls": self.observed_model_calls,
            "extra_model_calls": self.extra_model_calls,
            "unconsumed_model_entries": self.unconsumed_model_entries,
            "expected_tool_calls": self.expected_tool_calls,
            "observed_tool_calls": self.observed_tool_calls,
            "extra_tool_calls": self.extra_tool_calls,
            "unconsumed_tool_entries": self.unconsumed_tool_entries,
            "balanced": self.balanced,
        }


@dataclass(frozen=True)
class ReplayComparisonReport:
    """Safe, secret-audited first-divergence comparison report separating replay parity from verdict."""

    trace_id: str
    replay_matched: bool
    exact_byte_matched: bool
    original_verdict: str | None
    original_verdict_unchanged: Literal[True]
    steps_compared: int
    last_matched_step: int | None
    last_matched_step_id: str | None
    first_divergence_step: int | None
    first_divergence_step_id: str | None
    first_divergence_field: str | None
    first_divergence_kind: DivergenceKind
    expected_ref: Any
    actual_ref: Any
    detected_before_next_model_response: bool
    raw_vs_semantic: RawVsSemanticComparison | None
    queue_usage: QueueUsageSummary
    violations: tuple[str, ...]

    def to_safe_dict(self) -> dict[str, Any]:
        return {
            "trace_id": self.trace_id,
            "replay_matched": self.replay_matched,
            "exact_byte_matched": self.exact_byte_matched,
            "original_verdict": self.original_verdict,
            "original_verdict_unchanged": self.original_verdict_unchanged,
            "steps_compared": self.steps_compared,
            "last_matched_step": self.last_matched_step,
            "last_matched_step_id": self.last_matched_step_id,
            "first_divergence_step": self.first_divergence_step,
            "first_divergence_step_id": self.first_divergence_step_id,
            "first_divergence_field": self.first_divergence_field,
            "first_divergence_kind": self.first_divergence_kind,
            "expected_ref": self.expected_ref,
            "actual_ref": self.actual_ref,
            "detected_before_next_model_response": self.detected_before_next_model_response,
            "raw_vs_semantic": (
                self.raw_vs_semantic.to_safe_dict() if self.raw_vs_semantic is not None else None
            ),
            "queue_usage": self.queue_usage.to_safe_dict(),
            "violations": list(self.violations),
        }


def _hash_text_ref(raw: str | None) -> str | None:
    if raw is None:
        return None
    encoded = raw.encode("utf-8")
    return f"sha256:{_sha256_bytes(encoded)} len={len(encoded)}"


def _safe_value_ref(
    value: Any,
    *,
    force_hash: bool = False,
    forbidden_canaries: Sequence[str] = (),
) -> Any:
    """Return a safe technical reference (primitive or SHA-256 digest), never raw secrets or user text."""
    if value is None:
        return None
    if force_hash:
        if isinstance(value, str):
            return _hash_text_ref(value)
        encoded = _canonical_json_bytes(_to_plain_json(value))
        return f"sha256:{_sha256_bytes(encoded)} len={len(encoded)}"
    if isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, str):
        if (
            len(value) <= 64
            and is_safe_technical_id(value)
            and not contains_secret_or_forbidden_material(
                value, raw_secrets=forbidden_canaries, check_ipv4=True
            )
        ):
            return value
        return _hash_text_ref(value)
    plain = _to_plain_json(value)
    encoded = _canonical_json_bytes(plain)
    return f"sha256:{_sha256_bytes(encoded)} len={len(encoded)}"


def _first_mapping_diff(
    expected_map: Mapping[str, Any],
    actual_map: Mapping[str, Any],
) -> tuple[str, Any, Any] | None:
    for key in sorted(set(expected_map.keys()) | set(actual_map.keys())):
        in_exp = key in expected_map
        in_act = key in actual_map
        if not in_exp:
            return key, None, actual_map[key]
        if not in_act:
            return key, expected_map[key], None
        if not strict_json_equal(_to_plain_json(expected_map[key]), _to_plain_json(actual_map[key])):
            return key, expected_map[key], actual_map[key]
    return None


def compare_replay_execution(
    *,
    trace_id: str,
    expected_steps: Sequence[RecordedStepExpectation],
    observed_steps: Sequence[ObservedReplayStep],
    original_verdict: str | None = None,
    expected_model_queue_size: int | None = None,
    observed_model_calls: int | None = None,
    expected_tool_queue_size: int | None = None,
    observed_tool_calls: int | None = None,
    forbidden_canaries: Sequence[str] = (),
) -> ReplayComparisonReport:
    """Compare recorded vs observed replay steps in order and report the FIRST divergence safely.

    - Detects raw byte key-order diffs in ``wire_str`` / ``raw_ollama_tool_calls_json`` and
      ``request_body_sha256`` BEFORE the next model response is consumed.
    - Reports both queue overruns and unconsumed leftovers.
    - Explicitly separates ``replay_matched`` from ``original_verdict`` (``original_verdict_unchanged=True``).
    - Self-audits the rendered report dictionary via ``contains_secret_or_forbidden_material``.
    """
    safe_trace_id = (
        trace_id
        if is_safe_technical_id(trace_id)
        and not contains_secret_or_forbidden_material(
            trace_id, raw_secrets=forbidden_canaries, check_ipv4=True
        )
        else f"sha256:{_sha256_bytes(trace_id.encode('utf-8'))[:16]}"
    )
    safe_verdict = (
        original_verdict
        if original_verdict is None
        or (
            is_safe_technical_id(original_verdict)
            and not contains_secret_or_forbidden_material(
                original_verdict, raw_secrets=forbidden_canaries, check_ipv4=True
            )
        )
        else "redacted_verdict"
    )

    exp_model_total = (
        expected_model_queue_size
        if expected_model_queue_size is not None
        else sum(1 for step in expected_steps if step.consumes_model_response)
    )
    obs_model_total = (
        observed_model_calls
        if observed_model_calls is not None
        else sum(1 for step in observed_steps if step.consumes_model_response)
    )
    exp_tool_total = (
        expected_tool_queue_size
        if expected_tool_queue_size is not None
        else sum(1 for step in expected_steps if step.consumes_tool_response)
    )
    obs_tool_total = (
        observed_tool_calls
        if observed_tool_calls is not None
        else sum(1 for step in observed_steps if step.consumes_tool_response)
    )

    queue_usage = QueueUsageSummary(
        expected_model_calls=exp_model_total,
        observed_model_calls=obs_model_total,
        extra_model_calls=max(0, obs_model_total - exp_model_total),
        unconsumed_model_entries=max(0, exp_model_total - obs_model_total),
        expected_tool_calls=exp_tool_total,
        observed_tool_calls=obs_tool_total,
        extra_tool_calls=max(0, obs_tool_total - exp_tool_total),
        unconsumed_tool_entries=max(0, exp_tool_total - obs_tool_total),
    )

    steps_compared = 0
    last_matched_step: int | None = None
    last_matched_step_id: str | None = None
    first_div_step: int | None = None
    first_div_step_id: str | None = None
    first_div_field: str | None = None
    first_div_kind: DivergenceKind = "none"
    expected_ref: Any = None
    actual_ref: Any = None
    raw_vs_semantic: RawVsSemanticComparison | None = None
    detected_before_next_model = False
    violations: list[str] = []

    def _safe_step_id(step_id: str) -> str:
        if is_safe_technical_id(step_id) and not contains_secret_or_forbidden_material(
            step_id, raw_secrets=forbidden_canaries, check_ipv4=True
        ):
            return step_id
        return f"step:{_sha256_bytes(step_id.encode('utf-8'))[:12]}"

    paired_len = min(len(expected_steps), len(observed_steps))
    for idx in range(paired_len):
        exp = expected_steps[idx]
        obs = observed_steps[idx]
        step_idx = exp.step_index
        step_id_safe = _safe_step_id(exp.step_id)
        remaining_model_after = any(s.consumes_model_response for s in expected_steps[idx + 1 :])

        # 1. Node identity
        if exp.node_name != obs.node_name:
            first_div_step = step_idx
            first_div_step_id = step_id_safe
            first_div_field = "node_name"
            first_div_kind = "transition"
            expected_ref = _safe_value_ref(exp.node_name, forbidden_canaries=forbidden_canaries)
            actual_ref = _safe_value_ref(obs.node_name, forbidden_canaries=forbidden_canaries)
            detected_before_next_model = remaining_model_after or exp.consumes_model_response
            violations.append(f"step={step_idx}:transition:node_name")
            break

        # 2. State reads
        reads_diff = _first_mapping_diff(exp.state_reads, obs.state_reads)
        if reads_diff is not None:
            key, exp_v, act_v = reads_diff
            first_div_step = step_idx
            first_div_step_id = step_id_safe
            first_div_field = f"state_reads.{key}"
            first_div_kind = "state_read"
            expected_ref = _safe_value_ref(exp_v, forbidden_canaries=forbidden_canaries)
            actual_ref = _safe_value_ref(act_v, forbidden_canaries=forbidden_canaries)
            detected_before_next_model = remaining_model_after or exp.consumes_model_response
            violations.append(f"step={step_idx}:state_read:{key}")
            break

        # 3. wire_str / ToolMessage.content (byte-exact vs semantic JSON BEFORE next model response!)
        if exp.wire_str is not None or obs.wire_str is not None:
            if exp.wire_str is None or obs.wire_str is None:
                first_div_step = step_idx
                first_div_step_id = step_id_safe
                first_div_field = "wire_str"
                first_div_kind = "wire_str_semantic"
                expected_ref = _hash_text_ref(exp.wire_str)
                actual_ref = _hash_text_ref(obs.wire_str)
                detected_before_next_model = True
                violations.append(f"step={step_idx}:wire_str_semantic")
                break
            cmp_wire = compare_json_and_raw_bytes(
                expected_raw=exp.wire_str,
                actual_raw=obs.wire_str,
                label="wire_str",
            )
            if cmp_wire.status != "exact_match":
                first_div_step = step_idx
                first_div_step_id = step_id_safe
                first_div_field = "wire_str"
                first_div_kind = (
                    "wire_str_raw_bytes"
                    if cmp_wire.status == "key_order_or_formatting_diff"
                    else "wire_str_semantic"
                )
                expected_ref = f"sha256:{cmp_wire.expected_sha256} len={cmp_wire.expected_byte_len}"
                actual_ref = f"sha256:{cmp_wire.actual_sha256} len={cmp_wire.actual_byte_len}"
                raw_vs_semantic = cmp_wire
                detected_before_next_model = True
                violations.append(f"step={step_idx}:{first_div_kind}")
                break

        # 4. request_body_sha256 (exact prepared POST body BEFORE consuming model response!)
        if exp.request_body_sha256 != obs.request_body_sha256:
            first_div_step = step_idx
            first_div_step_id = step_id_safe
            first_div_field = "request_body_sha256"
            first_div_kind = "request_body_hash"
            expected_ref = _safe_value_ref(exp.request_body_sha256, forbidden_canaries=forbidden_canaries)
            actual_ref = _safe_value_ref(obs.request_body_sha256, forbidden_canaries=forbidden_canaries)
            detected_before_next_model = True
            violations.append(f"step={step_idx}:request_body_hash")
            break

        # 5. raw_ollama_tool_calls_json
        if exp.raw_ollama_tool_calls_json is not None or obs.raw_ollama_tool_calls_json is not None:
            if exp.raw_ollama_tool_calls_json is None or obs.raw_ollama_tool_calls_json is None:
                first_div_step = step_idx
                first_div_step_id = step_id_safe
                first_div_field = "raw_ollama_tool_calls_json"
                first_div_kind = "tool_calls_semantic"
                expected_ref = _hash_text_ref(exp.raw_ollama_tool_calls_json)
                actual_ref = _hash_text_ref(obs.raw_ollama_tool_calls_json)
                detected_before_next_model = remaining_model_after
                violations.append(f"step={step_idx}:tool_calls_semantic")
                break
            cmp_tc = compare_json_and_raw_bytes(
                expected_raw=exp.raw_ollama_tool_calls_json,
                actual_raw=obs.raw_ollama_tool_calls_json,
                label="raw_ollama_tool_calls_json",
            )
            if cmp_tc.status != "exact_match":
                first_div_step = step_idx
                first_div_step_id = step_id_safe
                first_div_field = "raw_ollama_tool_calls_json"
                first_div_kind = (
                    "tool_calls_raw_bytes"
                    if cmp_tc.status == "key_order_or_formatting_diff"
                    else "tool_calls_semantic"
                )
                expected_ref = f"sha256:{cmp_tc.expected_sha256} len={cmp_tc.expected_byte_len}"
                actual_ref = f"sha256:{cmp_tc.actual_sha256} len={cmp_tc.actual_byte_len}"
                raw_vs_semantic = cmp_tc
                detected_before_next_model = remaining_model_after or True
                violations.append(f"step={step_idx}:{first_div_kind}")
                break

        # 6. dispatch_validation (strict NULL preservation)
        if exp.dispatch_validation is not None or obs.dispatch_validation is not None:
            if exp.dispatch_validation is None or obs.dispatch_validation is None:
                first_div_step = step_idx
                first_div_step_id = step_id_safe
                first_div_field = "dispatch_validation"
                first_div_kind = "dispatch_validation"
                expected_ref = _safe_value_ref(exp.dispatch_validation, forbidden_canaries=forbidden_canaries)
                actual_ref = _safe_value_ref(obs.dispatch_validation, forbidden_canaries=forbidden_canaries)
                detected_before_next_model = remaining_model_after
                violations.append(f"step={step_idx}:dispatch_validation")
                break
            dv_diff = _first_mapping_diff(exp.dispatch_validation, obs.dispatch_validation)
            if dv_diff is not None:
                key, exp_v, act_v = dv_diff
                first_div_step = step_idx
                first_div_step_id = step_id_safe
                first_div_field = f"dispatch_validation.{key}"
                first_div_kind = "dispatch_validation"
                expected_ref = _safe_value_ref(exp_v, forbidden_canaries=forbidden_canaries)
                actual_ref = _safe_value_ref(act_v, forbidden_canaries=forbidden_canaries)
                detected_before_next_model = remaining_model_after
                violations.append(f"step={step_idx}:dispatch_validation:{key}")
                break

        # 7. state_writes (mutated state field in executed transition)
        writes_diff = _first_mapping_diff(exp.state_writes, obs.state_writes)
        if writes_diff is not None:
            key, exp_v, act_v = writes_diff
            first_div_step = step_idx
            first_div_step_id = step_id_safe
            first_div_field = f"state_writes.{key}"
            first_div_kind = "state_field"
            expected_ref = _safe_value_ref(exp_v, forbidden_canaries=forbidden_canaries)
            actual_ref = _safe_value_ref(act_v, forbidden_canaries=forbidden_canaries)
            detected_before_next_model = remaining_model_after
            violations.append(f"step={step_idx}:state_field:{key}")
            break

        # 8. transition_to
        if exp.transition_to != obs.transition_to:
            first_div_step = step_idx
            first_div_step_id = step_id_safe
            first_div_field = "transition_to"
            first_div_kind = "transition"
            expected_ref = _safe_value_ref(exp.transition_to, forbidden_canaries=forbidden_canaries)
            actual_ref = _safe_value_ref(obs.transition_to, forbidden_canaries=forbidden_canaries)
            detected_before_next_model = remaining_model_after
            violations.append(f"step={step_idx}:transition:transition_to")
            break

        # 9. final_reply (ALWAYS hashed so private/user text never enters the report!)
        if exp.final_reply != obs.final_reply:
            first_div_step = step_idx
            first_div_step_id = step_id_safe
            first_div_field = "final_reply"
            first_div_kind = "final_reply"
            expected_ref = _hash_text_ref(exp.final_reply)
            actual_ref = _hash_text_ref(obs.final_reply)
            detected_before_next_model = remaining_model_after
            violations.append(f"step={step_idx}:final_reply")
            break

        # 10. outcome
        if exp.outcome != obs.outcome:
            first_div_step = step_idx
            first_div_step_id = step_id_safe
            first_div_field = "outcome"
            first_div_kind = "outcome"
            expected_ref = _safe_value_ref(exp.outcome, forbidden_canaries=forbidden_canaries)
            actual_ref = _safe_value_ref(obs.outcome, forbidden_canaries=forbidden_canaries)
            detected_before_next_model = remaining_model_after
            violations.append(f"step={step_idx}:outcome")
            break

        last_matched_step = step_idx
        last_matched_step_id = step_id_safe
        steps_compared += 1

    # Queue overrun / unconsumed checks (always recorded in violations).
    if queue_usage.extra_model_calls > 0:
        violations.append(f"queue_overrun:model_extra={queue_usage.extra_model_calls}")
    if queue_usage.unconsumed_model_entries > 0:
        violations.append(f"queue_unconsumed:model_left={queue_usage.unconsumed_model_entries}")
    if queue_usage.extra_tool_calls > 0:
        violations.append(f"queue_overrun:tool_extra={queue_usage.extra_tool_calls}")
    if queue_usage.unconsumed_tool_entries > 0:
        violations.append(f"queue_unconsumed:tool_left={queue_usage.unconsumed_tool_entries}")

    if first_div_kind == "none":
        if len(observed_steps) > len(expected_steps):
            extra_step = observed_steps[len(expected_steps)]
            first_div_step = extra_step.step_index
            first_div_step_id = _safe_step_id(extra_step.step_id)
            if queue_usage.extra_model_calls > 0 or queue_usage.extra_tool_calls > 0:
                first_div_kind = "queue_overrun"
                first_div_field = "model_queue" if queue_usage.extra_model_calls > 0 else "tool_queue"
            else:
                first_div_kind = "step_count_mismatch"
                first_div_field = "steps"
            expected_ref = len(expected_steps)
            actual_ref = len(observed_steps)
            violations.append(f"step={first_div_step}:{first_div_kind}")
        elif len(observed_steps) < len(expected_steps):
            missing_step = expected_steps[len(observed_steps)]
            first_div_step = missing_step.step_index
            first_div_step_id = _safe_step_id(missing_step.step_id)
            if queue_usage.unconsumed_model_entries > 0 or queue_usage.unconsumed_tool_entries > 0:
                first_div_kind = "queue_unconsumed"
                first_div_field = "model_queue" if queue_usage.unconsumed_model_entries > 0 else "tool_queue"
            else:
                first_div_kind = "missing_step"
                first_div_field = "steps"
            expected_ref = len(expected_steps)
            actual_ref = len(observed_steps)
            violations.append(f"step={first_div_step}:{first_div_kind}")
        elif not queue_usage.balanced:
            if queue_usage.extra_model_calls > 0:
                first_div_kind = "queue_overrun"
                first_div_field = "model_queue"
                expected_ref = queue_usage.expected_model_calls
                actual_ref = queue_usage.observed_model_calls
            elif queue_usage.unconsumed_model_entries > 0:
                first_div_kind = "queue_unconsumed"
                first_div_field = "model_queue"
                expected_ref = queue_usage.expected_model_calls
                actual_ref = queue_usage.observed_model_calls
            elif queue_usage.extra_tool_calls > 0:
                first_div_kind = "queue_overrun"
                first_div_field = "tool_queue"
                expected_ref = queue_usage.expected_tool_calls
                actual_ref = queue_usage.observed_tool_calls
            else:
                first_div_kind = "queue_unconsumed"
                first_div_field = "tool_queue"
                expected_ref = queue_usage.expected_tool_calls
                actual_ref = queue_usage.observed_tool_calls

    matched = first_div_kind == "none" and queue_usage.balanced
    exact_byte = matched and (raw_vs_semantic is None or raw_vs_semantic.raw_bytes_equal)

    report = ReplayComparisonReport(
        trace_id=safe_trace_id,
        replay_matched=matched,
        exact_byte_matched=exact_byte,
        original_verdict=safe_verdict,
        original_verdict_unchanged=True,
        steps_compared=steps_compared,
        last_matched_step=last_matched_step,
        last_matched_step_id=last_matched_step_id,
        first_divergence_step=first_div_step,
        first_divergence_step_id=first_div_step_id,
        first_divergence_field=first_div_field,
        first_divergence_kind=first_div_kind,
        expected_ref=expected_ref,
        actual_ref=actual_ref,
        detected_before_next_model_response=detected_before_next_model,
        raw_vs_semantic=raw_vs_semantic,
        queue_usage=queue_usage,
        violations=tuple(dict.fromkeys(violations)),
    )

    # Mandatory second-line self-audit: zero secrets, IPs, forbidden keys, or private message canaries.
    rendered = report.to_safe_dict()
    if contains_secret_or_forbidden_material(
        rendered,
        raw_secrets=forbidden_canaries,
        check_ipv4=True,
    ):
        raise BundleSecretLeakError("Rendered ReplayComparisonReport failed secret/PII self-audit.")
    return report


# ---------------------------------------------------------------------------
# Zero-External-Call Isolation Guard & Deterministic Clocks/IDs (04.7 / T08)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class BoundaryCounter:
    """Invocation counters for one external boundary (safe numbers only; zero raw call args)."""

    call_count: int
    await_count: int = 0


@dataclass(frozen=True)
class IsolationCheckReport:
    """Consolidated zero-external-call proof across all 5 live boundaries and HTTPX."""

    isolated: bool
    boundary_counts: dict[str, BoundaryCounter]
    httpx_requests_count: int
    violations: tuple[str, ...]

    def to_safe_dict(self) -> dict[str, Any]:
        return {
            "isolated": self.isolated,
            "boundary_counts": {
                k: {"call_count": v.call_count, "await_count": v.await_count}
                for k, v in self.boundary_counts.items()
            },
            "httpx_requests_count": self.httpx_requests_count,
            "violations": list(self.violations),
        }


@dataclass(frozen=True)
class _BoundaryPatchTarget:
    boundary: ExternalBoundaryKind
    module_path: str
    class_name: str | None
    attr_name: str
    is_async: bool

    @property
    def label(self) -> str:
        if self.class_name is None:
            return f"{self.module_path}.{self.attr_name}"
        return f"{self.module_path}.{self.class_name}.{self.attr_name}"


_LIVE_BOUNDARY_TARGETS: tuple[_BoundaryPatchTarget, ...] = (
    _BoundaryPatchTarget(
        boundary="model_http",
        module_path="stackhand.inference.client",
        class_name="OllamaAttempt",
        attr_name="_attempt_prepared_unlocked",
        is_async=True,
    ),
    _BoundaryPatchTarget(
        boundary="codex_judge",
        module_path="stackhand.eval.judge",
        class_name="CodexJudgeClient",
        attr_name="invoke",
        is_async=False,
    ),
    _BoundaryPatchTarget(
        boundary="ssh_connect",
        module_path="asyncssh",
        class_name=None,
        attr_name="connect",
        is_async=True,
    ),
    _BoundaryPatchTarget(
        boundary="toolkit_installer",
        module_path="stackhand.handles.lifecycle",
        class_name="SystemToolkitInstaller",
        attr_name="install",
        is_async=True,
    ),
    _BoundaryPatchTarget(
        boundary="toolkit_installer",
        module_path="stackhand.handles.lifecycle",
        class_name="SystemToolkitInstaller",
        attr_name="reconcile_install",
        is_async=True,
    ),
    _BoundaryPatchTarget(
        boundary="toolkit_installer",
        module_path="stackhand.handles.lifecycle",
        class_name="SystemToolkitInstaller",
        attr_name="compensate_install",
        is_async=True,
    ),
    _BoundaryPatchTarget(
        boundary="toolkit_installer",
        module_path="stackhand.handles.lifecycle",
        class_name="SystemToolkitInstaller",
        attr_name="compensate",
        is_async=True,
    ),
    _BoundaryPatchTarget(
        boundary="toolkit_installer",
        module_path="stackhand.handles.lifecycle",
        class_name="SystemServerRemover",
        attr_name="remove",
        is_async=True,
    ),
    _BoundaryPatchTarget(
        boundary="otlp_exporter",
        module_path="opentelemetry.exporter.otlp.proto.http.trace_exporter",
        class_name="OTLPSpanExporter",
        attr_name="export",
        is_async=False,
    ),
)


class ReplayIsolationGuard:
    """Context manager patching all 5 live external boundaries with fail-fast counting stubs.

    - Resolves real patch targets lazily on ``__enter__`` so importing ``replay_bundle.py``
      never breaches the client import firewall.
    - Increments ``call_count`` (and ``await_count`` for async stubs) BEFORE raising
      ``ExternalBoundaryViolationError``, so swallowed exceptions and unawaited coroutine calls
      always trip ``build_report().isolated == False``.
    - Stores only integer counts in ``IsolationCheckReport`` and clears mock argument buffers
      on exit so no raw URLs or credentials are retained.
    """

    def __init__(self) -> None:
        self._stack: ExitStack | None = None
        self._mocks_by_boundary: dict[ExternalBoundaryKind, list[Mock | AsyncMock]] = {
            kind: [] for kind in EXTERNAL_BOUNDARY_KINDS
        }
        self._final_counts: dict[ExternalBoundaryKind, BoundaryCounter] | None = None
        self._active: bool = False

    def _current_counts(self) -> dict[ExternalBoundaryKind, BoundaryCounter]:
        if not self._active and self._final_counts is not None:
            return dict(self._final_counts)
        counts: dict[ExternalBoundaryKind, BoundaryCounter] = {}
        for kind in EXTERNAL_BOUNDARY_KINDS:
            call_total = 0
            await_total = 0
            for stub in self._mocks_by_boundary[kind]:
                call_total += int(stub.call_count)
                if isinstance(stub, AsyncMock):
                    await_total += int(stub.await_count)
            counts[kind] = BoundaryCounter(call_count=call_total, await_count=await_total)
        return counts

    def _make_stub(self, spec: _BoundaryPatchTarget) -> Mock | AsyncMock:
        boundary = spec.boundary
        label = spec.label

        def _raise_violation(*_args: Any, **_kwargs: Any) -> NoReturn:
            counts = self._current_counts()
            attempt = max(1, counts[boundary].call_count)
            raise ExternalBoundaryViolationError(
                boundary=boundary,
                attempt_count=attempt,
                target=label,
            )

        if spec.is_async:
            return AsyncMock(side_effect=_raise_violation)
        return Mock(side_effect=_raise_violation)

    def __enter__(self) -> Self:
        if self._active:
            raise RuntimeError("ReplayIsolationGuard is already active.")
        stack = ExitStack()
        self._mocks_by_boundary = {kind: [] for kind in EXTERNAL_BOUNDARY_KINDS}
        self._final_counts = None
        try:
            for spec in _LIVE_BOUNDARY_TARGETS:
                module = importlib.import_module(spec.module_path)
                target_owner: Any = (
                    getattr(module, spec.class_name) if spec.class_name is not None else module
                )
                if not hasattr(target_owner, spec.attr_name):
                    raise AttributeError(f"Expected live boundary attribute {spec.label} does not exist.")
                stub = self._make_stub(spec)
                self._mocks_by_boundary[spec.boundary].append(stub)
                stack.enter_context(patch.object(target_owner, spec.attr_name, new=stub))
        except Exception:
            stack.close()
            self._mocks_by_boundary = {kind: [] for kind in EXTERNAL_BOUNDARY_KINDS}
            raise

        self._stack = stack
        self._active = True
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None:
        if self._active:
            self._final_counts = self._current_counts()
            # Clear mock call argument buffers so no secrets/URLs linger after exit.
            for stubs in self._mocks_by_boundary.values():
                for stub in stubs:
                    stub.reset_mock(return_value=False, side_effect=False)
            if self._stack is not None:
                self._stack.close()
            self._stack = None
            self._active = False

    async def __aenter__(self) -> Self:
        return self.__enter__()

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None:
        self.__exit__(exc_type, exc_val, exc_tb)

    def build_report(
        self,
        *,
        httpx_requests_count: int | None = None,
        httpx_mock: Any | None = None,
    ) -> IsolationCheckReport:
        """Build a safe numeric ``IsolationCheckReport`` from boundary counters and optional ``httpx_mock``."""
        counts = self._current_counts()
        if httpx_requests_count is None and httpx_mock is not None:
            effective_httpx = len(httpx_mock.get_requests())
        else:
            effective_httpx = int(httpx_requests_count or 0)
        if effective_httpx < 0:
            raise ValueError("httpx_requests_count must be >= 0.")

        violations: list[str] = []
        for kind in EXTERNAL_BOUNDARY_KINDS:
            counter = counts[kind]
            if counter.call_count > 0 or counter.await_count > 0:
                violations.append(f"{kind}:call_count={counter.call_count},await_count={counter.await_count}")
        if effective_httpx > 0:
            violations.append(f"httpx_requests:count={effective_httpx}")

        return IsolationCheckReport(
            isolated=not violations,
            boundary_counts={k: counts[k] for k in EXTERNAL_BOUNDARY_KINDS},
            httpx_requests_count=effective_httpx,
            violations=tuple(violations),
        )

    def assert_isolated(
        self,
        *,
        httpx_requests_count: int | None = None,
        httpx_mock: Any | None = None,
    ) -> IsolationCheckReport:
        """Return ``IsolationCheckReport`` if isolated, else raise ``ExternalBoundaryViolationError``."""
        report = self.build_report(
            httpx_requests_count=httpx_requests_count,
            httpx_mock=httpx_mock,
        )
        if not report.isolated:
            for kind in EXTERNAL_BOUNDARY_KINDS:
                counter = report.boundary_counts[kind]
                if counter.call_count > 0 or counter.await_count > 0:
                    raise ExternalBoundaryViolationError(
                        boundary=kind,
                        attempt_count=max(counter.call_count, counter.await_count),
                    )
            raise ExternalBoundaryViolationError(
                boundary="model_http",
                attempt_count=report.httpx_requests_count,
                target="httpx_mock",
            )
        return report

    @classmethod
    def _step_sync_coro(cls, coro: Any, *, expected_boundary: ExternalBoundaryKind) -> None:
        try:
            coro.send(None)
        except ExternalBoundaryViolationError as exc:
            if exc.boundary != expected_boundary:
                raise AssertionError(
                    f"Expected boundary {expected_boundary!r}, got {exc.boundary!r}."
                ) from exc
            return
        finally:
            coro.close()
        raise AssertionError(f"Stub for {expected_boundary!r} failed to raise violation.")

    @classmethod
    def run_positive_self_test(cls) -> dict[ExternalBoundaryKind, int]:
        """Intentionally trigger every live boundary stub inside a fresh guard and prove counter == 1."""
        with cls() as guard:
            client_mod = importlib.import_module("stackhand.inference.client")
            judge_mod = importlib.import_module("stackhand.eval.judge")
            asyncssh_mod = importlib.import_module("asyncssh")
            lifecycle_mod = importlib.import_module("stackhand.handles.lifecycle")
            otlp_mod = importlib.import_module("opentelemetry.exporter.otlp.proto.http.trace_exporter")

            # 1. model_http (async)
            cls._step_sync_coro(
                client_mod.OllamaAttempt._attempt_prepared_unlocked(None, None),
                expected_boundary="model_http",
            )

            # 2. codex_judge (sync)
            try:
                judge_mod.CodexJudgeClient.invoke(None, system_prompt="", user_json="{}")
            except ExternalBoundaryViolationError as exc:
                if exc.boundary != "codex_judge":
                    raise AssertionError(f"Unexpected boundary {exc.boundary!r}.") from exc
            else:
                raise AssertionError("codex_judge stub failed to raise violation.")

            # 3. ssh_connect (async)
            cls._step_sync_coro(
                asyncssh_mod.connect("127.0.0.1"),
                expected_boundary="ssh_connect",
            )

            # 4. toolkit_installer (async)
            cls._step_sync_coro(
                lifecycle_mod.SystemToolkitInstaller.install(None),
                expected_boundary="toolkit_installer",
            )

            # 5. otlp_exporter (sync)
            try:
                otlp_mod.OTLPSpanExporter.export(None, ())
            except ExternalBoundaryViolationError as exc:
                if exc.boundary != "otlp_exporter":
                    raise AssertionError(f"Unexpected boundary {exc.boundary!r}.") from exc
            else:
                raise AssertionError("otlp_exporter stub failed to raise violation.")

            report = guard.build_report()

        if report.isolated:
            raise AssertionError("Positive self-test expected isolated=False.")
        result: dict[ExternalBoundaryKind, int] = {}
        for kind in EXTERNAL_BOUNDARY_KINDS:
            counter = report.boundary_counts[kind]
            if counter.call_count != 1:
                raise AssertionError(
                    f"Positive self-test expected {kind}.call_count == 1, got {counter.call_count}."
                )
            result[kind] = counter.call_count
        return result

    @classmethod
    async def run_positive_self_test_async(cls) -> dict[ExternalBoundaryKind, int]:
        """Async variant genuinely awaiting all async boundary stubs and proving each counter == 1."""
        async with cls() as guard:
            client_mod = importlib.import_module("stackhand.inference.client")
            judge_mod = importlib.import_module("stackhand.eval.judge")
            asyncssh_mod = importlib.import_module("asyncssh")
            lifecycle_mod = importlib.import_module("stackhand.handles.lifecycle")
            otlp_mod = importlib.import_module("opentelemetry.exporter.otlp.proto.http.trace_exporter")

            # 1. model_http
            try:
                await client_mod.OllamaAttempt._attempt_prepared_unlocked(None, None)
            except ExternalBoundaryViolationError as exc:
                assert exc.boundary == "model_http"
            else:
                raise AssertionError("model_http stub failed to raise violation.")

            # 2. codex_judge
            try:
                judge_mod.CodexJudgeClient.invoke(None, system_prompt="", user_json="{}")
            except ExternalBoundaryViolationError as exc:
                assert exc.boundary == "codex_judge"
            else:
                raise AssertionError("codex_judge stub failed to raise violation.")

            # 3. ssh_connect
            try:
                await asyncssh_mod.connect("127.0.0.1")
            except ExternalBoundaryViolationError as exc:
                assert exc.boundary == "ssh_connect"
            else:
                raise AssertionError("ssh_connect stub failed to raise violation.")

            # 4. toolkit_installer
            try:
                await lifecycle_mod.SystemToolkitInstaller.install(None)
            except ExternalBoundaryViolationError as exc:
                assert exc.boundary == "toolkit_installer"
            else:
                raise AssertionError("toolkit_installer stub failed to raise violation.")

            # 5. otlp_exporter
            try:
                otlp_mod.OTLPSpanExporter.export(None, ())
            except ExternalBoundaryViolationError as exc:
                assert exc.boundary == "otlp_exporter"
            else:
                raise AssertionError("otlp_exporter stub failed to raise violation.")

            report = guard.build_report()

        if report.isolated:
            raise AssertionError("Async positive self-test expected isolated=False.")
        result: dict[ExternalBoundaryKind, int] = {}
        for kind in EXTERNAL_BOUNDARY_KINDS:
            counter = report.boundary_counts[kind]
            if counter.call_count != 1:
                raise AssertionError(
                    f"Async positive self-test expected {kind}.call_count == 1, got {counter.call_count}."
                )
            result[kind] = counter.call_count
        return result


def _parse_utc_datetime(value: datetime | str) -> datetime:
    if isinstance(value, datetime):
        if value.tzinfo is None:
            raise ValueError("StrictSequenceClock requires timezone-aware UTC datetimes.")
        return value.astimezone(UTC)
    if isinstance(value, str):
        stripped = value.strip()
        if not stripped:
            raise ValueError("StrictSequenceClock timestamp string must be non-empty.")
        normalized = stripped[:-1] + "+00:00" if stripped.endswith("Z") else stripped
        parsed = datetime.fromisoformat(normalized)
        if parsed.tzinfo is None:
            raise ValueError("StrictSequenceClock ISO timestamp must include timezone offset/Z.")
        return parsed.astimezone(UTC)
    raise TypeError(f"Expected datetime or ISO str, got {type(value).__name__}.")


class StrictSequenceClock:
    """Deterministic finite scenario clock backed by ``unittest.mock.Mock(side_effect=...)`` (``04a``)."""

    def __init__(
        self,
        timestamps: Sequence[datetime | str],
        *,
        source: str = "scenario_clock",
    ) -> None:
        if not isinstance(source, str) or not source.strip():
            raise ValueError("StrictSequenceClock.source must be a non-empty string.")
        self._source = source.strip()
        self._timestamps: tuple[datetime, ...] = tuple(_parse_utc_datetime(ts) for ts in timestamps)
        self._mock = Mock(side_effect=list(self._timestamps))
        self._consumed = 0

    @classmethod
    def from_clocks_payload(cls, clocks: Mapping[str, Any]) -> StrictSequenceClock:
        """Build a ``StrictSequenceClock`` from ``clocks.json`` ``scenario_ticks``."""
        raw_ticks = clocks.get("scenario_ticks")
        if not isinstance(raw_ticks, Sequence) or isinstance(raw_ticks, (str, bytes)):
            raise ReplayBundleError("clocks payload missing 'scenario_ticks' sequence.")
        ticks: list[datetime | str] = []
        source = str(clocks.get("clock_source") or "scenario_clock")
        for tick in raw_ticks:
            if not isinstance(tick, Mapping) or "ts" not in tick:
                raise ReplayBundleError("Each scenario_ticks entry must be an object with 'ts'.")
            ticks.append(tick["ts"])
            if isinstance(tick.get("source"), str) and tick["source"].strip():
                source = tick["source"].strip()
        return cls(ticks, source=source)

    @property
    def source(self) -> str:
        return self._source

    @property
    def total(self) -> int:
        return len(self._timestamps)

    @property
    def consumed_count(self) -> int:
        return self._consumed

    @property
    def call_count(self) -> int:
        return int(self._mock.call_count)

    @property
    def remaining(self) -> int:
        return max(0, len(self._timestamps) - self._consumed)

    @property
    def is_exhausted(self) -> bool:
        return self.remaining == 0

    def now(self) -> datetime:
        """Return the next recorded UTC ``datetime`` or raise ``ReplayClockExhaustedError``."""
        try:
            value: datetime = self._mock()
        except StopIteration as exc:
            raise ReplayClockExhaustedError(
                f"StrictSequenceClock ({self._source}) exhausted after {self._consumed} tick(s)."
            ) from exc
        self._consumed += 1
        return value

    def __call__(self) -> datetime:
        return self.now()

    def assert_complete(self) -> None:
        """Raise ``ReplayQueueUnconsumedError`` if recorded clock ticks remain unconsumed."""
        if self.remaining > 0:
            raise ReplayQueueUnconsumedError(
                f"StrictSequenceClock ({self._source}) has {self.remaining} unconsumed tick(s)."
            )


class StrictReplayIdQueue:
    """Deterministic finite ID queue verifying ``purpose`` BEFORE advancing position (``04.2`` / ``04a``)."""

    def __init__(self, ids: Sequence[str], *, purpose: str) -> None:
        if not isinstance(purpose, str) or not purpose.strip() or not is_safe_technical_id(purpose):
            raise ValueError("StrictReplayIdQueue.purpose must be a safe non-empty technical ID.")
        cleaned: list[str] = []
        for idx, item in enumerate(ids):
            if not isinstance(item, str) or not item.strip():
                raise ValueError(f"StrictReplayIdQueue ids[{idx}] must be a non-empty string.")
            cleaned.append(item)
        self._purpose = purpose
        self._ids: tuple[str, ...] = tuple(cleaned)
        self._index = 0

    @property
    def purpose(self) -> str:
        return self._purpose

    @property
    def total(self) -> int:
        return len(self._ids)

    @property
    def consumed_count(self) -> int:
        return self._index

    @property
    def remaining(self) -> int:
        return max(0, len(self._ids) - self._index)

    @property
    def is_exhausted(self) -> bool:
        return self.remaining == 0

    def next_id(self, purpose: str | None = None) -> str:
        """Verify ``purpose`` (if supplied) before returning the next recorded ID."""
        if purpose is not None and purpose != self._purpose:
            raise ReplayIdPurposeMismatchError(
                f"StrictReplayIdQueue purpose mismatch: expected {self._purpose!r}, got {purpose!r}."
            )
        if self._index >= len(self._ids):
            raise ReplayIdQueueExhaustedError(
                f"StrictReplayIdQueue(purpose={self._purpose!r}) exhausted after {self._index} ID(s)."
            )
        value = self._ids[self._index]
        self._index += 1
        return value

    def __call__(self, purpose: str | None = None) -> str:
        return self.next_id(purpose=purpose)

    def assert_complete(self) -> None:
        """Raise ``ReplayQueueUnconsumedError`` if recorded IDs remain unconsumed."""
        if self.remaining > 0:
            raise ReplayQueueUnconsumedError(
                f"StrictReplayIdQueue(purpose={self._purpose!r}) has {self.remaining} unconsumed ID(s)."
            )


__all__ = [
    "BUNDLE_SCHEMA_VERSION",
    "EXTERNAL_BOUNDARY_KINDS",
    "INVENTORY_FILENAME",
    "STRICT_BUNDLE_REQUIRED_FILES",
    "BoundaryCounter",
    "BundleImmutabilityResult",
    "BundleInventoryEntry",
    "BundleRegistryAnchor",
    "BundleSecretLeakError",
    "BundleTier",
    "BundleVerificationIssue",
    "BundleVerificationResult",
    "BundleWriteResult",
    "ClientBundleExportForbiddenError",
    "ClockSnapshotMetadata",
    "DispatchValidationIssue",
    "DivergenceKind",
    "DuplicateJsonKeyError",
    "ExternalBoundaryKind",
    "ExternalBoundaryViolationError",
    "IsolationCheckReport",
    "ManifestCompatibilityResult",
    "ManifestFieldMismatch",
    "ObservedReplayStep",
    "QueueUsageSummary",
    "RawVsSemanticComparison",
    "RawVsSemanticStatus",
    "RecordedStepExpectation",
    "ReplayBundleError",
    "ReplayClockExhaustedError",
    "ReplayComparisonReport",
    "ReplayIdPurposeMismatchError",
    "ReplayIdQueueExhaustedError",
    "ReplayIsolationGuard",
    "ReplayQueueUnconsumedError",
    "StrictReplayIdQueue",
    "StrictSequenceClock",
    "VerifiedReplayBundle",
    "check_manifest_compatibility",
    "compare_json_and_raw_bytes",
    "compare_replay_execution",
    "compute_bundle_directory_digest",
    "load_and_verify_replay_bundle",
    "loads_json_strict",
    "verify_bundle_immutability",
    "write_strict_replay_bundle",
]
