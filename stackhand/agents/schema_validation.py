"""Strict JSON Schema + Pydantic argument validation and canonical field path formatting (A03/A04).

Validates raw JSON values directly against the exact ``function.parameters`` schema transmitted in
the turn's ``tools`` snapshot (preserving declaration order, ``$ref``/``$defs``, ``anyOf``/``oneOf``
branch type filtering, strict original JSON types, and canonical path/rule extraction per
``docs/canon/design/validation-feedback.md``).
"""

from __future__ import annotations

import json
import math
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from ipaddress import IPv4Address, IPv6Address
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ValidationError

from stackhand.handles import parse_iso_datetime

JsonTypeName = Literal[
    "null",
    "boolean",
    "integer",
    "number",
    "string",
    "array",
    "object",
]

ProblemKind = Literal[
    "call_count_zero",
    "call_count_multiple",
    "extra_text",
    "malformed_call",
    "unknown_name",
    "malformed_arguments",
    "missing",
    "extra_forbidden",
    "type_mismatch",
    "enum",
    "datetime_window",
    "datetime_as_of",
    "constraint",
    "schema_other",
    "state_server_not_found",
    "state_delegate_ambiguous",
    "state_missing_host",
    "state_missing_tag_desc",
    "state_extra_tag_desc",
    "state_word_limit",
    "state_other",
    "quota_exceeded",
]

_IDENT_SEGMENT_RE = re.compile(r"\A[A-Za-z_][A-Za-z0-9_-]*\Z")
_DATE_RE = re.compile(r"\A\d{4}-\d{2}-\d{2}\Z")
_URI_RE = re.compile(r"\A[A-Za-z][A-Za-z0-9+.-]*:\S+\Z")
_EMAIL_RE = re.compile(r"\A[^@\s]+@[^@\s]+\.[^@\s]+\Z")

# Same-path violation tie-breaker order from validation-feedback.md:
# missing -> type -> enum -> format -> constraint -> other
_KIND_PRIORITY: Mapping[str, int] = {
    "missing": 0,
    "type_mismatch": 1,
    "enum": 2,
    "datetime_window": 3,
    "datetime_as_of": 3,
    "constraint": 4,
    "schema_other": 5,
    "extra_forbidden": 6,
}


class NonJsonValueError(ValueError):
    """Raised when an argument tree contains NaN, Inf, or a non-JSON Python value."""


@dataclass(frozen=True)
class PropertySegment:
    """Known property name taken from the schema or a verified tag set."""

    name: str


@dataclass(frozen=True)
class IndexSegment:
    """0-based array element index."""

    index: int


@dataclass(frozen=True)
class ExtraKeySegment:
    """1-based index of an unknown extra object key in Unicode code-point order."""

    index: int


@dataclass(frozen=True)
class ArbitraryKeySegment:
    """1-based index of an unverified arbitrary map key in Unicode code-point order."""

    index: int


PathSegment = PropertySegment | IndexSegment | ExtraKeySegment | ArbitraryKeySegment


@dataclass(frozen=True)
class ValidationProblem:
    """Single selected diagnostic problem with exact canonical fields."""

    kind: ProblemKind
    path: str | None
    cause: str
    hint: str
    expected: str | None = None
    actual: JsonTypeName | None = None
    values: tuple[Any, ...] | None = None
    rule: Mapping[str, Any] | None = None

    def to_journal_first_problem(self) -> dict[str, Any]:
        """Serialize compact first-problem record for U02 journal events (no raw arg values)."""
        return {
            "kind": self.kind,
            "path": self.path,
            "message": self.cause,
        }


def dumps_diagnostic_json(value: Any) -> str:
    """Serialize ``schema``, ``available``, ``values``, or ``rule`` per validation-feedback.md."""
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )


def _quote_bracket_key(key: str) -> str:
    # json.dumps(..., ensure_ascii=True) escapes all ASCII control chars (0x00..0x1f) and all
    # non-ASCII chars including U+0085, U+2028, U+2029; explicitly escape DEL (0x7f) as well.
    escaped = json.dumps(key, ensure_ascii=True).replace("\x7f", "\\u007f")
    return f"[{escaped}]"


