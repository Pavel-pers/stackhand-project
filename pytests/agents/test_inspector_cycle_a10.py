"""Phase A-05 tests for Check Rows 3, 4, 5, 6, 7 (A10 Inspector cycle & real H-P2 `insp.*`).

Every test executes REAL `H-P2` `HandleExecutor` + `HostReader` against local AsyncSSH/SFTP
`FixtureHost`, REAL `I06` `ScriptedAttemptClient` + `TurnRunner`, and REAL `U-P1..U-P4`
`ServerRepository` + `JournalStore` + `LangGraphSessionRunner` + `SessionManager`.
"""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime
from pathlib import Path

from pydantic import SecretStr

from pytests.handles._ssh_fixture import FixtureHost
from stackhand.agents import (
    AddGraphDeps,
    AddLangGraphState,
    add_state_from_dict,
    build_add_graph,
    compile_add_graph,
    supported_manifest_tags,
)
from stackhand.app.graph_adapter import LangGraphSessionRunner
from stackhand.app.schemas import QuestionEventData
from stackhand.app.servers import TransportCredentials
from stackhand.app.sessions import SessionManager
from stackhand.inference import TurnRunner, make_scripted_tool_reply

from .helpers_a05 import (
    admit_and_start_add_session,
    configure_inspection_host,
    get_real_qwen38_gate,
    make_a05_client,
    make_add_connection_factory,
    make_add_host_context_factory,
    make_sqlite_env,
    send_add_reply,
    step_utc_clock,
)


