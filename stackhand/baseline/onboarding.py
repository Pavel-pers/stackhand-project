"""Deterministic Baseline onboarding through the shared session and installation services."""

import re
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from stackhand.app.graph_adapter import (
    BaselineAdmission,
    GraphCompletedResult,
    GraphInterruptResult,
    GraphStepResult,
    PreflightChecker,
    PreflightCheckResult,
    SessionRuntimeContext,
    make_wait_id,
)
from stackhand.app.install import InstallCommitCoordinator
from stackhand.app.preflight import ReaderFactory, materialize_known_hosts
from stackhand.app.servers import TransportCredentials
from stackhand.handles.inspection import collect_web_configs
from stackhand.handles.lifecycle import manifest_to_install_spec
from stackhand.handles.oneshot import _parse_listen_ports
from stackhand.handles.profiles import (
    DEFAULT_WATCHED_DIRS,
    GpuProbeStatus,
    HostObservationProfile,
    ToolkitManifest,
    WebProbeTargetSpec,
    WebSiteLogSpec,
)
from stackhand.handles.ssh import Connection, HostReader, HostSession, TransportFailure


class UnverifiedObservationProfile(Exception):
    """The read-only checks could not determine a complete and installable profile."""


class BaselinePreflightChecker:
    def __init__(
        self,
        probe: Callable[[TransportCredentials, str], Awaitable[HostObservationProfile]],
        rights_checker_factory: Callable[[tuple[str, ...]], PreflightChecker],
        manifest_factory: Callable[[HostObservationProfile], ToolkitManifest],
    ) -> None:
        self._probe = probe
        self._rights_checker_factory = rights_checker_factory
        self._manifest_factory = manifest_factory

    async def check(
        self,
        credentials: TransportCredentials,
        *,
        description: str,
    ) -> PreflightCheckResult:
        try:
            profile = await self._probe(credentials, description)
        except UnverifiedObservationProfile:
            return PreflightCheckResult(
                ok=False,
                code="unverified_observation_profile",
                message="Не удалось подтвердить применимость обязательных источников наблюдений.",
            )

        manifest = self._manifest_factory(profile)
        if manifest.has_readiness_blockers:
            return PreflightCheckResult(
                ok=False,
                code="blocked_observation_source",
                message="Один из обязательных источников наблюдений недоступен.",
            )

        rights = await self._rights_checker_factory(manifest.tags).check(
            credentials, description=description,
        )
        if not rights.ok:
            return rights
        if set(rights.applicable_profiles) != set(manifest.tags):
            return PreflightCheckResult(
                ok=False,
                code="unverified_install_rights",
                message="Не удалось подтвердить права установки для всех применимых профилей.",
            )
        return replace(
            rights,
            baseline_manifest=replace(manifest_to_install_spec(manifest), baseline_toolkit_manifest=manifest),
        )


def _card(admission: BaselineAdmission) -> dict[str, Any]:
    tags = admission.manifest.supported_tags
    return {
        "server_name": admission.server_name,
        "short_desc": (
            admission.description if len(admission.description.split()) <= 49
            else "Исходное описание приведено в тексте подтверждения."
        ),
        "tags": list(tags),
        "tags_short_desc": {tag: f"Наблюдения профиля {tag}." for tag in tags},
    }


