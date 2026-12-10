"""Contract-faithful local fixtures and mock HTTP wire harness for Group I tests.

These fixtures model A02 role inputs, H01 native tool schemas, H02 observation/error
envelopes, and an A03 receiver double without importing sibling group implementations.
"""

from __future__ import annotations

import copy
import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

import httpx
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage

from stackhand.inference import (
    RAW_TOOL_CALLS_KEY,
    REASONING_CONTENT_KEY,
    ModelInput,
)

# Isolation sentinels that must NEVER leak into serialized inputs of unauthorized roles.
SSH_KEY_MARKER = "-----BEGIN OPENSSH PRIVATE KEY-----STACKHAND-SECRET-KEY-9001-----"
CLOSED_CHAT_MARKER = "CLOSED-CHAT-HISTORY-DO-NOT-LEAK-888"
FOREIGN_HOST_FULL_DESC_MARKER = "FOREIGN-EXCHANGE-SERVER-FULL-PASSPORT-777"
INSPECTOR_RAW_PROBE_MARKER = "INSPECTOR-RAW-LSBLK-OUTPUT-666"

# ---------------------------------------------------------------------------
# H01 & Role Control Native Schemas (including nested additionalProperties: false)
# ---------------------------------------------------------------------------

WINDOW_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["start", "end"],
    "properties": {
        "start": {"type": "string", "format": "date-time"},
        "end": {"type": "string", "format": "date-time"},
    },
}

TOOL_DELEGATE: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": "delegate",
        "description": "Поручить чтение выбранному серверу через локального агента.",
        "parameters": {
            "type": "object",
            "additionalProperties": False,
            "required": ["server-name", "prompt"],
            "properties": {
                "server-name": {"type": "string", "minLength": 1},
                "prompt": {"type": "string", "minLength": 1},
            },
        },
    },
}

TOOL_ASK_USER: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": "ask-user",
        "description": "Задать уточняющий вопрос инженеру.",
        "parameters": {
            "type": "object",
            "additionalProperties": False,
            "required": ["question"],
            "properties": {
                "question": {"type": "string", "minLength": 1},
            },
        },
    },
}

TOOL_ANSWER_USER: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": "answer-user",
        "description": "Вернуть инженеру проверенный итоговый ответ на русском.",
        "parameters": {
            "type": "object",
            "additionalProperties": False,
            "required": ["text"],
            "properties": {
                "text": {"type": "string", "minLength": 1},
            },
        },
    },
}

TOOL_REJECT: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": "reject",
        "description": "Отклонить запрос вне области диагностики.",
        "parameters": {
            "type": "object",
            "additionalProperties": False,
            "required": ["reason"],
            "properties": {
                "reason": {"type": "string", "minLength": 1},
            },
        },
    },
}

TOOL_HOST_NOW_RESOURCES: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": "host.now_resources",
        "description": "Разовый замер текущей загрузки CPU, памяти и активных процессов.",
        "parameters": {
            "type": "object",
            "additionalProperties": False,
            "properties": {},
        },
    },
}

TOOL_HOST_LOAD_PROFILE: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": "host.load_profile",
        "description": "Профиль нагрузки ресурса по часам или дням за окно [start, end).",
        "parameters": {
            "type": "object",
            "additionalProperties": False,
            "required": ["resource", "window", "step"],
            "properties": {
                "resource": {"type": "string", "enum": ["cpu", "mem", "gpu", "disk_io"]},
                "window": copy.deepcopy(WINDOW_SCHEMA),
                "step": {"type": "string", "enum": ["hour", "day"]},
            },
        },
    },
}

TOOL_WEB_ERRORS: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": "web.errors",
        "description": "Сводка HTTP-ошибок настроенных сайтов за окно.",
        "parameters": {
            "type": "object",
            "additionalProperties": False,
            "required": ["window"],
            "properties": {
                "window": copy.deepcopy(WINDOW_SCHEMA),
                "status": {
                    "anyOf": [
                        {"type": "integer", "minimum": 400, "maximum": 599},
                        {"type": "null"},
                    ]
                },
            },
        },
    },
}

TOOL_AGENT_ANSWER: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": "answer",
        "description": "Вернуть оркестратору сводку по поручению.",
        "parameters": {
            "type": "object",
            "additionalProperties": False,
            "required": ["text"],
            "properties": {
                "text": {"type": "string", "minLength": 1},
            },
        },
    },
}

