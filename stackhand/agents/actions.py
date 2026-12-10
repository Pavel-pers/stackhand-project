"""Strict Pydantic argument models and native function tool schemas for all four roles' actions."""

from __future__ import annotations

from collections.abc import Mapping
from copy import deepcopy
from dataclasses import dataclass
from types import MappingProxyType
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field, StrictStr

from .roles import allowed_actions_for_role
from .types import CuratorBranch, EscalationKind, RoleName

NonEmptyStr = Annotated[StrictStr, Field(min_length=1)]


class ActionArguments(BaseModel):
    """Base strict model for role action arguments (forbids extras, inf/nan, and coercions)."""

    model_config = ConfigDict(
        extra="forbid",
        strict=True,
        allow_inf_nan=False,
        populate_by_name=False,
    )


class DelegateArgs(ActionArguments):
    server_name: NonEmptyStr = Field(
        alias="server-name",
        description="Название целевого сервера из текущих записей.",
    )
    prompt: NonEmptyStr = Field(
        description=(
            "Самодостаточное поручение агенту сервера; при совпадении имён первая строка "
            "имеет вид 'IP адрес' (канонический IP выбранной записи)."
        ),
    )


class AskUserArgs(ActionArguments):
    question: NonEmptyStr = Field(description="Уточняющий вопрос инженеру по-русски.")


class AnswerUserArgs(ActionArguments):
    text: NonEmptyStr = Field(
        description="Готовый ответ инженеру с числами, периодом или моментом и источником.",
    )


class RejectArgs(ActionArguments):
    text: NonEmptyStr = Field(
        description="Причина отказа и перечень доступных способов чтения по серверу.",
    )


class AnswerArgs(ActionArguments):
    text: NonEmptyStr = Field(
        description="Итог выполнения поручения для оркестратора с фактами, временем и источником.",
    )


class EscalateArgs(ActionArguments):
    kind: EscalationKind = Field(
        description="Вид эскалации: no_template, wrong_addressee, infra или ambiguous.",
    )
    text: NonEmptyStr = Field(
        description="Причина эскалации и уже собранные факты.",
    )


class SubmitArgs(ActionArguments):
    full_desc: NonEmptyStr = Field(
        alias="full-desc",
        description="Полное описание назначения и наблюдаемых компонентов сервера.",
    )
    tags: list[NonEmptyStr] = Field(
        description="Теги по фактам осмотра; обязателен тег host.",
    )
    tags_full_desc: dict[NonEmptyStr, NonEmptyStr] = Field(
        alias="tags-full-desc",
        description="Полные сведения по каждому выбранному тегу.",
    )


class QAArgs(ActionArguments):
    question: NonEmptyStr = Field(
        description="Вопрос инженеру о признаке, отличающем новый сервер от похожих записей.",
    )


class ConfirmationArgs(ActionArguments):
    short_desc: NonEmptyStr = Field(
        alias="short-desc",
        description="Краткое назначение сервера (1–49 слов).",
    )
    server_name: NonEmptyStr = Field(
        alias="server-name",
        description="Краткое название сервера (1–4 слова).",
    )
    tags_short_desc: dict[NonEmptyStr, NonEmptyStr] = Field(
        alias="tags-short-desc",
        description="Краткие описания по каждому тегу осмотра (1–30 слов на тег).",
    )


class DenyArgs(ActionArguments):
    reason: NonEmptyStr = Field(
        description="Понятная инженеру причина отмены добавления сервера.",
    )


@dataclass(frozen=True)
class RoleActionSpec:
    """One native role-level action with its strict Pydantic model and Russian description."""

    name: str
    arguments: type[ActionArguments]
    description: str

    def tool_schema(self) -> dict[str, Any]:
        """Return a fresh native Ollama/OpenAI function tool schema."""
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.arguments.model_json_schema(by_alias=True),
            },
        }


