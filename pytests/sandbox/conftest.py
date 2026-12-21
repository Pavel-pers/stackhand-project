"""Pytest configuration and shared fixtures/re-exports for Group S (`pytests/sandbox/`)."""

from __future__ import annotations

import pytest

from pytests.sandbox._fakes import (
    GatedApplyBackend,
    InMemoryHostReader,
    InMemoryHostSession,
    RecordingSSHRunner,
    forbidden_host_tokens,
    parse_sse_frames,
)


@pytest.fixture
def forbidden_tokens() -> frozenset[str]:
    """Provide all forbidden host names and IPs (``clean-probe`` & ``bastion-svc``)."""
    return forbidden_host_tokens()


__all__ = [
    "GatedApplyBackend",
    "InMemoryHostReader",
    "InMemoryHostSession",
    "RecordingSSHRunner",
    "forbidden_host_tokens",
    "forbidden_tokens",
    "parse_sse_frames",
]
