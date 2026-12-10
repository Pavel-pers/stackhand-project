"""Local Ollama 0.40.21 Qwen3.8 / Qwen3.5 prompt renderer (I05 / Phase I-2).

Faithfully mirrors `models/inference/metadata/ollama_v0.40.21_qwen35.go` for both
`qwen3.8` (`Qwen3.8-27B`) and `qwen3.5` (`Qwen3.6-35B-A3B`), operating directly on
I-1 `PreparedRequest.payload` so local token counting measures the exact wire request.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from stackhand.inference.profiles import RendererName
from stackhand.inference.types import PreparedRequest, RequestRenderError

IM_START_TAG = "<|im_start|>"
IM_END_TAG = "<|im_end|>"
VISION_IMAGE_PLACEHOLDER = "<|vision_start|><|image_pad|><|vision_end|>"
THINK_OPEN_TAG = "<think>"
THINK_CLOSE_TAG = "</think>"

QWEN38_XHIGH_REASONING_INSTRUCTIONS = (
    "Reasoning effort is set to xhigh. Please think carefully through the task, "
    "validate key assumptions, consider plausible alternatives, and prioritize "
    "correctness, consistency, and clarity in the final answer."
)
QWEN38_LOW_REASONING_INSTRUCTIONS = (
    "Reasoning effort is set to low. Keep your thinking brief and focused, "
    "moving directly to the conclusion without unnecessary elaboration."
)

QWEN35_TOOL_POSTAMBLE = (
    "\n</tools>\n\n"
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
    "</IMPORTANT>"
)


def _escape_go_html(serialized: str) -> str:
    """Mirror Go `encoding/json.Marshal` default HTML escaping of `<`, `>`, and `&`."""
    return (
        serialized.replace("&", "\\u0026")
        .replace("<", "\\u003c")
        .replace(">", "\\u003e")
    )


def _marshal_go_compact(obj: Any) -> str:
    """Serialize JSON matching Go `encoding/json.Marshal` (sorted map keys, compact, HTML-escaped)."""
    try:
        raw = json.dumps(
            obj,
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        )
    except (TypeError, ValueError) as exc:
        raise RequestRenderError(f"Failed to serialize JSON in renderer: {exc}") from exc
    return _escape_go_html(raw)


def _marshal_with_spaces(obj: Any) -> str:
    """Serialize JSON matching Ollama's `marshalWithSpaces` (Go struct order + spaces + HTML-escaped)."""
    try:
        raw = json.dumps(obj, ensure_ascii=False, allow_nan=False, separators=(", ", ": "))
    except (TypeError, ValueError) as exc:
        raise RequestRenderError(f"Failed to serialize JSON in renderer: {exc}") from exc
    return _escape_go_html(raw)


def _sort_arbitrary_json(value: Any) -> Any:
    """Recursively sort mapping keys to mirror Go `map[string]any` JSON marshaling."""
    if isinstance(value, Mapping):
        return {k: _sort_arbitrary_json(value[k]) for k in sorted(value.keys())}
    if isinstance(value, list):
        return [_sort_arbitrary_json(item) for item in value]
    if isinstance(value, tuple):
        return [_sort_arbitrary_json(item) for item in value]
    return value


