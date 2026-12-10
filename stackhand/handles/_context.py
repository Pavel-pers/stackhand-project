"""Backend-only runtime context for handle execution (never exposed in LLM tool arguments)."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from types import MappingProxyType

from .catalog import format_iso_datetime
from .ssh import InstallPolicy, ProfileInstallPolicies


@dataclass(frozen=True)
class WebTargetConfig:
    """Backend-configured HTTP(S) probe target for ``web.now_probe`` (and ``web.probes``)."""

    target_id: str
    url: str
    site: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.target_id, str) or not self.target_id.strip():
            raise ValueError("Идентификатор цели target_id не может быть пустым.")
        if not isinstance(self.url, str) or not self.url.strip():
            raise ValueError("URL цели пробы не может быть пустым.")
        if not (self.url.startswith("http://") or self.url.startswith("https://")):
            raise ValueError("URL цели пробы должен начинаться с http:// или https://.")
        if "\x00" in self.url:
            raise ValueError("URL цели пробы не должен содержать U+0000.")
        if self.site is not None and (not isinstance(self.site, str) or not self.site.strip()):
            raise ValueError("Идентификатор сайта цели при указании не может быть пустым.")


@dataclass(frozen=True)
class WebAccessLogConfig:
    """Backend-configured web access log source for ``web.access_excerpt``."""

    path: str
    site: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.path, str) or not self.path.startswith("/") or "\x00" in self.path:
            raise ValueError("Путь к журналу обращений должен быть абсолютным путём Linux без U+0000.")
        if self.site is not None and (not isinstance(self.site, str) or not self.site.strip()):
            raise ValueError("Идентификатор сайта журнала при указании не может быть пустым.")


@dataclass(frozen=True)
class HostRuntimeContext:
    """Backend-owned configuration and runtime policies for one target server.

    All host-specific sources, targets, HTTPS certificate paths, install policies,
    token counter, and clock live here — outside model-supplied handle arguments.
    """

    web_targets: tuple[WebTargetConfig, ...] = ()
    web_access_logs: tuple[WebAccessLogConfig, ...] = ()
    https_sites: Mapping[str, str] = MappingProxyType({})
    backup_paths: tuple[str, ...] = ()
    install_policies: ProfileInstallPolicies | Mapping[str, InstallPolicy] | None = None
    count_tokens: Callable[[str], int] | None = None
    token_limit: int = 2000
    clock: Callable[[], datetime] | None = None
    cpu_sample_interval_s: float = 0.25
    web_probe_timeout_s: float = 10.0

    def __post_init__(self) -> None:
        if isinstance(self.token_limit, bool) or not isinstance(self.token_limit, int) or self.token_limit <= 0:
            raise ValueError("Лимит токенов token_limit должен быть положительным целым числом.")
        if (
            isinstance(self.cpu_sample_interval_s, bool)
            or not isinstance(self.cpu_sample_interval_s, (int, float))
            or self.cpu_sample_interval_s < 0
        ):
            raise ValueError("Интервал замера CPU должен быть неотрицательным числом.")
        if (
            isinstance(self.web_probe_timeout_s, bool)
            or not isinstance(self.web_probe_timeout_s, (int, float))
            or self.web_probe_timeout_s <= 0
        ):
            raise ValueError("Таймаут отдельной HTTP-пробы должен быть положительным числом.")
        normalized_sites: dict[str, str] = {}
        for site_id, cert_path in self.https_sites.items():
            if not isinstance(site_id, str) or not site_id.strip():
                raise ValueError("Идентификатор HTTPS-сайта не может быть пустым.")
            if not isinstance(cert_path, str) or not cert_path.startswith("/") or "\x00" in cert_path:
                raise ValueError("Путь к сертификату должен быть абсолютным путём Linux без U+0000.")
            normalized_sites[site_id] = cert_path
        object.__setattr__(self, "https_sites", MappingProxyType(normalized_sites))

    def now(self) -> datetime:
        """Return current timezone-aware UTC timestamp."""
        current = self.clock() if self.clock is not None else datetime.now(UTC)
        if current.tzinfo is None or current.utcoffset() is None:
            raise ValueError("Функция clock должна возвращать datetime с часовым поясом.")
        return current.astimezone(UTC)

    def now_iso(self) -> str:
        """Return current UTC timestamp formatted as ISO 8601 (with Z)."""
        return format_iso_datetime(self.now())
