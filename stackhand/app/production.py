"""U15: Zero-mock production assembly factory wiring Groups U, A, H, and I end-to-end.

Composes all real merged production components into one runnable FastAPI application
bound by default to ``127.0.0.1`` (SSH port-forward deployment per ``operations.md``):

- Group U: SQLite ``ServerRepository``, ``JournalStore`` (with JSON file fallback logging
  and stand-only ``TelemetryRecorder`` correlation), ``InstallCommitCoordinator``,
  ``ServerDeletionService``, ``LangGraphSessionRunner``, ``SessionManager``, and FastAPI
  ``create_app`` serving built React SPA (``frontend/dist``) + REST + SSE.
- Group H: ``H04PreflightChecker``, ``H04RightsRechecker``, ``H-P5`` 36-handle
  ``HandleExecutor``, and ``H-P6`` ``SystemToolkitInstaller`` (RD-005 120 s / 60 s) +
  ``SystemServerRemover`` (RD-005 60 s) + ``ToolkitCatalogRegistry`` +
  ``manifest_to_install_spec`` + ``ToolkitInstanceMetadata``.
- Group A: ``A-04`` ``build_work_graph`` (with per-invocation ``local_agent`` subgraph)
  and ``A-06`` ``build_add_graph`` (inspector -> curator -> protected ``install_toolkit``
  -> ``save_server``) inside ``LangGraphSessionRunner(..., recursion_limit=1000)``.
- Group I: ``OllamaAttempt`` (defaulting to ``stackhand-qwen38-27b:q8`` /
  ``QWEN38_27B_PROFILE`` per RD-006), ``ContextBudgetGate``, and ``TurnRunner``.
"""

from __future__ import annotations

import atexit
import logging
import os
import re
import tempfile
from collections.abc import Callable, Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal
from uuid import uuid4

from fastapi import FastAPI
from opentelemetry.sdk.trace.export import SpanExporter
from sqlalchemy import Engine

from stackhand.agents.add_graph import AddConsentPayload, AddGraphDeps, build_add_graph
from stackhand.agents.dispatch import ResolvedDelegateTarget
from stackhand.agents.local_agent import FixtureHandleOverride
from stackhand.agents.projections import InspectorFormProjection
from stackhand.agents.runtime import SessionBudgetRegistry
from stackhand.agents.work_graph import WorkGraphDeps, build_work_graph
from stackhand.app.api import create_app
from stackhand.app.config import (
    AppRuntimeConfig,
    build_client_config,
    build_stand_config,
    configure_json_file_logger,
)
from stackhand.app.db import create_schema, create_sqlite_engine
from stackhand.app.graph_adapter import (
    LangGraphSessionRunner,
    PreflightChecker,
    ServerRemover,
    SessionGraphRunner,
    ToolkitInstaller,
)
from stackhand.app.install import (
    DEFAULT_INSTALL_TIMEOUT_S,
    DEFAULT_ROLLBACK_TIMEOUT_S,
    DEFAULT_UNINSTALL_TIMEOUT_S,
    CommitHook,
    H04RightsRechecker,
    InstallCommitCoordinator,
    InstallManifestSpec,
    RightsRechecker,
)
from stackhand.app.journal import JournalStore
from stackhand.app.preflight import (
    DEFAULT_MIN_INSTALL_POLICIES,
    H04PreflightChecker,
    ReaderFactory,
)
from stackhand.app.removal import ServerDeletionService
from stackhand.app.servers import (
    InstallIntent,
    ServerError,
    ServerNotFoundError,
    ServerRepository,
    TransportCredentials,
    validate_tags,
)
from stackhand.app.sessions import SessionManager
from stackhand.app.telemetry import TelemetryRecorder
from stackhand.baseline.onboarding import BaselineOnboarding, BaselineProfileProbe, BaselineToolkitPreparation
from stackhand.baseline.runtime import BaselineRuntime, ServerUnavailable
from stackhand.baseline.session_adapter import BaselineSessionRunner
from stackhand.baseline.types import ServerDescription
from stackhand.handles.catalog import Arguments, normalize_tags
from stackhand.handles.executor import HandleExecutor, HandleImpl, HostRuntimeContext
from stackhand.handles.lifecycle import (
    ConnectionResolver,
    ObservationProfileResolver,
    PrivilegedScriptExecutor,
    SystemServerRemover,
    SystemToolkitInstaller,
    ToolkitCatalogRegistry,
    manifest_to_install_spec,
)
from stackhand.handles.profiles import HostObservationProfile, ToolkitManifest
from stackhand.handles.results import HandleResult
from stackhand.handles.ssh import Connection, HostReader, InstallPolicy, ProfileInstallPolicies
from stackhand.inference.client import OllamaAttempt
from stackhand.inference.context import ContextBudgetGate
from stackhand.inference.profiles import (
    QWEN38_27B_PROFILE,
    BuildProfile,
    get_build_profile,
)
from stackhand.inference.turn import ContextGateProtocol, TurnRunner
from stackhand.inference.types import AttemptClient

