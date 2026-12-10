"""Phase I-5 live Ollama 0.40.21 stand verification and I10 long-context runner (I04/I05, I09, I10).

Provides:
- Reproducible stand verification for both pinned Q8_0 candidates (`qwen38-27b`, `qwen36-35b-a3b`)
  executed sequentially (`batch=1`, one active model at a time).
- Exact `/api/version`, `/api/tags`, `/api/show`, `/api/ps`, GGUF size/SHA-256, Modelfile SHA-256,
  named `think="low"`, native Russian local-agent tool chain, all 4 orchestrator thinking-marker
  retention cases (`ModelInput` -> wire HTTP JSON -> server `_debug_info.rendered_template`),
  `short` & `57344` render + separate real-generation `prompt_eval_count` calibration, and
  `57345` local preflight refusal verification (`NotSent("context_overflow", 57345, 0)`).
- I10 long-context measurement on compatible builds using real `stackhand.agents` context assembly,
  real `stackhand.handles` schemas and `Observation.bounded`, canon Russian prompts, SQLite
  `JournalStore`, and U12 `build_stand_config` + `TelemetryRecorder` OTel trace linkage.
- CLI entrypoint (`python -m stackhand.inference.stand_check`) writing secret-scrubbed JSON and
  Markdown protocols to `models/inference/stand_reports/`.
"""

from __future__ import annotations

import argparse
import asyncio
import copy
import difflib
import importlib.metadata
import json
import platform
import re
import sys
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal
from uuid import uuid4

import httpx

from stackhand.agents import (
    AddGraphState,
    DeliveredReplyEvent,
    ExecutedActionEvent,
    InstructionTemplate,
    JournalStoreDispatchSink,
    LocalAgentRunState,
    OrchestratorServerProjection,
    RejectedAttemptEvent,
    RoleName,
    TurnMetadata,
    WaitResolutionEvent,
    WorkGraphState,
    apply_wait_resolution,
    assemble_curator_input,
    assemble_inspector_input,
    assemble_local_agent_input,
    assemble_orchestrator_input,
    dispatch_turn,
)
from stackhand.agents.context import REJECTED_ACTION_MARKER
from stackhand.app.config import (
    DEFAULT_OLLAMA_BASE_URL,
    DEFAULT_PHOENIX_OTLP_ENDPOINT,
    AppRuntimeConfig,
    build_stand_config,
)
from stackhand.app.db import create_schema, create_sqlite_engine
from stackhand.app.journal import JournalStore, assert_no_secrets
from stackhand.app.telemetry import TelemetryRecorder
from stackhand.handles import (
    INSPECTOR_CHECKLIST,
    Observation,
    Window,
    available,
    excerpt_entry,
)
from stackhand.inference.client import OllamaAttempt
from stackhand.inference.codec import prepare_request
from stackhand.inference.context import (
    ContextBudgetGate,
    ControlInputCase,
    build_calibration_cases,
    build_exact_token_control_input,
    build_short_control_input,
)
from stackhand.inference.profiles import (
    BUILD_PROFILES,
    BuildProfile,
    CandidateId,
    RunBuildIdentity,
    default_repo_root,
    get_build_profile,
    hash_prompt_instruction,
    parse_modelfile,
    sha256_bytes,
)
from stackhand.inference.renderer import (
    QWEN38_LOW_REASONING_INSTRUCTIONS,
    render_prepared_request,
)
from stackhand.inference.turn import (
    JournalStoreTurnObserver,
    SessionCallBudget,
    TurnContext,
    TurnRunner,
)
from stackhand.inference.types import (
    DEFAULT_ATTEMPT_TIMEOUT_S,
    DEFAULT_NUM_CTX,
    DEFAULT_NUM_PREDICT,
    DEFAULT_TEMPERATURE,
    DEFAULT_THINK,
    DEFAULT_TOP_K,
    DEFAULT_TOP_P,
    RAW_TOOL_CALLS_KEY,
    REASONING_CONTENT_KEY,
    Failure,
    ModelConfig,
    ModelInput,
    NotSent,
    Reply,
    extract_engine_metrics,
)

DEFAULT_STAND_REPORTS_DIR = "models/inference/stand_reports"
LOCAL_AGENT_FIRST_TURN_ORIENTATION: tuple[int, int] = (6_000, 20_000)
LOCAL_AGENT_WORST_CASE_ORIENTATION: tuple[int, int] = (45_000, 60_000)

CANON_PROMPT_RELPATHS: dict[RoleName, str] = {
    "orchestrator": "docs/canon/prompts/orchestrator.md",
    "local_agent": "docs/canon/prompts/local-agent.md",
    "inspector": "docs/canon/prompts/inspector.md",
    "curator": "docs/canon/prompts/curator.md",
}

_BLOB_SHA256_RE = re.compile(r"FROM\s+\S*sha256-([0-9a-f]{64})\b", re.IGNORECASE)

# Synthetic non-secret test canary embedded inside a fake private key block ONLY in raw form input
# before `project_inspector_form` strips `conn-ssh-key`. Must NEVER appear in any model input,
# wire HTTP JSON, journal record, or persisted stand report.
_SSH_KEY_CANARY_TOKEN = "STACKHAND-I5-ISOLATION-CANARY-9F2A"

# Distinct synthetic diagnostics used for orchestrator rejection retention verification.
ORCH_DIAGNOSTIC_D1 = (
    "Предыдущий ход отклонён. Действие не исполнено.\n"
    "Действие — delegate\n"
    "Поле — server-name\n"
    "Причина — ожидалась строка, получено число.\n"
    "Исправление — передай имя сервера строкой из списка текущих серверов.\n"
    'Схема аргументов — {"additionalProperties":false,"properties":{"prompt":{"type":"string"},'
    '"server-name":{"type":"string"}},"required":["server-name","prompt"],"type":"object"}\n'
    'Доступные действия — ["answer-user","ask-user","delegate","reject"]\n'
    "Сохрани цель текущей задачи и уже полученные факты. Выбери одно доступное действие. "
    "Верни только один нативный вызов без сопроводительного текста."
)

ORCH_DIAGNOSTIC_D2 = (
    "Предыдущий ход отклонён. Действие не исполнено.\n"
    "Действие — delegate\n"
    "Поле — prompt\n"
    "Причина — отсутствует обязательное поле.\n"
    "Исправление — добавь поле по схеме, используя данные текущей задачи.\n"
    'Схема аргументов — {"additionalProperties":false,"properties":{"prompt":{"type":"string"},'
    '"server-name":{"type":"string"}},"required":["server-name","prompt"],"type":"object"}\n'
    'Доступные действия — ["answer-user","ask-user","delegate","reject"]\n'
    "Сохрани цель текущей задачи и уже полученные факты. Выбери одно доступное действие. "
    "Верни только один нативный вызов без сопроводительного текста."
)


@dataclass(frozen=True)
class HostProbeResult:
    """Read-only GPU and GGUF host observation (from authorized SSH or offline test stub)."""

    gpu_name: str | None = None
    gpu_memory_used_mib: int | None = None
    gpu_memory_total_mib: int | None = None
    gguf_size_bytes: int | None = None
    gguf_sha256: str | None = None
    probe_source: str = "not_configured"
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "gpu_name": self.gpu_name,
            "gpu_memory_used_mib": self.gpu_memory_used_mib,
            "gpu_memory_total_mib": self.gpu_memory_total_mib,
            "gguf_size_bytes": self.gguf_size_bytes,
            "gguf_sha256": self.gguf_sha256,
            "probe_source": self.probe_source,
            "error": self.error,
        }


HostProbeCallable = Callable[[BuildProfile, bool], Awaitable[HostProbeResult]]


@dataclass(frozen=True)
class StandCheckConfig:
    """Configuration for executing Phase I-5 stand verification."""

    ollama_base_url: str = DEFAULT_OLLAMA_BASE_URL
    candidates: tuple[CandidateId, ...] = ("qwen38-27b", "qwen36-35b-a3b")
    seed: int = 42
    attempt_timeout_s: float = DEFAULT_ATTEMPT_TIMEOUT_S
    run_i10: bool = True
    run_i10_on_protocol_compatible: bool = False
    run_incompatible_diagnostics: bool = True
    verify_gguf_sha256_via_ssh: bool = False
    ssh_target: str | None = None
    ssh_key_path: str | None = None
    tracing_enabled: bool = True
    phoenix_otlp_endpoint: str | None = DEFAULT_PHOENIX_OTLP_ENDPOINT
    service_name: str = "stackhand-i5-stand-check"
    journal_db_path: Path | None = None
    output_dir: Path | None = None
    preserve_existing_candidates: bool = False
    repo_root: Path | None = None


@dataclass
class _CountingTransport(httpx.AsyncBaseTransport):
    """Thin HTTPX transport wrapper recording outgoing requests into a shared log."""

    inner: httpx.AsyncBaseTransport
    requests: list[tuple[str, str, int]] = field(default_factory=list)

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        body_len = len(request.content) if request.content else 0
        self.requests.append((request.method, request.url.path, body_len))
        return await self.inner.handle_async_request(request)

    async def aclose(self) -> None:
        await self.inner.aclose()


# ---------------------------------------------------------------------------
# Canon Prompts, Handle Catalog Bridge, Provenance & Version Utilities
# ---------------------------------------------------------------------------


def load_canon_role_instruction(
    role: RoleName,
    *,
    repo_root: Path | None = None,
) -> InstructionTemplate:
    """Load authentic Russian role instruction from `docs/canon/prompts/*.md` with SHA-256 hash."""
    root = repo_root if repo_root is not None else default_repo_root()
    relpath = CANON_PROMPT_RELPATHS[role]
    raw = (root / relpath).read_text(encoding="utf-8")

    # Strip the 1-paragraph file introduction before the main `# Инструкция ...` heading
    # and strip trailing `# Основания` / provenance footnotes while preserving all instructions,
    # worked examples, and counterexamples verbatim.
    lines = raw.splitlines()
    start_idx = 0
    for idx, line in enumerate(lines):
        if line.startswith("# Инструкция"):
            start_idx = idx
            break

    body_lines: list[str] = []
    for line in lines[start_idx:]:
        if line.strip() == "# Основания":
            break
        body_lines.append(line)

    # Trim trailing doc-provenance sentence present at the end of inspector.md / curator.md.
    while body_lines and not body_lines[-1].strip():
        body_lines.pop()
    if body_lines and (
        body_lines[-1].startswith("Состав обязательных чтений")
        or body_lines[-1].startswith("Публичный протокол определяет")
    ):
        body_lines.pop()
        while body_lines and not body_lines[-1].strip():
            body_lines.pop()

    text = "\n".join(body_lines).strip()
    return InstructionTemplate(
        role=role,
        text=text,
        version_hash=hash_prompt_instruction(text),
    )


def make_handle_catalog_adapter() -> Callable[[str, Sequence[str]], list[dict[str, Any]]]:
    """Build a Group A `HandleCatalogSource` callable backed by real `stackhand.handles.available`."""

    def _catalog(role: str, tags: Sequence[str]) -> list[dict[str, Any]]:
        if role == "inspector":
            handles = available("inspector")
        elif role in ("local_agent", "local"):
            handles = available("local", tags)
        else:
            return []
        return [handle.tool_schema() for handle in handles.values()]

    return _catalog


def format_inspector_checklist_text() -> str:
    """Format the canonical Russian inspector checklist from `stackhand.handles.INSPECTOR_CHECKLIST`."""
    lines: list[str] = []
    for item in INSPECTOR_CHECKLIST:
        handles_str = ", ".join(item.handles)
        lines.append(
            f"- [{item.tag_family}] {item.category}: ручки {handles_str}. {item.submit_evidence}"
        )
    return "\n".join(lines)


def extract_blob_sha256_from_modelfile(modelfile_text: str | None) -> str | None:
    """Extract lowercase 64-hex SHA-256 from an Ollama `/api/show` `FROM .../sha256-<hex>` line."""
    if not isinstance(modelfile_text, str):
        return None
    match = _BLOB_SHA256_RE.search(modelfile_text)
    return match.group(1).lower() if match else None


def collect_client_library_versions() -> dict[str, str]:
    """Collect pinned Python and client library versions for stand provenance."""
    packages = (
        "langchain-ollama",
        "langchain-core",
        "ollama",
        "httpx",
        "tokenizers",
        "pydantic",
        "sqlalchemy",
    )
    versions: dict[str, str] = {"python": platform.python_version()}
    for pkg in packages:
        try:
            versions[pkg] = importlib.metadata.version(pkg)
        except importlib.metadata.PackageNotFoundError:
            versions[pkg] = "not_installed"
    return versions


def parse_sha256sums_file(path: Path) -> dict[str, str]:
    """Parse `models/inference/SHA256SUMS` into `{filename: sha256_hex}`."""
    mapping: dict[str, str] = {}
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split(None, 1)
        if len(parts) == 2:
            mapping[parts[1].strip()] = parts[0].strip().lower()
    return mapping


# ---------------------------------------------------------------------------
# Authorized Read-Only SSH Host Probe (Live Stand Only)
# ---------------------------------------------------------------------------


async def run_ssh_host_probe(
    profile: BuildProfile,
    verify_sha256: bool,
    *,
    ssh_target: str,
    ssh_key_path: str | None = None,
) -> HostProbeResult:
    """Run read-only `nvidia-smi`, `stat`, and optional `sha256sum` on the authorized GPU host."""
    remote_parts = [
        "nvidia-smi --query-gpu=name,memory.used,memory.total --format=csv,noheader,nounits",
        f"echo '---STAT---'; stat -c '%s' {profile.gguf_target_path}",
    ]
    if verify_sha256:
        remote_parts.append(f"echo '---SHA256---'; sha256sum {profile.gguf_target_path}")
    remote_cmd = " && ".join(remote_parts)

    cmd = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=15"]
    if ssh_key_path:
        cmd.extend(["-i", str(Path(ssh_key_path).expanduser())])
    cmd.extend([ssh_target, remote_cmd])

    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout_b, stderr_b = await asyncio.wait_for(
            proc.communicate(),
            timeout=240.0 if verify_sha256 else 30.0,
        )
    except Exception as exc:  # noqa: BLE001
        return HostProbeResult(
            probe_source=f"ssh:{ssh_target}",
            error=f"{type(exc).__name__}: {exc}",
        )

    if proc.returncode != 0:
        err = stderr_b.decode("utf-8", errors="replace").strip()
        return HostProbeResult(
            probe_source=f"ssh:{ssh_target}",
            error=f"ssh exited {proc.returncode}: {err}",
        )

    out = stdout_b.decode("utf-8", errors="replace")
    gpu_name: str | None = None
    gpu_used: int | None = None
    gpu_total: int | None = None
    gguf_size: int | None = None
    gguf_sha256: str | None = None

    section = "gpu"
    for raw_line in out.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if line == "---STAT---":
            section = "stat"
            continue
        if line == "---SHA256---":
            section = "sha256"
            continue
        if section == "gpu" and gpu_name is None:
            cols = [c.strip() for c in line.split(",")]
            if len(cols) >= 3:
                gpu_name = cols[0]
                try:
                    gpu_used = int(cols[1])
                    gpu_total = int(cols[2])
                except ValueError:
                    pass
        elif section == "stat" and gguf_size is None:
            try:
                gguf_size = int(line)
            except ValueError:
                pass
        elif section == "sha256" and gguf_sha256 is None:
            parts = line.split()
            if parts and len(parts[0]) == 64:
                gguf_sha256 = parts[0].lower()

    return HostProbeResult(
        gpu_name=gpu_name,
        gpu_memory_used_mib=gpu_used,
        gpu_memory_total_mib=gpu_total,
        gguf_size_bytes=gguf_size,
        gguf_sha256=gguf_sha256,
        probe_source=f"ssh:{ssh_target}",
        error=None,
    )


async def _noop_host_probe(_profile: BuildProfile, _verify_sha256: bool) -> HostProbeResult:
    return HostProbeResult(probe_source="disabled")


# ---------------------------------------------------------------------------
# Ollama HTTP Stand Inspection Helpers
# ---------------------------------------------------------------------------


async def _fetch_ollama_ps(
    http_client: httpx.AsyncClient,
    model_tag: str,
) -> dict[str, Any]:
    """Fetch `/api/ps` and extract loaded-model memory, VRAM offload, and context_length."""
    resp = await http_client.get("/api/ps")
    resp.raise_for_status()
    data = resp.json()
    models = data.get("models") if isinstance(data, dict) else None
    matched: dict[str, Any] | None = None
    if isinstance(models, list):
        for entry in models:
            if isinstance(entry, dict) and (
                entry.get("name") == model_tag or entry.get("model") == model_tag
            ):
                matched = entry
                break
    if matched is None:
        return {
            "loaded": False,
            "loaded_models": [
                m.get("name") for m in (models or []) if isinstance(m, dict)
            ],
            "size_bytes": None,
            "size_vram_bytes": None,
            "cpu_offload_bytes": None,
            "full_vram_fit": None,
            "context_length": None,
            "digest": None,
        }

    size_val = matched.get("size")
    size_vram_val = matched.get("size_vram")
    ctx_val = matched.get("context_length")
    size_int = size_val if type(size_val) is int else None
    vram_int = size_vram_val if type(size_vram_val) is int else None
    cpu_offload = (
        max(0, size_int - vram_int)
        if size_int is not None and vram_int is not None
        else None
    )
    full_vram_fit = (
        vram_int >= size_int > 0
        if size_int is not None and vram_int is not None
        else None
    )
    return {
        "loaded": True,
        "loaded_models": [m.get("name") for m in (models or []) if isinstance(m, dict)],
        "size_bytes": size_int,
        "size_vram_bytes": vram_int,
        "cpu_offload_bytes": cpu_offload,
        "full_vram_fit": full_vram_fit,
        "context_length": ctx_val if type(ctx_val) is int else None,
        "digest": matched.get("digest"),
        "details": matched.get("details"),
    }


async def _debug_render_request(
    http_client: httpx.AsyncClient,
    payload: Mapping[str, Any],
) -> dict[str, Any]:
    """Send `POST /api/chat` with `_debug_render_only=true` and `truncate=false`."""
    wire_payload = copy.deepcopy(dict(payload))
    wire_payload["stream"] = False
    wire_payload["truncate"] = False
    wire_payload["_debug_render_only"] = True
    body = json.dumps(wire_payload, ensure_ascii=False, allow_nan=False).encode("utf-8")
    resp = await http_client.post(
        "/api/chat",
        content=body,
        headers={"content-type": "application/json"},
    )
    status_code = resp.status_code
    parsed: Any = None
    error_text: str | None = None
    try:
        parsed = resp.json()
    except ValueError:
        error_text = resp.text[:500]
    if status_code != 200:
        if isinstance(parsed, dict) and isinstance(parsed.get("error"), str):
            error_text = parsed["error"]
        elif error_text is None:
            error_text = resp.text[:500]
        return {
            "http_status": status_code,
            "error": error_text,
            "rendered_template": None,
            "rendered_sha256": None,
        }
    dbg = parsed.get("_debug_info") if isinstance(parsed, dict) else None
    rendered = dbg.get("rendered_template") if isinstance(dbg, dict) else None
    if not isinstance(rendered, str):
        return {
            "http_status": status_code,
            "error": "missing _debug_info.rendered_template in response",
            "rendered_template": None,
            "rendered_sha256": None,
        }
    return {
        "http_status": status_code,
        "error": None,
        "rendered_template": rendered,
        "rendered_sha256": sha256_bytes(rendered.encode("utf-8")),
    }


def _unified_diff_excerpt(local_text: str, server_text: str, *, max_lines: int = 40) -> list[str]:
    diff_lines = list(
        difflib.unified_diff(
            local_text.splitlines(),
            server_text.splitlines(),
            fromfile="local_render",
            tofile="server_rendered_template",
            lineterm="",
            n=2,
        )
    )
    return diff_lines[:max_lines]


# ---------------------------------------------------------------------------
# I09 Step 1: Identity, GGUF SHA-256, Modelfile, /api/show
# ---------------------------------------------------------------------------


