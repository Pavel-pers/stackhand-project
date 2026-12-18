"""Regression tests for unified secret scrubbing (`scrub_secret_text`) and public `materialize_known_hosts`."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

import stackhand.app as app_pkg
from stackhand.app import api as api_mod
from stackhand.app.api import create_app
from stackhand.app.config import close_logger_handlers, configure_json_file_logger
from stackhand.app.db import create_schema, create_sqlite_engine
from stackhand.app.graph_adapter import PreflightCheckResult, ServerRemovalResult
from stackhand.app.journal import (
    JournalEventRow,
    JournalStorageError,
    JournalStore,
    scrub_secret_text,
)
from stackhand.app.preflight import materialize_known_hosts
from stackhand.app.servers import ServerRepository, ServerValidationError, TransportCredentials

_BODY_LINE_1 = "b3BlbnNzaC1rZXktdjEAAAAABG5vbmUAAAAEbm9uZQAAAAAAAAABAAAAMwAAAAtzc2gtZW"
_BODY_LINE_2 = "QyNTUxOQAAACB1n3r8CanaryBodyLineTwo1234567890ABCDEFGHijklmnop"
_BODY_LINE_3 = "AAAAC3NzaC1lZDI1NTE5AAAAIHWfevxCanaryBodyLineThree9876543210XYZ"
_MULTI_LINE_OPENSSH_KEY = (
    "-----BEGIN OPENSSH PRIVATE KEY-----\n"
    f"{_BODY_LINE_1}\n"
    f"{_BODY_LINE_2}\n"
    f"{_BODY_LINE_3}\n"
    "-----END OPENSSH PRIVATE KEY-----"
)


class _LeakingResultPreflightChecker:
    def __init__(self, *, message: str) -> None:
        self._message = message

    async def check(
        self,
        credentials: TransportCredentials,
        *,
        description: str,
    ) -> PreflightCheckResult:
        _ = (credentials, description)
        return PreflightCheckResult(ok=False, code="ssh_auth_rejected", message=self._message)


class _RaisingPreflightChecker:
    def __init__(self, *, exc_text: str) -> None:
        self._exc_text = exc_text

    async def check(
        self,
        credentials: TransportCredentials,
        *,
        description: str,
    ) -> PreflightCheckResult:
        _ = (credentials, description)
        raise RuntimeError(self._exc_text)


class _LeakingServerRemover:
    def __init__(self, *, residual: tuple[str, ...], warning: str) -> None:
        self._residual = residual
        self._warning = warning

    async def remove(
        self,
        *,
        server_id: str,
        operation_id: str,
        manifest_version: str,
        credentials: TransportCredentials,
        tags: tuple[str, ...] = (),
    ) -> ServerRemovalResult:
        _ = (server_id, operation_id, manifest_version, credentials, tags)
        return ServerRemovalResult(
            host_reachable=True,
            cleanup_outcome="partial",
            residual=self._residual,
            warning=self._warning,
        )


def _seed_server(repo: ServerRepository, *, server_id: str, ip: str, ssh_key: str) -> str:
    intent = repo.create_install_intent(
        operation_id=f"op-{server_id}",
        session_id=f"sess-{server_id}",
        card_revision=1,
        manifest_version="v0.4-min",
        conn_ip=ip,
        conn_user="ops",
        ssh_key=ssh_key,
        server_name=f"host-{server_id}",
        short_desc="Тестовый сервер",
        full_desc="Полное описание тестового сервера.",
        tags=["host"],
        tags_short_desc={"host": "Linux-хост"},
        tags_full_desc={"host": "Полное описание Linux-хоста"},
        inspected_on=date(2026, 12, 10),
        server_id=server_id,
    )
    repo.commit_server_from_intent(intent.operation_id, intent.server_id, ready_verified=True)
    return intent.server_id


def test_scrub_secret_text_redacts_pem_and_raw_body_lines_without_headers() -> None:
    """`scrub_secret_text` redacts PEM blocks, truncated PEMs, raw body lines, CRLF variants, and short secrets."""
    assert app_pkg.scrub_secret_text is scrub_secret_text

    # 1. Raw SSH key body lines WITHOUT `BEGIN ... PRIVATE KEY` wrapper are fully scrubbed.
    raw_fragment = (
        f"SSH key parse error near {_BODY_LINE_1} and trailing chunk {_BODY_LINE_3} on host 10.0.0.1"
    )
    cleaned = scrub_secret_text(raw_fragment, raw_secret=_MULTI_LINE_OPENSSH_KEY)
    assert _BODY_LINE_1 not in cleaned
    assert _BODY_LINE_2 not in cleaned
    assert _BODY_LINE_3 not in cleaned
    assert "[REDACTED]" in cleaned
    assert "on host 10.0.0.1" in cleaned

    # 2. CRLF key vs LF text still scrubs every body line cleanly.
    crlf_key = _MULTI_LINE_OPENSSH_KEY.replace("\n", "\r\n") + "\r\n"
    cleaned_crlf = scrub_secret_text(f"leaked={_BODY_LINE_2}", raw_secret=crlf_key)
    assert _BODY_LINE_2 not in cleaned_crlf
    assert cleaned_crlf == "leaked=[REDACTED]"

    # 3. Full and truncated PEM blocks are redacted even when `raw_secret=None`.
    full_pem_text = f"prefix {_MULTI_LINE_OPENSSH_KEY} suffix"
    cleaned_full = scrub_secret_text(full_pem_text)
    assert "BEGIN OPENSSH PRIVATE KEY" not in cleaned_full
    assert _BODY_LINE_1 not in cleaned_full
    assert "[REDACTED_PRIVATE_KEY]" in cleaned_full
    assert "suffix" in cleaned_full

    truncated_pem_text = f"err: -----BEGIN RSA PRIVATE KEY-----\n{_BODY_LINE_2}"
    cleaned_trunc = scrub_secret_text(truncated_pem_text)
    assert "BEGIN RSA PRIVATE KEY" not in cleaned_trunc
    assert _BODY_LINE_2 not in cleaned_trunc
    assert "[REDACTED_PRIVATE_KEY]" in cleaned_trunc

    # 4. Short non-PEM secret (< 8 chars) with trailing newline is still redacted as exact secret.
    cleaned_short = scrub_secret_text("token=abc123 leaked", raw_secret="abc123\n")
    assert "abc123" not in cleaned_short
    assert cleaned_short == "token=[REDACTED] leaked"


async def test_api_preflight_redacts_raw_ssh_key_body_lines_in_response_and_journal(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`api.py` preflight error/exception paths redact raw SSH key body lines without PEM headers."""
    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 'api_scrub.sqlite'}")
    create_schema(engine)
    repo = ServerRepository(engine)
    journal = JournalStore(engine, env="client")

    request_body = {
        "conn-ip": "192.0.2.91",
        "conn-user": "ops",
        "conn-ssh-key": _MULTI_LINE_OPENSSH_KEY,
        "description": "Production web host",
    }

    # Case A: Preflight checker returns ok=False with standalone raw key body lines (no PEM header).
    app_result_leak = create_app(
        engine=engine,
        server_repo=repo,
        journal=journal,
        preflight_checker=_LeakingResultPreflightChecker(
            message=f"SSH rejected fragment {_BODY_LINE_1} / {_BODY_LINE_2}"
        ),
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app_result_leak),
        base_url="http://testserver",
    ) as client:
        res_a = await client.post("/servers/preflight", json=request_body)
        assert res_a.status_code == 422
        assert _BODY_LINE_1 not in res_a.text
        assert _BODY_LINE_2 not in res_a.text
        assert "[REDACTED]" in res_a.json()["message"]
    await app_result_leak.state.services.session_manager.shutdown()

    # Case B: Preflight checker raises an unhandled exception containing a raw key body line.
    app_exc_leak = create_app(
        engine=engine,
        server_repo=repo,
        journal=journal,
        preflight_checker=_RaisingPreflightChecker(
            exc_text=f"asyncssh decode error on line {_BODY_LINE_3}"
        ),
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app_exc_leak),
        base_url="http://testserver",
    ) as client:
        res_b = await client.post("/servers/preflight", json=request_body)
        assert res_b.status_code == 422
        assert _BODY_LINE_3 not in res_b.text
    await app_exc_leak.state.services.session_manager.shutdown()

    # Case C: ServerValidationError message contains a raw key body line without PEM header.
    def _leaking_validate(_form: object) -> object:
        raise ServerValidationError("ssh_key_invalid", f"Invalid key body {_BODY_LINE_2}")

    monkeypatch.setattr(api_mod, "validate_server_form", _leaking_validate)
    app_val_leak = create_app(engine=engine, server_repo=repo, journal=journal)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app_val_leak),
        base_url="http://testserver",
    ) as client:
        res_c = await client.post("/servers/preflight", json=request_body)
        assert res_c.status_code == 422
        assert _BODY_LINE_2 not in res_c.text
        assert "[REDACTED]" in res_c.json()["message"]
    await app_val_leak.state.services.session_manager.shutdown()

    # Verify independent DB read of ALL persisted `ev` rows has ZERO raw key body lines and records redaction.
    with Session(engine) as db:
        payloads = [row.payload for row in db.scalars(select(JournalEventRow)).all()]
    combined_journal = "\n".join(payloads)
    assert len(payloads) >= 2
    assert _BODY_LINE_1 not in combined_journal
    assert _BODY_LINE_2 not in combined_journal
    assert _BODY_LINE_3 not in combined_journal
    assert "[REDACTED]" in combined_journal

    engine.dispose()