class BaselineOnboarding:
    def __init__(
        self,
        coordinator: InstallCommitCoordinator,
        *,
        utc_now: Callable[[], datetime] | None = None,
    ) -> None:
        self._coordinator = coordinator
        self._utc_now = utc_now or (lambda: datetime.now(UTC))

    async def start(self, runtime: SessionRuntimeContext) -> GraphStepResult:
        admission = runtime.baseline_admission
        if admission is None:
            return GraphCompletedResult(
                close_reason="deny",
                final_message="Для добавления сервера требуется предварительная проверка Baseline.",
                step="baseline_preflight",
            )
        sources = "\n".join(f"• {source.describe()}" for source in admission.manifest.required_sources)
        consent = f"Исходное описание:\n{admission.description}\n\nОбязательные источники:\n{sources}"
        toolkit_manifest = admission.manifest.baseline_toolkit_manifest
        if toolkit_manifest is not None and toolkit_manifest.excluded:
            exclusions = "\n".join(f"• {item.src}: {item.reason}" for item in toolkit_manifest.excluded)
            consent += f"\n\nИсключённые источники:\n{exclusions}"
        consent += "\n\nПодтвердите установку компонентов мониторинга для этой конфигурации."
        return GraphInterruptResult(
            wait_kind="card",
            wait_id=make_wait_id("wait-card"),
            payload={"card": _card(admission), "revision": 1, "consent_text": consent, "role": "baseline"},
        )

    async def resume(
        self, graph_input: Mapping[str, Any], runtime: SessionRuntimeContext,
    ) -> GraphStepResult:
        admission = runtime.baseline_admission
        credentials = runtime.transport_credentials
        if graph_input.get("type") != "confirm" or admission is None:
            return GraphCompletedResult(
                close_reason="deny",
                final_message="Для изменения конфигурации заполните форму и повторите предварительную проверку.",
                step="baseline_consent",
            )
        if credentials is None or runtime.operation_id is None:
            return GraphCompletedResult(close_reason="internal_error", step="baseline_install")
        card = _card(admission)
        result = await self._coordinator.execute_confirmed_install(
            session_id=runtime.session_id,
            operation_id=runtime.operation_id,
            card_revision=1,
            manifest_spec=admission.manifest,
            credentials=credentials,
            server_name=admission.server_name,
            short_desc=card["short_desc"],
            full_desc=admission.description,
            tags=card["tags"],
            tags_short_desc=card["tags_short_desc"],
            tags_full_desc=card["tags_short_desc"],
            inspected_on=self._utc_now().date(),
        )
        return GraphCompletedResult(
            close_reason=result.close_reason,
            final_message=result.user_message,
            step=result.failure_step or "baseline_install",
            needs_reconciliation=result.needs_reconciliation,
        )


async def _checked_command(session: HostSession, argv: tuple[str, ...]) -> str:
    result = await session.run_fixed(argv)
    if result.exit_status != 0:
        raise UnverifiedObservationProfile
    return result.stdout.strip()


async def _unit_present(session: HostSession, unit: str) -> bool:
    result = await session.run_fixed(("/usr/bin/systemctl", "show", "--property=LoadState", "--value", unit))
    state = result.stdout.strip()
    if state == "not-found" and result.exit_status in (0, 1):
        return False
    if state in {"loaded", "masked"} and result.exit_status == 0:
        return True
    raise UnverifiedObservationProfile


async def _gpu_status(session: HostSession) -> GpuProbeStatus:
    pci = await _checked_command(session, ("/usr/bin/lspci", "-nn"))
    gpu_rows = [
        line for line in pci.splitlines()
        if re.search(r"\[03[0-9a-f]{2}\]", line, flags=re.IGNORECASE)
    ]
    drm = await session.stat_path("/sys/class/drm")
    cards = await session.list_dir("/sys/class/drm") if drm.exists else []
    if not gpu_rows and not any(re.fullmatch(r"card\d+", item.name) for item in cards):
        return "absent"
    if gpu_rows and all(re.search(r"\[10de:[0-9a-f]{4}\]", row, re.IGNORECASE) for row in gpu_rows):
        counters = await _checked_command(session, (
            "/usr/bin/nvidia-smi", "--query-gpu=utilization.gpu", "--format=csv,noheader,nounits",
        ))
        if len(counters.splitlines()) == len(gpu_rows) and all(
            value.strip().isdigit() for value in counters.splitlines()
        ):
            return "nvidia"
    raise UnverifiedObservationProfile


_WEB_UNITS = {
    "nginx.service": "nginx",
    "apache2.service": "apache",
    "httpd.service": "apache",
}
_WEB_CONFIG_DIRS = ("/etc/nginx", "/etc/apache2", "/etc/httpd")
_HTTP_STATUS_LINE = re.compile(rb'"[^"\r\n]+ HTTP/[0-9.]+" [1-5][0-9]{2}(?: |$)')


