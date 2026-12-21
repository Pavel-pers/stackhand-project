"""Reference parity tests for local Ollama 0.40.21 Qwen3.8 & Qwen3.5 renderers.

Ports all reference flows, reasoning-effort cases, invalid-transcript checks, and
assistant prefill behavior from `models/inference/metadata/ollama_v0.40.21_qwen38_test.go`,
plus explicit coverage of `qwen3.5` (`Qwen3.6-35B-A3B`) renderer differences from
`models/inference/metadata/ollama_v0.40.21_qwen35.go`.
"""

from __future__ import annotations

from typing import Any

import pytest

from stackhand.inference import RequestRenderError
from stackhand.inference.renderer import (
    QWEN38_LOW_REASONING_INSTRUCTIONS,
    QWEN38_XHIGH_REASONING_INSTRUCTIONS,
    get_renderer,
    new_qwen35_renderer,
    new_qwen38_renderer,
    qwen38_reasoning_instructions,
)

WEATHER_TOOLS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "get_weather",
            "description": "Get weather",
            "parameters": {
                "type": "object",
                "required": ["city"],
                "properties": {"city": {"type": "string"}},
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_uv",
            "description": "Get UV index",
            "parameters": {
                "type": "object",
                "required": ["city"],
                "properties": {"city": {"type": "string"}},
            },
        },
    },
]

TOOL_HEADER = (
    "<|im_start|>system\n"
    "# Tools\n\n"
    "You have access to the following functions:\n\n"
    "<tools>\n"
    '{"type": "function", "function": {"name": "get_weather", "description": "Get weather", '
    '"parameters": {"type": "object", "required": ["city"], "properties": {"city": {"type": "string"}}}}}\n'
    '{"type": "function", "function": {"name": "get_uv", "description": "Get UV index", '
    '"parameters": {"type": "object", "required": ["city"], "properties": {"city": {"type": "string"}}}}}\n'
    "</tools>\n\n"
    "If you choose to call a function ONLY reply in the following format with NO suffix:\n\n"
    "<tool_call>\n"
    "<function=example_function_name>\n"
    "<parameter=example_parameter_1>\n"
    "value_1\n"
    "</parameter>\n"
    "<parameter=example_parameter_2>\n"
    "This is the value for the second parameter\n"
    "that can span\n"
    "multiple lines\n"
    "</parameter>\n"
    "</function>\n"
    "</tool_call>\n\n"
    "<IMPORTANT>\n"
    "Reminder:\n"
    "- Function calls MUST follow the specified format: an inner <function=...></function> "
    "block must be nested within <tool_call></tool_call> XML tags\n"
    "- Required parameters MUST be specified\n"
    "- You may provide optional reasoning for your function call in natural language BEFORE "
    "the function call, but NOT after\n"
    "- If there is no function call available, answer the question like normal with your "
    "current knowledge and do not tell the user about function calls\n"
    "</IMPORTANT><|im_end|>\n"
)

DEVELOPER_TOOL_HEADER = (
    TOOL_HEADER.removesuffix("<|im_end|>\n") + "\n\nUse tools when requested.<|im_end|>\n"
)


