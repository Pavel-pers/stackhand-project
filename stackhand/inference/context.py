"""Full-model-input context window gate and deterministic I-5 calibration cases (I05 / Phase I-2)."""

from __future__ import annotations

import copy
import json
from collections.abc import Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage, ToolMessage

from stackhand.inference.codec import prepare_request
from stackhand.inference.profiles import BuildProfile, get_build_profile, sha256_bytes
from stackhand.inference.renderer import render_prepared_request
from stackhand.inference.tokenizer import VerifiedGGUFTokenizer, load_tokenizer
from stackhand.inference.types import (
    RAW_TOOL_CALLS_KEY,
    REASONING_CONTENT_KEY,
    ModelConfig,
    ModelInput,
    NotSent,
    PreparedRequest,
    RequestPreparationError,
)


@dataclass(frozen=True)
class ContextBudgetResult:
    """Outcome of local full-prompt context window verification before admission/POST."""

    allowed: bool
    prepared: PreparedRequest
    rendered_prompt: str
    rendered_sha256: str
    request_body_sha256: str
    input_tokens: int
    output_reserve: int
    num_ctx: int
    max_input_tokens: int
    not_sent: NotSent | None
    profile: BuildProfile


@dataclass(frozen=True)
class ControlInputCase:
    """Deterministic control input with exact wire bytes, rendered prompt, and provenance for I-5."""

    name: str
    model_input: ModelInput
    config: ModelConfig
    prepared: PreparedRequest
    request_body_sha256: str
    rendered_prompt: str
    rendered_sha256: str
    input_tokens: int
    expected_allowed: bool
    provenance: dict[str, Any]

    def summary_record(self) -> dict[str, Any]:
        """Return JSON-serializable calibration manifest record for Phase I-5 stand verification."""
        return {
            "name": self.name,
            "model": self.config.model,
            "seed": self.config.seed,
            "request_body_bytes": len(self.prepared.body),
            "request_body_sha256": self.request_body_sha256,
            "rendered_chars": len(self.rendered_prompt),
            "rendered_sha256": self.rendered_sha256,
            "input_tokens": self.input_tokens,
            "expected_allowed": self.expected_allowed,
            "provenance": copy.deepcopy(self.provenance),
        }


