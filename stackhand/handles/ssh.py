"""H04. Backend-only AsyncSSH/SFTP transport and access checks for a single selected host.

No arbitrary shell execution interface is exposed to agents. Every remote operation is either
an SFTP read/stat/readdir call or an allowlisted, read-only fixed argv invocation quoted via
``shlex.join``. Credentials remain strictly inside ``Connection`` and never leak into repr,
logs, or ``HandleError`` payloads.
"""

from __future__ import annotations

import asyncio
import re
import shlex
import stat as stat_mod
import time
from collections.abc import AsyncIterator, Iterable, Mapping
from contextlib import AbstractContextManager, asynccontextmanager, nullcontext, suppress
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from types import MappingProxyType

import asyncssh

from .catalog import LocalTagFamily, normalize_tags
from .results import HandleError, InfraSubcode, infra_error
from .telemetry import (
    SshAttemptObserver,
    SshConnectAttempt,
    collect_ssh_attempts,
    emit_ssh_attempt,
    reject_replay_sentinel,
)
from .validation import PathKind

_ALLOWED_BIN_PREFIXES: tuple[str, ...] = ("/usr/bin/", "/bin/", "/usr/sbin/", "/sbin/")

_READONLY_SYSTEMCTL_SUBCOMMANDS = frozenset({"list-units", "list-timers", "is-active", "show", "status"})
_READONLY_DOCKER_SUBCOMMANDS = frozenset({"ps", "inspect", "logs", "info"})
_READONLY_GETENT_DATABASES = frozenset({"passwd", "group"})
_FORBIDDEN_CURL_FLAGS = frozenset(
    {
        "-X",
        "--request",
        "-d",
        "--data",
        "--data-raw",
        "--data-binary",
        "--data-ascii",
        "--data-urlencode",
        "-F",
        "--form",
        "--form-string",
        "-T",
        "--upload-file",
        "-O",
        "--remote-name",
        "--remote-name-all",
        "-K",
        "--config",
        "-D",
        "--dump-header",
        "-c",
        "--cookie-jar",
    }
)

PASSWD_REQUIRED_RE = re.compile(
    r"(?<![A-Z])PASSWD\s*:|password\s+is\s+required|not\s+allowed\s+to\s+execute|sorry,\s+user",
    re.IGNORECASE,
)


class TransportFailure(Exception):
    """Expected infrastructure/transport failure mapped cleanly to ``HandleError(code='infra')``."""

    def __init__(self, subcode: InfraSubcode, comment: str, example: str) -> None:
        self.error: HandleError = infra_error(subcode=subcode, comment=comment, example=example)
        super().__init__(comment)


@dataclass(frozen=True)
class Connection:
    """Backend-only SSH connection parameters for one target host.

    ``private_key`` accepts ``bytes`` or UTF-8 ``str`` (normalized to ``bytes``),
    is excluded from ``repr``/``str``, and ``known_hosts`` cannot be disabled.
    """

    host: str
    user: str
    private_key: bytes | str = field(repr=False)
    known_hosts: str
    port: int = 22

    def __post_init__(self) -> None:
        reject_replay_sentinel(self)
        if not isinstance(self.host, str) or not self.host.strip():
            raise ValueError("Адрес хоста подключения не может быть пустым.")
        if not isinstance(self.user, str) or not self.user.strip():
            raise ValueError("Имя учётной записи подключения не может быть пустым.")
        if isinstance(self.private_key, str):
            encoded = self.private_key.encode("utf-8")
            object.__setattr__(self, "private_key", encoded)
        elif not isinstance(self.private_key, bytes):
            raise TypeError("Приватный ключ SSH должен быть строкой или байтами.")
        if not self.private_key:
            raise ValueError("Приватный ключ SSH не может быть пустым.")
        if not isinstance(self.known_hosts, str) or not self.known_hosts.strip():
            raise ValueError("Отключение проверки known_hosts запрещено: нужен путь к доверенному файлу.")
        if isinstance(self.port, bool) or not isinstance(self.port, int) or not (1 <= self.port <= 65535):
            raise ValueError("Порт SSH должен быть целым числом от 1 до 65535.")

    def __str__(self) -> str:
        return f"Connection(host={self.host!r}, user={self.user!r}, port={self.port})"


@dataclass(frozen=True)
class InstallPolicy:
    """Exact privileged argv steps from a release manifest checked via read-only ``sudo -k -n -l``."""

    steps: tuple[tuple[str, ...], ...]
    run_as: str = "root"

    def __post_init__(self) -> None:
        if not self.steps:
            raise ValueError("Для проверки прав нужен непустой манифест шагов установки.")
        if not isinstance(self.run_as, str) or not self.run_as.strip() or any(ch.isspace() for ch in self.run_as):
            raise ValueError("Поле run_as должно быть непустым именем учётки без пробелов.")
        if "\x00" in self.run_as:
            raise ValueError("Поле run_as не должно содержать нулевой символ.")
        for step in self.steps:
            if not isinstance(step, tuple) or not step:
                raise ValueError("Каждый шаг манифеста должен быть непустым кортежем аргументов.")
            if any(not isinstance(arg, str) or not arg or "\x00" in arg for arg in step):
                raise ValueError("Все аргументы шага манифеста должны быть непустыми строками без U+0000.")
            if not step[0].startswith("/"):
                raise ValueError("Первый аргумент шага манифеста должен быть абсолютным путём к исполняемому файлу.")


