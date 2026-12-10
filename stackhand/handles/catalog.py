"""H01 & H06. Unified handle catalog, strict Pydantic schemas, and Russian model descriptions."""

from __future__ import annotations

import copy
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from types import MappingProxyType
from typing import Annotated, Any, Literal

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    StrictInt,
    StrictStr,
)
from pydantic.json_schema import DEFAULT_REF_TEMPLATE, GenerateJsonSchema, JsonSchemaMode

RoleName = Literal["local", "inspector", "orchestrator", "curator"]
LocalTagFamily = Literal["host", "web", "docker"]
TagFamily = Literal["host", "web", "docker", "universal"]
HandleKind = Literal["A", "B", "inspection"]

ResourceType = Literal["cpu", "mem", "gpu", "disk_io"]
ProfileStep = Literal["hour", "day"]
AuthResultFilter = Literal["all", "success", "failed"]
InventorySection = Literal["all", "hardware", "os", "packages"]

_ISO_DATETIME_RE = re.compile(
    r"\A\d{4}-\d{2}-\d{2}"
    r"[Tt ]\d{2}:\d{2}(?::\d{2}(?:\.\d{1,9})?)?"
    r"(?:[Zz]|[+-](?:[01]\d|2[0-3]):[0-5]\d)\Z"
)

_WEB_TAGS = frozenset({"web", "web/nginx", "web/apache"})
_DOCKER_TAGS = frozenset({"docker"})


def parse_iso_datetime(value: str) -> datetime:
    """Parse a strict ISO 8601 datetime string with an explicit timezone offset or Z."""
    if not isinstance(value, str):
        raise TypeError("Ожидается строка даты и времени ISO 8601 с часовым поясом.")
    if not _ISO_DATETIME_RE.fullmatch(value):
        raise ValueError("Ожидается дата и время ISO 8601 с часовым поясом (смещение ±HH:MM или Z).")
    normalized = value[:-1] + "Z" if value.endswith("z") else value
    try:
        parsed = datetime.fromisoformat(normalized)
    except ValueError as exc:
        raise ValueError(f"Некорректная календарная дата или время ISO 8601: {value!r}.") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError("В строке времени обязательно указание часового пояса.")
    return parsed


def _validate_iso_datetime_str(value: str) -> str:
    parse_iso_datetime(value)
    return value


def format_iso_datetime(value: datetime) -> str:
    """Format a timezone-aware datetime as ISO 8601, using Z for UTC offset 0."""
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("Для форматирования ISO 8601 требуется datetime с часовым поясом.")
    formatted = value.isoformat()
    if value.utcoffset() == timedelta(0) and formatted.endswith("+00:00"):
        return formatted[:-6] + "Z"
    return formatted


IsoDatetimeStr = Annotated[
    StrictStr,
    AfterValidator(_validate_iso_datetime_str),
    Field(json_schema_extra={"format": "date-time"}),
]
NonEmptyStr = Annotated[StrictStr, Field(min_length=1)]
PositiveInt = Annotated[StrictInt, Field(ge=1)]
HttpErrorStatus = Annotated[StrictInt, Field(ge=400, le=599)]
ThresholdPct = Annotated[float, Field(ge=0, le=100)]


def _inline_local_refs(
    node: Any,
    defs: Mapping[str, Any],
    seen: frozenset[str] = frozenset(),
) -> Any:
    """Recursively dereference local ``#/$defs/<Name>`` pointers while preserving sibling keys.

    Ollama v0.40.21 ``qwen3.5`` XML tool-call parsing inspects ``ToolProperty.Type`` and
    ``ToolProperty.AnyOf`` without resolving JSON Schema ``$ref`` pointers. Inlining all local
    ``$defs`` directly into ``Arguments.model_json_schema()`` keeps ``model_json_schema()`` and
    ``Handle.tool_schema()["function"]["parameters"]`` 100% identical and ``$ref``-free.
    """
    if isinstance(node, list):
        return [_inline_local_refs(item, defs, seen) for item in node]
    if not isinstance(node, dict):
        return node

    ref = node.get("$ref")
    if isinstance(ref, str) and ref.startswith("#/$defs/"):
        def_name = ref[len("#/$defs/") :]
        if def_name in defs and def_name not in seen:
            resolved = _inline_local_refs(
                copy.deepcopy(defs[def_name]),
                defs,
                seen | {def_name},
            )
            if isinstance(resolved, dict):
                merged = dict(resolved)
                for key, val in node.items():
                    if key == "$ref":
                        continue
                    merged[key] = _inline_local_refs(val, defs, seen)
                return merged

    out: dict[str, Any] = {}
    for key, val in node.items():
        if key == "$defs":
            continue
        out[key] = _inline_local_refs(val, defs, seen)
    return out


# Base strict argument model: no type coercion, no extra fields, no NaN/Inf.
# Kept docstring-free so Pydantic does not emit developer English into tool JSON Schemas.
class Arguments(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)

    @classmethod
    def model_json_schema(
        cls,
        by_alias: bool | None = None,
        ref_template: str = DEFAULT_REF_TEMPLATE,
        schema_generator: type[GenerateJsonSchema] = GenerateJsonSchema,
        mode: JsonSchemaMode = "validation",
        *,
        union_format: Literal["any_of", "primitive_type_array"] = "any_of",
    ) -> dict[str, Any]:
        raw = super().model_json_schema(
            by_alias=by_alias,
            ref_template=ref_template,
            schema_generator=schema_generator,
            mode=mode,
            union_format=union_format,
        )
        defs = raw.get("$defs")
        if not isinstance(defs, dict):
            return raw
        inlined = _inline_local_refs(raw, defs)
        assert isinstance(inlined, dict)
        return inlined


