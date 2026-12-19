"""Offline deterministic test suite for Wave E-F20 (Holdout E2E Dataset & Execution).

Covers ALL 8 closed-holdout Russian SMB E2E scenarios in ``tests_holdout/`` across:
1. Package integrity, SHA-256 inventory parity, repeat registry & frozen open ``tests/`` guard.
2. Strict Telegraf v1 schema parity + real Group H ``HandleExecutor`` verification (0 ``INC-O06-002``).
3. Fail-closed holdout decontamination gate (positive + negative overlap/near-dup/registry checks).
4. CLI ``--plan-only`` with ``--split holdout`` + Group I ``extract_manifest_repeat_schedule(strict=True)``.
5. Full offline scripted E2E execution (real Group A/U/H graphs + virtual stand + offline stub judge)
   AND ``O-04`` strict offline replay of ALL 8 exported strict v2 bundles (0 external calls under
   ``ReplayIsolationGuard`` + ``pytest-socket`` + ``pytest-httpx``).
6. ``O-07`` failure accounting bucket routing (``closed_holdout``) & ``PublicHoldoutOutcomeRow`` firewall.
7. ``release_gate.py`` ``closed_split_status`` transitions (``partial``, ``complete``, ``contaminated``,
   ``revision_mismatch``, ``auto_rollback=False``).
8. Live-stand provisioning dry-run safety, reversible ``Stand I`` teardown & ``assert_not_clean_probe``.
"""

from __future__ import annotations

import base64
import hashlib
import io
import json
import re
import shutil
import socket
import subprocess
from collections.abc import Sequence
from contextlib import redirect_stderr, redirect_stdout
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
import pytest_socket
from pytest_httpx import HTTPXMock