DEFAULT_PRODUCTION_MODEL_NAME: str = QWEN38_27B_PROFILE.model_tag
DEFAULT_PRODUCTION_MANIFEST_VERSION: str = "1"
DEFAULT_PRODUCTION_SEED: int = 42
DEFAULT_PRODUCTION_RECURSION_LIMIT: int = 1000

_BACKUP_CLAUSE_RE = re.compile(
    r"(?:бэкап|резервн|backup|дамп|dump|nas)",
    re.IGNORECASE,
)
_POSIX_PATH_RE = re.compile(r"(?<![A-Za-z0-9_.\-/])(/[A-Za-z0-9_.\-/]+)")
_NEGATED_PREFIX_RE = re.compile(
    r"(?:не\s+в|не\s+из|не\s+на|не|вместо|отсутств\w*|нет\s+в|устарел\w*)\s*$",
    re.IGNORECASE,
)


def resolve_default_static_dir(repo_root: Path | None = None) -> Path | None:
    """Return ``<repo>/frontend/dist`` when a built React SPA exists on disk, else ``None``."""
    root = repo_root if repo_root is not None else Path(__file__).resolve().parents[2]
    candidate = root / "frontend" / "dist"
    if candidate.is_dir() and (candidate / "index.html").is_file():
        return candidate
    return None


def _normalize_known_hosts_str(
    known_hosts: str | Path | Sequence[str] | None,
) -> str | None:
    """Resolve ``known_hosts`` to a single path string for Group A graph deps."""
    if known_hosts is None:
        return None
    if isinstance(known_hosts, Path):
        text = str(known_hosts).strip()
        return text or None
    if isinstance(known_hosts, str):
        text = known_hosts.strip()
        return text or None
    entries = [str(item).strip() for item in known_hosts if str(item).strip()]
    if not entries:
        return None
    if len(entries) == 1 and Path(entries[0]).is_file():
        return entries[0]
    lines: list[str] = []
    for entry in entries:
        candidate = Path(entry)
        if candidate.is_file():
            lines.append(candidate.read_text(encoding="utf-8").strip())
        else:
            lines.append(entry)
    payload = "\n".join(part for part in lines if part) + "\n"
    fd, tmp_path = tempfile.mkstemp(prefix="stackhand-prod-kh-", text=True)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(payload)

    def _cleanup_tmp(path: str = tmp_path) -> None:
        with suppress(OSError):
            os.unlink(path)

    atexit.register(_cleanup_tmp)
    return tmp_path


def _clean_extracted_path(raw: str) -> str | None:
    cleaned = raw.rstrip(".,;:!?)\"'»")
    if not cleaned.startswith("/") or cleaned == "/" or "\x00" in cleaned:
        return None
    if "//" in cleaned:
        cleaned = re.sub(r"/{2,}", "/", cleaned)
    return cleaned.rstrip("/") or None


def extract_backup_dirs_from_passport(
    full_desc: str = "",
    tags_full_desc: Mapping[str, str] | None = None,
) -> tuple[str, ...]:
    """Conservatively extract declared backup directories from confirmed passport descriptions.

    Scans sentences mentioning backups/dumps/NAS and skips paths explicitly negated
    (e.g. ``(а не в /backup)``), preserving first-seen order without duplicates.
    """
    texts: list[str] = []
    if isinstance(full_desc, str) and full_desc.strip():
        texts.append(full_desc)
    if isinstance(tags_full_desc, Mapping):
        for val in tags_full_desc.values():
            if isinstance(val, str) and val.strip():
                texts.append(val)

    found: list[str] = []
    seen: set[str] = set()
    for block in texts:
        for sentence in re.split(r"[\n;]+|(?<=[.!?])\s+", block):
            if not _BACKUP_CLAUSE_RE.search(sentence):
                continue
            for match in _POSIX_PATH_RE.finditer(sentence):
                prefix = sentence[max(0, match.start() - 32) : match.start()]
                if _NEGATED_PREFIX_RE.search(prefix):
                    continue
                candidate = _clean_extracted_path(match.group(1))
                if candidate is None or candidate in seen:
                    continue
                # Skip common non-backup system config/log directories unless explicitly under /mnt or /backup.
                if candidate.startswith(("/etc", "/usr", "/var/log", "/proc", "/sys", "/dev")):
                    continue
                seen.add(candidate)
                found.append(candidate)
    return tuple(found)