class ContextBudgetGate:
    """Single-source preflight gate: I-1 prepare -> Ollama 0.40.21 render -> GGUF tokenize.

    Performs zero network/HTTP calls, never mutates or truncates caller history, and shares
    the exact same SHA-256-verified GGUF vocabulary with raw-text token counting for H02.
    """

    def __init__(
        self,
        profile: str | BuildProfile,
        *,
        tokenizer: VerifiedGGUFTokenizer | None = None,
        metadata_path: Path | None = None,
        repo_root: Path | None = None,
    ) -> None:
        self._profile = get_build_profile(profile)
        self._tokenizer = (
            tokenizer
            if tokenizer is not None
            else load_tokenizer(
                self._profile,
                metadata_path=metadata_path,
                repo_root=repo_root,
            )
        )

    @property
    def profile(self) -> BuildProfile:
        return self._profile

    @property
    def tokenizer(self) -> VerifiedGGUFTokenizer:
        return self._tokenizer

    def count_text_tokens(self, text: str) -> int:
        """Count raw-text tokens directly without chat template wrapping (Group H H02)."""
        return self._tokenizer.count_tokens(text)

    def check_prepared(
        self,
        prepared: PreparedRequest,
        *,
        num_ctx: int | None = None,
        num_predict: int | None = None,
    ) -> ContextBudgetResult:
        """Render and tokenize an already-prepared I-1 `PreparedRequest` against the context gate."""
        if not isinstance(prepared, PreparedRequest):
            raise RequestPreparationError(
                f"Expected PreparedRequest, got {type(prepared).__name__}"
            )

        options = prepared.payload.get("options") if isinstance(prepared.payload, dict) else None
        resolved_ctx = num_ctx
        if resolved_ctx is None:
            raw_ctx = options.get("num_ctx") if isinstance(options, dict) else None
            resolved_ctx = raw_ctx if type(raw_ctx) is int else self._profile.num_ctx

        resolved_reserve = num_predict
        if resolved_reserve is None:
            raw_predict = options.get("num_predict") if isinstance(options, dict) else None
            resolved_reserve = (
                raw_predict if type(raw_predict) is int else self._profile.num_predict
            )

        if type(resolved_ctx) is not int or resolved_ctx <= 0:
            raise RequestPreparationError("num_ctx must be a positive int")
        if type(resolved_reserve) is not int or resolved_reserve <= 0:
            raise RequestPreparationError("num_predict must be a positive int")
        if resolved_reserve >= resolved_ctx:
            raise RequestPreparationError(
                f"Output reserve ({resolved_reserve}) must be smaller than num_ctx ({resolved_ctx})"
            )

        rendered = render_prepared_request(prepared, self._profile.renderer_name)
        token_ids = self._tokenizer.encode_ids(rendered)
        input_tokens = len(token_ids)
        max_input_tokens = resolved_ctx - resolved_reserve
        allowed = (input_tokens + resolved_reserve) <= resolved_ctx
        not_sent = (
            None
            if allowed
            else NotSent(
                reason="context_overflow",
                input_tokens=input_tokens,
                attempts_sent=0,
            )
        )
        return ContextBudgetResult(
            allowed=allowed,
            prepared=prepared,
            rendered_prompt=rendered,
            rendered_sha256=sha256_bytes(rendered.encode("utf-8")),
            request_body_sha256=sha256_bytes(prepared.body),
            input_tokens=input_tokens,
            output_reserve=resolved_reserve,
            num_ctx=resolved_ctx,
            max_input_tokens=max_input_tokens,
            not_sent=not_sent,
            profile=self._profile,
        )

    def check_request(
        self,
        request: ModelInput,
        config: ModelConfig,
    ) -> ContextBudgetResult:
        """Prepare `request` once via I-1, render, tokenize whole sequence, and evaluate budget."""
        if not isinstance(config, ModelConfig):
            raise RequestPreparationError(
                f"Expected ModelConfig, got {type(config).__name__}"
            )
        if config.num_predict >= config.num_ctx:
            raise RequestPreparationError(
                f"Output reserve ({config.num_predict}) must be smaller than num_ctx ({config.num_ctx})"
            )
        prepared = prepare_request(request, config)
        return self.check_prepared(
            prepared,
            num_ctx=config.num_ctx,
            num_predict=config.num_predict,
        )


def check_context_budget(
    request: ModelInput,
    config: ModelConfig,
    profile: str | BuildProfile,
    *,
    tokenizer: VerifiedGGUFTokenizer | None = None,
    metadata_path: Path | None = None,
    repo_root: Path | None = None,
) -> ContextBudgetResult:
    """Functional wrapper for one-shot full-request context budget verification."""
    gate = ContextBudgetGate(
        profile,
        tokenizer=tokenizer,
        metadata_path=metadata_path,
        repo_root=repo_root,
    )
    return gate.check_request(request, config)


# ---------------------------------------------------------------------------
# Deterministic Control Inputs for Local Verification (I-2) & Stand Calibration (I-5)
# ---------------------------------------------------------------------------

_CONTROL_WINDOW_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["start", "end"],
    "properties": {
        "start": {"type": "string", "format": "date-time"},
        "end": {"type": "string", "format": "date-time"},
    },
}

