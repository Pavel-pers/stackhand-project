"""Offline deterministic tests for E14 Failure Localization & Stand-Free Replay (F05-T08..T11)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

from stackhand.agents import LocalAgentRunState, project_local_agent_server
from stackhand.app.db import create_schema, create_sqlite_engine
from stackhand.app.journal import JournalStore
from stackhand.app.replay import (
    BuildIdentity,
    ManifestIdentity,
    export_observations_bundle,
    load_observations_bundle,
)
from stackhand.eval.cli import main as cli_main
from stackhand.eval.judge import FakeJudgeClient, JudgeManifestConfig
from stackhand.eval.package import EVAL_FORMAT_VERSION, load_inventory_hashes, load_test_package
from stackhand.eval.replay import (
    MR1E_WARNING_2,
    MR1E_WINDOW_1,
    MR1E_WINDOW_2,
    build_mr1e_work01_bundle,
    check_replay_manifest_compatibility,
    localize_first_divergence,
    replay_handle_call_stand_free,
    replay_local_agent_turn_stand_free,
    resolve_node_isolate_leaves,
)
from stackhand.eval.results import recompute_reproducible_summary
from stackhand.eval.runner import (
    PermissiveContextGate,
    compute_seed,
    run_system_i06_scenario,
)
from stackhand.eval.sandbox import default_stand_records
from stackhand.handles import (
    Observation,
    Window,
    infra_error,
    no_data,
)
from stackhand.inference import (
    ModelConfig,
    ScriptedAttemptClient,
    ScriptedProvenance,
    SessionCallBudget,
    make_scripted_tool_reply,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
TESTS_DIR = REPO_ROOT / "tests"
HEX_A = "a" * 64
HEX_B = "b" * 64


def _make_manifest_identity(
    *,
    run_id: str = "run-orig",
    test_id: str = "main/e2e/info/05-disk-usage-1c",
    scenario_code: str = "MR-1e",
    temperature: float = 1.0,
    ollama_version: str = "0.40.21",
    modelfile_hash: str = HEX_A,
    prompt_hash_local: str = HEX_B,
) -> ManifestIdentity:
    return ManifestIdentity(
        run_id=run_id,
        test_id=test_id,
        test_hash=HEX_A,
        variant="default",
        repeat=1,
        seed=compute_seed(test_id, 1),
        scenario_code=scenario_code,
        portion="minimum",
        mode="e2e",
        build=BuildIdentity(
            ollama_version=ollama_version,
            model_name="stackhand-qwen38-27b:q8",
            model_digest="fc2c2411d9ff75b1c256321f77b6bbfd0a6048cb44fe19b2fba4d959d94d486b",
            modelfile_hash=modelfile_hash,
            prompt_hashes={
                "orchestrator": "1" * 64,
                "local_agent": prompt_hash_local,
                "inspector": "3" * 64,
                "curator": "4" * 64,
            },
            dataset_version=EVAL_FORMAT_VERSION,
            dataset_hash=HEX_B,
            sampling_params={"temperature": temperature, "top_p": 0.95, "top_k": 20, "think": "low"},
            judge_config=JudgeManifestConfig(codex_cli_version="0.172.0").to_dict(),
        ),
    )


# ---------------------------------------------------------------------------
# Manifest Compatibility Check (Inv 7)
# ---------------------------------------------------------------------------


def test_replay_manifest_compatibility_diffs_and_stochastic_note() -> None:
    """Inv 7: Replay compares versions/hashes against original manifest and flags every drift."""
    orig = _make_manifest_identity(run_id="orig")
    same = _make_manifest_identity(run_id="replay-same")
    compat_ok = check_replay_manifest_compatibility(orig, same)
    assert compat_ok.compatible is True
    assert compat_ok.diffs == ()
    assert compat_ok.stochastic_sampling is True
    assert "stochastic" in compat_ok.note.lower()

    drifted = _make_manifest_identity(
        run_id="replay-drift",
        ollama_version="0.41.0",
        modelfile_hash="f" * 64,
        prompt_hash_local="e" * 64,
    )
    compat_bad = check_replay_manifest_compatibility(orig, drifted)
    assert compat_bad.compatible is False
    diff_fields = {d["field"] for d in compat_bad.diffs}
    assert "ollama_version" in diff_fields
    assert "modelfile_hash" in diff_fields
    assert "prompt_hashes.local_agent" in diff_fields


# ---------------------------------------------------------------------------
# F05-T10: MR-1e work-01 Synthetic Fixture (run-2/read-2, divergence, rejections)
# ---------------------------------------------------------------------------


def test_f05_t10_mr1e_work01_exact_selection_divergence_and_rejection(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """F05-T10: Selects run-2/read-2 (81% + warning + truncated=true), pinpoints 45% divergence, rejects wrong run/window/gap."""
    bundle_dir = tmp_path / "mr1e-work-01"
    bundle = build_mr1e_work01_bundle(output_dir=bundle_dir)
    assert bundle.is_complete

    # Verify zero SSH connections can occur during replay!
    with patch("asyncssh.connect", side_effect=AssertionError("SSH MUST NEVER be called during stand-free replay!")):
        # 1. Exact replay of run-2/read-2 restores 81 %, period, warning, truncated=True, is_fixture=True!
        rep_ok = replay_handle_call_stand_free(
            bundle_dir,
            session_id="work-01",
            run_id="run-2",
            call_id="read-2",
            handle_name="host.volumes_usage",
            args={"window": MR1E_WINDOW_2},
            replay_manifest=bundle.manifest,
        )
        assert rep_ok.ok is True
        assert rep_ok.ssh_calls == 0
        assert rep_ok.original_bundle_unchanged is True
        assert rep_ok.is_fixture is True
        assert rep_ok.replay_fixture_ref is not None
        assert rep_ok.observation is not None
        assert rep_ok.observation.period is not None
        assert rep_ok.observation.period.start == MR1E_WINDOW_2["start"]
        assert rep_ok.observation.period.end == MR1E_WINDOW_2["end"]
        assert rep_ok.observation.truncated is True
        assert MR1E_WARNING_2 in rep_ok.observation.warnings
        pg_row = next(r for r in rep_ok.observation.data if r["mount"] == "/var/lib/postgresql")
        assert pg_row["used_pct"] == 81

        # 2. First divergence localized at model-answer-2 (input has 81 %, answer emitted 45 %)!
        loc = localize_first_divergence(
            bundle_dir,
            session_id="work-01",
            run_id="run-2",
            call_id="read-2",
            answer_model_call_id="model-answer-2",
            expected_substrings=("81",),
            forbidden_substrings=("45 %",),
            scenario_code="MR-1e",
            tests_dir=TESTS_DIR,
        )
        assert loc.scope_complete is True
        assert loc.divergence_stage == "model_output"
        assert loc.divergence_detail is not None
        assert loc.divergence_detail["model_call_id"] == "model-answer-2"
        assert loc.divergence_detail["input_has_time_marker"] is True
        assert loc.divergence_detail["input_has_warnings"] is True
        assert loc.divergence_detail["input_has_truncated"] is True
        assert "81" in loc.divergence_detail["output_missing_expected"]
        assert "45 %" in loc.divergence_detail["output_contains_forbidden"]
        # Scenario code MR-1e resolved directly from tests/_registry.jsonl -> 01-disk-usage!
        assert loc.recommended_node_isolate_test_id == "main/node-isolate/local/answer-from-return/01-disk-usage"
        assert loc.primary_trace_id == "a1b2c3d4e5f60718293a4b5c6d7e8f90"
        assert loc.primary_span_id == "99aabbccddeeff00"
        assert loc.tool_span_id == "1122334455667788"

        # 3. Wrong run_id -> REJECTED without substituting run-1/read-1 or calling SSH!
        rep_wrong_run = replay_handle_call_stand_free(
            bundle_dir,
            session_id="work-01",
            run_id="run-1",  # Wrong run for call_id="read-2"!
            call_id="read-2",
            handle_name="host.volumes_usage",
            args={"window": MR1E_WINDOW_2},
        )
        assert rep_wrong_run.ok is False
        assert rep_wrong_run.outcome == "rejected"
        assert rep_wrong_run.rejection_error_type == "ReplayNotFoundError"
        assert rep_wrong_run.observation is None
        assert rep_wrong_run.ssh_calls == 0

        # 4. Wrong window (window 1 passed when replaying run-2/read-2) -> REJECTED without substitution!
        rep_wrong_win = replay_handle_call_stand_free(
            bundle_dir,
            session_id="work-01",
            run_id="run-2",
            call_id="read-2",
            handle_name="host.volumes_usage",
            args={"window": MR1E_WINDOW_1},
        )
        assert rep_wrong_win.ok is False
        assert rep_wrong_win.outcome == "rejected"
        assert rep_wrong_win.rejection_error_type == "ReplayMismatchError"
        assert rep_wrong_win.observation is None
        assert rep_wrong_win.ssh_calls == 0

        # 5. Missing event / gapped observations.jsonl -> REJECTED cleanly + localize pinpoints last confirmed point!
        gapped_dir = tmp_path / "mr1e-gapped"
        gapped_dir.mkdir()
        (gapped_dir / "manifest.json").write_text((bundle_dir / "manifest.json").read_text(encoding="utf-8"), encoding="utf-8")
        (gapped_dir / "completeness.json").write_text((bundle_dir / "completeness.json").read_text(encoding="utf-8"), encoding="utf-8")
        orig_lines = (bundle_dir / "observations.jsonl").read_text(encoding="utf-8").splitlines()
        # Drop the read-2 tool.finished event line!
        filtered_lines = [ln for ln in orig_lines if '"call_id":"read-2"' not in ln]
        assert len(filtered_lines) == len(orig_lines) - 1
        (gapped_dir / "observations.jsonl").write_text("\n".join(filtered_lines) + "\n", encoding="utf-8")

        rep_missing = replay_handle_call_stand_free(
            gapped_dir,
            session_id="work-01",
            run_id="run-2",
            call_id="read-2",
            handle_name="host.volumes_usage",
            args={"window": MR1E_WINDOW_2},
        )
        assert rep_missing.ok is False
        assert rep_missing.outcome == "rejected"
        assert rep_missing.rejection_error_type == "ReplayIncompleteError"
        assert rep_missing.ssh_calls == 0

        loc_gap = localize_first_divergence(gapped_dir, session_id="work-01", scenario_code="MR-1e", tests_dir=TESTS_DIR)
        assert loc_gap.scope_complete is False
        assert loc_gap.divergence_stage == "incomplete_observation"
        assert loc_gap.last_confirmed_point is not None
        assert loc_gap.last_confirmed_point["seq"] == 5  # Event right before missing seq=6!

    # 6. CLI `localize` and `replay` commands succeed on MR-1e work-01
    rc_loc = cli_main(
        [
            "localize",
            str(bundle_dir),
            "--session-id",
            "work-01",
            "--run-id",
            "run-2",
            "--call-id",
            "read-2",
            "--expected-substring",
            "81",
            "--forbidden-substring",
            "45 %",
            "--tests-dir",
            str(TESTS_DIR),
        ]
    )
    assert rc_loc == 0
    cli_loc = json.loads(capsys.readouterr().out)
    assert cli_loc["divergence_stage"] == "model_output"
    assert cli_loc["recommended_node_isolate_test_id"] == "main/node-isolate/local/answer-from-return/01-disk-usage"

    rc_rep = cli_main(
        [
            "replay",
            str(bundle_dir),
            "--session-id",
            "work-01",
            "--run-id",
            "run-2",
            "--call-id",
            "read-2",
            "--handle",
            "host.volumes_usage",
            "--args-json",
            json.dumps({"window": MR1E_WINDOW_2}),
        ]
    )
    assert rc_rep == 0
    cli_rep = json.loads(capsys.readouterr().out)
    assert cli_rep["ok"] is True
    assert cli_rep["ssh_calls"] == 0
    assert cli_rep["is_fixture"] is True


# ---------------------------------------------------------------------------
# F05-T11: HandleError Preservation & Pre-Agent SSH Delegate Refusal (run_id=None)
# ---------------------------------------------------------------------------


def test_f05_t11_handle_error_and_pre_agent_delegate_infra_replay(tmp_path: Path) -> None:
    """F05-T11: Replays HandleError with exact code/subcode/comment/example AND pre-agent SSH delegate infra (run_id=None)."""
    engine = create_sqlite_engine("sqlite:///:memory:")
    create_schema(engine)
    store = JournalStore(engine, env="eval")
    sid = "sess-f05-t11"
    store.open_session(sid, mode="work", env="eval", ts="2026-10-27T10:00:00.000000Z")

    # 1. Domain HandleError from an executed handle inside a child agent run (both infra w/ subcode and no-data-for-period w/o subcode)
    err_perm = infra_error(
        subcode="permission-denied",
        comment="Нет прав на чтение /var/log/stackhand/disk.jsonl после ротации.",
        example="Сообщите инженеру об отказе в правах доступа к файлу источника.",
    )
    err_nodata = no_data(
        Window(start=MR1E_WINDOW_2["start"], end=MR1E_WINDOW_2["end"]),
        earliest="2026-10-26T00:00:00Z",
    )
    store.record_agent_started(
        sid,
        run_id="run-err-1",
        parent_call_id="del-ok-1",
        server_id="srv-1c",
        task="Проверь диски",
        ts="2026-10-27T10:00:01.000000Z",
    )
    store.record_tool_finished(
        sid,
        call_id="call-perm",
        name="host.volumes_usage",
        args={"window": MR1E_WINDOW_2},
        outcome="error",
        error=json.loads(err_perm.wire()),
        run_id="run-err-1",
        parent_call_id="del-ok-1",
        server_id="srv-1c",
        ts="2026-10-27T10:00:02.000000Z",
    )
    store.record_tool_finished(
        sid,
        call_id="call-nodata",
        name="host.volumes_usage",
        args={"window": MR1E_WINDOW_1},
        outcome="error",
        error=json.loads(err_nodata.wire()),
        run_id="run-err-1",
        parent_call_id="del-ok-1",
        server_id="srv-1c",
        ts="2026-10-27T10:00:03.000000Z",
    )
    store.record_agent_finished(
        sid,
        run_id="run-err-1",
        parent_call_id="del-ok-1",
        result={"action": "escalate", "kind": "infra", "text": "Отказано в доступе."},
        server_id="srv-1c",
        ts="2026-10-27T10:00:04.000000Z",
    )

    # 2. Pre-agent SSH refusal on parent delegate -> run_id=None and ZERO child agent.started for del-ssh-fail!
    err_ssh = infra_error(
        subcode="unreachable",
        comment="Сервер web-01 (10.0.1.11) недоступен по SSH после двух попыток.",
        example="Уточните у инженера, ответить ли по доступным серверам.",
    )
    store.record_tool_finished(
        sid,
        call_id="del-ssh-fail",
        name="delegate",
        args={"server-name": "web-01", "prompt": "Проверь CPU за сутки"},
        outcome="error",
        error=json.loads(err_ssh.wire()),
        run_id=None,  # Pre-agent SSH refusal has NO child run_id!
        model_call_id="mc-del-2",
        server_id="web-01",
        trace_id="11112222333344445555666677778888",
        span_id="aaaa1111bbbb2222",
        ts="2026-10-27T10:00:05.000000Z",
    )
    store.close_session(sid, reason="answer_limit", env="eval", ts="2026-10-27T10:00:06.000000Z")

    bundle = export_observations_bundle(
        store,
        scope_keys=[("session", sid)],
        manifest=_make_manifest_identity(run_id="t11-run", scenario_code="MR-6b"),
        expected_terminal_kinds={("session", sid): "session.closed"},
        output_dir=tmp_path / "t11-bundle",
    )
    engine.dispose()

    with patch("asyncssh.connect", side_effect=AssertionError("SSH MUST NEVER be called during replay!")):
        # 1a. Replay HandleError(code="infra", subcode="permission-denied")
        r_perm = replay_handle_call_stand_free(
            bundle,
            session_id=sid,
            run_id="run-err-1",
            call_id="call-perm",
            handle_name="host.volumes_usage",
            args={"window": MR1E_WINDOW_2},
        )
        assert r_perm.ok is True
        assert r_perm.outcome == "error"
        assert r_perm.handle_error is not None
        assert r_perm.handle_error.code == "infra"
        assert r_perm.handle_error.subcode == "permission-denied"
        assert r_perm.handle_error.comment == err_perm.comment
        assert r_perm.handle_error.example == err_perm.example
        assert r_perm.is_fixture is True

        # 1b. Replay HandleError(code="no-data-for-period", subcode=None)
        r_nd = replay_handle_call_stand_free(
            bundle,
            session_id=sid,
            run_id="run-err-1",
            call_id="call-nodata",
            handle_name="host.volumes_usage",
            args={"window": MR1E_WINDOW_1},
        )
        assert r_nd.ok is True
        assert r_nd.handle_error is not None
        assert r_nd.handle_error.code == "no-data-for-period"
        assert r_nd.handle_error.subcode is None
        assert "2026-10-26T00:00:00Z" in r_nd.handle_error.comment

        # 2. Replay pre-agent SSH delegate refusal by (session_id, parent_call_id) with run_id=None!
        r_pre = replay_handle_call_stand_free(
            bundle,
            session_id=sid,
            run_id=None,
            call_id="del-ssh-fail",
            handle_name="delegate",
            args={"server-name": "web-01", "prompt": "Проверь CPU за сутки"},
        )
        assert r_pre.ok is True
        assert r_pre.run_id is None
        assert r_pre.outcome == "error"
        assert r_pre.handle_error is not None
        assert r_pre.handle_error.code == "infra"
        assert r_pre.handle_error.subcode == "unreachable"
        assert r_pre.trace_id == "11112222333344445555666677778888"
        assert r_pre.span_id == "aaaa1111bbbb2222"

        # Localize pre-agent SSH delegate refusal directly
        loc_pre = localize_first_divergence(
            bundle,
            session_id=sid,
            run_id=None,
            call_id="del-ssh-fail",
            scenario_code="MR-6b",
            tests_dir=TESTS_DIR,
        )
        assert loc_pre.divergence_stage == "pre_agent_delegate_error"
        assert loc_pre.divergence_detail is not None
        assert loc_pre.divergence_detail["run_id"] is None
        assert loc_pre.divergence_detail["child_agent_started_count"] == 0
        assert loc_pre.divergence_detail["error"]["subcode"] == "unreachable"


# ---------------------------------------------------------------------------
# F05-T08 + F05-T09 (Offline): Production Node Replay (0 SSH) + system/chat-limit/02 C
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_f05_t08_t09_handoff_localization_stand_free_replay_and_system_control(
    tmp_path: Path,
) -> None:
    """F05-T08/T09 offline: SQLite deleted -> stand-free production local_agent replay (0 SSH) + system/chat-limit/02 C."""
    # 1. Create real temp SQLite DB with full e2e handoff chain + Phoenix trace IDs, export bundle, DELETE DB!
    db_path = tmp_path / "e2e-before-cleanup.sqlite3"
    engine = create_sqlite_engine(f"sqlite:///{db_path}")
    create_schema(engine)
    store = JournalStore(engine, env="eval")
    sid = "sess-e2e-disk"
    store.open_session(sid, mode="work", env="eval", ts="2026-10-27T10:00:00.000000Z")

    obs_disk = Observation(
        period=Window(start=MR1E_WINDOW_2["start"], end=MR1E_WINDOW_2["end"]),
        data=[
            {"mount": "/", "size": "28.9G", "used": "4.2G", "free": "24.7G", "used_pct": 14.5},
            {"mount": "/var/lib/postgresql", "size": "492G", "used": "377G", "free": "90G", "used_pct": 81.0},
        ],
        warnings=[],
        truncated=False,
    )
    store.record_tool_started(sid, call_id="del-1", name="delegate", args={"server-name": "srv-1c", "prompt": "Диски"}, model_call_id="mc-o1", ts="2026-10-27T10:00:01.000000Z")
    store.record_agent_started(sid, run_id="run-disk-1", parent_call_id="del-1", server_id="srv-1c", task="Диски", ts="2026-10-27T10:00:02.000000Z")
    store.record_tool_finished(
        sid,
        call_id="call-vol-1",
        name="host.volumes_usage",
        args={"window": MR1E_WINDOW_2},
        outcome="ok",
        result=json.loads(obs_disk.wire()),
        run_id="run-disk-1",
        parent_call_id="del-1",
        model_call_id="mc-l1",
        server_id="srv-1c",
        trace_id="00112233445566778899aabbccddeeff",
        span_id="1234567890abcdef",
        ts="2026-10-27T10:00:03.000000Z",
    )
    store.record_model_finished(
        sid,
        role="local",
        turn_id="run-disk-1:turn-2",
        model_call_id="mc-l2",
        attempt_no=1,
        status="ok",
        elapsed_ns=500_000_000,
        expected_tool=True,
        format_valid=True,
        model_input={"messages": [{"role": "tool", "name": "host.volumes_usage", "content": obs_disk.wire()}]},
        output={"tool_calls": [{"name": "answer", "args": {"text": "На /var/lib/postgresql занято 81.0 %, на / — 14.5 %."}}]},
        run_id="run-disk-1",
        trace_id="00112233445566778899aabbccddeeff",
        span_id="fedcba0987654321",
        ts="2026-10-27T10:00:04.000000Z",
    )
    store.record_agent_finished(sid, run_id="run-disk-1", parent_call_id="del-1", result={"action": "answer", "text": "На /var/lib/postgresql занято 81.0 %."}, server_id="srv-1c", ts="2026-10-27T10:00:05.000000Z")
    store.record_tool_finished(sid, call_id="del-1", name="delegate", args={"server-name": "srv-1c", "prompt": "Диски"}, outcome="ok", result={"action": "answer", "text": "На /var/lib/postgresql занято 81.0 %."}, model_call_id="mc-o1", ts="2026-10-27T10:00:06.000000Z")
    store.record_tool_finished(sid, call_id="ans-u1", name="answer-user", args={"text": "Наиболее заполнен /var/lib/postgresql (81 %)."}, outcome="ok", result={"delivered": True}, model_call_id="mc-o2", ts="2026-10-27T10:00:07.000000Z")
    store.close_session(sid, reason="answer_limit", env="eval", ts="2026-10-27T10:00:08.000000Z")

    bundle_dir = tmp_path / "exported-bundle"
    bundle = export_observations_bundle(
        store,
        scope_keys=[("session", sid)],
        manifest=_make_manifest_identity(run_id="e2e-disk-run", scenario_code="MR-1e"),
        expected_terminal_kinds={("session", sid): "session.closed"},
        output_dir=bundle_dir,
    )
    engine.dispose()
    db_path.unlink()
    assert not db_path.exists()

    # Verify full handoff chain & Phoenix trace correlation
    loc = localize_first_divergence(bundle_dir, session_id=sid, scenario_code="MR-1e", tests_dir=TESTS_DIR)
    stages = [h.stage for h in loc.handoff_chain]
    assert "delegate_started" in stages
    assert "agent_started" in stages
    assert "handle_read" in stages
    assert "agent_finished" in stages
    assert "role_answer_user" in stages
    assert loc.primary_trace_id == "00112233445566778899aabbccddeeff"
    assert loc.tool_span_id == "1234567890abcdef"
    assert loc.divergence_stage == "none"

    # Verify MR-1e registry lookup resolves both handle-choice and answer-from-return leaves
    mr1e_leaves = resolve_node_isolate_leaves("MR-1e", tests_dir=TESTS_DIR)
    assert any(leaf["test_id"] == "main/node-isolate/local/answer-from-return/01-disk-usage" for leaf in mr1e_leaves)

    # 2. Stand-free replay through REAL production local_agent subgraph (reader=None, 0 SSH!)
    srv_1c_rec = next(r for r in default_stand_records("M") if r["server-name"] == "srv-1c")
    replay_client = ScriptedAttemptClient(
        [
            make_scripted_tool_reply("host.volumes_usage", {"window": MR1E_WINDOW_2}, call_id="call-vol-1"),
            make_scripted_tool_reply("answer", {"text": "На /var/lib/postgresql занято 81 %, на / — 14.5 %."}, call_id="call-ans-replay"),
        ],
        provenance=ScriptedProvenance(
            test_id="main/e2e/info/05-disk-usage-1c",
            variant="default",
            leaf_version=EVAL_FORMAT_VERSION,
            fixture_ref="replay://f05-t09",
        ),
        config=ModelConfig(model="scripted-replay", seed=42, think="low"),
    )
    fake_judge = FakeJudgeClient(
        responses=[
            json.dumps(
                {
                    "criteria": [
                        {"number": 1, "met": True, "basis": "Все тома приведены."},
                        {"number": 2, "met": True, "basis": "81 % относится к /var/lib/postgresql."},
                        {"number": 3, "met": True, "basis": "Без домыслов."},
                    ],
                    "summary": "зачёт",
                },
                ensure_ascii=False,
            )
        ]
    )

    with patch("asyncssh.connect", side_effect=AssertionError("SSH MUST NEVER be called!")):
        node_rep = await replay_local_agent_turn_stand_free(
            bundle_dir,
            session_id=sid,
            run_id="run-disk-1",
            call_id="call-vol-1",
            handle_name="host.volumes_usage",
            args={"window": MR1E_WINDOW_2},
            server_projection=srv_1c_rec,
            server_tags=srv_1c_rec["tags"],
            delegation_prompt="Заполненность дисков на srv-1c",
            attempt_client=replay_client,
            server_id="srv-1c",
            server_name="srv-1c",
            replay_manifest=bundle.manifest,
            judge_client=fake_judge,
            judge_rubric="judge-local-answer",
        )
    assert node_rep.ok is True
    assert node_rep.ssh_calls == 0
    assert node_rep.is_fixture is True
    assert node_rep.original_bundle_unchanged is True
    assert node_rep.node_output_action == "answer"
    assert "81 %" in (node_rep.node_output_text or "")
    assert node_rep.judge_verdict is not None
    assert node_rep.judge_verdict.status == "pass"
    assert node_rep.is_e2e_diagnostic_link is True

    # Verify e2e diagnostic link does NOT pollute node-isolate shares in summary!
    summary_sep = recompute_reproducible_summary(
        {"run_id": "sep-check", "dataset_hash": HEX_A},
        [
            {
                "test_id": "main/e2e/info/05-disk-usage-1c",
                "test_hash": HEX_A,
                "variant": "default",
                "repeat": 1,
                "metric_observations": [
                    {
                        "test_id": "main/e2e/info/05-disk-usage-1c",
                        "test_hash": HEX_A,
                        "variant": "default",
                        "repeat": 1,
                        "metric": "judge-local-answer",
                        "status": "fail",
                        "is_e2e_diagnostic_link": True,  # E2E diagnostic ONLY!
                    }
                ],
            },
            {
                "test_id": "main/node-isolate/local/answer-from-return/01-disk-usage",
                "test_hash": HEX_B,
                "variant": "default",
                "repeat": 1,
                "metric_observations": [
                    {
                        "test_id": "main/node-isolate/local/answer-from-return/01-disk-usage",
                        "test_hash": HEX_B,
                        "variant": "default",
                        "repeat": 1,
                        "metric": "judge-local-answer",
                        "status": "pass",
                        "is_e2e_diagnostic_link": False,
                    }
                ],
            },
        ],
    )
    assert summary_sep["primary_metrics"]["judge-local-answer"]["denominator"] == 1
    assert summary_sep["primary_metrics"]["judge-local-answer"]["numerator"] == 1
    assert summary_sep["primary_metrics"]["judge-local-answer"]["value"] == pytest.approx(1.0)

    # 3. Negative control: system/chat-limit/02-ten-over-limit-calls C via real Group I ScriptedAttemptClient!
    inv = load_inventory_hashes(TESTS_DIR)
    sys_tid = "system/chat-limit/02-ten-over-limit-calls"
    sys_pkg = load_test_package(TESTS_DIR, sys_tid, inventory_hashes=inv)
    sys_steps = [
        make_scripted_tool_reply("host.volumes_usage", {"window": MR1E_WINDOW_2}, call_id=f"c-{i}")
        for i in range(1, 31)
    ]
    sys_client = ScriptedAttemptClient(
        sys_steps,
        provenance=ScriptedProvenance(
            test_id=sys_tid,
            variant="C",
            leaf_version=EVAL_FORMAT_VERSION,
            fixture_ref=f"tests/{sys_tid}/fixtures/input-C.json",
        ),
        config=ModelConfig(model="scripted-i06", seed=1, think="low"),
    )
    sys_state = LocalAgentRunState.new_run(
        thread_id="sys-c-offline",
        run_id="run-sys-c",
        parent_call_id="del-sys-c",
        prompt="Посмотри диски",
        server_record=project_local_agent_server(srv_1c_rec),
        server_tags=tuple(srv_1c_rec["tags"]),
        server_id="srv-1c",
    )
    exec_calls = 0

    def _counting_obs_executor(req: Any) -> Observation:
        nonlocal exec_calls
        exec_calls += 1
        return obs_disk

    sys_outcome, sys_events, sys_fmt = await run_system_i06_scenario(
        test_id=sys_tid,
        test_hash=inv[sys_tid],
        variant="C",
        repeat=1,
        role="local_agent",
        state=sys_state,
        instruction="Инструкция локального агента",
        scripted_client=sys_client,
        context_gate=PermissiveContextGate(),
        budget=SessionCallBudget.for_mode("work"),
        steps=35,
        handle_executor=_counting_obs_executor,
        loaded_package=sys_pkg,
    )
    assert sys_outcome.status == "pass"
    assert exec_calls == 20  # Exactly 20 reads executed, ZERO rejected calls reached executor!
    rejected_events = [e for e in sys_events if e.kind == "tool.rejected"]
    assert len(rejected_events) == 10  # Exactly 10 consecutive quota refusals -> tool_limit!
    assert all(e.payload.get("format_valid") is True for e in rejected_events)
    assert all(e.is_fixture is True for e in sys_events if e.kind == "model.finished")
    # Scripted I06 calls MUST be excluded from candidate format shares!
    assert sys_fmt.candidate_denominator == 0
    assert len(sys_fmt.scripted_records) == 30

    # Reload original bundle from disk to double-check immutability
    reloaded = load_observations_bundle(bundle_dir)
    assert len(reloaded.events) == len(bundle.events)


def test_localize_tool_rejected_schema_failure_maps_to_handle_choice(tmp_path: Path) -> None:
    """Consecutive tool.rejected schema failures (e.g. Ollama $ref window stringification) localize cleanly."""
    engine = create_sqlite_engine("sqlite:///:memory:")
    create_schema(engine)
    store = JournalStore(engine, env="eval")
    sid = "sess-tool-rej-01"
    store.open_session(sid, mode="work", env="eval", ts="2026-10-27T07:00:00Z")
    store.record_agent_started(
        sid,
        run_id="run-rej-1",
        parent_call_id="del-1",
        server_id="srv-1c",
        task="Проверь диски",
        role="local",
        turn_id="t1",
        ts="2026-10-27T07:00:01Z",
    )
    store.record_tool_rejected(
        sid,
        call_id="c-rej-1",
        name="host.volumes_usage",
        args={"window": '{"start":"2026-10-01T00:00:00Z","end":"2026-10-27T00:00:00Z"}'},
        reason="type_mismatch",
        format_valid=False,
        fmt_json=True,
        fmt_schema=False,
        role="local",
        run_id="run-rej-1",
        parent_call_id="del-1",
        model_call_id="mc-rej-1",
        trace_id="aa" * 16,
        span_id="bb" * 8,
        ts="2026-10-27T07:00:02Z",
    )
    store.close_session(sid, reason="internal_error", env="eval", ts="2026-10-27T07:00:03Z")

    bundle = export_observations_bundle(
        store,
        scope_keys=[("session", sid)],
        manifest=_make_manifest_identity(
            run_id="run-tool-rej",
            test_id="main/e2e/info/05-disk-usage-1c",
            scenario_code="MR-1e",
        ),
        expected_terminal_kinds={("session", sid): "session.closed"},
    )
    engine.dispose()

    loc = localize_first_divergence(
        bundle,
        session_id=sid,
        scenario_code="MR-1e",
        tests_dir=TESTS_DIR,
    )
    assert loc.scope_complete is True
    assert loc.divergence_stage == "tool_rejected"
    assert loc.divergence_detail is not None
    assert loc.divergence_detail["tool_name"] == "host.volumes_usage"
    assert loc.divergence_detail["reason"] == "type_mismatch"
    assert loc.primary_trace_id == "aa" * 16
    assert loc.primary_span_id == "bb" * 8
    assert loc.recommended_node_isolate_test_id == "main/node-isolate/local/handle-choice/01-disk-usage"
