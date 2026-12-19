"""H13/H14. Production system toolkit installer, reconciler, compensator, and server remover.

Directly satisfies the backend protocols from ``stackhand.app`` with zero adapter boilerplate:
- ``SystemToolkitInstaller`` implements ``ToolkitInstaller`` & ``ReconcilableToolkitInstaller``
  (``stackhand.app.graph_adapter`` & ``stackhand.app.install``).
- ``SystemServerRemover`` implements ``ServerRemover``
  (``stackhand.app.graph_adapter`` & ``stackhand.app.removal``).
- ``ToolkitInstanceMetadata`` bridges verified installation boundaries directly into
  ``H-P5`` ``HostRuntimeContext`` (``installation_id``, ``installation_file_boundaries``,
  ``install_started_at``).

Enforces ``docs/canon/contracts/toolkit-lifecycle.md``, ``server-record.md``,
``telegraf-profiles.md``, ``docs/plans/H/H-P6.md``, and ``RD-005`` timeouts
(``120.0 s`` install / ``60.0 s`` rollback & uninstall).
"""

from __future__ import annotations

import asyncio
import hashlib
import inspect
import json
import os
import shlex
import tempfile
import time
from collections.abc import Awaitable, Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager, suppress
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from types import MappingProxyType
from typing import TYPE_CHECKING, Any, Literal, Protocol, runtime_checkable

import asyncssh

from ._context import HostRuntimeContext
from .collectors import DEFAULT_ADVANCE_INTERVAL_S, render_collectors_for_manifest
from .installer_script import (
    TOOLKIT_COLLECTORS_DIR,
    TOOLKIT_CURSOR_DIR,
    TOOLKIT_LOG_DIR,
    TOOLKIT_MANIFEST_PATH,
    TOOLKIT_TELEGRAF_DROPIN_PATH,
    TOOLKIT_TELEGRAF_MAIN_CONF_PATH,
    render_inline_installer_invocation,
)
from .observations import verify_manifest_readiness
from .probe import FileBoundary, ObservedSourceFile, SourceFileBoundaries
from .profiles import (
    PINNED_TELEGRAF_VERSION,
    TOOLKIT_INSTALL_TIMEOUT_S,
    TOOLKIT_ROLLBACK_TIMEOUT_S,
    TOOLKIT_UNINSTALL_TIMEOUT_S,
    TOOLKIT_VERSION,
    HostObservationProfile,
    ToolkitManifest,
    build_toolkit_manifest,
    is_archive_filename_for_src,
    render_telegraf_config,
)
from .ssh import (
    Connection,
    DirEntry,
    HostReader,
    HostSession,
    InstallPolicy,
    ProfileInstallPolicies,
    TransportFailure,
)
from .telemetry import _reject_replay_sentinel

if TYPE_CHECKING:
    from stackhand.app.graph_adapter import InstallReceipt, ServerRemovalResult
    from stackhand.app.install import (
        CompensationOutcome,
        CompensationReceipt,
        InstallManifestSpec,
        RightsRechecker,
    )
    from stackhand.app.schemas import ServerCleanupOutcome
    from stackhand.app.servers import InstallIntent, TransportCredentials

# ---------------------------------------------------------------------------
# Lazy runtime constructors for stackhand.app types (100% circular-import free)
# ---------------------------------------------------------------------------


def _make_install_receipt(
    *,
    operation_id: str,
    server_id: str,
    outcome: Literal["ready", "failed_clean", "failed_residual", "unknown"],
    records: tuple[dict[str, Any], ...] = (),
    applied: tuple[str, ...] = (),
    residual: tuple[str, ...] = (),
    failure_step: str | None = None,
    warning: str | None = None,
) -> InstallReceipt:
    from stackhand.app.graph_adapter import InstallReceipt as RuntimeInstallReceipt

    return RuntimeInstallReceipt(
        operation_id=operation_id,
        server_id=server_id,
        outcome=outcome,
        records=records,
        applied=applied,
        residual=residual,
        failure_step=failure_step,
        warning=warning,
    )


def _make_compensation_receipt(
    *,
    outcome: CompensationOutcome,
    residual: tuple[str, ...] = (),
    detail: str = "",
) -> CompensationReceipt:
    from stackhand.app.install import CompensationReceipt as RuntimeCompensationReceipt

    return RuntimeCompensationReceipt(
        outcome=outcome,
        residual=residual,
        detail=detail,
    )


def _make_server_removal_result(
    *,
    host_reachable: bool,
    cleanup_outcome: ServerCleanupOutcome,
    residual: tuple[str, ...] = (),
    warning: str | None = None,
) -> ServerRemovalResult:
    from stackhand.app.graph_adapter import ServerRemovalResult as RuntimeServerRemovalResult

    return RuntimeServerRemovalResult(
        host_reachable=host_reachable,
        cleanup_outcome=cleanup_outcome,
        residual=residual,
        warning=warning,
    )


def manifest_to_install_spec(manifest: ToolkitManifest) -> InstallManifestSpec:
    """Convert an H07 ``ToolkitManifest`` into an exact U09 ``InstallManifestSpec``."""
    from stackhand.app.install import (
        InstallManifestSpec as RuntimeInstallManifestSpec,
    )
    from stackhand.app.install import (
        RequiredSourceSpec as RuntimeRequiredSourceSpec,
    )

    required = tuple(
        RuntimeRequiredSourceSpec(
            profile=entry.profile,
            src=entry.src,
            kind=entry.kind,
            v=entry.v,
            site=entry.site,
            target=entry.target,
            input=entry.input_id,
        )
        for entry in manifest.entries
    )
    return RuntimeInstallManifestSpec(
        manifest_version=manifest.manifest_version,
        supported_tags=tuple(manifest.tags),
        required_sources=required,
    )


# ---------------------------------------------------------------------------
# Secret scrubbing & known_hosts resolution
# ---------------------------------------------------------------------------


def _scrub_secret(text: str, raw_key: bytes | str | None) -> str:
    if not text:
        return ""
    cleaned = text
    key_str = ""
    if isinstance(raw_key, bytes):
        key_str = raw_key.decode("utf-8", errors="ignore")
    elif isinstance(raw_key, str):
        key_str = raw_key
    if key_str:
        cleaned = cleaned.replace(key_str, "[REDACTED]")
        for line in key_str.splitlines():
            stripped = line.strip()
            if len(stripped) >= 8:
                cleaned = cleaned.replace(stripped, "[REDACTED]")
    return cleaned


@contextmanager
def _materialize_known_hosts(
    known_hosts: str | Path | Sequence[str] | None,
) -> Iterator[str | None]:
    """Resolve ``known_hosts`` to a file path without ever disabling host-key checks."""
    if known_hosts is None:
        yield None
        return
    if isinstance(known_hosts, (Path, str)):
        path_str = str(known_hosts).strip()
        yield path_str or None
        return

    entries = [str(item).strip() for item in known_hosts if str(item).strip()]
    if not entries:
        yield None
        return

    lines: list[str] = []
    for entry in entries:
        candidate = Path(entry)
        if candidate.is_file():
            lines.append(candidate.read_text(encoding="utf-8").strip())
        else:
            lines.append(entry)

    payload = "\n".join(part for part in lines if part) + "\n"
    fd, tmp_path = tempfile.mkstemp(prefix="stackhand-h13-kh-", text=True)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(payload)
        yield tmp_path
    finally:
        with suppress(OSError):
            os.unlink(tmp_path)


def _render_telegraf_main_conf(
    *,
    agent_interval: str = "5m",
    flush_interval: str = "10s",
    catalog_marker: str | None = None,
) -> str:
    header = (
        f"# Managed by Stackhand toolkit ({catalog_marker})\n"
        if catalog_marker
        else "# Managed by Stackhand toolkit.\n"
    )
    return (
        header
        + "[agent]\n"
        + f'  interval = "{agent_interval}"\n'
        + "  round_interval = false\n"
        + "  metric_batch_size = 1000\n"
        + "  metric_buffer_limit = 10000\n"
        + '  collection_jitter = "0s"\n'
        + f'  flush_interval = "{flush_interval}"\n'
        + '  flush_jitter = "0s"\n'
        + '  precision = "1s"\n'
        + "  omit_hostname = false\n"
    )


