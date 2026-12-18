"""O-02 / O-03 (02b / 03a): Eval-only OpenInference span attribute adapter.

Wraps ``openinference-instrumentation==0.1.86`` and ``openinference-semantic-conventions==0.1.48``
as pure attribute-building functions:
- NEVER imported by ``stackhand.observability.__init__`` (client-mode import firewall).
- Enforces ``env == "eval"`` BEFORE lazily importing ``openinference``.
- NEVER installs global instrumentors or creates any ``TracerProvider`` or spans.
- Rejects forbidden keys and secret/PII material prior to serialization into ``input.value``,
  ``output.value``, ``tool.parameters``, or ``metadata``.
"""

from __future__ import annotations

import math
import re
from collections.abc import Mapping, Sequence
from typing import Any, Literal

from stackhand.observability.contracts import is_safe_technical_id
from stackhand.observability.safe_log import (
    contains_secret_or_forbidden_material,
    is_forbidden_export_key,
)

_SAFE_TOOL_NAME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_.-]{0,63}$")
_SAFE_SHORT_TOKEN_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}$")


def _require_eval_env(env: str) -> None:
    """Reject any non-eval call BEFORE importing OpenInference."""
    if env != "eval":
        raise ValueError(f"OpenInference span attributes are forbidden in env={env!r}.")


def _sanitize_json_value(value: Any, *, path: str) -> Any:
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError(f"Non-finite float is forbidden at {path}.")
        return value
    if isinstance(value, str):
        if contains_secret_or_forbidden_material(value):
            raise ValueError(f"Secret or forbidden material detected in value at {path}.")
        return value
    if isinstance(value, Mapping):
        cleaned: dict[str, Any] = {}
        for k, v in value.items():
            if not isinstance(k, str) or not k:
                raise ValueError(f"Mapping keys must be non-empty strings at {path}.")
            if is_forbidden_export_key(k):
                raise ValueError(f"Forbidden export key {k!r} at {path}.")
            if contains_secret_or_forbidden_material(k):
                raise ValueError(f"Secret or forbidden material in key {k!r} at {path}.")
            cleaned[k] = _sanitize_json_value(v, path=f"{path}.{k}")
        return cleaned
    if isinstance(value, Sequence) and not isinstance(value, (bytes, bytearray)):
        return [
            _sanitize_json_value(item, path=f"{path}[{idx}]")
            for idx, item in enumerate(value)
        ]
    if contains_secret_or_forbidden_material(value):
        raise ValueError(f"Secret or forbidden object at {path}.")
    raise TypeError(f"Unsupported non-JSON value type {type(value).__name__} at {path}.")


def _validate_safe_projection_dict(data: Mapping[str, Any], *, label: str) -> dict[str, Any]:
    """Validate and copy a safe JSON projection mapping, blocking secrets and forbidden keys."""
    if not isinstance(data, Mapping):
        raise TypeError(f"{label} must be a mapping, got {type(data).__name__}.")
    result = _sanitize_json_value(data, path=label)
    assert isinstance(result, dict)
    return result


def _validate_non_neg_int_or_none(value: int | None, label: str) -> int | None:
    if value is None:
        return None
    if type(value) is not int:
        raise TypeError(f"{label} must be an int or None (bool is forbidden), got {type(value).__name__}.")
    if value < 0:
        raise ValueError(f"{label} must be >= 0, got {value}.")
    return value


def _validate_short_string(value: str, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label} must be a non-empty string.")
    if not _SAFE_SHORT_TOKEN_RE.fullmatch(value) or contains_secret_or_forbidden_material(value):
        raise ValueError(f"{label} contains invalid or forbidden characters.")
    return value


def build_token_count_attributes(
    prompt_eval_count: int | None,
    eval_count: int | None,
    *,
    env: str = "eval",
) -> dict[str, Any]:
    """Build OpenInference ``llm.token_count.*`` attributes preserving 0 and omitting NULLs.

    ``llm.token_count.total`` is emitted ONLY when BOTH ``prompt_eval_count`` and ``eval_count``
    are non-None integers (matching O-02-T08).
    """
    _require_eval_env(env)
    prompt_n = _validate_non_neg_int_or_none(prompt_eval_count, "prompt_eval_count")
    completion_n = _validate_non_neg_int_or_none(eval_count, "eval_count")

    token_count: dict[str, int] = {}
    if prompt_n is not None:
        token_count["prompt"] = prompt_n
    if completion_n is not None:
        token_count["completion"] = completion_n
    if prompt_n is not None and completion_n is not None:
        token_count["total"] = prompt_n + completion_n

    from openinference.instrumentation import get_llm_token_count_attributes

    if not token_count:
        return {}
    return dict(get_llm_token_count_attributes(token_count))  # type: ignore[arg-type]