CONTROL_TOOLS: tuple[dict[str, Any], ...] = (
    {
        "type": "function",
        "function": {
            "name": "host.now_resources",
            "description": "Разовый замер текущей загрузки CPU, памяти и активных процессов.",
            "parameters": {
                "type": "object",
                "additionalProperties": False,
                "properties": {},
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "host.load_profile",
            "description": "Профиль нагрузки ресурса по часам или дням за окно [start, end).",
            "parameters": {
                "type": "object",
                "additionalProperties": False,
                "required": ["resource", "window", "step"],
                "properties": {
                    "resource": {"type": "string", "enum": ["cpu", "mem", "gpu", "disk_io"]},
                    "window": copy.deepcopy(_CONTROL_WINDOW_SCHEMA),
                    "step": {"type": "string", "enum": ["hour", "day"]},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "answer",
            "description": "Вернуть оркестратору сводку по поручению.",
            "parameters": {
                "type": "object",
                "additionalProperties": False,
                "required": ["text"],
                "properties": {
                    "text": {"type": "string", "minLength": 1},
                },
            },
        },
    },
)


def _control_turn_messages(
    *,
    tool_result_json: str,
    thinking_text: str = "Нужно сверить почасовой профиль CPU на web-01 и выделить пиковые часы.",
    extra_user_messages: Sequence[BaseMessage] = (),
) -> tuple[BaseMessage, ...]:
    call_id = "ctrl-call-1"
    raw_args: dict[str, Any] = {
        "resource": "cpu",
        "step": "hour",
        "window": {
            "start": "2026-10-27T00:00:00Z",
            "end": "2026-10-28T00:00:00Z",
        },
    }
    raw_call: dict[str, Any] = {
        "id": call_id,
        "function": {
            "name": "host.load_profile",
            "arguments": raw_args,
        },
    }
    sys_msg = SystemMessage(
        "Инструкция локального агента Stackhand. "
        "Используй только подтверждённые наблюдения ручек и возвращай итог вызовом answer."
    )
    user_msg = HumanMessage(
        "[Поручение оркестратора]\n"
        + json.dumps(
            {
                "prompt": "Собери профиль загрузки CPU на web-01 за последние сутки и назови пик.",
                "server": {
                    "server-name": "web-01",
                    "full-desc": "Ubuntu 24.04 LTS, 8 vCPU, 16 GiB RAM, сайт кафе.",
                    "tags-full-desc": {
                        "host": "systemd, журналы в /var/log, сбор метрик Telegraf",
                        "web": "nginx, HTTPS сайт portal",
                    },
                },
            },
            ensure_ascii=False,
            separators=(",", ":"),
        )
    )
    assistant_msg = AIMessage(
        content="",
        tool_calls=[
            {
                "id": call_id,
                "name": "host.load_profile",
                "args": copy.deepcopy(raw_args),
                "type": "tool_call",
            }
        ],
        additional_kwargs={
            RAW_TOOL_CALLS_KEY: [raw_call],
            REASONING_CONTENT_KEY: thinking_text,
        },
    )
    tool_msg = ToolMessage(
        name="host.load_profile",
        tool_call_id=call_id,
        content=tool_result_json,
    )
    return (sys_msg, user_msg, *extra_user_messages, assistant_msg, tool_msg)


def build_short_control_input() -> ModelInput:
    """Build a realistic short Stackhand control input with nested schema, thinking, call, and H02 result."""
    wrapper = {
        "data": [
            {"bucket": "2026-10-27T06:00:00Z", "avg_pct": 21.5, "p95_pct": 39.0, "max_pct": 44.2},
            {"bucket": "2026-10-27T07:00:00Z", "avg_pct": 58.1, "p95_pct": 81.0, "max_pct": 89.4},
        ],
        "period": {"start": "2026-10-27T00:00:00Z", "end": "2026-10-28T00:00:00Z"},
        "warnings": [
            "Покрытие метрик CPU: 2026-10-27T06:00:00Z..2026-10-27T08:00:00Z; часть интервала отсутствует."
        ],
        "truncated": True,
    }
    return ModelInput(
        messages=_control_turn_messages(
            tool_result_json=json.dumps(wrapper, ensure_ascii=False, separators=(",", ":"))
        ),
        tools=CONTROL_TOOLS,
    )


def _make_boundary_tool_payload(row_count: int, pad_digits: int) -> str:
    rows: list[dict[str, Any]] = [
        {
            "bucket": f"2026-10-27T{(idx // 60) % 24:02d}:{idx % 60:02d}:00Z",
            "avg_pct": 24.5,
            "p95_pct": 61.2,
            "max_pct": 89.4,
            "top_proc": "worker",
        }
        for idx in range(row_count)
    ]
    rows.append(
        {
            "bucket": "2026-10-27T23:59:00Z",
            "avg_pct": 31.0,
            "p95_pct": 70.0,
            "max_pct": 84.0,
            "pad": "0" * pad_digits,
        }
    )
    wrapper = {
        "data": rows,
        "period": {"start": "2026-10-27T00:00:00Z", "end": "2026-10-28T00:00:00Z"},
        "warnings": [
            "Сводка усечена по бюджету результата; приведены наиболее нагруженные интервалы."
        ],
        "truncated": True,
    }
    return json.dumps(wrapper, ensure_ascii=False, separators=(",", ":"))


def build_exact_token_control_input(
    gate: ContextBudgetGate,
    config: ModelConfig,
    target_tokens: int,
) -> tuple[ModelInput, ContextBudgetResult]:
    """Construct a deterministic full-request `ModelInput` hitting `target_tokens` real GGUF tokens.

    Uses binary search over structured H02 observation rows followed by exact single-digit
    padding (each digit is isolated by `\\p{N}` in Qwen3.5 pre-tokenization -> deterministic +1 token).
    """

    def _measure(rows: int, pad_digits: int) -> tuple[ModelInput, ContextBudgetResult]:
        model_input = ModelInput(
            messages=_control_turn_messages(
                tool_result_json=_make_boundary_tool_payload(rows, pad_digits)
            ),
            tools=CONTROL_TOOLS,
        )
        return model_input, gate.check_request(model_input, config)

    _, base_result = _measure(0, 1)
    if base_result.input_tokens > target_tokens:
        raise ValueError(
            f"Base control input already has {base_result.input_tokens} tokens > target {target_tokens}"
        )

    # Exponentially bracket an upper bound on row count.
    lo = 0
    hi = 1
    while True:
        _, probe = _measure(hi, 1)
        if probe.input_tokens > target_tokens:
            break
        lo = hi
        hi *= 2

    # Binary search for the largest row count with tokens <= target_tokens.
    best_rows = lo
    while lo <= hi:
        mid = (lo + hi) // 2
        _, probe = _measure(mid, 1)
        if probe.input_tokens <= target_tokens:
            best_rows = mid
            lo = mid + 1
        else:
            hi = mid - 1

    candidate_input, candidate_result = _measure(best_rows, 1)
    deficit = target_tokens - candidate_result.input_tokens
    if deficit > 0:
        candidate_input, candidate_result = _measure(best_rows, 1 + deficit)

    if candidate_result.input_tokens != target_tokens:
        raise RuntimeError(
            f"Exact token calibration missed target {target_tokens}: got {candidate_result.input_tokens}"
        )
    return candidate_input, candidate_result


class _UnsetType:
    """Sentinel distinguishing an omitted optional argument from an explicit ``None``."""


_UNSET = _UnsetType()


def build_calibration_cases(
    profile: str | BuildProfile,
    *,
    seed: int = 42,
    think_override: str | bool | None | _UnsetType = _UNSET,
    repo_root: Path | None = None,
) -> dict[str, ControlInputCase]:
    """Build all three deterministic control cases (`short`, `boundary_ok_57344`, `boundary_overflow_57345`).

    Captures exact wire bytes & SHA-256, rendered prompt & SHA-256, verified GGUF token count,
    and full build provenance for Phase I-5 live Ollama stand calibration.
    """
    resolved = get_build_profile(profile)
    gate = ContextBudgetGate(resolved, repo_root=repo_root)
    base_config = resolved.to_model_config(seed=seed)
    config = (
        base_config
        if isinstance(think_override, _UnsetType)
        else replace(base_config, think=think_override)
    )
    provenance = resolved.manifest_identity(repo_root=repo_root)
    provenance["tokenizer_vocab_size"] = gate.tokenizer.vocab_size
    provenance["tokenizer_merges_count"] = gate.tokenizer.merges_count
    provenance["tokenizer_pre"] = gate.tokenizer.pre_tokenizer_type
    provenance["tokenizer_nfc"] = gate.tokenizer.nfc_normalized

    short_input = build_short_control_input()
    short_res = gate.check_request(short_input, config)

    ok_target = resolved.max_input_tokens
    overflow_target = ok_target + 1
    ok_input, ok_res = build_exact_token_control_input(gate, config, ok_target)
    overflow_input, overflow_res = build_exact_token_control_input(gate, config, overflow_target)

    def _to_case(
        name: str,
        model_input: ModelInput,
        res: ContextBudgetResult,
        expected_allowed: bool,
    ) -> ControlInputCase:
        return ControlInputCase(
            name=name,
            model_input=model_input,
            config=config,
            prepared=res.prepared,
            request_body_sha256=res.request_body_sha256,
            rendered_prompt=res.rendered_prompt,
            rendered_sha256=res.rendered_sha256,
            input_tokens=res.input_tokens,
            expected_allowed=expected_allowed,
            provenance=copy.deepcopy(provenance),
        )

    return {
        "short": _to_case("short", short_input, short_res, True),
        "boundary_ok_57344": _to_case("boundary_ok_57344", ok_input, ok_res, True),
        "boundary_overflow_57345": _to_case(
            "boundary_overflow_57345", overflow_input, overflow_res, False
        ),
    }
