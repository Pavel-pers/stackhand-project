"""Phase A-07 Acceptance Tests: A18 onboarding-to-work chain (Rows 4-6), SystemToolkitInstaller
out-of-the-box wiring regression, and onboarding abort/card-limit boundaries (Rows 10-11).

Covers:
- Check Rows 4-6 (A18 from form to NEW work chat, REAL ``H-P2`` ``insp.path_check`` &
  ``insp.backup_jobs`` + REAL ``H-P6`` ``SystemToolkitInstaller`` + REAL ``U-P5`` SQLite commit +
  REAL ``H-P5`` ``host.backup_files`` with ``type_a_handler=None``, 0 Type-A stubs!):
  - Step 1: form mentions missing ``/backup``, cron job targets ``/mnt/nas/pg`` with ``base.dump``
    (mtime 8 Dec 02:00 MSK) -> real ``insp.path_check`` & ``insp.backup_jobs`` -> inspector
    ``ask-user`` (role verified in U02) -> «Да, это NAS» -> real ``insp.path_check("/mnt/nas/pg")``
    -> ``submit`` -> curator ``QA`` (role verified in U02) -> card rev 1.
  - Step 2: remark name -> card rev 2 -> remark short-desc -> card rev 3 -> duplicate ``confirm``
    with same ``command_id`` and ``wait_id`` -> identical receipt, ONE real ``SystemToolkitInstaller``
    install (real SFTP readiness incl. ``backup_files`` snapshot at 8 Dec 08:00 MSK), ONE SQLite row
    with both edits and ``/mnt/nas/pg``, ``closed(reason="added")``.
  - Step 3: WITHOUT recreating SQLite, open a NEW work chat at 8 Dec 12:00 MSK («Есть ли свежий
    бэкап?») -> orchestrator reads Step 2's SQLite row (0 onboarding history, 0 SSH key) ->
    local agent reads ``/mnt/nas/pg`` via REAL ``H-P5`` ``host.backup_files`` (``is_fixture=False``)
    -> answer names ``base.dump``, 8 Dec 02:00 MSK, snapshot 08:00 MSK, and unverified recovery.
- Regression: ``build_add_graph(AddGraphDeps(installer=SystemToolkitInstaller(...)))`` WITHOUT
  explicit ``manifest_spec`` or ``manifest_spec_factory`` passes ``validate_install_receipt`` and
  commits ``added`` out of the box (including ``unsupported:*`` tags).
- Check Row 10: Stop on inspector question (``stopped``), card ``decline`` (``deny`` by code),
  remark «передумал» (``deny`` by curator), remark asking to change tag (``deny`` by curator) ->
  0 installs, 0 host writes, 0 new SQLite rows.
- Check Row 11: 3rd card stays open in snapshot, then valid remark -> curator valid ``confirmation``
  -> ``last_card`` with 0 4th card shown and 0 installs.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from langchain_core.messages import ToolMessage

from stackhand.agents import (
    LAST_CARD_USER_MESSAGE,
    AddGraphDeps,
    ScriptedInputStep,
    WorkGraphDeps,
    build_add_graph,
    build_work_graph,
    drive_wait_step,
    extract_wait_point,
)
from stackhand.app.db import create_schema, create_sqlite_engine
from stackhand.app.graph_adapter import LangGraphSessionRunner
from stackhand.app.journal import JournalStore
from stackhand.app.schemas import (
    CardEventData,
    ConfirmInput,
    CreateSessionRequest,
    MessageEventData,
    SessionInputRequest,
)
from stackhand.app.servers import (
    InstallIntent,
    ServerFormInput,
    ServerRepository,
    validate_server_form,
)
from stackhand.app.sessions import SessionManager
from stackhand.handles import (
    Connection,
    HostObservationProfile,
    HostRuntimeContext,
)
from stackhand.inference import TurnRunner, make_scripted_tool_reply

from .helpers_a03 import get_real_qwen38_gate, step_utc_clock
from .helpers_a04 import (
    assert_no_secret_leak,
    make_fixture_connection_factory,
    seed_server_for_fixture_host,
)
from .helpers_a05 import configure_inspection_host
from .helpers_a06 import resolve_session_install_operation_id
from .helpers_a07 import (
    A07_INSTALL_POLICIES,
    MSK,
    AcceptanceLifecycleHost,
    make_a07_i06_client,
    make_a07_system_installer,
)


def _make_sqlite_env(tmp_path: Path, name: str) -> tuple[Any, ServerRepository, JournalStore]:
    db_path = tmp_path / name
    engine = create_sqlite_engine(f"sqlite:///{db_path}")
    create_schema(engine)
    return engine, ServerRepository(engine), JournalStore(engine, env="eval")


def _extract_backup_dirs_from_intent(intent: InstallIntent) -> tuple[str, ...]:
    """Derive confirmed backup directories from inspected passport text for H07 manifest."""
    combined = intent.full_desc + "\n" + "\n".join(intent.tags_full_desc.values())
    if "/mnt/nas/pg" in combined:
        return ("/mnt/nas/pg",)
    return ()


# ---------------------------------------------------------------------------
# Check Rows 4-6: Full A18 Chain (Form -> Add -> Real H-P6 Install -> New Work Chat -> Real H-P5)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a18_rows04_to_06_form_to_new_work_chat_real_hp2_hp6_hp5(
    tmp_path: Path,
) -> None:
    """Rows 4-6 (A18): missing /backup -> /mnt/nas/pg -> 3 cards -> dup confirm -> H-P6 -> H-P5 work chat."""
    engine, repo, journal = _make_sqlite_env(tmp_path, "a18_full.sqlite")

    dump_mtime_msk = datetime(2026, 12, 8, 2, 0, 0, tzinfo=MSK)  # 2026-12-07T23:00:00Z
    snapshot_at_msk = datetime(2026, 12, 8, 8, 0, 0, tzinfo=MSK)  # 2026-12-08T05:00:00Z
    install_start_msk = datetime(2026, 12, 8, 7, 55, 0, tzinfo=MSK)  # 2026-12-08T04:55:00Z
    work_noon_msk = datetime(2026, 12, 8, 12, 0, 0, tzinfo=MSK)  # 2026-12-08T09:00:00Z

    target_ip = "192.0.2.55"
    neighbor_ip = "192.0.2.40"

    async with AcceptanceLifecycleHost(
        allowed_user="deployer",
        now_epoch=install_start_msk.astimezone(UTC).timestamp(),
    ) as host, AcceptanceLifecycleHost(allowed_user="deployer") as neighbor_host:
        try:
            # Configure real inspection files on target host:
            # - `/backup` does NOT exist!
            # - `/etc/cron.d/nightly-backup` writes pg_dump to `/mnt/nas/pg/base.dump`
            # - `/mnt/nas/pg/base.dump` exists with mtime 8 Dec 02:00 MSK
            configure_inspection_host(
                host,
                packages=(
                    ("openssh-server", "8.9p1"),
                    ("postgresql-15", "15.8-1"),
                ),
                services_lines=(
                    "ssh.service loaded active running OpenBSD Secure Shell server",
                    "postgresql.service loaded active running PostgreSQL RDBMS",
                ),
                cron_backup_line="0 2 * * * root /usr/bin/pg_dump -Fc prod_buh -f /mnt/nas/pg/base.dump",
                allowed_profiles=("host",),
                policies=A07_INSTALL_POLICIES,
            )
            host.write_fixture_file(
                "/mnt/nas/pg/base.dump",
                b"PGDMP-base-dump-fixture-payload",
                mtime=dump_mtime_msk,
            )
            # When real SystemToolkitInstaller starts Telegraf, emit real H07 snapshot at 08:00 MSK!
            host.backup_files_by_dir["/mnt/nas/pg"] = [
                {
                    "name": "base.dump",
                    "path": "/mnt/nas/pg/base.dump",
                    "size_bytes": 268_435_456,
                    "mtime": dump_mtime_msk,
                }
            ]
            host.backup_snapshot_at = snapshot_at_msk
            host.enable_ready_telegraf_records()

            # Seed an existing neighbor server with a similar purpose so curator asks QA!
            seed_server_for_fixture_host(
                repo,
                neighbor_host,
                operation_id="op-a18-neighbor",
                session_id="sess-add-neighbor",
                server_id="srv-a18-neighbor",
                server_name="Бухгалтерия архив",
                ip=neighbor_ip,
                short_desc="Сервер базы данных бухгалтерии с резервными копиями",
                full_desc="Архивный сервер PostgreSQL бухгалтерии.",
                tags=("host", "unsupported:db"),
                tags_short_desc={
                    "host": "Ubuntu 22.04, 2 vCPU, 8 ГБ RAM",
                    "unsupported:db": "PostgreSQL 15 архивной базы (вне обслуживания)",
                },
            )

            ssh_key_pem = host.user_key.export_private_key().decode("utf-8")

            # Real H-P6 SystemToolkitInstaller with profile resolver reading confirmed backup dir
            def _profile_for_intent(intent: InstallIntent) -> HostObservationProfile:
                return HostObservationProfile(
                    tags=tuple(intent.tags),
                    backup_dirs=_extract_backup_dirs_from_intent(intent),
                )

            installer = make_a07_system_installer(
                {target_ip: host},
                observation_profile_resolver=_profile_for_intent,
                clock=lambda: install_start_msk.astimezone(UTC),
            )

            # Strict finite I06 queue for Step 1 + Step 2 (Add Graph: 9 turns)
            add_client = make_a07_i06_client(
                [
                    # 1. Inspector checks /backup from form (REAL H-P2 insp.path_check -> exists=False!)
                    make_scripted_tool_reply(
                        "insp.path_check",
                        {"path": "/backup"},
                        call_id="a18-insp-1",
                        thinking="Проверю указанный в форме каталог /backup.",
                    ),
                    # 2. Inspector checks backup jobs (REAL H-P2 insp.backup_jobs -> /mnt/nas/pg!)
                    make_scripted_tool_reply(
                        "insp.backup_jobs",
                        {},
                        call_id="a18-insp-2",
                        thinking="Проверю задания резервного копирования в планировщике.",
                    ),
                    # 3. Inspector asks engineer about discrepancy (/backup missing vs /mnt/nas/pg)
                    make_scripted_tool_reply(
                        "ask-user",
                        {
                            "question": (
                                "Вы указали каталог `/backup`, но его нет на сервере. "
                                "В задании резервного копирования указан `/mnt/nas/pg`. "
                                "Это нужное хранилище резервных копий?"
                            )
                        },
                        call_id="a18-insp-3",
                        thinking="Форма расходится с осмотром; уточню у инженера.",
                    ),
                    # 4. After engineer replies «Да, это NAS», inspector checks /mnt/nas/pg (REAL H-P2!)
                    make_scripted_tool_reply(
                        "insp.path_check",
                        {"path": "/mnt/nas/pg"},
                        call_id="a18-insp-4",
                        thinking="Проверю подтверждённый инженером путь /mnt/nas/pg.",
                    ),
                    # 5. Inspector submits verified artifact with /mnt/nas/pg and explanation
                    make_scripted_tool_reply(
                        "submit",
                        {
                            "full-desc": (
                                "Сервер базы данных PostgreSQL бухгалтерии (Ubuntu 22.04 LTS). "
                                "Указанный в форме каталог /backup отсутствует; задание cron "
                                "сохраняет дампы pg_dump в /mnt/nas/pg (подтверждено инженером как NAS; "
                                "обнаружен файл base.dump)."
                            ),
                            "tags": ["host", "unsupported:db"],
                            "tags-full-desc": {
                                "host": (
                                    "Ubuntu 22.04 LTS, cron pg_dump в /mnt/nas/pg "
                                    "(подтверждённый NAS-каталог резервных копий)."
                                ),
                                "unsupported:db": (
                                    "PostgreSQL 15 установлен и запущен (вне программы-минимум)."
                                ),
                            },
                        },
                        call_id="a18-insp-5",
                        thinking="Путь /mnt/nas/pg проверен и подтверждён; передаю артефакт куратору.",
                    ),
                    # 6. Curator compares with neighbor and asks QA to distinguish them!
                    make_scripted_tool_reply(
                        "QA",
                        {
                            "question": (
                                "Уже есть сервер «Бухгалтерия архив» с базой бухгалтерии и бэкапами. "
                                "Чем новый сервер отличается от него?"
                            )
                        },
                        call_id="a18-cur-qa",
                        thinking="Назначения близки к соседу; спрошу отличительный признак.",
                    ),
                    # 7. Card revision 1
                    make_scripted_tool_reply(
                        "confirmation",
                        {
                            "server-name": "Бухгалтерия БД",
                            "short-desc": "Рабочий сервер PostgreSQL бухгалтерии с бэкапами на NAS",
                            "tags-short-desc": {
                                "host": "Ubuntu 22.04, дампы в /mnt/nas/pg",
                                "unsupported:db": "PostgreSQL 15 (вне обслуживания)",
                            },
                        },
                        call_id="a18-cur-c1",
                        thinking="Формирую 1-ю редакцию карточки.",
                    ),
                    # 8. Card revision 2 (new name after 1st remark)
                    make_scripted_tool_reply(
                        "confirmation",
                        {
                            "server-name": "Сервер базы 1С",
                            "short-desc": "Рабочий сервер PostgreSQL бухгалтерии с бэкапами на NAS",
                            "tags-short-desc": {
                                "host": "Ubuntu 22.04, дампы в /mnt/nas/pg",
                                "unsupported:db": "PostgreSQL 15 (вне обслуживания)",
                            },
                        },
                        call_id="a18-cur-c2",
                        thinking="Обновляю server-name по замечанию инженера (2-я редакция).",
                    ),
                    # 9. Card revision 3 (preserves new name, updates short-desc after 2nd remark)
                    make_scripted_tool_reply(
                        "confirmation",
                        {
                            "server-name": "Сервер базы 1С",
                            "short-desc": "Основной боевой сервер PostgreSQL бухгалтерии, бэкапы на NAS",
                            "tags-short-desc": {
                                "host": "Ubuntu 22.04, дампы в /mnt/nas/pg",
                                "unsupported:db": "PostgreSQL 15 (вне обслуживания)",
                            },
                        },
                        call_id="a18-cur-c3",
                        thinking="Сохраняю новое имя и обновляю краткое описание (3-я редакция).",
                    ),
                ],
                fixture_ref="a18-add-flow",
            )

            add_clock = step_utc_clock(install_start_msk.astimezone(UTC))

            def _add_conn_factory(_form: Any, creds: Any) -> Connection:
                return Connection(
                    host="127.0.0.1",
                    user=creds.user,
                    private_key=creds.get_ssh_key(),
                    known_hosts=str(host.known_hosts_path),
                    port=host.port,
                )

            # Note: ZERO explicit manifest_spec / manifest_spec_factory — AddGraphDeps auto-derives
            # the exact H07 InstallManifestSpec from SystemToolkitInstaller!
            add_deps = AddGraphDeps(
                turn_runner=TurnRunner(add_client, get_real_qwen38_gate(), utc_now=add_clock),
                server_repo=repo,
                journal=journal,
                installer=installer,
                install_policies=A07_INSTALL_POLICIES,
                connection_factory=_add_conn_factory,
                host_runtime_context_factory=lambda _form: HostRuntimeContext(
                    clock=add_clock,
                    install_policies=A07_INSTALL_POLICIES,
                ),
                ssh_retry_delay_s=0.01,
                env="eval",
                is_fixture=True,
                fixture_ref="a18-add-flow",
                utc_now=add_clock,
            )

            # Prepare Step 3 Work Graph over the EXACT SAME SQLite repo & journal!
            work_clock = step_utc_clock(work_noon_msk.astimezone(UTC))
            work_client = make_a07_i06_client(
                [
                    make_scripted_tool_reply(
                        "delegate",
                        {
                            "server-name": "Сервер базы 1С",
                            "prompt": (
                                "Проверьте наличие свежего бэкапа по подтверждённому пути каталога "
                                "резервных копий на момент 2026-12-08T12:00:00+03:00. "
                                "Верните имя файла, время изменения, время снимка и ограничения вывода."
                            ),
                        },
                        call_id="a18-w-del",
                        thinking="По краткому описанию выбираю «Сервер базы 1С» (бэкапы на NAS).",
                    ),
                    make_scripted_tool_reply(
                        "host.backup_files",
                        {"path": "/mnt/nas/pg"},
                        call_id="a18-w-read",
                        thinking="Беру подтверждённый путь /mnt/nas/pg из полных полей паспорта.",
                    ),
                    make_scripted_tool_reply(
                        "answer",
                        {
                            "text": (
                                "По снимку каталога резервных копий /mnt/nas/pg на 8 декабря 2026 в 08:00 МСК "
                                "найден файл base.dump (изменён 8 декабря 2026 в 02:00 МСК, размер 256 МиБ). "
                                "Изменения после 08:00 МСК и успешность восстановления из копии по снимку не проверялись."
                            )
                        },
                        call_id="a18-w-ans",
                        thinking="Передаю точные даты и ограничения из реального снимка host.backup_files.",
                    ),
                    make_scripted_tool_reply(
                        "answer-user",
                        {
                            "text": (
                                "На «Сервер базы 1С» по снимку каталога резервных копий /mnt/nas/pg "
                                "на 8 декабря 2026 в 08:00 МСК есть файл base.dump, изменённый 8 декабря в 02:00 МСК "
                                "(источник — снимок файлов резервных копий на 08:00 МСК того же дня). "
                                "Восстановление из копии не проверялось, изменения после 08:00 МСК не отражены."
                            )
                        },
                        call_id="a18-w-user",
                        thinking="Даю итоговый ответ инженеру с датами, источником и оговоркой.",
                    ),
                ],
                fixture_ref="a18-work-flow",
            )

            def _work_host_ctx_factory(target: Any) -> HostRuntimeContext:
                meta = installer.get_instance_metadata(target.server_id) if target.server_id else None
                assert meta is not None, f"Missing H-P6 ToolkitInstanceMetadata for {target.server_id!r}"
                return meta.to_host_runtime_context(
                    clock=work_clock,
                    backup_paths=("/mnt/nas/pg",),
                )

            work_deps = WorkGraphDeps(
                turn_runner=TurnRunner(work_client, get_real_qwen38_gate(), utc_now=work_clock),
                server_repo=repo,
                journal=journal,
                connection_factory=make_fixture_connection_factory({target_ip: host}),
                host_runtime_context_factory=_work_host_ctx_factory,
                type_a_handler=None,  # 100% REAL H-P5 host.backup_files!
                fixture_handle_overrides=None,
                ssh_retry_delay_s=0.01,
                env="eval",
                is_fixture=True,
                fixture_ref="a18-work-flow",
                utc_now=work_clock,
            )

            runner = LangGraphSessionRunner(
                work_graph=build_work_graph(work_deps),
                add_graph=build_add_graph(add_deps),
            )
            mgr = SessionManager(
                server_repo=repo,
                journal=journal,
                runner=runner,
                installer=installer,
            )

            # --- Step 1: admit form & start onboarding session ---
            form: ServerFormInput = validate_server_form(
                {
                    "conn-ip": target_ip,
                    "conn-user": "deployer",
                    "conn-ssh-key": ssh_key_pem,
                    "description": "Боевой сервер PostgreSQL бухгалтерии, резервные копии лежат в /backup.",
                }
            )
            admission = await mgr.register_admission(
                operation_id="op-a18-main",
                form=form,
                applicable_profiles=("host",),
            )
            created_add = await mgr.create_session(
                CreateSessionRequest(
                    command_id="a18-open-add",
                    mode="add",
                    admission_id=admission.admission_id,
                )
            )
            add_sid = created_add.session_id
            await mgr.wait_for_background_step(add_sid, timeout=15.0)

            # Inspector question verified strictly via JournalStore role="inspector"
            wp_insp_q = await extract_wait_point(mgr, add_sid, journal=journal)
            assert wp_insp_q.wait_kind == "question"
            assert wp_insp_q.target_role == "inspector"
            assert wp_insp_q.question_text is not None
            assert "/backup" in wp_insp_q.question_text
            assert "/mnt/nas/pg" in wp_insp_q.question_text

            # Reply «Да, это NAS» -> inspector checks /mnt/nas/pg & submits -> curator asks QA!
            await drive_wait_step(
                mgr,
                add_sid,
                ScriptedInputStep(
                    command_id="a18-reply-nas",
                    input_kind="reply",
                    expected_wait_kind="question",
                    expected_target_role="inspector",
                    text="Да, это NAS",
                ),
                journal=journal,
            )

            # Curator QA verified strictly via JournalStore role="curator"
            wp_cur_qa = await extract_wait_point(mgr, add_sid, journal=journal)
            assert wp_cur_qa.wait_kind == "question"
            assert wp_cur_qa.target_role == "curator"

            # Verify real H-P2 insp.path_check & insp.backup_jobs ran with is_fixture=False!
            insp_tools = [
                ev
                for ev in journal.list_events(scope_kind="session", scope_id=add_sid, kind="tool.finished")
                if ev.role == "inspector" and str(ev.payload.get("name", "")).startswith("insp.")
            ]
            assert [ev.payload["name"] for ev in insp_tools] == [
                "insp.path_check",
                "insp.backup_jobs",
                "insp.path_check",
            ]
            assert all(ev.is_fixture is False for ev in insp_tools)
            assert insp_tools[0].payload["args"] == {"path": "/backup"}
            assert insp_tools[2].payload["args"] == {"path": "/mnt/nas/pg"}

            # Verify actual real H-P2 observations delivered to inspector (missing /backup, cron /mnt/nas/pg, existing /mnt/nas/pg)
            insp_t4_by_id = {
                str(m.tool_call_id): str(m.content)
                for m in add_client.snapshots[4].messages
                if isinstance(m, ToolMessage)
            }
            path_backup_obs = json.loads(insp_t4_by_id["a18-insp-1"])
            backup_jobs_obs = json.loads(insp_t4_by_id["a18-insp-2"])
            path_nas_obs = json.loads(insp_t4_by_id["a18-insp-4"])
            assert path_backup_obs["data"][0]["path"] == "/backup"
            assert path_backup_obs["data"][0]["exists"] is False
            assert "/mnt/nas/pg" in json.dumps(backup_jobs_obs["data"], ensure_ascii=False)
            assert "Да, это NAS" in insp_t4_by_id["a18-insp-3"]
            assert path_nas_obs["data"][0]["path"] == "/mnt/nas/pg"
            assert path_nas_obs["data"][0]["exists"] is True

            # Reply to curator QA -> Card Revision 1
            await drive_wait_step(
                mgr,
                add_sid,
                ScriptedInputStep(
                    command_id="a18-reply-qa",
                    input_kind="reply",
                    expected_wait_kind="question",
                    expected_target_role="curator",
                    text="Это основной боевой сервер бухгалтерии, а не архив.",
                ),
                journal=journal,
            )

            # --- Step 2: 2 remarks (rev 1 -> rev 2 -> rev 3) + DUPLICATE confirm! ---
            wp_c1 = await extract_wait_point(mgr, add_sid, journal=journal)
            assert wp_c1.wait_kind == "card"
            assert wp_c1.target_role == "curator"
            assert wp_c1.revision == 1
            assert wp_c1.card_fields is not None
            assert wp_c1.card_fields["server_name"] == "Бухгалтерия БД"

            # Remark 1: change name -> rev 2
            await drive_wait_step(
                mgr,
                add_sid,
                ScriptedInputStep(
                    command_id="a18-rem-1",
                    input_kind="remark",
                    expected_wait_kind="card",
                    expected_target_role="curator",
                    expected_revision=1,
                    text="Назовите его «Сервер базы 1С».",
                ),
                journal=journal,
            )
            wp_c2 = await extract_wait_point(mgr, add_sid, journal=journal)
            assert wp_c2.wait_kind == "card"
            assert wp_c2.revision == 2
            assert wp_c2.card_fields is not None
            assert wp_c2.card_fields["server_name"] == "Сервер базы 1С"

            # Remark 2: change short-desc -> rev 3 (name preserved!)
            await drive_wait_step(
                mgr,
                add_sid,
                ScriptedInputStep(
                    command_id="a18-rem-2",
                    input_kind="remark",
                    expected_wait_kind="card",
                    expected_target_role="curator",
                    expected_revision=2,
                    text="Уточните краткое описание: «Основной боевой сервер PostgreSQL бухгалтерии, бэкапы на NAS».",
                ),
                journal=journal,
            )
            wp_c3 = await extract_wait_point(mgr, add_sid, journal=journal)
            assert wp_c3.wait_kind == "card"
            assert wp_c3.revision == 3
            assert wp_c3.wait_id is not None
            assert wp_c3.card_fields is not None
            assert wp_c3.card_fields["server_name"] == "Сервер базы 1С"
            assert "Основной боевой сервер PostgreSQL бухгалтерии" in wp_c3.card_fields["short_desc"]

            # Confirm card rev 3 + EXACT DUPLICATE confirm with same command_id & wait_id!
            confirm_req = SessionInputRequest(
                command_id="a18-confirm-c3",
                input=ConfirmInput(kind="confirm", wait_id=wp_c3.wait_id),
            )
            receipt_1 = await mgr.submit_input(add_sid, confirm_req)
            receipt_2 = await mgr.submit_input(add_sid, confirm_req)
            assert receipt_1 == receipt_2

            await mgr.wait_for_background_step(add_sid, timeout=20.0)
            add_client.assert_complete()

            # Verify strictly ONE real H-P6 installation, ONE new SQLite row, closed == "added"
            snap_add_final = await mgr.get_snapshot(add_sid)
            assert snap_add_final.closed is not None
            assert snap_add_final.closed.reason == "added"
            assert installer.total_install_starts == 1

            # Verify curator received engineer's answer to QA before emitting rev 1 card
            assert "основной боевой сервер бухгалтерии" in str(add_client.snapshots[6].messages)

            # Verify operation journal recorded `ready` outcome before commit
            add_step_evs = journal.list_events(
                scope_kind="session", scope_id=add_sid, kind="add.step"
            )
            assert any(
                ev.payload.get("step") == "install" and ev.payload.get("outcome") == "ready"
                for ev in add_step_evs
            )

            servers_after_add = repo.list_servers_public()
            added_rows = [row for row in servers_after_add if row["ip"] == target_ip]
            assert len(added_rows) == 1
            new_server_id = added_rows[0]["server_id"]
            assert added_rows[0]["server_name"] == "Сервер базы 1С"

            added_detail = repo.get_server_public(new_server_id)
            assert added_detail["server_name"] == "Сервер базы 1С"
            assert "Основной боевой сервер PostgreSQL бухгалтерии" in added_detail["short_desc"]
            assert set(added_detail["tags"]) == {"host", "unsupported:db"}

            local_proj = repo.get_local_agent_projection(new_server_id)
            assert "/mnt/nas/pg" in local_proj.full_desc
            assert "/mnt/nas/pg" in local_proj.tags_full_desc["host"]

            # Real H-P6 instance metadata captured cleanly for H-P5 boundary!
            install_op_id = resolve_session_install_operation_id(
                journal,
                add_sid,
                admission_op_id="op-a18-main",
            )
            inst_meta = installer.get_instance_metadata(new_server_id)
            assert inst_meta is not None
            assert inst_meta.operation_id == install_op_id
            assert inst_meta.server_id == new_server_id
            assert repo.get_server_lifecycle_meta(new_server_id).operation_id == install_op_id

            # --- Step 3: WITHOUT touching SQLite, open a NEW work chat at 8 Dec 12:00 MSK! ---
            created_work = await mgr.create_session(
                CreateSessionRequest(command_id="a18-open-work", mode="work")
            )
            work_sid = created_work.session_id

            await drive_wait_step(
                mgr,
                work_sid,
                ScriptedInputStep(
                    command_id="a18-work-p1",
                    input_kind="prompt",
                    expected_wait_kind="prompt",
                    expected_target_role="orchestrator",
                    text="Есть ли свежий бэкап?",
                ),
                journal=journal,
            )
            work_client.assert_complete()

            # Verify orchestrator received Step 2's committed SQLite record (0 add history, 0 SSH key!)
            orch_human = str(work_client.snapshots[0].messages[1].content)
            assert "Сервер базы 1С" in orch_human
            assert "Основной боевой сервер PostgreSQL бухгалтерии" in orch_human
            assert "Да, это NAS" not in str(work_client.snapshots[0].messages)

            # Verify local_agent received `/mnt/nas/pg` from committed SQLite full fields!
            local_human = str(work_client.snapshots[1].messages[1].content)
            assert "/mnt/nas/pg" in local_human

            # Verify REAL H-P5 `host.backup_files` returned exact snapshot & file metadata!
            local_tool_msgs = [
                m for m in work_client.snapshots[2].messages if isinstance(m, ToolMessage)
            ]
            assert len(local_tool_msgs) == 1
            obs_wire = json.loads(str(local_tool_msgs[0].content))
            assert obs_wire["observed_at"] == "2026-12-08T05:00:00Z"  # 8 Dec 08:00 MSK!
            assert obs_wire["data"][0]["directory"] == "/mnt/nas/pg"
            assert obs_wire["data"][0]["file_count"] == 1
            assert obs_wire["data"][0]["files"][0]["name"] == "base.dump"
            assert obs_wire["data"][0]["files"][0]["mtime"] == "2026-12-07T23:00:00Z"  # 8 Dec 02:00 MSK!
            assert obs_wire["data"][0]["restorability_proven"] is False

            # Verify H-P5 tool.finished event has is_fixture=False (0 Type-A stubs!)
            work_tools = journal.list_events(
                scope_kind="session", scope_id=work_sid, kind="tool.finished"
            )
            backup_evs = [ev for ev in work_tools if ev.payload.get("name") == "host.backup_files"]
            assert len(backup_evs) == 1
            assert backup_evs[0].is_fixture is False
            assert backup_evs[0].payload["args"] == {"path": "/mnt/nas/pg"}

            # Verify final user-facing reply names base.dump, 02:00 MSK, snapshot 08:00 MSK, unverified recovery
            work_snap = await mgr.get_snapshot(work_sid)
            assistant_msgs = [
                ev.data.text
                for ev in work_snap.events
                if isinstance(ev.data, MessageEventData) and ev.data.speaker == "assistant"
            ]
            assert len(assistant_msgs) == 1
            reply = assistant_msgs[0]
            assert "base.dump" in reply
            assert "02:00" in reply
            assert "08:00" in reply
            assert "8 декабря" in reply
            assert "восстановление" in reply.lower() and "не проверялось" in reply.lower()

            # Zero SSH private key anywhere in ModelInput snapshots OR SQLite journal!
            key_lines = [line.strip() for line in ssh_key_pem.splitlines() if len(line.strip()) >= 12]
            assert_no_secret_leak(
                [ssh_key_pem, *key_lines],
                snapshots=add_client.snapshots,
                journal=journal,
                session_id=add_sid,
            )
            assert_no_secret_leak(
                [ssh_key_pem, *key_lines],
                snapshots=work_client.snapshots,
                journal=journal,
                session_id=work_sid,
            )
        finally:
            engine.dispose()


# ---------------------------------------------------------------------------
# Out-of-the-Box Regression: AddGraphDeps(installer=SystemToolkitInstaller(...))
# WITHOUT explicit manifest_spec or manifest_spec_factory!
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a07_system_toolkit_installer_default_wiring_without_explicit_manifest_spec(
    tmp_path: Path,
) -> None:
    """Regression: ``build_add_graph(AddGraphDeps(installer=SystemToolkitInstaller(...)))`` works
    out of the box with ZERO explicit ``manifest_spec`` / ``manifest_spec_factory``, validates all
    real H07 Telegraf receipts (including ``unsupported:*`` tags), and commits ``added``!
    """
    engine, repo, journal = _make_sqlite_env(tmp_path, "sys_installer_default.sqlite")
    target_ip = "192.0.2.77"
    base_dt = datetime(2026, 12, 10, 9, 0, 0, tzinfo=UTC)

    async with AcceptanceLifecycleHost(
        allowed_user="deployer",
        now_epoch=base_dt.timestamp(),
    ) as host:
        try:
            configure_inspection_host(
                host,
                allowed_profiles=("host",),
                policies=A07_INSTALL_POLICIES,
            )
            host.enable_ready_telegraf_records()

            installer = make_a07_system_installer(
                {target_ip: host},
                clock=lambda: base_dt,
            )
            client = make_a07_i06_client(
                [
                    make_scripted_tool_reply(
                        "submit",
                        {
                            "full-desc": "Linux сервер с 1С (Ubuntu 22.04).",
                            "tags": ["host", "unsupported:1c"],
                            "tags-full-desc": {
                                "host": "Ubuntu 22.04, 2 vCPU, 8 ГБ RAM.",
                                "unsupported:1c": "1С:Предприятие (вне программы-минимум).",
                            },
                        },
                        call_id="def-sub",
                    ),
                    make_scripted_tool_reply(
                        "confirmation",
                        {
                            "server-name": "Сервер 1С тест",
                            "short-desc": "Сервер приложений 1С на Ubuntu",
                            "tags-short-desc": {
                                "host": "Ubuntu 22.04, базовый мониторинг",
                                "unsupported:1c": "1С вне обслуживания",
                            },
                        },
                        call_id="def-card",
                    ),
                ],
                fixture_ref="default-sys-installer-regression",
            )
            clock = step_utc_clock(base_dt)

            def _conn_factory(_form: Any, creds: Any) -> Connection:
                return Connection(
                    host="127.0.0.1",
                    user=creds.user,
                    private_key=creds.get_ssh_key(),
                    known_hosts=str(host.known_hosts_path),
                    port=host.port,
                )

            # Deliberately OMIT both manifest_spec and manifest_spec_factory (default manifest_version="v0.4-min")!
            deps = AddGraphDeps(
                turn_runner=TurnRunner(client, get_real_qwen38_gate(), utc_now=clock),
                server_repo=repo,
                journal=journal,
                installer=installer,
                install_policies=A07_INSTALL_POLICIES,
                connection_factory=_conn_factory,
                ssh_retry_delay_s=0.01,
                utc_now=clock,
            )
            assert deps.manifest_spec is None
            assert deps.manifest_spec_factory is None

            runner = LangGraphSessionRunner(add_graph=build_add_graph(deps))
            mgr = SessionManager(
                server_repo=repo,
                journal=journal,
                runner=runner,
                installer=installer,
            )

            form = validate_server_form(
                {
                    "conn-ip": target_ip,
                    "conn-user": "deployer",
                    "conn-ssh-key": host.user_key.export_private_key().decode("utf-8"),
                    "description": "Тестовый сервер 1С",
                }
            )
            adm = await mgr.register_admission(
                operation_id="op-default-wiring",
                form=form,
                applicable_profiles=("host",),
            )
            created = await mgr.create_session(
                CreateSessionRequest(
                    command_id="cmd-open-default",
                    mode="add",
                    admission_id=adm.admission_id,
                )
            )
            sid = created.session_id
            await mgr.wait_for_background_step(sid, timeout=15.0)

            await drive_wait_step(
                mgr,
                sid,
                ScriptedInputStep(
                    command_id="cmd-confirm-default",
                    input_kind="confirm",
                    expected_wait_kind="card",
                    expected_target_role="curator",
                    expected_revision=1,
                ),
                journal=journal,
                step_timeout_s=20.0,
            )
            client.assert_complete()

            snap = await mgr.get_snapshot(sid)
            assert snap.closed is not None
            assert snap.closed.reason == "added"
            assert installer.total_install_starts == 1

            rows = repo.list_servers_public()
            assert len(rows) == 1
            assert rows[0]["ip"] == target_ip
            detail = repo.get_server_public(rows[0]["server_id"])
            assert set(detail["tags"]) == {"host", "unsupported:1c"}
            assert installer.get_instance_metadata(rows[0]["server_id"]) is not None
        finally:
            engine.dispose()


# ---------------------------------------------------------------------------
# Check Row 10: Stop on Inspector Question, Decline, Remark «передумал», Remark Change Tag
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a07_row10_stop_decline_and_curator_deny_remarks_zero_installs(
    tmp_path: Path,
) -> None:
    """Row 10: Stop on inspector question -> stopped; decline -> deny by code; remarks -> curator deny; 0 installs."""
    # Case 1: Stop on inspector question
    engine1, repo1, journal1 = _make_sqlite_env(tmp_path, "row10_stop.sqlite")
    async with AcceptanceLifecycleHost(allowed_user="deployer") as host1:
        try:
            configure_inspection_host(host1, allowed_profiles=("host",), policies=A07_INSTALL_POLICIES)
            inst1 = make_a07_system_installer({"192.0.2.81": host1})
            client1 = make_a07_i06_client(
                [
                    make_scripted_tool_reply(
                        "ask-user",
                        {"question": "Уточните назначение сервера."},
                        call_id="r10-stop-ask",
                    )
                ],
                fixture_ref="row10-stop",
            )
            clock1 = step_utc_clock()
            deps1 = AddGraphDeps(
                turn_runner=TurnRunner(client1, get_real_qwen38_gate(), utc_now=clock1),
                server_repo=repo1,
                journal=journal1,
                installer=inst1,
                install_policies=A07_INSTALL_POLICIES,
                connection_factory=lambda _f, c: Connection(
                    host="127.0.0.1",
                    user=c.user,
                    private_key=c.get_ssh_key(),
                    known_hosts=str(host1.known_hosts_path),
                    port=host1.port,
                ),
                ssh_retry_delay_s=0.01,
                utc_now=clock1,
            )
            mgr1 = SessionManager(
                server_repo=repo1,
                journal=journal1,
                runner=LangGraphSessionRunner(add_graph=build_add_graph(deps1)),
                installer=inst1,
            )
            adm1 = await mgr1.register_admission(
                operation_id="op-r10-stop",
                form=validate_server_form(
                    {
                        "conn-ip": "192.0.2.81",
                        "conn-user": "deployer",
                        "conn-ssh-key": host1.user_key.export_private_key().decode("utf-8"),
                        "description": "Сервер для проверки Stop",
                    }
                ),
            )
            sid1 = (
                await mgr1.create_session(
                    CreateSessionRequest(command_id="c-open-1", mode="add", admission_id=adm1.admission_id)
                )
            ).session_id
            await mgr1.wait_for_background_step(sid1)

            await drive_wait_step(
                mgr1,
                sid1,
                ScriptedInputStep(
                    command_id="c-stop-1",
                    input_kind="stop",
                    expected_wait_kind="question",
                    expected_target_role="inspector",
                ),
                journal=journal1,
            )
            client1.assert_complete()
            snap1 = await mgr1.get_snapshot(sid1)
            assert snap1.closed is not None and snap1.closed.reason == "stopped"
            assert inst1.total_install_starts == 0
            assert host1.write_operations == []
            assert repo1.list_servers_public() == []
        finally:
            engine1.dispose()

    # Cases 2, 3, 4: card decline (by code), remark «передумал» (curator deny), remark change tag (curator deny)
    card_abort_cases: list[tuple[str, str, str | None, str | None]] = [
        ("decline_by_code", "decline", None, None),
        (
            "remark_changed_mind",
            "remark",
            "Передумал, не добавляйте этот сервер.",
            "Добавление отменено по просьбе инженера.",
        ),
        (
            "remark_change_tag",
            "remark",
            "Уберите тег docker из карточки.",
            "В этой карточке можно поправить только название и общее описание. Изменить тег нельзя. Добавление отменено.",
        ),
    ]

    for idx, (case_id, input_kind, remark_text, deny_reason) in enumerate(card_abort_cases, start=2):
        ip = f"192.0.2.{80 + idx}"
        engine, repo, journal = _make_sqlite_env(tmp_path, f"row10_{case_id}.sqlite")
        async with AcceptanceLifecycleHost(allowed_user="deployer") as host:
            try:
                configure_inspection_host(
                    host,
                    allowed_profiles=("host", "docker"),
                    policies=A07_INSTALL_POLICIES,
                )
                inst = make_a07_system_installer({ip: host})
                steps = [
                    make_scripted_tool_reply(
                        "submit",
                        {
                            "full-desc": "Сервер с контейнерами Docker.",
                            "tags": ["host", "docker"],
                            "tags-full-desc": {
                                "host": "Ubuntu 22.04 LTS.",
                                "docker": "Docker Engine, контейнер api.",
                            },
                        },
                        call_id=f"r10-{case_id}-sub",
                    ),
                    make_scripted_tool_reply(
                        "confirmation",
                        {
                            "server-name": "Сервер API",
                            "short-desc": "Сервер с Docker контейнерами",
                            "tags-short-desc": {
                                "host": "Ubuntu 22.04",
                                "docker": "Контейнер api",
                            },
                        },
                        call_id=f"r10-{case_id}-card",
                    ),
                ]
                if deny_reason is not None:
                    steps.append(
                        make_scripted_tool_reply(
                            "deny",
                            {"reason": deny_reason},
                            call_id=f"r10-{case_id}-deny",
                        )
                    )

                client = make_a07_i06_client(steps, fixture_ref=f"row10-{case_id}")
                clock = step_utc_clock()
                def _make_abort_conn(_f: Any, c: Any, _host: AcceptanceLifecycleHost = host) -> Connection:
                    return Connection(
                        host="127.0.0.1",
                        user=c.user,
                        private_key=c.get_ssh_key(),
                        known_hosts=str(_host.known_hosts_path),
                        port=_host.port,
                    )

                deps = AddGraphDeps(
                    turn_runner=TurnRunner(client, get_real_qwen38_gate(), utc_now=clock),
                    server_repo=repo,
                    journal=journal,
                    installer=inst,
                    install_policies=A07_INSTALL_POLICIES,
                    connection_factory=_make_abort_conn,
                    ssh_retry_delay_s=0.01,
                    utc_now=clock,
                )
                mgr = SessionManager(
                    server_repo=repo,
                    journal=journal,
                    runner=LangGraphSessionRunner(add_graph=build_add_graph(deps)),
                    installer=inst,
                )
                adm = await mgr.register_admission(
                    operation_id=f"op-r10-{case_id}",
                    form=validate_server_form(
                        {
                            "conn-ip": ip,
                            "conn-user": "deployer",
                            "conn-ssh-key": host.user_key.export_private_key().decode("utf-8"),
                            "description": "Сервер API с Docker",
                        }
                    ),
                    applicable_profiles=("host", "docker"),
                )
                sid = (
                    await mgr.create_session(
                        CreateSessionRequest(
                            command_id=f"open-{case_id}",
                            mode="add",
                            admission_id=adm.admission_id,
                        )
                    )
                ).session_id
                await mgr.wait_for_background_step(sid)

                await drive_wait_step(
                    mgr,
                    sid,
                    ScriptedInputStep(
                        command_id=f"act-{case_id}",
                        input_kind="decline" if input_kind == "decline" else "remark",
                        expected_wait_kind="card",
                        expected_target_role="curator",
                        expected_revision=1,
                        text=remark_text,
                    ),
                    journal=journal,
                )
                client.assert_complete()

                snap = await mgr.get_snapshot(sid)
                assert snap.closed is not None and snap.closed.reason == "deny"
                assert inst.total_install_starts == 0
                assert host.write_operations == []
                assert repo.list_servers_public() == []
                if input_kind == "decline":
                    # Code closed directly — strictly 2 model turns (submit + confirmation), 0 curator deny call!
                    assert len(client.snapshots) == 2
                else:
                    assert len(client.snapshots) == 3
            finally:
                engine.dispose()


# ---------------------------------------------------------------------------
# Check Row 11: 3rd Card Stays Open -> Valid Remark -> Valid Confirmation -> last_card
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a07_row11_third_card_stays_open_then_valid_remark_gives_last_card_no_fourth_card(
    tmp_path: Path,
) -> None:
    """Row 11: 3rd card remains pending until input; valid remark -> valid confirmation -> last_card, 0 4th card, 0 install."""
    engine, repo, journal = _make_sqlite_env(tmp_path, "row11_last_card.sqlite")
    target_ip = "192.0.2.91"

    async with AcceptanceLifecycleHost(allowed_user="deployer") as host:
        try:
            configure_inspection_host(host, allowed_profiles=("host",), policies=A07_INSTALL_POLICIES)
            inst = make_a07_system_installer({target_ip: host})
            client = make_a07_i06_client(
                [
                    make_scripted_tool_reply(
                        "submit",
                        {
                            "full-desc": "Сервер обмена файлами.",
                            "tags": ["host"],
                            "tags-full-desc": {"host": "Ubuntu 22.04 LTS."},
                        },
                        call_id="r11-sub",
                    ),
                    make_scripted_tool_reply(
                        "confirmation",
                        {
                            "server-name": "Обмен 1",
                            "short-desc": "Сервер обмена файлами",
                            "tags-short-desc": {"host": "Ubuntu 22.04"},
                        },
                        call_id="r11-c1",
                    ),
                    make_scripted_tool_reply(
                        "confirmation",
                        {
                            "server-name": "Обмен 2",
                            "short-desc": "Сервер обмена файлами",
                            "tags-short-desc": {"host": "Ubuntu 22.04"},
                        },
                        call_id="r11-c2",
                    ),
                    make_scripted_tool_reply(
                        "confirmation",
                        {
                            "server-name": "Обмен 3",
                            "short-desc": "Сервер обмена бухгалтерии",
                            "tags-short-desc": {"host": "Ubuntu 22.04"},
                        },
                        call_id="r11-c3",
                    ),
                    # Valid confirmation after remark on 3rd card -> graph converts to last_card BEFORE 4th show!
                    make_scripted_tool_reply(
                        "confirmation",
                        {
                            "server-name": "Обмен финал",
                            "short-desc": "Сервер обмена бухгалтерии",
                            "tags-short-desc": {"host": "Ubuntu 22.04"},
                        },
                        call_id="r11-c4-last-card",
                    ),
                ],
                fixture_ref="row11-last-card",
            )
            clock = step_utc_clock()
            deps = AddGraphDeps(
                turn_runner=TurnRunner(client, get_real_qwen38_gate(), utc_now=clock),
                server_repo=repo,
                journal=journal,
                installer=inst,
                install_policies=A07_INSTALL_POLICIES,
                connection_factory=lambda _f, c: Connection(
                    host="127.0.0.1",
                    user=c.user,
                    private_key=c.get_ssh_key(),
                    known_hosts=str(host.known_hosts_path),
                    port=host.port,
                ),
                ssh_retry_delay_s=0.01,
                utc_now=clock,
            )
            mgr = SessionManager(
                server_repo=repo,
                journal=journal,
                runner=LangGraphSessionRunner(add_graph=build_add_graph(deps)),
                installer=inst,
            )
            adm = await mgr.register_admission(
                operation_id="op-r11",
                form=validate_server_form(
                    {
                        "conn-ip": target_ip,
                        "conn-user": "deployer",
                        "conn-ssh-key": host.user_key.export_private_key().decode("utf-8"),
                        "description": "Сервер обмена файлами",
                    }
                ),
            )
            sid = (
                await mgr.create_session(
                    CreateSessionRequest(command_id="r11-open", mode="add", admission_id=adm.admission_id)
                )
            ).session_id
            await mgr.wait_for_background_step(sid)

            # Remark on rev 1 -> rev 2
            await drive_wait_step(
                mgr,
                sid,
                ScriptedInputStep(
                    command_id="r11-rem1",
                    input_kind="remark",
                    expected_wait_kind="card",
                    expected_target_role="curator",
                    expected_revision=1,
                    text="Переименуйте в «Обмен 2».",
                ),
                journal=journal,
            )
            # Remark on rev 2 -> rev 3
            await drive_wait_step(
                mgr,
                sid,
                ScriptedInputStep(
                    command_id="r11-rem2",
                    input_kind="remark",
                    expected_wait_kind="card",
                    expected_target_role="curator",
                    expected_revision=2,
                    text="Переименуйте в «Обмен 3» и укажите бухгалтерию.",
                ),
                journal=journal,
            )

            # Leave 3rd card open — re-reading snapshot MUST preserve open card rev 3 wait!
            wp_open_1 = await extract_wait_point(mgr, sid, journal=journal)
            wp_open_2 = await extract_wait_point(mgr, sid, journal=journal)
            assert wp_open_1 == wp_open_2
            assert wp_open_1.wait_kind == "card"
            assert wp_open_1.revision == 3
            assert wp_open_1.can_stop is True
            assert wp_open_1.closed_reason is None
            assert inst.total_install_starts == 0

            # Now send valid remark on 3rd card -> curator valid confirmation -> last_card, NO 4th card!
            await drive_wait_step(
                mgr,
                sid,
                ScriptedInputStep(
                    command_id="r11-rem3",
                    input_kind="remark",
                    expected_wait_kind="card",
                    expected_target_role="curator",
                    expected_revision=3,
                    text="Переименуйте в «Обмен финал».",
                ),
                journal=journal,
            )
            client.assert_complete()

            snap_final = await mgr.get_snapshot(sid)
            assert snap_final.pending is None
            assert snap_final.closed is not None
            assert snap_final.closed.reason == "last_card"

            card_events = [
                ev.data for ev in snap_final.events if isinstance(ev.data, CardEventData)
            ]
            assert [c.revision for c in card_events] == [1, 2, 3]  # ZERO 4th card shown!

            system_msgs = [
                ev.data.text
                for ev in snap_final.events
                if isinstance(ev.data, MessageEventData) and ev.data.speaker == "system"
            ]
            assert LAST_CARD_USER_MESSAGE in system_msgs
            assert inst.total_install_starts == 0
            assert host.write_operations == []
            assert repo.list_servers_public() == []
        finally:
            engine.dispose()
