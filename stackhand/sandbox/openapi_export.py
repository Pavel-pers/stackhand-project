"""S03. Deterministic OpenAPI JSON and TypeScript contract exporter for frontend-sandbox (S-P3)."""

from __future__ import annotations

import argparse
import json
import re
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, get_args

from stackhand.sandbox import models as sandbox_models
from stackhand.sandbox.api import REPO_ROOT, create_sandbox_app

DEFAULT_OPENAPI_OUTPUT = REPO_ROOT / "frontend-sandbox" / "src" / "api" / "openapi.json"
DEFAULT_TYPES_OUTPUT = REPO_ROOT / "frontend-sandbox" / "src" / "api" / "types.ts"

_TS_IDENT_RE = re.compile(r"^[A-Za-z_$][A-Za-z0-9_$]*$")

_LITERAL_TYPE_ALIASES: tuple[tuple[str, Any], ...] = (
    ("StandId", sandbox_models.StandId),
    ("ConnectionMode", sandbox_models.ConnectionMode),
    ("HostKind", sandbox_models.HostKind),
    ("LoggerMode", sandbox_models.LoggerMode),
    ("ApplyStepStatus", sandbox_models.ApplyStepStatus),
    ("ApplyJobStatus", sandbox_models.ApplyJobStatus),
    ("StackhandStateKind", sandbox_models.StackhandStateKind),
    ("HandleKindShort", sandbox_models.HandleKindShort),
    ("HandleUiSection", sandbox_models.HandleUiSection),
    ("HandleMutability", sandbox_models.HandleMutability),
    ("HandleTagFamily", sandbox_models.HandleTagFamily),
    ("HandleRole", sandbox_models.HandleRole),
    ("PresetCategory", sandbox_models.PresetCategory),
)


def build_openapi_schema() -> dict[str, Any]:
    """Build the canonical FastAPI OpenAPI 3.1 schema for Stackhand Sandbox Control Plane."""
    app = create_sandbox_app(static_dir=Path("/nonexistent-sandbox-static-dir-for-openapi"))
    return app.openapi()


