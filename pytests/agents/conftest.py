"""Offline network safety guard for Group A pytest suite (AG-12).

Fails any offline test (not marked with ``@pytest.mark.live``) that attempts to instantiate an
unmocked ``OllamaAttempt`` against a live HTTP transport. Unit tests supplying a fake/mock
``httpx`` transport (e.g. ``httpx.MockTransport``) or an explicit ``client=`` remain allowed.
"""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from stackhand.inference.client import DEFAULT_BASE_URL, OllamaAttempt

_ORIG_OLLAMA_ATTEMPT_INIT = OllamaAttempt.__init__


@pytest.fixture(autouse=True)
def _guard_offline_ollama_attempt(
    request: pytest.FixtureRequest,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Fail offline agents tests if unmocked ``OllamaAttempt`` is instantiated without ``@pytest.mark.live``."""
    if request.node.get_closest_marker("live") is not None:
        return

    def _guarded_init(self: OllamaAttempt, *args: Any, **kwargs: Any) -> None:
        transport = kwargs.get("transport")
        client = kwargs.get("client")
        has_mock_transport = transport is not None and not isinstance(
            transport, httpx.AsyncHTTPTransport
        )
        if has_mock_transport or client is not None:
            _ORIG_OLLAMA_ATTEMPT_INIT(self, *args, **kwargs)
            return

        base_url = kwargs.get("base_url", DEFAULT_BASE_URL)
        pytest.fail(
            "Offline test attempted to instantiate unmocked OllamaAttempt "
            f"(base_url={base_url!r}) without @pytest.mark.live. "
            "Pass a mocked httpx transport (e.g. httpx.MockTransport) for offline unit tests "
            "or mark the test with @pytest.mark.live."
        )

    monkeypatch.setattr(OllamaAttempt, "__init__", _guarded_init)
