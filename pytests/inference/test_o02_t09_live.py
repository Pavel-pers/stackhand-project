"""Deterministic offline tests & persisted-artifact gates for Wave I-12 O-02-T09 live TTFT verification."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

import stackhand.inference.stand.o02_t09_live as o02_t09_mod
from stackhand.inference import (
    OLLAMA_TARGET_VERSION,
    QWEN38_27B_PROFILE,
    ContextBudgetGate,
    default_repo_root,
)
from stackhand.inference.baseline import I12_E19_A10_README_MARKER, I12_README_MARKER
from stackhand.inference.stand._artifacts import assert_artifact_clean
from stackhand.inference.stand._common import DEFAULT_STAND_REPORTS_DIR
from stackhand.inference.stand.i11_runner import I11_README_MARKER
from stackhand.inference.stand.o02_t09_live import (
    DEFAULT_O02_T09_JSON_FILENAME,
    DEFAULT_O02_T09_MD_FILENAME,
    EXPECTED_QWEN38_TAG_DIGEST,
    FAULT_INCOMPATIBLE_CLOCK,
    FAULT_INJECTION_SPECS,
    FAULT_MISMATCHED_ATTEMPT_ID,
    FOUR_ROLE_KEYS,
    O02_T09_README_END_MARKER,
    O02_T09_README_MARKER,
    O02T09LiveConfig,
    TtftFaultInjectingTransport,
    WireCaptureTransport,
    _build_arg_parser,
    collect_forbidden_public_ips,
    extract_tool_call_arg_type_map,
    render_o02_t09_markdown_report,
    render_o02_t09_readme_section,
    run_o02_t09_live_verification,
    verify_phoenix_spans_with_retry,
    verify_stand_identity_and_vram,
    write_o02_t09_artifacts,
)
from stackhand.inference.stand.o02_t09_live import main as o02_t09_main
from stackhand.inference.stand.stand_check import I5_STAND_CHECK_README_MARKER
from stackhand.inference.types import (
    DEFAULT_TTFT_MEASURER,
    EXPECTED_TTFT_CLOCK,
    STACKHAND_ATTEMPT_ID_HEADER,
    STACKHAND_TTFT_CLOCK_HEADER,
    STACKHAND_TTFT_FIRST_TOKEN_HEADER,
    STACKHAND_TTFT_MEASURER_HEADER,
    STACKHAND_TTFT_START_HEADER,
)
from stackhand.observability.redaction import SecretLeakageError

REPO_ROOT = default_repo_root()
STAND_REPORTS_DIR = REPO_ROOT / DEFAULT_STAND_REPORTS_DIR


def _build_offline_ollama_and_phoenix_mocks(
    *,
    leak_control_header: bool = False,
    substitute_prompt_eval_as_ttft: bool = False,
    seed: int = 42,
) -> tuple[Any, Any, Any]:
    """Build deterministic offline MockTransports for Ollama 0.40.21 + Phoenix 22.3.0 and fake clock."""
    gate = ContextBudgetGate(QWEN38_27B_PROFILE, repo_root=REPO_ROOT)
    model_cfg = QWEN38_27B_PROFILE.to_model_config(seed=seed)

    # Pre-compute expected local input tokens for each canonical role POST body.
    from stackhand.agents.acceptance import build_i10_four_role_reference_inputs

    bundle = build_i10_four_role_reference_inputs(
        config=model_cfg,
        context_gate=gate,
        seed=seed,
    )
    tokens_by_sha: dict[str, tuple[str, int]] = {}
    for ref in (bundle.orchestrator, bundle.local_agent, bundle.inspector, bundle.curator):
        assert ref.budget_result is not None
        tokens_by_sha[ref.prepared_sha256] = (ref.key, ref.budget_result.input_tokens)

    role_tool_calls: dict[str, list[dict[str, Any]]] = {
        "orchestrator": [
            {
                "id": "call-orch-1",
                "function": {
                    "name": "delegate",
                    "arguments": {
                        "server-name": "web-01",
                        "prompt": "Проверь текущую нагрузку на web-01.",
                    },
                },
            }
        ],
        "local_agent": [
            {
                "id": "call-local-1",
                "function": {
                    "name": "host.load_peaks",
                    "arguments": {
                        "window": {
                            "start": "2026-12-06T00:00:00+03:00",
                            "end": "2026-12-07T00:00:00+03:00",
                        },
                        "threshold_pct": 80,
                    },
                },
            }
        ],
        "inspector": [
            {
                "id": "call-insp-1",
                "function": {
                    "name": "insp.os_release",
                    "arguments": {},
                },
            }
        ],
        "curator": [
            {
                "id": "call-cur-1",
                "function": {
                    "name": "show-card",
                    "arguments": {
                        "server-name": "db-buh-01",
                        "short-desc": "Сервер PostgreSQL бухгалтерии",
                        "tags": ["host", "unsupported:db"],
                        "tags-short-desc": {
                            "host": "Ubuntu 22.04 LTS, 2 vCPU, 8 ГБ RAM",
                            "unsupported:db": "PostgreSQL 15 вне обслуживания",
                        },
                    },
                },
            }
        ],
    }

    call_idx = [0]
    clock_state = [10_000_000_000]

    def _clock_ns() -> int:
        # Advance by 500ms on every read so elapsed_ns is always 500_000_000 >= ttft_ns (180_000_000).
        clock_state[0] += 500_000_000
        return clock_state[0]

    def _ollama_handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET" and request.url.path == "/api/version":
            return httpx.Response(200, json={"version": OLLAMA_TARGET_VERSION})
        if request.method == "GET" and request.url.path == "/api/tags":
            return httpx.Response(
                200,
                json={
                    "models": [
                        {
                            "name": QWEN38_27B_PROFILE.model_tag,
                            "model": QWEN38_27B_PROFILE.model_tag,
                            "size": 28_595_758_569,
                            "digest": EXPECTED_QWEN38_TAG_DIGEST,
                            "details": {"runner": "llamacpp", "quantization_level": "Q8_0"},
                        }
                    ]
                },
            )
        if request.method == "GET" and request.url.path == "/api/ps":
            return httpx.Response(
                200,
                json={
                    "models": [
                        {
                            "name": QWEN38_27B_PROFILE.model_tag,
                            "model": QWEN38_27B_PROFILE.model_tag,
                            "digest": EXPECTED_QWEN38_TAG_DIGEST,
                            "size": 31_912_288_583,
                            "size_vram": 31_912_288_583,
                            "context_length": 65536,
                            "expires_at": "2026-12-18T18:30:00Z",
                        }
                    ]
                },
            )
        if request.method == "POST" and request.url.path == "/api/chat":
            call_idx[0] += 1
            body = request.read()
            import hashlib

            body_sha = hashlib.sha256(body).hexdigest()
            role_key, input_toks = tokens_by_sha[body_sha]
            sent_aid = request.headers.get(STACKHAND_ATTEMPT_ID_HEADER)

            prompt_eval_dur = 210_000_000 + call_idx[0] * 1_000_000
            eval_dur = 190_000_000
            total_dur = prompt_eval_dur + eval_dur + 5_000_000
            ttft_delta = prompt_eval_dur if substitute_prompt_eval_as_ttft else 180_000_000

            payload = {
                "model": QWEN38_27B_PROFILE.model_tag,
                "created_at": "2026-12-18T18:00:00Z",
                "done": True,
                "done_reason": "stop",
                "prompt_eval_count": input_toks,
                "eval_count": 42 + len(role_key),
                "load_duration": 2_000_000,
                "prompt_eval_duration": prompt_eval_dur,
                "eval_duration": eval_dur,
                "total_duration": total_dur,
                "message": {
                    "role": "assistant",
                    "content": "",
                    "thinking": f"Synthetic offline thinking for {role_key} (must never appear in report).",
                    "tool_calls": role_tool_calls[role_key],
                },
            }

            headers: dict[str, str] = {}
            if sent_aid is not None:
                start_mark = 7_000_000_000_000 + call_idx[0] * 1_000_000_000
                headers = {
                    STACKHAND_ATTEMPT_ID_HEADER: sent_aid,
                    STACKHAND_TTFT_START_HEADER: str(start_mark),
                    STACKHAND_TTFT_FIRST_TOKEN_HEADER: str(start_mark + ttft_delta),
                    STACKHAND_TTFT_CLOCK_HEADER: EXPECTED_TTFT_CLOCK,
                    STACKHAND_TTFT_MEASURER_HEADER: DEFAULT_TTFT_MEASURER,
                }
            elif leak_control_header:
                headers = {STACKHAND_TTFT_CLOCK_HEADER: EXPECTED_TTFT_CLOCK}

            return httpx.Response(200, json=payload, headers=headers)

        return httpx.Response(404, json={"error": f"unexpected {request.method} {request.url.path}"})

    def _phoenix_handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET" and request.url.path == "/healthz":
            return httpx.Response(
                200,
                text="OK",
                headers={"x-phoenix-server-version": "22.3.0"},
            )
        return httpx.Response(404)

    return (
        lambda: httpx.MockTransport(_ollama_handler),
        lambda: httpx.MockTransport(_phoenix_handler),
        _clock_ns,
    )


def test_extract_tool_call_arg_type_map_never_leaks_values() -> None:
    """Argument type extraction records exact JSON types (bool != int) and drops all raw private text."""
    raw_calls = [
        {
            "id": "c-1",
            "function": {
                "name": "host.load_profile",
                "arguments": {
                    "window": {"start": "SECRET_PRIVATE_START", "end": "SECRET_PRIVATE_END"},
                    "resources": ["cpu", "mem"],
                    "limit": 10,
                    "ratio": 0.75,
                    "strict": True,
                    "note": "PRIVATE_USER_TEXT_999",
                    "optional": None,
                },
            },
        }
    ]
    extracted = extract_tool_call_arg_type_map(raw_calls)
    assert extracted == [
        {
            "name": "host.load_profile",
            "arguments_type": "dict",
            "arg_types": {
                "window": "dict",
                "resources": "list",
                "limit": "int",
                "ratio": "float",
                "strict": "bool",
                "note": "str",
                "optional": "null",
            },
        }
    ]
    dumped = json.dumps(extracted)
    assert "SECRET_PRIVATE_START" not in dumped
    assert "PRIVATE_USER_TEXT_999" not in dumped


async def test_fault_injecting_transport_preserves_body_and_mutates_single_header() -> None:
    """TtftFaultInjectingTransport captures real upstream 5-header TTFT and mutates only target header."""
    for spec in FAULT_INJECTION_SPECS:
        def _upstream(request: httpx.Request) -> httpx.Response:
            aid = request.headers[STACKHAND_ATTEMPT_ID_HEADER]
            return httpx.Response(
                200,
                json={"ok": True, "echo": aid},
                headers={
                    STACKHAND_ATTEMPT_ID_HEADER: aid,
                    STACKHAND_TTFT_START_HEADER: "1000000",
                    STACKHAND_TTFT_FIRST_TOKEN_HEADER: "1250000",
                    STACKHAND_TTFT_CLOCK_HEADER: EXPECTED_TTFT_CLOCK,
                    STACKHAND_TTFT_MEASURER_HEADER: DEFAULT_TTFT_MEASURER,
                },
            )

        wrapper = TtftFaultInjectingTransport(httpx.MockTransport(_upstream), spec)
        async with httpx.AsyncClient(
            base_url="http://127.0.0.1:11434",
            transport=wrapper,
            trust_env=False,
        ) as client:
            resp = await client.post(
                "/api/chat",
                content=b'{"stream":false}',
                headers={STACKHAND_ATTEMPT_ID_HEADER: "att-1234567890abcdef1234567890abcdef"},
            )
            assert resp.status_code == 200
            assert resp.json()["ok"] is True

        assert len(wrapper.observations) == 1
        obs = wrapper.observations[0]
        assert obs.upstream_http_status == 200
        assert obs.upstream_had_all_5_ttft_headers is True
        assert obs.upstream_ttft_ns == 250_000
        target_key = spec.target_header.lower()
        if spec.action == "strip":
            assert target_key not in obs.mutated_stackhand_headers
        else:
            assert obs.mutated_stackhand_headers[target_key] == [spec.replacement]


async def test_o02_t09_live_runner_offline_full_flow_and_parity(tmp_path: Path) -> None:
    """Full offline O-02-T09 run passes 4/4 roles, 4/4 fault modes, SQLite round-trip & OTel spans."""
    ollama_factory, phoenix_factory, fake_clock = _build_offline_ollama_and_phoenix_mocks()
    exporter = InMemorySpanExporter()
    cfg = O02T09LiveConfig(
        seed=42,
        tracing_enabled=True,
        phoenix_otlp_endpoint="http://127.0.0.1:6006/v1/traces",
        output_dir=tmp_path,
        repo_root=REPO_ROOT,
    )

    report = await run_o02_t09_live_verification(
        cfg,
        ollama_transport_factory=ollama_factory,
        phoenix_transport_factory=phoenix_factory,
        span_exporter=exporter,
        clock_ns=fake_clock,
        forbidden_public_ips=(),
    )

    assert report["overall_passed"] is True
    assert report["phase"] == "I-12"
    assert report["task_id"] == "O-02-T09"
    assert report["stand_identity"]["passed"] is True
    assert report["stand_identity"]["ollama_version"] == OLLAMA_TARGET_VERSION
    assert report["stand_identity"]["runtime_tag_digest"] == EXPECTED_QWEN38_TAG_DIGEST
    assert report["stand_identity"]["ollama_ps_verified"]["full_vram_fit"] is True
    assert report["stand_identity"]["ollama_ps_verified"]["context_length"] == 65536
    assert report["stand_identity"]["phoenix_health"]["server_version"] == "22.3.0"

    assert report["summary"]["roles_passed"] == 4
    assert report["summary"]["fault_cases_passed"] == 4
    assert report["summary"]["phoenix_spans_indexed"] == 4
    assert report["summary"]["phoenix_passed"] is True

    for role_key in FOUR_ROLE_KEYS:
        r = report["roles"][role_key]
        assert r["passed"] is True
        assert r["phoenix_span_indexed"] is True
        c = r["control"]
        i = r["instrumented"]
        assert c["http_status"] == 200
        assert c["attempt_count"] == 1
        assert c["zero_ttft_header_leak"] is True
        assert c["emitted_stackhand_headers"] == {}
        assert i["http_status"] == 200
        assert i["attempt_count"] == 1
        assert i["request_body_sha256"] == c["request_body_sha256"]
        assert i["attempt_id_in_body"] is False
        assert i["prompt_eval_count"] == i["local_input_tokens"]
        assert i["ttft_ns"] == 180_000_000
        assert i["ttft_ns"] != i["prompt_eval_duration"]
        assert i["ttft_ns"] != i["total_duration"]
        assert i["ttft_clock"] == EXPECTED_TTFT_CLOCK
        assert i["ttft_measurer"] == DEFAULT_TTFT_MEASURER
        assert i["ttft_missing_reason"] is None
        assert i["sqlite_roundtrip"]["passed"] is True
        assert r["parity"]["required_parity_passed"] is True
        assert r["parity"]["output_comparison"]["tool_call_names_identical"] is True
        assert r["parity"]["output_comparison"]["tool_call_arg_type_map_identical"] is True

    expected_fault_reasons = {
        "fault_missing_first_token_mark": "missing_first_token_mark",
        "fault_missing_start_mark": "missing_start_mark",
        "fault_mismatched_attempt_id": "attempt_id_mismatch",
        "fault_incompatible_clock": "incompatible_clock",
    }
    for mode, expected_reason in expected_fault_reasons.items():
        f = report["fault_injection"][mode]
        assert f["passed"] is True
        assert f["upstream_had_all_5_ttft_headers"] is True
        assert f["http_status"] == 200
        assert f["ttft_ns"] is None
        assert f["ttft_missing_reason"] == expected_reason
        assert f["sqlite_persisted_ttft_ns"] is None
        assert f["sqlite_persisted_ttft_missing_reason"] == expected_reason
        assert f["prompt_eval_duration"] > 0
        assert f["total_duration"] > 0

    # Zero raw thinking text or private prompt strings leaked into JSON or Markdown!
    serialized = json.dumps(report, ensure_ascii=False)
    assert "Synthetic offline thinking" not in serialized
    assert "Проверь текущую нагрузку" not in serialized
    assert_artifact_clean(report, context="offline_report")

    md = render_o02_t09_markdown_report(report)
    assert "Synthetic offline thinking" not in md
    assert_artifact_clean(md, context="offline_md")

    readme_sec = render_o02_t09_readme_section(report)
    assert O02_T09_README_MARKER in readme_sec
    assert O02_T09_README_END_MARKER in readme_sec
    assert_artifact_clean(readme_sec, context="offline_readme_sec")


async def test_o02_t09_live_detects_control_header_leak_and_duration_substitution() -> None:
    """Contract assertions genuinely fail when Control leaks headers or TTFT substitutes durations."""
    # Case 1: Control leaks X-Stackhand-Ttft-Clock
    ollama_leak, phoenix_ok, clock_1 = _build_offline_ollama_and_phoenix_mocks(
        leak_control_header=True
    )
    report_leak = await run_o02_t09_live_verification(
        O02T09LiveConfig(tracing_enabled=False, repo_root=REPO_ROOT),
        ollama_transport_factory=ollama_leak,
        phoenix_transport_factory=phoenix_ok,
        clock_ns=clock_1,
        forbidden_public_ips=(),
    )
    assert report_leak["overall_passed"] is False
    assert report_leak["summary"]["roles_passed"] == 0
    assert report_leak["roles"]["orchestrator"]["control"]["zero_ttft_header_leak"] is False

    # Case 2: TTFT equals prompt_eval_duration (substitution violation)
    ollama_sub, phoenix_ok2, clock_2 = _build_offline_ollama_and_phoenix_mocks(
        substitute_prompt_eval_as_ttft=True
    )
    report_sub = await run_o02_t09_live_verification(
        O02T09LiveConfig(tracing_enabled=False, repo_root=REPO_ROOT),
        ollama_transport_factory=ollama_sub,
        phoenix_transport_factory=phoenix_ok2,
        clock_ns=clock_2,
        forbidden_public_ips=(),
    )
    assert report_sub["overall_passed"] is False
    assert (
        report_sub["roles"]["orchestrator"]["instrumented"]["checks"][
            "ttft_not_equal_prompt_eval_duration"
        ]
        is False
    )


def test_verify_phoenix_spans_with_retry_offline() -> None:
    """Bounded Phoenix polling retries until spans are indexed and stops immediately once found."""
    calls: list[int] = []
    sleeps: list[float] = []

    def _fake_query(
        endpoint: str,
        *,
        expected_trace_ids: Any,
        expected_span_ids: Any,
        timeout_s: float = 10.0,
    ) -> dict[str, Any]:
        calls.append(1)
        ready = len(calls) >= 2
        return {
            "phoenix_spans_endpoint": f"{endpoint}/spans",
            "phoenix_query_ok": True,
            "fetched_spans_scanned": 4 if ready else 0,
            "expected_trace_count": len(expected_trace_ids),
            "indexed_trace_count": len(expected_trace_ids) if ready else 0,
            "expected_span_count": len(expected_span_ids),
            "indexed_span_count": len(expected_span_ids) if ready else 0,
            "all_traces_indexed": ready,
            "all_spans_indexed": ready,
            "missing_trace_ids": [] if ready else list(expected_trace_ids),
            "error": None,
        }

    res = verify_phoenix_spans_with_retry(
        "http://127.0.0.1:6006/v1/traces",
        expected_trace_ids=["t1", "t2"],
        expected_span_ids=["s1", "s2"],
        poll_rounds=4,
        poll_delay_s=0.25,
        query_fn=_fake_query,
        sleep_fn=sleeps.append,
    )
    assert res["all_traces_indexed"] is True
    assert res["all_spans_indexed"] is True
    assert res["poll_rounds_used"] == 2
    assert sleeps == [0.25]


async def test_write_o02_t09_artifacts_idempotent_readme_and_leak_rejection(tmp_path: Path) -> None:
    """Artifact writer preserves all 4 earlier README sections byte-for-byte, stays idempotent & rejects leaks."""
    ollama_factory, phoenix_factory, fake_clock = _build_offline_ollama_and_phoenix_mocks()
    report = await run_o02_t09_live_verification(
        O02T09LiveConfig(tracing_enabled=True, repo_root=REPO_ROOT),
        ollama_transport_factory=ollama_factory,
        phoenix_transport_factory=phoenix_factory,
        span_exporter=InMemorySpanExporter(),
        clock_ns=fake_clock,
        forbidden_public_ips=(),
    )

    out_dir = tmp_path / "stand_reports"
    out_dir.mkdir()
    prior_readme = (
        f"{I5_STAND_CHECK_README_MARKER}\n\nKeep I5 verbatim.\n\n<!-- I5_STAND_CHECK_SECTION_END -->\n\n"
        f"{I11_README_MARKER}\n\nKeep I11 verbatim.\n\n<!-- I11_LIVE_PATHS_SECTION_END -->\n\n"
        f"{I12_README_MARKER}\n\nKeep I12 verbatim.\n\n<!-- I12_ADR008_SECTION_END -->\n\n"
        f"{I12_E19_A10_README_MARKER}\n\nKeep E19-A10 verbatim.\n\n<!-- I12_E19_A10_ADR008_SECTION_END -->\n"
    )
    readme_path = out_dir / "README.md"
    readme_path.write_text(prior_readme, encoding="utf-8")

    json_p, md_p, rm_p = write_o02_t09_artifacts(report, out_dir)
    assert json_p.name == DEFAULT_O02_T09_JSON_FILENAME
    assert md_p.name == DEFAULT_O02_T09_MD_FILENAME
    assert rm_p == readme_path
    first_readme = readme_path.read_text(encoding="utf-8")
    assert first_readme.startswith(prior_readme.strip())
    assert first_readme.count(O02_T09_README_MARKER) == 1
    assert first_readme.count(O02_T09_README_END_MARKER) == 1

    # Second write is 100% byte-identical and preserves all 4 prior sections.
    write_o02_t09_artifacts(report, out_dir)
    second_readme = readme_path.read_text(encoding="utf-8")
    assert second_readme == first_readme

    # Leak rejections prevent writing anything to disk (inputs built dynamically so source stays leak-free).
    ip_octets = (93, 184, 216, 34)
    synthetic_public_ip = ".".join(str(octet) for octet in ip_octets)
    bad_ip = dict(report, leak_field=synthetic_public_ip)
    with pytest.raises(ValueError, match="public IP"):
        write_o02_t09_artifacts(bad_ip, tmp_path / "bad_ip_out")
    assert not (tmp_path / "bad_ip_out" / DEFAULT_O02_T09_JSON_FILENAME).exists()

    personal_dir = "Us" + "ers"
    synthetic_personal_path = f"/{personal_dir}/alice/secret"
    bad_path = dict(report, leak_field=synthetic_personal_path)
    with pytest.raises(ValueError, match="personal filesystem path"):
        write_o02_t09_artifacts(bad_path, tmp_path / "bad_path_out")
    assert not (tmp_path / "bad_path_out" / DEFAULT_O02_T09_JSON_FILENAME).exists()

    pem_kind = "OPENSSH " + "PRIVATE KEY"
    synthetic_pem = f"-----BEGIN {pem_kind}-----\nabc\n-----END {pem_kind}-----"
    bad_pem = dict(report, leak_field=synthetic_pem)
    with pytest.raises((SecretLeakageError, ValueError)):
        write_o02_t09_artifacts(bad_pem, tmp_path / "bad_pem_out")
    assert not (tmp_path / "bad_pem_out" / DEFAULT_O02_T09_JSON_FILENAME).exists()


def test_o02_t09_exports_and_cli_offline(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Stand module exports work cleanly, CLI --help is leak-free, and main() runs offline via patch."""
    assert o02_t09_mod.O02_T09_README_MARKER == O02_T09_README_MARKER
    assert o02_t09_mod.FAULT_MISMATCHED_ATTEMPT_ID == FAULT_MISMATCHED_ATTEMPT_ID
    assert o02_t09_mod.FAULT_INCOMPATIBLE_CLOCK == FAULT_INCOMPATIBLE_CLOCK
    assert callable(o02_t09_mod.run_o02_t09_live_verification)
    assert issubclass(WireCaptureTransport, httpx.AsyncBaseTransport)

    help_text = _build_arg_parser().format_help()
    assert_artifact_clean(help_text, context="o02_t09_cli_help")

    ollama_factory, phoenix_factory, fake_clock = _build_offline_ollama_and_phoenix_mocks()

    async def _offline_run(cfg: O02T09LiveConfig, **_kwargs: Any) -> dict[str, Any]:
        return await run_o02_t09_live_verification(
            cfg,
            ollama_transport_factory=ollama_factory,
            phoenix_transport_factory=phoenix_factory,
            span_exporter=InMemorySpanExporter(),
            clock_ns=fake_clock,
            forbidden_public_ips=(),
        )

    monkeypatch.setattr(
        "stackhand.inference.stand.o02_t09_live.run_o02_t09_live_verification",
        _offline_run,
    )
    rc = o02_t09_main(["--output-dir", str(tmp_path), "--quiet"])
    assert rc == 0
    stdout_payload = json.loads(capsys.readouterr().out)
    assert stdout_payload["status"] == "ok"
    assert stdout_payload["overall_passed"] is True
    assert (tmp_path / DEFAULT_O02_T09_JSON_FILENAME).is_file()
    assert (tmp_path / DEFAULT_O02_T09_MD_FILENAME).is_file()
    assert (tmp_path / "README.md").is_file()


