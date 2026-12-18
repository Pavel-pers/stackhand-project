"""Shared real-stack test helpers for Phase A-06 (A12: confirm -> install_toolkit -> save_server)."""

from __future__ import annotations

import asyncio
import json
import socket
from collections.abc import AsyncIterator, Callable, Mapping, Sequence
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import httpx
import uvicorn
from sqlalchemy import Engine, text

from stackhand.app.graph_adapter import InstallReceipt
from stackhand.app.install import (
    CompensationReceipt,
    InstallManifestSpec,
    RequiredSourceSpec,
)
from stackhand.app.servers import InstallIntent, TransportCredentials
from stackhand.inference import ScriptedStepInput, make_scripted_tool_reply


def build_host_only_manifest(
    *,
    manifest_version: str = "v0.4-min",
    source_v: str = "1",
) -> InstallManifestSpec:
    """Host-only manifest spec (excludes `unsupported:*` tags)."""
    return InstallManifestSpec(
        manifest_version=manifest_version,
        supported_tags=("host",),
        required_sources=(
            RequiredSourceSpec(profile="host", src="cpu", kind="periodic", v=source_v),
        ),
    )


def build_portal_web_manifest(
    *,
    manifest_version: str = "v0.4-min",
    source_v: str = "1",
) -> InstallManifestSpec:
    """Manifest for Check Rows 7-8: `portal` with dual mandatory `web_errors` inputs (`front` + `api`)."""
    return InstallManifestSpec(
        manifest_version=manifest_version,
        supported_tags=("host", "web"),
        required_sources=(
            RequiredSourceSpec(profile="host", src="cpu", kind="periodic", v=source_v),
            RequiredSourceSpec(
                profile="web",
                src="web_errors",
                kind="event",
                v=source_v,
                site="portal",
                input="front",
            ),
            RequiredSourceSpec(
                profile="web",
                src="web_errors",
                kind="event",
                v=source_v,
                site="portal",
                input="api",
            ),
            RequiredSourceSpec(
                profile="web",
                src="web_probes",
                kind="periodic",
                v=source_v,
                site="portal",
            ),
        ),
    )


def ready_records_for(
    spec: InstallManifestSpec,
    *,
    observed: str = "2026-12-08T09:00:00+03:00",
    new_write: bool = True,
) -> tuple[dict[str, Any], ...]:
    """Build valid `records` evidence matching every `RequiredSourceSpec` in `spec`."""
    records: list[dict[str, Any]] = []
    for req in spec.required_sources:
        item: dict[str, Any] = {
            "profile": req.profile,
            "src": req.src,
            "kind": req.kind,
            "v": req.v,
            "observed": observed,
            "new_write": new_write,
        }
        if req.site is not None:
            item["site"] = req.site
        if req.target is not None:
            item["target"] = req.target
        if req.input is not None:
            item["input"] = req.input
        records.append(item)
    return tuple(records)


class PlainNonReconcilableInstaller:
    """H13 test double implementing ONLY `ToolkitInstaller` (no `reconcile_install`)."""

    def __init__(
        self,
        *,
        install_receipt_factory: Callable[[InstallIntent], InstallReceipt],
        compensation_outcome: str = "cleaned",
        compensation_residual: tuple[str, ...] = (),
    ) -> None:
        self._install_receipt_factory = install_receipt_factory
        self._compensation_outcome = compensation_outcome
        self._compensation_residual = compensation_residual
        self.install_calls: list[tuple[str, str]] = []
        self.compensate_calls: list[tuple[str, str]] = []
        self.recorded_intents: list[InstallIntent] = []

    async def install(
        self,
        *,
        intent: InstallIntent,
        credentials: TransportCredentials,
    ) -> InstallReceipt:
        _ = credentials
        self.install_calls.append((intent.operation_id, intent.server_id))
        self.recorded_intents.append(intent)
        return self._install_receipt_factory(intent)

    async def compensate(
        self,
        *,
        intent: InstallIntent,
        credentials: TransportCredentials,
    ) -> tuple[str, tuple[str, ...]]:
        _ = credentials
        self.compensate_calls.append((intent.operation_id, intent.server_id))
        return (self._compensation_outcome, self._compensation_residual)