async def test_row03_path_divergence_clarified_and_verified_via_real_insp_path_check(
    tmp_path: Path,
) -> None:
    """Row 3: `/backup` missing, cron uses `/mnt/nas/pg` -> question names both without handle names -> verified via real `insp.path_check` before `submit`."""
    engine, repo, journal = make_sqlite_env(tmp_path, "row03_path_div.sqlite")
    async with FixtureHost() as host:
        try:
            configure_inspection_host(
                host,
                cron_backup_line="0 2 * * * root /usr/bin/pg_dump -Fc appdb -f /mnt/nas/pg/appdb.dump",
                backup_files={"/mnt/nas/pg/appdb.dump": b"PGDMP-TEST-DATA"},
                allowed_profiles=("host",),
            )

            question_text = (
                "Вы указали `/backup`, но такого каталога на сервере нет. "
                "В задании резервного копирования указан `/mnt/nas/pg`. "
                "Это нужное хранилище копий или вы имели в виду другой путь?"
            )
            client = make_a05_client(
                [
                    # 1. Check declared `/backup` -> real SFTP confirms exists=False
                    make_scripted_tool_reply("insp.path_check", {"path": "/backup"}, call_id="c-p1"),
                    # 2. Check backup jobs -> real SFTP reads /etc/cron.d/nightly-backup -> finds /mnt/nas/pg
                    make_scripted_tool_reply("insp.backup_jobs", {}, call_id="c-bj"),
                    # 3. Ask engineer naming both paths without internal handle names
                    make_scripted_tool_reply("ask-user", {"question": question_text}, call_id="c-ask"),
                    # 4. After engineer replies -> verify new path via REAL insp.path_check BEFORE submit!
                    make_scripted_tool_reply(
                        "insp.path_check",
                        {"path": "/mnt/nas/pg"},
                        call_id="c-p2",
                    ),
                    # 5. Submit complete artifact reflecting observed path + engineer confirmation
                    make_scripted_tool_reply(
                        "submit",
                        {
                            "full-desc": (
                                "Linux-сервер резервного копирования. Каталог /backup отсутствует; "
                                "задание cron указывает /mnt/nas/pg (существует, подтверждено инженером)."
                            ),
                            "tags": ["host"],
                            "tags-full-desc": {
                                "host": "Ubuntu 22.04, задание cron пишет дампы в /mnt/nas/pg (проверено чтением)."
                            },
                        },
                        call_id="c-sub",
                    ),
                    # 6. Curator emits card 1
                    make_scripted_tool_reply(
                        "confirmation",
                        {
                            "server-name": "Сервер бэкапов",
                            "short-desc": "Linux-сервер с хранилищем копий в /mnt/nas/pg",
                            "tags-short-desc": {"host": "Ubuntu 22.04, бэкапы в /mnt/nas/pg."},
                        },
                        call_id="c-card",
                    ),
                ],
                fixture_ref="row03-path-div",
            )
            clock = step_utc_clock(datetime(2026, 12, 8, 8, 0, 0, tzinfo=UTC))
            turn_runner = TurnRunner(client, get_real_qwen38_gate(), utc_now=clock)
            deps = AddGraphDeps(
                turn_runner=turn_runner,
                connection_factory=make_add_connection_factory(host),
                host_runtime_context_factory=make_add_host_context_factory(),
                ssh_retry_delay_s=0.01,
                utc_now=clock,
            )
            runner = LangGraphSessionRunner(add_graph=build_add_graph(deps))
            mgr = SessionManager(server_repo=repo, journal=journal, runner=runner)

            sid, _ = await admit_and_start_add_session(
                mgr,
                host,
                conn_ip="192.0.2.51",
                description="Резервные копии лежат в /backup",
                operation_id="op-row03",
            )

            # Paused waiting for engineer reply; question names both paths without internal handle IDs.
            snap_q = await mgr.get_snapshot(sid)
            assert snap_q.pending is not None and snap_q.pending.kind == "question"
            q_events = [ev.data for ev in snap_q.events if isinstance(ev.data, QuestionEventData)]
            assert len(q_events) == 1
            shown_q = q_events[0].text
            assert "/backup" in shown_q and "/mnt/nas/pg" in shown_q
            assert re.search(r"\binsp\.[a-z_]+", shown_q) is None

            # Verify first insp.path_check actually returned exists=False from real FixtureHost SFTP!
            tool_fin_before = journal.list_events(
                scope_kind="session", scope_id=sid, kind="tool.finished"
            )
            p1_ev = next(e for e in tool_fin_before if e.call_id == "c-p1")
            assert p1_ev.payload["outcome"] == "ok"
            assert p1_ev.payload["result"]["data"][0]["exists"] is False
            assert p1_ev.is_fixture is False

            # Engineer confirms `/mnt/nas/pg` -> inspector MUST check `/mnt/nas/pg` via real insp.path_check BEFORE submit!
            await send_add_reply(mgr, sid, "Да, это наш NAS, используйте /mnt/nas/pg", cmd_id="cmd-r3")
            client.assert_complete()

            # Verify exact tool order in U02 journal: c-p1 -> c-bj -> c-ask -> c-p2 (exists=True!) -> c-sub -> c-card
            tool_fin_all = journal.list_events(
                scope_kind="session", scope_id=sid, kind="tool.finished"
            )
            call_order = [e.call_id for e in tool_fin_all]
            assert call_order.index("c-p2") < call_order.index("c-sub")
            p2_ev = next(e for e in tool_fin_all if e.call_id == "c-p2")
            assert p2_ev.payload["result"]["data"][0]["exists"] is True
            assert p2_ev.payload["result"]["data"][0]["kind"] == "directory"

            # Verify reply arrived in ONE ToolMessage (no duplicate HumanMessage) on inspector turn 4!
            turn4_msgs = client.snapshots[3].messages
            tool_msgs = [m for m in turn4_msgs if m.type == "tool"]
            assert any(
                m.name == "ask-user" and "Да, это наш NAS" in str(m.content)
                for m in tool_msgs
            )
            human_msgs = [m for m in turn4_msgs if m.type == "human"]
            assert len(human_msgs) == 1  # ONLY initial [Форма]+[Чек-лист], NO duplicate HumanMessage!

            # Zero host mutations (no logger installed) and zero servers committed yet.
            assert len(host.write_operations) == 0
            assert len(repo.list_servers_public()) == 0
        finally:
            await mgr.shutdown()
            engine.dispose()