# Ordering (start < end) is intentionally NOT checked at schema level so that swapped
# or equal valid timestamps pass schema validation and produce handle-level
# invalid-param feedback per docs/canon/design/handle-argument-errors.md.
class Window(Arguments):
    """Полуинтервал [start, end) с датами ISO 8601 и часовым поясом (start включительно, end исключительно)."""

    start: IsoDatetimeStr = Field(
        description=(
            "Начало интервала включительно, строка ISO 8601 с часовым поясом "
            "(смещение ±HH:MM или Z). Обязательное поле. "
            'Пример: "2026-10-26T07:00:00Z" или "2026-10-26T10:00:00+03:00".'
        )
    )
    end: IsoDatetimeStr = Field(
        description=(
            "Конец интервала исключительно, строка ISO 8601 с часовым поясом "
            "(смещение ±HH:MM или Z); должен быть позже start. Обязательное поле. "
            'Пример: "2026-10-27T07:00:00Z" или "2026-10-27T10:00:00+03:00".'
        )
    )

    @property
    def start_dt(self) -> datetime:
        return parse_iso_datetime(self.start)

    @property
    def end_dt(self) -> datetime:
        return parse_iso_datetime(self.end)

    @property
    def start_utc(self) -> datetime:
        return self.start_dt.astimezone(UTC)

    @property
    def end_utc(self) -> datetime:
        return self.end_dt.astimezone(UTC)

    @classmethod
    def from_datetimes(cls, start: datetime, end: datetime) -> Window:
        return cls(start=format_iso_datetime(start), end=format_iso_datetime(end))


# ---------------------------------------------------------------------------
# Dedicated argument models with canonical Russian descriptions per handle
# ---------------------------------------------------------------------------

_WINDOW_24H_DESC = (
    "Обязательный временной интервал [start, end) с часовым поясом (start включительно, "
    "end исключительно). Если инженер не указал период, использовать последние 24 часа "
    'до момента запроса. Пример: {"start":"2026-10-26T07:00:00Z","end":"2026-10-27T07:00:00Z"}.'
)

_WINDOW_EXCERPT_DESC = (
    "Обязательный временной интервал [start, end) отбора строк журнала с часовым поясом. "
    "Если период не указан, использовать последний час до момента запроса либо уже выбранное "
    "окно предыдущего результата. "
    'Пример: {"start":"2026-10-27T06:00:00Z","end":"2026-10-27T07:00:00Z"}.'
)

_FILTER_DESC = (
    "Обязательная строка для буквального поиска подстроки в строке журнала (например, IP, "
    'часть URL или текст; пробелы значимы, например " 5"). Пустая строка "" выбирает все '
    "строки внутри окна с ограничением по max_lines и бюджету результата. "
    'Пример: "502" или "".'
)

_MAX_LINES_DESC = (
    "Обязательное строго положительное целое число (≥ 1) — максимальное количество "
    "возвращаемых строк выдержки (строковое число, дробное число и булево не допускаются). "
    "Пример: 50."
)


class LoadPeaksArgs(Arguments):
    resource: ResourceType = Field(
        description=(
            'Обязательный ресурс для поиска пиков: "cpu", "mem", "gpu" или "disk_io" '
            '(для "disk_io" оценивается процент занятости дискового устройства). '
            'Пример: "cpu".'
        )
    )
    threshold_pct: ThresholdPct = Field(
        description=(
            "Обязательный порог загрузки в процентах от 0 до 100 включительно (число JSON; "
            "отбираются интервалы строго выше порога). Пример: 80."
        )
    )
    window: Window = Field(description=_WINDOW_24H_DESC)


class LoadProfileArgs(Arguments):
    resource: ResourceType = Field(
        description=(
            'Обязательный ресурс для профиля нагрузки: "cpu", "mem", "gpu" или "disk_io" '
            '(единица — проценты загрузки; для "disk_io" — % занятости каждого устройства). '
            'Пример: "cpu".'
        )
    )
    window: Window = Field(
        description=(
            "Обязательный временной интервал [start, end) с часовым поясом. Без указанного "
            'периода для поиска спокойного окна или сравнения часов в разные дни брать '
            'последние 7 суток с шагом "hour"; для обычного ретроспективного обзора — '
            "последние 24 часа. При одинаковом смещении в start и end группировка идёт по нему, "
            'при разных смещениях или Z — по UTC. '
            'Пример: {"start":"2026-10-26T00:00:00+03:00","end":"2026-10-27T00:00:00+03:00"}.'
        )
    )
    step: ProfileStep = Field(
        description=(
            'Обязательный шаг группировки профиля: "hour" (по часам суток, например для '
            'почасовой истории CPU за сутки или сравнения часов) или "day" (по календарным дням). '
            'Пример: "hour".'
        )
    )


class VolumesUsageArgs(Arguments):
    window: Window = Field(
        description=(
            "Обязательный временной интервал [start, end) с часовым поясом для оценки "
            "роста и прогноза заполнения томов (в байтах и процентах). Без указанного периода "
            "брать от известного начала наблюдений до момента запроса; если начало недоступно "
            "в контексте — последние 14 суток. "
            'Пример: {"start":"2026-10-13T07:00:00Z","end":"2026-10-27T07:00:00Z"}.'
        )
    )


class ProcessTopArgs(Arguments):
    resource: ResourceType = Field(
        description=(
            'Обязательная метрика ранжирования процессов: "cpu" (%), "mem" (среднее RSS в '
            'байтах), "gpu" (%) или "disk_io" (скорость чтения и записи в байт/с). '
            'Пример: "cpu".'
        )
    )
    window: Window = Field(description=_WINDOW_24H_DESC)


class Window24hArgs(Arguments):
    window: Window = Field(description=_WINDOW_24H_DESC)