def format_field_path(
    segments: Sequence[PathSegment | str | int],
) -> str:
    """Format an argument path per docs/canon/design/validation-feedback.md lines 23–25."""
    if not segments:
        return "arguments"

    parts: list[str] = []
    for idx, raw_seg in enumerate(segments):
        seg: PathSegment
        if isinstance(raw_seg, str):
            seg = PropertySegment(raw_seg)
        elif isinstance(raw_seg, bool):
            raise TypeError(f"Unsupported boolean path segment: {raw_seg!r}")
        elif isinstance(raw_seg, int):
            seg = IndexSegment(raw_seg)
        else:
            seg = raw_seg

        if isinstance(seg, PropertySegment):
            if _IDENT_SEGMENT_RE.fullmatch(seg.name):
                if idx == 0:
                    parts.append(seg.name)
                else:
                    parts.append(f".{seg.name}")
            else:
                if idx == 0:
                    parts.append("arguments")
                parts.append(_quote_bracket_key(seg.name))
        elif isinstance(seg, IndexSegment):
            if idx == 0:
                parts.append("arguments")
            parts.append(f"[{seg.index}]")
        elif isinstance(seg, ExtraKeySegment):
            if idx == 0:
                parts.append("arguments")
            parts.append(f"[extra:{seg.index}]")
        elif isinstance(seg, ArbitraryKeySegment):
            if idx == 0:
                parts.append("arguments")
            parts.append(f"[key:{seg.index}]")
        else:
            raise TypeError(f"Unsupported path segment: {seg!r}")
    return "".join(parts)


def json_type_of(value: Any) -> JsonTypeName:
    """Return the exact original JSON type name before any coercion (bool before int)."""
    if value is None:
        return "null"
    if type(value) is bool:
        return "boolean"
    if type(value) is int:
        return "integer"
    if type(value) is float:
        if math.isnan(value) or math.isinf(value):
            raise NonJsonValueError("Non-finite float (NaN/Inf) is not valid JSON")
        return "number"
    if type(value) is str:
        return "string"
    if type(value) is list:
        return "array"
    if type(value) is dict:
        return "object"
    raise NonJsonValueError(f"Unsupported non-JSON value type: {type(value).__name__}")


def assert_valid_json_tree(value: Any) -> None:
    """Verify recursively that a Python object tree contains only valid finite JSON values."""
    jtype = json_type_of(value)
    if jtype == "array":
        for item in value:
            assert_valid_json_tree(item)
    elif jtype == "object":
        for key, item in value.items():
            if type(key) is not str:
                raise NonJsonValueError(f"JSON object keys must be strings, got {type(key).__name__}")
            assert_valid_json_tree(item)


def _strict_json_equal(left: Any, right: Any) -> bool:
    """Compare two JSON values strictly (boolean never equals integer/number)."""
    ltype = json_type_of(left)
    rtype = json_type_of(right)
    if ltype == "boolean" or rtype == "boolean":
        return ltype == rtype and left is right
    if ltype in {"integer", "number"} and rtype in {"integer", "number"}:
        return bool(left == right)
    if ltype != rtype:
        return False
    if ltype == "array":
        if len(left) != len(right):
            return False
        return all(_strict_json_equal(a, b) for a, b in zip(left, right, strict=True))
    if ltype == "object":
        if left.keys() != right.keys():
            return False
        return all(_strict_json_equal(left[k], right[k]) for k in left)
    return bool(left == right)


def _type_matches(actual: JsonTypeName, expected: str) -> bool:
    if expected == "number":
        return actual in {"integer", "number"}
    if expected == "integer":
        return actual == "integer"
    return actual == expected


def _resolve_json_pointer(root: Mapping[str, Any], ref: str) -> Mapping[str, Any] | None:
    if not isinstance(ref, str) or not ref.startswith("#"):
        return None
    if ref == "#":
        return root
    if not ref.startswith("#/"):
        return None
    current: Any = root
    for raw_part in ref[2:].split("/"):
        part = raw_part.replace("~1", "/").replace("~0", "~")
        if isinstance(current, Mapping) and part in current:
            current = current[part]
        elif isinstance(current, Sequence) and not isinstance(current, (str, bytes)):
            try:
                current = current[int(part)]
            except (ValueError, IndexError):
                return None
        else:
            return None
    return current if isinstance(current, Mapping) else None


