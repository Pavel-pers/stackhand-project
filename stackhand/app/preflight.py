"""U07/H04: Production SSH connectivity and install-rights preflight adapter."""

from __future__ import annotations

import os
import tempfile
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager, suppress
from pathlib import Path

from stackhand.app.graph_adapter import PreflightCheckResult
from stackhand.app.journal import scrub_secret_text
from stackhand.app.servers import TransportCredentials
from stackhand.handles.catalog import normalize_tags
from stackhand.handles.ssh import (
    Connection,
    HostReader,
    InstallPolicy,
    ProfileInstallPolicies,
    TransportFailure,
)
from stackhand.observability.contracts import is_replay_sentinel_credentials

DEFAULT_HOST_INSTALL_POLICY = InstallPolicy(
    steps=(("/usr/local/libexec/stackhand-h05-probe", "apply", "host"),),
    run_as="root",
)
DEFAULT_WEB_INSTALL_POLICY = InstallPolicy(
    steps=(("/usr/local/libexec/stackhand-h05-probe", "apply", "host-web"),),
    run_as="root",
)
DEFAULT_DOCKER_INSTALL_POLICY = InstallPolicy(
    steps=(("/usr/local/libexec/stackhand-h05-probe", "apply", "host-docker"),),
    run_as="root",
)
DEFAULT_MIN_INSTALL_POLICIES = ProfileInstallPolicies(
    host=DEFAULT_HOST_INSTALL_POLICY,
    web=DEFAULT_WEB_INSTALL_POLICY,
    docker=DEFAULT_DOCKER_INSTALL_POLICY,
)

ReaderFactory = Callable[[Connection, float], HostReader]


class _MissingKnownHostsError(ValueError):
    """Internal sentinel indicating no trusted ``known_hosts`` path was configured."""


class _H04ConnectionConfigError(ValueError):
    """Internal sentinel wrapping invalid H04 ``Connection`` construction arguments."""


def _validate_h04_ssh_params(*, port: int, timeout_s: float, retry_delay_s: float) -> None:
    if isinstance(port, bool) or not isinstance(port, int) or not (1 <= port <= 65535):
        raise ValueError("port must be an integer between 1 and 65535.")
    if isinstance(timeout_s, bool) or not isinstance(timeout_s, (int, float)) or timeout_s <= 0:
        raise ValueError("timeout_s must be a positive number.")
    if isinstance(retry_delay_s, bool) or not isinstance(retry_delay_s, (int, float)) or retry_delay_s < 0:
        raise ValueError("retry_delay_s must be a non-negative number.")


@contextmanager
def _open_h04_reader(
    credentials: TransportCredentials,
    *,
    known_hosts: str | Path | Sequence[str] | None,
    port: int,
    retry_delay_s: float,
    reader_factory: ReaderFactory,
    connection_resolver: Callable[[TransportCredentials], Connection] | None = None,
) -> Iterator[HostReader]:
    """Materialize ``known_hosts``, build an H04 ``Connection``, and yield a configured ``HostReader``."""
    if is_replay_sentinel_credentials(credentials):
        raise TypeError(
            "ReplaySentinelCredentials cannot be used for live SSH preflight checks."
        )
    raw_key = credentials.get_ssh_key()
    with materialize_known_hosts(known_hosts) as known_hosts_path:
        if known_hosts_path is None:
            raise _MissingKnownHostsError("known_hosts is not configured.")
        try:
            connection = (
                connection_resolver(credentials)
                if connection_resolver is not None
                else Connection(
                    host=credentials.ip,
                    user=credentials.user,
                    private_key=raw_key,
                    known_hosts=known_hosts_path,
                    port=port,
                )
            )
        except (ValueError, TypeError) as exc:
            raise _H04ConnectionConfigError(str(exc)) from exc
        yield reader_factory(connection, retry_delay_s)


@contextmanager
def materialize_known_hosts(
    known_hosts: str | Path | Sequence[str] | None,
) -> Iterator[str | None]:
    """Resolve ``known_hosts`` to a file path without ever disabling host-key checks."""
    if known_hosts is None:
        yield None
        return

    if isinstance(known_hosts, Path):
        path_str = str(known_hosts).strip()
        yield path_str or None
        return

    if isinstance(known_hosts, str):
        path_str = known_hosts.strip()
        yield path_str or None
        return

    entries = [str(item).strip() for item in known_hosts if str(item).strip()]
    if not entries:
        yield None
        return

    # Support either a sequence of existing known_hosts file paths or literal known_hosts lines.
    lines: list[str] = []
    for entry in entries:
        candidate = Path(entry)
        if candidate.is_file():
            lines.append(candidate.read_text(encoding="utf-8").strip())
        else:
            lines.append(entry)

    payload = "\n".join(part for part in lines if part) + "\n"
    fd, tmp_path = tempfile.mkstemp(prefix="stackhand-known-hosts-", text=True)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(payload)
        yield tmp_path
    finally:
        with suppress(OSError):
            os.unlink(tmp_path)


