"""H02 & H06. Post-dispatch semantic argument validation with exact canonical error texts."""

from __future__ import annotations

from collections.abc import Collection, Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Literal

from .catalog import HANDLES_BY_NAME, Arguments, Window
from .results import HandleError, invalid_param

SemanticCheckKind = Literal[
    "window",
    "path",
    "backup_paths",
    "dir_type",
    "log_type",
    "unit",
    "site",
    "container",
]

PathKind = Literal[
    "directory",
    "dir",
    "file",
    "regular",
    "log",
    "symlink",
    "fifo",
    "socket",
    "device",
    "other",
    "missing",
]

_DIR_KINDS = frozenset({"directory", "dir"})
_LOG_COMPATIBLE_KINDS = frozenset({"file", "regular", "log"})
_ABSENT_KINDS = frozenset({"missing"})


@dataclass(frozen=True)
class InvalidParamMessage:
    """One exact (comment, example) row from ``docs/canon/design/handle-argument-errors.md``."""

    rule: str
    comment: str
    example: str


# Verbatim 9-row dictionary from docs/canon/design/handle-argument-errors.md.
INVALID_PARAM_MESSAGES: Mapping[str, InvalidParamMessage] = MappingProxyType(
    {
        "window_reversed": InvalidParamMessage(
            rule="окно",
            comment="Начало окна должно быть раньше конца.",
            example="start={end}, end={start}",
        ),
        "window_equal": InvalidParamMessage(
            rule="окно",
            comment="Границы окна совпадают. Начало окна должно быть раньше конца.",
            example=(
                "Возьмите из исходного запроса две разные границы. "
                "В start передайте начало периода, в end — его конец."
            ),
        ),
        "path_nul": InvalidParamMessage(
            rule="путь",
            comment="В path недопустим нулевой символ. Нужен путь Linux без U+0000.",
            example="Передайте точный путь из описания или вопроса без добавленного нулевого символа.",
        ),
        "backup_paths_missing": InvalidParamMessage(
            rule="каталог из паспорта",
            comment=(
                "Для path нужен каталог резервных копий. "
                "В описании сервера нет каталога по умолчанию."
            ),
            example=(
                "Укажите путь из вопроса или подтверждённого описания задания. "
                "Если он неизвестен, сообщите, что нужен путь к каталогу копий."
            ),
        ),
        "path_not_dir": InvalidParamMessage(
            rule="тип каталога",
            comment="В path нужен путь к каталогу. Указанный объект не является каталогом.",
            example="Передайте путь к самому каталогу из поручения.",
        ),
        "path_not_log": InvalidParamMessage(
            rule="тип журнала",
            comment="В path нужен путь к файлу журнала. Указанный объект имеет другой тип.",
            example="Используйте путь к нужному журналу из описания сервера или уточнения инженера.",
        ),
        "unit_unknown": InvalidParamMessage(
            rule="служба",
            comment=(
                "В unit допустимо имя наблюдаемой службы. "
                "Указанная служба отсутствует среди наблюдаемых источников."
            ),
            example=(
                "Для одной службы используйте её подтверждённое имя. "
                "Для обзора всех служб опустите unit."
            ),
        ),
        "site_unknown": InvalidParamMessage(
            rule="сайт",
            comment=(
                "В site допустим идентификатор настроенного HTTPS-сайта этого сервера. "
                "Указанного сайта в перечне нет."
            ),
            example=(
                "Для одного сайта передайте его идентификатор из описания. "
                "Для обзора всех HTTPS-сайтов опустите site."
            ),
        ),
        "container_ambiguous": InvalidParamMessage(
            rule="контейнер",
            comment="В container нужно имя или ID одного контейнера. Получено несколько совпадений.",
            example=(
                "Используйте полный ID из docker.now_containers, "
                "если подтверждено, что это тот же экземпляр."
            ),
        ),
    }
)

# Exact ordered post-dispatch semantic checks for all 36 handles from handle-argument-errors.md.
HANDLE_SEMANTIC_CHECKS: Mapping[str, tuple[SemanticCheckKind, ...]] = MappingProxyType(
    {
        # Type A (14)
        "host.load_peaks": ("window",),
        "host.load_profile": ("window",),
        "host.volumes_usage": ("window",),
        "host.dir_sizes": (),
        "host.process_top": ("window",),
        "host.service_events": ("window",),
        "host.auth_events": ("window",),
        "host.sched_jobs": ("window",),
        "host.backup_files": ("path", "backup_paths", "dir_type"),
        "web.errors": ("window",),
        "web.probes": ("window",),
        "docker.container_events": ("window",),
        "docker.container_resources": ("window",),
        "host.log_errors": ("window", "unit"),
        # Type B (10)
        "host.now_resources": (),
        "host.now_inventory": (),
        "host.path_size": ("path", "dir_type"),
        "host.log_excerpt": ("window", "path", "log_type"),
        "web.now_probe": (),
        "web.access_excerpt": ("window",),
        "docker.now_containers": (),
        "docker.log_excerpt": ("window", "container"),
        "host.ssh_access": (),
        "web.cert_expiry": ("site",),
        # Inspection (12)
        "insp.hardware": (),
        "insp.os_packages": (),
        "insp.services_processes": (),
        "insp.ports": (),
        "insp.volumes": (),
        "insp.scheduler": (),
        "insp.backup_jobs": (),
        "insp.web_sites": (),
        "insp.web_logs": (),
        "insp.docker_containers": (),
        "insp.path_check": ("path",),
        "insp.account_rights": (),
    }
)