def _normalize_ollama_tool_property(prop: Mapping[str, Any]) -> dict[str, Any]:
    """Normalize a JSON Schema property dict into Ollama 0.40.21 `api.ToolProperty` marshal order."""
    out: dict[str, Any] = {}
    known = {"anyOf", "type", "items", "description", "enum", "properties", "required"}

    any_of = prop.get("anyOf")
    if isinstance(any_of, Sequence) and not isinstance(any_of, (str, bytes)) and len(any_of) > 0:
        out["anyOf"] = [
            _normalize_ollama_tool_property(item) if isinstance(item, Mapping) else _sort_arbitrary_json(item)
            for item in any_of
        ]

    prop_type = prop.get("type")
    if prop_type is not None and prop_type != "" and prop_type != []:
        out["type"] = list(prop_type) if isinstance(prop_type, tuple) else prop_type

    if "items" in prop and prop["items"] is not None:
        out["items"] = _sort_arbitrary_json(prop["items"])

    description = prop.get("description")
    if isinstance(description, str) and description != "":
        out["description"] = description

    enum_vals = prop.get("enum")
    if isinstance(enum_vals, Sequence) and not isinstance(enum_vals, (str, bytes)) and len(enum_vals) > 0:
        out["enum"] = [_sort_arbitrary_json(v) for v in enum_vals]

    nested_props = prop.get("properties")
    if isinstance(nested_props, Mapping):
        out["properties"] = {
            k: (
                _normalize_ollama_tool_property(v)
                if isinstance(v, Mapping)
                else _sort_arbitrary_json(v)
            )
            for k, v in nested_props.items()
        }

    required = prop.get("required")
    if isinstance(required, Sequence) and not isinstance(required, (str, bytes)) and len(required) > 0:
        out["required"] = list(required)

    for extra_key in sorted(k for k in prop if k not in known):
        out[extra_key] = _sort_arbitrary_json(prop[extra_key])

    return out


def _normalize_ollama_tool_parameters(params: Mapping[str, Any]) -> dict[str, Any]:
    """Normalize `function.parameters` into Ollama 0.40.21 `api.ToolFunctionParameters` marshal order."""
    out: dict[str, Any] = {}
    known = {"type", "$defs", "items", "required", "properties"}

    out["type"] = params.get("type", "")

    defs = params.get("$defs")
    if isinstance(defs, Mapping) and len(defs) > 0:
        out["$defs"] = _sort_arbitrary_json(defs)

    if "items" in params and params["items"] is not None:
        out["items"] = _sort_arbitrary_json(params["items"])

    required = params.get("required")
    if isinstance(required, Sequence) and not isinstance(required, (str, bytes)) and len(required) > 0:
        out["required"] = list(required)

    raw_props = params.get("properties")
    if isinstance(raw_props, Mapping):
        out["properties"] = {
            k: (
                _normalize_ollama_tool_property(v)
                if isinstance(v, Mapping)
                else _sort_arbitrary_json(v)
            )
            for k, v in raw_props.items()
        }
    else:
        out["properties"] = None

    for extra_key in sorted(k for k in params if k not in known):
        out[extra_key] = _sort_arbitrary_json(params[extra_key])

    return out


def _normalize_ollama_tool(tool: Mapping[str, Any]) -> dict[str, Any]:
    """Normalize an incoming `/api/chat` tool dict to match Ollama 0.40.21 Go `api.Tool` marshaling."""
    out: dict[str, Any] = {}
    if "type" in tool:
        out["type"] = tool["type"]
    if "items" in tool and tool["items"] is not None:
        out["items"] = _sort_arbitrary_json(tool["items"])

    fn = tool.get("function")
    if isinstance(fn, Mapping):
        fn_out: dict[str, Any] = {}
        if "name" in fn:
            fn_out["name"] = fn["name"]
        desc = fn.get("description")
        if isinstance(desc, str) and desc != "":
            fn_out["description"] = desc
        params = fn.get("parameters")
        if isinstance(params, Mapping):
            fn_out["parameters"] = _normalize_ollama_tool_parameters(params)
        elif "parameters" in fn:
            fn_out["parameters"] = _sort_arbitrary_json(params)
        for extra_key in sorted(k for k in fn if k not in {"name", "description", "parameters"}):
            fn_out[extra_key] = _sort_arbitrary_json(fn[extra_key])
        out["function"] = fn_out

    for extra_key in sorted(k for k in tool if k not in {"type", "items", "function"}):
        out[extra_key] = _sort_arbitrary_json(tool[extra_key])
    return out