def _map_transport_failure(exc: TransportFailure, *, raw_key: str) -> PreflightCheckResult:
    err = exc.error
    subcode = err.subcode
    comment = scrub_secret_text(err.comment, raw_secret=raw_key)

    if subcode == "unreachable":
        lower = comment.lower()
        if "known_hosts" in lower or "подлинность" in lower or "ключ" in lower:
            return PreflightCheckResult(
                ok=False,
                code="untrusted_host_key",
                message=(
                    "Не удалось подтвердить подлинность ключа хоста по known_hosts. "
                    "Добавьте доверенный ключ сервера и повторите проверку."
                ),
            )
        return PreflightCheckResult(
            ok=False,
            code="ssh_unreachable",
            message=(
                "Не удалось подключиться к серверу по SSH после двух попыток. "
                "Проверьте IP-адрес и сетевую доступность хоста."
            ),
        )

    if subcode == "auth-rejected":
        if "формат ключа" in comment.lower():
            return PreflightCheckResult(
                ok=False,
                code="ssh_key_invalid",
                message="Формат приватного SSH-ключа не принят. Проверьте введённый ключ.",
            )
        return PreflightCheckResult(
            ok=False,
            code="ssh_auth_rejected",
            message=(
                "Сервер отклонил SSH-подключение для указанной учётной записи и ключа. "
                "Проверьте пользователя SSH и приватный ключ."
            ),
        )

    if subcode in ("permission-denied", "source-missing"):
        if "sudo" in comment.lower() and subcode == "source-missing":
            return PreflightCheckResult(
                ok=False,
                code="insufficient_install_rights",
                message=(
                    "На сервере недоступна проверка прав sudo для установки логгеров. "
                    "Убедитесь, что sudo установлен и доступен учётной записи."
                ),
            )
        return PreflightCheckResult(
            ok=False,
            code="insufficient_install_rights",
            message=(
                "У учётной записи недостаточно беспарольных прав sudo для установки "
                "применимых профилей мониторинга."
            ),
        )

    if subcode == "timeout":
        return PreflightCheckResult(
            ok=False,
            code="ssh_timeout",
            message=(
                "Время проверки доступа по SSH истекло. "
                "Проверьте доступность сервера и повторите попытку."
            ),
        )

    return PreflightCheckResult(
        ok=False,
        code="preflight_failed",
        message=comment or "Не удалось подтвердить доступ по SSH или права установки.",
    )


class H04PreflightChecker:
    """Real H04 SSH + non-interactive install-rights preflight checker for ``POST /servers/preflight``."""

    def __init__(
        self,
        *,
        known_hosts: str | Path | Sequence[str] | None,
        policies: InstallPolicy | ProfileInstallPolicies | Mapping[str, InstallPolicy] | None = None,
        applicable_tags: Iterable[str] | None = None,
        port: int = 22,
        timeout_s: float = 30.0,
        retry_delay_s: float = 5.0,
        reader_factory: ReaderFactory | None = None,
        connection_resolver: Callable[[TransportCredentials], Connection] | None = None,
    ) -> None:
        _validate_h04_ssh_params(port=port, timeout_s=timeout_s, retry_delay_s=retry_delay_s)

        self.known_hosts = known_hosts
        self.policies: InstallPolicy | ProfileInstallPolicies | Mapping[str, InstallPolicy] = (
            policies if policies is not None else DEFAULT_MIN_INSTALL_POLICIES
        )
        self.applicable_tags: tuple[str, ...] | None = (
            tuple(applicable_tags) if applicable_tags is not None else None
        )
        self.port = port
        self.timeout_s = float(timeout_s)
        self.retry_delay_s = float(retry_delay_s)
        self._reader_factory: ReaderFactory = reader_factory or (
            lambda conn, delay: HostReader(conn, retry_delay_s=delay)
        )
        self._connection_resolver = connection_resolver

    def _resolved_applicable_profiles(self) -> tuple[str, ...]:
        if self.applicable_tags is not None:
            families = normalize_tags(self.applicable_tags)
            ordered = tuple(fam for fam in ("host", "web", "docker") if fam in families)
            return ordered or ("host",)
        return ("host",)

    async def check(
        self,
        credentials: TransportCredentials,
        *,
        description: str,
    ) -> PreflightCheckResult:
        """Verify SSH reachability, host key trust, and install privileges via H04 ``HostReader``."""
        _ = description
        if is_replay_sentinel_credentials(credentials):
            raise TypeError(
                "ReplaySentinelCredentials cannot be used for live SSH preflight checks."
            )
        raw_key = credentials.get_ssh_key()

        try:
            with _open_h04_reader(
                credentials,
                known_hosts=self.known_hosts,
                port=self.port,
                retry_delay_s=self.retry_delay_s,
                reader_factory=self._reader_factory,
                connection_resolver=self._connection_resolver,
            ) as reader:
                await reader.preflight(
                    self.policies,
                    applicable_tags=self.applicable_tags,
                    timeout_s=self.timeout_s,
                )
        except _MissingKnownHostsError:
            return PreflightCheckResult(
                ok=False,
                code="untrusted_host_key",
                message=(
                    "Проверка ключа хоста не настроена: укажите файл доверенных ключей known_hosts."
                ),
            )
        except _H04ConnectionConfigError as exc:
            safe_msg = scrub_secret_text(str(exc), raw_secret=raw_key)
            return PreflightCheckResult(
                ok=False,
                code="invalid_preflight_config",
                message=safe_msg or "Проверьте параметры SSH-подключения.",
            )
        except TransportFailure as exc:
            return _map_transport_failure(exc, raw_key=raw_key)
        except (ValueError, TypeError) as exc:
            safe_msg = scrub_secret_text(str(exc), raw_secret=raw_key)
            return PreflightCheckResult(
                ok=False,
                code="preflight_failed",
                message=safe_msg or "Не удалось выполнить проверку прав установки.",
            )

        return PreflightCheckResult(
            ok=True,
            applicable_profiles=self._resolved_applicable_profiles(),
        )


__all__ = [
    "DEFAULT_DOCKER_INSTALL_POLICY",
    "DEFAULT_HOST_INSTALL_POLICY",
    "DEFAULT_MIN_INSTALL_POLICIES",
    "DEFAULT_WEB_INSTALL_POLICY",
    "H04PreflightChecker",
    "ReaderFactory",
    "materialize_known_hosts",
]