class AuthEventsArgs(Arguments):
    window: Window = Field(description=_WINDOW_24H_DESC)
    result: AuthResultFilter = Field(
        description=(
            'Обязательный фильтр исходов аутентификации: "all" (все попытки, для общего обзора), '
            '"success" (успешные входы с именем, адресом и способом) или "failed" (счётчики '
            'отказов по адресу и имени). Пример: "all".'
        )
    )


class SchedJobsArgs(Arguments):
    window: Window = Field(
        description=(
            "Обязательный временной интервал [start, end) журнала фактических запусков "
            "с часовым поясом. Если период не указан, использовать последние 7 суток до момента "
            'запроса. Пример: {"start":"2026-10-20T07:00:00Z","end":"2026-10-27T07:00:00Z"}.'
        )
    )
    job: NonEmptyStr | None = Field(
        default=None,
        description=(
            "Необязательное непустое имя задания планировщика для фильтрации. "
            "Пропуск или null означает все наблюдаемые задания выбранного сервера. "
            'Пример: "backup_1c".'
        ),
    )


class BackupFilesArgs(Arguments):
    path: NonEmptyStr | None = Field(
        default=None,
        description=(
            "Необязательный непустой путь к каталогу резервных копий на выбранном сервере. "
            "Пропуск или null использует каталоги резервных копий из паспорта сервера. "
            'Пример: "/backup/pg".'
        ),
    )


class LogErrorsArgs(Arguments):
    window: Window | None = Field(
        default=None,
        description=(
            "Необязательный временной интервал [start, end) с часовым поясом. "
            "Пропуск или null означает последние 24 часа до момента запроса. "
            'Пример: {"start":"2026-10-26T07:00:00Z","end":"2026-10-27T07:00:00Z"}.'
        ),
    )
    unit: NonEmptyStr | None = Field(
        default=None,
        description=(
            "Необязательное непустое имя системной службы для фильтрации ошибок. "
            "Пропуск или null означает сводку по всем наблюдаемым службам. "
            'Пример: "billing.service".'
        ),
    )


class NowInventoryArgs(Arguments):
    section: InventorySection = Field(
        description=(
            'Обязательный раздел инвентаризации: "all" (общий обзор), "hardware" '
            '(CPU, память, GPU, диски), "os" (ОС и ядро) или "packages" (установленные пакеты). '
            'Пример: "hardware".'
        )
    )


class PathSizeArgs(Arguments):
    path: NonEmptyStr = Field(
        description=(
            "Обязательный непустой путь к каталогу на выбранном сервере для измерения "
            'текущего размера в байтах и крупнейших файлов. Пример: "/var/backups/pg".'
        )
    )


class HostLogExcerptArgs(Arguments):
    filter: StrictStr = Field(description=_FILTER_DESC)
    window: Window = Field(description=_WINDOW_EXCERPT_DESC)
    max_lines: PositiveInt = Field(description=_MAX_LINES_DESC)
    path: NonEmptyStr = Field(
        description=(
            "Обязательный непустой путь к читаемому файлу журнала с временными метками "
            'на выбранном сервере. Пример: "/var/log/syslog".'
        )
    )


class WebErrorsArgs(Arguments):
    window: Window = Field(description=_WINDOW_24H_DESC)
    status: HttpErrorStatus | None = Field(
        default=None,
        description=(
            "Необязательный точный целый HTTP-код ошибки от 400 до 599 включительно "
            "(строки вроде \"502\" или \"5xx\", дробные и булевы не допускаются). "
            "Пропуск или null возвращает все наблюдавшиеся коды ошибок; для класса 5xx "
            "опустить status и взять коды 500–599 из сводки. Пример: 502."
        ),
    )


class WebAccessExcerptArgs(Arguments):
    filter: StrictStr = Field(description=_FILTER_DESC)
    window: Window = Field(description=_WINDOW_EXCERPT_DESC)
    max_lines: PositiveInt = Field(description=_MAX_LINES_DESC)


class WebCertExpiryArgs(Arguments):
    site: NonEmptyStr | None = Field(
        default=None,
        description=(
            "Необязательный непустой идентификатор настроенного HTTPS-сайта выбранного "
            "сервера. Пропуск или null проверяет все настроенные HTTPS-сайты сервера. "
            'Пример: "portal".'
        ),
    )
    as_of: IsoDatetimeStr | None = Field(
        default=None,
        description=(
            "Необязательное время расчёта остатка срока сертификата (строка ISO 8601 "
            "с часовым поясом). Пропуск или null использует момент наблюдения сертификата "
            '(observed_at). Пример: "2026-12-08T12:00:00Z".'
        ),
    )


class DockerLogExcerptArgs(Arguments):
    filter: StrictStr = Field(description=_FILTER_DESC)
    window: Window = Field(description=_WINDOW_EXCERPT_DESC)
    max_lines: PositiveInt = Field(description=_MAX_LINES_DESC)
    container: NonEmptyStr = Field(
        description=(
            "Обязательное непустое имя или идентификатор одного контейнера Docker "
            'на выбранном сервере. Пример: "acc-api".'
        )
    )


class InspectPathCheckArgs(Arguments):
    path: NonEmptyStr = Field(
        description=(
            "Обязательный непустой путь из описания инженера на осматриваемом сервере "
            'для проверки наличия, вида объекта, размера и свежих файлов. Пример: "/backup/pg".'
        )
    )


