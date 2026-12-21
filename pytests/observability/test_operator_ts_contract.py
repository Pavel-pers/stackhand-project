"""WB-05: Isolated `/api/operator/*` Python <-> TypeScript Contract Parity Gate.

Enforces strict 1-to-1 structural, field-name, nullability, optionality, and literal-union
parity between the backend Pydantic v2 response models in ``stackhand/app/operator_api.py``
and the isolated frontend TypeScript definitions in ``frontend/src/operator/types.ts``, while
verifying that ``/api/operator/*`` routes and ``Operator*`` schemas remain strictly absent
from the public OpenAPI surface (``frontend/openapi.json``, ``frontend/src/api/generated.ts``,
and live ``build_openapi_schema()``).

Runs 100% offline in pure Python with zero network and zero subprocess dependencies.
"""

from __future__ import annotations

import inspect
import json
import socket
import subprocess
import types
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Any, Literal, Union, cast, get_args, get_origin

import pytest
from fastapi import FastAPI
from fastapi.routing import APIRoute
from pydantic import BaseModel, ConfigDict

from stackhand.app import operator_api
from stackhand.app.openapi_export import build_openapi_schema

_REPO_ROOT = Path(__file__).resolve().parents[2]
_OPERATOR_TYPES_TS = _REPO_ROOT / "frontend" / "src" / "operator" / "types.ts"
_PUBLIC_OPENAPI_JSON = _REPO_ROOT / "frontend" / "openapi.json"
_PUBLIC_GENERATED_TS = _REPO_ROOT / "frontend" / "src" / "api" / "generated.ts"

# Top-level route response roots whose Python class name matches the TS export interface name.
_EXPECTED_ROUTE_RESPONSE_MODELS: dict[str, type[BaseModel]] = {
    "/api/operator/overview": operator_api.OperatorOverviewResponse,
    "/api/operator/requests": operator_api.OperatorRequestsListResponse,
    "/api/operator/traces/{trace_id}": operator_api.OperatorTraceDetailResponse,
}

# Backend error envelope returned via JSONResponse on 400/404/500 (parsed inline in operator/api.ts,
# intentionally not mounted as a FastAPI route response_model or exported in operator/types.ts).
_NON_ROUTE_RESPONSE_MODELS: frozenset[type[BaseModel]] = frozenset(
    {operator_api.OperatorErrorResponse}
)

# Query-parameter interfaces in frontend/src/operator/types.ts (paired against FastAPI route params).
_QUERY_PARAM_INTERFACES: frozenset[str] = frozenset(
    {"OperatorQueryParams", "OperatorRequestsQueryParams"}
)

# Defensive-optional fields on TS response interfaces where backend always emits a non-null value,
# while frontend explicitly keeps `?:` for backwards-compatible fixtures/callers.
_DEFENSIVE_OPTIONAL_RESPONSE_FIELDS: frozenset[tuple[str, str]] = frozenset(
    {("OperatorTraceDetailResponse", "task_digest")}
)


# ---------------------------------------------------------------------------
# Pure-Python TypeScript Declaration Tokenizer & Recursive-Descent Parser
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class _Token:
    kind: Literal["IDENT", "STRING", "NUMBER", "SYMBOL", "EOF"]
    value: str
    pos: int


@dataclass(frozen=True)
class TsPrimitive:
    name: str


@dataclass(frozen=True)
class TsLiteral:
    value: str | int | float | bool


@dataclass(frozen=True)
class TsRef:
    name: str


@dataclass(frozen=True)
class TsArray:
    element: TsType


@dataclass(frozen=True)
class TsRecord:
    key: TsType
    value: TsType


@dataclass(frozen=True)
class TsField:
    name: str
    type_expr: TsType
    optional: bool = False
    readonly: bool = False


@dataclass(frozen=True)
class TsObject:
    fields: dict[str, TsField]


@dataclass(frozen=True)
class TsUnion:
    members: tuple[TsType, ...]


@dataclass(frozen=True)
class TsIntersection:
    members: tuple[TsType, ...]


type TsType = (
    TsPrimitive
    | TsLiteral
    | TsRef
    | TsArray
    | TsRecord
    | TsObject
    | TsUnion
    | TsIntersection
)


@dataclass(frozen=True)
class TsInterface:
    name: str
    extends: tuple[str, ...]
    fields: dict[str, TsField]
    exported: bool


@dataclass(frozen=True)
class TsTypeAlias:
    name: str
    target: TsType
    exported: bool


@dataclass(frozen=True)
class ParsedTsModule:
    interfaces: dict[str, TsInterface]
    type_aliases: dict[str, TsTypeAlias]


_TS_PRIMITIVES: frozenset[str] = frozenset(
    {"string", "number", "boolean", "null", "undefined", "unknown", "any", "void", "never"}
)
_TS_SYMBOLS: frozenset[str] = frozenset("{}<>[]():;,?|&=")


def _tokenize_ts(source: str) -> list[_Token]:
    """Lex TypeScript type declarations, stripping `//` and `/* ... */` comments safely."""
    tokens: list[_Token] = []
    n = len(source)
    i = 0

    while i < n:
        ch = source[i]

        # Skip whitespace.
        if ch.isspace():
            i += 1
            continue

        # Strip single-line `// ...` comments.
        if ch == "/" and i + 1 < n and source[i + 1] == "/":
            i += 2
            while i < n and source[i] != "\n":
                i += 1
            continue

        # Strip block / JSDoc `/* ... */` comments.
        if ch == "/" and i + 1 < n and source[i + 1] == "*":
            end_idx = source.find("*/", i + 2)
            if end_idx == -1:
                raise ValueError(f"Unterminated block comment at offset {i}")
            i = end_idx + 2
            continue

        # Quoted string literals (`"..."`, `'...'`, `` `...` ``).
        if ch in ('"', "'", "`"):
            quote = ch
            start = i
            i += 1
            chars: list[str] = []
            while i < n and source[i] != quote:
                if source[i] == "\\" and i + 1 < n:
                    esc = source[i + 1]
                    escape_map = {"n": "\n", "r": "\r", "t": "\t", "\\": "\\", quote: quote}
                    chars.append(escape_map.get(esc, esc))
                    i += 2
                else:
                    chars.append(source[i])
                    i += 1
            if i >= n:
                raise ValueError(f"Unterminated string literal starting at offset {start}")
            i += 1
            tokens.append(_Token("STRING", "".join(chars), start))
            continue

        # Numeric literals (including negative numbers).
        if ch.isdigit() or (ch == "-" and i + 1 < n and source[i + 1].isdigit()):
            start = i
            if ch == "-":
                i += 1
            while i < n and (source[i].isdigit() or source[i] == "."):
                i += 1
            tokens.append(_Token("NUMBER", source[start:i], start))
            continue

        # Identifiers / keywords.
        if ch.isalpha() or ch in ("_", "$"):
            start = i
            i += 1
            while i < n and (source[i].isalnum() or source[i] in ("_", "$")):
                i += 1
            tokens.append(_Token("IDENT", source[start:i], start))
            continue

        # Single-character punctuation symbols.
        if ch in _TS_SYMBOLS:
            tokens.append(_Token("SYMBOL", ch, i))
            i += 1
            continue

        raise ValueError(f"Unexpected character {ch!r} at offset {i}")

    tokens.append(_Token("EOF", "", n))
    return tokens