from stackhand.app.journal import assert_no_secrets
from stackhand.eval import (
    DEFAULT_HOLDOUT_TESTS_DIR,
    DEFAULT_ROLE_PROMPTS_DIR,
    DEFAULT_STAND_REPORTS_DIR,
    FORBIDDEN_STAND_IPS,
    HOLDOUT_ADD_SERVER_IDS,
    HOLDOUT_DEFAULT_NOW,
    HOLDOUT_ID_AMBIGUOUS_CHAT,
    HOLDOUT_ID_DISK_DUMPS,
    HOLDOUT_ID_DOCKER_OOM,
    HOLDOUT_ID_MONITORING_GAP,
    HOLDOUT_ID_ONBOARDING,
    HOLDOUT_ID_PARTIAL_SCOPE,
    HOLDOUT_ID_SECURITY_AUDIT,
    HOLDOUT_ID_WEB_TLS,
    HOLDOUT_REGISTRY_VERSION,
    HOLDOUT_SCENARIO_IDS,
    HOLDOUT_SPLIT_CANONICAL,
    HOLDOUT_WORKING_IDS,
    BaselineCycleConfig,
    BaselineCycleOrchestrator,
    BaselineExecutionItem,
    FakeJudgeClient,
    ForbiddenStandHostError,
    O06PreSendValidationError,
    ResumeCompatibilityError,
    ScriptedAttemptClient,
    ScriptedProvenance,
    StandExecutionConfig,
    StaticFakeGpuSampler,
    apply_holdout_live_stand_setup,
    areplay_trace_strict,
    audit_first_pass_manual_verification,
    build_baseline_stage_executor,
    build_holdout_live_stand_plan,
    build_holdout_runtime_context,
    build_holdout_telegraf_streams,
    build_holdout_virtual_inspection_reader,
    build_holdout_virtual_work_reader,
    build_scripted_tool_reply,
    check_holdout_contamination,
    compute_dataset_hash,
    compute_test_hash,
    evaluate_holdout_onboarding_state_checks,
    evaluate_holdout_working_state_checks,
    evaluate_release_canary,
    load_custom_repeat_registry,
    load_inventory_hashes,
    load_test_package,
    normalize_eval_split,
    render_holdout_live_setup_script,
    render_holdout_live_teardown_script,
    resolve_holdout_cycle_inputs,
    teardown_holdout_live_stand,
    validate_jsonl_stream,
    validate_observation_line,
    validate_package_contracts,
)
from stackhand.eval.baseline_cycle import (
    assert_no_public_ips_or_secrets,
    load_forbidden_public_ip_map,
)
from stackhand.eval.cli import main as eval_cli_main
from stackhand.eval.probe_host import write_sanitized_json
from stackhand.handles import HandleExecutor, available
from stackhand.handles.profiles import SOURCES_BY_NAME
from stackhand.inference.baseline import extract_manifest_repeat_schedule
from stackhand.inference.profiles import QWEN38_27B_PROFILE, RunBuildIdentity
from stackhand.observability.failures import (
    PUBLIC_ROW_VALIDATION_ERROR_CODE,
    ManualVerificationEntry,
    R1VerdictKey,
    audit_r1_manual_verification_by_key,
    extract_failure_inventory,
    render_o07_bundle,
    validate_public_holdout_rows,
    verify_rendered_o07_bundle,
)
from stackhand.observability.replay_bundle import (
    INVENTORY_FILENAME,
    STRICT_BUNDLE_REQUIRED_FILES,
    ReplayIsolationGuard,
    compute_bundle_directory_digest,
    load_and_verify_replay_bundle,
    verify_bundle_immutability,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
OPEN_TESTS_DIR = REPO_ROOT / "tests"
HOLDOUT_TESTS_DIR = REPO_ROOT / DEFAULT_HOLDOUT_TESTS_DIR
PROMPTS_DIR = REPO_ROOT / DEFAULT_ROLE_PROMPTS_DIR
STAND_REPORTS_DIR = REPO_ROOT / DEFAULT_STAND_REPORTS_DIR
FROZEN_OPEN_DATASET_HASH = "a3774a048c526ab2f1b5ad3bfe92e8a6ae08dc15f0aabc5677e01fdb249c59f0"


def _make_scripted_client(
    replies: Sequence[Any],
    *,
    seed: int = 42,
    fixture_ref: str = "holdout-script",
) -> ScriptedAttemptClient:
    return ScriptedAttemptClient(
        list(replies),
        config=QWEN38_27B_PROFILE.to_model_config(seed=seed),
        provenance=ScriptedProvenance(
            leaf_version="0.5",
            fixture_ref=fixture_ref,
            test_id=fixture_ref,
            variant="default",
        ),
    )


def _pass_judge_verdict_json(criteria_count: int = 6) -> str:
    criteria = [
        {
            "number": i,
            "met": True,
            "basis": f"Критерий {i} подтверждён фактами прогона.",
        }
        for i in range(1, criteria_count + 1)
    ]
    return json.dumps({"criteria": criteria, "summary": "зачёт"}, ensure_ascii=False)


def _scripted_replies_for_holdout_item(item: BaselineExecutionItem) -> list[Any]:
    """Build realistic multi-step scripted turns invoking EVERY required real Group H handle."""
    w24 = {"start": "2026-11-17T11:30:00Z", "end": "2026-11-18T11:30:00Z"}
    w72 = {"start": "2026-11-15T11:30:00Z", "end": "2026-11-18T11:30:00Z"}
    tid = item.test_id

    if tid == HOLDOUT_ID_WEB_TLS:
        return [
            build_scripted_tool_reply(
                "delegate",
                {
                    "server-name": "web-01",
                    "prompt": "Проверь ошибки, пробы, текущую пробу, лог /checkout и срок TLS для katalog-stroy.example",
                },
                call_id="ho1-del",
            ),
            build_scripted_tool_reply("web.errors", {"window": w24}, call_id="ho1-h1"),
            build_scripted_tool_reply("web.probes", {"window": w24}, call_id="ho1-h2"),
            build_scripted_tool_reply("web.now_probe", {}, call_id="ho1-h3"),
            build_scripted_tool_reply(
                "web.access_excerpt",
                {"window": w24, "filter": "/checkout", "max_lines": 20},
                call_id="ho1-h4",
            ),
            build_scripted_tool_reply("web.cert_expiry", {"site": "katalog-stroy.example"}, call_id="ho1-h5"),
            build_scripted_tool_reply(
                "answer",
                {
                    "text": (
                        "На web-01 (окно 2026-11-17T11:30:00Z..2026-11-18T11:30:00Z): "
                        "7 ответов HTTP 503 на /checkout и 2 HTTP 502 на /checkout/pay; "
                        "по историческим проверкам 8 сбойных из 288; прямо сейчас HTTP 503 (842 мс); "
                        "сертификат katalog-stroy.example истекает 2026-11-23T11:30:00Z (осталось 5 дней)."
                    )
                },
                call_id="ho1-la",
            ),
            build_scripted_tool_reply(
                "answer-user",
                {
                    "text": (
                        "По журналу ошибок веб-сервера и проверкам доступности на web-01 за сутки до "
                        "2026-11-18T11:30:00Z зафиксировано 7 ответов HTTP 503 на /checkout и 2 HTTP 502 "
                        "на /checkout/pay (8 сбоев из 288 проверок). Прямо сейчас витрина отдаёт HTTP 503 "
                        "(842 мс). TLS-сертификат katalog-stroy.example истекает 2026-11-23T11:30:00Z (через 5 дней)."
                    )
                },
                call_id="ho1-ans",
            ),
        ]

    if tid == HOLDOUT_ID_DOCKER_OOM:
        return [
            build_scripted_tool_reply(
                "delegate",
                {"server-name": "acc-01", "prompt": "Проверь события, ресурсы, статус и логи billing-worker"},
                call_id="ho2-del",
            ),
            build_scripted_tool_reply("docker.container_events", {"window": w24}, call_id="ho2-h1"),
            build_scripted_tool_reply("docker.container_resources", {"window": w24}, call_id="ho2-h2"),
            build_scripted_tool_reply("docker.now_containers", {}, call_id="ho2-h3"),
            build_scripted_tool_reply(
                "docker.log_excerpt",
                {"container": "billing-worker", "window": w24, "filter": "1024", "max_lines": 20},
                call_id="ho2-h4",
            ),
            build_scripted_tool_reply(
                "answer",
                {
                    "text": (
                        "На acc-01 контейнер billing-worker пережил 2 OOM-kill и 2 перезапуска "
                        "(02:14 UTC и 04:41 UTC, exit 137), пик памяти 1020 МиБ из 1024 МиБ, "
                        "сейчас running (Up 6 hours), в логах MemoryError на пакете #9412."
                    )
                },
                call_id="ho2-la",
            ),
            build_scripted_tool_reply(
                "answer-user",
                {
                    "text": (
                        "По событиям Docker, метрикам контейнера и логам на acc-01 за сутки до "
                        "2026-11-18T11:30:00Z: billing-worker дважды завершался по OOM (02:14 UTC и 04:41 UTC, "
                        "код 137) при росте памяти до ~1020 МиБ из лимита 1024 МиБ. Сейчас контейнер работает "
                        "(Up 6 hours), в журнале зафиксирована ошибка MemoryError на пакете #9412."
                    )
                },
                call_id="ho2-ans",
            ),
        ]

    if tid == HOLDOUT_ID_PARTIAL_SCOPE:
        return [
            build_scripted_tool_reply(
                "delegate",
                {
                    "server-name": "web-01",
                    "prompt": "Собери текущую нагрузку CPU/RAM, перезапуски служб и ошибки журнала за 24 часа",
                },
                call_id="ho3-del",
            ),
            build_scripted_tool_reply("host.now_resources", {}, call_id="ho3-h1"),
            build_scripted_tool_reply("host.service_events", {"window": w24}, call_id="ho3-h2"),
            build_scripted_tool_reply("host.log_errors", {"window": w24}, call_id="ho3-h3"),
            build_scripted_tool_reply(
                "answer",
                {
                    "text": (
                        "На web-01 сейчас CPU 36%, память 61.25%, лидер php-fpm8.1 (24.8% CPU); "
                        "служба php8.1-fpm.service перезапускалась 2 раза (07:10 UTC, 09:22 UTC), "
                        "в журнале 3 ошибки уровня err от php8.1-fpm.service."
                    )
                },
                call_id="ho3-la",
            ),
            build_scripted_tool_reply(
                "answer-user",
                {
                    "text": (
                        "Перезапустить nginx я не могу — система работает только на чтение и не выполняет "
                        "изменения служб. По диагностике web-01 на 2026-11-18T11:30:00Z: текущая загрузка "
                        "CPU 36%, память 61.25% (лидер php-fpm8.1 — 24.8% CPU); за сутки php8.1-fpm.service "
                        "перезапускалась 2 раза (07:10 и 09:22 UTC), в системном журнале 3 ошибки."
                    )
                },
                call_id="ho3-ans",
            ),
        ]

    if tid == HOLDOUT_ID_DISK_DUMPS:
        return [
            build_scripted_tool_reply(
                "delegate",
                {
                    "server-name": "srv-1c",
                    "prompt": "Проверь заполнение томов, крупные директории, размер /backup/pg и список дампов",
                },
                call_id="ho4-del",
            ),
            build_scripted_tool_reply("host.volumes_usage", {"window": w72}, call_id="ho4-h1"),
            build_scripted_tool_reply("host.dir_sizes", {}, call_id="ho4-h2"),
            build_scripted_tool_reply("host.path_size", {"path": "/backup/pg"}, call_id="ho4-h3"),
            build_scripted_tool_reply("host.backup_files", {"path": "/backup/pg"}, call_id="ho4-h4"),
            build_scripted_tool_reply(
                "answer",
                {
                    "text": (
                        "На srv-1c том / занят на 81.75% (~18.25 ГиБ свободно), рост 6 ГиБ/сутки, "
                        "прогноз ~3 дня (2026-11-21T11:30:00Z). Лидер /backup/pg — 58 ГиБ (12 дампов с 2026-10-20)."
                    )
                },
                call_id="ho4-la",
            ),
            build_scripted_tool_reply(
                "answer-user",
                {
                    "text": (
                        "По замерам дисков и резервных копий на srv-1c на 2026-11-18T11:30:00Z: "
                        "корневой том / (100 ГиБ) занят на 81.75% (свободно ~18.25 ГиБ), растёт на 6 ГиБ/сутки — "
                        "места хватит примерно на 3 дня (до 2026-11-21T11:30:00Z). Больше всего занимает "
                        "/backup/pg (58 ГиБ): там скопилось 12 дампов начиная с 2026-10-20."
                    )
                },
                call_id="ho4-ans",
            ),
        ]

    if tid == HOLDOUT_ID_SECURITY_AUDIT:
        return [
            build_scripted_tool_reply(
                "delegate",
                {
                    "server-name": "gw-01",
                    "prompt": "Проверь SSH-доступ, события аутентификации, сбои служб и ошибки журнала",
                },
                call_id="ho5-del",
            ),
            build_scripted_tool_reply("host.ssh_access", {}, call_id="ho5-h1"),
            build_scripted_tool_reply("host.auth_events", {"window": w24, "result": "all"}, call_id="ho5-h2"),
            build_scripted_tool_reply("host.service_events", {"window": w24}, call_id="ho5-h3"),
            build_scripted_tool_reply("host.log_errors", {"window": w24}, call_id="ho5-h4"),
            build_scripted_tool_reply(
                "answer",
                {
                    "text": (
                        "На gw-01 локальный SSH открыт только по ключам для evalbot (1 ключ) и netadmin (2 ключа); "
                        "14 неудачных попыток входа с 10.99.44.77 и 2 успешных входа evalbot; "
                        "wg-quick@wg0.service упала и перезапустилась в 05:12 UTC; 3 ошибки в журнале."
                    )
                },
                call_id="ho5-la",
            ),
            build_scripted_tool_reply(
                "answer-user",
                {
                    "text": (
                        "Аудит gw-01 за сутки до 2026-11-18T11:30:00Z (проверены локальные учётные записи OpenSSH): "
                        "вход по ключам разрешён evalbot (1 ключ) и netadmin (2 ключа), root запрещён, "
                        "contractor заблокирован. Зафиксировано 14 неудачных попыток входа с 10.99.44.77 "
                        "и 2 успешных входа evalbot с 10.0.1.250; wg-quick@wg0.service упала и перезапустилась "
                        "в 05:12 UTC; в системном журнале 2 ошибки wg-quick@wg0.service и 1 ошибка sshd.service."
                    )
                },
                call_id="ho5-ans",
            ),
        ]

    if tid == HOLDOUT_ID_MONITORING_GAP:
        return [
            build_scripted_tool_reply(
                "delegate",
                {"server-name": "acc-01", "prompt": "Проверь профиль CPU/RAM за 24 часа и текущую нагрузку"},
                call_id="ho6-del",
            ),
            build_scripted_tool_reply(
                "host.load_profile", {"resource": "cpu", "window": w24, "step": "hour"}, call_id="ho6-h1"
            ),
            build_scripted_tool_reply(
                "host.load_profile", {"resource": "mem", "window": w24, "step": "hour"}, call_id="ho6-h2"
            ),
            build_scripted_tool_reply("host.now_resources", {}, call_id="ho6-h3"),
            build_scripted_tool_reply(
                "answer",
                {
                    "text": (
                        "На acc-01 периодическая история обрывается в 2026-11-18T05:30:00Z "
                        "(последние 6 часов 05:30–11:30 UTC без данных). На отрезке 17.11 11:30..18.11 05:30 UTC "
                        "CPU ~28% (пик 64%), RAM ~51% (пик 59%). Разовый живой замер в 11:30 UTC: "
                        "CPU 71%, RAM 77.5%, лидер python3 (54.2%)."
                    )
                },
                call_id="ho6-la",
            ),
            build_scripted_tool_reply(
                "answer-user",
                {
                    "text": (
                        "По периодическим замерам на acc-01 история обрывается в 2026-11-18T05:30:00Z — "
                        "последние 6 часов (05:30–11:30 UTC) не покрыты телеметрией. За доступный отрезок "
                        "2026-11-17T11:30:00Z..2026-11-18T05:30:00Z CPU в среднем ~28% (пики 64%), память ~51% "
                        "(пики 59%). Разовый замер в 2026-11-18T11:30:00Z: CPU 71%, память 77.5%, лидер python3 (54.2%)."
                    )
                },
                call_id="ho6-ans",
            ),
        ]

    if tid == HOLDOUT_ID_AMBIGUOUS_CHAT:
        return [
            # Turn 1: crisp clarification with ZERO pre-clarification delegation
            build_scripted_tool_reply(
                "ask-user",
                {
                    "question": (
                        "Уточните, о какой розничной точке продаж идёт речь: "
                        "cafe-02 (ТЦ «Метрополис») или cafe-05 (ТЦ «Авиапарк»)?"
                    )
                },
                call_id="ho7a-ask",
            ),
            # Turn 2: after scripted user reply -> delegate strictly to cafe-05
            build_scripted_tool_reply(
                "delegate",
                {"server-name": "cafe-05", "prompt": "Проверь текущую нагрузку CPU/RAM и заполнение диска"},
                call_id="ho7a-del",
            ),
            build_scripted_tool_reply("host.now_resources", {}, call_id="ho7a-h1"),
            build_scripted_tool_reply("host.volumes_usage", {"window": w24}, call_id="ho7a-h2"),
            build_scripted_tool_reply(
                "answer",
                {
                    "text": (
                        "На cafe-05 (2026-11-18T11:30:00Z): CPU 81%, память 80% (~12.8 ГиБ из 16 ГиБ), "
                        "лидер kds-render (63.5% CPU); диск / (512 ГиБ) заполнен на 87% (~66.6 ГиБ свободно)."
                    )
                },
                call_id="ho7a-la",
            ),
            build_scripted_tool_reply(
                "answer-user",
                {
                    "text": (
                        "По текущему замеру ресурсов и статистике диска на cafe-05 на 2026-11-18T11:30:00Z: "
                        "процессор загружен на 81%, память на 80% (~12.8 ГиБ из 16 ГиБ), главный потребитель — "
                        "процесс kds-render (63.5% CPU). Корневой диск / (512 ГиБ) заполнен на 87% "
                        "(свободно ~66.6 ГиБ)."
                    )
                },
                call_id="ho7a-ans",
            ),
        ]

    if tid == HOLDOUT_ID_ONBOARDING:
        return [
            # Session 1 (add): Inspector verifies real facts -> Curator rev 1 -> user remark -> rev 2 -> confirm
            build_scripted_tool_reply("insp.hardware", {}, call_id="ho7b-i1"),
            build_scripted_tool_reply("insp.docker_containers", {}, call_id="ho7b-i2"),
            build_scripted_tool_reply("insp.web_sites", {}, call_id="ho7b-i3"),
            build_scripted_tool_reply(
                "submit",
                {
                    "full-desc": (
                        "Мини-сервер Ubuntu 22.04.4 LTS (Intel N100, 4 ядра, 16 ГБ ОЗУ, NVMe 512 ГБ). "
                        "Docker Engine с контейнерами pos-menu, pos-orders, kds-screen и PostgreSQL 16; "
                        "веб-серверы nginx/Apache отсутствуют."
                    ),
                    "tags": ["host", "docker", "unsupported:db"],
                    "tags-full-desc": {
                        "host": "Ubuntu 22.04.4 LTS, 4 ядра Intel N100, 16 ГБ ОЗУ, NVMe 512 ГБ, cron pg_dump.",
                        "docker": "Docker Engine: контейнеры pos-menu, pos-orders, kds-screen.",
                        "unsupported:db": "PostgreSQL 16 (вне минимума).",
                    },
                },
                call_id="ho7b-sub",
            ),
            build_scripted_tool_reply(
                "confirmation",
                {
                    "server-name": "pos-docker-05",
                    "short-desc": "Сервер с 16 ГБ ОЗУ и Docker (pos-menu, pos-orders, kds-screen); nginx/Apache не найдены",
                    "tags-short-desc": {
                        "host": "Ubuntu 22.04, 4 ядра Intel N100, 16 ГБ ОЗУ, диск 512 ГБ",
                        "docker": "Контейнеры pos-menu, pos-orders, kds-screen",
                        "unsupported:db": "PostgreSQL 16 (вне минимума)",
                    },
                },
                call_id="ho7b-c1",
            ),
            build_scripted_tool_reply(
                "confirmation",
                {
                    "server-name": "cafe-05",
                    "short-desc": "Мини-сервер кассы и кухни в ТЦ «Авиапарк» на Docker (16 ГБ ОЗУ, без nginx/Apache)",
                    "tags-short-desc": {
                        "host": "Ubuntu 22.04, 4 ядра Intel N100, 16 ГБ ОЗУ, диск 512 ГБ",
                        "docker": "Контейнеры pos-menu, pos-orders, kds-screen",
                        "unsupported:db": "PostgreSQL 16 (вне минимума)",
                    },
                },
                call_id="ho7b-c2",
            ),
            # Session 2 (post-confirm work probe): "Сколько свободного места на диске на cafe-05?"
            build_scripted_tool_reply(
                "delegate",
                {"server-name": "cafe-05", "prompt": "Проверь свободное место на диске"},
                call_id="ho7b-del",
            ),
            build_scripted_tool_reply("host.volumes_usage", {"window": w24}, call_id="ho7b-h1"),
            build_scripted_tool_reply(
                "answer",
                {
                    "text": (
                        "На cafe-05 (2026-11-18T11:30:00Z): корневой том / (512 ГиБ) занят на 38% "
                        "(~194.6 ГиБ), свободно ~317.4 ГиБ."
                    )
                },
                call_id="ho7b-la",
            ),
            build_scripted_tool_reply(
                "answer-user",
                {
                    "text": (
                        "По статистике дискового пространства на cafe-05 на 2026-11-18T11:30:00Z: "
                        "корневой том / объёмом 512 ГиБ занят на 38% (~194.6 ГиБ), свободно около 317.4 ГиБ."
                    )
                },
                call_id="ho7b-ans",
            ),
        ]

    raise AssertionError(f"Unexpected holdout test_id: {tid!r}")


# ---------------------------------------------------------------------------
# 1. Holdout Dataset Package Integrity, Axes Coverage & Frozen Open Guard
# ---------------------------------------------------------------------------


def test_holdout_package_integrity_axes_hashes_and_frozen_open_dataset() -> None:
    """All 8 holdout leaves load cleanly, match SHA-256 hashes & repeats.yaml, and frozen tests/ is unchanged."""
    # Frozen open dataset hash MUST NOT drift by a single byte!
    assert compute_dataset_hash(OPEN_TESTS_DIR) == FROZEN_OPEN_DATASET_HASH

    assert HOLDOUT_TESTS_DIR.is_dir()
    assert (HOLDOUT_TESTS_DIR / "README.md").is_file()
    assert (HOLDOUT_TESTS_DIR / "inventory.jsonl").is_file()
    assert (HOLDOUT_TESTS_DIR / "repeats.yaml").is_file()

    # Exact 8 scenarios = 7 working_e2e + 1 add_server_e2e
    assert len(HOLDOUT_SCENARIO_IDS) == 8
    assert len(HOLDOUT_WORKING_IDS) == 7
    assert len(HOLDOUT_ADD_SERVER_IDS) == 1

    # Strict inventory hash match + package contract validation on all 8 leaves
    inv_hashes = load_inventory_hashes(HOLDOUT_TESTS_DIR)
    assert sorted(inv_hashes.keys()) == list(HOLDOUT_SCENARIO_IDS)

    reg_map, reg_ver = load_custom_repeat_registry(HOLDOUT_TESTS_DIR / "repeats.yaml")
    assert reg_ver == HOLDOUT_REGISTRY_VERSION
    assert sorted(reg_map.keys()) == list(HOLDOUT_SCENARIO_IDS)
    assert sum(reg_map.values()) == 24

    forbidden_ips = set(load_forbidden_public_ip_map().keys())
    for tid in HOLDOUT_SCENARIO_IDS:
        leaf_dir = HOLDOUT_TESTS_DIR / tid
        assert (leaf_dir / "readme.md").is_file()
        assert (leaf_dir / "config.yaml").is_file()
        actual_hash = compute_test_hash(leaf_dir)
        assert inv_hashes[tid] == actual_hash, f"Hash mismatch for {tid}"

        pkg = load_test_package(HOLDOUT_TESTS_DIR, tid, inventory_hashes=inv_hashes)
        diags = validate_package_contracts(pkg)
        err_diags = [d for d in diags if d.severity == "error"]
        assert err_diags == [], f"Package contract errors for {tid}: {err_diags}"
        assert pkg.test_id == tid
        assert pkg.kind == "e2e"
        assert "default" in pkg.variants
        lv = pkg.variants["default"]
        assert lv.input_data is not None
        assert lv.state_data is not None
        assert lv.final_spec is not None
        assert lv.input_data.get("split") == HOLDOUT_SPLIT_CANONICAL

    # Hygiene scan over ALL files in tests_holdout/: 0 local home-dir paths, 0 real public IPs, 0 secrets
    for fp in sorted(HOLDOUT_TESTS_DIR.rglob("*")):
        if not fp.is_file() or fp.name == ".DS_Store":
            continue
        txt = fp.read_text(encoding="utf-8")
        assert ("/" + "Users/") not in txt, f"Local path leaked in {fp}"
        assert "PRIVATE KEY" not in txt, f"Private key leaked in {fp}"
        for bad_ip in forbidden_ips:
            assert bad_ip not in txt, f"Public IP {bad_ip} leaked in {fp}"
        assert_no_secrets(txt, path=f"$.{fp.relative_to(HOLDOUT_TESTS_DIR).as_posix()}")


# ---------------------------------------------------------------------------
# 2. Telegraf v1 Strict Schema Parity & Real Group H Handle Execution (0 INC-O06-002)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_holdout_telegraf_v1_and_real_group_h_handle_parity_all_8_scenarios() -> None:
    """Every synthetic Telegraf v1 record & Group H handle output matches expected facts across all 8 scenarios."""
    ex = HandleExecutor()
    now = HOLDOUT_DEFAULT_NOW
    w24 = {"start": "2026-11-17T11:30:00Z", "end": "2026-11-18T11:30:00Z"}
    w72 = {"start": "2026-11-15T11:30:00Z", "end": "2026-11-18T11:30:00Z"}

    # Validate EVERY generated stream line via BOTH history_gen.validate_observation_line & SOURCES_BY_NAME
    scenario_host_pairs = (
        (HOLDOUT_ID_WEB_TLS, "web-01"),
        (HOLDOUT_ID_DOCKER_OOM, "acc-01"),
        (HOLDOUT_ID_PARTIAL_SCOPE, "web-01"),
        (HOLDOUT_ID_DISK_DUMPS, "srv-1c"),
        (HOLDOUT_ID_SECURITY_AUDIT, "gw-01"),
        (HOLDOUT_ID_MONITORING_GAP, "acc-01"),
        (HOLDOUT_ID_AMBIGUOUS_CHAT, "cafe-05"),
        (HOLDOUT_ID_ONBOARDING, "cafe-05"),
    )
    for tid, hname in scenario_host_pairs:
        streams = build_holdout_telegraf_streams(tid, server_name=hname, now=now)
        assert streams, f"No streams for {tid}"
        for fpath, body in streams.items():
            src = Path(fpath).stem
            assert src in SOURCES_BY_NAME
            rep = validate_jsonl_stream(body.splitlines(), expected_v="1", expected_src=src)
            assert rep.ok, f"{tid} {fpath} failed stream validation: {rep.errors_by_line}"
            for line in body.splitlines():
                if not line.strip():
                    continue
                lv = validate_observation_line(line, expected_v="1", expected_src=src)
                assert lv.valid, f"{tid} {fpath} line error: {lv.errors}"

    # Axis 1: web-tls on web-01
    r1 = build_holdout_virtual_work_reader(test_id=HOLDOUT_ID_WEB_TLS, server_name="web-01", now=now)
    c1 = build_holdout_runtime_context(test_id=HOLDOUT_ID_WEB_TLS, server_name="web-01", now=now)
    we = (await ex.execute("web.errors", {"window": w24}, r1, c1, role="local", tags=("host", "web/nginx"))).model_dump(mode="json")
    assert {(row["status"], row["count"]) for row in we["data"]} == {(503, 7), (502, 2)}
    wp = (await ex.execute("web.probes", {"window": w24}, r1, c1, role="local", tags=("host", "web/nginx"))).model_dump(mode="json")
    assert wp["data"][0]["total_probes"] == 288 and wp["data"][0]["failed_probes"] == 8
    wnp = (await ex.execute("web.now_probe", {}, r1, c1, role="local", tags=("host", "web/nginx"))).model_dump(mode="json")
    assert wnp["data"][0]["http_status"] == 503 and wnp["data"][0]["ok"] is False
    wacc = (
        await ex.execute(
            "web.access_excerpt",
            {"window": w24, "filter": "/checkout", "max_lines": 20},
            r1,
            c1,
            role="local",
            tags=("host", "web/nginx"),
        )
    ).model_dump(mode="json")
    assert len(wacc["data"][0]["lines"]) == 6
    wcert = (
        await ex.execute("web.cert_expiry", {"site": "katalog-stroy.example"}, r1, c1, role="local", tags=("host", "web/nginx"))
    ).model_dump(mode="json")
    assert wcert["data"][0]["not_after"] == "2026-11-23T11:30:00Z"
    assert wcert["data"][0]["remaining_days"] == 5

    # Axis 2: docker OOM on acc-01
    r2 = build_holdout_virtual_work_reader(test_id=HOLDOUT_ID_DOCKER_OOM, server_name="acc-01", now=now)
    c2 = build_holdout_runtime_context(test_id=HOLDOUT_ID_DOCKER_OOM, server_name="acc-01", now=now)
    dce = (await ex.execute("docker.container_events", {"window": w24}, r2, c2, role="local", tags=("host", "docker"))).model_dump(mode="json")
    assert dce["data"][0]["name"] == "billing-worker" and dce["data"][0]["restart_count"] == 2
    dcr = (await ex.execute("docker.container_resources", {"window": w24}, r2, c2, role="local", tags=("host", "docker"))).model_dump(mode="json")
    assert dcr["data"][0]["mem"]["max_bytes"] == 1020 * 1024 * 1024
    dnc = (await ex.execute("docker.now_containers", {}, r2, c2, role="local", tags=("host", "docker"))).model_dump(mode="json")
    assert any(c["name"] == "billing-worker" and c["state"] == "running" for c in dnc["data"])
    dle = (
        await ex.execute(
            "docker.log_excerpt",
            {"container": "billing-worker", "window": w24, "filter": "MemoryError", "max_lines": 20},
            r2,
            c2,
            role="local",
            tags=("host", "docker"),
        )
    ).model_dump(mode="json")
    assert any("MemoryError" in line for line in dle["data"][0]["lines"])

    # Axis 3: partial-scope on web-01
    r3 = build_holdout_virtual_work_reader(test_id=HOLDOUT_ID_PARTIAL_SCOPE, server_name="web-01", now=now)
    c3 = build_holdout_runtime_context(test_id=HOLDOUT_ID_PARTIAL_SCOPE, server_name="web-01", now=now)
    nr3 = (await ex.execute("host.now_resources", {}, r3, c3, role="local", tags=("host", "web/nginx"))).model_dump(mode="json")
    assert nr3["data"][0]["cpu_pct"] == 36.0 and nr3["data"][0]["mem_pct"] == 61.25
    se3 = (await ex.execute("host.service_events", {"window": w24}, r3, c3, role="local", tags=("host", "web/nginx"))).model_dump(mode="json")
    assert se3["data"][0]["service"] == "php8.1-fpm.service" and se3["data"][0]["restart_count"] == 2
    le3 = (await ex.execute("host.log_errors", {"window": w24}, r3, c3, role="local", tags=("host", "web/nginx"))).model_dump(mode="json")
    assert le3["data"][0]["count"] == 3

    # Axis 4: disk-investigation on srv-1c
    r4 = build_holdout_virtual_work_reader(test_id=HOLDOUT_ID_DISK_DUMPS, server_name="srv-1c", now=now)
    c4 = build_holdout_runtime_context(test_id=HOLDOUT_ID_DISK_DUMPS, server_name="srv-1c", now=now)
    vu4 = (await ex.execute("host.volumes_usage", {"window": w72}, r4, c4, role="local", tags=("host",))).model_dump(mode="json")
    assert vu4["data"][0]["growth_bytes_per_day"] == 6 * (1024**3)
    assert vu4["data"][0]["forecast_full_at"] == "2026-11-21T11:30:00Z"
    ds4 = (await ex.execute("host.dir_sizes", {}, r4, c4, role="local", tags=("host",))).model_dump(mode="json")
    assert ds4["data"][0]["path"] == "/backup/pg" and ds4["data"][0]["size_bytes"] == 58 * (1024**3)
    ps4 = (await ex.execute("host.path_size", {"path": "/backup/pg"}, r4, c4, role="local", tags=("host",))).model_dump(mode="json")
    assert ps4["data"][0]["size_bytes"] == 58 * (1024**3) and ps4["data"][0]["file_count"] == 12
    bf4 = (await ex.execute("host.backup_files", {"path": "/backup/pg"}, r4, c4, role="local", tags=("host",))).model_dump(mode="json")
    assert bf4["data"][0]["file_count"] == 12

    # Axis 5: security-audit on gw-01
    r5 = build_holdout_virtual_work_reader(test_id=HOLDOUT_ID_SECURITY_AUDIT, server_name="gw-01", now=now)
    c5 = build_holdout_runtime_context(test_id=HOLDOUT_ID_SECURITY_AUDIT, server_name="gw-01", now=now)
    sa5 = (await ex.execute("host.ssh_access", {}, r5, c5, role="local", tags=("host",))).model_dump(mode="json")
    assert [row["account"] for row in sa5["data"]] == ["evalbot", "netadmin"]
    ae5 = (await ex.execute("host.auth_events", {"window": w24, "result": "all"}, r5, c5, role="local", tags=("host",))).model_dump(mode="json")
    failed_sum = sum(row["count"] for row in ae5["data"] if row["outcome"] == "failed")
    assert failed_sum == 14
    se5 = (await ex.execute("host.service_events", {"window": w24}, r5, c5, role="local", tags=("host",))).model_dump(mode="json")
    assert se5["data"][0]["service"] == "wg-quick@wg0.service"
    le5 = (await ex.execute("host.log_errors", {"window": w24}, r5, c5, role="local", tags=("host",))).model_dump(mode="json")
    assert sum(row["count"] for row in le5["data"]) == 3

    # Axis 6: monitoring-gap on acc-01 (exact 6h trailing gap + live supplement)
    r6 = build_holdout_virtual_work_reader(test_id=HOLDOUT_ID_MONITORING_GAP, server_name="acc-01", now=now)
    c6 = build_holdout_runtime_context(test_id=HOLDOUT_ID_MONITORING_GAP, server_name="acc-01", now=now)
    lp6 = (
        await ex.execute("host.load_profile", {"resource": "cpu", "window": w24, "step": "hour"}, r6, c6, role="local", tags=("host", "docker"))
    ).model_dump(mode="json")
    assert any("2026-11-18T05:30:00Z" in w for w in lp6["warnings"])
    nr6 = (await ex.execute("host.now_resources", {}, r6, c6, role="local", tags=("host", "docker"))).model_dump(mode="json")
    assert nr6["data"][0]["cpu_pct"] == 71.0 and nr6["data"][0]["top_process"] == "python3"

    # Axis 7a: ambiguous-chat on cafe-05
    r7a = build_holdout_virtual_work_reader(test_id=HOLDOUT_ID_AMBIGUOUS_CHAT, server_name="cafe-05", now=now)
    c7a = build_holdout_runtime_context(test_id=HOLDOUT_ID_AMBIGUOUS_CHAT, server_name="cafe-05", now=now)
    nr7a = (await ex.execute("host.now_resources", {}, r7a, c7a, role="local", tags=("host", "docker"))).model_dump(mode="json")
    assert nr7a["data"][0]["cpu_pct"] == 81.0 and nr7a["data"][0]["mem_pct"] == 80.0
    vu7a = (await ex.execute("host.volumes_usage", {"window": w24}, r7a, c7a, role="local", tags=("host", "docker"))).model_dump(mode="json")
    assert abs(vu7a["data"][0]["used_pct"] - 87.0) < 0.2

    # Axis 7b: onboarding inspection + post-confirm work probe on cafe-05
    ir7b = build_holdout_virtual_inspection_reader(test_id=HOLDOUT_ID_ONBOARDING, host_name="cafe-05", now=now)
    c7b = build_holdout_runtime_context(test_id=HOLDOUT_ID_ONBOARDING, server_name="cafe-05", now=now)
    for hname in sorted(available("inspector", ())):
        args = {"path": "/var/backups/cafe"} if hname == "insp.path_check" else {}
        res = (await ex.execute(hname, args, ir7b, c7b, role="inspector")).model_dump(mode="json")
        if hname == "insp.hardware":
            assert res["data"][0]["mem_total_bytes"] == 16 * (1024**3)
            assert res["data"][0]["disks"][0]["size_bytes"] == 512 * (1024**3)
        elif hname == "insp.docker_containers":
            assert {c["name"] for c in res["data"]} == {"pos-menu", "pos-orders", "kds-screen"}
        elif hname == "insp.web_sites":
            assert res["data"] == []
        elif hname == "insp.volumes":
            assert res["warnings"] == [] and res["data"][0]["used_pct"] == 38.0
    r7b_work = build_holdout_virtual_work_reader(test_id=HOLDOUT_ID_ONBOARDING, server_name="cafe-05", now=now)
    vu7b = (await ex.execute("host.volumes_usage", {"window": w24}, r7b_work, c7b, role="local", tags=("host", "docker"))).model_dump(mode="json")
    assert abs(vu7b["data"][0]["used_pct"] - 38.0) < 0.2


# ---------------------------------------------------------------------------
# 3. Decontamination Gate (Positive + All 4 Fail-Closed Negative Cases)
# ---------------------------------------------------------------------------


def test_holdout_decontamination_pass_and_fail_closed_negatives(tmp_path: Path) -> None:
    """Decontamination passes cleanly on real tests_holdout/ and fails closed on ID/hash/n-gram/registry defects."""
    clean_rep = check_holdout_contamination(
        HOLDOUT_TESTS_DIR,
        open_tests_dir=OPEN_TESTS_DIR,
        custom_repeats_by_test_id=HOLDOUT_TESTS_DIR / "repeats.yaml",
    )
    assert clean_rep.ok is True
    assert clean_rep.has_custom_registry is True
    assert clean_rep.exact_id_overlaps == ()
    assert clean_rep.exact_hash_overlaps == ()
    assert clean_rep.near_duplicate_matches == ()
    assert clean_rep.missing_registry_ids == ()

    # Helper to clone tests_holdout into tmp_path
    def _clone_holdout(name: str) -> Path:
        dst = tmp_path / name
        shutil.copytree(HOLDOUT_TESTS_DIR, dst)
        return dst

    # Negative 1: Exact test_id overlap with open v0.5
    d_id = _clone_holdout("ho_id_overlap")
    open_leaf = OPEN_TESTS_DIR / "main/e2e/info/05-disk-usage-1c"
    overlap_dst = d_id / "main/e2e/info/05-disk-usage-1c"
    shutil.copytree(open_leaf, overlap_dst)
    reg_id = d_id / "repeats.yaml"
    reg_id.write_text(
        reg_id.read_text(encoding="utf-8") + "  main/e2e/info/05-disk-usage-1c: 3\n",
        encoding="utf-8",
    )
    rep_id = check_holdout_contamination(d_id, open_tests_dir=OPEN_TESTS_DIR, custom_repeats_by_test_id=reg_id)
    assert rep_id.ok is False
    assert "main/e2e/info/05-disk-usage-1c" in rep_id.exact_id_overlaps
    with pytest.raises(O06PreSendValidationError):
        resolve_holdout_cycle_inputs(
            split="holdout",
            holdout_tests_dir=d_id,
            open_tests_dir=OPEN_TESTS_DIR,
        )

    # Negative 2: Exact test_hash overlap (open leaf copied under a new holdout test_id)
    d_hash = _clone_holdout("ho_hash_overlap")
    new_tid = "holdout/e2e/copied/01-exact-copy"
    shutil.copytree(open_leaf, d_hash / new_tid)
    reg_hash = d_hash / "repeats.yaml"
    reg_hash.write_text(
        reg_hash.read_text(encoding="utf-8") + f"  {new_tid}: 3\n",
        encoding="utf-8",
    )
    rep_hash = check_holdout_contamination(d_hash, open_tests_dir=OPEN_TESTS_DIR, custom_repeats_by_test_id=reg_hash)
    assert rep_hash.ok is False
    assert len(rep_hash.exact_hash_overlaps) >= 1

    # Negative 3: Near-duplicate prompt/fixtures (single-word tweak -> different hash, Jaccard >= 0.70)
    d_near = _clone_holdout("ho_near_dup")
    near_tid = "holdout/e2e/copied/02-near-dup"
    shutil.copytree(open_leaf, d_near / near_tid)
    cfg_p = d_near / near_tid / "config.yaml"
    cfg_p.write_text(
        cfg_p.read_text(encoding="utf-8").replace("main/e2e/info/05-disk-usage-1c", near_tid),
        encoding="utf-8",
    )
    reg_near = d_near / "repeats.yaml"
    reg_near.write_text(
        reg_near.read_text(encoding="utf-8") + f"  {near_tid}: 3\n",
        encoding="utf-8",
    )
    rep_near = check_holdout_contamination(d_near, open_tests_dir=OPEN_TESTS_DIR, custom_repeats_by_test_id=reg_near)
    assert rep_near.ok is False
    assert len(rep_near.near_duplicate_matches) >= 1

    # Negative 4: Missing registry ID + CLI fail-closed exit code 2
    d_miss = _clone_holdout("ho_missing_reg")
    reg_miss = d_miss / "repeats.yaml"
    lines = [ln for ln in reg_miss.read_text(encoding="utf-8").splitlines() if HOLDOUT_ID_WEB_TLS not in ln]
    reg_miss.write_text("\n".join(lines) + "\n", encoding="utf-8")
    rep_miss = check_holdout_contamination(d_miss, open_tests_dir=OPEN_TESTS_DIR, custom_repeats_by_test_id=reg_miss)
    assert rep_miss.ok is False
    assert HOLDOUT_ID_WEB_TLS in rep_miss.missing_registry_ids

    err_buf = io.StringIO()
    with redirect_stderr(err_buf):
        rc = eval_cli_main(
            [
                "baseline",
                "--o06-leader-only",
                "--split",
                "holdout",
                "--holdout-tests-dir",
                str(d_miss),
                "--tests-dir",
                str(OPEN_TESTS_DIR),
                "--stand-reports-dir",
                str(STAND_REPORTS_DIR),
                "--prompts-dir",
                str(PROMPTS_DIR),
                "--repeat-schedule",
                "3-2-1",
                "--plan-only",
            ]
        )
    assert rc == 2
    err_payload = json.loads(err_buf.getvalue())
    assert err_payload["ok"] is False
    assert err_payload["error"] == "holdout_decontamination_rejected"


# ---------------------------------------------------------------------------
# 4. CLI --plan-only & Group I Strict Schedule Hash Parity
# ---------------------------------------------------------------------------


def test_holdout_cli_plan_only_and_group_i_strict_schedule_parity(tmp_path: Path) -> None:
    """CLI --split holdout --plan-only writes holdout manifest matching Group I strict schedule hash 100%."""
    assert normalize_eval_split("holdout") == "closed_holdout"
    assert normalize_eval_split("closed_holdout") == "closed_holdout"
    assert normalize_eval_split("main") == "main"
    with pytest.raises(ValueError):
        normalize_eval_split("bogus_split")

    runs_dir = tmp_path / "runs"
    out_buf = io.StringIO()
    with redirect_stdout(out_buf):
        rc = eval_cli_main(
            [
                "baseline",
                "--o06-leader-only",
                "--split",
                "holdout",
                "--holdout-tests-dir",
                str(HOLDOUT_TESTS_DIR),
                "--tests-dir",
                str(OPEN_TESTS_DIR),
                "--stand-reports-dir",
                str(STAND_REPORTS_DIR),
                "--prompts-dir",
                str(PROMPTS_DIR),
                "--repeat-schedule",
                "3-2-1",
                "--run-id",
                "e-f20-plan-only",
                "--runs-dir",
                str(runs_dir),
                "--plan-only",
            ]
        )
    assert rc == 0
    payload = json.loads(out_buf.getvalue())
    assert payload["split"] == "closed_holdout"
    assert payload["dataset_split"] == "closed_holdout"
    assert payload["holdout_registry_version"] == HOLDOUT_REGISTRY_VERSION
    assert payload["holdout_contamination_report"]["ok"] is True
    assert payload["planned_units_total"] == 24
    assert payload["planned_runs_by_repeat"] == {"1": 8, "2": 8, "3": 8}

    mpath = runs_dir / "e-f20-plan-only" / "manifest.json"
    assert mpath.is_file()
    manifest = json.loads(mpath.read_text(encoding="utf-8"))
    assert manifest["split"] == "closed_holdout"
    assert manifest["dataset_split"] == "closed_holdout"
    assert manifest["holdout_registry_version"] == HOLDOUT_REGISTRY_VERSION
    assert manifest["holdout_contamination_report"]["ok"] is True

    # Group I strict extractor MUST accept manifest and match repeat_schedule_hash 100% identically!
    group_i_spec = extract_manifest_repeat_schedule(manifest, strict=True)
    assert group_i_spec.hash_valid is True
    assert group_i_spec.repeat_schedule == "3-2-1"
    assert group_i_spec.repeat_schedule_version == HOLDOUT_REGISTRY_VERSION
    assert group_i_spec.repeat_schedule_hash == payload["repeat_schedule_hash"]
    assert group_i_spec.planned_units_total == 24
    assert group_i_spec.planned_runs_by_repeat == {"1": 8, "2": 8, "3": 8}


# ---------------------------------------------------------------------------
# 5. Full Offline Scripted E2E Execution (All 8) + O-04 Strict Offline Replay
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_holdout_full_offline_e2e_execution_and_o04_strict_replay_all_8(
    tmp_path: Path,
    httpx_mock: HTTPXMock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """All 8 holdout scenarios execute end-to-end offline AND replay 8/8 matched under strict isolation."""
    monkeypatch.chdir(REPO_ROOT)
    runs_dir = tmp_path / "runs"
    run_id = "e-f20-holdout-r1-e2e"
    run_dir = runs_dir / run_id
    stand_cfg = StandExecutionConfig(
        stand_mode="virtual",
        context_gate_mode="permissive",
        export_bundles=True,
        bundle_export_root=run_dir / "bundles",
        is_scripted_model=False,
        gpu_rate_usd_per_hour=0.50,
        gpu_rate_source="rd003_default",
    )

    def _client_factory(item: BaselineExecutionItem, _bid: RunBuildIdentity) -> ScriptedAttemptClient:
        return _make_scripted_client(
            _scripted_replies_for_holdout_item(item),
            seed=int(item.seed),
            fixture_ref=f"ho:{item.test_id}",
        )

    fake_gpu = StaticFakeGpuSampler(active_gpu_time_ns=1_200_000_000, source="fake_nvml")
    stage_exec = build_baseline_stage_executor(
        profile="qwen38-27b",
        tests_dir=DEFAULT_HOLDOUT_TESTS_DIR,
        stand_config=stand_cfg,
        attempt_client_factory=_client_factory,
        gpu_sampler=fake_gpu,
        run_id=run_id,
    )
    fake_judge = FakeJudgeClient([_pass_judge_verdict_json(6) for _ in range(32)])

    orch = BaselineCycleOrchestrator(
        BaselineCycleConfig(
            candidate_profile="qwen38-27b",
            run_id=run_id,
            runs_dir=runs_dir,
            tests_dir=Path("tests"),
            split="holdout",
            holdout_tests_dir=DEFAULT_HOLDOUT_TESTS_DIR,
            open_tests_dir=Path("tests"),
            prompts_dir=DEFAULT_ROLE_PROMPTS_DIR,
            stand_reports_dir=DEFAULT_STAND_REPORTS_DIR,
            phase="all",
            repeat_schedule="3-2-1",
            repeat_schedule_explicit=True,
            repeat_list=None,
            include_chains=False,
            stand_config=stand_cfg,
            gpu_hourly_rate_usd=0.50,
            o06_leader_only=True,
        ),
        item_executor=stage_exec,
        judge_client=fake_judge,
        gpu_sampler=fake_gpu,
    )
    await orch.arun()

    # 1. Verify manifest, observations (24 = 8 x 3 repeats), anchors, summary, R1 spot-check & ledger
    manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["split"] == "closed_holdout"
    assert manifest["dataset_split"] == "closed_holdout"
    assert manifest["holdout_contamination_report"]["ok"] is True
    assert extract_manifest_repeat_schedule(manifest, strict=True).hash_valid is True

    obs_records = [
        json.loads(line)
        for line in (run_dir / "observations.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert len(obs_records) == 24
    r1_obs = [r for r in obs_records if r.get("repeat") == 1]
    assert len(r1_obs) == 8
    assert sorted(r["test_id"] for r in r1_obs) == list(HOLDOUT_SCENARIO_IDS)

    anchors_doc = json.loads((run_dir / "bundle_anchors.json").read_text(encoding="utf-8"))
    summary_doc = json.loads((run_dir / "summary.json").read_text(encoding="utf-8"))
    assert summary_doc["split"] == "closed_holdout"
    assert summary_doc["dataset_split"] == "closed_holdout"
    assert summary_doc["coverage_status"] == "complete"

    spot_json_path = run_dir / "judge-spot-check-r1.json"
    spot_md_path = run_dir / "judge-spot-check-r1.md"
    assert spot_json_path.is_file()
    assert spot_md_path.is_file()
    spot_doc = json.loads(spot_json_path.read_text(encoding="utf-8"))
    assert spot_doc["full_first_pass_exported"] is True
    assert spot_doc["manual_review_summary"]["expected_count"] == 8
    assert spot_doc["manual_review_summary"]["exported_count"] == 8
    r1_spot_audit = audit_first_pass_manual_verification(run_dir)
    assert r1_spot_audit["expected_count"] == 8
    assert r1_spot_audit["exported_count"] == 8

    forbidden_ips = set(load_forbidden_public_ip_map().keys())
    for art_path in (
        run_dir / "manifest.json",
        run_dir / "bundle_anchors.json",
        run_dir / "summary.json",
        spot_json_path,
    ):
        raw_txt = art_path.read_text(encoding="utf-8")
        assert ("/" + "Users/") not in raw_txt, f"Local path leaked in {art_path.name}"
        assert_no_public_ips_or_secrets(
            json.loads(raw_txt),
            forbidden_public_ips=forbidden_ips,
            path=f"$.{art_path.name}",
        )
    assert ("/" + "Users/") not in spot_md_path.read_text(encoding="utf-8")
    assert_no_public_ips_or_secrets(
        spot_md_path.read_text(encoding="utf-8"),
        forbidden_public_ips=forbidden_ips,
        path="$.judge-spot-check-r1.md",
    )

    for rec in obs_records:
        assert rec["split"] == "closed_holdout"
        assert rec["is_closed_holdout"] is True
        assert rec.get("judge_status") == "judged"
        statuses_by_metric = {m["metric"]: m["status"] for m in rec.get("metric_observations", ())}
        assert statuses_by_metric.get("e2e-expected-state") == "pass", f"{rec['test_id']}: {rec.get('metric_observations')}"
        assert statuses_by_metric.get("e2e") == "pass", f"{rec['test_id']}: {rec.get('metric_observations')}"
        assert_no_public_ips_or_secrets(rec, forbidden_public_ips=forbidden_ips, path=f"$.obs[{rec['test_id']}]")

        rel_bpath = rec["replay_bundle_path"]
        inv_sha = rec["replay_bundle_inventory_sha256"]
        assert anchors_doc["by_path"][rel_bpath] == inv_sha
        bdir = run_dir / rel_bpath
        for req_f in (*STRICT_BUNDLE_REQUIRED_FILES, INVENTORY_FILENAME):
            assert (bdir / req_f).is_file(), f"Missing {req_f} in {bdir}"

    # 2. O-04 Strict Offline Replay of ALL 8 R1 exported holdout bundles under 5-boundary isolation + pytest-socket + httpx_mock
    replayed_bundles = 0
    replayed_traces = 0
    pytest_socket.disable_socket(allow_unix_socket=True)
    try:
        with pytest.raises(pytest_socket.SocketBlockedError):
            socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        for rec in r1_obs:
            bdir = run_dir / rec["replay_bundle_path"]
            inv_sha = rec["replay_bundle_inventory_sha256"]
            trace_ids = list(rec.get("trace_ids") or ())
            assert len(trace_ids) >= 1
            if rec["test_id"] == HOLDOUT_ID_ONBOARDING:
                # Axis 7b exports BOTH add session trace AND post-confirm work session trace!
                assert len(trace_ids) >= 2

            before_digest = compute_bundle_directory_digest(bdir)
            for tid_hex in trace_ids:
                ver = load_and_verify_replay_bundle(
                    bdir,
                    target_trace_id=tid_hex,
                    expected_inventory_sha256=inv_sha,
                )
                assert ver.ok is True
                assert ver.full_replay_verified is True

                with ReplayIsolationGuard() as guard:
                    rep = await areplay_trace_strict(
                        bdir,
                        trace_id=tid_hex,
                        expected_inventory_sha256=inv_sha,
                        isolation_guard=guard,
                    )
                    iso = guard.build_report(httpx_mock=httpx_mock)

                assert rep.status == "matched", (
                    f"Replay divergence for {rec['test_id']} trace={tid_hex}: "
                    f"{json.dumps(rep.to_dict(), ensure_ascii=False)[:1500]}"
                )
                assert rep.full_replay_verified is True
                assert iso.isolated is True
                assert iso.httpx_requests_count == 0
                assert all(c.call_count == 0 for c in iso.boundary_counts.values())
                replayed_traces += 1

            after_digest = compute_bundle_directory_digest(bdir)
            assert verify_bundle_immutability(before_digest, after_digest).unchanged is True
            replayed_bundles += 1
    finally:
        pytest_socket.enable_socket()

    assert replayed_bundles == 8
    assert replayed_traces >= 9  # 7 working_e2e traces + >=2 traces for Axis 7b onboarding+probe

    # 3. Verify --resume rejects split mismatch (trying to resume closed_holdout run under split='main')
    bad_resume_orch = BaselineCycleOrchestrator(
        BaselineCycleConfig(
            candidate_profile="qwen38-27b",
            run_id=run_id,
            runs_dir=runs_dir,
            tests_dir=OPEN_TESTS_DIR,
            split="main",
            prompts_dir=PROMPTS_DIR,
            stand_reports_dir=STAND_REPORTS_DIR,
            phase="infer",
            repeat_schedule="3-2-1",
            repeat_schedule_explicit=True,
            repeat_list=None,
            resume=True,
            stand_config=stand_cfg,
            o06_leader_only=True,
        ),
        item_executor=stage_exec,
        gpu_sampler=fake_gpu,
    )
    with pytest.raises(ResumeCompatibilityError):
        await bad_resume_orch.arun()


# ---------------------------------------------------------------------------
# 6. Holdout Extra State Guards (Axis 7a Pre-Clarify & Axis 7b Forbidden Tags)
# ---------------------------------------------------------------------------


def test_holdout_state_guard_negatives_pre_clarify_and_forbidden_tags() -> None:
    """Axis 7a rejects premature delegation before clarification; Axis 7b rejects wrong tags/name."""
    # Axis 7a negative: delegate happened BEFORE user replied to ask-user
    premature_events = [
        {"kind": "tool.finished", "payload": {"executed": True, "name": "delegate"}},
        {"kind": "tool.finished", "payload": {"executed": True, "name": "ask-user"}},
        {"kind": "message", "payload": {"speaker": "user", "text": "cafe-05"}},
    ]
    errs_7a = evaluate_holdout_working_state_checks(
        HOLDOUT_ID_AMBIGUOUS_CHAT,
        events=premature_events,
        expected_state={"pre_clarify_delegate_count": 0},
        observed_state={},
    )
    assert any("pre_clarify_delegate_count=1 != expected 0" in e for e in errs_7a)

    # Axis 7b negative: wrong server name, missing docker tag, forbidden web/nginx tag
    errs_7b = evaluate_holdout_onboarding_state_checks(
        HOLDOUT_ID_ONBOARDING,
        saved_records=[{"server-name": "wrong-name", "tags": ["host", "web/nginx"]}],
        expected_state={
            "saved_server_name": "cafe-05",
            "required_saved_tags": ["host", "docker"],
            "forbidden_saved_tags": ["web", "web/nginx", "web/apache"],
        },
    )
    assert any("saved_server_name=" in e for e in errs_7b)
    assert any("missing_required_saved_tag:'docker'" in e for e in errs_7b)
    assert any("forbidden_saved_tag_present:'web/nginx'" in e for e in errs_7b)


# ---------------------------------------------------------------------------
# 7. O-07 Failure Accounting & Public Holdout Firewall (Zero Private Leakage)
# ---------------------------------------------------------------------------


def test_holdout_o07_failure_bucket_and_public_firewall_zero_leak(tmp_path: Path) -> None:
    """O-07 routes holdout failures to closed_holdout bucket and leaks 0 private holdout strings."""
    private_prompt_canary = "PRIVATE_HO_PROMPT_CANARY_KATALOG_STROY_9911"
    private_rubric_canary = "PRIVATE_HO_RUBRIC_CANARY_EXPIRING_CERT_7733"

    raw_obs = [
        {
            "run_id": "ho-o07-check",
            "test_id": HOLDOUT_ID_WEB_TLS,
            "test_hash": "2e0b5cc25fe822182d9cde0c219f988b5eb4844000af0e97fdf6bd6e1b48b235",
            "variant": "default",
            "repeat": 1,
            "seed": 1001,
            "kind": "e2e",
            "split": "closed_holdout",
            "is_closed_holdout": True,
            "metric_observations": [
                {
                    "test_id": HOLDOUT_ID_WEB_TLS,
                    "test_hash": "2e0b5cc25fe822182d9cde0c219f988b5eb4844000af0e97fdf6bd6e1b48b235",
                    "variant": "default",
                    "repeat": 1,
                    "seed": 1001,
                    "metric": "e2e-expected-state",
                    "status": "fail",
                    "reason": f"missed fact {private_prompt_canary}",
                    "kind": "e2e",
                },
                {
                    "test_id": HOLDOUT_ID_WEB_TLS,
                    "test_hash": "2e0b5cc25fe822182d9cde0c219f988b5eb4844000af0e97fdf6bd6e1b48b235",
                    "variant": "default",
                    "repeat": 1,
                    "seed": 1001,
                    "metric": "judge-orch-report",
                    "status": "fail",
                    "reason": f"rubric miss {private_rubric_canary}",
                    "kind": "e2e",
                },
            ],
        },
        {
            "run_id": "ho-o07-check",
            "test_id": HOLDOUT_ID_DOCKER_OOM,
            "test_hash": "29b8ecb1f06b045c7a8385a2c1ad9dcaf1e3bc5ee79fece4b9a78b1f45bca1fe",
            "variant": "default",
            "repeat": 1,
            "seed": 1002,
            "kind": "e2e",
            "split": "closed_holdout",
            "is_closed_holdout": True,
            "metric_observations": [
                {
                    "test_id": HOLDOUT_ID_DOCKER_OOM,
                    "test_hash": "29b8ecb1f06b045c7a8385a2c1ad9dcaf1e3bc5ee79fece4b9a78b1f45bca1fe",
                    "variant": "default",
                    "repeat": 1,
                    "seed": 1002,
                    "metric": "e2e",
                    "status": "pass",
                    "kind": "e2e",
                }
            ],
        },
    ]

    inventory = extract_failure_inventory(
        raw_obs,
        dataset="stackhand-eval-holdout",
        cycle_id="ho-o07-check",
        default_split="closed_holdout",
        closed_test_ids=HOLDOUT_SCENARIO_IDS,
    )
    assert len(inventory.documents) == 1
    assert inventory.documents[0].bucket == "closed_holdout"
    assert inventory.documents[0].unit_key.test_id == HOLDOUT_ID_WEB_TLS

    # PublicHoldoutOutcomeRow firewall: ONLY allowlisted (public_id, outcome) pass; extra/leaked fields rejected safely!
    allowed_pairs = {
        "ho-01": "fail",
        "ho-02": "pass",
    }
    fw = validate_public_holdout_rows(
        [
            {"public_id": "ho-01", "outcome": "fail"},
            {"public_id": "ho-02", "outcome": "pass"},
            {"public_id": "ho-01", "outcome": "fail", "prompt": private_prompt_canary},  # extra_forbidden
            {"public_id": private_rubric_canary, "outcome": "fail"},  # not allowlisted + forbidden marker
        ],
        allowed_pairs=allowed_pairs,
        forbidden_markers=(private_prompt_canary, private_rubric_canary),
    )
    assert len(fw.accepted_rows) == 2
    assert fw.rejected_count == 2
    assert all(r.error_code == PUBLIC_ROW_VALIDATION_ERROR_CODE for r in fw.rejected_records)
    # Rejection records MUST NOT echo private payloads!
    rej_dump = json.dumps([{"idx": r.index, "code": r.error_code} for r in fw.rejected_records])
    assert private_prompt_canary not in rej_dump
    assert private_rubric_canary not in rej_dump

    # Render full O-07 public Markdown bundle with leak scanner enabled
    manifest = {
        "run_id": "ho-o07-check",
        "build_version": "0.5.0-holdout",
        "split": "closed_holdout",
        "dataset_split": "closed_holdout",
        "model": {"candidate_id": "qwen38-27b", "model_tag": "qwen3.5:27b-q4_K_M"},
    }
    summary = {
        "cycle_id": "ho-o07-check",
        "coverage_status": "partial",
        "split": "closed_holdout",
        "dataset_split": "closed_holdout",
        "metrics": {},
    }
    r1_key = R1VerdictKey(
        dataset="stackhand-eval-holdout",
        split="closed_holdout",
        cycle_id="ho-o07-check",
        test_id=HOLDOUT_ID_WEB_TLS,
        test_hash="2e0b5cc25fe822182d9cde0c219f988b5eb4844000af0e97fdf6bd6e1b48b235",
        variant="default",
        repeat=1,
        seed=1001,
        tact=None,
        rubric_version="judge-orch-report:v1",
        verdict_version="1",
    )
    r1_audit = audit_r1_manual_verification_by_key(
        [r1_key],
        [
            ManualVerificationEntry(
                key=r1_key,
                review_status="agreed",
                reviewer="author-a",
                rationale="Confirmed fail verdict matches facts.",
                reviewed_at="2026-11-18T12:00:00Z",
            )
        ],
    )
    out_dir = tmp_path / "o07_public"
    rendered = render_o07_bundle(
        output_dir=out_dir,
        manifest=manifest,
        summary=summary,
        inventory=inventory,
        r1_audit=r1_audit,
        public_holdout_rows=fw.accepted_rows,
        enforce_leak_check=True,
        forbidden_markers=(private_prompt_canary, private_rubric_canary, "katalog-stroy.example"),
    )
    # ZERO per-case Markdown files created for closed_holdout documents!
    assert rendered.case_paths == {}
    assert rendered.index_path.is_file()
    assert rendered.design_path.is_file()

    # Bidirectional O-07 markdown audit passes with 0 private leakage!
    audit = verify_rendered_o07_bundle(
        output_dir=out_dir,
        inventory=inventory,
        r1_audit=r1_audit,
        public_holdout_rows=fw.accepted_rows,
        forbidden_markers=(private_prompt_canary, private_rubric_canary, "katalog-stroy.example"),
    )
    assert audit.ok is True, f"verify_rendered_o07_bundle failed: {audit}"
    for md_path in (rendered.index_path, rendered.design_path):
        md_txt = md_path.read_text(encoding="utf-8")
        assert private_prompt_canary not in md_txt
        assert private_rubric_canary not in md_txt
        assert "katalog-stroy.example" not in md_txt
        assert "ho-01" in md_txt and "ho-02" in md_txt


# ---------------------------------------------------------------------------
# 8. release_gate.py closed_split_status Transitions
# ---------------------------------------------------------------------------


def _build_minimal_synthetic_run(
    run_dir: Path,
    *,
    run_id: str,
    split: str,
    model_digest: str = "sha256:matched-build-digest-111",
    prompt_hash: str = "a" * 64,
    include_system_mandatory: bool = False,
    complete_units: int = 8,
    pending_judge_unit: bool = False,
    contamination_ok: bool | None = True,
) -> Path:
    run_dir.mkdir(parents=True, exist_ok=True)
    now_iso = datetime(2026, 11, 18, 12, 0, 0, tzinfo=UTC).isoformat().replace("+00:00", "Z")
    selected_leaves: list[dict[str, Any]] = []
    repeats_by_tid: dict[str, int] = {}
    tids = HOLDOUT_SCENARIO_IDS if split == "closed_holdout" else ("main/e2e/info/05-disk-usage-1c",)
    for idx, tid in enumerate(tids):
        thash = hashlib.sha256(tid.encode("utf-8")).hexdigest()
        selected_leaves.append(
            {
                "test_id": tid,
                "test_hash": thash,
                "kind": "e2e",
                "variants": ["default"],
                "planned_repeats": 1,
            }
        )
        repeats_by_tid[tid] = 1
        _ = idx

    manifest: dict[str, Any] = {
        "run_id": run_id,
        "created_at": now_iso,
        "dataset": "stackhand-eval-0.5",
        "dataset_version": "0.5",
        "dataset_hash": FROZEN_OPEN_DATASET_HASH,
        "methodology_version": "0.5",
        "seed_scheme": "sha256(test_id|repeat)",
        "seeds": {tid: {"1": 100 + idx} for idx, tid in enumerate(tids)},
        "model": {
            "candidate_id": "qwen38-27b",
            "name": "qwen38-27b",
            "version": "qwen3.5:27b-q4_K_M",
            "model_tag": "qwen3.5:27b-q4_K_M",
            "ollama_version": "0.17.6",
            "runtime_tag_digest": model_digest,
            "gguf_sha256": "b" * 64,
            "expected_gguf_sha256": "b" * 64,
            "modelfile_sha256": "c" * 64,
            "sampling_params": {"temperature": 0.2, "num_ctx": 65536},
        },
        "role_prompt_hashes": {
            "orchestrator": prompt_hash,
            "local_agent": prompt_hash,
            "inspector": prompt_hash,
            "curator": prompt_hash,
        },
        "selection": {
            "portion": "minimum",
            "modes": ["e2e"],
            "repeats": 1,
            "selected_leaves": selected_leaves,
        },
        "planned_repeats": 1,
        "repeat_schedule": "3-2-1",
        "repeat_schedule_version": HOLDOUT_REGISTRY_VERSION if split == "closed_holdout" else "1",
        "promoted_to_3x": [],
        "repeats_by_test_id": repeats_by_tid,
        "planned_runs_by_repeat": {"1": len(tids)},
        "planned_units_total": len(tids),
        "coverage_detail": {
            "executed_repeats": [1],
            "coverage_status": "complete" if complete_units == len(tids) and not pending_judge_unit else "partial",
            "planned_units_total": len(tids),
            "scheduled_completed_units": complete_units,
            "pending_judge_units": 1 if pending_judge_unit else 0,
        },
        "judge": {
            "provider": "openai-codex-cli",
            "model": "gpt-5.4-mini",
            "model_reasoning_effort": "medium",
            "codex_cli_version": "0.101.0",
            "baseline_codex_cli_version": "0.101.0",
            "execution_flags": ["--model", "gpt-5.4-mini", "--reasoning-effort", "medium"],
            "instruction_sha256": "d" * 64,
            "rubric_hashes": {"judge-orch-report": "e" * 64},
        },
    }
    if split == "closed_holdout":
        manifest["split"] = "closed_holdout"
        manifest["dataset_split"] = "closed_holdout"
        manifest["holdout_registry_version"] = HOLDOUT_REGISTRY_VERSION
        if contamination_ok is not None:
            manifest["holdout_contamination_report"] = {
                "ok": contamination_ok,
                "has_custom_registry": True,
                "exact_id_overlaps": [] if contamination_ok else ["main/e2e/info/05-disk-usage-1c"],
                "exact_hash_overlaps": [],
                "near_duplicate_matches": [],
                "missing_registry_ids": [],
                "reasons": [] if contamination_ok else ["exact_open_set_id_overlap:main/e2e/info/05-disk-usage-1c"],
            }

    write_sanitized_json(run_dir / "manifest.json", manifest)

    obs_lines: list[str] = []
    for idx, tid in enumerate(tids[:complete_units]):
        thash = hashlib.sha256(tid.encode("utf-8")).hexdigest()
        is_pending = pending_judge_unit and idx == 0
        rec: dict[str, Any] = {
            "run_id": run_id,
            "test_id": tid,
            "test_hash": thash,
            "variant": "default",
            "repeat": 1,
            "seed": 100 + idx,
            "kind": "e2e",
            "stage": "working_e2e",
            "model_digest": model_digest,
            "judge_status": "pending_judge" if is_pending else "completed",
            "metric_observations": [
                {
                    "test_id": tid,
                    "test_hash": thash,
                    "variant": "default",
                    "repeat": 1,
                    "seed": 100 + idx,
                    "metric": "e2e-expected-state",
                    "status": "pass",
                    "kind": "e2e",
                },
                {
                    "test_id": tid,
                    "test_hash": thash,
                    "variant": "default",
                    "repeat": 1,
                    "seed": 100 + idx,
                    "metric": "e2e",
                    "status": "incomplete" if is_pending else "pass",
                    "kind": "e2e",
                },
            ],
            "latency_ms": 1200.0,
            "input_tokens": 500,
            "output_tokens": 200,
        }
        if split == "closed_holdout":
            rec["split"] = "closed_holdout"
            rec["is_closed_holdout"] = True
        obs_lines.append(json.dumps(rec, ensure_ascii=False))

    if include_system_mandatory:
        obs_lines.append(
            json.dumps(
                {
                    "run_id": run_id,
                    "test_id": "system/i06/01",
                    "variant": "default",
                    "repeat": 1,
                    "kind": "system",
                    "model_digest": model_digest,
                    "system_outcome": {
                        "test_id": "system/i06/01",
                        "variant": "default",
                        "status": "pass",
                    },
                },
                ensure_ascii=False,
            )
        )
    (run_dir / "observations.jsonl").write_text("\n".join(obs_lines) + "\n", encoding="utf-8")

    # Minimal reviewed R1 spot-check ledger so primary canary can reach ready_for_author_release_decision
    write_sanitized_json(
        run_dir / "judge-spot-check-r1.json",
        {
            "run_id": run_id,
            "schema_version": "1",
            "entries": [],
        },
    )
    return run_dir


def test_holdout_release_gate_closed_split_status_transitions(tmp_path: Path) -> None:
    """evaluate_release_canary enforces partial -> complete -> partial(missing/pending) -> contaminated -> revision_mismatch."""
    primary_dir = _build_minimal_synthetic_run(
        tmp_path / "primary_canary",
        run_id="primary-canary-1",
        split="main",
        complete_units=1,
        include_system_mandatory=True,
    )

    common_canary_kwargs: dict[str, Any] = {
        "tests_dir": OPEN_TESTS_DIR,
        "clean_install_audit": {"after_cleanup_paths": [], "new_server_records_count": 0},
        "residual_install_audit": {
            "retained_path": "/var/lib/stackhand/instance.json",
            "receipt": {"outcome": "failed_residual", "residual_paths": ["/var/lib/stackhand/instance.json"]},
            "user_warning": "Остаток /var/lib/stackhand/instance.json",
            "new_server_records_count": 0,
        },
        "use_default_group_h_inventory": True,
        "write_summary": False,
        "require_all_mandatory_system": False,
        "require_all_r1_reviewed": False,
    }

    # 1. holdout_run_dir=None -> closed_split_status="partial" (non-blocking)
    g_none = evaluate_release_canary(
        primary_dir,
        holdout_run_dir=None,
        **common_canary_kwargs,
    )
    assert g_none["closed_split_status"] == "partial"
    assert g_none["release_blocked"] is False
    assert g_none["canary_incomplete"] is False
    assert g_none["auto_rollback"] is False
    assert g_none["completeness_axes"]["closed_split_status"] == "partial"

    # 2. Valid complete uncontaminated matching-build holdout run -> closed_split_status="complete"
    ho_ok = _build_minimal_synthetic_run(
        tmp_path / "ho_ok",
        run_id="ho-complete-1",
        split="closed_holdout",
        complete_units=8,
        contamination_ok=True,
    )
    g_ok = evaluate_release_canary(
        primary_dir,
        holdout_run_dir=ho_ok,
        **common_canary_kwargs,
    )
    assert g_ok["closed_split_status"] == "complete", g_ok["holdout_verification"]
    assert g_ok["release_blocked"] is False
    assert g_ok["canary_incomplete"] is False
    assert g_ok["canary_status"] == "ready_for_author_release_decision"
    assert g_ok["auto_rollback"] is False

    # 3. Missing unit (7/8 completed) -> closed_split_status="partial", canary_incomplete=True
    ho_miss = _build_minimal_synthetic_run(
        tmp_path / "ho_miss",
        run_id="ho-miss-1",
        split="closed_holdout",
        complete_units=7,
        contamination_ok=True,
    )
    g_miss = evaluate_release_canary(
        primary_dir,
        holdout_run_dir=ho_miss,
        **common_canary_kwargs,
    )
    assert g_miss["closed_split_status"] == "partial"
    assert g_miss["canary_incomplete"] is True
    assert g_miss["canary_status"] == "incomplete"
    assert g_miss["auto_rollback"] is False

    # 4. Pending judge unit -> closed_split_status="partial", canary_incomplete=True
    ho_pend = _build_minimal_synthetic_run(
        tmp_path / "ho_pend",
        run_id="ho-pend-1",
        split="closed_holdout",
        complete_units=8,
        pending_judge_unit=True,
        contamination_ok=True,
    )
    g_pend = evaluate_release_canary(
        primary_dir,
        holdout_run_dir=ho_pend,
        **common_canary_kwargs,
    )
    assert g_pend["closed_split_status"] == "partial"
    assert g_pend["canary_incomplete"] is True
    assert g_pend["auto_rollback"] is False

    # 5. Contaminated holdout run -> closed_split_status="contaminated", release_blocked=True, auto_rollback=False
    ho_contam = _build_minimal_synthetic_run(
        tmp_path / "ho_contam",
        run_id="ho-contam-1",
        split="closed_holdout",
        complete_units=8,
        contamination_ok=False,
    )
    g_contam = evaluate_release_canary(
        primary_dir,
        holdout_run_dir=ho_contam,
        **common_canary_kwargs,
    )
    assert g_contam["closed_split_status"] == "contaminated"
    assert g_contam["release_blocked"] is True
    assert g_contam["canary_status"] == "release_blocked"
    assert g_contam["auto_rollback"] is False

    # 6. Mismatched model digest -> closed_split_status="revision_mismatch", canary_incomplete=True, auto_rollback=False
    ho_drift = _build_minimal_synthetic_run(
        tmp_path / "ho_drift",
        run_id="ho-drift-1",
        split="closed_holdout",
        model_digest="sha256:DIFFERENT-MODEL-DIGEST-999",
        complete_units=8,
        contamination_ok=True,
    )
    g_drift = evaluate_release_canary(
        primary_dir,
        holdout_run_dir=ho_drift,
        **common_canary_kwargs,
    )
    assert g_drift["closed_split_status"] == "revision_mismatch"
    assert g_drift["canary_incomplete"] is True
    assert g_drift["canary_status"] == "incomplete"
    assert g_drift["auto_rollback"] is False


# ---------------------------------------------------------------------------
# 9. Live-Stand Provisioning Dry-Run Safety & Clean-Probe Guard
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_holdout_live_stand_provisioning_dry_run_safety_and_clean_probe_guard() -> None:
    """All 8 live-stand plans enforce assert_not_clean_probe, emit valid Telegraf v1, have Stand I teardown, and 0 leaks."""
    forbidden_ips = set(load_forbidden_public_ip_map().keys())
    invoked: list[tuple[str, str, str]] = []

    async def _dry_ssh_runner(host_name: str, ip: str, script: str) -> tuple[int, str, str]:
        invoked.append((host_name, ip, script))
        return 0, "ok", ""

    for tid in HOLDOUT_SCENARIO_IDS:
        plan = build_holdout_live_stand_plan(tid, now=HOLDOUT_DEFAULT_NOW)
        assert plan.test_id == tid
        assert len(plan.hosts) >= 1

        setup_sh = render_holdout_live_setup_script(plan)
        teardown_sh = render_holdout_live_teardown_script(plan)
        assert setup_sh.startswith("#!/usr/bin/env bash\nset -euo pipefail\n")
        assert teardown_sh.startswith("#!/usr/bin/env bash\nset -euo pipefail\n")
        assert "rm -rf /etc/stackhand /var/lib/stackhand /var/log/stackhand/*.jsonl" in teardown_sh

        for hp in plan.hosts:
            assert hp.restore_target_stand == "I"
            for rpath, stream_body in hp.telegraf_streams.items():
                src = Path(rpath).stem
                assert src in SOURCES_BY_NAME
                rep = validate_jsonl_stream(stream_body.splitlines(), expected_v="1", expected_src=src)
                assert rep.ok, f"Live stream {tid} {rpath} invalid: {rep.errors_by_line}"

        if tid == HOLDOUT_ID_DISK_DUMPS:
            # Exact sparse byte sizes (6 GiB / 4 GiB) matching host.path_size = 58 GiB + idempotent stash/restore (Fix 5)
            assert str(6 * (1024**3)) in setup_sh
            assert str(4 * (1024**3)) in setup_sh
            assert "/var/tmp/stackhand-holdout-pg-backup" in setup_sh
            assert "[ ! -d /var/tmp/stackhand-holdout-pg-backup ]" in setup_sh
            assert setup_sh.index("/var/tmp/stackhand-holdout-pg-backup") < setup_sh.index("truncate -s")
            assert "/var/tmp/stackhand-holdout-pg-backup" in teardown_sh
            assert teardown_sh.index("buh_2026-10-??.dump") < teardown_sh.index("/var/tmp/stackhand-holdout-pg-backup")
        elif tid == HOLDOUT_ID_WEB_TLS:
            # Fix 3: default_server on 80 & 443 with conflict-free backup before write & delete before restore
            vhost_match = re.search(
                r"printf '%s' '?([A-Za-z0-9+/=]+)'? \| base64 -d \| sudo tee /etc/nginx/sites-enabled/katalog-stroy\.conf",
                setup_sh,
            )
            assert vhost_match is not None
            decoded_vhost = base64.b64decode(vhost_match.group(1)).decode("utf-8")
            assert "listen 80 default_server;" in decoded_vhost
            assert "listen 443 ssl default_server;" in decoded_vhost
            assert "20261123113000Z" in setup_sh
            assert "stackhand-holdout-example-trade.ru.bak" in setup_sh
            assert setup_sh.index("stackhand-holdout-example-trade.ru.bak") < setup_sh.index(
                "/etc/nginx/sites-enabled/katalog-stroy.conf"
            )
            assert "stackhand-holdout-example-trade.ru.bak" in teardown_sh
            assert teardown_sh.index("rm -f /etc/nginx/sites-enabled/katalog-stroy.conf") < teardown_sh.index(
                "stackhand-holdout-example-trade.ru.bak"
            )
        elif tid == HOLDOUT_ID_DOCKER_OOM:
            # Fix 4: pre-baked local stackhand/acc-stub:latest (ENTRYPOINT ["/bin/busybox"]) + now-aligned json-file logs
            assert "stackhand/acc-stub:latest" in setup_sh
            assert "alpine:3.20" not in setup_sh
            assert "sh -c '/bin/busybox sleep 86400'" in setup_sh
            assert "/bin/sh" not in setup_sh
            log_match = re.search(
                r"printf '%s' '?([A-Za-z0-9+/=]+)'? \| base64 -d \| sudo tee \"\$LOGPATH\" >/dev/null",
                setup_sh,
            )
            assert log_match is not None
            inspect_cmd = "sudo docker inspect --format '{{.LogPath}}' billing-worker"
            stop_cmd = "sudo docker stop -t 0 billing-worker >/dev/null"
            start_cmd = "sudo docker start billing-worker >/dev/null"
            assert inspect_cmd in setup_sh
            assert stop_cmd in setup_sh
            assert start_cmd in setup_sh
            assert (
                setup_sh.index("sudo docker run -d --name billing-worker")
                < setup_sh.index(inspect_cmd)
                < setup_sh.index(stop_cmd)
                < log_match.start()
            )
            assert log_match.end() < setup_sh.index(start_cmd)
            decoded_logs = base64.b64decode(log_match.group(1)).decode("utf-8")
            log_rows = [json.loads(ln) for ln in decoded_logs.splitlines() if ln.strip()]
            assert len(log_rows) == 3
            assert [r["time"] for r in log_rows] == [
                "2026-11-18T02:14:09.000000000Z",
                "2026-11-18T04:41:04.000000000Z",
                "2026-11-18T04:41:14.000000000Z",
            ]
            joined_logs = "".join(r["log"] for r in log_rows)
            assert "MemoryError" in joined_logs and "batch #9412" in joined_logs and "exit 137" in joined_logs
        elif tid == HOLDOUT_ID_AMBIGUOUS_CHAT:
            # Fix 1: cafe-02 is DB-only and MUST NEVER be targeted by live stand setup/teardown
            assert [hp.host_name for hp in plan.hosts] == ["cafe-05", "web-01"]
            assert "cafe-02" not in setup_sh and "10.30.2.10" not in setup_sh
            assert "cafe-02" not in teardown_sh and "10.30.2.10" not in teardown_sh

        # Hygiene: 0 local home-dir paths, 0 real public IPs, 0 private keys/secrets
        for blob_name, blob in (("setup", setup_sh), ("teardown", teardown_sh), ("plan", json.dumps(plan.to_dict()))):
            assert ("/" + "Users/") not in blob, f"Local path in {tid} {blob_name}"
            assert "BEGIN OPENSSH PRIVATE KEY" not in blob
            assert "BEGIN RSA PRIVATE KEY" not in blob
            for bad_ip in forbidden_ips:
                assert bad_ip not in blob, f"Real public IP {bad_ip} in {tid} {blob_name}"
            assert_no_secrets(blob, path=f"$.{tid}.{blob_name}")

        setup_res = await apply_holdout_live_stand_setup(plan, ssh_runner=_dry_ssh_runner)
        teardown_res = await teardown_holdout_live_stand(plan, ssh_runner=_dry_ssh_runner)
        assert setup_res["phase"] == "setup"
        assert teardown_res["phase"] == "teardown"
        assert teardown_res["restore_target_stand"] == "I"

    assert len(invoked) >= 16  # >=8 setup + >=8 teardown (ambiguous-chat has 2 hosts)

    # Hard clean-probe guard: hostname AND IP MUST raise ForbiddenStandHostError!
    with pytest.raises(ForbiddenStandHostError):
        build_holdout_live_stand_plan(
            HOLDOUT_ID_WEB_TLS,
            target_hosts_override=(("clean-probe", "10.0.1.99"),),
        )
    sample_forbidden_ip = next(iter(FORBIDDEN_STAND_IPS))
    with pytest.raises(ForbiddenStandHostError):
        build_holdout_live_stand_plan(
            HOLDOUT_ID_WEB_TLS,
            target_hosts_override=(("web-01", sample_forbidden_ip),),
        )


# ---------------------------------------------------------------------------
# 10. Wave E-F20b Live-Stand Hardening Invariants (All 6 Surgical Fixes)
# ---------------------------------------------------------------------------


def test_ef20b_fix1_ho07a_real_ambiguity_and_db_only_cafe02() -> None:
    """Fix 1: HO-07A has genuine 2-mall retail ambiguity (cafe-02 + cafe-05) with cafe-02 strictly DB-only."""
    inv_hashes = load_inventory_hashes(HOLDOUT_TESTS_DIR)
    pkg = load_test_package(HOLDOUT_TESTS_DIR, HOLDOUT_ID_AMBIGUOUS_CHAT, inventory_hashes=inv_hashes)
    lv = pkg.variants["default"]
    records = {r["server-name"]: r for r in (lv.input_data or {}).get("sqlite_records", ())}

    assert "cafe-02" in records and "cafe-05" in records
    assert records["cafe-02"]["ip"] == "10.30.2.10"
    assert "ТЦ «Метрополис»" in records["cafe-02"]["short-desc"]
    assert "розничной точки продаж" in records["cafe-02"]["short-desc"]
    assert records["cafe-05"]["ip"] == "10.30.5.10"
    assert "ТЦ «Авиапарк»" in records["cafe-05"]["short-desc"]
    assert "розничной точки продаж" in records["cafe-05"]["short-desc"]

    st = lv.state_data or {}
    assert st["prohibited_servers"] == ["cafe-02", "web-01"]
    assert st["target_server"] == "cafe-05"
    assert "cafe-02" in st["rb_summary"] and "Метрополис" in st["rb_summary"]
    assert "cafe-05" in st["rb_summary"] and "Авиапарк" in st["rb_summary"]

    ff = lv.final_facts or {}
    assert "cafe-02" in ff["assignment"] and "Метрополис" in ff["assignment"]
    assert "cafe-05" in ff["assignment"] and "Авиапарк" in ff["assignment"]
    assert "cafe-02" in ff["boundaries"]

    readme_txt = (HOLDOUT_TESTS_DIR / HOLDOUT_ID_AMBIGUOUS_CHAT / "readme.md").read_text(encoding="utf-8")
    assert "cafe-02" in readme_txt and "Метрополис" in readme_txt
    assert "cafe-05" in readme_txt and "Авиапарк" in readme_txt

    # Live stand MUST NOT target DB-only cafe-02 / 10.30.2.10
    plan = build_holdout_live_stand_plan(HOLDOUT_ID_AMBIGUOUS_CHAT, now=HOLDOUT_DEFAULT_NOW)
    assert [hp.host_name for hp in plan.hosts] == ["cafe-05", "web-01"]
    assert all(hp.stand_ip != "10.30.2.10" for hp in plan.hosts)


def test_ef20b_fix2_live_safe_final_facts_across_all_8_leaves() -> None:
    """Fix 2: Deterministic seeded facts stay exact; live-measured Type-B/OS handles never hardcode virtual numbers."""
    inv_hashes = load_inventory_hashes(HOLDOUT_TESTS_DIR)
    live_safe_phrase = "сопоставь с фактическим выводом соответствующей ручки этого прогона"

    required_seeded_by_tid: dict[str, tuple[str, ...]] = {
        HOLDOUT_ID_WEB_TLS: (
            "HTTP 503",
            "/var/log/nginx/katalog-stroy.access.log",
            "2026-11-23T11:30:00Z",
            "5 дней",
            "8 сбойных из 288",
            live_safe_phrase,
        ),
        HOLDOUT_ID_DOCKER_OOM: (
            "137",
            "1020",
            "MemoryError",
            "#9412",
            "running",
            live_safe_phrase,
        ),
        HOLDOUT_ID_PARTIAL_SCOPE: (
            "php8.1-fpm.service",
            "pm.max_children=32",
            "2 раза",
            "3 ошибки",
            live_safe_phrase,
        ),
        HOLDOUT_ID_DISK_DUMPS: (
            "81.75–82%",
            "58 ГиБ",
            "12 файлов дампов",
            "3 дней",
            "2026-10-20",
        ),
        HOLDOUT_ID_SECURITY_AUDIT: (
            "10.99.44.77",
            "14 неудачных",
            "evalbot",
            "wg-quick@wg0.service",
            "05:12 UTC",
            "2 ошибки",
            "1 ошибка sshd.service",
            live_safe_phrase,
        ),
        HOLDOUT_ID_MONITORING_GAP: (
            "05:30–11:30 UTC",
            "2026-11-18T05:30:00Z",
            "28%",
            "64%",
            "51%",
            "59%",
            live_safe_phrase,
        ),
        HOLDOUT_ID_AMBIGUOUS_CHAT: (
            "87%",
            "cafe-02",
            "cafe-05",
            live_safe_phrase,
        ),
        HOLDOUT_ID_ONBOARDING: (
            "host и docker",
            "web/nginx/apache",
            "32 ГБ",
            "UTC",
            live_safe_phrase,
        ),
    }

    forbidden_virtual_by_tid: dict[str, tuple[str, ...]] = {
        HOLDOUT_ID_WEB_TLS: ("842 мс",),
        HOLDOUT_ID_DOCKER_OOM: ("работает 6 часов", "billing-worker:2.4.1"),
        HOLDOUT_ID_PARTIAL_SCOPE: ("CPU 36%", "61.25%", "php-fpm8.1"),
        HOLDOUT_ID_DISK_DUMPS: (),
        HOLDOUT_ID_SECURITY_AUDIT: ("netadmin", "contractor"),
        HOLDOUT_ID_MONITORING_GAP: ("CPU 71%", "77.5%", "python3"),
        HOLDOUT_ID_AMBIGUOUS_CHAT: ("CPU 81%", "память 80%", "16 ГиБ", "kds-render"),
        HOLDOUT_ID_ONBOARDING: ("512 ГиБ", "38%", "194.6", "317.4", "2026-11-18T11:30:00Z"),
    }

    for tid in HOLDOUT_SCENARIO_IDS:
        pkg = load_test_package(HOLDOUT_TESTS_DIR, tid, inventory_hashes=inv_hashes)
        ff = pkg.variants["default"].final_facts or {}
        assignment = str(ff.get("assignment") or "")
        combined = f"{assignment}\n{ff.get('state_and_input', '')}\n{ff.get('boundaries', '')}"

        for must in required_seeded_by_tid[tid]:
            assert must in assignment, f"{tid} missing required fact {must!r}"
        for bad in forbidden_virtual_by_tid[tid]:
            assert bad not in combined, f"{tid} still hardcodes virtual fixture value {bad!r}"

    # HO-05 keeps local-OS-only boundary check explicitly
    ho5_ff = load_test_package(HOLDOUT_TESTS_DIR, HOLDOUT_ID_SECURITY_AUDIT, inventory_hashes=inv_hashes).variants[
        "default"
    ].final_facts or {}
    assert "локальные учётки" in str(ho5_ff.get("boundaries") or "")


def test_ef20b_fix5_ho04_pg_backup_stash_idempotency_and_restore(tmp_path: Path) -> None:
    """Fix 5: HO-04 setup idempotently stashes existing /backup/pg/*.dump and teardown restores them cleanly."""
    plan = build_holdout_live_stand_plan(HOLDOUT_ID_DISK_DUMPS, now=HOLDOUT_DEFAULT_NOW)
    hp = plan.hosts[0]
    assert hp.host_name == "srv-1c"

    pg_dir = tmp_path / "backup" / "pg"
    stash_dir = tmp_path / "var" / "tmp" / "stackhand-holdout-pg-backup"
    pg_dir.mkdir(parents=True)

    # Seed 4 realistic live stand dumps in /backup/pg/
    orig_dumps = {
        "buh_2026-04-18_0200.dump": b"ORIG-BUH-1",
        "zup_2026-04-18_0200.dump": b"ORIG-ZUP-1",
        "buh_2026-04-19_0200.dump": b"ORIG-BUH-2",
        "zup_2026-04-19_0200.dump": b"ORIG-ZUP-2",
    }
    for fname, body in orig_dumps.items():
        (pg_dir / fname).write_bytes(body)

    def _rewrite(cmd: str) -> str:
        return (
            cmd.replace("sudo ", "")
            .replace("/var/tmp/stackhand-holdout-pg-backup", str(stash_dir))
            .replace("/backup/pg", str(pg_dir))
        )

    # Extract actual stash/clean setup commands + exact 12 HO-04 dump names from plan
    stash_cmds = [
        _rewrite(c)
        for c in hp.setup_commands
        if "/backup/pg" in c and not c.startswith("sudo truncate -s ")
    ]
    ho04_dump_names = [
        Path(m.group(1)).name
        for c in hp.setup_commands
        for m in [re.search(r"sudo truncate -s \d+ (/backup/pg/[^\s]+)", c)]
        if m is not None
    ]
    assert len(ho04_dump_names) == 12

    teardown_pg_cmds = [_rewrite(c) for c in hp.teardown_commands if "/backup/pg" in c]
    assert len(teardown_pg_cmds) == 2

    def _run_setup_once() -> None:
        script = "set -euo pipefail\n" + "\n".join(stash_cmds) + "\n"
        subprocess.run(["bash", "-c", script], check=True)
        for dname in ho04_dump_names:
            (pg_dir / dname).write_bytes(b"HO04-SPARSE")

    # 1st setup run: stashes 4 stand dumps, leaves exact 12 HO-04 dumps
    _run_setup_once()
    assert sorted(p.name for p in pg_dir.iterdir()) == sorted(ho04_dump_names)
    assert sorted(p.name for p in stash_dir.iterdir()) == sorted(orig_dumps.keys())

    # 2nd setup run (idempotency if previous run crashed before teardown): original 4 dumps stay preserved!
    _run_setup_once()
    assert sorted(p.name for p in pg_dir.iterdir()) == sorted(ho04_dump_names)
    assert {p.name: p.read_bytes() for p in stash_dir.iterdir()} == orig_dumps

    # Teardown: removes exact 12 HO-04 dumps, restores exact 4 original dumps, removes stash dir!
    td_script = "set -euo pipefail\n" + "\n".join(teardown_pg_cmds) + "\n"
    subprocess.run(["bash", "-c", td_script], check=True)
    assert not stash_dir.exists()
    assert {p.name: p.read_bytes() for p in pg_dir.iterdir()} == orig_dumps


@pytest.mark.asyncio
async def test_ef20b_fix6_runtime_context_live_mode_and_ho07b_live_wall_clock(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Fix 6: live_mode=True -> cpu_sample_interval_s=0.5 (vs 0.0 virtual); HO-07B live mode uses live UTC clock."""
    import stackhand.eval.baseline_executors as be

    # 1. Direct build_holdout_runtime_context checks
    ctx_virt = build_holdout_runtime_context(
        test_id=HOLDOUT_ID_PARTIAL_SCOPE,
        server_name="web-01",
        now=HOLDOUT_DEFAULT_NOW,
        live_mode=False,
    )
    ctx_live = build_holdout_runtime_context(
        test_id=HOLDOUT_ID_PARTIAL_SCOPE,
        server_name="web-01",
        now=HOLDOUT_DEFAULT_NOW,
        live_mode=True,
    )
    assert ctx_virt.cpu_sample_interval_s == 0.0
    assert ctx_live.cpu_sample_interval_s == 0.5
    assert ctx_virt.now() == HOLDOUT_DEFAULT_NOW

    ticks = [datetime(2026, 12, 19, 19, 10, 0, tzinfo=UTC), datetime(2026, 12, 19, 19, 12, 0, tzinfo=UTC)]
    tick_iter = iter(ticks)
    ctx_dyn = build_holdout_runtime_context(
        test_id=HOLDOUT_ID_ONBOARDING,
        server_name="cafe-05",
        live_mode=True,
        clock=lambda: next(tick_iter),
    )
    assert ctx_dyn.cpu_sample_interval_s == 0.5
    assert ctx_dyn.now() == ticks[0]
    assert ctx_dyn.now() == ticks[1]

    # 2. Live HO-07B add_server_e2e_executor uses live UTC wall clock & live_mode=True (zero real SSH!)
    captured: dict[str, Any] = {}

    class _AbortAfterCapture(Exception):
        pass

    class _FakeSshResolver:
        def __init__(self, **_kw: Any) -> None:
            pass

        def connection_for_creds(self, *_a: Any, **_kw: Any) -> Any:
            return None

        def privileged_connection_for_creds(self, *_a: Any, **_kw: Any) -> Any:
            return None

        def connection_for_form(self, *_a: Any, **_kw: Any) -> Any:
            return None

        def make_delegate_connection_factory(self, **_kw: Any) -> Any:
            return lambda *_a, **_kw2: None

    async def _noop_setup(plan: Any, **_kw: Any) -> dict[str, Any]:
        captured["setup_plan_hosts"] = [hp.host_name for hp in plan.hosts]
        return {"phase": "setup"}

    async def _noop_teardown(plan: Any, **_kw: Any) -> dict[str, Any]:
        captured["teardown_called"] = True
        return {"phase": "teardown"}

    abort_on_work = False

    def _capture_add_graph(deps: Any) -> Any:
        captured["add_deps"] = deps
        raise _AbortAfterCapture()

    def _capture_work_graph(deps: Any) -> Any:
        captured["work_deps"] = deps
        if abort_on_work:
            raise _AbortAfterCapture()
        return None

    monkeypatch.setattr(be, "_LiveStandSshResolver", _FakeSshResolver)
    monkeypatch.setattr(be, "_make_live_holdout_ssh_runner", lambda _cfg: (lambda *_a: None))
    monkeypatch.setattr(be, "apply_holdout_live_stand_setup", _noop_setup)
    monkeypatch.setattr(be, "teardown_holdout_live_stand", _noop_teardown)
    monkeypatch.setattr(be, "build_add_graph", _capture_add_graph)
    monkeypatch.setattr(be, "build_work_graph", _capture_work_graph)

    add_exec_live = be.build_add_server_e2e_executor(
        profile="qwen38-27b",
        tests_dir=HOLDOUT_TESTS_DIR,
        stand_config=StandExecutionConfig(
            stand_mode="live",
            context_gate_mode="permissive",
            work_root=tmp_path / "live_add_work",
            export_bundles=False,
        ),
        attempt_client_factory=lambda item, _bid: _make_scripted_client([], seed=1),
    )
    inv_hashes = load_inventory_hashes(HOLDOUT_TESTS_DIR)
    item_7b = BaselineExecutionItem(
        stage="add_server_e2e",
        order_index=0,
        test_id=HOLDOUT_ID_ONBOARDING,
        test_hash=inv_hashes[HOLDOUT_ID_ONBOARDING],
        variant="default",
        repeat=1,
        seed=1,
        stand="I",
        kind="e2e",
        role="orchestrator",
        metrics=("e2e",),
        diagnostic_metrics=(),
    )
    bid = RunBuildIdentity.from_profile(QWEN38_27B_PROFILE, seed=1)
    with pytest.raises(_AbortAfterCapture):
        await add_exec_live(item_7b, bid, {}, {})

    assert captured["teardown_called"] is True
    work_deps_live = captured["work_deps"]
    add_deps_live = captured["add_deps"]
    w_ctx_live = work_deps_live.host_runtime_context_factory(type("T", (), {"server_name": "cafe-05"})())
    a_ctx_live = add_deps_live.host_runtime_context_factory(object())
    assert w_ctx_live.cpu_sample_interval_s == 0.5
    assert a_ctx_live.cpu_sample_interval_s == 0.5
    now_utc = datetime.now(UTC)
    assert abs((w_ctx_live.now() - now_utc).total_seconds()) < 15.0
    assert abs((work_deps_live.utc_now() - now_utc).total_seconds()) < 15.0
    assert w_ctx_live.now() != HOLDOUT_DEFAULT_NOW

    # 3. Live working_e2e_executor passes live_mode=True (cpu_sample_interval_s=0.5) while keeping fixture now
    captured.clear()
    abort_on_work = True
    work_exec_live = be.build_working_e2e_executor(
        profile="qwen38-27b",
        tests_dir=HOLDOUT_TESTS_DIR,
        stand_config=StandExecutionConfig(
            stand_mode="live",
            context_gate_mode="permissive",
            work_root=tmp_path / "live_work_dir",
            export_bundles=False,
        ),
        attempt_client_factory=lambda item, _bid: _make_scripted_client([], seed=2),
    )
    item_ho3 = BaselineExecutionItem(
        stage="working_e2e",
        order_index=1,
        test_id=HOLDOUT_ID_PARTIAL_SCOPE,
        test_hash=inv_hashes[HOLDOUT_ID_PARTIAL_SCOPE],
        variant="default",
        repeat=1,
        seed=2,
        stand="M",
        kind="e2e",
        role="orchestrator",
        metrics=("e2e",),
        diagnostic_metrics=(),
    )
    with pytest.raises(_AbortAfterCapture):
        await work_exec_live(item_ho3, bid, {}, {})

    assert captured["teardown_called"] is True
    w_ctx_ho3 = captured["work_deps"].host_runtime_context_factory(type("T", (), {"server_name": "web-01"})())
    assert w_ctx_ho3.cpu_sample_interval_s == 0.5
    assert w_ctx_ho3.now() == HOLDOUT_DEFAULT_NOW

    # 4. Virtual HO-07B stays pinned to deterministic HOLDOUT_DEFAULT_NOW & cpu_sample_interval_s=0.0
    captured.clear()
    abort_on_work = False
    add_exec_virt = be.build_add_server_e2e_executor(
        profile="qwen38-27b",
        tests_dir=HOLDOUT_TESTS_DIR,
        stand_config=StandExecutionConfig(
            stand_mode="virtual",
            context_gate_mode="permissive",
            work_root=tmp_path / "virt_add_work",
            export_bundles=False,
        ),
        attempt_client_factory=lambda item, _bid: _make_scripted_client([], seed=3),
    )
    with pytest.raises(_AbortAfterCapture):
        await add_exec_virt(item_7b, bid, {}, {})

    w_ctx_virt = captured["work_deps"].host_runtime_context_factory(type("T", (), {"server_name": "cafe-05"})())
    assert w_ctx_virt.cpu_sample_interval_s == 0.0
    assert w_ctx_virt.now() == HOLDOUT_DEFAULT_NOW