async def test_wire_capture_transport_records_sha256_headers_and_body_leak_flag() -> None:
    """WireCaptureTransport records wire SHA-256, X-Stackhand-* headers, and attempt_id body checks."""
    attempt_id = "att-abcdef0123456789abcdef0123456789"

    def _handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"ok": True},
            headers={
                STACKHAND_ATTEMPT_ID_HEADER: attempt_id,
                STACKHAND_TTFT_CLOCK_HEADER: EXPECTED_TTFT_CLOCK,
                "X-Other-Header": "ignored",
            },
        )

    capture = WireCaptureTransport(httpx.MockTransport(_handler))
    async with httpx.AsyncClient(
        base_url="http://127.0.0.1:11434",
        transport=capture,
        trust_env=False,
    ) as client:
        await client.post(
            "/api/chat",
            content=b'{"stream":false}',
            headers={STACKHAND_ATTEMPT_ID_HEADER: attempt_id},
        )
        await client.post(
            "/api/chat",
            content=f'{{"leaked":"{attempt_id}"}}'.encode(),
            headers={STACKHAND_ATTEMPT_ID_HEADER: attempt_id},
        )

    assert len(capture.exchanges) == 2
    assert capture.exchanges[0].attempt_id_in_body is False
    assert capture.exchanges[1].attempt_id_in_body is True
    assert capture.exchanges[0].request_body_sha256 != capture.exchanges[1].request_body_sha256
    assert set(capture.exchanges[0].response_stackhand_headers) == {
        STACKHAND_ATTEMPT_ID_HEADER.lower(),
        STACKHAND_TTFT_CLOCK_HEADER.lower(),
    }