class _TsParser:
    """Recursive-descent parser for TypeScript `interface` and `type` declarations."""

    def __init__(self, tokens: list[_Token]) -> None:
        self._tokens = tokens
        self._pos = 0

    def _peek(self, offset: int = 0) -> _Token:
        idx = min(self._pos + offset, len(self._tokens) - 1)
        return self._tokens[idx]

    def _advance(self) -> _Token:
        tok = self._peek()
        if tok.kind != "EOF":
            self._pos += 1
        return tok

    def _expect_symbol(self, sym: str) -> _Token:
        tok = self._advance()
        if tok.kind != "SYMBOL" or tok.value != sym:
            raise ValueError(
                f"Expected symbol {sym!r} at offset {tok.pos}, got {tok.kind}({tok.value!r})"
            )
        return tok

    def _expect_ident(self, expected: str | None = None) -> _Token:
        tok = self._advance()
        if tok.kind != "IDENT" or (expected is not None and tok.value != expected):
            raise ValueError(
                f"Expected identifier {expected!r} at offset {tok.pos}, "
                f"got {tok.kind}({tok.value!r})"
            )
        return tok

    def _match_symbol(self, sym: str) -> bool:
        tok = self._peek()
        if tok.kind == "SYMBOL" and tok.value == sym:
            self._pos += 1
            return True
        return False

    def _match_ident(self, word: str) -> bool:
        tok = self._peek()
        if tok.kind == "IDENT" and tok.value == word:
            self._pos += 1
            return True
        return False

    def parse_module(self) -> ParsedTsModule:
        interfaces: dict[str, TsInterface] = {}
        type_aliases: dict[str, TsTypeAlias] = {}

        while self._peek().kind != "EOF":
            if self._match_symbol(";"):
                continue
            exported = self._match_ident("export")
            tok = self._peek()
            if tok.kind == "IDENT" and tok.value == "interface":
                iface = self._parse_interface(exported=exported)
                if iface.name in interfaces:
                    raise ValueError(f"Duplicate TypeScript interface {iface.name!r}")
                interfaces[iface.name] = iface
            elif tok.kind == "IDENT" and tok.value == "type":
                alias = self._parse_type_alias(exported=exported)
                if alias.name in type_aliases:
                    raise ValueError(f"Duplicate TypeScript type alias {alias.name!r}")
                type_aliases[alias.name] = alias
            else:
                raise ValueError(
                    f"Unsupported top-level declaration starting with "
                    f"{tok.kind}({tok.value!r}) at offset {tok.pos}"
                )

        return ParsedTsModule(interfaces=interfaces, type_aliases=type_aliases)

    def _parse_interface(self, *, exported: bool) -> TsInterface:
        self._expect_ident("interface")
        name = self._expect_ident().value
        extends: list[str] = []
        if self._match_ident("extends"):
            while True:
                extends.append(self._expect_ident().value)
                if not self._match_symbol(","):
                    break
        fields = self._parse_object_body()
        return TsInterface(
            name=name,
            extends=tuple(extends),
            fields=fields,
            exported=exported,
        )

    def _parse_type_alias(self, *, exported: bool) -> TsTypeAlias:
        self._expect_ident("type")
        name = self._expect_ident().value
        self._expect_symbol("=")
        target = self._parse_type()
        self._match_symbol(";")
        return TsTypeAlias(name=name, target=target, exported=exported)

    def _parse_object_body(self) -> dict[str, TsField]:
        self._expect_symbol("{")
        fields: dict[str, TsField] = {}
        while not (self._peek().kind == "SYMBOL" and self._peek().value == "}"):
            if self._peek().kind == "EOF":
                raise ValueError("Unexpected EOF while parsing TypeScript object body")
            readonly = False
            if (
                self._peek().kind == "IDENT"
                and self._peek().value == "readonly"
                and self._peek(1).kind in ("IDENT", "STRING")
                and self._peek(1).value not in (":", "?")
            ):
                self._advance()
                readonly = True

            name_tok = self._advance()
            if name_tok.kind not in ("IDENT", "STRING"):
                raise ValueError(
                    f"Expected property name at offset {name_tok.pos}, "
                    f"got {name_tok.kind}({name_tok.value!r})"
                )
            prop_name = name_tok.value
            optional = self._match_symbol("?")
            self._expect_symbol(":")
            prop_type = self._parse_type()
            if prop_name in fields:
                raise ValueError(f"Duplicate property {prop_name!r} in TypeScript object body")
            fields[prop_name] = TsField(
                name=prop_name,
                type_expr=prop_type,
                optional=optional,
                readonly=readonly,
            )
            if not (self._match_symbol(";") or self._match_symbol(",")) and not (
                self._peek().kind == "SYMBOL" and self._peek().value == "}"
            ):
                tok = self._peek()
                raise ValueError(
                    f"Expected ';', ',' or '}}' after property {prop_name!r} "
                    f"at offset {tok.pos}, got {tok.kind}({tok.value!r})"
                )
        self._expect_symbol("}")
        return fields

    def _parse_type(self) -> TsType:
        return self._parse_union()

    def _parse_union(self) -> TsType:
        # Support optional leading `|` in multiline union definitions.
        self._match_symbol("|")
        members: list[TsType] = [self._parse_intersection()]
        while self._match_symbol("|"):
            members.append(self._parse_intersection())
        if len(members) == 1:
            return members[0]
        return TsUnion(tuple(members))

    def _parse_intersection(self) -> TsType:
        self._match_symbol("&")
        members: list[TsType] = [self._parse_postfix()]
        while self._match_symbol("&"):
            members.append(self._parse_postfix())
        if len(members) == 1:
            return members[0]
        return TsIntersection(tuple(members))

    def _parse_postfix(self) -> TsType:
        # Handle `readonly T[]` type operator.
        if self._peek().kind == "IDENT" and self._peek().value == "readonly":
            self._advance()
        node = self._parse_primary()
        while (
            self._peek().kind == "SYMBOL"
            and self._peek().value == "["
            and self._peek(1).kind == "SYMBOL"
            and self._peek(1).value == "]"
        ):
            self._advance()
            self._advance()
            node = TsArray(node)
        return node

    def _parse_primary(self) -> TsType:
        tok = self._peek()

        if tok.kind == "SYMBOL" and tok.value == "(":
            self._advance()
            inner = self._parse_type()
            self._expect_symbol(")")
            return inner

        if tok.kind == "SYMBOL" and tok.value == "{":
            # Support TypeScript index signature object `{ [key: string]: V }` as TsRecord.
            if (
                self._peek(1).kind == "SYMBOL"
                and self._peek(1).value == "["
                and self._peek(2).kind == "IDENT"
                and self._peek(3).kind == "SYMBOL"
                and self._peek(3).value == ":"
            ):
                self._expect_symbol("{")
                self._expect_symbol("[")
                self._expect_ident()
                self._expect_symbol(":")
                key_type = self._parse_type()
                self._expect_symbol("]")
                self._expect_symbol(":")
                val_type = self._parse_type()
                self._match_symbol(";")
                self._match_symbol(",")
                self._expect_symbol("}")
                return TsRecord(key_type, val_type)
            return TsObject(self._parse_object_body())

        if tok.kind == "STRING":
            self._advance()
            return TsLiteral(tok.value)

        if tok.kind == "NUMBER":
            self._advance()
            num_val: int | float = float(tok.value) if "." in tok.value else int(tok.value)
            return TsLiteral(num_val)

        if tok.kind == "IDENT":
            self._advance()
            word = tok.value
            if word == "true":
                return TsLiteral(True)
            if word == "false":
                return TsLiteral(False)
            if word in _TS_PRIMITIVES:
                return TsPrimitive(word)

            # Generic type arguments, e.g., Array<T>, ReadonlyArray<T>, Record<K, V>.
            if self._match_symbol("<"):
                type_args: list[TsType] = []
                while True:
                    type_args.append(self._parse_type())
                    if not self._match_symbol(","):
                        break
                self._expect_symbol(">")
                if word == "Readonly" and len(type_args) == 1:
                    return type_args[0]
                if word in ("Array", "ReadonlyArray") and len(type_args) == 1:
                    return TsArray(type_args[0])
                if word == "Record" and len(type_args) == 2:
                    return TsRecord(type_args[0], type_args[1])
                raise ValueError(f"Unsupported TypeScript generic {word}<{len(type_args)} args>")

            return TsRef(word)

        raise ValueError(
            f"Unexpected token {tok.kind}({tok.value!r}) at offset {tok.pos} while parsing type"
        )


