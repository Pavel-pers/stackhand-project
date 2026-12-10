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
    """Arguments for orchestrator `delegate(server-name, prompt)`."""

    server_name: NonEmptyStr = Field(
        alias="server-name",
        description="Название целевого сервера из текущих записей.",
    )
    prompt: NonEmptyStr = Field(
        description=(
            "Самодостаточное поручение агенту сервера; при совпадении имён первая строка "
            "имеет вид 'IP <канонический IP записи>'."
        ),
    )


class AskUserArgs(ActionArguments):
    """Arguments for `ask-user(question)` (orchestrator and inspector)."""

    question: NonEmptyStr = Field(description="Уточняющий вопрос инженеру по-русски.")


class AnswerUserArgs(ActionArguments):
    """Arguments for orchestrator `answer-user(text)`."""

    text: NonEmptyStr = Field(
        description="Готовый ответ инженеру с числами, периодом или моментом и источником.",
    )


class RejectArgs(ActionArguments):
    """Arguments for orchestrator `reject(text)`."""

    text: NonEmptyStr = Field(
        description="Причина отказа и перечень доступных способов чтения по серверу.",
    )


class AnswerArgs(ActionArguments):
    """Arguments for local_agent `answer(text)`."""

    text: NonEmptyStr = Field(
        description="Итог выполнения поручения для оркестратора с фактами, временем и источником.",
    )


class EscalateArgs(ActionArguments):
    """Arguments for local_agent `escalate(kind, text)`."""

    kind: EscalationKind = Field(
        description="Вид эскалации: no_template, wrong_addressee, infra или ambiguous.",
    )
    text: NonEmptyStr = Field(
        description="Причина эскалации и уже собранные факты.",
    )


class SubmitArgs(ActionArguments):
    """Arguments for inspector `submit(full-desc, tags, tags-full-desc)`."""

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
    """Arguments for curator `QA(question)`."""

    question: NonEmptyStr = Field(
        description="Вопрос инженеру о признаке, отличающем новый сервер от похожих записей.",
    )


class ConfirmationArgs(ActionArguments):
    """Arguments for curator `confirmation(short-desc, server-name, tags-short-desc)`."""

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
    """Arguments for curator `deny(reason)`."""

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
                    description="Поручить проверку или сбор данных агенту одного выбранного сервера.",
                ),
                "ask-user": RoleActionSpec(
                    name="ask-user",
                    arguments=AskUserArgs,
                    description="Задать уточняющий вопрос инженеру.",
                ),
                "answer-user": RoleActionSpec(
                    name="answer-user",
                    arguments=AnswerUserArgs,
                    description="Передать готовый ответ инженеру.",
                ),
                "reject": RoleActionSpec(
                    name="reject",
                    arguments=RejectArgs,
                    description="Отклонить запрос с объяснением причины и доступных возможностей.",
                ),
            }
        ),
        "local_agent": MappingProxyType(
            {
                "answer": RoleActionSpec(
                    name="answer",
                    arguments=AnswerArgs,
                    description="Завершить поручение и вернуть результат оркестратору.",
                ),
                "escalate": RoleActionSpec(
                    name="escalate",
                    arguments=EscalateArgs,
                    description="Завершить поручение и передать причину эскалации с собранными фактами.",
                ),
            }
        ),
        "inspector": MappingProxyType(
            {
                "ask-user": RoleActionSpec(
                    name="ask-user",
                    arguments=AskUserArgs,
                    description="Уточнить расхождение описания или недостающие сведения у инженера.",
                ),
                "submit": RoleActionSpec(
                    name="submit",
                    arguments=SubmitArgs,
                    description="Завершить осмотр и передать куратору проверенные полные сведения.",
                ),
            }
        ),
        "curator": MappingProxyType(
            {
                "QA": RoleActionSpec(
                    name="QA",
                    arguments=QAArgs,
                    description="Уточнить у инженера отличие нового сервера от уже добавленных.",
                ),
                "confirmation": RoleActionSpec(
                    name="confirmation",
                    arguments=ConfirmationArgs,
                    description="Предложить инженеру редакцию карточки подтверждения.",
                ),
                "deny": RoleActionSpec(
                    name="deny",
                    arguments=DenyArgs,
                    description="Отменить добавление сервера и сообщить причину инженеру.",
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