def resolve_schema_node(
    node: Mapping[str, Any],
    root: Mapping[str, Any],
    *,
    _seen: frozenset[str] = frozenset(),
) -> Mapping[str, Any]:
    """Follow local ``$ref`` pointers while preserving sibling keywords and property order."""
    ref = node.get("$ref")
    if not isinstance(ref, str) or ref in _seen:
        return node
    target = _resolve_json_pointer(root, ref)
    if target is None:
        return node
    resolved_target = resolve_schema_node(target, root, _seen=_seen | {ref})
    siblings = {k: v for k, v in node.items() if k != "$ref"}
    if not siblings:
        return resolved_target
    merged = dict(resolved_target)
    merged.update(siblings)
    return merged


def expected_types_of(
    node: Mapping[str, Any],
    root: Mapping[str, Any],
    *,
    _seen: frozenset[str] = frozenset(),
) -> list[str]:
    """Derive allowed JSON type names in declaration order without duplicates."""
    ref = node.get("$ref")
    if isinstance(ref, str) and ref not in _seen:
        target = _resolve_json_pointer(root, ref)
        if target is not None:
            resolved = resolve_schema_node(node, root, _seen=_seen)
            return expected_types_of(resolved, root, _seen=_seen | {ref})

    result: list[str] = []

    def _add(t: str) -> None:
        if t not in result:
            result.append(t)

    raw_type = node.get("type")
    if isinstance(raw_type, str):
        _add(raw_type)
        return result
    if isinstance(raw_type, list):
        for item in raw_type:
            if isinstance(item, str):
                _add(item)
        if result:
            return result

    if "const" in node:
        try:
            _add(json_type_of(node["const"]))
        except NonJsonValueError:
            pass
        return result

    if "enum" in node and isinstance(node["enum"], list):
        for item in node["enum"]:
            try:
                _add(json_type_of(item))
            except NonJsonValueError:
                pass
        if result:
            return result

    for union_key in ("anyOf", "oneOf"):
        branches = node.get(union_key)
        if isinstance(branches, list):
            for branch in branches:
                if isinstance(branch, Mapping):
                    for t in expected_types_of(branch, root, _seen=_seen):
                        _add(t)
            if result:
                return result

    all_of = node.get("allOf")
    if isinstance(all_of, list):
        for sub in all_of:
            if isinstance(sub, Mapping):
                for t in expected_types_of(sub, root, _seen=_seen):
                    _add(t)
        if result:
            return result

    return result


def _branch_accepts_type(
    branch: Mapping[str, Any],
    root: Mapping[str, Any],
    actual_type: JsonTypeName,
) -> bool:
    allowed = expected_types_of(branch, root)
    if not allowed:
        return True
    return any(_type_matches(actual_type, t) for t in allowed)


def _make_missing_problem(path: str) -> ValidationProblem:
    return ValidationProblem(
        kind="missing",
        path=path,
        cause="отсутствует обязательное поле.",
        hint="добавь поле по схеме, используя данные текущей задачи.",
    )


def _make_extra_problem(path: str) -> ValidationProblem:
    return ValidationProblem(
        kind="extra_forbidden",
        path=path,
        cause="передано лишнее поле.",
        hint="убери указанное поле, остальные значения сверь со схемой.",
    )


def _make_type_problem(
    path: str,
    expected_types: Sequence[str],
    actual: JsonTypeName,
) -> ValidationProblem:
    expected_str = " или ".join(expected_types)
    return ValidationProblem(
        kind="type_mismatch",
        path=path,
        cause=f"ожидается {expected_str}, получено {actual}.",
        hint="передай значение указанного типа по схеме.",
        expected=expected_str,
        actual=actual,
    )


def _make_enum_problem(path: str, values: Sequence[Any]) -> ValidationProblem:
    serialized = dumps_diagnostic_json(list(values))
    return ValidationProblem(
        kind="enum",
        path=path,
        cause=f"допустимые значения — {serialized}.",
        hint="выбери одно значение из перечисления.",
        values=tuple(values),
    )


