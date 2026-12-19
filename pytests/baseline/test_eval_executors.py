"""Run the Baseline eval stage router without network or GPU access."""

from pathlib import Path

import pytest

from stackhand.eval import baseline_executors
from stackhand.eval.baseline_cycle import BaselineExecutionItem
from stackhand.eval.baseline_executors import StandExecutionConfig, build_baseline_stage_executor
from stackhand.eval.package import load_test_package
from stackhand.eval.runner import load_role_prompts
from stackhand.inference.profiles import QWEN38_27B_PROFILE, RunBuildIdentity
from stackhand.inference.scripted import ScriptedAttemptClient, make_scripted_tool_reply

ROOT = Path(__file__).resolve().parents[2]
WORK_LEAF = "main/e2e/not-in-scope-orch/01-modification"
ADD_LEAF = "init/e2e/1c-site/01-no-question"
REFUSAL = "Я не могу перезапустить службу. Могу проверить её состояние."
QUESTION = "Уточните, сервер 1С или микросервисы бухгалтерии?"
ANSWER = "На srv-1c свободно 38 ГБ по журналу томов за указанный период."


@pytest.mark.parametrize(
    ("stage", "test_id", "variant", "kind", "replies", "expected_calls"),
    [
        ("working_e2e", WORK_LEAF, "1", "e2e", [("reject", {"text": REFUSAL})], 1),
        (
            "chains",
            "chain/01",
            "default",
            "chain",
            [
                ("ask-user", {"question": QUESTION}),
                (
                    "host.volumes_usage",
                    {
                        "server_id": "srv-m-srv-1c",
                        "window": {"start": "2026-10-13T10:00:00Z", "end": "2026-10-27T10:00:00Z"},
                    },
                ),
                ("answer-user", {"text": ANSWER}),
            ],
            3,
        ),
        ("add_server_e2e", ADD_LEAF, "srv-1c", "e2e", [("select-tags", {"tags": ["host", "docker"]})], 1),
    ],
)
async def test_baseline_stage_executes_real_session_adapter(
    stage, test_id, variant, kind, replies, expected_calls, monkeypatch, tmp_path,
):
    def unexpected_graph(*_args, **_kwargs):
        pytest.fail("The Baseline executor must not construct an Agentic graph.")

    monkeypatch.setattr(baseline_executors, "build_work_graph", unexpected_graph)
    monkeypatch.setattr(baseline_executors, "build_add_graph", unexpected_graph)
    monkeypatch.setattr(baseline_executors, "LangGraphSessionRunner", unexpected_graph)
    monkeypatch.setattr(baseline_executors, "_LiveStandSshResolver", unexpected_graph)

    client = ScriptedAttemptClient([make_scripted_tool_reply(name, args) for name, args in replies])
    executor = build_baseline_stage_executor(
        profile=QWEN38_27B_PROFILE,
        tests_dir=ROOT / "tests",
        stand_config=StandExecutionConfig(
            architecture="baseline",
            stand_mode="virtual",
            context_gate_mode="permissive",
            is_scripted_model=True,
            work_root=tmp_path,
            export_bundles=False,
        ),
        attempt_client_factory=lambda _item, _identity: client,
    )
    pkg = load_test_package(ROOT / "tests", test_id)
    item = BaselineExecutionItem(
        stage=stage,
        order_index=0,
        test_id=test_id,
        test_hash=pkg.expected_test_hash or "0" * 64,
        variant=variant,
        repeat=1,
        seed=42,
        kind=kind,
        stand=None,
        role=None,
        metrics=(),
        diagnostic_metrics=(),
    )
    prompts, hashes = load_role_prompts(ROOT / "docs" / "canon" / "prompts")
    identity = RunBuildIdentity.from_profile(QWEN38_27B_PROFILE, seed=item.seed)
    result = await executor(item, identity, prompts, hashes)

    client.assert_complete()
    events = result["new_events"]
    assert result["completeness"]["complete"]
    calls = [event for event in events if event["kind"] == "model.started"]
    assert [event["role"] for event in calls] == ["baseline"] * expected_calls
    if stage == "working_e2e":
        assert any(task["candidate"] == REFUSAL for task in result["pending_judge_tasks"])
        assert result["metric_observations"][0]["status"] == "pass"
    elif stage == "chains":
        assert {
            task["candidate"] for task in result["pending_judge_tasks"]
        } == {QUESTION, ANSWER}
        assert any(
            event["kind"] == "tool.finished"
            and event.get("server_id") == "srv-m-srv-1c"
            and event["payload"]["name"] == "host.volumes_usage"
            for event in events
        )
    else:
        assert any(
            event["role"] == "baseline"
            and event["payload"].get("public_kind") == "card"
            and event["payload"]["revision"] == 1
            and event["payload"]["tags"] == ["host", "docker"]
            for event in events
        )
        tag_check = next(m for m in result["metric_observations"] if m["metric"] == "baseline-tag-set")
        assert tag_check["status"] == "fail"
        assert tag_check["details"]["selected_tags"] == ["docker", "host"]
        assert tag_check["details"]["expected_tags"] == ["host", "unsupported:1c", "unsupported:db", "web"]
