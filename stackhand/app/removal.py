"""U10: Deterministic server deletion service with RD-005 timeout, concurrency guard, and journal fallback.

Executes confirmed ``DELETE /servers/{server_id}`` purely in code — ZERO sessions, ZERO graph runs,
ZERO LLM calls. Designed as the clean handoff boundary for Group H (``H14`` ``ServerRemover``),
Group A (``A-07`` context swap), Group E (``E-F06`` T18), and Group U (``U-P7``).
"""

from __future__ import annotations

import asyncio
import inspect
import logging
from collections.abc import Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Literal, cast
from uuid import uuid4

from stackhand.app.db import utc_now_iso
from stackhand.app.graph_adapter import ServerRemovalResult, ServerRemover
from stackhand.app.install import DEFAULT_UNINSTALL_TIMEOUT_S
from stackhand.app.journal import (
    ActiveRequestHandle,
    JournalStorageError,
    JournalStore,
    scrub_secret_text,
)
from stackhand.app.schemas import ServerCleanupOutcome
from stackhand.app.servers import ServerRepository, TransportCredentials
from stackhand.observability.contracts import TraceMode, is_safe_technical_id
from stackhand.observability.safe_log import SAFE_LOG_EXTRA_ATTR, SafeLogRecord

UNREACHABLE_DELETE_WARNING = (
    "Хост был недоступен при удалении; запись удалена из списка, но логгеры остались на сервере. "
    "При повторном добавлении этого адреса конфиги будут перезаписаны, либо удалите их вручную."
)

_VALID_CLEANUP_OUTCOMES = frozenset({"cleaned", "partial", "host_unreachable", "failed"})


def build_delete_warning(
    *,
    host_reachable: bool,
    cleanup_outcome: ServerCleanupOutcome,
    residual: Sequence[str] = (),
) -> str | None:
    """Build clear Russian post-delete guidance for unreachable hosts and partial cleanup."""
    clean_residual = [item.strip() for item in residual if isinstance(item, str) and item.strip()]
    if host_reachable and cleanup_outcome == "cleaned" and not clean_residual:
        return None
    if not host_reachable:
        if clean_residual:
            paths = ", ".join(clean_residual)
            return (
                f"{UNREACHABLE_DELETE_WARNING} "
                f"Известные остаточные ресурсы: {paths}."
            )
        return UNREACHABLE_DELETE_WARNING
    if clean_residual:
        paths = ", ".join(clean_residual)
        return (
            "Запись удалена, но очистка хоста выполнена не полностью; "
            f"остались компоненты: {paths}. Удалите их вручную или добавьте сервер заново."
        )
    if cleanup_outcome == "partial":
        return (
            "Запись удалена, но очистка компонентов мониторинга на хосте выполнена не полностью. "
            "Проверьте и удалите оставшиеся файлы тулкита вручную."
        )
    return (
        "Запись удалена, но полную очистку компонентов мониторинга на хосте подтвердить не удалось. "
        "Проверьте состояние логгеров на сервере вручную."
    )


def _normalize_cleanup_outcome(
    *,
    host_reachable: bool,
    raw_outcome: str,
    residual: tuple[str, ...],
) -> ServerCleanupOutcome:
    if not host_reachable:
        if raw_outcome in ("host_unreachable", "failed"):
            return cast(ServerCleanupOutcome, raw_outcome)
        return "host_unreachable"
    if residual:
        if raw_outcome == "failed":
            return "failed"
        return "partial"
    if raw_outcome in _VALID_CLEANUP_OUTCOMES:
        if raw_outcome == "host_unreachable":
            return "failed"
        return cast(ServerCleanupOutcome, raw_outcome)
    return "failed"


@dataclass(frozen=True)
class DeleteServerOutcome:
    """Typed outcome returned by ``ServerDeletionService.delete_server``."""

    server_id: str
    server_name: str
    ip: str
    install_operation_id: str
    manifest_version: str
    delete_operation_id: str
    host_reachable: bool
    cleanup_outcome: ServerCleanupOutcome
    residual: tuple[str, ...]
    warning: str | None
    journal_persisted: bool = True
    logged_to_fallback: bool = False