# ---------------------------------------------------------------------------
# Versioned Catalog Registry (H-P6-T12)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ToolkitCatalogVersion:
    """Immutable specification of one catalog manifest version.

    Upgrading the catalog registers a new ``ToolkitCatalogVersion`` without touching any
    already-added server's config or installed version; only removal + re-add overwrites the
    own configs at the same paths with the newer catalog version.
    """

    manifest_version: str
    toolkit_version: str = TOOLKIT_VERSION
    telegraf_version: str = PINNED_TELEGRAF_VERSION
    log_dir: str = TOOLKIT_LOG_DIR
    collectors_dir: str = TOOLKIT_COLLECTORS_DIR
    cursor_dir: str = TOOLKIT_CURSOR_DIR
    telegraf_config_path: str = TOOLKIT_TELEGRAF_DROPIN_PATH
    telegraf_main_conf_path: str = TOOLKIT_TELEGRAF_MAIN_CONF_PATH
    manifest_path: str = TOOLKIT_MANIFEST_PATH
    install_timeout_s: float = TOOLKIT_INSTALL_TIMEOUT_S
    rollback_timeout_s: float = TOOLKIT_ROLLBACK_TIMEOUT_S
    uninstall_timeout_s: float = TOOLKIT_UNINSTALL_TIMEOUT_S
    config_marker: str | None = None

    def __post_init__(self) -> None:
        if not self.manifest_version.strip():
            raise ValueError("manifest_version не может быть пустым.")
        if not self.toolkit_version.strip():
            raise ValueError("toolkit_version не может быть пустым.")
        if not self.telegraf_version.strip():
            raise ValueError("telegraf_version не может быть пустым.")
        if self.install_timeout_s <= 0 or self.rollback_timeout_s <= 0 or self.uninstall_timeout_s <= 0:
            raise ValueError("Таймауты версии каталога должны быть положительными.")


_V1_CATALOG_VERSION = ToolkitCatalogVersion(
    manifest_version="1",
    toolkit_version=TOOLKIT_VERSION,
    telegraf_version=PINNED_TELEGRAF_VERSION,
    log_dir=TOOLKIT_LOG_DIR,
    collectors_dir=TOOLKIT_COLLECTORS_DIR,
    cursor_dir=TOOLKIT_CURSOR_DIR,
    telegraf_config_path=TOOLKIT_TELEGRAF_DROPIN_PATH,
    telegraf_main_conf_path=TOOLKIT_TELEGRAF_MAIN_CONF_PATH,
    manifest_path=TOOLKIT_MANIFEST_PATH,
    install_timeout_s=TOOLKIT_INSTALL_TIMEOUT_S,
    rollback_timeout_s=TOOLKIT_ROLLBACK_TIMEOUT_S,
    uninstall_timeout_s=TOOLKIT_UNINSTALL_TIMEOUT_S,
)

# Canonical default versions (includes "v0.4-min" alias used by U-P5/A-06 defaults).
MANIFEST_VERSIONS: Mapping[str, ToolkitCatalogVersion] = MappingProxyType(
    {
        "1": _V1_CATALOG_VERSION,
        "v0.4-min": replace(_V1_CATALOG_VERSION, manifest_version="v0.4-min"),
    }
)


class ToolkitCatalogRegistry:
    """Mutable catalog of release manifest versions supporting safe upgrades (H-P6-T12)."""

    def __init__(
        self,
        versions: Mapping[str, ToolkitCatalogVersion] | None = None,
        *,
        active_version: str = "1",
    ) -> None:
        self._versions: dict[str, ToolkitCatalogVersion] = dict(
            MANIFEST_VERSIONS if versions is None else versions
        )
        if active_version not in self._versions:
            raise KeyError(f"Активная версия каталога {active_version!r} отсутствует в реестре.")
        self._active_version = active_version

    @property
    def active_version(self) -> str:
        return self._active_version

    @active_version.setter
    def active_version(self, version_id: str) -> None:
        if version_id not in self._versions:
            raise KeyError(f"Неизвестная версия каталога {version_id!r}.")
        self._active_version = version_id

    @property
    def versions(self) -> Mapping[str, ToolkitCatalogVersion]:
        return MappingProxyType(self._versions)

    def register(
        self,
        spec: ToolkitCatalogVersion,
        *,
        set_active: bool = False,
    ) -> None:
        self._versions[spec.manifest_version] = spec
        if set_active:
            self._active_version = spec.manifest_version

    def get(self, version_id: str | None = None) -> ToolkitCatalogVersion:
        key = self._active_version if version_id is None else version_id
        if key not in self._versions:
            raise KeyError(f"Неизвестная версия манифеста каталога: {key!r}.")
        return self._versions[key]

    def build_manifest(
        self,
        profile: HostObservationProfile,
        *,
        version: str | None = None,
    ) -> ToolkitManifest:
        spec = self.get(version)
        base = build_toolkit_manifest(
            profile,
            log_dir=spec.log_dir,
            collectors_dir=spec.collectors_dir,
            cursor_dir=spec.cursor_dir,
            telegraf_config_path=spec.telegraf_config_path,
            manifest_path=spec.manifest_path,
        )
        versioned_entries = tuple(
            replace(entry, v=spec.toolkit_version) for entry in base.entries
        )
        return replace(
            base,
            manifest_version=spec.manifest_version,
            toolkit_version=spec.toolkit_version,
            telegraf_version=spec.telegraf_version,
            install_timeout_s=spec.install_timeout_s,
            rollback_timeout_s=spec.rollback_timeout_s,
            uninstall_timeout_s=spec.uninstall_timeout_s,
            entries=versioned_entries,
            packages=(f"telegraf={spec.telegraf_version}",),
        )


# ---------------------------------------------------------------------------
# Instance Metadata & Boundary Parsing (H-P6 -> H-P5 Bridge)
# ---------------------------------------------------------------------------


def parse_file_boundary(raw: Mapping[str, Any]) -> FileBoundary:
    """Reconstruct a ``FileBoundary`` from host-side JSON."""
    exists = bool(raw.get("exists", False))
    size_bytes = int(raw.get("size_bytes", 0)) if exists else 0
    return FileBoundary(
        path=str(raw["path"]),
        exists=exists,
        size_bytes=size_bytes,
        inode=int(raw["inode"]) if raw.get("inode") is not None else None,
        dev=int(raw["dev"]) if raw.get("dev") is not None else None,
        mtime_epoch=float(raw["mtime_epoch"]) if raw.get("mtime_epoch") is not None else None,
        content_sha256=str(raw["content_sha256"]) if raw.get("content_sha256") is not None else None,
        is_archive=bool(raw.get("is_archive", False)),
    )


def parse_source_file_boundaries(
    raw: Mapping[str, Any] | None,
) -> dict[str, SourceFileBoundaries]:
    """Reconstruct ``{src: SourceFileBoundaries}`` from host-side ``pre_install_boundaries`` JSON."""
    if not isinstance(raw, Mapping):
        return {}
    result: dict[str, SourceFileBoundaries] = {}
    for src, item in raw.items():
        if not isinstance(src, str) or not isinstance(item, Mapping):
            continue
        active_raw = item.get("active")
        if not isinstance(active_raw, Mapping):
            continue
        active_fb = parse_file_boundary(active_raw)
        archives_raw = item.get("archives")
        archive_fbs: list[FileBoundary] = []
        if isinstance(archives_raw, Sequence) and not isinstance(archives_raw, (str, bytes)):
            for arch in archives_raw:
                if isinstance(arch, Mapping):
                    archive_fbs.append(parse_file_boundary(arch))
        result[src] = SourceFileBoundaries(
            src=str(item.get("src") or src),
            active_path=str(item.get("active_path") or active_fb.path),
            active=active_fb,
            archives=tuple(archive_fbs),
        )
    return result


def _parse_iso_utc(raw: Any, fallback: datetime) -> datetime:
    if isinstance(raw, str) and raw.strip():
        text = raw.strip()
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        with suppress(ValueError):
            parsed = datetime.fromisoformat(text)
            if parsed.tzinfo is not None:
                return parsed.astimezone(UTC)
    return fallback.astimezone(UTC)


@dataclass(frozen=True)
class ToolkitInstanceMetadata:
    """Verified installation metadata persisted/returned for H-P5 historical boundary isolation."""

    operation_id: str
    server_id: str
    manifest_version: str
    toolkit_version: str
    telegraf_version: str
    tags: tuple[str, ...]
    log_dir: str
    pre_install_boundaries: Mapping[str, SourceFileBoundaries]
    installed_at: datetime
    manifest: ToolkitManifest | None = None

    def __post_init__(self) -> None:
        if self.installed_at.tzinfo is None or self.installed_at.utcoffset() is None:
            raise ValueError("installed_at должен содержать часовой пояс.")
        object.__setattr__(
            self,
            "pre_install_boundaries",
            MappingProxyType(dict(self.pre_install_boundaries)),
        )

    def to_host_runtime_context(
        self,
        *,
        clock: Callable[[], datetime] | None = None,
        count_tokens: Callable[[str], int] | None = None,
        token_limit: int = 2000,
        backup_paths: tuple[str, ...] = (),
        https_sites: Mapping[str, str] = MappingProxyType({}),
        web_targets: tuple[Any, ...] = (),
        web_access_logs: tuple[Any, ...] = (),
        observed_units: Sequence[str] | None = None,
    ) -> HostRuntimeContext:
        """Build an ``H-P5`` ``HostRuntimeContext`` bound strictly to this installation."""
        return HostRuntimeContext(
            log_dir=self.log_dir,
            installation_id=self.server_id,
            install_started_at=self.installed_at,
            installation_file_boundaries=self.pre_install_boundaries,
            clock=clock,
            count_tokens=count_tokens,
            token_limit=token_limit,
            backup_paths=backup_paths,
            https_sites=https_sites,
            web_targets=web_targets,
            web_access_logs=web_access_logs,
            observed_units=observed_units,
        )