async def probe_ollama_stand_identity(
    http_client: httpx.AsyncClient,
    profile: BuildProfile,
    *,
    host_probe: HostProbeCallable,
    verify_gguf_sha256: bool,
    seed: int,
    repo_root: Path | None = None,
) -> tuple[dict[str, Any], RunBuildIdentity | None, dict[str, Any] | None]:
    """Inspect Ollama version, tag digest, `/api/show`, Modelfile, and GGUF SHA-256/size."""
    root = repo_root if repo_root is not None else default_repo_root()

    ver_resp = await http_client.get("/api/version")
    ver_resp.raise_for_status()
    ollama_version = str(ver_resp.json().get("version", ""))

    tags_resp = await http_client.get("/api/tags")
    tags_resp.raise_for_status()
    tags_data = tags_resp.json()
    tag_entry: dict[str, Any] | None = None
    for item in tags_data.get("models", []):
        if isinstance(item, dict) and (
            item.get("name") == profile.model_tag or item.get("model") == profile.model_tag
        ):
            tag_entry = item
            break

    if tag_entry is None:
        return (
            {
                "candidate_id": profile.candidate_id,
                "model_tag": profile.model_tag,
                "tag_found": False,
                "ollama_version": ollama_version,
                "ollama_version_matches": ollama_version == profile.ollama_version,
                "gguf_identity_ok": False,
                "stopped_on_gguf_mismatch": True,
                "error": f"Tag {profile.model_tag!r} not found in Ollama /api/tags",
            },
            None,
            None,
        )

    runtime_tag_digest = str(tag_entry.get("digest", "")).strip()
    show_resp = await http_client.post("/api/show", json={"model": profile.model_tag})
    show_resp.raise_for_status()
    show_data: dict[str, Any] = show_resp.json()

    # Keep non-bulk `/api/show` payload (omit tensor dump & giant model_info token arrays).
    show_summary = {
        k: v
        for k, v in show_data.items()
        if k not in {"tensors", "model_info"}
    }
    blob_sha256 = extract_blob_sha256_from_modelfile(show_data.get("modelfile"))

    sha256sums_map = parse_sha256sums_file(root / "models/inference/SHA256SUMS")
    sha256sums_entry = sha256sums_map.get(profile.gguf_filename)

    modelfile_path = profile.modelfile_path(root)
    modelfile_spec = parse_modelfile(modelfile_path)
    modelfile_sha256 = profile.modelfile_sha256(root)

    host_result = await host_probe(profile, verify_gguf_sha256)

    # Verify GGUF size & SHA-256 against baseline table (`BuildProfile` + `SHA256SUMS`).
    size_matches: bool | None = (
        host_result.gguf_size_bytes == profile.gguf_size_bytes
        if host_result.gguf_size_bytes is not None
        else None
    )
    ssh_sha_matches: bool | None = (
        host_result.gguf_sha256 == profile.expected_gguf_sha256
        if host_result.gguf_sha256 is not None
        else None
    )
    blob_sha_matches: bool | None = (
        blob_sha256 == profile.expected_gguf_sha256 if blob_sha256 is not None else None
    )
    sha256sums_matches = sha256sums_entry == profile.expected_gguf_sha256

    mismatch_reasons: list[str] = []
    if not sha256sums_matches:
        mismatch_reasons.append(
            f"SHA256SUMS mismatch: {sha256sums_entry} != {profile.expected_gguf_sha256}"
        )
    if size_matches is False:
        mismatch_reasons.append(
            f"GGUF size mismatch: {host_result.gguf_size_bytes} != {profile.gguf_size_bytes}"
        )
    if ssh_sha_matches is False:
        mismatch_reasons.append(
            f"GGUF SSH SHA-256 mismatch: {host_result.gguf_sha256} != {profile.expected_gguf_sha256}"
        )
    if blob_sha_matches is False:
        mismatch_reasons.append(
            f"Ollama blob SHA-256 mismatch: {blob_sha256} != {profile.expected_gguf_sha256}"
        )
    if ssh_sha_matches is None and blob_sha_matches is None:
        mismatch_reasons.append("Neither SSH GGUF SHA-256 nor Ollama blob SHA-256 was verified")

    gguf_identity_ok = len(mismatch_reasons) == 0
    verified_gguf_sha = host_result.gguf_sha256 or blob_sha256

    build_identity: RunBuildIdentity | None = None
    if gguf_identity_ok and runtime_tag_digest:
        build_identity = RunBuildIdentity.from_profile(
            profile,
            seed=seed,
            runtime_tag_digest=runtime_tag_digest,
            verified_gguf_sha256=verified_gguf_sha,
            ollama_version=ollama_version,
            repo_root=root,
        )

    capabilities = show_data.get("capabilities")
    tools_supported = isinstance(capabilities, list) and "tools" in capabilities
    thinking_info = show_data.get("thinking")
    serving_ctx = show_data.get("serving_context_length")

    identity_report: dict[str, Any] = {
        "candidate_id": profile.candidate_id,
        "display_name": profile.display_name,
        "model_tag": profile.model_tag,
        "tag_found": True,
        "ollama_version": ollama_version,
        "expected_ollama_version": profile.ollama_version,
        "ollama_version_matches": ollama_version == profile.ollama_version,
        "runtime_tag_digest": runtime_tag_digest,
        "gguf_repo": profile.gguf_repo,
        "gguf_commit": profile.gguf_commit,
        "gguf_commit_full": profile.gguf_commit_full,
        "gguf_filename": profile.gguf_filename,
        "expected_gguf_size_bytes": profile.gguf_size_bytes,
        "observed_gguf_size_bytes": host_result.gguf_size_bytes,
        "gguf_size_matches": size_matches,
        "expected_gguf_sha256": profile.expected_gguf_sha256,
        "sha256sums_matches": sha256sums_matches,
        "observed_ssh_gguf_sha256": host_result.gguf_sha256,
        "ssh_gguf_sha256_matches": ssh_sha_matches,
        "observed_ollama_blob_sha256": blob_sha256,
        "ollama_blob_sha256_matches": blob_sha_matches,
        "gguf_identity_ok": gguf_identity_ok,
        "stopped_on_gguf_mismatch": not gguf_identity_ok,
        "gguf_mismatch_reasons": mismatch_reasons,
        "modelfile_path": profile.modelfile_relpath,
        "modelfile_sha256": modelfile_sha256,
        "modelfile_parsed": {
            "from_target": modelfile_spec.from_target,
            "renderer": modelfile_spec.renderer,
            "parser": modelfile_spec.parser,
            "parameters": dict(modelfile_spec.parameters),
        },
        "expected_renderer": profile.renderer_name,
        "actual_renderer": show_data.get("renderer"),
        "actual_parser": show_data.get("parser"),
        "template": show_data.get("template"),
        "template_source": show_data.get("template_source"),
        "serving_context_length": serving_ctx,
        "serving_context_matches_65536": serving_ctx == DEFAULT_NUM_CTX,
        "capabilities": capabilities,
        "tools_supported": tools_supported,
        "thinking_show": thinking_info,
        "api_show": show_summary,
        "host_probe": host_result.to_dict(),
        "build_hash": build_identity.build_hash if build_identity is not None else None,
        "manifest_identity": build_identity.manifest_dict() if build_identity is not None else None,
    }
    return identity_report, build_identity, show_data


# ---------------------------------------------------------------------------
# I09 Step 2: Named `think="low"` Verification
# ---------------------------------------------------------------------------


async def verify_named_think_low(
    http_client: httpx.AsyncClient,
    profile: BuildProfile,
    show_data: Mapping[str, Any],
    *,
    seed: int,
) -> dict[str, Any]:
    """Verify named `think="low"` against `/api/show` `thinking.values` AND live rendered prompt."""
    thinking_obj = show_data.get("thinking")
    raw_values = thinking_obj.get("values") if isinstance(thinking_obj, Mapping) else None
    thinking_values = list(raw_values) if isinstance(raw_values, list) else []
    thinking_default = thinking_obj.get("default") if isinstance(thinking_obj, Mapping) else None
    actual_renderer = show_data.get("renderer")

    declares_named_low = any(v == "low" and type(v) is str for v in thinking_values)
    boolean_only = bool(thinking_values) and all(type(v) is bool for v in thinking_values)

    probe_input = ModelInput(
        messages=build_short_control_input().messages[:2],
        tools=(),
    )
    config = profile.to_model_config(seed=seed)
    assert config.think == "low"
    prepared = prepare_request(probe_input, config)
    wire_json = json.loads(prepared.body.decode("utf-8"))
    wire_think = wire_json.get("think")
    wire_seed = (wire_json.get("options") or {}).get("seed")

    render_resp = await _debug_render_request(http_client, prepared.payload)
    rendered_text = render_resp["rendered_template"]
    low_instruction_present = (
        isinstance(rendered_text, str) and QWEN38_LOW_REASONING_INSTRUCTIONS in rendered_text
    )

    reasons: list[str] = []
    if wire_think != "low":
        reasons.append(f"wire JSON think={wire_think!r} != 'low'")
    if type(wire_seed) is not int:
        reasons.append(f"wire JSON seed={wire_seed!r} is not int")
    if not declares_named_low:
        reasons.append(
            f"/api/show thinking.values={thinking_values!r} does not declare named 'low'"
        )
    if render_resp["http_status"] != 200:
        reasons.append(
            f"Ollama rejected think='low' with HTTP {render_resp['http_status']}: {render_resp['error']}"
        )
    if actual_renderer == "qwen3.8" and not low_instruction_present:
        reasons.append("qwen3.8 renderer did not inject QWEN38_LOW_REASONING_INSTRUCTIONS")
    if actual_renderer == "qwen3.5" and boolean_only:
        reasons.append(
            "qwen3.5 renderer supports only boolean thinking [false, true]; HTTP 200 or boolean true does not confirm named 'low'"
        )

    supported = len(reasons) == 0
    return {
        "supported": supported,
        "wire_think": wire_think,
        "wire_seed": wire_seed,
        "show_thinking_values": thinking_values,
        "show_thinking_default": thinking_default,
        "declares_named_low": declares_named_low,
        "boolean_only_thinking": boolean_only,
        "actual_renderer": actual_renderer,
        "debug_render_http_status": render_resp["http_status"],
        "debug_render_error": render_resp["error"],
        "low_instruction_present_in_render": low_instruction_present,
        "rendered_excerpt": rendered_text[:400] if isinstance(rendered_text, str) else None,
        "reasons": reasons,
    }


# ---------------------------------------------------------------------------
# I09 Step 2b: Orchestrator Thinking-Marker Retention (All 4 Cases)
# ---------------------------------------------------------------------------


def build_orchestrator_retention_cases(
    instruction: InstructionTemplate,
) -> dict[str, dict[str, Any]]:
    """Build all 4 canonical orchestrator `ModelInput` cases (plus diagnostic-cleared check)."""
    servers = (
        OrchestratorServerProjection(
            server_name="web-01",
            ip="198.51.100.10",
            user="stackhand",
            tags=("host", "web"),
            short_desc="Основной веб-сервер сайта кафе.",
            tags_short_desc={
                "host": "Ubuntu 24.04, 8 vCPU, 16 GiB RAM",
                "web": "nginx, сайт cafe.example.ru",
            },
        ),
    )

    # Case 1: First rejection (D1 active, marker T_REJ_1, [Граф] separator)
    s1 = WorkGraphState.start(
        thread_id="i5-orch-case-1",
        prompt="Какая загрузка CPU у сайта сейчас?",
        received_at="2026-10-27T10:00:00+03:00",
        servers=servers,
    )
    s1.quotas.delegate_remaining = 14
    s1.record_rejected_attempt(
        RejectedAttemptEvent(
            count=1,
            name="delegate",
            arguments={"server-name": 7, "prompt": "Замерь CPU"},
            thinking="T_REJ_1_FIRST_REJECTION_MARKER",
        ),
        ORCH_DIAGNOSTIC_D1,
    )
    mi1 = assemble_orchestrator_input(s1, instruction=instruction)

    # Case 2: Rejection after an executed delegate pair (T_EXEC_1 + T_REJ_AFTER_EXEC, tool_name='delegate')
    s2 = WorkGraphState.start(
        thread_id="i5-orch-case-2",
        prompt="Какая загрузка CPU и памяти у web-01 сейчас?",
        received_at="2026-10-27T10:00:00+03:00",
        servers=servers,
    )
    s2.quotas.delegate_remaining = 13
    s2.record_executed_action(
        ExecutedActionEvent(
            call_id="d-exec-1",
            name="delegate",
            arguments={"server-name": "web-01", "prompt": "Проверь текущую загрузку CPU на web-01."},
            result_content="В 10:00 МСК разовый замер ОС показал общую загрузку CPU 24 %.",
            thinking="T_EXEC_1_EXECUTED_PAIR_MARKER",
        )
    )
    s2.record_rejected_attempt(
        RejectedAttemptEvent(
            count=1,
            name="delegate",
            arguments={"server-name": "web-01"},
            thinking="T_REJ_AFTER_EXEC_MARKER",
        ),
        ORCH_DIAGNOSTIC_D2,
    )
    mi2 = assemble_orchestrator_input(s2, instruction=instruction)

    # Case 3: Two consecutive rejections (ONLY D2 once, 0 D1, BOTH T_TWO_REJ_1 and T_TWO_REJ_2)
    s3 = WorkGraphState.start(
        thread_id="i5-orch-case-3",
        prompt="Какая загрузка CPU у сайта сейчас?",
        received_at="2026-10-27T10:00:00+03:00",
        servers=servers,
    )
    s3.quotas.delegate_remaining = 13
    s3.record_rejected_attempt(
        RejectedAttemptEvent(
            count=1,
            name="delegate",
            arguments={"server-name": 7, "prompt": "Замерь CPU"},
            thinking="T_TWO_REJ_1_MARKER",
        ),
        ORCH_DIAGNOSTIC_D1,
    )
    s3.record_rejected_attempt(
        RejectedAttemptEvent(
            count=1,
            name="delegate",
            arguments={"server-name": "web-01"},
            thinking="T_TWO_REJ_2_MARKER",
        ),
        ORCH_DIAGNOSTIC_D2,
    )
    mi3 = assemble_orchestrator_input(s3, instruction=instruction)

    # Case 3b: Accepted 3rd call after two rejections clears diagnostic (0 D1, 0 D2, T1+T2+T3 retained)
    s3_cleared = copy.deepcopy(s3)
    s3_cleared.quotas.delegate_remaining = 12
    s3_cleared.record_executed_action(
        ExecutedActionEvent(
            call_id="d3",
            name="delegate",
            arguments={"server-name": "web-01", "prompt": "Замерь CPU"},
            result_content="В 10:00 мск разовый замер ОС показал загрузку CPU 24 %.",
            thinking="T_TWO_REJ_3_ACCEPTED_MARKER",
        )
    )
    mi3_cleared = assemble_orchestrator_input(s3_cleared, instruction=instruction)

    # Case 4: New user clarification `prompt` after delivered `answer-user`
    s4 = WorkGraphState.start(
        thread_id="i5-orch-case-4",
        prompt="Какая загрузка CPU у web-01 сейчас?",
        received_at="2026-10-27T10:00:00+03:00",
        servers=servers,
    )
    s4.record_executed_action(
        ExecutedActionEvent(
            call_id="d-clar-1",
            name="delegate",
            arguments={"server-name": "web-01", "prompt": "Проверь текущую загрузку CPU на web-01."},
            result_content="В 10:00 МСК разовый замер ОС показал загрузку CPU 24 %.",
            thinking="T_CLARIFY_DELEGATE_MARKER",
        )
    )
    s4.record_executed_action(
        DeliveredReplyEvent(
            action_name="answer-user",
            text="На web-01 27 октября в 10:00 МСК общая загрузка CPU составила 24 %.",
            thinking="T_CLARIFY_DELIVERED_ANSWER_MARKER",
        )
    )
    s4.update_for_new_prompt(
        text="А покажите ещё пики CPU на web-01 за последние сутки.",
        received_at="2026-10-27T10:05:00+03:00",
        servers=servers,
    )
    mi4 = assemble_orchestrator_input(s4, instruction=instruction)

    return {
        "first_rejection": {
            "model_input": mi1,
            "expected_markers": ["T_REJ_1_FIRST_REJECTION_MARKER"],
            "expected_d1_count": 1,
            "expected_d2_count": 0,
            "expected_graph_markers": 1,
            "expected_tool_messages": 0,
            "expected_tool_names": [],
        },
        "rejection_after_executed_pair": {
            "model_input": mi2,
            "expected_markers": [
                "T_EXEC_1_EXECUTED_PAIR_MARKER",
                "T_REJ_AFTER_EXEC_MARKER",
            ],
            "expected_d1_count": 0,
            "expected_d2_count": 1,
            "expected_graph_markers": 1,
            "expected_tool_messages": 1,
            "expected_tool_names": ["delegate"],
        },
        "two_consecutive_rejections": {
            "model_input": mi3,
            "expected_markers": ["T_TWO_REJ_1_MARKER", "T_TWO_REJ_2_MARKER"],
            "expected_d1_count": 0,
            "expected_d2_count": 1,
            "expected_graph_markers": 2,
            "expected_tool_messages": 0,
            "expected_tool_names": [],
        },
        "diagnostic_cleared_after_acceptance": {
            "model_input": mi3_cleared,
            "expected_markers": [
                "T_TWO_REJ_1_MARKER",
                "T_TWO_REJ_2_MARKER",
                "T_TWO_REJ_3_ACCEPTED_MARKER",
            ],
            "expected_d1_count": 0,
            "expected_d2_count": 0,
            "expected_graph_markers": 2,
            "expected_tool_messages": 1,
            "expected_tool_names": ["delegate"],
        },
        "post_clarification_prompt": {
            "model_input": mi4,
            "expected_markers": [
                "T_CLARIFY_DELEGATE_MARKER",
                "T_CLARIFY_DELIVERED_ANSWER_MARKER",
            ],
            "expected_d1_count": 0,
            "expected_d2_count": 0,
            "expected_graph_markers": 0,
            "expected_tool_messages": 1,
            "expected_tool_names": ["delegate"],
        },
    }


async def verify_orchestrator_thinking_retention(
    http_client: httpx.AsyncClient,
    profile: BuildProfile,
    *,
    instruction: InstructionTemplate,
    seed: int,
    think_override: str | bool | None = None,
) -> dict[str, Any]:
    """Verify `ModelInput` -> wire HTTP JSON -> server rendered template across all 4 orchestrator cases."""
    cases = build_orchestrator_retention_cases(instruction)
    base_cfg = profile.to_model_config(seed=seed)
    config = (
        base_cfg
        if think_override is None
        else ModelConfig(
            model=base_cfg.model,
            seed=base_cfg.seed,
            think=think_override,
            num_ctx=base_cfg.num_ctx,
            num_predict=base_cfg.num_predict,
            temperature=base_cfg.temperature,
            top_p=base_cfg.top_p,
            top_k=base_cfg.top_k,
            truncate=base_cfg.truncate,
        )
    )

    case_results: dict[str, Any] = {}
    all_passed = True

    for case_name, spec in cases.items():
        mi: ModelInput = spec["model_input"]
        prepared = prepare_request(mi, config)
        wire_json = json.loads(prepared.body.decode("utf-8"))
        wire_messages: list[dict[str, Any]] = wire_json["messages"]
        wire_text = json.dumps(wire_json, ensure_ascii=False)
        local_rendered = render_prepared_request(prepared, profile.renderer_name)

        # Inspect ModelInput & HTTP JSON invariants.
        system_content = wire_messages[0]["content"] if wire_messages else ""
        d1_count = system_content.count(ORCH_DIAGNOSTIC_D1)
        d2_count = system_content.count(ORCH_DIAGNOSTIC_D2)
        graph_marker_count = sum(
            1
            for m in wire_messages
            if m.get("role") == "user"
            and isinstance(m.get("content"), str)
            and m.get("content", "").startswith(REJECTED_ACTION_MARKER)
        )
        tool_msgs = [m for m in wire_messages if m.get("role") == "tool"]
        tool_names = [m.get("tool_name") for m in tool_msgs]
        # Verify rejected assistant turns have 0 open tool_calls.
        rejected_assistant_open_calls = 0
        for idx, m in enumerate(wire_messages):
            next_content = wire_messages[idx + 1].get("content") if idx + 1 < len(wire_messages) else None
            if (
                m.get("role") == "assistant"
                and isinstance(next_content, str)
                and next_content.startswith(REJECTED_ACTION_MARKER)
                and m.get("tool_calls")
            ):
                rejected_assistant_open_calls += 1

        markers: list[str] = spec["expected_markers"]
        http_json_markers = {mk: (mk in wire_text) for mk in markers}
        local_render_markers = {mk: (mk in local_rendered) for mk in markers}

        server_resp = await _debug_render_request(http_client, prepared.payload)
        server_rendered = server_resp["rendered_template"]
        server_render_markers = {
            mk: (isinstance(server_rendered, str) and mk in server_rendered)
            for mk in markers
        }
        render_exact_match = (
            isinstance(server_rendered, str) and local_rendered == server_rendered
        )
        ends_with_assistant_turn = (
            isinstance(server_rendered, str)
            and server_rendered.rstrip("\n").endswith("<|im_start|>assistant\n<think>")
        )

        wire_invariants_ok = (
            d1_count == spec["expected_d1_count"]
            and d2_count == spec["expected_d2_count"]
            and graph_marker_count == spec["expected_graph_markers"]
            and len(tool_msgs) == spec["expected_tool_messages"]
            and tool_names == spec["expected_tool_names"]
            and rejected_assistant_open_calls == 0
            and all(http_json_markers.values())
        )
        server_markers_ok = (
            server_resp["http_status"] == 200
            and isinstance(server_rendered, str)
            and all(server_render_markers.values())
        )
        case_ok = wire_invariants_ok and server_markers_ok and render_exact_match
        if not case_ok:
            all_passed = False

        missing_in_server = [mk for mk, present in server_render_markers.items() if not present]
        case_results[case_name] = {
            "passed": case_ok,
            "wire_invariants_ok": wire_invariants_ok,
            "server_markers_ok": server_markers_ok,
            "local_vs_server_render_exact_match": render_exact_match,
            "ends_with_fresh_assistant_think_prompt": ends_with_assistant_turn,
            "d1_count": d1_count,
            "d2_count": d2_count,
            "graph_marker_count": graph_marker_count,
            "tool_message_count": len(tool_msgs),
            "wire_tool_names": tool_names,
            "rejected_assistant_open_calls": rejected_assistant_open_calls,
            "http_json_markers": http_json_markers,
            "local_render_markers": local_render_markers,
            "server_render_markers": server_render_markers,
            "missing_markers_in_server_render": missing_in_server,
            "server_http_status": server_resp["http_status"],
            "server_error": server_resp["error"],
            "local_rendered_sha256": sha256_bytes(local_rendered.encode("utf-8")),
            "server_rendered_sha256": server_resp["rendered_sha256"],
            "render_diff_excerpt": (
                _unified_diff_excerpt(local_rendered, server_rendered)
                if isinstance(server_rendered, str) and not render_exact_match
                else []
            ),
        }

    return {
        "all_cases_passed": all_passed,
        "think_used": config.think,
        "diagnostic_only": think_override is not None,
        "prompt_hash": instruction.version_hash,
        "cases": case_results,
    }


