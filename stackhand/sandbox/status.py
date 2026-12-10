"""S03. Async read-only status probes for Stackhand (:8000), Ollama (:11434), and local SSH keys."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

from stackhand.app.journal import scrub_secret_text
from stackhand.eval.stand_provision import (
    DEFAULT_EVAL_SEED_KEY_PATH,
    DEFAULT_EVALBOT_KEY_PATH,
    DEFAULT_KNOWN_HOSTS_PATH,
)
from stackhand.inference.profiles import BUILD_PROFILES
from stackhand.sandbox.models import (
    KeysStatusInfo,
    OllamaRunningModel,
    OllamaStatusInfo,
    SandboxStatusResponse,
    StackhandStatusInfo,
)

DEFAULT_STACKHAND_URL = "http://127.0.0.1:8000"
DEFAULT_OLLAMA_URL = "http://127.0.0.1:11434"


def _utc_now_iso() -> str:
    return datetime.now(tz=UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _safe_json(resp: httpx.Response) -> Any:
    try:
        return resp.json()
    except ValueError:
        return None


class StatusChecker:
    """Async read-only status checker for Stackhand, Ollama, and local stand key presence."""

    def __init__(
        self,
        *,
        stackhand_url: str = DEFAULT_STACKHAND_URL,
        ollama_url: str = DEFAULT_OLLAMA_URL,
        evalbot_key_path: Path | str = DEFAULT_EVALBOT_KEY_PATH,
        eval_seed_key_path: Path | str = DEFAULT_EVAL_SEED_KEY_PATH,
        known_hosts_path: Path | str = DEFAULT_KNOWN_HOSTS_PATH,
        dry_run: bool = True,
        timeout_s: float = 2.5,
        http_client: httpx.AsyncClient | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.stackhand_url = stackhand_url.rstrip("/")
        self.ollama_url = ollama_url.rstrip("/")
        self.evalbot_key_path = Path(evalbot_key_path)
        self.eval_seed_key_path = Path(eval_seed_key_path)
        self.known_hosts_path = Path(known_hosts_path)
        self.dry_run = dry_run
        self.timeout_s = timeout_s
        self._http_client = http_client
        self._transport = transport

    def check_keys(self) -> KeysStatusInfo:
        """Check local key file presence via ``is_file()`` ONLY (never reads or exposes contents)."""
        return KeysStatusInfo(
            evalbot_key_present=self.evalbot_key_path.is_file(),
            eval_seed_key_present=self.eval_seed_key_path.is_file(),
            known_hosts_present=self.known_hosts_path.is_file(),
            keys_dir_hint="infra/keys",
        )

    async def check_stackhand(self, client: httpx.AsyncClient) -> StackhandStatusInfo:
        """Probe Stackhand (:8000) to classify eval_ready / protected_install / client_mode / offline."""
        status_url = f"{self.stackhand_url}/internal/sandbox/status"
        try:
            resp = await client.get(status_url, timeout=self.timeout_s)
        except httpx.HTTPError as exc:
            detail = scrub_secret_text(type(exc).__name__)
            return StackhandStatusInfo(
                state="offline",
                url=self.stackhand_url,
                can_reset=False,
                diagnostic=(
                    f"Stackhand недоступен ({detail}); при применении доступен прямой SQLite fallback."
                ),
            )

        if resp.status_code == 200:
            payload = _safe_json(resp)
            if not isinstance(payload, dict):
                return StackhandStatusInfo(
                    state="offline",
                    url=self.stackhand_url,
                    can_reset=False,
                    diagnostic="Некорректный JSON от /internal/sandbox/status.",
                )
            env = str(payload.get("env") or "eval")
            active_sid = payload.get("active_session_id")
            active_session_id = str(active_sid) if active_sid is not None else None
            protected = bool(payload.get("protected_install", False))
            raw_count = payload.get("server_count")
            server_count = int(raw_count) if isinstance(raw_count, int) and not isinstance(raw_count, bool) else None
            if protected:
                return StackhandStatusInfo(
                    state="protected_install",
                    url=self.stackhand_url,
                    env=env,
                    active_session_id=active_session_id,
                    protected_install=True,
                    server_count=server_count,
                    can_reset=False,
                    diagnostic=(
                        "В Stackhand идёт защищённая фаза установки тулкита; "
                        "сброс и применение временно заблокированы (409)."
                    ),
                )
            return StackhandStatusInfo(
                state="eval_ready",
                url=self.stackhand_url,
                env=env,
                active_session_id=active_session_id,
                protected_install=False,
                server_count=server_count,
                can_reset=True,
                diagnostic="Stackhand запущен в режиме --env eval и готов к синхронному сбросу.",
            )

        if resp.status_code == 404:
            servers_url = f"{self.stackhand_url}/servers"
            try:
                srv_resp = await client.get(servers_url, timeout=self.timeout_s)
            except httpx.HTTPError:
                return StackhandStatusInfo(
                    state="offline",
                    url=self.stackhand_url,
                    can_reset=False,
                    diagnostic="Stackhand перестал отвечать при проверке /servers.",
                )
            if srv_resp.status_code == 200:
                srv_payload = _safe_json(srv_resp)
                client_server_count: int | None = None
                if isinstance(srv_payload, list):
                    client_server_count = len(srv_payload)
                elif isinstance(srv_payload, dict) and isinstance(srv_payload.get("servers"), list):
                    client_server_count = len(srv_payload["servers"])
                return StackhandStatusInfo(
                    state="client_mode",
                    url=self.stackhand_url,
                    env="client",
                    protected_install=False,
                    server_count=client_server_count,
                    can_reset=False,
                    diagnostic=(
                        "Stackhand запущен в --env client (или без маршрутов U-P10); "
                        "сброс недоступен — перезапустите с --env eval."
                    ),
                )
            return StackhandStatusInfo(
                state="offline",
                url=self.stackhand_url,
                can_reset=False,
                diagnostic=f"Неожиданный ответ Stackhand: HTTP {srv_resp.status_code} на /servers.",
            )

        return StackhandStatusInfo(
            state="offline",
            url=self.stackhand_url,
            can_reset=False,
            diagnostic=f"Неожиданный ответ Stackhand: HTTP {resp.status_code} на /internal/sandbox/status.",
        )

    async def check_ollama(self, client: httpx.AsyncClient) -> OllamaStatusInfo:
        """Probe Ollama (/api/tags and /api/ps) and include configured inference profile names."""
        configured_profiles = [
            f"{profile.candidate_id} ({profile.model_tag})" for profile in BUILD_PROFILES.values()
        ]
        tags_url = f"{self.ollama_url}/api/tags"
        ps_url = f"{self.ollama_url}/api/ps"

        try:
            tags_resp, ps_resp = await asyncio.gather(
                client.get(tags_url, timeout=self.timeout_s),
                client.get(ps_url, timeout=self.timeout_s),
            )
        except httpx.HTTPError as exc:
            detail = scrub_secret_text(type(exc).__name__)
            return OllamaStatusInfo(
                reachable=False,
                url=self.ollama_url,
                available_models=[],
                running_models=[],
                configured_profiles=configured_profiles,
                diagnostic=f"Ollama недоступна ({detail}).",
            )

        if tags_resp.status_code != 200:
            return OllamaStatusInfo(
                reachable=False,
                url=self.ollama_url,
                available_models=[],
                running_models=[],
                configured_profiles=configured_profiles,
                diagnostic=f"Ollama вернула HTTP {tags_resp.status_code} на /api/tags.",
            )

        available_models: list[str] = []
        tags_payload = _safe_json(tags_resp)
        if isinstance(tags_payload, dict) and isinstance(tags_payload.get("models"), list):
            for entry in tags_payload["models"]:
                if isinstance(entry, dict) and isinstance(entry.get("name"), str):
                    available_models.append(entry["name"])

        running_models: list[OllamaRunningModel] = []
        if ps_resp.status_code == 200:
            ps_payload = _safe_json(ps_resp)
            if isinstance(ps_payload, dict) and isinstance(ps_payload.get("models"), list):
                for entry in ps_payload["models"]:
                    if isinstance(entry, dict) and isinstance(entry.get("name"), str):
                        raw_vram = entry.get("size_vram")
                        vram = (
                            int(raw_vram)
                            if isinstance(raw_vram, int)
                            and not isinstance(raw_vram, bool)
                            and raw_vram >= 0
                            else None
                        )
                        running_models.append(
                            OllamaRunningModel(name=entry["name"], size_vram_bytes=vram)
                        )

        diag = (
            f"Ollama доступна: моделей в хранилище {len(available_models)}, "
            f"загружено в память {len(running_models)}."
        )
        return OllamaStatusInfo(
            reachable=True,
            url=self.ollama_url,
            available_models=available_models,
            running_models=running_models,
            configured_profiles=configured_profiles,
            diagnostic=diag,
        )

    async def check_all(self) -> SandboxStatusResponse:
        """Run Stackhand, Ollama, and local key presence checks concurrently."""
        keys_info = self.check_keys()
        if self._http_client is not None:
            stackhand_info, ollama_info = await asyncio.gather(
                self.check_stackhand(self._http_client),
                self.check_ollama(self._http_client),
            )
        else:
            async with httpx.AsyncClient(transport=self._transport) as client:
                stackhand_info, ollama_info = await asyncio.gather(
                    self.check_stackhand(client),
                    self.check_ollama(client),
                )

        return SandboxStatusResponse(
            checked_at=_utc_now_iso(),
            dry_run=self.dry_run,
            stackhand=stackhand_info,
            ollama=ollama_info,
            keys=keys_info,
        )


__all__ = [
    "DEFAULT_OLLAMA_URL",
    "DEFAULT_STACKHAND_URL",
    "StatusChecker",
]
