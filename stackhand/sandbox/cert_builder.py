"""S04. Real X.509 self-signed certificate and private key PEM builder via ``cryptography``."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID


@dataclass(frozen=True)
class CertBundle:
    """Generated self-signed X.509 certificate and private key in PEM format.

    ``key_pem`` is excluded from ``repr`` so private key material never leaks into logs or tracebacks.
    """

    cert_pem: str
    key_pem: str = field(repr=False)
    cn: str
    san_domains: tuple[str, ...]
    not_before_utc: datetime
    not_after_utc: datetime


def build_self_signed_cert(
    *,
    cn: str,
    san_domains: Sequence[str] = (),
    remaining_days: int = 364,
    now: datetime | None = None,
    organization: str = "Stackhand Sandbox",
    key_size: int = 2048,
) -> CertBundle:
    """Mint a real self-signed X.509 certificate with exact ``remaining_days`` (+12h buffer).

    Sets ``not_after = anchor + timedelta(days=remaining_days, hours=12)`` so Group H's
    ``web.cert_expiry`` formula ``math.floor((not_after - as_of).total_seconds()) // 86400``
    evaluates to ``remaining_days`` cleanly (including negative expired values such as ``-5``)
    without off-by-one boundary drift. Always keeps ``not_before < not_after``.
    """
    clean_cn = cn.strip()
    if not clean_cn:
        raise ValueError("CN сертификата не может быть пустым.")

    raw_now = now if now is not None else datetime.now(UTC)
    if raw_now.tzinfo is None or raw_now.utcoffset() is None:
        anchor = raw_now.replace(tzinfo=UTC, microsecond=0)
    else:
        anchor = raw_now.astimezone(UTC).replace(microsecond=0)

    not_after = anchor + timedelta(days=int(remaining_days), hours=12)
    not_before = min(anchor - timedelta(days=30), not_after - timedelta(days=30))

    # Deduplicate SAN DNSNames while guaranteeing CN is included first.
    ordered_domains: list[str] = [clean_cn]
    for raw_dom in san_domains:
        dom = raw_dom.strip()
        if dom and dom not in ordered_domains:
            ordered_domains.append(dom)

    private_key = rsa.generate_private_key(public_exponent=65537, key_size=key_size)
    subject = x509.Name(
        [
            x509.NameAttribute(NameOID.COMMON_NAME, clean_cn),
            x509.NameAttribute(NameOID.ORGANIZATION_NAME, organization),
        ]
    )

    builder = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(subject)
        .public_key(private_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(not_before)
        .not_valid_after(not_after)
        .add_extension(
            x509.BasicConstraints(ca=False, path_length=None),
            critical=True,
        )
        .add_extension(
            x509.SubjectAlternativeName([x509.DNSName(dom) for dom in ordered_domains]),
            critical=False,
        )
    )

    certificate = builder.sign(private_key=private_key, algorithm=hashes.SHA256())
    cert_pem = certificate.public_bytes(serialization.Encoding.PEM).decode("ascii")
    key_pem = private_key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    ).decode("ascii")

    return CertBundle(
        cert_pem=cert_pem,
        key_pem=key_pem,
        cn=clean_cn,
        san_domains=tuple(ordered_domains),
        not_before_utc=not_before,
        not_after_utc=not_after,
    )


__all__ = [
    "CertBundle",
    "build_self_signed_cert",
]