def build_observation_profile(
    tags: Sequence[str],
    *,
    full_desc: str = "",
    tags_full_desc: Mapping[str, str] | None = None,
    backup_dirs: Sequence[str] | None = None,
) -> HostObservationProfile:
    """Build a canonical H-P4/H-P6 ``HostObservationProfile`` from confirmed passport tags & text."""
    clean_tags = tuple(validate_tags(tags))
    normalized = normalize_tags(clean_tags)
    resolved_backup_dirs = (
        tuple(dict.fromkeys(backup_dirs))
        if backup_dirs is not None
        else extract_backup_dirs_from_passport(full_desc, tags_full_desc)
    )
    return HostObservationProfile(
        tags=clean_tags,
        backup_dirs=resolved_backup_dirs,
        docker_available="docker" in normalized,
    )


def _extract_backup_dirs_from_install_spec(
    install_spec: Mapping[str, Any] | None,
) -> tuple[str, ...]:
    if not isinstance(install_spec, Mapping):
        return ()
    raw_sources = install_spec.get("required_sources")
    if not isinstance(raw_sources, Sequence) or isinstance(raw_sources, (str, bytes)):
        return ()
    targets: list[str] = []
    seen: set[str] = set()
    for item in raw_sources:
        if not isinstance(item, Mapping):
            continue
        if item.get("src") != "backup_files":
            continue
        target = item.get("target")
        if isinstance(target, str) and target.startswith("/") and target not in seen:
            seen.add(target)
            targets.append(target)
    return tuple(targets)


def _resolve_build_profile(
    model_name: str,
    model_profile: BuildProfile | str | None,
) -> BuildProfile:
    if isinstance(model_profile, BuildProfile):
        return model_profile
    if isinstance(model_profile, str):
        return get_build_profile(model_profile)
    try:
        return get_build_profile(model_name)
    except KeyError:
        return QWEN38_27B_PROFILE


@dataclass
class ProductionServicesBundle:
    """Container exposing every real wired subsystem across Groups U, A, H, and I."""

    config: AppRuntimeConfig
    engine: Engine
    server_repo: ServerRepository
    journal: JournalStore
    telemetry: TelemetryRecorder
    preflight_checker: PreflightChecker
    rights_rechecker: RightsRechecker
    toolkit_installer: ToolkitInstaller
    server_remover: ServerRemover
    install_coordinator: InstallCommitCoordinator
    deletion_service: ServerDeletionService
    handle_executor: HandleExecutor
    context_gate: ContextGateProtocol
    attempt_client: AttemptClient
    turn_runner: TurnRunner
    budget_registry: SessionBudgetRegistry
    runner: SessionGraphRunner
    session_manager: SessionManager
    catalog: ToolkitCatalogRegistry
    model_name: str
    model_profile: BuildProfile
    manifest_version: str
    known_hosts: str | Path | Sequence[str] | None = None
    app_logger: logging.Logger | None = None