class ScriptedReconcilableInstaller:
    """Deterministic H13 `ReconcilableToolkitInstaller` double with barriers, faults & counters."""

    def __init__(
        self,
        *,
        manifest_spec: InstallManifestSpec | None = None,
        install_receipt: InstallReceipt | None = None,
        install_receipt_factory: Callable[[InstallIntent], InstallReceipt] | None = None,
        install_raise: Exception | None = None,
        install_sleep_s: float = 0.0,
        install_started: asyncio.Event | None = None,
        install_release: asyncio.Event | None = None,
        reconcile_receipt: InstallReceipt | None = None,
        reconcile_receipt_factory: Callable[[InstallIntent], InstallReceipt] | None = None,
        reconcile_raise: Exception | None = None,
        reconcile_sleep_s: float = 0.0,
        compensation_receipt: CompensationReceipt | None = None,
        compensate_sleep_s: float = 0.0,
        observed: str = "2026-12-08T09:00:00+03:00",
    ) -> None:
        self.manifest_spec = manifest_spec
        self.install_receipt = install_receipt
        self.install_receipt_factory = install_receipt_factory
        self.install_raise = install_raise
        self.install_sleep_s = install_sleep_s
        self.install_started = install_started
        self.install_release = install_release
        self.reconcile_receipt = reconcile_receipt
        self.reconcile_receipt_factory = reconcile_receipt_factory
        self.reconcile_raise = reconcile_raise
        self.reconcile_sleep_s = reconcile_sleep_s
        self.compensation_receipt = compensation_receipt or CompensationReceipt(
            outcome="cleaned",
            residual=(),
        )
        self.compensate_sleep_s = compensate_sleep_s
        self.observed = observed
        self.install_calls: list[tuple[str, str]] = []
        self.reconcile_calls: list[tuple[str, str]] = []
        self.compensate_calls: list[tuple[str, str]] = []
        self.recorded_intents: list[InstallIntent] = []

    async def install(
        self,
        *,
        intent: InstallIntent,
        credentials: TransportCredentials,
    ) -> InstallReceipt:
        _ = credentials
        self.install_calls.append((intent.operation_id, intent.server_id))
        self.recorded_intents.append(intent)
        if self.install_started is not None:
            self.install_started.set()
        if self.install_release is not None:
            await self.install_release.wait()
        if self.install_sleep_s > 0:
            await asyncio.sleep(self.install_sleep_s)
        if self.install_raise is not None:
            raise self.install_raise
        if self.install_receipt_factory is not None:
            return self.install_receipt_factory(intent)
        if self.install_receipt is not None:
            return self.install_receipt
        spec = self._spec_for_intent(intent)
        return InstallReceipt(
            operation_id=intent.operation_id,
            server_id=intent.server_id,
            outcome="ready",
            records=ready_records_for(spec, observed=self.observed),
            applied=("write_config", "start_service", "verify_ready"),
            residual=(),
        )

    async def reconcile_install(
        self,
        *,
        intent: InstallIntent,
        credentials: TransportCredentials,
    ) -> InstallReceipt:
        _ = credentials
        self.reconcile_calls.append((intent.operation_id, intent.server_id))
        if self.reconcile_sleep_s > 0:
            await asyncio.sleep(self.reconcile_sleep_s)
        if self.reconcile_raise is not None:
            raise self.reconcile_raise
        if self.reconcile_receipt_factory is not None:
            return self.reconcile_receipt_factory(intent)
        if self.reconcile_receipt is not None:
            return self.reconcile_receipt
        return InstallReceipt(
            operation_id=intent.operation_id,
            server_id=intent.server_id,
            outcome="unknown",
            failure_step="reconcile_unconfirmed",
        )

    async def compensate_install(
        self,
        *,
        intent: InstallIntent,
        credentials: TransportCredentials,
    ) -> CompensationReceipt:
        _ = credentials
        self.compensate_calls.append((intent.operation_id, intent.server_id))
        if self.compensate_sleep_s > 0:
            await asyncio.sleep(self.compensate_sleep_s)
        return self.compensation_receipt

    async def compensate(
        self,
        *,
        intent: InstallIntent,
        credentials: TransportCredentials,
    ) -> tuple[str, tuple[str, ...]]:
        res = await self.compensate_install(intent=intent, credentials=credentials)
        return (res.outcome, res.residual)

    def _spec_for_intent(self, intent: InstallIntent) -> InstallManifestSpec:
        if self.manifest_spec is not None:
            return self.manifest_spec
        if intent.install_spec is not None:
            return InstallManifestSpec.from_install_spec_dict(
                intent.install_spec,
                fallback_manifest_version=intent.manifest_version,
            )
        return build_host_only_manifest(
            manifest_version=intent.manifest_version,
            source_v=intent.manifest_version,
        )