@pytest.mark.parametrize(
    ("case_name", "messages", "tools", "think", "expected"),
    [
        (
            "default xhigh injects system guidance",
            [{"role": "user", "content": "Hello"}],
            [],
            None,
            (
                f"<|im_start|>system\n{QWEN38_XHIGH_REASONING_INSTRUCTIONS}<|im_end|>\n"
                "<|im_start|>user\nHello<|im_end|>\n"
                "<|im_start|>assistant\n<think>\n"
            ),
        ),
        (
            "developer instruction maps to system",
            [
                {"role": "developer", "content": "Use Go."},
                {"role": "user", "content": "Hello"},
            ],
            [],
            None,
            (
                f"<|im_start|>system\n{QWEN38_XHIGH_REASONING_INSTRUCTIONS}\n\nUse Go.<|im_end|>\n"
                "<|im_start|>user\nHello<|im_end|>\n"
                "<|im_start|>assistant\n<think>\n"
            ),
        ),
        (
            "system and developer instructions merge",
            [
                {"role": "system", "content": "Base policy."},
                {"role": "developer", "content": "Use Go."},
                {"role": "user", "content": "Hello"},
            ],
            [],
            None,
            (
                f"<|im_start|>system\n{QWEN38_XHIGH_REASONING_INSTRUCTIONS}\n\n"
                "Base policy.\n\nUse Go.<|im_end|>\n"
                "<|im_start|>user\nHello<|im_end|>\n"
                "<|im_start|>assistant\n<think>\n"
            ),
        ),
        (
            "multiple leading system instructions merge",
            [
                {"role": "system", "content": "Base policy."},
                {"role": "system", "content": "Request policy."},
                {"role": "user", "content": "Hello"},
            ],
            [],
            None,
            (
                f"<|im_start|>system\n{QWEN38_XHIGH_REASONING_INSTRUCTIONS}\n\n"
                "Base policy.\n\nRequest policy.<|im_end|>\n"
                "<|im_start|>user\nHello<|im_end|>\n"
                "<|im_start|>assistant\n<think>\n"
            ),
        ),
        (
            "request system after base conversation merges with base policy",
            [
                {"role": "system", "content": "Base policy."},
                {"role": "user", "content": "Base question"},
                {"role": "assistant", "content": "Base answer"},
                {"role": "system", "content": "Request policy."},
                {"role": "user", "content": "Current question"},
            ],
            [],
            None,
            (
                f"<|im_start|>system\n{QWEN38_XHIGH_REASONING_INSTRUCTIONS}\n\n"
                "Base policy.\n\nRequest policy.<|im_end|>\n"
                "<|im_start|>user\nBase question<|im_end|>\n"
                "<|im_start|>assistant\n<think>\n\n</think>\n\nBase answer<|im_end|>\n"
                "<|im_start|>user\nCurrent question<|im_end|>\n"
                "<|im_start|>assistant\n<think>\n"
            ),
        ),
        (
            "boolean true uses API medium effort",
            [
                {"role": "system", "content": " Be concise. \n"},
                {"role": "user", "content": "Hello"},
            ],
            [],
            True,
            (
                "<|im_start|>system\nBe concise.<|im_end|>\n"
                "<|im_start|>user\nHello<|im_end|>\n"
                "<|im_start|>assistant\n<think>\n"
            ),
        ),
        (
            "low effort injects concise guidance",
            [{"role": "user", "content": "Hello"}],
            [],
            "low",
            (
                f"<|im_start|>system\n{QWEN38_LOW_REASONING_INSTRUCTIONS}<|im_end|>\n"
                "<|im_start|>user\nHello<|im_end|>\n"
                "<|im_start|>assistant\n<think>\n"
            ),
        ),
        (
            "thinking disabled emits explicit empty block",
            [{"role": "user", "content": "Hello"}],
            [],
            False,
            (
                "<|im_start|>user\nHello<|im_end|>\n"
                "<|im_start|>assistant\n<think>\n\n</think>\n\n"
            ),
        ),
        (
            "preserves reasoning metadata without extracting content tags",
            [
                {"role": "user", "content": "First"},
                {
                    "role": "assistant",
                    "thinking": "Plan",
                    "content": "<think>literal</think>\nAnswer",
                },
                {"role": "user", "content": "Next"},
            ],
            [],
            None,
            (
                f"<|im_start|>system\n{QWEN38_XHIGH_REASONING_INSTRUCTIONS}<|im_end|>\n"
                "<|im_start|>user\nFirst<|im_end|>\n"
                "<|im_start|>assistant\n<think>\nPlan\n</think>\n\n"
                "<think>literal</think>\nAnswer<|im_end|>\n"
                "<|im_start|>user\nNext<|im_end|>\n"
                "<|im_start|>assistant\n<think>\n"
            ),
        ),
        (
            "developer instruction with tools",
            [
                {"role": "developer", "content": "Use tools when requested."},
                {"role": "user", "content": "Check the weather."},
            ],
            WEATHER_TOOLS,
            True,
            DEVELOPER_TOOL_HEADER
            + "<|im_start|>user\nCheck the weather.<|im_end|>\n"
            + "<|im_start|>assistant\n<think>\n",
        ),
        (
            "tool call result and next generation prompt",
            [
                {"role": "user", "content": "Weather?"},
                {
                    "role": "assistant",
                    "thinking": "Need current data.",
                    "content": "I'll check.",
                    "tool_calls": [
                        {
                            "function": {
                                "name": "get_weather",
                                "arguments": {"city": "Montréal"},
                            }
                        }
                    ],
                },
                {"role": "tool", "content": '{"temp": 18}'},
            ],
            WEATHER_TOOLS,
            True,
            TOOL_HEADER
            + "<|im_start|>user\nWeather?<|im_end|>\n"
            + "<|im_start|>assistant\n<think>\nNeed current data.\n</think>\n\n"
            + "I'll check.\n\n"
            + "<tool_call>\n<function=get_weather>\n<parameter=city>\nMontréal\n</parameter>\n"
            + "</function>\n</tool_call><|im_end|>\n"
            + "<|im_start|>user\n<tool_response>\n"
            + '{"temp": 18}\n'
            + "</tool_response><|im_end|>\n"
            + "<|im_start|>assistant\n<think>\n",
        ),
        (
            "image content",
            [{"role": "user", "content": "Describe this.", "images": [b"\x01"]}],
            [],
            False,
            (
                "<|im_start|>user\n"
                "<|vision_start|><|image_pad|><|vision_end|>Describe this.<|im_end|>\n"
                "<|im_start|>assistant\n<think>\n\n</think>\n\n"
            ),
        ),
    ],
)
def test_qwen38_renderer_matches_ollama_v04021_reference_flows(
    case_name: str,
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]],
    think: Any,
    expected: str,
) -> None:
    """All 12 reference cases ported verbatim from `ollama_v0.40.21_qwen38_test.go`."""
    renderer = new_qwen38_renderer()
    got = renderer.render(messages=messages, tools=tools, think=think)
    assert got == expected, f"Mismatch in Go reference case {case_name!r}"