def format_tool_call_argument(value: Any) -> str:
    """Format one tool call argument value for `<parameter=name>...</parameter>`.

    Matches Ollama 0.40.21 Go `formatToolCallArgument`: strings are emitted raw;
    non-string JSON values are marshaled via Go `encoding/json.Marshal` (compact,
    sorted map keys, HTML-escaped `<`, `>`, `&`).
    """
    if isinstance(value, str):
        return value
    return _marshal_go_compact(value)


def _validate_think_value(think: Any) -> None:
    if think is None or type(think) is bool:
        return
    if isinstance(think, str) and bool(think):
        return
    raise RequestRenderError(f"invalid thinking value {think!r}")


def _think_bool(think: Any, *, default: bool) -> bool:
    if think is None:
        return default
    _validate_think_value(think)
    if type(think) is bool:
        return think
    return True


def qwen38_reasoning_instructions(think: Any) -> str:
    """Map Ollama `think` parameter to Qwen3.8 system reasoning guidance.

    Mirrors `qwen38ReasoningInstructions` in `ollama_v0.40.21_qwen35.go` and
    `TestQwen38RendererReasoningEffort` in `ollama_v0.40.21_qwen38_test.go`.
    """
    if think is None:
        return QWEN38_XHIGH_REASONING_INSTRUCTIONS
    _validate_think_value(think)
    if think is False:
        return ""
    if think is True:
        return ""
    if think == "low":
        return QWEN38_LOW_REASONING_INSTRUCTIONS
    if think == "medium":
        return ""
    if think == "xhigh":
        return QWEN38_XHIGH_REASONING_INSTRUCTIONS
    return QWEN38_XHIGH_REASONING_INSTRUCTIONS


def split_qwen35_reasoning_content(
    content: str,
    message_thinking: str,
    *,
    is_thinking: bool,
    extract_tagged_reasoning: bool,
) -> tuple[str, str]:
    """Port of `splitQwen35ReasoningContent` from `ollama_v0.40.21_qwen35.go`."""
    if is_thinking and message_thinking != "":
        return message_thinking.strip(), content

    if not extract_tagged_reasoning:
        return "", content

    reasoning = ""
    close_idx = content.find(THINK_CLOSE_TAG)
    if close_idx != -1:
        before = content[:close_idx]
        open_idx = before.rfind(THINK_OPEN_TAG)
        if open_idx != -1:
            reasoning = before[open_idx + len(THINK_OPEN_TAG) :]
        else:
            reasoning = before
        content = content[close_idx + len(THINK_CLOSE_TAG) :].lstrip("\n")

    return reasoning.strip(), content


def _validate_message_mapping(message: Any, index: int) -> Mapping[str, Any]:
    if not isinstance(message, Mapping):
        raise RequestRenderError(
            f"messages[{index}] must be a mapping, got {type(message).__name__}"
        )
    role = message.get("role")
    if not isinstance(role, str) or not role:
        raise RequestRenderError(f"messages[{index}].role must be a non-empty string")
    content = message.get("content", "")
    if content is not None and not isinstance(content, str):
        raise RequestRenderError(
            f"messages[{index}].content must be a string, got {type(content).__name__}"
        )
    thinking = message.get("thinking")
    if thinking is not None and not isinstance(thinking, str):
        raise RequestRenderError(
            f"messages[{index}].thinking must be a string, got {type(thinking).__name__}"
        )
    images = message.get("images")
    if images is not None and not isinstance(images, Sequence) or isinstance(images, (str, bytes)):
        raise RequestRenderError(f"messages[{index}].images must be a sequence")
    return message


def _message_images_count(message: Mapping[str, Any]) -> int:
    images = message.get("images")
    if images is None:
        return 0
    return len(images)


def _render_message_content(message: Mapping[str, Any]) -> str:
    content = message.get("content")
    text = "" if content is None else content
    image_count = _message_images_count(message)
    if image_count <= 0:
        return text
    return (VISION_IMAGE_PLACEHOLDER * image_count) + text


