"""Wave E-F19 tests: Live O-06 outage circuit-breaker (E-F19a) & E2E/chain replay snapshot capture (E-F19b).

All tests run 100% offline with zero live SSH/Ollama/Codex calls, zero real public IPs,
zero local user-home absolute paths, and zero secrets.
"""

from __future__ import annotations

import errno
import json
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import httpx
import pytest
import pytest_socket
from pytest_httpx import HTTPXMock

from stackhand.app.journal import assert_no_secrets
from stackhand.eval.baseline_cycle import (
    BaselineCycleConfig,
    BaselineCycleOrchestrator,
    BaselineExecutionItem,
    GpuCallMeasurement,
    InfrastructureOutageError,
    StandExecutionConfig,
    StaticFakeGpuSampler,
    build_baseline_stage_executor,
    classify_infrastructure_outage,
)
from stackhand.eval.runner import (
    DEFAULT_ROLE_PROMPTS_DIR,
    PermissiveContextGate,
    ScriptedAttemptClient,
    ScriptedProvenance,
    build_scripted_tool_reply,
)
from stackhand.eval.strict_replay import areplay_trace_strict
from stackhand.inference import QWEN38_27B_PROFILE, RunBuildIdentity, ScriptedStep
from stackhand.observability.replay_bundle import ReplayIsolationGuard

REPO_ROOT = Path(__file__).resolve().parents[2]
TESTS_DIR = REPO_ROOT / "tests"
PROMPTS_DIR = DEFAULT_ROLE_PROMPTS_DIR
STAND_REPORTS_DIR = REPO_ROOT / "models" / "inference" / "stand_reports"


def _make_scripted_client(
    tool_seq: Sequence[tuple[str, dict[str, Any]]],
    *,
    seed: int,
    fixture_ref: str,
) -> ScriptedAttemptClient:
    steps = [
        ScriptedStep(
            outcome=build_scripted_tool_reply(
                name,
                args,
                call_id=f"call_{idx + 1}_{seed % 10000}",
            )
        )
        for idx, (name, args) in enumerate(tool_seq)
    ]
    return ScriptedAttemptClient(
        steps,
        config=QWEN38_27B_PROFILE.to_model_config(seed=seed),
        provenance=ScriptedProvenance(
            leaf_version="0.5",
            fixture_ref=fixture_ref,
            test_id=fixture_ref,
            variant="default",
        ),
    )


def _ok_node_result(item: BaselineExecutionItem, *, gpu_ok: bool = True) -> dict[str, Any]:
    return {
        "session_id": f"eval-ok-{item.order_index}",
        "new_events": [
            {
                "event_id": f"evt-fin-{item.order_index}",
                "kind": "model.finished",
                "payload": {
                    "status": "ok",
                    "gpu_seconds": 1.25 if gpu_ok else None,
                    "gpu_complete": gpu_ok,
                    "gpu_missing_reason": None if gpu_ok else "sampler_not_configured",
                },
            }
        ],
        "completeness": {"complete": True},
        "metric_observations": [
            {
                "test_id": item.test_id,
                "test_hash": item.test_hash,
                "variant": item.variant,
                "repeat": item.repeat,
                "seed": item.seed,
                "metric": "local-handle-choice",
                "status": "pass",
                "kind": item.kind,
            }
        ],
        "pending_judge_tasks": [],
        "e2e_broken_before_final": False,
        "replay_bundle_path": f"bundles/ok_{item.order_index}",
        "replay_bundle_inventory_sha256": f"{item.order_index:064x}",
    }