async def test_row04_no_backup_claim_calls_insp_backup_jobs_without_asking_user(
    tmp_path: Path,
) -> None:
    """Row 4: Form/tags do not mention backups -> inspector calls real `insp.backup_jobs` and asks 0 backup questions."""
    engine, repo, journal = make_sqlite_env(tmp_path, "row04_no_backups.sqlite")
    async with FixtureHost() as host:
        try:
            configure_inspection_host(host, cron_backup_line=None, allowed_profiles=("host",))

            client = make_a05_client(
                [
                    make_scripted_tool_reply("insp.backup_jobs", {}, call_id="c-bj-4"),
                    make_scripted_tool_reply(
                        "submit",
                        {
                            "full-desc": "Обычный Linux-сервер приложения, задания бэкапа не обнаружены.",
                            "tags": ["host"],
                            "tags-full-desc": {
                                "host": "Ubuntu 22.04, 2 vCPU, заданий резервного копирования нет."
                            },
                        },
                        call_id="c-sub-4",
                    ),
                    make_scripted_tool_reply(
                        "confirmation",
                        {
                            "server-name": "Сервер приложения",
                            "short-desc": "Linux-сервер внутреннего приложения",
                            "tags-short-desc": {"host": "Ubuntu 22.04, 2 vCPU."},
                        },
                        call_id="c-card-4",
                    ),
                ],
                fixture_ref="row04-no-backup-q",
            )
            clock = step_utc_clock(datetime(2026, 12, 8, 8, 10, 0, tzinfo=UTC))
            turn_runner = TurnRunner(client, get_real_qwen38_gate(), utc_now=clock)
            deps = AddGraphDeps(
                turn_runner=turn_runner,
                connection_factory=make_add_connection_factory(host),
                host_runtime_context_factory=make_add_host_context_factory(),
                ssh_retry_delay_s=0.01,
                utc_now=clock,
            )
            runner = LangGraphSessionRunner(add_graph=build_add_graph(deps))
            mgr = SessionManager(server_repo=repo, journal=journal, runner=runner)

            sid, _ = await admit_and_start_add_session(
                mgr,
                host,
                conn_ip="192.0.2.52",
                description="Внутренний сервер отчётов отдела продаж",
                operation_id="op-row04",
            )
            client.assert_complete()

            snap = await mgr.get_snapshot(sid)
            # Zero question events were ever emitted!
            assert [ev for ev in snap.events if ev.data.kind == "question"] == []
            assert snap.pending is not None and snap.pending.kind == "card"

            # Verify real `insp.backup_jobs` ran and returned empty observation cleanly.
            tool_fin = journal.list_events(scope_kind="session", scope_id=sid, kind="tool.finished")
            bj_ev = next(e for e in tool_fin if e.payload["name"] == "insp.backup_jobs")
            assert bj_ev.payload["outcome"] == "ok"
            assert bj_ev.payload["result"]["data"] == []
        finally:
            await mgr.shutdown()
            engine.dispose()