async def _web_sources(
    session: HostSession,
) -> tuple[tuple[WebSiteLogSpec, ...], tuple[WebProbeTargetSpec, ...]]:
    present_types = set()
    for unit, server_type in _WEB_UNITS.items():
        if await _unit_present(session, unit):
            present_types.add(server_type)
    configured = False
    for path in _WEB_CONFIG_DIRS:
        if (await session.stat_path(path)).exists:
            configured = True
    if not present_types and not configured:
        return (), ()

    sites, logs, warnings = await collect_web_configs(session)
    if warnings or not sites:
        raise UnverifiedObservationProfile

    by_site: dict[str, str] = {}
    listeners: dict[int, tuple[str, bool]] = {}
    for entry in sites:
        site, server_type, raw_listen = entry.get("site"), entry.get("server_type"), entry.get("listen")
        if (
            not isinstance(site, str) or not site
            or not isinstance(server_type, str) or server_type not in _WEB_UNITS.values()
            or not isinstance(raw_listen, list) or not raw_listen
            or not all(isinstance(value, str) and value for value in raw_listen)
        ):
            raise UnverifiedObservationProfile
        if by_site.setdefault(site, server_type) != server_type:
            raise UnverifiedObservationProfile

        for value in raw_listen:
            # A loopback probe accurately identifies a site only for unambiguous
            # local/wildcard listeners. A specifically bound external address is
            # deliberately left for a more capable technical profile probe.
            addresses = value.split() if server_type == "apache" else value.split()[:1]
            if not addresses or any(not re.fullmatch(
                r"(?:[0-9]+|(?:\*|0\.0\.0\.0|127\.0\.0\.1|_default_):[0-9]+)",
                address,
            ) for address in addresses):
                raise UnverifiedObservationProfile
            parsed = _parse_listen_ports(
                [value], server_type=server_type, has_ssl_cert=bool(entry.get("ssl_certificate")),
            )
            if len(parsed) != len(addresses):
                raise UnverifiedObservationProfile
            for port, tls in parsed:
                if listeners.setdefault(port, (site, tls)) != (site, tls):
                    raise UnverifiedObservationProfile

    if not present_types.issubset(by_site.values()):
        raise UnverifiedObservationProfile

    by_log: dict[str, str] = {}
    web_logs: list[WebSiteLogSpec] = []
    for log in logs:
        if log.get("kind") != "access":
            continue
        site, path = log.get("site"), log.get("path")
        if site not in by_site or not path or not path.startswith("/") or "$" in path:
            raise UnverifiedObservationProfile
        if path in by_log:
            if by_log[path] != site:
                raise UnverifiedObservationProfile
            continue
        by_log[path] = site
        if (await session.stat_path(path)).kind != "file":
            raise UnverifiedObservationProfile
        sample = await session.read_file(path, max_bytes=4096)
        if sample and not any(_HTTP_STATUS_LINE.search(line) for line in sample.splitlines()):
            raise UnverifiedObservationProfile
        web_logs.append(WebSiteLogSpec(
            site=site, input_id=f"web-access-{len(web_logs) + 1}", path=path,
            log_format="apache_access" if by_site[site] == "apache" else "nginx_access",
        ))

    if set(by_log.values()) != by_site.keys():
        raise UnverifiedObservationProfile

    targets = tuple(
        WebProbeTargetSpec(
            site=site, target=f"{site}:{port}",
            url=f"{'https' if tls else 'http'}://127.0.0.1:{port}/",
        )
        for port, (site, tls) in sorted(listeners.items())
    )
    return tuple(web_logs), targets