def _make_datetime_problem(
    path: str,
    action_name: str,
) -> ValidationProblem | None:
    if path in {"window.start", "window.end"}:
        return ValidationProblem(
            kind="datetime_window",
            path=path,
            cause="ожидается дата и время ISO 8601 с часовым поясом.",
            hint="передай календарную границу со смещением или Z, сохрани запрошенный период.",
        )
    if action_name == "web.cert_expiry" and path == "as_of":
        return ValidationProblem(
            kind="datetime_as_of",
            path=path,
            cause="ожидается дата и время ISO 8601 с часовым поясом.",
            hint="передай момент расчёта со смещением или Z. Если нужен момент наблюдения, опусти as_of.",
        )
    return None


def _make_constraint_problem(path: str, key: str, value: Any) -> ValidationProblem:
    rule = {key: value}
    serialized = dumps_diagnostic_json(rule)
    return ValidationProblem(
        kind="constraint",
        path=path,
        cause=f"нарушено ограничение поля — {serialized}.",
        hint="приведи значение к указанному ограничению.",
        rule=rule,
    )


def _make_schema_other_problem(path: str) -> ValidationProblem:
    return ValidationProblem(
        kind="schema_other",
        path=path,
        cause="значение поля не соответствует схеме.",
        hint="заново сформируй указанное поле по приложенной схеме.",
    )


def _check_string_format(fmt: str, value: str) -> bool:
    if fmt == "date-time":
        try:
            parse_iso_datetime(value)
        except (TypeError, ValueError):
            return False
        return True
    if fmt == "date":
        if not _DATE_RE.fullmatch(value):
            return False
        try:
            date.fromisoformat(value)
        except ValueError:
            return False
        return True
    if fmt == "uuid":
        try:
            UUID(value)
        except ValueError:
            return False
        return True
    if fmt == "ipv4":
        try:
            IPv4Address(value)
        except ValueError:
            return False
        return True
    if fmt == "ipv6":
        try:
            IPv6Address(value)
        except ValueError:
            return False
        return True
    if fmt == "email":
        return _EMAIL_RE.fullmatch(value) is not None
    if fmt == "uri":
        return _URI_RE.fullmatch(value) is not None
    return True


def _is_multiple_of(value: float, divisor: float) -> bool:
    if divisor <= 0:
        return True
    try:
        remainder = Decimal(str(value)) % Decimal(str(divisor))
    except (InvalidOperation, ZeroDivisionError):
        return False
    return remainder == 0


def _has_duplicate_json_items(items: Sequence[Any]) -> bool:
    for i in range(len(items)):
        for j in range(i + 1, len(items)):
            if _strict_json_equal(items[i], items[j]):
                return True
    return False