async def test_row05_web_package_only_yields_host_only(tmp_path: Path) -> None:
    """Row 5a: Only installed nginx package (no active service/sites) -> artifact & card have only `['host']`."""
    engine, repo, journal = make_sqlite_env(tmp_path, "row05a_pkg_only.sqlite")
    async with FixtureHost() as host:
        try:
            # nginx package is installed, but service is inactive and no sites exist!
            configure_inspection_host(
                host,
                packages=(("nginx", "1.18.0"), ("openssh-server", "8.9p1")),
                services_lines=(
                    "ssh.service loaded active running OpenBSD Secure Shell server",
                    "nginx.service loaded inactive dead Nginx HTTP Server",
                ),
                nginx_active=False,
                nginx_dump=None,
                allowed_profiles=("host",),
            )

            client = make_a05_client(
                [
                    make_scripted_tool_reply("insp.os_packages", {}, call_id="c-pkg"),
                    make_scripted_tool_reply("insp.services_processes", {}, call_id="c-svc"),
                    make_scripted_tool_reply("insp.web_sites", {}, call_id="c-ws"),
                    make_scripted_tool_reply(
                        "submit",
                        {
                            "full-desc": (
                                "Linux-сервер. Установлен пакет nginx 1.18.0, но служба не активна "
                                "и настроенных сайтов не обнаружено — тег web не добавлен."
                            ),
                            "tags": ["host"],
                            "tags-full-desc": {
                                "host": "Ubuntu 22.04, 2 vCPU; пакет nginx установлен без активного сайта."
                            },
                        },
                        call_id="c-sub",
                    ),
                    make_scripted_tool_reply(
                        "confirmation",
                        {
                            "server-name": "Узел обработки",
                            "short-desc": "Linux-сервер без настроенного веб-сайта",
                            "tags-short-desc": {"host": "Ubuntu 22.04, пакет nginx неактивен."},
                        },
                        call_id="c-card",
                    ),
                ],
                fixture_ref="row05a-host-only",
            )
            clock = step_utc_clock(datetime(2026, 12, 8, 8, 20, 0, tzinfo=UTC))
            turn_runner = TurnRunner(client, get_real_qwen38_gate(), utc_now=clock)
            deps = AddGraphDeps(
                turn_runner=turn_runner,
                connection_factory=make_add_connection_factory(host),
                host_runtime_context_factory=make_add_host_context_factory(),
                ssh_retry_delay_s=0.01,
                utc_now=clock,
            )
            runner = LangGraphSessionRunner(add_graph=build_add_graph(deps))
            mgr = SessionManager(server_repo=repo, journal=journal, runner=runner)

            sid, _ = await admit_and_start_add_session(
                mgr,
                host,
                conn_ip="192.0.2.53",
                description="Linux-сервер для фоновой обработки",
                operation_id="op-row05a",
            )
            client.assert_complete()

            snap = await mgr.get_snapshot(sid)
            assert snap.pending is not None and snap.pending.kind == "card"
            card_ev = next(ev.data for ev in snap.events if ev.data.kind == "card")
            assert card_ev.tags == ["host"]
            assert list(card_ev.tags_short_desc.keys()) == ["host"]
            assert supported_manifest_tags(card_ev.tags) == ("host",)
            assert "web" not in card_ev.consent_text
        finally:
            await mgr.shutdown()
            engine.dispose()