def _returned_outage_result(
    item: BaselineExecutionItem,
    *,
    include_connect_error: bool = True,
    include_gpu_stream_outage: bool = True,
) -> dict[str, Any]:
    events: list[dict[str, Any]] = []
    if include_connect_error:
        events.append(
            {
                "event_id": f"evt-net-{item.order_index}",
                "kind": "model.finished",
                "payload": {
                    "status": "network",
                    "error_detail": "ConnectError: All connection attempts failed ([Errno 61] Connection refused)",
                    "gpu_seconds": None,
                    "gpu_complete": False,
                    "gpu_missing_reason": (
                        "no_samples_covering_interval:nvidia-smi stream exited with code 255"
                        if include_gpu_stream_outage
                        else "sampler_not_configured"
                    ),
                },
            }
        )
    return {
        "session_id": f"eval-outage-{item.order_index}",
        "new_events": events,
        "completeness": {
            "complete": False,
            "reason": "ConnectError: Connection refused" if include_connect_error else "no_model_response",
        },
        "metric_observations": [
            {
                "test_id": item.test_id,
                "test_hash": item.test_hash,
                "variant": item.variant,
                "repeat": item.repeat,
                "seed": item.seed,
                "metric": "runtime",
                "status": "incomplete",
                "reason": "ConnectError: Connection refused",
                "kind": item.kind,
            }
        ],
        "pending_judge_tasks": [],
        "e2e_broken_before_final": False,
        "replay_bundle_path": f"bundles/corrupted_outage_{item.order_index}",
        "replay_bundle_inventory_sha256": f"{(9000 + item.order_index):064x}",
        "gpu_measurement": {
            "gpu_seconds": None,
            "gpu_time_ns": None,
            "gpu_complete": False,
            "missing_reason": (
                "no_samples_covering_interval:nvidia-smi stream exited with code 255"
                if include_gpu_stream_outage
                else "sampler_not_configured"
            ),
        },
    }


# ---------------------------------------------------------------------------
# Deliverable 1: E-F19a — Infrastructure-Outage Classifier & Circuit-Breaker
# ---------------------------------------------------------------------------


def test_f19a_classifier_never_misclassifies_legitimate_timeout_or_ok_calls() -> None:
    """E-F19a: Pure model TimeoutError/ReadTimeout, positive GPU time, and ok calls are NEVER infra outages."""
    # 1. Chain/03-style 1200s legitimate TimeoutError (no connect error, unattached GPU sampler)
    chain03_timeout_rec = {
        "new_events": [],
        "runtime_error": "runtime_exception:TimeoutError:",
        "completeness": {"complete": False, "reason": "runtime_exception:TimeoutError:"},
        "gpu_measurement": {
            "gpu_seconds": None,
            "gpu_complete": False,
            "missing_reason": "gpu_sampler_not_attached",
        },
    }
    res_t1 = classify_infrastructure_outage(chain03_timeout_rec)
    assert res_t1.is_outage is False

    # 2. Raised plain TimeoutError / httpx.ReadTimeout
    assert classify_infrastructure_outage(TimeoutError("step timed out after 1200s")).is_outage is False
    assert classify_infrastructure_outage(httpx.ReadTimeout("timed out reading Ollama stream")).is_outage is False

    # 3. Model timeout event in new_events without transport/connect error
    model_timeout_rec = {
        "new_events": [
            {
                "kind": "model.finished",
                "payload": {"status": "timeout", "error_detail": "Attempt timed out after 1200s"},
            }
        ],
        "gpu_measurement": {"gpu_seconds": 1198.4, "gpu_complete": True, "missing_reason": None},
    }
    assert classify_infrastructure_outage(model_timeout_rec).is_outage is False

    # 4. At least 1 ok model call succeeded BEFORE a later error -> real observation, NOT outage
    partial_ok_rec = {
        "new_events": [
            {"kind": "model.finished", "payload": {"status": "ok"}},
            {
                "kind": "model.finished",
                "payload": {"status": "network", "error_detail": "Connection refused"},
            },
        ],
        "gpu_measurement": {
            "gpu_seconds": None,
            "gpu_complete": False,
            "missing_reason": "nvidia-smi stream exited with code 255",
        },
    }
    res_ok = classify_infrastructure_outage(partial_ok_rec)
    assert res_ok.is_outage is False
    assert res_ok.details.get("guard") == "model_calls_succeeded"

    # 5. Positive measured GPU time -> GPU actually ran, NOT outage
    gpu_ran_rec = {
        "new_events": [],
        "runtime_error": "runtime_exception:TimeoutError:",
        "gpu_measurement": GpuCallMeasurement(
            gpu_time_ns=5_000_000_000,
            gpu_seconds=5.0,
            gpu_cost_usd=0.0007,
            gpu_measurement_source="nvidia_smi_ssh",
            gpu_time_status="measured",
            hourly_rate_usd=0.50,
            gpu_complete=True,
            missing_reason=None,
        ),
    }
    res_gpu = classify_infrastructure_outage(gpu_ran_rec)
    assert res_gpu.is_outage is False
    assert res_gpu.details.get("guard") == "gpu_measured_positive"


