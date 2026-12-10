"""A04. Deterministic system diagnostic formatter per docs/canon/design/validation-feedback.md.

Produces exact, single-pass Russian diagnostic text for rejected model turns without leaking
exceptions, tracebacks, raw invalid argument values, unknown extra keys, thinking, or SSH secrets.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any, Literal

from .schema_validation import ValidationProblem, dumps_diagnostic_json

DiagnosticTemplateKind = Literal["known_invalid", "no_single_name", "quota_exceeded"]

DIAGNOSTIC_HEADER_REJECTED = "Предыдущий ход отклонён. Действие не исполнено."
DIAGNOSTIC_FOOTER_NORMAL = (
    "Сохрани цель текущей задачи и уже полученные факты. "
    "Выбери одно доступное действие. "
    "Верни только один нативный вызов без сопроводительного текста."
)
DIAGNOSTIC_FOOTER_EMPTY_AVAILABLE = (
    "Сохрани цель текущей задачи и уже полученные факты. "
    "Доступных для исполнения действий нет."
)
DIAGNOSTIC_HINT_EMPTY_AVAILABLE = "учитывай, что все квоты действий исчерпаны."
DIAGNOSTIC_HINT_QUOTA_EXCEEDED = (
    "выбери другое доступное действие с учётом уже полученных результатов."
)


# ---------------------------------------------------------------------------
# Canonical Problem Constructors (Response Structure & Graph State Checks)
# ---------------------------------------------------------------------------


def problem_no_tool_call() -> ValidationProblem:
    """Priority 1a: zero native tool call positions (including plain text with JSON snippets)."""
    return ValidationProblem(
        kind="call_count_zero",
        path=None,
        cause="нативный вызов отсутствует.",
        hint="выбери действие из списка и передай его нативным вызовом.",
    )


def problem_multiple_tool_calls(count: int) -> ValidationProblem:
    """Priority 1b: more than one native tool call position (even with identical IDs)."""
    if type(count) is not int or count < 2:
        raise ValueError(f"Multiple tool call count must be an integer >= 2, got {count!r}")
    return ValidationProblem(
        kind="call_count_multiple",
        path=None,
        cause=f"получено вызовов — {count}.",
        hint="выбери одну операцию и передай её отдельно.",
    )


def problem_extra_text() -> ValidationProblem:
    """Priority 2: single position accompanied by non-empty text or extraneous content outside thinking."""
    return ValidationProblem(
        kind="extra_text",
        path="content",
        cause="обнаружен текст вне вызова.",
        hint="убери сопроводительный текст и передай только действие.",
    )


def problem_malformed_call() -> ValidationProblem:
    """Priority 3: malformed single call structure or non-string action name."""
    return ValidationProblem(
        kind="malformed_call",
        path="tool_calls[0]",
        cause="нарушена структура нативного вызова.",
        hint="передай имя и объект аргументов в одном нативном вызове.",
    )


def problem_unknown_name() -> ValidationProblem:
    """Priority 4: missing, empty, or disallowed action name (literal comparison, no strip)."""
    return ValidationProblem(
        kind="unknown_name",
        path=None,
        cause="действие отсутствует среди разрешённых.",
        hint="выбери точное имя из списка доступных действий.",
    )


def problem_malformed_arguments() -> ValidationProblem:
    """Priority 5a: missing, broken, or non-object JSON arguments for a recognized action."""
    return ValidationProblem(
        kind="malformed_arguments",
        path="arguments",
        cause="ожидается один объект аргументов JSON.",
        hint="передай объект с полями по схеме.",
    )


def problem_state_server_not_found() -> ValidationProblem:
    """Priority 6: `delegate.server-name` does not match any current server record."""
    return ValidationProblem(
        kind="state_server_not_found",
        path="server-name",
        cause="сервер с таким именем не найден.",
        hint="выбери текущую запись или уточни адресата у инженера.",
    )


def problem_state_delegate_ambiguous() -> ValidationProblem:
    """Priority 6: same-name servers without a unique valid `IP <canonical_ip>` first line + body."""
    return ValidationProblem(
        kind="state_delegate_ambiguous",
        path="prompt",
        cause="поручение не определяет один сервер.",
        hint="укажи в первой строке IP выбранной записи в формате IP <адрес> или уточни выбор.",
    )


def problem_state_missing_host() -> ValidationProblem:
    """Priority 6: `submit.tags` omits mandatory `host` tag."""
    return ValidationProblem(
        kind="state_missing_host",
        path="tags",
        cause="в результатах осмотра отсутствует тег host.",
        hint="включи host в теги и подготовь его описание.",
    )


def problem_state_missing_tag_description(path: str) -> ValidationProblem:
    """Priority 6: `tags-full-desc` or `tags-short-desc` misses a required tag description."""
    return ValidationProblem(
        kind="state_missing_tag_desc",
        path=path,
        cause="для тега отсутствует описание.",
        hint="добавь описание этого тега по сведениям осмотра.",
    )


def problem_state_extra_tag_description(path: str) -> ValidationProblem:
    """Priority 6: `tags-full-desc` or `tags-short-desc` contains an extraneous tag key."""
    return ValidationProblem(
        kind="state_extra_tag_desc",
        path=path,
        cause="описание относится к постороннему тегу.",
        hint="оставь описания только для тегов этого осмотра.",
    )


def problem_state_word_limit(path: str, min_words: int, max_words: int) -> ValidationProblem:
    """Priority 6: `confirmation` field violates U01 word count bounds (uses U+2014 and U+2013)."""
    return ValidationProblem(
        kind="state_word_limit",
        path=path,
        cause=f"требуется слов — {min_words}–{max_words}.",
        hint="уложись в указанные границы, сохрани смысл поля.",
    )


def problem_state_other(path: str = "arguments") -> ValidationProblem:
    """Priority 6: generic pre-execution graph-state refusal."""
    return ValidationProblem(
        kind="state_other",
        path=path,
        cause="действие недопустимо в текущем состоянии.",
        hint="сверь данные текущей задачи и выбери доступное действие.",
    )


def problem_quota_exceeded() -> ValidationProblem:
    """Priority 7: valid call rejected due to exhausted normal action quota."""
    return ValidationProblem(
        kind="quota_exceeded",
        path=None,
        cause="лимит исчерпан.",
        hint=DIAGNOSTIC_HINT_QUOTA_EXCEEDED,
    )


# ---------------------------------------------------------------------------
# Exact Template Formatters (validation-feedback.md lines 27–67)
# ---------------------------------------------------------------------------


def _normalize_available(available: Iterable[str]) -> list[str]:
    unique: set[str] = set()
    for name in available:
        if not isinstance(name, str) or not name:
            raise ValueError(f"Available action name must be a non-empty string, got {name!r}")
        unique.add(name)
    return sorted(unique)


def format_known_invalid_diagnostic(
    *,
    name: str,
    path: str,
    cause: str,
    hint: str,
    parameters_schema: Mapping[str, Any],
    available: Iterable[str],
) -> str:
    """Format Template 1: recognized allowed action with an invalid call."""
    if not isinstance(name, str) or not name:
        raise ValueError("Diagnostic action name must be a non-empty string")
    if not isinstance(path, str) or not path:
        raise ValueError("Diagnostic field path must be a non-empty string")
    avail_list = _normalize_available(available)
    schema_json = dumps_diagnostic_json(dict(parameters_schema))
    available_json = dumps_diagnostic_json(avail_list)

    effective_hint = hint if avail_list else DIAGNOSTIC_HINT_EMPTY_AVAILABLE
    footer = DIAGNOSTIC_FOOTER_NORMAL if avail_list else DIAGNOSTIC_FOOTER_EMPTY_AVAILABLE

    return "\n".join(
        (
            DIAGNOSTIC_HEADER_REJECTED,
            f"Действие — {name}",
            f"Поле — {path}",
            f"Причина — {cause}",
            f"Исправление — {effective_hint}",
            f"Схема аргументов — {schema_json}",
            f"Доступные действия — {available_json}",
            footer,
        )
    )


def format_no_single_name_diagnostic(
    *,
    cause: str,
    hint: str,
    available: Iterable[str],
) -> str:
    """Format Template 2: rejected turn without a single recognized allowed action name."""
    avail_list = _normalize_available(available)
    available_json = dumps_diagnostic_json(avail_list)

    effective_hint = hint if avail_list else DIAGNOSTIC_HINT_EMPTY_AVAILABLE
    footer = DIAGNOSTIC_FOOTER_NORMAL if avail_list else DIAGNOSTIC_FOOTER_EMPTY_AVAILABLE

    return "\n".join(
        (
            DIAGNOSTIC_HEADER_REJECTED,
            f"Причина — {cause}",
            f"Исправление — {effective_hint}",
            f"Доступные действия — {available_json}",
            footer,
        )
    )


def format_quota_refusal_diagnostic(
    *,
    name: str,
    available: Iterable[str],
) -> str:
    """Format Template 3: valid call rejected due to exhausted normal quota."""
    if not isinstance(name, str) or not name:
        raise ValueError("Diagnostic action name must be a non-empty string")
    avail_list = _normalize_available(available)
    available_json = dumps_diagnostic_json(avail_list)

    effective_hint = DIAGNOSTIC_HINT_QUOTA_EXCEEDED if avail_list else DIAGNOSTIC_HINT_EMPTY_AVAILABLE
    footer = DIAGNOSTIC_FOOTER_NORMAL if avail_list else DIAGNOSTIC_FOOTER_EMPTY_AVAILABLE

    return "\n".join(
        (
            f"Действие {name} отклонено. Лимит исчерпан.",
            f"Исправление — {effective_hint}",
            f"Доступные действия — {available_json}",
            footer,
        )
    )


def format_diagnostic(
    *,
    template: DiagnosticTemplateKind,
    available: Iterable[str],
    problem: ValidationProblem | None = None,
    name: str | None = None,
    parameters_schema: Mapping[str, Any] | None = None,
) -> str:
    """Unified A04 formatter selecting one of the three canonical templates."""
    if template == "quota_exceeded":
        if name is None:
            raise ValueError("quota_exceeded diagnostic requires action name")
        return format_quota_refusal_diagnostic(name=name, available=available)

    if problem is None:
        raise ValueError(f"{template!r} diagnostic requires a ValidationProblem")

    if template == "known_invalid":
        if name is None or parameters_schema is None:
            raise ValueError("known_invalid diagnostic requires action name and parameters_schema")
        path = problem.path if problem.path is not None else "arguments"
        return format_known_invalid_diagnostic(
            name=name,
            path=path,
            cause=problem.cause,
            hint=problem.hint,
            parameters_schema=parameters_schema,
            available=available,
        )

    if template == "no_single_name":
        return format_no_single_name_diagnostic(
            cause=problem.cause,
            hint=problem.hint,
            available=available,
        )

    raise ValueError(f"Unsupported diagnostic template: {template!r}")


__all__ = [
    "DIAGNOSTIC_FOOTER_EMPTY_AVAILABLE",
    "DIAGNOSTIC_FOOTER_NORMAL",
    "DIAGNOSTIC_HEADER_REJECTED",
    "DIAGNOSTIC_HINT_EMPTY_AVAILABLE",
    "DIAGNOSTIC_HINT_QUOTA_EXCEEDED",
    "DiagnosticTemplateKind",
    "format_diagnostic",
    "format_known_invalid_diagnostic",
    "format_no_single_name_diagnostic",
    "format_quota_refusal_diagnostic",
    "problem_extra_text",
    "problem_malformed_arguments",
    "problem_malformed_call",
    "problem_multiple_tool_calls",
    "problem_no_tool_call",
    "problem_quota_exceeded",
    "problem_state_delegate_ambiguous",
    "problem_state_extra_tag_description",
    "problem_state_missing_host",
    "problem_state_missing_tag_description",
    "problem_state_other",
    "problem_state_server_not_found",
    "problem_state_word_limit",
    "problem_unknown_name",
]