# ---------------------------------------------------------------------------
# Catalog entry definition
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Handle:
    """Single canonical catalog entry driving JSON Schema, runtime validation, and eval."""

    name: str
    role: RoleName
    tag_family: TagFamily
    kind: HandleKind
    description: str
    arguments: type[Arguments]
    source: str
    result: str
    default_window: str | None = None
    example_arguments: dict[str, JsonValue] = field(default_factory=dict, hash=False)
    timeout_s: int = 30

    def __post_init__(self) -> None:
        if not self.name.strip():
            raise ValueError("Имя ручки не может быть пустым.")
        if not self.description.strip():
            raise ValueError(f"Описание ручки {self.name!r} не может быть пустым.")
        if not self.source.strip():
            raise ValueError(f"Предусловие источника {self.name!r} не может быть пустым.")
        if not self.result.strip():
            raise ValueError(f"Форма результата {self.name!r} не может быть пустой.")
        if self.timeout_s <= 0:
            raise ValueError(f"Таймаут ручки {self.name!r} должен быть положительным.")
        # Guarantee at import time that every example matches its Pydantic schema
        # and does not share mutable dict references across catalog entries.
        object.__setattr__(self, "example_arguments", copy.deepcopy(self.example_arguments))
        self.arguments.model_validate(self.example_arguments)

    def tool_schema(self) -> dict[str, Any]:
        """Return the native function-calling tool schema passed to the inference client."""
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.arguments.model_json_schema(),
            },
        }


# ---------------------------------------------------------------------------
# Canonical 36-handle catalog (14 A + 10 B + 12 inspection)
# ---------------------------------------------------------------------------

_EX_WIN_24H: dict[str, JsonValue] = {
    "start": "2026-10-26T07:00:00Z",
    "end": "2026-10-27T07:00:00Z",
}
_EX_WIN_7D: dict[str, JsonValue] = {
    "start": "2026-10-20T07:00:00Z",
    "end": "2026-10-27T07:00:00Z",
}
_EX_WIN_14D: dict[str, JsonValue] = {
    "start": "2026-10-13T07:00:00Z",
    "end": "2026-10-27T07:00:00Z",
}
_EX_WIN_1H: dict[str, JsonValue] = {
    "start": "2026-10-27T06:00:00Z",
    "end": "2026-10-27T07:00:00Z",
}

