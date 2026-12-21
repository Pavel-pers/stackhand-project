"""H-P7 (H15) End-to-End Acceptance Test Suite: Own H Checks & Joint A/I/U/E Checks.

Strictly offline, deterministic, zero skips. Explicitly separates:
- **Unit invariants** for ``H15AcceptanceLedger``, ``HandleVerificationEntry``, ``H12PromotionRecord``,
  and ``toolkit_owned_file_inventory``;
- **Own Group H Checks** (``H-P7-T01``, ``H-P7-T02``, ``H-P7-T03``, ``H-P7-T04``, ``H-P7-T05``, ``H-P7-T12``):
  full/empty/partial/boundary/error verification of all 3 H12 additions, profile event-to-summary paths,
  36-handle acceptance ledger fixture validation, same-reader parity with Group E ``history_gen``, and
  honest GPU absence vs marked substitution;
- **Joint A/I/U/E Checks** (``H-P7-T06``, ``H-P7-T07``, ``H-P7-T08``, ``H-P7-T09``, ``H-P7-T10``, ``H-P7-T11``):
  real ``dispatch_turn``/``adispatch_turn`` (A), real ``prepare_request``/``render_prepared_request``/
  ``load_text_token_counter`` for both ``qwen38-27b`` & ``qwen36-35b-a3b`` (I), real ``SessionManager``/
  ``ServerRepository``/``JournalStore``/``InstallCommitCoordinator``/``ServerDeletionService`` (U),
  real ``build_add_graph``/``build_work_graph`` (A), and real ``HandleExecutor``/``SystemToolkitInstaller``/
  ``SystemServerRemover`` (H).
"""

from __future__ import annotations

import asyncio
import json
import shlex
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID
from langchain_core.messages import SystemMessage, ToolMessage

from pytests.handles._lifecycle_fixture import (
    TEST_INSTALL_POLICIES,
    TEST_INSTALLER_PATH,
    LifecycleFixtureHost,
    _build_ready_records_for_manifest,
)
from pytests.handles._ssh_fixture import FixtureHost
from stackhand.agents import (
    ActionExecutionRequest,
    AddGraphDeps,
    AddGraphState,
    ExecutedActionEvent,
    JournalStoreDispatchSink,
    LocalAgentRunState,
    TurnMetadata,
    WorkGraphDeps,
    WorkGraphState,
    adispatch_turn,
    assemble_curator_input,
    assemble_inspector_input,
    assemble_local_agent_input,
    assemble_orchestrator_input,
    build_add_graph,
    build_tools,
    build_work_graph,
    dispatch_turn,
)
from stackhand.app.db import create_schema, create_sqlite_engine
from stackhand.app.graph_adapter import LangGraphSessionRunner
from stackhand.app.install import InstallCommitCoordinator, validate_install_receipt
from stackhand.app.journal import JournalStore
from stackhand.app.removal import ServerDeletionService
from stackhand.app.schemas import (
    ConfirmInput,
    CreateSessionRequest,
    MessageEventData,
    PromptInput,
    SessionInputRequest,
)
from stackhand.app.servers import ServerFormInput, ServerRepository
from stackhand.app.sessions import SessionManager
from stackhand.eval.acceptance_h15 import (
    EXPECTED_LIVE_NON_GPU_SOURCES,
    H12_PROMOTED_HANDLES,
    H15_LEDGER_SCHEMA_VERSION,
    H_P7_ALL_CHECK_IDS,
    H_P7_JOINT_CHECK_IDS,
    H_P7_OWN_CHECK_IDS,
    H12PromotionRecord,
    H15AcceptanceLedger,
    HandleVerificationEntry,
)
from stackhand.eval.history_gen import (
    ScenarioSpec,
    ScheduledJobSpec,
    generate_synthetic_history,
)
from stackhand.handles import (
    HANDLES_BY_NAME,
    PINNED_TELEGRAF_VERSION,
    PROTECTED_PATHS,
    TOOLKIT_VERSION,
    Connection,
    HandleError,
    HandleExecutor,
    HostObservationProfile,
    HostReader,
    HostRuntimeContext,
    Observation,
    SystemServerRemover,
    SystemToolkitInstaller,
    WebAccessLogConfig,
    Window,
    available,
    build_toolkit_manifest,
    format_iso_datetime,
    manifest_to_install_spec,
    toolkit_owned_file_inventory,
)
from stackhand.inference import (
    QWEN36_35B_A3B_PROFILE,
    QWEN38_27B_PROFILE,
    ContextBudgetGate,
    ModelConfig,
    Reply,
    ScriptedAttemptClient,
    ScriptedProvenance,
    TurnRunner,
    decode_ollama_reply,
    load_text_token_counter,
    make_scripted_tool_reply,
    prepare_request,
    render_prepared_request,
)

FIXTURES_DIR = Path(__file__).parent / "fixtures"
LEDGER_FIXTURE_PATH = FIXTURES_DIR / "h15_acceptance_ledger.json"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _jsonl(records: list[dict[str, Any]]) -> bytes:
    return ("\n".join(json.dumps(r, ensure_ascii=False) for r in records) + "\n").encode("utf-8")


def _ollama_reply(
    *,
    content: str = "",
    tool_calls: list[dict[str, Any]] | None = None,
    thinking: str | None = None,
) -> Reply:
    msg: dict[str, Any] = {"role": "assistant", "content": content}
    if thinking is not None:
        msg["thinking"] = thinking
    if tool_calls is not None:
        msg["tool_calls"] = tool_calls
    return Reply(
        message=decode_ollama_reply(
            {
                "model": "stackhand-qwen38-27b:q8",
                "done": True,
                "done_reason": "stop",
                "message": msg,
            }
        ),
        elapsed_ns=10_000,
    )