async def _read_profile(
    session: HostSession, backup_dirs: tuple[str, ...],
) -> HostObservationProfile:
    if await _checked_command(session, ("/usr/bin/uname", "-s")) != "Linux":
        raise UnverifiedObservationProfile
    for path in ("/proc/stat", "/proc/meminfo", "/proc/mounts"):
        if not await session.read_file(path, max_bytes=256):
            raise UnverifiedObservationProfile
    block_devices = await session.list_dir("/sys/block")
    gpu = await _gpu_status(session)

    web_logs, web_targets = await _web_sources(session)

    docker_socket = "/var/run/docker.sock"
    socket = await session.stat_path(docker_socket)
    docker = await _unit_present(session, "docker.service") or socket.exists
    if docker:
        if socket.kind != "socket":
            raise UnverifiedObservationProfile
        result = await _checked_command(session, (
            "/usr/bin/curl", "--disable", "--silent", "--show-error", "--fail",
            "--max-time", "5", "--unix-socket", docker_socket, "http://localhost/_ping",
        ))
        if result != "OK":
            raise UnverifiedObservationProfile

    await _checked_command(session, ("/usr/bin/systemctl", "list-timers", "--all", "--no-pager"))
    machine_id = (await session.read_file("/etc/machine-id", max_bytes=34)).decode("ascii").strip()
    if not re.fullmatch(r"[0-9a-f]{32}", machine_id):
        raise UnverifiedObservationProfile
    journal_found = False
    for root in ("/var/log/journal", "/run/log/journal"):
        path = f"{root}/{machine_id}/system.journal"
        if (await session.stat_path(path)).exists:
            journal_found = await session.read_file(path, max_bytes=8) == b"LPKSHHRH"
            if journal_found:
                break
    if not journal_found:
        raise UnverifiedObservationProfile

    watched_dirs: list[str] = []
    for directory in DEFAULT_WATCHED_DIRS:
        stat = await session.stat_path(directory)
        if stat.exists:
            if stat.kind != "directory":
                raise UnverifiedObservationProfile
            await session.list_dir(directory)
            watched_dirs.append(directory)
    for directory in backup_dirs:
        if (await session.stat_path(directory)).kind != "directory":
            raise UnverifiedObservationProfile
        await session.list_dir(directory)

    tags = ["host"]
    if web_targets:
        tags.append("web")
    if docker:
        tags.append("docker")
    return HostObservationProfile(
        tags=tuple(tags),
        has_block_devices=bool(block_devices),
        gpu_status=gpu,
        watched_dirs=tuple(watched_dirs),
        has_scheduler=True,
        has_job_runs_source=True,
        backup_dirs=backup_dirs,
        has_services_source=True,
        has_auth_source=True,
        has_log_errors_source=True,
        web_error_logs=web_logs,
        web_probe_targets=web_targets,
        docker_socket=docker_socket,
        docker_available=docker,
    )


class BaselineProfileProbe:
    """Collect positive evidence for Linux systemd hosts with an accessible system journal."""

    def __init__(
        self,
        *,
        known_hosts: str | Path | Sequence[str] | None,
        extract_backup_dirs: Callable[[str], tuple[str, ...]],
        port: int = 22,
        timeout_s: float = 30.0,
        retry_delay_s: float = 5.0,
        reader_factory: ReaderFactory | None = None,
        connection_resolver: Callable[[TransportCredentials], Connection] | None = None,
    ) -> None:
        self._known_hosts = known_hosts
        self._extract_backup_dirs = extract_backup_dirs
        self._port = port
        self._timeout_s = timeout_s
        self._retry_delay_s = retry_delay_s
        self._reader_factory = reader_factory or (lambda conn, delay: HostReader(conn, retry_delay_s=delay))
        self._connection_resolver = connection_resolver

    async def __call__(self, credentials: TransportCredentials, description: str) -> HostObservationProfile:
        with materialize_known_hosts(self._known_hosts) as known_hosts:
            if known_hosts is None:
                raise UnverifiedObservationProfile
            connection = (
                self._connection_resolver(credentials) if self._connection_resolver is not None
                else Connection(
                    host=credentials.ip,
                    user=credentials.user,
                    private_key=credentials.get_ssh_key(),
                    known_hosts=known_hosts,
                    port=self._port,
                )
            )
            reader = self._reader_factory(connection, self._retry_delay_s)
            try:
                async with reader.open_session(self._timeout_s) as session:
                    return await _read_profile(session, self._extract_backup_dirs(description))
            except (TransportFailure, UnicodeError, ValueError) as exc:
                raise UnverifiedObservationProfile from exc