def make_three_revision_steps(
    *,
    tags: Sequence[str] = ("host", "unsupported:db"),
    rev1_name: str = "Сервер Кафе 18",
    rev1_desc: str = "Кассовый сервер кафе на Тверской, 18",
    rev2_name: str = "Касса Тверская 18",
    rev2_desc: str = "Кассовый сервер кафе на Тверской, 18",
    rev3_name: str = "Касса Тверская 18",
    rev3_desc: str = "Основной кассовый сервер кафе на Тверской, 18 с PostgreSQL",
) -> list[ScriptedStepInput]:
    """I06 script: inspector (`os_packages`, `submit`) -> curator (3 card revisions after 2 remarks)."""
    tags_list = list(tags)
    tags_full: dict[str, str] = {
        "host": "Ubuntu 22.04 x86_64, 2 vCPU, 8 ГБ RAM, systemd.",
    }
    tags_short: dict[str, str] = {
        "host": "Базовый мониторинг Linux-сервера.",
    }
    if "web" in tags_list:
        tags_full["web"] = "nginx обслуживает сайт portal с журналами front и api."
        tags_short["web"] = "Веб-сервер nginx для сайта portal."
    if "docker" in tags_list:
        tags_full["docker"] = "Docker Engine обслуживает контейнеры приложения."
        tags_short["docker"] = "Контейнеры Docker на сервере."
    if "unsupported:db" in tags_list:
        tags_full["unsupported:db"] = "Установлена PostgreSQL 15 (вне минимума)."
        tags_short["unsupported:db"] = "PostgreSQL 15 без логгеров СУБД."
    if "unsupported:1c" in tags_list:
        tags_full["unsupported:1c"] = "Обнаружена платформа 1С (вне минимума)."
        tags_short["unsupported:1c"] = "Платформа 1С без логгеров 1С."

    return [
        make_scripted_tool_reply(
            "insp.os_packages",
            {},
            call_id="a06-insp-pkg",
            thinking="Проверяю пакеты на сервере.",
        ),
        make_scripted_tool_reply(
            "submit",
            {
                "full-desc": "Кассовый Linux-сервер кафе на Тверской, 18 с PostgreSQL 15.",
                "tags": tags_list,
                "tags-full-desc": tags_full,
            },
            call_id="a06-insp-submit",
            thinking="Сдаю артефакт куратору.",
        ),
        make_scripted_tool_reply(
            "confirmation",
            {
                "server-name": rev1_name,
                "short-desc": rev1_desc,
                "tags-short-desc": tags_short,
            },
            call_id="a06-cur-c1",
            thinking="Первая редакция карточки.",
        ),
        make_scripted_tool_reply(
            "confirmation",
            {
                "server-name": rev2_name,
                "short-desc": rev2_desc,
                "tags-short-desc": tags_short,
            },
            call_id="a06-cur-c2",
            thinking="Вторая редакция после замечания к имени.",
        ),
        make_scripted_tool_reply(
            "confirmation",
            {
                "server-name": rev3_name,
                "short-desc": rev3_desc,
                "tags-short-desc": tags_short,
            },
            call_id="a06-cur-c3",
            thinking="Третья редакция с обеими правками.",
        ),
    ]


