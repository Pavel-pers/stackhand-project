"""Baseline preflight admission and exact shared coordinator inputs."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from stackhand.app.graph_adapter import BaselineAdmission, PreflightCheckResult
from stackhand.app.install import InstallManifestSpec
from stackhand.baseline.onboarding import (
    BaselineOnboarding,
    BaselinePreflightChecker,
    UnverifiedObservationProfile,
)
from stackhand.handles.profiles import HostObservationProfile, build_toolkit_manifest


@pytest.mark.asyncio
async def test_unverified_profile_never_grants_admission():
    probe = AsyncMock(side_effect=UnverifiedObservationProfile)
    rights = Mock()
    manifest = Mock()
    result = await BaselinePreflightChecker(probe, rights, manifest).check(
        Mock(), description="original",
    )
    assert not result.ok
    assert result.baseline_manifest is None
    rights.assert_not_called()
    manifest.assert_not_called()


@pytest.mark.asyncio
async def test_confirm_reuses_verified_manifest_and_raw_description():
    profile = HostObservationProfile(tags=("host", "docker"), docker_available=True)
    rights = Mock(check=AsyncMock(return_value=PreflightCheckResult(
        ok=True, applicable_profiles=("host", "docker"),
    )))
    rights_factory = Mock(return_value=rights)
    credentials = Mock()
    description = "  " + "данные " * 55 + "\n"
    result = await BaselinePreflightChecker(
        AsyncMock(return_value=profile), rights_factory, build_toolkit_manifest,
    ).check(credentials, description=description)
    assert result.ok
    assert result.baseline_manifest is not None
    spec = result.baseline_manifest
    assert InstallManifestSpec.from_install_spec_dict(spec.to_install_spec_dict()) == spec
    rights_factory.assert_called_once_with(("host", "docker"))

    coordinator = Mock(execute_confirmed_install=AsyncMock(return_value=SimpleNamespace(
        close_reason="added", user_message="Готово", failure_step=None, needs_reconciliation=False,
    )))
    runner = BaselineOnboarding(coordinator)
    runtime = SimpleNamespace(
        baseline_admission=BaselineAdmission("Имя сервера", description, spec),
        transport_credentials=credentials, operation_id="op-install-123", session_id="sess-123",
    )
    card = await runner.start(runtime)
    assert card.wait_kind == "card"
    assert description in card.payload["consent_text"]
    coordinator.execute_confirmed_install.assert_not_awaited()

    await runner.resume({"type": "remark"}, runtime)
    coordinator.execute_confirmed_install.assert_not_awaited()
    completed = await runner.resume({"type": "confirm", "wait_id": card.wait_id}, runtime)
    assert completed.close_reason == "added"
    kwargs = coordinator.execute_confirmed_install.await_args.kwargs
    assert kwargs["full_desc"] == description
    assert kwargs["server_name"] == "Имя сервера"
    assert kwargs["manifest_spec"] is spec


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
