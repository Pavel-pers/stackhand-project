"""Canonical Ollama `/api/chat` request preparation and reply decoding (I-1).

Uses pinned `ChatOllama` (`bind_tools` + `_chat_params`) and applies only the minimal
targeted boundary fixes required where the pinned SDK drops or alters fields:
1. Preserving full tool JSON Schemas (including nested `additionalProperties: false`).
2. Preserving engine-issued tool call IDs and exact JSON argument types (e.g. `'["cpu"]'`).
3. Preserving `tool_name` on outgoing `ToolMessage`s and local-ID wire origin rules.
4. Preserving raw `ollama_tool_calls`, separate `reasoning_content`, and partial usage NULLs.
"""

from __future__ import annotations

import copy
import json
from collections.abc import Callable
from typing import Any
from uuid import uuid4

import httpx
from langchain_core.messages import (
    AIMessage,
    BaseMessage,
    InvalidToolCall,
    ToolCall,
    ToolMessage,
)
from langchain_core.messages.ai import UsageMetadata
from langchain_ollama import ChatOllama

from stackhand.inference.types import (
    DEFAULT_ATTEMPT_TIMEOUT_S,
    DEFAULT_BASE_URL,
    ENGINE_DURATION_KEYS,
    LOCAL_TOOL_CALL_IDS_KEY,
    RAW_TOOL_CALLS_KEY,
    REASONING_CONTENT_KEY,
    USAGE_COUNT_KEYS,
    ModelConfig,
    ModelInput,
    PreparedRequest,
    RequestPreparationError,
    local_tool_call_ids,
)

_ALL_METRIC_KEYS: tuple[str, ...] = (*USAGE_COUNT_KEYS, *ENGINE_DURATION_KEYS)


def _default_local_call_id() -> str:
    return f"local-{uuid4().hex}"


