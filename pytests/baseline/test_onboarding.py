"""Baseline onboarding shares the confirmed, tag-selected installation lifecycle."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from langchain_core.messages import AIMessage

from stackhand.app.graph_adapter import BaselineAdmission, PreflightCheckResult
from stackhand.app.install import InstallManifestSpec
from stackhand.baseline.onboarding import (
    BaselineOnboarding,
    BaselineToolkitPreparation,
    SelectedProfileUnavailable,
    ToolkitPreparationError,
    UnverifiedObservationProfile,
)
from stackhand.handles.lifecycle import manifest_to_install_spec
from stackhand.handles.profiles import HostObservationProfile, build_toolkit_manifest
from stackhand.inference.types import Reply


def tag_reply(tags):
    return Reply(AIMessage(content="", tool_calls=[{
        "name": "select-tags", "args": {"tags": tags}, "id": "selection",
    }]), elapsed_ns=1)


def runtime_for(description):
    credentials = Mock()
    credentials.get_ssh_key.return_value = "private-key-fixture"
    return SimpleNamespace(
        baseline_admission=BaselineAdmission("Имя сервера", description),
        transport_credentials=credentials, operation_id="op-install-123", session_id="sess-123",
        journal=Mock(env="client"),
    )


async def test_rights_failure_short_circuits_selected_profile_preparation():
    rights = Mock(check=AsyncMock(return_value=PreflightCheckResult(ok=False, code="denied")))
    probe = AsyncMock()
    manifest = Mock()
    preparation = BaselineToolkitPreparation(probe, Mock(return_value=rights), manifest)
    with pytest.raises(ToolkitPreparationError, match="подтвердить права") as error:
        await preparation(Mock(), "original", ("host", "docker"))
    assert error.value.code == "denied"
    probe.assert_not_awaited()
    manifest.assert_not_called()


async def test_confirm_uses_exact_tags_manifest_and_raw_description():
    tags = ("host", "docker", "unsupported:db")
    profile = HostObservationProfile(tags=tags, docker_available=True)
    rights = Mock(check=AsyncMock(return_value=PreflightCheckResult(
        ok=True, applicable_profiles=("host", "docker"),
    )))
    rights_factory = Mock(return_value=rights)
    probe = AsyncMock(return_value=profile)
    prepare = BaselineToolkitPreparation(probe, rights_factory, build_toolkit_manifest)
    description = "  " + "данные " * 55 + chr(10)
    runtime = runtime_for(description)
    model = Mock(run_turn=AsyncMock(return_value=tag_reply(list(tags))))
    coordinator = Mock(execute_confirmed_install=AsyncMock(return_value=SimpleNamespace(
        close_reason="added", user_message="Готово", failure_step=None, needs_reconciliation=False,
    )))
    runner = BaselineOnboarding(coordinator, model, prepare)
    card = await runner.start(runtime)
    assert card.wait_kind == "card"
    assert description in card.payload["consent_text"]
    assert card.payload["card"]["tags"] == list(tags)
    request = model.run_turn.await_args.args[0]
    assert [message.type for message in request.messages] == ["system", "human"]
    assert request.messages[1].content == description
    assert "Имя сервера" not in request.messages[0].content
    assert "private-key-fixture" not in str(request)
    rights_factory.assert_called_once_with(tags)
    probe.assert_awaited_once_with(runtime.transport_credentials, description, tags)
    coordinator.execute_confirmed_install.assert_not_awaited()

    completed = await runner.resume({"type": "confirm", "wait_id": card.wait_id}, runtime)
    assert completed.close_reason == "added"
    kwargs = coordinator.execute_confirmed_install.await_args.kwargs
    assert kwargs["full_desc"] == description
    assert kwargs["server_name"] == "Имя сервера"
    assert kwargs["tags"] == list(tags)
    spec = kwargs["manifest_spec"]
    assert spec.supported_tags == ("host", "docker")
    assert spec.baseline_toolkit_manifest.ignored_unsupported_tags == ("unsupported:db",)
    assert InstallManifestSpec.from_install_spec_dict(spec.to_install_spec_dict()) == spec
    model.run_turn.assert_awaited_once()


@pytest.mark.parametrize("tags", [["docker"], ["host", "host"], ["host", "unlisted"], ["host", 123]])
async def test_invalid_tags_stop_before_toolkit_preparation(tags):
    runtime = runtime_for("Исходный текст")
    model = Mock(run_turn=AsyncMock(return_value=tag_reply(tags)))
    prepare = AsyncMock()
    coordinator = Mock(execute_confirmed_install=AsyncMock())
    result = await BaselineOnboarding(coordinator, model, prepare).start(runtime)
    assert result.close_reason == "internal_error"
    model.run_turn.assert_awaited_once()
    prepare.assert_not_awaited()
    coordinator.execute_confirmed_install.assert_not_awaited()


async def test_unavailable_selected_docker_fails_only_on_confirm_without_fallback():
    runtime = runtime_for("Docker на этом сервере")
    model = Mock(run_turn=AsyncMock(return_value=tag_reply(["host", "docker"])))
    rights = Mock(check=AsyncMock(return_value=PreflightCheckResult(
        ok=True, applicable_profiles=("host", "docker"),
    )))
    probe = AsyncMock(side_effect=SelectedProfileUnavailable("docker"))
    prepare = BaselineToolkitPreparation(probe, Mock(return_value=rights), build_toolkit_manifest)
    coordinator = Mock(execute_confirmed_install=AsyncMock())
    runner = BaselineOnboarding(coordinator, model, prepare)
    card = await runner.start(runtime)
    assert card.payload["card"]["tags"] == ["host", "docker"]
    coordinator.execute_confirmed_install.assert_not_awaited()
    result = await runner.resume({"type": "confirm"}, runtime)
    assert result.close_reason == "install_failed"
    assert result.step == "selected_profile_unavailable"
    coordinator.execute_confirmed_install.assert_not_awaited()
    model.run_turn.assert_awaited_once()


@pytest.mark.asyncio
async def test_web_profile_reuses_read_only_configuration_and_rejects_shared_listener():
    from stackhand.baseline.onboarding import _web_sources

    nginx_config = """