# ---------------------------------------------------------------------------
# Privileged Remote Script Execution & Pipelined SFTP Readiness Polling
# ---------------------------------------------------------------------------


@runtime_checkable
class PrivilegedScriptExecutor(Protocol):
    """Transport abstraction executing structured host-side ``installer_script`` requests."""

    async def run(
        self,
        connection: Connection,
        request: Mapping[str, Any],
        *,
        timeout_s: float,
    ) -> dict[str, Any]: ...


class AsyncSSHScriptExecutor:
    """Production AsyncSSH executor invoking ``installer_script`` with strict ``known_hosts``.

    Zero shell interpolation of user strings: runs either
    - ``/usr/bin/sudo -n -u root -- <installer_path>`` with pure JSON on stdin, OR
    - ``/usr/bin/sudo -n -u root -- /usr/bin/python3 -`` with a self-contained pure-Python
      inline wrapper carrying base64-encoded JSON on stdin.
    """

    def __init__(
        self,
        *,
        installer_path: str | None = None,
        retry_delay_s: float = 5.0,
        use_sudo: bool = True,
    ) -> None:
        if installer_path is not None and (not installer_path.startswith("/") or "\x00" in installer_path):
            raise ValueError("installer_path должен быть абсолютным путём Linux без U+0000.")
        self.installer_path = installer_path
        self.retry_delay_s = float(retry_delay_s)
        self.use_sudo = bool(use_sudo)

    def _build_command_and_stdin(
        self,
        connection: Connection,
        request: Mapping[str, Any],
    ) -> tuple[tuple[str, ...], str]:
        need_sudo = self.use_sudo and connection.user != "root"
        prefix: tuple[str, ...] = ("/usr/bin/sudo", "-n", "-u", "root", "--") if need_sudo else ()
        if self.installer_path is not None:
            argv = (*prefix, self.installer_path)
            stdin_payload = json.dumps(dict(request), ensure_ascii=False) + "\n"
            return argv, stdin_payload
        argv = (*prefix, "/usr/bin/python3", "-")
        stdin_payload = render_inline_installer_invocation(request)
        return argv, stdin_payload

    async def run(
        self,
        connection: Connection,
        request: Mapping[str, Any],
        *,
        timeout_s: float,
    ) -> dict[str, Any]:
        _reject_replay_sentinel(connection)
        if isinstance(timeout_s, bool) or not isinstance(timeout_s, (int, float)) or timeout_s <= 0:
            raise ValueError("Таймаут выполнения скрипта должен быть положительным числом.")
        reader = HostReader(connection, retry_delay_s=min(self.retry_delay_s, max(0.0, timeout_s / 4.0)))
        argv, stdin_payload = self._build_command_and_stdin(connection, request)
        command = shlex.join(argv)

        async with reader.open_session(timeout_s=float(timeout_s)) as session:
            try:
                completed = await session._conn.run(command, input=stdin_payload, check=False)
            except (asyncssh.DisconnectError, ConnectionError):
                raise TransportFailure(
                    "unreachable",
                    "SSH-соединение потеряно во время выполнения операции тулкита.",
                    "Повторите сверку состояния хоста без автоматической переустановки.",
                ) from None
            except asyncssh.ChannelOpenError:
                raise TransportFailure(
                    "command-failed",
                    "Не удалось открыть SSH-канал для операции тулкита.",
                    "Проверьте доступность хоста и повторите сверку.",
                ) from None
            except asyncssh.Error:
                raise TransportFailure(
                    "command-failed",
                    "Операция тулкита завершилась транспортной ошибкой SSH.",
                    "Проверьте состояние подключения и выполните сверку.",
                ) from None

            if completed.exit_status is None:
                raise TransportFailure(
                    "unreachable",
                    "SSH-сессия прервалась до завершения команды тулкита.",
                    "Исход операции на хосте требует сверки.",
                )

            stdout = (
                completed.stdout.decode("utf-8", errors="replace")
                if isinstance(completed.stdout, bytes)
                else str(completed.stdout or "")
            )
            stderr = (
                completed.stderr.decode("utf-8", errors="replace")
                if isinstance(completed.stderr, bytes)
                else str(completed.stderr or "")
            )

        lines = [line.strip() for line in stdout.splitlines() if line.strip()]
        if not lines:
            lower_err = stderr.lower()
            if "password" in lower_err or "not allowed" in lower_err or "permission denied" in lower_err:
                raise TransportFailure(
                    "permission-denied",
                    f"Недостаточно прав для запуска установщика тулкита: {stderr.strip()}",
                    "Проверьте беспарольные права sudo для установщика.",
                )
            raise TransportFailure(
                "command-failed",
                f"Установщик тулкита вернул пустой ответ (exit={completed.exit_status}): {stderr.strip()}",
                "Требуется сверка состояния хоста.",
            )

        try:
            parsed = json.loads(lines[-1])
        except json.JSONDecodeError:
            raise TransportFailure(
                "command-failed",
                f"Установщик тулкита вернул некорректный JSON (exit={completed.exit_status}).",
                "Требуется сверка состояния хоста.",
            ) from None

        if not isinstance(parsed, dict):
            raise TransportFailure(
                "command-failed",
                "Ответ установщика тулкита не является JSON-объектом.",
                "Требуется сверка состояния хоста.",
            )
        return parsed


async def _stat_remote_posix(
    session: HostSession,
    path: str,
) -> tuple[int | None, int | None, int | None, float | None]:
    if not path.startswith("/") or "\x00" in path:
        return None, None, None, None
    command = shlex.join(("/usr/bin/stat", "-c", "%d %i %s %Y", "--", path))
    try:
        completed = await session._conn.run(command, check=False)
    except (asyncssh.Error, ConnectionError, OSError):
        return None, None, None, None
    if completed.exit_status != 0:
        return None, None, None, None
    out = (
        completed.stdout.decode("utf-8", errors="replace")
        if isinstance(completed.stdout, bytes)
        else str(completed.stdout or "")
    )
    parts = out.strip().split()
    if len(parts) != 4:
        return None, None, None, None
    try:
        return int(parts[0]), int(parts[1]), int(parts[2]), float(parts[3])
    except ValueError:
        return None, None, None, None


async def _read_single_observed_file(
    session: HostSession,
    entry: DirEntry,
    *,
    is_archive: bool,
    need_posix_stat: bool,
) -> ObservedSourceFile:
    dev: int | None = None
    inode: int | None = None
    stat_mtime: float | None = None
    if need_posix_stat:
        dev, inode, _stat_size, stat_mtime = await _stat_remote_posix(session, entry.path)
    try:
        raw = await session.read_file(entry.path)
    except TransportFailure as exc:
        if exc.error.subcode == "source-missing":
            return ObservedSourceFile(
                boundary=FileBoundary(path=entry.path, exists=False, size_bytes=0, is_archive=is_archive),
                content=b"",
            )
        raise

    content_sha = hashlib.sha256(raw).hexdigest()
    mtime_epoch = stat_mtime if stat_mtime is not None else (entry.mtime.timestamp() if entry.mtime else None)
    return ObservedSourceFile(
        boundary=FileBoundary(
            path=entry.path,
            exists=True,
            size_bytes=len(raw),
            inode=inode,
            dev=dev,
            mtime_epoch=mtime_epoch,
            content_sha256=content_sha,
            is_archive=is_archive,
        ),
        content=raw,
    )