def build_chat_ollama(
    config: ModelConfig,
    *,
    base_url: str = DEFAULT_BASE_URL,
    http_timeout: httpx.Timeout | float | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> ChatOllama:
    """Create a configured async `ChatOllama` with no redirects, no env proxies, and 0 retries."""
    timeout_value: httpx.Timeout | float = (
        http_timeout if http_timeout is not None else httpx.Timeout(DEFAULT_ATTEMPT_TIMEOUT_S)
    )
    client_kwargs: dict[str, Any] = {
        "timeout": timeout_value,
        "trust_env": False,
        "follow_redirects": False,
    }
    async_transport: httpx.AsyncBaseTransport = (
        transport
        if transport is not None
        else httpx.AsyncHTTPTransport(retries=0, trust_env=False)
    )
    return ChatOllama(
        model=config.model,
        base_url=base_url,
        reasoning=config.think,
        seed=config.seed,
        num_ctx=config.num_ctx,
        num_predict=config.num_predict,
        temperature=config.temperature,
        top_p=config.top_p,
        top_k=config.top_k,
        client_kwargs=client_kwargs,
        async_client_kwargs={"transport": async_transport},
    )


def _build_stateless_chat_ollama(config: ModelConfig) -> ChatOllama:
    """Construct a `ChatOllama` instance without allocating HTTPX clients for pure preparation."""
    return ChatOllama.model_construct(
        model=config.model,
        reasoning=config.think,
        seed=config.seed,
        num_ctx=config.num_ctx,
        num_predict=config.num_predict,
        temperature=config.temperature,
        top_p=config.top_p,
        top_k=config.top_k,
        stop=None,
        format=None,
        logprobs=None,
        top_logprobs=None,
        keep_alive=None,
        mirostat=None,
        mirostat_eta=None,
        mirostat_tau=None,
        num_gpu=None,
        num_thread=None,
        repeat_last_n=None,
        repeat_penalty=None,
        tfs_z=None,
    )


def prepare_request_with_model(
    request: ModelInput,
    chat_model: ChatOllama,
    config: ModelConfig,
) -> PreparedRequest:
    """Build canonical `/api/chat` payload and UTF-8 bytes using `chat_model`."""
    if not isinstance(request, ModelInput):
        raise RequestPreparationError(f"Expected ModelInput, got {type(request).__name__}")
    if not request.messages:
        raise RequestPreparationError("ModelInput.messages must not be empty")

    for idx, message in enumerate(request.messages):
        if not isinstance(message, BaseMessage):
            raise RequestPreparationError(
                f"ModelInput.messages[{idx}] must be a BaseMessage, got {type(message).__name__}"
            )
        if isinstance(message, ToolMessage):
            if not isinstance(message.name, str) or not message.name.strip():
                raise RequestPreparationError(
                    f"ToolMessage at index {idx} requires a non-empty tool name"
                )
            if not isinstance(message.tool_call_id, str) or not message.tool_call_id.strip():
                raise RequestPreparationError(
                    f"ToolMessage at index {idx} requires a non-empty tool_call_id"
                )
        elif isinstance(message, AIMessage):
            reasoning = message.additional_kwargs.get(REASONING_CONTENT_KEY)
            if reasoning is not None and not isinstance(reasoning, str):
                raise RequestPreparationError(
                    f"AIMessage at index {idx} has non-string {REASONING_CONTENT_KEY}"
                )
            if RAW_TOOL_CALLS_KEY in message.additional_kwargs and not isinstance(
                message.additional_kwargs[RAW_TOOL_CALLS_KEY], list
            ):
                raise RequestPreparationError(
                    f"AIMessage at index {idx} has non-list {RAW_TOOL_CALLS_KEY}"
                )

    try:
        extra_kwargs: dict[str, Any] = {}
        if request.tools:
            for idx, tool in enumerate(request.tools):
                if not isinstance(tool, dict):
                    raise TypeError(
                        f"ModelInput.tools[{idx}] must be a schema dict, got {type(tool).__name__}"
                    )
            bound = chat_model.bind_tools(list(request.tools))
            bound_kwargs = getattr(bound, "kwargs", None)
            if not isinstance(bound_kwargs, dict) or "tools" not in bound_kwargs:
                raise RequestPreparationError("ChatOllama.bind_tools did not produce tools")
            extra_kwargs["tools"] = bound_kwargs["tools"]
        if config.truncate is not None:
            extra_kwargs["truncate"] = config.truncate

        params = chat_model._chat_params(
            list(request.messages),
            stream=False,
            **extra_kwargs,
        )
    except RequestPreparationError:
        raise
    except (TypeError, ValueError) as exc:
        raise RequestPreparationError(f"Failed to prepare Ollama chat params: {exc}") from exc

    active_native_ids: set[str] = set()
    for source, wire in zip(request.messages, params["messages"], strict=True):
        if isinstance(source, AIMessage):
            local_ids = set(local_tool_call_ids(source).keys())
            if RAW_TOOL_CALLS_KEY in source.additional_kwargs:
                wire.pop("tool_calls", None)
                raw_calls = source.additional_kwargs[RAW_TOOL_CALLS_KEY]
                if raw_calls:
                    wire["tool_calls"] = copy.deepcopy(raw_calls)
            elif local_ids and isinstance(wire.get("tool_calls"), list):
                for wire_call in wire["tool_calls"]:
                    if isinstance(wire_call, dict) and wire_call.get("id") in local_ids:
                        wire_call.pop("id", None)

            active_native_ids = {
                call["id"]
                for call in wire.get("tool_calls", [])
                if isinstance(call, dict)
                and isinstance(call.get("id"), str)
                and bool(call["id"])
                and call["id"] not in local_ids
            }
        elif isinstance(source, ToolMessage):
            wire["tool_name"] = source.name
            if source.tool_call_id not in active_native_ids:
                wire.pop("tool_call_id", None)
        else:
            active_native_ids = set()

    payload = {key: value for key, value in params.items() if value is not None}

    try:
        raw_json = json.dumps(
            payload,
            ensure_ascii=False,
            allow_nan=False,
            separators=(",", ":"),
        )
        body_bytes = raw_json.encode("utf-8")
        canonical_payload = json.loads(raw_json)
    except (TypeError, ValueError) as exc:
        raise RequestPreparationError(f"Failed to serialize Ollama request JSON: {exc}") from exc

    return PreparedRequest(
        payload=canonical_payload,
        body=body_bytes,
        model=config.model,
        seed=config.seed,
    )


def prepare_request(request: ModelInput, config: ModelConfig) -> PreparedRequest:
    """Prepare canonical Ollama `/api/chat` payload and UTF-8 bytes without network state."""
    if not isinstance(config, ModelConfig):
        raise RequestPreparationError(f"Expected ModelConfig, got {type(config).__name__}")
    stateless_model = _build_stateless_chat_ollama(config)
    return prepare_request_with_model(request, stateless_model, config)


def serialize_raw_ollama_tool_calls_json(raw_calls: Any) -> str | None:
    """Serialize non-empty raw `tool_calls` preserving exact insertion key order (`sort_keys=False`)."""
    if not isinstance(raw_calls, list) or not raw_calls:
        return None
    return json.dumps(raw_calls, ensure_ascii=False, separators=(",", ":"), sort_keys=False)


def extract_raw_ollama_tool_calls_json(body: Any) -> str | None:
    """Extract raw `message.tool_calls` JSON from a parsed Ollama reply preserving wire key order."""
    if not isinstance(body, dict):
        return None
    msg = body.get("message")
    if not isinstance(msg, dict):
        return None
    return serialize_raw_ollama_tool_calls_json(msg.get("tool_calls"))


def decode_ollama_reply(
    body: Any,
    *,
    local_id_factory: Callable[[], str] | None = None,
) -> AIMessage:
    """Decode a raw Ollama `/api/chat` JSON object into a Stackhand `AIMessage`.

    Raises `TypeError` or `ValueError` if the response envelope is malformed
    (mapped to `Failure(protocol)`). Parseable assistant replies with plain text,
    unknown tools, wrong argument types, malformed arguments, or multiple/duplicate
    tool calls always decode cleanly into an `AIMessage` for downstream validation by A03.
    """
    if not isinstance(body, dict):
        raise TypeError("Expected an Ollama response JSON object")
    if body.get("done") is not True:
        raise ValueError("Expected done=true in Ollama response")

    done_reason = body.get("done_reason")
    if done_reason is not None and not isinstance(done_reason, str):
        raise ValueError("Expected string done_reason in Ollama response")
    if done_reason in {"load", "unload"}:
        raise ValueError(f"Expected a complete generation, got done_reason={done_reason!r}")

    msg = body.get("message")
    if not isinstance(msg, dict) or msg.get("role") != "assistant":
        raise ValueError("Expected an assistant message in Ollama response")

    content = msg.get("content", "")
    if not isinstance(content, str):
        raise TypeError("Expected string message.content in Ollama response")

    reasoning = msg.get("thinking")
    if reasoning is not None and not isinstance(reasoning, str):
        raise ValueError("Expected string message.thinking in Ollama response")

    raw_calls_field = msg.get("tool_calls")
    if raw_calls_field is None:
        raw_calls: list[Any] = []
    elif isinstance(raw_calls_field, list):
        raw_calls = copy.deepcopy(raw_calls_field)
    else:
        raise ValueError("Expected list message.tool_calls in Ollama response")

    for metric_key in _ALL_METRIC_KEYS:
        val = body.get(metric_key)
        if val is not None and (type(val) is not int or val < 0):
            raise ValueError(
                f"Expected non-negative integer for {metric_key}, got {val!r}"
            )

    id_factory = local_id_factory or _default_local_call_id
    tool_calls: list[ToolCall] = []
    invalid_tool_calls: list[InvalidToolCall] = []
    local_ids: dict[str, int] = {}

    for pos, item in enumerate(raw_calls):
        raw_id = item.get("id") if isinstance(item, dict) else None
        if isinstance(raw_id, str) and raw_id:
            call_id = raw_id
        else:
            call_id = id_factory()
            if not isinstance(call_id, str) or not call_id:
                raise ValueError("local_id_factory must return a non-empty string")
            local_ids[call_id] = pos

        function = item.get("function") if isinstance(item, dict) else None
        if isinstance(function, dict):
            name = function.get("name")
            has_args = "arguments" in function
            raw_args = function.get("arguments") if has_args else None
        else:
            name = None
            has_args = False
            raw_args = None

        if isinstance(name, str) and bool(name) and isinstance(raw_args, dict):
            tool_calls.append(
                ToolCall(
                    name=name,
                    args=copy.deepcopy(raw_args),
                    id=call_id,
                    type="tool_call",
                )
            )
        else:
            invalid_name = name if isinstance(name, str) and bool(name) else None
            if has_args:
                invalid_args = (
                    raw_args
                    if isinstance(raw_args, str)
                    else json.dumps(raw_args, ensure_ascii=False)
                )
            else:
                invalid_args = json.dumps(item, ensure_ascii=False)

            invalid_tool_calls.append(
                InvalidToolCall(
                    type="invalid_tool_call",
                    name=invalid_name,
                    args=invalid_args,
                    id=call_id,
                    error="Expected non-empty function.name and JSON object arguments",
                )
            )

    additional_kwargs: dict[str, Any] = {RAW_TOOL_CALLS_KEY: raw_calls}
    if reasoning is not None:
        additional_kwargs[REASONING_CONTENT_KEY] = reasoning
    if local_ids:
        additional_kwargs[LOCAL_TOOL_CALL_IDS_KEY] = local_ids

    response_metadata: dict[str, Any] = {
        key: copy.deepcopy(val) for key, val in body.items() if key != "message"
    }
    for metric_key in _ALL_METRIC_KEYS:
        response_metadata.setdefault(metric_key, None)

    prompt_tokens = response_metadata["prompt_eval_count"]
    eval_tokens = response_metadata["eval_count"]
    usage_metadata: UsageMetadata | None = None
    if type(prompt_tokens) is int and type(eval_tokens) is int:
        usage_metadata = {
            "input_tokens": prompt_tokens,
            "output_tokens": eval_tokens,
            "total_tokens": prompt_tokens + eval_tokens,
        }

    return AIMessage(
        content=content,
        tool_calls=tool_calls,
        invalid_tool_calls=invalid_tool_calls,
        additional_kwargs=additional_kwargs,
        response_metadata=response_metadata,
        usage_metadata=usage_metadata,
    )
