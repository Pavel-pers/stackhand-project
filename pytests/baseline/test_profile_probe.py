from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from stackhand.app.production import build_observation_profile
from stackhand.baseline.onboarding import (
    SelectedProfileUnavailable,
    _read_profile,
)


def _result(stdout: str, exit_status: int = 0) -> SimpleNamespace:
    return SimpleNamespace(stdout=stdout, stderr="", exit_status=exit_status)


def _session() -> SimpleNamespace:
    async def run_fixed(argv):
        if argv[0] == "/usr/bin/uname":
            return _result("Linux")
        if argv[0] == "/usr/bin/systemctl" and argv[1] == "show":
            return _result("not-found", 1)
        if argv[0] == "/usr/bin/systemctl" and argv[1] == "list-timers":
            return _result("")
        raise AssertionError(f"Unexpected host probe: {argv!r}")

    async def stat_path(path):
        return SimpleNamespace(exists=path.endswith("/system.journal"), kind=None)

    async def read_file(path, *, max_bytes):
        if path == "/etc/machine-id":
            return b"a" * 32
        if path.endswith("/system.journal"):
            return b"LPKSHHRH"
        if path.startswith("/proc/"):
            return b"Linux"
        raise AssertionError(f"Unexpected file probe: {path!r}")

    return SimpleNamespace(
        run_fixed=AsyncMock(side_effect=run_fixed),
        stat_path=AsyncMock(side_effect=stat_path),
        list_dir=AsyncMock(return_value=[]),
        read_file=AsyncMock(side_effect=read_file),
    )


@pytest.mark.asyncio
async def test_unselected_profiles_are_not_probed_and_raw_tags_are_preserved():
    session = _session()
    tags = ("host", "unsupported:db")

    profile = await _read_profile(session, (), tags)

    assert profile.tags == tags
    assert profile.gpu_status == build_observation_profile(tags, full_desc="Исходное описание").gpu_status
    session.list_dir.assert_awaited_once_with("/sys/block")
    assert not profile.docker_available
    assert profile.web_probe_targets == ()
    probed_paths = {call.args[0] for call in session.stat_path.await_args_list}
    assert "/var/run/docker.sock" not in probed_paths
    assert "/etc/nginx" not in probed_paths
    assert not any(call.args[0][1] == "show" for call in session.run_fixed.await_args_list)


@pytest.mark.asyncio
@pytest.mark.parametrize("selected", ["docker", "web/nginx"])
async def test_missing_selected_profile_is_reported_without_dropping_its_tag(selected):
    session = _session()

    with pytest.raises(SelectedProfileUnavailable) as error:
        await _read_profile(session, (), ("host", selected))

    assert error.value.profile == selected.split("/")[0]


@pytest.mark.asyncio
async def test_installed_nginx_does_not_satisfy_selected_apache_profile():
    session = _session()

    async def stat_path(path):
        return SimpleNamespace(exists=path == "/etc/nginx", kind="directory")

    session.stat_path.side_effect = stat_path

    with pytest.raises(SelectedProfileUnavailable) as error:
        await _read_profile(session, (), ("host", "web/apache"))

    assert error.value.profile == "web"
    assert "/etc/nginx" not in {call.args[0] for call in session.stat_path.await_args_list}
    assert all(call.args[0][-1] != "nginx.service" for call in session.run_fixed.await_args_list)