def build_production_services(
    config: AppRuntimeConfig | None = None,
    *,
    env: Literal["client", "eval"] | None = None,
    known_hosts: str | Path | Sequence[str] | None = None,
    model_name: str = DEFAULT_PRODUCTION_MODEL_NAME,
    model_profile: BuildProfile | str | None = None,
    seed: int | None = None,
    ssh_port: int = 22,
    ssh_retry_delay_s: float = 5.0,
    ssh_check_timeout_s: float = 30.0,
    install_policies: ProfileInstallPolicies | Mapping[str, InstallPolicy] | None = None,
    catalog: ToolkitCatalogRegistry | None = None,
    manifest_version: str = DEFAULT_PRODUCTION_MANIFEST_VERSION,
    manifest_spec: InstallManifestSpec | None = None,
    manifest_spec_factory: Callable[[AddConsentPayload], InstallManifestSpec] | None = None,
    observation_profile_resolver: ObservationProfileResolver | None = None,
    install_timeout_s: float = DEFAULT_INSTALL_TIMEOUT_S,
    rollback_timeout_s: float = DEFAULT_ROLLBACK_TIMEOUT_S,
    uninstall_timeout_s: float = DEFAULT_UNINSTALL_TIMEOUT_S,
    recursion_limit: int = DEFAULT_PRODUCTION_RECURSION_LIMIT,
    installer_path: str | None = None,
    fast_startup: bool = True,
    apply_steady_config: bool = True,
    poll_interval_s: float = 1.0,
    fault_after_step: str | None = None,
    series_id: str | None = None,
    # Optional deterministic test / stand injection hooks (ZERO mocks used by default)
    engine: Engine | None = None,
    attempt_client: AttemptClient | None = None,
    context_gate: ContextGateProtocol | None = None,
    span_exporter: SpanExporter | None = None,
    telemetry: TelemetryRecorder | None = None,
    preflight_checker: PreflightChecker | None = None,
    rights_rechecker: RightsRechecker | None = None,
    toolkit_installer: ToolkitInstaller | None = None,
    budget_registry: SessionBudgetRegistry | None = None,
    server_remover: ServerRemover | None = None,
    handle_executor: HandleExecutor | None = None,
    reader_factory: ReaderFactory | None = None,
    script_executor: PrivilegedScriptExecutor | None = None,
    connection_resolver: ConnectionResolver | None = None,
    work_host_reader_factory: Callable[[ResolvedDelegateTarget, TransportCredentials | None], HostReader]
    | None = None,
    add_host_reader_factory: Callable[[InspectorFormProjection, TransportCredentials | None], HostReader]
    | None = None,
    host_runtime_context_factory: Callable[[ResolvedDelegateTarget], HostRuntimeContext]
    | None = None,
    fixture_handle_overrides: Mapping[str, HandleImpl | FixtureHandleOverride] | None = None,
    commit_hook: CommitHook | None = None,
    utc_now: Callable[[], datetime] | None = None,
    clock: Callable[[], datetime] | None = None,
) -> ProductionServicesBundle:
    """Wire ALL real merged production components across Groups U, A, H, and I with zero mocks.

    When called with defaults, every dependency is the real production implementation:
    - ``H04PreflightChecker`` + ``H04RightsRechecker``
    - ``H-P5`` 36-handle ``HandleExecutor``
    - ``H-P6`` ``SystemToolkitInstaller`` (120 s / 60 s) + ``SystemServerRemover`` (60 s)
    - ``InstallCommitCoordinator`` + ``ServerDeletionService``
    - ``OllamaAttempt`` (``stackhand-qwen38-27b:q8``) + ``ContextBudgetGate`` + ``TurnRunner``
    - ``A-04`` ``build_work_graph`` + ``A-06`` ``build_add_graph`` with exact H-P6
      ``ToolkitManifest`` -> U09 ``InstallManifestSpec`` bridge (``manifest_to_install_spec``)
    - ``LangGraphSessionRunner(..., recursion_limit=1000)`` + ``SessionManager``
    """
    if config is not None:
        if env is not None and env != config.env:
            raise ValueError(f"Conflicting env={env!r} and config.env={config.env!r}.")
        runtime_cfg = config
    elif env is None or env == "client":
        runtime_cfg = build_client_config()
    elif env == "eval":
        runtime_cfg = build_stand_config(tracing_enabled=(span_exporter is not None))
    else:
        raise ValueError(f"Unsupported env={env!r}; expected 'client' or 'eval'.")
    resolved_profile = _resolve_build_profile(model_name, model_profile)
    effective_seed = DEFAULT_PRODUCTION_SEED if seed is None else seed
    if type(effective_seed) is not int:
        raise TypeError("seed must be an int or None.")

    # 1. SQLite engine + schema
    resolved_engine = engine
    if resolved_engine is None:
        resolved_engine = create_sqlite_engine(runtime_cfg.db_url)
        create_schema(resolved_engine)

    # 2. Secret-scrubbing JSON file logger (when configured)
    app_logger: logging.Logger | None = None
    if runtime_cfg.log_file is not None:
        app_logger = configure_json_file_logger(
            runtime_cfg.log_file,
            logger_name=f"stackhand.app.prod.{uuid4().hex}",
            env=runtime_cfg.env,
        )

    # 3. TelemetryRecorder (strictly 0 exporters in env="client"; OTLP -> Phoenix in env="eval")
    if telemetry is not None:
        if runtime_cfg.env == "client" and (
            telemetry.is_enabled or telemetry.exporter_count > 0
        ):
            raise ValueError(
                "Client environment forbids an enabled TelemetryRecorder or external exporters."
            )
        resolved_telemetry = telemetry
    else:
        resolved_telemetry = TelemetryRecorder.from_config(
            runtime_cfg,
            span_exporter=span_exporter,
        )

    # 4. U01 ServerRepository + U02 JournalStore (with stand-only OTel span correlation)
    server_repo = ServerRepository(resolved_engine)
    journal = JournalStore(
        resolved_engine,
        env=runtime_cfg.env,
        series_id=series_id,
        fallback_logger=app_logger,
        event_logger=app_logger,
        telemetry=resolved_telemetry if resolved_telemetry.is_enabled else None,
    )

    # 5. Policies, catalog & shared observation-profile / manifest-spec bridge (H-P6 <-> A-06 <-> U09)
    effective_policies: ProfileInstallPolicies | Mapping[str, InstallPolicy] = (
        install_policies if install_policies is not None else DEFAULT_MIN_INSTALL_POLICIES
    )
    resolved_catalog = catalog if catalog is not None else ToolkitCatalogRegistry(
        active_version=manifest_version,
    )

    def _default_profile_for_intent(intent: InstallIntent) -> HostObservationProfile:
        return build_observation_profile(
            intent.tags,
            full_desc=intent.full_desc,
            tags_full_desc=intent.tags_full_desc,
        )

    effective_profile_resolver: ObservationProfileResolver = (
        observation_profile_resolver
        if observation_profile_resolver is not None
        else _default_profile_for_intent
    )

    def _default_manifest_spec_factory(payload: AddConsentPayload) -> InstallManifestSpec:
        if observation_profile_resolver is not None:
            # Synthesize a lightweight read-only intent view matching what install_toolkit persists.
            synthetic_intent = InstallIntent(
                operation_id=payload.operation_id,
                session_id=payload.session_id,
                card_revision=payload.revision,
                server_id="pending-spec",
                manifest_version=manifest_version,
                status="pending",
                ip=payload.form.conn_ip,
                user=payload.form.conn_user,
                server_name=payload.card.server_name,
                short_desc=payload.card.short_desc,
                full_desc=payload.artifact.full_desc,
                tags=tuple(payload.card.tags),
                tags_short_desc=dict(payload.card.tags_short_desc),
                tags_full_desc=dict(payload.artifact.tags_full_desc),
                inspected_on=(utc_now() if utc_now is not None else datetime.now(UTC)).date(),
                install_spec=None,
                created_at="",
                updated_at="",
            )
            profile = observation_profile_resolver(synthetic_intent)
        else:
            profile = build_observation_profile(
                payload.card.tags,
                full_desc=payload.artifact.full_desc,
                tags_full_desc=payload.artifact.tags_full_desc,
            )
        manifest: ToolkitManifest = resolved_catalog.build_manifest(
            profile,
            version=manifest_version,
        )
        return manifest_to_install_spec(manifest)

    effective_manifest_spec_factory = (
        manifest_spec_factory if manifest_spec_factory is not None else _default_manifest_spec_factory
    )

    # 6. Group H: H04 preflight + rights rechecker + H-P5 36-handle executor + H-P6 installer/remover
    resolved_preflight: PreflightChecker = (
        preflight_checker
        if preflight_checker is not None
        else H04PreflightChecker(
            known_hosts=known_hosts,
            policies=effective_policies,
            port=ssh_port,
            timeout_s=ssh_check_timeout_s,
            retry_delay_s=ssh_retry_delay_s,
            reader_factory=reader_factory,
            connection_resolver=connection_resolver,
        )
    )

    resolved_rights_rechecker: RightsRechecker = (
        rights_rechecker
        if rights_rechecker is not None
        else H04RightsRechecker(
            known_hosts=known_hosts,
            policies=effective_policies,
            port=ssh_port,
            timeout_s=ssh_check_timeout_s,
            retry_delay_s=ssh_retry_delay_s,
            reader_factory=reader_factory,
            connection_resolver=connection_resolver,
        )
    )

    resolved_installer: ToolkitInstaller = (
        toolkit_installer
        if toolkit_installer is not None
        else SystemToolkitInstaller(
            known_hosts=known_hosts,
            port=ssh_port,
            install_timeout_s=install_timeout_s,
            rollback_timeout_s=rollback_timeout_s,
            rights_check_timeout_s=ssh_check_timeout_s,
            poll_interval_s=poll_interval_s,
            retry_delay_s=ssh_retry_delay_s,
            catalog=resolved_catalog,
            observation_profile_resolver=effective_profile_resolver,
            install_policies=effective_policies,
            rights_rechecker=resolved_rights_rechecker,
            connection_resolver=connection_resolver,
            reader_factory=reader_factory,
            script_executor=script_executor,
            installer_path=installer_path,
            fast_startup=fast_startup,
            apply_steady_config=apply_steady_config,
            fault_after_step=fault_after_step,
            clock=clock,
        )
    )

    resolved_remover: ServerRemover = (
        server_remover
        if server_remover is not None
        else SystemServerRemover(
            known_hosts=known_hosts,
            port=ssh_port,
            uninstall_timeout_s=uninstall_timeout_s,
            retry_delay_s=ssh_retry_delay_s,
            connection_resolver=connection_resolver,
            script_executor=script_executor,
            installer_path=installer_path,
        )
    )

    resolved_handle_executor = handle_executor if handle_executor is not None else HandleExecutor()

    # 7. Group U lifecycle coordinators (U09 & U10)
    install_coordinator = InstallCommitCoordinator(
        servers=server_repo,
        journal=journal,
        installer=resolved_installer,
        rights_rechecker=resolved_rights_rechecker,
        commit_hook=commit_hook,
        install_timeout_s=install_timeout_s,
        rollback_timeout_s=rollback_timeout_s,
    )

    deletion_service = ServerDeletionService(
        servers=server_repo,
        journal=journal,
        remover=resolved_remover,
        uninstall_timeout_s=uninstall_timeout_s,
    )

    # 8. Group I: OllamaAttempt + ContextBudgetGate + TurnRunner
    resolved_context_gate: ContextGateProtocol = (
        context_gate if context_gate is not None else ContextBudgetGate(resolved_profile)
    )

    if attempt_client is not None:
        resolved_attempt_client = attempt_client
    else:
        base_model_cfg = resolved_profile.to_model_config(effective_seed)
        if model_name != base_model_cfg.model:
            base_model_cfg = replace(base_model_cfg, model=model_name)
        resolved_attempt_client = OllamaAttempt(
            base_model_cfg,
            base_url=runtime_cfg.ollama_base_url,
        )

    turn_runner = TurnRunner(
        attempt_client=resolved_attempt_client,
        context_gate=resolved_context_gate,
        utc_now=utc_now,
    )

    # 9. Shared H-P6 -> H-P5 HostRuntimeContext resolver (install boundaries + backup_paths + tokenizer)
    count_tokens_fn = (
        resolved_context_gate.count_text_tokens
        if isinstance(resolved_context_gate, ContextBudgetGate)
        else None
    )

    def _default_work_host_runtime_context(target: ResolvedDelegateTarget) -> HostRuntimeContext:
        server_id = target.server_id
        if server_id is None:
            try:
                ref = server_repo.resolve_server_for_delegate(
                    target.server_name,
                    canonical_ip=target.ip,
                )
                server_id = ref.server_id
            except ServerError:
                server_id = None

        backup_paths: tuple[str, ...] = ()
        meta = (
            resolved_installer.get_instance_metadata(server_id)
            if isinstance(resolved_installer, SystemToolkitInstaller) and server_id is not None
            else None
        )
        if meta is not None and meta.manifest is not None and meta.manifest.backup_dirs:
            backup_paths = tuple(meta.manifest.backup_dirs)

        if not backup_paths and server_id is not None:
            try:
                lifecycle_meta = server_repo.get_server_lifecycle_meta(server_id)
                intent = server_repo.get_install_intent(lifecycle_meta.operation_id)
                backup_paths = _extract_backup_dirs_from_install_spec(intent.install_spec)
            except ServerError:
                backup_paths = ()

        if runtime_cfg.architecture == "agentic" and not backup_paths and server_id is not None:
            try:
                local_proj = server_repo.get_local_agent_projection(server_id)
                backup_paths = extract_backup_dirs_from_passport(
                    local_proj.full_desc,
                    local_proj.tags_full_desc,
                )
            except ServerError:
                backup_paths = ()

        if meta is not None:
            return meta.to_host_runtime_context(
                clock=clock,
                count_tokens=count_tokens_fn,
                backup_paths=backup_paths,
            )
        return HostRuntimeContext(
            installation_id=server_id,
            clock=clock,
            count_tokens=count_tokens_fn,
            backup_paths=backup_paths,
        )

    effective_work_host_ctx_factory = (
        host_runtime_context_factory
        if host_runtime_context_factory is not None
        else _default_work_host_runtime_context
    )

    known_hosts_str = _normalize_known_hosts_str(known_hosts)

    # Wire reader_factory into Group A graphs when supplied (otherwise graphs use real HostReader)
    def _open_reader_from_hooks(
        _context: ResolvedDelegateTarget | InspectorFormProjection | None,
        creds: TransportCredentials | None,
    ) -> HostReader:
        if creds is None:
            raise ValueError("TransportCredentials required to open SSH HostReader.")
        if connection_resolver is not None:
            conn = connection_resolver(creds)
        else:
            if not known_hosts_str:
                raise ValueError("known_hosts is required to open SSH Connection.")
            conn = Connection(
                host=creds.ip,
                user=creds.user,
                private_key=creds.get_ssh_key(),
                known_hosts=known_hosts_str,
                port=ssh_port,
            )
        if reader_factory is not None:
            return reader_factory(conn, ssh_retry_delay_s)
        return HostReader(conn, retry_delay_s=ssh_retry_delay_s)

    has_reader_hooks = reader_factory is not None or connection_resolver is not None
    effective_work_reader_factory = (
        work_host_reader_factory
        if work_host_reader_factory is not None
        else (_open_reader_from_hooks if has_reader_hooks else None)
    )
    effective_add_reader_factory = (
        add_host_reader_factory
        if add_host_reader_factory is not None
        else (_open_reader_from_hooks if has_reader_hooks else None)
    )

    # 10. Group A: real A-04 work_graph + real A-06 add_graph
    resolved_budget_registry = (
        budget_registry if budget_registry is not None else SessionBudgetRegistry()
    )
    effective_utc_now = utc_now if utc_now is not None else (lambda: datetime.now(UTC))

    runner: SessionGraphRunner
    if runtime_cfg.architecture == "baseline":
        def current_servers() -> list[ServerDescription]:
            servers = []
            for row in server_repo.list_servers_public():
                server_id = row["server_id"]
                try:
                    projection = server_repo.get_local_agent_projection(server_id)
                except ServerNotFoundError:
                    continue
                servers.append(ServerDescription(
                    server_id, row["server_name"], projection.full_desc, row["ip"],
                ))
            return servers

        async def read_handle(
            server_id: str, name: str, args: Arguments, on_start: Callable[[], None],
        ) -> HandleResult:
            async with deletion_service.guard_server_access(server_id):
                try:
                    ref = server_repo.resolve_server_by_id(server_id)
                    creds = server_repo.get_transport_credentials(server_id)
                except ServerNotFoundError as exc:
                    raise ServerUnavailable from exc
                target = ResolvedDelegateTarget(
                    server_id=server_id, server_name=ref.server_name, ip=ref.ip,
                    delegation_prompt="", raw_prompt="", tags=ref.tags,
                )
                make_reader = effective_work_reader_factory or _open_reader_from_hooks
                on_start()
                return await resolved_handle_executor.execute(
                    name, args, make_reader(target, creds), effective_work_host_ctx_factory(target),
                )

        probe = BaselineProfileProbe(
            known_hosts=known_hosts, extract_backup_dirs=extract_backup_dirs_from_passport,
            port=ssh_port, timeout_s=ssh_check_timeout_s, retry_delay_s=ssh_retry_delay_s,
            reader_factory=reader_factory, connection_resolver=connection_resolver,
        )

        def rights_factory(tags: tuple[str, ...]) -> PreflightChecker:
            return H04PreflightChecker(
                known_hosts=known_hosts, policies=effective_policies, applicable_tags=tags,
                port=ssh_port, timeout_s=ssh_check_timeout_s,
                retry_delay_s=ssh_retry_delay_s, reader_factory=reader_factory,
                connection_resolver=connection_resolver,
            )

        if preflight_checker is None:
            resolved_preflight = rights_factory(("host",))
        prepare_toolkit = BaselineToolkitPreparation(
            probe, rights_factory,
            lambda profile: resolved_catalog.build_manifest(profile, version=manifest_version),
        )

        runner = BaselineSessionRunner(
            BaselineRuntime(turn_runner, current_servers, read_handle, utc_now=effective_utc_now),
            BaselineOnboarding(install_coordinator, turn_runner, prepare_toolkit, utc_now=effective_utc_now),
        )
    else:
        work_deps = WorkGraphDeps(
            turn_runner=turn_runner,
            budget_registry=resolved_budget_registry,
            server_repo=server_repo,
            journal=journal,
            handle_executor=resolved_handle_executor,
            fixture_handle_overrides=fixture_handle_overrides,
            known_hosts=known_hosts_str,
            ssh_port=ssh_port,
            ssh_retry_delay_s=ssh_retry_delay_s,
            ssh_check_timeout_s=ssh_check_timeout_s,
            host_reader_factory=effective_work_reader_factory,
            host_runtime_context_factory=effective_work_host_ctx_factory,
            env=runtime_cfg.env,
            utc_now=effective_utc_now,
        )

        add_deps = AddGraphDeps(
            turn_runner=turn_runner,
            budget_registry=resolved_budget_registry,
            server_repo=server_repo,
            journal=journal,
            handle_executor=resolved_handle_executor,
            fixture_handle_overrides=fixture_handle_overrides,
            install_policies=effective_policies,
            installer=resolved_installer,
            rights_rechecker=resolved_rights_rechecker,
            manifest_version=manifest_version,
            manifest_spec=manifest_spec,
            manifest_spec_factory=None if manifest_spec is not None else effective_manifest_spec_factory,
            commit_hook=commit_hook,
            install_timeout_s=install_timeout_s,
            rollback_timeout_s=rollback_timeout_s,
            known_hosts=known_hosts_str,
            ssh_port=ssh_port,
            ssh_retry_delay_s=ssh_retry_delay_s,
            ssh_check_timeout_s=ssh_check_timeout_s,
            host_reader_factory=effective_add_reader_factory,
            host_runtime_context_factory=lambda _form: HostRuntimeContext(
                install_policies=effective_policies,
                count_tokens=count_tokens_fn,
                clock=clock,
            ),
            env=runtime_cfg.env,
            utc_now=effective_utc_now,
        )

        work_graph = build_work_graph(work_deps)
        add_graph = build_add_graph(add_deps)

        runner = LangGraphSessionRunner(
            work_graph=work_graph,
            add_graph=add_graph,
            recursion_limit=recursion_limit,
        )

    session_manager = SessionManager(
        server_repo=server_repo,
        journal=journal,
        runner=runner,
        installer=resolved_installer,
    )

    return ProductionServicesBundle(
        config=runtime_cfg,
        engine=resolved_engine,
        server_repo=server_repo,
        journal=journal,
        telemetry=resolved_telemetry,
        preflight_checker=resolved_preflight,
        rights_rechecker=resolved_rights_rechecker,
        toolkit_installer=resolved_installer,
        server_remover=resolved_remover,
        install_coordinator=install_coordinator,
        deletion_service=deletion_service,
        handle_executor=resolved_handle_executor,
        context_gate=resolved_context_gate,
        attempt_client=resolved_attempt_client,
        turn_runner=turn_runner,
        budget_registry=resolved_budget_registry,
        runner=runner,
        session_manager=session_manager,
        catalog=resolved_catalog,
        model_name=model_name,
        model_profile=resolved_profile,
        manifest_version=manifest_version,
        known_hosts=known_hosts,
        app_logger=app_logger,
    )


