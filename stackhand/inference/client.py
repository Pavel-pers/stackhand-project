"""Single-attempt async Ollama transport adapter (I-1).

Owns neither role history nor tool execution nor retry loops. Executes strictly one
non-streaming `POST /api/chat` per `attempt` under single-active-generation (`batch=1`).
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from time import monotonic_ns
from typing import Self
from uuid import uuid4

import httpx
from ollama import ResponseError

from stackhand.inference.codec import (
    build_chat_ollama,
    decode_ollama_reply,
    extract_raw_ollama_tool_calls_json,
    prepare_request_with_model,
)
from stackhand.inference.types import (
    DEFAULT_ATTEMPT_TIMEOUT_S,
    DEFAULT_BASE_URL,
    DEFAULT_NUM_CTX,
    DEFAULT_NUM_PREDICT,
    DEFAULT_TEMPERATURE,
    DEFAULT_THINK,
    DEFAULT_TOP_K,
    DEFAULT_TOP_P,
    STACKHAND_ATTEMPT_ID_HEADER,
    AttemptOutcome,
    Failure,
    ModelConfig,
    ModelInput,
    PreparedRequest,
    Reply,
    RequestPreparationError,
    parse_ttft_response_headers,
)


def _resolve_attempt_id(attempt_id: str | None) -> str:
    if attempt_id is None:
        return f"att-{uuid4().hex}"
    if (
        not isinstance(attempt_id, str)
        or not attempt_id.strip()
        or not attempt_id.isascii()
        or "\r" in attempt_id
        or "\n" in attempt_id
    ):
        raise ValueError("attempt_id must be a non-empty ASCII header-safe string or None")
    return attempt_id.strip()


def _exception_detail(exc: BaseException, fallback: str) -> str:
    text = str(exc).strip()
    return text if text else f"{fallback}: {type(exc).__name__}"


def _response_error_detail(exc: ResponseError) -> str:
    text = str(exc).strip()
    if text:
        return text
    return f"HTTP {exc.status_code}"


class OllamaAttempt:
    """Stateless single-attempt async Ollama adapter shared by all four Stackhand roles."""

    def __init__(
        self,
        config: ModelConfig,
        *,
        base_url: str = DEFAULT_BASE_URL,
        timeout_s: float = DEFAULT_ATTEMPT_TIMEOUT_S,
        http_timeout: httpx.Timeout | float | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        clock_ns: Callable[[], int] = monotonic_ns,
        local_id_factory: Callable[[], str] | None = None,
        slot: asyncio.Lock | None = None,
    ) -> None:
        if not isinstance(config, ModelConfig):
            raise TypeError(f"Expected ModelConfig, got {type(config).__name__}")
        if not isinstance(base_url, str) or not base_url.strip():
            raise ValueError("base_url must be a non-empty string")
        if isinstance(timeout_s, bool) or not isinstance(timeout_s, (int, float)) or timeout_s <= 0:
            raise ValueError("timeout_s must be a positive number")
        if slot is not None and not isinstance(slot, asyncio.Lock):
            raise TypeError(f"Expected asyncio.Lock or None for slot, got {type(slot).__name__}")

        self._config = config
        self._base_url = base_url
        self._timeout_s = float(timeout_s)
        self._clock_ns = clock_ns
        self._local_id_factory = local_id_factory
        self._model = build_chat_ollama(
            config,
            base_url=base_url,
            http_timeout=http_timeout if http_timeout is not None else httpx.Timeout(self._timeout_s),
            transport=transport,
        )
        self._slot = slot if slot is not None else asyncio.Lock()

    @classmethod
    def for_model(
        cls,
        model: str,
        seed: int,
        *,
        think: str | bool | None = DEFAULT_THINK,
        num_ctx: int = DEFAULT_NUM_CTX,
        num_predict: int = DEFAULT_NUM_PREDICT,
        temperature: float = DEFAULT_TEMPERATURE,
        top_p: float = DEFAULT_TOP_P,
        top_k: int = DEFAULT_TOP_K,
        truncate: bool | None = False,
        base_url: str = DEFAULT_BASE_URL,
        timeout_s: float = DEFAULT_ATTEMPT_TIMEOUT_S,
        http_timeout: httpx.Timeout | float | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        clock_ns: Callable[[], int] = monotonic_ns,
        local_id_factory: Callable[[], str] | None = None,
        slot: asyncio.Lock | None = None,
    ) -> OllamaAttempt:
        """Convenience constructor building `ModelConfig` inline."""
        config = ModelConfig(
            model=model,
            seed=seed,
            think=think,
            num_ctx=num_ctx,
            num_predict=num_predict,
            temperature=temperature,
            top_p=top_p,
            top_k=top_k,
            truncate=truncate,
        )
        return cls(
            config,
            base_url=base_url,
            timeout_s=timeout_s,
            http_timeout=http_timeout,
            transport=transport,
            clock_ns=clock_ns,
            local_id_factory=local_id_factory,
            slot=slot,
        )

    @property
    def config(self) -> ModelConfig:
        return self._config

    @property
    def base_url(self) -> str:
        return self._base_url

    @property
    def timeout_s(self) -> float:
        return self._timeout_s

    @property
    def slot(self) -> asyncio.Lock:
        """Single-active-generation (`batch=1`) lock shared with `TurnRunner`."""
        return self._slot

    @property
    def clock_ns(self) -> Callable[[], int]:
        """Monotonic nanosecond clock used for post-slot attempt timing."""
        return self._clock_ns

    def prepare(self, request: ModelInput) -> PreparedRequest:
        """Prepare canonical `/api/chat` JSON payload and exact UTF-8 wire bytes."""
        return prepare_request_with_model(request, self._model, self._config)

    async def _attempt_prepared_unlocked(
        self,
        prepared: PreparedRequest,
        *,
        attempt_id: str | None = None,
        start_ns: int | None = None,
        timeout_s: float | None = None,
        clock_ns: Callable[[], int] | None = None,
    ) -> AttemptOutcome:
        """Execute one `POST /api/chat` assuming the caller already holds `self._slot`."""
        if not isinstance(prepared, PreparedRequest):
            raise RequestPreparationError(
                f"Expected PreparedRequest, got {type(prepared).__name__}"
            )
        async_client = self._model._async_client
        if async_client is None:
            raise RuntimeError("Ollama async client is not initialized")

        resolved_attempt_id = _resolve_attempt_id(attempt_id)
        effective_clock = self._clock_ns if clock_ns is None else clock_ns
        effective_timeout_s = self._timeout_s if timeout_s is None else float(timeout_s)
        effective_start_ns = effective_clock() if start_ns is None else start_ns
        http_status: int | None = None
        try:
            async with asyncio.timeout(effective_timeout_s):
                response = await async_client._request_raw(
                    "POST",
                    "/api/chat",
                    content=prepared.body,
                    headers={
                        "content-type": "application/json",
                        STACKHAND_ATTEMPT_ID_HEADER: resolved_attempt_id,
                    },
                )
                http_status = response.status_code
                data = response.json()
                raw_tool_calls_json = extract_raw_ollama_tool_calls_json(data)
                message = decode_ollama_reply(
                    data,
                    local_id_factory=self._local_id_factory,
                )
                ttft = parse_ttft_response_headers(
                    response.headers,
                    expected_attempt_id=resolved_attempt_id,
                )
        except (TimeoutError, httpx.TimeoutException) as exc:
            return Failure(
                kind="timeout",
                detail=_exception_detail(exc, "Attempt timed out"),
                elapsed_ns=max(0, effective_clock() - effective_start_ns),
                status=None,
                attempt_id=resolved_attempt_id,
            )
        except (ConnectionError, httpx.TransportError) as exc:
            return Failure(
                kind="network",
                detail=_exception_detail(exc, "Network transport error"),
                elapsed_ns=max(0, effective_clock() - effective_start_ns),
                status=None,
                attempt_id=resolved_attempt_id,
            )
        except ResponseError as exc:
            return Failure(
                kind="http",
                detail=_response_error_detail(exc),
                elapsed_ns=max(0, effective_clock() - effective_start_ns),
                status=exc.status_code,
                attempt_id=resolved_attempt_id,
            )
        except httpx.HTTPStatusError as exc:
            return Failure(
                kind="http",
                detail=_exception_detail(exc, f"HTTP {exc.response.status_code}"),
                elapsed_ns=max(0, effective_clock() - effective_start_ns),
                status=exc.response.status_code,
                attempt_id=resolved_attempt_id,
            )
        except (TypeError, ValueError, httpx.DecodingError) as exc:
            return Failure(
                kind="protocol",
                detail=_exception_detail(exc, "Invalid Ollama response envelope"),
                elapsed_ns=max(0, effective_clock() - effective_start_ns),
                status=http_status,
                attempt_id=resolved_attempt_id,
            )

        return Reply(
            message=message,
            elapsed_ns=max(0, effective_clock() - effective_start_ns),
            http_status=http_status,
            attempt_id=resolved_attempt_id,
            ttft=ttft,
            raw_ollama_tool_calls_json=raw_tool_calls_json,
        )

    async def attempt_prepared(
        self,
        prepared: PreparedRequest,
        *,
        attempt_id: str | None = None,
    ) -> AttemptOutcome:
        """Execute strictly one `POST /api/chat` using already-prepared canonical bytes."""
        if not isinstance(prepared, PreparedRequest):
            raise RequestPreparationError(
                f"Expected PreparedRequest, got {type(prepared).__name__}"
            )
        async with self._slot:
            return await self._attempt_prepared_unlocked(prepared, attempt_id=attempt_id)

    async def attempt(
        self,
        request: ModelInput,
        *,
        attempt_id: str | None = None,
    ) -> AttemptOutcome:
        """Prepare `request` locally and execute strictly one `POST /api/chat`."""
        prepared = self.prepare(request)
        return await self.attempt_prepared(prepared, attempt_id=attempt_id)

    async def close(self) -> None:
        """Close underlying async and sync HTTP clients."""
        if self._model._async_client is not None:
            await self._model._async_client.close()
        if self._model._client is not None:
            self._model._client.close()

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, exc_type: object, exc: object, tb: object) -> None:
        await self.close()
