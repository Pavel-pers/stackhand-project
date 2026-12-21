"""Backend-only runtime context for handle execution (never exposed in LLM tool arguments)."""

from __future__ import annotations

import math
from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from types import MappingProxyType

from .boundaries import FileBoundary, SourceFileBoundaries
from .catalog import format_iso_datetime
from .profiles import DEFAULT_LOG_DIR, SOURCES_BY_NAME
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
    # H-P5 / H-P6 historical reader & installation-boundary extensions (100% backward-compatible)
    log_dir: str = DEFAULT_LOG_DIR
    installation_id: str | None = None
    install_started_at: datetime | int | float | None = None
    installation_file_boundaries: Mapping[str, FileBoundary | SourceFileBoundaries] = field(
        default_factory=lambda: MappingProxyType({})
    )
    observed_units: Collection[str] | None = None
    source_expected_steps: Mapping[str, int] = field(default_factory=lambda: MappingProxyType({}))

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
        if not isinstance(self.log_dir, str) or not self.log_dir.startswith("/") or "\x00" in self.log_dir:
            raise ValueError("Каталог логов log_dir должен быть абсолютным путём Linux без U+0000.")
        if self.installation_id is not None and (
            not isinstance(self.installation_id, str) or not self.installation_id.strip()
        ):
            raise ValueError("Идентификатор установки installation_id при указании не может быть пустым.")
        if self.install_started_at is not None:
            if isinstance(self.install_started_at, datetime):
                if self.install_started_at.tzinfo is None or self.install_started_at.utcoffset() is None:
                    raise ValueError("Граница install_started_at должна содержать часовой пояс.")
            elif (
                isinstance(self.install_started_at, bool)
                or not isinstance(self.install_started_at, (int, float))
                or not math.isfinite(float(self.install_started_at))
                or float(self.install_started_at) <= 0
            ):
                raise ValueError(
                    "Граница install_started_at должна быть timezone-aware datetime или положительным Unix UTC."
                )

        normalized_boundaries: dict[str, FileBoundary | SourceFileBoundaries] = {}
        for bkey, bval in self.installation_file_boundaries.items():
            if not isinstance(bkey, str) or not bkey.strip():
                raise ValueError("Ключ границы файла installation_file_boundaries не может быть пустым.")
            if not isinstance(bval, (FileBoundary, SourceFileBoundaries)):
                raise TypeError(
                    "Значение installation_file_boundaries должно быть FileBoundary или SourceFileBoundaries."
                )
            normalized_boundaries[bkey] = bval
        object.__setattr__(self, "installation_file_boundaries", MappingProxyType(normalized_boundaries))

        if self.observed_units is not None:
            norm_units: list[str] = []
            for unit_name in self.observed_units:
                if not isinstance(unit_name, str) or not unit_name.strip():
                    raise ValueError("Имя службы в observed_units должно быть непустой строкой.")
                norm_units.append(unit_name)
            object.__setattr__(self, "observed_units", frozenset(norm_units))

        normalized_steps: dict[str, int] = {}
        for src_name, step_val in self.source_expected_steps.items():
            if not isinstance(src_name, str) or not src_name.strip():
                raise ValueError("Имя источника в source_expected_steps не может быть пустым.")
            if isinstance(step_val, bool) or not isinstance(step_val, int) or step_val <= 0:
                raise ValueError("Шаг сбора в source_expected_steps должен быть положительным целым числом.")
            normalized_steps[src_name] = step_val
        object.__setattr__(self, "source_expected_steps", MappingProxyType(normalized_steps))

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

    def now_utc(self) -> datetime:
        """Alias for ``now()`` returning timezone-aware UTC datetime."""
        return self.now()

    def now_iso(self) -> str:
        """Return current UTC timestamp formatted as ISO 8601 (with Z)."""
        return format_iso_datetime(self.now())

    def install_started_at_ts(self) -> float | None:
        """Return ``install_started_at`` normalized to Unix UTC seconds, or ``None``."""
        val = self.install_started_at
        if val is None:
            return None
        if isinstance(val, datetime):
            return val.astimezone(UTC).timestamp()
        return float(val)

    def expected_step_for(self, src: str, default: int = 300) -> int:
        """Return expected periodic collection step in seconds for ``src``."""
        if src in self.source_expected_steps:
            return self.source_expected_steps[src]
        spec = SOURCES_BY_NAME.get(src)
        if spec is not None and spec.interval_s is not None:
            return spec.interval_s
        return default