def build_safe_io_attributes(
    *,
    env: str = "eval",
    safe_input: Mapping[str, Any] | None = None,
    safe_output: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Build OpenInference ``input.*`` / ``output.*`` JSON attributes from validated projections."""
    _require_eval_env(env)

    from openinference.instrumentation import get_input_attributes, get_output_attributes

    attrs: dict[str, Any] = {}
    if safe_input is not None:
        validated_in = _validate_safe_projection_dict(safe_input, label="safe_input")
        attrs.update(get_input_attributes(validated_in, mime_type="application/json"))
    if safe_output is not None:
        validated_out = _validate_safe_projection_dict(safe_output, label="safe_output")
        attrs.update(get_output_attributes(validated_out, mime_type="application/json"))
    return attrs


def build_llm_span_attributes(
    *,
    env: str = "eval",
    model_name: str,
    provider: str | None = None,
    system: str | None = "ollama",
    prompt_eval_count: int | None = None,
    eval_count: int | None = None,
    safe_input: Mapping[str, Any] | None = None,
    safe_output: Mapping[str, Any] | None = None,
    session_id: str | None = None,
    metadata: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Build complete safe OpenInference attributes for an LLM attempt span (eval-only)."""
    _require_eval_env(env)
    clean_model = _validate_short_string(model_name, "model_name")
    clean_provider = _validate_short_string(provider, "provider") if provider is not None else None
    clean_system = _validate_short_string(system, "system") if system is not None else None
    if session_id is not None and not is_safe_technical_id(session_id):
        raise ValueError("session_id must be a safe technical identifier.")
    validated_meta = (
        _validate_safe_projection_dict(metadata, label="metadata") if metadata is not None else None
    )

    from openinference.instrumentation import (
        get_llm_attributes,
        get_metadata_attributes,
        get_session_attributes,
        get_span_kind_attributes,
    )
    from openinference.semconv.trace import OpenInferenceSpanKindValues

    attrs: dict[str, Any] = {}
    attrs.update(get_span_kind_attributes(OpenInferenceSpanKindValues.LLM))
    attrs.update(
        get_llm_attributes(
            model_name=clean_model,
            provider=clean_provider,
            system=clean_system,
        )
    )
    attrs.update(build_token_count_attributes(prompt_eval_count, eval_count, env=env))
    attrs.update(
        build_safe_io_attributes(
            env=env,
            safe_input=safe_input,
            safe_output=safe_output,
        )
    )
    if session_id is not None:
        attrs.update(get_session_attributes(session_id=session_id))
    if validated_meta is not None:
        attrs.update(get_metadata_attributes(metadata=validated_meta))
    return attrs


def build_tool_span_attributes(
    *,
    env: str = "eval",
    tool_name: str,
    safe_input: Mapping[str, Any] | None = None,
    safe_output: Mapping[str, Any] | None = None,
    session_id: str | None = None,
    metadata: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Build complete safe OpenInference attributes for a TOOL execution span (eval-only)."""
    _require_eval_env(env)
    if (
        not isinstance(tool_name, str)
        or not _SAFE_TOOL_NAME_RE.fullmatch(tool_name)
        or contains_secret_or_forbidden_material(tool_name)
    ):
        raise ValueError("tool_name must be a valid safe tool identifier.")
    if session_id is not None and not is_safe_technical_id(session_id):
        raise ValueError("session_id must be a safe technical identifier.")

    validated_in = (
        _validate_safe_projection_dict(safe_input, label="safe_input") if safe_input is not None else None
    )
    validated_out = (
        _validate_safe_projection_dict(safe_output, label="safe_output")
        if safe_output is not None
        else None
    )
    validated_meta = (
        _validate_safe_projection_dict(metadata, label="metadata") if metadata is not None else None
    )

    from openinference.instrumentation import (
        get_metadata_attributes,
        get_session_attributes,
        get_span_kind_attributes,
        get_tool_attributes,
    )
    from openinference.semconv.trace import OpenInferenceSpanKindValues

    attrs: dict[str, Any] = {}
    attrs.update(get_span_kind_attributes(OpenInferenceSpanKindValues.TOOL))
    # openinference-instrumentation==0.1.86 requires `parameters` as a keyword-only arg.
    attrs.update(
        get_tool_attributes(
            name=tool_name,
            parameters=validated_in if validated_in is not None else {},
        )
    )
    attrs.update(
        build_safe_io_attributes(
            env=env,
            safe_input=validated_in,
            safe_output=validated_out,
        )
    )
    if session_id is not None:
        attrs.update(get_session_attributes(session_id=session_id))
    if validated_meta is not None:
        attrs.update(get_metadata_attributes(metadata=validated_meta))
    return attrs


def build_chain_or_agent_span_attributes(
    *,
    env: str = "eval",
    span_kind: Literal["CHAIN", "AGENT"],
    session_id: str | None = None,
    safe_input: Mapping[str, Any] | None = None,
    safe_output: Mapping[str, Any] | None = None,
    metadata: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Build safe OpenInference attributes for CHAIN or AGENT orchestration spans (eval-only)."""
    _require_eval_env(env)
    if span_kind not in ("CHAIN", "AGENT"):
        raise ValueError(f"Unsupported span_kind {span_kind!r}; expected 'CHAIN' or 'AGENT'.")
    if session_id is not None and not is_safe_technical_id(session_id):
        raise ValueError("session_id must be a safe technical identifier.")
    validated_meta = (
        _validate_safe_projection_dict(metadata, label="metadata") if metadata is not None else None
    )

    from openinference.instrumentation import (
        get_metadata_attributes,
        get_session_attributes,
        get_span_kind_attributes,
    )
    from openinference.semconv.trace import OpenInferenceSpanKindValues

    kind_enum = (
        OpenInferenceSpanKindValues.CHAIN
        if span_kind == "CHAIN"
        else OpenInferenceSpanKindValues.AGENT
    )
    attrs: dict[str, Any] = {}
    attrs.update(get_span_kind_attributes(kind_enum))
    attrs.update(
        build_safe_io_attributes(
            env=env,
            safe_input=safe_input,
            safe_output=safe_output,
        )
    )
    if session_id is not None:
        attrs.update(get_session_attributes(session_id=session_id))
    if validated_meta is not None:
        attrs.update(get_metadata_attributes(metadata=validated_meta))
    return attrs


__all__ = [
    "build_chain_or_agent_span_attributes",
    "build_llm_span_attributes",
    "build_safe_io_attributes",
    "build_token_count_attributes",
    "build_tool_span_attributes",
]