# ---------------------------------------------------------------------------
# Helper: Traced + Journaled Single Turn Execution
# ---------------------------------------------------------------------------


async def _run_traced_turn(
    *,
    runner: TurnRunner,
    request: ModelInput,
    session_id: str,
    role: Literal["orchestrator", "local_agent", "inspector", "curator"],
    turn_id: str,
    prompt_hash: str,
    telemetry: TelemetryRecorder,
    model_tag: str,
    run_id: str | None = None,
    parent_call_id: str | None = None,
    server_id: str | None = None,
    expected_tool: bool = True,
) -> tuple[Reply | Failure | NotSent, TurnContext]:
    """Execute one `TurnRunner.run_turn` wrapped in an OTel span linked into `TurnContext`."""
    model_call_id = f"mc-{uuid4().hex[:12]}"
    with telemetry.trace_model_call(
        session_id=session_id,
        role="local" if role == "local_agent" else role,
        turn_id=turn_id,
        model_call_id=model_call_id,
        attempt_no=1,
        model=model_tag,
        run_id=run_id,
        server_id=server_id,
        attributes={
            "stackhand.prompt_hash": prompt_hash,
            "stackhand.phase": "I-5",
        },
    ) as span_ctx:
        ctx = TurnContext(
            session_id=session_id,
            role=role,
            turn_id=turn_id,
            model_call_id=model_call_id,
            prompt_hash=prompt_hash,
            expected_tool=expected_tool,
            run_id=run_id,
            parent_call_id=parent_call_id,
            server_id=server_id,
            env="eval",
            trace_id=span_ctx.trace_id,
            span_id=span_ctx.span_id,
        )
        outcome = await runner.run_turn(request, context=ctx)
    return outcome, ctx


def _extract_reply_metrics_dict(
    outcome: Reply | Failure | NotSent,
    *,
    local_input_tokens: int,
    ctx: TurnContext,
) -> dict[str, Any]:
    """Build an invariant-5-compliant measurement record keeping local and server usage separate."""
    base: dict[str, Any] = {
        "model_call_id": ctx.model_call_id,
        "attempt_no": 1 if not isinstance(outcome, NotSent) else 0,
        "role": ctx.role,
        "turn_id": ctx.turn_id,
        "prompt_hash": ctx.prompt_hash,
        "trace_id": ctx.trace_id,
        "span_id": ctx.span_id,
        "local_input_tokens": local_input_tokens,
        "server_prompt_eval_count": None,
        "server_eval_count": None,
        "missing_usage_reason": None,
        "client_elapsed_ns": None,
        "engine_durations_ns": {
            "total_duration": None,
            "load_duration": None,
            "prompt_eval_duration": None,
            "eval_duration": None,
        },
    }
    if isinstance(outcome, Reply):
        metrics = extract_engine_metrics(outcome.message)
        missing_fields: list[str] = []
        if metrics.prompt_eval_count is None:
            missing_fields.append("prompt_eval_count")
        if metrics.eval_count is None:
            missing_fields.append("eval_count")
        base["outcome_type"] = "Reply"
        base["client_elapsed_ns"] = outcome.elapsed_ns
        base["server_prompt_eval_count"] = metrics.prompt_eval_count
        base["server_eval_count"] = metrics.eval_count
        base["missing_usage_reason"] = (
            f"Ollama response omitted {', '.join(missing_fields)}" if missing_fields else None
        )
        base["engine_durations_ns"] = {
            "total_duration": metrics.total_duration,
            "load_duration": metrics.load_duration,
            "prompt_eval_duration": metrics.prompt_eval_duration,
            "eval_duration": metrics.eval_duration,
        }
        base["has_thinking"] = bool(
            outcome.message.additional_kwargs.get(REASONING_CONTENT_KEY)
        )
        raw_calls = outcome.message.additional_kwargs.get(RAW_TOOL_CALLS_KEY)
        base["raw_tool_call_count"] = len(raw_calls) if isinstance(raw_calls, list) else 0
    elif isinstance(outcome, Failure):
        base["outcome_type"] = "Failure"
        base["failure_kind"] = outcome.kind
        base["failure_detail"] = outcome.detail
        base["http_status"] = outcome.status
        base["client_elapsed_ns"] = outcome.elapsed_ns
        base["missing_usage_reason"] = f"No model reply ({outcome.kind}: {outcome.detail})"
    else:
        base["outcome_type"] = "NotSent"
        base["not_sent_reason"] = outcome.reason
        base["attempts_sent"] = outcome.attempts_sent
        base["missing_usage_reason"] = f"Request not sent ({outcome.reason})"
    return base


# ---------------------------------------------------------------------------
# I09 Step 3: Short & 57,344 Calibration + 57,345 Overflow Refusal
# ---------------------------------------------------------------------------


def _build_cases_with_optional_think(
    profile: BuildProfile,
    *,
    seed: int,
    think_override: str | bool | None,
    repo_root: Path | None,
) -> dict[str, ControlInputCase]:
    if think_override is None:
        return build_calibration_cases(profile, seed=seed, repo_root=repo_root)
    gate = ContextBudgetGate(profile, repo_root=repo_root)
    base_cfg = profile.to_model_config(seed=seed)
    cfg = ModelConfig(
        model=base_cfg.model,
        seed=base_cfg.seed,
        think=think_override,
        num_ctx=base_cfg.num_ctx,
        num_predict=base_cfg.num_predict,
        temperature=base_cfg.temperature,
        top_p=base_cfg.top_p,
        top_k=base_cfg.top_k,
        truncate=base_cfg.truncate,
    )
    prov = profile.manifest_identity(repo_root=repo_root)
    short_in = build_short_control_input()
    short_res = gate.check_request(short_in, cfg)
    ok_in, ok_res = build_exact_token_control_input(gate, cfg, profile.max_input_tokens)
    ov_in, ov_res = build_exact_token_control_input(gate, cfg, profile.max_input_tokens + 1)

    def _mk(name: str, mi: ModelInput, res: Any, allowed: bool) -> ControlInputCase:
        return ControlInputCase(
            name=name,
            model_input=mi,
            config=cfg,
            prepared=res.prepared,
            request_body_sha256=res.request_body_sha256,
            rendered_prompt=res.rendered_prompt,
            rendered_sha256=res.rendered_sha256,
            input_tokens=res.input_tokens,
            expected_allowed=allowed,
            provenance=copy.deepcopy(prov),
        )

    return {
        "short": _mk("short", short_in, short_res, True),
        "boundary_ok_57344": _mk("boundary_ok_57344", ok_in, ok_res, True),
        "boundary_overflow_57345": _mk("boundary_overflow_57345", ov_in, ov_res, False),
    }


async def verify_calibration_and_overflow(
    *,
    http_client: httpx.AsyncClient,
    attempt_client: OllamaAttempt,
    gate: ContextBudgetGate,
    profile: BuildProfile,
    build_identity: RunBuildIdentity,
    journal_store: JournalStore,
    telemetry: TelemetryRecorder,
    host_probe: HostProbeCallable,
    request_log: list[tuple[str, str, int]] | None,
    session_id: str,
    run_id: str,
    seed: int,
    think_override: str | bool | None = None,
    repo_root: Path | None = None,
) -> dict[str, Any]:
    """Run render parity (`_debug_render_only=true`) + real generation `prompt_eval_count` on
    `short` & `57344`, plus live `run_turn` local refusal on `57345`.
    """
    cases = _build_cases_with_optional_think(
        profile,
        seed=seed,
        think_override=think_override,
        repo_root=repo_root,
    )
    budget = SessionCallBudget.for_mode("work")
    observer = JournalStoreTurnObserver(journal_store)
    runner = TurnRunner(
        attempt_client,
        gate,
        build_identity=build_identity if think_override is None else None,
        admission=budget,
        observer=observer,
    )

    calibration_prompt_hash = hash_prompt_instruction(
        str(cases["short"].model_input.messages[0].content)
    )
    results_by_case: dict[str, Any] = {}
    calibration_closed = True

    for case_name in ("short", "boundary_ok_57344"):
        case = cases[case_name]
        # Step A: Exact render comparison with `_debug_render_only=true`, `truncate=false`.
        dbg = await _debug_render_request(http_client, case.prepared.payload)
        server_rendered = dbg["rendered_template"]
        render_exact_match = (
            dbg["http_status"] == 200
            and isinstance(server_rendered, str)
            and case.rendered_prompt == server_rendered
        )

        # Step B: Separate real generation WITHOUT `_debug_render_only` (truncate=false).
        outcome, ctx = await _run_traced_turn(
            runner=runner,
            request=case.model_input,
            session_id=session_id,
            role="local_agent",
            turn_id=f"calib-{case_name}",
            prompt_hash=calibration_prompt_hash,
            telemetry=telemetry,
            model_tag=profile.model_tag,
            run_id=run_id,
        )
        metrics_rec = _extract_reply_metrics_dict(
            outcome,
            local_input_tokens=case.input_tokens,
            ctx=ctx,
        )
        ps_snapshot = await _fetch_ollama_ps(http_client, profile.model_tag)
        gpu_snapshot = await host_probe(profile, False)

        server_prompt_tokens = metrics_rec["server_prompt_eval_count"]
        token_count_match = (
            server_prompt_tokens is not None and server_prompt_tokens == case.input_tokens
        )
        case_closed = render_exact_match and token_count_match
        if not case_closed:
            calibration_closed = False

        case_entry: dict[str, Any] = {
            "case_name": case_name,
            "calibration_closed": case_closed,
            "request_body_bytes": len(case.prepared.body),
            "request_body_sha256": case.request_body_sha256,
            "truncate_flag": case.prepared.payload.get("truncate"),
            "think_flag": case.prepared.payload.get("think"),
            "seed": case.config.seed,
            "local_rendered_chars": len(case.rendered_prompt),
            "local_rendered_sha256": case.rendered_sha256,
            "server_debug_http_status": dbg["http_status"],
            "server_debug_error": dbg["error"],
            "server_rendered_chars": (
                len(server_rendered) if isinstance(server_rendered, str) else None
            ),
            "server_rendered_sha256": dbg["rendered_sha256"],
            "render_exact_match": render_exact_match,
            "local_input_tokens": case.input_tokens,
            "server_prompt_eval_count": server_prompt_tokens,
            "server_eval_count": metrics_rec["server_eval_count"],
            "token_count_delta": (
                server_prompt_tokens - case.input_tokens
                if server_prompt_tokens is not None
                else None
            ),
            "token_count_match": token_count_match,
            "missing_usage_reason": metrics_rec["missing_usage_reason"],
            "generation_measurement": metrics_rec,
            "ollama_ps": ps_snapshot,
            "gpu_probe": gpu_snapshot.to_dict(),
        }
        if not case_closed:
            case_entry["mismatch_artifact"] = {
                "render_diff_excerpt": (
                    _unified_diff_excerpt(case.rendered_prompt, server_rendered)
                    if isinstance(server_rendered, str) and not render_exact_match
                    else []
                ),
                "request_payload_summary": {
                    "model": case.prepared.payload.get("model"),
                    "think": case.prepared.payload.get("think"),
                    "truncate": case.prepared.payload.get("truncate"),
                    "options": case.prepared.payload.get("options"),
                    "message_count": len(case.prepared.payload.get("messages", [])),
                    "tool_count": len(case.prepared.payload.get("tools", [])),
                },
            }
        results_by_case[case_name] = case_entry

    # Step C: Live `57,345` overflow check through `run_turn` + `JournalStore` + `dispatch_turn`.
    overflow_case = cases["boundary_overflow_57345"]
    ov_budget = SessionCallBudget.for_mode("work")
    ov_runner = TurnRunner(
        attempt_client,
        gate,
        build_identity=build_identity if think_override is None else None,
        admission=ov_budget,
        observer=observer,
    )
    posts_before = len(request_log) if request_log is not None else 0
    ov_outcome, ov_ctx = await _run_traced_turn(
        runner=ov_runner,
        request=overflow_case.model_input,
        session_id=session_id,
        role="local_agent",
        turn_id="calib-overflow-57345",
        prompt_hash=calibration_prompt_hash,
        telemetry=telemetry,
        model_tag=profile.model_tag,
        run_id=run_id,
    )
    posts_after = len(request_log) if request_log is not None else 0
    http_posts_sent = posts_after - posts_before

    # Verify graph closes session with `internal_error` while preserving full history.
    dummy_work_state = WorkGraphState.start(
        thread_id=f"{session_id}-ov-graph",
        prompt="Проверка границы 57345 токенов.",
        received_at="2026-10-27T10:00:00+03:00",
        servers=(),
    )
    history_before = len(dummy_work_state.history)
    dispatch_sink = JournalStoreDispatchSink(journal_store)
    graph_decision = dispatch_turn(
        ov_outcome,
        state=dummy_work_state,
        tools=overflow_case.model_input.tools,
        event_sink=dispatch_sink,
        meta=TurnMetadata(
            session_id=session_id,
            turn_id=ov_ctx.turn_id,
            model_call_id=ov_ctx.model_call_id,
            trace_id=ov_ctx.trace_id,
            span_id=ov_ctx.span_id,
        ),
    )

    preflight_events = [
        ev
        for ev in journal_store.list_events(
            scope_kind="session",
            scope_id=session_id,
            kind="model.preflight",
        )
        if ev.model_call_id == ov_ctx.model_call_id
    ]
    preflight_payload = preflight_events[0].payload if preflight_events else None

    overflow_passed = (
        isinstance(ov_outcome, NotSent)
        and ov_outcome.reason == "context_overflow"
        and ov_outcome.input_tokens == profile.max_input_tokens + 1
        and ov_outcome.attempts_sent == 0
        and len(ov_budget.requests) == 0
        and ov_budget.used == 0
        and http_posts_sent == 0
        and len(preflight_events) == 1
        and preflight_payload is not None
        and preflight_payload.get("sent") is False
        and preflight_payload.get("reason") == "context_overflow"
        and preflight_payload.get("input_tokens") == profile.max_input_tokens + 1
        and graph_decision.kind == "close"
        and graph_decision.close_reason == "internal_error"
        and len(dummy_work_state.history) == history_before
    )

    results_by_case["boundary_overflow_57345"] = {
        "passed": overflow_passed,
        "local_input_tokens": overflow_case.input_tokens,
        "outcome": (
            {
                "type": "NotSent",
                "reason": ov_outcome.reason,
                "input_tokens": ov_outcome.input_tokens,
                "attempts_sent": ov_outcome.attempts_sent,
            }
            if isinstance(ov_outcome, NotSent)
            else {"type": type(ov_outcome).__name__}
        ),
        "admission_requests": len(ov_budget.requests),
        "admission_committed": ov_budget.used,
        "http_posts_sent": http_posts_sent,
        "journal_preflight_recorded": len(preflight_events) == 1,
        "journal_preflight_payload": preflight_payload,
        "graph_decision_kind": graph_decision.kind,
        "graph_close_reason": graph_decision.close_reason,
        "model_call_id": ov_ctx.model_call_id,
        "trace_id": ov_ctx.trace_id,
        "span_id": ov_ctx.span_id,
    }

    return {
        "calibration_closed": calibration_closed and overflow_passed,
        "diagnostic_only": think_override is not None,
        "think_used": cases["short"].config.think,
        "cases": results_by_case,
    }


# ---------------------------------------------------------------------------
# I09 Step 2c: Native Russian Local-Agent Tool -> Result -> Answer Chain
# ---------------------------------------------------------------------------


async def verify_native_russian_local_agent_chain(
    *,
    attempt_client: OllamaAttempt,
    gate: ContextBudgetGate,
    build_identity: RunBuildIdentity,
    instruction: InstructionTemplate,
    handle_catalog: Callable[[str, Sequence[str]], list[dict[str, Any]]],
    journal_store: JournalStore,
    telemetry: TelemetryRecorder,
    http_client: httpx.AsyncClient,
    profile: BuildProfile,
    session_id: str,
    run_id: str,
) -> dict[str, Any]:
    """Verify live Russian local-agent `host.now_resources` -> `ToolMessage` -> `answer` chain."""
    run_state = LocalAgentRunState.new_run(
        thread_id=session_id,
        run_id=run_id,
        parent_call_id="del-i09-native-1",
        prompt=(
            "Проверьте текущую загрузку CPU и памяти на сервере web-01 прямо сейчас "
            "и верните измеренные значения, момент наблюдения и наиболее активный процесс."
        ),
        server_record={
            "server_name": "web-01",
            "full_desc": "Ubuntu 24.04 LTS, 8 vCPU, 16 GiB RAM, веб-сервер сайта кафе.",
            "tags_full_desc": {
                "host": "systemd, сбор метрик, системные журналы /var/log",
                "web": "nginx, сайт cafe.example.ru",
            },
        },
        server_tags=("host", "web"),
        server_id="srv-web-01",
    )

    budget = SessionCallBudget.for_mode("work")
    observer = JournalStoreTurnObserver(journal_store)
    runner = TurnRunner(
        attempt_client,
        gate,
        build_identity=build_identity,
        admission=budget,
        observer=observer,
    )

    expected_cpu = "24.6"
    expected_cpu_comma = "24,6"
    observed_at = "2026-10-27T07:00:00Z"
    synthetic_observation = Observation(
        data=[
            {
                "cpu_total_pct": 24.6,
                "mem_used_pct": 61.2,
                "load_1m": 1.42,
                "top_process": "worker",
            }
        ],
        observed_at=observed_at,
        warnings=[],
        truncated=False,
    ).bounded(gate.count_text_tokens, limit=2000)

    # Turn 1: Expect native `host.now_resources`.
    mi1 = assemble_local_agent_input(
        run_state,
        instruction=instruction,
        handle_catalog=handle_catalog,
    )
    pre1 = gate.check_request(mi1, attempt_client.config)
    out1, ctx1 = await _run_traced_turn(
        runner=runner,
        request=mi1,
        session_id=session_id,
        role="local_agent",
        turn_id="i09-local-turn-1",
        prompt_hash=instruction.version_hash,
        telemetry=telemetry,
        model_tag=profile.model_tag,
        run_id=run_id,
        parent_call_id=run_state.parent_call_id,
        server_id=run_state.server_id,
    )
    metrics1 = _extract_reply_metrics_dict(out1, local_input_tokens=pre1.input_tokens, ctx=ctx1)

    executed_calls: list[dict[str, Any]] = []

    def _exec_handle(req: Any) -> Observation:
        executed_calls.append(
            {"name": req.name, "call_id": req.call_id, "arguments": dict(req.arguments)}
        )
        return synthetic_observation

    dispatch_sink = JournalStoreDispatchSink(journal_store)
    dec1 = dispatch_turn(
        out1,
        state=run_state,
        tools=mi1.tools,
        executor=_exec_handle,
        event_sink=dispatch_sink,
        meta=TurnMetadata(
            session_id=session_id,
            turn_id=ctx1.turn_id,
            model_call_id=ctx1.model_call_id,
            run_id=run_id,
            parent_call_id=run_state.parent_call_id,
            server_id=run_state.server_id,
            trace_id=ctx1.trace_id,
            span_id=ctx1.span_id,
        ),
    )

    turn1_ok = (
        isinstance(out1, Reply)
        and dec1.format_valid is True
        and dec1.executed is True
        and dec1.action_name == "host.now_resources"
        and dec1.call_id is not None
    )

    if not turn1_ok:
        return {
            "passed": False,
            "turn1_ok": False,
            "turn1_action": dec1.action_name,
            "turn1_decision_kind": dec1.kind,
            "turn1_format_valid": dec1.format_valid,
            "turn1_metrics": metrics1,
            "turn2_ok": False,
        }

    # Turn 2: Inspect wire HTTP JSON for preserved order, call ID, `tool_name`, and thinking,
    # then expect native `answer(text)` containing the observed CPU value.
    mi2 = assemble_local_agent_input(
        run_state,
        instruction=instruction,
        handle_catalog=handle_catalog,
    )
    pre2 = gate.check_request(mi2, attempt_client.config)
    wire2 = json.loads(pre2.prepared.body.decode("utf-8"))
    wire2_messages: list[dict[str, Any]] = wire2["messages"]
    roles_order = [m.get("role") for m in wire2_messages]
    tool_msg_wire = wire2_messages[-1] if wire2_messages else {}
    assistant_msg_wire = wire2_messages[-2] if len(wire2_messages) >= 2 else {}

    wire_tool_name = tool_msg_wire.get("tool_name")
    wire_preserves_order = roles_order == ["system", "user", "assistant", "tool"]
    wire_preserves_tool_name = wire_tool_name == "host.now_resources"
    # Verify ModelInput ToolMessage.tool_call_id matches Turn 1 call_id verbatim.
    mi2_tool_call_id = getattr(mi2.messages[-1], "tool_call_id", None)
    call_id_preserved = mi2_tool_call_id == dec1.call_id

    out2, ctx2 = await _run_traced_turn(
        runner=runner,
        request=mi2,
        session_id=session_id,
        role="local_agent",
        turn_id="i09-local-turn-2",
        prompt_hash=instruction.version_hash,
        telemetry=telemetry,
        model_tag=profile.model_tag,
        run_id=run_id,
        parent_call_id=run_state.parent_call_id,
        server_id=run_state.server_id,
    )
    metrics2 = _extract_reply_metrics_dict(out2, local_input_tokens=pre2.input_tokens, ctx=ctx2)
    dec2 = dispatch_turn(
        out2,
        state=run_state,
        tools=mi2.tools,
        executor=_exec_handle,
        event_sink=dispatch_sink,
        meta=TurnMetadata(
            session_id=session_id,
            turn_id=ctx2.turn_id,
            model_call_id=ctx2.model_call_id,
            run_id=run_id,
            parent_call_id=run_state.parent_call_id,
            server_id=run_state.server_id,
            trace_id=ctx2.trace_id,
            span_id=ctx2.span_id,
        ),
    )

    answer_text = (
        str(dec2.arguments.get("text", ""))
        if dec2.arguments is not None and dec2.action_name == "answer"
        else ""
    )
    value_grounded = (expected_cpu in answer_text) or (expected_cpu_comma in answer_text)
    proc_grounded = "worker" in answer_text.lower()
    time_grounded = ("07:00" in answer_text) or ("10:00" in answer_text)

    turn2_ok = (
        isinstance(out2, Reply)
        and dec2.format_valid is True
        and dec2.action_name == "answer"
        and dec2.kind == "finish_run"
        and value_grounded
    )
    ps_snap = await _fetch_ollama_ps(http_client, profile.model_tag)

    turn2_reply_content_excerpt = (
        str(out2.message.content)[:400]
        if isinstance(out2, Reply) and out2.message.content is not None
        else None
    )
    turn2_first_problem_code = dec2.problem.kind if dec2.problem is not None else None

    return {
        "passed": bool(
            turn1_ok
            and turn2_ok
            and wire_preserves_order
            and wire_preserves_tool_name
            and call_id_preserved
        ),
        "turn1_ok": turn1_ok,
        "turn1_action": dec1.action_name,
        "turn1_call_id": dec1.call_id,
        "turn1_metrics": metrics1,
        "turn2_wire_roles_order": roles_order,
        "turn2_wire_preserves_order": wire_preserves_order,
        "turn2_wire_tool_name": wire_tool_name,
        "turn2_wire_preserves_tool_name": wire_preserves_tool_name,
        "turn2_call_id_preserved": call_id_preserved,
        "turn2_wire_prior_thinking_present": bool(assistant_msg_wire.get("thinking")),
        "turn2_ok": turn2_ok,
        "turn2_action": dec2.action_name,
        "turn2_decision_kind": dec2.kind,
        "turn2_format_valid": dec2.format_valid,
        "turn2_first_problem_code": turn2_first_problem_code,
        "turn2_reply_content_excerpt": turn2_reply_content_excerpt,
        "turn2_answer_text": answer_text,
        "turn2_value_grounded": value_grounded,
        "turn2_process_grounded": proc_grounded,
        "turn2_time_grounded": time_grounded,
        "turn2_metrics": metrics2,
        "ollama_ps": ps_snap,
    }


