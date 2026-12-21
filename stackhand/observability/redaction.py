"""Canonical Tier-1 secret and private-key detection and scrubbing (pure stdlib, client-safe).

This module uses the Python standard library exclusively so importing it in ``env="client"``
never pulls ``pydantic``, ``sqlalchemy``, ``openinference``, ``phoenix``, ``opentelemetry``,
or ``stackhand.app`` into ``sys.modules``.

Tier separation:
- **Tier 1 (this module)**: SSH/PEM private-key material, secret wrapper objects
  (``SecretStr``, ``SecretBytes``, ``TransportCredentials``), and private-key / API-key
  field names shared across the technical journal, operator trace API, safe logging,
  replay bundles, and failure reports.
- **Tier 2 (``safe_log.py``, ``replay_bundle.py``, ``failures.py``)**: builds on Tier 1
  primitives to enforce stricter PII/IP/prose/export data minimization where required.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any

# Case-insensitive detection of PEM/OpenSSH private-key headers, footers, or bare markers.
PEM_OR_OPENSSH_RE: re.Pattern[str] = re.compile(
    r"-----BEGIN [A-Z0-9 ]*(?:PRIVATE|OPENSSH) KEY-----|"
    r"-----END [A-Z0-9 ]*(?:PRIVATE|OPENSSH) KEY-----|"
    r"OPENSSH PRIVATE KEY",
    re.IGNORECASE,
)

# Full PEM/OpenSSH private-key block with matching END footer.
PEM_BLOCK_RE: re.Pattern[str] = re.compile(
    r"-----BEGIN [A-Z0-9 ]*(?:PRIVATE|OPENSSH) KEY-----"
    r".*?"
    r"-----END [A-Z0-9 ]*(?:PRIVATE|OPENSSH) KEY-----",
    re.IGNORECASE | re.DOTALL,
)

# Truncated PEM/OpenSSH header followed by zero or more base64 body lines (prose sanitization).
PEM_TRUNCATED_RE: re.Pattern[str] = re.compile(
    r"-----BEGIN [A-Z0-9 ]*(?:PRIVATE|OPENSSH) KEY-----"
    r"(?:[ \t]*\r?\n[A-Za-z0-9+/=]{16,})*",
    re.IGNORECASE,
)

# Full-or-truncated PEM/OpenSSH block consuming through END footer or end-of-string (fail-closed).
PEM_PRIVATE_KEY_BLOCK_RE: re.Pattern[str] = re.compile(
    r"-----BEGIN [A-Z0-9 ]*(?:PRIVATE|OPENSSH) KEY-----[\s\S]*?"
    r"(?:-----END [A-Z0-9 ]*(?:PRIVATE|OPENSSH) KEY-----|$)",
    re.IGNORECASE,
)

# SSH public-key blob detector (used by Tier-2 export/bundle/public-prose scanners).
SSH_PUBLIC_KEY_RE: re.Pattern[str] = re.compile(
    r"\b(?:ssh-rsa|ssh-ed25519|ecdsa-sha2-nistp\d+)\s+[A-Za-z0-9+/=]{16,}"
)

# SSH public-key blob with optional trailing user@host comment (for prose sanitization).
SSH_PUBLIC_KEY_WITH_COMMENT_RE: re.Pattern[str] = re.compile(
    r"\b(?:ssh-rsa|ssh-ed25519|ecdsa-sha2-nistp\d+)\s+[A-Za-z0-9+/=]{16,}"
    r"(?:[ \t]+[A-Za-z0-9._%+-]+@[A-Za-z0-9._-]+)?"
)

PRIVATE_KEY_FIELD_NAMES: frozenset[str] = frozenset(
    {
        "ssh_key",
        "ssh-key",
        "ssh.key",
        "conn_ssh_key",
        "conn-ssh-key",
        "conn.ssh.key",
        "private_key",
        "private-key",
        "private.key",
        "phoenix_api_key",
        "phoenix-api-key",
        "phoenix.api.key",
    }
)

FORBIDDEN_SECRET_KEYS: frozenset[str] = PRIVATE_KEY_FIELD_NAMES

FORBIDDEN_SECRET_KEY_SUBSTRINGS: tuple[str, ...] = (
    "ssh_key",
    "ssh-key",
    "ssh.key",
    "private_key",
    "private-key",
    "private.key",
    "phoenix_api_key",
    "phoenix-api-key",
    "phoenix.api.key",
)

_SECRET_OBJECT_CLASS_NAMES: frozenset[str] = frozenset(
    {"SecretStr", "SecretBytes", "TransportCredentials"}
)


class SecretLeakageError(ValueError):
    """Raised when an SSH private key, secret wrapper, or forbidden secret field is detected."""


def is_secret_object(value: Any) -> bool:
    """Return True iff ``value`` is a secret wrapper (``SecretStr``, ``SecretBytes``, ``TransportCredentials``).

    Pure-stdlib duck typing so importing this module never imports ``pydantic`` or ``stackhand.app``.
    """
    if value is None or isinstance(value, (bool, int, float, str, bytes, bytearray)):
        return False
    for cls in type(value).__mro__:
        if cls.__name__ in _SECRET_OBJECT_CLASS_NAMES:
            return True
    return callable(getattr(value, "get_secret_value", None))


def is_forbidden_secret_key(key: Any) -> bool:
    """Return True iff ``key`` matches a Tier-1 forbidden private-key or API-key field name."""
    if not isinstance(key, str):
        return False
    lowered = key.strip().lower()
    if lowered in FORBIDDEN_SECRET_KEYS:
        return True
    return any(sub in lowered for sub in FORBIDDEN_SECRET_KEY_SUBSTRINGS)


def contains_raw_secret_fragment(text: str, raw_secrets: Sequence[str]) -> bool:
    """Return True if ``text`` contains any full or line-level fragment (>= 8 chars) of ``raw_secrets``."""
    for raw_secret in raw_secrets:
        if not isinstance(raw_secret, str) or not raw_secret:
            continue
        if len(raw_secret) >= 8 and raw_secret in text:
            return True
        stripped_secret = raw_secret.strip()
        if len(stripped_secret) >= 8 and stripped_secret in text:
            return True
        for line in raw_secret.splitlines():
            frag = line.strip()
            if len(frag) >= 8 and frag in text:
                return True
    return False


def scrub_private_key_markers(
    text: str,
    *,
    replacement: str = "[REDACTED_PRIVATE_KEY]",
) -> str:
    """Replace full/truncated PEM blocks and any remaining OpenSSH/PEM private-key markers."""
    cleaned = PEM_PRIVATE_KEY_BLOCK_RE.sub(replacement, text)
    if PEM_OR_OPENSSH_RE.search(cleaned):
        cleaned = PEM_OR_OPENSSH_RE.sub(replacement, cleaned)
    return cleaned


def assert_no_secrets(
    value: Any,
    *,
    path: str = "$",
    error_cls: type[Exception] = SecretLeakageError,
) -> None:
    """Reject any secret wrapper object, SSH/private-key dict keys, or PEM/OpenSSH private keys."""
    if is_secret_object(value):
        raise error_cls(f"Secret object is forbidden in journal payload at {path}.")
    if isinstance(value, str):
        if PEM_OR_OPENSSH_RE.search(value):
            raise error_cls(f"PEM private key material is forbidden in journal payload at {path}.")
        return
    if isinstance(value, (bytes, bytearray)):
        decoded = bytes(value).decode("utf-8", errors="replace")
        if PEM_OR_OPENSSH_RE.search(decoded):
            raise error_cls(f"PEM private key material is forbidden in journal payload at {path}.")
        return
    if isinstance(value, Mapping):
        for k, v in value.items():
            if is_forbidden_secret_key(k):
                raise error_cls(f"Secret field {k!r} is forbidden in journal payload at {path}.")
            if isinstance(k, str) and PEM_OR_OPENSSH_RE.search(k):
                raise error_cls(f"PEM private key material is forbidden in journal key at {path}.")
            assert_no_secrets(v, path=f"{path}.{k}", error_cls=error_cls)
        return
    if isinstance(value, Sequence) and not isinstance(value, (bytes, bytearray)):
        for idx, item in enumerate(value):
            assert_no_secrets(item, path=f"{path}[{idx}]", error_cls=error_cls)


def redact_secrets(value: Any) -> Any:
    """Recursively strip SSH-key fields, secret objects, and PEM/OpenSSH blocks before serialization.

    Guarantees ``assert_no_secrets(redact_secrets(x))`` always succeeds.
    """
    if is_secret_object(value):
        return "[REDACTED]"
    if isinstance(value, str):
        return scrub_private_key_markers(value, replacement="[REDACTED_PRIVATE_KEY]")
    if isinstance(value, (bytes, bytearray)):
        decoded = bytes(value).decode("utf-8", errors="replace")
        if PEM_OR_OPENSSH_RE.search(decoded):
            return scrub_private_key_markers(decoded, replacement="[REDACTED_PRIVATE_KEY]").encode("utf-8")
        return value
    if isinstance(value, Mapping):
        cleaned: dict[str, Any] = {}
        for k, v in value.items():
            raw_key_str = str(k)
            if is_forbidden_secret_key(raw_key_str) or PEM_OR_OPENSSH_RE.search(raw_key_str):
                continue
            cleaned[raw_key_str] = redact_secrets(v)
        return cleaned
    if isinstance(value, (list, tuple)):
        return [redact_secrets(item) for item in value]
    return value


def scrub_secret_text(text: str, *, raw_secret: str | None = None) -> str:
    """Scrub PEM/OpenSSH private-key blocks and any full or line-level fragments of ``raw_secret``."""
    cleaned = str(redact_secrets(text))
    if raw_secret:
        cleaned = cleaned.replace(raw_secret, "[REDACTED]")
        stripped_secret = raw_secret.strip()
        if stripped_secret and stripped_secret != raw_secret:
            cleaned = cleaned.replace(stripped_secret, "[REDACTED]")
        for line in raw_secret.splitlines():
            stripped = line.strip()
            if len(stripped) >= 8:
                cleaned = cleaned.replace(stripped, "[REDACTED]")
    return cleaned


def scrub_private_keys_value(value: Any) -> Any:
    """Recursively scrub ONLY raw SSH/PEM private-key blocks and explicit private-key dict fields.

    Unlike ``redact_secrets`` (which omits forbidden keys entirely), this helper preserves
    private-key dict keys with ``"[REDACTED_PRIVATE_KEY]"`` values and leaves non-secret
    diagnostic text (prompts, thinking, tool args/results, stand IPs, hostnames, paths, errors)
    unredacted — matching the operator trace inspection contract (``/api/operator/traces/{trace_id}``).
    """
    if is_secret_object(value):
        return "[REDACTED_PRIVATE_KEY]"
    if isinstance(value, str):
        return scrub_private_key_markers(value, replacement="[REDACTED_PRIVATE_KEY]")
    if isinstance(value, (bytes, bytearray)):
        decoded = bytes(value).decode("utf-8", errors="replace")
        if PEM_OR_OPENSSH_RE.search(decoded):
            return scrub_private_key_markers(decoded, replacement="[REDACTED_PRIVATE_KEY]").encode("utf-8")
        return value
    if isinstance(value, Mapping):
        cleaned: dict[str, Any] = {}
        for k, v in value.items():
            raw_key_str = str(k)
            key_str = scrub_private_key_markers(raw_key_str, replacement="[REDACTED_PRIVATE_KEY]")
            if is_forbidden_secret_key(raw_key_str) or is_forbidden_secret_key(key_str):
                cleaned[key_str] = "[REDACTED_PRIVATE_KEY]"
            else:
                cleaned[key_str] = scrub_private_keys_value(v)
        return cleaned
    if isinstance(value, (list, tuple)):
        return [scrub_private_keys_value(item) for item in value]
    return value


__all__ = [
    "FORBIDDEN_SECRET_KEYS",
    "FORBIDDEN_SECRET_KEY_SUBSTRINGS",
    "PEM_BLOCK_RE",
    "PEM_OR_OPENSSH_RE",
    "PEM_PRIVATE_KEY_BLOCK_RE",
    "PEM_TRUNCATED_RE",
    "PRIVATE_KEY_FIELD_NAMES",
    "SSH_PUBLIC_KEY_RE",
    "SSH_PUBLIC_KEY_WITH_COMMENT_RE",
    "SecretLeakageError",
    "assert_no_secrets",
    "contains_raw_secret_fragment",
    "is_forbidden_secret_key",
    "is_secret_object",
    "redact_secrets",
    "scrub_private_key_markers",
    "scrub_private_keys_value",
    "scrub_secret_text",
]