ROLE_ACTION_SPECS: Mapping[RoleName, Mapping[str, RoleActionSpec]] = MappingProxyType(
    {
        "orchestrator": MappingProxyType(
            {
                "delegate": RoleActionSpec(
                    name="delegate",
                    arguments=DelegateArgs,
                    description=(
                        "Поручить проверку или сбор данных агенту одного выбранного сервера. "
                        "Нативный вызов поручения агенту; обычный текст вне вызова инструмента "
                        "не доставляется."
                    ),
                ),
                "ask-user": RoleActionSpec(
                    name="ask-user",
                    arguments=AskUserArgs,
                    description=(
                        "Задать уточняющий вопрос инженеру. "
                        "ОБЯЗАТЕЛЬНЫЙ нативный вызов для вопроса инженеру; обычный текст вне "
                        "вызова инструмента не доставляется."
                    ),
                ),
                "answer-user": RoleActionSpec(
                    name="answer-user",
                    arguments=AnswerUserArgs,
                    description=(
                        "Передать готовый ответ инженеру. "
                        "ОБЯЗАТЕЛЬНЫЙ нативный вызов для завершения хода; обычный текст вне "
                        "вызова инструмента не доставляется."
                    ),
                ),
                "reject": RoleActionSpec(
                    name="reject",
                    arguments=RejectArgs,
                    description=(
                        "Отклонить запрос с объяснением причины и доступных возможностей. "
                        "ОБЯЗАТЕЛЬНЫЙ нативный вызов для завершения хода; обычный текст вне "
                        "вызова инструмента не доставляется."
                    ),
                ),
            }
        ),
        "local_agent": MappingProxyType(
            {
                "answer": RoleActionSpec(
                    name="answer",
                    arguments=AnswerArgs,
                    description=(
                        "Завершить поручение и вернуть результат оркестратору. "
                        "ОБЯЗАТЕЛЬНЫЙ нативный вызов для завершения хода; обычный текст вне "
                        "вызова инструмента не доставляется."
                    ),
                ),
                "escalate": RoleActionSpec(
                    name="escalate",
                    arguments=EscalateArgs,
                    description=(
                        "Завершить поручение и передать причину эскалации с собранными фактами. "
                        "ОБЯЗАТЕЛЬНЫЙ нативный вызов для завершения хода; обычный текст вне "
                        "вызова инструмента не доставляется."
                    ),
                ),
            }
        ),
        "inspector": MappingProxyType(
            {
                "ask-user": RoleActionSpec(
                    name="ask-user",
                    arguments=AskUserArgs,
                    description=(
                        "Уточнить расхождение описания или недостающие сведения у инженера. "
                        "ОБЯЗАТЕЛЬНЫЙ нативный вызов для вопроса инженеру; обычный текст вне "
                        "вызова инструмента не доставляется."
                    ),
                ),
                "submit": RoleActionSpec(
                    name="submit",
                    arguments=SubmitArgs,
                    description=(
                        "Завершить осмотр и передать куратору проверенные полные сведения. "
                        "ОБЯЗАТЕЛЬНЫЙ нативный вызов для завершения хода; обычный текст вне "
                        "вызова инструмента не доставляется."
                    ),
                ),
            }
        ),
        "curator": MappingProxyType(
            {
                "QA": RoleActionSpec(
                    name="QA",
                    arguments=QAArgs,
                    description=(
                        "Уточнить у инженера отличие нового сервера от уже добавленных. "
                        "ОБЯЗАТЕЛЬНЫЙ нативный вызов для вопроса инженеру; обычный текст вне "
                        "вызова инструмента не доставляется."
                    ),
                ),
                "confirmation": RoleActionSpec(
                    name="confirmation",
                    arguments=ConfirmationArgs,
                    description=(
                        "Предложить инженеру редакцию карточки подтверждения. "
                        "ОБЯЗАТЕЛЬНЫЙ нативный вызов для завершения хода; обычный текст вне "
                        "вызова инструмента не доставляется."
                    ),
                ),
                "deny": RoleActionSpec(
                    name="deny",
                    arguments=DenyArgs,
                    description=(
                        "Отменить добавление сервера и сообщить причину инженеру. "
                        "ОБЯЗАТЕЛЬНЫЙ нативный вызов для завершения хода; обычный текст вне "
                        "вызова инструмента не доставляется."
                    ),
                ),
            }
        ),
    }
)


def role_action_schemas(
    role: RoleName,
    *,
    curator_branch: CuratorBranch = "initial",
) -> tuple[dict[str, Any], ...]:
    """Return ordered native function schemas for role-level actions in the given branch."""
    names = allowed_actions_for_role(role, curator_branch=curator_branch)
    specs = ROLE_ACTION_SPECS[role]
    return tuple(deepcopy(specs[name].tool_schema()) for name in names)


def role_action_validators(
    role: RoleName,
    *,
    curator_branch: CuratorBranch = "initial",
) -> dict[str, type[ActionArguments]]:
    """Return strict Pydantic validators for role-level actions in the given branch (for A03)."""
    names = allowed_actions_for_role(role, curator_branch=curator_branch)
    specs = ROLE_ACTION_SPECS[role]
    return {name: specs[name].arguments for name in names}


__all__ = [
    "ROLE_ACTION_SPECS",
    "ActionArguments",
    "AnswerArgs",
    "AnswerUserArgs",
    "AskUserArgs",
    "ConfirmationArgs",
    "DelegateArgs",
    "DenyArgs",
    "EscalateArgs",
    "NonEmptyStr",
    "QAArgs",
    "RejectArgs",
    "RoleActionSpec",
    "SubmitArgs",
    "role_action_schemas",
    "role_action_validators",
]
