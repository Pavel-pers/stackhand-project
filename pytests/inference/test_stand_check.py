"""Phase I-5 deterministic CPU-only unit tests (ZERO live network calls, ZERO skips).

Covers every invariant (1–5) and every acceptance row (1–10) of `docs/plans/I/I-5-stand.md`
via `httpx.MockTransport` + `InMemorySpanExporter`, plus offline integrity verification of
the persisted `models/inference/stand_reports/` artifacts and Ollama 0.40.21 Go struct
serialization parity in `stackhand/inference/renderer.py`.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from stackhand.app.db import create_schema, create_sqlite_engine
from stackhand.app.journal import JournalStore, assert_no_secrets
from stackhand.app.telemetry import TelemetryRecorder
from stackhand.handles import CATALOG, available, get_handle
from stackhand.inference import (
    QWEN36_35B_A3B_PROFILE,
    QWEN36_35B_A3B_R38_PROFILE,
    QWEN38_27B_PROFILE,
    BuildProfile,
    ContextBudgetGate,
    OllamaAttempt,
    PreparedRequest,
    RunBuildIdentity,
    default_repo_root,
    render_prepared_request,
)
from stackhand.inference.renderer import format_tool_call_argument, get_renderer
from stackhand.inference.stand.stand_check import (
    CANON_PROMPT_RELPATHS,
    DEFAULT_STAND_REPORTS_DIR,
    LOCAL_AGENT_FIRST_TURN_ORIENTATION,
    LOCAL_AGENT_WORST_CASE_ORIENTATION,
    ORCH_DIAGNOSTIC_D1,
    ORCH_DIAGNOSTIC_D2,
    HostProbeResult,
    StandCheckConfig,
    extract_blob_sha256_from_modelfile,
    find_schema_ref_or_defs,
    load_canon_role_instruction,
    make_handle_catalog_adapter,
    merge_stand_report_with_existing,
    render_stand_report_markdown,
    run_stand_verification,
    verify_calibration_and_overflow,
    verify_i10_catalog_parity,
    verify_named_think_low,
    verify_native_russian_local_agent_chain,
    verify_orchestrator_thinking_retention,
    write_stand_reports,
)

QWEN38_DIGEST = "fc2c2411d9ff75b1c256321f77b6bbfd0a6048cb44fe19b2fba4d959d94d486b"
QWEN36_DIGEST = "1f00a0f1fdfef84a3b7d908077681ef7f2c15a9c19b1c6f262b1f36e6e951af1"
QWEN36_R38_DIGEST = "80ca873daa26fa4f20c6d93dfe39a5211de5ae52c4f0038a4045aa52ffa7e516"


# ---------------------------------------------------------------------------
# Deterministic Mock Ollama v0.40.21 Server Transport (Zero Live Network)
# ---------------------------------------------------------------------------


class MockOllamaStand:
    """In-process deterministic mock of Ollama 0.40.21 HTTP API over `httpx.MockTransport`."""

    def __init__(
        self,
        *,
        qwen38_digest: str = QWEN38_DIGEST,
        qwen36_digest: str = QWEN36_DIGEST,
        qwen36_r38_digest: str = QWEN36_R38_DIGEST,
        qwen36_think_low_http_status: int = 200,
        qwen36_offload_bytes: int = 0,
        omit_usage_on_chat: bool = False,
        corrupt_debug_render: bool = False,
        wrong_qwen38_blob_sha: str | None = None,
        stringify_first_turn_window: bool = False,
        stringify_log_errors_window: bool = False,
        plain_prose_native_turn2: bool = False,
        plain_prose_full_20: bool = False,
    ) -> None:
        self.qwen38_digest = qwen38_digest
        self.qwen36_digest = qwen36_digest
        self.qwen36_r38_digest = qwen36_r38_digest
        self.qwen36_think_low_http_status = qwen36_think_low_http_status
        self.qwen36_offload_bytes = qwen36_offload_bytes
        self.omit_usage_on_chat = omit_usage_on_chat
        self.corrupt_debug_render = corrupt_debug_render
        self.wrong_qwen38_blob_sha = wrong_qwen38_blob_sha
        self.stringify_first_turn_window = stringify_first_turn_window
        self.stringify_log_errors_window = stringify_log_errors_window
        self.plain_prose_native_turn2 = plain_prose_native_turn2
        self.plain_prose_full_20 = plain_prose_full_20

        self.active_model: str = QWEN38_27B_PROFILE.model_tag
        self.chat_requests: list[dict[str, Any]] = []
        self.non_debug_chat_requests: list[dict[str, Any]] = []
        self.active_inflight: int = 0
        self.max_concurrent_inflight: int = 0
        self._gates: dict[str, ContextBudgetGate] = {
            QWEN38_27B_PROFILE.model_tag: ContextBudgetGate(QWEN38_27B_PROFILE),
            QWEN36_35B_A3B_PROFILE.model_tag: ContextBudgetGate(QWEN36_35B_A3B_PROFILE),
            QWEN36_35B_A3B_R38_PROFILE.model_tag: ContextBudgetGate(QWEN36_35B_A3B_R38_PROFILE),
        }

    def make_transport(self) -> httpx.MockTransport:
        async def _handler(request: httpx.Request) -> httpx.Response:
            path = request.url.path
            if path == "/api/version":
                return httpx.Response(200, json={"version": "0.40.21"})
            if path == "/api/tags":
                return httpx.Response(
                    200,
                    json={
                        "models": [
                            {
                                "name": QWEN38_27B_PROFILE.model_tag,
                                "model": QWEN38_27B_PROFILE.model_tag,
                                "size": QWEN38_27B_PROFILE.gguf_size_bytes,
                                "digest": self.qwen38_digest,
                                "capabilities": ["completion", "tools", "thinking"],
                            },
                            {
                                "name": QWEN36_35B_A3B_PROFILE.model_tag,
                                "model": QWEN36_35B_A3B_PROFILE.model_tag,
                                "size": QWEN36_35B_A3B_PROFILE.gguf_size_bytes,
                                "digest": self.qwen36_digest,
                                "capabilities": ["completion", "tools", "thinking"],
                            },
                            {
                                "name": QWEN36_35B_A3B_R38_PROFILE.model_tag,
                                "model": QWEN36_35B_A3B_R38_PROFILE.model_tag,
                                "size": QWEN36_35B_A3B_R38_PROFILE.gguf_size_bytes,
                                "digest": self.qwen36_r38_digest,
                                "capabilities": ["completion", "tools", "thinking"],
                            },
                        ]
                    },
                )
            if path == "/api/show":
                body = json.loads(request.content.decode("utf-8"))
                model = body.get("model")
                if model == QWEN38_27B_PROFILE.model_tag:
                    blob = self.wrong_qwen38_blob_sha or QWEN38_27B_PROFILE.expected_gguf_sha256
                    return httpx.Response(
                        200,
                        json={
                            "thinking": {
                                "values": [False, "low", "medium", "xhigh"],
                                "default": "medium",
                            },
                            "modelfile": (
                                f"FROM /mnt/storage/ollama/blobs/sha256-{blob}\n"
                                "RENDERER qwen3.8\nPARSER qwen3.5\n"
                                "PARAMETER num_ctx 65536\nPARAMETER num_predict 8192\n"
                                "PARAMETER temperature 1\nPARAMETER top_p 0.95\nPARAMETER top_k 20\n"
                            ),
                            "parameters": "num_ctx 65536\nnum_predict 8192\ntemperature 1\ntop_k 20\ntop_p 0.95",
                            "template": "{{ .Prompt }}",
                            "renderer": "qwen3.8",
                            "parser": "qwen3.5",
                            "template_source": "renderer_parser",
                            "capabilities": ["completion", "tools", "thinking"],
                            "serving_context_length": 65536,
                        },
                    )
                if model == QWEN36_35B_A3B_PROFILE.model_tag:
                    blob = QWEN36_35B_A3B_PROFILE.expected_gguf_sha256
                    return httpx.Response(
                        200,
                        json={
                            "thinking": {"values": [False, True], "default": True},
                            "modelfile": (
                                f"FROM /mnt/storage/ollama/blobs/sha256-{blob}\n"
                                "RENDERER qwen3.5\nPARSER qwen3.5\n"
                                "PARAMETER num_ctx 65536\nPARAMETER num_predict 8192\n"
                                "PARAMETER temperature 1\nPARAMETER top_p 0.95\nPARAMETER top_k 20\n"
                            ),
                            "parameters": "num_ctx 65536\nnum_predict 8192\ntemperature 1\ntop_k 20\ntop_p 0.95",
                            "template": "{{ .Prompt }}",
                            "renderer": "qwen3.5",
                            "parser": "qwen3.5",
                            "template_source": "renderer_parser",
                            "capabilities": ["completion", "tools", "thinking"],
                            "serving_context_length": 65536,
                        },
                    )
                if model == QWEN36_35B_A3B_R38_PROFILE.model_tag:
                    blob = QWEN36_35B_A3B_R38_PROFILE.expected_gguf_sha256
                    return httpx.Response(
                        200,
                        json={
                            "thinking": {
                                "values": [False, "low", "medium", "xhigh"],
                                "default": "medium",
                            },
                            "modelfile": (
                                f"FROM /mnt/storage/ollama/blobs/sha256-{blob}\n"
                                "RENDERER qwen3.8\nPARSER qwen3.5\n"
                                "PARAMETER num_ctx 65536\nPARAMETER num_predict 8192\n"
                                "PARAMETER temperature 1\nPARAMETER top_p 0.95\nPARAMETER top_k 20\n"
                            ),
                            "parameters": "num_ctx 65536\nnum_predict 8192\ntemperature 1\ntop_k 20\ntop_p 0.95",
                            "template": "{{ .Prompt }}",
                            "renderer": "qwen3.8",
                            "parser": "qwen3.5",
                            "template_source": "renderer_parser",
                            "capabilities": ["completion", "tools", "thinking"],
                            "serving_context_length": 65536,
                        },
                    )
                return httpx.Response(404, json={"error": f"model {model!r} not found"})

            if path == "/api/ps":
                if self.active_model == QWEN38_27B_PROFILE.model_tag:
                    size = 31_912_288_583
                    vram = size
                    digest = self.qwen38_digest
                elif self.active_model == QWEN36_35B_A3B_R38_PROFILE.model_tag:
                    size = 37_936_022_158
                    vram = max(0, size - self.qwen36_offload_bytes)
                    digest = self.qwen36_r38_digest
                else:
                    size = 41_500_000_000
                    vram = max(0, size - self.qwen36_offload_bytes)
                    digest = self.qwen36_digest
                return httpx.Response(
                    200,
                    json={
                        "models": [
                            {
                                "name": self.active_model,
                                "model": self.active_model,
                                "size": size,
                                "size_vram": vram,
                                "context_length": 65536,
                                "digest": digest,
                            }
                        ]
                    },
                )

            if path == "/api/chat":
                self.active_inflight += 1
                self.max_concurrent_inflight = max(
                    self.max_concurrent_inflight, self.active_inflight
                )
                try:
                    payload = json.loads(request.content.decode("utf-8"))
                    self.chat_requests.append(payload)
                    model = payload["model"]
                    self.active_model = model
                    renderer_name = (
                        "qwen3.8"
                        if model
                        in (QWEN38_27B_PROFILE.model_tag, QWEN36_35B_A3B_R38_PROFILE.model_tag)
                        else "qwen3.5"
                    )
                    if (
                        model == QWEN36_35B_A3B_PROFILE.model_tag
                        and payload.get("think") == "low"
                        and self.qwen36_think_low_http_status != 200
                    ):
                        return httpx.Response(
                            self.qwen36_think_low_http_status,
                            json={
                                "error": (
                                    'think value "low" is not supported for this model'
                                )
                            },
                        )

                    prep = PreparedRequest(
                        payload=payload,
                        body=request.content,
                        model=model,
                        seed=int((payload.get("options") or {}).get("seed", 42)),
                    )
                    rendered = render_prepared_request(prep, renderer_name)
                    if payload.get("_debug_render_only"):
                        if self.corrupt_debug_render:
                            rendered = rendered.replace("host.load_profile", "host.CORRUPTED")
                        return httpx.Response(
                            200,
                            json={
                                "model": model,
                                "done": True,
                                "message": {"role": "assistant", "content": ""},
                                "_debug_info": {"rendered_template": rendered},
                            },
                        )

                    self.non_debug_chat_requests.append(payload)
                    gate = self._gates[model]
                    prompt_tokens = len(gate.tokenizer.encode_ids(rendered))
                    return httpx.Response(
                        200,
                        json=self._build_chat_reply(payload, model, prompt_tokens),
                    )
                finally:
                    self.active_inflight -= 1

            return httpx.Response(404, json={"error": f"unhandled path {path}"})

        return httpx.MockTransport(_handler)

    def _build_chat_reply(
        self,
        payload: dict[str, Any],
        model: str,
        prompt_tokens: int,
    ) -> dict[str, Any]:
        messages: list[dict[str, Any]] = payload["messages"]
        tool_names = {t["function"]["name"] for t in payload.get("tools", [])}
        user_text = "\n".join(
            str(m.get("content", "")) for m in messages if m.get("role") == "user"
        )
        all_text = "\n".join(str(m.get("content", "")) for m in messages)

        # Pick authentic native tool response matching the active Stackhand role & scenario.
        call_id = f"srv-call-{len(self.non_debug_chat_requests)}"
        tool_call: dict[str, Any] | None = None
        reply_content = ""
        thinking = "Анализирую контекст роли и выбираю единственный нативный вызов."

        if "submit" in tool_names:
            # Inspector role
            if "/mnt/nas/pg" in all_text and not any(
                m.get("role") == "tool" and "arbat-2026-12-07.tar.zst" in str(m.get("content", ""))
                for m in messages
            ):
                tool_call = {
                    "id": call_id,
                    "function": {
                        "name": "insp.path_check",
                        "arguments": {"path": "/mnt/nas/pg"},
                    },
                }
            else:
                tool_call = {
                    "id": call_id,
                    "function": {
                        "name": "submit",
                        "arguments": {
                            "full-desc": (
                                "Веб-сервер кафе на Арбате, дом 4 (Ubuntu 24.04.1 LTS, 8 vCPU, "
                                "16 GiB RAM, nginx arbat.example.ru, Docker pos-api, бэкапы в /mnt/nas/pg)."
                            ),
                            "tags": ["host", "web", "docker"],
                            "tags-full-desc": {
                                "host": "8 vCPU, 16 GiB RAM, Ubuntu 24.04.1 LTS, бэкап NAS /mnt/nas/pg проверен.",
                                "web": "nginx, сайт arbat.example.ru, TLS Let's Encrypt, свежие журналы.",
                                "docker": "Docker Engine, контейнер pos-api (registry.local/pos-api:2.4).",
                            },
                        },
                    },
                }
        elif "confirmation" in tool_names:
            # Curator role
            has_remark = any("Кафе Арбат 4 Прод" in str(m.get("content", "")) for m in messages)
            if not has_remark:
                tool_call = {
                    "id": call_id,
                    "function": {
                        "name": "confirmation",
                        "arguments": {
                            "server-name": "Кафе Арбат 4",
                            "short-desc": "Веб-сервер и кассовый API кафе на Арбате, дом 4.",
                            "tags-short-desc": {
                                "host": "Ubuntu 24.04, 8 vCPU, 16 GiB RAM, бэкапы /mnt/nas/pg.",
                                "web": "nginx, сайт arbat.example.ru с TLS Let's Encrypt.",
                                "docker": "Docker-контейнер кассового API pos-api.",
                            },
                        },
                    },
                }
            else:
                tool_call = {
                    "id": call_id,
                    "function": {
                        "name": "confirmation",
                        "arguments": {
                            "server-name": "Кафе Арбат 4 Прод",
                            "short-desc": "Продуктивный веб-сервер и кассовый API кафе на Арбате, дом 4.",
                            "tags-short-desc": {
                                "host": "Ubuntu 24.04, 8 vCPU, 16 GiB RAM, бэкапы /mnt/nas/pg.",
                                "web": "nginx, сайт arbat.example.ru с TLS Let's Encrypt.",
                                "docker": "Docker-контейнер кассового API pos-api.",
                            },
                        },
                    },
                }
        elif "host.now_resources" in tool_names:
            # Local agent role (calibration, native chain, or I10 stages)
            has_tool_msg = any(m.get("role") == "tool" for m in messages)
            tool_msg_count = sum(1 for m in messages if m.get("role") == "tool")
            if tool_msg_count >= 20:
                if self.plain_prose_full_20:
                    reply_content = (
                        "answer: По журналу измерений app-01 пик CPU 94,3 % (18:10-18:20 UTC), "
                        "/var 88,4 %, сертификат portal.example.ru истекает через 11 дней."
                    )
                    tool_call = None
                else:
                    tool_call = {
                        "id": call_id,
                        "function": {
                            "name": "answer",
                            "arguments": {
                                "text": (
                                    "На app-01 пик CPU достиг 94.3 % в интервале 18:10–18:20 UTC 6 декабря 2026; "
                                    "том /var занят на 88.4 %; сертификат portal.example.ru истекает через 11 дней "
                                    "(2026-12-18T12:00:00Z)."
                                )
                            },
                        },
                    }
            elif tool_msg_count == 10 and "web.cert_expiry" in tool_names:
                tool_call = {
                    "id": call_id,
                    "function": {
                        "name": "web.cert_expiry",
                        "arguments": {"site": "portal.example.ru"},
                    },
                }
            elif has_tool_msg:
                if self.plain_prose_native_turn2 and "24.6" in all_text:
                    reply_content = (
                        "По разовой проверке ресурсов web-01 (2026-10-27T07:00:00Z): "
                        "CPU 24,6 %, память 61,2 %, процесс worker."
                    )
                    tool_call = None
                else:
                    tool_call = {
                        "id": call_id,
                        "function": {
                            "name": "answer",
                            "arguments": {
                                "text": (
                                    "На web-01 в 07:00 UTC разовая проверка показала CPU 24.6 %, "
                                    "память 61.2 %, самый активный процесс — worker."
                                )
                            },
                        },
                    }
            elif "превышала 80" in user_text and "host.load_peaks" in tool_names:
                peak_window: Any = {
                    "start": "2026-12-06T00:00:00+03:00",
                    "end": "2026-12-07T00:00:00+03:00",
                }
                if self.stringify_first_turn_window:
                    peak_window = json.dumps(peak_window)
                tool_call = {
                    "id": call_id,
                    "function": {
                        "name": "host.load_peaks",
                        "arguments": {
                            "resource": "cpu",
                            "threshold_pct": 80,
                            "window": peak_window,
                        },
                    },
                }
            elif "billing.service" in user_text and "host.log_errors" in tool_names:
                log_window: Any = {
                    "start": "2026-12-06T00:00:00+03:00",
                    "end": "2026-12-07T00:00:00+03:00",
                }
                if self.stringify_log_errors_window:
                    log_window = json.dumps(log_window)
                tool_call = {
                    "id": call_id,
                    "function": {
                        "name": "host.log_errors",
                        "arguments": {
                            "unit": "billing.service",
                            "window": log_window,
                        },
                    },
                }
            else:
                tool_call = {
                    "id": call_id,
                    "function": {"name": "host.now_resources", "arguments": {}},
                }
        else:
            tool_call = {
                "id": call_id,
                "function": {"name": "answer", "arguments": {"text": "Ок."}},
            }

        message_obj: dict[str, Any] = {
            "role": "assistant",
            "content": reply_content,
            "thinking": thinking,
        }
        if tool_call is not None:
            message_obj["tool_calls"] = [tool_call]

        resp: dict[str, Any] = {
            "model": model,
            "created_at": "2026-12-10T03:00:00Z",
            "done": True,
            "done_reason": "stop",
            "message": message_obj,
            "total_duration": 1_250_000_000,
            "load_duration": 120_000_000,
            "prompt_eval_duration": 640_000_000,
            "eval_duration": 490_000_000,
        }
        if not self.omit_usage_on_chat:
            resp["prompt_eval_count"] = prompt_tokens
            resp["eval_count"] = 64
        return resp


def _mock_host_probe(
    *,
    wrong_size_for: str | None = None,
    wrong_sha_for: str | None = None,
) -> Any:
    async def _probe(profile: BuildProfile, verify_sha256: bool) -> HostProbeResult:
        size = (
            profile.gguf_size_bytes - 1
            if wrong_size_for == profile.candidate_id
            else profile.gguf_size_bytes
        )
        sha = (
            ("0" * 64 if wrong_sha_for == profile.candidate_id else profile.expected_gguf_sha256)
            if verify_sha256
            else None
        )
        return HostProbeResult(
            gpu_name="NVIDIA L40",
            gpu_memory_used_mib=30955 if profile.candidate_id == "qwen38-27b" else 42100,
            gpu_memory_total_mib=49140,
            gguf_size_bytes=size,
            gguf_sha256=sha,
            probe_source="mock-ssh",
            error=None,
        )

    return _probe


# ---------------------------------------------------------------------------
# Invariant 1 & End-to-End Stand Runner (Sequential, batch=1, U12 OTel + SQLite)
# ---------------------------------------------------------------------------


def test_sequential_candidate_execution_batch_one_and_otel_journal_linkage(
    tmp_path: Path,
) -> None:
    """Invariant 1 + Row 1 + Row 2 + U12 telemetry/SQLite linkage end-to-end offline."""
    stand = MockOllamaStand()
    span_exporter = InMemorySpanExporter()
    out_dir = tmp_path / "stand_reports"

    cfg = StandCheckConfig(
        candidates=("qwen38-27b", "qwen36-35b-a3b"),
        seed=42,
        run_i10=True,
        run_incompatible_diagnostics=True,
        verify_gguf_sha256_via_ssh=True,
        tracing_enabled=True,
        output_dir=out_dir,
    )
    report = asyncio.run(
        run_stand_verification(
            cfg,
            host_probe=_mock_host_probe(),
            transport_factory=stand.make_transport,
            span_exporter=span_exporter,
        )
    )

    assert report["execution_order"] == ["qwen38-27b", "qwen36-35b-a3b"]
    assert stand.max_concurrent_inflight == 1
    assert report["compatible_candidates"] == ["qwen38-27b"]
    assert "qwen36-35b-a3b" in report["incompatible_candidates"]
    assert report["i6_comparable_pair_ready"] is False

    # Verify qwen38-27b passed full I09 + I10 and qwen36-35b-a3b skipped I10 per Step 2.
    q38 = report["candidates"]["qwen38-27b"]
    q36 = report["candidates"]["qwen36-35b-a3b"]
    assert q38["compatible"] is True
    assert q38["i10"]["executed"] is True
    assert q38["i10"]["passed"] is True
    assert q36["compatible"] is False
    assert q36["i10"]["executed"] is False
    assert "incompatibility" in q36["i10"]["skipped_reason"].lower()
    assert q36["diagnostic_probes"]["diagnostic_only"] is True

    # Verify OTel spans were exported and trace_id/span_id linked into SQLite JournalStore.
    exported_spans = span_exporter.get_finished_spans()
    assert len(exported_spans) > 0
    q38_attempts = q38["journal_summary"]["model_attempts"]
    assert len(q38_attempts) >= 8
    assert all(a["trace_id"] and a["span_id"] for a in q38_attempts)
    assert all(a["prompt_hash"] for a in q38_attempts)

    # Verify persisted files & zero-secret guard.
    assert (out_dir / "stand_verification_report.json").is_file()
    assert (out_dir / "qwen38-27b.json").is_file()
    assert (out_dir / "qwen36-35b-a3b.json").is_file()
    assert (out_dir / "README.md").is_file()
    assert_no_secrets(report)


# ---------------------------------------------------------------------------
# Invariant 2: Digest Separation & GGUF SHA-256 Mismatch Hard Stop
# ---------------------------------------------------------------------------


def test_digest_change_under_same_tag_splits_series_and_gguf_mismatch_stops_candidate() -> None:
    """Invariant 2: different tag digests separate series; GGUF SHA mismatch aborts Step 1."""
    id_a = RunBuildIdentity.from_profile(
        QWEN38_27B_PROFILE,
        seed=42,
        runtime_tag_digest="a" * 64,
        verified_gguf_sha256=QWEN38_27B_PROFILE.expected_gguf_sha256,
    )
    id_b = RunBuildIdentity.from_profile(
        QWEN38_27B_PROFILE,
        seed=42,
        runtime_tag_digest="b" * 64,
        verified_gguf_sha256=QWEN38_27B_PROFILE.expected_gguf_sha256,
    )
    assert id_a.model_tag == id_b.model_tag
    assert id_a.build_hash != id_b.build_hash
    assert not id_a.same_series_configuration(id_b)

    # GGUF SHA-256 mismatch stops verification immediately before any POST /api/chat.
    stand = MockOllamaStand()
    cfg = StandCheckConfig(
        candidates=("qwen38-27b",),
        verify_gguf_sha256_via_ssh=True,
        tracing_enabled=False,
    )
    report = asyncio.run(
        run_stand_verification(
            cfg,
            host_probe=_mock_host_probe(wrong_sha_for="qwen38-27b"),
            transport_factory=stand.make_transport,
        )
    )
    q38 = report["candidates"]["qwen38-27b"]
    assert q38["compatible"] is False
    assert q38["identity"]["stopped_on_gguf_mismatch"] is True
    assert q38["i10"]["executed"] is False
    assert len(stand.chat_requests) == 0


# ---------------------------------------------------------------------------
# Invariant 3 & Row 3: Named `think="low"` vs Boolean-Only HTTP 200
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("q36_status", [200, 400])
def test_named_think_low_verified_and_qwen35_boolean_only_marked_incompatible(
    q36_status: int,
) -> None:
    """Invariant 3 + Row 3: HTTP 200 with boolean-only thinking.values does NOT pass `think='low'`."""
    stand = MockOllamaStand(qwen36_think_low_http_status=q36_status)

    async def _run() -> tuple[dict[str, Any], dict[str, Any]]:
        async with httpx.AsyncClient(
            base_url="http://127.0.0.1:11434",
            transport=stand.make_transport(),
        ) as client:
            show38 = (
                await client.post("/api/show", json={"model": QWEN38_27B_PROFILE.model_tag})
            ).json()
            show36 = (
                await client.post("/api/show", json={"model": QWEN36_35B_A3B_PROFILE.model_tag})
            ).json()
            res38 = await verify_named_think_low(client, QWEN38_27B_PROFILE, show38, seed=42)
            res36 = await verify_named_think_low(client, QWEN36_35B_A3B_PROFILE, show36, seed=42)
            return res38, res36

    res38, res36 = asyncio.run(_run())
    assert res38["supported"] is True
    assert res38["wire_think"] == "low"
    assert res38["wire_seed"] == 42
    assert res38["declares_named_low"] is True
    assert res38["low_instruction_present_in_render"] is True

    # Even when HTTP 200 is returned by qwen3.5, boolean-only [false, true] MUST fail!
    assert res36["supported"] is False
    assert res36["declares_named_low"] is False
    assert res36["boolean_only_thinking"] is True
    assert res36["debug_render_http_status"] == q36_status
    assert res36["low_instruction_present_in_render"] is False


# ---------------------------------------------------------------------------
# Row 2: Full Window 65,536 & VRAM CPU-Offload Detection
# ---------------------------------------------------------------------------


def test_tag_load_full_window_and_vram_offload_detection() -> None:
    """Row 2: distinguishes 100% VRAM fit from partial CPU offload (`size_vram < size`)."""
    stand = MockOllamaStand(qwen36_offload_bytes=5_000_000_000)
    cfg = StandCheckConfig(
        candidates=("qwen36-35b-a3b",),
        run_i10=False,
        run_incompatible_diagnostics=True,
        tracing_enabled=False,
    )
    report = asyncio.run(
        run_stand_verification(
            cfg,
            host_probe=_mock_host_probe(),
            transport_factory=stand.make_transport,
        )
    )
    ps = report["candidates"]["qwen36-35b-a3b"]["diagnostic_probes"][
        "calibration_and_vram_think_true"
    ]["cases"]["short"]["ollama_ps"]
    assert ps["context_length"] == 65536
    assert ps["full_vram_fit"] is False
    assert ps["cpu_offload_bytes"] == 5_000_000_000


# ---------------------------------------------------------------------------
# Row 4: Native Russian Local-Agent Tool -> Result -> Answer Chain
# ---------------------------------------------------------------------------


def test_native_russian_local_agent_chain_preserves_id_tool_name_and_value() -> None:
    """Row 4: `host.now_resources` -> `ToolMessage` -> `answer` preserves order, ID, tool_name, value."""
    stand = MockOllamaStand()
    engine = create_sqlite_engine("sqlite://")
    create_schema(engine)
    store = JournalStore(engine, env="eval")
    store.open_session("s-native", mode="work", env="eval")
    gate = ContextBudgetGate(QWEN38_27B_PROFILE)
    ident = RunBuildIdentity.from_profile(
        QWEN38_27B_PROFILE,
        seed=42,
        runtime_tag_digest=QWEN38_DIGEST,
        verified_gguf_sha256=QWEN38_27B_PROFILE.expected_gguf_sha256,
    )
    inst = load_canon_role_instruction("local_agent")

    async def _run() -> dict[str, Any]:
        attempt = OllamaAttempt(
            QWEN38_27B_PROFILE.to_model_config(seed=42),
            transport=stand.make_transport(),
        )
        async with httpx.AsyncClient(
            base_url="http://127.0.0.1:11434",
            transport=stand.make_transport(),
        ) as client:
            try:
                return await verify_native_russian_local_agent_chain(
                    attempt_client=attempt,
                    gate=gate,
                    build_identity=ident,
                    instruction=inst,
                    handle_catalog=make_handle_catalog_adapter(),
                    journal_store=store,
                    telemetry=TelemetryRecorder.disabled("eval"),
                    http_client=client,
                    profile=QWEN38_27B_PROFILE,
                    session_id="s-native",
                    run_id="r-native",
                )
            finally:
                await attempt.close()

    res = asyncio.run(_run())
    engine.dispose()

    assert res["passed"] is True
    assert res["turn1_action"] == "host.now_resources"
    assert res["turn2_wire_preserves_order"] is True
    assert res["turn2_wire_tool_name"] == "host.now_resources"
    assert res["turn2_call_id_preserved"] is True
    assert res["turn2_wire_prior_thinking_present"] is True
    assert res["turn2_action"] == "answer"
    assert res["turn2_value_grounded"] is True


# ---------------------------------------------------------------------------
# Row 5: Orchestrator Thinking-Marker Retention Across All 4 Cases
# ---------------------------------------------------------------------------


def test_orchestrator_four_thinking_retention_cases_qwen38_pass_and_qwen35_incompatible() -> None:
    """Row 5: verifies all 4 orchestrator cases + diagnostic replacement on qwen3.8 vs qwen3.5."""
    stand = MockOllamaStand()
    orch_inst = load_canon_role_instruction("orchestrator")

    async def _run() -> tuple[dict[str, Any], dict[str, Any]]:
        async with httpx.AsyncClient(
            base_url="http://127.0.0.1:11434",
            transport=stand.make_transport(),
        ) as client:
            r38 = await verify_orchestrator_thinking_retention(
                client, QWEN38_27B_PROFILE, instruction=orch_inst, seed=42
            )
            r36 = await verify_orchestrator_thinking_retention(
                client,
                QWEN36_35B_A3B_PROFILE,
                instruction=orch_inst,
                seed=42,
                think_override=True,
            )
            return r38, r36

    r38, r36 = asyncio.run(_run())

    # qwen3.8 preserves ALL markers across ALL 4 cases + diagnostic-cleared check!
    assert r38["all_cases_passed"] is True
    expected_case_keys = {
        "first_rejection",
        "rejection_after_executed_pair",
        "two_consecutive_rejections",
        "diagnostic_cleared_after_acceptance",
        "post_clarification_prompt",
    }
    assert set(r38["cases"].keys()) == expected_case_keys

    c_two = r38["cases"]["two_consecutive_rejections"]
    assert c_two["d1_count"] == 0
    assert c_two["d2_count"] == 1
    assert c_two["graph_marker_count"] == 2
    assert c_two["tool_message_count"] == 0
    assert c_two["rejected_assistant_open_calls"] == 0

    c_cleared = r38["cases"]["diagnostic_cleared_after_acceptance"]
    assert c_cleared["d1_count"] == 0
    assert c_cleared["d2_count"] == 0
    assert c_cleared["wire_tool_names"] == ["delegate"]

    # qwen3.5 drops prior thinking markers after `[Граф]` (user turn) and after new user `prompt`!
    assert r36["all_cases_passed"] is False
    assert r36["cases"]["first_rejection"]["missing_markers_in_server_render"] == [
        "T_REJ_1_FIRST_REJECTION_MARKER"
    ]
    assert r36["cases"]["post_clarification_prompt"]["missing_markers_in_server_render"] == [
        "T_CLARIFY_DELEGATE_MARKER",
        "T_CLARIFY_DELIVERED_ANSWER_MARKER",
    ]


# ---------------------------------------------------------------------------
# Invariant 4, Invariant 5, Row 6, Row 7: Calibration, Missing Usage, 57,345 Overflow
# ---------------------------------------------------------------------------


def test_calibration_short_57344_and_overflow_57345_zero_posts_and_graph_internal_error() -> None:
    """Invariant 4 + Row 6 + Row 7: exact render/usage parity on short/57344; 0 POSTs on 57345."""
    stand = MockOllamaStand()
    engine = create_sqlite_engine("sqlite://")
    create_schema(engine)
    store = JournalStore(engine, env="eval")
    store.open_session("s-cal", mode="work", env="eval")
    gate = ContextBudgetGate(QWEN38_27B_PROFILE)
    ident = RunBuildIdentity.from_profile(
        QWEN38_27B_PROFILE,
        seed=42,
        runtime_tag_digest=QWEN38_DIGEST,
        verified_gguf_sha256=QWEN38_27B_PROFILE.expected_gguf_sha256,
    )
    req_log: list[tuple[str, str, int]] = []

    async def _run() -> dict[str, Any]:
        from stackhand.inference.stand.stand_check import _CountingTransport

        attempt = OllamaAttempt(
            QWEN38_27B_PROFILE.to_model_config(seed=42),
            transport=_CountingTransport(stand.make_transport(), req_log),
        )
        async with httpx.AsyncClient(
            base_url="http://127.0.0.1:11434",
            transport=_CountingTransport(stand.make_transport(), req_log),
        ) as client:
            try:
                return await verify_calibration_and_overflow(
                    http_client=client,
                    attempt_client=attempt,
                    gate=gate,
                    profile=QWEN38_27B_PROFILE,
                    build_identity=ident,
                    journal_store=store,
                    telemetry=TelemetryRecorder.disabled("eval"),
                    host_probe=_mock_host_probe(),
                    request_log=req_log,
                    session_id="s-cal",
                    run_id="r-cal",
                    seed=42,
                )
            finally:
                await attempt.close()

    res = asyncio.run(_run())
    engine.dispose()

    assert res["calibration_closed"] is True
    for cname in ("short", "boundary_ok_57344"):
        c = res["cases"][cname]
        assert c["truncate_flag"] is False
        assert c["think_flag"] == "low"
        assert c["render_exact_match"] is True
        assert c["token_count_match"] is True
        assert c["local_input_tokens"] == c["server_prompt_eval_count"]

    assert res["cases"]["boundary_ok_57344"]["local_input_tokens"] == 57344
    ov = res["cases"]["boundary_overflow_57345"]
    assert ov["passed"] is True
    assert ov["outcome"] == {
        "type": "NotSent",
        "reason": "context_overflow",
        "input_tokens": 57345,
        "attempts_sent": 0,
    }
    assert ov["admission_requests"] == 0
    assert ov["http_posts_sent"] == 0
    assert ov["journal_preflight_recorded"] is True
    assert ov["graph_close_reason"] == "internal_error"


def test_separate_token_sources_missing_usage_stays_null_and_render_mismatch_leaves_open() -> None:
    """Invariant 5 + Row 6: missing usage stays NULL with reason; render mismatch keeps calibration open."""
    stand = MockOllamaStand(omit_usage_on_chat=True, corrupt_debug_render=True)
    engine = create_sqlite_engine("sqlite://")
    create_schema(engine)
    store = JournalStore(engine, env="eval")
    store.open_session("s-open", mode="work", env="eval")
    gate = ContextBudgetGate(QWEN38_27B_PROFILE)
    ident = RunBuildIdentity.from_profile(
        QWEN38_27B_PROFILE,
        seed=42,
        runtime_tag_digest=QWEN38_DIGEST,
        verified_gguf_sha256=QWEN38_27B_PROFILE.expected_gguf_sha256,
    )

    async def _run() -> dict[str, Any]:
        attempt = OllamaAttempt(
            QWEN38_27B_PROFILE.to_model_config(seed=42),
            transport=stand.make_transport(),
        )
        async with httpx.AsyncClient(
            base_url="http://127.0.0.1:11434",
            transport=stand.make_transport(),
        ) as client:
            try:
                return await verify_calibration_and_overflow(
                    http_client=client,
                    attempt_client=attempt,
                    gate=gate,
                    profile=QWEN38_27B_PROFILE,
                    build_identity=ident,
                    journal_store=store,
                    telemetry=TelemetryRecorder.disabled("eval"),
                    host_probe=_mock_host_probe(),
                    request_log=[],
                    session_id="s-open",
                    run_id="r-open",
                    seed=42,
                )
            finally:
                await attempt.close()

    res = asyncio.run(_run())
    finished_events = store.list_events(
        scope_kind="session", scope_id="s-open", kind="model.finished"
    )
    engine.dispose()

    assert res["calibration_closed"] is False
    short = res["cases"]["short"]
    assert short["render_exact_match"] is False
    assert short["local_input_tokens"] > 0
    assert short["server_prompt_eval_count"] is None
    assert short["server_eval_count"] is None
    assert "prompt_eval_count" in (short["missing_usage_reason"] or "")
    assert "mismatch_artifact" in short
    assert len(short["mismatch_artifact"]["render_diff_excerpt"]) > 0
    assert len(finished_events) >= 1
    assert finished_events[0].payload["prompt_eval_count"] is None
    assert finished_events[0].payload["eval_count"] is None


# ---------------------------------------------------------------------------
# Row 8: Catalog Parity (`host`-only vs `host`+`web`)
# ---------------------------------------------------------------------------


def test_all_36_handle_tool_schemas_have_zero_ref_or_defs_and_inline_window() -> None:
    """Post-H-P4 invariant: zero `$ref`/`$defs` across all 36 handles; inline `object` on `window`."""
    assert len(CATALOG) == 36
    for handle in CATALOG:
        schema = handle.tool_schema()
        assert find_schema_ref_or_defs(schema, handle.name) == []

    local_handles = available("local", tags=("host", "web", "docker"))
    inspector_handles = available("inspector")
    assert len(local_handles) == 24
    assert len(inspector_handles) == 12
    for handle in (*local_handles.values(), *inspector_handles.values()):
        assert find_schema_ref_or_defs(handle.tool_schema(), handle.name) == []

    # Required `window` on `host.load_peaks` is directly inlined as `type: "object"`.
    peaks_params = get_handle("host.load_peaks").tool_schema()["function"]["parameters"]
    assert "window" in peaks_params["required"]
    peaks_window = peaks_params["properties"]["window"]
    assert peaks_window["type"] == "object"
    assert set(peaks_window["properties"].keys()) == {"start", "end"}
    assert peaks_window["required"] == ["start", "end"]

    # Optional `window` on `host.log_errors` inlines `type: "object"` inside `anyOf[0]`.
    log_err_params = get_handle("host.log_errors").tool_schema()["function"]["parameters"]
    assert "window" not in log_err_params.get("required", [])
    log_err_window = log_err_params["properties"]["window"]
    assert isinstance(log_err_window.get("anyOf"), list)
    assert log_err_window["anyOf"][0]["type"] == "object"
    assert set(log_err_window["anyOf"][0]["properties"].keys()) == {"start", "end"}
    assert log_err_window["anyOf"][0]["required"] == ["start", "end"]
    assert log_err_window["anyOf"][1] == {"type": "null"}


def test_catalog_parity_host_only_vs_host_web() -> None:
    """Row 8: `answer`, `escalate`, `host.ssh_access`, `host.log_errors` in both; `web.cert_expiry` web-only."""
    inst = load_canon_role_instruction("local_agent")
    res = verify_i10_catalog_parity(
        instruction=inst,
        handle_catalog=make_handle_catalog_adapter(),
        config=QWEN38_27B_PROFILE.to_model_config(seed=42),
    )
    assert res["passed"] is True
    assert res["host_only_tool_count"] == 17  # 15 host.* + answer + escalate
    assert res["host_web_tool_count"] == 22  # 15 host.* + 5 web.* + answer + escalate
    assert res["web_cert_expiry_only_with_web_tag"] is True
    assert res["additional_properties_false_preserved"] is True
    assert res["no_foreign_role_tools"] is True
    assert res["no_ref_or_defs_in_wire_tools"] is True
    assert res["ref_or_defs_hits"] == []
    assert "web.cert_expiry" in res["web_only_delta"]


# ---------------------------------------------------------------------------
# Row 9 & Row 10: I10 Local Agent Progression & Long Add-Server Curator Isolation
# ---------------------------------------------------------------------------


def test_i10_local_agent_and_long_add_server_curator_isolation_and_no_secrets(
    tmp_path: Path,
) -> None:
    """Row 9 + Row 10: full 26-tool local agent (0/10/20 + overflow) & inspector->curator isolation."""
    stand = MockOllamaStand()
    cfg = StandCheckConfig(
        candidates=("qwen38-27b",),
        seed=42,
        run_i10=True,
        tracing_enabled=False,
        output_dir=tmp_path / "out",
    )
    report = asyncio.run(
        run_stand_verification(
            cfg,
            host_probe=_mock_host_probe(),
            transport_factory=stand.make_transport,
        )
    )
    i10 = report["candidates"]["qwen38-27b"]["i10"]
    assert i10["executed"] is True
    assert i10["passed"] is True

    # Row 9 checks: orientation stored separately, 26 tools, 0/optional-anyOf/10/20 readings + overflow stop.
    la = i10["local_agent_long_context"]
    assert la["passed"] is True
    s1 = la["stages"]["first_turn"]
    s_log = la["stages"]["optional_window_log_errors"]
    s10 = la["stages"]["mid_accumulation_10"]
    s20 = la["stages"]["full_accumulation_20"]
    sov = la["stages"]["overflow_guard"]

    assert s1["tool_count"] == 26
    assert s1["orientation_range_tokens"]["min"] == LOCAL_AGENT_FIRST_TURN_ORIENTATION[0]
    assert s1["orientation_range_tokens"]["max"] == LOCAL_AGENT_FIRST_TURN_ORIENTATION[1]
    assert s1["dispatch_format_valid"] is True
    assert s1["window_is_dict"] is True
    assert isinstance(s1["chosen_arguments"]["window"], dict)
    assert s1["matches_reference_handle_and_args"] is True
    assert s1["render_exact_match"] is True
    assert s1["render_diff_chars"] == 0
    assert s1["token_count_delta"] == 0
    assert s1["token_count_match"] is True
    assert s1["passed"] is True

    assert s_log["tool_count"] == 26
    assert s_log["dispatch_format_valid"] is True
    assert s_log["chosen_action"] == "host.log_errors"
    assert s_log["window_is_dict"] is True
    assert s_log["window_not_string"] is True
    assert isinstance(s_log["chosen_arguments"]["window"], dict)
    assert s_log["matches_reference_handle_and_args"] is True
    assert s_log["render_exact_match"] is True
    assert s_log["render_diff_chars"] == 0
    assert s_log["token_count_delta"] == 0
    assert s_log["token_count_match"] is True
    assert s_log["passed"] is True

    assert s10["matches_reference_handle_and_args"] is True
    assert s20["orientation_range_tokens"]["min"] == LOCAL_AGENT_WORST_CASE_ORIENTATION[0]
    assert s20["orientation_range_tokens"]["max"] == LOCAL_AGENT_WORST_CASE_ORIENTATION[1]
    assert s20["passed"] is True
    assert all(s20["fact_grounding"].values())
    assert sov["stopped_before_send"] is True

    # Row 10 checks: inspector -> submit -> curator sees ONLY artifact + others + own dialog, ZERO SSH key.
    add = i10["long_add_server"]
    assert add["passed"] is True
    assert add["inspector_handoff_done"] is True
    assert add["curator_remark_applied"] is True
    assert add["curator_revised_card_ok"] is True
    assert len(add["curator_isolation_audits"]) >= 2
    for audit in add["curator_isolation_audits"]:
        assert audit["isolation_passed"] is True
        assert audit["has_artifact_and_others"] is True
        assert audit["leaked_inspector_thinking_markers"] == []
        assert audit["leaked_inspector_handles"] == []
        assert audit["credential_canary_absent"] is True

    # Markdown rendering & secret-free report persistence.
    md = render_stand_report_markdown(report)
    assert "COMPATIBLE" in md
    assert "optional_window_log_errors" in md
    assert "BEGIN OPENSSH PRIVATE KEY" not in md
    assert_no_secrets(report)
    written = write_stand_reports(report, tmp_path / "out2")
    assert all(p.is_file() for p in written.values())


def test_i10_stringified_window_rejected_on_required_and_optional_anyof_handles() -> None:
    """Negative check: stringified JSON `window` fails both `first_turn` and `optional_window_log_errors`."""
    stand = MockOllamaStand(
        stringify_first_turn_window=True,
        stringify_log_errors_window=True,
    )
    cfg = StandCheckConfig(
        candidates=("qwen38-27b",),
        seed=42,
        run_i10=True,
        tracing_enabled=False,
    )
    report = asyncio.run(
        run_stand_verification(
            cfg,
            host_probe=_mock_host_probe(),
            transport_factory=stand.make_transport,
        )
    )
    i10 = report["candidates"]["qwen38-27b"]["i10"]
    assert i10["executed"] is True
    assert i10["passed"] is False

    stages = i10["local_agent_long_context"]["stages"]
    assert stages["first_turn"]["dispatch_format_valid"] is False
    assert stages["first_turn"]["window_is_dict"] is False
    assert stages["first_turn"]["passed"] is False
    assert stages["optional_window_log_errors"]["dispatch_format_valid"] is False
    assert stages["optional_window_log_errors"]["window_is_dict"] is False
    assert stages["optional_window_log_errors"]["window_not_string"] is False
    assert stages["optional_window_log_errors"]["passed"] is False

    md = render_stand_report_markdown(report)
    assert "I10 format/selection finding (`first_turn`)" in md
    assert "I10 format/selection finding (`optional_window_log_errors`)" in md


def test_write_stand_reports_preserve_existing_candidates_keeps_other_candidate_intact(
    tmp_path: Path,
) -> None:
    """Refreshing `qwen38-27b` with `preserve_existing_candidates=True` keeps `qwen36-35b-a3b.json` untouched."""
    out_dir = tmp_path / "stand_reports"
    stand = MockOllamaStand()

    # Step 1: persist initial two-candidate report.
    initial_cfg = StandCheckConfig(
        candidates=("qwen38-27b", "qwen36-35b-a3b"),
        seed=42,
        run_i10=True,
        run_incompatible_diagnostics=True,
        tracing_enabled=False,
        output_dir=out_dir,
    )
    initial_report = asyncio.run(
        run_stand_verification(
            initial_cfg,
            host_probe=_mock_host_probe(),
            transport_factory=stand.make_transport,
        )
    )
    q36_path = out_dir / "qwen36-35b-a3b.json"
    q36_bytes_before = q36_path.read_bytes()
    q38_run_id_before = initial_report["candidates"]["qwen38-27b"]["run_id"]
    q36_run_id_before = initial_report["candidates"]["qwen36-35b-a3b"]["run_id"]

    # Step 2: refresh ONLY `qwen38-27b` while preserving `qwen36-35b-a3b`.
    refresh_cfg = StandCheckConfig(
        candidates=("qwen38-27b",),
        seed=42,
        run_i10=True,
        tracing_enabled=False,
        output_dir=out_dir,
        preserve_existing_candidates=True,
    )
    refreshed_report = asyncio.run(
        run_stand_verification(
            refresh_cfg,
            host_probe=_mock_host_probe(),
            transport_factory=stand.make_transport,
        )
    )

    assert q36_path.read_bytes() == q36_bytes_before
    assert refreshed_report["execution_order"] == ["qwen38-27b", "qwen36-35b-a3b"]
    assert refreshed_report["preserved_candidates"] == ["qwen36-35b-a3b"]
    assert refreshed_report["compatible_candidates"] == ["qwen38-27b"]
    assert "qwen36-35b-a3b" in refreshed_report["incompatible_candidates"]
    assert refreshed_report["candidates"]["qwen38-27b"]["run_id"] != q38_run_id_before
    assert refreshed_report["candidates"]["qwen36-35b-a3b"]["run_id"] == q36_run_id_before

    disk_full = json.loads((out_dir / "stand_verification_report.json").read_text(encoding="utf-8"))
    assert disk_full == refreshed_report
    assert_no_secrets(disk_full)

    # Also verify direct merge helper works cleanly on an existing directory.
    direct_merged = merge_stand_report_with_existing(
        {
            **refreshed_report,
            "execution_order": ["qwen38-27b"],
            "candidates": {"qwen38-27b": refreshed_report["candidates"]["qwen38-27b"]},
        },
        out_dir,
    )
    assert set(direct_merged["candidates"].keys()) == {"qwen38-27b", "qwen36-35b-a3b"}
    assert direct_merged["preserved_candidates"] == ["qwen36-35b-a3b"]

    readme_text = (out_dir / "README.md").read_text(encoding="utf-8")
    assert "`qwen38-27b`" in readme_text
    assert "`qwen36-35b-a3b`" in readme_text
    assert "optional_window_log_errors" in readme_text


# ---------------------------------------------------------------------------
# Ollama v0.40.21 Renderer Go Struct & HTML-Escaping Parity Checks
# ---------------------------------------------------------------------------


def test_renderer_matches_ollama_v04021_go_api_tool_and_argument_marshaling() -> None:
    """Verifies the I-5 empirical calibration fix in `renderer.py` for Ollama 0.40.21 Go structs."""
    # 1. format_tool_call_argument uses compact sorted-key Go json.Marshal with HTML escaping.
    assert format_tool_call_argument("a<b>&c") == "a<b>&c"
    assert (
        format_tool_call_argument({"z": 1, "a": "<tag>&val"})
        == '{"a":"\\u003ctag\\u003e\\u0026val","z":1}'
    )

    # 2. api.ToolFunctionParameters puts required/properties BEFORE extra fields (additionalProperties, title).
    tool = {
        "type": "function",
        "function": {
            "name": "demo.check",
            "description": "a<b&c>d",
            "parameters": {
                "additionalProperties": False,
                "title": "DemoArgs",
                "properties": {
                    "z_prop": {"title": "Z", "type": "string", "minLength": 1},
                    "a_prop": {"default": None, "anyOf": [{"minimum": 0, "type": "integer"}, {"type": "null"}]},
                },
                "required": ["z_prop"],
                "type": "object",
            },
        },
    }
    rendered = get_renderer("qwen3.8").render(
        messages=[{"role": "user", "content": "hi"}],
        tools=[tool],
        think="low",
    )
    expected_tool_json = (
        '{"type": "function", "function": {"name": "demo.check", '
        '"description": "a\\u003cb\\u0026c\\u003ed", '
        '"parameters": {"type": "object", "required": ["z_prop"], '
        '"properties": {"z_prop": {"type": "string", "minLength": 1, "title": "Z"}, '
        '"a_prop": {"anyOf": [{"type": "integer", "minimum": 0}, {"type": "null"}], '
        '"default": null}}, "additionalProperties": false, "title": "DemoArgs"}}}'
    )
    assert expected_tool_json in rendered


def test_canon_prompt_loaders_and_blob_sha_parser() -> None:
    """Verify all 4 canon Russian role prompts load cleanly with deterministic SHA-256 hashes."""
    for role in CANON_PROMPT_RELPATHS:
        inst = load_canon_role_instruction(role)
        assert inst.role == role
        assert len(inst.version_hash) == 64
        assert "# Основания" not in inst.text
        assert inst.version_hash == load_canon_role_instruction(role).version_hash

    mf = (
        "FROM /mnt/storage/ollama/blobs/sha256-"
        "33adc1230e22c8b7acfc075e4fdb0f115ce3d396c1494f7b623dea4d672660d7\n"
    )
    assert (
        extract_blob_sha256_from_modelfile(mf)
        == "33adc1230e22c8b7acfc075e4fdb0f115ce3d396c1494f7b623dea4d672660d7"
    )


# ---------------------------------------------------------------------------
# Phase I-5b (`RD-006`): `qwen36-35b-a3b-r38`, Turn 2 Failure Telemetry, Diagnostic I10
# ---------------------------------------------------------------------------


def test_qwen36_r38_rd006_three_candidate_preserve_existing_unlocks_pair(
    tmp_path: Path,
) -> None:
    """RD-006: adding `qwen36-35b-a3b-r38` with `preserve_existing_candidates=True` keeps
    `qwen38-27b.json` & `qwen36-35b-a3b.json` untouched and sets `i6_comparable_pair_ready=True`."""
    out_dir = tmp_path / "stand_reports"
    stand = MockOllamaStand()

    # Step 1: initial two-candidate run (`qwen38-27b` compatible, stock `qwen36-35b-a3b` incompatible).
    init_report = asyncio.run(
        run_stand_verification(
            StandCheckConfig(
                candidates=("qwen38-27b", "qwen36-35b-a3b"),
                seed=42,
                run_i10=True,
                run_incompatible_diagnostics=True,
                tracing_enabled=False,
                output_dir=out_dir,
            ),
            host_probe=_mock_host_probe(),
            transport_factory=stand.make_transport,
        )
    )
    assert init_report["compatible_candidates"] == ["qwen38-27b"]
    assert init_report["i6_comparable_pair_ready"] is False

    q38_bytes_before = (out_dir / "qwen38-27b.json").read_bytes()
    q36_bytes_before = (out_dir / "qwen36-35b-a3b.json").read_bytes()

    # Step 2: run ONLY `qwen36-35b-a3b-r38` with `preserve_existing_candidates=True`.
    merged_report = asyncio.run(
        run_stand_verification(
            StandCheckConfig(
                candidates=("qwen36-35b-a3b-r38",),
                seed=42,
                run_i10=True,
                verify_gguf_sha256_via_ssh=True,
                tracing_enabled=False,
                output_dir=out_dir,
                preserve_existing_candidates=True,
            ),
            host_probe=_mock_host_probe(),
            transport_factory=stand.make_transport,
        )
    )

    assert (out_dir / "qwen38-27b.json").read_bytes() == q38_bytes_before
    assert (out_dir / "qwen36-35b-a3b.json").read_bytes() == q36_bytes_before
    assert (out_dir / "qwen36-35b-a3b-r38.json").is_file()
    assert merged_report["execution_order"] == [
        "qwen38-27b",
        "qwen36-35b-a3b",
        "qwen36-35b-a3b-r38",
    ]
    assert merged_report["preserved_candidates"] == ["qwen36-35b-a3b", "qwen38-27b"]
    assert merged_report["compatible_candidates"] == ["qwen38-27b", "qwen36-35b-a3b-r38"]
    assert list(merged_report["incompatible_candidates"].keys()) == ["qwen36-35b-a3b"]
    assert merged_report["i6_comparable_pair_ready"] is True

    r38 = merged_report["candidates"]["qwen36-35b-a3b-r38"]
    assert r38["compatible"] is True
    assert r38["identity"]["actual_renderer"] == "qwen3.8"
    assert r38["named_think_low"]["supported"] is True
    assert r38["orchestrator_thinking_retention"]["all_cases_passed"] is True
    assert r38["calibration"]["calibration_closed"] is True
    assert r38["i10"]["executed"] is True
    assert r38["i10"]["diagnostic_only"] is False
    assert r38["i10"]["passed"] is True
    assert_no_secrets(merged_report)


def test_native_turn2_plain_prose_failure_telemetry_and_protocol_compatible_diagnostic_i10() -> None:
    """Turn 2 `call_count_zero` failure keeps `compatible=False`; opt-in flag runs diagnostic-only I10."""
    # 1. Default strict mode (`run_i10_on_protocol_compatible=False`): skips I10 when Step 4 fails.
    stand_strict = MockOllamaStand(plain_prose_native_turn2=True, plain_prose_full_20=True)
    strict_report = asyncio.run(
        run_stand_verification(
            StandCheckConfig(
                candidates=("qwen36-35b-a3b-r38",),
                seed=42,
                run_i10=True,
                run_i10_on_protocol_compatible=False,
                tracing_enabled=False,
            ),
            host_probe=_mock_host_probe(),
            transport_factory=stand_strict.make_transport,
        )
    )
    r38_strict = strict_report["candidates"]["qwen36-35b-a3b-r38"]
    assert r38_strict["compatible"] is False
    assert strict_report["i6_comparable_pair_ready"] is False
    assert "Native Russian local-agent chain failed" in r38_strict["incompatibility_reasons"]
    nc = r38_strict["native_russian_local_agent"]
    assert nc["passed"] is False
    assert nc["turn1_ok"] is True
    assert nc["turn2_ok"] is False
    assert nc["turn2_action"] is None
    assert nc["turn2_decision_kind"] == "retry"
    assert nc["turn2_format_valid"] is False
    assert nc["turn2_first_problem_code"] == "call_count_zero"
    assert "CPU 24,6 %" in nc["turn2_reply_content_excerpt"]
    assert nc["turn2_metrics"]["raw_tool_call_count"] == 0
    assert r38_strict["i10"]["executed"] is False

    # 2. Opt-in `--run-i10-on-protocol-compatible`: runs diagnostic-only I10 while keeping compatible=False.
    stand_diag = MockOllamaStand(plain_prose_native_turn2=True, plain_prose_full_20=True)
    diag_report = asyncio.run(
        run_stand_verification(
            StandCheckConfig(
                candidates=("qwen36-35b-a3b-r38",),
                seed=42,
                run_i10=True,
                run_i10_on_protocol_compatible=True,
                tracing_enabled=False,
            ),
            host_probe=_mock_host_probe(),
            transport_factory=stand_diag.make_transport,
        )
    )
    r38_diag = diag_report["candidates"]["qwen36-35b-a3b-r38"]
    assert r38_diag["compatible"] is False
    assert diag_report["i6_comparable_pair_ready"] is False
    assert r38_diag["i10"]["executed"] is True
    assert r38_diag["i10"]["diagnostic_only"] is True
    assert "compatible=False" in r38_diag["i10"]["diagnostic_reason"]
    assert r38_diag["i10"]["passed"] is False
    full20 = r38_diag["i10"]["local_agent_long_context"]["stages"]["full_accumulation_20"]
    assert full20["passed"] is False
    assert full20["first_problem_code"] == "call_count_zero"
    assert full20["reply_content_excerpt"].startswith("answer: ")
    assert r38_diag["i10"]["long_add_server"]["passed"] is True

    md = render_stand_report_markdown(diag_report)
    assert "DIAG-ONLY (FAIL)" in md
    assert "Native Russian Local-Agent Chain Finding" in md
    assert "I10 Long-Context Verification — Diagnostic-Only" in md
    assert "first_problem=`call_count_zero`" in md


# ---------------------------------------------------------------------------
# Offline Integrity Check of Persisted Live L40 Stand Reports (Zero Network)
# ---------------------------------------------------------------------------


def test_persisted_live_stand_reports_schema_integrity_and_zero_secrets() -> None:
    """Validate persisted `models/inference/stand_reports/` artifacts locally with zero network."""
    reports_dir = default_repo_root() / DEFAULT_STAND_REPORTS_DIR
    full_path = reports_dir / "stand_verification_report.json"
    q38_path = reports_dir / "qwen38-27b.json"
    q36_path = reports_dir / "qwen36-35b-a3b.json"
    q36_r38_path = reports_dir / "qwen36-35b-a3b-r38.json"
    readme_path = reports_dir / "README.md"

    for path in (full_path, q38_path, q36_path, q36_r38_path, readme_path):
        assert path.is_file(), f"Missing persisted Phase I-5 stand report artifact: {path}"

    report = json.loads(full_path.read_text(encoding="utf-8"))
    assert_no_secrets(report)
    assert report["phase"] == "I-5"
    assert report["stand_config"]["env"] == "eval"
    assert report["stand_config"]["batch"] == 1
    assert set(report["candidates"].keys()) == {
        "qwen38-27b",
        "qwen36-35b-a3b",
        "qwen36-35b-a3b-r38",
    }
    assert report["compatible_candidates"] == ["qwen38-27b", "qwen36-35b-a3b-r38"]
    assert "qwen36-35b-a3b" in report["incompatible_candidates"]
    assert report["i6_comparable_pair_ready"] is True

    # Verify qwen38-27b live stand calibration & I10 report completeness.
    q38 = json.loads(q38_path.read_text(encoding="utf-8"))
    assert_no_secrets(q38)
    assert q38["identity"]["ollama_version"] == "0.40.21"
    assert q38["identity"]["gguf_identity_ok"] is True
    assert q38["identity"]["runtime_tag_digest"] == QWEN38_DIGEST
    assert q38["named_think_low"]["supported"] is True
    assert q38["orchestrator_thinking_retention"]["all_cases_passed"] is True
    assert q38["calibration"]["calibration_closed"] is True
    assert q38["calibration"]["cases"]["short"]["render_exact_match"] is True
    assert q38["calibration"]["cases"]["short"]["token_count_match"] is True
    assert q38["calibration"]["cases"]["boundary_ok_57344"]["render_exact_match"] is True
    assert q38["calibration"]["cases"]["boundary_ok_57344"]["token_count_match"] is True
    assert q38["calibration"]["cases"]["boundary_overflow_57345"]["passed"] is True
    assert q38["i10"]["executed"] is True
    assert q38["i10"]["passed"] is True
    assert q38["i10"]["catalog_parity"]["passed"] is True
    assert q38["i10"]["catalog_parity"]["no_ref_or_defs_in_wire_tools"] is True
    assert q38["i10"]["local_agent_long_context"]["passed"] is True
    q38_stages = q38["i10"]["local_agent_long_context"]["stages"]
    assert q38_stages["first_turn"]["dispatch_format_valid"] is True
    assert q38_stages["first_turn"]["chosen_action"] == "host.load_peaks"
    assert q38_stages["first_turn"]["window_is_dict"] is True
    assert isinstance(q38_stages["first_turn"]["chosen_arguments"]["window"], dict)
    assert q38_stages["first_turn"]["render_exact_match"] is True
    assert q38_stages["first_turn"]["render_diff_chars"] == 0
    assert q38_stages["first_turn"]["token_count_delta"] == 0
    assert q38_stages["first_turn"]["passed"] is True
    assert q38_stages["optional_window_log_errors"]["dispatch_format_valid"] is True
    assert q38_stages["optional_window_log_errors"]["chosen_action"] == "host.log_errors"
    assert q38_stages["optional_window_log_errors"]["window_not_string"] is True
    assert q38_stages["optional_window_log_errors"]["window_is_dict"] is True
    assert isinstance(q38_stages["optional_window_log_errors"]["chosen_arguments"]["window"], dict)
    assert q38_stages["optional_window_log_errors"]["render_exact_match"] is True
    assert q38_stages["optional_window_log_errors"]["render_diff_chars"] == 0
    assert q38_stages["optional_window_log_errors"]["token_count_delta"] == 0
    assert q38_stages["optional_window_log_errors"]["passed"] is True
    assert q38["i10"]["long_add_server"]["passed"] is True

    # Verify qwen36-35b-a3b live stand honest incompatibility record & provenance.
    q36 = json.loads(q36_path.read_text(encoding="utf-8"))
    assert_no_secrets(q36)
    assert q36["identity"]["ollama_version"] == "0.40.21"
    assert q36["identity"]["gguf_identity_ok"] is True
    assert q36["identity"]["runtime_tag_digest"] == QWEN36_DIGEST
    assert q36["compatible"] is False
    assert q36["named_think_low"]["supported"] is False
    assert q36["i10"]["executed"] is False
    assert len(q36["incompatibility_reasons"]) >= 1

    # Verify qwen36-35b-a3b-r38 live RD-006 protocol pass + honest I10 full_accumulation_20 finding.
    q36_r38 = json.loads(q36_r38_path.read_text(encoding="utf-8"))
    assert_no_secrets(q36_r38)
    assert q36_r38["identity"]["ollama_version"] == "0.40.21"
    assert q36_r38["identity"]["gguf_identity_ok"] is True
    assert q36_r38["identity"]["ssh_gguf_sha256_matches"] is True
    assert q36_r38["identity"]["ollama_blob_sha256_matches"] is True
    assert q36_r38["identity"]["runtime_tag_digest"] == QWEN36_R38_DIGEST
    assert q36_r38["identity"]["actual_renderer"] == "qwen3.8"
    assert q36_r38["identity"]["actual_parser"] == "qwen3.5"
    assert q36_r38["identity"]["serving_context_length"] == 65536
    assert q36_r38["compatible"] is True
    assert q36_r38["named_think_low"]["supported"] is True
    assert q36_r38["orchestrator_thinking_retention"]["all_cases_passed"] is True
    assert q36_r38["native_russian_local_agent"]["passed"] is True
    assert q36_r38["calibration"]["calibration_closed"] is True
    assert q36_r38["calibration"]["cases"]["short"]["render_exact_match"] is True
    assert q36_r38["calibration"]["cases"]["short"]["token_count_match"] is True
    assert q36_r38["calibration"]["cases"]["boundary_ok_57344"]["render_exact_match"] is True
    assert q36_r38["calibration"]["cases"]["boundary_ok_57344"]["token_count_match"] is True
    assert q36_r38["calibration"]["cases"]["boundary_ok_57344"]["ollama_ps"]["full_vram_fit"] is True
    assert q36_r38["calibration"]["cases"]["boundary_overflow_57345"]["passed"] is True
    assert q36_r38["i10"]["executed"] is True
    assert q36_r38["i10"]["catalog_parity"]["passed"] is True
    assert q36_r38["i10"]["catalog_parity"]["no_ref_or_defs_in_wire_tools"] is True
    r38_stages = q36_r38["i10"]["local_agent_long_context"]["stages"]
    assert r38_stages["first_turn"]["passed"] is True
    assert r38_stages["first_turn"]["chosen_action"] == "host.load_peaks"
    assert r38_stages["first_turn"]["window_is_dict"] is True
    assert r38_stages["optional_window_log_errors"]["passed"] is True
    assert r38_stages["optional_window_log_errors"]["chosen_action"] == "host.log_errors"
    assert r38_stages["optional_window_log_errors"]["window_is_dict"] is True
    assert r38_stages["mid_accumulation_10"]["matches_reference_handle_and_args"] is True
    assert r38_stages["overflow_guard"]["stopped_before_send"] is True
    # Unvarnished live finding: full_accumulation_20 emitted plain prose ("answer: ...") -> call_count_zero.
    assert r38_stages["full_accumulation_20"]["passed"] is False
    assert r38_stages["full_accumulation_20"]["first_problem_code"] == "call_count_zero"
    assert q36_r38["i10"]["passed"] is False
    assert q36_r38["i10"]["long_add_server"]["passed"] is True

    # Ensure README matches non-empty Markdown summary and has no private key markers.
    readme_text = readme_path.read_text(encoding="utf-8")
    assert "Phase I-5" in readme_text
    assert "`qwen36-35b-a3b-r38`" in readme_text
    assert "call_count_zero" in readme_text
    assert "BEGIN OPENSSH PRIVATE KEY" not in readme_text
    assert ORCH_DIAGNOSTIC_D1 not in readme_text
    assert ORCH_DIAGNOSTIC_D2 not in readme_text