def make_single_card_steps(
    *,
    tags: Sequence[str] = ("host",),
    server_name: str = "Портал Веб 01",
    short_desc: str = "Веб-сервер портала компании",
    full_desc: str = "Ubuntu 22.04 LTS с обслуживаемыми компонентами.",
    tags_short_desc: Mapping[str, str] | None = None,
    tags_full_desc: Mapping[str, str] | None = None,
) -> list[ScriptedStepInput]:
    """I06 script: inspector (`os_packages`, `submit`) -> curator (single card revision)."""
    tags_list = list(tags)
    default_full = {
        tag: f"Полное описание тега {tag} по итогам осмотра." for tag in tags_list
    }
    default_short = {
        tag: f"Краткое описание тега {tag}." for tag in tags_list
    }
    return [
        make_scripted_tool_reply(
            "insp.os_packages",
            {},
            call_id="a06-q-pkg",
            thinking="Осматриваю пакеты.",
        ),
        make_scripted_tool_reply(
            "submit",
            {
                "full-desc": full_desc,
                "tags": tags_list,
                "tags-full-desc": dict(tags_full_desc or default_full),
            },
            call_id="a06-q-sub",
            thinking="Передаю артефакт.",
        ),
        make_scripted_tool_reply(
            "confirmation",
            {
                "server-name": server_name,
                "short-desc": short_desc,
                "tags-short-desc": dict(tags_short_desc or default_short),
            },
            call_id="a06-q-c1",
            thinking="Показываю карточку.",
        ),
    ]