def parse_ts_declarations(source: str) -> ParsedTsModule:
    """Parse TypeScript `export interface` and `export type` declarations into a structured AST."""
    return _TsParser(_tokenize_ts(source)).parse_module()


def _resolve_interface_fields(
    module: ParsedTsModule,
    interface_name: str,
    *,
    _seen: frozenset[str] = frozenset(),
) -> dict[str, TsField]:
    """Return effective fields of ``interface_name`` including inherited ``extends`` fields."""
    if interface_name in _seen:
        raise ValueError(f"Cyclic interface extends detected at {interface_name!r}")
    iface = module.interfaces[interface_name]
    merged: dict[str, TsField] = {}
    for base_name in iface.extends:
        merged.update(
            _resolve_interface_fields(module, base_name, _seen=_seen | {interface_name})
        )
    merged.update(iface.fields)
    return merged


def _expand_ts_aliases(
    module: ParsedTsModule,
    ts_type: TsType,
    *,
    _seen: frozenset[str] = frozenset(),
) -> TsType:
    """Recursively expand `type` aliases (preserving `interface` references) and flatten unions."""
    if isinstance(ts_type, TsRef):
        if ts_type.name in module.type_aliases:
            if ts_type.name in _seen:
                raise ValueError(f"Cyclic type alias detected at {ts_type.name!r}")
            return _expand_ts_aliases(
                module,
                module.type_aliases[ts_type.name].target,
                _seen=_seen | {ts_type.name},
            )
        return ts_type

    if isinstance(ts_type, TsArray):
        return TsArray(_expand_ts_aliases(module, ts_type.element, _seen=_seen))

    if isinstance(ts_type, TsRecord):
        return TsRecord(
            _expand_ts_aliases(module, ts_type.key, _seen=_seen),
            _expand_ts_aliases(module, ts_type.value, _seen=_seen),
        )

    if isinstance(ts_type, TsObject):
        return TsObject(
            {
                fname: TsField(
                    name=f.name,
                    type_expr=_expand_ts_aliases(module, f.type_expr, _seen=_seen),
                    optional=f.optional,
                    readonly=f.readonly,
                )
                for fname, f in ts_type.fields.items()
            }
        )

    if isinstance(ts_type, TsUnion):
        flat: list[TsType] = []
        for member in ts_type.members:
            expanded = _expand_ts_aliases(module, member, _seen=_seen)
            if isinstance(expanded, TsUnion):
                flat.extend(expanded.members)
            else:
                flat.append(expanded)
        return TsUnion(tuple(flat))

    if isinstance(ts_type, TsIntersection):
        return TsIntersection(
            tuple(_expand_ts_aliases(module, m, _seen=_seen) for m in ts_type.members)
        )

    return ts_type


# ---------------------------------------------------------------------------
# Python Pydantic Introspection & Structural Parity Verification Engine
# ---------------------------------------------------------------------------


def _discover_module_pydantic_models(module: types.ModuleType) -> dict[str, type[BaseModel]]:
    return {
        name: cls
        for name, cls in inspect.getmembers(module, inspect.isclass)
        if issubclass(cls, BaseModel) and cls is not BaseModel and cls.__module__ == module.__name__
    }


def _collect_nested_pydantic_models(
    annotation: Any,
    found: set[type[BaseModel]],
) -> None:
    origin = get_origin(annotation)
    if origin is Annotated:
        _collect_nested_pydantic_models(get_args(annotation)[0], found)
        return
    if isinstance(annotation, type) and issubclass(annotation, BaseModel):
        if annotation not in found:
            found.add(annotation)
            for field_info in annotation.model_fields.values():
                _collect_nested_pydantic_models(field_info.annotation, found)
        return
    for arg in get_args(annotation):
        _collect_nested_pydantic_models(arg, found)


