"""SQLite + SQLAlchemy 2.x database foundations for Group U (U01, U02, U05)."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import Any
from weakref import WeakKeyDictionary

from sqlalchemy import Engine, create_engine, event, text
from sqlalchemy.engine import URL, Connection, make_url
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker
from sqlalchemy.pool import NullPool, StaticPool

UTC_FIXED_FORMAT = "%Y-%m-%dT%H:%M:%S.%fZ"
_ENGINE_BUSY_TIMEOUT_MS: WeakKeyDictionary[Engine, int] = WeakKeyDictionary()


class Base(DeclarativeBase):
    """Shared SQLAlchemy 2.x declarative base for Stackhand SQLite tables."""


def normalize_utc_timestamp(ts: datetime | str | None = None) -> str:
    """Normalize a timezone-aware datetime/ISO string to fixed-width UTC ISO-8601.

    Output format is strictly ``YYYY-MM-DDTHH:MM:SS.ffffffZ`` so lexicographic SQL
    range comparisons (``ts >= :from_utc AND ts < :to_utc``) are exact.
    """
    if ts is None:
        dt = datetime.now(UTC)
    elif isinstance(ts, datetime):
        dt = ts
    elif isinstance(ts, str):
        stripped = ts.strip()
        if not stripped:
            raise ValueError("Timestamp string must be non-empty.")
        try:
            dt = datetime.fromisoformat(stripped)
        except ValueError as exc:
            raise ValueError("Timestamp must be a valid ISO-8601 datetime with timezone.") from exc
    else:
        raise ValueError("Timestamp must be a datetime, ISO-8601 string, or None.")

    if dt.tzinfo is None or dt.utcoffset() is None:
        raise ValueError("Timestamp must include an explicit timezone offset or 'Z'.")

    return dt.astimezone(UTC).strftime(UTC_FIXED_FORMAT)


def utc_now_iso() -> str:
    """Return the current UTC time in fixed-width ``YYYY-MM-DDTHH:MM:SS.ffffffZ`` format."""
    return normalize_utc_timestamp(datetime.now(UTC))


def is_memory_sqlite_url(url: URL) -> bool:
    """Return True if the SQLAlchemy URL targets an in-memory SQLite database."""
    db_name = url.database
    return db_name is None or db_name == "" or db_name == ":memory:" or "mode=memory" in str(url)


def _attach_sqlite_listeners(
    engine: Engine,
    *,
    busy_timeout_ms: int,
    is_memory: bool,
    enable_wal: bool,
) -> None:
    timeout_int = max(0, int(busy_timeout_ms))

    @event.listens_for(engine, "connect")
    def _on_connect(dbapi_connection: Any, _connection_record: Any) -> None:
        # Take explicit transaction control so BEGIN IMMEDIATE works reliably under SQLAlchemy 2.x.
        dbapi_connection.isolation_level = None
        cursor = dbapi_connection.cursor()
        try:
            cursor.execute("PRAGMA foreign_keys = ON")
            cursor.execute(f"PRAGMA busy_timeout = {timeout_int}")
            if not is_memory and enable_wal:
                row = cursor.execute("PRAGMA journal_mode").fetchone()
                current_mode = str(row[0]).lower() if row and row[0] is not None else ""
                if current_mode != "wal":
                    cursor.execute("PRAGMA journal_mode = WAL")
        finally:
            cursor.close()

    @event.listens_for(engine, "begin")
    def _on_begin(conn: Connection) -> None:
        if conn.info.get("begin_immediate"):
            conn.exec_driver_sql("BEGIN IMMEDIATE")
        else:
            conn.exec_driver_sql("BEGIN")


def create_sqlite_engine(
    db_url: str = "sqlite://",
    *,
    busy_timeout_ms: int = 5000,
    echo: bool = False,
) -> Engine:
    """Create a hardened SQLAlchemy 2.x SQLite engine.

    - ``hide_parameters=True`` is always enforced so bound values (such as SSH keys)
      never appear in SQLAlchemy logs or exception renderings.
    - ``PRAGMA foreign_keys = ON`` and ``PRAGMA busy_timeout`` are set on every connection.
    - File-backed SQLite uses WAL journal mode and ``check_same_thread=False``.
    - In-memory SQLite uses ``StaticPool`` and ``check_same_thread=False``.
    """
    url = make_url(db_url)
    if url.get_backend_name() != "sqlite":
        raise ValueError(f"Expected a sqlite URL, got backend {url.get_backend_name()!r}.")

    is_memory = is_memory_sqlite_url(url)
    connect_args: dict[str, Any] = {
        "check_same_thread": False,
        "timeout": max(0.1, busy_timeout_ms / 1000.0),
    }

    kwargs: dict[str, Any] = {
        "connect_args": connect_args,
        "hide_parameters": True,
        "echo": echo,
    }
    if is_memory:
        kwargs["poolclass"] = StaticPool

    engine = create_engine(url, **kwargs)
    _ENGINE_BUSY_TIMEOUT_MS[engine] = busy_timeout_ms
    _attach_sqlite_listeners(
        engine,
        busy_timeout_ms=busy_timeout_ms,
        is_memory=is_memory,
        enable_wal=True,
    )
    return engine


def session_factory(engine: Engine) -> sessionmaker[Session]:
    """Build a standard SQLAlchemy 2.x sessionmaker bound to ``engine``."""
    return sessionmaker(bind=engine, expire_on_commit=False)


@contextmanager
def immediate_transaction(engine: Engine) -> Iterator[Session]:
    """Run an atomic write transaction under SQLite ``BEGIN IMMEDIATE``.

    Acquiring the RESERVED write lock up front prevents SQLite read-to-write upgrade
    deadlocks under concurrent multi-threaded event appends or server commits.
    """
    with engine.connect() as conn:
        conn.info["begin_immediate"] = True
        try:
            with conn.begin(), Session(bind=conn, expire_on_commit=False) as session:
                yield session
                session.flush()
        finally:
            conn.info.pop("begin_immediate", None)


@contextmanager
def open_independent_session(engine: Engine) -> Iterator[Session]:
    """Open a brand-new SQLite session over an independent connection.

    For file-backed databases this creates a short-lived ``NullPool`` engine pointing at
    the same file (without toggling WAL) so post-commit reconciliation observes strictly
    committed durable state completely outside any prior connection or transaction.
    """
    if is_memory_sqlite_url(engine.url):
        with Session(bind=engine, expire_on_commit=False) as session:
            yield session
        return

    busy_timeout_ms = _ENGINE_BUSY_TIMEOUT_MS.get(engine, 5000)
    probe_engine = create_engine(
        engine.url,
        poolclass=NullPool,
        connect_args={
            "check_same_thread": False,
            "timeout": max(0.1, busy_timeout_ms / 1000.0),
        },
        hide_parameters=True,
    )
    _attach_sqlite_listeners(
        probe_engine,
        busy_timeout_ms=busy_timeout_ms,
        is_memory=False,
        enable_wal=False,
    )
    try:
        with Session(bind=probe_engine, expire_on_commit=False) as session:
            yield session
    finally:
        probe_engine.dispose()


_SLI_VIEW_DDL = """
CREATE VIEW ev AS
SELECT
    je.env AS env,
    je.kind AS kind,
    je.ts AS ts,
    CASE
        WHEN je.kind = 'model.finished' THEN
            json_set(
                CASE
                    WHEN json_extract(je.payload, '$.status') IN (
                        'ok', 'network', 'timeout', 'http', 'protocol', 'cancelled', 'transport_error'
                    ) THEN je.payload
                    ELSE json_set(je.payload, '$.status', NULL)
                END,
                '$.format_valid',
                COALESCE(
                    json_extract(je.payload, '$.format_valid'),
                    mdv.format_valid
                )
            )
        ELSE je.payload
    END AS payload,
    COALESCE(je.series_id, json_extract(je.payload, '$.series_id')) AS series_id,
    je.scope_kind AS scope_kind,
    je.scope_id AS scope_id,
    je.event_id AS event_id,
    je.seq AS seq,
    je.role AS role,
    je.model_call_id AS model_call_id,
    je.attempt_no AS attempt_no,
    je.turn_id AS turn_id,
    je.run_id AS run_id,
    je.message_id AS message_id
FROM journal_events AS je
LEFT JOIN model_dispatch_validations AS mdv
    ON je.kind = 'model.finished'
   AND je.scope_kind = mdv.scope_kind
   AND je.scope_id = mdv.scope_id
   AND je.model_call_id = mdv.model_call_id
   AND json_extract(je.payload, '$.status') = 'ok'
WHERE je.is_fixture = 0
"""


def create_schema(engine: Engine) -> None:
    """Create all Group U SQLite tables, partial unique indexes, and the ``ev`` SLI view."""
    # Ensure ORM models are imported and registered with Base.metadata.
    from stackhand.app import journal as _journal  # noqa: F401
    from stackhand.app import servers as _servers  # noqa: F401

    Base.metadata.create_all(engine)
    with engine.begin() as conn:
        conn.execute(text("DROP VIEW IF EXISTS ev"))
        conn.execute(text(_SLI_VIEW_DDL))