def export_openapi_schema(
    output_path: str | Path = DEFAULT_OPENAPI_OUTPUT,
    *,
    schema: Mapping[str, Any] | None = None,
) -> Path:
    """Write formatted deterministic OpenAPI JSON to ``output_path``."""
    target = Path(output_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    resolved_schema = schema if schema is not None else build_openapi_schema()
    rendered = json.dumps(resolved_schema, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    target.write_text(rendered, encoding="utf-8")
    return target


def _ts_prop_name(name: str) -> str:
    return name if _TS_IDENT_RE.match(name) else json.dumps(name, ensure_ascii=False)


def _ts_literal(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(value)
    return json.dumps(str(value), ensure_ascii=False)


def _schema_to_ts(node: Mapping[str, Any], indent: int = 0) -> str:
    """Convert a JSON Schema / OpenAPI 3.1 schema node into a TypeScript type expression."""
    if "$ref" in node:
        ref = str(node["$ref"])
        if ref.startswith("#/components/schemas/"):
            return ref[len("#/components/schemas/") :]
        return "unknown"

    if "const" in node:
        return _ts_literal(node["const"])

    if "enum" in node and isinstance(node["enum"], list):
        return " | ".join(_ts_literal(v) for v in node["enum"])

    for union_key in ("anyOf", "oneOf"):
        if union_key in node and isinstance(node[union_key], list):
            parts: list[str] = []
            for branch in node[union_key]:
                if isinstance(branch, Mapping):
                    ts_part = _schema_to_ts(branch, indent=indent)
                    if ts_part not in parts:
                        parts.append(ts_part)
            return " | ".join(parts) if parts else "unknown"

    if "allOf" in node and isinstance(node["allOf"], list):
        parts = [
            _schema_to_ts(branch, indent=indent)
            for branch in node["allOf"]
            if isinstance(branch, Mapping)
        ]
        return " & ".join(parts) if parts else "unknown"

    schema_type = node.get("type")
    if isinstance(schema_type, list):
        union_parts: list[str] = []
        for t in schema_type:
            sub = dict(node)
            sub["type"] = t
            ts_sub = _schema_to_ts(sub, indent=indent)
            if ts_sub not in union_parts:
                union_parts.append(ts_sub)
        return " | ".join(union_parts)

    if schema_type == "null":
        return "null"
    if schema_type == "string":
        return "string"
    if schema_type in ("integer", "number"):
        return "number"
    if schema_type == "boolean":
        return "boolean"
    if schema_type == "array":
        items = node.get("items")
        if isinstance(items, Mapping):
            item_ts = _schema_to_ts(items, indent=indent)
            if " | " in item_ts or " & " in item_ts:
                return f"Array<{item_ts}>"
            return f"{item_ts}[]"
        return "unknown[]"

    if schema_type == "object" or "properties" in node or "additionalProperties" in node:
        props = node.get("properties")
        if isinstance(props, Mapping) and props:
            required = set(node.get("required") or ())
            pad = " " * (indent + 2)
            close_pad = " " * indent
            lines = ["{"]
            for key, prop_schema in props.items():
                if not isinstance(prop_schema, Mapping):
                    continue
                opt = "" if key in required else "?"
                prop_ts = _schema_to_ts(prop_schema, indent=indent + 2)
                lines.append(f"{pad}{_ts_prop_name(str(key))}{opt}: {prop_ts};")
            lines.append(f"{close_pad}}}")
            return "\n".join(lines)

        addl = node.get("additionalProperties")
        if isinstance(addl, Mapping):
            val_ts = _schema_to_ts(addl, indent=indent)
            return f"Record<string, {val_ts}>"
        if addl is True:
            return "Record<string, unknown>"
        return "Record<string, never>"

    return "unknown"


def _render_literal_type_alias(name: str, literal_type: Any) -> list[str]:
    """Derive a deterministic TypeScript union alias from a ``typing.Literal`` definition in ``models.py``."""
    values = get_args(literal_type)
    if not values:
        raise ValueError(f"Expected typing.Literal for {name}, got {literal_type!r}")
    rendered = [_ts_literal(v) for v in values]
    single_line = f"export type {name} = {' | '.join(rendered)};"
    if len(single_line) <= 100:
        return [single_line]
    return [
        f"export type {name} =",
        *[f"  | {val}" for val in rendered[:-1]],
        f"  | {rendered[-1]};",
    ]


def generate_typescript_types(schema: Mapping[str, Any]) -> str:
    """Generate deterministic TypeScript interfaces and route constants from an OpenAPI schema."""
    components = schema.get("components")
    schemas: Mapping[str, Any] = (
        components.get("schemas", {}) if isinstance(components, Mapping) else {}
    )

    literal_lines: list[str] = []
    for alias_name, literal_type in _LITERAL_TYPE_ALIASES:
        literal_lines.extend(_render_literal_type_alias(alias_name, literal_type))

    lines: list[str] = [
        "/*",
        " * AUTO-GENERATED by `python -m stackhand.sandbox.openapi_export` — DO NOT EDIT MANUALLY.",
        " * Source: Stackhand Sandbox Control Plane FastAPI OpenAPI schema.",
        " */",
        "",
        *literal_lines,
        "",
        "export const SANDBOX_API_ROUTES = {",
        '  stands: "/api/stands",',
        '  standDefaults: (standId: StandId, connectionMode: ConnectionMode = "public", cafeCount = 20) =>',
        "    `/api/stands/${encodeURIComponent(standId)}/defaults?connection_mode=${encodeURIComponent(connectionMode)}&cafe_count=${encodeURIComponent(String(cafeCount))}`,",
        '  handlesMatrix: "/api/handles-matrix",',
        '  presets: "/api/presets",',
        '  status: "/api/status",',
        '  state: "/api/state",',
        '  validate: "/api/validate",',
        '  apply: "/api/apply",',
        '  restoreStandI: "/api/restore-stand-i",',
        "  job: (jobId: string) => `/api/jobs/${encodeURIComponent(jobId)}`,",
        "  jobEvents: (jobId: string) => `/api/jobs/${encodeURIComponent(jobId)}/events`,",
        "} as const;",
        "",
    ]

    for name in sorted(schemas.keys()):
        raw_def = schemas[name]
        if not isinstance(raw_def, Mapping):
            continue
        desc = raw_def.get("description")
        if isinstance(desc, str) and desc.strip():
            single_line = " ".join(desc.strip().splitlines())
            lines.append(f"/** {single_line} */")

        if raw_def.get("type") == "object" and isinstance(raw_def.get("properties"), Mapping):
            props = raw_def["properties"]
            required = set(raw_def.get("required") or ())
            # FastAPI emits every serialized field on our domain SandboxModel objects (with `| null`
            # explicitly preserved for nullable fields); only built-in FastAPI error wrappers retain `?:`.
            is_builtin_wrapper = name in {"HTTPValidationError", "ValidationError"}
            lines.append(f"export interface {name} {{")
            for prop_key, prop_schema in props.items():
                if not isinstance(prop_schema, Mapping):
                    continue
                opt = ("?" if prop_key not in required else "") if is_builtin_wrapper else ""
                ts_type = _schema_to_ts(prop_schema, indent=2)
                lines.append(f"  {_ts_prop_name(str(prop_key))}{opt}: {ts_type};")
            lines.append("}")
        else:
            ts_expr = _schema_to_ts(raw_def, indent=0)
            lines.append(f"export type {name} = {ts_expr};")
        lines.append("")

    return "\n".join(lines)


def export_contracts(
    *,
    openapi_path: str | Path = DEFAULT_OPENAPI_OUTPUT,
    types_path: str | Path = DEFAULT_TYPES_OUTPUT,
) -> tuple[Path, Path]:
    """Export both deterministic ``openapi.json`` and ``types.ts`` from the FastAPI app."""
    schema = build_openapi_schema()
    openapi_target = export_openapi_schema(openapi_path, schema=schema)

    types_target = Path(types_path)
    types_target.parent.mkdir(parents=True, exist_ok=True)
    types_target.write_text(generate_typescript_types(schema), encoding="utf-8")

    return openapi_target, types_target


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m stackhand.sandbox.openapi_export",
        description="Export OpenAPI JSON and TypeScript contract types for Stackhand Sandbox.",
    )
    parser.add_argument(
        "--openapi-out",
        default=str(DEFAULT_OPENAPI_OUTPUT),
        help=f"Output path for OpenAPI JSON (default: {DEFAULT_OPENAPI_OUTPUT}).",
    )
    parser.add_argument(
        "--types-out",
        default=str(DEFAULT_TYPES_OUTPUT),
        help=f"Output path for TypeScript contract (default: {DEFAULT_TYPES_OUTPUT}).",
    )
    ns = parser.parse_args(list(argv) if argv is not None else None)
    openapi_written, types_written = export_contracts(
        openapi_path=ns.openapi_out,
        types_path=ns.types_out,
    )
    print(f"Exported Sandbox OpenAPI schema to {openapi_written}")
    print(f"Exported Sandbox TypeScript types to {types_written}")
    return 0


__all__ = [
    "DEFAULT_OPENAPI_OUTPUT",
    "DEFAULT_TYPES_OUTPUT",
    "build_openapi_schema",
    "export_contracts",
    "export_openapi_schema",
    "generate_typescript_types",
    "main",
]


if __name__ == "__main__":
    raise SystemExit(main())