def _unwrap_py_annotated(annotation: Any) -> Any:
    while get_origin(annotation) is Annotated:
        annotation = get_args(annotation)[0]
    return annotation


def _contains_pydantic_model(annotation: Any) -> bool:
    ann = _unwrap_py_annotated(annotation)
    if isinstance(ann, type) and issubclass(ann, BaseModel):
        return True
    return any(_contains_pydantic_model(arg) for arg in get_args(ann))


def _split_py_union(annotation: Any) -> tuple[bool, bool, list[Any]]:
    """Split a Python annotation into `(is_nullable, has_any, non_null_branches)`."""
    ann = _unwrap_py_annotated(annotation)
    origin = get_origin(ann)
    if origin in (Union, types.UnionType):
        is_nullable = False
        has_any = False
        branches: list[Any] = []
        for arg in get_args(ann):
            sub_null, sub_any, sub_branches = _split_py_union(arg)
            is_nullable = is_nullable or sub_null
            has_any = has_any or sub_any
            branches.extend(sub_branches)
        return is_nullable, has_any, branches
    if ann is type(None):
        return True, False, []
    if ann is Any:
        return True, True, []
    return False, False, [ann]


def _split_ts_union(ts_type: TsType) -> tuple[bool, bool, list[TsType]]:
    """Split an alias-expanded TS type into `(is_nullable, has_top_type, non_null_branches)`."""
    if isinstance(ts_type, TsUnion):
        is_nullable = False
        has_top = False
        branches: list[TsType] = []
        for member in ts_type.members:
            sub_null, sub_top, sub_branches = _split_ts_union(member)
            is_nullable = is_nullable or sub_null
            has_top = has_top or sub_top
            branches.extend(sub_branches)
        return is_nullable, has_top, branches
    if isinstance(ts_type, TsPrimitive) and ts_type.name == "null":
        return True, False, []
    if isinstance(ts_type, TsPrimitive) and ts_type.name in ("unknown", "any"):
        return True, True, []
    return False, False, [ts_type]


def _literal_atom(value: str | float | bool) -> tuple[str, str, Any]:
    # Distinguish bool from int explicitly because `isinstance(True, int)` is True in Python.
    if isinstance(value, bool):
        return ("literal", "bool", value)
    if isinstance(value, str):
        return ("literal", "str", value)
    return ("literal", "number", float(value))


def _normalize_py_non_model_atoms(py_branches: Sequence[Any]) -> set[Any]:
    atoms: set[Any] = set()
    for branch in py_branches:
        b = _unwrap_py_annotated(branch)
        origin = get_origin(b)
        if b is str:
            atoms.add(("primitive", "string"))
        elif b in (int, float):
            atoms.add(("primitive", "number"))
        elif b is bool:
            atoms.add(("primitive", "boolean"))
        elif b is Any:
            atoms.add(("top", "unknown"))
        elif origin is Literal:
            for lit_val in get_args(b):
                atoms.add(_literal_atom(lit_val))
        elif origin in (list, Sequence):
            elem_args = get_args(b)
            elem = elem_args[0] if elem_args else Any
            e_null, e_any, e_branches = _split_py_union(elem)
            if e_any:
                atoms.add(("array", ("top", "unknown")))
            else:
                e_atoms = frozenset(_normalize_py_non_model_atoms(e_branches))
                atoms.add(("array", e_null, e_atoms))
        elif origin in (dict, Mapping):
            kv_args = get_args(b)
            k_type = kv_args[0] if len(kv_args) == 2 else str
            v_type = kv_args[1] if len(kv_args) == 2 else Any
            _, _, k_branches = _split_py_union(k_type)
            v_null, v_any, v_branches = _split_py_union(v_type)
            k_atoms = frozenset(_normalize_py_non_model_atoms(k_branches))
            if v_any:
                atoms.add(("record", k_atoms, ("top", "unknown")))
            else:
                v_atoms = frozenset(_normalize_py_non_model_atoms(v_branches))
                atoms.add(("record", k_atoms, v_null, v_atoms))
        else:
            raise TypeError(f"Unsupported Python annotation branch in contract check: {b!r}")
    return atoms


def _normalize_ts_non_model_atoms(ts_branches: Sequence[TsType]) -> set[Any]:
    atoms: set[Any] = set()
    for branch in ts_branches:
        if isinstance(branch, TsPrimitive):
            if branch.name in ("unknown", "any"):
                atoms.add(("top", "unknown"))
            else:
                atoms.add(("primitive", branch.name))
        elif isinstance(branch, TsLiteral):
            atoms.add(_literal_atom(branch.value))
        elif isinstance(branch, TsArray):
            e_null, e_top, e_branches = _split_ts_union(branch.element)
            if e_top:
                atoms.add(("array", ("top", "unknown")))
            else:
                e_atoms = frozenset(_normalize_ts_non_model_atoms(e_branches))
                atoms.add(("array", e_null, e_atoms))
        elif isinstance(branch, TsRecord):
            _, _, k_branches = _split_ts_union(branch.key)
            v_null, v_top, v_branches = _split_ts_union(branch.value)
            k_atoms = frozenset(_normalize_ts_non_model_atoms(k_branches))
            if v_top:
                atoms.add(("record", k_atoms, ("top", "unknown")))
            else:
                v_atoms = frozenset(_normalize_ts_non_model_atoms(v_branches))
                atoms.add(("record", k_atoms, v_null, v_atoms))
        else:
            raise TypeError(f"Unsupported TypeScript type branch in contract check: {branch!r}")
    return atoms


@dataclass
class _ContractAuditResult:
    named_pairings: dict[type[BaseModel], str]
    inline_pairings: dict[type[BaseModel], set[str]]
    errors: list[str]