async def _read_manifest_source_files(
    reader: HostReader,
    manifest: ToolkitManifest,
    pre_boundaries: Mapping[str, SourceFileBoundaries],
    *,
    timeout_s: float,
) -> dict[str, tuple[ObservedSourceFile, ...]]:
    """Read active + rotated JSONL files for every active source in a single pipelined SFTP session."""
    base_dir = manifest.log_dir.rstrip("/") or "/"
    async with reader.open_session(timeout_s=timeout_s) as session:
        try:
            dir_entries = await session.list_dir(base_dir)
        except TransportFailure as exc:
            if exc.error.subcode == "source-missing":
                return {src: () for src in manifest.active_sources}
            raise

        entries_by_name = {entry.name: entry for entry in dir_entries if entry.kind in ("file", "symlink")}
        tasks: list[tuple[str, Awaitable[ObservedSourceFile]]] = []
        for src in manifest.active_sources:
            pre_src = pre_boundaries.get(src)
            need_stat = pre_src is not None and bool(pre_src.all_existing())
            active_name = f"{src}.jsonl"
            if active_name in entries_by_name:
                tasks.append(
                    (
                        src,
                        _read_single_observed_file(
                            session,
                            entries_by_name[active_name],
                            is_archive=False,
                            need_posix_stat=need_stat,
                        ),
                    )
                )
            for fname in sorted(n for n in entries_by_name if is_archive_filename_for_src(n, src)):
                tasks.append(
                    (
                        src,
                        _read_single_observed_file(
                            session,
                            entries_by_name[fname],
                            is_archive=True,
                            need_posix_stat=need_stat,
                        ),
                    )
                )

        inspected: list[ObservedSourceFile] = (
            list(await asyncio.gather(*(coro for _src, coro in tasks))) if tasks else []
        )
        grouped: dict[str, list[ObservedSourceFile]] = {src: [] for src in manifest.active_sources}
        for (src, _coro), obs in zip(tasks, inspected, strict=True):
            grouped[src].append(obs)
        return {src: tuple(items) for src, items in grouped.items()}


# ---------------------------------------------------------------------------
# SystemToolkitInstaller (H13: ToolkitInstaller + ReconcilableToolkitInstaller)
# ---------------------------------------------------------------------------


ManifestBuilder = Callable[["InstallIntent", ToolkitCatalogRegistry], ToolkitManifest]
ObservationProfileResolver = Callable[["InstallIntent"], HostObservationProfile]
ConnectionResolver = Callable[["TransportCredentials"], Connection]
ReaderFactory = Callable[[Connection, float], HostReader]