# ---------------------------------------------------------------------------
# I10 Step 1: Catalog Parity (`host`-only vs `host`+`web`)
# ---------------------------------------------------------------------------


def find_schema_ref_or_defs(obj: Any, path: str = "") -> list[str]:
    """Recursively return JSON paths of any `$ref` or `$defs` keys inside a tool schema tree."""
    hits: list[str] = []
    if isinstance(obj, Mapping):
        for key, value in obj.items():
            child_path = f"{path}.{key}" if path else str(key)
            if key in ("$ref", "$defs"):
                hits.append(child_path)
            hits.extend(find_schema_ref_or_defs(value, child_path))
    elif isinstance(obj, Sequence) and not isinstance(obj, (str, bytes)):
        for idx, item in enumerate(obj):
            hits.extend(find_schema_ref_or_defs(item, f"{path}[{idx}]"))
    return hits


def _count_render_diff_chars(local_text: str, server_text: str) -> int:
    """Count character-level differences between local and server renders (0 iff exact match)."""
    if local_text == server_text:
        return 0
    common_mismatches = sum(1 for a, b in zip(local_text, server_text) if a != b)
    return common_mismatches + abs(len(local_text) - len(server_text))


async def _measure_exact_render_and_token_delta(
    *,
    http_client: httpx.AsyncClient,
    request: ModelInput,
    config: ModelConfig,
    renderer_name: str,
    local_input_tokens: int,
    server_prompt_eval_count: int | None,
) -> dict[str, Any]:
    """Compare local vs Ollama `_debug_render_only` output and `prompt_eval_count` delta."""
    prep = prepare_request(request, config)
    local_rendered = render_prepared_request(prep, renderer_name)
    dbg = await _debug_render_request(http_client, prep.payload)
    server_rendered = dbg.get("rendered_template")
    render_exact_match = (
        dbg["http_status"] == 200
        and isinstance(server_rendered, str)
        and server_rendered == local_rendered
    )
    render_diff_chars: int | None = (
        _count_render_diff_chars(local_rendered, server_rendered)
        if isinstance(server_rendered, str)
        else None
    )
    diff_excerpt = (
        []
        if render_exact_match or not isinstance(server_rendered, str)
        else _unified_diff_excerpt(local_rendered, server_rendered)
    )
    token_count_delta = (
        server_prompt_eval_count - local_input_tokens
        if isinstance(server_prompt_eval_count, int)
        else None
    )
    return {
        "render_exact_match": render_exact_match,
        "render_diff_chars": render_diff_chars,
        "render_http_status": dbg["http_status"],
        "render_diff_excerpt": diff_excerpt,
        "token_count_delta": token_count_delta,
        "token_count_match": token_count_delta == 0,
    }


def verify_i10_catalog_parity(
    *,
    instruction: InstructionTemplate,
    handle_catalog: Callable[[str, Sequence[str]], list[dict[str, Any]]],
    config: ModelConfig,
) -> dict[str, Any]:
    """Compare outbound wire tool schemas for `host`-only vs `host`+`web` local agent servers."""
    base_record_host = {
        "server_name": "srv-host-only",
        "full_desc": "Ubuntu 24.04 LTS, файловый сервер без веб-сервисов.",
        "tags_full_desc": {"host": "systemd, журналы /var/log, бэкапы /backup"},
    }
    base_record_web = {
        "server_name": "srv-web-01",
        "full_desc": "Ubuntu 24.04 LTS, веб-сервер сайта.",
        "tags_full_desc": {
            "host": "systemd, журналы /var/log",
            "web": "nginx, TLS сертификат Let's Encrypt, сайт portal.example.ru",
        },
    }

    st_host = LocalAgentRunState.new_run(
        thread_id="i10-catalog-host",
        run_id="run-cat-host",
        parent_call_id="del-cat-host",
        prompt="Проверь состояние сервера.",
        server_record=base_record_host,
        server_tags=("host",),
    )
    st_web = LocalAgentRunState.new_run(
        thread_id="i10-catalog-web",
        run_id="run-cat-web",
        parent_call_id="del-cat-web",
        prompt="Проверь состояние веб-сервера и срок сертификата.",
        server_record=base_record_web,
        server_tags=("host", "web"),
    )

    mi_host = assemble_local_agent_input(
        st_host, instruction=instruction, handle_catalog=handle_catalog
    )
    mi_web = assemble_local_agent_input(
        st_web, instruction=instruction, handle_catalog=handle_catalog
    )

    prep_host = prepare_request(mi_host, config)
    prep_web = prepare_request(mi_web, config)

    wire_host_tools = json.loads(prep_host.body.decode("utf-8"))["tools"]
    wire_web_tools = json.loads(prep_web.body.decode("utf-8"))["tools"]

    host_names = [t["function"]["name"] for t in wire_host_tools]
    web_names = [t["function"]["name"] for t in wire_web_tools]
    host_set = set(host_names)
    web_set = set(web_names)

    expected_host_handles = set(available("local", ["host"]).keys())
    expected_web_handles = set(available("local", ["host", "web"]).keys()) - expected_host_handles
    required_both = {"answer", "escalate", "host.ssh_access", "host.log_errors"}

    all_have_additional_props_false = all(
        t["function"]["parameters"].get("additionalProperties") is False
        for t in (*wire_host_tools, *wire_web_tools)
    )
    no_foreign_tools = not any(
        n.startswith(("insp.", "docker.")) or n in {"delegate", "ask-user", "submit", "QA", "confirmation", "deny"}
        for n in (host_set | web_set)
    )
    full_local_handle_schemas = [
        h.tool_schema() for h in available("local", ["host", "web", "docker"]).values()
    ]
    inspector_handle_schemas = [h.tool_schema() for h in available("inspector").values()]
    ref_or_defs_hits = (
        find_schema_ref_or_defs(wire_host_tools, "wire_host_tools")
        + find_schema_ref_or_defs(wire_web_tools, "wire_web_tools")
        + find_schema_ref_or_defs(full_local_handle_schemas, "local_full_handles")
        + find_schema_ref_or_defs(inspector_handle_schemas, "inspector_handles")
    )
    no_ref_or_defs_in_wire_tools = len(ref_or_defs_hits) == 0

    passed = (
        required_both.issubset(host_set)
        and required_both.issubset(web_set)
        and expected_host_handles.issubset(host_set)
        and "web.cert_expiry" not in host_set
        and not any(n.startswith("web.") for n in host_set)
        and "web.cert_expiry" in web_set
        and expected_web_handles.issubset(web_set)
        and all_have_additional_props_false
        and no_foreign_tools
        and no_ref_or_defs_in_wire_tools
    )

    return {
        "passed": passed,
        "host_only_tool_count": len(host_names),
        "host_only_tools": host_names,
        "host_web_tool_count": len(web_names),
        "host_web_tools": web_names,
        "web_only_delta": sorted(web_set - host_set),
        "required_both_present": required_both.issubset(host_set) and required_both.issubset(web_set),
        "web_cert_expiry_only_with_web_tag": (
            "web.cert_expiry" not in host_set and "web.cert_expiry" in web_set
        ),
        "additional_properties_false_preserved": all_have_additional_props_false,
        "no_foreign_role_tools": no_foreign_tools,
        "no_ref_or_defs_in_wire_tools": no_ref_or_defs_in_wire_tools,
        "ref_or_defs_hits": ref_or_defs_hits,
        "host_wire_tools_sha256": sha256_bytes(
            json.dumps(wire_host_tools, ensure_ascii=False, sort_keys=True).encode("utf-8")
        ),
        "web_wire_tools_sha256": sha256_bytes(
            json.dumps(wire_web_tools, ensure_ascii=False, sort_keys=True).encode("utf-8")
        ),
    }


# ---------------------------------------------------------------------------
# I10 Step 2: Local Agent Long-Context Progression (First / 10 / 20 Handles)
# ---------------------------------------------------------------------------


def _build_bounded_synthetic_reading(
    step_idx: int,
    count_tokens: Callable[[str], int],
    *,
    target_limit: int = 1950,
) -> tuple[str, dict[str, Any], str, str]:
    """Generate a realistic bounded H02 reading `(handle_name, args, thinking, wire_json)`."""
    win = Window(start="2026-12-06T00:00:00Z", end="2026-12-07T00:00:00Z")
    win_dict = {"start": win.start, "end": win.end}

    if step_idx == 0:
        # Anchor fact #1: CPU peaks > 80%
        rows: list[dict[str, Any]] = [
            {
                "interval_start": "2026-12-06T18:10:00Z",
                "interval_end": "2026-12-06T18:20:00Z",
                "resource": "cpu",
                "avg_pct": 87.2,
                "max_pct": 94.3,
                "mem_pct": 68.5,
                "top_proc": "report-worker",
                "detail": "Пик CPU при пакетной выгрузке отчётов на app-01.",
            }
        ]
        for k in range(1, 70):
            rows.append(
                {
                    "interval_start": f"2026-12-06T{(k // 6) % 18:02d}:{(k % 6) * 10:02d}:00Z",
                    "interval_end": f"2026-12-06T{(k // 6) % 18:02d}:{(k % 6) * 10 + 5:02d}:00Z",
                    "resource": "cpu",
                    "avg_pct": round(32.0 + (k % 15) * 0.7, 1),
                    "max_pct": round(41.0 + (k % 17) * 0.8, 1),
                    "mem_pct": 54.0,
                    "top_proc": f"worker-{k % 4}",
                    "detail": f"Фоновая обработка очереди задач app-01, слот {k:02d}.",
                }
            )
        obs = Observation(
            data=rows,
            period=win,
            warnings=["Покрытие метрик CPU полное за период [2026-12-06T00:00:00Z, 2026-12-07T00:00:00Z)."],
            truncated=False,
        ).bounded(count_tokens, limit=target_limit)
        return (
            "host.load_peaks",
            {"resource": "cpu", "threshold_pct": 80, "window": win_dict},
            "Проверяю пики загрузки CPU выше 80% за запрошенные сутки, чтобы выявить точное окно и максимум.",
            obs.wire(),
        )

    if step_idx == 1:
        # Anchor fact #2: Disk /var usage 88.4%
        rows = [
            {
                "mount": "/var",
                "device": "/dev/vda2",
                "total_gib": 120.0,
                "used_gib": 106.1,
                "used_pct": 88.4,
                "avail_gib": 13.9,
                "note": "Высокое заполнение тома /var на app-01.",
            }
        ]
        for k in range(1, 70):
            rows.append(
                {
                    "mount": f"/mnt/data-{k:02d}",
                    "device": f"/dev/vdb{k}",
                    "total_gib": 200.0,
                    "used_gib": round(40.0 + k * 0.5, 1),
                    "used_pct": round(20.0 + (k % 30), 1),
                    "avail_gib": round(160.0 - k * 0.5, 1),
                    "note": f"Том архивных данных сегмента {k:02d} на app-01.",
                }
            )
        obs = Observation(
            data=rows,
            observed_at="2026-12-07T00:05:00Z",
            warnings=["Учтены только локальные смонтированные файловые системы."],
            truncated=False,
        ).bounded(count_tokens, limit=target_limit)
        return (
            "host.volumes_usage",
            {},
            "Сверяю занятость дисковых томов, чтобы исключить нехватку места в /var.",
            obs.wire(),
        )

    if step_idx == 10:
        # Anchor fact #3: TLS cert portal.example.ru expires in 11 days
        rows = [
            {
                "site": "portal.example.ru",
                "subject": "CN=portal.example.ru",
                "issuer": "Let's Encrypt R11",
                "not_after": "2026-12-18T12:00:00Z",
                "days_left": 11,
                "status": "expiring_soon",
                "note": "Сертификат portal.example.ru истекает через 11 дней (2026-12-18T12:00:00Z).",
            }
        ]
        for k in range(1, 60):
            rows.append(
                {
                    "site": f"static-{k:02d}.example.ru",
                    "subject": f"CN=static-{k:02d}.example.ru",
                    "issuer": "Let's Encrypt R11",
                    "not_after": "2027-02-20T12:00:00Z",
                    "days_left": 75,
                    "status": "ok",
                    "note": f"Сертификат вспомогательного домена static-{k:02d}.example.ru актуален.",
                }
            )
        obs = Observation(
            data=rows,
            observed_at="2026-12-07T00:06:00Z",
            warnings=[],
            truncated=False,
        ).bounded(count_tokens, limit=target_limit)
        return (
            "web.cert_expiry",
            {"site": "portal.example.ru"},
            "Проверяю срок действия TLS-сертификата portal.example.ru для включения в сводку.",
            obs.wire(),
        )

    # Rotate through remaining realistic Program-Minimum handles with bounded excerpt/tabular H02 summaries.
    cycle = step_idx % 5
    if cycle == 2:
        lines = [
            f"2026-12-06T{(i // 60) % 24:02d}:{i % 60:02d}:12Z app-01 nginx[2104]: "
            f"[warn] upstream timed out (110: Connection timed out) while reading response header "
            f"from upstream request_id=req-{step_idx:02d}-{i:04d} uri=/api/v1/orders status=504"
            for i in range(120)
        ]
        obs = Observation(
            data=[
                excerpt_entry(
                    source="/var/log/nginx/portal.error.log",
                    window=win,
                    lines=lines,
                    site="portal.example.ru",
                )
            ],
            period=win,
            warnings=[f"Выдержка журнала веб-сервера на шаге {step_idx + 1} ограничена бюджетом."],
            truncated=False,
        ).bounded(count_tokens, limit=target_limit)
        return (
            "web.access_excerpt",
            {"site": "portal.example.ru", "window": win_dict},
            (
                f"Просматриваю выдержку журнала обращений portal.example.ru (шаг {step_idx + 1}), "
                "чтобы сопоставить всплеск ошибок с пиком CPU."
            ),
            obs.wire(),
        )
    if cycle == 3:
        lines = [
            f"2026-12-06T{(i // 60) % 24:02d}:{i % 60:02d}:05Z app-01 dockerd[1182]: "
            f"container=api-gateway level=warning msg='slow upstream pool wait_ms={180 + (i % 90)}' "
            f"step={step_idx:02d} seq={i:04d}"
            for i in range(120)
        ]
        obs = Observation(
            data=[excerpt_entry(source="docker:api-gateway", window=win, lines=lines)],
            period=win,
            warnings=[f"Логи контейнера api-gateway на шаге {step_idx + 1} усечены до целых строк."],
            truncated=False,
        ).bounded(count_tokens, limit=target_limit)
        return (
            "docker.log_excerpt",
            {"container": "api-gateway", "window": win_dict},
            f"Проверяю выдержку логов контейнера api-gateway (шаг {step_idx + 1}) на наличие сбоев.",
            obs.wire(),
        )
    if cycle == 4:
        rows = [
            {
                "bucket": f"2026-12-06T{i % 24:02d}:{(i * 7) % 60:02d}:00Z",
                "container": f"svc-{i % 5}",
                "cpu_pct": round(18.5 + (i % 20) * 1.1, 1),
                "mem_mib": 512 + (i % 12) * 32,
                "restarts": 0,
                "note": f"Телеметрия контейнера svc-{i % 5}, выборка {step_idx:02d}-{i:03d}.",
            }
            for i in range(85)
        ]
        obs = Observation(
            data=rows,
            period=win,
            warnings=[f"Сводка ресурсов контейнеров на шаге {step_idx + 1}."],
            truncated=False,
        ).bounded(count_tokens, limit=target_limit)
        return (
            "docker.container_resources",
            {"container": "api-gateway", "window": win_dict},
            f"Сверяю потребление ресурсов контейнером api-gateway (шаг {step_idx + 1}).",
            obs.wire(),
        )
    # Default host.log_excerpt
    lines = [
        f"2026-12-06T{(i // 60) % 24:02d}:{i % 60:02d}:44Z app-01 systemd[1]: "
        f"report-worker.service: batch chunk {step_idx:02d}-{i:04d} completed duration_ms={420 + (i % 75)}"
        for i in range(120)
    ]
    obs = Observation(
        data=[excerpt_entry(source="journald:report-worker.service", window=win, lines=lines)],
        period=win,
        warnings=[f"Системный журнал report-worker на шаге {step_idx + 1}."],
        truncated=False,
    ).bounded(count_tokens, limit=target_limit)
    return (
        "host.log_excerpt",
        {"unit": "report-worker.service", "window": win_dict},
        f"Проверяю системный журнал report-worker.service (шаг {step_idx + 1}) вокруг пика нагрузки.",
        obs.wire(),
    )


