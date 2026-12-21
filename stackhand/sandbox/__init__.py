"""Group S — Stackhand Sandbox Control Plane package (`S01`–`S06`).

Uses PEP 562 lazy attribute loading so importing ``stackhand.sandbox`` or lightweight
submodules does not eagerly pull heavy runtime dependencies (``asyncssh``, ``fastapi``,
``stackhand.handles``, or ``stackhand.eval``).
"""

from __future__ import annotations

from importlib import import_module
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from stackhand.sandbox.api import SandboxServices, create_sandbox_app
    from stackhand.sandbox.cert_builder import CertBundle, build_self_signed_cert
    from stackhand.sandbox.engine import ALL_LIVE_RESTORE_HOSTS, LiveApplyBackend
    from stackhand.sandbox.guardrails import (
        ALLOWED_LIVE_VPS_HOSTS,
        ForbiddenHostError,
        SandboxError,
        assert_allowed_live_target,
    )
    from stackhand.sandbox.history_builder import (
        HistoryBundle,
        build_host_history_bundle,
        sync_backup_path_with_passport,
    )
    from stackhand.sandbox.jobs import (
        ApplyBackend,
        ApplyConflictError,
        ApplyResult,
        DryRunApplyBackend,
        JobManager,
    )
    from stackhand.sandbox.matrix import build_handles_matrix
    from stackhand.sandbox.models import (
        AppliedStateSnapshot,
        ApplyJobState,
        ApplyStepEvent,
        ConnectionMode,
        HandlesMatrixResponse,
        LoggerMode,
        PresetsCatalogResponse,
        SandboxDesiredState,
        SandboxStatusResponse,
        ServerSandboxConfig,
        StandId,
        ValidationResponse,
        validate_desired_state,
    )
    from stackhand.sandbox.presets import (
        build_presets_catalog,
        build_stand_defaults,
        list_stands,
    )
    from stackhand.sandbox.remote_mutator import (
        AsyncSSHCommandRunner,
        HostMutationResult,
        RemoteCommandRunner,
        RemoteExecResult,
        RemoteMutator,
    )
    from stackhand.sandbox.stackhand_sync import (
        StackhandClientModeError,
        StackhandSyncClient,
        StackhandSyncError,
    )
    from stackhand.sandbox.status import StatusChecker

# Curated top-level public facade (PEP 562 lazy-loaded on demand).
__all__ = [
    "ALLOWED_LIVE_VPS_HOSTS",
    "ALL_LIVE_RESTORE_HOSTS",
    "AppliedStateSnapshot",
    "ApplyBackend",
    "ApplyConflictError",
    "ApplyJobState",
    "ApplyResult",
    "ApplyStepEvent",
    "AsyncSSHCommandRunner",
    "CertBundle",
    "ConnectionMode",
    "DryRunApplyBackend",
    "ForbiddenHostError",
    "HandlesMatrixResponse",
    "HistoryBundle",
    "HostMutationResult",
    "JobManager",
    "LiveApplyBackend",
    "LoggerMode",
    "PresetsCatalogResponse",
    "RemoteCommandRunner",
    "RemoteExecResult",
    "RemoteMutator",
    "SandboxDesiredState",
    "SandboxError",
    "SandboxServices",
    "SandboxStatusResponse",
    "ServerSandboxConfig",
    "StackhandClientModeError",
    "StackhandSyncClient",
    "StackhandSyncError",
    "StandId",
    "StatusChecker",
    "ValidationResponse",
    "assert_allowed_live_target",
    "build_handles_matrix",
    "build_host_history_bundle",
    "build_presets_catalog",
    "build_self_signed_cert",
    "build_stand_defaults",
    "create_sandbox_app",
    "list_stands",
    "sync_backup_path_with_passport",
    "validate_desired_state",
]

