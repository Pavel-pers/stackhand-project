"""H08 + Type A of H11/H12. Unified SFTP history reader and all 14 Type A historical handles.

Implements the complete historical observation & summary layer from:
- ``docs/canon/contracts/handles.md``
- ``docs/canon/contracts/observation-source.md``
- ``docs/canon/design/handle-implementations.md``
- ``docs/canon/design/handle-argument-errors.md``
- ``docs/canon/design/telegraf-profiles.md``
- ``docs/plans/H/H-P5.md``
"""

from __future__ import annotations

from .docker import docker_container_events, docker_container_resources
from .host_events import (
    host_auth_events,
    host_backup_files,
    host_log_errors,
    host_sched_jobs,
    host_service_events,
)
from .host_metrics import (
    host_dir_sizes,
    host_load_peaks,
    host_load_profile,
    host_process_top,
    host_volumes_usage,
)
from .reader import LoadedSource, SourceParseIssue, load_source_observations
from .web import web_errors, web_probes

__all__ = [
    "LoadedSource",
    "SourceParseIssue",
    "docker_container_events",
    "docker_container_resources",
    "host_auth_events",
    "host_backup_files",
    "host_dir_sizes",
    "host_load_peaks",
    "host_load_profile",
    "host_log_errors",
    "host_process_top",
    "host_sched_jobs",
    "host_service_events",
    "host_volumes_usage",
    "load_source_observations",
    "web_errors",
    "web_probes",
]