CATALOG: tuple[Handle, ...] = (
    # ---------------- Local · host · Type A (10) ----------------
    Handle(
        name="host.load_peaks",
        role="local",
        tag_family="host",
        kind="A",
        description=(
            "Найти интервалы превышения заданного процента загрузки ресурса за исторический "
            "период. Показать нагрузку (в %; для disk_io — % занятости устройства), нагрузку "
            "остальных наблюдавшихся ресурсов и наиболее активные процессы в тех же интервалах, "
            "насколько позволяют замеры. Окно по умолчанию — последние 24 часа."
        ),
        arguments=LoadPeaksArgs,
        source="История метрик выбранного ресурса; для процессов нужны их замеры.",
        result=(
            "отрезки выше порога, средняя и пиковая нагрузка выбранного ресурса (для disk_io — "
            "% занятости устройства), нагрузка остальных наблюдавшихся ресурсов и наиболее "
            "активные процессы за те же отрезки"
        ),
        default_window="Последние 24 часа для обычного ретроспективного обзора.",
        example_arguments={"resource": "cpu", "threshold_pct": 80, "window": _EX_WIN_24H},
    ),
    Handle(
        name="host.load_profile",
        role="local",
        tag_family="host",
        kind="A",
        description=(
            "Сравнить историческую нагрузку ресурса (в %; для disk_io — % занятости каждого "
            'устройства) по часам суток (step="hour") или по дням (step="day") за выбранный '
            "период. Показать среднее, p95, максимум и спокойные или загруженные окна. "
            'Для почасовой истории CPU использовать resource="cpu" и step="hour", а не разовый '
            "замер host.now_resources({}). Окно по умолчанию — последние 7 суток с шагом hour "
            "для поиска регулярного спокойного окна и сравнения часов в разные дни, либо "
            "последние 24 часа для обычного ретроспективного обзора."
        ),
        arguments=LoadProfileArgs,
        source="История метрик выбранного ресурса.",
        result=(
            "по часам суток или дням — среднее, p95 и максимум (для disk_io — % занятости "
            "каждого устройства), наиболее спокойные и загруженные окна"
        ),
        default_window=(
            "Последние 7 суток с шагом hour для сравнения часов в разные дни; "
            "последние 24 часа для обычного ретроспективного обзора."
        ),
        example_arguments={
            "resource": "cpu",
            "window": {
                "start": "2026-10-26T00:00:00+03:00",
                "end": "2026-10-27T00:00:00+03:00",
            },
            "step": "hour",
        },
    ),
    Handle(
        name="host.volumes_usage",
        role="local",
        tag_family="host",
        kind="A",
        description=(
            "Посмотреть занятое и свободное место по томам (в байтах и %) и его изменение "
            "(рост в байт/сут) за исторический период. Срок заполнения оценивать только при "
            "достаточной истории роста. Окно по умолчанию — от известного начала наблюдений "
            "до момента запроса либо последние 14 суток."
        ),
        arguments=VolumesUsageArgs,
        source="Снимки ёмкости томов с метками времени.",
        result=(
            "ёмкость, занято, свободно (байты), доля (%), рост (байт/сут), "
            "прогноз при достаточной истории"
        ),
        default_window="От известного начала наблюдений до момента запроса либо последние 14 суток.",
        example_arguments={"window": _EX_WIN_14D},
    ),
    Handle(
        name="host.dir_sizes",
        role="local",
        tag_family="host",
        kind="A",
        description=(
            "Найти крупнейшие каталоги по последнему сохранённому датированному снимку "
            "(размер в байтах). Учитывать дату снимка (observed_at или интервал сбора). "
            "Аргументы отсутствуют — передавать пустой объект {}."
        ),
        arguments=Arguments,
        source="Датированный снимок размеров каталогов.",
        result="время снимка, крупнейшие каталоги по убыванию измеренного размера в байтах",
        default_window="Без window — используется последний датированный снимок.",
        example_arguments={},
    ),
    Handle(
        name="host.process_top",
        role="local",
        tag_family="host",
        kind="A",
        description=(
            "Найти процессы, потреблявшие больше всего выбранного ресурса за период, "
            "по записанным замерам процессов. Для cpu и gpu сравниваются проценты, для mem — "
            "среднее RSS в байтах, для disk_io — скорость чтения и записи в байт/с (в отличие "
            "от процентов занятости устройств в load_peaks и load_profile). "
            "Окно по умолчанию — последние 24 часа."
        ),
        arguments=ProcessTopArgs,
        source="Замеры процессов с выбранной метрикой.",
        result=(
            "процессы и значения выбранной метрики. Для disk_io — байт/с чтения и записи "
            "вместе по приращениям счётчиков каждого процесса"
        ),
        default_window="Последние 24 часа для обычного ретроспективного обзора.",
        example_arguments={"resource": "cpu", "window": _EX_WIN_24H},
    ),
    Handle(
        name="host.service_events",
        role="local",
        tag_family="host",
        kind="A",
        description=(
            "Показать зарегистрированные падения, перезапуски и смены состояния служб "
            "за исторический период. Окно по умолчанию — последние 24 часа."
        ),
        arguments=Window24hArgs,
        source="События служб с временем и состоянием.",
        result="служба, время, переход, число перезапусков",
        default_window="Последние 24 часа для обычного ретроспективного обзора.",
        example_arguments={"window": _EX_WIN_24H},
    ),
    Handle(
        name="host.auth_events",
        role="local",
        tag_family="host",
        kind="A",
        description=(
            "Показать зарегистрированные фактические входы в ОС и счётчики отказов за период "
            '(выбрать "all", "success" или "failed"). Не заменяет host.ssh_access для проверки '
            "текущего права входа. Окно по умолчанию — последние 24 часа."
        ),
        arguments=AuthEventsArgs,
        source="Доступные события аутентификации хоста.",
        result=(
            "для успешного входа — имя пользователя, адрес и способ, "
            "для отказов — счётчики по адресу и имени"
        ),
        default_window="Последние 24 часа для обычного ретроспективного обзора.",
        example_arguments={"window": _EX_WIN_24H, "result": "all"},
    ),
    Handle(
        name="host.sched_jobs",
        role="local",
        tag_family="host",
        kind="A",
        description=(
            "Сопоставить расписание на дату его снимка с журналом фактических запусков за "
            "отдельный период, их длительностью и исходом. При известном задании отобрать его "
            "по имени job (пропуск или null — все наблюдаемые задания). "
            "Окно по умолчанию — последние 7 суток."
        ),
        arguments=SchedJobsArgs,
        source="Расписание и журнал фактических запусков.",
        result=(
            "расписание с датой его снимка внутри data. period задаёт окно журнала запусков "
            "с их датами, длительностью, кодом завершения и видимой выдержкой"
        ),
        default_window="Последние 7 суток; явно заданная ночь или дата задаёт свои границы.",
        example_arguments={"window": _EX_WIN_7D, "job": None},
    ),
    Handle(
        name="host.backup_files",
        role="local",
        tag_family="host",
        kind="A",
        description=(
            "Проверить, какие файлы резервных копий были в каталоге на дату последнего "
            "датированного снимка, их время изменения и размер в байтах. Без path (пропуск или "
            "null) использовать каталоги бэкапа из паспорта сервера. По единственному снимку "
            "нельзя установить ежедневность появления файлов. Аргумент window не предусмотрен."
        ),
        arguments=BackupFilesArgs,
        source="Последний доступный снимок файлов в каталогах резервных копий.",
        result=(
            "каталог, дата снимка, время изменения и размер файлов в байтах. "
            "По одному снимку появление файла каждую ночь установить нельзя"
        ),
        default_window="Без window — используется последний датированный снимок каталога.",
        example_arguments={"path": "/backup/pg"},
    ),
    Handle(
        name="host.log_errors",
        role="local",
        tag_family="host",
        kind="A",
        description=(
            "Свести зарегистрированные ошибки системного журнала (приоритеты 0–3) по службам "
            "и приоритетам за окно с указанием покрытия истории. Окно window необязательно "
            "(пропуск или null — последние 24 часа); служба unit необязательна (пропуск или "
            "null — все наблюдаемые службы). Отличается от выдержки строк host.log_excerpt."
        ),
        arguments=LogErrorsArgs,
        source="События системного журнала с приоритетом 0–3 и известным покрытием.",
        result="счётчики по службе и приоритету, время первой и последней ошибок, период и ограничения",
        default_window="Последние 24 часа при пропуске или null в window.",
        example_arguments={"window": _EX_WIN_24H, "unit": "billing.service"},
    ),
    # ---------------- Local · host · Type B (5) ----------------
    Handle(
        name="host.now_resources",
        role="local",
        tag_family="host",
        kind="B",
        description=(
            "Узнать текущую загрузку CPU и памяти (в %) и наиболее активные процессы по "
            "разовому измерению на момент вызова (observed_at). Используется для вопроса "
            "«что грузит CPU сейчас?», а не для почасовой истории (для истории за период "
            "есть host.load_profile). Аргументы отсутствуют — передавать пустой объект {}."
        ),
        arguments=Arguments,
        source="Доступные счётчики ОС и текущие процессы.",
        result="загрузка CPU и памяти (%), наиболее активные процессы",
        default_window="Разовое измерение на момент вызова (observed_at), без window.",
        example_arguments={},
    ),
    Handle(
        name="host.now_inventory",
        role="local",
        tag_family="host",
        kind="B",
        description=(
            "Получить текущую инвентаризацию ОС, оборудования или установленных пакетов в "
            'выбранном разделе ("all", "hardware", "os" или "packages") на момент вызова '
            "(observed_at). Подходит для проверки наличия GPU."
        ),
        arguments=NowInventoryArgs,
        source="Инвентарные данные ОС по выбранному разделу.",
        result="ОС, CPU, память, GPU, диски или пакеты",
        default_window="Разовое измерение на момент вызова (observed_at), без window.",
        example_arguments={"section": "hardware"},
    ),
    Handle(
        name="host.path_size",
        role="local",
        tag_family="host",
        kind="B",
        description=(
            "Измерить сейчас (observed_at) размер указанного каталога в байтах и показать "
            "крупнейшие файлы в нём."
        ),
        arguments=PathSizeArgs,
        source="Указанный каталог доступен на выбранном хосте.",
        result="путь, размер в байтах и крупнейшие файлы",
        default_window="Разовое измерение на момент вызова (observed_at), без window.",
        example_arguments={"path": "/var/backups/pg"},
    ),
    Handle(
        name="host.log_excerpt",
        role="local",
        tag_family="host",
        kind="B",
        description=(
            "Прочитать ограниченное число строк (max_lines) указанного файла журнала (path) "
            "за окно отбора (window) по буквальному фильтру (filter). Учитывать момент чтения "
            "(observed_at) и признак усечения (truncated). Окно по умолчанию — последний час."
        ),
        arguments=HostLogExcerptArgs,
        source="Известный читаемый журнал с временными метками.",
        result="строки за окно, момент чтения, признак усечения",
        default_window="Последний час (либо выбранное окно предыдущего результата).",
        example_arguments={
            "filter": "ERROR",
            "window": _EX_WIN_1H,
            "max_lines": 50,
            "path": "/var/log/syslog",
        },
    ),
    Handle(
        name="host.ssh_access",
        role="local",
        tag_family="host",
        kind="B",
        description=(
            "Определить на момент наблюдения (observed_at), какие местные учётные записи ОС "
            "допущены применимой политикой SSH и имеют наблюдаемый способ входа (включая тех, "
            "кто ещё не входил). Описать границы проверенного контекста. Отличается от истории "
            "входов host.auth_events. Аргументы отсутствуют — передавать пустой объект {}."
        ),
        arguments=Arguments,
        source=(
            "Наблюдаемое состояние локальной учётки, применимая политика SSH и доступный "
            "способ аутентификации."
        ),
        result="учётка, оценка допуска и её основание, момент наблюдения",
        default_window="Разовое наблюдение на момент вызова (observed_at), без window.",
        example_arguments={},
    ),
    # ---------------- Local · web · Type A (2) ----------------
    Handle(
        name="web.errors",
        role="local",
        tag_family="web",
        kind="A",
        description=(
            "Посчитать наблюдавшиеся ошибки HTTP за период по настроенным сайтам сервера. "
            "Считать только ответы с наблюдаемым HTTP-кодом. Параметр status (целое 400–599) "
            "необязателен: пропуск или null охватывает все коды ошибок (для 5xx опустить status "
            "и взять 500–599 из сводки). Параметра site нет — берутся настроенные сайты сервера. "
            "Окно по умолчанию — последние 24 часа."
        ),
        arguments=WebErrorsArgs,
        source="Поток ошибок настроенного сайта.",
        result=(
            "число ошибок по сайту и наблюдавшемуся коду HTTP, первая и последняя наблюдённые "
            "ошибки, границы охвата. Частые URL выводятся при наличии URL в источнике"
        ),
        default_window="Последние 24 часа для обычного ретроспективного обзора.",
        example_arguments={"window": _EX_WIN_24H, "status": 502},
    ),
    Handle(
        name="web.probes",
        role="local",
        tag_family="web",
        kind="A",
        description=(
            "Оценить доступность настроенных целей раздельно за период по записанным пробам. "
            "Показать долю успешных проверок, время ответа и наблюдавшиеся провалы. "
            "Параметра site нет — берутся настроенные цели сервера. "
            "Окно по умолчанию — последние 24 часа."
        ),
        arguments=Window24hArgs,
        source="История проб настроенных целей.",
        result="доля успешных проб, задержка и интервалы провалов отдельно по каждой цели",
        default_window="Последние 24 часа для обычного ретроспективного обзора.",
        example_arguments={"window": _EX_WIN_24H},
    ),
    # ---------------- Local · web · Type B (3) ----------------
    Handle(
        name="web.now_probe",
        role="local",
        tag_family="web",
        kind="B",
        description=(
            "Проверить доступность настроенных целей выбранного сервера сейчас (observed_at), "
            "отдельно для каждой. Назвать момент проверки, задержку и полученный HTTP-код при "
            "наличии. Параметра site нет; аргументы отсутствуют — передавать пустой объект {}."
        ),
        arguments=Arguments,
        source="Настроенные цели выбранного сервера.",
        result=(
            "результат и задержка отдельно по каждой цели, HTTP-код при получении ответа. "
            "Измеренный отказ цели — результат пробы. Невозможность выполнить саму операцию — "
            "ошибка ручки"
        ),
        default_window="Разовая проверка на момент вызова (observed_at), без window.",
        example_arguments={},
    ),
    Handle(
        name="web.access_excerpt",
        role="local",
        tag_family="web",
        kind="B",
        description=(
            "Прочитать за окно (window) по буквальному фильтру (filter) ограниченную выборку "
            "(max_lines) из настроенных журналов обращений с привязкой к сайту и источнику "
            "на момент чтения (observed_at). Подходит для проверки конкретного адреса, URL или "
            "зарегистрированных кодов. Параметра site нет. Окно по умолчанию — последний час."
        ),
        arguments=WebAccessExcerptArgs,
        source="Доступные журналы обращений настроенных сайтов.",
        result="строки по фильтру с привязкой к сайту и журналу, момент чтения, признак усечения",
        default_window="Последний час (либо выбранное окно предыдущего результата).",
        example_arguments={"filter": " 5", "window": _EX_WIN_1H, "max_lines": 50},
    ),
    Handle(
        name="web.cert_expiry",
        role="local",
        tag_family="web",
        kind="B",
        description=(
            "Узнать срок действия наблюдаемого листового сертификата настроенного HTTPS-сайта "
            "(остаток в секундах и целых сутках с округлением вниз, статус validity и момент "
            "наблюдения observed_at). Параметр site необязателен (пропуск или null — все "
            "настроенные HTTPS-сайты сервера); параметр as_of необязателен (пропуск или null — "
            "расчёт на момент наблюдения)."
        ),
        arguments=WebCertExpiryArgs,
        source="Листовой сертификат настроенного HTTPS-сайта.",
        result="срок действия, момент расчёта, остаток в секундах и днях, момент наблюдения",
        default_window="Разовое наблюдение сертификата (observed_at); расчёт относительно as_of.",
        example_arguments={"site": "portal", "as_of": "2026-12-08T12:00:00Z"},
    ),
    # ---------------- Local · docker · Type A (2) ----------------
    Handle(
        name="docker.container_events",
        role="local",
        tag_family="docker",
        kind="A",
        description=(
            "Показать зарегистрированные события контейнеров за исторический период, "
            "включая остановки и подтверждённые перезапуски. Окно по умолчанию — последние 24 часа."
        ),
        arguments=Window24hArgs,
        source="История событий Docker.",
        result="контейнер, событие, время, число перезапусков",
        default_window="Последние 24 часа для обычного ретроспективного обзора.",
        example_arguments={"window": _EX_WIN_24H},
    ),
    Handle(
        name="docker.container_resources",
        role="local",
        tag_family="docker",
        kind="A",
        description=(
            "Сравнить потребление ресурсов контейнерами по сохранённым замерам за период "
            "с указанием метрики, значения и единиц. Окно по умолчанию — последние 24 часа."
        ),
        arguments=Window24hArgs,
        source="Замеры ресурсов контейнеров.",
        result="контейнер, метрика, значение и единицы",
        default_window="Последние 24 часа для обычного ретроспективного обзора.",
        example_arguments={"window": _EX_WIN_24H},
    ),
    # ---------------- Local · docker · Type B (2) ----------------
    Handle(
        name="docker.now_containers",
        role="local",
        tag_family="docker",
        kind="B",
        description=(
            "Получить перечень контейнеров, их образы и наблюдаемое состояние на момент чтения "
            "(observed_at). Аргументы отсутствуют — передавать пустой объект {}."
        ),
        arguments=Arguments,
        source="Доступен источник состояния Docker.",
        result="контейнер, образ, наблюдаемое состояние",
        default_window="Разовое наблюдение на момент вызова (observed_at), без window.",
        example_arguments={},
    ),
    Handle(
        name="docker.log_excerpt",
        role="local",
        tag_family="docker",
        kind="B",
        description=(
            "Прочитать ограниченную выборку строк (max_lines) журнала указанного контейнера "
            "(container) за окно (window) по буквальному фильтру (filter) на момент чтения "
            "(observed_at). Окно по умолчанию — последний час."
        ),
        arguments=DockerLogExcerptArgs,
        source="Известный контейнер и доступный журнал.",
        result="строки за окно, момент чтения, признак усечения",
        default_window="Последний час (либо выбранное окно предыдущего результата).",
        example_arguments={
            "filter": "timeout",
            "window": _EX_WIN_1H,
            "max_lines": 50,
            "container": "acc-api",
        },
    ),
    # ---------------- Inspector · inspection (12) ----------------
    Handle(
        name="insp.hardware",
        role="inspector",
        tag_family="host",
        kind="inspection",
        description=(
            "Проверить оборудование кандидата на момент осмотра (observed_at) — CPU, память, "
            "GPU, диски и наблюдаемые признаки виртуализации. Аргументы отсутствуют — {}."
        ),
        arguments=Arguments,
        source="Инвентаризация ОС.",
        result="CPU, память, GPU, диски, признаки виртуализации",
        default_window="Разовый осмотр на момент вызова (observed_at), без window.",
        example_arguments={},
    ),
    Handle(
        name="insp.os_packages",
        role="inspector",
        tag_family="host",
        kind="inspection",
        description=(
            "Определить установленную ОС, ядро и категории видимых пакетов по инвентаризации "
            "кандидата на момент осмотра (observed_at), включая признаки неподдерживаемого ПО "
            "(1С, СУБД). Аргументы отсутствуют — {}."
        ),
        arguments=Arguments,
        source="Сведения ОС и пакетного менеджера.",
        result="ОС, ядро, группы пакетов",
        default_window="Разовый осмотр на момент вызова (observed_at), без window.",
        example_arguments={},
    ),
    Handle(
        name="insp.services_processes",
        role="inspector",
        tag_family="host",
        kind="inspection",
        description=(
            "Посмотреть работающие службы и процессы кандидата на момент осмотра (observed_at) "
            "для проверки его описания. Аргументы отсутствуют — {}."
        ),
        arguments=Arguments,
        source="Состояния служб и процессов ОС.",
        result="обнаруженные службы и процессы",
        default_window="Разовый осмотр на момент вызова (observed_at), без window.",
        example_arguments={},
    ),
    Handle(
        name="insp.ports",
        role="inspector",
        tag_family="host",
        kind="inspection",
        description=(
            "Посмотреть локально слушающие порты и привязанные службы на момент осмотра "
            "(observed_at), где они видны учётке. Аргументы отсутствуют — {}."
        ),
        arguments=Arguments,
        source="Локальные сведения ОС.",
        result="локальные слушающие порты и службы, если видны",
        default_window="Разовый осмотр на момент вызова (observed_at), без window.",
        example_arguments={},
    ),
    Handle(
        name="insp.volumes",
        role="inspector",
        tag_family="host",
        kind="inspection",
        description=(
            "Найти тома, точки монтирования, ёмкость и сетевые тома кандидата на момент осмотра "
            "(observed_at). Аргументы отсутствуют — {}."
        ),
        arguments=Arguments,
        source="Таблица томов и монтирования.",
        result="том, точка монтирования, ёмкость, сетевой том",
        default_window="Разовый осмотр на момент вызова (observed_at), без window.",
        example_arguments={},
    ),
    Handle(
        name="insp.scheduler",
        role="inspector",
        tag_family="host",
        kind="inspection",
        description=(
            "Посмотреть определения заданий планировщика и их расписание на момент осмотра "
            "(observed_at). Аргументы отсутствуют — {}."
        ),
        arguments=Arguments,
        source="Настройки системного планировщика.",
        result="название задания, расписание, назначение",
        default_window="Разовый осмотр на момент вызова (observed_at), без window.",
        example_arguments={},
    ),
    Handle(
        name="insp.backup_jobs",
        role="inspector",
        tag_family="host",
        kind="inspection",
        description=(
            "Найти описания заданий резервного копирования и настроенные целевые каталоги или "
            "репозитории на момент осмотра (observed_at). Аргументы отсутствуют — {}."
        ),
        arguments=Arguments,
        source="Доступные описания заданий.",
        result="задание, расписание, целевой каталог или репозиторий",
        default_window="Разовый осмотр на момент вызова (observed_at), без window.",
        example_arguments={},
    ),
    Handle(
        name="insp.web_sites",
        role="inspector",
        tag_family="web",
        kind="inspection",
        description=(
            "Проверить настроенные сайты, домены, корни и ссылки на сертификаты в доступной "
            "конфигурации веб-сервера на момент осмотра (observed_at). Аргументы отсутствуют — {}."
        ),
        arguments=Arguments,
        source="Доступная конфигурация веб-сервера.",
        result="домены, корни сайтов, ссылки на сертификаты",
        default_window="Разовый осмотр на момент вызова (observed_at), без window.",
        example_arguments={},
    ),
    Handle(
        name="insp.web_logs",
        role="inspector",
        tag_family="web",
        kind="inspection",
        description=(
            "Определить пути журналов сайта, их назначение и время обновления на момент осмотра "
            "(observed_at). Аргументы отсутствуют — {}."
        ),
        arguments=Arguments,
        source="Пути из конфигурации и метаданные журналов.",
        result="путь, вид журнала, время обновления",
        default_window="Разовый осмотр на момент вызова (observed_at), без window.",
        example_arguments={},
    ),
    Handle(
        name="insp.docker_containers",
        role="inspector",
        tag_family="docker",
        kind="inspection",
        description=(
            "Проверить присутствующие контейнеры, образы и тома, а также видимые привязки "
            "устройств (в том числе GPU) на момент осмотра (observed_at). Аргументы отсутствуют — {}."
        ),
        arguments=Arguments,
        source="Доступный источник Docker.",
        result="контейнеры, образы, тома, устройства GPU",
        default_window="Разовый осмотр на момент вызова (observed_at), без window.",
        example_arguments={},
    ),
    Handle(
        name="insp.path_check",
        role="inspector",
        tag_family="universal",
        kind="inspection",
        description=(
            "Проверить указанный в описании путь (path) на кандидате на момент осмотра "
            "(observed_at). Указать его наличие, вид, размер и доступные факты о содержимом. "
            "Подтверждённое отсутствие пути — результат осмотра, запрет чтения — ограничение."
        ),
        arguments=InspectPathCheckArgs,
        source="Указанный путь и права учётки.",
        result=(
            "наличие, вид, размер, свежие файлы. Подтверждённое отсутствие пути — результат "
            "осмотра, запрет чтения — ограничение доступа"
        ),
        default_window="Разовый осмотр на момент вызова (observed_at), без window.",
        example_arguments={"path": "/backup/pg"},
    ),
    Handle(
        name="insp.account_rights",
        role="inspector",
        tag_family="universal",
        kind="inspection",
        description=(
            "Проверить права учётки подключения на относящиеся к осмотру и тулкиту действия "
            "на момент осмотра (observed_at). Отразить наблюдаемые ограничения. "
            "Аргументы отсутствуют — {}."
        ),
        arguments=Arguments,
        source="Учётка подключения на выбранном хосте.",
        result="проверенная операция и доступность",
        default_window="Разовый осмотр на момент вызова (observed_at), без window.",
        example_arguments={},
    ),
)