def normalize_qwen38_messages(
    messages: Sequence[Mapping[str, Any]],
) -> list[Mapping[str, Any]]:
    """Port of `normalizeQwen38Messages` from `ollama_v0.40.21_qwen35.go`.

    Folds all `system` and `developer` messages into a single leading `system` turn
    joined by `\\n\\n`, preserving instruction order and all conversation turns.
    """
    instruction_count = 0
    instructions: list[str] = []
    for message in messages:
        role = message["role"]
        if role not in ("system", "developer"):
            continue
        if _message_images_count(message) > 0:
            raise RequestRenderError(f"{role} message cannot contain images")
        instruction_count += 1
        trimmed = (message.get("content") or "").strip()
        if trimmed:
            instructions.append(trimmed)

    if instruction_count == 0 or (instruction_count == 1 and messages[0]["role"] == "system"):
        return list(messages)

    normalized: list[Mapping[str, Any]] = [
        {"role": "system", "content": "\n\n".join(instructions)}
    ]
    for message in messages:
        if message["role"] not in ("system", "developer"):
            normalized.append(message)
    return normalized


@dataclass(frozen=True)
class ThinkingSpec:
    """Declared thinking modes of an Ollama renderer (`Renderer.Thinking()`)."""

    values: tuple[bool | str, ...]
    default: bool | str


