"""Acceptance tests for U14: observations export, completeness, offline replay & divergence (U-P3-T10..T12)."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import pytest
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from stackhand.app.config import build_stand_config
from stackhand.app.db import create_schema, create_sqlite_engine
from stackhand.app.journal import JournalStore
from stackhand.app.replay import (
    BuildIdentity,
    ClientDataExportForbiddenError,
    ManifestIdentity,
    ReplayedHandleExecutor,
    ReplayIncompleteError,
    ReplayMismatchError,
    ReplayNotFoundError,
    compare_manifest_identities,
    diagnose_turn_divergence,
    export_observations_bundle,
    extract_replay_from_bundle,
    load_observations_bundle,
)
from stackhand.app.telemetry import TelemetryRecorder
from stackhand.handles.results import HandleError, Observation


def _make_manifest(
    *,
    run_id: str = "eval-mr1e-001",
    test_id: str = "main/e2e/info/05-disk-usage-1c",
    scenario_code: str | None = "MR-1e",
    ollama_version: str = "0.40.21",
    model_digest: str = "sha256:aaaa1111",
    modelfile_hash: str = "b" * 64,
    local_prompt_hash: str = "c" * 64,
) -> ManifestIdentity:
    return ManifestIdentity(
        run_id=run_id,
        test_id=test_id,
        test_hash="a" * 64,
        variant="default",
        repeat=1,
        tact=2,
        seed=4201,
        scenario_code=scenario_code,
        portion="minimum",
        mode="e2e",
        build=BuildIdentity(
            ollama_version=ollama_version,
            model_name="qwen3.8-27b-q8",
            model_digest=model_digest,
            modelfile_hash=modelfile_hash,
            prompt_hashes={
                "orchestrator": "1" * 64,
                "local": local_prompt_hash,
                "inspector": "3" * 64,
                "curator": "4" * 64,
            },
            dataset_version="0.5",
            dataset_hash="d" * 64,
        ),
    )


def _seed_mr1e_two_readings_db(db_path: Path) -> tuple[dict[str, str], dict[str, str]]:
    """Seed canonical MR-1e work-01 session (45% in run-1/read-1, 81%+warn+truncated in run-2/read-2)."""
    w1 = {"start": "2026-10-26T08:00:00Z", "end": "2026-10-26T09:00:00Z"}
    w2 = {"start": "2026-10-27T08:00:00Z", "end": "2026-10-27T09:00:00Z"}

    engine = create_sqlite_engine(f"sqlite:///{db_path}")
    try:
        create_schema(engine)
        store = JournalStore(engine, env="eval", series_id="eval-mr1e")
        sid = "work-01"
        store.open_session(sid, mode="work", ts="2026-10-27T10:00:00Z")

        # Run 1: host.volumes_usage returns 45%.
        store.record_agent_started(
            sid,
            run_id="run-1",
            parent_call_id="delegate-1",
            server_id="srv-1c",
            task="Проверь диски за 26 октября",
            ts="2026-10-27T10:00:05Z",
        )
        obs1 = {
            "data": [{"volume": "/", "used_pct": 45}],
            "period": w1,
            "warnings": [],
            "truncated": False,
        }
        store.record_tool_finished(
            sid,
            call_id="read-1",
            name="host.volumes_usage",
            args={"window": w1},
            outcome="ok",
            result=obs1,
            role="local",
            turn_id="local-1-1",
            run_id="run-1",
            parent_call_id="delegate-1",
            model_call_id="mc-read-1",
            server_id="srv-1c",
            ts="2026-10-27T10:00:08Z",
        )

        # Run 2: host.volumes_usage returns 81% with warning and truncated=True.
        store.record_agent_started(
            sid,
            run_id="run-2",
            parent_call_id="delegate-2",
            server_id="srv-1c",
            task="Проверь диски за 27 октября",
            ts="2026-10-27T10:01:00Z",
        )
        obs2_model = Observation.model_validate(
            {
                "data": [{"volume": "/", "used_pct": 81}],
                "period": w2,
                "warnings": ["Другие тома не вошли в сводку."],
                "truncated": True,
            }
        )
        obs2_dict = json.loads(obs2_model.wire())
        store.record_tool_finished(
            sid,
            call_id="read-2",
            name="host.volumes_usage",
            args={"window": w2},
            outcome="ok",
            result=obs2_dict,
            role="local",
            turn_id="local-2-1",
            run_id="run-2",
            parent_call_id="delegate-2",
            model_call_id="mc-read-2",
            server_id="srv-1c",
            trace_id="4bf92f3577b34da6a3ce929d0e0e4736",
            span_id="00f067aa0ba902b7",
            ts="2026-10-27T10:01:05Z",
        )

        # Follow-up model turn `model-answer-2` receives exact obs2 wire JSON, yet outputs 45 %!
        model_input_2 = {
            "messages": [
                {"role": "user", "content": "Проверь диски за 27 октября"},
                {"role": "tool", "tool_call_id": "read-2", "content": obs2_model.wire()},
            ]
        }
        store.record_model_started(
            sid,
            role="local",
            turn_id="local-2-2",
            model_call_id="model-answer-2",
            attempt_no=1,
            model_input=model_input_2,
            sent_http_json={"model": "qwen3.8-27b-q8", **model_input_2},
            run_id="run-2",
            parent_call_id="delegate-2",
            server_id="srv-1c",
            trace_id="4bf92f3577b34da6a3ce929d0e0e4736",
            span_id="1111222233334444",
            ts="2026-10-27T10:01:06Z",
        )
        store.record_model_finished(
            sid,
            role="local",
            turn_id="local-2-2",
            model_call_id="model-answer-2",
            attempt_no=1,
            status="ok",
            elapsed_ns=1_200_000_000,
            expected_tool=True,
            format_valid=True,
            model_input=model_input_2,
            output={
                "tool_calls": [
                    {
                        "id": "ans-2",
                        "name": "answer",
                        "args": {"text": "На томе / занято 45 % за указанный период."},
                    }
                ]
            },
            run_id="run-2",
            parent_call_id="delegate-2",
            server_id="srv-1c",
            trace_id="4bf92f3577b34da6a3ce929d0e0e4736",
            span_id="1111222233334444",
            ts="2026-10-27T10:01:07.200000Z",
        )

        # Pre-agent delegate SSH infra failure (run_id=None, no child agent.started).
        store.record_tool_finished(
            sid,
            call_id="delegate-infra-fail",
            name="delegate",
            args={"server-name": "web-01", "prompt": "Проверь CPU за сутки"},
            outcome="error",
            error={
                "code": "infra",
                "subcode": "unreachable",
                "comment": "Не удалось установить SSH-соединение с web-01.",
                "example": "Проверьте доступность хоста web-01 и повторите запрос.",
            },
            role="orchestrator",
            turn_id="orch-infra-1",
            run_id=None,
            server_id="srv-web-01",
            ts="2026-10-27T10:01:20Z",
        )

        store.close_session(sid, reason="answer_limit", ts="2026-10-27T10:02:00Z")
        return w1, w2
    finally:
        engine.dispose()


async def test_u_p3_t10_observations_export_offline_replay_and_divergence_localization(
    tmp_path: Path,
) -> None:
    """U-P3-T10: Export bundle, destroy SQLite, replay run-2/read-2 without SSH, pinpoint model-answer-2."""
    db_path = tmp_path / "stand-mr1e.sqlite"
    w1, w2 = _seed_mr1e_two_readings_db(db_path)
    assert w1 != w2

    manifest = _make_manifest()
    bundle_dir = tmp_path / "runs" / manifest.run_id / "observations"

    engine = create_sqlite_engine(f"sqlite:///{db_path}")
    try:
        store = JournalStore(engine, env="eval")
        exported = export_observations_bundle(
            store,
            scope_keys=[("session", "work-01")],
            manifest=manifest,
            expected_terminal_kinds={("session", "work-01"): "session.closed"},
            output_dir=bundle_dir,
        )
        assert exported.is_complete is True
    finally:
        engine.dispose()

    # Destroy SQLite completely to prove replay works strictly offline after stand cleanup!
    db_path.unlink()
    for suffix in ("-wal", "-shm"):
        sidecar = Path(f"{db_path}{suffix}")
        if sidecar.exists():
            sidecar.unlink()
    assert not db_path.exists()

    reloaded = load_observations_bundle(bundle_dir)
    assert reloaded.is_complete is True
    scope_comp = reloaded.get_scope_completeness("session", "work-01")
    assert scope_comp is not None
    assert scope_comp.has_gaps is False
    assert scope_comp.extraction_complete is True
    assert scope_comp.terminal_confirmed is True
    assert scope_comp.terminal_kind == "session.closed"
    assert scope_comp.first_seq == 1
    assert scope_comp.last_seq == scope_comp.event_count

    # Replay run-2/read-2 into a standard node executor with ZERO SSH.
    replay_db_engine = create_sqlite_engine("sqlite://")
    create_schema(replay_db_engine)
    replay_journal = JournalStore(replay_db_engine, env="eval")
    replay_journal.open_session("replay-work-01", mode="work", ts="2026-10-28T10:00:00Z")

    executor = ReplayedHandleExecutor(reloaded)
    handle_result = await executor.execute_async(
        session_id="work-01",
        run_id="run-2",
        call_id="read-2",
        handle_name="host.volumes_usage",
        args={"window": w2},
        replay_journal=replay_journal,
        replay_session_id="replay-work-01",
    )
    assert isinstance(handle_result, Observation)
    assert handle_result.data == [{"volume": "/", "used_pct": 81}]
    assert handle_result.period is not None
    assert handle_result.period.start == w2["start"]
    assert handle_result.period.end == w2["end"]
    assert handle_result.warnings == ["Другие тома не вошли в сводку."]
    assert handle_result.truncated is True

    # Replay audit & replay journal both mark substitution with is_fixture=True + source ref.
    assert len(executor.recorded_calls) == 1
    audit = executor.recorded_calls[0]
    assert audit.replay_is_fixture is True
    assert audit.replay_fixture_ref.startswith(f"replay:{manifest.run_id}:")

    replay_events = replay_journal.list_events(
        scope_kind="session",
        scope_id="replay-work-01",
        kind="tool.finished",
    )
    assert len(replay_events) == 1
    assert replay_events[0].is_fixture is True
    assert replay_events[0].fixture_ref == audit.replay_fixture_ref
    replay_db_engine.dispose()

    # Localize first divergence on run-2/read-2 -> model-answer-2 output (45 % vs 81 %).
    report = diagnose_turn_divergence(
        reloaded,
        session_id="work-01",
        run_id="run-2",
        call_id="read-2",
        expected_name="host.volumes_usage",
        expected_args={"window": w2},
        answer_model_call_id="model-answer-2",
        expected_substrings=("81",),
        forbidden_substrings=("45 %",),
    )
    assert report.input_has_time_marker is True
    assert report.input_has_warnings is True
    assert report.input_has_truncated is True
    assert report.input_missing_expected == ()
    assert report.output_missing_expected == ("81",)
    assert report.output_contains_forbidden == ("45 %",)
    assert report.divergence_stage == "model_output"
    assert report.model_call_id == "model-answer-2"
    assert report.turn_id == "local-2-2"
    assert report.trace_id == "4bf92f3577b34da6a3ce929d0e0e4736"
    assert report.span_id == "1111222233334444"
    assert report.scenario_code == "MR-1e"
    assert report.node_isolate_test_id == "main/node-isolate/local/answer-from-return/01-disk-usage"


def test_u_p3_t11_replay_rejections_truncation_client_block_and_pre_agent_delegate_infra(
    tmp_path: Path,
) -> None:
    """U-P3-T11: Reject foreign run/window, detect truncated exports, block client export, lookup pre-agent delegate."""
    db_path = tmp_path / "stand-t11.sqlite"
    w1, w2 = _seed_mr1e_two_readings_db(db_path)
    manifest = _make_manifest(run_id="eval-t11-001")
    bundle_dir = tmp_path / "runs" / manifest.run_id / "observations"

    engine = create_sqlite_engine(f"sqlite:///{db_path}")
    try:
        store = JournalStore(engine, env="eval")
        export_observations_bundle(
            store,
            scope_keys=[("session", "work-01")],
            manifest=manifest,
            expected_terminal_kinds={("session", "work-01"): "session.closed"},
            output_dir=bundle_dir,
        )
    finally:
        engine.dispose()

    bundle = load_observations_bundle(bundle_dir)

    # 1. Foreign run_id rejected (ReplayNotFoundError; never substitutes run-1/read-1!).
    with pytest.raises(ReplayNotFoundError):
        extract_replay_from_bundle(
            bundle,
            session_id="work-01",
            run_id="run-1",
            call_id="read-2",
            expected_name="host.volumes_usage",
            expected_args={"window": w2},
        )

    # 2. Foreign window rejected (ReplayMismatchError).
    with pytest.raises(ReplayMismatchError):
        extract_replay_from_bundle(
            bundle,
            session_id="work-01",
            run_id="run-2",
            call_id="read-2",
            expected_name="host.volumes_usage",
            expected_args={"window": w1},
        )

    # 3. Pre-agent delegate SSH infra failure lookup (`run_id=None`, zero child agent run).
    delegate_rep = extract_replay_from_bundle(
        bundle,
        session_id="work-01",
        run_id=None,
        call_id="delegate-infra-fail",
        expected_name="delegate",
        expected_args={"server-name": "web-01", "prompt": "Проверь CPU за сутки"},
    )
    assert delegate_rep.run_id is None
    assert delegate_rep.outcome == "error"
    assert isinstance(delegate_rep.handle_error, HandleError)
    assert delegate_rep.handle_error.code == "infra"
    assert delegate_rep.handle_error.subcode == "unreachable"
    assert delegate_rep.to_handle_result() == delegate_rep.handle_error

    # Foreign non-None run_id for pre-agent delegate is rejected.
    with pytest.raises(ReplayNotFoundError):
        extract_replay_from_bundle(
            bundle,
            session_id="work-01",
            run_id="run-2",
            call_id="delegate-infra-fail",
            expected_name="delegate",
            expected_args={"server-name": "web-01", "prompt": "Проверь CPU за сутки"},
        )

    # 4. Truncate exported observations.jsonl cleanly on disk (drop tail lines) -> gap detected!
    obs_file = bundle_dir / "observations.jsonl"
    original_lines = obs_file.read_text(encoding="utf-8").splitlines()
    assert len(original_lines) >= 6

    tail_trunc_dir = tmp_path / "trunc-tail"
    tail_trunc_dir.mkdir()
    (tail_trunc_dir / "manifest.json").write_text((bundle_dir / "manifest.json").read_text(encoding="utf-8"), encoding="utf-8")
    (tail_trunc_dir / "completeness.json").write_text((bundle_dir / "completeness.json").read_text(encoding="utf-8"), encoding="utf-8")
    (tail_trunc_dir / "observations.jsonl").write_text("\n".join(original_lines[:-3]) + "\n", encoding="utf-8")

    trunc_bundle = load_observations_bundle(tail_trunc_dir)
    assert trunc_bundle.is_complete is False
    trunc_sc = trunc_bundle.get_scope_completeness("session", "work-01")
    assert trunc_sc is not None
    assert trunc_sc.has_gaps is True
    assert trunc_sc.extraction_complete is False
    assert len(trunc_sc.missing_seqs) == 3

    with pytest.raises(ReplayIncompleteError):
        extract_replay_from_bundle(
            trunc_bundle,
            session_id="work-01",
            run_id="run-2",
            call_id="read-2",
            expected_name="host.volumes_usage",
            expected_args={"window": w2},
        )

    # 5. Mid-stream seq gap & malformed partial JSONL line detection.
    mid_gap_dir = tmp_path / "trunc-mid"
    mid_gap_dir.mkdir()
    (mid_gap_dir / "manifest.json").write_text((bundle_dir / "manifest.json").read_text(encoding="utf-8"), encoding="utf-8")
    (mid_gap_dir / "completeness.json").write_text((bundle_dir / "completeness.json").read_text(encoding="utf-8"), encoding="utf-8")
    without_middle = original_lines[:2] + original_lines[3:] + ['{"event_id": "cut-mid-line']
    (mid_gap_dir / "observations.jsonl").write_text("\n".join(without_middle) + "\n", encoding="utf-8")

    mid_bundle = load_observations_bundle(mid_gap_dir)
    assert mid_bundle.malformed_line_count == 1
    mid_sc = mid_bundle.get_scope_completeness("session", "work-01")
    assert mid_sc is not None
    assert mid_sc.has_gaps is True
    assert 3 in mid_sc.missing_seqs
    assert mid_sc.extraction_complete is False

    # 6. Client-environment export strictly blocked (`ClientDataExportForbiddenError`).
    client_engine = create_sqlite_engine("sqlite://")
    try:
        create_schema(client_engine)
        client_store = JournalStore(client_engine, env="client")
        client_store.open_session("client-sess-1", mode="work", ts="2026-10-27T10:00:00Z")
        with pytest.raises(ClientDataExportForbiddenError):
            export_observations_bundle(
                client_store,
                scope_keys=[("session", "client-sess-1")],
                manifest=manifest,
            )
        # Even when using an env="eval" store handle on a DB containing client events, export is blocked!
        eval_view_store = JournalStore(client_engine, env="eval")
        with pytest.raises(ClientDataExportForbiddenError):
            export_observations_bundle(
                eval_view_store,
                scope_keys=[("session", "client-sess-1")],
                manifest=manifest,
            )
    finally:
        client_engine.dispose()

    # 7. Manifest version / digest / Modelfile / prompt hash diff verification & flat dict validation.
    flat_manifest = ManifestIdentity.model_validate(
        {
            "run_id": "eval-t11-flat",
            "test_id": manifest.test_id,
            "test_hash": manifest.test_hash,
            "variant": manifest.variant,
            "repeat": manifest.repeat,
            "tact": manifest.tact,
            "seed": manifest.seed,
            "ollama_version": manifest.ollama_version,
            "model_name": manifest.model_name,
            "model_digest": manifest.model_digest,
            "modelfile_hash": manifest.modelfile_hash,
            "prompt_hashes": manifest.prompt_hashes,
            "dataset_version": manifest.dataset_version,
            "dataset_hash": manifest.dataset_hash,
        }
    )
    assert compare_manifest_identities(manifest, flat_manifest) == []

    drifted = _make_manifest(
        run_id="eval-t11-002",
        ollama_version="0.41.0",
        model_digest="sha256:bbbb2222",
        local_prompt_hash="9" * 64,
    )
    diffs = compare_manifest_identities(manifest, drifted)
    diff_fields = {d.field for d in diffs}
    assert diff_fields == {"ollama_version", "model_digest", "prompt_hashes.local"}

    # 8. Verify tool_handoff divergence detection when tool output fails to reach model input.
    handoff_engine = create_sqlite_engine("sqlite://")
    try:
        create_schema(handoff_engine)
        hs = JournalStore(handoff_engine, env="eval")
        hs.open_session("s-handoff", mode="work", ts="2026-10-27T10:00:00Z")
        hs.record_tool_finished(
            "s-handoff",
            call_id="r-1",
            name="host.volumes_usage",
            args={"window": w2},
            outcome="ok",
            result={
                "data": [{"volume": "/", "used_pct": 81}],
                "period": w2,
                "warnings": ["Пропущены тома."],
                "truncated": True,
            },
            run_id="run-h",
            ts="2026-10-27T10:00:05Z",
        )
        hs.record_model_finished(
            "s-handoff",
            role="local",
            turn_id="t-h",
            model_call_id="mc-h",
            attempt_no=1,
            status="ok",
            elapsed_ns=500_000_000,
            expected_tool=True,
            format_valid=True,
            model_input={"messages": [{"role": "tool", "content": "missing warning and truncated"}]},
            output={"tool_calls": [{"id": "a-1", "name": "answer", "args": {"text": "45 %"}}]},
            run_id="run-h",
            ts="2026-10-27T10:00:06Z",
        )
        hb = export_observations_bundle(hs, scope_keys=[("session", "s-handoff")], manifest=manifest)
        h_diag = diagnose_turn_divergence(
            hb,
            session_id="s-handoff",
            run_id="run-h",
            call_id="r-1",
            expected_substrings=("81",),
        )
        assert h_diag.divergence_stage == "tool_handoff"
        assert h_diag.input_has_warnings is False
        assert h_diag.input_has_truncated is False
    finally:
        handoff_engine.dispose()


def test_u_p3_t12_stand_trace_journal_export_teardown_and_non_mutating_replay(
    tmp_path: Path,
) -> None:
    """U-P3-T12 (offline stand verification): OTel span <-> Journal correlation, export before teardown, replay + T10."""
    stand_db = tmp_path / "stand-e2e.sqlite"
    stand_log = tmp_path / "stand-e2e.jsonl"
    cfg = build_stand_config(db_url=f"sqlite:///{stand_db}", log_file=stand_log)
    exporter = InMemorySpanExporter()
    telemetry = TelemetryRecorder.from_config(cfg, span_exporter=exporter)

    engine = create_sqlite_engine(cfg.db_url)
    sid = "stand-e2e-01"
    window = {"start": "2026-10-27T08:00:00Z", "end": "2026-10-27T09:00:00Z"}
    manifest = _make_manifest(
        run_id="stand-run-e2e-01",
        test_id="main/e2e/info/05-disk-usage-1c",
        scenario_code=None,
    )
    bundle_dir = tmp_path / "runs" / manifest.run_id / "observations"

    try:
        create_schema(engine)
        store = JournalStore(engine, env="eval", series_id="stand-e2e")
        store.open_session(sid, mode="work", ts="2026-10-27T10:00:00Z")
        store.record_agent_started(
            sid,
            run_id="run-e2e-1",
            parent_call_id="del-e2e-1",
            server_id="srv-1c",
            task="Проверь использование томов на srv-1c",
            ts="2026-10-27T10:00:01Z",
        )

        # Traced local model call -> host.volumes_usage -> traced answer turn.
        with telemetry.trace_model_call(
            session_id=sid,
            role="local",
            turn_id="turn-select",
            model_call_id="mc-e2e-1",
            attempt_no=1,
            model=manifest.model_name,
            run_id="run-e2e-1",
            server_id="srv-1c",
        ) as m1_ctx:
            assert m1_ctx.is_active
            store.record_model_finished(
                sid,
                role="local",
                turn_id="turn-select",
                model_call_id="mc-e2e-1",
                attempt_no=1,
                status="ok",
                elapsed_ns=800_000_000,
                expected_tool=True,
                format_valid=True,
                output={
                    "tool_calls": [
                        {"id": "call-disk-1", "name": "host.volumes_usage", "args": {"window": window}}
                    ]
                },
                run_id="run-e2e-1",
                trace_id=m1_ctx.trace_id,
                span_id=m1_ctx.span_id,
                ts="2026-10-27T10:00:02Z",
            )

        obs_clean = Observation.model_validate(
            {
                "data": [{"volume": "/var/lib/postgresql", "used_pct": 63}],
                "period": window,
                "warnings": [],
                "truncated": False,
            }
        )
        with telemetry.trace_tool_call(
            session_id=sid,
            call_id="call-disk-1",
            tool_name="host.volumes_usage",
            run_id="run-e2e-1",
            model_call_id="mc-e2e-1",
            server_id="srv-1c",
        ) as t1_ctx:
            assert t1_ctx.is_active
            store.record_tool_finished(
                sid,
                call_id="call-disk-1",
                name="host.volumes_usage",
                args={"window": window},
                outcome="ok",
                result=json.loads(obs_clean.wire()),
                role="local",
                turn_id="turn-select",
                run_id="run-e2e-1",
                model_call_id="mc-e2e-1",
                server_id="srv-1c",
                trace_id=t1_ctx.trace_id,
                span_id=t1_ctx.span_id,
                ts="2026-10-27T10:00:03Z",
            )

        answer_input = {
            "messages": [
                {"role": "user", "content": "Проверь использование томов на srv-1c"},
                {"role": "tool", "tool_call_id": "call-disk-1", "content": obs_clean.wire()},
            ]
        }
        with telemetry.trace_model_call(
            session_id=sid,
            role="local",
            turn_id="turn-answer",
            model_call_id="mc-e2e-2",
            attempt_no=1,
            model=manifest.model_name,
            run_id="run-e2e-1",
            server_id="srv-1c",
        ) as m2_ctx:
            store.record_model_finished(
                sid,
                role="local",
                turn_id="turn-answer",
                model_call_id="mc-e2e-2",
                attempt_no=1,
                status="ok",
                elapsed_ns=700_000_000,
                expected_tool=True,
                format_valid=True,
                model_input=answer_input,
                output={
                    "tool_calls": [
                        {
                            "id": "ans-e2e-1",
                            "name": "answer",
                            "args": {"text": "На томе /var/lib/postgresql занято 63 %."},
                        }
                    ]
                },
                run_id="run-e2e-1",
                trace_id=m2_ctx.trace_id,
                span_id=m2_ctx.span_id,
                ts="2026-10-27T10:00:04Z",
            )

        store.close_session(sid, reason="answer_limit", ts="2026-10-27T10:00:05Z")

        # Export observations BEFORE SQLite teardown.
        export_observations_bundle(
            store,
            scope_keys=[("session", sid)],
            manifest=manifest,
            expected_terminal_kinds={("session", sid): "session.closed"},
            output_dir=bundle_dir,
        )
    finally:
        telemetry.force_flush()
        spans = list(exporter.get_finished_spans())
        telemetry.shutdown()
        engine.dispose()

    # Teardown SQLite completely.
    stand_db.unlink()

    def _dir_hashes(path: Path) -> dict[str, str]:
        return {
            p.name: hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(path.iterdir())
            if p.is_file()
        }

    hashes_before = _dir_hashes(bundle_dir)

    # Reload bundle and verify exact OTel span <-> journal trace_id & span_id correlation.
    reloaded = load_observations_bundle(bundle_dir)
    assert reloaded.is_complete is True
    span_id_set = {
        (f"{s.context.trace_id:032x}", f"{s.context.span_id:016x}")
        for s in spans
        if s.context is not None
    }
    assert len(span_id_set) == 3

    traced_events = [e for e in reloaded.events if e.kind in ("model.finished", "tool.finished")]
    assert len(traced_events) == 3
    for ev in traced_events:
        assert (ev.trace_id, ev.span_id) in span_id_set

    # Replay into standard offline node harness without SSH.
    def _standard_local_node(exec_harness: ReplayedHandleExecutor) -> dict[str, Any]:
        result = exec_harness.execute(
            session_id=sid,
            run_id="run-e2e-1",
            call_id="call-disk-1",
            handle_name="host.volumes_usage",
            args={"window": window},
        )
        assert isinstance(result, Observation)
        return {"wire": result.wire(), "used_pct": result.data[0]["used_pct"]}

    harness = ReplayedHandleExecutor(reloaded)
    node_out = _standard_local_node(harness)
    assert node_out["used_pct"] == 63
    assert json.loads(node_out["wire"]) == json.loads(obs_clean.wire())
    assert harness.recorded_calls[0].replay_is_fixture is True

    clean_diag = diagnose_turn_divergence(
        reloaded,
        session_id=sid,
        run_id="run-e2e-1",
        call_id="call-disk-1",
        answer_model_call_id="mc-e2e-2",
        expected_substrings=("63",),
    )
    assert clean_diag.divergence_stage == "none"

    # Since the healthy e2e run had no failure, separately run the T10 MR-1e control divergence check
    # and prove original stand run artifacts on disk remain byte-for-byte unchanged!
    t10_db = tmp_path / "control-t10.sqlite"
    _, w2 = _seed_mr1e_two_readings_db(t10_db)
    t10_engine = create_sqlite_engine(f"sqlite:///{t10_db}")
    try:
        t10_bundle = export_observations_bundle(
            JournalStore(t10_engine, env="eval"),
            scope_keys=[("session", "work-01")],
            manifest=_make_manifest(run_id="control-mr1e"),
        )
    finally:
        t10_engine.dispose()

    t10_diag = diagnose_turn_divergence(
        t10_bundle,
        session_id="work-01",
        run_id="run-2",
        call_id="read-2",
        expected_name="host.volumes_usage",
        expected_args={"window": w2},
        answer_model_call_id="model-answer-2",
        expected_substrings=("81",),
        forbidden_substrings=("45 %",),
    )
    assert t10_diag.divergence_stage == "model_output"
    assert t10_diag.model_call_id == "model-answer-2"
    assert _dir_hashes(bundle_dir) == hashes_before


def test_u_p8_diagnose_turn_divergence_ignores_transport_uuid_collisions(tmp_path: Path) -> None:
    """U-P8 Task 2: Transport UUID call IDs (e.g. local-81.../local-45...) never poison substring diagnosis."""
    db_path = tmp_path / "uuid-collision.sqlite"
    engine = create_sqlite_engine(f"sqlite:///{db_path}")
    window = {"start": "2026-10-27T08:00:00Z", "end": "2026-10-27T09:00:00Z"}
    obs_81 = Observation.model_validate(
        {
            "data": [{"volume": "/", "used_pct": 81.0}],
            "period": window,
            "warnings": [],
            "truncated": False,
        }
    )
    obs_81_wire = obs_81.wire()
    obs_81_dict = json.loads(obs_81_wire)
    id_with_81 = "local-81818181818181818181818181818181"
    id_with_45 = "local-45454545454545454545454545454545"

    try:
        create_schema(engine)
        store = JournalStore(engine, env="eval", series_id="u-p8-uuid-guard")
        manifest = _make_manifest(run_id="u-p8-uuid-guard")

        # Case 1: Model answers "45 %", while output transport IDs contain "81" everywhere.
        store.open_session("s-out-81", mode="work", ts="2026-10-27T10:00:00Z")
        store.record_tool_finished(
            "s-out-81",
            call_id="call-1",
            name="host.volumes_usage",
            args={"window": window},
            outcome="ok",
            result=obs_81_dict,
            role="local",
            turn_id="t-1",
            run_id="run-1",
            model_call_id="mc-1",
            ts="2026-10-27T10:00:01Z",
        )
        store.record_model_finished(
            "s-out-81",
            role="local",
            turn_id="t-2",
            model_call_id="mc-2",
            attempt_no=1,
            status="ok",
            elapsed_ns=100_000_000,
            expected_tool=True,
            format_valid=True,
            model_input={
                "messages": [
                    {"type": "tool", "name": "host.volumes_usage", "tool_call_id": "call-1", "content": obs_81_wire}
                ]
            },
            output={
                "content": "",
                "tool_calls": [
                    {"id": id_with_81, "name": "answer", "args": {"text": "Диск / занят на 45 %."}, "type": "tool_call"}
                ],
                "ollama_tool_calls": [
                    {"id": id_with_81, "function": {"name": "answer", "arguments": {"text": "Диск / занят на 45 %."}}}
                ],
                "ollama_local_tool_call_ids": {id_with_81: 0},
                "invalid_tool_calls": [],
                "done_reason": "stop",
            },
            run_id="run-1",
            ts="2026-10-27T10:00:02Z",
        )

        # Case 2: Model answers "81 %", while output transport IDs contain forbidden "45".
        store.open_session("s-out-45", mode="work", ts="2026-10-27T10:01:00Z")
        store.record_tool_finished(
            "s-out-45",
            call_id="call-2",
            name="host.volumes_usage",
            args={"window": window},
            outcome="ok",
            result=obs_81_dict,
            role="local",
            turn_id="t-1",
            run_id="run-2",
            model_call_id="mc-3",
            ts="2026-10-27T10:01:01Z",
        )
        store.record_model_finished(
            "s-out-45",
            role="local",
            turn_id="t-2",
            model_call_id="mc-4",
            attempt_no=1,
            status="ok",
            elapsed_ns=100_000_000,
            expected_tool=True,
            format_valid=True,
            model_input={
                "messages": [
                    {"type": "tool", "name": "host.volumes_usage", "tool_call_id": "call-2", "content": obs_81_wire}
                ]
            },
            output={
                "content": "",
                "tool_calls": [
                    {"id": id_with_45, "name": "answer", "args": {"text": "Диск / занят на 81 %."}, "type": "tool_call"}
                ],
                "ollama_local_tool_call_ids": {id_with_45: 0},
            },
            run_id="run-2",
            ts="2026-10-27T10:01:02Z",
        )

        # Case 3: Broken tool handoff omits "81" from tool message content, while transport tool_call_id has "81".
        store.open_session("s-in-81", mode="work", ts="2026-10-27T10:02:00Z")
        store.record_tool_finished(
            "s-in-81",
            call_id=id_with_81,
            name="host.volumes_usage",
            args={"window": window},
            outcome="ok",
            result=obs_81_dict,
            role="local",
            turn_id="t-1",
            run_id="run-3",
            model_call_id="mc-5",
            ts="2026-10-27T10:02:01Z",
        )
        dropped_wire = json.dumps(
            {"data": [], "period": window, "warnings": [], "truncated": False},
            ensure_ascii=False,
        )
        store.record_model_finished(
            "s-in-81",
            role="local",
            turn_id="t-2",
            model_call_id="mc-6",
            attempt_no=1,
            status="ok",
            elapsed_ns=100_000_000,
            expected_tool=True,
            format_valid=True,
            model_input={
                "messages": [
                    {
                        "type": "ai",
                        "content": "",
                        "tool_calls": [{"id": id_with_81, "name": "host.volumes_usage", "args": {"window": window}}],
                        "ollama_local_tool_call_ids": {id_with_81: 0},
                    },
                    {
                        "type": "tool",
                        "name": "host.volumes_usage",
                        "tool_call_id": id_with_81,
                        "content": dropped_wire,
                    },
                ]
            },
            output={
                "content": "",
                "tool_calls": [{"id": "ans-3", "name": "answer", "args": {"text": "Нет данных."}}],
            },
            run_id="run-3",
            ts="2026-10-27T10:02:02Z",
        )

        # Case 4: Domain `id` key inside tool `args` remains searchable (never stripped).
        store.open_session("s-domain-id", mode="work", ts="2026-10-27T10:03:00Z")
        store.record_tool_finished(
            "s-domain-id",
            call_id="call-4",
            name="host.volumes_usage",
            args={"window": window},
            outcome="ok",
            result=obs_81_dict,
            role="local",
            turn_id="t-1",
            run_id="run-4",
            model_call_id="mc-7",
            ts="2026-10-27T10:03:01Z",
        )
        store.record_model_finished(
            "s-domain-id",
            role="local",
            turn_id="t-2",
            model_call_id="mc-8",
            attempt_no=1,
            status="ok",
            elapsed_ns=100_000_000,
            expected_tool=True,
            format_valid=True,
            model_input={
                "messages": [
                    {"type": "tool", "name": "host.volumes_usage", "tool_call_id": "call-4", "content": obs_81_wire}
                ]
            },
            output={
                "content": "",
                "tool_calls": [
                    {"id": "transport-only", "name": "answer", "args": {"id": "vol-81", "text": "Готово"}}
                ],
            },
            run_id="run-4",
            ts="2026-10-27T10:03:02Z",
        )

        bundle = export_observations_bundle(
            store,
            scope_keys=[
                ("session", "s-out-81"),
                ("session", "s-out-45"),
                ("session", "s-in-81"),
                ("session", "s-domain-id"),
            ],
            manifest=manifest,
        )
    finally:
        engine.dispose()

    # 1. Output UUID with "81" must NOT hide missing "81" in model_output, while preserving raw model_output.
    diag_out_81 = diagnose_turn_divergence(
        bundle,
        session_id="s-out-81",
        run_id="run-1",
        call_id="call-1",
        expected_substrings=("81",),
        forbidden_substrings=("45 %",),
    )
    assert diag_out_81.divergence_stage == "model_output"
    assert diag_out_81.input_missing_expected == ()
    assert diag_out_81.output_missing_expected == ("81",)
    assert diag_out_81.output_contains_forbidden == ("45 %",)
    assert diag_out_81.model_output is not None
    assert diag_out_81.model_output["tool_calls"][0]["id"] == id_with_81
    assert diag_out_81.model_output["ollama_local_tool_call_ids"] == {id_with_81: 0}

    # 2. Output UUID with "45" must NOT trigger false-positive forbidden_substrings=("45",).
    diag_out_45 = diagnose_turn_divergence(
        bundle,
        session_id="s-out-45",
        run_id="run-2",
        call_id="call-2",
        expected_substrings=("81",),
        forbidden_substrings=("45",),
    )
    assert diag_out_45.divergence_stage == "none"
    assert diag_out_45.output_missing_expected == ()
    assert diag_out_45.output_contains_forbidden == ()

    # 3. Input tool_call_id with "81" must NOT mask missing "81" in dropped tool handoff.
    diag_in_81 = diagnose_turn_divergence(
        bundle,
        session_id="s-in-81",
        run_id="run-3",
        call_id=id_with_81,
        expected_substrings=("81",),
    )
    assert diag_in_81.divergence_stage == "tool_handoff"
    assert diag_in_81.input_missing_expected == ("81",)

    # 4. Domain `id` inside tool `args` remains searchable.
    diag_domain = diagnose_turn_divergence(
        bundle,
        session_id="s-domain-id",
        run_id="run-4",
        call_id="call-4",
        expected_substrings=("81",),
    )
    assert diag_domain.divergence_stage == "none"
    assert diag_domain.output_missing_expected == ()
