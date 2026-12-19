"""Exercise the Baseline catalog and native envelope without model calls."""

from langchain_core.messages import AIMessage

from stackhand.baseline.catalog import WORK_HANDLES, terminal_tools, working_tools
from stackhand.baseline.planning import parse_plan
from stackhand.handles.catalog import CATALOG
from stackhand.inference.types import LOCAL_TOOL_CALL_IDS_KEY, RAW_TOOL_CALLS_KEY


def _native(name, arguments, call_id=None):
    row = {"function": {"name": name, "arguments": arguments}}
    if call_id is not None:
        row["id"] = call_id
    return row


def test_catalog_adds_routing_without_changing_canonical_handle_schemas():
    expected = {handle.name for handle in CATALOG if handle.role == "local"}
    assert set(WORK_HANDLES) == expected
    tools = working_tools()
    assert {tool["function"]["name"] for tool in tools} == expected
    for tool in tools:
        name = tool["function"]["name"]
        parameters = tool["function"]["parameters"]
        assert "server_id" in parameters["required"]
        assert parameters["properties"]["server_id"]["type"] == "string"
        assert "server_id" not in WORK_HANDLES[name].tool_schema()["function"]["parameters"]["properties"]
    assert [tool["function"]["name"] for tool in terminal_tools()] == ["answer-user", "ask-user", "reject"]


def test_native_plan_keeps_order_local_ids_and_row_errors():
    raw = [
        _native("host.now_resources", {"server_id": "first"}, "engine-1"),
        _native("host.now_resources", "invalid"),
        _native("unknown", {}, "engine-3"),
        _native("host.now_resources", {"server_id": "other"}, "engine-4"),
    ]
    message = AIMessage(
        content="",
        additional_kwargs={RAW_TOOL_CALLS_KEY: raw, LOCAL_TOOL_CALL_IDS_KEY: {"client-2": 1}},
    )
    plan = parse_plan(message, model_call_id="turn")
    assert plan.kind == "work"
    assert [call.call_id for call in plan.calls] == ["engine-1", "client-2", "engine-3", "engine-4"]
    assert [call.error for call in plan.calls] == [None, "malformed_tool_call", "unknown_tool", None]
    assert [call.raw for call in plan.calls] == raw


def test_duplicate_ids_cannot_trigger_ambiguous_work():
    raw = [
        _native("host.now_resources", {"server_id": "a"}, "dup"),
        _native("host.now_resources", {"server_id": "b"}, "dup"),
        _native("host.now_resources", {"server_id": "c"}, "safe"),
    ]
    plan = parse_plan(AIMessage(content="", additional_kwargs={RAW_TOOL_CALLS_KEY: raw}), model_call_id="turn")
    assert plan.kind == "work"
    assert len({call.call_id for call in plan.calls}) == 3
    assert [call.error for call in plan.calls] == ["duplicate_tool_call_id", "duplicate_tool_call_id", None]


def test_terminal_args_are_strict_and_cannot_be_mixed_with_work():
    terminal = AIMessage(content="", tool_calls=[{"name": "ask-user", "args": {"question": "Какой сервер?"}, "id": "a"}])
    invalid_terminal = AIMessage(content="", tool_calls=[{"name": "ask-user", "args": {"question": " "}, "id": "a"}])
    working = _native("host.now_resources", {"server_id": "target"}, "b")
    mixed_raw = [_native("ask-user", {"question": "Какой сервер?"}, "a"), working]
    mixed = AIMessage(content="", additional_kwargs={RAW_TOOL_CALLS_KEY: mixed_raw})
    work_only = AIMessage(content="", additional_kwargs={RAW_TOOL_CALLS_KEY: [working]})

    assert parse_plan(terminal, model_call_id="turn", terminal_only=True).kind == "terminal"
    assert parse_plan(invalid_terminal, model_call_id="turn").error == "invalid_terminal_arguments"
    assert parse_plan(mixed, model_call_id="turn").error == "invalid_terminal_envelope"
    assert parse_plan(work_only, model_call_id="turn", terminal_only=True).error == "expected_terminal_action"