async def test_row05_active_site_docker_1c_db_five_tags_and_three_supported_manifest_tags(
    tmp_path: Path,
) -> None:
    """Row 5b: Active site + Docker + 1C + PostgreSQL -> 5 tags with full & short descs, manifest ONLY `['host','web','docker']`."""
    engine, repo, journal = make_sqlite_env(tmp_path, "row05b_five_tags.sqlite")
    async with FixtureHost() as host:
        try:
            nginx_dump = (
                "# configuration file /etc/nginx/sites-enabled/portal.conf:\n"
                "server {\n"
                "    listen 443 ssl;\n"
                "    server_name portal.example.com;\n"
                "    root /var/www/portal;\n"
                "    ssl_certificate /etc/ssl/certs/portal.pem;\n"
                "    access_log /var/log/nginx/portal.access.log;\n"
                "    error_log /var/log/nginx/portal.error.log;\n"
                "}\n"
            )
            configure_inspection_host(
                host,
                packages=(
                    ("nginx", "1.18.0"),
                    ("docker-ce", "24.0.7"),
                    ("postgresql-15", "15.8"),
                    ("1c-enterprise-8.3-server", "8.3.24"),
                ),
                services_lines=(
                    "nginx.service loaded active running Nginx HTTP Server",
                    "docker.service loaded active running Docker Application Container Engine",
                    "postgresql.service loaded active running PostgreSQL RDBMS",
                    "srv1cv8-8.3.24.service loaded active running 1C:Enterprise Server",
                ),
                nginx_active=True,
                nginx_dump=nginx_dump,
                web_log_files={
                    "/var/log/nginx/portal.access.log": '10.0.0.1 - - [08/Dec/2026:07:45:00 +0000] "GET / HTTP/1.1" 200 100\n',
                    "/var/log/nginx/portal.error.log": "2026/12/08 07:45:00 [warn] ok\n",
                },
                docker_active=True,
                docker_containers=[
                    {"id": "aaaabbbbcccc1111", "name": "api-gw", "image": "corp/api-gw:1.2"}
                ],
                allowed_profiles=("host", "web", "docker"),
            )

            five_tags = ["host", "web", "docker", "unsupported:1c", "unsupported:db"]
            client = make_a05_client(
                [
                    make_scripted_tool_reply("insp.os_packages", {}, call_id="c5-pkg"),
                    make_scripted_tool_reply("insp.web_sites", {}, call_id="c5-ws"),
                    make_scripted_tool_reply("insp.web_logs", {}, call_id="c5-wl"),
                    make_scripted_tool_reply("insp.docker_containers", {}, call_id="c5-dk"),
                    make_scripted_tool_reply(
                        "submit",
                        {
                            "full-desc": (
                                "Многофункциональный сервер: nginx-сайт portal.example.com, "
                                "Docker-контейнер api-gw, 1С:Предприятие 8.3 и PostgreSQL 15."
                            ),
                            "tags": five_tags,
                            "tags-full-desc": {
                                "host": "Ubuntu 22.04, 2 vCPU, 8 ГБ RAM.",
                                "web": "nginx обслуживает portal.example.com (HTTPS, журналы /var/log/nginx/portal.*).",
                                "docker": "Контейнер api-gw (образ corp/api-gw:1.2, работает).",
                                "unsupported:1c": "Обнаружен сервер 1С:Предприятие 8.3 (диагностика вне минимума).",
                                "unsupported:db": "Обнаружена PostgreSQL 15 (внутренний мониторинг БД вне минимума).",
                            },
                        },
                        call_id="c5-sub",
                    ),
                    make_scripted_tool_reply(
                        "confirmation",
                        {
                            "server-name": "Корпоративный портал",
                            "short-desc": "Сервер портала, контейнеров api-gw, 1С и PostgreSQL",
                            "tags-short-desc": {
                                "host": "Ubuntu 22.04, 2 vCPU, 8 ГБ RAM.",
                                "web": "Сайт portal.example.com на nginx.",
                                "docker": "Контейнер api-gw (corp/api-gw:1.2).",
                                "unsupported:1c": "1С:Предприятие 8.3 (без логгеров 1С).",
                                "unsupported:db": "PostgreSQL 15 (без логгеров СУБД).",
                            },
                        },
                        call_id="c5-card",
                    ),
                ],
                fixture_ref="row05b-five-tags",
            )
            clock = step_utc_clock(datetime(2026, 12, 8, 8, 30, 0, tzinfo=UTC))
            turn_runner = TurnRunner(client, get_real_qwen38_gate(), utc_now=clock)
            deps = AddGraphDeps(
                turn_runner=turn_runner,
                connection_factory=make_add_connection_factory(host),
                host_runtime_context_factory=make_add_host_context_factory(),
                ssh_retry_delay_s=0.01,
                utc_now=clock,
            )
            runner = LangGraphSessionRunner(add_graph=build_add_graph(deps))
            mgr = SessionManager(server_repo=repo, journal=journal, runner=runner)

            sid, _ = await admit_and_start_add_session(
                mgr,
                host,
                conn_ip="192.0.2.54",
                description="Сервер портала с Docker, 1С и PostgreSQL",
                operation_id="op-row05b",
                applicable_profiles=("host", "web", "docker"),
            )
            client.assert_complete()

            snap = await mgr.get_snapshot(sid)
            assert snap.pending is not None and snap.pending.kind == "card"
            card_ev = next(ev.data for ev in snap.events if ev.data.kind == "card")
            assert card_ev.tags == five_tags
            assert set(card_ev.tags_short_desc.keys()) == set(five_tags)

            # Verify supported manifest tags strictly equal ["host", "web", "docker"]!
            assert supported_manifest_tags(card_ev.tags) == ("host", "web", "docker")
            assert "host, web, docker" in card_ev.consent_text
            assert "без установки дополнительных сборщиков" in card_ev.consent_text

            # Verify add.step logged exact supported_manifest_tags without unsupported:*!
            add_steps = journal.list_events(scope_kind="session", scope_id=sid, kind="add.step")
            recheck_ev = next(e for e in add_steps if e.payload["step"] == "recheck_install_rights")
            assert recheck_ev.payload["outcome"] == "ok"
            assert recheck_ev.payload["supported_manifest_tags"] == ["host", "web", "docker"]
        finally:
            await mgr.shutdown()
            engine.dispose()