@pytest.mark.parametrize(
    ("think", "expected"),
    [
        (None, QWEN38_XHIGH_REASONING_INSTRUCTIONS),
        (True, ""),
        (False, ""),
        ("low", QWEN38_LOW_REASONING_INSTRUCTIONS),
        ("medium", ""),
        ("xhigh", QWEN38_XHIGH_REASONING_INSTRUCTIONS),
        ("future", QWEN38_XHIGH_REASONING_INSTRUCTIONS),
        ("high", QWEN38_XHIGH_REASONING_INSTRUCTIONS),
        ("max", QWEN38_XHIGH_REASONING_INSTRUCTIONS),
    ],
)
def test_qwen38_renderer_reasoning_effort_table(think: Any, expected: str) -> None:
    """All 9 cases ported verbatim from `TestQwen38RendererReasoningEffort`."""
    assert qwen38_reasoning_instructions(think) == expected


@pytest.mark.parametrize(
    ("messages", "expected_err"),
    [
        ([], "no messages provided"),
        ([{"role": "system", "content": "Hello"}], "no user query found in messages"),
        (
            [
                {"role": "system", "content": "", "images": [b"\x01"]},
                {"role": "user", "content": "Hello"},
            ],
            "system message cannot contain images",
        ),
    ],
)
def test_qwen38_renderer_rejects_invalid_transcripts(
    messages: list[dict[str, Any]],
    expected_err: str,
) -> None:
    """All 3 cases ported verbatim from `TestQwen38RendererRejectsInvalidTranscripts`."""
    renderer = new_qwen38_renderer()
    with pytest.raises(RequestRenderError) as exc_info:
        renderer.render(messages=messages)
    assert exc_info.value.step == "render"
    assert exc_info.value.input_tokens is None
    assert str(exc_info.value) == expected_err


def test_qwen38_renderer_assistant_prefill_matches_go_reference() -> None:
    """Port of `TestQwen38RendererAssistantPrefillKnownJinjaDifference`."""
    messages = [
        {"role": "user", "content": "Complete this"},
        {"role": "assistant", "thinking": "Draft", "content": "Partial"},
    ]
    got = new_qwen38_renderer().render(messages=messages)
    expected = (
        f"<|im_start|>system\n{QWEN38_XHIGH_REASONING_INSTRUCTIONS}<|im_end|>\n"
        "<|im_start|>user\nComplete this<|im_end|>\n"
        "<|im_start|>assistant\n<think>\nDraft\n</think>\n\nPartial"
    )
    assert got == expected