def test_f19a_offline_unattached_sampler_never_false_triggers() -> None:
    """E-F19a: Offline mocked units with gpu_sampler=None (sampler_not_configured) never trigger false outages."""
    offline_clean = {
        "new_events": [],
        "completeness": {"complete": True},
        "gpu_measurement": {
            "gpu_seconds": None,
            "gpu_complete": False,
            "missing_reason": "sampler_not_configured",
        },
    }
    assert classify_infrastructure_outage(offline_clean).is_outage is False

    # Genuine transport / GPU stream outages ARE classified True when 0 ok calls:
    assert classify_infrastructure_outage(ConnectionRefusedError("Connection refused")).is_outage is True
    assert classify_infrastructure_outage(httpx.ConnectError("All connection attempts failed")).is_outage is True
    assert classify_infrastructure_outage(httpx.ConnectTimeout("Connect timed out")).is_outage is True
    os_unreach = OSError(errno.EHOSTUNREACH, "No route to host")
    assert classify_infrastructure_outage(os_unreach).is_outage is True

    gpu_stream_outage = {
        "new_events": [],
        "gpu_measurement": {
            "gpu_seconds": None,
            "gpu_complete": False,
            "missing_reason": "no_samples_covering_interval:nvidia-smi stream exited with code 255",
        },
    }
    res_stream = classify_infrastructure_outage(gpu_stream_outage)
    assert res_stream.is_outage is True
    assert res_stream.reason == "gpu_sampler_stream_outage"