@dataclass(frozen=True)
class ProfileInstallPolicies:
    """Per-profile install policies for the supported minimum tag families (``host``, ``web``, ``docker``)."""

    host: InstallPolicy
    web: InstallPolicy | None = None
    docker: InstallPolicy | None = None

    def as_mapping(self) -> dict[LocalTagFamily, InstallPolicy]:
        result: dict[LocalTagFamily, InstallPolicy] = {"host": self.host}
        if self.web is not None:
            result["web"] = self.web
        if self.docker is not None:
            result["docker"] = self.docker
        return result

    def policies_for_tags(self, tags: Iterable[str]) -> tuple[InstallPolicy, ...]:
        """Resolve ordered ``InstallPolicy`` objects for supported tags, ignoring ``unsupported:*``."""
        families = normalize_tags(tags)
        mapping = self.as_mapping()
        ordered: list[InstallPolicy] = []
        for family in ("host", "web", "docker"):
            if family in families:
                policy = mapping.get(family)
                if policy is None:
                    raise ValueError(f"Отсутствует политика установки для применимого профиля {family!r}.")
                ordered.append(policy)
        return tuple(ordered)


@dataclass(frozen=True)
class PathStat:
    """SFTP stat metadata for a remote path."""

    exists: bool
    kind: PathKind | None
    size_bytes: int | None
    mtime: datetime | None
    mode: int | None
    uid: int | None = None
    gid: int | None = None


@dataclass(frozen=True)
class DirEntry:
    """Single directory entry returned by SFTP ``readdir``."""

    name: str
    path: str
    kind: PathKind
    size_bytes: int | None
    mtime: datetime | None
    mode: int | None


@dataclass(frozen=True)
class CommandResult:
    """Result of an allowlisted read-only fixed argv invocation."""

    argv: tuple[str, ...]
    exit_status: int
    stdout: str
    stderr: str


def _mode_to_path_kind(mode: int | None) -> PathKind:
    if mode is None:
        return "other"
    if stat_mod.S_ISDIR(mode):
        return "directory"
    if stat_mod.S_ISREG(mode):
        return "file"
    if stat_mod.S_ISLNK(mode):
        return "symlink"
    if stat_mod.S_ISFIFO(mode):
        return "fifo"
    if stat_mod.S_ISSOCK(mode):
        return "socket"
    if stat_mod.S_ISBLK(mode) or stat_mod.S_ISCHR(mode):
        return "device"
    return "other"


def _attrs_to_mtime(attrs: asyncssh.SFTPAttrs) -> datetime | None:
    if attrs.mtime is None:
        return None
    return datetime.fromtimestamp(float(attrs.mtime), tz=UTC)