def _audit_model_vs_ts_object(
    model_cls: type[BaseModel],
    ts_fields: Mapping[str, TsField],
    *,
    ts_label: str,
    ts_module: ParsedTsModule,
    result: _ContractAuditResult,
    visited_pairs: set[tuple[type[BaseModel], str]],
) -> None:
    """Recursively verify field-set, nullability, optionality, and type parity."""
    pair_key = (model_cls, ts_label)
    if pair_key in visited_pairs:
        return
    visited_pairs.add(pair_key)

    py_fields = model_cls.model_fields
    py_names = set(py_fields.keys())
    ts_names = set(ts_fields.keys())

    missing_in_ts = sorted(py_names - ts_names)
    extra_in_ts = sorted(ts_names - py_names)
    if missing_in_ts:
        result.errors.append(
            f"{model_cls.__name__} <-> {ts_label}: missing fields in TypeScript: {missing_in_ts}"
        )
    if extra_in_ts:
        result.errors.append(
            f"{model_cls.__name__} <-> {ts_label}: stale/extra fields in TypeScript: {extra_in_ts}"
        )

    for fname in sorted(py_names & ts_names):
        py_field = py_fields[fname]
        ts_field = ts_fields[fname]
        location = f"{model_cls.__name__}.{fname} <-> {ts_label}.{fname}"

        # Optionality (`?:`) alignment check:
        # Response endpoints serialize every Pydantic field (no exclude_unset/defaults/none), so
        # TS optional `?:` is only permitted when Python defines a default OR the field is explicitly
        # registered as a defensive-optional response field.
        if ts_field.optional:
            is_defensive = (ts_label, fname) in _DEFENSIVE_OPTIONAL_RESPONSE_FIELDS
            if py_field.is_required() and not is_defensive:
                result.errors.append(
                    f"{location}: TypeScript marks field optional ('?:') "
                    "but Python Pydantic field is required with no default"
                )

        expanded_ts = _expand_ts_aliases(ts_module, ts_field.type_expr)
        _compare_type_pair(
            py_field.annotation,
            expanded_ts,
            location=location,
            ts_path=f"{ts_label}.{fname}",
            ts_module=ts_module,
            result=result,
            visited_pairs=visited_pairs,
        )


def _compare_type_pair(
    py_annotation: Any,
    ts_type: TsType,
    *,
    location: str,
    ts_path: str,
    ts_module: ParsedTsModule,
    result: _ContractAuditResult,
    visited_pairs: set[tuple[type[BaseModel], str]],
) -> None:
    py_nullable, py_has_any, py_branches = _split_py_union(py_annotation)
    ts_nullable, ts_has_top, ts_branches = _split_ts_union(ts_type)

    if py_has_any:
        if not ts_has_top:
            result.errors.append(
                f"{location}: Python allows Any ({py_annotation!r}), "
                f"expected TS unknown/any, got {ts_type!r}"
            )
        return

    if ts_has_top:
        result.errors.append(
            f"{location}: TypeScript uses top type unknown/any ({ts_type!r}) "
            f"for narrower Python type {py_annotation!r}"
        )
        return

    if py_nullable != ts_nullable:
        result.errors.append(
            f"{location}: nullability mismatch "
            f"(Python nullable={py_nullable} [{py_annotation!r}], "
            f"TS nullable={ts_nullable} [{ts_type!r}])"
        )
        return

    # Single nested Pydantic model branch.
    if (
        len(py_branches) == 1
        and isinstance(py_branches[0], type)
        and issubclass(py_branches[0], BaseModel)
    ):
        nested_model: type[BaseModel] = py_branches[0]
        if len(ts_branches) != 1:
            result.errors.append(
                f"{location}: expected single TS object/interface for {nested_model.__name__}, "
                f"got {ts_branches!r}"
            )
            return
        _audit_nested_model_target(
            nested_model,
            ts_branches[0],
            location=location,
            ts_path=ts_path,
            ts_module=ts_module,
            result=result,
            visited_pairs=visited_pairs,
        )
        return

    # Single `list[T]` where `T` contains a nested Pydantic model (at any nesting depth).
    if len(py_branches) == 1 and get_origin(_unwrap_py_annotated(py_branches[0])) in (list, Sequence):
        py_elem = get_args(_unwrap_py_annotated(py_branches[0]))[0]
        if _contains_pydantic_model(py_elem):
            if len(ts_branches) != 1 or not isinstance(ts_branches[0], TsArray):
                result.errors.append(
                    f"{location}: expected TS Array for Python {py_branches[0]!r}, got {ts_branches!r}"
                )
                return
            _compare_type_pair(
                py_elem,
                ts_branches[0].element,
                location=f"{location}[]",
                ts_path=f"{ts_path}[]",
                ts_module=ts_module,
                result=result,
                visited_pairs=visited_pairs,
            )
            return

    # Single `dict[K, V]` where `V` contains a nested Pydantic model (at any nesting depth).
    if len(py_branches) == 1 and get_origin(_unwrap_py_annotated(py_branches[0])) in (dict, Mapping):
        py_k, py_v = get_args(_unwrap_py_annotated(py_branches[0]))
        if _contains_pydantic_model(py_v):
            if len(ts_branches) != 1 or not isinstance(ts_branches[0], TsRecord):
                result.errors.append(
                    f"{location}: expected TS Record for Python {py_branches[0]!r}, got {ts_branches!r}"
                )
                return
            _compare_type_pair(
                py_k,
                ts_branches[0].key,
                location=f"{location}<key>",
                ts_path=f"{ts_path}<key>",
                ts_module=ts_module,
                result=result,
                visited_pairs=visited_pairs,
            )
            _compare_type_pair(
                py_v,
                ts_branches[0].value,
                location=f"{location}<value>",
                ts_path=f"{ts_path}[string]",
                ts_module=ts_module,
                result=result,
                visited_pairs=visited_pairs,
            )
            return

    # Leaf / union / collection-of-primitives parity.
    py_atoms = _normalize_py_non_model_atoms(py_branches)
    ts_atoms = _normalize_ts_non_model_atoms(ts_branches)
    if py_atoms != ts_atoms:
        result.errors.append(
            f"{location}: type mismatch (Python={sorted(py_atoms, key=repr)!r} vs "
            f"TS={sorted(ts_atoms, key=repr)!r})"
        )