def _generate_leaf_and_ca_pem(
    *,
    leaf_not_before: datetime,
    leaf_not_after: datetime,
    ca_not_after: datetime,
) -> bytes:
    """Create a real X.509 PEM chain (leaf first, CA second with a much longer expiry)."""
    ca_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    ca_subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "H15 Test Root CA")])
    ca_cert = (
        x509.CertificateBuilder()
        .subject_name(ca_subject)
        .issuer_name(ca_subject)
        .public_key(ca_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(leaf_not_before - timedelta(days=365))
        .not_valid_after(ca_not_after)
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .sign(ca_key, hashes.SHA256())
    )

    leaf_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    leaf_subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "portal.example.test")])
    leaf_cert = (
        x509.CertificateBuilder()
        .subject_name(leaf_subject)
        .issuer_name(ca_subject)
        .public_key(leaf_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(leaf_not_before)
        .not_valid_after(leaf_not_after)
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .sign(ca_key, hashes.SHA256())
    )

    return leaf_cert.public_bytes(serialization.Encoding.PEM) + ca_cert.public_bytes(
        serialization.Encoding.PEM
    )


def _find_json_key(node: Any, target_key: str) -> list[str]:
    found: list[str] = []
    if isinstance(node, dict):
        for k, v in node.items():
            if k == target_key:
                found.append(str(v))
            found.extend(_find_json_key(v, target_key))
    elif isinstance(node, list):
        for item in node:
            found.extend(_find_json_key(item, target_key))
    return found


def _make_storage(tmp_path: Path, db_name: str = "h15.sqlite") -> tuple[Any, ServerRepository, JournalStore]:
    engine = create_sqlite_engine(f"sqlite:///{tmp_path / db_name}")
    create_schema(engine)
    return engine, ServerRepository(engine), JournalStore(engine, env="eval")


# ===========================================================================
# Section 0: Acceptance Ledger & H12 Promotion Unit Invariants
# ===========================================================================


def test_acceptance_ledger_rejects_incomplete_36_premature_h12_and_secret_leaks() -> None:
    """H15AcceptanceLedger and H12PromotionRecord enforce strict completeness, H12 gate, and 0-secret hygiene."""
    # Premature H12 promotion without live verification MUST raise
    with pytest.raises(ValueError, match="невозможен"):
        H12PromotionRecord(
            handle_name="host.log_errors",
            full_case_passed=True,
            empty_case_passed=True,
            partial_or_boundary_case_passed=True,
            error_case_passed=True,
            live_verified=False,
            promoted=True,
        )

    # Non-H12 handle rejected in H12PromotionRecord
    with pytest.raises(ValueError, match="H12PromotionRecord"):
        H12PromotionRecord(
            handle_name="host.load_peaks",  # type: ignore[arg-type]
            full_case_passed=True,
            empty_case_passed=True,
            partial_or_boundary_case_passed=True,
            error_case_passed=True,
            live_verified=True,
            promoted=True,
        )

    # Real public IPv4 in sample_wire MUST raise
    with pytest.raises(ValueError, match="публичный IPv4"):
        HandleVerificationEntry(
            handle_name="host.now_resources",
            kind="B",
            tag="host",
            actual_source="/proc/stat",
            input_origin="live_host_read",
            outcome_kind="observation",
            verified=True,
            summary_note="Тест утечки IP",
            sample_wire=json.dumps(
                {
                    "data": [{"host_ip": "93.184.216.34"}],
                    "observed_at": "2026-12-10T06:00:00Z",
                    "warnings": [],
                    "truncated": False,
                }
            ),
        )

    # Private key material in sample_wire MUST raise
    with pytest.raises(ValueError, match="приватный SSH-ключ"):
        HandleVerificationEntry(
            handle_name="host.now_resources",
            kind="B",
            tag="host",
            actual_source="/proc/stat",
            input_origin="live_host_read",
            outcome_kind="observation",
            verified=True,
            summary_note="Тест утечки ключа",
            sample_wire=json.dumps(
                {
                    "data": [{"leak": "-----BEGIN OPENSSH PRIVATE KEY-----"}],
                    "observed_at": "2026-12-10T06:00:00Z",
                    "warnings": [],
                    "truncated": False,
                }
            ),
        )

    # Incomplete ledger (< 36 handles) fails validate_complete_36
    incomplete = H15AcceptanceLedger(
        schema_version=H15_LEDGER_SCHEMA_VERSION,
        toolkit_version=TOOLKIT_VERSION,
        telegraf_version=PINNED_TELEGRAF_VERSION,
        entries=(
            HandleVerificationEntry(
                handle_name="host.now_resources",
                kind="B",
                tag="host",
                actual_source="/proc/stat",
                input_origin="live_host_read",
                outcome_kind="observation",
                verified=True,
                summary_note="Только одна запись",
            ),
        ),
        h12_promotions=tuple(
            H12PromotionRecord(
                handle_name=name,
                full_case_passed=True,
                empty_case_passed=True,
                partial_or_boundary_case_passed=True,
                error_case_passed=True,
                live_verified=True,
                promoted=True,
            )
            for name in H12_PROMOTED_HANDLES
        ),
        own_checks={cid: True for cid in H_P7_OWN_CHECK_IDS},
        joint_checks={cid: True for cid in H_P7_JOINT_CHECK_IDS},
        clean_probe_restore_zero_diff=True,
        live_samples_by_src={},
        toolkit_file_inventory=toolkit_owned_file_inventory(),
    )
    with pytest.raises(ValueError, match="ровно 36"):
        incomplete.validate_complete_36()


def test_toolkit_owned_file_inventory_excludes_protected_paths() -> None:
    """Toolkit owned inventory for Group E cleanup verification never lists protected stand paths."""
    inv = toolkit_owned_file_inventory()
    assert len(inv) >= 25
    assert set(inv).isdisjoint(PROTECTED_PATHS)
    assert "/etc/stackhand/manifest.json" in inv
    assert "/var/lib/stackhand/instance.json" in inv
    assert "/etc/telegraf/telegraf.d/stackhand.conf" in inv
    assert "/var/log/stackhand/log_errors.jsonl" in inv


# ===========================================================================
# Section 1: Own Group H Checks (`H-P7-T01`..`H-P7-T05`, `H-P7-T12`)
# ===========================================================================


@pytest.mark.asyncio
async def test_own_h_p7_t01_journal_log_errors_and_excerpt() -> None:
    """H-P7-T01 (Own H): priority 3 included, priority 4 excluded, rotation dedup, gap bounds, empty/error + excerpt."""
    w_start = datetime(2026, 12, 10, 8, 0, 0, tzinfo=UTC)
    w_end = datetime(2026, 12, 10, 9, 0, 0, tzinfo=UTC)
    t0 = int(w_start.timestamp())
    t_err = t0 + 600
    t_warn = t0 + 605
    t_cov_end = t0 + 1800  # Partial coverage up to 08:30, then gap!
    t_at_end = int(w_end.timestamp())

    executor = HandleExecutor()
    async with FixtureHost() as host:
        reader = host.make_reader()

        # 1. Full + rotation duplicate + priority 4 exclusion + boundary end exclusion + coverage gap
        active_records = [
            {
                "name": "coverage",
                "tags": {"kind": "event", "src": "log_errors", "v": "1"},
                "fields": {
                    "record_class": "coverage",
                    "state": "open",
                    "from": t0,
                    "through": t0,
                    "position": "journald:cur-0",
                },
                "timestamp": t0,
            },
            {
                "name": "log_error",
                "tags": {"kind": "event", "src": "log_errors", "unit": "billing.service", "v": "1"},
                "fields": {
                    "priority": 3,
                    "unit": "billing.service",
                    "message": "H15_ERR_LIVE",
                    "event_ts": t_err,
                    "cursor": "journald:dup-cursor-1",
                },
                "timestamp": t_err,
            },
            {
                "name": "log_error",
                "tags": {"kind": "event", "src": "log_errors", "unit": "billing.service", "v": "1"},
                "fields": {
                    "priority": 4,
                    "unit": "billing.service",
                    "message": "H15_WARN_LIVE",
                    "event_ts": t_warn,
                    "cursor": "journald:warn-cursor-2",
                },
                "timestamp": t_warn,
            },
            {
                "name": "log_error",
                "tags": {"kind": "event", "src": "log_errors", "unit": "billing.service", "v": "1"},
                "fields": {
                    "priority": 3,
                    "unit": "billing.service",
                    "message": "EXCLUDED_AT_EXACT_END",
                    "event_ts": t_at_end,
                    "cursor": "journald:end-cursor-3",
                },
                "timestamp": t_at_end,
            },
            {
                "name": "coverage",
                "tags": {"kind": "event", "src": "log_errors", "v": "1"},
                "fields": {
                    "record_class": "coverage",
                    "state": "advance",
                    "from": t0,
                    "through": t_cov_end,
                    "position": "journald:cur-1",
                },
                "timestamp": t_cov_end,
            },
            {
                "name": "coverage",
                "tags": {"kind": "event", "src": "log_errors", "v": "1"},
                "fields": {
                    "record_class": "coverage",
                    "state": "gap",
                    "from": t_cov_end,
                    "through": t_cov_end,
                    "reason": "Остановка сборщика journald на время обслуживания.",
                },
                "timestamp": t_cov_end,
            },
        ]
        # Duplicate of the exact same priority-3 event in rotated archive (must be counted ONCE!)
        archive_records = [active_records[1]]

        host.write_fixture_file("/var/log/stackhand/log_errors.jsonl", _jsonl(active_records))
        host.write_fixture_file("/var/log/stackhand/log_errors.2026-12-10-1.jsonl", _jsonl(archive_records))
        host.write_fixture_file(
            "/var/log/syslog",
            (
                b"2026-12-10T08:10:00Z probe billing[101]: H15_ERR_LIVE connection failed\n"
                b"2026-12-10T08:10:05Z probe billing[101]: H15_WARN_LIVE retry scheduled\n"
            ),
        )

        win = Window.from_datetimes(w_start, w_end)
        res = await executor.execute(
            "host.log_errors",
            {"window": win.model_dump(), "unit": "billing.service"},
            reader,
            HostRuntimeContext(clock=lambda: w_end),
        )
        assert isinstance(res, Observation)
        assert res.period == win
        assert res.observed_at is None
        assert len(res.data) == 1
        row = res.data[0]
        assert row["unit"] == "billing.service"
        assert row["priority"] == 3
        assert row["count"] == 1  # Rotation duplicate deduplicated, prio 4 & exact-end excluded!
        assert row["first"] == format_iso_datetime(datetime.fromtimestamp(t_err, tz=UTC))
        assert row["last"] == row["first"]
        assert any("фактически покрытые участки" in w for w in res.warnings)
        assert any("08:00:00Z" in w and "08:30:00Z" in w for w in res.warnings)

        # Companion excerpt check: host.log_excerpt
        exc_res = await executor.execute(
            "host.log_excerpt",
            {"filter": "H15_ERR_LIVE", "window": win.model_dump(), "max_lines": 5, "path": "/var/log/syslog"},
            reader,
            HostRuntimeContext(clock=lambda: w_end),
        )
        assert isinstance(exc_res, Observation)
        assert exc_res.observed_at is not None and exc_res.period is None
        assert exc_res.data[0]["lines"] == ["2026-12-10T08:10:00Z probe billing[101]: H15_ERR_LIVE connection failed"]

        # 2. Empty case (H12 gate): full coverage with 0 errors -> data=[], 0 coverage warnings
        (host.root / "var/log/stackhand/log_errors.2026-12-10-1.jsonl").unlink()
        host.write_fixture_file(
            "/var/log/stackhand/log_errors.jsonl",
            _jsonl(
                [
                    {
                        "name": "coverage",
                        "tags": {"kind": "event", "src": "log_errors", "v": "1"},
                        "fields": {
                            "record_class": "coverage",
                            "state": "open",
                            "from": t0,
                            "through": t0,
                            "position": "journald:c0",
                        },
                        "timestamp": t0,
                    },
                    {
                        "name": "coverage",
                        "tags": {"kind": "event", "src": "log_errors", "v": "1"},
                        "fields": {
                            "record_class": "coverage",
                            "state": "advance",
                            "from": t0,
                            "through": t_at_end,
                            "position": "journald:c1",
                        },
                        "timestamp": t_at_end,
                    },
                ]
            ),
        )
        empty_res = await executor.execute(
            "host.log_errors",
            {"window": win.model_dump()},
            reader,
            HostRuntimeContext(clock=lambda: w_end),
        )
        assert isinstance(empty_res, Observation)
        assert empty_res.data == []
        assert empty_res.warnings == []

        # 3. No-data-for-period case (H12 gate): query earlier window outside history
        old_win = Window.from_datetimes(w_start - timedelta(days=5), w_start - timedelta(days=4))
        nd_res = await executor.execute(
            "host.log_errors",
            {"window": old_win.model_dump()},
            reader,
            HostRuntimeContext(clock=lambda: w_end),
        )
        assert isinstance(nd_res, HandleError)
        assert nd_res.code == "no-data-for-period"

        # 4. Permission-denied case (H12 gate)
        host.denied_open_paths.add("/var/log/stackhand/log_errors.jsonl")
        perm_res = await executor.execute(
            "host.log_errors",
            {"window": win.model_dump()},
            reader,
            HostRuntimeContext(clock=lambda: w_end),
        )
        assert isinstance(perm_res, HandleError)
        assert perm_res.code == "infra" and perm_res.subcode == "permission-denied"


@pytest.mark.asyncio
async def test_own_h_p7_t02_web_errors_gap_and_access_excerpt() -> None:
    """H-P7-T02 (Own H): HTTP 502 + Telegraf gap -> web.errors warns on gap; web.access_excerpt reads gap without claiming full total."""
    w_start = datetime(2026, 12, 10, 10, 0, 0, tzinfo=UTC)
    t_gap = datetime(2026, 12, 10, 10, 30, 0, tzinfo=UTC)
    w_end = datetime(2026, 12, 10, 11, 0, 0, tzinfo=UTC)
    t0 = int(w_start.timestamp())
    t_err1 = t0 + 300
    t_stop = int(t_gap.timestamp())

    executor = HandleExecutor()
    async with FixtureHost() as host:
        reader = host.make_reader()
        host.write_fixture_file(
            "/var/log/stackhand/web_errors.jsonl",
            _jsonl(
                [
                    {
                        "name": "coverage",
                        "tags": {"kind": "event", "src": "web_errors", "site": "portal", "input": "api", "v": "1"},
                        "fields": {
                            "record_class": "coverage",
                            "state": "open",
                            "from": t0,
                            "through": t0,
                            "position": "file-10@0",
                        },
                        "timestamp": t0,
                    },
                    {
                        "name": "web_error",
                        "tags": {"kind": "event", "src": "web_errors", "site": "portal", "input": "api", "v": "1"},
                        "fields": {
                            "status": 502,
                            "method": "GET",
                            "url": "/err502",
                            "event_ts": t_err1,
                            "source_pos": "file-10@120",
                        },
                        "timestamp": t_err1,
                    },
                    {
                        "name": "coverage",
                        "tags": {"kind": "event", "src": "web_errors", "site": "portal", "input": "api", "v": "1"},
                        "fields": {
                            "record_class": "coverage",
                            "state": "advance",
                            "from": t0,
                            "through": t_stop,
                            "position": "file-10@120",
                        },
                        "timestamp": t_stop,
                    },
                    {
                        "name": "coverage",
                        "tags": {"kind": "event", "src": "web_errors", "site": "portal", "input": "api", "v": "1"},
                        "fields": {
                            "record_class": "coverage",
                            "state": "gap",
                            "from": t_stop,
                            "through": t_stop,
                            "reason": "Сборщик web_errors остановлен.",
                        },
                        "timestamp": t_stop,
                    },
                ]
            ),
        )
        # Raw access log contains BOTH the pre-stop 502 and two post-stop 502s inside the gap!
        host.write_fixture_file(
            "/var/log/nginx/portal-api.access.log",
            (
                b'192.0.2.10 - - [10/Dec/2026:10:05:00 +0000] "GET /err502 HTTP/1.1" 502 157 "-" "curl/8"\n'
                b'192.0.2.11 - - [10/Dec/2026:10:35:00 +0000] "GET /err502 HTTP/1.1" 502 157 "-" "curl/8"\n'
                b'192.0.2.12 - - [10/Dec/2026:10:40:00 +0000] "GET /err502 HTTP/1.1" 502 157 "-" "curl/8"\n'
            ),
        )
        ctx = HostRuntimeContext(
            web_access_logs=(WebAccessLogConfig(path="/var/log/nginx/portal-api.access.log", site="portal"),),
            clock=lambda: w_end,
        )

        # 1. Historical web.errors sees ONLY the 1 collected 502 and reports the coverage gap!
        full_win = Window.from_datetimes(w_start, w_end)
        err_res = await executor.execute("web.errors", {"window": full_win.model_dump()}, reader, ctx)
        assert isinstance(err_res, Observation)
        assert err_res.period == full_win
        row502 = next(r for r in err_res.data if r["site"] == "portal" and r["status"] == 502)
        assert row502["count"] == 1
        assert err_res.warnings and any("10:00:00Z" in w and "10:30:00Z" in w for w in err_res.warnings)

        # 2. Excerpt over the gap window returns raw bounded sample with observed_at (no fabricated full-window total!)
        gap_win = Window.from_datetimes(t_gap, w_end)
        exc_res = await executor.execute(
            "web.access_excerpt",
            {"filter": " 502 ", "window": gap_win.model_dump(), "max_lines": 1},
            reader,
            ctx,
        )
        assert isinstance(exc_res, Observation)
        assert exc_res.observed_at is not None and exc_res.period is None
        assert exc_res.truncated is True  # 2 matching lines in gap, capped at max_lines=1
        assert exc_res.data[0]["site"] == "portal"
        assert exc_res.data[0]["window"] == gap_win.model_dump()
        assert len(exc_res.data[0]["lines"]) == 1  # type: ignore[arg-type]
        assert "total_count" not in exc_res.data[0]


@pytest.mark.asyncio
async def test_own_h_p7_t03_docker_events_by_id_and_log_excerpt() -> None:
    """H-P7-T03 (Own H): docker.container_events isolates by container_id & warns on gap; docker.log_excerpt returns stdout."""
    w_start = datetime(2026, 12, 10, 12, 0, 0, tzinfo=UTC)
    w_end = datetime(2026, 12, 10, 13, 0, 0, tzinfo=UTC)
    t0 = int(w_start.timestamp())
    cid_old = "a" * 64
    cid_new = "b" * 64

    executor = HandleExecutor()
    async with FixtureHost() as host:
        reader = host.make_reader()
        host.write_fixture_file(
            "/var/log/stackhand/container_events.jsonl",
            _jsonl(
                [
                    {
                        "name": "coverage",
                        "tags": {"kind": "event", "src": "container_events", "v": "1"},
                        "fields": {
                            "record_class": "coverage",
                            "state": "open",
                            "from": t0,
                            "through": t0,
                            "position": "docker-events@0",
                        },
                        "timestamp": t0,
                    },
                    {
                        "name": "container_event",
                        "tags": {"kind": "event", "src": "container_events", "container_name": "api", "v": "1"},
                        "fields": {
                            "container_id": cid_old,
                            "container_name": "api",
                            "action": "die",
                            "event_ts": t0 + 100,
                            "source_pos": "docker-events@100",
                        },
                        "timestamp": t0 + 100,
                    },
                    {
                        "name": "container_event",
                        "tags": {"kind": "event", "src": "container_events", "container_name": "api", "v": "1"},
                        "fields": {
                            "container_id": cid_new,
                            "container_name": "api",
                            "action": "die",
                            "event_ts": t0 + 300,
                            "source_pos": "docker-events@300",
                        },
                        "timestamp": t0 + 300,
                    },
                    {
                        "name": "container_event",
                        "tags": {"kind": "event", "src": "container_events", "container_name": "api", "v": "1"},
                        "fields": {
                            "container_id": cid_new,
                            "container_name": "api",
                            "action": "start",
                            "event_ts": t0 + 302,
                            "source_pos": "docker-events@302",
                        },
                        "timestamp": t0 + 302,
                    },
                    {
                        "name": "coverage",
                        "tags": {"kind": "event", "src": "container_events", "v": "1"},
                        "fields": {
                            "record_class": "coverage",
                            "state": "advance",
                            "from": t0,
                            "through": t0 + 1200,
                            "position": "docker-events@1200",
                        },
                        "timestamp": t0 + 1200,
                    },
                    {
                        "name": "coverage",
                        "tags": {"kind": "event", "src": "container_events", "v": "1"},
                        "fields": {
                            "record_class": "coverage",
                            "state": "gap",
                            "from": t0 + 1200,
                            "through": t0 + 1200,
                            "reason": "Подписка Docker events прервана.",
                        },
                        "timestamp": t0 + 1200,
                    },
                ]
            ),
        )
        host.exact_commands[
            shlex.join(("/usr/bin/docker", "inspect", "--format", "{{.Id}}\t{{.Name}}", "--", "api"))
        ] = (0, f"{cid_new}\t/api\n", "")
        host.exact_commands[
            shlex.join(
                (
                    "/usr/bin/docker",
                    "logs",
                    "--timestamps",
                    "--since",
                    format_iso_datetime(w_start),
                    "--until",
                    format_iso_datetime(w_end),
                    "--",
                    cid_new,
                )
            )
        ] = (0, "2026-12-10T12:05:03.000000000Z H15_DOCKER_ALIVE listening on :8080\n", "")

        win = Window.from_datetimes(w_start, w_end)
        ctx = HostRuntimeContext(clock=lambda: w_end)
        ev_res = await executor.execute("docker.container_events", {"window": win.model_dump()}, reader, ctx)
        assert isinstance(ev_res, Observation)
        by_id = {str(r["container_id"]): r for r in ev_res.data}
        assert set(by_id.keys()) == {cid_old, cid_new}  # Same name 'api', strictly separated by ID!
        assert by_id[cid_old]["restart_count"] == 0
        assert by_id[cid_new]["restart_count"] == 1
        assert ev_res.warnings and any("12:00:00Z" in w and "12:20:00Z" in w for w in ev_res.warnings)

        log_res = await executor.execute(
            "docker.log_excerpt",
            {"filter": "H15_DOCKER_ALIVE", "window": win.model_dump(), "max_lines": 5, "container": "api"},
            reader,
            ctx,
        )
        assert isinstance(log_res, Observation)
        assert log_res.observed_at is not None and log_res.period is None
        assert log_res.data[0]["lines"] == ["2026-12-10T12:05:03.000000000Z H15_DOCKER_ALIVE listening on :8080"]
        assert "restart_count" not in log_res.data[0]


@pytest.mark.asyncio
async def test_own_h_p7_t04_web_cert_expiry_full_empty_boundary_and_errors() -> None:
    """H-P7-T04 (Own H / H12 gate): leaf-only cert diff, empty catalog, boundary as_of==not_after, invalid-param & infra."""
    not_before = datetime(2026, 12, 1, 12, 0, 0, tzinfo=UTC)
    not_after = datetime(2026, 12, 15, 12, 0, 0, tzinfo=UTC)
    ca_not_after = datetime(2030, 12, 15, 12, 0, 0, tzinfo=UTC)
    chain_pem = _generate_leaf_and_ca_pem(
        leaf_not_before=not_before,
        leaf_not_after=not_after,
        ca_not_after=ca_not_after,
    )

    executor = HandleExecutor()
    async with FixtureHost() as host:
        reader = host.make_reader()
        cert_path = "/etc/nginx/ssl/portal.pem"
        host.write_fixture_file(cert_path, chain_pem)
        now_dt = datetime(2026, 12, 8, 12, 0, 0, tzinfo=UTC)
        ctx = HostRuntimeContext(https_sites={"portal": cert_path}, clock=lambda: now_dt)

        # 1. Full case: exact leaf remainder = 7 days (604800 s), ignoring CA 2030 expiry!
        res = await executor.execute(
            "web.cert_expiry",
            {"site": "portal", "as_of": "2026-12-08T12:00:00Z"},
            reader,
            ctx,
        )
        assert isinstance(res, Observation)
        assert len(res.data) == 1
        row = res.data[0]
        assert row["site"] == "portal"
        assert row["remaining_seconds"] == 604_800
        assert row["remaining_days"] == 7
        assert row["validity"] == "valid"

        # 2. Boundary cases: exact not_after -> 0 / valid; +1s -> -1 / expired; before not_before -> not_yet_valid
        b_exact = await executor.execute(
            "web.cert_expiry",
            {"site": "portal", "as_of": "2026-12-15T12:00:00Z"},
            reader,
            ctx,
        )
        assert isinstance(b_exact, Observation)
        assert b_exact.data[0]["remaining_seconds"] == 0
        assert b_exact.data[0]["remaining_days"] == 0
        assert b_exact.data[0]["validity"] == "valid"

        b_exp = await executor.execute(
            "web.cert_expiry",
            {"site": "portal", "as_of": "2026-12-15T12:00:01Z"},
            reader,
            ctx,
        )
        assert isinstance(b_exp, Observation)
        assert b_exp.data[0]["remaining_seconds"] == -1
        assert b_exp.data[0]["remaining_days"] == -1
        assert b_exp.data[0]["validity"] == "expired"

        b_early = await executor.execute(
            "web.cert_expiry",
            {"site": "portal", "as_of": "2026-12-01T11:59:59Z"},
            reader,
            ctx,
        )
        assert isinstance(b_early, Observation)
        assert b_early.data[0]["validity"] == "not_yet_valid"

        # 3. Empty case: 0 configured HTTPS sites with omitted site -> data=[]
        empty_res = await executor.execute(
            "web.cert_expiry",
            {},
            reader,
            HostRuntimeContext(https_sites={}, clock=lambda: now_dt),
        )
        assert isinstance(empty_res, Observation)
        assert empty_res.data == []

        # 4. Error cases: unknown site -> invalid-param; permission-denied; source-missing
        unknown_res = await executor.execute("web.cert_expiry", {"site": "ghost-site"}, reader, ctx)
        assert isinstance(unknown_res, HandleError)
        assert unknown_res.code == "invalid-param"
        assert "HTTPS-сайта" in unknown_res.comment

        host.denied_open_paths.add(cert_path)
        perm_res = await executor.execute("web.cert_expiry", {"site": "portal"}, reader, ctx)
        assert isinstance(perm_res, HandleError)
        assert perm_res.code == "infra" and perm_res.subcode == "permission-denied"

        host.denied_open_paths.discard(cert_path)
        (host.root / cert_path.lstrip("/")).unlink()
        miss_res = await executor.execute("web.cert_expiry", {"site": "portal"}, reader, ctx)
        assert isinstance(miss_res, HandleError)
        assert miss_res.code == "infra" and miss_res.subcode == "source-missing"


@pytest.mark.asyncio
async def test_own_h_p7_t05_ssh_access_vs_auth_events_full_empty_mixed_and_errors() -> None:
    """H-P7-T05 (Own H / H12 gate): permitted without logins, revoked keeps auth history, empty, mixed undetermined, permission-denied."""
    now_dt = datetime(2026, 12, 10, 14, 0, 0, tzinfo=UTC)
    w_start = now_dt - timedelta(hours=24)
    t0 = int(w_start.timestamp())
    t1 = int(now_dt.timestamp())

    executor = HandleExecutor()
    async with FixtureHost() as host:
        reader = host.make_reader()
        ctx = HostRuntimeContext(clock=lambda: now_dt)

        # Auth history: igor logged in previously, anna NEVER logged in
        host.write_fixture_file(
            "/var/log/stackhand/auth.jsonl",
            _jsonl(
                [
                    {
                        "name": "coverage",
                        "tags": {"kind": "event", "src": "auth", "v": "1"},
                        "fields": {
                            "record_class": "coverage",
                            "state": "open",
                            "from": t0,
                            "through": t0,
                            "position": "journald:a0",
                        },
                        "timestamp": t0,
                    },
                    {
                        "name": "auth_event",
                        "tags": {"kind": "event", "src": "auth", "v": "1"},
                        "fields": {
                            "user": "igor",
                            "outcome": "success",
                            "method": "publickey",
                            "src_ip": "192.0.2.99",
                            "event_ts": t0 + 1800,
                            "cursor": "journald:a1",
                        },
                        "timestamp": t0 + 1800,
                    },
                    {
                        "name": "coverage",
                        "tags": {"kind": "event", "src": "auth", "v": "1"},
                        "fields": {
                            "record_class": "coverage",
                            "state": "advance",
                            "from": t0,
                            "through": t1,
                            "position": "journald:a2",
                        },
                        "timestamp": t1,
                    },
                ]
            ),
        )

        # Current SSH state: anna active w/ key, igor revoked (nologin), oleg unreadable authorized_keys (undetermined)
        host.exact_commands[shlex.join(("/usr/sbin/sshd", "-T"))] = (
            0,
            "permitrootlogin no\npubkeyauthentication yes\npasswordauthentication no\nauthorizedkeysfile .ssh/authorized_keys\n",
            "",
        )
        host.write_fixture_file(
            "/etc/passwd",
            (
                b"root:x:0:0:root:/root:/bin/bash\n"
                b"anna:x:1001:1001::/home/anna:/bin/bash\n"
                b"igor:x:1002:1002::/home/igor:/usr/sbin/nologin\n"
                b"oleg:x:1003:1003::/home/oleg:/bin/bash\n"
            ),
        )
        host.write_fixture_file("/etc/group", b"anna:x:1001:\nigor:x:1002:\noleg:x:1003:\n")
        host.write_fixture_file(
            "/etc/shadow",
            b"root:*:19000:0:99999:7:::\nanna:*:19000:0:99999:7:::\nigor:!*:19000:0:99999:7:::\noleg:*:19000:0:99999:7:::\n",
        )
        host.write_fixture_file(
            "/home/anna/.ssh/authorized_keys",
            b"ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA anna@host\n",
        )
        host.write_fixture_file(
            "/home/oleg/.ssh/authorized_keys",
            b"ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBB oleg@host\n",
        )
        host.denied_open_paths.add("/home/oleg/.ssh/authorized_keys")

        # 1. Mixed + full case: anna permitted (0 logins), igor excluded (despite past login!), oleg undetermined
        ssh_res = await executor.execute("host.ssh_access", {}, reader, ctx)
        assert isinstance(ssh_res, Observation)
        by_acc = {str(r["account"]): r for r in ssh_res.data}
        assert by_acc["anna"]["status"] == "permitted"
        assert "igor" not in by_acc
        assert by_acc["oleg"]["status"] == "undetermined"

        auth_res = await executor.execute(
            "host.auth_events",
            {"window": Window.from_datetimes(w_start, now_dt).model_dump(), "result": "success"},
            reader,
            ctx,
        )
        assert isinstance(auth_res, Observation)
        assert any(r.get("user") == "igor" for r in auth_res.data)
        assert not any(r.get("user") == "anna" for r in auth_res.data)

        # 2. Empty case: all local accounts explicitly rejected -> data=[]
        host.exact_commands[shlex.join(("/usr/sbin/sshd", "-T"))] = (
            0,
            "permitrootlogin no\npubkeyauthentication yes\npasswordauthentication no\ndenyusers *\n",
            "",
        )
        empty_ssh = await executor.execute("host.ssh_access", {}, reader, ctx)
        assert isinstance(empty_ssh, Observation)
        assert empty_ssh.data == []

        # 3. Error case: sshd -T fails & /etc/ssh/sshd_config unreadable -> infra/permission-denied
        host.exact_commands[shlex.join(("/usr/sbin/sshd", "-T"))] = (1, "", "Permission denied\n")
        host.write_fixture_file("/etc/ssh/sshd_config", b"PubkeyAuthentication yes\n")
        host.denied_open_paths.add("/etc/ssh/sshd_config")
        denied_ssh = await executor.execute("host.ssh_access", {}, reader, ctx)
        assert isinstance(denied_ssh, HandleError)
        assert denied_ssh.code == "infra" and denied_ssh.subcode == "permission-denied"


@pytest.mark.asyncio
async def test_own_h_p7_t12_ledger_36_handles_h12_promotion_and_same_reader_parity() -> None:
    """H-P7-T12 (Own H+E): 36-handle ledger validation, H12 promotion, same reader on live & E synthetic history, GPU honesty."""
    assert LEDGER_FIXTURE_PATH.is_file(), f"Missing acceptance ledger fixture: {LEDGER_FIXTURE_PATH}"
    raw_ledger = json.loads(LEDGER_FIXTURE_PATH.read_text(encoding="utf-8"))
    ledger = H15AcceptanceLedger.from_dict(raw_ledger)
    ledger.validate_complete_36()

    # Exact 36 unique names (14 A + 10 B + 12 insp) & all 3 H12 handles promoted
    assert len(ledger.entries) == 36
    assert {e.handle_name for e in ledger.entries} == set(HANDLES_BY_NAME.keys())
    assert [r.handle_name for r in ledger.h12_promotions if r.promoted] == list(H12_PROMOTED_HANDLES)
    assert set(ledger.own_checks) == set(H_P7_OWN_CHECK_IDS)
    assert set(ledger.joint_checks) == set(H_P7_JOINT_CHECK_IDS)
    assert set(ledger.own_checks) | set(ledger.joint_checks) == set(H_P7_ALL_CHECK_IDS)
    assert ledger.clean_probe_restore_zero_diff is True
    assert set(EXPECTED_LIVE_NON_GPU_SOURCES).issubset(set(ledger.live_samples_by_src))

    # Verify live procfs/sysfs chunked SFTP read produced genuine non-null metrics in the live ledger!
    now_res_wire = ledger.entry_for("host.now_resources").sample_wire
    assert now_res_wire is not None
    now_res_row = json.loads(now_res_wire)["data"][0]
    assert isinstance(now_res_row["cpu_pct"], (int, float)) and not isinstance(now_res_row["cpu_pct"], bool)
    assert isinstance(now_res_row["mem_pct"], (int, float)) and not isinstance(now_res_row["mem_pct"], bool)
    assert isinstance(now_res_row["mem_total_bytes"], int) and now_res_row["mem_total_bytes"] > 0

    hw_wire = ledger.entry_for("insp.hardware").sample_wire
    assert hw_wire is not None
    hw_row = json.loads(hw_wire)["data"][0]
    assert isinstance(hw_row["cpu_cores"], int) and hw_row["cpu_cores"] >= 1
    assert isinstance(hw_row["mem_total_bytes"], int) and hw_row["mem_total_bytes"] > 0

    # Same-reader parity: feed BOTH anonymized live Telegraf JSONL AND E history_gen synthetic JSONL
    # through the EXACT same HandleExecutor + load_source_observations code!
    t0_dt = datetime(2026, 12, 10, 12, 0, 0, tzinfo=UTC)
    synth_spec = ScenarioSpec(
        scenario_id="h15-same-reader-parity",
        host_name="web-01",
        history_hours=6,
        cpu_idle_pct=65.0,
        mem_used_pct=42.0,
        scheduled_jobs=(
            ScheduledJobSpec(
                job_name="nightly-backup",
                cron_expr="0 3 * * *",
                command="/usr/local/bin/backup.sh",
                moscow_hour=3,
                moscow_minute=0,
                days_back=2,
            ),
        ),
    )
    bundle = generate_synthetic_history(synth_spec, t0=t0_dt)
    live_cpu_line = ledger.live_samples_by_src["cpu"]
    live_cpu_ts = int(json.loads(live_cpu_line)["timestamp"])

    executor = HandleExecutor()
    async with FixtureHost() as host:
        reader = host.make_reader()

        # (a) Read LIVE Telegraf CPU sample from h15_acceptance_ledger.json
        host.write_fixture_file("/var/log/stackhand/cpu.jsonl", (live_cpu_line + "\n").encode("utf-8"))
        live_win = Window.from_datetimes(
            datetime.fromtimestamp(live_cpu_ts - 60, tz=UTC),
            datetime.fromtimestamp(live_cpu_ts + 60, tz=UTC),
        )
        live_res = await executor.execute(
            "host.load_profile",
            {"resource": "cpu", "window": live_win.model_dump(), "step": "hour"},
            reader,
            HostRuntimeContext(source_expected_steps={"cpu": 5}),
        )
        assert isinstance(live_res, Observation) and len(live_res.data) == 1

        # (b) Read SYNTHETIC E history_gen CPU + volumes through the EXACT same HandleExecutor!
        host.write_fixture_file(
            "/var/log/stackhand/cpu.jsonl", ("\n".join(bundle.jsonl_by_src["cpu"]) + "\n").encode("utf-8")
        )
        host.write_fixture_file(
            "/var/log/stackhand/volumes.jsonl",
            ("\n".join(bundle.jsonl_by_src["volumes"]) + "\n").encode("utf-8"),
        )
        synth_win = Window.from_datetimes(t0_dt - timedelta(hours=6), t0_dt)
        synth_cpu = await executor.execute(
            "host.load_profile",
            {"resource": "cpu", "window": synth_win.model_dump(), "step": "hour"},
            reader,
            HostRuntimeContext(),
        )
        assert isinstance(synth_cpu, Observation) and len(synth_cpu.data) == 1
        groups = synth_cpu.data[0]["groups"]
        assert isinstance(groups, list) and len(groups) >= 1
        first_group = groups[0]
        assert isinstance(first_group, dict)
        assert float(str(first_group["avg_pct"])) == pytest.approx(35.0, abs=0.2)

        synth_vol = await executor.execute(
            "host.volumes_usage",
            {"window": synth_win.model_dump()},
            reader,
            HostRuntimeContext(),
        )
        assert isinstance(synth_vol, Observation) and len(synth_vol.data) >= 1

        # (c) Honest GPU absence -> no-data-for-period (NEVER fabricated 0% or CPU fallback!)
        gpu_absent = await executor.execute(
            "host.load_profile",
            {"resource": "gpu", "window": synth_win.model_dump(), "step": "hour"},
            reader,
            HostRuntimeContext(),
        )
        assert isinstance(gpu_absent, HandleError) and gpu_absent.code == "no-data-for-period"

        # (d) Marked stand substitution (e.g., acc-01 GPU reading) is explicitly tagged `marked_substitution`
        marked_gpu_entry = HandleVerificationEntry(
            handle_name="host.now_inventory",
            kind="B",
            tag="host",
            actual_source="acc-01 GPU подмена стенда (is_fixture=true)",
            input_origin="marked_substitution",
            outcome_kind="observation",
            verified=True,
            summary_note="Подмена текущего GPU-замера явно помечена и не подтверждает реальное чтение GPU.",
            sample_wire=Observation(
                data=[{"gpu": "stub-gpu", "is_fixture": True}],
                observed_at="2026-12-10T12:00:00Z",
                warnings=["Тестовая подмена текущего GPU-замера стенда."],
                truncated=False,
            ).wire(),
        )
        assert marked_gpu_entry.input_origin == "marked_substitution"


# ===========================================================================
# Section 2: Joint Checks with Real A, I, U, E (`H-P7-T06`..`H-P7-T11`)
# ===========================================================================


def test_joint_h_p7_t06_dispatch_rejects_step_minute_then_fixes_to_hour(tmp_path: Path) -> None:
    """H-P7-T06 (Joint A+H+U): host.load_profile(step='minute') -> 0 executions, tool.rejected, A diagnostic (no ToolMessage) -> fix step='hour'."""
    engine, _repo, journal = _make_storage(tmp_path, "h_p7_t06.sqlite")
    try:
        journal.open_session("sess-t06", mode="work", ts="2026-12-10T09:00:00Z")
        tools = build_tools("local_agent", tags=("host",), handle_catalog=available)
        server_rec = {
            "server_id": "srv-t06",
            "server_name": "app-01",
            "ip": "192.0.2.10",
            "user": "evalbot",
            "inspected_on": "2026-12-10",
            "short_desc": "Сервер приложений",
            "full_desc": "Ubuntu 22.04",
            "tags": ["host"],
            "tags_short_desc": {"host": "Linux"},
            "tags_full_desc": {"host": "Ubuntu 22.04"},
        }
        work_state = WorkGraphState.start(
            thread_id="sess-t06",
            prompt="Покажи почасовой профиль CPU за вчера",
            received_at="2026-12-10T09:00:00Z",
            servers=[server_rec],
        )
        run = LocalAgentRunState.new_run(
            thread_id="sess-t06",
            run_id="run-t06",
            parent_call_id="del-t06",
            prompt="Собери почасовой профиль CPU за 9 декабря 2026 UTC.",
            server_record=server_rec,
            server_tags=("host",),
            server_id="srv-t06",
        )
        sink = JournalStoreDispatchSink(journal)
        exec_calls: list[ActionExecutionRequest] = []

        def _exec(req: ActionExecutionRequest) -> Observation:
            exec_calls.append(req)
            return Observation(
                data=[{"resource": "cpu", "step": "hour", "groups": [{"hour": "00:00", "avg_pct": 21.0}]}],
                period=Window(start="2026-12-09T00:00:00Z", end="2026-12-10T00:00:00Z"),
                warnings=[],
                truncated=False,
            )

        # Turn 1: invalid enum step="minute" -> rejected BEFORE handle execution!
        dec1 = dispatch_turn(
            _ollama_reply(
                tool_calls=[
                    {
                        "id": "call-t06-bad",
                        "function": {
                            "name": "host.load_profile",
                            "arguments": {
                                "resource": "cpu",
                                "window": {
                                    "start": "2026-12-09T00:00:00Z",
                                    "end": "2026-12-10T00:00:00Z",
                                },
                                "step": "minute",
                            },
                        },
                    }
                ]
            ),
            state=run,
            session_state=work_state,
            tools=tools,
            executor=_exec,
            event_sink=sink,
            meta=TurnMetadata(
                session_id="sess-t06",
                turn_id="turn-1",
                model_call_id="mc-1",
                run_id="run-t06",
                parent_call_id="del-t06",
                server_id="srv-t06",
                ts="2026-12-10T09:00:01Z",
            ),
        )
        assert dec1.kind == "retry"
        assert dec1.executed is False
        assert len(exec_calls) == 0
        assert dec1.diagnostic is not None
        assert "step" in dec1.diagnostic
        assert "hour" in dec1.diagnostic and "day" in dec1.diagnostic

        # U02 Journal: tool.rejected present, 0 tool.started / tool.finished!
        rejected = journal.list_events(scope_kind="session", scope_id="sess-t06", kind="tool.rejected")
        started = journal.list_events(scope_kind="session", scope_id="sess-t06", kind="tool.started")
        assert len(rejected) == 1
        assert len(started) == 0

        # Next ModelInput carries A's system diagnostic with field path, enum, hint & schema, NO ToolMessage!
        mi2 = assemble_local_agent_input(run, instruction="LOCAL", handle_catalog=available)
        assert isinstance(mi2.messages[0], SystemMessage)
        sys_text = str(mi2.messages[0].content)
        assert "step" in sys_text and "hour" in sys_text and "day" in sys_text
        assert '"step"' in sys_text  # Schema included in diagnostic!
        assert not any(isinstance(m, ToolMessage) for m in mi2.messages)

        # Turn 2: model fixes step="hour" -> executes & succeeds!
        dec2 = dispatch_turn(
            _ollama_reply(
                tool_calls=[
                    {
                        "id": "call-t06-ok",
                        "function": {
                            "name": "host.load_profile",
                            "arguments": {
                                "resource": "cpu",
                                "window": {
                                    "start": "2026-12-09T00:00:00Z",
                                    "end": "2026-12-10T00:00:00Z",
                                },
                                "step": "hour",
                            },
                        },
                    }
                ]
            ),
            state=run,
            session_state=work_state,
            tools=tools,
            executor=_exec,
            event_sink=sink,
            meta=TurnMetadata(
                session_id="sess-t06",
                turn_id="turn-2",
                model_call_id="mc-2",
                run_id="run-t06",
                parent_call_id="del-t06",
                server_id="srv-t06",
                ts="2026-12-10T09:00:02Z",
            ),
        )
        assert dec2.kind == "continue" and dec2.executed is True
        assert len(exec_calls) == 1
        finished = journal.list_events(scope_kind="session", scope_id="sess-t06", kind="tool.finished")
        assert len(finished) == 1
        assert finished[0].payload["outcome"] == "ok"
    finally:
        engine.dispose()


@pytest.mark.asyncio
async def test_joint_h_p7_t07_swapped_window_returns_invalid_param_zero_sftp_then_fixes(
    tmp_path: Path,
) -> None:
    """H-P7-T07 (Joint A+H+U): swapped window with +03:00/Z -> 1 execution, 0 SFTP reads, ToolMessage invalid-param -> fix succeeds."""
    engine, _repo, journal = _make_storage(tmp_path, "h_p7_t07.sqlite")
    try:
        journal.open_session("sess-t07", mode="work", ts="2026-12-10T09:00:00Z")
        tools = build_tools("local_agent", tags=("host",), handle_catalog=available)
        server_rec = {
            "server_id": "srv-t07",
            "server_name": "app-01",
            "ip": "192.0.2.10",
            "user": "evalbot",
            "inspected_on": "2026-12-10",
            "short_desc": "Сервер",
            "full_desc": "Ubuntu 22.04",
            "tags": ["host"],
            "tags_short_desc": {"host": "Linux"},
            "tags_full_desc": {"host": "Ubuntu 22.04"},
        }
        work_state = WorkGraphState.start(
            thread_id="sess-t07",
            prompt="Профиль CPU",
            received_at="2026-12-10T09:00:00Z",
            servers=[server_rec],
        )
        run = LocalAgentRunState.new_run(
            thread_id="sess-t07",
            run_id="run-t07",
            parent_call_id="del-t07",
            prompt="Собери почасовой профиль CPU.",
            server_record=server_rec,
            server_tags=("host",),
            server_id="srv-t07",
        )
        sink = JournalStoreDispatchSink(journal)
        h_executor = HandleExecutor()
        sftp_sessions_opened = 0

        async with FixtureHost() as host:
            t_sample = int(datetime(2026, 10, 26, 12, 0, 0, tzinfo=UTC).timestamp())
            host.write_fixture_file(
                "/var/log/stackhand/cpu.jsonl",
                _jsonl(
                    [
                        {
                            "name": "cpu",
                            "tags": {"cpu": "cpu-total", "kind": "metric", "src": "cpu", "v": "1"},
                            "fields": {"usage_active": 27.5, "usage_idle": 72.5},
                            "timestamp": t_sample,
                        }
                    ]
                ),
            )
            base_reader = host.make_reader()

            class CountingReader(HostReader):
                def open_session(self, timeout_s: float = 30.0, **kwargs: Any) -> Any:
                    nonlocal sftp_sessions_opened
                    sftp_sessions_opened += 1
                    return super().open_session(timeout_s, **kwargs)

            counting_reader = CountingReader(base_reader.connection, retry_delay_s=0.01)
            handle_exec_count = 0

            async def _run_handle(req: ActionExecutionRequest) -> Any:
                nonlocal handle_exec_count
                handle_exec_count += 1
                return await h_executor.execute(
                    req.name,
                    dict(req.arguments),
                    counting_reader,
                    HostRuntimeContext(),
                    role="local",
                    tags=("host",),
                )

            # Turn 1: swapped bounds keeping distinct offsets (+03:00 and Z)
            swapped_start = "2026-10-27T10:00:00+03:00"
            swapped_end = "2026-10-26T07:00:00Z"
            dec1 = await adispatch_turn(
                _ollama_reply(
                    tool_calls=[
                        {
                            "id": "call-t07-swapped",
                            "function": {
                                "name": "host.load_profile",
                                "arguments": {
                                    "resource": "cpu",
                                    "window": {"start": swapped_start, "end": swapped_end},
                                    "step": "hour",
                                },
                            },
                        }
                    ]
                ),
                state=run,
                session_state=work_state,
                tools=tools,
                executor=_run_handle,
                event_sink=sink,
                meta=TurnMetadata(
                    session_id="sess-t07",
                    turn_id="t1",
                    model_call_id="mc-1",
                    run_id="run-t07",
                    parent_call_id="del-t07",
                    server_id="srv-t07",
                    ts="2026-12-10T09:00:01Z",
                ),
            )
            assert dec1.kind == "continue" and dec1.executed is True
            assert handle_exec_count == 1
            assert sftp_sessions_opened == 0  # ZERO source/SFTP reads on swapped window!

            # Next ModelInput has ToolMessage with verbatim invalid-param preserving offsets!
            mi2 = assemble_local_agent_input(run, instruction="LOCAL", handle_catalog=available)
            tool_msgs = [m for m in mi2.messages if isinstance(m, ToolMessage)]
            assert len(tool_msgs) == 1
            assert tool_msgs[0].tool_call_id == "call-t07-swapped"
            err_body = json.loads(str(tool_msgs[0].content))
            assert err_body == {
                "code": "invalid-param",
                "comment": "Начало окна должно быть раньше конца.",
                "example": f"start={swapped_end}, end={swapped_start}",
            }

            fin1 = journal.list_events(scope_kind="session", scope_id="sess-t07", kind="tool.finished")
            assert len(fin1) == 1 and fin1[0].payload["outcome"] == "error"

            # Turn 2: model restores ordered bounds preserving original offsets -> succeeds over SFTP!
            dec2 = await adispatch_turn(
                _ollama_reply(
                    tool_calls=[
                        {
                            "id": "call-t07-fixed",
                            "function": {
                                "name": "host.load_profile",
                                "arguments": {
                                    "resource": "cpu",
                                    "window": {"start": swapped_end, "end": swapped_start},
                                    "step": "hour",
                                },
                            },
                        }
                    ]
                ),
                state=run,
                session_state=work_state,
                tools=tools,
                executor=_run_handle,
                event_sink=sink,
                meta=TurnMetadata(
                    session_id="sess-t07",
                    turn_id="t2",
                    model_call_id="mc-2",
                    run_id="run-t07",
                    parent_call_id="del-t07",
                    server_id="srv-t07",
                    ts="2026-12-10T09:00:02Z",
                ),
            )
            assert dec2.kind == "continue" and dec2.executed is True
            assert handle_exec_count == 2
            assert sftp_sessions_opened == 1
            fin2 = journal.list_events(scope_kind="session", scope_id="sess-t07", kind="tool.finished")
            assert len(fin2) == 2 and fin2[1].payload["outcome"] == "ok"
    finally:
        engine.dispose()


@pytest.mark.asyncio
async def test_joint_h_p7_t08_schema_render_token_budget_and_journal_parity(tmp_path: Path) -> None:
    """H-P7-T08 (Joint I+H+U+A): role/tag schemas (0 $ref), <=2000 GGUF tokens (both Qwen profiles), journal == next rendered prompt."""
    engine, _repo, journal = _make_storage(tmp_path, "h_p7_t08.sqlite")
    try:
        journal.open_session("sess-t08", mode="work", ts="2026-12-10T10:00:00Z")

        # 1. Verify exact role & tag tool schemas contain ZERO $ref / $defs
        for tags, expected_handles in (
            (("host",), 15),
            (("host", "web"), 20),
            (("host", "docker"), 19),
            (("host", "web", "docker"), 24),
            (("host", "unsupported:1c", "unsupported:db"), 15),
        ):
            t_list = build_tools("local_agent", tags=tags, handle_catalog=available)
            assert sum(1 for t in t_list if "." in t["function"]["name"]) == expected_handles
            assert _find_json_key(t_list, "$ref") == []
            assert _find_json_key(t_list, "$defs") == []

        insp_tools = build_tools("inspector", handle_catalog=available)
        assert sum(1 for t in insp_tools if t["function"]["name"].startswith("insp.")) == 12
        assert _find_json_key(insp_tools, "$ref") == []

        assert build_tools("orchestrator", handle_catalog=available)
        assert sum(1 for t in build_tools("orchestrator", handle_catalog=available) if "." in t["function"]["name"]) == 0
        assert sum(1 for t in build_tools("curator", handle_catalog=available) if "." in t["function"]["name"]) == 0

        # Also verify inspector/orchestrator/curator ModelInput assembly
        orch_mi = assemble_orchestrator_input(
            WorkGraphState.start(
                thread_id="sess-t08",
                prompt="Статус серверов",
                received_at="2026-12-10T10:00:00Z",
                servers=[],
            ),
            instruction="ORCH",
        )
        assert len(orch_mi.tools) == 4
        add_st = AddGraphState.from_admitted_form(
            thread_id="sess-t08-add",
            form={"conn-ip": "192.0.2.50", "conn-user": "evalbot", "description": "Хост"},
            checklist="Чек-лист",
            others=[],
        )
        assert len(assemble_inspector_input(add_st, instruction="INSP", handle_catalog=available).tools) == 14
        add_st.handoff_to_curator(
            {"full-desc": "Linux", "tags": ["host"], "tags-full-desc": {"host": "Ubuntu 22.04"}}
        )
        assert len(assemble_curator_input(add_st, instruction="CUR").tools) == 3

        # 2. Long excerpt (> 2000 tokens raw) trimmed by real GGUF token counters for BOTH candidate profiles!
        w_start = datetime(2026, 12, 10, 9, 0, 0, tzinfo=UTC)
        w_end = datetime(2026, 12, 10, 10, 0, 0, tzinfo=UTC)
        win = Window.from_datetimes(w_start, w_end)
        source_lines = [
            f"2026-12-10T09:{i // 60:02d}:{i % 60:02d}Z portal worker[{1000 + i}]: "
            f"Ошибка обработки запроса #{i:03d} upstream timeout при обращении к сервису платежей (код=502)."
            for i in range(220)
        ]
        # Add one unparsed line so a real warning is produced & preserved!
        raw_log = ("malformed-line-without-timestamp\n" + "\n".join(source_lines) + "\n").encode("utf-8")

        executor = HandleExecutor()
        async with FixtureHost() as host:
            host.write_fixture_file("/var/log/app.log", raw_log)
            reader = host.make_reader()

            for idx, (profile, renderer_name) in enumerate(
                (
                    (QWEN38_27B_PROFILE, "qwen3.8"),
                    (QWEN36_35B_A3B_PROFILE, "qwen3.5"),
                ),
                start=1,
            ):
                counter = load_text_token_counter(profile)
                bounded_res = await executor.execute(
                    "host.log_excerpt",
                    {
                        "filter": "Ошибка",
                        "window": win.model_dump(),
                        "max_lines": 220,
                        "path": "/var/log/app.log",
                    },
                    reader,
                    HostRuntimeContext(count_tokens=counter, token_limit=2000, clock=lambda: w_end),
                )
                assert isinstance(bounded_res, Observation)
                wire = bounded_res.wire()
                measured_tokens = counter(wire)
                assert 0 < measured_tokens <= 2000
                assert bounded_res.truncated is True
                assert bounded_res.observed_at == format_iso_datetime(w_end)
                assert len(bounded_res.warnings) == 1

                kept_lines = bounded_res.data[0]["lines"]
                assert isinstance(kept_lines, list) and 1 <= len(kept_lines) < 220
                # Every kept line must be an EXACT whole line from source_lines (zero mid-line splits!)
                assert kept_lines == source_lines[: len(kept_lines)]

                # Record in U02 JournalStore & extract replay record
                call_id = f"call-t08-{idx}"
                args_dict = {
                    "filter": "Ошибка",
                    "window": win.model_dump(),
                    "max_lines": 220,
                    "path": "/var/log/app.log",
                }
                journal.record_tool_started(
                    "sess-t08",
                    role="local",
                    turn_id=f"turn-{idx}",
                    model_call_id=f"mc-{idx}",
                    call_id=call_id,
                    run_id="run-t08",
                    name="host.log_excerpt",
                    args=args_dict,
                    ts=f"2026-12-10T10:00:0{idx}Z",
                )
                journal.record_tool_finished(
                    "sess-t08",
                    role="local",
                    turn_id=f"turn-{idx}",
                    model_call_id=f"mc-{idx}",
                    call_id=call_id,
                    run_id="run-t08",
                    name="host.log_excerpt",
                    args=args_dict,
                    outcome="ok",
                    result=json.loads(wire),
                    ts=f"2026-12-10T10:00:1{idx}Z",
                )
                replayed = journal.extract_replay_tool_record(
                    "sess-t08",
                    run_id="run-t08",
                    call_id=call_id,
                    expected_name="host.log_excerpt",
                    expected_args=args_dict,
                )
                assert replayed.outcome == "ok" and replayed.observation is not None
                assert replayed.observation["truncated"] is True
                assert replayed.observation["observed_at"] == bounded_res.observed_at
                assert replayed.observation["warnings"] == bounded_res.warnings
                assert replayed.observation["data"][0]["lines"] == kept_lines

                # Build next model input -> prepare_request -> render_prepared_request (exact Ollama prompt!)
                run_state = LocalAgentRunState.new_run(
                    thread_id="sess-t08",
                    run_id="run-t08",
                    parent_call_id="del-t08",
                    prompt="Проверь выдержку /var/log/app.log",
                    server_record={
                        "server_id": "srv-t08",
                        "server_name": "portal",
                        "ip": "192.0.2.50",
                        "short_desc": "Портал",
                        "full_desc": "Ubuntu 22.04",
                        "tags": ["host", "web"],
                        "tags_short_desc": {"host": "Linux", "web": "nginx"},
                        "tags_full_desc": {"host": "Ubuntu 22.04", "web": "nginx"},
                    },
                    server_tags=("host", "web"),
                    server_id="srv-t08",
                )
                run_state.history.append(
                    ExecutedActionEvent(
                        call_id=call_id,
                        name="host.log_excerpt",
                        arguments=args_dict,
                        result_content=wire,
                    )
                )
                next_mi = assemble_local_agent_input(run_state, instruction="LOCAL", handle_catalog=available)
                prepared = prepare_request(next_mi, ModelConfig(model=profile.model_tag, seed=7))
                assert _find_json_key(prepared.payload["tools"], "$ref") == []
                rendered_prompt = render_prepared_request(prepared, renderer_name)

                # Verbatim parity between journal replay and next rendered model prompt!
                assert str(kept_lines[0]) in rendered_prompt
                assert str(kept_lines[-1]) in rendered_prompt
                assert str(bounded_res.observed_at) in rendered_prompt
                assert bounded_res.warnings[0] in rendered_prompt
                assert '"truncated":true' in rendered_prompt
    finally:
        engine.dispose()


@pytest.mark.asyncio
async def test_joint_h_p7_t09_lost_confirm_reply_idempotent_single_install_and_commit(
    tmp_path: Path,
) -> None:
    """H-P7-T09 (Joint U+A+H): lost confirm reply retried with same command_id & wait_id -> 1 receipt, 1 install, 1 commit, 1 final reply."""
    engine, repo, journal = _make_storage(tmp_path, "h_p7_t09.sqlite")
    try:
        async with LifecycleFixtureHost() as host:
            host.enable_default_telegraf_records()
            manifest = build_toolkit_manifest(HostObservationProfile(tags=("host",)))
            manifest_spec = manifest_to_install_spec(manifest)
            creds = host.make_credentials()
            raw_key = host.user_key.export_private_key().decode("utf-8")

            installer = SystemToolkitInstaller(
                known_hosts=host.known_hosts_path,
                port=host.port,
                installer_path=TEST_INSTALLER_PATH,
                install_policies=TEST_INSTALL_POLICIES,
                poll_interval_s=0.05,
                retry_delay_s=0.02,
                apply_steady_config=False,
            )

            add_client = ScriptedAttemptClient(
                [
                    make_scripted_tool_reply(
                        "submit",
                        {
                            "full-desc": "Ubuntu 22.04 сервер приёмки T09.",
                            "tags": ["host"],
                            "tags-full-desc": {"host": "Ubuntu 22.04 x86_64"},
                        },
                        call_id="t09-sub",
                    ),
                    make_scripted_tool_reply(
                        "confirmation",
                        {
                            "server-name": "t09-host",
                            "short-desc": "Сервер приёмки T09",
                            "tags-short-desc": {"host": "Мониторинг Linux"},
                        },
                        call_id="t09-card",
                    ),
                ],
                provenance=ScriptedProvenance(leaf_version="h15-v1", fixture_ref="h15-t09"),
            )
            add_deps = AddGraphDeps(
                turn_runner=TurnRunner(add_client, ContextBudgetGate(QWEN38_27B_PROFILE)),
                server_repo=repo,
                journal=journal,
                installer=installer,
                install_policies=TEST_INSTALL_POLICIES,
                manifest_version="1",
                manifest_spec=manifest_spec,
                fixed_server_id="srv-t09",
                inspected_on_factory=lambda: date(2026, 12, 10),
                known_hosts=str(host.known_hosts_path),
                ssh_port=host.port,
                ssh_retry_delay_s=0.02,
                is_fixture=True,
                fixture_ref="h15-t09",
            )
            runner = LangGraphSessionRunner(add_graph=build_add_graph(add_deps))
            mgr = SessionManager(
                server_repo=repo,
                journal=journal,
                runner=runner,
                installer=installer,
            )

            adm = await mgr.register_admission(
                operation_id="op-t09",
                form=ServerFormInput.model_validate(
                    {
                        "conn-ip": "127.0.0.1",
                        "conn-user": host.allowed_user,
                        "conn-ssh-key": raw_key,
                        "description": "Сервер для проверки повторной доставки confirm",
                    }
                ),
                applicable_profiles=("host",),
            )
            sid = (
                await mgr.create_session(
                    CreateSessionRequest(command_id="cmd-t09-open", mode="add", admission_id=adm.admission_id)
                )
            ).session_id
            await mgr.wait_for_background_step(sid)
            snap_card = await mgr.get_snapshot(sid)
            assert snap_card.pending is not None and snap_card.pending.kind == "card"
            wait_id = snap_card.pending.id

            # Submit confirm, then simulate lost response by retrying the EXACT same command_id & wait_id
            req_confirm = SessionInputRequest(
                command_id="cmd-t09-confirm-1",
                input=ConfirmInput(kind="confirm", wait_id=wait_id),
            )
            receipt_first, receipt_retry = await asyncio.gather(
                mgr.submit_input(sid, req_confirm),
                mgr.submit_input(sid, req_confirm),
            )
            await mgr.wait_for_background_step(sid)
            # Post-close replay of the exact same command_id returns identical original receipt!
            receipt_post_close = await mgr.submit_input(sid, req_confirm)

            assert receipt_retry.model_dump() == receipt_first.model_dump()
            assert receipt_post_close.model_dump() == receipt_first.model_dump()
            request_records = journal.list_request_records(session_id=sid)
            assert len(request_records) == 1
            request_record = request_records[0]
            install_op_id = request_record.operation_id
            preflight_op_id = request_record.preflight_operation_id
            assert preflight_op_id == "op-t09"
            assert install_op_id is not None
            assert install_op_id != "op-t09"
            assert installer.total_install_starts == 1
            assert installer.install_starts_for(install_op_id, "srv-t09") == 1
            assert installer.install_starts_for("op-t09", "srv-t09") == 0

            snap_done = await mgr.get_snapshot(sid)
            assert snap_done.closed is not None and snap_done.closed.reason == "added"
            assert len(repo.list_servers_public()) == 1
            assert repo.list_servers_public()[0]["server_id"] == "srv-t09"
            # Exactly ONE final non-user message ("Сервер добавлен.") before closed(added)
            final_msgs = [
                ev.data.text
                for ev in snap_done.events
                if isinstance(ev.data, MessageEventData) and ev.data.speaker != "user"
            ]
            assert len(final_msgs) == 1
            assert "добавлен" in final_msgs[0].lower()
            add_client.assert_complete()
            _ = creds
    finally:
        engine.dispose()


@pytest.mark.asyncio
async def test_joint_h_p7_t10_add_then_fresh_work_chat_and_offline_replay(tmp_path: Path) -> None:
    """H-P7-T10 (Joint A+I+U+H+E): add server -> fresh event -> brand-new work chat reads live event & replays offline."""
    engine, repo, journal = _make_storage(tmp_path, "h_p7_t10.sqlite")
    try:
        async with LifecycleFixtureHost() as host:
            base_ts = int(datetime(2026, 12, 10, 15, 0, 0, tzinfo=UTC).timestamp())
            host.now_epoch = float(base_ts)

            def _emit_t10_records(h: LifecycleFixtureHost, inst: dict[str, Any]) -> None:
                _ = inst
                files = _build_ready_records_for_manifest(
                    manifest,
                    ts_s=base_ts,
                    log_error_unit="payments.service",
                    log_error_msg="H15_T10_FRESH_ERR",
                )
                log_dir = h.root / manifest.log_dir.lstrip("/")
                log_dir.mkdir(parents=True, exist_ok=True)
                for src, payload in files.items():
                    with (log_dir / f"{src}.jsonl").open("ab") as fh:
                        fh.write(payload)

            host.on_telegraf_started = _emit_t10_records
            manifest = build_toolkit_manifest(HostObservationProfile(tags=("host",)))
            manifest_spec = manifest_to_install_spec(manifest)
            raw_key = host.user_key.export_private_key().decode("utf-8")

            installer = SystemToolkitInstaller(
                known_hosts=host.known_hosts_path,
                port=host.port,
                installer_path=TEST_INSTALLER_PATH,
                install_policies=TEST_INSTALL_POLICIES,
                poll_interval_s=0.05,
                retry_delay_s=0.02,
                apply_steady_config=False,
            )

            # Path 1: Add server via real build_add_graph + SessionManager
            add_client = ScriptedAttemptClient(
                [
                    make_scripted_tool_reply(
                        "submit",
                        {
                            "full-desc": "Платёжный Linux-сервер с payments.service.",
                            "tags": ["host"],
                            "tags-full-desc": {"host": "Ubuntu 22.04"},
                        },
                        call_id="t10-sub",
                    ),
                    make_scripted_tool_reply(
                        "confirmation",
                        {
                            "server-name": "pay-01",
                            "short-desc": "Сервер платежей",
                            "tags-short-desc": {"host": "Linux"},
                        },
                        call_id="t10-card",
                    ),
                ],
                provenance=ScriptedProvenance(leaf_version="h15-v1", fixture_ref="h15-t10-add"),
            )
            add_deps = AddGraphDeps(
                turn_runner=TurnRunner(add_client, ContextBudgetGate(QWEN38_27B_PROFILE)),
                server_repo=repo,
                journal=journal,
                installer=installer,
                install_policies=TEST_INSTALL_POLICIES,
                manifest_version="1",
                manifest_spec=manifest_spec,
                fixed_server_id="srv-pay-01",
                inspected_on_factory=lambda: date(2026, 12, 10),
                known_hosts=str(host.known_hosts_path),
                ssh_port=host.port,
                ssh_retry_delay_s=0.02,
                is_fixture=True,
                fixture_ref="h15-t10-add",
            )

            # Path 2: Brand-new work chat WITHOUT resetting SQLite and with empty add history!
            win = Window.from_datetimes(
                datetime.fromtimestamp(base_ts - 60, tz=UTC),
                datetime.fromtimestamp(base_ts + 300, tz=UTC),
            )
            err_time_iso = format_iso_datetime(datetime.fromtimestamp(base_ts + 1, tz=UTC))
            work_client = ScriptedAttemptClient(
                [
                    make_scripted_tool_reply(
                        "delegate",
                        {
                            "server-name": "pay-01",
                            "prompt": (
                                f"Проверь ошибки системного журнала payments.service за {win.start} — {win.end}."
                            ),
                        },
                        call_id="t10-del-1",
                    ),
                    make_scripted_tool_reply(
                        "host.log_errors",
                        {"window": win.model_dump(), "unit": "payments.service"},
                        call_id="t10-tool-1",
                    ),
                    make_scripted_tool_reply(
                        "answer",
                        {
                            "text": (
                                f"По системному журналу ошибок pay-01 за {win.start} — {win.end} "
                                f"обнаружена 1 ошибка приоритета 3 службы payments.service в {err_time_iso}."
                            )
                        },
                        call_id="t10-local-ans-1",
                    ),
                    make_scripted_tool_reply(
                        "answer-user",
                        {
                            "text": (
                                f"На сервере pay-01 по системному журналу ошибок в {err_time_iso} "
                                "зафиксирована 1 ошибка уровня 3 у службы payments.service."
                            )
                        },
                        call_id="t10-orch-ans-1",
                    ),
                ],
                provenance=ScriptedProvenance(leaf_version="h15-v1", fixture_ref="h15-t10-work"),
            )

            def _runtime_ctx_for_target(target: Any) -> HostRuntimeContext:
                meta = installer.get_instance_metadata(target.server_id)
                assert meta is not None
                return meta.to_host_runtime_context(
                    clock=lambda: datetime.fromtimestamp(base_ts + 300, tz=UTC),
                )

            work_deps = WorkGraphDeps(
                turn_runner=TurnRunner(work_client, ContextBudgetGate(QWEN38_27B_PROFILE)),
                server_repo=repo,
                journal=journal,
                handle_executor=HandleExecutor(),
                connection_factory=lambda _target, _creds: Connection(
                    host="127.0.0.1",
                    user=host.allowed_user,
                    private_key=raw_key,
                    known_hosts=str(host.known_hosts_path),
                    port=host.port,
                ),
                host_runtime_context_factory=_runtime_ctx_for_target,
                env="eval",
                is_fixture=True,
                fixture_ref="h15-t10-work",
            )
            runner = LangGraphSessionRunner(
                add_graph=build_add_graph(add_deps),
                work_graph=build_work_graph(work_deps),
            )
            mgr = SessionManager(
                server_repo=repo,
                journal=journal,
                runner=runner,
                installer=installer,
            )

            # Execute Path 1 (Add)
            adm = await mgr.register_admission(
                operation_id="op-t10-add",
                form=ServerFormInput.model_validate(
                    {
                        "conn-ip": "127.0.0.1",
                        "conn-user": host.allowed_user,
                        "conn-ssh-key": raw_key,
                        "description": "Сервер платежей pay-01",
                    }
                ),
                applicable_profiles=("host",),
            )
            add_sid = (
                await mgr.create_session(
                    CreateSessionRequest(command_id="c-t10-add", mode="add", admission_id=adm.admission_id)
                )
            ).session_id
            await mgr.wait_for_background_step(add_sid)
            add_card = await mgr.get_snapshot(add_sid)
            assert add_card.pending is not None
            await mgr.submit_input(
                add_sid,
                SessionInputRequest(
                    command_id="c-t10-confirm",
                    input=ConfirmInput(kind="confirm", wait_id=add_card.pending.id),
                ),
            )
            await mgr.wait_for_background_step(add_sid)
            assert (await mgr.get_snapshot(add_sid)).closed is not None
            assert len(repo.list_servers_public()) == 1

            # Execute Path 2 (Brand-new Work Chat — zero reset, clean chat history!)
            work_sid = (
                await mgr.create_session(CreateSessionRequest(command_id="c-t10-work", mode="work"))
            ).session_id
            work_snap0 = await mgr.get_snapshot(work_sid)
            assert work_snap0.pending is not None
            await mgr.submit_input(
                work_sid,
                SessionInputRequest(
                    command_id="c-t10-prompt",
                    input=PromptInput(
                        kind="prompt",
                        wait_id=work_snap0.pending.id,
                        text="Какие ошибки были у payments.service на pay-01?",
                    ),
                ),
            )
            await mgr.wait_for_background_step(work_sid)
            work_snap1 = await mgr.get_snapshot(work_sid)
            add_client.assert_complete()
            work_client.assert_complete()

            # Verify Russian reply has verifiable fact, timestamp, and human-readable source
            replies = [
                ev.data.text
                for ev in work_snap1.events
                if isinstance(ev.data, MessageEventData) and ev.data.speaker == "assistant"
            ]
            assert replies and "payments.service" in replies[-1]
            assert err_time_iso in replies[-1]
            assert "системному журналу" in replies[-1].lower()

            # Verify U02 -> E offline replay reproduces exact observation with 0 SSH!
            fin_events = journal.list_events(scope_kind="session", scope_id=work_sid, kind="tool.finished")
            tool_ev = next(e for e in fin_events if e.call_id == "t10-tool-1")
            assert tool_ev.run_id is not None
            replay_rec = journal.extract_replay_tool_record(
                work_sid,
                run_id=tool_ev.run_id,
                call_id="t10-tool-1",
                expected_name="host.log_errors",
                expected_args={"window": win.model_dump(), "unit": "payments.service"},
            )
            assert replay_rec.outcome == "ok" and replay_rec.observation is not None
            assert replay_rec.observation["data"][0]["unit"] == "payments.service"
            assert replay_rec.observation["data"][0]["priority"] == 3
            assert replay_rec.observation["data"][0]["count"] == 1
    finally:
        engine.dispose()


@pytest.mark.asyncio
async def test_joint_h_p7_t11_install_fault_rollback_and_unreachable_server_delete(
    tmp_path: Path,
) -> None:
    """H-P7-T11 (Joint U+H): install fault rolls back cleanly (0 rows, 0 residuals); unreachable server delete removes row with warning & preserves archive."""
    engine, repo, journal = _make_storage(tmp_path, "h_p7_t11.sqlite")
    try:
        # Part A: Install fault after writing config -> full rollback -> 0 SQLite rows, 0 toolkit residuals, foreign file intact
        async with LifecycleFixtureHost() as host:
            foreign_file = host.root / "etc/foreign-app.conf"
            foreign_file.parent.mkdir(parents=True, exist_ok=True)
            foreign_file.write_text("keep-me=1\n", encoding="utf-8")

            manifest = build_toolkit_manifest(HostObservationProfile(tags=("host",)))
            manifest_spec = manifest_to_install_spec(manifest)
            creds = host.make_credentials()

            fault_installer = SystemToolkitInstaller(
                known_hosts=host.known_hosts_path,
                port=host.port,
                installer_path=TEST_INSTALLER_PATH,
                install_policies=TEST_INSTALL_POLICIES,
                poll_interval_s=0.05,
                retry_delay_s=0.02,
                fault_after_step="write_telegraf_config",
            )
            coord = InstallCommitCoordinator(servers=repo, journal=journal, installer=fault_installer)
            fault_res = await coord.execute_confirmed_install(
                operation_id="op-t11-fault",
                session_id="sess-t11-fault",
                card_revision=1,
                manifest_spec=manifest_spec,
                credentials=creds,
                server_name="fault-srv",
                short_desc="Сервер со сбоем",
                full_desc="Ubuntu 22.04",
                tags=("host",),
                tags_short_desc={"host": "Linux"},
                tags_full_desc={"host": "Ubuntu 22.04"},
                inspected_on=date(2026, 12, 10),
                server_id="srv-t11-fault",
            )
            assert fault_res.close_reason == "install_failed"
            assert fault_res.server_committed is False
            assert fault_res.residual == ()
            assert repo.list_servers_public() == []
            assert not (host.root / "etc/stackhand").exists()
            assert not (host.root / "var/lib/stackhand").exists()
            assert not (host.root / "etc/telegraf/telegraf.d/stackhand.conf").exists()
            assert foreign_file.read_text(encoding="utf-8") == "keep-me=1\n"

            # Part B: Commit a working server, save a work chat archive, then stop host & delete unreachable server!
            host.enable_default_telegraf_records()
            ok_installer = SystemToolkitInstaller(
                known_hosts=host.known_hosts_path,
                port=host.port,
                installer_path=TEST_INSTALLER_PATH,
                install_policies=TEST_INSTALL_POLICIES,
                poll_interval_s=0.05,
                retry_delay_s=0.02,
                apply_steady_config=False,
            )
            ok_coord = InstallCommitCoordinator(servers=repo, journal=journal, installer=ok_installer)
            ok_res = await ok_coord.execute_confirmed_install(
                operation_id="op-t11-ok",
                session_id="sess-t11-ok",
                card_revision=1,
                manifest_spec=manifest_spec,
                credentials=creds,
                server_name="offline-srv",
                short_desc="Сервер для проверки удаления офлайн",
                full_desc="Ubuntu 22.04",
                tags=("host",),
                tags_short_desc={"host": "Linux"},
                tags_full_desc={"host": "Ubuntu 22.04"},
                inspected_on=date(2026, 12, 10),
                server_id="srv-t11-offline",
            )
            assert ok_res.close_reason == "added" and ok_res.server_committed is True
            confirmed_r = ok_installer._confirmed_receipts[("op-t11-ok", "srv-t11-offline")]
            assert validate_install_receipt(
                confirmed_r,
                expected_operation_id="op-t11-ok",
                expected_server_id="srv-t11-offline",
                manifest_spec=manifest_spec,
            ).valid

            # Persist an archived work session before deletion (must survive server delete!)
            journal.open_session("sess-archive-t11", mode="work", ts="2026-12-10T11:00:00Z")
            journal.close_session(
                "sess-archive-t11",
                reason="answer_limit",
                ts="2026-12-10T11:05:00Z",
            )
            saved_port = host.port
            saved_kh = host.known_hosts_path

        # Host SSH server is now STOPPED (unreachable)!
        remover = SystemServerRemover(
            known_hosts=saved_kh,
            port=saved_port,
            installer_path=TEST_INSTALLER_PATH,
            retry_delay_s=0.01,
            uninstall_timeout_s=5.0,
        )
        deleter = ServerDeletionService(servers=repo, journal=journal, remover=remover, uninstall_timeout_s=5.0)
        del_out = await deleter.delete_server("srv-t11-offline", delete_operation_id="del-op-t11")

        assert del_out.host_reachable is False
        assert del_out.cleanup_outcome == "host_unreachable"
        assert del_out.warning is not None and "логгер" in del_out.warning.lower()
        assert repo.list_servers_public() == []  # Row removed from active list!

        # Journal recorded server.deleted AND pre-existing chat archive is intact!
        del_events = journal.list_events(scope_kind="operation", scope_id="del-op-t11", kind="server.deleted")
        assert len(del_events) == 1
        assert del_events[0].payload["host_reachable"] is False
        archive_events = journal.list_events(scope_kind="session", scope_id="sess-archive-t11")
        assert len(archive_events) >= 2
    finally:
        engine.dispose()
