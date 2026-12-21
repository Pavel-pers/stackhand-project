"""Custom OpenAPI schema post-processing preserving exact public SSE/validation contract."""

from __future__ import annotations

import json
from typing import Any

from fastapi import FastAPI
from fastapi.openapi.utils import get_openapi

from stackhand.app.schemas import (
    CardEventData,
    ClosedEventData,
    MessageEventData,
    QuestionEventData,
    StatusEventData,
    ValidationErrorResponse,
)


def attach_custom_openapi(app: FastAPI) -> None:
    """Attach the custom OpenAPI generator exporting named SSE unions and sanitized 422 schemas."""

    def custom_openapi() -> dict[str, Any]:
        if app.openapi_schema is not None:
            return app.openapi_schema

        schema = get_openapi(
            title=app.title,
            version=app.version,
            description=app.description,
            routes=app.routes,
        )
        components = schema.setdefault("components", {})
        schemas = components.setdefault("schemas", {})

        # Ensure all 5 shared SSE/snapshot event schemas and their named union are exported.
        for model_cls in (
            StatusEventData,
            QuestionEventData,
            CardEventData,
            MessageEventData,
            ClosedEventData,
        ):
            name = model_cls.__name__
            if name not in schemas:
                schemas[name] = model_cls.model_json_schema(ref_template="#/components/schemas/{model}")

        schemas["PublicEventData"] = {
            "title": "PublicEventData",
            "oneOf": [
                {"$ref": "#/components/schemas/StatusEventData"},
                {"$ref": "#/components/schemas/QuestionEventData"},
                {"$ref": "#/components/schemas/CardEventData"},
                {"$ref": "#/components/schemas/MessageEventData"},
                {"$ref": "#/components/schemas/ClosedEventData"},
            ],
            "discriminator": {
                "propertyName": "kind",
                "mapping": {
                    "status": "#/components/schemas/StatusEventData",
                    "question": "#/components/schemas/QuestionEventData",
                    "card": "#/components/schemas/CardEventData",
                    "message": "#/components/schemas/MessageEventData",
                    "closed": "#/components/schemas/ClosedEventData",
                },
            },
        }

        # Reuse the named PublicEventData schema directly inside PublicEventEnvelope.
        if "PublicEventEnvelope" in schemas:
            schemas["PublicEventEnvelope"]["properties"]["data"] = {
                "$ref": "#/components/schemas/PublicEventData"
            }

        # Ensure standard 422 responses reference our sanitized ValidationErrorResponse schema.
        val_schema = ValidationErrorResponse.model_json_schema(
            ref_template="#/components/schemas/{model}"
        )
        for def_name, def_val in val_schema.pop("$defs", {}).items():
            schemas.setdefault(def_name, def_val)
        schemas["ValidationErrorResponse"] = val_schema

        for path_item in schema.get("paths", {}).values():
            for op in path_item.values():
                if not isinstance(op, dict):
                    continue
                responses = op.get("responses", {})
                if "422" in responses:
                    content = responses["422"].get("content", {})
                    app_json = content.get("application/json", {})
                    if app_json.get("schema", {}).get("$ref") == "#/components/schemas/HTTPValidationError":
                        app_json["schema"] = {"$ref": "#/components/schemas/ValidationErrorResponse"}

        # Remove unused default FastAPI HTTPValidationError/ValidationError schemas.
        paths_json = json.dumps(schema.get("paths", {}))
        if '"#/components/schemas/HTTPValidationError"' not in paths_json:
            schemas.pop("HTTPValidationError", None)
        if '"#/components/schemas/ValidationError"' not in paths_json:
            schemas.pop("ValidationError", None)

        app.openapi_schema = schema
        return schema

    app.openapi = custom_openapi  # type: ignore[method-assign]


__all__ = ["attach_custom_openapi"]