@dataclass(frozen=True)
class Qwen35Renderer:
    """Faithful Python port of Ollama 0.40.21 `Qwen35Renderer` (`qwen3.5` and `qwen3.8`)."""

    variant: RendererName
    is_thinking: bool = True
    always_render_assistant_think_block: bool = False
    emit_empty_think_on_no_think: bool = False

    def leading_bos(self) -> str:
        return ""

    def thinking_spec(self) -> ThinkingSpec:
        """Mirror `Qwen35Renderer.Thinking()` in `ollama_v0.40.21_qwen35.go`."""
        if self.variant == "qwen3.8":
            return ThinkingSpec(values=(False, "low", "medium", "xhigh"), default="xhigh")
        return ThinkingSpec(values=(False, True), default=self.is_thinking)

    def _validate_messages(self, messages: Sequence[Mapping[str, Any]]) -> None:
        if len(messages) == 0:
            raise RequestRenderError("no messages provided")
        if self.variant != "qwen3.8":
            return
        if messages[0]["role"] == "system" and _message_images_count(messages[0]) > 0:
            raise RequestRenderError("system message cannot contain images")

        found_user_query = False
        for message in messages:
            if message["role"] != "user":
                continue
            content = _render_message_content(message).strip()
            if not (content.startswith("<tool_response>") and content.endswith("</tool_response>")):
                found_user_query = True
                break
        if not found_user_query:
            raise RequestRenderError("no user query found in messages")

    def render(
        self,
        messages: Sequence[Mapping[str, Any]],
        tools: Sequence[Mapping[str, Any]] = (),
        think: Any = None,
    ) -> str:
        """Render wire `messages`, `tools`, and `think` into the exact Ollama prompt string."""
        if isinstance(messages, (str, bytes)) or not isinstance(messages, Sequence):
            raise RequestRenderError(f"messages must be a sequence, got {type(messages).__name__}")
        if isinstance(tools, (str, bytes)) or not isinstance(tools, Sequence):
            raise RequestRenderError(f"tools must be a sequence, got {type(tools).__name__}")

        validated_messages = [
            _validate_message_mapping(msg, idx) for idx, msg in enumerate(messages)
        ]
        validated_tools: list[Mapping[str, Any]] = []
        for idx, tool in enumerate(tools):
            if not isinstance(tool, Mapping):
                raise RequestRenderError(
                    f"tools[{idx}] must be a mapping, got {type(tool).__name__}"
                )
            validated_tools.append(tool)

        if self.variant == "qwen3.8":
            validated_messages = normalize_qwen38_messages(validated_messages)
        self._validate_messages(validated_messages)

        is_thinking = _think_bool(think, default=self.is_thinking)
        reasoning_instructions = ""
        if self.variant == "qwen3.8":
            reasoning_instructions = qwen38_reasoning_instructions(think)

        parts: list[str] = []

        if validated_tools:
            parts.append(IM_START_TAG + "system\n")
            if reasoning_instructions:
                parts.append(reasoning_instructions + "\n\n")
            parts.append("# Tools\n\nYou have access to the following functions:\n\n<tools>")
            for tool in validated_tools:
                parts.append("\n")
                parts.append(_marshal_with_spaces(_normalize_ollama_tool(tool)))
            parts.append(QWEN35_TOOL_POSTAMBLE)
            if validated_messages and validated_messages[0]["role"] == "system":
                system_content = _render_message_content(validated_messages[0]).strip()
                if system_content:
                    parts.append("\n\n")
                    parts.append(system_content)
            parts.append(IM_END_TAG + "\n")
        elif validated_messages and validated_messages[0]["role"] == "system":
            system_content = _render_message_content(validated_messages[0]).strip()
            if self.variant != "qwen3.8" or system_content != "" or reasoning_instructions != "":
                parts.append(IM_START_TAG + "system\n")
                if reasoning_instructions:
                    parts.append(reasoning_instructions)
                    if system_content:
                        parts.append("\n\n")
                parts.append(system_content + IM_END_TAG + "\n")
        elif reasoning_instructions:
            parts.append(IM_START_TAG + "system\n" + reasoning_instructions + IM_END_TAG + "\n")

        multi_step_tool = True
        last_query_index = len(validated_messages) - 1
        for i in range(len(validated_messages) - 1, -1, -1):
            message = validated_messages[i]
            if multi_step_tool and message["role"] == "user":
                content = _render_message_content(message).strip()
                if not (
                    content.startswith("<tool_response>") and content.endswith("</tool_response>")
                ):
                    multi_step_tool = False
                    last_query_index = i

        total = len(validated_messages)
        for i, message in enumerate(validated_messages):
            role = message["role"]
            content = _render_message_content(message).strip()
            last_message = i == total - 1
            prefill = last_message and role == "assistant"

            if role == "user" or (role == "system" and i != 0):
                parts.append(f"{IM_START_TAG}{role}\n{content}{IM_END_TAG}\n")
            elif role == "assistant":
                render_think_block = self.always_render_assistant_think_block or (
                    is_thinking and i > last_query_index
                )
                raw_thinking = message.get("thinking") or ""
                content_reasoning, content = split_qwen35_reasoning_content(
                    content,
                    raw_thinking,
                    is_thinking=render_think_block,
                    extract_tagged_reasoning=(self.variant != "qwen3.8"),
                )

                if render_think_block:
                    parts.append(
                        f"{IM_START_TAG}{role}\n<think>\n{content_reasoning}\n</think>\n\n{content}"
                    )
                else:
                    parts.append(f"{IM_START_TAG}{role}\n{content}")

                raw_tool_calls = message.get("tool_calls")
                if raw_tool_calls is not None:
                    if isinstance(raw_tool_calls, (str, bytes)) or not isinstance(
                        raw_tool_calls, Sequence
                    ):
                        raise RequestRenderError(
                            f"messages[{i}].tool_calls must be a sequence"
                        )
                    for j, tool_call in enumerate(raw_tool_calls):
                        if not isinstance(tool_call, Mapping):
                            raise RequestRenderError(
                                f"messages[{i}].tool_calls[{j}] must be a mapping"
                            )
                        fn = tool_call.get("function")
                        if not isinstance(fn, Mapping):
                            raise RequestRenderError(
                                f"messages[{i}].tool_calls[{j}].function must be a mapping"
                            )
                        fn_name = fn.get("name")
                        if not isinstance(fn_name, str) or not fn_name:
                            raise RequestRenderError(
                                f"messages[{i}].tool_calls[{j}].function.name must be a non-empty string"
                            )
                        fn_args = fn.get("arguments")
                        if fn_args is None:
                            fn_args = {}
                        if not isinstance(fn_args, Mapping):
                            raise RequestRenderError(
                                f"messages[{i}].tool_calls[{j}].function.arguments must be a mapping"
                            )

                        if j == 0:
                            if content.strip():
                                parts.append("\n\n")
                        else:
                            parts.append("\n")

                        parts.append(f"<tool_call>\n<function={fn_name}>\n")
                        for arg_name, arg_value in fn_args.items():
                            if not isinstance(arg_name, str):
                                raise RequestRenderError(
                                    f"Tool argument name must be a string, got {type(arg_name).__name__}"
                                )
                            parts.append(f"<parameter={arg_name}>\n")
                            parts.append(format_tool_call_argument(arg_value))
                            parts.append("\n</parameter>\n")
                        parts.append("</function>\n</tool_call>")

                if not prefill:
                    parts.append(IM_END_TAG + "\n")
            elif role == "tool":
                if i == 0 or validated_messages[i - 1]["role"] != "tool":
                    parts.append(IM_START_TAG + "user")
                parts.append(f"\n<tool_response>\n{content}\n</tool_response>")
                if i == total - 1 or validated_messages[i + 1]["role"] != "tool":
                    parts.append(IM_END_TAG + "\n")
            elif self.variant == "qwen3.8" and role != "system":
                parts.append(f"{IM_START_TAG}{role}\n{content}{IM_END_TAG}\n")

            if last_message and not prefill:
                parts.append(IM_START_TAG + "assistant\n")
                if is_thinking:
                    parts.append("<think>\n")
                elif self.emit_empty_think_on_no_think:
                    parts.append("<think>\n\n</think>\n\n")

        return "".join(parts)