TOOL_AGENT_ESCALATE: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": "escalate",
        "description": "Сообщить оркестратору о невозможности завершить чтение.",
        "parameters": {
            "type": "object",
            "additionalProperties": False,
            "required": ["reason"],
            "properties": {
                "reason": {"type": "string", "minLength": 1},
            },
        },
    },
}

TOOL_INSP_HARDWARE: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": "insp.hardware",
        "description": "Собрать сведения о CPU, памяти, GPU и дисках осматриваемого сервера.",
        "parameters": {
            "type": "object",
            "additionalProperties": False,
            "properties": {},
        },
    },
}

TOOL_INSP_PATH_CHECK: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": "insp.path_check",
        "description": "Проверить наличие, вид и доступность пути на хосте.",
        "parameters": {
            "type": "object",
            "additionalProperties": False,
            "required": ["path"],
            "properties": {
                "path": {"type": "string", "minLength": 1},
            },
        },
    },
}

TOOL_INSP_SUBMIT: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": "submit",
        "description": "Передать куратору артефакт осмотра.",
        "parameters": {
            "type": "object",
            "additionalProperties": False,
            "required": ["full-desc", "tags", "tags-full-desc"],
            "properties": {
                "full-desc": {"type": "string", "minLength": 1},
                "tags": {"type": "array", "items": {"type": "string"}},
                "tags-full-desc": {
                    "type": "object",
                    "additionalProperties": {"type": "string"},
                },
            },
        },
    },
}

TOOL_CURATOR_QA: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": "QA",
        "description": "Задать вопрос инженеру по карточке добавляемого сервера.",
        "parameters": {
            "type": "object",
            "additionalProperties": False,
            "required": ["question"],
            "properties": {
                "question": {"type": "string", "minLength": 1},
            },
        },
    },
}

TOOL_CURATOR_CONFIRMATION: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": "confirmation",
        "description": "Предъявить инженеру карточку добавляемого сервера.",
        "parameters": {
            "type": "object",
            "additionalProperties": False,
            "required": ["server-name", "short-desc", "tags-short-desc"],
            "properties": {
                "server-name": {"type": "string", "minLength": 1},
                "short-desc": {"type": "string", "minLength": 1},
                "tags-short-desc": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["host", "web"],
                    "properties": {
                        "host": {"type": "string", "minLength": 1},
                        "web": {"type": "string", "minLength": 1},
                    },
                },
            },
        },
    },
}

TOOL_CURATOR_DENY: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": "deny",
        "description": "Отклонить добавление сервера с пояснением.",
        "parameters": {
            "type": "object",
            "additionalProperties": False,
            "required": ["reason"],
            "properties": {
                "reason": {"type": "string", "minLength": 1},
            },
        },
    },
}

ORCHESTRATOR_TOOLS: tuple[dict[str, Any], ...] = (
    TOOL_DELEGATE,
    TOOL_ASK_USER,
    TOOL_ANSWER_USER,
    TOOL_REJECT,
)

LOCAL_AGENT_TOOLS: tuple[dict[str, Any], ...] = (
    TOOL_HOST_NOW_RESOURCES,
    TOOL_HOST_LOAD_PROFILE,
    TOOL_WEB_ERRORS,
    TOOL_AGENT_ANSWER,
    TOOL_AGENT_ESCALATE,
)

INSPECTOR_TOOLS: tuple[dict[str, Any], ...] = (
    TOOL_INSP_HARDWARE,
    TOOL_INSP_PATH_CHECK,
    TOOL_ASK_USER,
    TOOL_INSP_SUBMIT,
)

CURATOR_TOOLS: tuple[dict[str, Any], ...] = (
    TOOL_CURATOR_QA,
    TOOL_CURATOR_CONFIRMATION,
    TOOL_CURATOR_DENY,
)

# ---------------------------------------------------------------------------
# H02 Observation Wrappers & Domain Error Fixtures
# ---------------------------------------------------------------------------

H02_NOW_RESOURCES_1: dict[str, Any] = {
    "data": [{"cpu_pct": 24, "mem_pct": 48, "top_process": "worker"}],
    "observed_at": "2026-10-27T07:00:00Z",
    "warnings": [],
    "truncated": False,
}

H02_NOW_RESOURCES_2: dict[str, Any] = {
    "data": [{"cpu_pct": 67, "mem_pct": 53, "top_process": "nginx"}],
    "observed_at": "2026-10-27T07:05:00Z",
    "warnings": [],
    "truncated": False,
}