async def test_removal_redacts_raw_ssh_key_body_lines_in_response_journal_and_fallback(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`removal.py` redacts raw SSH key body lines (without PEM headers) in response, journal & fallback log."""
    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 'removal_scrub.sqlite'}")
    create_schema(engine)
    repo = ServerRepository(engine)

    log_path = tmp_path / "removal-fallback.jsonl"
    fallback_logger = configure_json_file_logger(log_path, logger_name="stackhand.test.removal_scrub")
    journal = JournalStore(engine, env="client", fallback_logger=fallback_logger)

    try:
        sid_normal = _seed_server(
            repo,
            server_id="srv-scrub-1",
            ip="192.0.2.92",
            ssh_key=_MULTI_LINE_OPENSSH_KEY,
        )
        sid_fallback = _seed_server(
            repo,
            server_id="srv-scrub-2",
            ip="192.0.2.93",
            ssh_key=_MULTI_LINE_OPENSSH_KEY,
        )

        remover = _LeakingServerRemover(
            residual=(f"/etc/stackhand/{_BODY_LINE_1}.conf",),
            warning=f"Очистка завершилась частично: фрагмент {_BODY_LINE_2}",
        )
        app = create_app(engine=engine, server_repo=repo, journal=journal, remover=remover)

        # Case A: Normal journal path.
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        ) as client:
            res_a = await client.delete(f"/servers/{sid_normal}")
            assert res_a.status_code == 200
            body_a = res_a.json()
            assert _BODY_LINE_1 not in res_a.text
            assert _BODY_LINE_2 not in res_a.text
            assert "[REDACTED]" in body_a["warning"]
            assert any("[REDACTED]" in item for item in body_a["residual"])

        with Session(engine) as db:
            deleted_rows = db.scalars(
                select(JournalEventRow).where(JournalEventRow.kind == "server.deleted")
            ).all()
        assert len(deleted_rows) == 1
        assert _BODY_LINE_1 not in deleted_rows[0].payload
        assert _BODY_LINE_2 not in deleted_rows[0].payload
        assert "[REDACTED]" in deleted_rows[0].payload

        # Case B: Journal write failure triggers JSON fallback log — must also redact raw body lines.
        def _fail_record_server_deleted(*_args: object, **_kwargs: object) -> object:
            raise JournalStorageError("simulated sqlite lock")

        monkeypatch.setattr(journal, "record_server_deleted", _fail_record_server_deleted)

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        ) as client:
            res_b = await client.delete(f"/servers/{sid_fallback}")
            assert res_b.status_code == 200
            assert _BODY_LINE_1 not in res_b.text
            assert _BODY_LINE_2 not in res_b.text

        await app.state.services.session_manager.shutdown()

        fallback_lines = [
            line for line in log_path.read_text(encoding="utf-8").splitlines() if line.strip()
        ]
        assert len(fallback_lines) >= 1
        raw_log = "\n".join(fallback_lines)
        assert _BODY_LINE_1 not in raw_log
        assert _BODY_LINE_2 not in raw_log
        assert _BODY_LINE_3 not in raw_log
        parsed = json.loads(fallback_lines[-1])
        assert parsed["event"] == "server.deleted.fallback"
        assert parsed["reason_code"] == "storage_unavailable"
        assert parsed["fallback"] is True
        assert "seq" not in parsed
        assert "warning" not in parsed
    finally:
        close_logger_handlers(fallback_logger)
        engine.dispose()


def test_materialize_known_hosts_public_contract(tmp_path: Path) -> None:
    """Public `materialize_known_hosts` resolves None, Path/str, and sequences with temp-file cleanup."""
    assert app_pkg.materialize_known_hosts is materialize_known_hosts

    with materialize_known_hosts(None) as resolved_none:
        assert resolved_none is None

    with materialize_known_hosts("   ") as resolved_blank:
        assert resolved_blank is None

    kh_file = tmp_path / "known_hosts"
    kh_file.write_text("192.0.2.10 ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAITestFileLine\n", encoding="utf-8")

    with materialize_known_hosts(kh_file) as resolved_path:
        assert resolved_path == str(kh_file)

    with materialize_known_hosts([str(kh_file), "192.0.2.11 ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAILiteral"]) as tmp_kh:
        assert tmp_kh is not None
        tmp_path_obj = Path(tmp_kh)
        assert tmp_path_obj.is_file()
        content = tmp_path_obj.read_text(encoding="utf-8")
        assert "192.0.2.10 ssh-ed25519" in content
        assert "192.0.2.11 ssh-ed25519" in content
    assert not tmp_path_obj.exists(), "Temporary known_hosts file must be unlinked on context exit"