def _validate_node(
    value: Any,
    raw_node: Mapping[str, Any],
    root: Mapping[str, Any],
    segments: tuple[PathSegment, ...],
    *,
    action_name: str,
) -> ValidationProblem | None:
    node = resolve_schema_node(raw_node, root)
    path = format_field_path(segments)
    actual_type = json_type_of(value)

    # 1. Explicit type / enum-inferred type on this node (before union or constraints)
    has_union = ("anyOf" in node and isinstance(node["anyOf"], list)) or (
        "oneOf" in node and isinstance(node["oneOf"], list)
    )
    if not has_union:
        expected = expected_types_of(node, root)
        if expected and not any(_type_matches(actual_type, t) for t in expected):
            return _make_type_problem(path, expected, actual_type)
    elif "type" in node:
        raw_t = node["type"]
        explicit_types = [raw_t] if isinstance(raw_t, str) else [t for t in raw_t if isinstance(t, str)]
        if explicit_types and not any(_type_matches(actual_type, t) for t in explicit_types):
            return _make_type_problem(path, explicit_types, actual_type)

    # 2. Union keywords (anyOf / oneOf) per validation-feedback.md line 21
    for union_key in ("anyOf", "oneOf"):
        branches = node.get(union_key)
        if not isinstance(branches, list) or not branches:
            continue

        branch_errors: list[tuple[Mapping[str, Any], ValidationProblem | None]] = []
        for branch in branches:
            if not isinstance(branch, Mapping):
                continue
            err = _validate_node(value, branch, root, segments, action_name=action_name)
            branch_errors.append((branch, err))

        matches = [b for b, err in branch_errors if err is None]
        if union_key == "anyOf":
            if not matches:
                type_matched = [
                    (b, err)
                    for b, err in branch_errors
                    if err is not None and _branch_accepts_type(b, root, actual_type)
                ]
                if not type_matched:
                    union_expected = expected_types_of({union_key: branches}, root)
                    if union_expected:
                        return _make_type_problem(path, union_expected, actual_type)
                    return _make_schema_other_problem(path)
                return type_matched[0][1]
        else:  # oneOf
            if len(matches) == 0:
                type_matched = [
                    (b, err)
                    for b, err in branch_errors
                    if err is not None and _branch_accepts_type(b, root, actual_type)
                ]
                if not type_matched:
                    union_expected = expected_types_of({union_key: branches}, root)
                    if union_expected:
                        return _make_type_problem(path, union_expected, actual_type)
                    return _make_schema_other_problem(path)
                return type_matched[0][1]
            if len(matches) > 1:
                return _make_schema_other_problem(path)

    # 3. allOf
    all_of = node.get("allOf")
    if isinstance(all_of, list):
        for sub in all_of:
            if isinstance(sub, Mapping):
                err = _validate_node(value, sub, root, segments, action_name=action_name)
                if err is not None:
                    return err

    # 4. const / enum (priority: enumeration)
    if "const" in node and not _strict_json_equal(value, node["const"]):
        return _make_enum_problem(path, [node["const"]])
    if "enum" in node and isinstance(node["enum"], list) and not any(
        _strict_json_equal(value, candidate) for candidate in node["enum"]
    ):
        return _make_enum_problem(path, node["enum"])

    # 5. format (priority: format)
    fmt = node.get("format")
    if isinstance(fmt, str) and actual_type == "string" and not _check_string_format(fmt, value):
        if fmt == "date-time":
            special = _make_datetime_problem(path, action_name)
            if special is not None:
                return special
        return _make_constraint_problem(path, "format", fmt)

    # 6. Value & container constraints in exact schema declaration order
    for kw, kw_val in node.items():
        if actual_type in {"integer", "number"}:
            if kw == "minimum" and isinstance(kw_val, (int, float)) and type(kw_val) is not bool:
                if value < kw_val:
                    return _make_constraint_problem(path, "minimum", kw_val)
            elif kw == "maximum" and isinstance(kw_val, (int, float)) and type(kw_val) is not bool:
                if value > kw_val:
                    return _make_constraint_problem(path, "maximum", kw_val)
            elif kw == "exclusiveMinimum" and isinstance(kw_val, (int, float)) and type(kw_val) is not bool:
                if value <= kw_val:
                    return _make_constraint_problem(path, "exclusiveMinimum", kw_val)
            elif kw == "exclusiveMaximum" and isinstance(kw_val, (int, float)) and type(kw_val) is not bool:
                if value >= kw_val:
                    return _make_constraint_problem(path, "exclusiveMaximum", kw_val)
            elif (
                kw == "multipleOf"
                and isinstance(kw_val, (int, float))
                and type(kw_val) is not bool
                and not _is_multiple_of(value, kw_val)
            ):
                return _make_constraint_problem(path, "multipleOf", kw_val)
        elif actual_type == "string":
            if kw == "minLength" and type(kw_val) is int:
                if len(value) < kw_val:
                    return _make_constraint_problem(path, "minLength", kw_val)
            elif kw == "maxLength" and type(kw_val) is int:
                if len(value) > kw_val:
                    return _make_constraint_problem(path, "maxLength", kw_val)
            elif kw == "pattern" and isinstance(kw_val, str) and re.search(kw_val, value) is None:
                return _make_constraint_problem(path, "pattern", kw_val)
        elif actual_type == "array":
            if kw == "minItems" and type(kw_val) is int:
                if len(value) < kw_val:
                    return _make_constraint_problem(path, "minItems", kw_val)
            elif kw == "maxItems" and type(kw_val) is int:
                if len(value) > kw_val:
                    return _make_constraint_problem(path, "maxItems", kw_val)
            elif kw == "uniqueItems" and kw_val is True and _has_duplicate_json_items(value):
                return _make_schema_other_problem(path)
        elif actual_type == "object":
            if kw == "minProperties" and type(kw_val) is int:
                if len(value) < kw_val:
                    return _make_constraint_problem(path, "minProperties", kw_val)
            elif kw == "maxProperties" and type(kw_val) is int and len(value) > kw_val:
                return _make_constraint_problem(path, "maxProperties", kw_val)

    # 7. not keyword
    if "not" in node and isinstance(node["not"], Mapping):
        sub_err = _validate_node(value, node["not"], root, segments, action_name=action_name)
        if sub_err is None:
            return _make_schema_other_problem(path)

    # 8. Recurse into container children (after container's own checks)
    if actual_type == "array":
        prefix_items = node.get("prefixItems")
        items_schema = node.get("items")
        for idx, item in enumerate(value):
            item_seg = segments + (IndexSegment(idx),)
            if isinstance(prefix_items, list) and idx < len(prefix_items):
                sub_schema = prefix_items[idx]
                if isinstance(sub_schema, Mapping):
                    err = _validate_node(item, sub_schema, root, item_seg, action_name=action_name)
                    if err is not None:
                        return err
                elif sub_schema is False:
                    return _make_schema_other_problem(format_field_path(item_seg))
            elif isinstance(items_schema, Mapping):
                err = _validate_node(item, items_schema, root, item_seg, action_name=action_name)
                if err is not None:
                    return err
            elif items_schema is False:
                return _make_schema_other_problem(format_field_path(item_seg))

    elif actual_type == "object":
        raw_props = node.get("properties")
        properties: Mapping[str, Any] = raw_props if isinstance(raw_props, Mapping) else {}
        raw_required = node.get("required")
        required: list[str] = (
            [r for r in raw_required if isinstance(r, str)]
            if isinstance(raw_required, list)
            else []
        )
        required_set = set(required)

        # Phase A: Declared properties in exact declaration order, depth-first.
        for prop_name, prop_schema in properties.items():
            prop_seg = segments + (PropertySegment(prop_name),)
            if prop_name not in value:
                if prop_name in required_set:
                    return _make_missing_problem(format_field_path(prop_seg))
                continue
            if isinstance(prop_schema, Mapping):
                err = _validate_node(
                    value[prop_name], prop_schema, root, prop_seg, action_name=action_name
                )
                if err is not None:
                    return err
            elif prop_schema is False:
                return _make_schema_other_problem(format_field_path(prop_seg))

        # Phase B: Required keys not listed in `properties`, in `required` order.
        for req_name in required:
            if req_name in properties:
                continue
            req_seg = segments + (PropertySegment(req_name),)
            if req_name not in value:
                return _make_missing_problem(format_field_path(req_seg))

        # Phase C: Undeclared keys in Unicode code-point order.
        extra_keys = sorted(k for k in value if k not in properties)
        addl = node.get("additionalProperties", True)
        if addl is False:
            if extra_keys:
                extra_seg = segments + (ExtraKeySegment(1),)
                return _make_extra_problem(format_field_path(extra_seg))
        elif extra_keys:
            all_sorted_keys = sorted(value.keys())
            key_ranks = {k: i for i, k in enumerate(all_sorted_keys, start=1)}
            prop_names_schema = node.get("propertyNames")
            for k in extra_keys:
                child_seg = (
                    segments + (PropertySegment(k),)
                    if k in required_set
                    else segments + (ArbitraryKeySegment(key_ranks[k]),)
                )
                if isinstance(prop_names_schema, Mapping):
                    err = _validate_node(
                        k, prop_names_schema, root, child_seg, action_name=action_name
                    )
                    if err is not None:
                        return err
                if isinstance(addl, Mapping):
                    err = _validate_node(
                        value[k], addl, root, child_seg, action_name=action_name
                    )
                    if err is not None:
                        return err

    return None