H02_LOAD_PROFILE_TRUNCATED: dict[str, Any] = {
    "data": [
        {"bucket": "2026-10-27T06:00:00Z", "avg_pct": 21.5, "p95_pct": 39.0, "max_pct": 44.2},
        {"bucket": "2026-10-27T07:00:00Z", "avg_pct": 58.1, "p95_pct": 81.0, "max_pct": 89.4},
    ],
    "period": {"start": "2026-10-27T00:00:00Z", "end": "2026-10-28T00:00:00Z"},
    "warnings": [
        "Покрытие метрик CPU: 2026-10-27T06:00:00Z..2026-10-27T08:00:00Z; часть интервала отсутствует."
    ],
    "truncated": True,
}

H02_LOG_EXCERPT_OBSERVED: dict[str, Any] = {
    "data": [
        {
            "source": "/var/log/nginx/error.log",
            "site": "portal",
            "window": {"start": "2026-10-27T06:00:00Z", "end": "2026-10-27T07:00:00Z"},
            "lines": ["2026/10/27 06:42:11 [error] 502 Bad Gateway upstream timed out"],
        }
    ],
    "observed_at": "2026-10-27T07:01:00Z",
    "warnings": ["Выдержка усечена по лимиту бюджета результата."],
    "truncated": True,
}

H02_ERR_INVALID_PARAM: dict[str, Any] = {
    "code": "invalid-param",
    "comment": "Начало окна 2026-10-28T00:00:00Z не может быть позже конца 2026-10-27T00:00:00Z.",
    "example": '{"window":{"start":"2026-10-27T00:00:00Z","end":"2026-10-28T00:00:00Z"}}',
}

H02_ERR_NO_DATA: dict[str, Any] = {
    "code": "no-data-for-period",
    "comment": "За период 2026-09-01..2026-09-30 нет наблюдений. Самая ранняя доступная запись — 2026-10-08T00:00:00Z.",
    "example": '{"window":{"start":"2026-10-08T00:00:00Z","end":"2026-10-09T00:00:00Z"}}',
}

H02_ERR_INFRA: dict[str, Any] = {
    "code": "infra",
    "subcode": "permission-denied",
    "comment": "Учётка не может прочитать журнал службы.",
    "example": "Права на чтение выбранного журнала отсутствуют.",
}

# ---------------------------------------------------------------------------
# A02 Role Input Builders
# ---------------------------------------------------------------------------

ROLE_RULES = (
    "Текущую задачу задаёт запрос инженера, поручение оркестратора или этап добавления сервера. "
    "Отклонённая попытка не выполнялась. При исправлении следуй последней системной диагностике."
)


def orchestrator_input(extra_messages: tuple[BaseMessage, ...] = ()) -> ModelInput:
    """Build an orchestrator ModelInput with short server projections (no secrets/full-desc)."""
    sys_msg = SystemMessage(
        f"Инструкция роли оркестратора.\n\n{ROLE_RULES}\n\n"
        'Осталось попыток — {"answer-user+reject":3,"ask-user":5,"delegate":15}'
    )
    task = HumanMessage(
        "[Инженер · prompt · 2026-10-27T07:00:00Z]\n"
        + json.dumps(
            {
                "prompt": "Какая нагрузка на сервере сейчас?",
                "servers": [
                    {
                        "server-name": "web-01",
                        "ip": "10.0.1.10",
                        "user": "ops",
                        "tags": ["host", "web"],
                        "short-desc": "Сайт кафе",
                        "tags-short-desc": {"host": "Linux", "web": "Nginx сайта"},
                    }
                ],
            },
            ensure_ascii=False,
            separators=(",", ":"),
        )
    )
    return ModelInput(messages=(sys_msg, task, *extra_messages), tools=ORCHESTRATOR_TOOLS)


def local_agent_input(
    prompt: str = "Проверь текущую загрузку CPU на web-01",
    extra_messages: tuple[BaseMessage, ...] = (),
) -> ModelInput:
    """Build a local agent ModelInput for one assignment on web-01 (host + web tags)."""
    sys_msg = SystemMessage(
        f"Инструкция локального агента.\n\n{ROLE_RULES}\n\n"
        'Осталось попыток — {"read":20}'
    )
    task = HumanMessage(
        "[Поручение оркестратора]\n"
        + json.dumps(
            {
                "prompt": prompt,
                "server": {
                    "server-name": "web-01",
                    "full-desc": "Ubuntu 24.04, 8 vCPU, 16 GiB RAM, фронтенд-сайт кафе.",
                    "tags-full-desc": {
                        "host": "systemd, журналы в /var/log",
                        "web": "nginx, сайт portal на :443",
                    },
                },
            },
            ensure_ascii=False,
            separators=(",", ":"),
        )
    )
    return ModelInput(messages=(sys_msg, task, *extra_messages), tools=LOCAL_AGENT_TOOLS)