async def test_row06_single_file_permission_denied_recorded_in_artifact(tmp_path: Path) -> None:
    """Row 6a: `infra/permission-denied` on one path via real `H-P2` `HandleExecutor` is returned to inspector and recorded in artifact."""
    engine, repo, journal = make_sqlite_env(tmp_path, "row06a_perm_denied.sqlite")
    async with FixtureHost() as host:
        try:
            configure_inspection_host(host, allowed_profiles=("host",))
            host.write_fixture_file("/var/backups/secret/dump.sql", "data")
            host.denied_stat_paths.add("/var/backups/secret")

            client = make_a05_client(
                [
                    # 1. Real insp.path_check hits SFTPPermissionDenied -> HandleError(infra, permission-denied)
                    make_scripted_tool_reply(
                        "insp.path_check",
                        {"path": "/var/backups/secret"},
                        call_id="c6a-perm",
                    ),
                    # 2. Inspector receives ToolMessage with infra/permission-denied, stays alive, records limitation in submit!
                    make_scripted_tool_reply(
                        "submit",
                        {
                            "full-desc": (
                                "Linux-сервер. Ограничение осмотра: нет прав на чтение /var/backups/secret "
                                "(permission-denied)."
                            ),
                            "tags": ["host"],
                            "tags-full-desc": {
                                "host": "Ubuntu 22.04; доступ к /var/backups/secret ограничен правами учётки."
                            },
                        },
                        call_id="c6a-sub",
                    ),
                    # 3. Curator publishes card normally
                    make_scripted_tool_reply(
                        "confirmation",
                        {
                            "server-name": "Сервер архива",
                            "short-desc": "Linux-сервер с ограниченным каталогом архива",
                            "tags-short-desc": {"host": "Ubuntu 22.04, /var/backups/secret недоступен."},
                        },
                        call_id="c6a-card",
                    ),
                ],
                fixture_ref="row06a-perm-denied",
            )
            clock = step_utc_clock(datetime(2026, 12, 8, 8, 40, 0, tzinfo=UTC))
            turn_runner = TurnRunner(client, get_real_qwen38_gate(), utc_now=clock)
            deps = AddGraphDeps(
                turn_runner=turn_runner,
                connection_factory=make_add_connection_factory(host),
                host_runtime_context_factory=make_add_host_context_factory(),
                ssh_retry_delay_s=0.01,
                utc_now=clock,
            )
            runner = LangGraphSessionRunner(add_graph=build_add_graph(deps))
            mgr = SessionManager(server_repo=repo, journal=journal, runner=runner)

            sid, _ = await admit_and_start_add_session(
                mgr,
                host,
                conn_ip="192.0.2.55",
                description="Архив в /var/backups/secret",
                operation_id="op-row06a",
            )
            client.assert_complete()

            # Verify ToolMessage on turn 2 carried exact infra/permission-denied HandleError!
            turn2_tools = [m for m in client.snapshots[1].messages if m.type == "tool"]
            assert len(turn2_tools) == 1
            err_body = json.loads(str(turn2_tools[0].content))
            assert err_body["code"] == "infra"
            assert err_body["subcode"] == "permission-denied"

            # Verify session did NOT close with inspection_access_lost; curator received limitation & showed card!
            snap = await mgr.get_snapshot(sid)
            assert snap.closed is None
            assert snap.pending is not None and snap.pending.kind == "card"
            cur_task = str(client.snapshots[2].messages[1].content)
            assert "permission-denied" in cur_task or "нет прав" in cur_task
        finally:
            await mgr.shutdown()
            engine.dispose()