def _audit_nested_model_target(
    nested_model: type[BaseModel],
    ts_branch: TsType,
    *,
    location: str,
    ts_path: str,
    ts_module: ParsedTsModule,
    result: _ContractAuditResult,
    visited_pairs: set[tuple[type[BaseModel], str]],
) -> None:
    if isinstance(ts_branch, TsRef) and ts_branch.name in ts_module.interfaces:
        iface_name = ts_branch.name
        prev_iface = result.named_pairings.get(nested_model)
        if prev_iface is not None and prev_iface != iface_name:
            result.errors.append(
                f"{location}: Pydantic model {nested_model.__name__} paired inconsistently with "
                f"both {prev_iface!r} and {iface_name!r}"
            )
            return
        result.named_pairings[nested_model] = iface_name
        _audit_model_vs_ts_object(
            nested_model,
            _resolve_interface_fields(ts_module, iface_name),
            ts_label=iface_name,
            ts_module=ts_module,
            result=result,
            visited_pairs=visited_pairs,
        )
        return

    if isinstance(ts_branch, TsObject):
        result.inline_pairings.setdefault(nested_model, set()).add(ts_path)
        _audit_model_vs_ts_object(
            nested_model,
            ts_branch.fields,
            ts_label=ts_path,
            ts_module=ts_module,
            result=result,
            visited_pairs=visited_pairs,
        )
        return

    result.errors.append(
        f"{location}: expected TS interface ref or inline object literal for "
        f"{nested_model.__name__}, got {ts_branch!r}"
    )


def _audit_operator_contract(
    ts_module: ParsedTsModule,
    root_models: Mapping[str, type[BaseModel]],
) -> _ContractAuditResult:
    result = _ContractAuditResult(named_pairings={}, inline_pairings={}, errors=[])
    visited_pairs: set[tuple[type[BaseModel], str]] = set()

    for root_model in root_models.values():
        ts_name = root_model.__name__
        if ts_name not in ts_module.interfaces:
            result.errors.append(
                f"Missing top-level TypeScript interface {ts_name!r} for route response model"
            )
            continue
        result.named_pairings[root_model] = ts_name
        _audit_model_vs_ts_object(
            root_model,
            _resolve_interface_fields(ts_module, ts_name),
            ts_label=ts_name,
            ts_module=ts_module,
            result=result,
            visited_pairs=visited_pairs,
        )

    return result


# ---------------------------------------------------------------------------
# Contract Parity & OpenAPI Isolation Firewall Tests
# ---------------------------------------------------------------------------


def test_operator_router_discovery_and_strict_model_hygiene() -> None:
    """Introspect `/api/operator/*` router & assert every Pydantic model is strict and accounted for."""
    dummy_services = cast(Any, object())

    for env in ("client", "eval"):
        router = operator_api.build_operator_router(dummy_services, effective_env=env)
        api_routes = [r for r in router.routes if isinstance(r, APIRoute)]
        route_map = {r.path: r for r in api_routes}

        assert set(route_map.keys()) == set(_EXPECTED_ROUTE_RESPONSE_MODELS.keys())
        for path, route in route_map.items():
            assert route.methods == {"GET"}, f"{path} must be strictly read-only GET"
            assert route.include_in_schema is False, (
                f"{path} must set include_in_schema=False to preserve OpenAPI firewall"
            )
            assert route.response_model is _EXPECTED_ROUTE_RESPONSE_MODELS[path]
            assert route.response_model_exclude_unset is False
            assert route.response_model_exclude_defaults is False
            assert route.response_model_exclude_none is False

    # Every Pydantic model in operator_api.py must either be reachable from a route response_model
    # or explicitly classified as an error envelope, and ALL must enforce `extra="forbid"`.
    all_models = _discover_module_pydantic_models(operator_api)
    assert all_models, "Expected Pydantic models in stackhand.app.operator_api"

    reachable_models: set[type[BaseModel]] = set()
    for root_cls in _EXPECTED_ROUTE_RESPONSE_MODELS.values():
        _collect_nested_pydantic_models(root_cls, reachable_models)

    assert reachable_models | set(_NON_ROUTE_RESPONSE_MODELS) == set(all_models.values()), (
        "Unclassified Pydantic model(s) discovered in stackhand/app/operator_api.py: "
        f"{sorted(m.__name__ for m in set(all_models.values()) - reachable_models - _NON_ROUTE_RESPONSE_MODELS)}"
    )
    assert not (reachable_models & set(_NON_ROUTE_RESPONSE_MODELS))
    assert set(operator_api.OperatorErrorResponse.model_fields.keys()) == {"code", "message"}

    for model_name, model_cls in sorted(all_models.items()):
        assert model_cls.model_config.get("extra") == "forbid", (
            f"{model_name} must enforce ConfigDict(extra='forbid')"
        )


def test_operator_pydantic_to_typescript_full_contract_parity() -> None:
    """Assert strict 1-to-1 parity across all `/api/operator/*` Pydantic models and TS interfaces."""
    assert _OPERATOR_TYPES_TS.is_file(), f"Missing {_OPERATOR_TYPES_TS}"
    ts_module = parse_ts_declarations(_OPERATOR_TYPES_TS.read_text(encoding="utf-8"))

    # All declarations in frontend/src/operator/types.ts must be exported.
    assert ts_module.interfaces, "Expected exported interfaces in frontend/src/operator/types.ts"
    for iface in ts_module.interfaces.values():
        assert iface.exported is True, f"Interface {iface.name!r} should be exported"
    for alias in ts_module.type_aliases.values():
        assert alias.exported is True, f"Type alias {alias.name!r} should be exported"

    audit = _audit_operator_contract(ts_module, _EXPECTED_ROUTE_RESPONSE_MODELS)
    assert not audit.errors, "Operator Python <-> TypeScript contract drift detected:\n- " + "\n- ".join(
        audit.errors
    )

    # 1. Every reachable backend Pydantic response model must have been verified against TS
    #    (either a dedicated named TS interface or a nested inline TS object type).
    reachable_models: set[type[BaseModel]] = set()
    for root_cls in _EXPECTED_ROUTE_RESPONSE_MODELS.values():
        _collect_nested_pydantic_models(root_cls, reachable_models)

    verified_models = set(audit.named_pairings.keys()) | set(audit.inline_pairings.keys())
    assert verified_models == reachable_models, (
        "Backend response model(s) missing TypeScript parity coverage: "
        f"{sorted(m.__name__ for m in reachable_models - verified_models)}"
    )

    # 2. Strict 1-to-1 bijection for all named TS response interfaces (zero duplicates, zero orphans).
    named_ts_interfaces = list(audit.named_pairings.values())
    assert len(named_ts_interfaces) == len(set(named_ts_interfaces)), (
        "Multiple distinct Pydantic models mapped to the same TS interface"
    )
    paired_ts_set = set(named_ts_interfaces)
    all_ts_interfaces = set(ts_module.interfaces.keys())

    assert _QUERY_PARAM_INTERFACES <= all_ts_interfaces
    assert paired_ts_set.isdisjoint(_QUERY_PARAM_INTERFACES)
    assert paired_ts_set | _QUERY_PARAM_INTERFACES == all_ts_interfaces, (
        "Stale or unmapped TypeScript interface(s) in frontend/src/operator/types.ts: "
        f"{sorted(all_ts_interfaces - paired_ts_set - _QUERY_PARAM_INTERFACES)}"
    )

    # 3. Verify all 32 reachable backend models (25 named + 7 inline) are covered cleanly.
    assert len(audit.named_pairings) == 25
    assert len(audit.inline_pairings) == 7
    assert {m.__name__ for m in audit.inline_pairings} == {
        "OperatorHandlesSummaryResponse",
        "OperatorLatencyOutcomeResponse",
        "OperatorMinimalPathResponse",
        "OperatorToolErrorBreakdownItem",
        "OperatorUSeriesEntryResponse",
        "OperatorUSeriesResponse",
        "OperatorWaitSummaryResponse",
    }