def _lookup_schema_at_loc(
    root: Mapping[str, Any],
    loc: Sequence[str | int],
    raw_value: Any,
) -> tuple[Mapping[str, Any] | None, tuple[PathSegment, ...], Any]:
    """Walk a Pydantic error ``loc`` alongside the transmitted schema and raw JSON value."""
    node: Mapping[str, Any] | None = resolve_schema_node(root, root)
    current_val: Any = raw_value
    segments: list[PathSegment] = []

    for part in loc:
        if node is None:
            if type(part) is int:
                segments.append(IndexSegment(part))
            else:
                segments.append(PropertySegment(str(part)))
            continue

        node = resolve_schema_node(node, root)
        # Skip internal Pydantic union branch names (e.g. 'int', 'str', 'Window', 'function-after[...]').
        if ("anyOf" in node or "oneOf" in node) and isinstance(part, str):
            branches = node.get("anyOf") or node.get("oneOf") or []
            props = node.get("properties")
            if not (isinstance(props, Mapping) and part in props):
                try:
                    actual_t = json_type_of(current_val)
                except NonJsonValueError:
                    actual_t = None
                matched_branch: Mapping[str, Any] | None = None
                if actual_t is not None:
                    for b in branches:
                        if isinstance(b, Mapping) and _branch_accepts_type(b, root, actual_t):
                            matched_branch = resolve_schema_node(b, root)
                            break
                if matched_branch is not None:
                    node = matched_branch
                    continue

        if type(part) is int:
            segments.append(IndexSegment(part))
            if isinstance(current_val, list) and 0 <= part < len(current_val):
                current_val = current_val[part]
            else:
                current_val = None
            items = node.get("items")
            node = resolve_schema_node(items, root) if isinstance(items, Mapping) else None
        else:
            key = str(part)
            props = node.get("properties")
            req = node.get("required")
            req_set = set(req) if isinstance(req, list) else set()
            if isinstance(props, Mapping) and key in props:
                segments.append(PropertySegment(key))
                next_schema = props[key]
                node = resolve_schema_node(next_schema, root) if isinstance(next_schema, Mapping) else None
            elif key in req_set:
                segments.append(PropertySegment(key))
                addl = node.get("additionalProperties")
                node = resolve_schema_node(addl, root) if isinstance(addl, Mapping) else None
            elif node.get("additionalProperties") is False:
                if isinstance(current_val, Mapping):
                    declared = set(props.keys()) if isinstance(props, Mapping) else set()
                    extra_sorted = sorted(k for k in current_val if k not in declared)
                    rank = extra_sorted.index(key) + 1 if key in extra_sorted else 1
                else:
                    rank = 1
                segments.append(ExtraKeySegment(rank))
                node = None
            else:
                if isinstance(current_val, Mapping):
                    all_sorted = sorted(current_val.keys())
                    rank = all_sorted.index(key) + 1 if key in all_sorted else 1
                else:
                    rank = 1
                segments.append(ArbitraryKeySegment(rank))
                addl = node.get("additionalProperties")
                node = resolve_schema_node(addl, root) if isinstance(addl, Mapping) else None
            if isinstance(current_val, Mapping) and key in current_val:
                current_val = current_val[key]
            else:
                current_val = None

    return node, tuple(segments), current_val


