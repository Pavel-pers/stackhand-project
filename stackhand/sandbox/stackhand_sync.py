"""S06. Safe Stackhand (:8000) Step-0 quiesce/guard and Step-2 atomic reset (with offline-only SQLite fallback)."""

from __future__ import annotations

from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal
from uuid import uuid4

import httpx
from pydantic import SecretStr
from sqlalchemy import delete

from stackhand.app.db import (
    create_schema,
    create_sqlite_engine,
    immediate_transaction,
    normalize_utc_timestamp,
)
from stackhand.app.journal import (
    FeedbackRecordRow,
    JournalEventRow,
    ModelDispatchValidationRow,
    scrub_secret_text,
)
from stackhand.app.servers import (
    AllocatedServerIdRow,
    InstallIntentRow,
    ServerRepository,
    ServerRow,
)
from stackhand.eval.stand_provision import (
    DEFAULT_EVALBOT_KEY_PATH,
    DEFAULT_KNOWN_HOSTS_PATH,
)
from stackhand.sandbox.jobs import ApplyConflictError
from stackhand.sandbox.models import SandboxError, ServerSandboxConfig
from stackhand.sandbox.status import DEFAULT_STACKHAND_URL

CLIENT_MODE_DIAGNOSTIC = (
    "Stackhand запущен в --env client или без U-P10; перезапустите с --env eval"
)

_OFFLINE_RESET_TABLES: tuple[type[Any], ...] = (
    FeedbackRecordRow,
    ModelDispatchValidationRow,
    JournalEventRow,
    ServerRow,
    InstallIntentRow,
    AllocatedServerIdRow,
)


class StackhandClientModeError(SandboxError):
    """Raised when Stackhand (:8000) is alive in ``--env client`` (silent SQLite fallback forbidden)."""


class StackhandSyncError(SandboxError):
    """Raised when Stackhand synchronization fails unexpectedly (scrubbed of any key material)."""


@dataclass(frozen=True)
class QuiesceOutcome:
    """Result of Step-0 Stackhand quiesce & protected-install precheck."""

    mode: Literal["eval", "offline"]
    stopped_session_id: str | None = None
    server_count: int | None = None
    detail: str = ""


@dataclass(frozen=True)
class SyncOutcome:
    """Result of Step-2 Stackhand inventory & runtime reset."""

    mode: Literal["http_reset", "offline_sqlite"]
    cleared_tables: int
    server_count: int
    server_ids: tuple[str, ...]
    detail: str = ""


def _safe_json_dict(resp: httpx.Response) -> dict[str, Any]:
    try:
        parsed = resp.json()
    except ValueError:
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _scrub(text: str, raw_secret: str | None = None) -> str:
    return scrub_secret_text(text, raw_secret=raw_secret)


