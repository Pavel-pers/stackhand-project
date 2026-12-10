"""A17 & A18. End-to-end acceptance driver, wait-point extraction, and Group E / Group I exports.

Provides:
- ``WaitPointSnapshot`` & ``WaitMismatchError``: strict wait-point inspection and mismatch detection
  that records the FIRST divergence (expected vs actual ``wait_kind``, ``target_role``, ``revision``)
  BEFORE sending any user command (Invariant 1 of ``docs/plans/A/A-07.md``).
- ``extract_wait_point`` / ``extract_wait_point_from_snapshot``: reads an atomic session snapshot
  and verifies question authorship (``orchestrator`` / ``inspector`` / ``curator``) strictly via
  U02 ``JournalStore`` (per ``docs/canon/contracts/eval-case.md``, SSE/public events may omit role).
- ``assert_expected_wait`` & ``drive_wait_step``: scripted runner helpers for ``E11`` / ``E13`` /
  ``A17`` / ``A18`` that copy ``pending.id`` into ``input.wait_id`` and guarantee ZERO commands
  sent on mismatch.
- ``make_system_manifest_spec_factory``: clean bridge connecting ``AddGraphDeps.manifest_spec_factory``
  with ``H-P6`` ``ToolkitCatalogRegistry`` / ``HostObservationProfile`` / ``manifest_to_install_spec``.
- ``build_i10_four_role_reference_inputs``: reproducible canonical ``ModelInput`` fixtures for all
  four roles (``orchestrator``, ``local_agent``, ``inspector``, ``curator``) plus the A-04
  single-handle scenario for Group I (``I10`` / ``I11``) verified via real ``prepare_request`` and
  optional ``ContextBudgetGate``.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from copy import deepcopy
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal, cast

from stackhand.app.journal import JournalStore
from stackhand.app.schemas import (
    CardEventData,
    CommandReceipt,
    ConfirmInput,
    DeclineInput,
    PromptInput,
    QuestionEventData,
    RemarkInput,
    ReplyInput,
    SessionInputRequest,
    SessionSnapshotResponse,
    StopInput,
)
from stackhand.handles import (
    HostObservationProfile,
    Observation,
    ToolkitCatalogRegistry,
    available,
    manifest_to_install_spec,
)
from stackhand.inference import (
    QWEN38_27B_PROFILE,
    ContextBudgetGate,
    ContextBudgetResult,
    ModelConfig,
    PreparedRequest,
    prepare_request,
    sha256_bytes,
)

from .add_graph import AddConsentPayload, ManifestSpecFactory, format_inspector_checklist
from .context import (
    assemble_curator_input,
    assemble_inspector_input,
    assemble_local_agent_input,
    assemble_orchestrator_input,
)
from .projections import (
    project_curator_others,
    project_inspector_artifact,
    project_inspector_form,
    project_orchestrator_servers,
)
from .prompts import (
    load_curator_prompt,
    load_inspector_prompt,
    load_local_agent_prompt,
    load_orchestrator_prompt,
)
from .state import (
    AddGraphState,
    ExecutedActionEvent,
    LocalAgentRunState,
    WorkGraphState,
)
from .types import (
    AgentsError,
    CloseReason,
    GraphMode,
    ModelInput,
    RoleName,
    UserInputKind,
    WaitKind,
)

if TYPE_CHECKING:
    from stackhand.app.install import InstallManifestSpec
    from stackhand.app.sessions import SessionManager

_JOURNAL_TO_AGENT_ROLE: dict[str, RoleName] = {
    "orchestrator": "orchestrator",
    "local": "local_agent",
    "local_agent": "local_agent",
    "inspector": "inspector",
    "curator": "curator",
}


# ---------------------------------------------------------------------------
# Wait-Point Extraction & Strict Mismatch Detection (Invariant 1, E11/E13)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class WaitPointSnapshot:
    """Normalized wait-point snapshot exported for Group E (``E11`` / ``E13`` / ``A17`` / ``A18``)."""

    session_id: str
    mode: GraphMode
    cursor: int
    wait_kind: WaitKind | None
    wait_id: str | None
    target_role: RoleName | None
    revision: int | None
    question_text: str | None
    card_fields: dict[str, Any] | None
    can_stop: bool
    closed_reason: CloseReason | None

    def to_dict(self) -> dict[str, Any]:
        """Serialize wait-point snapshot into a pure JSON-compatible dictionary."""
        return {
            "session_id": self.session_id,
            "mode": self.mode,
            "cursor": self.cursor,
            "wait_kind": self.wait_kind,
            "wait_id": self.wait_id,
            "target_role": self.target_role,
            "revision": self.revision,
            "question_text": self.question_text,
            "card_fields": deepcopy(self.card_fields) if self.card_fields is not None else None,
            "can_stop": self.can_stop,
            "closed_reason": self.closed_reason,
        }


class WaitMismatchError(AgentsError):
    """Raised BEFORE sending any user command when actual session wait diverges from expectation."""

    def __init__(
        self,
        *,
        snapshot: WaitPointSnapshot,
        mismatch_field: Literal["wait_kind", "target_role", "revision"],
        expected_wait_kind: WaitKind | None,
        expected_target_role: RoleName | None = None,
        expected_revision: int | None = None,
    ) -> None:
        self.snapshot = snapshot
        self.session_id = snapshot.session_id
        self.cursor = snapshot.cursor
        self.mismatch_field = mismatch_field
        self.expected_wait_kind = expected_wait_kind
        self.actual_wait_kind = snapshot.wait_kind
        self.expected_target_role = expected_target_role
        self.actual_target_role = snapshot.target_role
        self.expected_revision = expected_revision
        self.actual_revision = snapshot.revision
        self.actual_closed_reason = snapshot.closed_reason

        if mismatch_field == "wait_kind":
            detail = (
                f"expected wait_kind={expected_wait_kind!r}, "
                f"got wait_kind={snapshot.wait_kind!r} "
                f"(closed_reason={snapshot.closed_reason!r})"
            )
        elif mismatch_field == "target_role":
            detail = (
                f"expected target_role={expected_target_role!r}, "
                f"got target_role={snapshot.target_role!r} "
                f"(wait_kind={snapshot.wait_kind!r}, wait_id={snapshot.wait_id!r})"
            )
        else:
            detail = (
                f"expected revision={expected_revision!r}, "
                f"got revision={snapshot.revision!r} "
                f"(wait_kind={snapshot.wait_kind!r}, wait_id={snapshot.wait_id!r})"
            )
        super().__init__(
            f"Wait mismatch in session={snapshot.session_id!r} at cursor={snapshot.cursor}: "
            f"{detail}; command was NOT sent."
        )


def _lookup_journal_wait_role(
    journal: JournalStore | None,
    *,
    session_id: str,
    public_kind: Literal["question", "card"],
    wait_id: str,
) -> RoleName | None:
    """Resolve question/card author role strictly from U02 ``JournalStore`` by ``wait_id``."""
    if journal is None:
        return None
    events = journal.list_events(scope_kind="session", scope_id=session_id, kind="message")
    for ev in reversed(events):
        if ev.payload.get("public_kind") != public_kind:
            continue
        if ev.payload.get("wait_id") != wait_id:
            continue
        if isinstance(ev.role, str):
            mapped = _JOURNAL_TO_AGENT_ROLE.get(ev.role)
            if mapped is not None:
                return mapped
    return None


def extract_wait_point_from_snapshot(
    snapshot: SessionSnapshotResponse,
    *,
    journal: JournalStore | None = None,
) -> WaitPointSnapshot:
    """Extract normalized ``WaitPointSnapshot`` from an atomic ``SessionSnapshotResponse``.

    Question authorship is verified strictly via ``journal`` (U02 ``JournalStore``) because
    public SSE/snapshot ``question`` events intentionally omit role metadata. When ``journal``
    is absent or the question record has no recorded role, ``target_role`` remains ``None``
    rather than being guessed.
    """
    closed_reason: CloseReason | None = (
        snapshot.closed.reason if snapshot.closed is not None else None
    )
    if snapshot.pending is None:
        return WaitPointSnapshot(
            session_id=snapshot.session_id,
            mode=snapshot.mode,
            cursor=snapshot.cursor,
            wait_kind=None,
            wait_id=None,
            target_role=None,
            revision=None,
            question_text=None,
            card_fields=None,
            can_stop=snapshot.can_stop,
            closed_reason=closed_reason,
        )

    wait_kind = cast(WaitKind, snapshot.pending.kind)
    wait_id = snapshot.pending.id

    if wait_kind == "prompt":
        return WaitPointSnapshot(
            session_id=snapshot.session_id,
            mode=snapshot.mode,
            cursor=snapshot.cursor,
            wait_kind="prompt",
            wait_id=wait_id,
            target_role="orchestrator" if snapshot.mode == "work" else None,
            revision=None,
            question_text=None,
            card_fields=None,
            can_stop=snapshot.can_stop,
            closed_reason=closed_reason,
        )

    if wait_kind == "question":
        question_text: str | None = None
        for env in reversed(snapshot.events):
            data = env.data
            if isinstance(data, QuestionEventData) and data.wait_id == wait_id:
                question_text = data.text
                break
        target_role = _lookup_journal_wait_role(
            journal,
            session_id=snapshot.session_id,
            public_kind="question",
            wait_id=wait_id,
        )
        return WaitPointSnapshot(
            session_id=snapshot.session_id,
            mode=snapshot.mode,
            cursor=snapshot.cursor,
            wait_kind="question",
            wait_id=wait_id,
            target_role=target_role,
            revision=None,
            question_text=question_text,
            card_fields=None,
            can_stop=snapshot.can_stop,
            closed_reason=closed_reason,
        )

    # wait_kind == "card"
    revision: int | None = None
    card_fields: dict[str, Any] | None = None
    for env in reversed(snapshot.events):
        data = env.data
        if isinstance(data, CardEventData) and data.wait_id == wait_id:
            revision = data.revision
            card_fields = {
                "server_name": data.server_name,
                "short_desc": data.short_desc,
                "tags": list(data.tags),
                "tags_short_desc": dict(data.tags_short_desc),
                "consent_text": data.consent_text,
            }
            break

    journal_role = _lookup_journal_wait_role(
        journal,
        session_id=snapshot.session_id,
        public_kind="card",
        wait_id=wait_id,
    )
    # Per docs/canon/contracts/eval-case.md: in add mode a shown card belongs to curator by phase.
    card_role: RoleName | None = (
        journal_role if journal_role is not None else ("curator" if snapshot.mode == "add" else None)
    )
    return WaitPointSnapshot(
        session_id=snapshot.session_id,
        mode=snapshot.mode,
        cursor=snapshot.cursor,
        wait_kind="card",
        wait_id=wait_id,
        target_role=card_role,
        revision=revision,
        question_text=None,
        card_fields=card_fields,
        can_stop=snapshot.can_stop,
        closed_reason=closed_reason,
    )


async def extract_wait_point(
    manager: SessionManager,
    session_id: str,
    *,
    journal: JournalStore | None = None,
) -> WaitPointSnapshot:
    """Fetch an atomic session snapshot from ``manager`` and extract its ``WaitPointSnapshot``."""
    snapshot = await manager.get_snapshot(session_id)
    return extract_wait_point_from_snapshot(snapshot, journal=journal)


def assert_expected_wait(
    snapshot: WaitPointSnapshot,
    *,
    wait_kind: WaitKind | None,
    target_role: RoleName | None = None,
    revision: int | None = None,
) -> WaitPointSnapshot:
    """Verify exact wait-point expectations and raise ``WaitMismatchError`` on first divergence."""
    if snapshot.wait_kind != wait_kind:
        raise WaitMismatchError(
            snapshot=snapshot,
            mismatch_field="wait_kind",
            expected_wait_kind=wait_kind,
            expected_target_role=target_role,
            expected_revision=revision,
        )
    if target_role is not None and snapshot.target_role != target_role:
        raise WaitMismatchError(
            snapshot=snapshot,
            mismatch_field="target_role",
            expected_wait_kind=wait_kind,
            expected_target_role=target_role,
            expected_revision=revision,
        )
    if revision is not None and snapshot.revision != revision:
        raise WaitMismatchError(
            snapshot=snapshot,
            mismatch_field="revision",
            expected_wait_kind=wait_kind,
            expected_target_role=target_role,
            expected_revision=revision,
        )
    return snapshot


@dataclass(frozen=True)
class ScriptedInputStep:
    """One scripted engineer action guarded by an exact expected wait-point selector."""

    command_id: str
    input_kind: UserInputKind
    expected_wait_kind: WaitKind | None
    expected_target_role: RoleName | None = None
    expected_revision: int | None = None
    text: str | None = None


async def drive_wait_step(
    manager: SessionManager,
    session_id: str,
    step: ScriptedInputStep,
    *,
    journal: JournalStore | None = None,
    await_background: bool = True,
    step_timeout_s: float = 15.0,
) -> tuple[WaitPointSnapshot, CommandReceipt]:
    """Assert expected wait point FIRST, then send command with exact ``pending.id`` -> ``wait_id``.

    If the actual wait point disagrees with ``step`` on ``wait_kind``, ``target_role``, or
    ``revision``, raises ``WaitMismatchError`` immediately WITHOUT calling ``manager.submit_input``.
    """
    wait_point = await extract_wait_point(manager, session_id, journal=journal)
    assert_expected_wait(
        wait_point,
        wait_kind=step.expected_wait_kind,
        target_role=step.expected_target_role,
        revision=step.expected_revision,
    )

    input_payload: PromptInput | ReplyInput | RemarkInput | ConfirmInput | DeclineInput | StopInput
    if step.input_kind == "stop":
        input_payload = StopInput(kind="stop")
    else:
        if wait_point.wait_id is None:
            raise WaitMismatchError(
                snapshot=wait_point,
                mismatch_field="wait_kind",
                expected_wait_kind=step.expected_wait_kind,
                expected_target_role=step.expected_target_role,
                expected_revision=step.expected_revision,
            )
        if step.input_kind == "prompt":
            if step.text is None:
                raise ValueError("ScriptedInputStep(input_kind='prompt') requires non-None text.")
            input_payload = PromptInput(kind="prompt", wait_id=wait_point.wait_id, text=step.text)
        elif step.input_kind == "reply":
            if step.text is None:
                raise ValueError("ScriptedInputStep(input_kind='reply') requires non-None text.")
            input_payload = ReplyInput(kind="reply", wait_id=wait_point.wait_id, text=step.text)
        elif step.input_kind == "remark":
            if step.text is None:
                raise ValueError("ScriptedInputStep(input_kind='remark') requires non-None text.")
            input_payload = RemarkInput(kind="remark", wait_id=wait_point.wait_id, text=step.text)
        elif step.input_kind == "confirm":
            input_payload = ConfirmInput(kind="confirm", wait_id=wait_point.wait_id)
        elif step.input_kind == "decline":
            input_payload = DeclineInput(kind="decline", wait_id=wait_point.wait_id)
        else:  # pragma: no cover — exhaustive for UserInputKind
            raise ValueError(f"Unsupported input_kind: {step.input_kind!r}")

    receipt = await manager.submit_input(
        session_id,
        SessionInputRequest(command_id=step.command_id, input=input_payload),
    )
    if await_background:
        await manager.wait_for_background_step(session_id, timeout=step_timeout_s)
    return wait_point, receipt


# ---------------------------------------------------------------------------
# H-P6 SystemToolkitInstaller Manifest Factory Helper
# ---------------------------------------------------------------------------


def make_system_manifest_spec_factory(
    *,
    catalog: ToolkitCatalogRegistry | None = None,
    manifest_version: str = "v0.4-min",
    profile_builder: Callable[[AddConsentPayload], HostObservationProfile] | None = None,
) -> ManifestSpecFactory:
    """Build an ``AddGraphDeps.manifest_spec_factory`` aligned with ``H-P6`` ``ToolkitManifest``."""
    registry = catalog if catalog is not None else ToolkitCatalogRegistry()

    def _factory(payload: AddConsentPayload) -> InstallManifestSpec:
        profile = (
            profile_builder(payload)
            if profile_builder is not None
            else HostObservationProfile(tags=payload.supported_manifest_tags)
        )
        eff_version = (
            manifest_version
            if manifest_version in registry.versions
            else registry.active_version
        )
        manifest = registry.build_manifest(profile, version=eff_version)
        return manifest_to_install_spec(manifest)

    return _factory


# ---------------------------------------------------------------------------
# Group I (I10 / I11) Reproducible 4-Role & Single-Handle Reference Inputs
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class I10ReferenceInput:
    """One reproducible reference ``ModelInput`` with canonical wire stats and budget result."""

    key: str
    role: RoleName
    description: str
    prompt_hash: str
    model_input: ModelInput
    tool_names: tuple[str, ...]
    prepared: PreparedRequest
    prepared_bytes_len: int
    prepared_sha256: str
    budget_result: ContextBudgetResult | None = None

    def to_summary_dict(self) -> dict[str, Any]:
        """Export deterministic measurement summary for Group I (``I10`` / ``I11``) benchmarks."""
        return {
            "key": self.key,
            "role": self.role,
            "description": self.description,
            "prompt_hash": self.prompt_hash,
            "message_count": len(self.model_input.messages),
            "tool_count": len(self.tool_names),
            "tool_names": list(self.tool_names),
            "prepared_bytes_len": self.prepared_bytes_len,
            "prepared_sha256": self.prepared_sha256,
            "input_tokens": (
                self.budget_result.input_tokens if self.budget_result is not None else None
            ),
            "budget_ok": self.budget_result.allowed if self.budget_result is not None else None,
            "max_input_tokens": (
                self.budget_result.max_input_tokens if self.budget_result is not None else None
            ),
        }


@dataclass(frozen=True)
class I10ReferenceBundle:
    """Complete reproducible reference set of all 4 roles + A-04 single-handle scenario for I10/I11."""

    model_config: ModelConfig
    orchestrator: I10ReferenceInput
    local_agent: I10ReferenceInput
    local_agent_single_handle: I10ReferenceInput
    inspector: I10ReferenceInput
    curator: I10ReferenceInput

    @property
    def all_inputs(self) -> tuple[I10ReferenceInput, ...]:
        return (
            self.orchestrator,
            self.local_agent,
            self.local_agent_single_handle,
            self.inspector,
            self.curator,
        )

    def by_key(self) -> dict[str, I10ReferenceInput]:
        return {item.key: item for item in self.all_inputs}

    def to_summary_dict(self) -> dict[str, Any]:
        return {
            "model": self.model_config.model,
            "num_ctx": self.model_config.num_ctx,
            "num_predict": self.model_config.num_predict,
            "think": self.model_config.think,
            "seed": self.model_config.seed,
            "inputs": [item.to_summary_dict() for item in self.all_inputs],
        }


def _pack_reference_input(
    *,
    key: str,
    role: RoleName,
    description: str,
    prompt_hash: str,
    model_input: ModelInput,
    config: ModelConfig,
    context_gate: ContextBudgetGate | None,
) -> I10ReferenceInput:
    prepared = prepare_request(model_input, config)
    budget = context_gate.check_prepared(
        prepared,
        num_ctx=config.num_ctx,
        num_predict=config.num_predict,
    ) if context_gate is not None else None
    tool_names = tuple(
        str(tool["function"]["name"])
        for tool in model_input.tools
        if isinstance(tool, Mapping) and isinstance(tool.get("function"), Mapping)
    )
    return I10ReferenceInput(
        key=key,
        role=role,
        description=description,
        prompt_hash=prompt_hash,
        model_input=model_input,
        tool_names=tool_names,
        prepared=prepared,
        prepared_bytes_len=len(prepared.body),
        prepared_sha256=sha256_bytes(prepared.body),
        budget_result=budget,
    )


def build_i10_four_role_reference_inputs(
    *,
    config: ModelConfig | None = None,
    context_gate: ContextBudgetGate | None = None,
    seed: int = 42,
) -> I10ReferenceBundle:
    """Construct reproducible canonical ``ModelInput`` instances for all 4 roles + A-04 single-handle.

    All inputs use the tracked versioned Russian prompts from ``stackhand/agents/prompts/``,
    the production ``assemble_*_input`` context builders, and the canonical ``H-P1``/``H-P4``
    inlined tool schemas from ``stackhand.handles.available`` — with ZERO SSH secrets.
    """
    effective_config = (
        config if config is not None else QWEN38_27B_PROFILE.to_model_config(seed=seed)
    )
    orch_prompt = load_orchestrator_prompt()
    local_prompt = load_local_agent_prompt()
    insp_prompt = load_inspector_prompt()
    cur_prompt = load_curator_prompt()

    # Shared canonical server records (no SSH keys!)
    servers_brief = project_orchestrator_servers(
        [
            {
                "server-name": "web-01",
                "ip": "192.0.2.10",
                "user": "reader",
                "tags": ["host", "web"],
                "short-desc": "Основной веб-сервер сайта компании на nginx",
                "tags-short-desc": {
                    "host": "Ubuntu 24.04 LTS, 4 vCPU, 8 ГБ RAM",
                    "web": "nginx обслуживает HTTPS-сайт shop.example.ru",
                },
            },
            {
                "server-name": "srv-1c",
                "ip": "192.0.2.20",
                "user": "reader",
                "tags": ["host", "unsupported:1c", "unsupported:db"],
                "short-desc": "Сервер 1С:Предприятие и PostgreSQL бухгалтерии",
                "tags-short-desc": {
                    "host": "Ubuntu 24.04 LTS, 8 vCPU, 32 ГБ RAM, резервные копии на NAS",
                    "unsupported:1c": "Сервер приложений 1С:Предприятие (вне обслуживания)",
                    "unsupported:db": "PostgreSQL для баз 1С (вне обслуживания)",
                },
            },
        ]
    )

    # 1. Orchestrator full input (A13)
    work_state = WorkGraphState(
        thread_id="i10-ref-work",
        initial_prompt="Что грузит сайт сейчас?",
        initial_prompt_received_at="2026-12-08T12:00:00+03:00",
        servers=servers_brief,
    )
    orch_input = assemble_orchestrator_input(work_state, instruction=orch_prompt)

    # 2. Local agent initial input (A14, host + web tags)
    web_full_record = {
        "full-desc": (
            "Веб-сервер web-01 (Ubuntu 24.04 LTS, 4 vCPU, 8 ГБ RAM, диск 80 ГБ NVMe). "
            "Обслуживает сайт shop.example.ru через nginx с HTTPS-сертификатом."
        ),
        "tags-full-desc": {
            "host": "Ubuntu 24.04 LTS, systemd, cron-задания ротации, тома / (80 ГБ).",
            "web": "nginx 1.24, сайт shop.example.ru, журналы /var/log/nginx/access.log и error.log.",
        },
    }
    local_initial_state = LocalAgentRunState.new_run(
        thread_id="i10-ref-work",
        run_id="i10-ref-run-1",
        parent_call_id="i10-ref-delegate-1",
        prompt=(
            "На web-01 проверьте пики загрузки CPU свыше 80 % за 6 декабря 2026. "
            "Границы окна: start=2026-12-06T00:00:00+03:00, end=2026-12-07T00:00:00+03:00."
        ),
        server_record=web_full_record,
        server_tags=("host", "web"),
        server_id="srv-web-01",
    )
    local_input = assemble_local_agent_input(
        local_initial_state,
        instruction=local_prompt,
        handle_catalog=available,
    )

    # 3. A-04 single-handle scenario: local_agent after one `host.now_resources` read ready to `answer`
    now_obs = Observation(
        data=[
            {
                "cpu_usage_pct": 24.0,
                "mem_used_pct": 50.0,
                "top_processes": [{"pid": 4210, "name": "worker", "cpu_pct": 24.0}],
            }
        ],
        observed_at="2026-12-08T09:00:00Z",
        warnings=[],
        truncated=False,
    )
    local_single_state = LocalAgentRunState.new_run(
        thread_id="i10-ref-work-single",
        run_id="i10-ref-run-single",
        parent_call_id="i10-ref-delegate-single",
        prompt=(
            "Проверьте текущую загрузку сервера web-01 и наиболее активные процессы. "
            "Верните измеренные значения, момент наблюдения и источник."
        ),
        server_record=web_full_record,
        server_tags=("host", "web"),
        server_id="srv-web-01",
    )
    local_single_state.history.append(
        ExecutedActionEvent(
            call_id="i10-ref-read-1",
            name="host.now_resources",
            arguments={},
            result_content=now_obs.wire(),
            thinking="Для текущей нагрузки выполню разовую проверку ресурсов.",
        )
    )
    local_single_state.quotas.read_remaining = 19
    local_single_input = assemble_local_agent_input(
        local_single_state,
        instruction=local_prompt,
        handle_catalog=available,
    )

    # 4. Inspector full input (A15) with H03 checklist + 12 insp.* + ask-user + submit
    add_insp_state = AddGraphState(
        thread_id="i10-ref-add",
        preflight_status="admitted",
        admitted_form=project_inspector_form(
            {
                "conn-ip": "192.0.2.30",
                "conn-user": "deployer",
                "description": "Сервер бухгалтерии, резервные копии БД лежат в /backup.",
            }
        ),
        checklist=format_inspector_checklist(),
        active_role="inspector",
    )
    insp_input = assemble_inspector_input(
        add_insp_state,
        instruction=insp_prompt,
        handle_catalog=available,
    )

    # 5. Curator full input (A16) with artifact + brief others
    artifact = project_inspector_artifact(
        {
            "full-desc": (
                "Сервер PostgreSQL бухгалтерии (Ubuntu 22.04 LTS, 2 vCPU, 8 ГБ RAM). "
                "Задание cron сохраняет дампы в /mnt/nas/pg (подтверждено инженером как NAS; "
                "каталог /backup из формы отсутствует)."
            ),
            "tags": ["host", "unsupported:db"],
            "tags-full-desc": {
                "host": "Ubuntu 22.04 LTS, cron pg_dump в /mnt/nas/pg, диск 80 ГБ.",
                "unsupported:db": "PostgreSQL 15 установлен и запущен (вне программы-минимум).",
            },
        }
    )
    others = project_curator_others(
        [
            {
                "server-name": "web-01",
                "tags": ["host", "web"],
                "short-desc": "Основной веб-сервер сайта компании на nginx",
            },
            {
                "server-name": "srv-1c",
                "tags": ["host", "unsupported:1c", "unsupported:db"],
                "short-desc": "Сервер 1С:Предприятие и PostgreSQL бухгалтерии",
            },
        ]
    )
    add_cur_state = AddGraphState(
        thread_id="i10-ref-add",
        preflight_status="admitted",
        admitted_form=add_insp_state.admitted_form,
        checklist=add_insp_state.checklist,
        active_role="curator",
        artifact=artifact,
        others=others,
    )
    cur_input = assemble_curator_input(add_cur_state, instruction=cur_prompt)

    return I10ReferenceBundle(
        model_config=effective_config,
        orchestrator=_pack_reference_input(
            key="orchestrator",
            role="orchestrator",
            description="Working chat orchestrator initial turn (A13, 2 servers, 4 tools)",
            prompt_hash=orch_prompt.version_hash,
            model_input=orch_input,
            config=effective_config,
            context_gate=context_gate,
        ),
        local_agent=_pack_reference_input(
            key="local_agent",
            role="local_agent",
            description="Local agent initial turn on host+web server (A14, 20 handles + 2 terminal tools)",
            prompt_hash=local_prompt.version_hash,
            model_input=local_input,
            config=effective_config,
            context_gate=context_gate,
        ),
        local_agent_single_handle=_pack_reference_input(
            key="local_agent_single_handle",
            role="local_agent",
            description="A-04 single-handle scenario: local_agent post host.now_resources turn",
            prompt_hash=local_prompt.version_hash,
            model_input=local_single_input,
            config=effective_config,
            context_gate=context_gate,
        ),
        inspector=_pack_reference_input(
            key="inspector",
            role="inspector",
            description="Onboarding inspector initial turn with H03 checklist (A15, 12 insp.* + 2 actions)",
            prompt_hash=insp_prompt.version_hash,
            model_input=insp_input,
            config=effective_config,
            context_gate=context_gate,
        ),
        curator=_pack_reference_input(
            key="curator",
            role="curator",
            description="Onboarding curator initial turn with artifact + brief others (A16, 3 tools)",
            prompt_hash=cur_prompt.version_hash,
            model_input=cur_input,
            config=effective_config,
            context_gate=context_gate,
        ),
    )


def summarize_wait_points(snapshots: Sequence[WaitPointSnapshot]) -> list[dict[str, Any]]:
    """Serialize a sequence of ``WaitPointSnapshot`` objects for Group E runner export."""
    return [snap.to_dict() for snap in snapshots]


__all__ = [
    "I10ReferenceBundle",
    "I10ReferenceInput",
    "ScriptedInputStep",
    "WaitMismatchError",
    "WaitPointSnapshot",
    "assert_expected_wait",
    "build_i10_four_role_reference_inputs",
    "drive_wait_step",
    "extract_wait_point",
    "extract_wait_point_from_snapshot",
    "make_system_manifest_spec_factory",
    "summarize_wait_points",
]