def test_operator_query_params_and_type_aliases_parity() -> None:
    """Assert query-param TS interfaces and exported literal type aliases match FastAPI routes."""
    ts_module = parse_ts_declarations(_OPERATOR_TYPES_TS.read_text(encoding="utf-8"))
    router = operator_api.build_operator_router(cast(Any, object()), effective_env="eval")
    routes_by_path = {r.path: r for r in router.routes if isinstance(r, APIRoute)}

    overview_params = {
        p.name: p.field_info for p in routes_by_path["/api/operator/overview"].dependant.query_params
    }
    requests_params = {
        p.name: p.field_info for p in routes_by_path["/api/operator/requests"].dependant.query_params
    }

    # OperatorQueryParams: every TS field must exist on `/overview`, be optional (`?:`), and match type.
    overview_ts_fields = _resolve_interface_fields(ts_module, "OperatorQueryParams")
    assert set(overview_ts_fields.keys()) <= set(overview_params.keys())
    # Only server-side `check_phoenix` (default True) is omitted from UI query params.
    assert set(overview_params.keys()) - set(overview_ts_fields.keys()) == {"check_phoenix"}

    # OperatorRequestsQueryParams (extends OperatorQueryParams): exact 1-to-1 match with `/requests`.
    requests_ts_fields = _resolve_interface_fields(ts_module, "OperatorRequestsQueryParams")
    assert set(requests_ts_fields.keys()) == set(requests_params.keys())

    for label, ts_fields_map, py_params_map in (
        ("OperatorQueryParams", overview_ts_fields, overview_params),
        ("OperatorRequestsQueryParams", requests_ts_fields, requests_params),
    ):
        for pname, ts_field in sorted(ts_fields_map.items()):
            py_info = py_params_map[pname]
            assert ts_field.optional == (not py_info.is_required()), (
                f"{label}.{pname}: TS optional={ts_field.optional} disagrees with "
                f"FastAPI is_required={py_info.is_required()}"
            )
            # In query params, Python `T | None = None` means "omitted query param", which in TS
            # is represented via optional `?: T` (never sending literal "null").
            _, _, py_non_null = _split_py_union(py_info.annotation)
            expanded_ts = _expand_ts_aliases(ts_module, ts_field.type_expr)
            ts_nullable, ts_top, ts_non_null = _split_ts_union(expanded_ts)
            assert not ts_nullable and not ts_top, (
                f"{label}.{pname}: query param TS type should not be nullable/unknown ({expanded_ts!r})"
            )
            assert _normalize_py_non_model_atoms(py_non_null) == _normalize_ts_non_model_atoms(
                ts_non_null
            ), f"{label}.{pname}: query param type mismatch"

    # Every exported `type` alias in types.ts must match its backend Literal set.
    expected_alias_literals: dict[str, set[str]] = {
        "OperatorEnv": {"client", "eval"},
        "OperatorPathFilter": {"all", "work", "add", "preflight", "delete"},
        "OperatorSortKey": {
            "observed_at_utc",
            "duration_ns",
            "steps",
            "wait_ns",
            "ttft_ms",
            "gpu_cost_usd",
        },
        "OperatorSortDir": {"asc", "desc"},
        "OperatorPhoenixOverviewStatus": {
            "disabled_client",
            "unconfigured",
            "configured",
            "unreachable",
            "available",
        },
        "OperatorPhoenixTraceStatus": {
            "disabled_client",
            "unconfigured",
            "verified",
            "missing_in_phoenix",
            "unreachable",
            "http_error",
        },
    }
    assert set(ts_module.type_aliases.keys()) == set(expected_alias_literals.keys())
    for alias_name, expected_vals in expected_alias_literals.items():
        expanded = _expand_ts_aliases(ts_module, TsRef(alias_name))
        ts_nullable, ts_top, ts_branches = _split_ts_union(expanded)
        assert not ts_nullable and not ts_top
        actual_vals = {b.value for b in ts_branches if isinstance(b, TsLiteral)}
        assert actual_vals == expected_vals, (
            f"Type alias {alias_name!r} drifted: expected {sorted(expected_vals)}, "
            f"got {sorted(str(v) for v in actual_vals)}"
        )


def test_operator_routes_strictly_absent_from_public_openapi_firewall() -> None:
    """Verify `/api/operator/*` and `Operator*` schemas remain strictly isolated from OpenAPI."""
    operator_model_names = set(_discover_module_pydantic_models(operator_api).keys())

    def _assert_openapi_schema_isolated(schema: Mapping[str, Any], *, source: str) -> None:
        paths = schema.get("paths", {})
        assert isinstance(paths, Mapping)
        for path in paths:
            lower_path = str(path).lower()
            assert not lower_path.startswith("/api/operator"), (
                f"{source}: leaked operator path {path!r}"
            )
            assert not lower_path.startswith("/operator"), (
                f"{source}: leaked operator SPA path {path!r}"
            )
            assert "operator" not in lower_path, f"{source}: leaked operator route {path!r}"

        components = schema.get("components", {})
        schemas = components.get("schemas", {}) if isinstance(components, Mapping) else {}
        assert isinstance(schemas, Mapping)
        leaked_models = sorted(operator_model_names & set(schemas.keys()))
        assert not leaked_models, f"{source}: leaked operator schemas: {leaked_models}"
        leaked_names = sorted(name for name in schemas if "operator" in str(name).lower())
        assert not leaked_names, f"{source}: leaked operator-named schemas: {leaked_names}"

    # 1. Committed `frontend/openapi.json` isolation firewall.
    assert _PUBLIC_OPENAPI_JSON.is_file(), f"Missing {_PUBLIC_OPENAPI_JSON}"
    raw_openapi_text = _PUBLIC_OPENAPI_JSON.read_text(encoding="utf-8")
    assert "/api/operator" not in raw_openapi_text.lower()
    committed_openapi = json.loads(raw_openapi_text)
    _assert_openapi_schema_isolated(committed_openapi, source="frontend/openapi.json")

    # 2. Committed `frontend/src/api/generated.ts` isolation firewall.
    assert _PUBLIC_GENERATED_TS.is_file(), f"Missing {_PUBLIC_GENERATED_TS}"
    generated_ts_text = _PUBLIC_GENERATED_TS.read_text(encoding="utf-8")
    assert "/api/operator" not in generated_ts_text.lower()
    for model_name in sorted(operator_model_names):
        assert model_name not in generated_ts_text, (
            f"frontend/src/api/generated.ts leaked operator model {model_name!r}"
        )

    # 3. Standalone FastAPI app mounting operator router directly emits zero OpenAPI paths/schemas.
    for env in ("client", "eval"):
        probe_app = FastAPI()
        probe_app.include_router(
            operator_api.build_operator_router(cast(Any, object()), effective_env=env)
        )
        probe_schema = probe_app.openapi()
        assert probe_schema.get("paths", {}) == {}
        assert probe_schema.get("components", {}).get("schemas", {}) == {}

    # 4. Full live `build_openapi_schema()` (offline, in-memory SQLite) remains strictly isolated.
    live_schema = build_openapi_schema()
    _assert_openapi_schema_isolated(live_schema, source="build_openapi_schema()")