class StackhandSyncClient:
    """Coordinates Step-0 quiesce/guard and Step-2 atomic Stackhand reset via U-P10 or offline SQLite."""

    def __init__(
        self,
        *,
        stackhand_url: str = DEFAULT_STACKHAND_URL,
        stackhand_db: Path | str | None = None,
        evalbot_key_path: Path | str = DEFAULT_EVALBOT_KEY_PATH,
        known_hosts_path: Path | str = DEFAULT_KNOWN_HOSTS_PATH,
        ssh_user: str = "evalbot",
        timeout_s: float = 10.0,
        http_client: httpx.AsyncClient | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.stackhand_url = stackhand_url.rstrip("/")
        self.stackhand_db = Path(stackhand_db) if stackhand_db is not None else None
        self.evalbot_key_path = Path(evalbot_key_path)
        self.known_hosts_path = Path(known_hosts_path)
        self.ssh_user = ssh_user
        self.timeout_s = timeout_s
        self._http_client = http_client
        self._transport = transport

    @asynccontextmanager
    async def _client(self) -> AsyncIterator[httpx.AsyncClient]:
        if self._http_client is not None:
            yield self._http_client
            return
        async with httpx.AsyncClient(transport=self._transport) as client:
            yield client

    async def _check_live_client_mode(self, client: httpx.AsyncClient) -> bool:
        """Return True iff ``GET /servers`` responds HTTP 200 (proving Stackhand is alive in client mode)."""
        try:
            srv_resp = await client.get(f"{self.stackhand_url}/servers", timeout=self.timeout_s)
        except httpx.HTTPError:
            return False
        return srv_resp.status_code == 200

    async def quiesce_stackhand_before_apply(self) -> QuiesceOutcome:
        """Step-0: inspect ``GET /internal/sandbox/status``, enforce protected_install 409, and stop active session.

        - Connection error / unreachable -> returns ``QuiesceOutcome(mode="offline")``.
        - ``404`` + ``GET /servers == 200`` -> raises ``StackhandClientModeError`` BEFORE any SSH.
        - ``protected_install=True`` -> raises ``ApplyConflictError`` (HTTP 409) BEFORE any SSH.
        - Active non-protected session -> sends ``POST /sessions/{sid}/input`` with ``kind="stop"``:
          - ``409`` with ``code == "protected_phase"`` -> raises ``ApplyConflictError`` (0 SSH).
          - ``409`` with ``code in {"session_closed", "session_not_active"}`` -> safely proceeds.
        """
        async with self._client() as client:
            status_url = f"{self.stackhand_url}/internal/sandbox/status"
            try:
                resp = await client.get(status_url, timeout=self.timeout_s)
            except httpx.HTTPError as exc:
                return QuiesceOutcome(
                    mode="offline",
                    detail=(
                        f"Stackhand ({self.stackhand_url}) недоступен ({type(exc).__name__}); "
                        "будет использован offline SQLite fallback."
                    ),
                )

            if resp.status_code == 404:
                if await self._check_live_client_mode(client):
                    raise StackhandClientModeError(CLIENT_MODE_DIAGNOSTIC)
                return QuiesceOutcome(
                    mode="offline",
                    detail="Маршрут /internal/sandbox/status вернул 404 и /servers недоступен.",
                )

            if resp.status_code != 200:
                raise StackhandSyncError(
                    f"Неожиданный ответ Stackhand HTTP {resp.status_code} от /internal/sandbox/status."
                )

            payload = _safe_json_dict(resp)
            protected = bool(payload.get("protected_install", False))
            raw_sid = payload.get("active_session_id")
            active_sid = str(raw_sid).strip() if isinstance(raw_sid, str) and raw_sid.strip() else None
            raw_count = payload.get("server_count")
            server_count = (
                int(raw_count) if isinstance(raw_count, int) and not isinstance(raw_count, bool) else None
            )

            if protected:
                raise ApplyConflictError(
                    "В Stackhand выполняется защищённая фаза установки тулкита (protected_install=True); "
                    "применение стенда отклонено (409)."
                )

            if active_sid is None:
                return QuiesceOutcome(
                    mode="eval",
                    stopped_session_id=None,
                    server_count=server_count,
                    detail="Stackhand (--env eval) готов; активных сессий нет.",
                )

            stop_url = f"{self.stackhand_url}/sessions/{active_sid}/input"
            stop_body = {
                "command_id": f"sandbox-stop-{uuid4().hex}",
                "input": {"kind": "stop"},
            }
            try:
                stop_resp = await client.post(stop_url, json=stop_body, timeout=self.timeout_s)
            except httpx.HTTPError as exc:
                raise StackhandSyncError(
                    f"Не удалось остановить активную сессию {active_sid} перед применением: {type(exc).__name__}."
                ) from exc

            if stop_resp.status_code == 200:
                return QuiesceOutcome(
                    mode="eval",
                    stopped_session_id=active_sid,
                    server_count=server_count,
                    detail=f"Активная сессия Stackhand {active_sid} штатно остановлена до SSH-мутаций.",
                )

            if stop_resp.status_code == 409:
                err_body = _safe_json_dict(stop_resp)
                err_code = str(err_body.get("code") or "")
                err_msg = _scrub(str(err_body.get("message") or ""))
                if err_code == "protected_phase":
                    raise ApplyConflictError(
                        "Остановка активной сессии отклонена: в Stackhand началась защищённая фаза "
                        f"установки ({err_msg or 'protected_phase'})."
                    )
                if err_code in {"session_closed", "session_not_active"}:
                    return QuiesceOutcome(
                        mode="eval",
                        stopped_session_id=None,
                        server_count=server_count,
                        detail=f"Сессия {active_sid} уже закрыта ({err_code}); можно безопасно продолжать.",
                    )
                raise ApplyConflictError(
                    f"Конфликт при остановке активной сессии {active_sid}: {err_code or 'conflict'}."
                )

            if stop_resp.status_code == 404:
                return QuiesceOutcome(
                    mode="eval",
                    stopped_session_id=None,
                    server_count=server_count,
                    detail=f"Сессия {active_sid} уже отсутствует; продолжаем применение.",
                )

            raise StackhandSyncError(
                f"Неожиданный ответ Stackhand HTTP {stop_resp.status_code} при остановке сессии {active_sid}."
            )

    def _read_evalbot_key_in_memory(self) -> SecretStr:
        """Read ``evalbot_ed25519`` PEM strictly into memory as ``SecretStr`` (never logged)."""
        if not self.evalbot_key_path.is_file():
            raise StackhandSyncError(
                f"Локальный ключ evalbot не найден по пути {self.evalbot_key_path}; "
                "невозможно засеять авторизованные серверы Stackhand."
            )
        raw_pem = self.evalbot_key_path.read_text(encoding="utf-8")
        if not raw_pem.strip():
            raise StackhandSyncError(f"Файл ключа evalbot пуст: {self.evalbot_key_path}.")
        return SecretStr(raw_pem)

    def _build_reset_server_entries(
        self,
        authorized_servers: Sequence[ServerSandboxConfig],
        *,
        apply_started_at: datetime,
    ) -> list[dict[str, Any]]:
        anchor = (
            apply_started_at.replace(tzinfo=UTC)
            if apply_started_at.tzinfo is None
            else apply_started_at.astimezone(UTC)
        )
        inspected_iso = anchor.strftime("%Y-%m-%dT%H:%M:%SZ")
        entries: list[dict[str, Any]] = []
        for srv in authorized_servers:
            p = srv.passport
            entries.append(
                {
                    "server_name": p.server_name,
                    "ip": srv.ip,
                    "ssh_user": self.ssh_user,
                    "short_desc": p.short_desc,
                    "full_desc": p.full_desc,
                    "tags": list(p.tags),
                    "tags_short_desc": dict(p.tags_short_desc),
                    "tags_full_desc": dict(p.tags_full_desc),
                    "inspected_at": inspected_iso,
                }
            )
        return entries

    def _reset_sqlite_offline(
        self,
        authorized_servers: Sequence[ServerSandboxConfig],
        *,
        ssh_key: SecretStr | None,
        apply_started_at: datetime,
    ) -> SyncOutcome:
        """Offline-only atomic 6-table SQLite wipe & seed via ``create_sqlite_engine`` + ``immediate_transaction``."""
        if self.stackhand_db is None:
            raise StackhandSyncError(
                "Stackhand (:8000) недоступен, а путь --stackhand-db не задан для offline SQLite fallback."
            )

        raw_secret = ssh_key.get_secret_value() if ssh_key is not None else None
        anchor = (
            apply_started_at.replace(tzinfo=UTC)
            if apply_started_at.tzinfo is None
            else apply_started_at.astimezone(UTC)
        )
        inspected_iso = normalize_utc_timestamp(anchor)
        inspected_on = anchor.date()

        self.stackhand_db.parent.mkdir(parents=True, exist_ok=True)
        engine = create_sqlite_engine(f"sqlite:///{self.stackhand_db}")
        try:
            create_schema(engine)
            repo = ServerRepository(engine)
            seeded_ids: list[str] = []
            with immediate_transaction(engine) as db_session:
                for table_cls in _OFFLINE_RESET_TABLES:
                    db_session.execute(delete(table_cls))

                for srv in authorized_servers:
                    assert ssh_key is not None
                    op_id = f"op-sandbox-{uuid4().hex}"
                    seed_sid = f"sandbox-seed-{op_id}"
                    p = srv.passport
                    intent = repo.create_install_intent_in_session(
                        db_session,
                        operation_id=op_id,
                        session_id=seed_sid,
                        card_revision=1,
                        manifest_version="1",
                        conn_ip=srv.ip,
                        conn_user=self.ssh_user,
                        ssh_key=ssh_key,
                        server_name=p.server_name,
                        short_desc=p.short_desc,
                        full_desc=p.full_desc,
                        tags=list(p.tags),
                        tags_short_desc=dict(p.tags_short_desc),
                        tags_full_desc=dict(p.tags_full_desc),
                        inspected_on=inspected_on,
                        inspected_at=inspected_iso,
                    )
                    receipt = repo.commit_server_from_intent_in_session(
                        db_session,
                        intent.operation_id,
                        intent.server_id,
                        ready_verified=True,
                        created_at=inspected_iso,
                    )
                    seeded_ids.append(receipt.server_id)
            return SyncOutcome(
                mode="offline_sqlite",
                cleared_tables=len(_OFFLINE_RESET_TABLES),
                server_count=len(seeded_ids),
                server_ids=tuple(seeded_ids),
                detail=(
                    f"Stackhand offline: выполнен атомарный SQLite-сброс {len(_OFFLINE_RESET_TABLES)} таблиц "
                    f"и засев {len(seeded_ids)} серверов."
                ),
            )
        except Exception as exc:  # noqa: BLE001 — scrub any key material from SQLite/validation errors
            raise StackhandSyncError(
                _scrub(f"Ошибка offline SQLite fallback: {type(exc).__name__}: {exc}", raw_secret=raw_secret)
            ) from None
        finally:
            engine.dispose()

    async def sync_stackhand_servers(
        self,
        servers: Sequence[ServerSandboxConfig],
        *,
        apply_started_at: datetime,
    ) -> SyncOutcome:
        """Step-2: atomically reset Stackhand via ``POST /internal/sandbox/reset`` or offline-only SQLite.

        - Reads ``evalbot_ed25519`` PEM strictly into memory ONLY when authorized servers are present.
        - On live ``--env client`` (404 on reset + 200 on ``GET /servers``): raises ``StackhandClientModeError``
          and NEVER falls back to direct SQLite writes!
        - Uses direct atomic 6-table SQLite fallback ONLY when ``:8000`` is unreachable (``httpx.HTTPError``).
        """
        authorized = [srv for srv in servers if srv.authorized_in_stackhand]
        ssh_key: SecretStr | None = self._read_evalbot_key_in_memory() if authorized else None
        raw_secret = ssh_key.get_secret_value() if ssh_key is not None else None

        reset_payload: dict[str, Any] = {
            "ssh_key": raw_secret,
            "servers": self._build_reset_server_entries(authorized, apply_started_at=apply_started_at),
        }

        async with self._client() as client:
            reset_url = f"{self.stackhand_url}/internal/sandbox/reset"
            try:
                resp = await client.post(reset_url, json=reset_payload, timeout=self.timeout_s)
            except httpx.HTTPError:
                # Stackhand :8000 is genuinely unreachable -> offline-only SQLite fallback.
                return self._reset_sqlite_offline(
                    authorized,
                    ssh_key=ssh_key,
                    apply_started_at=apply_started_at,
                )

            if resp.status_code == 200:
                body = _safe_json_dict(resp)
                raw_ids = body.get("server_ids")
                server_ids = tuple(str(i) for i in raw_ids) if isinstance(raw_ids, list) else ()
                cleared = int(body.get("cleared_tables", 6))
                count = int(body.get("server_count", len(server_ids)))
                return SyncOutcome(
                    mode="http_reset",
                    cleared_tables=cleared,
                    server_count=count,
                    server_ids=server_ids,
                    detail=(
                        f"Синхронный сброс Stackhand (--env eval) завершён: очищено {cleared} таблиц, "
                        f"авторизовано {count} серверов."
                    ),
                )

            if resp.status_code == 409:
                err_body = _safe_json_dict(resp)
                safe_msg = _scrub(str(err_body.get("message") or "Защищённая фаза установки."), raw_secret=raw_secret)
                raise ApplyConflictError(safe_msg)

            if resp.status_code == 404:
                if await self._check_live_client_mode(client):
                    raise StackhandClientModeError(CLIENT_MODE_DIAGNOSTIC)
                raise StackhandSyncError(
                    "Маршрут POST /internal/sandbox/reset вернул 404 (ожидался живой Stackhand --env eval)."
                )

            err_body = _safe_json_dict(resp)
            safe_detail = _scrub(
                str(err_body.get("message") or err_body.get("code") or f"HTTP {resp.status_code}"),
                raw_secret=raw_secret,
            )
            raise StackhandSyncError(
                f"Ошибка синхронизации Stackhand (HTTP {resp.status_code}): {safe_detail}"
            )


__all__ = [
    "CLIENT_MODE_DIAGNOSTIC",
    "QuiesceOutcome",
    "StackhandClientModeError",
    "StackhandSyncClient",
    "StackhandSyncError",
    "SyncOutcome",
]