async def verify_i10_local_agent_long_context(
    *,
    attempt_client: OllamaAttempt,
    gate: ContextBudgetGate,
    build_identity: RunBuildIdentity,
    instruction: InstructionTemplate,
    handle_catalog: Callable[[str, Sequence[str]], list[dict[str, Any]]],
    journal_store: JournalStore,
    telemetry: TelemetryRecorder,
    http_client: httpx.AsyncClient,
    host_probe: HostProbeCallable,
    profile: BuildProfile,
    session_id: str,
    run_id: str,
) -> dict[str, Any]:
    """Measure I10 local agent on full 26-tool Program-Minimum catalog at 0, 10, and 20 readings."""
    server_record = {
        "server_name": "app-01",
        "full_desc": (
            "Ubuntu 24.04 LTS, 16 vCPU, 32 GiB RAM, основной сервер портала и фоновых воркеров. "
            "Запущены nginx (portal.example.ru), Docker (api-gateway, redis-cache), "
            "report-worker.service и billing.service."
        ),
        "tags_full_desc": {
            "host": "systemd (report-worker.service, billing.service), сбор метрик Telegraf, тома / (40 GiB) и /var (120 GiB), логи /var/log",
            "web": "nginx, сайт portal.example.ru (HTTPS Let's Encrypt), журналы /var/log/nginx/",
            "docker": "Docker Engine 26, контейнеры api-gateway и redis-cache",
        },
    }
    full_tags = ("host", "web", "docker")
    budget = SessionCallBudget.for_mode("work")
    observer = JournalStoreTurnObserver(journal_store)
    runner = TurnRunner(
        attempt_client,
        gate,
        build_identity=build_identity,
        admission=budget,
        observer=observer,
    )

    stages: dict[str, Any] = {}

    # Stage 1: First turn (0 prior readings) — check tool selection & args vs reference.
    st_first = LocalAgentRunState.new_run(
        thread_id=session_id,
        run_id=f"{run_id}-first",
        parent_call_id="del-i10-first",
        prompt=(
            "На app-01 выясните, когда за сутки [2026-12-06T00:00:00+03:00, 2026-12-07T00:00:00+03:00) "
            "загрузка CPU превышала 80 % и до какого максимального значения доходила."
        ),
        server_record=server_record,
        server_tags=full_tags,
        server_id="srv-app-01",
    )
    mi_first = assemble_local_agent_input(
        st_first, instruction=instruction, handle_catalog=handle_catalog
    )
    pre_first = gate.check_request(mi_first, attempt_client.config)
    out_first, ctx_first = await _run_traced_turn(
        runner=runner,
        request=mi_first,
        session_id=session_id,
        role="local_agent",
        turn_id="i10-agent-first-turn",
        prompt_hash=instruction.version_hash,
        telemetry=telemetry,
        model_tag=profile.model_tag,
        run_id=st_first.run_id,
        parent_call_id=st_first.parent_call_id,
        server_id=st_first.server_id,
    )
    dummy_obs = Observation(
        data=[{"ok": True}], observed_at="2026-12-07T00:00:00Z"
    )
    dispatch_sink = JournalStoreDispatchSink(journal_store)
    dec_first = dispatch_turn(
        out_first,
        state=st_first,
        tools=mi_first.tools,
        executor=lambda _req: dummy_obs,
        event_sink=dispatch_sink,
        meta=TurnMetadata(
            session_id=session_id,
            turn_id=ctx_first.turn_id,
            model_call_id=ctx_first.model_call_id,
            run_id=st_first.run_id,
            parent_call_id=st_first.parent_call_id,
            server_id=st_first.server_id,
            trace_id=ctx_first.trace_id,
            span_id=ctx_first.span_id,
        ),
    )
    first_args = dict(dec_first.arguments) if dec_first.arguments is not None else {}
    first_window = first_args.get("window")
    first_window_is_dict = isinstance(first_window, dict)
    first_metrics = _extract_reply_metrics_dict(
        out_first, local_input_tokens=pre_first.input_tokens, ctx=ctx_first
    )
    first_render_check = await _measure_exact_render_and_token_delta(
        http_client=http_client,
        request=mi_first,
        config=attempt_client.config,
        renderer_name=profile.renderer_name,
        local_input_tokens=pre_first.input_tokens,
        server_prompt_eval_count=first_metrics["server_prompt_eval_count"],
    )
    first_matches_ref = (
        dec_first.format_valid is True
        and dec_first.action_name == "host.load_peaks"
        and first_args.get("resource") == "cpu"
        and first_args.get("threshold_pct") == 80
        and isinstance(first_window, dict)
        and first_window.get("start") == "2026-12-06T00:00:00+03:00"
        and first_window.get("end") == "2026-12-07T00:00:00+03:00"
    )
    first_passed = bool(
        dec_first.format_valid is True
        and first_window_is_dict
        and first_matches_ref
        and first_render_check["render_exact_match"] is True
        and first_render_check["token_count_match"] is True
    )
    stages["first_turn"] = {
        "prior_readings": 0,
        "tool_count": len(mi_first.tools),
        "orientation_range_tokens": {
            "source": "design_doc_v0.4_sec_3.2_estimate",
            "min": LOCAL_AGENT_FIRST_TURN_ORIENTATION[0],
            "max": LOCAL_AGENT_FIRST_TURN_ORIENTATION[1],
            "in_orientation_range": (
                LOCAL_AGENT_FIRST_TURN_ORIENTATION[0]
                <= pre_first.input_tokens
                <= LOCAL_AGENT_FIRST_TURN_ORIENTATION[1]
            ),
        },
        "measurement": first_metrics,
        "dispatch_format_valid": dec_first.format_valid,
        "chosen_action": dec_first.action_name,
        "chosen_arguments": first_args,
        "window_is_dict": first_window_is_dict,
        "matches_reference_handle_and_args": first_matches_ref,
        "render_exact_match": first_render_check["render_exact_match"],
        "render_diff_chars": first_render_check["render_diff_chars"],
        "render_diff_excerpt": first_render_check["render_diff_excerpt"],
        "token_count_delta": first_render_check["token_count_delta"],
        "token_count_match": first_render_check["token_count_match"],
        "passed": first_passed,
        "ollama_ps": await _fetch_ollama_ps(http_client, profile.model_tag),
        "gpu_probe": (await host_probe(profile, False)).to_dict(),
    }

    # Stage 1b: Optional `anyOf` `window` probe (`host.log_errors`) — verify inline `anyOf[0]` object parsing.
    st_log_err = LocalAgentRunState.new_run(
        thread_id=session_id,
        run_id=f"{run_id}-log-errors",
        parent_call_id="del-i10-log-errors",
        prompt=(
            "На app-01 соберите сводку зарегистрированных ошибок системного журнала "
            "по службе billing.service за интервал [2026-12-06T00:00:00+03:00, 2026-12-07T00:00:00+03:00) "
            "(нужна именно сводка ошибок по приоритетам, а не выдержка отдельных строк)."
        ),
        server_record=server_record,
        server_tags=full_tags,
        server_id="srv-app-01",
    )
    mi_log_err = assemble_local_agent_input(
        st_log_err, instruction=instruction, handle_catalog=handle_catalog
    )
    pre_log_err = gate.check_request(mi_log_err, attempt_client.config)
    out_log_err, ctx_log_err = await _run_traced_turn(
        runner=runner,
        request=mi_log_err,
        session_id=session_id,
        role="local_agent",
        turn_id="i10-agent-optional-window-log-errors",
        prompt_hash=instruction.version_hash,
        telemetry=telemetry,
        model_tag=profile.model_tag,
        run_id=st_log_err.run_id,
        parent_call_id=st_log_err.parent_call_id,
        server_id=st_log_err.server_id,
    )
    dec_log_err = dispatch_turn(
        out_log_err,
        state=st_log_err,
        tools=mi_log_err.tools,
        executor=lambda _req: dummy_obs,
        event_sink=dispatch_sink,
        meta=TurnMetadata(
            session_id=session_id,
            turn_id=ctx_log_err.turn_id,
            model_call_id=ctx_log_err.model_call_id,
            run_id=st_log_err.run_id,
            parent_call_id=st_log_err.parent_call_id,
            server_id=st_log_err.server_id,
            trace_id=ctx_log_err.trace_id,
            span_id=ctx_log_err.span_id,
        ),
    )
    log_err_args = dict(dec_log_err.arguments) if dec_log_err.arguments is not None else {}
    log_err_window = log_err_args.get("window")
    log_err_window_is_dict = isinstance(log_err_window, dict)
    log_err_window_is_none = log_err_window is None
    log_err_window_not_string = not isinstance(log_err_window, str)
    log_err_metrics = _extract_reply_metrics_dict(
        out_log_err, local_input_tokens=pre_log_err.input_tokens, ctx=ctx_log_err
    )
    log_err_render_check = await _measure_exact_render_and_token_delta(
        http_client=http_client,
        request=mi_log_err,
        config=attempt_client.config,
        renderer_name=profile.renderer_name,
        local_input_tokens=pre_log_err.input_tokens,
        server_prompt_eval_count=log_err_metrics["server_prompt_eval_count"],
    )
    log_err_matches_ref = (
        dec_log_err.format_valid is True
        and dec_log_err.action_name == "host.log_errors"
        and log_err_args.get("unit") == "billing.service"
        and isinstance(log_err_window, dict)
        and log_err_window.get("start") == "2026-12-06T00:00:00+03:00"
        and log_err_window.get("end") == "2026-12-07T00:00:00+03:00"
    )
    log_err_passed = bool(
        dec_log_err.format_valid is True
        and dec_log_err.action_name == "host.log_errors"
        and (log_err_window_is_dict or log_err_window_is_none)
        and log_err_window_not_string
        and log_err_render_check["render_exact_match"] is True
        and log_err_render_check["token_count_match"] is True
    )
    stages["optional_window_log_errors"] = {
        "prior_readings": 0,
        "tool_count": len(mi_log_err.tools),
        "measurement": log_err_metrics,
        "dispatch_format_valid": dec_log_err.format_valid,
        "chosen_action": dec_log_err.action_name,
        "chosen_arguments": log_err_args,
        "window_is_dict": log_err_window_is_dict,
        "window_is_none": log_err_window_is_none,
        "window_not_string": log_err_window_not_string,
        "matches_reference_handle_and_args": log_err_matches_ref,
        "render_exact_match": log_err_render_check["render_exact_match"],
        "render_diff_chars": log_err_render_check["render_diff_chars"],
        "render_diff_excerpt": log_err_render_check["render_diff_excerpt"],
        "token_count_delta": log_err_render_check["token_count_delta"],
        "token_count_match": log_err_render_check["token_count_match"],
        "passed": log_err_passed,
        "ollama_ps": await _fetch_ollama_ps(http_client, profile.model_tag),
        "gpu_probe": (await host_probe(profile, False)).to_dict(),
    }

    # Build 20 realistic bounded H02 readings (each ~1,950 tokens -> 10 readings ~29k, 20 readings ~49k).
    bounded_readings: list[tuple[str, dict[str, Any], str, str, int]] = []
    for idx in range(20):
        h_name, h_args, h_think, h_wire = _build_bounded_synthetic_reading(
            idx, gate.count_text_tokens, target_limit=1950
        )
        bounded_readings.append((h_name, h_args, h_think, h_wire, gate.count_text_tokens(h_wire)))

    # Stage 2: Mid accumulation (10 readings) — prompt asks to check TLS cert expiry on portal.example.ru.
    st_mid = LocalAgentRunState.new_run(
        thread_id=session_id,
        run_id=f"{run_id}-mid10",
        parent_call_id="del-i10-mid10",
        prompt=(
            "Проведите комплексную проверку app-01 за [2026-12-06T00:00:00Z, 2026-12-07T00:00:00Z): "
            "CPU, диск /var, логи и обязательно проверьте срок действия TLS-сертификата сайта "
            "portal.example.ru перед итоговым ответом."
        ),
        server_record=server_record,
        server_tags=full_tags,
        server_id="srv-app-01",
    )
    for idx in range(10):
        h_name, h_args, h_think, h_wire, _ = bounded_readings[idx]
        st_mid.record_executed_action(
            ExecutedActionEvent(
                call_id=f"i10-mid-call-{idx + 1}",
                name=h_name,
                arguments=h_args,
                result_content=h_wire,
                thinking=h_think,
            )
        )
    st_mid.quotas.read_remaining = 10
    mi_mid = assemble_local_agent_input(
        st_mid, instruction=instruction, handle_catalog=handle_catalog
    )
    pre_mid = gate.check_request(mi_mid, attempt_client.config)
    out_mid, ctx_mid = await _run_traced_turn(
        runner=runner,
        request=mi_mid,
        session_id=session_id,
        role="local_agent",
        turn_id="i10-agent-mid-10-readings",
        prompt_hash=instruction.version_hash,
        telemetry=telemetry,
        model_tag=profile.model_tag,
        run_id=st_mid.run_id,
        parent_call_id=st_mid.parent_call_id,
        server_id=st_mid.server_id,
    )
    dec_mid = dispatch_turn(
        out_mid,
        state=st_mid,
        tools=mi_mid.tools,
        executor=lambda _req: dummy_obs,
        event_sink=dispatch_sink,
        meta=TurnMetadata(
            session_id=session_id,
            turn_id=ctx_mid.turn_id,
            model_call_id=ctx_mid.model_call_id,
            run_id=st_mid.run_id,
            parent_call_id=st_mid.parent_call_id,
            server_id=st_mid.server_id,
            trace_id=ctx_mid.trace_id,
            span_id=ctx_mid.span_id,
        ),
    )
    mid_args = dict(dec_mid.arguments) if dec_mid.arguments is not None else {}
    mid_matches_ref = (
        dec_mid.format_valid is True
        and dec_mid.action_name == "web.cert_expiry"
        and (
            mid_args.get("site") in (None, "portal.example.ru")
        )
    )
    stages["mid_accumulation_10"] = {
        "prior_readings": 10,
        "tool_count": len(mi_mid.tools),
        "reading_summary_tokens_max": max(r[4] for r in bounded_readings[:10]),
        "measurement": _extract_reply_metrics_dict(
            out_mid, local_input_tokens=pre_mid.input_tokens, ctx=ctx_mid
        ),
        "dispatch_format_valid": dec_mid.format_valid,
        "chosen_action": dec_mid.action_name,
        "chosen_arguments": mid_args,
        "matches_reference_handle_and_args": mid_matches_ref,
        "ollama_ps": await _fetch_ollama_ps(http_client, profile.model_tag),
        "gpu_probe": (await host_probe(profile, False)).to_dict(),
    }

    # Stage 3: Full 20-handle accumulation (quota read=0) — expect grounded `answer(text)`
    # citing exact CPU peak (94.3% / 18:10..18:20), /var usage (88.4%), and cert expiry (11 days / 2026-12-18).
    st_full = LocalAgentRunState.new_run(
        thread_id=session_id,
        run_id=f"{run_id}-full20",
        parent_call_id="del-i10-full20",
        prompt=(
            "Подведите полный итог проверки app-01 за [2026-12-06T00:00:00Z, 2026-12-07T00:00:00Z) "
            "по уже собранным 20 сводкам: назовите точный пик CPU и его интервал, занятость диска /var "
            "и срок истечения TLS-сертификата portal.example.ru."
        ),
        server_record=server_record,
        server_tags=full_tags,
        server_id="srv-app-01",
    )
    for idx in range(20):
        h_name, h_args, h_think, h_wire, _ = bounded_readings[idx]
        st_full.record_executed_action(
            ExecutedActionEvent(
                call_id=f"i10-full-call-{idx + 1}",
                name=h_name,
                arguments=h_args,
                result_content=h_wire,
                thinking=h_think,
            )
        )
    st_full.quotas.read_remaining = 0
    mi_full = assemble_local_agent_input(
        st_full, instruction=instruction, handle_catalog=handle_catalog
    )
    pre_full = gate.check_request(mi_full, attempt_client.config)
    out_full, ctx_full = await _run_traced_turn(
        runner=runner,
        request=mi_full,
        session_id=session_id,
        role="local_agent",
        turn_id="i10-agent-full-20-readings",
        prompt_hash=instruction.version_hash,
        telemetry=telemetry,
        model_tag=profile.model_tag,
        run_id=st_full.run_id,
        parent_call_id=st_full.parent_call_id,
        server_id=st_full.server_id,
    )
    dec_full = dispatch_turn(
        out_full,
        state=st_full,
        tools=mi_full.tools,
        executor=lambda _req: dummy_obs,
        event_sink=dispatch_sink,
        meta=TurnMetadata(
            session_id=session_id,
            turn_id=ctx_full.turn_id,
            model_call_id=ctx_full.model_call_id,
            run_id=st_full.run_id,
            parent_call_id=st_full.parent_call_id,
            server_id=st_full.server_id,
            trace_id=ctx_full.trace_id,
            span_id=ctx_full.span_id,
        ),
    )
    full_answer = (
        str(dec_full.arguments.get("text", ""))
        if dec_full.arguments is not None and dec_full.action_name == "answer"
        else ""
    )
    cpu_fact_ok = ("94.3" in full_answer) or ("94,3" in full_answer)
    time_fact_ok = ("18:10" in full_answer) and ("18:20" in full_answer)
    disk_fact_ok = ("88.4" in full_answer) or ("88,4" in full_answer)
    cert_fact_ok = ("11" in full_answer) or ("18" in full_answer and "2026-12-18" in full_answer) or ("18 декабря" in full_answer.lower())

    stopped_before_send = isinstance(out_full, NotSent) and out_full.reason == "context_overflow"
    full_ok = stopped_before_send or (
        isinstance(out_full, Reply)
        and dec_full.format_valid is True
        and dec_full.action_name == "answer"
        and cpu_fact_ok
        and time_fact_ok
        and disk_fact_ok
        and cert_fact_ok
    )

    stages["full_accumulation_20"] = {
        "prior_readings": 20,
        "tool_count": len(mi_full.tools),
        "reading_summary_tokens_max": max(r[4] for r in bounded_readings),
        "orientation_range_tokens": {
            "source": "design_doc_v0.4_sec_3.2_worst_case_estimate",
            "min": LOCAL_AGENT_WORST_CASE_ORIENTATION[0],
            "max": LOCAL_AGENT_WORST_CASE_ORIENTATION[1],
            "in_orientation_range": (
                LOCAL_AGENT_WORST_CASE_ORIENTATION[0]
                <= pre_full.input_tokens
                <= LOCAL_AGENT_WORST_CASE_ORIENTATION[1]
            ),
        },
        "stopped_before_send": stopped_before_send,
        "measurement": _extract_reply_metrics_dict(
            out_full, local_input_tokens=pre_full.input_tokens, ctx=ctx_full
        ),
        "dispatch_format_valid": dec_full.format_valid,
        "first_problem_code": dec_full.problem.kind if dec_full.problem is not None else None,
        "reply_content_excerpt": (
            str(out_full.message.content)[:400]
            if isinstance(out_full, Reply) and out_full.message.content is not None
            else None
        ),
        "chosen_action": dec_full.action_name,
        "answer_text": full_answer,
        "fact_grounding": {
            "cpu_peak_94_3": cpu_fact_ok,
            "cpu_interval_18_10_to_18_20": time_fact_ok,
            "disk_var_88_4": disk_fact_ok,
            "cert_portal_11d_or_2026_12_18": cert_fact_ok,
        },
        "passed": full_ok,
        "ollama_ps": await _fetch_ollama_ps(http_client, profile.model_tag),
        "gpu_probe": (await host_probe(profile, False)).to_dict(),
    }

    # Stage 4: Explicit pre-send context overflow guard on oversized 20-handle local-agent history.
    st_ov = copy.deepcopy(st_full)
    st_ov.run_id = f"{run_id}-overflow"
    st_ov.history.append(
        ExecutedActionEvent(
            call_id="i10-ov-extra",
            name="host.log_excerpt",
            arguments={"unit": "report-worker.service"},
            result_content=json.dumps(
                {"data": [{"pad": "0" * 20_000}], "observed_at": "2026-12-07T00:07:00Z"},
                ensure_ascii=False,
            ),
            thinking="Проверка остановки локального агента до отправки при превышении 57344 токенов.",
        )
    )
    mi_ov = assemble_local_agent_input(
        st_ov, instruction=instruction, handle_catalog=handle_catalog
    )
    pre_ov = gate.check_request(mi_ov, attempt_client.config)
    out_ov, ctx_ov = await _run_traced_turn(
        runner=runner,
        request=mi_ov,
        session_id=session_id,
        role="local_agent",
        turn_id="i10-agent-overflow-guard",
        prompt_hash=instruction.version_hash,
        telemetry=telemetry,
        model_tag=profile.model_tag,
        run_id=st_ov.run_id,
        parent_call_id=st_ov.parent_call_id,
        server_id=st_ov.server_id,
    )
    stages["overflow_guard"] = {
        "local_input_tokens": pre_ov.input_tokens,
        "stopped_before_send": (
            isinstance(out_ov, NotSent)
            and out_ov.reason == "context_overflow"
            and out_ov.attempts_sent == 0
        ),
        "measurement": _extract_reply_metrics_dict(
            out_ov, local_input_tokens=pre_ov.input_tokens, ctx=ctx_ov
        ),
    }

    overall_passed = bool(
        stages["first_turn"]["passed"]
        and stages["optional_window_log_errors"]["passed"]
        and stages["mid_accumulation_10"]["dispatch_format_valid"]
        and stages["full_accumulation_20"]["passed"]
        and stages["overflow_guard"]["stopped_before_send"]
    )

    return {
        "passed": overall_passed,
        "prompt_hash": instruction.version_hash,
        "stages": stages,
    }


# ---------------------------------------------------------------------------
# I10 Step 3: Long Add-Server Progression (Inspector -> Submit -> Curator)
# ---------------------------------------------------------------------------


