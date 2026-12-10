"""S-P2-T01: Real X.509 certificate builder (+12h buffer) verified against Group H web.cert_expiry."""

from __future__ import annotations

import math
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.rsa import RSAPrivateKey
from cryptography.x509.oid import ExtensionOID, NameOID

from stackhand.handles import (
    CommandResult,
    DirEntry,
    HostRuntimeContext,
    Observation,
    PathStat,
    TransportFailure,
)
from stackhand.handles.catalog import WebCertExpiryArgs
from stackhand.handles.oneshot import web_cert_expiry
from stackhand.sandbox.cert_builder import build_self_signed_cert


class _SingleFileSession:
    """Minimal read-only HostSession double serving one in-memory certificate PEM file."""

    def __init__(self, files: dict[str, bytes]) -> None:
        self._files = files

    async def stat_path(self, path: str, *, follow_symlinks: bool = True) -> PathStat:
        del follow_symlinks
        data = self._files.get(path)
        if data is None:
            return PathStat(exists=False, kind=None, size_bytes=None, mtime=None, mode=None)
        return PathStat(exists=True, kind="file", size_bytes=len(data), mtime=None, mode=0o644)

    async def read_file(self, path: str, *, max_bytes: int | None = None) -> bytes:
        data = self._files.get(path)
        if data is None:
            raise TransportFailure("source-missing", f"missing {path}", "check path")
        return data[:max_bytes] if max_bytes is not None else data

    async def list_dir(self, path: str) -> list[DirEntry]:
        raise TransportFailure("source-missing", f"no dir {path}", "check path")

    async def run_fixed(self, argv: tuple[str, ...]) -> CommandResult:
        return CommandResult(argv=argv, exit_status=127, stdout="", stderr="not found")


class _SingleFileReader:
    def __init__(self, files: dict[str, bytes]) -> None:
        self._files = files

    @asynccontextmanager
    async def open_session(self, timeout_s: float = 30.0) -> AsyncIterator[_SingleFileSession]:
        del timeout_s
        yield _SingleFileSession(self._files)


@pytest.mark.asyncio
@pytest.mark.parametrize("remaining_days", [-365, -5, -1, 0, 5, 30, 364])
async def test_cert_builder_remaining_days_matches_oneshot_formula(remaining_days: int) -> None:
    """build_self_signed_cert produces exact remaining_days in Group H web.cert_expiry without drift."""
    anchor = datetime(2026, 12, 10, 14, 22, 33, tzinfo=UTC)
    bundle = build_self_signed_cert(
        cn="example-trade.ru",
        san_domains=["example-trade.ru", "www.example-trade.ru"],
        remaining_days=remaining_days,
        now=anchor,
    )

    cert = x509.load_pem_x509_certificate(bundle.cert_pem.encode("ascii"))
    assert cert.not_valid_before_utc < cert.not_valid_after_utc

    # Verify exact oneshot.py formula at anchor, +10s, and +6h (buffer absorbs execution delay cleanly).
    for delta in (timedelta(0), timedelta(seconds=10), timedelta(hours=6)):
        as_of = anchor + delta
        rem_sec = math.floor((cert.not_valid_after_utc.astimezone(UTC) - as_of).total_seconds())
        assert rem_sec // 86400 == remaining_days

    # Execute REAL Group H web_cert_expiry handle against the generated PEM.
    cert_path = "/etc/nginx/ssl/example-trade.crt"
    reader: Any = _SingleFileReader({cert_path: bundle.cert_pem.encode("ascii")})
    ctx = HostRuntimeContext(
        https_sites={"example-trade.ru": cert_path},
        clock=lambda: anchor + timedelta(seconds=5),
    )
    res = await web_cert_expiry(WebCertExpiryArgs(site="example-trade.ru"), reader, ctx)
    assert isinstance(res, Observation)
    assert len(res.data) == 1
    row = res.data[0]
    assert isinstance(row, dict)
    assert row["site"] == "example-trade.ru"
    assert row["remaining_days"] == remaining_days
    assert row["validity"] == ("expired" if remaining_days < 0 else "valid")


def test_cert_builder_expired_and_san_and_no_key_repr() -> None:
    """Generated cert preserves CN/SAN DNSNames, matches RSA private key, and hides key_pem from repr."""
    anchor = datetime(2026, 12, 10, 10, 0, 0, tzinfo=UTC)
    bundle = build_self_signed_cert(
        cn="example-trade.ru",
        san_domains=["www.example-trade.ru", "shop.example-trade.ru", "example-trade.ru"],
        remaining_days=-5,
        now=anchor,
    )

    cert = x509.load_pem_x509_certificate(bundle.cert_pem.encode("ascii"))
    key = serialization.load_pem_private_key(bundle.key_pem.encode("ascii"), password=None)
    assert isinstance(key, RSAPrivateKey)
    assert cert.public_key().public_numbers() == key.public_key().public_numbers()

    cn_attrs = cert.subject.get_attributes_for_oid(NameOID.COMMON_NAME)
    assert [attr.value for attr in cn_attrs] == ["example-trade.ru"]

    san_ext = cert.extensions.get_extension_for_oid(ExtensionOID.SUBJECT_ALTERNATIVE_NAME).value
    assert isinstance(san_ext, x509.SubjectAlternativeName)
    assert san_ext.get_values_for_type(x509.DNSName) == [
        "example-trade.ru",
        "www.example-trade.ru",
        "shop.example-trade.ru",
    ]
    assert cert.not_valid_before_utc < cert.not_valid_after_utc

    # Private key material MUST NEVER appear in repr(bundle).
    bundle_repr = repr(bundle)
    assert "BEGIN PRIVATE KEY" not in bundle_repr
    assert bundle.key_pem not in bundle_repr