# Full lazy symbol map (curated facade + backwards-compatible legacy top-level exports).
_SUBMODULE_EXPORTS: dict[str, tuple[str, ...]] = {
    "stackhand.sandbox.api": ("SandboxServices", "create_sandbox_app"),
    "stackhand.sandbox.cert_builder": ("CertBundle", "build_self_signed_cert"),
    "stackhand.sandbox.engine": ("ALL_LIVE_RESTORE_HOSTS", "LiveApplyBackend"),
    "stackhand.sandbox.guardrails": (
        "ALLOWED_LIVE_VPS_HOSTS",
        "DEFAULT_BASTION_IPS",
        "FORBIDDEN_MUTABLE_HOSTS",
        "PROTECTED_SSH_ACCOUNTS",
        "ForbiddenHostError",
        "SandboxError",
        "assert_allowed_live_target",
        "collect_forbidden_ips",
    ),
    "stackhand.sandbox.history_builder": (
        "HistoryBundle",
        "build_host_history_bundle",
        "sync_backup_path_with_passport",
    ),
    "stackhand.sandbox.jobs": (
        "ApplyBackend",
        "ApplyConflictError",
        "ApplyResult",
        "DryRunApplyBackend",
        "JobManager",
        "StepCallback",
    ),
    "stackhand.sandbox.matrix": ("build_handles_matrix",),
    "stackhand.sandbox.models": (
        "PROTECTED_SSH_USERS",
        "VALID_CAFE_COUNTS",
        "AppliedStateSnapshot",
        "ApplyJobState",
        "ApplyStepEvent",
        "ConnectionMode",
        "DockerHistoryState",
        "DockerLiveState",
        "HandleMatrixEntry",
        "HandlesMatrixResponse",
        "HistoryStateConfig",
        "HostHistoryState",
        "HostKind",
        "HostLiveState",
        "KeysStatusInfo",
        "LiveStateConfig",
        "LoggerMode",
        "OllamaStatusInfo",
        "OnboardingHint",
        "PresetCategory",
        "PresetsCatalogResponse",
        "RestoreStandIRequest",
        "SandboxDesiredState",
        "SandboxErrorResponse",
        "SandboxStatusResponse",
        "ServerCapabilities",
        "ServerIncidentPreset",
        "ServerPassportConfig",
        "ServerSandboxConfig",
        "SshAccessLiveState",
        "StackhandStatusInfo",
        "StandDemoPreset",
        "StandId",
        "StandsListResponse",
        "StandSummary",
        "UnsupportedLiveState",
        "ValidationIssue",
        "ValidationResponse",
        "WebHistoryState",
        "WebLiveState",
        "validate_desired_state",
    ),
    "stackhand.sandbox.presets": (
        "apply_server_incident_preset",
        "build_presets_catalog",
        "build_server_incident_presets",
        "build_stand_defaults",
        "build_stand_demo_presets",
        "list_stands",
        "server_matches_preset_capabilities",
    ),
    "stackhand.sandbox.remote_mutator": (
        "AsyncSSHCommandRunner",
        "HostMutationResult",
        "RemoteCommandRunner",
        "RemoteExecResult",
        "RemoteMutator",
        "build_host_mutation_payload",
        "render_load_worker_script",
        "render_nginx_site_config",
        "render_remote_mutator_script",
        "render_restore_stand_i_script",
        "render_sshd_dropin",
    ),
    "stackhand.sandbox.stackhand_sync": (
        "CLIENT_MODE_DIAGNOSTIC",
        "QuiesceOutcome",
        "StackhandClientModeError",
        "StackhandSyncClient",
        "StackhandSyncError",
        "SyncOutcome",
    ),
    "stackhand.sandbox.status": ("StatusChecker",),
}

_EXPORT_TO_MODULE: dict[str, str] = {
    symbol: module_name
    for module_name, symbols in _SUBMODULE_EXPORTS.items()
    for symbol in symbols
}


def __getattr__(name: str) -> Any:
    module_name = _EXPORT_TO_MODULE.get(name)
    if module_name is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    value = getattr(import_module(module_name), name)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted(set(globals()) | set(__all__))