http {
    server {
        listen 80;
        server_name example.test;
        access_log /var/log/nginx/example.log;
    }
}
"""
    session = Mock()

    async def run_fixed(argv):
        if argv[0] == "/usr/bin/systemctl":
            status = "loaded" if argv[-1] == "nginx.service" else "not-found"
            return SimpleNamespace(stdout=status, exit_status=0)
        assert argv == ("/usr/sbin/nginx", "-T")
        return SimpleNamespace(stdout=nginx_config, exit_status=0)

    async def stat(path):
        if path == "/etc/nginx":
            return SimpleNamespace(exists=True, kind="directory")
        if path == "/var/log/nginx/example.log":
            return SimpleNamespace(exists=True, kind="file")
        return SimpleNamespace(exists=False, kind=None)

    session.run_fixed = AsyncMock(side_effect=run_fixed)
    session.stat_path = AsyncMock(side_effect=stat)
    session.read_file = AsyncMock(return_value=(
        b'127.0.0.1 - - [19/Dec/2026:12:00:00 +0000] "GET / HTTP/1.1" 200 123\n'
    ))
    logs, targets = await _web_sources(session)
    assert [(row.site, row.path) for row in logs] == [("example.test", "/var/log/nginx/example.log")]
    assert [(row.site, row.url) for row in targets] == [("example.test", "http://127.0.0.1:80/")]

    nginx_config += """
server {
    listen 80;
    server_name second.test;
    access_log /var/log/nginx/second.log;
}
"""
    with pytest.raises(UnverifiedObservationProfile):
        await _web_sources(session)


async def test_api_runs_tagging_after_admission_and_only_once_for_duplicate_open(tmp_path):
    import httpx

    from stackhand.app.api import create_app
    from stackhand.app.config import AppRuntimeConfig
    from stackhand.app.db import create_schema, create_sqlite_engine
    from stackhand.baseline.session_adapter import BaselineSessionRunner

    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 'onboarding.sqlite'}")
    create_schema(engine)
    basic_check = Mock(check=AsyncMock(side_effect=[
        PreflightCheckResult(ok=False, code="preflight_failed"),
        PreflightCheckResult(ok=True, applicable_profiles=("host",)),
    ]))
    model = Mock(run_turn=AsyncMock(return_value=tag_reply(["host"])))
    prepare = AsyncMock(return_value=manifest_to_install_spec(build_toolkit_manifest(HostObservationProfile())))
    coordinator = Mock(execute_confirmed_install=AsyncMock())
    runner = BaselineSessionRunner(Mock(), BaselineOnboarding(coordinator, model, prepare))
    app = create_app(
        engine=engine, runner=runner, preflight_checker=basic_check,
        config=AppRuntimeConfig(env="client", architecture="baseline"),
    )
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        form = {
            "conn-ip": "192.0.2.12",
            "conn-user": "ops",
            "conn-ssh-key": "private-test-key",
            "server_name": "Сервер",
            "description": "  Точное исходное описание  ",
        }
        assert (await client.post("/servers/preflight", json=form)).status_code == 422
        model.run_turn.assert_not_awaited()
        admitted = await client.post("/servers/preflight", json=form)
        assert admitted.status_code == 200
        model.run_turn.assert_not_awaited()
        command = {"mode": "add", "command_id": "add-1", "admission_id": admitted.json()["admission_id"]}
        opened = await client.post("/sessions", json=command)
        assert opened.status_code == 200
        sid = opened.json()["session_id"]
        await app.state.services.session_manager.wait_for_background_step(sid)
        duplicate = await client.post("/sessions", json=command)
        assert duplicate.json() == opened.json()
        assert (await client.get(f"/sessions/{sid}")).json()["pending"]["kind"] == "card"

    model.run_turn.assert_awaited_once()
    assert model.run_turn.await_args.args[0].messages[1].content == form["description"]
    prepare.assert_awaited_once()
    coordinator.execute_confirmed_install.assert_not_awaited()