@asynccontextmanager
async def run_live_uvicorn(app: Any) -> AsyncIterator[str]:
    """Run FastAPI `app` on an ephemeral localhost TCP port for real SSE disconnect tests."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind(("127.0.0.1", 0))
    sock.listen(64)
    sock.setblocking(False)
    port = int(sock.getsockname()[1])

    config = uvicorn.Config(
        app,
        host="127.0.0.1",
        port=port,
        log_level="warning",
        access_log=False,
    )
    server = uvicorn.Server(config)
    serve_task = asyncio.create_task(server.serve(sockets=[sock]))

    try:
        for _ in range(100):
            if server.started:
                break
            await asyncio.sleep(0.02)
        assert server.started, "Uvicorn test server failed to start."
        yield f"http://127.0.0.1:{port}"
    finally:
        server.should_exit = True
        await asyncio.wait_for(serve_task, timeout=5.0)
        sock.close()


async def iter_sse_frames(response: httpx.Response) -> AsyncIterator[dict[str, Any]]:
    """Yield parsed SSE frames `{id, event, data}` from an `httpx` streaming response."""
    event_id: str | None = None
    event_name: str | None = None
    data_lines: list[str] = []

    async for raw_line in response.aiter_lines():
        line = raw_line.rstrip("\r")
        if line == "":
            if data_lines:
                yield {
                    "id": int(event_id) if event_id is not None else None,
                    "event": event_name,
                    "data": json.loads("\n".join(data_lines)),
                }
            event_id = None
            event_name = None
            data_lines = []
            continue
        if line.startswith(":"):
            continue
        if line.startswith("id:"):
            event_id = line[3:].strip()
        elif line.startswith("event:"):
            event_name = line[6:].strip()
        elif line.startswith("data:"):
            data_lines.append(line[5:].lstrip(" "))


async def wait_for_http_snapshot(
    http: httpx.AsyncClient,
    session_id: str,
    predicate: Callable[[dict[str, Any]], bool],
    *,
    timeout_s: float = 5.0,
) -> dict[str, Any]:
    """Poll `GET /sessions/{sid}` until `predicate(snapshot)` becomes True."""
    deadline = asyncio.get_running_loop().time() + timeout_s
    last: dict[str, Any] = {}
    while asyncio.get_running_loop().time() < deadline:
        resp = await http.get(f"/sessions/{session_id}")
        assert resp.status_code == 200, resp.text
        last = resp.json()
        if predicate(last):
            return last
        await asyncio.sleep(0.02)
    raise AssertionError(f"Snapshot timed out waiting for predicate; last={last!r}")


def assert_no_ssh_key_in_observability(
    raw_key: str,
    *,
    engine: Engine | None = None,
    checkpoint_values: Any = None,
    texts: Sequence[str] = (),
    log_file: Path | None = None,
) -> None:
    """Assert private SSH key never leaks into journal, checkpoint, HTTP/SSE texts, or JSON log."""
    markers = [raw_key]
    for line in raw_key.splitlines():
        stripped = line.strip()
        if len(stripped) >= 12 and not stripped.startswith("-----"):
            markers.append(stripped)

    def _check(blob: str, where: str) -> None:
        for marker in markers:
            assert marker not in blob, f"SSH key material leaked into {where}!"

    for idx, txt in enumerate(texts):
        _check(txt, f"texts[{idx}]")

    if checkpoint_values is not None:
        _check(json.dumps(checkpoint_values, ensure_ascii=False, default=str), "checkpoint_values")

    if log_file is not None and log_file.exists():
        _check(log_file.read_text(encoding="utf-8"), f"log_file:{log_file}")

    if engine is not None:
        with engine.connect() as conn:
            for row in conn.execute(text("SELECT kind, payload FROM journal_events")).fetchall():
                _check(f"{row[0]}:{row[1]}", "sqlite.journal_events")
            for row in conn.execute(text("SELECT * FROM model_dispatch_validations")).fetchall():
                _check(str(tuple(row)), "sqlite.model_dispatch_validations")


def resolve_session_install_operation_id(
    journal: Any,
    session_id: str,
    *,
    admission_op_id: str,
    fallback_install_op_id: str | None = None,
) -> str:
    """Resolve the session's actual install ``operation_id`` and verify O-01-T02 separation if present.

    Compatible BOTH before U-P13 merges (``SessionManager`` passes ``operation_id=admission.operation_id``
    without ``preflight_operation_id``) AND after U-P13 merges (``SessionManager`` mints a distinct
    ``op-install-...`` and passes ``preflight_operation_id=admission.operation_id``).
    """
    add_steps = journal.list_events(scope_kind="session", scope_id=session_id, kind="add.step")
    step_op_ids = [
        ev.operation_id
        for ev in add_steps
        if isinstance(ev.operation_id, str) and ev.operation_id.strip()
    ]
    if step_op_ids:
        assert len(set(step_op_ids)) == 1, f"Inconsistent add.step operation_ids: {step_op_ids!r}"
        install_op_id = step_op_ids[0]
    elif fallback_install_op_id is not None:
        install_op_id = fallback_install_op_id
    else:
        reqs = journal.list_request_records(session_id=session_id)
        assert reqs and isinstance(reqs[0].operation_id, str) and reqs[0].operation_id.strip()
        install_op_id = reqs[0].operation_id

    preflight_ops = {
        ev.payload.get("preflight_operation_id")
        for ev in add_steps
        if ev.payload.get("preflight_operation_id") is not None
    }
    if preflight_ops:
        assert preflight_ops == {admission_op_id}
        assert install_op_id != admission_op_id
    return install_op_id


__all__ = [
    "PlainNonReconcilableInstaller",
    "ScriptedReconcilableInstaller",
    "assert_no_ssh_key_in_observability",
    "build_host_only_manifest",
    "build_portal_web_manifest",
    "iter_sse_frames",
    "make_single_card_steps",
    "make_three_revision_steps",
    "ready_records_for",
    "resolve_session_install_operation_id",
    "run_live_uvicorn",
    "wait_for_http_snapshot",
]