def new_qwen38_renderer() -> Qwen35Renderer:
    """Create the Ollama 0.40.21 `qwen3.8` renderer (`newQwen38Renderer()`)."""
    return Qwen35Renderer(
        variant="qwen3.8",
        is_thinking=True,
        always_render_assistant_think_block=True,
        emit_empty_think_on_no_think=True,
    )


def new_qwen35_renderer() -> Qwen35Renderer:
    """Create the Ollama 0.40.21 `qwen3.5` renderer (used by `Qwen3.6-35B-A3B`)."""
    return Qwen35Renderer(
        variant="qwen3.5",
        is_thinking=True,
        always_render_assistant_think_block=False,
        emit_empty_think_on_no_think=False,
    )


def get_renderer(name: RendererName | str) -> Qwen35Renderer:
    """Return the Ollama 0.40.21 renderer instance for `name` (`'qwen3.8'` or `'qwen3.5'`)."""
    if name == "qwen3.8":
        return new_qwen38_renderer()
    if name == "qwen3.5":
        return new_qwen35_renderer()
    raise RequestRenderError(f"Unsupported Ollama 0.40.21 renderer {name!r}")


def render_prepared_request(
    prepared: PreparedRequest,
    renderer_name: RendererName | str,
) -> str:
    """Render an already-prepared I-1 `PreparedRequest` into the exact prompt text.

    Always reads directly from `prepared.payload` so local token counting sees the exact
    messages, schemas, thinking, tool calls, tool responses, and `think` flag sent on the wire.
    """
    if not isinstance(prepared, PreparedRequest):
        raise RequestRenderError(
            f"Expected PreparedRequest, got {type(prepared).__name__}"
        )
    payload = prepared.payload
    if not isinstance(payload, Mapping):
        raise RequestRenderError("PreparedRequest.payload must be a mapping")
    if "messages" not in payload:
        raise RequestRenderError("PreparedRequest.payload is missing 'messages'")

    renderer = get_renderer(renderer_name)
    messages = payload["messages"]
    tools = payload.get("tools", ())
    think = payload.get("think")
    return renderer.render(messages=messages, tools=tools, think=think)