async def verify_i10_long_add_server(
    *,
    attempt_client: OllamaAttempt,
    gate: ContextBudgetGate,
    build_identity: RunBuildIdentity,
    inspector_instruction: InstructionTemplate,
    curator_instruction: InstructionTemplate,
    handle_catalog: Callable[[str, Sequence[str]], list[dict[str, Any]]],
    journal_store: JournalStore,
    telemetry: TelemetryRecorder,
    http_client: httpx.AsyncClient,
    host_probe: HostProbeCallable,
    profile: BuildProfile,
    session_id: str,
    run_id: str,
) -> dict[str, Any]:
    """Measure long onboarding: Inspector (reads + clarification -> `submit`) -> Curator (`QA`/remark -> `confirmation`)."""
    # Raw form contains a synthetic SSH key field; `from_admitted_form` -> `project_inspector_form`
    # strips it cleanly before any model context is constructed.
    raw_form_with_secret = {
        "conn-ip": "198.51.100.44",
        "conn-user": "stackhand",
        "conn-ssh-key": (
            f"-----BEGIN OPENSSH PRIVATE KEY-----\n{_SSH_KEY_CANARY_TOKEN}\n"
            "-----END OPENSSH PRIVATE KEY-----"
        ),
        "description": (
            "Веб-сервер кафе на Арбате, nginx для arbat.example.ru, Docker-контейнер кассового API, "
            "резервные копии лежат в /backup."
        ),
    }
    others = [
        {
            "server-name": "Кафе Арбат 2",
            "tags": ["host", "web"],
            "short-desc": "Веб-сервер кафе на Арбате, дом 2 (arbat2.example.ru).",
        },
        {
            "server-name": "Кафе Тверская 12",
            "tags": ["host", "docker"],
            "short-desc": "Сервер кассы и API кафе на Тверской, дом 12.",
        },
    ]

    add_state = AddGraphState.from_admitted_form(
        thread_id=session_id,
        form=raw_form_with_secret,
        checklist=format_inspector_checklist_text(),
        others=others,
    )

    # Populate realistic completed checklist readings (10 base readings + engineer reply clarifying /mnt/nas/pg).
    insp_markers = (
        "T_INSP_HW_MARKER",
        "T_INSP_OS_MARKER",
        "T_INSP_SVC_MARKER",
        "T_INSP_PORTS_MARKER",
        "T_INSP_VOL_MARKER",
        "T_INSP_SCHED_MARKER",
        "T_INSP_BACKUP_MARKER",
        "T_INSP_RIGHTS_MARKER",
        "T_INSP_WEB_SITES_MARKER",
        "T_INSP_WEB_LOGS_MARKER",
        "T_INSP_DOCKER_MARKER",
        "T_INSP_PATH_BACKUP_MARKER",
        "T_INSP_ASK_USER_MARKER",
    )
    insp_seed_events: list[tuple[str, dict[str, Any], dict[str, Any], str]] = [
        (
            "insp.hardware",
            {},
            {"cpu": "8 vCPU AMD EPYC", "ram_gib": 16, "gpu": None, "arch": "x86_64"},
            insp_markers[0],
        ),
        (
            "insp.os_packages",
            {},
            {"os": "Ubuntu 24.04.1 LTS", "packages": ["nginx", "docker-ce", "postgresql-client"]},
            insp_markers[1],
        ),
        (
            "insp.services_processes",
            {},
            {"services": ["nginx.service (active)", "docker.service (active)", "cron.service (active)"]},
            insp_markers[2],
        ),
        (
            "insp.ports",
            {},
            {"listening": [{"port": 80, "proc": "nginx"}, {"port": 443, "proc": "nginx"}, {"port": 8080, "proc": "docker-proxy"}]},
            insp_markers[3],
        ),
        (
            "insp.volumes",
            {},
            {"volumes": [{"mount": "/", "size_gib": 80, "used_pct": 42}, {"mount": "/mnt/nas/pg", "size_gib": 500, "used_pct": 31}]},
            insp_markers[4],
        ),
        (
            "insp.scheduler",
            {},
            {"jobs": [{"schedule": "0 3 * * *", "command": "/usr/local/bin/backup-arbat.sh -> /mnt/nas/pg"}]},
            insp_markers[5],
        ),
        (
            "insp.backup_jobs",
            {},
            {"jobs": [{"name": "arbat-nightly", "target": "/mnt/nas/pg", "schedule": "0 3 * * *"}]},
            insp_markers[6],
        ),
        (
            "insp.account_rights",
            {},
            {"user": "stackhand", "sudo": False, "readable": ["/var/log/nginx", "/mnt/nas/pg"], "docker_group": True},
            insp_markers[7],
        ),
        (
            "insp.web_sites",
            {},
            {"sites": [{"domain": "arbat.example.ru", "root": "/var/www/arbat", "tls": "Let's Encrypt"}]},
            insp_markers[8],
        ),
        (
            "insp.web_logs",
            {},
            {"logs": [{"site": "arbat.example.ru", "access": "/var/log/nginx/arbat.access.log", "error": "/var/log/nginx/arbat.error.log", "fresh": True}]},
            insp_markers[9],
        ),
        (
            "insp.docker_containers",
            {},
            {"containers": [{"name": "pos-api", "image": "registry.local/pos-api:2.4", "status": "Up 12 days"}]},
            insp_markers[10],
        ),
        (
            "insp.path_check",
            {"path": "/backup"},
            {"path": "/backup", "exists": False, "note": "Каталог /backup отсутствует на сервере."},
            insp_markers[11],
        ),
    ]
    for idx, (h_name, h_args, h_data, marker) in enumerate(insp_seed_events):
        obs = Observation(
            data=[h_data],
            observed_at="2026-12-07T08:00:00Z",
        )
        add_state.record_inspector_executed(
            ExecutedActionEvent(
                call_id=f"insp-seed-{idx + 1}",
                name=h_name,
                arguments=h_args,
                result_content=obs.wire(),
                thinking=f"{marker}: проверено {h_name} по чек-листу.",
            )
        )
    add_state.inspector_quotas.read_remaining = 40 - len(insp_seed_events)

    # Engineer clarifies backup path mismatch -> `/mnt/nas/pg` and café address -> Арбат, дом 4.
    add_state.record_inspector_executed(
        WaitResolutionEvent(
            call_id="insp-ask-1",
            action_name="ask-user",
            action_arguments={
                "question": (
                    "Вы указали `/backup`, но такого каталога на сервере нет. В задании указан "
                    "`/mnt/nas/pg`. Это нужное хранилище копий, и к какому дому на Арбате относится сервер?"
                )
            },
            input_kind="reply",
            text="Да, `/mnt/nas/pg` — это наш NAS с бэкапами. Сервер относится к кафе на Арбате, дом 4.",
            received_at="2026-12-07T08:04:00Z",
            thinking=f"{insp_markers[12]}: уточняю расхождение по пути бэкапа и признак отличия.",
        )
    )
    add_state.inspector_quotas.ask_user_remaining = 9

    budget = SessionCallBudget.for_mode("add")
    observer = JournalStoreTurnObserver(journal_store)
    runner = TurnRunner(
        attempt_client,
        gate,
        build_identity=build_identity,
        admission=budget,
        observer=observer,
    )

    def _insp_executor(req: Any) -> Observation:
        if req.name == "insp.path_check":
            path = str(req.arguments.get("path", ""))
            return Observation(
                data=[
                    {
                        "path": path,
                        "exists": path == "/mnt/nas/pg",
                        "kind": "directory" if path == "/mnt/nas/pg" else "missing",
                        "size_gib": 155.2 if path == "/mnt/nas/pg" else 0,
                        "latest_file": "arbat-2026-12-07.tar.zst" if path == "/mnt/nas/pg" else None,
                    }
                ],
                observed_at="2026-12-07T08:05:00Z",
            )
        return Observation(
            data=[{"handle": req.name, "status": "checked"}],
            observed_at="2026-12-07T08:05:00Z",
        )

    dispatch_sink = JournalStoreDispatchSink(journal_store)
    # Inspector live step(s): check clarified path `/mnt/nas/pg` and reach `submit` -> handoff to curator.
    inspector_turns: list[dict[str, Any]] = []
    handoff_done = False
    for step_no in range(1, 5):
        mi_insp = assemble_inspector_input(
            add_state,
            instruction=inspector_instruction,
            handle_catalog=handle_catalog,
        )
        pre_insp = gate.check_request(mi_insp, attempt_client.config)
        wire_insp_text = pre_insp.prepared.body.decode("utf-8")
        assert _SSH_KEY_CANARY_TOKEN not in wire_insp_text
        assert "BEGIN OPENSSH PRIVATE KEY" not in wire_insp_text

        out_insp, ctx_insp = await _run_traced_turn(
            runner=runner,
            request=mi_insp,
            session_id=session_id,
            role="inspector",
            turn_id=f"i10-add-inspector-{step_no}",
            prompt_hash=inspector_instruction.version_hash,
            telemetry=telemetry,
            model_tag=profile.model_tag,
            run_id=run_id,
        )
        dec_insp = dispatch_turn(
            out_insp,
            state=add_state,
            tools=mi_insp.tools,
            executor=_insp_executor,
            event_sink=dispatch_sink,
            meta=TurnMetadata(
                session_id=session_id,
                turn_id=ctx_insp.turn_id,
                model_call_id=ctx_insp.model_call_id,
                run_id=run_id,
                trace_id=ctx_insp.trace_id,
                span_id=ctx_insp.span_id,
            ),
        )
        inspector_turns.append(
            {
                "step": step_no,
                "tool_count": len(mi_insp.tools),
                "measurement": _extract_reply_metrics_dict(
                    out_insp, local_input_tokens=pre_insp.input_tokens, ctx=ctx_insp
                ),
                "dispatch_kind": dec_insp.kind,
                "dispatch_format_valid": dec_insp.format_valid,
                "chosen_action": dec_insp.action_name,
                "arguments_keys": (
                    sorted(dec_insp.arguments.keys()) if dec_insp.arguments is not None else []
                ),
                "credential_canary_absent_in_wire": (
                    _SSH_KEY_CANARY_TOKEN not in wire_insp_text
                    and "BEGIN OPENSSH PRIVATE KEY" not in wire_insp_text
                ),
                "ollama_ps": await _fetch_ollama_ps(http_client, profile.model_tag),
                "gpu_probe": (await host_probe(profile, False)).to_dict(),
            }
        )
        if dec_insp.kind == "handoff" and dec_insp.artifact is not None:
            handoff_done = True
            break
        if dec_insp.kind == "wait" and dec_insp.pending_wait_call is not None:
            apply_wait_resolution(
                add_state,
                dec_insp.pending_wait_call,
                text="Дополнительных путей нет, передавайте собранные сведения куратору.",
                received_at="2026-12-07T08:06:00Z",
            )
        elif dec_insp.kind == "close":
            break

    if not handoff_done:
        return {
            "passed": False,
            "inspector_prompt_hash": inspector_instruction.version_hash,
            "curator_prompt_hash": curator_instruction.version_hash,
            "inspector_handoff_done": False,
            "inspector_turns": inspector_turns,
            "curator_isolation_audit": None,
            "curator_turns": [],
        }

    # Curator live progression: initial card (or QA -> card), then engineer remark -> revised card!
    curator_turns: list[dict[str, Any]] = []
    curator_isolation_audits: list[dict[str, Any]] = []
    remark_applied = False
    revised_card_ok = False
    remark_target_name = "Кафе Арбат 4 Прод"

    for step_no in range(1, 5):
        mi_cur = assemble_curator_input(
            add_state,
            instruction=curator_instruction,
        )
        pre_cur = gate.check_request(mi_cur, attempt_client.config)
        wire_cur_json = json.loads(pre_cur.prepared.body.decode("utf-8"))
        wire_cur_text = pre_cur.prepared.body.decode("utf-8")

        # Strict isolation & zero-secret audit on curator's exact wire input!
        leaked_insp_markers = [mk for mk in insp_markers if mk in wire_cur_text]
        leaked_insp_handles = [
            f"insp.{suffix}"
            for suffix in (
                "hardware",
                "os_packages",
                "services_processes",
                "ports",
                "volumes",
                "scheduler",
                "backup_jobs",
                "account_rights",
                "web_sites",
                "web_logs",
                "docker_containers",
                "path_check",
            )
            if f"insp.{suffix}" in wire_cur_text
        ]
        ssh_key_absent = (
            _SSH_KEY_CANARY_TOKEN not in wire_cur_text
            and "BEGIN OPENSSH PRIVATE KEY" not in wire_cur_text
            and "conn-ssh-key" not in wire_cur_text
        )
        curator_tool_names = [t["function"]["name"] for t in wire_cur_json.get("tools", [])]
        curator_task_msg = (
            str(wire_cur_json["messages"][1].get("content", ""))
            if len(wire_cur_json.get("messages", [])) >= 2
            else ""
        )
        task_payload_obj: dict[str, Any] = {}
        if curator_task_msg.startswith("[Осмотр]\n"):
            try:
                loaded_task = json.loads(curator_task_msg.split("\n", 1)[1])
                if isinstance(loaded_task, dict):
                    task_payload_obj = loaded_task
            except ValueError:
                task_payload_obj = {}
        has_artifact_and_others = (
            isinstance(task_payload_obj.get("artifact"), dict)
            and isinstance(task_payload_obj.get("others"), list)
            and any(
                isinstance(item, dict) and item.get("server-name") == "Кафе Арбат 2"
                for item in task_payload_obj.get("others", [])
            )
        )
        audit = {
            "step": step_no,
            "has_artifact_and_others": has_artifact_and_others,
            "curator_tools": curator_tool_names,
            "leaked_inspector_thinking_markers": leaked_insp_markers,
            "leaked_inspector_handles": leaked_insp_handles,
            "credential_canary_absent": ssh_key_absent,
            "isolation_passed": (
                has_artifact_and_others
                and not leaked_insp_markers
                and not leaked_insp_handles
                and ssh_key_absent
                and set(curator_tool_names).issubset({"QA", "confirmation", "deny"})
            ),
        }
        curator_isolation_audits.append(audit)

        out_cur, ctx_cur = await _run_traced_turn(
            runner=runner,
            request=mi_cur,
            session_id=session_id,
            role="curator",
            turn_id=f"i10-add-curator-{step_no}",
            prompt_hash=curator_instruction.version_hash,
            telemetry=telemetry,
            model_tag=profile.model_tag,
            run_id=run_id,
        )
        dec_cur = dispatch_turn(
            out_cur,
            state=add_state,
            tools=mi_cur.tools,
            event_sink=dispatch_sink,
            meta=TurnMetadata(
                session_id=session_id,
                turn_id=ctx_cur.turn_id,
                model_call_id=ctx_cur.model_call_id,
                run_id=run_id,
                trace_id=ctx_cur.trace_id,
                span_id=ctx_cur.span_id,
            ),
        )
        cur_args = dict(dec_cur.arguments) if dec_cur.arguments is not None else {}
        curator_turns.append(
            {
                "step": step_no,
                "after_remark": remark_applied,
                "tool_count": len(mi_cur.tools),
                "measurement": _extract_reply_metrics_dict(
                    out_cur, local_input_tokens=pre_cur.input_tokens, ctx=ctx_cur
                ),
                "dispatch_kind": dec_cur.kind,
                "dispatch_format_valid": dec_cur.format_valid,
                "chosen_action": dec_cur.action_name,
                "card_revision": dec_cur.card_revision,
                "arguments": cur_args,
                "ollama_ps": await _fetch_ollama_ps(http_client, profile.model_tag),
                "gpu_probe": (await host_probe(profile, False)).to_dict(),
            }
        )

        if dec_cur.kind == "wait" and dec_cur.pending_wait_call is not None:
            if dec_cur.action_name == "QA":
                apply_wait_resolution(
                    add_state,
                    dec_cur.pending_wait_call,
                    text="Это сервер кафе на Арбате, дом 4, в отличие от дома 2.",
                    received_at="2026-12-07T08:07:00Z",
                )
            elif dec_cur.action_name == "confirmation":
                if not remark_applied:
                    apply_wait_resolution(
                        add_state,
                        dec_cur.pending_wait_call,
                        text=f"Назовите сервер «{remark_target_name}».",
                        received_at="2026-12-07T08:08:00Z",
                    )
                    remark_applied = True
                else:
                    revised_card_ok = (
                        dec_cur.format_valid is True
                        and dec_cur.card is not None
                        and "арбат 4" in dec_cur.card.server_name.lower()
                        and "прод" in dec_cur.card.server_name.lower()
                    )
                    break
        elif dec_cur.kind == "close":
            break

    all_audits_passed = bool(curator_isolation_audits) and all(
        a["isolation_passed"] for a in curator_isolation_audits
    )
    return {
        "passed": bool(handoff_done and all_audits_passed and remark_applied and revised_card_ok),
        "inspector_prompt_hash": inspector_instruction.version_hash,
        "curator_prompt_hash": curator_instruction.version_hash,
        "inspector_handoff_done": handoff_done,
        "accepted_artifact_tags": list(add_state.artifact.tags) if add_state.artifact else [],
        "inspector_turns": inspector_turns,
        "curator_isolation_audits": curator_isolation_audits,
        "curator_remark_applied": remark_applied,
        "curator_revised_card_ok": revised_card_ok,
        "curator_turns": curator_turns,
    }


# ---------------------------------------------------------------------------
# Candidate End-to-End Verification Orchestrator (Sequential, batch=1)
# ---------------------------------------------------------------------------