def test_ts_parser_handles_comments_readonly_optional_multiline_unions_and_detects_drift() -> None:
    """Prove the TS parser handles complex syntax and the parity gate catches every drift class."""

    class _NestedModel(BaseModel):
        model_config = ConfigDict(extra="forbid")

        code: str
        count: int

    class _SampleResponse(BaseModel):
        model_config = ConfigDict(extra="forbid")

        id: str
        status: Literal["ok", "degraded", "failed"]
        note: str | None = None
        tags: list[str]
        nested: _NestedModel
        inline_items: list[_NestedModel]

    valid_ts = """
    // Top-level line comment with URL http://example.test/*not-a-comment*/
    /* Block comment before alias */
    export type SampleStatus =
      | "ok" // inline comment on arm 1
      | "degraded" /* block comment on arm 2 */
      | "failed";

    export interface SampleBase {
      readonly id: string;
    }

    /** JSDoc comment on interface */
    export interface _SampleResponse extends SampleBase {
      /* Multiline union + alias */
      readonly status: SampleStatus;
      note?: string | null; // optional nullable field with default in Python
      readonly tags: readonly string[];
      nested: {
        readonly code: string;
        count: number;
      };
      inline_items: Array<{
        code: string;
        count: number;
      }>;
    }
    """
    parsed_ok = parse_ts_declarations(valid_ts)
    ok_audit = _audit_operator_contract(parsed_ok, {"/sample": _SampleResponse})
    assert not ok_audit.errors, f"Unexpected errors on valid TS: {ok_audit.errors}"
    assert parsed_ok.interfaces["_SampleResponse"].fields["note"].optional is True
    assert parsed_ok.interfaces["_SampleResponse"].fields["status"].readonly is True
    assert parsed_ok.interfaces["SampleBase"].fields["id"].readonly is True

    # Negative 1: Missing TS field must fail.
    missing_field_ts = valid_ts.replace("readonly tags: readonly string[];", "")
    missing_audit = _audit_operator_contract(
        parse_ts_declarations(missing_field_ts), {"/sample": _SampleResponse}
    )
    assert any("missing fields in TypeScript: ['tags']" in err for err in missing_audit.errors)

    # Negative 2: Stale/extra TS field must fail.
    extra_field_ts = valid_ts.replace(
        "readonly tags: readonly string[];",
        "readonly tags: readonly string[];\n      stale_ghost: number;",
    )
    extra_audit = _audit_operator_contract(
        parse_ts_declarations(extra_field_ts), {"/sample": _SampleResponse}
    )
    assert any("stale/extra fields in TypeScript: ['stale_ghost']" in err for err in extra_audit.errors)

    # Negative 3: Nullability mismatch (Python `str | None` vs TS `string`) must fail.
    non_null_ts = valid_ts.replace("note?: string | null;", "note?: string;")
    null_audit = _audit_operator_contract(
        parse_ts_declarations(non_null_ts), {"/sample": _SampleResponse}
    )
    assert any("nullability mismatch" in err and "note" in err for err in null_audit.errors)

    # Negative 4: Spurious `| null` on non-nullable Python field must fail.
    spurious_null_ts = valid_ts.replace("readonly id: string;", "readonly id: string | null;")
    spurious_audit = _audit_operator_contract(
        parse_ts_declarations(spurious_null_ts), {"/sample": _SampleResponse}
    )
    assert any("nullability mismatch" in err and "id" in err for err in spurious_audit.errors)

    # Negative 5: Literal union drift must fail.
    literal_drift_ts = valid_ts.replace('| "failed";', '| "fatal";')
    lit_audit = _audit_operator_contract(
        parse_ts_declarations(literal_drift_ts), {"/sample": _SampleResponse}
    )
    assert any("type mismatch" in err and "status" in err for err in lit_audit.errors)

    # Negative 6: Marking a required Python response field as optional `?:` in TS must fail.
    bad_optional_ts = valid_ts.replace("readonly id: string;", "readonly id?: string;")
    opt_audit = _audit_operator_contract(
        parse_ts_declarations(bad_optional_ts), {"/sample": _SampleResponse}
    )
    assert any("optional ('?:')" in err and "id" in err for err in opt_audit.errors)


def test_contract_gate_runs_100_percent_offline(monkeypatch: pytest.MonkeyPatch) -> None:
    """Prove the entire contract parity & OpenAPI firewall gate uses zero network/subprocess."""

    def _forbid(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("Contract parity gate must never invoke network or subprocesses")

    monkeypatch.setattr(subprocess, "run", _forbid)
    monkeypatch.setattr(subprocess, "Popen", _forbid)
    monkeypatch.setattr(socket, "create_connection", _forbid)
    monkeypatch.setattr(socket.socket, "connect", _forbid)

    test_operator_router_discovery_and_strict_model_hygiene()
    test_operator_pydantic_to_typescript_full_contract_parity()
    test_operator_query_params_and_type_aliases_parity()
    test_operator_routes_strictly_absent_from_public_openapi_firewall()