def _validate_fixed_argv(argv: tuple[str, ...]) -> None:
    """Enforce strict read-only binary & subcommand allowlist (no shell, no host mutations)."""
    if not isinstance(argv, tuple) or not argv:
        raise ValueError("Фиксированная операция чтения должна задаваться непустым кортежем argv.")
    for part in argv:
        if not isinstance(part, str) or not part:
            raise ValueError("Каждый элемент argv должен быть непустой строкой.")
        if "\x00" in part:
            raise ValueError("Аргументы argv не должны содержать нулевой символ U+0000.")

    prog = argv[0]
    if not any(prog.startswith(prefix) for prefix in _ALLOWED_BIN_PREFIXES):
        raise ValueError(f"Запрещённый путь исполняемого файла для фиксированного чтения: {prog!r}.")

    binary = PurePosixPath(prog).name
    rest = argv[1:]

    if binary == "id":
        allowed_flags = {"-u", "-un", "-Gn", "-g", "-n", "-G"}
        non_flags = [arg for arg in rest if not arg.startswith("-")]
        bad_flags = [arg for arg in rest if arg.startswith("-") and arg not in allowed_flags]
        if bad_flags or len(non_flags) > 1:
            raise ValueError(f"Недопустимые аргументы для id: {rest!r}.")
        return

    if binary == "sudo":
        # Strictly list-mode non-interactive check with timestamp invalidation:
        # sudo -k -n -l -u <run_as> -- </abs/cmd ...>
        if len(rest) < 7 or rest[:4] != ("-k", "-n", "-l", "-u") or rest[5] != "--":
            raise ValueError("Разрешена только неинтерактивная проверка прав sudo -k -n -l -u <user> -- <step>.")
        if not rest[6].startswith("/"):
            raise ValueError("Проверяемый шаг sudo должен начинаться с абсолютного пути.")
        return

    if binary == "uname":
        if any(arg not in {"-r", "-a", "-s", "-m", "-n"} for arg in rest):
            raise ValueError(f"Недопустимые аргументы для uname: {rest!r}.")
        return

    if binary in {"lsblk", "lspci", "systemd-detect-virt", "ps", "ss", "df"}:
        return

    if binary == "nvidia-smi":
        if not rest or not all(arg == "-L" or arg.startswith(("--query-gpu=", "--format=")) for arg in rest):
            raise ValueError(f"Разрешены только режимы чтения nvidia-smi: {rest!r}.")
        return

    if binary == "rocm-smi":
        if not rest or not all(arg in {"-i", "--showproductname", "--showid"} for arg in rest):
            raise ValueError(f"Разрешены только режимы чтения rocm-smi: {rest!r}.")
        return

    if binary == "dpkg-query":
        if "-W" not in rest:
            raise ValueError("Для dpkg-query разрешён только режим чтения -W.")
        return

    if binary == "rpm":
        if not rest or rest[0] not in {"-qa", "-q"}:
            raise ValueError("Для rpm разрешён только режим чтения -q/-qa.")
        return

    if binary == "systemctl":
        subcmd = next((arg for arg in rest if not arg.startswith("-")), None)
        if subcmd not in _READONLY_SYSTEMCTL_SUBCOMMANDS:
            raise ValueError(f"Запрещённая подкоманда systemctl для чтения: {subcmd!r}.")
        return

    if binary == "nginx":
        if rest != ("-T",):
            raise ValueError("Для nginx разрешён только режим вывода активной конфигурации -T.")
        return

    if binary in {"apache2ctl", "apachectl", "httpd"}:
        if rest not in {("-S",), ("-t", "-D", "DUMP_VHOSTS")}:
            raise ValueError(f"Для {binary} разрешён только просмотр виртуальных хостов.")
        return

    if binary == "docker":
        if not rest or rest[0] not in _READONLY_DOCKER_SUBCOMMANDS:
            raise ValueError(f"Запрещённая подкоманда docker для чтения: {rest!r}.")
        return

    if binary == "curl":
        idx = 0
        while idx < len(rest):
            arg = rest[idx]
            if arg == "--":
                break
            flag_name = arg.split("=", 1)[0]
            if flag_name in _FORBIDDEN_CURL_FLAGS:
                raise ValueError(f"Запрещённый флаг curl для read-only пробы: {arg!r}.")
            if arg in {"-o", "--output"}:
                if idx + 1 >= len(rest) or rest[idx + 1] != "/dev/null":
                    raise ValueError("Для curl вывод допускается только в /dev/null.")
                idx += 2
                continue
            if arg.startswith("--output=") and arg != "--output=/dev/null":
                raise ValueError("Для curl вывод допускается только в /dev/null.")
            idx += 1
        return

    if binary == "sshd":
        if not rest or rest[0] != "-T":
            raise ValueError("Для sshd разрешён только режим вывода эффективной конфигурации -T.")
        return

    if binary == "passwd":
        if not rest or rest[0] != "-S":
            raise ValueError("Для passwd разрешён только просмотр статуса -S.")
        return

    if binary == "getent":
        if not rest or rest[0] not in _READONLY_GETENT_DATABASES:
            raise ValueError(f"Для getent разрешены только базы passwd и group: {rest!r}.")
        return

    raise ValueError(f"Исполняемый файл {binary!r} не входит в белый список фиксированных операций чтения.")


def normalize_policies_mapping(
    policies: ProfileInstallPolicies | Mapping[str, InstallPolicy],
) -> dict[LocalTagFamily, InstallPolicy]:
    if isinstance(policies, ProfileInstallPolicies):
        return policies.as_mapping()
    result: dict[LocalTagFamily, InstallPolicy] = {}
    for raw_tag, policy in policies.items():
        if not isinstance(policy, InstallPolicy):
            raise TypeError(f"Для профиля {raw_tag!r} ожидается InstallPolicy.")
        if raw_tag == "host":
            result["host"] = policy
        elif raw_tag in {"web", "web/nginx", "web/apache"}:
            result["web"] = policy
        elif raw_tag == "docker":
            result["docker"] = policy
    if "host" not in result:
        raise ValueError("Карта политик установки должна содержать обязательный профиль 'host'.")
    return result