async def test_stand_identity_mismatch_detection_and_legacy_stand_reports_untouched() -> None:
    """verify_stand_identity_and_vram catches version/digest drift; existing stand reports stay untouched."""
    def _bad_ollama(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/version":
            return httpx.Response(200, json={"version": "0.39.0"})
        if request.url.path == "/api/tags":
            return httpx.Response(
                200,
                json={"models": [{"name": QWEN38_27B_PROFILE.model_tag, "digest": "deadbeef"}]},
            )
        if request.url.path == "/api/ps":
            return httpx.Response(200, json={"models": []})
        return httpx.Response(404)

    ident = await verify_stand_identity_and_vram(
        O02T09LiveConfig(tracing_enabled=False, repo_root=REPO_ROOT),
        QWEN38_27B_PROFILE,
        ollama_transport_factory=lambda: httpx.MockTransport(_bad_ollama),
    )
    assert ident["ollama_version_match"] is False
    assert ident["tag_digest_match"] is False
    assert ident["ollama_ps_verified"] is None

    # All earlier stand reports and README sections remain intact and clean.
    forbidden_ips = collect_forbidden_public_ips(REPO_ROOT)
    readme_text = (STAND_REPORTS_DIR / "README.md").read_text(encoding="utf-8")
    assert_artifact_clean(readme_text, forbidden_public_ips=forbidden_ips, context="readme")
    for legacy_file in (
        "adr008_baseline_analysis.json",
        "adr008_baseline_analysis.md",
        "adr008_e19_a10_analysis.json",
        "adr008_e19_a10_analysis.md",
        "i11_live_paths.json",
        "qwen38-27b.json",
        "qwen36-35b-a3b.json",
        "qwen36-35b-a3b-r38.json",
        "stand_verification_report.json",
    ):
        assert (STAND_REPORTS_DIR / legacy_file).is_file(), f"Missing legacy report {legacy_file}"

    for marker in (
        I5_STAND_CHECK_README_MARKER,
        I11_README_MARKER,
        I12_README_MARKER,
        I12_E19_A10_README_MARKER,
    ):
        assert readme_text.count(marker) == 1, f"Expected marker {marker!r} once in README.md"


def test_persisted_o02_t09_live_ttft_reports_reconciled_and_sanitized() -> None:
    """Offline acceptance gate for persisted live 4-role O-02-T09 TTFT reports & README section."""
    json_path = STAND_REPORTS_DIR / DEFAULT_O02_T09_JSON_FILENAME
    md_path = STAND_REPORTS_DIR / DEFAULT_O02_T09_MD_FILENAME
    readme_path = STAND_REPORTS_DIR / "README.md"

    assert json_path.is_file(), f"Missing persisted JSON report: {json_path}"
    assert md_path.is_file(), f"Missing persisted Markdown report: {md_path}"
    assert readme_path.is_file(), f"Missing stand_reports README: {readme_path}"

    raw_json_text = json_path.read_text(encoding="utf-8")
    md_text = md_path.read_text(encoding="utf-8")
    readme_text = readme_path.read_text(encoding="utf-8")
    report: dict[str, Any] = json.loads(raw_json_text)

    # 1. README contains exactly 1 O-02-T09 block alongside all 4 preserved earlier sections.
    assert readme_text.count(O02_T09_README_MARKER) == 1
    assert readme_text.count(O02_T09_README_END_MARKER) == 1
    for marker in (
        I5_STAND_CHECK_README_MARKER,
        I11_README_MARKER,
        I12_README_MARKER,
        I12_E19_A10_README_MARKER,
    ):
        assert readme_text.count(marker) == 1, f"Expected legacy marker {marker!r} once in README.md"

    # 2. Top-level verdict, stand identity, 100% VRAM fit & Phoenix 22.3.0 health.
    assert report["schema_version"] == 1
    assert report["phase"] == "I-12"
    assert report["task_id"] == "O-02-T09"
    assert report["overall_passed"] is True

    ident = report["stand_identity"]
    assert ident["passed"] is True
    assert ident["ollama_version"] == OLLAMA_TARGET_VERSION
    assert ident["ollama_version_match"] is True
    assert ident["model_tag"] == QWEN38_27B_PROFILE.model_tag
    assert ident["runtime_tag_digest"] == EXPECTED_QWEN38_TAG_DIGEST
    assert ident["tag_digest_match"] is True

    ps = ident["ollama_ps_verified"]
    assert isinstance(ps, dict)
    assert ps["full_vram_fit"] is True
    assert ps["cpu_offload_bytes"] == 0
    assert ps["context_length"] == 65536
    assert type(ps["size_vram_bytes"]) is int and ps["size_vram_bytes"] > 0
    assert ps["size_vram_bytes"] == ps["size_bytes"]

    ph_health = ident["phoenix_health"]
    assert ph_health["checked"] is True
    assert ph_health["healthz_status"] == 200
    assert ph_health["server_version"] == "22.3.0"
    assert ph_health["healthy"] is True

    # 3. Aggregate summary counts.
    summary = report["summary"]
    assert summary["roles_total"] == 4
    assert summary["roles_passed"] == 4
    assert summary["fault_cases_total"] == 4
    assert summary["fault_cases_passed"] == 4
    assert summary["phoenix_spans_expected"] == 4
    assert summary["phoenix_spans_indexed"] == 4
    assert summary["phoenix_passed"] is True
    assert summary["sqlite_event_counts"] == {
        "model.finished": 8,
        "model.started": 8,
        "session.closed": 8,
        "session.opened": 8,
    }

    # 4. 4/4 roles passed with valid positive CLOCK_MONOTONIC TTFT & Control parity.
    for role_key in FOUR_ROLE_KEYS:
        r = report["roles"][role_key]
        assert r["passed"] is True
        assert r["phoenix_span_indexed"] is True

        c = r["control"]
        assert c["passed"] is True
        assert c["http_status"] == 200
        assert c["attempt_count"] == 1
        assert c["stream"] is False
        assert c["sent_attempt_id"] is None
        assert c["zero_ttft_header_leak"] is True
        assert c["emitted_stackhand_headers"] == {}
        assert c["prompt_eval_count"] == c["local_input_tokens"]
        assert c["token_drift"] == 0
        assert c["has_thinking"] is True
        assert c["tool_calls_count"] > 0
        assert c["invalid_tool_calls_count"] == 0

        i = r["instrumented"]
        assert i["passed"] is True
        assert i["http_status"] == 200
        assert i["attempt_count"] == 1
        assert i["stream"] is False
        assert i["request_body_sha256"] == c["request_body_sha256"]
        assert i["attempt_id_in_body"] is False
        assert isinstance(i["attempt_id"], str) and i["attempt_id"].startswith("att-")
        assert i["echoed_attempt_id"] == i["attempt_id"]
        assert i["local_input_tokens"] == c["local_input_tokens"]
        assert i["prompt_eval_count"] == i["local_input_tokens"]
        assert i["token_drift"] == 0

        start_ns = i["ttft_start_monotonic_ns"]
        first_ns = i["ttft_first_token_monotonic_ns"]
        ttft_ns = i["ttft_ns"]
        elapsed_ns = i["elapsed_ns"]
        assert type(start_ns) is int and start_ns > 0
        assert type(first_ns) is int and first_ns > start_ns
        assert type(ttft_ns) is int and ttft_ns > 0
        assert ttft_ns == first_ns - start_ns
        assert 0 < ttft_ns <= elapsed_ns
        assert ttft_ns != i["prompt_eval_duration"]
        assert ttft_ns != i["total_duration"]
        assert i["ttft_clock"] == EXPECTED_TTFT_CLOCK
        assert i["ttft_measurer"] == DEFAULT_TTFT_MEASURER
        assert i["ttft_missing_reason"] is None

        assert i["has_thinking"] is True
        assert i["tool_calls_count"] > 0
        assert i["invalid_tool_calls_count"] == 0
        assert i["raw_ollama_tool_calls_json_present"] is True
        assert i["sqlite_roundtrip"]["passed"] is True
        assert all(i["sqlite_roundtrip"]["checks"].values())
        assert isinstance(i["trace_id"], str) and len(i["trace_id"]) == 32
        assert isinstance(i["span_id"], str) and len(i["span_id"]) == 16

        parity = r["parity"]
        assert parity["required_parity_passed"] is True
        assert all(parity["required_checks"].values())
        assert parity["output_comparison"]["tool_call_names_identical"] is True
        assert parity["output_comparison"]["tool_call_arg_type_map_identical"] is True

    # 5. 4/4 live-intercepted negative fault-injection modes passed on real HTTP 200 responses.
    for spec in FAULT_INJECTION_SPECS:
        f = report["fault_injection"][spec.fault_mode]
        assert f["passed"] is True
        assert f["upstream_http_status"] == 200
        assert f["upstream_had_all_5_ttft_headers"] is True
        assert type(f["upstream_ttft_ns_before_fault"]) is int
        assert f["upstream_ttft_ns_before_fault"] > 0
        assert f["http_status"] == 200
        assert f["ttft_ns"] is None
        assert f["ttft_missing_reason"] == spec.expected_missing_reason
        assert type(f["prompt_eval_duration"]) is int and f["prompt_eval_duration"] > 0
        assert type(f["total_duration"]) is int and f["total_duration"] > 0
        assert f["sqlite_persisted_ttft_ns"] is None
        assert f["sqlite_persisted_ttft_missing_reason"] == spec.expected_missing_reason
        assert all(f["checks"].values())

    # 6. Phoenix 22.3.0 indexing reconciliation & deterministic Markdown rendering parity.
    ph = report["phoenix_verification"]
    assert ph["phoenix_query_ok"] is True
    assert ph["all_traces_indexed"] is True
    assert ph["all_spans_indexed"] is True
    assert ph["expected_trace_count"] == 4
    assert ph["indexed_trace_count"] == 4
    assert ph["expected_span_count"] == 4
    assert ph["indexed_span_count"] == 4
    assert ph["missing_trace_ids"] == []
    assert ph["passed"] is True

    assert render_o02_t09_markdown_report(report) == md_text
    assert render_o02_t09_readme_section(report).strip() in readme_text

    # 7. Zero-leak sanitization across JSON, Markdown, and README against all forbidden public IPs,
    #    global IPv4 literals, personal filesystem paths, secrets, and PEM private-key markers.
    forbidden_ips = collect_forbidden_public_ips(REPO_ROOT)
    assert_artifact_clean(
        report,
        forbidden_public_ips=forbidden_ips,
        context=DEFAULT_O02_T09_JSON_FILENAME,
    )
    assert_artifact_clean(
        raw_json_text,
        forbidden_public_ips=forbidden_ips,
        context=f"{DEFAULT_O02_T09_JSON_FILENAME}:raw",
    )
    assert_artifact_clean(
        md_text,
        forbidden_public_ips=forbidden_ips,
        context=DEFAULT_O02_T09_MD_FILENAME,
    )
    assert_artifact_clean(
        readme_text,
        forbidden_public_ips=forbidden_ips,
        context="stand_reports.README.md",
    )