def map_pydantic_validation_error(
    exc: ValidationError,
    root_schema: Mapping[str, Any],
    raw_args: Mapping[str, Any],
    *,
    action_name: str,
) -> ValidationProblem:
    """Map a Pydantic ``ValidationError`` to one canonical ValidationProblem per validation-feedback.md."""
    errors = exc.errors(include_input=False, include_url=False)
    if not errors:
        return _make_schema_other_problem("arguments")

    candidates: list[tuple[int, ValidationProblem]] = []
    for err in errors:
        err_type = str(err.get("type", ""))
        loc = err.get("loc", ())
        node, segments, val = _lookup_schema_at_loc(root_schema, loc, raw_args)
        path = format_field_path(segments)

        problem: ValidationProblem
        if err_type == "missing":
            problem = _make_missing_problem(path)
        elif err_type == "extra_forbidden":
            problem = _make_extra_problem(path)
        elif err_type in {"literal_error", "enum"} and node is not None:
            try:
                actual = json_type_of(val)
            except NonJsonValueError:
                actual = None
            expected = expected_types_of(node, root_schema)
            if actual is not None and expected and not any(_type_matches(actual, t) for t in expected):
                problem = _make_type_problem(path, expected, actual)
            elif "enum" in node and isinstance(node["enum"], list):
                problem = _make_enum_problem(path, node["enum"])
            elif "const" in node:
                problem = _make_enum_problem(path, [node["const"]])
            else:
                problem = _make_schema_other_problem(path)
        elif err_type.endswith(("_type", "_parsing")):
            try:
                actual = json_type_of(val)
            except NonJsonValueError:
                actual = None
            expected = expected_types_of(node, root_schema) if node is not None else []
            if actual is not None and expected:
                problem = _make_type_problem(path, expected, actual)
            else:
                problem = _make_schema_other_problem(path)
        elif node is not None:
            rule_map: dict[str, str] = {
                "greater_than_equal": "minimum",
                "less_than_equal": "maximum",
                "greater_than": "exclusiveMinimum",
                "less_than": "exclusiveMaximum",
                "multiple_of": "multipleOf",
                "string_pattern_mismatch": "pattern",
                "string_too_short": "minLength",
                "string_too_long": "maxLength",
            }
            if err_type in rule_map and rule_map[err_type] in node:
                rk = rule_map[err_type]
                problem = _make_constraint_problem(path, rk, node[rk])
            elif err_type in {"too_short", "too_long"}:
                try:
                    actual = json_type_of(val)
                except NonJsonValueError:
                    actual = None
                if actual == "array":
                    rk = "minItems" if err_type == "too_short" else "maxItems"
                elif actual == "object":
                    rk = "minProperties" if err_type == "too_short" else "maxProperties"
                else:
                    rk = ""
                if rk and rk in node:
                    problem = _make_constraint_problem(path, rk, node[rk])
                else:
                    problem = _make_schema_other_problem(path)
            elif node.get("format") == "date-time" and isinstance(val, str):
                special = _make_datetime_problem(path, action_name)
                problem = (
                    special
                    if special is not None
                    else _make_constraint_problem(path, "format", "date-time")
                )
            elif isinstance(node.get("format"), str) and isinstance(val, str):
                problem = _make_constraint_problem(path, "format", node["format"])
            else:
                problem = _make_schema_other_problem(path)
        else:
            problem = _make_schema_other_problem(path)

        candidates.append((_KIND_PRIORITY.get(problem.kind, 5), problem))

    candidates.sort(key=lambda item: item[0])
    return candidates[0][1]