class HostSession:
    """Single active SSH/SFTP session for one handle call or access check (0 mid-session retries)."""

    def __init__(self, conn: asyncssh.SSHClientConnection) -> None:
        self._conn = conn
        self._sftp: asyncssh.SFTPClient | None = None
        self._sftp_lock = asyncio.Lock()

    async def _ensure_sftp(self) -> asyncssh.SFTPClient:
        if self._sftp is None:
            async with self._sftp_lock:
                if self._sftp is None:
                    self._sftp = await self._conn.start_sftp_client()
        return self._sftp

    async def close(self) -> None:
        if self._sftp is not None:
            self._sftp.exit()
            with suppress(OSError, asyncssh.Error):
                await self._sftp.wait_closed()
            self._sftp = None

    async def read_file(
        self,
        path: str,
        *,
        max_bytes: int | None = None,
        known_size: int | None = None,
    ) -> bytes:
        if not isinstance(path, str) or not path or "\x00" in path:
            raise ValueError("Путь для чтения файла должен быть непустой строкой без U+0000.")
        if max_bytes is not None and max_bytes < 0:
            raise ValueError("Ограничение max_bytes не может быть отрицательным.")
        if known_size is not None and (isinstance(known_size, bool) or not isinstance(known_size, int) or known_size < 0):
            raise ValueError("Ограничение known_size должно быть неотрицательным целым числом.")
        try:
            sftp = await self._ensure_sftp()
            async with sftp.open(path, "rb", block_size=131072, max_requests=64) as remote_file:
                if max_bytes is not None:
                    if max_bytes == 0:
                        return b""
                    # Bounded read passes explicit positive size: works for BOTH regular files and
                    # st_size==0 procfs/sysfs virtual files without an extra fstat() round-trip.
                    data = await remote_file.read(max_bytes)
                    return data.encode("utf-8") if isinstance(data, str) else bytes(data)

                if known_size is not None and known_size > 0:
                    # Immutable rotated archive fast path: skip redundant fstat() RTT and issue
                    # pipelined read directly using the size already reported by sftp.readdir().
                    data = await remote_file.read(known_size)
                    return data.encode("utf-8") if isinstance(data, str) else bytes(data)

                # Unbounded read (active files & direct callers): use asyncssh's pipelined reader
                # when fstat() reports a positive size, then drain any newly appended tail bytes
                # until EOF so active files growing after fstat() are never truncated. Falls back
                # to the same chunked EOF loop when st_size == 0 (Linux procfs/sysfs virtual files).
                fstat_size = 0
                try:
                    attrs = await remote_file.stat()
                    if attrs.size is not None and attrs.size > 0:
                        fstat_size = int(attrs.size)
                except asyncssh.SFTPError:
                    fstat_size = 0

                chunks: list[bytes] = []
                if fstat_size > 0:
                    data = await remote_file.read(fstat_size)
                    first_chunk = data.encode("utf-8") if isinstance(data, str) else bytes(data)
                    if first_chunk:
                        chunks.append(first_chunk)

                chunk_size = 65536
                while True:
                    chunk = await remote_file.read(chunk_size)
                    if not chunk:
                        break
                    chunk_bytes = chunk.encode("utf-8") if isinstance(chunk, str) else bytes(chunk)
                    chunks.append(chunk_bytes)
                return b"".join(chunks)
        except asyncssh.SFTPPermissionDenied:
            raise TransportFailure(
                "permission-denied",
                f"Сервер отклонил чтение файла {path}.",
                "Подключение установлено, но у учётки нет прав на чтение указанного файла.",
            ) from None
        except (asyncssh.SFTPNoSuchFile, asyncssh.SFTPNoSuchPath):
            raise TransportFailure(
                "source-missing",
                f"Файл источника {path} отсутствует на сервере.",
                "Указанный файл не найден на выбранном хосте.",
            ) from None
        except (asyncssh.SFTPConnectionLost, asyncssh.SFTPNoConnection, asyncssh.DisconnectError, ConnectionError):
            raise TransportFailure(
                "unreachable",
                "SSH-соединение потеряно во время чтения файла.",
                "Не удалось завершить чтение с выбранного сервера.",
            ) from None
        except (asyncssh.SFTPError, asyncssh.ChannelOpenError):
            raise TransportFailure(
                "command-failed",
                f"Сервер не выполнил операцию чтения файла {path}.",
                "Операция SFTP завершилась ошибкой на выбранном хосте.",
            ) from None

    async def stat_path(self, path: str, *, follow_symlinks: bool = True) -> PathStat:
        if not isinstance(path, str) or not path or "\x00" in path:
            raise ValueError("Путь для проверки метаданных должен быть непустой строкой без U+0000.")
        try:
            sftp = await self._ensure_sftp()
            attrs = await (sftp.stat(path) if follow_symlinks else sftp.lstat(path))
            return PathStat(
                exists=True,
                kind=_mode_to_path_kind(attrs.permissions),
                size_bytes=int(attrs.size) if attrs.size is not None else None,
                mtime=_attrs_to_mtime(attrs),
                mode=int(attrs.permissions) if attrs.permissions is not None else None,
                uid=int(attrs.uid) if attrs.uid is not None else None,
                gid=int(attrs.gid) if attrs.gid is not None else None,
            )
        except (asyncssh.SFTPNoSuchFile, asyncssh.SFTPNoSuchPath):
            return PathStat(exists=False, kind=None, size_bytes=None, mtime=None, mode=None)
        except asyncssh.SFTPPermissionDenied:
            raise TransportFailure(
                "permission-denied",
                f"Сервер отклонил доступ к метаданным пути {path}.",
                "У учётки подключения нет прав проверить указанный путь или его родительский каталог.",
            ) from None
        except (asyncssh.SFTPConnectionLost, asyncssh.SFTPNoConnection, asyncssh.DisconnectError, ConnectionError):
            raise TransportFailure(
                "unreachable",
                "SSH-соединение потеряно при проверке пути.",
                "Не удалось завершить проверку метаданных на сервере.",
            ) from None
        except (asyncssh.SFTPError, asyncssh.ChannelOpenError):
            raise TransportFailure(
                "command-failed",
                f"Сервер не выполнил проверку метаданных пути {path}.",
                "Операция SFTP stat завершилась ошибкой.",
            ) from None

    async def list_dir(self, path: str) -> list[DirEntry]:
        if not isinstance(path, str) or not path or "\x00" in path:
            raise ValueError("Путь каталога должен быть непустой строкой без U+0000.")
        try:
            sftp = await self._ensure_sftp()
            raw_entries = await sftp.readdir(path)
        except asyncssh.SFTPPermissionDenied:
            raise TransportFailure(
                "permission-denied",
                f"Сервер отклонил чтение каталога {path}.",
                "У учётки подключения нет прав на просмотр содержимого указанного каталога.",
            ) from None
        except (asyncssh.SFTPNoSuchFile, asyncssh.SFTPNoSuchPath):
            raise TransportFailure(
                "source-missing",
                f"Каталог {path} отсутствует на сервере.",
                "Указанный каталог не найден на выбранном хосте.",
            ) from None
        except (asyncssh.SFTPConnectionLost, asyncssh.SFTPNoConnection, asyncssh.DisconnectError, ConnectionError):
            raise TransportFailure(
                "unreachable",
                "SSH-соединение потеряно при чтении каталога.",
                "Не удалось завершить просмотр каталога на сервере.",
            ) from None
        except (asyncssh.SFTPError, asyncssh.ChannelOpenError):
            raise TransportFailure(
                "command-failed",
                f"Сервер не выполнил чтение каталога {path}.",
                "Операция SFTP readdir завершилась ошибкой.",
            ) from None

        base = path.rstrip("/") or "/"
        entries: list[DirEntry] = []
        for item in raw_entries:
            name_raw = item.filename
            name = name_raw.decode("utf-8", errors="replace") if isinstance(name_raw, bytes) else str(name_raw)
            if name in {".", ".."}:
                continue
            attrs = item.attrs
            full_path = f"/{name}" if base == "/" else f"{base}/{name}"
            entries.append(
                DirEntry(
                    name=name,
                    path=full_path,
                    kind=_mode_to_path_kind(attrs.permissions),
                    size_bytes=int(attrs.size) if attrs.size is not None else None,
                    mtime=_attrs_to_mtime(attrs),
                    mode=int(attrs.permissions) if attrs.permissions is not None else None,
                )
            )
        entries.sort(key=lambda entry: entry.name)
        return entries

    async def _run_stdin_command(
        self,
        argv: tuple[str, ...],
        *,
        stdin_payload: str | bytes | None = None,
        op_label: str = "операции чтения",
    ) -> CommandResult:
        """Internal low-level argv runner via ``shlex.join`` (never exposed as public shell API).

        Preserves H04 single-session / 0-mid-session-retry semantics and leaves
        ``run_fixed``'s strict read-only allowlist untouched.
        """
        if not isinstance(argv, tuple) or not argv:
            raise ValueError("Аргументы команды должны задаваться непустым кортежем argv.")
        for part in argv:
            if not isinstance(part, str) or not part or "\x00" in part:
                raise ValueError("Все аргументы команды должны быть непустыми строками без U+0000.")

        command = shlex.join(argv)
        try:
            if stdin_payload is None:
                completed = await self._conn.run(command, check=False)
            else:
                completed = await self._conn.run(command, input=stdin_payload, check=False)
        except (asyncssh.DisconnectError, ConnectionError):
            raise TransportFailure(
                "unreachable",
                f"SSH-соединение потеряно во время {op_label}.",
                "Не удалось завершить операцию на выбранном сервере.",
            ) from None
        except asyncssh.ChannelOpenError:
            raise TransportFailure(
                "command-failed",
                f"Не удалось открыть SSH-канал для {op_label}.",
                "Повторите проверку доступности хоста позже.",
            ) from None
        except asyncssh.Error:
            raise TransportFailure(
                "command-failed",
                f"Выполнение {op_label} на сервере завершилось транспортной ошибкой SSH.",
                "Не удалось получить результат выполнения команды.",
            ) from None

        if completed.exit_status is None:
            raise TransportFailure(
                "unreachable",
                f"SSH-сессия прервалась до завершения {op_label}.",
                "Соединение было закрыто сервером во время операции.",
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
        return CommandResult(
            argv=argv,
            exit_status=int(completed.exit_status),
            stdout=stdout,
            stderr=stderr,
        )

    async def stat_posix(
        self,
        path: str,
    ) -> tuple[int | None, int | None, int | None, float | None]:
        """Read-only POSIX ``stat`` query returning ``(dev, inode, size, mtime)``, or all ``None`` if unavailable."""
        if not isinstance(path, str) or not path.startswith("/") or "\x00" in path:
            raise ValueError("Путь для stat должен быть абсолютным путём Linux без U+0000.")
        try:
            res = await self._run_stdin_command(
                ("/usr/bin/stat", "-c", "%d %i %s %Y", "--", path),
                op_label="проверки POSIX stat",
            )
        except TransportFailure:
            return None, None, None, None
        if res.exit_status != 0:
            return None, None, None, None
        parts = res.stdout.strip().split()
        if len(parts) != 4:
            return None, None, None, None
        try:
            return int(parts[0]), int(parts[1]), int(parts[2]), float(parts[3])
        except ValueError:
            return None, None, None, None

    async def run_fixed(self, argv: tuple[str, ...]) -> CommandResult:
        """Run one allowlisted read-only fixed argv command using ``shlex.join`` (never a shell)."""
        _validate_fixed_argv(argv)
        return await self._run_stdin_command(argv, op_label="операции чтения")


class HostReader:
    """Backend-only SSH/SFTP reader for one selected host."""

    def __init__(
        self,
        connection: Connection,
        sources: Mapping[str, str] = MappingProxyType({}),
        *,
        retry_delay_s: float = 5.0,
        attempt_observer: SshAttemptObserver | None = None,
    ) -> None:
        if isinstance(retry_delay_s, bool) or not isinstance(retry_delay_s, (int, float)) or retry_delay_s < 0:
            raise ValueError("Пауза между попытками SSH должна быть неотрицательным числом.")
        self.connection = connection
        self.retry_delay_s = float(retry_delay_s)
        self._attempt_observer = attempt_observer
        self._sources: dict[str, str] = {}
        for source_id, remote_path in sources.items():
            if not isinstance(source_id, str) or not source_id:
                raise ValueError("Идентификатор источника должен быть непустой строкой.")
            if not isinstance(remote_path, str) or not remote_path.startswith("/") or "\x00" in remote_path:
                raise ValueError("Путь источника должен быть абсолютным путём Linux без U+0000.")
            self._sources[source_id] = remote_path

    def _emit_attempt(
        self,
        attempt: SshConnectAttempt,
        *,
        attempt_observer: SshAttemptObserver | None = None,
    ) -> None:
        emit_ssh_attempt(attempt, local_observers=(self._attempt_observer, attempt_observer))

    def _attempt_scope(
        self,
        attempt_observer: SshAttemptObserver | None,
    ) -> AbstractContextManager[object]:
        if attempt_observer is not None and attempt_observer is not self._attempt_observer:
            return collect_ssh_attempts(observer=attempt_observer)
        return nullcontext()

    async def _connect(
        self,
        connect_timeout_s: float,
        *,
        attempt_observer: SshAttemptObserver | None = None,
    ) -> asyncssh.SSHClientConnection:
        reject_replay_sentinel(self.connection)
        target = self.connection
        key_bytes = (
            target.private_key.encode("utf-8")
            if isinstance(target.private_key, str)
            else target.private_key
        )
        key_t0 = time.monotonic_ns()
        try:
            key = asyncssh.import_private_key(key_bytes)
        except asyncssh.KeyImportError:
            self._emit_attempt(
                SshConnectAttempt(
                    attempt_no=0,
                    duration_ns=max(0, time.monotonic_ns() - key_t0),
                    outcome="key_parse_error",
                    terminates_retry=True,
                    error_code="key-parse-error",
                ),
                attempt_observer=attempt_observer,
            )
            raise TransportFailure(
                "auth-rejected",
                "Формат ключа подключения не принят.",
                "Проверьте приватный SSH-ключ, указанный в форме.",
            ) from None

        kh_t0 = time.monotonic_ns()
        if not Path(target.known_hosts).is_file():
            self._emit_attempt(
                SshConnectAttempt(
                    attempt_no=0,
                    duration_ns=max(0, time.monotonic_ns() - kh_t0),
                    outcome="host_key_rejected",
                    terminates_retry=True,
                    error_code="unreachable",
                ),
                attempt_observer=attempt_observer,
            )
            raise TransportFailure(
                "unreachable",
                "Файл доверенных ключей хостов отсутствует или недоступен.",
                "Сверьте настройку known_hosts для выбранного сервера.",
            )

        for attempt in (1, 2):
            is_last = attempt == 2
            attempt_t0 = time.monotonic_ns()
            try:
                conn = await asyncssh.connect(
                    target.host,
                    port=target.port,
                    username=target.user,
                    client_keys=[key],
                    known_hosts=target.known_hosts,
                    config=None,
                    agent_path=None,
                    preferred_auth="publickey",
                    compression_algs=("zlib@openssh.com", "zlib", "none"),
                    connect_timeout=connect_timeout_s,
                )
            except asyncio.CancelledError:
                self._emit_attempt(
                    SshConnectAttempt(
                        attempt_no=attempt,
                        duration_ns=max(0, time.monotonic_ns() - attempt_t0),
                        outcome="cancelled",
                        terminates_retry=True,
                        error_code="cancelled",
                    ),
                    attempt_observer=attempt_observer,
                )
                raise
            except asyncssh.HostKeyNotVerifiable:
                self._emit_attempt(
                    SshConnectAttempt(
                        attempt_no=attempt,
                        duration_ns=max(0, time.monotonic_ns() - attempt_t0),
                        outcome="host_key_rejected",
                        terminates_retry=True,
                        error_code="unreachable",
                    ),
                    attempt_observer=attempt_observer,
                )
                raise TransportFailure(
                    "unreachable",
                    "Подлинность выбранного сервера не подтверждена по known_hosts.",
                    "Сверьте ключ сервера с доверенной записью known_hosts.",
                ) from None
            except asyncssh.PermissionDenied:
                self._emit_attempt(
                    SshConnectAttempt(
                        attempt_no=attempt,
                        duration_ns=max(0, time.monotonic_ns() - attempt_t0),
                        outcome="auth_rejected",
                        terminates_retry=is_last,
                        error_code="auth-rejected",
                    ),
                    attempt_observer=attempt_observer,
                )
                if is_last:
                    raise TransportFailure(
                        "auth-rejected",
                        "Ключ или учётка отклонены сервером после двух попыток.",
                        "Проверьте учётную запись и SSH-ключ выбранного сервера.",
                    ) from None
                if self.retry_delay_s > 0:
                    await asyncio.sleep(self.retry_delay_s)
            except TimeoutError:
                self._emit_attempt(
                    SshConnectAttempt(
                        attempt_no=attempt,
                        duration_ns=max(0, time.monotonic_ns() - attempt_t0),
                        outcome="timeout",
                        terminates_retry=is_last,
                        error_code="timeout",
                    ),
                    attempt_observer=attempt_observer,
                )
                if is_last:
                    raise TransportFailure(
                        "timeout",
                        "Время подключения по SSH истекло после двух попыток.",
                        "Проверьте сетевую доступность сервера и повторите позже.",
                    ) from None
                if self.retry_delay_s > 0:
                    await asyncio.sleep(self.retry_delay_s)
            except (OSError, asyncssh.DisconnectError, asyncssh.Error):
                self._emit_attempt(
                    SshConnectAttempt(
                        attempt_no=attempt,
                        duration_ns=max(0, time.monotonic_ns() - attempt_t0),
                        outcome="unreachable",
                        terminates_retry=is_last,
                        error_code="unreachable",
                    ),
                    attempt_observer=attempt_observer,
                )
                if is_last:
                    raise TransportFailure(
                        "unreachable",
                        "Не удалось установить SSH-соединение после двух попыток.",
                        "Проверьте, что сервер доступен по сети и принимает SSH-подключения.",
                    ) from None
                if self.retry_delay_s > 0:
                    await asyncio.sleep(self.retry_delay_s)
            else:
                self._emit_attempt(
                    SshConnectAttempt(
                        attempt_no=attempt,
                        duration_ns=max(0, time.monotonic_ns() - attempt_t0),
                        outcome="ok",
                        terminates_retry=True,
                        error_code=None,
                    ),
                    attempt_observer=attempt_observer,
                )
                return conn

        raise AssertionError("Unreachable connect loop state.")  # pragma: no cover

    @asynccontextmanager
    async def open_session(
        self,
        timeout_s: float = 30.0,
        *,
        attempt_observer: SshAttemptObserver | None = None,
    ) -> AsyncIterator[HostSession]:
        """Open one SSH session sharing a single deadline across connect and read operations.

        After the session is established, transport/read failures raise ``TransportFailure``
        immediately without retrying.
        """
        reject_replay_sentinel(self.connection)
        if isinstance(timeout_s, bool) or not isinstance(timeout_s, (int, float)) or timeout_s <= 0:
            raise ValueError("Таймаут операции должен быть положительным числом.")
        timeout_val = float(timeout_s)
        timeout_cm = asyncio.timeout(timeout_val)
        try:
            async with timeout_cm:
                if timeout_val > self.retry_delay_s:
                    connect_s = max(0.1, (timeout_val - self.retry_delay_s) / 2.0)
                else:
                    connect_s = max(0.05, timeout_val)
                conn = await self._connect(connect_s, attempt_observer=attempt_observer)
                session = HostSession(conn)
                try:
                    yield session
                finally:
                    await session.close()
                    conn.close()
                    with suppress(OSError, asyncssh.Error):
                        await conn.wait_closed()
        except TransportFailure:
            raise
        except TimeoutError:
            if timeout_cm.expired():
                raise TransportFailure(
                    "timeout",
                    "Время выполнения операции по SSH истекло.",
                    "Операция чтения не завершилась за отведённый таймаут.",
                ) from None
            raise

    async def before_delegate(
        self,
        timeout_s: float = 30.0,
        *,
        attempt_observer: SshAttemptObserver | None = None,
    ) -> None:
        """Verify SSH reachability and authentication ONLY (no sudo checks) before local-agent delegate."""
        reject_replay_sentinel(self.connection)
        with self._attempt_scope(attempt_observer):
            async with self.open_session(timeout_s):
                pass

    async def _detect_applicable_profiles(
        self,
        session: HostSession,
        available_families: set[LocalTagFamily],
    ) -> list[LocalTagFamily]:
        applicable: list[LocalTagFamily] = ["host"]

        if "web" in available_families and await self._has_serviced_web(session):
            applicable.append("web")

        if "docker" in available_families and await self._has_serviced_docker(session):
            applicable.append("docker")

        return applicable

    async def _has_serviced_web(self, session: HostSession) -> bool:
        for unit in ("nginx", "apache2", "httpd"):
            res = await session.run_fixed(("/usr/bin/systemctl", "is-active", unit))
            if res.exit_status == 0 and res.stdout.strip() == "active":
                return True
        for config_dir in ("/etc/nginx/sites-enabled", "/etc/apache2/sites-enabled"):
            try:
                st = await session.stat_path(config_dir)
                if st.exists and st.kind == "directory":
                    entries = await session.list_dir(config_dir)
                    if entries:
                        return True
            except TransportFailure as exc:
                if exc.error.subcode == "permission-denied":
                    # Existing web server directory implies a web service is present on host.
                    return True
                if exc.error.subcode in {"unreachable", "timeout"}:
                    raise
        for nginx_bin in ("/usr/sbin/nginx", "/usr/bin/nginx"):
            res = await session.run_fixed((nginx_bin, "-T"))
            if res.exit_status == 0 and "server" in res.stdout:
                return True
        return False

    async def _has_serviced_docker(self, session: HostSession) -> bool:
        res = await session.run_fixed(("/usr/bin/systemctl", "is-active", "docker"))
        if res.exit_status == 0 and res.stdout.strip() == "active":
            return True
        try:
            st = await session.stat_path("/var/run/docker.sock")
            if st.exists:
                return True
        except TransportFailure as exc:
            if exc.error.subcode == "permission-denied":
                return True
            if exc.error.subcode in {"unreachable", "timeout"}:
                raise
        return False

    async def _verify_policies_in_session(
        self,
        session: HostSession,
        policies: Iterable[InstallPolicy],
    ) -> None:
        uid = await session.run_fixed(("/usr/bin/id", "-u"))
        if uid.exit_status != 0 or not uid.stdout.strip().isdigit():
            raise TransportFailure(
                "command-failed",
                "Не удалось определить идентификатор учётки подключения.",
                "Проверка прав формы добавления не завершилась успешно.",
            )
        if uid.stdout.strip() == "0":
            return

        seen: set[tuple[str, tuple[str, ...]]] = set()
        for policy in policies:
            for step in policy.steps:
                key = (policy.run_as, step)
                if key in seen:
                    continue
                seen.add(key)
                argv = ("/usr/bin/sudo", "-k", "-n", "-l", "-u", policy.run_as, "--", *step)
                check = await session.run_fixed(argv)
                if check.exit_status in (126, 127):
                    raise TransportFailure(
                        "source-missing",
                        "Проверка прав sudo недоступна на сервере.",
                        "Убедитесь, что sudo установлен и доступен учётке подключения.",
                    )
                combined = f"{check.stdout}\n{check.stderr}"
                if check.exit_status != 0 or PASSWD_REQUIRED_RE.search(combined):
                    raise TransportFailure(
                        "permission-denied",
                        f"Не подтверждено беспарольное право на шаг установки: {step[0]}.",
                        "Настройте беспарольное правило NOPASSWD для всех шагов применимых профилей.",
                    )

    async def preflight(
        self,
        policies: InstallPolicy | ProfileInstallPolicies | Mapping[str, InstallPolicy],
        *,
        applicable_tags: Iterable[str] | None = None,
        timeout_s: float = 30.0,
        attempt_observer: SshAttemptObserver | None = None,
    ) -> None:
        """Verify SSH access and non-interactive install rights for all applicable profiles.

        Does NOT execute installation commands and leaves no changes on the host.
        """
        reject_replay_sentinel(self.connection)
        with self._attempt_scope(attempt_observer):
            async with self.open_session(timeout_s) as session:
                if isinstance(policies, InstallPolicy):
                    selected_policies: list[InstallPolicy] = [policies]
                else:
                    policies_map = normalize_policies_mapping(policies)
                    if applicable_tags is not None:
                        families = normalize_tags(applicable_tags)
                        selected_families = [fam for fam in ("host", "web", "docker") if fam in families]
                    else:
                        selected_families = await self._detect_applicable_profiles(
                            session, set(policies_map.keys())
                        )
                    selected_policies = []
                    for fam in selected_families:
                        policy = policies_map.get(fam)
                        if policy is None:
                            raise ValueError(f"Отсутствует политика установки для применимого профиля {fam!r}.")
                        selected_policies.append(policy)
                await self._verify_policies_in_session(session, selected_policies)

    async def recheck_install_rights(
        self,
        selected_tags: Iterable[str],
        policies_by_tag: ProfileInstallPolicies | Mapping[str, InstallPolicy],
        *,
        timeout_s: float = 30.0,
        attempt_observer: SshAttemptObserver | None = None,
    ) -> None:
        """Re-verify exact passwordless install rights after inspection for selected supported tags.

        Unsupported tags (e.g. ``unsupported:1c``, ``unsupported:db``) require no extra loggers and
        are ignored.
        """
        reject_replay_sentinel(self.connection)
        policies_map = normalize_policies_mapping(policies_by_tag)
        families = normalize_tags(selected_tags)
        selected_policies: list[InstallPolicy] = []
        for fam in ("host", "web", "docker"):
            if fam in families:
                policy = policies_map.get(fam)
                if policy is None:
                    raise ValueError(f"Отсутствует политика установки для выбранного тега {fam!r}.")
                selected_policies.append(policy)
        with self._attempt_scope(attempt_observer):
            async with self.open_session(timeout_s) as session:
                await self._verify_policies_in_session(session, selected_policies)

    async def read_source(
        self,
        source_id: str,
        *,
        timeout_s: float = 30.0,
        attempt_observer: SshAttemptObserver | None = None,
    ) -> bytes:
        path = self._sources[source_id]
        with self._attempt_scope(attempt_observer):
            async with self.open_session(timeout_s) as session:
                return await session.read_file(path)

    async def read_file(
        self,
        path: str,
        *,
        max_bytes: int | None = None,
        known_size: int | None = None,
        timeout_s: float = 30.0,
        attempt_observer: SshAttemptObserver | None = None,
    ) -> bytes:
        with self._attempt_scope(attempt_observer):
            async with self.open_session(timeout_s) as session:
                return await session.read_file(path, max_bytes=max_bytes, known_size=known_size)

    async def stat_path(
        self,
        path: str,
        *,
        follow_symlinks: bool = True,
        timeout_s: float = 30.0,
        attempt_observer: SshAttemptObserver | None = None,
    ) -> PathStat:
        with self._attempt_scope(attempt_observer):
            async with self.open_session(timeout_s) as session:
                return await session.stat_path(path, follow_symlinks=follow_symlinks)

    async def list_dir(
        self,
        path: str,
        *,
        timeout_s: float = 30.0,
        attempt_observer: SshAttemptObserver | None = None,
    ) -> list[DirEntry]:
        with self._attempt_scope(attempt_observer):
            async with self.open_session(timeout_s) as session:
                return await session.list_dir(path)

    async def run_fixed(
        self,
        argv: tuple[str, ...],
        *,
        timeout_s: float = 30.0,
        attempt_observer: SshAttemptObserver | None = None,
    ) -> CommandResult:
        with self._attempt_scope(attempt_observer):
            async with self.open_session(timeout_s) as session:
                return await session.run_fixed(argv)