@pytest.mark.asyncio
async def test_f19a_single_legitimate_timeout_recorded_and_does_not_trip_breaker(tmp_path: Path) -> None:
    """E-F19a: Legitimate model TimeoutError in live_catch mode is recorded normally and does NOT trip breaker."""
    tids = (
        "main/node-isolate/local/handle-choice/01-disk-usage",
        "main/node-isolate/local/handle-choice/03-cpu-now",
        "main/node-isolate/local/handle-choice/04-backup-time",
    )
    executed: list[str] = []

    async def _exec(
        item: BaselineExecutionItem,
        build_id: RunBuildIdentity,
        prompts: Mapping[str, str],
        prompt_hashes: Mapping[str, str],
    ) -> dict[str, Any]:
        _ = (build_id, prompts, prompt_hashes)
        executed.append(item.test_id)
        if len(executed) in (1, 2):
            raise TimeoutError("model generation exceeded 1200s")
        return _ok_node_result(item)

    cfg = BaselineCycleConfig(
        run_id="f19a-timeout-ok",
        candidate_profile="qwen38-27b",
        runs_dir=tmp_path / "runs",
        tests_dir=TESTS_DIR,
        prompts_dir=PROMPTS_DIR,
        stand_reports_dir=STAND_REPORTS_DIR,
        phase="infer",
        planned_repeats=1,
        repeat_list=(1,),
        stages=("node_isolate",),
        test_ids=tids,
        include_chains=False,
        stand_config=StandExecutionConfig(stand_mode="live", export_bundles=False),
        max_consecutive_infra_failures=2,
    )
    assert cfg.max_consecutive_infra_failures == 2

    res = await BaselineCycleOrchestrator(cfg, item_executor=_exec).arun()
    assert len(executed) == 3
    assert len(res["executed_this_run"]) == 3
    obs_lines = [
        json.loads(line)
        for line in (cfg.run_dir / "observations.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert len(obs_lines) == 3
    assert obs_lines[0]["runtime_error"] == "runtime_exception:TimeoutError:model generation exceeded 1200s"
    assert obs_lines[1]["runtime_error"] == "runtime_exception:TimeoutError:model generation exceeded 1200s"
    assert obs_lines[2]["completeness"]["complete"] is True


@pytest.mark.asyncio
async def test_f19a_single_outage_then_recovery_resets_counter_and_keeps_jsonl_clean(tmp_path: Path) -> None:
    """E-F19a: Single infra outage is NOT persisted, recovery resets counter to 0, and a later single outage still doesn't trip."""
    tids = (
        "main/node-isolate/local/handle-choice/01-disk-usage",
        "main/node-isolate/local/handle-choice/03-cpu-now",
        "main/node-isolate/local/handle-choice/04-backup-time",
        "main/node-isolate/local/handle-choice/05-auth-events",
    )
    executed: list[str] = []

    async def _exec(
        item: BaselineExecutionItem,
        build_id: RunBuildIdentity,
        prompts: Mapping[str, str],
        prompt_hashes: Mapping[str, str],
    ) -> dict[str, Any]:
        _ = (build_id, prompts, prompt_hashes)
        executed.append(item.test_id)
        if len(executed) == 1:
            return _returned_outage_result(item)
        if len(executed) == 3:
            raise ConnectionRefusedError("Transient Ollama restart")
        return _ok_node_result(item)

    cfg = BaselineCycleConfig(
        run_id="f19a-recover",
        candidate_profile="qwen38-27b",
        runs_dir=tmp_path / "runs",
        tests_dir=TESTS_DIR,
        prompts_dir=PROMPTS_DIR,
        stand_reports_dir=STAND_REPORTS_DIR,
        phase="infer",
        planned_repeats=1,
        repeat_list=(1,),
        stages=("node_isolate",),
        test_ids=tids,
        include_chains=False,
        max_consecutive_infra_failures=2,
    )
    await BaselineCycleOrchestrator(cfg, item_executor=_exec).arun()
    assert len(executed) == 4

    # ONLY the 2 healthy units were written to observations.jsonl & bundle_anchors.json!
    obs_lines = [
        json.loads(line)
        for line in (cfg.run_dir / "observations.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert [r["test_id"] for r in obs_lines] == [tids[1], tids[3]]
    anchors_doc = json.loads((cfg.run_dir / "bundle_anchors.json").read_text(encoding="utf-8"))
    assert len(anchors_doc["entries"]) == 2
    assert all("corrupted_outage" not in e["bundle_path"] for e in anchors_doc["entries"])


@pytest.mark.asyncio
async def test_f19a_consecutive_returned_outages_abort_and_keep_artifacts_spotless(tmp_path: Path) -> None:
    """E-F19a: 2 consecutive returned-record outages (0 ok calls + ConnectError + nvidia-smi stream exited) abort immediately."""
    tids = (
        "main/node-isolate/local/handle-choice/01-disk-usage",
        "main/node-isolate/local/handle-choice/03-cpu-now",
        "main/node-isolate/local/handle-choice/04-backup-time",
        "main/node-isolate/local/handle-choice/05-auth-events",
        "main/node-isolate/local/handle-choice/11-fresh-backup-record-path",
    )
    executed: list[str] = []

    async def _exec(
        item: BaselineExecutionItem,
        build_id: RunBuildIdentity,
        prompts: Mapping[str, str],
        prompt_hashes: Mapping[str, str],
    ) -> dict[str, Any]:
        _ = (build_id, prompts, prompt_hashes)
        executed.append(item.test_id)
        if len(executed) == 1:
            return _ok_node_result(item)
        return _returned_outage_result(item, include_connect_error=True, include_gpu_stream_outage=True)

    cfg = BaselineCycleConfig(
        run_id="f19a-returned-abort",
        candidate_profile="qwen38-27b",
        runs_dir=tmp_path / "runs",
        tests_dir=TESTS_DIR,
        prompts_dir=PROMPTS_DIR,
        stand_reports_dir=STAND_REPORTS_DIR,
        phase="infer",
        planned_repeats=1,
        repeat_list=(1,),
        stages=("node_isolate",),
        test_ids=tids,
        include_chains=False,
    )
    assert cfg.max_consecutive_infra_failures == 2  # strict default == 2

    with pytest.raises(InfrastructureOutageError) as exc_info:
        await BaselineCycleOrchestrator(cfg, item_executor=_exec).arun()

    err = exc_info.value
    assert err.consecutive_failures == 2
    assert err.threshold == 2
    assert err.unit_key[0] == tids[2]
    assert "outage" in err.reason
    # Stopped immediately after 1 healthy + 2 outage units; NEVER burned units 4 & 5!
    assert len(executed) == 3

    # observations.jsonl & bundle_anchors.json contain ONLY the 1 healthy unit (0 corrupted outage records!)
    obs_lines = [
        json.loads(line)
        for line in (cfg.run_dir / "observations.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert [r["test_id"] for r in obs_lines] == [tids[0]]
    anchors_doc = json.loads((cfg.run_dir / "bundle_anchors.json").read_text(encoding="utf-8"))
    assert len(anchors_doc["entries"]) == 1
    assert anchors_doc["entries"][0]["test_id"] == tids[0]


@pytest.mark.asyncio
async def test_f19a_consecutive_raised_connection_refused_aborts_immediately_and_resumes_cleanly(
    tmp_path: Path,
) -> None:
    """E-F19a: 2 consecutive raised ConnectionRefusedError abort immediately; --resume preserves manifest hashes & retries cleanly."""
    tids = (
        "main/node-isolate/local/handle-choice/01-disk-usage",
        "main/node-isolate/local/handle-choice/03-cpu-now",
        "main/node-isolate/local/handle-choice/04-backup-time",
        "main/node-isolate/local/handle-choice/05-auth-events",
    )
    executed_pass1: list[str] = []

    async def _exec_outage(
        item: BaselineExecutionItem,
        build_id: RunBuildIdentity,
        prompts: Mapping[str, str],
        prompt_hashes: Mapping[str, str],
    ) -> dict[str, Any]:
        _ = (build_id, prompts, prompt_hashes)
        executed_pass1.append(item.test_id)
        if len(executed_pass1) == 1:
            return _ok_node_result(item)
        raise ConnectionRefusedError("[Errno 61] Connection refused to remote Ollama")

    cfg1 = BaselineCycleConfig(
        run_id="f19a-raised-abort",
        candidate_profile="qwen38-27b",
        runs_dir=tmp_path / "runs",
        tests_dir=TESTS_DIR,
        prompts_dir=PROMPTS_DIR,
        stand_reports_dir=STAND_REPORTS_DIR,
        phase="infer",
        planned_repeats=1,
        repeat_list=(1,),
        stages=("node_isolate",),
        test_ids=tids,
        include_chains=False,
        stand_config=StandExecutionConfig(stand_mode="live", export_bundles=False),
    )
    with pytest.raises(InfrastructureOutageError) as exc_info:
        await BaselineCycleOrchestrator(cfg1, item_executor=_exec_outage).arun()

    assert exc_info.value.consecutive_failures == 2
    assert exc_info.value.threshold == 2
    assert len(executed_pass1) == 3  # unit 4 was NEVER attempted

    manifest_before = json.loads((cfg1.run_dir / "manifest.json").read_text(encoding="utf-8"))
    obs_after_abort = [
        json.loads(line)
        for line in (cfg1.run_dir / "observations.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert [r["test_id"] for r in obs_after_abort] == [tids[0]]

    # Resume once infrastructure recovers -> ONLY units 2, 3, 4 execute; manifest hashes 100% preserved!
    executed_pass2: list[str] = []

    async def _exec_healthy(
        item: BaselineExecutionItem,
        build_id: RunBuildIdentity,
        prompts: Mapping[str, str],
        prompt_hashes: Mapping[str, str],
    ) -> dict[str, Any]:
        _ = (build_id, prompts, prompt_hashes)
        executed_pass2.append(item.test_id)
        return _ok_node_result(item)

    cfg2 = BaselineCycleConfig(
        run_id=cfg1.run_id,
        candidate_profile=cfg1.candidate_profile,
        runs_dir=cfg1.runs_dir,
        tests_dir=TESTS_DIR,
        prompts_dir=PROMPTS_DIR,
        stand_reports_dir=STAND_REPORTS_DIR,
        phase="infer",
        resume=True,
        planned_repeats=1,
        repeat_list=(1,),
        stages=("node_isolate",),
        test_ids=tids,
        include_chains=False,
    )
    res2 = await BaselineCycleOrchestrator(cfg2, item_executor=_exec_healthy).arun()
    assert executed_pass2 == list(tids[1:])
    assert len(res2["skipped_on_resume"]) == 1

    manifest_after = json.loads((cfg1.run_dir / "manifest.json").read_text(encoding="utf-8"))
    assert manifest_after["dataset_hash"] == manifest_before["dataset_hash"]
    assert manifest_after["role_prompt_hashes"] == manifest_before["role_prompt_hashes"]
    assert manifest_after["repeat_schedule_hash"] == manifest_before["repeat_schedule_hash"]
    assert manifest_after["model"] == manifest_before["model"]


# ---------------------------------------------------------------------------
# Deliverable 2: E-F19b — Capture add_initial / work_initial / wait_prompt
# Snapshots on E2E & Chains and Replay Strictly Offline
# ---------------------------------------------------------------------------


def _submit_srv1c() -> tuple[str, dict[str, Any]]:
    return (
        "submit",
        {
            "full-desc": (
                "Сервер 1С: Бухгалтерия и ЗУП на PostgreSQL, около 12 пользователей, подрядчик «1С-Партнёр», "
                "Apache публикует данные для обмена с сайтом, ночные дампы pg_dump."
            ),
            "tags": ["host", "web", "unsupported:1c", "unsupported:db"],
            "tags-full-desc": {
                "host": "Ubuntu 22.04.4 LTS, 2 vCPU, 4 GiB RAM, диск 40 GiB, cron 02:00 pg_dump.",
                "web": "Apache на порту 8080 публикует обмен с сайтом.",
                "unsupported:1c": "Признаки платформы 1С:Предприятие (вне минимума).",
                "unsupported:db": "PostgreSQL 16 (вне минимума).",
            },
        },
    )


def _card_srv1c(name: str = "srv-1c", short_desc: str | None = None) -> tuple[str, dict[str, Any]]:
    return (
        "confirmation",
        {
            "server-name": name,
            "short-desc": short_desc
            or "Сервер 1С: Бухгалтерия и ЗУП на PostgreSQL, обмен с сайтом и ночной бэкап",
            "tags-short-desc": {
                "host": "Ubuntu 22.04, 2 vCPU, 4 ГБ, бэкап в 02:00",
                "web": "Apache на порту 8080 для обмена с сайтом",
                "unsupported:1c": "Платформа 1С (вне минимума)",
                "unsupported:db": "PostgreSQL (вне минимума)",
            },
        },
    )


@pytest.mark.asyncio
async def test_f19b_e2e_and_chains_exported_bundles_replay_strict_offline(
    tmp_path: Path,
    httpx_mock: HTTPXMock,
) -> None:
    """E-F19b: Fresh ``working_e2e``, ``add_server_e2e`` (card & confirm+probe), and ``chains`` (work, multi-prompt, add->work) bundles replay strictly offline."""
    selected_ids = (
        "init/e2e/1c-site/01-no-question",
        "init/e2e/rewrite-short-desc/03-confirm-after-remarks-probe",
        "main/e2e/access-lost/01-ssh-refused",
        "main/e2e/info/05-disk-usage-1c",
        "chain/01",
        "chain/04",
        "chain/05",
    )

    def _client_factory(item: BaselineExecutionItem, build_id: RunBuildIdentity) -> ScriptedAttemptClient:
        _ = build_id
        if item.test_id == "init/e2e/1c-site/01-no-question":
            seq = [("insp.hardware", {}), _submit_srv1c(), _card_srv1c()]
        elif item.test_id == "init/e2e/rewrite-short-desc/03-confirm-after-remarks-probe":
            seq = [
                ("insp.hardware", {}),
                _submit_srv1c(),
                _card_srv1c("srv-1c"),
                _card_srv1c("1С бухгалтерии", "Основной сервер бухгалтерии и кадров на 1С и PostgreSQL"),
                ("delegate", {"server-name": "1С бухгалтерии", "prompt": "Проверь свободное место на томах"}),
                (
                    "host.volumes_usage",
                    {"window": {"start": "2026-10-12T07:00:00Z", "end": "2026-10-27T07:00:00Z"}},
                ),
                ("answer", {"text": "На томе /var/lib/postgresql свободно 38 ГБ (занято 81 % из 200 ГБ)."}),
                (
                    "answer-user",
                    {
                        "text": (
                            "На сервере «1С бухгалтерии» (10.0.1.12) на /var/lib/postgresql свободно 38 ГБ "
                            "(занято 81 % из 200 ГБ)."
                        )
                    },
                ),
            ]
        elif item.test_id == "main/e2e/access-lost/01-ssh-refused":
            seq = [
                ("delegate", {"server-name": "srv-1c", "prompt": "Посмотри заполненность дисков на srv-1c"}),
                (
                    "ask-user",
                    {
                        "question": (
                            "Не удалось подключиться к srv-1c (10.0.1.12) по SSH. "
                            "Проверьте доступ и подскажите, повторить ли попытку."
                        )
                    },
                ),
            ]
        elif item.test_id == "main/e2e/info/05-disk-usage-1c":
            seq = [
                ("delegate", {"server-name": "srv-1c", "prompt": "Проверь заполненность дисков и свободное место"}),
                (
                    "host.volumes_usage",
                    {"window": {"start": "2026-10-12T07:00:00Z", "end": "2026-10-27T07:00:00Z"}},
                ),
                ("answer", {"text": "На srv-1c: /var/lib/postgresql занято 81 %, свободно 38 ГБ."}),
                (
                    "answer-user",
                    {"text": "На сервере srv-1c (10.0.1.12) том /var/lib/postgresql занят на 81 % (свободно 38 ГБ)."},
                ),
            ]
        elif item.test_id == "chain/01":
            seq = [
                ("ask-user", {"question": "Уточните, какой сервер бухгалтерии проверить: srv-1c или acc-01?"}),
                ("delegate", {"server-name": "srv-1c", "prompt": "Проверь свободное место на томах"}),
                (
                    "host.volumes_usage",
                    {"window": {"start": "2026-10-13T10:00:00Z", "end": "2026-10-27T10:00:00Z"}},
                ),
                ("answer", {"text": "На srv-1c на томе /var/lib/postgresql свободно 38 ГБ (81 % из 200 ГБ)."}),
                (
                    "answer-user",
                    {"text": "На сервере srv-1c (10.0.1.12) свободно 38 ГБ на /var/lib/postgresql (занято 81 %)."},
                ),
            ]
        elif item.test_id == "chain/04":
            seq = [
                ("insp.hardware", {}),
                ("ask-user", {"question": "Каталог /backup отсутствует, дампы в /mnt/nas/pg. Это сетевой NAS?"}),
                _submit_srv1c(),
                _card_srv1c("srv-1c"),
                ("delegate", {"server-name": "srv-1c", "prompt": "Проверь наличие свежего бэкапа в /mnt/nas/pg"}),
                ("host.backup_files", {}),
                ("answer", {"text": "В /mnt/nas/pg найден свежий дамп base.dump."}),
                (
                    "answer-user",
                    {"text": "На сервере srv-1c (10.0.1.12) в /mnt/nas/pg есть свежий ночной бэкап."},
                ),
            ]
        elif item.test_id == "chain/05":
            seq = [
                ("delegate", {"server-name": "srv-1c", "prompt": "Проверь загрузку CPU за последние сутки"}),
                (
                    "host.load_profile",
                    {
                        "resource": "cpu",
                        "window": {"start": "2026-10-26T10:00:00Z", "end": "2026-10-27T10:00:00Z"},
                        "step": "hour",
                    },
                ),
                ("answer", {"text": "На srv-1c за сутки CPU держался около 35-48 % без пиков выше 80 %."}),
                ("answer-user", {"text": "На сервере srv-1c (10.0.1.12) за сутки загрузка CPU в пределах 35–48 %."}),
                ("delegate", {"server-name": "web-01", "prompt": "Проверь загрузку CPU за последнюю неделю"}),
                (
                    "host.load_profile",
                    {
                        "resource": "cpu",
                        "window": {"start": "2026-10-20T10:00:00Z", "end": "2026-10-27T10:00:00Z"},
                        "step": "day",
                    },
                ),
                ("answer", {"text": "На web-01 за неделю CPU стабильно в диапазоне 18-32 %."}),
                ("answer-user", {"text": "На сервере сайта web-01 (10.0.1.11) за неделю загрузка CPU 18–32 %."}),
            ]
        else:
            raise AssertionError(f"Unexpected test_id={item.test_id!r}")
        return _make_scripted_client(seq, seed=item.seed, fixture_ref=f"f19b:{item.test_id}:{item.variant}")

    runs_dir = tmp_path / "runs"
    run_id = "f19b-strict-e2e-chains"
    bundles_root = runs_dir / run_id / "bundles"
    stand_cfg = StandExecutionConfig(
        stand_mode="virtual",
        context_gate_mode="permissive",
        work_root=tmp_path / "sandbox_work",
        bundle_export_root=bundles_root,
        export_bundles=True,
        is_scripted_model=False,
    )
    stage_exec = build_baseline_stage_executor(
        profile="qwen38-27b",
        tests_dir=TESTS_DIR,
        stand_config=stand_cfg,
        attempt_client_factory=_client_factory,
        context_gate=PermissiveContextGate(),
        gpu_sampler=StaticFakeGpuSampler(active_gpu_time_ns=1_000_000_000),
        run_id=run_id,
    )

    cfg = BaselineCycleConfig(
        run_id=run_id,
        candidate_profile="qwen38-27b",
        runs_dir=runs_dir,
        tests_dir=TESTS_DIR,
        prompts_dir=PROMPTS_DIR,
        stand_reports_dir=STAND_REPORTS_DIR,
        phase="infer",
        planned_repeats=1,
        repeat_list=(1,),
        stages=("add_server_e2e", "working_e2e", "chains"),
        test_ids=selected_ids,
        include_chains=True,
        stand_config=stand_cfg,
    )
    await BaselineCycleOrchestrator(
        cfg,
        item_executor=stage_exec,
        gpu_sampler=StaticFakeGpuSampler(active_gpu_time_ns=1_000_000_000),
    ).arun()

    obs_records = [
        json.loads(line)
        for line in (cfg.run_dir / "observations.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    # Keep srv-1c variant of 01-no-question and A variant of 01-ssh-refused plus all other selected units
    target_recs = [
        r
        for r in obs_records
        if not (r["test_id"] == "init/e2e/1c-site/01-no-question" and r["variant"] != "srv-1c")
        and not (r["test_id"] == "main/e2e/access-lost/01-ssh-refused" and r["variant"] != "A")
    ]
    assert {r["test_id"] for r in target_recs} == set(selected_ids)

    replayed_trace_count = 0
    observed_snapshot_kinds: set[str] = set()

    for rec in target_recs:
        rel_path = rec["replay_bundle_path"]
        inv_sha = rec["replay_bundle_inventory_sha256"]
        bdir = cfg.run_dir / rel_path
        assert bdir.is_dir(), f"Missing exported bundle for {rec['test_id']}: {bdir}"

        snaps = json.loads((bdir / "state_snapshots.json").read_text(encoding="utf-8"))
        assert_no_secrets(snaps, path=f"$.{rec['test_id']}.state_snapshots")
        snap_kinds = {s.get("kind") for s in snaps}
        observed_snapshot_kinds.update(k for k in snap_kinds if isinstance(k, str))

        manifest = json.loads((bdir / "manifest.json").read_text(encoding="utf-8"))
        trace_ids = manifest["trace_ids"]
        assert len(trace_ids) >= 1

        if rec["test_id"] == "chain/05":
            # Multi-prompt work chain MUST capture BOTH work_initial (Request 1) and wait_prompt (Request 2)!
            assert len(trace_ids) == 2
            assert {"work_initial", "wait_prompt"}.issubset(snap_kinds)
        elif rec["test_id"] in (
            "chain/04",
            "init/e2e/rewrite-short-desc/03-confirm-after-remarks-probe",
        ):
            # Add + post-confirm work probe MUST capture BOTH add_initial AND work_initial!
            assert len(trace_ids) == 2
            assert {"add_initial", "work_initial"}.issubset(snap_kinds)
        elif rec["test_id"] == "init/e2e/1c-site/01-no-question":
            assert "add_initial" in snap_kinds
        else:
            assert "work_initial" in snap_kinds

        # Replay EVERY single trace in the exported bundle strictly offline with socket blocked & 0 HTTP!
        for tid in trace_ids:
            guard = ReplayIsolationGuard()
            pytest_socket.disable_socket(allow_unix_socket=True)
            try:
                report = await areplay_trace_strict(
                    bdir,
                    trace_id=tid,
                    expected_inventory_sha256=inv_sha,
                    isolation_guard=guard,
                )
            finally:
                pytest_socket.enable_socket()

            assert report.status == "matched", (
                f"Replay failed for {rec['test_id']}[{rec['variant']}] trace={tid}: {report.to_dict()}"
            )
            assert report.full_replay_verified is True
            assert report.isolation is not None and report.isolation["isolated"] is True
            assert report.immutability is not None and report.immutability["unchanged"] is True
            assert len(httpx_mock.get_requests()) == 0
            replayed_trace_count += 1

    assert observed_snapshot_kinds.issuperset({"add_initial", "work_initial", "wait_prompt"})
    assert replayed_trace_count >= 10