class SystemToolkitInstaller:
    """Production H13 toolkit installer implementing ``ToolkitInstaller`` & ``ReconcilableToolkitInstaller``."""

    def __init__(
        self,
        *,
        known_hosts: str | Path | Sequence[str] | None = None,
        port: int = 22,
        install_timeout_s: float = TOOLKIT_INSTALL_TIMEOUT_S,
        rollback_timeout_s: float = TOOLKIT_ROLLBACK_TIMEOUT_S,
        rights_check_timeout_s: float = 30.0,
        poll_interval_s: float = 1.0,
        retry_delay_s: float = 5.0,
        catalog: ToolkitCatalogRegistry | None = None,
        manifest_builder: ManifestBuilder | None = None,
        observation_profile_resolver: ObservationProfileResolver | None = None,
        install_policies: ProfileInstallPolicies | Mapping[str, InstallPolicy] | None = None,
        rights_rechecker: RightsRechecker | None = None,
        connection_resolver: ConnectionResolver | None = None,
        privileged_connection_resolver: ConnectionResolver | None = None,
        sftp_connection_resolver: ConnectionResolver | None = None,
        reader_factory: ReaderFactory | None = None,
        script_executor: PrivilegedScriptExecutor | None = None,
        installer_path: str | None = None,
        fast_startup: bool = True,
        apply_steady_config: bool = True,
        advance_interval_s: float = DEFAULT_ADVANCE_INTERVAL_S,
        fault_after_step: str | None = None,
        clock: Callable[[], datetime] | None = None,
        monotonic_fn: Callable[[], float] | None = None,
        sleep_fn: Callable[[float], Awaitable[None]] | None = None,
    ) -> None:
        if isinstance(port, bool) or not isinstance(port, int) or not (1 <= port <= 65535):
            raise ValueError("port должен быть целым числом от 1 до 65535.")
        if isinstance(install_timeout_s, bool) or install_timeout_s <= 0:
            raise ValueError("install_timeout_s должен быть положительным числом.")
        if isinstance(rollback_timeout_s, bool) or rollback_timeout_s <= 0:
            raise ValueError("rollback_timeout_s должен быть положительным числом.")
        if isinstance(rights_check_timeout_s, bool) or rights_check_timeout_s <= 0:
            raise ValueError("rights_check_timeout_s должен быть положительным числом.")
        if isinstance(poll_interval_s, bool) or poll_interval_s < 0:
            raise ValueError("poll_interval_s не может быть отрицательным.")
        if isinstance(retry_delay_s, bool) or retry_delay_s < 0:
            raise ValueError("retry_delay_s не может быть отрицательным.")

        self.known_hosts = known_hosts
        self.port = port
        self.install_timeout_s = float(install_timeout_s)
        self.rollback_timeout_s = float(rollback_timeout_s)
        self.rights_check_timeout_s = float(rights_check_timeout_s)
        self.poll_interval_s = float(poll_interval_s)
        self.retry_delay_s = float(retry_delay_s)
        self.catalog = catalog if catalog is not None else ToolkitCatalogRegistry()
        self._manifest_builder = manifest_builder
        self._observation_profile_resolver = observation_profile_resolver
        self._install_policies = install_policies
        self._rights_rechecker = rights_rechecker
        self._connection_resolver = connection_resolver
        self._privileged_connection_resolver = privileged_connection_resolver
        self._sftp_connection_resolver = sftp_connection_resolver
        self._reader_factory: ReaderFactory = reader_factory or (
            lambda conn, delay: HostReader(conn, retry_delay_s=delay)
        )
        self._executor: PrivilegedScriptExecutor = script_executor or AsyncSSHScriptExecutor(
            installer_path=installer_path,
            retry_delay_s=self.retry_delay_s,
        )
        self.fast_startup = bool(fast_startup)
        self.apply_steady_config = bool(apply_steady_config)
        self.advance_interval_s = float(advance_interval_s)
        self.fault_after_step = fault_after_step
        self._clock: Callable[[], datetime] = clock or (lambda: datetime.now(UTC))
        self._monotonic: Callable[[], float] = monotonic_fn or time.monotonic
        self._sleep: Callable[[float], Awaitable[None]] = sleep_fn or asyncio.sleep

        # Per-(operation_id, server_id) serialization & confirmed receipt cache (H-P6-T02)
        self._op_locks: dict[tuple[str, str], asyncio.Lock] = {}
        self._confirmed_receipts: dict[tuple[str, str], InstallReceipt] = {}
        self._metadata_by_server: dict[str, ToolkitInstanceMetadata] = {}
        self._metadata_by_op: dict[tuple[str, str], ToolkitInstanceMetadata] = {}
        self._install_start_counts: dict[tuple[str, str], int] = {}

    @property
    def total_install_starts(self) -> int:
        return sum(self._install_start_counts.values())

    def install_starts_for(self, operation_id: str, server_id: str) -> int:
        return self._install_start_counts.get((operation_id, server_id), 0)

    def get_instance_metadata(self, server_id: str) -> ToolkitInstanceMetadata | None:
        return self._metadata_by_server.get(server_id)

    def get_operation_metadata(
        self,
        operation_id: str,
        server_id: str,
    ) -> ToolkitInstanceMetadata | None:
        return self._metadata_by_op.get((operation_id, server_id))

    def clear_runtime_state(self) -> None:
        """Clear all in-memory operation locks, confirmed receipts, instance metadata, and start counters.

        Provides a supported public reset hook for backend/test lifecycle cleanup without
        touching private attributes, altering installer configuration, or performing SSH I/O.
        """
        self._op_locks.clear()
        self._confirmed_receipts.clear()
        self._metadata_by_server.clear()
        self._metadata_by_op.clear()
        self._install_start_counts.clear()

    def _lock_for(self, operation_id: str, server_id: str) -> asyncio.Lock:
        key = (operation_id, server_id)
        lock = self._op_locks.get(key)
        if lock is None:
            lock = asyncio.Lock()
            self._op_locks[key] = lock
        return lock

    def build_manifest_for_intent(self, intent: InstallIntent) -> ToolkitManifest:
        """Build the canonical ``ToolkitManifest`` for ``intent``."""
        return self._build_manifest_for_intent(intent)

    def _build_manifest_for_intent(self, intent: InstallIntent) -> ToolkitManifest:
        if intent.install_spec is not None and "baseline_toolkit_manifest" in intent.install_spec:
            from stackhand.app.install import InstallManifestSpec

            spec = InstallManifestSpec.from_install_spec_dict(intent.install_spec)
            manifest = spec.baseline_toolkit_manifest
            if manifest is None or manifest.manifest_version != intent.manifest_version:
                raise ValueError("Missing or mismatched Baseline toolkit manifest.")
            required = manifest_to_install_spec(manifest)
            if (required.supported_tags, required.required_sources) != (spec.supported_tags, spec.required_sources):
                raise ValueError("Baseline toolkit manifest differs from the confirmed source requirements.")
            return manifest
        if self._manifest_builder is not None:
            return self._manifest_builder(intent, self.catalog)
        if self._observation_profile_resolver is not None:
            profile = self._observation_profile_resolver(intent)
        else:
            profile = HostObservationProfile(tags=tuple(intent.tags))
        return self.catalog.build_manifest(profile, version=intent.manifest_version)

    @contextmanager
    def _resolve_connections(
        self,
        credentials: TransportCredentials,
    ) -> Iterator[tuple[Connection, Connection]]:
        raw_key = credentials.get_ssh_key()
        with _materialize_known_hosts(self.known_hosts) as kh_path:
            def _default_conn() -> Connection:
                if self._connection_resolver is not None:
                    return self._connection_resolver(credentials)
                if kh_path is None:
                    raise TransportFailure(
                        "unreachable",
                        "Проверка ключа хоста не настроена: отсутствует known_hosts.",
                        "Укажите файл доверенных ключей known_hosts.",
                    )
                return Connection(
                    host=credentials.ip,
                    user=credentials.user,
                    private_key=raw_key,
                    known_hosts=kh_path,
                    port=self.port,
                )

            priv_conn = (
                self._privileged_connection_resolver(credentials)
                if self._privileged_connection_resolver is not None
                else _default_conn()
            )
            sftp_conn = (
                self._sftp_connection_resolver(credentials)
                if self._sftp_connection_resolver is not None
                else _default_conn()
            )
            yield priv_conn, sftp_conn

    async def _recheck_rights_before_mutation(
        self,
        *,
        intent: InstallIntent,
        credentials: TransportCredentials,
        manifest: ToolkitManifest,
        priv_conn: Connection,
    ) -> InstallReceipt | None:
        raw_key = credentials.get_ssh_key()
        if self._rights_rechecker is not None:
            try:
                res = await self._rights_rechecker.recheck(credentials, manifest.tags)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 — failed pre-mutation check leaves host untouched
                detail = _scrub_secret(str(exc) or type(exc).__name__, raw_key)
                return _make_install_receipt(
                    operation_id=intent.operation_id,
                    server_id=intent.server_id,
                    outcome="failed_clean",
                    failure_step="recheck_rights",
                    warning=f"Не удалось перепроверить права установки до изменения хоста: {detail}",
                )
            if not res.ok:
                detail = _scrub_secret(res.detail, raw_key)
                return _make_install_receipt(
                    operation_id=intent.operation_id,
                    server_id=intent.server_id,
                    outcome="failed_clean",
                    failure_step="recheck_rights",
                    warning=detail or "Права установки были отозваны до первого изменения хоста.",
                )
            return None

        if self._install_policies is not None:
            reader = self._reader_factory(priv_conn, self.retry_delay_s)
            try:
                await reader.recheck_install_rights(
                    manifest.tags,
                    self._install_policies,
                    timeout_s=self.rights_check_timeout_s,
                )
            except asyncio.CancelledError:
                raise
            except TransportFailure as exc:
                msg = _scrub_secret(exc.error.comment, raw_key)
                return _make_install_receipt(
                    operation_id=intent.operation_id,
                    server_id=intent.server_id,
                    outcome="failed_clean",
                    failure_step="recheck_rights",
                    warning=msg or "Не подтверждены беспарольные права установки перед изменением хоста.",
                )
            except (ValueError, TypeError) as exc:
                msg = _scrub_secret(str(exc), raw_key)
                return _make_install_receipt(
                    operation_id=intent.operation_id,
                    server_id=intent.server_id,
                    outcome="failed_clean",
                    failure_step="recheck_rights",
                    warning=msg,
                )
        return None

    async def _run_executor(
        self,
        connection: Connection,
        request: Mapping[str, Any],
        *,
        timeout_s: float,
    ) -> dict[str, Any]:
        coro = self._executor.run(connection, request, timeout_s=timeout_s)
        if inspect.isawaitable(coro):
            return await asyncio.wait_for(coro, timeout=timeout_s)
        return coro

    def _record_metadata(
        self,
        *,
        intent: InstallIntent,
        manifest: ToolkitManifest,
        telegraf_version: str,
        boundaries: Mapping[str, SourceFileBoundaries],
        installed_at: datetime,
    ) -> ToolkitInstanceMetadata:
        meta = ToolkitInstanceMetadata(
            operation_id=intent.operation_id,
            server_id=intent.server_id,
            manifest_version=manifest.manifest_version,
            toolkit_version=manifest.toolkit_version,
            telegraf_version=telegraf_version,
            tags=tuple(manifest.tags),
            log_dir=manifest.log_dir,
            pre_install_boundaries=boundaries,
            installed_at=installed_at,
            manifest=manifest,
        )
        self._metadata_by_server[intent.server_id] = meta
        self._metadata_by_op[(intent.operation_id, intent.server_id)] = meta
        return meta

    async def install(
        self,
        *,
        intent: InstallIntent,
        credentials: TransportCredentials,
    ) -> InstallReceipt:
        """Install toolkit at most once for ``(operation_id, server_id)`` with strict readiness checks."""
        _reject_replay_sentinel(credentials)
        op_key = (intent.operation_id, intent.server_id)
        lock = self._lock_for(intent.operation_id, intent.server_id)
        async with lock:
            cached = self._confirmed_receipts.get(op_key)
            if cached is not None:
                return cached

            raw_key = credentials.get_ssh_key()
            try:
                manifest = self._build_manifest_for_intent(intent)
                catalog_ver = self.catalog.get(manifest.manifest_version)
            except (KeyError, ValueError, TypeError) as exc:
                receipt = _make_install_receipt(
                    operation_id=intent.operation_id,
                    server_id=intent.server_id,
                    outcome="failed_clean",
                    failure_step="prepare_manifest",
                    warning=_scrub_secret(str(exc), raw_key),
                )
                self._confirmed_receipts[op_key] = receipt
                return receipt

            if manifest.has_readiness_blockers:
                reasons = "; ".join(
                    e.blocked_reason or e.src for e in manifest.blocked_entries
                )
                receipt = _make_install_receipt(
                    operation_id=intent.operation_id,
                    server_id=intent.server_id,
                    outcome="failed_clean",
                    failure_step="validate_manifest",
                    warning=f"Установка отклонена до изменения хоста: {reasons}",
                )
                self._confirmed_receipts[op_key] = receipt
                return receipt

            try:
                with self._resolve_connections(credentials) as (priv_conn, sftp_conn):
                    # 1. Pre-mutation rights recheck (H-P6-T01: 0 host writes if revoked!)
                    denied_receipt = await self._recheck_rights_before_mutation(
                        intent=intent,
                        credentials=credentials,
                        manifest=manifest,
                        priv_conn=priv_conn,
                    )
                    if denied_receipt is not None:
                        self._confirmed_receipts[op_key] = denied_receipt
                        return denied_receipt

                    # 2. Count actual host installation start (strictly <= 1 per operation)
                    self._install_start_counts[op_key] = self._install_start_counts.get(op_key, 0) + 1
                    deadline = self._monotonic() + self.install_timeout_s

                    # 3. Render collectors & Telegraf config
                    collectors = render_collectors_for_manifest(
                        manifest,
                        advance_interval_s=self.advance_interval_s,
                    )
                    startup_toml = render_telegraf_config(
                        manifest,
                        fast_startup=self.fast_startup,
                        include_agent_section=False,
                    )
                    if catalog_ver.config_marker:
                        startup_toml = f"# {catalog_ver.config_marker}\n{startup_toml}"
                    startup_main_conf = _render_telegraf_main_conf(
                        agent_interval="5s" if self.fast_startup else "5m",
                        flush_interval="2s" if self.fast_startup else "10s",
                        catalog_marker=catalog_ver.config_marker,
                    )

                    steady_toml: str | None = None
                    steady_main_conf: str | None = None
                    if self.fast_startup and self.apply_steady_config:
                        steady_toml = render_telegraf_config(
                            manifest,
                            fast_startup=False,
                            include_agent_section=False,
                        )
                        if catalog_ver.config_marker:
                            steady_toml = f"# {catalog_ver.config_marker}\n{steady_toml}"
                        steady_main_conf = _render_telegraf_main_conf(
                            agent_interval="5m",
                            flush_interval="10s",
                            catalog_marker=catalog_ver.config_marker,
                        )

                    install_req: dict[str, Any] = {
                        "command": "install",
                        "operation_id": intent.operation_id,
                        "server_id": intent.server_id,
                        "manifest": manifest.to_dict(),
                        "telegraf_toml": startup_toml,
                        "telegraf_main_conf": startup_main_conf,
                        "telegraf_main_conf_path": catalog_ver.telegraf_main_conf_path,
                        "collectors": collectors,
                    }
                    if self.fault_after_step is not None:
                        install_req["fault_after_step"] = self.fault_after_step

                    # 4. Execute host-side install
                    last_step = "apply_host_toolkit"
                    rem = deadline - self._monotonic()
                    if rem <= 0:
                        return _make_install_receipt(
                            operation_id=intent.operation_id,
                            server_id=intent.server_id,
                            outcome="unknown",
                            failure_step=last_step,
                            warning=f"Истёк таймаут установки ({self.install_timeout_s:g} с).",
                        )

                    try:
                        host_resp = await self._run_executor(priv_conn, install_req, timeout_s=rem)
                    except asyncio.CancelledError:
                        raise
                    except (TransportFailure, TimeoutError) as exc:
                        detail = (
                            exc.error.comment
                            if isinstance(exc, TransportFailure)
                            else f"Истёк таймаут установки на шаге {last_step}."
                        )
                        return _make_install_receipt(
                            operation_id=intent.operation_id,
                            server_id=intent.server_id,
                            outcome="unknown",
                            failure_step=last_step,
                            warning=_scrub_secret(detail, raw_key),
                        )

                    host_outcome = str(host_resp.get("outcome") or "")
                    applied_steps = tuple(
                        str(s) for s in (host_resp.get("applied") or ()) if isinstance(s, str) and s.strip()
                    )
                    host_residual = tuple(
                        _scrub_secret(str(r), raw_key)
                        for r in (host_resp.get("residual") or ())
                        if isinstance(r, str) and r.strip()
                    )
                    host_error = _scrub_secret(str(host_resp.get("error") or ""), raw_key)

                    if host_outcome == "conflict":
                        receipt = _make_install_receipt(
                            operation_id=intent.operation_id,
                            server_id=intent.server_id,
                            outcome="failed_clean",
                            applied=(),
                            residual=(),
                            failure_step=str(host_resp.get("failure_step") or "acquire_instance_lock"),
                            warning=(
                                host_error
                                or "На хосте уже выполняется другая операция тулкита; изменения не начаты."
                            ),
                        )
                        self._confirmed_receipts[op_key] = receipt
                        return receipt

                    if host_outcome == "failed_clean":
                        receipt = _make_install_receipt(
                            operation_id=intent.operation_id,
                            server_id=intent.server_id,
                            outcome="failed_clean",
                            applied=applied_steps,
                            residual=(),
                            failure_step=str(host_resp.get("failure_step") or "install"),
                            warning=None,
                        )
                        self._confirmed_receipts[op_key] = receipt
                        return receipt

                    if host_outcome == "failed_residual":
                        eff_residual = host_residual or ("/var/lib/stackhand/instance.json",)
                        remnants = ", ".join(eff_residual)
                        receipt = _make_install_receipt(
                            operation_id=intent.operation_id,
                            server_id=intent.server_id,
                            outcome="failed_residual",
                            applied=applied_steps,
                            residual=eff_residual,
                            failure_step=str(host_resp.get("failure_step") or "install"),
                            warning=(
                                "Установка компонентов мониторинга не завершена, сервер не добавлен. "
                                f"Предупреждение: на хосте остались компоненты ({remnants})."
                            ),
                        )
                        self._confirmed_receipts[op_key] = receipt
                        return receipt

                    if host_outcome not in ("started", "already_ready"):
                        return _make_install_receipt(
                            operation_id=intent.operation_id,
                            server_id=intent.server_id,
                            outcome="unknown",
                            applied=applied_steps,
                            residual=host_residual,
                            failure_step=str(host_resp.get("failure_step") or last_step),
                            warning=host_error or f"Неподтверждённый ответ установщика: {host_outcome!r}.",
                        )

                    pre_boundaries = parse_source_file_boundaries(host_resp.get("pre_install_boundaries"))
                    installed_at = _parse_iso_utc(host_resp.get("boundary_captured_at"), self._clock())
                    telegraf_version = str(host_resp.get("telegraf_version") or manifest.telegraf_version)

                    # 5. Poll SFTP for first valid new-instance records beyond pre_boundaries (H-P6-T03)
                    last_step = "verify_readiness"
                    sftp_reader = self._reader_factory(sftp_conn, min(self.retry_delay_s, 1.0))
                    final_readiness = None
                    while True:
                        rem = deadline - self._monotonic()
                        if rem <= 0:
                            break
                        try:
                            observed = await _read_manifest_source_files(
                                sftp_reader,
                                manifest,
                                pre_boundaries,
                                timeout_s=min(rem, 30.0),
                            )
                        except asyncio.CancelledError:
                            raise
                        except (TransportFailure, TimeoutError) as exc:
                            detail = (
                                exc.error.comment
                                if isinstance(exc, TransportFailure)
                                else "Истёк таймаут чтения свидетельств готовности по SFTP."
                            )
                            return _make_install_receipt(
                                operation_id=intent.operation_id,
                                server_id=intent.server_id,
                                outcome="unknown",
                                applied=applied_steps,
                                residual=(),
                                failure_step=last_step,
                                warning=_scrub_secret(detail, raw_key),
                            )

                        check = verify_manifest_readiness(
                            manifest,
                            pre_boundaries,
                            observed,
                            now_mono_s=self._monotonic(),
                        )
                        if check.ready:
                            final_readiness = check
                            break

                        rem_after = deadline - self._monotonic()
                        if rem_after <= 0:
                            break
                        await self._sleep(min(self.poll_interval_s, rem_after))

                    if final_readiness is None:
                        # Timeout without confirmation -> `unknown` with failure_step (H-P6-T05)
                        # NEVER auto-reinstall and NEVER auto-clean!
                        return _make_install_receipt(
                            operation_id=intent.operation_id,
                            server_id=intent.server_id,
                            outcome="unknown",
                            applied=applied_steps,
                            residual=(),
                            failure_step="verify_readiness",
                            warning=(
                                f"Истёк таймаут установки ({self.install_timeout_s:g} с) до подтверждения "
                                "всех обязательных источников; требуется сверка."
                            ),
                        )

                    # 6. Finalize instance state = "ready" (and apply steady-state config if enabled)
                    if host_outcome != "already_ready":
                        last_step = "finalize_ready"
                        rem_fin = max(5.0, deadline - self._monotonic())
                        fin_req: dict[str, Any] = {
                            "command": "finalize_ready",
                            "operation_id": intent.operation_id,
                            "server_id": intent.server_id,
                        }
                        if steady_toml is not None:
                            fin_req["steady_telegraf_toml"] = steady_toml
                        if steady_main_conf is not None:
                            fin_req["steady_telegraf_main_conf"] = steady_main_conf

                        try:
                            fin_resp = await self._run_executor(priv_conn, fin_req, timeout_s=rem_fin)
                        except asyncio.CancelledError:
                            raise
                        except (TransportFailure, TimeoutError) as exc:
                            detail = (
                                exc.error.comment
                                if isinstance(exc, TransportFailure)
                                else "Связь потеряна при финализации установки."
                            )
                            return _make_install_receipt(
                                operation_id=intent.operation_id,
                                server_id=intent.server_id,
                                outcome="unknown",
                                applied=applied_steps,
                                residual=(),
                                failure_step=last_step,
                                warning=_scrub_secret(detail, raw_key),
                            )

                        if not fin_resp.get("ok"):
                            # Confirmed failure during steady-state switch -> attempt rollback
                            fin_err = _scrub_secret(str(fin_resp.get("error") or ""), raw_key)
                            if fin_resp.get("outcome") == "ownership_mismatch":
                                return _make_install_receipt(
                                    operation_id=intent.operation_id,
                                    server_id=intent.server_id,
                                    outcome="unknown",
                                    applied=applied_steps,
                                    residual=(),
                                    failure_step=last_step,
                                    warning=fin_err or "Несовпадение владельца экземпляра при финализации.",
                                )
                            rb_req = {
                                "command": "rollback",
                                "operation_id": intent.operation_id,
                                "server_id": intent.server_id,
                                "manifest_version": manifest.manifest_version,
                            }
                            try:
                                rb_resp = await self._run_executor(
                                    priv_conn,
                                    rb_req,
                                    timeout_s=self.rollback_timeout_s,
                                )
                            except asyncio.CancelledError:
                                raise
                            except (TransportFailure, TimeoutError):
                                # SSH drop during rollback -> `unknown` with failure_step="rollback" (H-P6-T05)
                                return _make_install_receipt(
                                    operation_id=intent.operation_id,
                                    server_id=intent.server_id,
                                    outcome="unknown",
                                    applied=applied_steps,
                                    residual=(),
                                    failure_step="rollback",
                                    warning="Потеряна связь с хостом во время отката после сбоя финализации.",
                                )
                            rb_residual = tuple(
                                _scrub_secret(str(r), raw_key)
                                for r in (rb_resp.get("residual") or ())
                                if isinstance(r, str) and r.strip()
                            )
                            if rb_resp.get("outcome") == "cleaned" and not rb_residual:
                                receipt = _make_install_receipt(
                                    operation_id=intent.operation_id,
                                    server_id=intent.server_id,
                                    outcome="failed_clean",
                                    applied=applied_steps,
                                    residual=(),
                                    failure_step=last_step,
                                    warning=None,
                                )
                            else:
                                eff_rb_res = rb_residual or ("/var/lib/stackhand/instance.json",)
                                remnants = ", ".join(eff_rb_res)
                                receipt = _make_install_receipt(
                                    operation_id=intent.operation_id,
                                    server_id=intent.server_id,
                                    outcome="failed_residual",
                                    applied=applied_steps,
                                    residual=eff_rb_res,
                                    failure_step=last_step,
                                    warning=(
                                        "Установка компонентов мониторинга не завершена, сервер не добавлен. "
                                        f"Предупреждение: на хосте остались компоненты ({remnants})."
                                    ),
                                )
                            self._confirmed_receipts[op_key] = receipt
                            return receipt

                        fin_applied = tuple(
                            str(s) for s in (fin_resp.get("applied") or ()) if isinstance(s, str) and s.strip()
                        )
                        if fin_applied:
                            applied_steps = fin_applied

                    self._record_metadata(
                        intent=intent,
                        manifest=manifest,
                        telegraf_version=telegraf_version,
                        boundaries=pre_boundaries,
                        installed_at=installed_at,
                    )
                    receipt = _make_install_receipt(
                        operation_id=intent.operation_id,
                        server_id=intent.server_id,
                        outcome="ready",
                        records=final_readiness.receipt_records,
                        applied=applied_steps,
                        residual=(),
                        failure_step=None,
                    )
                    self._confirmed_receipts[op_key] = receipt
                    return receipt
            except TransportFailure as exc:
                return _make_install_receipt(
                    operation_id=intent.operation_id,
                    server_id=intent.server_id,
                    outcome="failed_clean",
                    failure_step="connect",
                    warning=_scrub_secret(exc.error.comment, raw_key),
                )

    async def reconcile_install(
        self,
        *,
        intent: InstallIntent,
        credentials: TransportCredentials,
    ) -> InstallReceipt:
        """Read-only reconciliation for ``(operation_id, server_id)`` (NEVER runs ``install``)."""
        _reject_replay_sentinel(credentials)
        op_key = (intent.operation_id, intent.server_id)
        cached = self._confirmed_receipts.get(op_key)
        if cached is not None and cached.outcome in ("ready", "failed_clean", "failed_residual"):
            return cached

        raw_key = credentials.get_ssh_key()
        try:
            with self._resolve_connections(credentials) as (priv_conn, sftp_conn):
                try:
                    insp = await self._run_executor(
                        priv_conn,
                        {
                            "command": "inspect_instance",
                            "operation_id": intent.operation_id,
                            "server_id": intent.server_id,
                        },
                        timeout_s=self.rollback_timeout_s,
                    )
                except asyncio.CancelledError:
                    raise
                except (TransportFailure, TimeoutError) as exc:
                    detail = (
                        exc.error.comment
                        if isinstance(exc, TransportFailure)
                        else "Таймаут сверки состояния хоста."
                    )
                    return _make_install_receipt(
                        operation_id=intent.operation_id,
                        server_id=intent.server_id,
                        outcome="unknown",
                        failure_step="reconcile_install",
                        warning=_scrub_secret(detail, raw_key),
                    )

                if not insp.get("ok") or not insp.get("exists") or not insp.get("valid"):
                    return _make_install_receipt(
                        operation_id=intent.operation_id,
                        server_id=intent.server_id,
                        outcome="unknown",
                        failure_step="reconcile_install",
                        warning=_scrub_secret(
                            str(insp.get("error") or "Следы операции не найдены на хосте; исход неизвестен."),
                            raw_key,
                        ),
                    )

                inst = insp.get("instance")
                if not isinstance(inst, Mapping):
                    return _make_install_receipt(
                        operation_id=intent.operation_id,
                        server_id=intent.server_id,
                        outcome="unknown",
                        failure_step="reconcile_install",
                        warning="Данные экземпляра на хосте отсутствуют.",
                    )

                # Strict (operation_id, server_id) ownership match — foreign traces rejected!
                if (
                    inst.get("operation_id") != intent.operation_id
                    or inst.get("server_id") != intent.server_id
                ):
                    return _make_install_receipt(
                        operation_id=intent.operation_id,
                        server_id=intent.server_id,
                        outcome="unknown",
                        failure_step="reconcile_install",
                        warning=(
                            "Следы на хосте принадлежат другой операции или другому server_id; "
                            "исход данной операции не подтверждён."
                        ),
                    )

                inst_state = str(inst.get("state") or "")
                applied = tuple(
                    str(s) for s in (inst.get("applied_steps") or ()) if isinstance(s, str) and s.strip()
                )
                residual = tuple(
                    _scrub_secret(str(r), raw_key)
                    for r in (insp.get("residual") or inst.get("residual") or ())
                    if isinstance(r, str) and r.strip()
                )
                failure_step = str(inst.get("failure_step") or "") or None

                if inst_state == "failed_clean" and not residual:
                    receipt = _make_install_receipt(
                        operation_id=intent.operation_id,
                        server_id=intent.server_id,
                        outcome="failed_clean",
                        applied=applied,
                        residual=(),
                        failure_step=failure_step or "install",
                    )
                    self._confirmed_receipts[op_key] = receipt
                    return receipt

                if inst_state == "failed_residual" and residual:
                    receipt = _make_install_receipt(
                        operation_id=intent.operation_id,
                        server_id=intent.server_id,
                        outcome="failed_residual",
                        applied=applied,
                        residual=residual,
                        failure_step=failure_step or "install",
                    )
                    self._confirmed_receipts[op_key] = receipt
                    return receipt

                service_active = bool(insp.get("service_active", False))
                if inst_state in ("ready", "started") and service_active and not residual:
                    raw_manifest = insp.get("manifest")
                    manifest: ToolkitManifest | None = None
                    if isinstance(raw_manifest, Mapping):
                        with suppress(KeyError, ValueError, TypeError):
                            manifest = ToolkitManifest.from_dict(raw_manifest)
                    if manifest is None:
                        manifest = self._build_manifest_for_intent(intent)

                    pre_boundaries = parse_source_file_boundaries(inst.get("pre_install_boundaries"))
                    sftp_reader = self._reader_factory(sftp_conn, min(self.retry_delay_s, 1.0))
                    try:
                        observed = await _read_manifest_source_files(
                            sftp_reader,
                            manifest,
                            pre_boundaries,
                            timeout_s=min(30.0, self.rollback_timeout_s),
                        )
                    except asyncio.CancelledError:
                        raise
                    except (TransportFailure, TimeoutError) as exc:
                        detail = (
                            exc.error.comment
                            if isinstance(exc, TransportFailure)
                            else "Таймаут чтения журналов при сверке."
                        )
                        return _make_install_receipt(
                            operation_id=intent.operation_id,
                            server_id=intent.server_id,
                            outcome="unknown",
                            applied=applied,
                            residual=(),
                            failure_step="reconcile_install",
                            warning=_scrub_secret(detail, raw_key),
                        )

                    readiness = verify_manifest_readiness(
                        manifest,
                        pre_boundaries,
                        observed,
                        now_mono_s=self._monotonic(),
                    )
                    if readiness.ready:
                        installed_at = _parse_iso_utc(inst.get("boundary_captured_at"), self._clock())
                        telegraf_version = str(inst.get("telegraf_version") or manifest.telegraf_version)
                        self._record_metadata(
                            intent=intent,
                            manifest=manifest,
                            telegraf_version=telegraf_version,
                            boundaries=pre_boundaries,
                            installed_at=installed_at,
                        )
                        receipt = _make_install_receipt(
                            operation_id=intent.operation_id,
                            server_id=intent.server_id,
                            outcome="ready",
                            records=readiness.receipt_records,
                            applied=applied,
                            residual=(),
                            failure_step=None,
                        )
                        self._confirmed_receipts[op_key] = receipt
                        return receipt

                return _make_install_receipt(
                    operation_id=intent.operation_id,
                    server_id=intent.server_id,
                    outcome="unknown",
                    applied=applied,
                    residual=residual,
                    failure_step=failure_step or "reconcile_install",
                    warning="Состояние экземпляра на хосте не подтверждает готовность всех обязательных источников.",
                )
        except TransportFailure as exc:
            return _make_install_receipt(
                operation_id=intent.operation_id,
                server_id=intent.server_id,
                outcome="unknown",
                failure_step="reconcile_install",
                warning=_scrub_secret(exc.error.comment, raw_key),
            )

    async def compensate_install(
        self,
        *,
        intent: InstallIntent,
        credentials: TransportCredentials,
    ) -> CompensationReceipt:
        """Roll back ONLY the host changes owned by ``(intent.operation_id, intent.server_id)``."""
        _reject_replay_sentinel(credentials)
        raw_key = credentials.get_ssh_key()
        try:
            with self._resolve_connections(credentials) as (priv_conn, _sftp_conn):
                req = {
                    "command": "compensate",
                    "operation_id": intent.operation_id,
                    "server_id": intent.server_id,
                    "manifest_version": intent.manifest_version,
                }
                try:
                    resp = await self._run_executor(
                        priv_conn,
                        req,
                        timeout_s=self.rollback_timeout_s,
                    )
                except asyncio.CancelledError:
                    raise
                except (TransportFailure, TimeoutError) as exc:
                    detail = (
                        exc.error.comment
                        if isinstance(exc, TransportFailure)
                        else f"Таймаут компенсации ({self.rollback_timeout_s:g} с)."
                    )
                    return _make_compensation_receipt(
                        outcome="unknown",
                        residual=(),
                        detail=_scrub_secret(detail, raw_key),
                    )
        except TransportFailure as exc:
            return _make_compensation_receipt(
                outcome="unknown",
                residual=(),
                detail=_scrub_secret(exc.error.comment, raw_key),
            )

        raw_outcome = str(resp.get("outcome") or "")
        residual = tuple(
            _scrub_secret(str(r), raw_key)
            for r in (resp.get("residual") or ())
            if isinstance(r, str) and r.strip()
        )
        err_text = _scrub_secret(str(resp.get("error") or ""), raw_key)

        if raw_outcome == "cleaned" and not residual:
            existing_meta = self._metadata_by_server.get(intent.server_id)
            if existing_meta is not None and existing_meta.operation_id == intent.operation_id:
                self._metadata_by_server.pop(intent.server_id, None)
            self._metadata_by_op.pop((intent.operation_id, intent.server_id), None)
            return _make_compensation_receipt(outcome="cleaned", residual=(), detail="")

        if raw_outcome == "partial" or (raw_outcome == "cleaned" and residual):
            return _make_compensation_receipt(
                outcome="partial",
                residual=residual,
                detail=err_text or "После компенсации остались собственные ресурсы тулкита.",
            )

        if raw_outcome == "ownership_mismatch":
            return _make_compensation_receipt(
                outcome="unknown",
                residual=(),
                detail=f"ownership_mismatch: {err_text or 'хост принадлежит другому экземпляру'}",
            )

        return _make_compensation_receipt(
            outcome="unknown",
            residual=residual,
            detail=err_text or f"Неопределённый исход компенсации: {raw_outcome!r}.",
        )

    async def compensate(
        self,
        *,
        intent: InstallIntent,
        credentials: TransportCredentials,
    ) -> tuple[str, tuple[str, ...]]:
        """Base ``ToolkitInstaller.compensate`` delegating to ``compensate_install``."""
        receipt = await self.compensate_install(intent=intent, credentials=credentials)
        return receipt.outcome, receipt.residual