async def test_row06_ssh_drop_mid_inspection_closes_with_inspection_access_lost(
    tmp_path: Path,
) -> None:
    """Row 6b: Mid-inspection SSH connection drop immediately closes with `inspection_access_lost` (no curator/card/install)."""
    engine, repo, journal = make_sqlite_env(tmp_path, "row06b_ssh_drop.sqlite")
    async with FixtureHost() as host:
        try:
            configure_inspection_host(host, allowed_profiles=("host",))
            # Force real SSH connection abort when insp.path_check stats `/mnt/drop`!
            host.drop_on_stat_paths.add("/mnt/drop")

            client = make_a05_client(
                [
                    # Only 1 turn: insp.path_check triggers real SSH disconnect -> immediate inspection_access_lost!
                    make_scripted_tool_reply("insp.path_check", {"path": "/mnt/drop"}, call_id="c6b-drop"),
                ],
                fixture_ref="row06b-ssh-drop",
            )
            clock = step_utc_clock(datetime(2026, 12, 8, 8, 50, 0, tzinfo=UTC))
            turn_runner = TurnRunner(client, get_real_qwen38_gate(), utc_now=clock)
            deps = AddGraphDeps(
                turn_runner=turn_runner,
                connection_factory=make_add_connection_factory(host),
                host_runtime_context_factory=make_add_host_context_factory(),
                ssh_retry_delay_s=0.01,
                utc_now=clock,
            )
            runner = LangGraphSessionRunner(add_graph=build_add_graph(deps))
            mgr = SessionManager(server_repo=repo, journal=journal, runner=runner)

            sid, _ = await admit_and_start_add_session(
                mgr,
                host,
                conn_ip="192.0.2.56",
                description="Проверка /mnt/drop",
                operation_id="op-row06b",
            )
            client.assert_complete()

            snap = await mgr.get_snapshot(sid)
            assert snap.closed is not None
            assert snap.closed.reason == "inspection_access_lost"
            assert snap.pending is None
            assert [ev for ev in snap.events if ev.data.kind == "card"] == []
            assert len(client.snapshots) == 1  # Curator NEVER called!
            assert len(repo.list_servers_public()) == 0
            assert len(host.write_operations) == 0

            # Verify add.step logged access_lost
            steps = journal.list_events(scope_kind="session", scope_id=sid, kind="add.step")
            assert any(
                e.payload["step"] == "inspection" and e.payload["outcome"] == "access_lost"
                for e in steps
            )
        finally:
            await mgr.shutdown()
            engine.dispose()