def validate_arguments_against_schema(
    raw_args: Mapping[str, Any],
    parameters_schema: Mapping[str, Any],
    *,
    action_name: str,
    pydantic_model: type[BaseModel] | None = None,
) -> tuple[ValidationProblem | None, BaseModel | None]:
    """Validate raw JSON object arguments strictly against ``parameters_schema`` (and optional Pydantic model).

    Returns ``(problem, parsed_model)``. ``problem`` is ``None`` iff validation succeeds.
    """
    assert_valid_json_tree(raw_args)
    problem = _validate_node(
        raw_args,
        parameters_schema,
        parameters_schema,
        (),
        action_name=action_name,
    )
    if problem is not None:
        return problem, None

    if pydantic_model is not None:
        try:
            parsed = pydantic_model.model_validate(raw_args, strict=True)
        except ValidationError as exc:
            return (
                map_pydantic_validation_error(
                    exc, parameters_schema, raw_args, action_name=action_name
                ),
                None,
            )
        return None, parsed

    return None, None


__all__ = [
    "ArbitraryKeySegment",
    "ExtraKeySegment",
    "IndexSegment",
    "JsonTypeName",
    "NonJsonValueError",
    "PathSegment",
    "ProblemKind",
    "PropertySegment",
    "ValidationProblem",
    "assert_valid_json_tree",
    "dumps_diagnostic_json",
    "expected_types_of",
    "format_field_path",
    "json_type_of",
    "map_pydantic_validation_error",
    "resolve_schema_node",
    "validate_arguments_against_schema",
]
