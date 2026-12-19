import json

import pytest

from stackhand.eval.baseline_cycle import (
    ResumeCompatibilityError,
    _verify_resume_manifest_compatibility,
)
from stackhand.eval.cli import main


def test_baseline_architecture_plan_selects_e2e_and_chains(capsys):
    assert main(["baseline", "--architecture", "baseline", "--repeat-schedule", "3-2-1", "--plan-only"]) == 0

    plan = json.loads(capsys.readouterr().out)
    assert plan["architecture"] == "baseline"
    assert plan["plan"]["stage_order"] == ["add_server_e2e", "working_e2e", "chains"]
    assert set(plan["role_prompt_hashes"]) == {"baseline_planning", "baseline_analysis", "baseline_tagging"}


def test_baseline_architecture_rejects_agentic_stage(capsys):
    with pytest.raises(SystemExit) as error:
        main(["baseline", "--architecture", "baseline", "--stage", "node_isolate", "--plan-only"])

    assert error.value.code == 2
    assert "Baseline architecture supports only" in capsys.readouterr().err


def test_baseline_architecture_rejects_judge_phase(capsys):
    with pytest.raises(SystemExit) as error:
        main(["baseline", "--architecture", "baseline", "--phase", "judge"])

    assert error.value.code == 2
    assert "supports --phase infer only" in capsys.readouterr().err


def test_resume_treats_untagged_manifest_as_agentic():
    manifest = {"dataset_hash": "dataset"}
    identity = {
        "expected_model": {},
        "expected_prompt_hashes": {},
        "expected_dataset_hash": "dataset",
    }

    _verify_resume_manifest_compatibility(manifest, **identity)
    with pytest.raises(ResumeCompatibilityError, match="architecture"):
        _verify_resume_manifest_compatibility(manifest, expected_architecture="baseline", **identity)


def test_baseline_cli_runs_virtual_e2e_with_scripted_inference(tmp_path, monkeypatch):
    from langchain_core.messages import AIMessage
    from langchain_core.messages.tool import tool_call

    from stackhand.eval import baseline_executors
    from stackhand.inference.scripted import ScriptedAttemptClient
    from stackhand.inference.types import Reply

    def scripted_factory(*args, **kwargs):
        def make_client(item, build):
            return ScriptedAttemptClient([
                Reply(
                    AIMessage(content="", tool_calls=[
                        tool_call(
                            name="answer-user", args={"text": "Доступна диагностика Linux-сервера."},
                            id="baseline-answer",
                        ),
                    ]),
                    elapsed_ns=1,
                ),
            ])

        return make_client

    monkeypatch.setattr(baseline_executors, "build_default_attempt_client_factory", scripted_factory)
    assert main([
        "baseline", "--architecture", "baseline",
        "--stand-mode", "virtual", "--context-gate", "permissive",
        "--test-id", "main/e2e/what-you-can/01-local-side",
        "--runs-dir", str(tmp_path), "--run-id", "baseline-scripted",
    ]) == 0

    run_dir = tmp_path / "baseline-scripted"
    manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["architecture"] == "baseline"
    observations = [
        json.loads(line)
        for line in (run_dir / "observations.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    assert [row["architecture"] for row in observations] == ["baseline"]
    assert any(
        event["kind"] == "model.started" and event["role"] == "baseline"
        for event in observations[0]["new_events"]
    )