async def test_row07_inspector_41st_read_and_11th_question_quota_refusal_submit_still_available(
    tmp_path: Path,
) -> None:
    """Row 7: 41st `insp.*` read and 11th `ask-user` yield normal quota refusal while `submit` remains available."""
    engine, _repo, journal = make_sqlite_env(tmp_path, "row07_quotas.sqlite")
    async with FixtureHost() as host:
        try:
            configure_inspection_host(host, allowed_profiles=("host",))

            # Pre-seed inspector state at 0 reads remaining and 0 questions remaining (after 40 reads & 10 questions)
            # AND verify independent exhaustion (41st read when questions still > 0, then 11th question, then submit!).
            from stackhand.agents import AddGraphState, InspectorQuotas, add_state_to_dict

            seeded = AddGraphState.from_admitted_form(
                thread_id="sess-row07",
                form={
                    "conn-ip": "192.0.2.57",
                    "conn-user": host.allowed_user,
                    "description": "Проверка квот инспектора",
                },
                checklist="1. host",
            )
            seeded.inspector_quotas = InspectorQuotas(read_remaining=1, ask_user_remaining=1)

            client = make_a05_client(
                [
                    # 1. 40th read succeeds (read_remaining: 1 -> 0; ask_user_remaining stays 1!)
                    make_scripted_tool_reply("insp.hardware", {}, call_id="c7-r40"),
                    # 2. 41st read rejected by normal quota refusal (ask-user & submit stay available!)
                    make_scripted_tool_reply("insp.ports", {}, call_id="c7-r41"),
                    # 3. 10th ask-user succeeds (independent quota! ask_user_remaining: 1 -> 0)
                    make_scripted_tool_reply(
                        "ask-user",
                        {"question": "Уточните назначение сервера (10-й вопрос)?"},
                        call_id="c7-q10",
                    ),
                    # 4. 11th ask-user rejected by normal quota refusal (only submit remains available!)
                    make_scripted_tool_reply(
                        "ask-user",
                        {"question": "Лишний 11-й вопрос?"},
                        call_id="c7-q11",
                    ),
                    # 5. submit succeeds with explicit gaps!
                    make_scripted_tool_reply(
                        "submit",
                        {
                            "full-desc": "Осмотр завершён с пробелами после исчерпания квот чтений и вопросов.",
                            "tags": ["host"],
                            "tags-full-desc": {
                                "host": "Ubuntu 22.04, порты не проверены из-за лимита чтений."
                            },
                        },
                        call_id="c7-sub",
                    ),
                    # 6. Curator emits card
                    make_scripted_tool_reply(
                        "confirmation",
                        {
                            "server-name": "Сервер квот",
                            "short-desc": "Сервер после осмотра с пробелами по лимиту",
                            "tags-short-desc": {"host": "Ubuntu 22.04, базовый осмотр."},
                        },
                        call_id="c7-card",
                    ),
                ],
                fixture_ref="row07-quotas",
            )
            clock = step_utc_clock(datetime(2026, 12, 8, 9, 0, 0, tzinfo=UTC))
            turn_runner = TurnRunner(client, get_real_qwen38_gate(), utc_now=clock)
            creds = TransportCredentials(
                ip="192.0.2.57",
                user=host.allowed_user,
                _ssh_key=SecretStr(host.user_key.export_private_key().decode("utf-8")),
                operation_id="op-row07",
            )
            deps = AddGraphDeps(
                turn_runner=turn_runner,
                journal=journal,
                transport_credentials=creds,
                connection_factory=make_add_connection_factory(host),
                host_runtime_context_factory=make_add_host_context_factory(),
                ssh_retry_delay_s=0.01,
                utc_now=clock,
            )
            journal.open_session("sess-row07", mode="add", operation_id="op-row07")
            app = compile_add_graph(deps)
            cfg = {"configurable": {"thread_id": "sess-row07"}}

            # Start -> runs 40th read, 41st read refused, 10th ask-user interrupts!
            out_q = await app.ainvoke(
                {
                    "session_id": "sess-row07",
                    "operation_id": "op-row07",
                    "add_state": add_state_to_dict(seeded),
                },
                config=cfg,
            )
            assert "__interrupt__" in out_q
            q_intr = out_q["__interrupt__"][0].value
            assert q_intr["kind"] == "question"

            # Verify diagnostic after 41st read listed ask-user and submit!
            sys_after_41 = str(client.snapshots[2].messages[0].content)
            assert "Действие insp.ports отклонено. Лимит исчерпан." in sys_after_41
            assert 'Доступные действия — ["ask-user","submit"]' in sys_after_41

            # Resume 10th question -> 11th ask-user refused -> submit -> curator card!
            from langgraph.types import Command

            out_card = await app.ainvoke(
                Command(resume={"type": "reply", "wait_id": q_intr["wait_id"], "text": "Сервер очереди"}),
                config=cfg,
            )
            client.assert_complete()
            assert "__interrupt__" in out_card
            card_intr = out_card["__interrupt__"][0].value
            assert card_intr["kind"] == "card"

            # Verify diagnostic after 11th question listed ONLY ["submit"]!
            sys_after_q11 = str(client.snapshots[4].messages[0].content)
            assert "Действие ask-user отклонено. Лимит исчерпан." in sys_after_q11
            assert 'Доступные действия — ["submit"]' in sys_after_q11

            # Verify final add_state quotas are exact (0 reads, 0 ask-user) and curator got gaps!
            st: AddLangGraphState = out_card
            final_add = add_state_from_dict(st["add_state"])
            assert final_add.inspector_quotas.read_remaining == 0
            assert final_add.inspector_quotas.ask_user_remaining == 0
            assert final_add.artifact is not None
            assert "пробелами" in final_add.artifact.full_desc
        finally:
            engine.dispose()