def inspector_input(extra_messages: tuple[BaseMessage, ...] = ()) -> ModelInput:
    """Build an inspector ModelInput from an admitted form (excluding SSH key)."""
    sys_msg = SystemMessage(
        f"Инструкция инспектора.\n\n{ROLE_RULES}\n\n"
        'Осталось попыток — {"ask-user":5,"read":40}'
    )
    task = HumanMessage(
        "[Форма]\n"
        + json.dumps(
            {
                "conn-ip": "10.0.2.25",
                "conn-user": "audit",
                "description": "Новый сервер витрины заказов",
            },
            ensure_ascii=False,
            separators=(",", ":"),
        )
        + "\n\n[Чек-лист]\n1. Оборудование и ОС\n2. Службы и порты"
    )
    return ModelInput(messages=(sys_msg, task, *extra_messages), tools=INSPECTOR_TOOLS)


def curator_input(extra_messages: tuple[BaseMessage, ...] = ()) -> ModelInput:
    """Build a curator ModelInput from submit artifact + others short projections."""
    sys_msg = SystemMessage(
        f"Инструкция куратора.\n\n{ROLE_RULES}\n\n"
        'Осталось попыток — {"QA":5,"confirmation":3}'
    )
    task = HumanMessage(
        "[Осмотр]\n"
        + json.dumps(
            {
                "artifact": {
                    "full-desc": "Ubuntu 24.04 LTS, Nginx витрины заказов.",
                    "tags": ["host", "web"],
                    "tags-full-desc": {
                        "host": "4 vCPU, 8 GiB RAM",
                        "web": "Nginx HTTPS для shop.example",
                    },
                },
                "others": [
                    {
                        "server-name": "web-01",
                        "tags": ["host", "web"],
                        "short-desc": "Сайт кафе",
                    }
                ],
            },
            ensure_ascii=False,
            separators=(",", ":"),
        )
    )
    return ModelInput(messages=(sys_msg, task, *extra_messages), tools=CURATOR_TOOLS)


# ---------------------------------------------------------------------------
# A02 Rejected Attempt & Clarification Fixtures
# ---------------------------------------------------------------------------

DIAGNOSTIC_D1 = (
    "Предыдущий ход отклонён. Действие не исполнено.\n"
    "Действие — delegate\n"
    "Поле — server-name\n"
    "Причина — неверный тип поля: ожидалась строка.\n"
    "Исправление — передай имя сервера строкой."
)

DIAGNOSTIC_D2 = (
    "Предыдущий ход отклонён. Действие не исполнено.\n"
    "Действие — delegate\n"
    "Поле — prompt\n"
    "Причина — отсутствует обязательное поле.\n"
    "Исправление — добавь поле по схеме, используя данные текущей задачи.\n"
    'Схема аргументов — {"additionalProperties":false,"properties":{"prompt":{"type":"string"},'
    '"server-name":{"type":"string"}},"required":["server-name","prompt"],"type":"object"}\n'
    'Доступные действия — ["answer-user","ask-user","delegate","reject"]\n'
    "Сохрани цель текущей задачи и уже полученные факты. Выбери одно доступное действие. "
    "Верни только один нативный вызов без сопроводительного текста."
)

GRAPH_REJECTION_MARKER = "[Граф] Предыдущее действие отклонено до исполнения."


def two_rejected_delegates_input() -> ModelInput:
    """A02 projection after two rejected orchestrator delegate calls (T1/T2, D1/D2)."""
    sys_msg = SystemMessage(
        f"Инструкция роли оркестратора.\n\n{ROLE_RULES}\n\n"
        'Осталось попыток — {"answer-user+reject":3,"ask-user":5,"delegate":13}\n\n'
        f"{DIAGNOSTIC_D2}"
    )
    task = HumanMessage(
        "[Инженер · prompt · 2026-10-27T07:00:00Z]\n"
        '{"prompt":"Какая загрузка CPU у сайта сейчас?","servers":[{"ip":"10.0.1.10",'
        '"server-name":"web-01","short-desc":"Сайт кафе","tags":["host","web"],'
        '"tags-short-desc":{"host":"Linux","web":"Nginx"},"user":"ops"}]}'
    )
    rejected_1 = AIMessage(
        content='{"arguments":{"prompt":"Замерь CPU","server-name":7},"count":1,"name":"delegate"}',
        additional_kwargs={REASONING_CONTENT_KEY: "T1"},
    )
    mark_1 = HumanMessage(GRAPH_REJECTION_MARKER)
    rejected_2 = AIMessage(
        content='{"arguments":{"server-name":"web-01"},"count":1,"name":"delegate"}',
        additional_kwargs={REASONING_CONTENT_KEY: "T2"},
    )
    mark_2 = HumanMessage(GRAPH_REJECTION_MARKER)
    return ModelInput(
        messages=(sys_msg, task, rejected_1, mark_1, rejected_2, mark_2),
        tools=ORCHESTRATOR_TOOLS,
    )


