"""A03. Native reply parsing, raw position reconciliation, schema & graph-state validation.

Inspects only ``Reply.message`` (``AIMessage``). ``Failure`` and ``NotSent`` bypass format checks
completely (``format_valid=None``, zero rejection events). Reconciles ``tool_calls``,
``invalid_tool_calls``, ``additional_kwargs["ollama_tool_calls"]``, and
``ollama_local_tool_call_ids`` while preserving exact raw JSON types before SDK normalization.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from copy import deepcopy
from dataclasses import dataclass
from typing import Any, Protocol, runtime_checkable
from uuid import uuid4

from langchain_core.messages import AIMessage
from pydantic import BaseModel, ValidationError

from stackhand.app.servers import AmbiguousServerNameError, ServerNotFoundError, ServerValidationError
from stackhand.handles import HANDLES_BY_NAME
from stackhand.inference import (
    RAW_TOOL_CALLS_KEY,
    REASONING_CONTENT_KEY,
    Failure,
    NotSent,
    Reply,
    TurnOutcome,
    local_tool_call_ids,
)

from .actions import ROLE_ACTION_SPECS
from .feedback import (
    DiagnosticTemplateKind,
    problem_extra_text,
    problem_malformed_arguments,
    problem_malformed_call,
    problem_multiple_tool_calls,
    problem_no_tool_call,
    problem_state_delegate_ambiguous,
    problem_state_extra_tag_description,
    problem_state_missing_host,
    problem_state_missing_tag_description,
    problem_state_other,
    problem_state_server_not_found,
    problem_state_word_limit,
    problem_unknown_name,
)
from .projections import InspectorArtifact, OrchestratorServerProjection
from .schema_validation import (
    NonJsonValueError,
    ValidationProblem,
    assert_valid_json_tree,
    format_field_path,
    validate_arguments_against_schema,
)
from .serialization import count_words
from .state import AddGraphState, LocalAgentRunState, WorkGraphState
from .types import RoleName


@dataclass(frozen=True)
class ResolvedDelegateTarget:
    """Internal delegation target resolved by A03 before any SSH check or subgraph launch."""

    server_name: str
    ip: str
    delegation_prompt: str
    raw_prompt: str
    disambiguated_by_ip: bool = False
    server_id: str | None = None
    tags: tuple[str, ...] = ()
    projection: OrchestratorServerProjection | None = None


@runtime_checkable
class ServerDelegateResolverProtocol(Protocol):
    """Protocol matching ``stackhand.app.servers.ServerRepository.resolve_server_for_delegate``."""

    def resolve_server_for_delegate(
        self,
        server_name: str,
        canonical_ip: str | None = None,
    ) -> Any: ...


ServerResolverSource = (
    ServerDelegateResolverProtocol
    | Callable[[str, str | None], Any]
    | Sequence[Any]
)


@dataclass(frozen=True)
class NonReplyInspection:
    """Result when ``TurnOutcome`` is ``Failure`` or ``NotSent`` (no format check performed)."""

    outcome: Failure | NotSent
    format_valid: None = None
    fmt_json: None = None
    fmt_schema: None = None


@dataclass(frozen=True)
class ReplyInspection:
    """Complete A03 inspection result for a single ``Reply.message`` (Priorities 1–6)."""

    count: int
    fmt_json: bool
    fmt_schema: bool
    format_valid: bool
    recognized_name: str | None
    raw_name: str | None
    call_id: str | None
    is_local_call_id: bool
    raw_arguments: dict[str, Any] | None
    thinking: str | None
    parameters_schema: dict[str, Any] | None
    problem: ValidationProblem | None
    template: DiagnosticTemplateKind | None
    parsed_model: BaseModel | None = None
    delegate_target: ResolvedDelegateTarget | None = None
    raw_ollama_tool_calls: tuple[dict[str, Any], ...] | None = None
    local_tool_call_id_map: Mapping[str, int] | None = None

    @property
    def passed_schema(self) -> bool:
        return self.fmt_json and self.fmt_schema and self.format_valid

    @property
    def passed_format_and_state(self) -> bool:
        return self.problem is None and self.format_valid and self.recognized_name is not None


TurnInspection = ReplyInspection | NonReplyInspection


def _index_tools(
    tools: Sequence[Mapping[str, Any]],
) -> tuple[tuple[str, ...], dict[str, dict[str, Any]]]:
    names: list[str] = []
    schemas: dict[str, dict[str, Any]] = {}
    for tool in tools:
        if not isinstance(tool, Mapping):
            continue
        fn = tool.get("function")
        if not isinstance(fn, Mapping):
            continue
        name = fn.get("name")
        params = fn.get("parameters")
        if isinstance(name, str) and name and isinstance(params, Mapping):
            if name not in schemas:
                names.append(name)
            schemas[name] = deepcopy(dict(params))
    return tuple(names), schemas


def _has_extraneous_content(content: Any) -> bool:
    """Detect non-empty text or extraneous content blocks outside thinking/tool call structures."""
    if content is None:
        return False
    if isinstance(content, str):
        return bool(content.strip())
    if isinstance(content, list):
        for block in content:
            if isinstance(block, str):
                if block.strip():
                    return True
            elif isinstance(block, Mapping):
                block_type = block.get("type")
                if block_type in {"thinking", "reasoning", "tool_use", "tool_call", "function_call"}:
                    continue
                if block_type == "text":
                    text_val = block.get("text", "")
                    if isinstance(text_val, str):
                        if text_val.strip():
                            return True
                    elif text_val:
                        return True
                else:
                    return True
            elif block:
                return True
        return False
    return bool(content)


def _extract_thinking(message: AIMessage) -> str | None:
    raw = message.additional_kwargs.get(REASONING_CONTENT_KEY)
    return raw if isinstance(raw, str) else None


def _canonical_pydantic_model(
    name: str,
    role: RoleName | None,
) -> type[BaseModel] | None:
    if name in HANDLES_BY_NAME:
        return HANDLES_BY_NAME[name].arguments
    if role is not None and name in ROLE_ACTION_SPECS[role]:
        return ROLE_ACTION_SPECS[role][name].arguments
    for specs in ROLE_ACTION_SPECS.values():
        if name in specs:
            return specs[name].arguments
    return None


def _resolve_model_for_validation(
    name: str,
    parameters_schema: Mapping[str, Any],
    *,
    role: RoleName | None,
    validators: Mapping[str, type[BaseModel]] | None,
) -> tuple[type[BaseModel] | None, bool]:
    """Return ``(model_cls, enforce_strictly)``.

    Explicit ``validators`` are always enforced strictly alongside the transmitted schema.
    Canonical H01/A01 models are enforced strictly when the transmitted schema matches their
    canonical JSON Schema (either ``Handle.tool_schema()["function"]["parameters"]`` — including
    inlined ``Window`` definitions — or ``canonical.model_json_schema(by_alias=True)``), and
    hydrated best-effort otherwise so custom test schemas remain authoritative.
    """
    if validators is not None and name in validators:
        return validators[name], True
    canonical = _canonical_pydantic_model(name, role)
    if canonical is None:
        return None, False
    params_dict = dict(parameters_schema)
    if name in HANDLES_BY_NAME:
        try:
            handle_params = HANDLES_BY_NAME[name].tool_schema()["function"]["parameters"]
        except (KeyError, TypeError, ValueError):
            handle_params = None
        if handle_params is not None and handle_params == params_dict:
            return canonical, True
    try:
        canonical_schema = canonical.model_json_schema(by_alias=True)
    except (TypeError, ValueError):
        return canonical, False
    return canonical, canonical_schema == params_dict


def _validate_args_for_action(
    name: str,
    raw_args: dict[str, Any],
    parameters_schema: Mapping[str, Any],
    *,
    role: RoleName | None,
    validators: Mapping[str, type[BaseModel]] | None,
) -> tuple[ValidationProblem | None, BaseModel | None]:
    model_cls, enforce_model = _resolve_model_for_validation(
        name,
        parameters_schema,
        role=role,
        validators=validators,
    )
    problem, parsed = validate_arguments_against_schema(
        raw_args,
        parameters_schema,
        action_name=name,
        pydantic_model=model_cls if enforce_model else None,
    )
    if problem is not None:
        return problem, None
    if parsed is None and model_cls is not None:
        try:
            parsed = model_cls.model_validate(raw_args, strict=True)
        except ValidationError:
            parsed = None
    return None, parsed


def _next_local_call_id(call_id_factory: Callable[[], str] | None) -> str:
    if call_id_factory is not None:
        return call_id_factory()
    return f"local-{uuid4().hex}"


def _inspect_single_call(
    *,
    message: AIMessage,
    raw_item: Any | None,
    has_raw_item: bool,
    valid_calls: Sequence[Mapping[str, Any]],
    invalid_calls: Sequence[Mapping[str, Any]],
    pos_to_local_id: Mapping[int, str],
    local_id_map: Mapping[str, int],
    tool_schemas: Mapping[str, dict[str, Any]],
    thinking: str | None,
    role: RoleName | None,
    validators: Mapping[str, type[BaseModel]] | None,
    force_struct_bad: bool = False,
    call_id_factory: Callable[[], str] | None = None,
) -> ReplyInspection:
    struct_bad = force_struct_bad
    name_missing_or_empty = False
    candidate_name: str | None = None
    args_dict: dict[str, Any] | None = None
    args_broken = False
    call_id: str | None = None
    is_local_id = False
    raw_calls_tuple: tuple[dict[str, Any], ...] | None = None

    if has_raw_item:
        if isinstance(raw_item, dict):
            raw_calls_tuple = (deepcopy(raw_item),)
            if "type" in raw_item and raw_item["type"] is not None and raw_item["type"] != "function":
                struct_bad = True
            if "id" in raw_item and raw_item["id"] is not None and not isinstance(raw_item["id"], str):
                struct_bad = True

            fn = raw_item.get("function")
            if "function" not in raw_item or not isinstance(fn, dict):
                struct_bad = True
                args_broken = True
            else:
                if "name" not in fn or fn["name"] is None or fn["name"] == "":
                    name_missing_or_empty = True
                elif not isinstance(fn["name"], str):
                    struct_bad = True
                else:
                    candidate_name = fn["name"]

                if "arguments" not in fn or not isinstance(fn["arguments"], dict):
                    args_broken = True
                else:
                    try:
                        assert_valid_json_tree(fn["arguments"])
                        args_dict = deepcopy(fn["arguments"])
                    except NonJsonValueError:
                        args_broken = True
        else:
            struct_bad = True
            args_broken = True

        # Reconcile with decoded fields when present
        if len(valid_calls) == 1 and len(invalid_calls) == 0:
            dec_name = valid_calls[0].get("name")
            if (
                candidate_name is not None
                and isinstance(dec_name, str)
                and dec_name != candidate_name
            ):
                struct_bad = True
                candidate_name = None
        elif (
            len(valid_calls) == 0
            and len(invalid_calls) == 1
            and not struct_bad
            and not name_missing_or_empty
            and args_dict is not None
        ):
            # Decoder explicitly classified this position as invalid_tool_call
            args_broken = True
            args_dict = None

        # Resolve call_id (prefer client local map, then raw id, then decoded id)
        if 0 in pos_to_local_id:
            call_id = pos_to_local_id[0]
            is_local_id = True
        elif isinstance(raw_item, dict) and isinstance(raw_item.get("id"), str) and raw_item["id"]:
            call_id = raw_item["id"]
            is_local_id = call_id in local_id_map
        elif valid_calls and isinstance(valid_calls[0].get("id"), str) and valid_calls[0]["id"]:
            call_id = valid_calls[0]["id"]
            is_local_id = call_id in local_id_map
        elif invalid_calls and isinstance(invalid_calls[0].get("id"), str) and invalid_calls[0]["id"]:
            call_id = invalid_calls[0]["id"]
            is_local_id = call_id in local_id_map
        else:
            call_id = _next_local_call_id(call_id_factory)
            is_local_id = True
    else:
        # Synthetic AIMessage without additional_kwargs["ollama_tool_calls"]
        if len(valid_calls) == 1 and len(invalid_calls) == 0:
            tc = valid_calls[0]
            if not isinstance(tc, Mapping):
                struct_bad = True
                args_broken = True
            else:
                raw_name = tc.get("name")
                if "name" not in tc or raw_name is None or raw_name == "":
                    name_missing_or_empty = True
                elif not isinstance(raw_name, str):
                    struct_bad = True
                else:
                    candidate_name = raw_name

                raw_args = tc.get("args")
                if "args" not in tc or not isinstance(raw_args, dict):
                    args_broken = True
                else:
                    try:
                        assert_valid_json_tree(raw_args)
                        args_dict = deepcopy(raw_args)
                    except NonJsonValueError:
                        args_broken = True

                raw_id = tc.get("id")
                if 0 in pos_to_local_id:
                    call_id = pos_to_local_id[0]
                    is_local_id = True
                elif isinstance(raw_id, str) and raw_id:
                    call_id = raw_id
                    is_local_id = call_id in local_id_map
                elif raw_id is not None and not isinstance(raw_id, str):
                    struct_bad = True
                    call_id = _next_local_call_id(call_id_factory)
                    is_local_id = True
                else:
                    call_id = _next_local_call_id(call_id_factory)
                    is_local_id = True
        elif len(invalid_calls) == 1 and len(valid_calls) == 0:
            itc = invalid_calls[0]
            args_broken = True
            if not isinstance(itc, Mapping):
                struct_bad = True
            else:
                raw_name = itc.get("name")
                if "name" not in itc or raw_name is None or raw_name == "":
                    name_missing_or_empty = True
                elif not isinstance(raw_name, str):
                    struct_bad = True
                else:
                    candidate_name = raw_name

                raw_id = itc.get("id")
                if 0 in pos_to_local_id:
                    call_id = pos_to_local_id[0]
                    is_local_id = True
                elif isinstance(raw_id, str) and raw_id:
                    call_id = raw_id
                    is_local_id = call_id in local_id_map
                else:
                    call_id = _next_local_call_id(call_id_factory)
                    is_local_id = True
        else:
            struct_bad = True
            args_broken = True

    recognized_name = (
        candidate_name
        if isinstance(candidate_name, str) and candidate_name in tool_schemas
        else None
    )
    params_schema = deepcopy(tool_schemas[recognized_name]) if recognized_name is not None else None
    local_map_copy = dict(local_id_map) if local_id_map else None

    # Priority 2: extraneous text or non-thinking content alongside single call
    if _has_extraneous_content(message.content):
        template: DiagnosticTemplateKind = (
            "known_invalid" if recognized_name is not None else "no_single_name"
        )
        return ReplyInspection(
            count=1,
            fmt_json=False,
            fmt_schema=False,
            format_valid=False,
            recognized_name=recognized_name,
            raw_name=candidate_name,
            call_id=call_id,
            is_local_call_id=is_local_id,
            raw_arguments=args_dict if recognized_name is not None else None,
            thinking=thinking,
            parameters_schema=params_schema,
            problem=problem_extra_text(),
            template=template,
            raw_ollama_tool_calls=raw_calls_tuple,
            local_tool_call_id_map=local_map_copy,
        )

    # Priority 3: malformed structure of single position or non-string name
    if struct_bad:
        template = "known_invalid" if recognized_name is not None else "no_single_name"
        return ReplyInspection(
            count=1,
            fmt_json=False,
            fmt_schema=False,
            format_valid=False,
            recognized_name=recognized_name,
            raw_name=candidate_name,
            call_id=call_id,
            is_local_call_id=is_local_id,
            raw_arguments=args_dict if recognized_name is not None else None,
            thinking=thinking,
            parameters_schema=params_schema,
            problem=problem_malformed_call(),
            template=template,
            raw_ollama_tool_calls=raw_calls_tuple,
            local_tool_call_id_map=local_map_copy,
        )

    # Priority 4: missing, empty, or disallowed action name (literal comparison)
    if name_missing_or_empty or recognized_name is None:
        # Structurally valid object call with unknown/disallowed name => fmt_json=1, fmt_schema=0
        structurally_valid_unknown = (
            not name_missing_or_empty
            and isinstance(candidate_name, str)
            and bool(candidate_name)
            and (args_dict is not None)
            and (not args_broken)
        )
        return ReplyInspection(
            count=1,
            fmt_json=structurally_valid_unknown,
            fmt_schema=False,
            format_valid=False,
            recognized_name=None,
            raw_name=candidate_name,
            call_id=call_id,
            is_local_call_id=is_local_id,
            raw_arguments=None,
            thinking=thinking,
            parameters_schema=None,
            problem=problem_unknown_name(),
            template="no_single_name",
            raw_ollama_tool_calls=raw_calls_tuple,
            local_tool_call_id_map=local_map_copy,
        )

    # Priority 5a: recognized action name, but missing/corrupted/non-object arguments
    if args_broken or args_dict is None:
        return ReplyInspection(
            count=1,
            fmt_json=False,
            fmt_schema=False,
            format_valid=False,
            recognized_name=recognized_name,
            raw_name=candidate_name,
            call_id=call_id,
            is_local_call_id=is_local_id,
            raw_arguments=None,
            thinking=thinking,
            parameters_schema=params_schema,
            problem=problem_malformed_arguments(),
            template="known_invalid",
            raw_ollama_tool_calls=raw_calls_tuple,
            local_tool_call_id_map=local_map_copy,
        )

    # Priority 5b: strict validation against the transmitted function.parameters schema
    assert params_schema is not None
    schema_problem, parsed_model = _validate_args_for_action(
        recognized_name,
        args_dict,
        params_schema,
        role=role,
        validators=validators,
    )
    if schema_problem is not None:
        return ReplyInspection(
            count=1,
            fmt_json=True,
            fmt_schema=False,
            format_valid=False,
            recognized_name=recognized_name,
            raw_name=candidate_name,
            call_id=call_id,
            is_local_call_id=is_local_id,
            raw_arguments=args_dict,
            thinking=thinking,
            parameters_schema=params_schema,
            problem=schema_problem,
            template="known_invalid",
            parsed_model=None,
            raw_ollama_tool_calls=raw_calls_tuple,
            local_tool_call_id_map=local_map_copy,
        )

    return ReplyInspection(
        count=1,
        fmt_json=True,
        fmt_schema=True,
        format_valid=True,
        recognized_name=recognized_name,
        raw_name=candidate_name,
        call_id=call_id,
        is_local_call_id=is_local_id,
        raw_arguments=args_dict,
        thinking=thinking,
        parameters_schema=params_schema,
        problem=None,
        template=None,
        parsed_model=parsed_model,
        raw_ollama_tool_calls=raw_calls_tuple,
        local_tool_call_id_map=local_map_copy,
    )


def parse_reply_message(
    message: AIMessage,
    tools: Sequence[Mapping[str, Any]],
    *,
    role: RoleName | None = None,
    validators: Mapping[str, type[BaseModel]] | None = None,
    call_id_factory: Callable[[], str] | None = None,
) -> ReplyInspection:
    """Parse and validate a single ``AIMessage`` through Priorities 1–5 (format & schema)."""
    _, tool_schemas = _index_tools(tools)
    thinking = _extract_thinking(message)
    valid_calls = list(message.tool_calls or ())
    invalid_calls = list(message.invalid_tool_calls or ())
    local_id_map = local_tool_call_ids(message)
    pos_to_local_id = {pos: cid for cid, pos in local_id_map.items()}

    has_raw_key = RAW_TOOL_CALLS_KEY in message.additional_kwargs
    raw_calls = message.additional_kwargs.get(RAW_TOOL_CALLS_KEY) if has_raw_key else None

    if has_raw_key and raw_calls is not None:
        if not isinstance(raw_calls, list):
            decoded_count = len(valid_calls) + len(invalid_calls)
            if decoded_count > 1:
                return ReplyInspection(
                    count=decoded_count,
                    fmt_json=False,
                    fmt_schema=False,
                    format_valid=False,
                    recognized_name=None,
                    raw_name=None,
                    call_id=None,
                    is_local_call_id=False,
                    raw_arguments=None,
                    thinking=thinking,
                    parameters_schema=None,
                    problem=problem_multiple_tool_calls(decoded_count),
                    template="no_single_name",
                )
            return _inspect_single_call(
                message=message,
                raw_item=None,
                has_raw_item=False,
                valid_calls=valid_calls,
                invalid_calls=invalid_calls,
                pos_to_local_id=pos_to_local_id,
                local_id_map=local_id_map,
                tool_schemas=tool_schemas,
                thinking=thinking,
                role=role,
                validators=validators,
                force_struct_bad=True,
                call_id_factory=call_id_factory,
            )

        raw_count = len(raw_calls)
        decoded_count = len(valid_calls) + len(invalid_calls)
        if raw_count == 0:
            if decoded_count == 0:
                return ReplyInspection(
                    count=0,
                    fmt_json=False,
                    fmt_schema=False,
                    format_valid=False,
                    recognized_name=None,
                    raw_name=None,
                    call_id=None,
                    is_local_call_id=False,
                    raw_arguments=None,
                    thinking=thinking,
                    parameters_schema=None,
                    problem=problem_no_tool_call(),
                    template="no_single_name",
                )
            if decoded_count > 1:
                return ReplyInspection(
                    count=decoded_count,
                    fmt_json=False,
                    fmt_schema=False,
                    format_valid=False,
                    recognized_name=None,
                    raw_name=None,
                    call_id=None,
                    is_local_call_id=False,
                    raw_arguments=None,
                    thinking=thinking,
                    parameters_schema=None,
                    problem=problem_multiple_tool_calls(decoded_count),
                    template="no_single_name",
                )
            return _inspect_single_call(
                message=message,
                raw_item=None,
                has_raw_item=False,
                valid_calls=valid_calls,
                invalid_calls=invalid_calls,
                pos_to_local_id=pos_to_local_id,
                local_id_map=local_id_map,
                tool_schemas=tool_schemas,
                thinking=thinking,
                role=role,
                validators=validators,
                force_struct_bad=True,
                call_id_factory=call_id_factory,
            )

        if raw_count > 1:
            return ReplyInspection(
                count=raw_count,
                fmt_json=False,
                fmt_schema=False,
                format_valid=False,
                recognized_name=None,
                raw_name=None,
                call_id=None,
                is_local_call_id=False,
                raw_arguments=None,
                thinking=thinking,
                parameters_schema=None,
                problem=problem_multiple_tool_calls(raw_count),
                template="no_single_name",
            )

        return _inspect_single_call(
            message=message,
            raw_item=raw_calls[0],
            has_raw_item=True,
            valid_calls=valid_calls,
            invalid_calls=invalid_calls,
            pos_to_local_id=pos_to_local_id,
            local_id_map=local_id_map,
            tool_schemas=tool_schemas,
            thinking=thinking,
            role=role,
            validators=validators,
            call_id_factory=call_id_factory,
        )

    # No raw ollama_tool_calls field: inspect decoded tool_calls + invalid_tool_calls
    total = len(valid_calls) + len(invalid_calls)
    if total == 0:
        return ReplyInspection(
            count=0,
            fmt_json=False,
            fmt_schema=False,
            format_valid=False,
            recognized_name=None,
            raw_name=None,
            call_id=None,
            is_local_call_id=False,
            raw_arguments=None,
            thinking=thinking,
            parameters_schema=None,
            problem=problem_no_tool_call(),
            template="no_single_name",
        )
    if total > 1:
        return ReplyInspection(
            count=total,
            fmt_json=False,
            fmt_schema=False,
            format_valid=False,
            recognized_name=None,
            raw_name=None,
            call_id=None,
            is_local_call_id=False,
            raw_arguments=None,
            thinking=thinking,
            parameters_schema=None,
            problem=problem_multiple_tool_calls(total),
            template="no_single_name",
        )
    return _inspect_single_call(
        message=message,
        raw_item=None,
        has_raw_item=False,
        valid_calls=valid_calls,
        invalid_calls=invalid_calls,
        pos_to_local_id=pos_to_local_id,
        local_id_map=local_id_map,
        tool_schemas=tool_schemas,
        thinking=thinking,
        role=role,
        validators=validators,
        call_id_factory=call_id_factory,
    )


# ---------------------------------------------------------------------------
# Priority 6: Pre-Execution Graph State Conditions
# ---------------------------------------------------------------------------


def _extract_ref_fields(ref: Any) -> tuple[str | None, str, str, tuple[str, ...]]:
    """Extract ``(server_id, server_name, ip, tags)`` from a ResolvedServerRef / projection / dict."""
    if isinstance(ref, OrchestratorServerProjection):
        return None, ref.server_name, ref.ip, ref.tags
    if isinstance(ref, Mapping):
        sid = ref.get("server_id")
        sname = ref.get("server-name") or ref.get("server_name")
        ip = ref.get("ip") or ref.get("conn_ip")
        raw_tags = ref.get("tags", ())
        tags = tuple(raw_tags) if isinstance(raw_tags, (list, tuple)) else ()
        return (
            sid if isinstance(sid, str) and sid else None,
            str(sname) if sname is not None else "",
            str(ip) if ip is not None else "",
            tags,
        )
    sid = getattr(ref, "server_id", None)
    sname = getattr(ref, "server_name", "")
    ip = getattr(ref, "ip", getattr(ref, "conn_ip", ""))
    raw_tags = getattr(ref, "tags", ())
    tags = tuple(raw_tags) if isinstance(raw_tags, (list, tuple)) else ()
    return (
        sid if isinstance(sid, str) and sid else None,
        str(sname),
        str(ip),
        tags,
    )


def _lookup_server_id_from_resolver(
    resolver: ServerResolverSource | None,
    server_name: str,
    canonical_ip: str,
) -> tuple[str | None, tuple[str, ...] | None, bool]:
    """Resolve internal ``(server_id, tags, found)`` via an optional resolver without touching SSH."""
    if resolver is None:
        return None, None, True

    if isinstance(resolver, ServerDelegateResolverProtocol):
        try:
            resolved = resolver.resolve_server_for_delegate(server_name, canonical_ip=canonical_ip)
        except (ServerNotFoundError, AmbiguousServerNameError, ServerValidationError, LookupError, ValueError):
            return None, None, False
        sid, _, _, tags = _extract_ref_fields(resolved)
        return sid, tags, True

    if callable(resolver):
        try:
            resolved = resolver(server_name, canonical_ip)
        except (ServerNotFoundError, AmbiguousServerNameError, ServerValidationError, LookupError, ValueError):
            return None, None, False
        if resolved is None:
            return None, None, False
        if isinstance(resolved, str):
            return resolved, None, True
        sid, _, _, tags = _extract_ref_fields(resolved)
        return sid, tags, True

    if isinstance(resolver, Sequence) and not isinstance(resolver, (str, bytes)):
        matches = []
        for item in resolver:
            sid, sname, ip, tags = _extract_ref_fields(item)
            if sname == server_name and ip == canonical_ip:
                matches.append((sid, tags))
        if len(matches) != 1:
            return None, None, False
        return matches[0][0], matches[0][1], True

    return None, None, True


def resolve_delegate_target(
    server_name: str,
    raw_prompt: str,
    *,
    servers: Sequence[OrchestratorServerProjection] = (),
    server_resolver: ServerResolverSource | None = None,
) -> tuple[ResolvedDelegateTarget | None, ValidationProblem | None]:
    """Resolve ``delegate(server-name, prompt)`` against current server records before any SSH check.

    Rules (graphs.md & validation-feedback.md):
    1. Match ``server_name`` among current records. 0 matches -> ``path="server-name"``.
    2. Unique name (1 match) -> select immediately without IP prefix; ``delegation_prompt = raw_prompt``.
    3. Duplicate names (>1 matches) -> require exact first line ``IP <canonical_ip>`` matching
       exactly one candidate AND non-empty delegation text on subsequent line(s); else ``path="prompt"``.
    """
    candidates: list[tuple[OrchestratorServerProjection | None, str | None, str, str, tuple[str, ...]]] = []
    if servers:
        for srv in servers:
            if srv.server_name == server_name:
                candidates.append((srv, None, srv.server_name, srv.ip, srv.tags))
    elif isinstance(server_resolver, Sequence) and not isinstance(server_resolver, (str, bytes)):
        for item in server_resolver:
            sid, sname, ip, tags = _extract_ref_fields(item)
            if sname == server_name:
                item_proj = item if isinstance(item, OrchestratorServerProjection) else None
                candidates.append((item_proj, sid, sname, ip, tags))

    if not candidates:
        return None, problem_state_server_not_found()

    if len(candidates) == 1:
        matched_proj, sid, sname, ip, tags = candidates[0]
        if server_resolver is not None and sid is None:
            resolved_sid, resolved_tags, found = _lookup_server_id_from_resolver(
                server_resolver, sname, ip
            )
            if not found:
                return None, problem_state_server_not_found()
            sid = resolved_sid
            if resolved_tags:
                tags = resolved_tags
        return (
            ResolvedDelegateTarget(
                server_name=sname,
                ip=ip,
                delegation_prompt=raw_prompt,
                raw_prompt=raw_prompt,
                disambiguated_by_ip=False,
                server_id=sid,
                tags=tags,
                projection=matched_proj,
            ),
            None,
        )

    # Duplicate server names: strict first-line "IP <canonical_ip>\n<non-empty body>"
    first_line, sep, rest = raw_prompt.partition("\n")
    first_line_clean = first_line.removesuffix("\r")
    if sep != "\n" or not rest.strip():
        return None, problem_state_delegate_ambiguous()
    if not first_line_clean.startswith("IP "):
        return None, problem_state_delegate_ambiguous()
    candidate_ip = first_line_clean[3:]
    if not candidate_ip or any(ch.isspace() for ch in candidate_ip):
        return None, problem_state_delegate_ambiguous()

    ip_matches = [c for c in candidates if c[3] == candidate_ip]
    if len(ip_matches) != 1:
        return None, problem_state_delegate_ambiguous()

    matched_proj, sid, sname, ip, tags = ip_matches[0]
    if server_resolver is not None and sid is None:
        resolved_sid, resolved_tags, found = _lookup_server_id_from_resolver(
            server_resolver, sname, ip
        )
        if not found:
            return None, problem_state_delegate_ambiguous()
        sid = resolved_sid
        if resolved_tags:
            tags = resolved_tags

    return (
        ResolvedDelegateTarget(
            server_name=sname,
            ip=ip,
            delegation_prompt=rest,
            raw_prompt=raw_prompt,
            disambiguated_by_ip=True,
            server_id=sid,
            tags=tags,
            projection=matched_proj,
        ),
        None,
    )


def validate_submit_state(raw_args: Mapping[str, Any]) -> ValidationProblem | None:
    """Priority 6 state checks for inspector ``submit(full-desc, tags, tags-full-desc)``."""
    tags = raw_args.get("tags")
    tags_full_desc = raw_args.get("tags-full-desc")
    full_desc = raw_args.get("full-desc")
    if not isinstance(tags, list) or not isinstance(tags_full_desc, Mapping):
        return problem_state_other("arguments")

    # 1. Mandatory 'host' tag
    if "host" not in tags:
        return problem_state_missing_host()

    # 2. Missing keys in tags-full-desc (Unicode code-point order)
    tag_set = set(tags)
    desc_keys = set(tags_full_desc.keys())
    missing = sorted(tag_set - desc_keys)
    if missing:
        return problem_state_missing_tag_description(
            format_field_path(("tags-full-desc", missing[0]))
        )

    # 3. Extra keys in tags-full-desc (Unicode code-point order -> [extra:1])
    extra = sorted(desc_keys - tag_set)
    if extra:
        return problem_state_extra_tag_description("tags-full-desc[extra:1]")

    # 4. Remaining artifact invariants (no duplicate tags, no whitespace-only values)
    if len(tag_set) != len(tags):
        return problem_state_other("tags")
    if any(not isinstance(t, str) or not t.strip() for t in tags):
        return problem_state_other("tags")
    if not isinstance(full_desc, str) or count_words(full_desc) < 1:
        return problem_state_other("full-desc")
    for tag in sorted(tag_set):
        val = tags_full_desc[tag]
        if not isinstance(val, str) or count_words(val) < 1:
            return problem_state_other(format_field_path(("tags-full-desc", tag)))
    return None


def validate_confirmation_state(
    raw_args: Mapping[str, Any],
    artifact: InspectorArtifact | None,
) -> ValidationProblem | None:
    """Priority 6 state checks for curator ``confirmation(short-desc, server-name, tags-short-desc)``."""
    if artifact is None:
        return problem_state_other("arguments")

    tags_short_desc = raw_args.get("tags-short-desc")
    server_name = raw_args.get("server-name")
    short_desc = raw_args.get("short-desc")
    if (
        not isinstance(tags_short_desc, Mapping)
        or not isinstance(server_name, str)
        or not isinstance(short_desc, str)
    ):
        return problem_state_other("arguments")

    # 1. Key match against artifact.tags: missing first, then extra, each sorted by Unicode
    expected_tags = set(artifact.tags)
    provided_keys = set(tags_short_desc.keys())

    missing = sorted(expected_tags - provided_keys)
    if missing:
        return problem_state_missing_tag_description(
            format_field_path(("tags-short-desc", missing[0]))
        )

    extra = sorted(provided_keys - expected_tags)
    if extra:
        return problem_state_extra_tag_description("tags-short-desc[extra:1]")

    # 2. Word counts: server-name (1..4), short-desc (1..49), tags-short-desc (1..30) by Unicode tag
    name_words = count_words(server_name)
    if not (1 <= name_words <= 4):
        return problem_state_word_limit("server-name", 1, 4)

    short_words = count_words(short_desc)
    if not (1 <= short_words <= 49):
        return problem_state_word_limit("short-desc", 1, 49)

    for tag in sorted(expected_tags):
        val = tags_short_desc[tag]
        words = count_words(val) if isinstance(val, str) else 0
        if not (1 <= words <= 30):
            return problem_state_word_limit(
                format_field_path(("tags-short-desc", tag)),
                1,
                30,
            )

    return None


def validate_state_conditions(
    inspection: ReplyInspection,
    *,
    role: RoleName,
    state: WorkGraphState | LocalAgentRunState | AddGraphState | None = None,
    servers: Sequence[OrchestratorServerProjection] | None = None,
    server_resolver: ServerResolverSource | None = None,
    artifact: InspectorArtifact | None = None,
) -> ReplyInspection:
    """Run Priority 6 graph-state checks after schema validation passes (preserving fmt_schema=1)."""
    if inspection.problem is not None or not inspection.passed_schema:
        return inspection
    assert inspection.recognized_name is not None
    assert inspection.raw_arguments is not None

    name = inspection.recognized_name
    raw_args = inspection.raw_arguments

    if role == "orchestrator" and name == "delegate":
        effective_servers: Sequence[OrchestratorServerProjection] = (
            servers
            if servers is not None
            else (state.servers if isinstance(state, WorkGraphState) else ())
        )
        target, state_problem = resolve_delegate_target(
            str(raw_args["server-name"]),
            str(raw_args["prompt"]),
            servers=effective_servers,
            server_resolver=server_resolver,
        )
        if state_problem is not None:
            return ReplyInspection(
                count=inspection.count,
                fmt_json=True,
                fmt_schema=True,
                format_valid=True,
                recognized_name=inspection.recognized_name,
                raw_name=inspection.raw_name,
                call_id=inspection.call_id,
                is_local_call_id=inspection.is_local_call_id,
                raw_arguments=inspection.raw_arguments,
                thinking=inspection.thinking,
                parameters_schema=inspection.parameters_schema,
                problem=state_problem,
                template="known_invalid",
                parsed_model=inspection.parsed_model,
                delegate_target=None,
                raw_ollama_tool_calls=inspection.raw_ollama_tool_calls,
                local_tool_call_id_map=inspection.local_tool_call_id_map,
            )
        return ReplyInspection(
            count=inspection.count,
            fmt_json=True,
            fmt_schema=True,
            format_valid=True,
            recognized_name=inspection.recognized_name,
            raw_name=inspection.raw_name,
            call_id=inspection.call_id,
            is_local_call_id=inspection.is_local_call_id,
            raw_arguments=inspection.raw_arguments,
            thinking=inspection.thinking,
            parameters_schema=inspection.parameters_schema,
            problem=None,
            template=None,
            parsed_model=inspection.parsed_model,
            delegate_target=target,
            raw_ollama_tool_calls=inspection.raw_ollama_tool_calls,
            local_tool_call_id_map=inspection.local_tool_call_id_map,
        )

    if role == "inspector" and name == "submit":
        state_problem = validate_submit_state(raw_args)
        if state_problem is not None:
            return ReplyInspection(
                count=inspection.count,
                fmt_json=True,
                fmt_schema=True,
                format_valid=True,
                recognized_name=inspection.recognized_name,
                raw_name=inspection.raw_name,
                call_id=inspection.call_id,
                is_local_call_id=inspection.is_local_call_id,
                raw_arguments=inspection.raw_arguments,
                thinking=inspection.thinking,
                parameters_schema=inspection.parameters_schema,
                problem=state_problem,
                template="known_invalid",
                parsed_model=inspection.parsed_model,
                raw_ollama_tool_calls=inspection.raw_ollama_tool_calls,
                local_tool_call_id_map=inspection.local_tool_call_id_map,
            )

    if role == "curator" and name == "confirmation":
        effective_artifact = (
            artifact
            if artifact is not None
            else (state.artifact if isinstance(state, AddGraphState) else None)
        )
        state_problem = validate_confirmation_state(raw_args, effective_artifact)
        if state_problem is not None:
            return ReplyInspection(
                count=inspection.count,
                fmt_json=True,
                fmt_schema=True,
                format_valid=True,
                recognized_name=inspection.recognized_name,
                raw_name=inspection.raw_name,
                call_id=inspection.call_id,
                is_local_call_id=inspection.is_local_call_id,
                raw_arguments=inspection.raw_arguments,
                thinking=inspection.thinking,
                parameters_schema=inspection.parameters_schema,
                problem=state_problem,
                template="known_invalid",
                parsed_model=inspection.parsed_model,
                raw_ollama_tool_calls=inspection.raw_ollama_tool_calls,
                local_tool_call_id_map=inspection.local_tool_call_id_map,
            )

    return inspection


def inspect_turn_outcome(
    outcome: TurnOutcome,
    tools: Sequence[Mapping[str, Any]],
    *,
    role: RoleName,
    state: WorkGraphState | LocalAgentRunState | AddGraphState | None = None,
    validators: Mapping[str, type[BaseModel]] | None = None,
    servers: Sequence[OrchestratorServerProjection] | None = None,
    server_resolver: ServerResolverSource | None = None,
    artifact: InspectorArtifact | None = None,
    call_id_factory: Callable[[], str] | None = None,
) -> TurnInspection:
    """Unified A03 entry point: inspects ``Reply`` (Priorities 1–6) and passes through ``Failure``/``NotSent``."""
    if isinstance(outcome, (Failure, NotSent)):
        return NonReplyInspection(outcome=outcome)
    if not isinstance(outcome, Reply):
        raise TypeError(f"Expected TurnOutcome (Reply | Failure | NotSent), got {type(outcome).__name__}")
    parsed = parse_reply_message(
        outcome.message,
        tools,
        role=role,
        validators=validators,
        call_id_factory=call_id_factory,
    )
    return validate_state_conditions(
        parsed,
        role=role,
        state=state,
        servers=servers,
        server_resolver=server_resolver,
        artifact=artifact,
    )


__all__ = [
    "NonReplyInspection",
    "ReplyInspection",
    "ResolvedDelegateTarget",
    "ServerDelegateResolverProtocol",
    "ServerResolverSource",
    "TurnInspection",
    "inspect_turn_outcome",
    "parse_reply_message",
    "resolve_delegate_target",
    "validate_confirmation_state",
    "validate_state_conditions",
    "validate_submit_state",
]
