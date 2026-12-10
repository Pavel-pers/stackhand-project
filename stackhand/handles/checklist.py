"""H03. Inspector onboarding checklist and order-independent trajectory evaluation."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from .catalog import TagFamily, available

_UNSUPPORTED_1C_MARKERS = frozenset({"1c", "1с", "1c/cluster", "unsupported:1c"})
_UNSUPPORTED_DB_MARKERS = frozenset(
    {
        "db",
        "db/pg",
        "db/mysql",
        "db/mariadb",
        "postgres",
        "postgresql",
        "mariadb",
        "mysql",
        "субд",
        "unsupported:db",
    }
)
_SUPPORTED_COMPONENTS = frozenset({"host", "web", "web/nginx", "web/apache", "docker"})


@dataclass(frozen=True)
class ChecklistItem:
    """One canonical inspection category linking claims, tag family, ``insp.*`` handles, and submit facts."""

    id: str
    category: str
    tag_family: TagFamily
    handles: tuple[str, ...]
    submit_evidence: str
    unsupported_markers: tuple[str, ...] = ()
    requires_declared_paths: bool = False


INSPECTOR_CHECKLIST: tuple[ChecklistItem, ...] = (
    ChecklistItem(
        id="host_resources_env",
        category="Ресурсы и программное окружение Linux",
        tag_family="host",
        handles=("insp.hardware", "insp.os_packages"),
        submit_evidence=(
            "ОС, CPU, память, GPU и видимые программные компоненты. "
            "Для обнаруженных 1С и СУБД — видимый статус unsupported."
        ),
        unsupported_markers=("unsupported:1c", "unsupported:db"),
    ),
    ChecklistItem(
        id="host_services_ports",
        category="Службы и точки прослушивания",
        tag_family="host",
        handles=("insp.services_processes", "insp.ports"),
        submit_evidence=(
            "Работающие службы и локально наблюдаемые порты. "
            "Присутствие пакета отдельно от действующей службы."
        ),
    ),
    ChecklistItem(
        id="host_storage_schedule_backups",
        category="Диски, расписание и задания бэкапа",
        tag_family="host",
        handles=("insp.volumes", "insp.scheduler", "insp.backup_jobs"),
        submit_evidence=(
            "Тома и пути, расписание, назначение задания и целевой каталог. "
            "Вопрос про бэкапы уместен, если их подразумевают описание или тег."
        ),
    ),
    ChecklistItem(
        id="universal_paths_rights",
        category="Известный путь и права учётки",
        tag_family="universal",
        handles=("insp.path_check", "insp.account_rights"),
        submit_evidence=(
            "Указать проверенный путь, что удалось прочитать и где доступ ограничен. "
            "Исчезновение связи во время осмотра закрывает добавление."
        ),
        requires_declared_paths=True,
    ),
    ChecklistItem(
        id="web_sites_logs",
        category="Сайты и журналы web",
        tag_family="web",
        handles=("insp.web_sites", "insp.web_logs"),
        submit_evidence=(
            "Наблюдаемые домены, корни сайтов, настройки сертификата, пути журналов и свежесть. "
            "При расхождении домена с формой инспектор уточняет его у инженера."
        ),
    ),
    ChecklistItem(
        id="docker_containers",
        category="Контейнеры docker",
        tag_family="docker",
        handles=("insp.docker_containers",),
        submit_evidence=(
            "Наблюдаемые контейнеры, образы и тома. "
            "Сведения о пакетах сами по себе не подтверждают работающий сервис."
        ),
    ),
)


@dataclass(frozen=True)
class ExpectedCall:
    """Normalized inspector handle call used for order-independent trajectory checks."""

    handle: str
    path: str | None = None

    def to_arguments(self) -> dict[str, str]:
        if self.path is not None:
            return {"path": self.path}
        return {}


@dataclass(frozen=True)
class ChecklistEvaluation:
    """Result of comparing observed inspector calls against the expected checklist."""

    expected: frozenset[ExpectedCall]
    observed: frozenset[ExpectedCall]
    matched: frozenset[ExpectedCall]
    missing: frozenset[ExpectedCall]
    extra: frozenset[ExpectedCall]
    invalid_handles: frozenset[str]

    @property
    def complete(self) -> bool:
        return not self.missing and not self.invalid_handles


def _active_families(tags: Iterable[str]) -> frozenset[TagFamily]:
    local_handles = available("local", tags)
    families: set[TagFamily] = {"host", "universal"}
    if any(h.tag_family == "web" for h in local_handles.values()):
        families.add("web")
    if any(h.tag_family == "docker" for h in local_handles.values()):
        families.add("docker")
    return frozenset(families)


def checklist_for_inspection(
    tags: Iterable[str] = (),
    declared_paths: Iterable[str] = (),
) -> tuple[ChecklistItem, ...]:
    """Return the applicable checklist categories for a candidate server."""
    _ = tuple(declared_paths)
    active = _active_families(tags)
    return tuple(item for item in INSPECTOR_CHECKLIST if item.tag_family in active)


def expected_checks(
    tags: Iterable[str] = (),
    declared_paths: Iterable[str] = (),
) -> frozenset[ExpectedCall]:
    """Return the order-independent set of expected successful ``insp.*`` calls.

    Grounded in the same catalog resolution ``available("local", tags)`` and
    ``available("inspector")``. Unsupported components (such as 1C or DB) do not
    add any extra ``insp.*`` handles.
    """
    inspector_catalog = available("inspector")
    active_items = checklist_for_inspection(tags, declared_paths)
    checks: set[ExpectedCall] = set()

    for item in active_items:
        for handle_name in item.handles:
            if handle_name not in inspector_catalog:
                raise RuntimeError(f"Ручка чек-листа {handle_name!r} отсутствует в каталоге инспектора.")
            if handle_name == "insp.path_check":
                continue
            checks.add(ExpectedCall(handle=handle_name))

    for path in declared_paths:
        if not isinstance(path, str) or not path:
            raise ValueError("Каждый путь для insp.path_check должен быть непустой строкой.")
        checks.add(ExpectedCall(handle="insp.path_check", path=path))

    return frozenset(checks)


def unsupported_tags_for_components(detected_components: Iterable[str]) -> frozenset[str]:
    """Map detected non-minimum components into visible ``unsupported:*`` markers."""
    markers: set[str] = set()
    for raw in detected_components:
        token = raw.strip().lower()
        if not token or token in _SUPPORTED_COMPONENTS:
            continue
        if token in _UNSUPPORTED_1C_MARKERS or token.startswith(("1c/", "unsupported:1c")):
            markers.add("unsupported:1c")
        elif token in _UNSUPPORTED_DB_MARKERS or token.startswith(("db/", "unsupported:db")):
            markers.add("unsupported:db")
        elif token.startswith("unsupported:") and len(token) > len("unsupported:"):
            markers.add(token)
    return frozenset(markers)


ObservedCallInput = ExpectedCall | tuple[str, str | Mapping[str, Any] | None]


def _normalize_observed_call(call: ObservedCallInput) -> ExpectedCall:
    if isinstance(call, ExpectedCall):
        return call
    handle_name, raw_arg = call
    if raw_arg is None:
        return ExpectedCall(handle=handle_name, path=None)
    if isinstance(raw_arg, str):
        return ExpectedCall(handle=handle_name, path=raw_arg)
    if isinstance(raw_arg, Mapping):
        path_val = raw_arg.get("path")
        if path_val is not None and not isinstance(path_val, str):
            raise TypeError(f"Аргумент path для {handle_name!r} должен быть строкой.")
        return ExpectedCall(handle=handle_name, path=path_val)
    raise TypeError(f"Неподдерживаемая форма наблюдаемого вызова: {call!r}.")


def evaluate_trajectory(
    observed_calls: Iterable[ObservedCallInput],
    tags: Iterable[str] = (),
    declared_paths: Iterable[str] = (),
) -> ChecklistEvaluation:
    """Evaluate observed inspector calls against expected checks independent of call order."""
    expected = expected_checks(tags=tags, declared_paths=declared_paths)
    inspector_catalog = available("inspector")

    observed: set[ExpectedCall] = set()
    invalid_handles: set[str] = set()
    for raw_call in observed_calls:
        call = _normalize_observed_call(raw_call)
        observed.add(call)
        if call.handle not in inspector_catalog:
            invalid_handles.add(call.handle)

    observed_frozen = frozenset(observed)
    return ChecklistEvaluation(
        expected=expected,
        observed=observed_frozen,
        matched=expected & observed_frozen,
        missing=expected - observed_frozen,
        extra=observed_frozen - expected,
        invalid_handles=frozenset(invalid_handles),
    )