class ServerDeletionService:
    """Deterministic U10 deletion coordinator wiring ``ServerRepository``, ``H14`` remover, and ``JournalStore``.

    Guarantees:
    - Exact ``server_id`` validation & credential lookup BEFORE any host I/O; retired or unknown IDs
      raise ``ServerNotFoundError`` with ZERO ``ServerRemover`` calls and ZERO mutations to re-added hosts.
    - Per-``server_id`` async serialization so concurrent ``DELETE`` calls NEVER execute uninstall twice.
    - Enforces RD-005 ``uninstall_timeout_s`` (default ``60.0`` s) via ``asyncio.wait_for``.
    - Always deletes the SQLite row and permanently retires ``server_id`` across clean, unreachable,
      partial-cleanup, and timeout outcomes, freeing the canonical IP for immediate re-add.
    - Persists ``server.deleted`` under ``scope_kind="operation"`` with secret-scrubbed JSON fallback
      logging if SQLite journal append fails.
    """

    def __init__(
        self,
        *,
        servers: ServerRepository,
        journal: JournalStore,
        remover: ServerRemover,
        uninstall_timeout_s: float = DEFAULT_UNINSTALL_TIMEOUT_S,
    ) -> None:
        if (
            isinstance(uninstall_timeout_s, bool)
            or not isinstance(uninstall_timeout_s, (int, float))
            or uninstall_timeout_s <= 0
        ):
            raise ValueError("uninstall_timeout_s must be a positive number.")
        self._servers = servers
        self._journal = journal
        self._remover = remover
        self._uninstall_timeout_s = float(uninstall_timeout_s)
        self._locks: dict[str, tuple[asyncio.Lock, int]] = {}

    @property
    def uninstall_timeout_s(self) -> float:
        return self._uninstall_timeout_s

    @property
    def remover(self) -> ServerRemover:
        return self._remover

    def _acquire_server_lock(self, server_id: str) -> asyncio.Lock:
        entry = self._locks.get(server_id)
        if entry is None:
            lock = asyncio.Lock()
            self._locks[server_id] = (lock, 1)
            return lock
        lock, count = entry
        self._locks[server_id] = (lock, count + 1)
        return lock

    def _release_server_lock(self, server_id: str) -> None:
        entry = self._locks.get(server_id)
        if entry is None:
            return
        lock, count = entry
        if count <= 1:
            self._locks.pop(server_id, None)
        else:
            self._locks[server_id] = (lock, count - 1)

    @asynccontextmanager
    async def guard_server_access(self, server_id: str):
        """Serialize a live read with removal of that exact server record."""
        lock = self._acquire_server_lock(server_id)
        try:
            async with lock:
                yield
        finally:
            self._release_server_lock(server_id)

    async def _invoke_remover(
        self,
        *,
        server_id: str,
        operation_id: str,
        manifest_version: str,
        credentials: TransportCredentials,
        supported_tags: tuple[str, ...],
    ) -> ServerRemovalResult:
        remove_fn = self._remover.remove
        sig = inspect.signature(remove_fn)
        accepts_tags = "tags" in sig.parameters or any(
            p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()
        )
        if accepts_tags:
            coro = remove_fn(
                server_id=server_id,
                operation_id=operation_id,
                manifest_version=manifest_version,
                credentials=credentials,
                tags=supported_tags,
            )
        else:
            coro = remove_fn(  # type: ignore[call-arg]
                server_id=server_id,
                operation_id=operation_id,
                manifest_version=manifest_version,
                credentials=credentials,
            )
        return await asyncio.wait_for(coro, timeout=self._uninstall_timeout_s)

    def _log_deleted_fallback(
        self,
        *,
        delete_operation_id: str,
        cleanup_outcome: ServerCleanupOutcome,
        request_id: str | None = None,
        trace_id: str | None = None,
        trace_mode: TraceMode | None = None,
        duration_ns: int | None = None,
    ) -> None:
        eff_env: Literal["client", "eval"] = "eval" if self._journal.env == "eval" else "client"
        eff_mode: TraceMode | None = trace_mode
        if eff_env == "client":
            eff_mode = "local_client" if trace_id is not None else None
        safe_entry = SafeLogRecord(
            observed_at_utc=utc_now_iso(),
            level="ERROR",
            env=eff_env,
            logger=self._journal.fallback_logger.name,
            event="server.deleted.fallback",
            trace_id=trace_id,
            trace_mode=eff_mode,
            request_id=request_id if (request_id and is_safe_technical_id(request_id)) else None,
            scope_kind="operation",
            scope_id=(
                delete_operation_id
                if is_safe_technical_id(delete_operation_id)
                else None
            ),
            unbound=(request_id is None and trace_id is None),
            step="server.delete",
            outcome=cleanup_outcome,
            reason_code="storage_unavailable",
            seq=None,
            fallback=True,
            duration_ns=duration_ns if (duration_ns is not None and duration_ns >= 0) else None,
        )
        self._journal.fallback_logger.log(
            logging.ERROR,
            safe_entry.model_dump_json(exclude_none=True),
            extra={SAFE_LOG_EXTRA_ATTR: safe_entry},
        )

    async def delete_server(
        self,
        server_id: str,
        *,
        delete_operation_id: str | None = None,
    ) -> DeleteServerOutcome:
        """Remove host toolkit (best-effort within RD-005 timeout), delete row, and journal outcome."""
        lock = self._acquire_server_lock(server_id)
        try:
            async with lock:
                # 1. Verify current server row, install linkage, public snapshot & transport creds FIRST.
                meta = self._servers.get_server_lifecycle_meta(server_id)
                public = self._servers.get_server_public(server_id)
                creds = self._servers.get_transport_credentials(server_id)
                raw_secret = creds.get_ssh_key()

                # 2. Open standalone operation request root for server deletion (O-01 #2 / T02).
                op_id = delete_operation_id or f"del-{uuid4().hex}"
                start_mono = self._journal.now_monotonic_ns()
                del_req: ActiveRequestHandle | None = None
                try:
                    del_req = self._journal.start_request(
                        scope_kind="operation",
                        scope_id=op_id,
                        request_kind="delete",
                        operation_id=op_id,
                        started_mono_ns=start_mono,
                    )
                except (JournalStorageError, OSError):
                    del_req = None

                # 3. Compute supported toolkit tags only (never pass unsupported:* as toolkit profiles).
                supported_tags = tuple(
                    t for t in public["tags"] if isinstance(t, str) and not t.startswith("unsupported:")
                )

                # 4. Invoke pluggable H14 ServerRemover bounded by RD-005 uninstall_timeout_s.
                try:
                    raw_removal = await self._invoke_remover(
                        server_id=meta.server_id,
                        operation_id=meta.operation_id,
                        manifest_version=meta.manifest_version,
                        credentials=creds,
                        supported_tags=supported_tags,
                    )
                except asyncio.CancelledError:
                    if del_req is not None:
                        self._journal.release_request_spans(del_req.request_id, error_code="cancelled")
                    raise
                except TimeoutError:
                    raw_removal = ServerRemovalResult(
                        host_reachable=False,
                        cleanup_outcome="host_unreachable",
                        residual=(),
                        warning=UNREACHABLE_DELETE_WARNING,
                    )
                except Exception:  # noqa: BLE001 — remover fault still allows row removal with unreachable warning
                    raw_removal = ServerRemovalResult(
                        host_reachable=False,
                        cleanup_outcome="host_unreachable",
                        residual=(),
                        warning=UNREACHABLE_DELETE_WARNING,
                    )

                # 5. Normalize outcome & secret-scrubbed Russian warning.
                host_reachable = bool(raw_removal.host_reachable)
                residual = tuple(
                    scrub_secret_text(str(item), raw_secret=raw_secret)
                    for item in raw_removal.residual
                    if isinstance(item, str) and item.strip()
                )
                cleanup_outcome = _normalize_cleanup_outcome(
                    host_reachable=host_reachable,
                    raw_outcome=str(raw_removal.cleanup_outcome),
                    residual=residual,
                )

                warning: str | None
                if host_reachable and cleanup_outcome == "cleaned" and not residual:
                    warning = None
                elif isinstance(raw_removal.warning, str) and raw_removal.warning.strip():
                    warning = scrub_secret_text(raw_removal.warning.strip(), raw_secret=raw_secret)
                else:
                    warning = build_delete_warning(
                        host_reachable=host_reachable,
                        cleanup_outcome=cleanup_outcome,
                        residual=residual,
                    )

                warning_code: str | None = None
                if warning is not None:
                    if not host_reachable:
                        warning_code = "host_unreachable"
                    elif cleanup_outcome == "partial" or residual:
                        warning_code = "partial_cleanup"
                    else:
                        warning_code = "cleanup_failed"

                # 6. Always delete the SQLite row & permanently retire server_id (freeing canonical IP).
                try:
                    deleted = self._servers.delete_server(server_id)
                except BaseException:
                    if del_req is not None:
                        self._journal.release_request_spans(del_req.request_id, error_code="storage_unavailable")
                    raise

                # 7. Record `server.deleted` & finish operation request (safe JSON fallback on DB failure).
                step_dur = max(0, self._journal.now_monotonic_ns() - start_mono)
                journal_persisted = True
                logged_to_fallback = False
                try:
                    self._journal.record_server_deleted(
                        op_id,
                        server_id=deleted.server_id,
                        server_name=deleted.server_name,
                        ip=deleted.ip,
                        install_operation_id=deleted.operation_id,
                        manifest_version=deleted.manifest_version,
                        host_reachable=host_reachable,
                        cleanup_outcome=cleanup_outcome,
                        residual=residual,
                        warning=warning,
                        db_deleted=True,
                        warning_code=warning_code,
                        warning_shown=(warning is not None),
                        duration_ns=step_dur,
                        parent_context=del_req.telemetry_parent if del_req is not None else None,
                    )
                    if del_req is not None:
                        self._journal.finish_request(
                            del_req.request_id,
                            outcome=cleanup_outcome,
                        )
                except (JournalStorageError, OSError):
                    if del_req is not None:
                        self._journal.release_request_spans(
                            del_req.request_id,
                            error_code="journal_storage_error",
                        )
                    journal_persisted = False
                    logged_to_fallback = True
                    self._log_deleted_fallback(
                        delete_operation_id=op_id,
                        cleanup_outcome=cleanup_outcome,
                        request_id=del_req.request_id if del_req is not None else None,
                        trace_id=del_req.trace_id if del_req is not None else None,
                        trace_mode=del_req.trace_mode if del_req is not None else None,
                        duration_ns=step_dur,
                    )

                return DeleteServerOutcome(
                    server_id=deleted.server_id,
                    server_name=deleted.server_name,
                    ip=deleted.ip,
                    install_operation_id=deleted.operation_id,
                    manifest_version=deleted.manifest_version,
                    delete_operation_id=op_id,
                    host_reachable=host_reachable,
                    cleanup_outcome=cleanup_outcome,
                    residual=residual,
                    warning=warning,
                    journal_persisted=journal_persisted,
                    logged_to_fallback=logged_to_fallback,
                )
        finally:
            self._release_server_lock(server_id)


__all__ = [
    "DEFAULT_UNINSTALL_TIMEOUT_S",
    "UNREACHABLE_DELETE_WARNING",
    "DeleteServerOutcome",
    "ServerDeletionService",
    "build_delete_warning",
]