def clarification_after_answer_user_input() -> ModelInput:
    """Orchestrator ModelInput after an issued answer-user and a new user clarification."""
    prev_reply = AIMessage(
        content="В 10:00 мск разовый замер ОС на web-01 показал загрузку CPU 24 %.",
        additional_kwargs={REASONING_CONTENT_KEY: "T_ANSWER_USER_CPU_24"},
    )
    follow_up = HumanMessage(
        "[Инженер · prompt · 2026-10-27T07:10:00Z]\n"
        '{"prompt":"А какие пики нагрузки были за последние сутки?"}'
    )
    return orchestrator_input(extra_messages=(prev_reply, follow_up))


# ---------------------------------------------------------------------------
# Ollama Wire Envelope Builder & Mock HTTP Transport Harness
# ---------------------------------------------------------------------------


def ollama_envelope(
    *,
    content: str = "",
    tool_calls: list[Any] | None = None,
    thinking: str | None = None,
    model: str = "stackhand-qwen38-27b:q8",
    done: bool = True,
    done_reason: str | None = "stop",
    usage: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Construct a raw Ollama `/api/chat` JSON response envelope."""
    message: dict[str, Any] = {"role": "assistant", "content": content}
    if thinking is not None:
        message["thinking"] = thinking
    if tool_calls is not None:
        message["tool_calls"] = tool_calls
    envelope: dict[str, Any] = {
        "model": model,
        "created_at": "2026-10-27T07:00:01Z",
        "done": done,
        "message": message,
    }
    if done_reason is not None:
        envelope["done_reason"] = done_reason
    if usage:
        envelope.update(usage)
    return envelope


@dataclass
class RecordedRequest:
    method: str
    path: str
    url: str
    headers: dict[str, str]
    body: bytes
    json_payload: dict[str, Any] | None


StepAction = (
    dict[str, Any]
    | httpx.Response
    | BaseException
    | Callable[[httpx.Request], httpx.Response | Awaitable[httpx.Response]]
)


class WireRecorder:
    """Programmable async `httpx.MockTransport` handler recording exact HTTP POST bytes."""

    def __init__(self, *steps: StepAction) -> None:
        self._steps: list[StepAction] = list(steps)
        self.requests: list[RecordedRequest] = []

    async def handle(self, request: httpx.Request) -> httpx.Response:
        raw_body = request.content
        parsed: dict[str, Any] | None
        try:
            loaded = json.loads(raw_body)
            parsed = loaded if isinstance(loaded, dict) else None
        except ValueError:
            parsed = None

        self.requests.append(
            RecordedRequest(
                method=request.method,
                path=request.url.path,
                url=str(request.url),
                headers=dict(request.headers),
                body=raw_body,
                json_payload=parsed,
            )
        )

        if not self._steps:
            raise AssertionError("Unexpected extra HTTP POST to Ollama mock transport")

        step = self._steps.pop(0)
        if isinstance(step, BaseException):
            raise step
        if isinstance(step, httpx.Response):
            return step
        if callable(step):
            result = step(request)
            if isinstance(result, httpx.Response):
                return result
            return await result
        return httpx.Response(200, json=step)

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handle)


@dataclass
class A03ReceiverDouble:
    """Minimal A03 message receiver double verifying native call visibility and 0 executions."""

    received: list[AIMessage] = field(default_factory=list)
    executed_count: int = 0

    def inspect(self, message: AIMessage) -> dict[str, Any]:
        assert isinstance(message, AIMessage)
        self.received.append(message)
        raw_calls = message.additional_kwargs.get(RAW_TOOL_CALLS_KEY, [])
        return {
            "content": message.content,
            "reasoning": message.additional_kwargs.get(REASONING_CONTENT_KEY),
            "raw_count": len(raw_calls),
            "raw_calls": raw_calls,
            "tool_calls": list(message.tool_calls),
            "invalid_tool_calls": list(message.invalid_tool_calls),
        }