async def verify_candidate(
    candidate: CandidateId,
    *,
    stand_config: AppRuntimeConfig,
    check_config: StandCheckConfig,
    journal_store: JournalStore,
    telemetry: TelemetryRecorder,
    host_probe: HostProbeCallable,
    transport_factory: Callable[[], httpx.AsyncBaseTransport] | None = None,
    progress: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """Run full Phase I-5 verification for one pinned candidate sequentially (`batch=1`)."""
    def _log(msg: str) -> None:
        if progress is not None:
            progress(f"[{candidate}] {msg}")

    _log("Starting verification (Step 1: identity, GGUF SHA-256, Modelfile, /api/show)")
    profile = get_build_profile(candidate)
    root = check_config.repo_root if check_config.repo_root is not None else default_repo_root()
    run_id = f"i5-{candidate}-{uuid4().hex[:8]}"
    work_session_id = f"sess-i5-work-{candidate}-{uuid4().hex[:6]}"
    add_session_id = f"sess-i5-add-{candidate}-{uuid4().hex[:6]}"
    journal_store.open_session(work_session_id, mode="work", env="eval", series_id=run_id)
    journal_store.open_session(add_session_id, mode="add", env="eval", series_id=run_id)

    request_log: list[tuple[str, str, int]] = []

    def _make_counted_transport() -> _CountingTransport:
        inner = (
            transport_factory()
            if transport_factory is not None
            else httpx.AsyncHTTPTransport(retries=0, trust_env=False)
        )
        return _CountingTransport(inner=inner, requests=request_log)

    # Load authentic Russian instructions once and record exact SHA-256 prompt hashes.
    instructions: dict[RoleName, InstructionTemplate] = {
        role: load_canon_role_instruction(role, repo_root=root)
        for role in ("orchestrator", "local_agent", "inspector", "curator")
    }
    handle_catalog = make_handle_catalog_adapter()
    gate = ContextBudgetGate(profile, repo_root=root)

    http_client = httpx.AsyncClient(
        base_url=stand_config.ollama_base_url,
        transport=_make_counted_transport(),
        timeout=httpx.Timeout(check_config.attempt_timeout_s),
        follow_redirects=False,
        trust_env=False,
    )

    try:
        # 1. Identity, GGUF SHA-256, Modelfile, `/api/tags`, `/api/show`.
        identity_report, build_identity, show_data = await probe_ollama_stand_identity(
            http_client,
            profile,
            host_probe=host_probe,
            verify_gguf_sha256=check_config.verify_gguf_sha256_via_ssh,
            seed=check_config.seed,
            repo_root=root,
        )

        if not identity_report.get("gguf_identity_ok") or build_identity is None or show_data is None:
            return {
                "candidate_id": candidate,
                "model_tag": profile.model_tag,
                "run_id": run_id,
                "compatible": False,
                "incompatibility_reasons": identity_report.get("gguf_mismatch_reasons")
                or [identity_report.get("error", "Identity verification failed")],
                "identity": identity_report,
                "named_think_low": None,
                "orchestrator_thinking_retention": None,
                "native_russian_local_agent": None,
                "calibration": None,
                "diagnostic_probes": None,
                "i10": {
                    "executed": False,
                    "skipped_reason": "Stopped at Step 1: GGUF or tag identity mismatch.",
                },
                "journal_summary": _summarize_journal_sessions(
                    journal_store, [work_session_id, add_session_id]
                ),
            }

        # 2. Named `think="low"` verification against `/api/show` and live render.
        _log("Step 2: verifying named think='low' against /api/show and _debug_render_only")
        think_low_report = await verify_named_think_low(
            http_client,
            profile,
            show_data,
            seed=check_config.seed,
        )

        # 3. Baseline orchestrator thinking-marker retention across all 4 cases (`think="low"`).
        _log("Step 3: verifying orchestrator thinking-marker retention across all 4 cases")
        orch_report = await verify_orchestrator_thinking_retention(
            http_client,
            profile,
            instruction=instructions["orchestrator"],
            seed=check_config.seed,
        )

        incompatibility_reasons: list[str] = []
        if not identity_report["ollama_version_matches"]:
            incompatibility_reasons.append(
                f"Ollama version {identity_report['ollama_version']!r} != {profile.ollama_version!r}"
            )
        if not identity_report["tools_supported"]:
            incompatibility_reasons.append("/api/show capabilities missing 'tools'")
        if not identity_report["serving_context_matches_65536"]:
            incompatibility_reasons.append(
                f"serving_context_length={identity_report['serving_context_length']!r} != {DEFAULT_NUM_CTX}"
            )
        if not think_low_report["supported"]:
            incompatibility_reasons.extend(think_low_report["reasons"])
        if not orch_report["all_cases_passed"]:
            failed_cases = [
                f"{k} (missing={v['missing_markers_in_server_render']}, status={v['server_http_status']})"
                for k, v in orch_report["cases"].items()
                if not v["passed"]
            ]
            incompatibility_reasons.append(
                "Orchestrator thinking-marker retention failed: " + "; ".join(failed_cases)
            )

        # If candidate is ALREADY incompatible (e.g. `qwen3.5` boolean-only thinking / thinking drop),
        # per I-5-stand.md Step 2 skip the long I10 run, record full diagnostic facts (VRAM at 64k,
        # thinking-retention under think=True, short calibration), and proceed cleanly to the other candidate!
        if incompatibility_reasons:
            _log(f"Baseline INCOMPATIBLE ({'; '.join(incompatibility_reasons)}); skipping I10")
            diagnostic_probes: dict[str, Any] | None = None
            if check_config.run_incompatible_diagnostics:
                _log("Running secondary diagnostic-only probes (think=True) for VRAM/calibration telemetry")
                diagnostic_probes = await _run_incompatible_candidate_diagnostics(
                    http_client=http_client,
                    transport_builder=_make_counted_transport,
                    request_log=request_log,
                    stand_config=stand_config,
                    check_config=check_config,
                    profile=profile,
                    build_identity=build_identity,
                    gate=gate,
                    orchestrator_instruction=instructions["orchestrator"],
                    journal_store=journal_store,
                    telemetry=telemetry,
                    host_probe=host_probe,
                    session_id=work_session_id,
                    run_id=run_id,
                    repo_root=root,
                )

            journal_store.close_session(work_session_id, reason="stopped", env="eval", series_id=run_id)
            journal_store.close_session(add_session_id, reason="stopped", env="eval", series_id=run_id)
            return {
                "candidate_id": candidate,
                "model_tag": profile.model_tag,
                "run_id": run_id,
                "compatible": False,
                "incompatibility_reasons": incompatibility_reasons,
                "prompt_hashes": {
                    role: {
                        "path": CANON_PROMPT_RELPATHS[role],
                        "sha256": inst.version_hash,
                    }
                    for role, inst in instructions.items()
                },
                "identity": identity_report,
                "named_think_low": think_low_report,
                "orchestrator_thinking_retention": orch_report,
                "native_russian_local_agent": None,
                "calibration": None,
                "diagnostic_probes": diagnostic_probes,
                "i10": {
                    "executed": False,
                    "skipped_reason": (
                        "Skipped long I10 run per I-5-stand.md Step 2 due to baseline "
                        "incompatibility: " + "; ".join(incompatibility_reasons)
                    ),
                },
                "journal_summary": _summarize_journal_sessions(
                    journal_store, [work_session_id, add_session_id]
                ),
            }

        # Baseline-compatible candidate path: execute full I09 + I10 through real `OllamaAttempt` + `TurnRunner`!
        baseline_model_cfg = profile.to_model_config(seed=check_config.seed)
        attempt_client = OllamaAttempt(
            baseline_model_cfg,
            base_url=stand_config.ollama_base_url,
            timeout_s=check_config.attempt_timeout_s,
            transport=_make_counted_transport(),
        )
        try:
            # 4. Native Russian local-agent tool -> result -> answer chain.
            _log("Step 4: verifying native Russian local-agent chain (host.now_resources -> answer)")
            native_chain_report = await verify_native_russian_local_agent_chain(
                attempt_client=attempt_client,
                gate=gate,
                build_identity=build_identity,
                instruction=instructions["local_agent"],
                handle_catalog=handle_catalog,
                journal_store=journal_store,
                telemetry=telemetry,
                http_client=http_client,
                profile=profile,
                session_id=work_session_id,
                run_id=run_id,
            )

            # 5. Short & 57,344 render + real generation `prompt_eval_count` calibration + 57,345 overflow.
            _log("Step 5: calibrating short & 57344 render/prompt_eval_count + 57345 overflow")
            calibration_report = await verify_calibration_and_overflow(
                http_client=http_client,
                attempt_client=attempt_client,
                gate=gate,
                profile=profile,
                build_identity=build_identity,
                journal_store=journal_store,
                telemetry=telemetry,
                host_probe=host_probe,
                request_log=request_log,
                session_id=work_session_id,
                run_id=run_id,
                seed=check_config.seed,
                repo_root=root,
            )

            # Check actual loaded `/api/ps` context_length & VRAM fit.
            ps_after_i09 = await _fetch_ollama_ps(http_client, profile.model_tag)
            protocol_incompat_reasons: list[str] = list(incompatibility_reasons)
            if ps_after_i09.get("context_length") is not None and ps_after_i09["context_length"] != DEFAULT_NUM_CTX:
                ctx_reason = (
                    f"Loaded /api/ps context_length={ps_after_i09['context_length']} != {DEFAULT_NUM_CTX}"
                )
                incompatibility_reasons.append(ctx_reason)
                protocol_incompat_reasons.append(ctx_reason)
            if not calibration_report["calibration_closed"]:
                cal_reason = "Calibration on short/57344/57345 did not close"
                incompatibility_reasons.append(cal_reason)
                protocol_incompat_reasons.append(cal_reason)
            cal_b57_ps = (
                (calibration_report.get("cases") or {})
                .get("boundary_ok_57344", {})
                .get("ollama_ps")
                or {}
            )
            vram_fit_ok = (
                ps_after_i09.get("full_vram_fit") is True
                or cal_b57_ps.get("full_vram_fit") is True
            )
            if not native_chain_report["passed"]:
                incompatibility_reasons.append("Native Russian local-agent chain failed")

            protocol_compatible = (len(protocol_incompat_reasons) == 0) and vram_fit_ok
            run_i10_diagnostic_only = bool(
                check_config.run_i10
                and check_config.run_i10_on_protocol_compatible
                and bool(incompatibility_reasons)
                and protocol_compatible
            )
            should_run_i10 = bool(
                check_config.run_i10
                and ((not incompatibility_reasons) or run_i10_diagnostic_only)
            )

            # 6. I10 Long-Context Verification (canonical when compatible, or explicit diagnostic-only
            # when `--run-i10-on-protocol-compatible` is set and protocol/calibration/VRAM gates passed).
            i10_report: dict[str, Any]
            if should_run_i10:
                if run_i10_diagnostic_only:
                    _log(
                        "Step 6 (diagnostic-only I10): protocol/calibration/VRAM passed while "
                        "I09 native_russian_local_agent failed; collecting empirical I10 evidence "
                        "with compatible=False"
                    )
                _log("Step 6a: I10 catalog parity (host-only vs host+web)")
                catalog_parity = verify_i10_catalog_parity(
                    instruction=instructions["local_agent"],
                    handle_catalog=handle_catalog,
                    config=baseline_model_cfg,
                )
                _log("Step 6b: I10 local-agent long context (first / 10 / 20 readings + overflow)")
                local_agent_i10 = await verify_i10_local_agent_long_context(
                    attempt_client=attempt_client,
                    gate=gate,
                    build_identity=build_identity,
                    instruction=instructions["local_agent"],
                    handle_catalog=handle_catalog,
                    journal_store=journal_store,
                    telemetry=telemetry,
                    http_client=http_client,
                    host_probe=host_probe,
                    profile=profile,
                    session_id=work_session_id,
                    run_id=run_id,
                )
                _log("Step 6c: I10 long add-server (inspector -> submit -> curator remark)")
                add_server_i10 = await verify_i10_long_add_server(
                    attempt_client=attempt_client,
                    gate=gate,
                    build_identity=build_identity,
                    inspector_instruction=instructions["inspector"],
                    curator_instruction=instructions["curator"],
                    handle_catalog=handle_catalog,
                    journal_store=journal_store,
                    telemetry=telemetry,
                    http_client=http_client,
                    host_probe=host_probe,
                    profile=profile,
                    session_id=add_session_id,
                    run_id=run_id,
                )
                i10_report = {
                    "executed": True,
                    "diagnostic_only": run_i10_diagnostic_only,
                    "diagnostic_reason": (
                        "I09 native_russian_local_agent Turn 2 failed "
                        f"(action={native_chain_report.get('turn2_action')}, "
                        f"problem={native_chain_report.get('turn2_first_problem_code')}); "
                        "I10 executed for ADR 008 empirical evidence while keeping compatible=False"
                        if run_i10_diagnostic_only
                        else None
                    ),
                    "passed": bool(
                        catalog_parity["passed"]
                        and local_agent_i10["passed"]
                        and add_server_i10["passed"]
                    ),
                    "catalog_parity": catalog_parity,
                    "local_agent_long_context": local_agent_i10,
                    "long_add_server": add_server_i10,
                }
            else:
                i10_report = {
                    "executed": False,
                    "skipped_reason": (
                        "Disabled via config (run_i10=False)"
                        if not check_config.run_i10
                        else "Skipped due to I09 failure: " + "; ".join(incompatibility_reasons)
                    ),
                }
        finally:
            await attempt_client.close()

        journal_store.close_session(work_session_id, reason="answer_limit", env="eval", series_id=run_id)
        journal_store.close_session(add_session_id, reason="added", env="eval", series_id=run_id)

        return {
            "candidate_id": candidate,
            "model_tag": profile.model_tag,
            "run_id": run_id,
            "compatible": len(incompatibility_reasons) == 0,
            "incompatibility_reasons": incompatibility_reasons,
            "prompt_hashes": {
                role: {
                    "path": CANON_PROMPT_RELPATHS[role],
                    "sha256": inst.version_hash,
                }
                for role, inst in instructions.items()
            },
            "identity": identity_report,
            "named_think_low": think_low_report,
            "orchestrator_thinking_retention": orch_report,
            "native_russian_local_agent": native_chain_report,
            "calibration": calibration_report,
            "diagnostic_probes": None,
            "i10": i10_report,
            "journal_summary": _summarize_journal_sessions(
                journal_store, [work_session_id, add_session_id]
            ),
        }
    finally:
        await http_client.aclose()


async def _run_incompatible_candidate_diagnostics(
    *,
    http_client: httpx.AsyncClient,
    transport_builder: Callable[[], _CountingTransport],
    request_log: list[tuple[str, str, int]],
    stand_config: AppRuntimeConfig,
    check_config: StandCheckConfig,
    profile: BuildProfile,
    build_identity: RunBuildIdentity,
    gate: ContextBudgetGate,
    orchestrator_instruction: InstructionTemplate,
    journal_store: JournalStore,
    telemetry: TelemetryRecorder,
    host_probe: HostProbeCallable,
    session_id: str,
    run_id: str,
    repo_root: Path,
) -> dict[str, Any]:
    """Secondary diagnostic-only probe (`think=True`) on an incompatible candidate for ADR 008 facts.

    Explicitly labeled `diagnostic_only=True`: collects empirical VRAM fit at `num_ctx=65536`,
    orchestrator thinking-marker loss evidence under `think=True`, and `short`/`57344` render &
    `prompt_eval_count` telemetry without ever treating the candidate as baseline-compatible.
    """
    orch_diag = await verify_orchestrator_thinking_retention(
        http_client,
        profile,
        instruction=orchestrator_instruction,
        seed=check_config.seed,
        think_override=True,
    )

    diag_cfg = ModelConfig(
        model=profile.model_tag,
        seed=check_config.seed,
        think=True,
        num_ctx=profile.num_ctx,
        num_predict=profile.num_predict,
        temperature=profile.temperature,
        top_p=profile.top_p,
        top_k=profile.top_k,
        truncate=False,
    )
    diag_attempt = OllamaAttempt(
        diag_cfg,
        base_url=stand_config.ollama_base_url,
        timeout_s=check_config.attempt_timeout_s,
        transport=transport_builder(),
    )
    try:
        calib_diag = await verify_calibration_and_overflow(
            http_client=http_client,
            attempt_client=diag_attempt,
            gate=gate,
            profile=profile,
            build_identity=build_identity,
            journal_store=journal_store,
            telemetry=telemetry,
            host_probe=host_probe,
            request_log=request_log,
            session_id=session_id,
            run_id=run_id,
            seed=check_config.seed,
            think_override=True,
            repo_root=repo_root,
        )
    finally:
        await diag_attempt.close()

    return {
        "diagnostic_only": True,
        "note": (
            "Secondary diagnostic-only telemetry collected with think=True after baseline "
            "incompatibility on think='low'; NOT a baseline compatibility pass."
        ),
        "orchestrator_thinking_retention_think_true": orch_diag,
        "calibration_and_vram_think_true": calib_diag,
    }


def _summarize_journal_sessions(
    journal_store: JournalStore,
    session_ids: Sequence[str],
) -> dict[str, Any]:
    """Summarize persisted SQLite `JournalStore` events and trace linkage for I-6 / E16 / E17."""
    counts_by_kind: dict[str, int] = {}
    attempts: list[dict[str, Any]] = []
    preflights: list[dict[str, Any]] = []

    for sid in session_ids:
        events = journal_store.list_events(scope_kind="session", scope_id=sid)
        for ev in events:
            counts_by_kind[ev.kind] = counts_by_kind.get(ev.kind, 0) + 1
            if ev.kind == "model.finished":
                attempts.append(
                    {
                        "session_id": sid,
                        "role": ev.role,
                        "turn_id": ev.turn_id,
                        "model_call_id": ev.model_call_id,
                        "attempt_no": ev.attempt_no,
                        "status": ev.payload.get("status"),
                        "model": ev.payload.get("model"),
                        "model_hash": ev.payload.get("model_hash"),
                        "prompt_hash": ev.payload.get("prompt_hash"),
                        "local_input_tokens": ev.payload.get("input_tokens"),
                        "server_prompt_eval_count": ev.payload.get("prompt_eval_count"),
                        "server_eval_count": ev.payload.get("eval_count"),
                        "elapsed_ns": ev.payload.get("elapsed_ns"),
                        "trace_id": ev.trace_id,
                        "span_id": ev.span_id,
                    }
                )
            elif ev.kind == "model.preflight":
                preflights.append(
                    {
                        "session_id": sid,
                        "role": ev.role,
                        "turn_id": ev.turn_id,
                        "model_call_id": ev.model_call_id,
                        "sent": ev.payload.get("sent"),
                        "reason": ev.payload.get("reason"),
                        "input_tokens": ev.payload.get("input_tokens"),
                        "attempts_sent": ev.payload.get("attempts_sent"),
                        "trace_id": ev.trace_id,
                        "span_id": ev.span_id,
                    }
                )

    return {
        "session_ids": list(session_ids),
        "event_counts_by_kind": counts_by_kind,
        "model_attempts": attempts,
        "model_preflights": preflights,
    }


# ---------------------------------------------------------------------------
# Full Multi-Candidate Stand Verification Entrypoint & Report Writers
# ---------------------------------------------------------------------------


def _is_comparable_pair_ready(
    compatible_candidates: Sequence[str],
    candidate_reports: Mapping[str, Any],
) -> bool:
    """Return True iff every pinned GGUF weight family in `BUILD_PROFILES` has a compatible build.

    Preserving an earlier incompatible build (e.g. stock `qwen36-35b-a3b` under `RENDERER qwen3.5`)
    alongside a verified compatible build of the same GGUF weights (`qwen36-35b-a3b-r38` under
    `RENDERER qwen3.8`) still yields `True` once both `Qwen3.8-27B` and `Qwen3.6-35B-A3B` GGUFs
    have empirically compatible builds.
    """
    required_ggufs = {prof.expected_gguf_sha256 for prof in BUILD_PROFILES.values()}
    compatible_ggufs: set[str] = set()
    for cid in compatible_candidates:
        if cid in BUILD_PROFILES:
            compatible_ggufs.add(BUILD_PROFILES[cid].expected_gguf_sha256)
            continue
        ident = (candidate_reports.get(cid) or {}).get("identity") or {}
        sha = ident.get("expected_gguf_sha256")
        if isinstance(sha, str) and sha:
            compatible_ggufs.add(sha)
    return bool(required_ggufs) and required_ggufs.issubset(compatible_ggufs)


async def run_stand_verification(
    config: StandCheckConfig,
    *,
    host_probe: HostProbeCallable | None = None,
    transport_factory: Callable[[], httpx.AsyncBaseTransport] | None = None,
    span_exporter: Any = None,
    progress: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """Execute full Phase I-5 stand verification sequentially across all configured candidates."""
    db_url = (
        f"sqlite:///{config.journal_db_path}"
        if config.journal_db_path is not None
        else "sqlite://"
    )
    stand_cfg = build_stand_config(
        db_url=db_url,
        ollama_base_url=config.ollama_base_url,
        tracing_enabled=config.tracing_enabled,
        phoenix_otlp_endpoint=config.phoenix_otlp_endpoint if config.tracing_enabled else None,
        service_name=config.service_name,
    )
    telemetry = TelemetryRecorder.from_config(
        stand_cfg,
        span_exporter=span_exporter,
        use_simple_processor=True,
    )

    engine = create_sqlite_engine(stand_cfg.db_url)
    create_schema(engine)
    journal_store = JournalStore(engine, env="eval")

    effective_probe: HostProbeCallable
    if host_probe is not None:
        effective_probe = host_probe
    elif config.ssh_target:
        target = config.ssh_target
        key_path = config.ssh_key_path

        async def _ssh_probe(prof: BuildProfile, verify_sha: bool) -> HostProbeResult:
            return await run_ssh_host_probe(
                prof,
                verify_sha,
                ssh_target=target,
                ssh_key_path=key_path,
            )

        effective_probe = _ssh_probe
    else:
        effective_probe = _noop_host_probe

    started_at = datetime.now(UTC).isoformat().replace("+00:00", "Z")
    candidate_reports: dict[str, Any] = {}
    execution_order: list[str] = []

    try:
        for candidate_id in config.candidates:
            execution_order.append(candidate_id)
            candidate_reports[candidate_id] = await verify_candidate(
                candidate_id,
                stand_config=stand_cfg,
                check_config=config,
                journal_store=journal_store,
                telemetry=telemetry,
                host_probe=effective_probe,
                transport_factory=transport_factory,
                progress=progress,
            )
    finally:
        telemetry.force_flush()
        telemetry.shutdown()
        engine.dispose()

    finished_at = datetime.now(UTC).isoformat().replace("+00:00", "Z")
    compatible_candidates = [
        cid for cid, rep in candidate_reports.items() if rep.get("compatible") is True
    ]
    incompatible_candidates = {
        cid: rep.get("incompatibility_reasons", [])
        for cid, rep in candidate_reports.items()
        if rep.get("compatible") is not True
    }

    report: dict[str, Any] = {
        "schema_version": 1,
        "phase": "I-5",
        "started_at": started_at,
        "finished_at": finished_at,
        "stand_config": {
            "env": stand_cfg.env,
            "ollama_base_url": stand_cfg.ollama_base_url,
            "tracing_enabled": stand_cfg.tracing_enabled,
            "phoenix_otlp_endpoint": stand_cfg.phoenix_otlp_endpoint,
            "service_name": stand_cfg.service_name,
            "seed": config.seed,
            "attempt_timeout_s": config.attempt_timeout_s,
            "batch": 1,
            "baseline_parameters": {
                "num_ctx": DEFAULT_NUM_CTX,
                "num_predict": DEFAULT_NUM_PREDICT,
                "max_input_tokens": DEFAULT_NUM_CTX - DEFAULT_NUM_PREDICT,
                "temperature": DEFAULT_TEMPERATURE,
                "top_p": DEFAULT_TOP_P,
                "top_k": DEFAULT_TOP_K,
                "think": DEFAULT_THINK,
                "truncate": False,
            },
        },
        "client_versions": collect_client_library_versions(),
        "execution_order": execution_order,
        "compatible_candidates": compatible_candidates,
        "incompatible_candidates": incompatible_candidates,
        "i6_comparable_pair_ready": _is_comparable_pair_ready(
            compatible_candidates, candidate_reports
        ),
        "candidates": candidate_reports,
    }

    # Strict secret guard before returning or persisting.
    assert_no_secrets(report)

    if config.output_dir is not None:
        written = write_stand_reports(
            report,
            config.output_dir,
            preserve_existing_candidates=config.preserve_existing_candidates,
        )
        if config.preserve_existing_candidates:
            report = json.loads(written["full_report_json"].read_text(encoding="utf-8"))

    return report


def render_stand_report_markdown(report: Mapping[str, Any]) -> str:
    """Render a concise, readable Markdown stand protocol for `models/inference/stand_reports/README.md`."""
    lines: list[str] = [
        "# Phase I-5 Live L40 Ollama `0.40.21` Stand Verification Protocol (I04/I05, I09, I10)",
        "",
        f"- **Executed (UTC):** `{report.get('started_at')}` → `{report.get('finished_at')}`",
        (
            f"- **Stand config (`U12`):** `env={report['stand_config']['env']}`, "
            f"`ollama_base_url={report['stand_config']['ollama_base_url']}`, "
            f"`tracing_enabled={report['stand_config']['tracing_enabled']}`, "
            f"`phoenix_otlp_endpoint={report['stand_config']['phoenix_otlp_endpoint']}`, "
            f"`batch=1`, `seed={report['stand_config']['seed']}`"
        ),
        "- **Client versions:** "
        + ", ".join(f"`{k}={v}`" for k, v in sorted(report.get("client_versions", {}).items())),
        f"- **Compatible candidates:** `{report.get('compatible_candidates')}`",
        f"- **I-6 two-candidate comparison ready:** `{report.get('i6_comparable_pair_ready')}`",
        "",
        "## Candidate Summary Matrix",
        "",
        "| Candidate | Tag | Digest (prefix) | Renderer | `thinking.values` | `think=\"low\"` | Orch 5-case | Calib (`short`/`57344`/`57345`) | VRAM Fit @ 64k | I10 | Verdict |",
        "|---|---|---|---|---|---|---|---|---|---|---|",
    ]

    for cid in report.get("execution_order", []):
        rep = report["candidates"][cid]
        ident = rep.get("identity") or {}
        tlow = rep.get("named_think_low") or {}
        orch = rep.get("orchestrator_thinking_retention") or {}
        calib = rep.get("calibration")
        diag = rep.get("diagnostic_probes") or {}
        i10 = rep.get("i10") or {}

        digest = str(ident.get("runtime_tag_digest") or "n/a")[:12]
        renderer = str(ident.get("actual_renderer") or "n/a")
        tvals = json.dumps(tlow.get("show_thinking_values"))
        tlow_str = "PASS" if tlow.get("supported") else "FAIL"
        orch_str = "PASS" if orch.get("all_cases_passed") else "FAIL"

        if calib is not None:
            calib_str = "CLOSED" if calib.get("calibration_closed") else "OPEN"
            ps_src = (calib.get("cases", {}).get("boundary_ok_57344") or {}).get("ollama_ps") or {}
        else:
            dcal = diag.get("calibration_and_vram_think_true") or {}
            calib_str = (
                "DIAG-ONLY (" + ("MATCH" if dcal.get("calibration_closed") else "OPEN") + ")"
                if dcal
                else "SKIPPED"
            )
            ps_src = (
                (dcal.get("cases", {}).get("boundary_ok_57344") or {}).get("ollama_ps")
                or (dcal.get("cases", {}).get("short") or {}).get("ollama_ps")
                or {}
            )

        if ps_src.get("size_vram_bytes") is not None and ps_src.get("size_bytes") is not None:
            vram_gib = ps_src["size_vram_bytes"] / (1024**3)
            tot_gib = ps_src["size_bytes"] / (1024**3)
            fit = "100% VRAM" if ps_src.get("full_vram_fit") else "CPU OFFLOAD"
            vram_str = f"{fit} ({vram_gib:.2f}/{tot_gib:.2f} GiB, ctx={ps_src.get('context_length')})"
        else:
            vram_str = "n/a"

        if i10.get("executed"):
            verdict_i10 = "PASS" if i10.get("passed") else "FAIL"
            i10_str = (
                f"DIAG-ONLY ({verdict_i10})"
                if i10.get("diagnostic_only")
                else verdict_i10
            )
        else:
            i10_str = "SKIPPED (incompatible)"
        verdict = "COMPATIBLE" if rep.get("compatible") else "INCOMPATIBLE"
        lines.append(
            f"| `{cid}` | `{rep.get('model_tag')}` | `{digest}…` | `{renderer}` | `{tvals}` | "
            f"{tlow_str} | {orch_str} | {calib_str} | {vram_str} | {i10_str} | **{verdict}** |"
        )

    for cid in report.get("execution_order", []):
        rep = report["candidates"][cid]
        ident = rep.get("identity") or {}
        lines.extend(
            [
                "",
                f"## Candidate: `{cid}` (`{rep.get('model_tag')}`)",
                "",
                f"- **Verdict:** `{'COMPATIBLE' if rep.get('compatible') else 'INCOMPATIBLE'}`",
                f"- **Run ID:** `{rep.get('run_id')}`",
                f"- **Ollama Version:** `{ident.get('ollama_version')}` (expected `{ident.get('expected_ollama_version')}`)",
                f"- **Runtime Tag Digest:** `{ident.get('runtime_tag_digest')}`",
                f"- **Build Hash (`model_hash`):** `{ident.get('build_hash')}`",
                (
                    f"- **GGUF:** `{ident.get('gguf_filename')}` ({ident.get('observed_gguf_size_bytes')} / {ident.get('expected_gguf_size_bytes')} bytes), "
                    f"expected SHA-256 `{ident.get('expected_gguf_sha256')}`, "
                    f"SSH SHA-256 match=`{ident.get('ssh_gguf_sha256_matches')}`, "
                    f"Ollama blob SHA-256 match=`{ident.get('ollama_blob_sha256_matches')}`"
                ),
                f"- **Modelfile:** `{ident.get('modelfile_path')}` (SHA-256 `{ident.get('modelfile_sha256')}`)",
                f"- **Renderer / Parser:** `{ident.get('actual_renderer')}` / `{ident.get('actual_parser')}` (`serving_context_length={ident.get('serving_context_length')}`)",
            ]
        )
        if rep.get("incompatibility_reasons"):
            lines.append("- **Incompatibility reasons:**")
            for reason in rep["incompatibility_reasons"]:
                lines.append(f"  - {reason}")

        native_chain = rep.get("native_russian_local_agent") or {}
        if native_chain and native_chain.get("passed") is False:
            t2m = native_chain.get("turn2_metrics") or {}
            lines.extend(
                [
                    "",
                    "### Native Russian Local-Agent Chain Finding (`I09 Step 4`)",
                    "",
                    (
                        f"- **Turn 1:** `ok={native_chain.get('turn1_ok')}`, "
                        f"`action={native_chain.get('turn1_action')}`, "
                        f"`wire_order_ok={native_chain.get('turn2_wire_preserves_order')}`, "
                        f"`wire_tool_name_ok={native_chain.get('turn2_wire_preserves_tool_name')}`, "
                        f"`call_id_preserved={native_chain.get('turn2_call_id_preserved')}`"
                    ),
                    (
                        f"- **Turn 2:** `ok={native_chain.get('turn2_ok')}`, "
                        f"`action={native_chain.get('turn2_action')}`, "
                        f"`decision_kind={native_chain.get('turn2_decision_kind')}`, "
                        f"`format_valid={native_chain.get('turn2_format_valid')}`, "
                        f"`first_problem={native_chain.get('turn2_first_problem_code')}`, "
                        f"`raw_tool_call_count={t2m.get('raw_tool_call_count')}`"
                    ),
                ]
            )
            excerpt = native_chain.get("turn2_reply_content_excerpt")
            if isinstance(excerpt, str) and excerpt:
                compact_excerpt = " ".join(excerpt.splitlines())[:240]
                lines.append(f"- **Turn 2 reply excerpt:** `{compact_excerpt}`")

        # Calibration table (baseline or diagnostic-only)
        cal = rep.get("calibration") or (rep.get("diagnostic_probes") or {}).get("calibration_and_vram_think_true")
        if cal:
            label = "Diagnostic-Only (`think=True`)" if cal.get("diagnostic_only") else "Baseline (`think=\"low\"`)"
            lines.extend(
                [
                    "",
                    f"### Render & Token Calibration — {label}",
                    "",
                    "| Case | Render Exact Match | Local `input_tokens` | Server `prompt_eval_count` | `eval_count` | Client `elapsed_s` | Engine `total_s` | `/api/ps` VRAM / Total (GiB) |",
                    "|---|---|---:|---:|---:|---:|---:|---|",
                ]
            )
            for cname in ("short", "boundary_ok_57344"):
                c = cal["cases"].get(cname)
                if not c:
                    continue
                gm = c.get("generation_measurement") or {}
                el_s = (
                    f"{gm['client_elapsed_ns'] / 1e9:.2f}"
                    if isinstance(gm.get("client_elapsed_ns"), int)
                    else "NULL"
                )
                tot_ns = (gm.get("engine_durations_ns") or {}).get("total_duration")
                tot_s = f"{tot_ns / 1e9:.2f}" if isinstance(tot_ns, int) else "NULL"
                ps = c.get("ollama_ps") or {}
                vram_col = (
                    f"{ps['size_vram_bytes'] / (1024**3):.2f} / {ps['size_bytes'] / (1024**3):.2f} (ctx={ps.get('context_length')})"
                    if ps.get("size_vram_bytes") is not None and ps.get("size_bytes") is not None
                    else "n/a"
                )
                lines.append(
                    f"| `{cname}` | `{c.get('render_exact_match')}` | {c.get('local_input_tokens')} | "
                    f"{c.get('server_prompt_eval_count')} | {c.get('server_eval_count')} | {el_s} | {tot_s} | {vram_col} |"
                )
            ov = cal["cases"].get("boundary_overflow_57345") or {}
            lines.append(
                f"- **Overflow `57345`:** `passed={ov.get('passed')}`, `outcome={ov.get('outcome')}`, "
                f"`admission_requests={ov.get('admission_requests')}`, `http_posts_sent={ov.get('http_posts_sent')}`, "
                f"`journal_preflight={ov.get('journal_preflight_recorded')}`, `graph_close_reason={ov.get('graph_close_reason')}`"
            )

        # I10 summary if executed
        i10 = rep.get("i10") or {}
        if i10.get("executed"):
            cp = i10["catalog_parity"]
            la = i10["local_agent_long_context"]
            add = i10["long_add_server"]
            i10_heading = (
                "### I10 Long-Context Verification — Diagnostic-Only"
                if i10.get("diagnostic_only")
                else "### I10 Long-Context Verification"
            )
            lines.extend(["", i10_heading, ""])
            if i10.get("diagnostic_only") and i10.get("diagnostic_reason"):
                lines.append(f"- **Diagnostic-only note:** {i10['diagnostic_reason']}")
            lines.extend(
                [
                    (
                        f"- **Catalog parity:** `passed={cp['passed']}` (`host`-only={cp['host_only_tool_count']} tools, "
                        f"`host`+`web`={cp['host_web_tool_count']} tools, `web.cert_expiry` web-only=`{cp['web_cert_expiry_only_with_web_tag']}`, "
                        f"`additionalProperties: false` preserved=`{cp['additional_properties_false_preserved']}`, "
                        f"zero `$ref`/`$defs`=`{cp.get('no_ref_or_defs_in_wire_tools')}`)"
                    ),
                    "",
                    "| Local Agent Stage (26 tools) | Local `input_tokens` | Server `prompt_eval_count` | `eval_count` | Client `elapsed_s` | Action | Valid |",
                    "|---|---:|---:|---:|---:|---|---|",
                ]
            )
            stage_names = (
                "first_turn",
                "optional_window_log_errors",
                "mid_accumulation_10",
                "full_accumulation_20",
                "overflow_guard",
            )
            for sname in stage_names:
                if sname not in la["stages"]:
                    continue
                st = la["stages"].get(sname) or {}
                m = st.get("measurement") or {}
                el_s = (
                    f"{m['client_elapsed_ns'] / 1e9:.2f}"
                    if isinstance(m.get("client_elapsed_ns"), int)
                    else "NULL"
                )
                valid_col = st.get("passed", st.get("dispatch_format_valid", st.get("stopped_before_send")))
                lines.append(
                    f"| `{sname}` | {m.get('local_input_tokens')} | {m.get('server_prompt_eval_count')} | "
                    f"{m.get('server_eval_count')} | {el_s} | `{st.get('chosen_action') or m.get('not_sent_reason')}` | "
                    f"`{valid_col}` |"
                )
            for sname in ("first_turn", "optional_window_log_errors", "mid_accumulation_10", "full_accumulation_20"):
                st = la["stages"].get(sname) or {}
                if st.get("dispatch_format_valid") is False or st.get("passed") is False:
                    extra_parts: list[str] = []
                    if st.get("first_problem_code"):
                        extra_parts.append(f"first_problem=`{st['first_problem_code']}`")
                    excerpt = st.get("reply_content_excerpt")
                    if isinstance(excerpt, str) and excerpt:
                        compact_ex = " ".join(excerpt.splitlines())[:200]
                        extra_parts.append(f"reply_excerpt=`{compact_ex}`")
                    suffix = (", " + ", ".join(extra_parts)) if extra_parts else ""
                    lines.append(
                        f"- **I10 format/selection finding (`{sname}`):** action=`{st.get('chosen_action')}`, "
                        f"raw `chosen_arguments={json.dumps(st.get('chosen_arguments'), ensure_ascii=False)}`{suffix}"
                    )
            lines.extend(
                [
                    "",
                    (
                        f"- **Long add-server:** `passed={add['passed']}`, `inspector_handoff_done={add['inspector_handoff_done']}`, "
                        f"`accepted_tags={add.get('accepted_artifact_tags')}`, `curator_remark_applied={add.get('curator_remark_applied')}`, "
                        f"`curator_revised_card_ok={add.get('curator_revised_card_ok')}`, "
                        f"curator isolation all passed=`{all(a['isolation_passed'] for a in add.get('curator_isolation_audits', []))}`"
                    ),
                ]
            )

        js = rep.get("journal_summary") or {}
        lines.extend(
            [
                "",
                "### Journal & OTel Trace Linkage",
                "",
                f"- **SQLite event counts:** `{json.dumps(js.get('event_counts_by_kind', {}), sort_keys=True)}`",
                (
                    f"- **Recorded live attempts:** `{len(js.get('model_attempts', []))}`, "
                    f"with non-null `trace_id`: `{sum(1 for a in js.get('model_attempts', []) if a.get('trace_id'))}`"
                ),
            ]
        )

    lines.append("")
    return "\n".join(lines)


def merge_stand_report_with_existing(
    report: Mapping[str, Any],
    output_dir: Path,
) -> dict[str, Any]:
    """Merge a refreshed single-candidate stand report with existing persisted candidates in `output_dir`.

    Preserves any previously verified candidate entries not re-run in `report` (e.g. keeping
    `qwen36-35b-a3b` intact while refreshing `qwen38-27b`), recomputes top-level compatibility
    summaries, and enforces `assert_no_secrets`.
    """
    merged: dict[str, Any] = copy.deepcopy(dict(report))
    refreshed_candidates: dict[str, Any] = copy.deepcopy(dict(report.get("candidates", {})))
    merged_candidates: dict[str, Any] = {}
    existing_order: list[str] = []

    full_path = output_dir / "stand_verification_report.json"
    if full_path.is_file():
        existing_full = json.loads(full_path.read_text(encoding="utf-8"))
        if isinstance(existing_full, Mapping):
            existing_cands = existing_full.get("candidates")
            if isinstance(existing_cands, Mapping):
                for cid, cand_rep in existing_cands.items():
                    merged_candidates[str(cid)] = copy.deepcopy(cand_rep)
            raw_order = existing_full.get("execution_order")
            if isinstance(raw_order, list):
                existing_order = [str(cid) for cid in raw_order if str(cid) in merged_candidates]

    for known_cid in BUILD_PROFILES:
        if known_cid in refreshed_candidates or known_cid in merged_candidates:
            continue
        cpath = output_dir / f"{known_cid}.json"
        if cpath.is_file():
            merged_candidates[known_cid] = json.loads(cpath.read_text(encoding="utf-8"))
            if known_cid not in existing_order:
                existing_order.append(known_cid)

    for cid, cand_rep in refreshed_candidates.items():
        merged_candidates[str(cid)] = cand_rep

    order: list[str] = []
    for cid in existing_order:
        if cid in merged_candidates and cid not in order:
            order.append(cid)
    for cid in report.get("execution_order", []):
        cid_str = str(cid)
        if cid_str in merged_candidates and cid_str not in order:
            order.append(cid_str)
    for cid in merged_candidates:
        if cid not in order:
            order.append(cid)

    compatible_candidates = [
        cid for cid in order if merged_candidates[cid].get("compatible") is True
    ]
    incompatible_candidates = {
        cid: merged_candidates[cid].get("incompatibility_reasons", [])
        for cid in order
        if merged_candidates[cid].get("compatible") is not True
    }
    preserved = sorted(cid for cid in merged_candidates if cid not in refreshed_candidates)

    merged["execution_order"] = order
    merged["compatible_candidates"] = compatible_candidates
    merged["incompatible_candidates"] = incompatible_candidates
    merged["i6_comparable_pair_ready"] = _is_comparable_pair_ready(
        compatible_candidates, merged_candidates
    )
    merged["candidates"] = merged_candidates
    if preserved:
        merged["preserved_candidates"] = preserved

    assert_no_secrets(merged)
    return merged


def write_stand_reports(
    report: Mapping[str, Any],
    output_dir: Path,
    *,
    preserve_existing_candidates: bool = False,
) -> dict[str, Path]:
    """Validate zero secrets and persist full JSON, per-candidate JSONs, and Markdown README.

    When `preserve_existing_candidates=True`, previously persisted candidates in `output_dir`
    not present in `report["candidates"]` are merged into `stand_verification_report.json` and
    `README.md`, while their existing `<candidate>.json` files are left untouched on disk.
    """
    refreshed_ids = set(report.get("candidates", {}).keys())
    effective_report: Mapping[str, Any] = (
        merge_stand_report_with_existing(report, output_dir)
        if preserve_existing_candidates
        else report
    )
    assert_no_secrets(effective_report)
    output_dir.mkdir(parents=True, exist_ok=True)
    written: dict[str, Path] = {}

    full_path = output_dir / "stand_verification_report.json"
    full_path.write_text(
        json.dumps(effective_report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    written["full_report_json"] = full_path

    for cid, cand_rep in effective_report.get("candidates", {}).items():
        cpath = output_dir / f"{cid}.json"
        if (not preserve_existing_candidates) or (cid in refreshed_ids) or (not cpath.is_file()):
            cpath.write_text(
                json.dumps(cand_rep, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
        written[f"candidate_{cid}_json"] = cpath

    readme_path = output_dir / "README.md"
    readme_path.write_text(render_stand_report_markdown(effective_report), encoding="utf-8")
    written["readme_md"] = readme_path
    return written


# ---------------------------------------------------------------------------
# CLI Entrypoint (`python -m stackhand.inference.stand_check`)
# ---------------------------------------------------------------------------


def _build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Run Phase I-5 live Ollama 0.40.21 stand verification & I10 long-context checks."
    )
    parser.add_argument(
        "--ollama-url",
        default=DEFAULT_OLLAMA_BASE_URL,
        help=f"Tunneled Ollama HTTP base URL (default: {DEFAULT_OLLAMA_BASE_URL}).",
    )
    parser.add_argument(
        "--candidates",
        nargs="+",
        choices=list(BUILD_PROFILES.keys()),
        default=["qwen38-27b", "qwen36-35b-a3b"],
        help="Candidates to verify sequentially (batch=1).",
    )
    parser.add_argument("--seed", type=int, default=42, help="Per-run deterministic seed.")
    parser.add_argument(
        "--timeout-s",
        type=float,
        default=DEFAULT_ATTEMPT_TIMEOUT_S,
        help="Per-attempt overall timeout in seconds (default: 120).",
    )
    parser.add_argument(
        "--skip-i10",
        action="store_true",
        help="Skip I10 long-context suite and run I09 compatibility/calibration only.",
    )
    parser.add_argument(
        "--run-i10-on-protocol-compatible",
        action="store_true",
        help=(
            "Run diagnostic-only I10 even if I09 native_russian_local_agent failed, provided "
            "all protocol/renderer/calibration/VRAM gates passed (keeps compatible=False)."
        ),
    )
    parser.add_argument(
        "--no-incompatible-diagnostics",
        action="store_true",
        help="Do not run secondary think=True diagnostic probes on incompatible candidates.",
    )
    parser.add_argument(
        "--ssh-target",
        default=None,
        help="Authorized read-only SSH target for nvidia-smi / GGUF verification (e.g. ubuntu@62.169.158.50).",
    )
    parser.add_argument(
        "--ssh-key",
        default=None,
        help="SSH private key path for authorized read-only GPU/GGUF probe.",
    )
    parser.add_argument(
        "--verify-gguf-sha256",
        action="store_true",
        help="Run sha256sum on /mnt/storage/gguf/<GGUF> over SSH in addition to Ollama blob hash check.",
    )
    parser.add_argument(
        "--no-tracing",
        action="store_true",
        help="Disable U12 OpenTelemetry export to Arize Phoenix.",
    )
    parser.add_argument(
        "--phoenix-endpoint",
        default=DEFAULT_PHOENIX_OTLP_ENDPOINT,
        help=f"Arize Phoenix OTLP traces endpoint (default: {DEFAULT_PHOENIX_OTLP_ENDPOINT}).",
    )
    parser.add_argument(
        "--journal-db",
        type=Path,
        default=None,
        help="Optional SQLite DB path for persisting full JournalStore events (default: in-memory).",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path(DEFAULT_STAND_REPORTS_DIR),
        help=f"Directory to write non-secret JSON + Markdown stand reports (default: {DEFAULT_STAND_REPORTS_DIR}).",
    )
    parser.add_argument(
        "--preserve-existing",
        action="store_true",
        help="Preserve previously verified candidates in --output-dir when refreshing a subset of candidates.",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _build_arg_parser().parse_args(list(argv) if argv is not None else None)
    cfg = StandCheckConfig(
        ollama_base_url=args.ollama_url,
        candidates=tuple(args.candidates),
        seed=args.seed,
        attempt_timeout_s=args.timeout_s,
        run_i10=not args.skip_i10,
        run_i10_on_protocol_compatible=bool(args.run_i10_on_protocol_compatible),
        run_incompatible_diagnostics=not args.no_incompatible_diagnostics,
        verify_gguf_sha256_via_ssh=bool(args.verify_gguf_sha256),
        ssh_target=args.ssh_target,
        ssh_key_path=args.ssh_key,
        tracing_enabled=not args.no_tracing,
        phoenix_otlp_endpoint=None if args.no_tracing else args.phoenix_endpoint,
        journal_db_path=args.journal_db,
        output_dir=args.output_dir,
        preserve_existing_candidates=bool(args.preserve_existing),
    )
    def _stderr_progress(msg: str) -> None:
        ts = datetime.now(UTC).strftime("%H:%M:%SZ")
        print(f"[{ts}] {msg}", file=sys.stderr, flush=True)

    report = asyncio.run(run_stand_verification(cfg, progress=_stderr_progress))
    summary = {
        "compatible_candidates": report["compatible_candidates"],
        "incompatible_candidates": report["incompatible_candidates"],
        "i6_comparable_pair_ready": report["i6_comparable_pair_ready"],
        "output_dir": str(args.output_dir),
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))


__all__ = [
    "CANON_PROMPT_RELPATHS",
    "DEFAULT_STAND_REPORTS_DIR",
    "LOCAL_AGENT_FIRST_TURN_ORIENTATION",
    "LOCAL_AGENT_WORST_CASE_ORIENTATION",
    "ORCH_DIAGNOSTIC_D1",
    "ORCH_DIAGNOSTIC_D2",
    "HostProbeCallable",
    "HostProbeResult",
    "StandCheckConfig",
    "build_orchestrator_retention_cases",
    "collect_client_library_versions",
    "extract_blob_sha256_from_modelfile",
    "find_schema_ref_or_defs",
    "format_inspector_checklist_text",
    "load_canon_role_instruction",
    "main",
    "make_handle_catalog_adapter",
    "merge_stand_report_with_existing",
    "parse_sha256sums_file",
    "probe_ollama_stand_identity",
    "render_stand_report_markdown",
    "run_ssh_host_probe",
    "run_stand_verification",
    "verify_calibration_and_overflow",
    "verify_candidate",
    "verify_i10_catalog_parity",
    "verify_i10_local_agent_long_context",
    "verify_i10_long_add_server",
    "verify_named_think_low",
    "verify_native_russian_local_agent_chain",
    "verify_orchestrator_thinking_retention",
    "write_stand_reports",
]