def create_production_app(
    config: AppRuntimeConfig | None = None,
    *,
    sse_keepalive_seconds: float = 15.0,
    **kwargs: Any,
) -> FastAPI:
    """Create the full zero-mock production FastAPI application serving SPA + REST + SSE."""
    bundle = build_production_services(config=config, **kwargs)
    app = create_app(
        engine=bundle.engine,
        server_repo=bundle.server_repo,
        journal=bundle.journal,
        session_manager=bundle.session_manager,
        runner=bundle.runner,
        preflight_checker=bundle.preflight_checker,
        installer=bundle.toolkit_installer,
        budget_registry=bundle.budget_registry,
        server_remover=bundle.server_remover,
        deletion_service=bundle.deletion_service,
        sse_keepalive_seconds=sse_keepalive_seconds,
        config=bundle.config,
        static_dir=bundle.config.static_dir,
        telemetry=bundle.telemetry,
        app_logger=bundle.app_logger,
        close_logger_on_shutdown=bundle.app_logger is not None,
    )
    app.state.production = bundle
    return app


__all__ = [
    "DEFAULT_PRODUCTION_MANIFEST_VERSION",
    "DEFAULT_PRODUCTION_MODEL_NAME",
    "DEFAULT_PRODUCTION_RECURSION_LIMIT",
    "DEFAULT_PRODUCTION_SEED",
    "ProductionServicesBundle",
    "build_observation_profile",
    "build_production_services",
    "create_production_app",
    "extract_backup_dirs_from_passport",
    "resolve_default_static_dir",
]