HANDLES_BY_NAME: Mapping[str, Handle] = MappingProxyType({h.name: h for h in CATALOG})


def normalize_tags(tags: Iterable[str] = ()) -> frozenset[LocalTagFamily]:
    """Resolve raw server tags to supported minimum local handle families.

    ``host`` is always active for every added Linux server. ``web``, ``web/nginx``,
    and ``web/apache`` enable ``web``; ``docker`` enables ``docker``. Unsupported
    and unknown tags add nothing.
    """
    families: set[LocalTagFamily] = {"host"}
    for tag in tags:
        if tag in _WEB_TAGS:
            families.add("web")
        elif tag in _DOCKER_TAGS:
            families.add("docker")
    return frozenset(families)


def available(role: RoleName | str, tags: Iterable[str] = ()) -> dict[str, Handle]:
    """Return the exact handle mapping permitted for ``role`` and server ``tags``.

    The same lookup feeds native tool schema binding, runtime dispatch, and eval.
    """
    if role == "inspector":
        return {h.name: h for h in CATALOG if h.role == "inspector"}
    if role != "local":
        return {}
    families = normalize_tags(tags)
    return {h.name: h for h in CATALOG if h.role == "local" and h.tag_family in families}


def get_handle(name: str) -> Handle:
    """Return a handle definition by exact name or raise KeyError."""
    return HANDLES_BY_NAME[name]