def test_qwen35_renderer_differs_from_qwen38_on_low_guidance_and_prior_thinking() -> None:
    """Verify exact Ollama 0.40.21 `qwen3.5` vs `qwen3.8` behavioral differences (`qwen35.go`).

    - `qwen3.8` declares `[False, 'low', 'medium', 'xhigh']`, injects low guidance, and keeps
      prior assistant thinking even BEFORE the latest user clarification (`alwaysRenderAssistantThinkBlock=True`).
    - `qwen3.5` declares `[False, True]`, injects NO low guidance, drops prior assistant thinking
      at/before `lastQueryIndex`, keeps thinking AFTER `lastQueryIndex`, and strips tagged `<think>`
      from earlier assistant content.
    """
    r38 = get_renderer("qwen3.8")
    r35 = get_renderer("qwen3.5")

    assert r38.thinking_spec().values == (False, "low", "medium", "xhigh")
    assert r38.thinking_spec().default == "xhigh"
    assert r35.thinking_spec().values == (False, True)
    assert r35.thinking_spec().default is True

    # History with a prior assistant turn BEFORE a user clarification, plus an active tool turn AFTER it.
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": "Роль оркестратора."},
        {"role": "user", "content": "Какая нагрузка сейчас?"},
        {
            "role": "assistant",
            "thinking": "PRIOR_THINKING_MARKER_BEFORE_CLARIFICATION",
            "content": "Загрузка CPU 24 %.",
        },
        {"role": "user", "content": "А за последние сутки?"},
        {
            "role": "assistant",
            "thinking": "ACTIVE_THINKING_MARKER_AFTER_CLARIFICATION",
            "content": "",
            "tool_calls": [
                {
                    "function": {
                        "name": "host.load_profile",
                        "arguments": {
                            "resource": "cpu",
                            "window": {
                                "start": "2026-10-27T00:00:00Z",
                                "end": "2026-10-28T00:00:00Z",
                            },
                        },
                    }
                }
            ],
        },
        {"role": "tool", "content": '{"data":[]}'},
        {"role": "tool", "content": '{"data":[{"cpu":12}]}'},
    ]

    rendered_38 = r38.render(messages=messages, tools=WEATHER_TOOLS[:1], think="low")
    rendered_35 = r35.render(messages=messages, tools=WEATHER_TOOLS[:1], think="low")

    # 1. Reasoning-effort low guidance appears ONLY in qwen3.8.
    assert QWEN38_LOW_REASONING_INSTRUCTIONS in rendered_38
    assert QWEN38_LOW_REASONING_INSTRUCTIONS not in rendered_35

    # 2. Prior thinking before last user clarification is preserved in qwen3.8, dropped in qwen3.5.
    assert "PRIOR_THINKING_MARKER_BEFORE_CLARIFICATION" in rendered_38
    assert "PRIOR_THINKING_MARKER_BEFORE_CLARIFICATION" not in rendered_35

    # 3. Active multi-step tool thinking AFTER last user clarification is preserved in BOTH.
    assert "ACTIVE_THINKING_MARKER_AFTER_CLARIFICATION" in rendered_38
    assert "ACTIVE_THINKING_MARKER_AFTER_CLARIFICATION" in rendered_35

    # 4. Non-string nested tool argument matches Ollama 0.40.21 Go json.Marshal (compact, sorted keys);
    #    consecutive tool responses share one user turn.
    expected_nested = '{"end":"2026-10-28T00:00:00Z","start":"2026-10-27T00:00:00Z"}'
    assert expected_nested in rendered_38
    assert expected_nested in rendered_35
    grouped_tools = (
        '<|im_start|>user\n<tool_response>\n{"data":[]}\n</tool_response>'
        '\n<tool_response>\n{"data":[{"cpu":12}]}\n</tool_response><|im_end|>\n'
    )
    assert grouped_tools in rendered_38
    assert grouped_tools in rendered_35

    # 5. think=False differs in generation prompt prefill (`emitEmptyThinkOnNoThink`).
    no_think_msgs = [{"role": "user", "content": "Hi"}]
    assert r38.render(no_think_msgs, think=False).endswith("<|im_start|>assistant\n<think>\n\n</think>\n\n")
    assert r35.render(no_think_msgs, think=False).endswith("<|im_start|>assistant\n")
    assert not r35.render(no_think_msgs, think=False).endswith("<think>\n\n</think>\n\n")

    # 6. qwen3.5 extracts literal `<think>...</think>` when `thinking` field is empty.
    tagged_msgs = [
        {"role": "user", "content": "First"},
        {"role": "assistant", "content": "<think>inline-plan</think>\nAnswer"},
        {"role": "user", "content": "Second"},
    ]
    out_35 = new_qwen35_renderer().render(tagged_msgs, think=True)
    assert "<think>inline-plan</think>" not in out_35
    assert "<|im_start|>assistant\nAnswer<|im_end|>\n" in out_35