@dataclass(frozen=True)
class ValidationContext:
    """Domain facts available to a handle for post-dispatch semantic checks.

    ``None`` on collection/metadata fields indicates the fact is not supplied or
    not applicable (for instance, general system journal reads where no explicit
    complete ``observed_units`` list exists). An empty collection means the
    authoritative list IS known and empty.
    """

    backup_paths: Collection[str] | None = None
    path_kind: PathKind | str | None = None
    observed_units: Collection[str] | None = None
    configured_https_sites: Collection[str] | None = None
    container_ambiguous: bool = False
    container_matches: Collection[str] | None = None


def _error_for(key: str) -> HandleError:
    msg = INVALID_PARAM_MESSAGES[key]
    return invalid_param(comment=msg.comment, example=msg.example)


def check_window(window: Window | None) -> HandleError | None:
    """Compare window bounds in UTC while preserving original offset strings in examples."""
    if window is None:
        return None
    start_utc = window.start_utc
    end_utc = window.end_utc
    if start_utc > end_utc:
        msg = INVALID_PARAM_MESSAGES["window_reversed"]
        return invalid_param(
            comment=msg.comment,
            example=msg.example.format(end=window.end, start=window.start),
        )
    if start_utc == end_utc:
        return _error_for("window_equal")
    return None


def check_path_representable(path: str | None) -> HandleError | None:
    """Reject decoded U+0000 NUL characters in Linux paths; allow literal ``\\u0000`` text."""
    if path is not None and "\x00" in path:
        return _error_for("path_nul")
    return None


def check_backup_paths(
    path: str | None,
    backup_paths: Collection[str] | None,
) -> HandleError | None:
    """Check passport backup directories when ``host.backup_files.path`` is omitted or null."""
    if path is not None or backup_paths is None:
        return None
    if not any(isinstance(item, str) and item for item in backup_paths):
        return _error_for("backup_paths_missing")
    return None


def check_dir_type(
    path_kind: PathKind | str | None,
    *,
    explicit_path: bool = True,
) -> HandleError | None:
    """Reject explicit path proven by metadata to be a non-directory object."""
    if not explicit_path or path_kind is None:
        return None
    normalized = path_kind.lower()
    if normalized in _DIR_KINDS or normalized in _ABSENT_KINDS:
        return None
    return _error_for("path_not_dir")


def check_log_type(path_kind: PathKind | str | None) -> HandleError | None:
    """Reject path proven by metadata to have a non-log object type (e.g. directory)."""
    if path_kind is None:
        return None
    normalized = path_kind.lower()
    if normalized in _LOG_COMPATIBLE_KINDS or normalized in _ABSENT_KINDS:
        return None
    return _error_for("path_not_log")


def check_unit(
    unit: str | None,
    observed_units: Collection[str] | None,
) -> HandleError | None:
    """Validate ``unit`` ONLY when an explicit complete list of observed units is provided."""
    if unit is None or observed_units is None:
        return None
    if unit not in observed_units:
        return _error_for("unit_unknown")
    return None


def check_site(
    site: str | None,
    configured_https_sites: Collection[str] | None,
) -> HandleError | None:
    """Validate ``site`` against the complete list of configured HTTPS sites on the server."""
    if site is None or configured_https_sites is None:
        return None
    if site not in configured_https_sites:
        return _error_for("site_unknown")
    return None


def check_container_ambiguity(
    container_ambiguous: bool = False,
    container_matches: Collection[str] | None = None,
) -> HandleError | None:
    """Return ``invalid-param`` when the source explicitly reports multiple container matches.

    Zero matches indicates a missing container (``infra/source-missing``), not ``invalid-param``.
    """
    if container_ambiguous or (container_matches is not None and len(container_matches) > 1):
        return _error_for("container_ambiguous")
    return None


def validate_handle_arguments(
    handle_name: str,
    arguments: Arguments,
    context: ValidationContext | None = None,
) -> HandleError | None:
    """Run all post-dispatch semantic checks for ``handle_name`` in canonical priority order.

    Returns the first proven ``HandleError(code="invalid-param", ...)`` without mutating
    ``arguments`` and without performing retries, or ``None`` if all applicable checks pass.
    """
    handle = HANDLES_BY_NAME[handle_name]
    if not isinstance(arguments, handle.arguments):
        raise TypeError(
            f"Для ручки {handle_name!r} ожидается экземпляр {handle.arguments.__name__}, "
            f"получено {type(arguments).__name__}."
        )
    ctx = context if context is not None else ValidationContext()
    checks = HANDLE_SEMANTIC_CHECKS[handle_name]

    for check_kind in checks:
        error: HandleError | None = None
        if check_kind == "window":
            error = check_window(getattr(arguments, "window", None))
        elif check_kind == "path":
            error = check_path_representable(getattr(arguments, "path", None))
        elif check_kind == "backup_paths":
            error = check_backup_paths(getattr(arguments, "path", None), ctx.backup_paths)
        elif check_kind == "dir_type":
            error = check_dir_type(
                ctx.path_kind,
                explicit_path=(getattr(arguments, "path", None) is not None),
            )
        elif check_kind == "log_type":
            error = check_log_type(ctx.path_kind)
        elif check_kind == "unit":
            error = check_unit(getattr(arguments, "unit", None), ctx.observed_units)
        elif check_kind == "site":
            error = check_site(getattr(arguments, "site", None), ctx.configured_https_sites)
        elif check_kind == "container":
            error = check_container_ambiguity(ctx.container_ambiguous, ctx.container_matches)
        if error is not None:
            return error
    return None
