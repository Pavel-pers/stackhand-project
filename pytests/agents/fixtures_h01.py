"""Test-only H01 36-handle catalog and synthetic U01/A02 canary fixtures.

Strictly isolated under pytests/agents/ until Group H (H-P1) and Group U (U-P1) merge into main.
Matches docs/canon/contracts/handles.md (15 host + 5 web + 4 docker + 12 insp = 36 handles).
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Annotated, Any, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StrictInt, StrictStr, create_model

from stackhand.agents import RoleName, normalize_working_handle_families


class TestHandleArguments(BaseModel):
    __test__ = False
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)


class TestWindow(TestHandleArguments):
    __test__ = False
    start: AwareDatetime = Field(description="Начало окна включительно, ISO 8601 с часовым поясом.")
    end: AwareDatetime = Field(description="Конец окна исключительно, ISO 8601 с часовым поясом.")


@dataclass(frozen=True)
class TestHandleSpec:
    __test__ = False
    name: str
    kind: Literal["A", "B", "inspection"]
    description: str
    arguments: type[TestHandleArguments]
    timeout_s: int = 30

    def tool_schema(self) -> dict[str, Any]:
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.arguments.model_json_schema(),
            },
        }


def _args(label: str, **fields: Any) -> type[TestHandleArguments]:
    return create_model(label, __base__=TestHandleArguments, **fields)


_Resource = Literal["cpu", "mem", "gpu", "disk_io"]
_NonEmpty = Annotated[StrictStr, Field(min_length=1)]
_PositiveLines = Annotated[StrictInt, Field(ge=1)]
_HttpErrorStatus = Annotated[StrictInt, Field(ge=400, le=599)]

_WindowArgs = _args("WindowArgs", window=(TestWindow, ...))
_ResourceWindow = _args("ResourceWindow", resource=(_Resource, ...), window=(TestWindow, ...))
_PathArgs = _args("PathArgs", path=(_NonEmpty, ...))
_OptionalPathArgs = _args("OptionalPathArgs", path=(_NonEmpty | None, None))
_ExcerptBase = _args(
    "ExcerptBase",
    filter=(StrictStr, ...),
    window=(TestWindow, ...),
    max_lines=(_PositiveLines, ...),
)

TEST_H01_CATALOG: tuple[TestHandleSpec, ...] = (
    # --- host: Type A (10) ---
    TestHandleSpec(
        "host.load_peaks",
        "A",
        "Найти интервалы нагрузки выше порога за окно.",
        _args(
            "HostLoadPeaks",
            resource=(_Resource, ...),
            threshold_pct=(Annotated[float | int, Field(ge=0, le=100)], ...),
            window=(TestWindow, ...),
        ),
    ),
    TestHandleSpec(
        "host.load_profile",
        "A",
        "Сравнить нагрузку за период с разбивкой по часам или дням.",
        _args(
            "HostLoadProfile",
            resource=(_Resource, ...),
            window=(TestWindow, ...),
            step=(Literal["hour", "day"], ...),
        ),
    ),
    TestHandleSpec(
        "host.volumes_usage",
        "A",
        "Оценить заполнение томов и рост за период.",
        _WindowArgs,
    ),
    TestHandleSpec(
        "host.dir_sizes",
        "A",
        "Назвать крупнейшие каталоги по последнему сохранённому снимку.",
        TestHandleArguments,
    ),
    TestHandleSpec(
        "host.process_top",
        "A",
        "Найти процессы с наибольшим потреблением ресурса за окно.",
        _ResourceWindow,
    ),
    TestHandleSpec(
        "host.service_events",
        "A",
        "Свести смены состояния служб за окно.",
        _WindowArgs,
    ),
    TestHandleSpec(
        "host.auth_events",
        "A",
        "Свести фактические входы на хост за окно.",
        _args(
            "HostAuthEvents",
            window=(TestWindow, ...),
            result=(Literal["all", "success", "failed"], ...),
        ),
    ),
    TestHandleSpec(
        "host.sched_jobs",
        "A",
        "Сверить расписание задания с зарегистрированными запусками.",
        _args("HostSchedJobs", window=(TestWindow, ...), job=(_NonEmpty | None, None)),
    ),
    TestHandleSpec(
        "host.backup_files",
        "A",
        "Проверить свежесть файлов резервных копий по датированному снимку.",
        _OptionalPathArgs,
    ),
    TestHandleSpec(
        "host.log_errors",
        "A",
        "Свести системные ошибки журнала с приоритетом 0–3 за окно.",
        _args(
            "HostLogErrors",
            window=(TestWindow | None, None),
            unit=(_NonEmpty | None, None),
        ),
    ),
    # --- host: Type B (5) ---
    TestHandleSpec(
        "host.now_resources",
        "B",
        "Измерить загрузку CPU и памяти прямо сейчас.",
        TestHandleArguments,
    ),
    TestHandleSpec(
        "host.now_inventory",
        "B",
        "Уточнить текущий состав оборудования и ПО.",
        _args("HostNowInventory", section=(Literal["all", "hardware", "os", "packages"], ...)),
    ),
    TestHandleSpec(
        "host.path_size",
        "B",
        "Измерить размер известного каталога сейчас.",
        _PathArgs,
    ),
    TestHandleSpec(
        "host.log_excerpt",
        "B",
        "Прочитать ограниченную выдержку журнала за окно.",
        create_model("HostLogExcerpt", __base__=_ExcerptBase, path=(_NonEmpty, ...)),
    ),
    TestHandleSpec(
        "host.ssh_access",
        "B",
        "Оценить, какие локальные учётные записи ОС имеют допуск по SSH сейчас.",
        TestHandleArguments,
    ),
    # --- web: Type A (2) ---
    TestHandleSpec(
        "web.errors",
        "A",
        "Свести зарегистрированные HTTP-ошибки за окно.",
        _args("WebErrors", window=(TestWindow, ...), status=(_HttpErrorStatus | None, None)),
    ),
    TestHandleSpec(
        "web.probes",
        "A",
        "Оценить доступность сайта по истории синтетических проверок.",
        _WindowArgs,
    ),
    # --- web: Type B (3) ---
    TestHandleSpec(
        "web.now_probe",
        "B",
        "Проверить доступность настроенного сайта сейчас.",
        TestHandleArguments,
    ),
    TestHandleSpec(
        "web.access_excerpt",
        "B",
        "Прочитать ограниченную выдержку журнала обращений за окно.",
        _ExcerptBase,
    ),
    TestHandleSpec(
        "web.cert_expiry",
        "B",
        "Проверить срок действия листового TLS-сертификата настроенного HTTPS-сайта.",
        _args(
            "WebCertExpiry",
            site=(_NonEmpty | None, None),
            as_of=(AwareDatetime | None, None),
        ),
    ),
    # --- docker: Type A (2) ---
    TestHandleSpec(
        "docker.container_events",
        "A",
        "Свести смены состояния контейнеров за окно.",
        _WindowArgs,
    ),
    TestHandleSpec(
        "docker.container_resources",
        "A",
        "Сравнить ресурсы контейнеров за окно.",
        _WindowArgs,
    ),
    # --- docker: Type B (2) ---
    TestHandleSpec(
        "docker.now_containers",
        "B",
        "Показать текущее состояние контейнеров.",
        TestHandleArguments,
    ),
    TestHandleSpec(
        "docker.log_excerpt",
        "B",
        "Прочитать ограниченную выдержку журнала указанного контейнера.",
        create_model("DockerLogExcerpt", __base__=_ExcerptBase, container=(_NonEmpty, ...)),
    ),
    # --- inspection: insp.* (12) ---
    TestHandleSpec("insp.hardware", "inspection", "Проверить оборудование хоста.", TestHandleArguments),
    TestHandleSpec(
        "insp.os_packages",
        "inspection",
        "Проверить ОС и установленные пакеты.",
        TestHandleArguments,
    ),
    TestHandleSpec(
        "insp.services_processes",
        "inspection",
        "Проверить работающие службы и процессы.",
        TestHandleArguments,
    ),
    TestHandleSpec(
        "insp.ports",
        "inspection",
        "Проверить слушающие порты по данным самого хоста.",
        TestHandleArguments,
    ),
    TestHandleSpec("insp.volumes", "inspection", "Проверить подключённые тома.", TestHandleArguments),
    TestHandleSpec(
        "insp.scheduler",
        "inspection",
        "Проверить настройки системного планировщика.",
        TestHandleArguments,
    ),
    TestHandleSpec(
        "insp.backup_jobs",
        "inspection",
        "Проверить признаки заданий резервного копирования.",
        TestHandleArguments,
    ),
    TestHandleSpec(
        "insp.web_sites",
        "inspection",
        "Проверить сайты на этом хосте.",
        TestHandleArguments,
    ),
    TestHandleSpec(
        "insp.web_logs",
        "inspection",
        "Проверить журналы сайтов.",
        TestHandleArguments,
    ),
    TestHandleSpec(
        "insp.docker_containers",
        "inspection",
        "Проверить контейнеры хоста.",
        TestHandleArguments,
    ),
    TestHandleSpec(
        "insp.path_check",
        "inspection",
        "Проверить путь из описания инженера.",
        _PathArgs,
    ),
    TestHandleSpec(
        "insp.account_rights",
        "inspection",
        "Проверить доступ учётки подключения к источникам осмотра.",
        TestHandleArguments,
    ),
)


def available_test_handles(role: str, tags: Iterable[str] = ()) -> dict[str, TestHandleSpec]:
    """H01-compatible lookup function for the 36-handle test catalog."""
    if role == "inspector":
        return {h.name: h for h in TEST_H01_CATALOG if h.kind == "inspection"}
    if role not in {"local_agent", "local"}:
        return {}
    families = normalize_working_handle_families(tags)
    return {
        h.name: h
        for h in TEST_H01_CATALOG
        if h.kind in {"A", "B"} and h.name.partition(".")[0] in families
    }


class TestHandleCatalog:
    """HandleCatalogProtocol implementation over the 36-handle test catalog."""

    __test__ = False

    def schemas_for(
        self,
        role: RoleName,
        tags: Sequence[str] = (),
    ) -> tuple[dict[str, Any], ...]:
        handles = available_test_handles(role, tags)
        return tuple(handle.tool_schema() for handle in handles.values())


class RaiseloadServerRecord:
    """Simulates a SQLAlchemy U01 Server ORM row with deferred_raiseload=True on ssh_key."""

    def __init__(
        self,
        *,
        server_name: str,
        conn_ip: str,
        conn_user: str,
        short_desc: str,
        full_desc: str,
        tags: list[str],
        tags_short_desc: dict[str, str],
        tags_full_desc: dict[str, str],
        inspection_date: str = "2026-12-08",
    ) -> None:
        self.server_name = server_name
        self.conn_ip = conn_ip
        self.conn_user = conn_user
        self.short_desc = short_desc
        self.full_desc = full_desc
        self.tags = tags
        self.tags_short_desc = tags_short_desc
        self.tags_full_desc = tags_full_desc
        self.inspection_date = inspection_date

    @property
    def ssh_key(self) -> str:
        raise RuntimeError("deferred_raiseload: ssh_key must never be accessed by role projections")


def make_site_record() -> dict[str, Any]:
    """Synthetic site server (`host`, `web`) with unique canary markers for isolation tests."""
    return {
        "server-name": "NAME-SITE-A",
        "short-desc": "SHORT-SITE-A",
        "tags": ["host", "web"],
        "tags-short-desc": {"host": "TAG-SHORT-HOST-A", "web": "TAG-SHORT-WEB-A"},
        "full-desc": "FULL-SITE-A",
        "tags-full-desc": {"host": "TAG-FULL-HOST-A", "web": "TAG-FULL-WEB-A"},
        "conn-info": {
            "ip": "192.0.2.11",
            "user": "USER-SITE-A",
            "ssh_key": "SSH-KEY-SITE-A-SECRET",
        },
        "inspection_date": "DATE-SITE-A",
    }


def make_exchange_record() -> dict[str, Any]:
    """Synthetic exchange server (`host`, `docker`) with unique canary markers."""
    return {
        "server-name": "NAME-EXCHANGE-B",
        "short-desc": "SHORT-EXCHANGE-B",
        "tags": ["host", "docker"],
        "tags-short-desc": {"host": "TAG-SHORT-HOST-B", "docker": "TAG-SHORT-DOCKER-B"},
        "full-desc": "FULL-EXCHANGE-B",
        "tags-full-desc": {"host": "TAG-FULL-HOST-B", "docker": "TAG-FULL-DOCKER-B"},
        "conn-info": {
            "ip": "192.0.2.12",
            "user": "USER-EXCHANGE-B",
            "ssh_key": "SSH-KEY-EXCHANGE-B-SECRET",
        },
        "inspection_date": "DATE-EXCHANGE-B",
    }


def make_onboarding_form() -> dict[str, str]:
    """Synthetic onboarding form containing a secret SSH key canary."""
    return {
        "conn-ip": "192.0.2.33",
        "conn-user": "FORM-USER-C",
        "conn-ssh-key": "SSH-KEY-FORM-C-SECRET",
        "description": "FORM-DESC-C",
    }
