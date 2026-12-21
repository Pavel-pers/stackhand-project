"""Deterministic calibration control inputs for local verification (I-2) & stand checks (I-5)."""

from __future__ import annotations

import copy
import json
from collections.abc import Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage, ToolMessage

from stackhand.inference.context import ContextBudgetGate, ContextBudgetResult
from stackhand.inference.profiles import BuildProfile, get_build_profile
from stackhand.inference.types import (
    RAW_TOOL_CALLS_KEY,
    REASONING_CONTENT_KEY,
    ModelConfig,
    ModelInput,
    PreparedRequest,
)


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


__all__ = [
    "CONTROL_TOOLS",
    "ControlInputCase",
    "build_calibration_cases",
    "build_exact_token_control_input",
    "build_short_control_input",
]
