"""SQLite + SQLAlchemy 2.x database foundations for Group U (U01, U02, U05)."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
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


def open_readonly_sqlite_engine(
    db_path: Path | str,
    *,
    busy_timeout_ms: int = 5000,
    echo: bool = False,
) -> Engine:
    """Open an existing file-backed SQLite database strictly in read-only URI mode (05.1).

    Guarantees:
    - Uses SQLite URI ``mode=ro&uri=true`` so the OS/SQLite layer forbids writes and sidecar creation.
    - Enforces ``PRAGMA query_only = ON`` and ``PRAGMA busy_timeout`` on every connection.
    - NEVER executes ``PRAGMA journal_mode = WAL`` and NEVER runs ``ensure_schema``.
    - Sets ``hide_parameters=True`` and ``NullPool`` so archived/external files are never mutated or held open.
    """
    raw_str = str(db_path).strip()
    if not raw_str:
        raise ValueError("db_path must be a non-empty filesystem path.")
    resolved = Path(raw_str).expanduser().resolve()
    if not resolved.is_file():
        raise FileNotFoundError(f"SQLite database file not found: {resolved}")

    timeout_int = max(0, int(busy_timeout_ms))
    timeout_s = max(0.1, timeout_int / 1000.0)
    sqlite_uri = f"{resolved.as_uri()}?mode=ro"
    url = URL.create(
        "sqlite",
        database=str(resolved),
        query={"mode": "ro", "uri": "true"},
    )

    def _connect_readonly() -> sqlite3.Connection:
        return sqlite3.connect(
            sqlite_uri,
            uri=True,
            check_same_thread=False,
            timeout=timeout_s,
        )

    engine = create_engine(
        url,
        creator=_connect_readonly,
        poolclass=NullPool,
        hide_parameters=True,
        echo=echo,
    )
    _ENGINE_BUSY_TIMEOUT_MS[engine] = timeout_int

    @event.listens_for(engine, "connect")
    def _on_ro_connect(dbapi_connection: Any, _connection_record: Any) -> None:
        dbapi_connection.isolation_level = None
        cursor = dbapi_connection.cursor()
        try:
            cursor.execute("PRAGMA query_only = ON")
            cursor.execute(f"PRAGMA busy_timeout = {timeout_int}")
        finally:
            cursor.close()

    @event.listens_for(engine, "begin")
    def _on_ro_begin(conn: Connection) -> None:
        conn.exec_driver_sql("BEGIN")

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
                CASE
                    WHEN je.schema_version >= 2 THEN mdv.format_valid
                    ELSE COALESCE(
                        json_extract(je.payload, '$.format_valid'),
                        mdv.format_valid
                    )
                END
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
    je.message_id AS message_id,
    je.request_id AS request_id,
    je.trace_id AS trace_id,
    je.trace_mode AS trace_mode,
    je.parent_span_id AS parent_span_id,
    je.call_id AS call_id,
    je.observed_at_utc AS observed_at_utc,
    je.clock_source AS clock_source,
    je.duration_ns AS duration_ns,
    je.duration_reason AS duration_reason,
    CASE
        WHEN je.kind = 'model.finished' AND je.schema_version >= 2 THEN mdv.fmt_json
        WHEN je.kind = 'model.finished' THEN COALESCE(json_extract(je.payload, '$.fmt_json'), mdv.fmt_json)
        ELSE NULL
    END AS fmt_json,
    CASE
        WHEN je.kind = 'model.finished' AND je.schema_version >= 2 THEN mdv.fmt_schema
        WHEN je.kind = 'model.finished' THEN COALESCE(json_extract(je.payload, '$.fmt_schema'), mdv.fmt_schema)
        ELSE NULL
    END AS fmt_schema,
    CASE
        WHEN je.kind = 'model.finished' AND je.schema_version >= 2 THEN mdv.executed
        WHEN je.kind = 'model.finished' THEN COALESCE(json_extract(je.payload, '$.executed'), mdv.executed)
        ELSE NULL
    END AS executed
FROM journal_events AS je
LEFT JOIN model_dispatch_validations AS mdv
    ON je.kind = 'model.finished'
   AND je.scope_kind = mdv.scope_kind
   AND je.scope_id = mdv.scope_id
   AND je.model_call_id = mdv.model_call_id
   AND json_extract(je.payload, '$.status') = 'ok'
WHERE je.is_fixture = 0
  AND COALESCE(je.sli_excluded, 0) = 0
"""

_JOURNAL_V2_COLUMNS: tuple[tuple[str, str], ...] = (
    ("request_id", "VARCHAR"),
    ("parent_span_id", "VARCHAR"),
    ("trace_mode", "VARCHAR(32)"),
    ("observed_at_utc", "VARCHAR(32)"),
    ("clock_source", "VARCHAR(32)"),
    ("duration_ns", "INTEGER"),
    ("duration_reason", "VARCHAR(64)"),
    ("content_hash_version", "INTEGER NOT NULL DEFAULT 1"),
    ("sli_excluded", "BOOLEAN NOT NULL DEFAULT 0"),
)

_JOURNAL_V2_INDEXES: tuple[str, ...] = (
    "CREATE INDEX IF NOT EXISTS ix_journal_request_id ON journal_events (request_id)",
    "CREATE INDEX IF NOT EXISTS ix_journal_trace_id ON journal_events (trace_id)",
    "CREATE INDEX IF NOT EXISTS ix_journal_observed_at ON journal_events (env, observed_at_utc)",
)


def is_readonly_sqlite_url(url: URL) -> bool:
    """Return True if the SQLAlchemy SQLite URL specifies read-only mode (``mode=ro``)."""
    query_mode = url.query.get("mode")
    if isinstance(query_mode, str) and query_mode.lower() == "ro":
        return True
    if isinstance(query_mode, (list, tuple)) and any(str(v).lower() == "ro" for v in query_mode):
        return True
    return "mode=ro" in str(url).lower()


def ensure_schema(engine: Engine) -> None:
    """Idempotently create tables, migrate legacy v1 ``journal_events`` columns, and refresh ``VIEW ev``.

    Strictly refuses read-only SQLite URLs (``mode=ro``) so read-only inspection never mutates DB state.
    """
    if is_readonly_sqlite_url(engine.url):
        raise ValueError("ensure_schema cannot run against a read-only SQLite connection (mode=ro).")

    # Ensure ORM models are imported and registered with Base.metadata.
    from stackhand.app import journal as _journal  # noqa: F401
    from stackhand.app import servers as _servers  # noqa: F401

    Base.metadata.create_all(engine)

    with engine.begin() as conn:
        cols_result = conn.execute(text("PRAGMA table_info(journal_events)")).all()
        existing_cols = {str(row[1]) for row in cols_result}
        for col_name, col_ddl in _JOURNAL_V2_COLUMNS:
            if col_name not in existing_cols:
                conn.execute(text(f"ALTER TABLE journal_events ADD COLUMN {col_name} {col_ddl}"))
        for idx_ddl in _JOURNAL_V2_INDEXES:
            conn.execute(text(idx_ddl))
        conn.execute(text("DROP VIEW IF EXISTS ev"))
        conn.execute(text(_SLI_VIEW_DDL))


def create_schema(engine: Engine) -> None:
    """Create all Group U SQLite tables, backward-compatible v2 columns, indexes, and ``ev`` SLI view."""
    ensure_schema(engine)