# ---------------------------------------------------------------------------
# SystemServerRemover (H14: ServerRemover compatible with ServerDeletionService)
# ---------------------------------------------------------------------------


_UNREACHABLE_WARNING = (
    "Хост был недоступен при удалении; запись удалена из списка, но логгеры остались на сервере. "
    "При повторном добавлении этого адреса конфиги будут перезаписаны, либо удалите их вручную."
)


class SystemServerRemover:
    """Production H14 host cleaner implementing ``stackhand.app.graph_adapter.ServerRemover``."""

    def __init__(
        self,
        *,
        known_hosts: str | Path | Sequence[str] | None = None,
        port: int = 22,
        uninstall_timeout_s: float = TOOLKIT_UNINSTALL_TIMEOUT_S,
        retry_delay_s: float = 5.0,
        connection_resolver: ConnectionResolver | None = None,
        privileged_connection_resolver: ConnectionResolver | None = None,
        script_executor: PrivilegedScriptExecutor | None = None,
        installer_path: str | None = None,
    ) -> None:
        if isinstance(port, bool) or not isinstance(port, int) or not (1 <= port <= 65535):
            raise ValueError("port должен быть целым числом от 1 до 65535.")
        if isinstance(uninstall_timeout_s, bool) or uninstall_timeout_s <= 0:
            raise ValueError("uninstall_timeout_s должен быть положительным числом.")
        if isinstance(retry_delay_s, bool) or retry_delay_s < 0:
            raise ValueError("retry_delay_s не может быть отрицательным.")

        self.known_hosts = known_hosts
        self.port = port
        self.uninstall_timeout_s = float(uninstall_timeout_s)
        self.retry_delay_s = float(retry_delay_s)
        self._connection_resolver = connection_resolver
        self._privileged_connection_resolver = privileged_connection_resolver
        self._executor: PrivilegedScriptExecutor = script_executor or AsyncSSHScriptExecutor(
            installer_path=installer_path,
            retry_delay_s=self.retry_delay_s,
        )
        self.last_outcomes: dict[str, str] = {}

    @contextmanager
    def _resolve_privileged_connection(
        self,
        credentials: TransportCredentials,
    ) -> Iterator[Connection]:
        raw_key = credentials.get_ssh_key()
        with _materialize_known_hosts(self.known_hosts) as kh_path:
            if self._privileged_connection_resolver is not None:
                yield self._privileged_connection_resolver(credentials)
                return
            if self._connection_resolver is not None:
                yield self._connection_resolver(credentials)
                return
            if kh_path is None:
                raise TransportFailure(
                    "unreachable",
                    "Проверка ключа хоста не настроена: отсутствует known_hosts.",
                    "Укажите файл доверенных ключей known_hosts.",
                )
            yield Connection(
                host=credentials.ip,
                user=credentials.user,
                private_key=raw_key,
                known_hosts=kh_path,
                port=self.port,
            )

    async def remove(
        self,
        *,
        server_id: str,
        operation_id: str,
        manifest_version: str,
        credentials: TransportCredentials,
        tags: tuple[str, ...] = ("host",),
    ) -> ServerRemovalResult:
        """Remove toolkit resources owned by ``server_id`` using ``manifest_version`` instructions."""
        _reject_replay_sentinel(credentials)
        raw_key = credentials.get_ssh_key()
        req = {
            "command": "uninstall",
            "server_id": server_id,
            "operation_id": operation_id,
            "manifest_version": manifest_version,
            "tags": list(tags),
        }

        try:
            with self._resolve_privileged_connection(credentials) as priv_conn:
                coro = self._executor.run(
                    priv_conn,
                    req,
                    timeout_s=self.uninstall_timeout_s,
                )
                resp = (
                    await asyncio.wait_for(coro, timeout=self.uninstall_timeout_s)
                    if inspect.isawaitable(coro)
                    else coro
                )
        except asyncio.CancelledError:
            raise
        except (TransportFailure, TimeoutError):
            self.last_outcomes[server_id] = "host_unreachable"
            return _make_server_removal_result(
                host_reachable=False,
                cleanup_outcome="host_unreachable",
                residual=(),
                warning=_UNREACHABLE_WARNING,
            )

        raw_outcome = str(resp.get("cleanup_outcome") or "")
        residual = tuple(
            _scrub_secret(str(r), raw_key)
            for r in (resp.get("residual") or ())
            if isinstance(r, str) and r.strip()
        )
        err_text = _scrub_secret(str(resp.get("error") or ""), raw_key)

        if raw_outcome == "cleaned" and not residual:
            self.last_outcomes[server_id] = "cleaned"
            return _make_server_removal_result(
                host_reachable=True,
                cleanup_outcome="cleaned",
                residual=(),
                warning=None,
            )

        if raw_outcome == "partial" or (raw_outcome == "cleaned" and residual):
            self.last_outcomes[server_id] = "partial"
            remnants = ", ".join(residual) if residual else "компоненты тулкита"
            return _make_server_removal_result(
                host_reachable=True,
                cleanup_outcome="partial",
                residual=residual,
                warning=(
                    f"Очистка компонентов мониторинга на хосте выполнена не полностью; "
                    f"остались компоненты: {remnants}."
                ),
            )

        if raw_outcome == "ownership_mismatch":
            self.last_outcomes[server_id] = "ownership_mismatch"
            return _make_server_removal_result(
                host_reachable=True,
                cleanup_outcome="failed",
                residual=(),
                warning=(
                    "Отказ очистки: на хосте установлен другой экземпляр тулкита "
                    "(ownership_mismatch); действующая установка не затронута."
                ),
            )

        self.last_outcomes[server_id] = "failed"
        return _make_server_removal_result(
            host_reachable=True,
            cleanup_outcome="failed",
            residual=residual,
            warning=err_text or "Не удалось подтвердить очистку компонентов мониторинга на хосте.",
        )


__all__ = [
    "MANIFEST_VERSIONS",
    "AsyncSSHScriptExecutor",
    "ConnectionResolver",
    "ManifestBuilder",
    "ObservationProfileResolver",
    "PrivilegedScriptExecutor",
    "ReaderFactory",
    "SystemServerRemover",
    "SystemToolkitInstaller",
    "ToolkitCatalogRegistry",
    "ToolkitCatalogVersion",
    "ToolkitInstanceMetadata",
    "manifest_to_install_spec",
    "parse_file_boundary",
    "parse_source_file_boundaries",
]
