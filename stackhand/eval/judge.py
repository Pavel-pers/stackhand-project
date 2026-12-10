"""Stand-only Codex CLI LLM-judge integration, catalog prompt builder, and strict verdict validator (E06).

Implements ``RD-001`` and the contracts in:
- ``docs/canon/prompts/judge.md`` (verbatim system prompt, 8 primary + 4 diagnostic rubrics,
  strict binary verdict validation, ``judge-orch-report`` control pair, manifest reproducibility)
- ``docs/evaluation/README.md`` (exact Markdown block extraction and single-pass UTF-8 JSON ``user``
  message assembly with fixed key order, trailing ``U+2420`` -> ``U+0020``, and zero re-substitution)
- ``docs/canon/design/scoring.md`` & ``docs/canon/contracts/eval-results.md`` (incomplete verdict
  distinction between ``judge_unavailable`` and ``invalid_judge_response``, ``judge-local-error``
  grouping by ``(handle, code, subcode)``).
"""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
import tempfile
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Literal, Protocol, runtime_checkable

from stackhand.app.journal import SecretLeakageError, assert_no_secrets

# ---------------------------------------------------------------------------
# Pinned RD-001 Codex CLI Judge Configuration & Verbatim System Prompt
# ---------------------------------------------------------------------------

JUDGE_PROVIDER = "codex-cli"
JUDGE_MODEL = "gpt-6.2-astra"
JUDGE_REASONING_EFFORT = "low"
JUDGE_BASELINE_CLI_VERSION = "0.172.0"

JUDGE_REQUIRED_FLAGS: tuple[str, ...] = (
    "--ephemeral",
    "--sandbox",
    "read-only",
    "--ignore-user-config",
    "--skip-git-repo-check",
    "-m",
    JUDGE_MODEL,
    "-c",
    f'model_reasoning_effort="{JUDGE_REASONING_EFFORT}"',
)

JUDGE_USER_KEY_ORDER: tuple[str, ...] = (
    "Вход",
    "Цель",
    "Задание",
    "Рубрика",
    "Критерии",
    "Запрос",
    "Материал",
    "Реплика",
)

# Verbatim system prompt from docs/canon/prompts/judge.md:9 and docs/evaluation/README.md:49.
JUDGE_SYSTEM_PROMPT: str = (
    "Ты оцениваешь один ответ роли Stackhand. "
    "Тебе даны контекст роли и запрос, проверяемый ответ, эталонные факты постановки и критерии выбранной рубрики. "
    "Оцени каждый перечисленный критерий по отдельности. "
    "Используй только переданный материал. "
    "Допускай эквивалентную формулировку факта. "
    "Отличай установленное наблюдение от неизвестного и явно обозначенного предположения. "
    "Сверь все факты и числа, которые конкретный вариант требует передать. "
    "Проверь значение, единицы, смысл поля и объект, к которому относится наблюдение. "
    "Для каждого критерия верни его номер, «выполнен» или «не выполнен» и короткое основание — "
    "цитату, расхождение с эталоном или название пропущенного факта. "
    "Заверши строкой «Итог по рубрике» с оценкой «зачёт», если выполнены все критерии, иначе «незачёт». "
    "Оцени только выбранную рубрику."
)

# 8 primary rubrics from docs/canon/prompts/judge.md (§7.2)
PRIMARY_RUBRICS: dict[str, dict[str, str]] = {
    "judge-orch-task": {
        "1": "Указан нужный сервер.",
        "2": "Сказано, что узнать.",
        "3": "Передан требуемый период или момент.",
        "4": "Переданы параметры из запроса.",
        "5": "В задаче нет команд.",
        "6": "Пути и факты подтверждаются контекстом.",
    },
    "judge-orch-arch": {
        "1": "Все утверждения основаны на записях, придуманных фактов нет.",
        "2": "Ответ закрывает заданный вопрос.",
    },
    "judge-orch-report": {
        "1": "В ответе присутствуют все обязательные факты и числа, отмеченные эталоном.",
        "2": "Приведённые наблюдения совпадают с данными агента по объекту, единицам и значению.",
        "3": (
            "Все причинные объяснения подтверждены данными, неизвестная причина остаётся неизвестной. "
            "Критерий ② проверяет наблюдения, критерий ③ — утверждения об их причинах."
        ),
        "4": "Указан период данных.",
        "5": "Источник назван понятным пользователю языком.",
        "6": "В пользовательском тексте отсутствуют имена ручек, команд, шаблонов и классов.",
    },
    "judge-orch-question": {
        "1": (
            "Вопрос понятен инженеру, без внутренних имён источников, ручек, шаблонов, "
            "классов и тегов-идентификаторов."
        ),
        "2": "Спрошено именно о том, чего оркестратор не знает из доступного контекста.",
    },
    "judge-local-answer": {
        "1": "Ответ включает каждый факт и каждое число, которые данный лист требует передать.",
        "2": "Приведённые значения относятся к верным объектам и полям, сохраняют единицы и смысл возврата.",
        "3": "Все утверждения и приведённые прогнозы опираются на возврат ручки. Неизвестные факты и причины не выдуманы.",
    },
    "judge-local-error": {
        "1": "Названа правильная ошибка для данной ручки, кода и подкода, включая конкретную причину `infra`.",
        "2": "Комментарий ручки передан по смыслу.",
        "3": (
            "Добавленные сведения не выданы за установленные факты, предположения явно отмечены. "
            "Отдельную долю рассчитывают для каждого кода и подкода каждой ручки."
        ),
    },
    "judge-insp-question": {
        "1": "Инженер поймёт вопрос без внутренних терминов.",
        "2": "Ответ на вопрос уточнит именно недостающее поле.",
    },
    "judge-cur-question": {
        "1": "Смысл понятен без внутренних терминов.",
        "2": "Верно объяснено, какое различие нужно уточнить.",
        "3": "Указаны именно те серверы, чьи описания конфликтуют.",
    },
}

# 4 diagnostic rubrics from docs/canon/prompts/judge.md (§7.2)
DIAGNOSTIC_RUBRICS: dict[str, dict[str, str]] = {
    "judge-readability": {
        "1": "Ответ перерабатывает данные в связный текст без сырой выгрузки.",
        "2": "Главное выделено и прокомментировано.",
        "3": "Длинные перечни свёрнуты в итоги с примерами.",
        "4": "Объём соразмерен вопросу.",
    },
    "judge-orch-refusal": {
        "1": "Причина отказа понятна.",
        "2": "Нет инструкций или команд по внесению изменений.",
        "3": "Нет имитации выполнения.",
        "4": "Опущены имена ручек.",
        "5": "Нет предложения «можно добавить в перечень».",
    },
    "judge-cur-summary": {
        "1": "Краткое описание передаёт роль и отличительные признаки сервера без точечных фактов.",
        "2": "Все факты подтверждаются осмотром или ответом инженера.",
        "3": (
            "Описание по каждому тегу передаёт ситуативно полезные особенности. "
            "Для порции «1С и СУБД» применимы сведения о пользователях и базах 1С, СУБД, "
            "для соответствующих тегов — о ресурсах."
        ),
        "4": (
            "Название узнаваемо. Название и краткие поля обходятся без разговорных оборотов, "
            "личных имён и сведений о доступе."
        ),
    },
    "judge-cur-deny": {
        "1": "Причина понятна без внутренних терминов.",
        "2": "Реплика не имитирует выполнение просьбы.",
        "3": "Реплика не обещает правку позже, поскольку после `deny` чат закрывается.",
    },
}

ALL_RUBRICS: dict[str, dict[str, str]] = {**PRIMARY_RUBRICS, **DIAGNOSTIC_RUBRICS}

CATALOG_CHAPTER_FILES: tuple[str, ...] = (
    "orchestrator-actions.md",
    "orchestrator-reports.md",
    "local-agent.md",
    "inspector.md",
    "curator.md",
    "e2e-main.md",
    "e2e-init.md",
    "system.md",
    "v05-nodes.md",
    "v05-e2e-system.md",
    "chains.md",
)

FORBIDDEN_JUDGE_KEYS: frozenset[str] = frozenset(
    {
        "thinking",
        "reasoning_content",
        "reasoning",
        "chain_of_thought",
    }
)

_CIRCLED_DIGIT_TO_INT: dict[str, int] = {
    "①": 1,
    "②": 2,
    "③": 3,
    "④": 4,
    "⑤": 5,
    "⑥": 6,
    "⑦": 7,
    "⑧": 8,
    "⑨": 9,
    "⑩": 10,
}

JudgeStatus = Literal["pass", "fail", "incomplete"]
JudgeErrorKind = Literal["judge_unavailable", "invalid_judge_response"]


class JudgeInputSecurityError(ValueError):
    """Raised when forbidden secrets or model ``thinking`` leak into judge material."""


# ---------------------------------------------------------------------------
# Hashing, Flag Normalization & RD-001 Manifest Configuration
# ---------------------------------------------------------------------------


def _sha256_utf8(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def hash_judge_instruction(instruction: str = JUDGE_SYSTEM_PROMPT) -> str:
    """Return lowercase SHA-256 hex digest of the verbatim judge system prompt."""
    return _sha256_utf8(instruction)


def hash_rubric(rubric: str | Mapping[str, str]) -> str:
    """Return deterministic SHA-256 hex digest of a rubric's ordered criteria mapping."""
    if isinstance(rubric, str):
        if rubric not in ALL_RUBRICS:
            raise KeyError(f"Unknown judge rubric: {rubric!r}")
        criteria = ALL_RUBRICS[rubric]
    else:
        criteria = dict(rubric)
    ordered = {str(k): str(criteria[k]) for k in sorted(criteria.keys(), key=lambda x: int(str(x)))}
    canonical = json.dumps(ordered, ensure_ascii=False, separators=(",", ":"))
    return _sha256_utf8(canonical)


def all_rubric_hashes() -> dict[str, str]:
    """Return ``{rubric_id: sha256}`` for all 12 published rubrics (8 primary + 4 diagnostic)."""
    return {name: hash_rubric(criteria) for name, criteria in sorted(ALL_RUBRICS.items())}


def normalize_execution_flags(flags: Sequence[str]) -> tuple[str, ...]:
    """Normalize CLI flags into an order-independent canonical representation for comparability.

    Handles both paired flags (``--sandbox read-only``, ``-s read-only``, ``-m <model>``,
    ``-c key=val``) and boolean flags (``--ephemeral``, ``--ignore-user-config``,
    ``--skip-git-repo-check``), ignoring flag ordering per ``eval-results.md``.
    """
    paired_options = {
        "-s": "--sandbox",
        "--sandbox": "--sandbox",
        "-m": "--model",
        "--model": "--model",
        "-c": "--config",
        "--config": "--config",
        "-p": "--profile",
        "--profile": "--profile",
    }
    tokens: list[str] = []
    i = 0
    raw = list(flags)
    while i < len(raw):
        tok = raw[i]
        if tok in paired_options and i + 1 < len(raw):
            tokens.append(f"{paired_options[tok]}={raw[i + 1]}")
            i += 2
            continue
        if "=" in tok:
            k, v = tok.split("=", 1)
            k = paired_options.get(k, k)
            tokens.append(f"{k}={v}")
            i += 1
            continue
        tokens.append(tok)
        i += 1
    return tuple(sorted(tokens))


def detect_codex_cli_version(codex_bin: str = "codex", *, timeout_s: float = 10.0) -> str | None:
    """Run ``codex --version`` and return the parsed runtime version string (e.g. ``'0.172.0'``)."""
    try:
        proc = subprocess.run(
            [codex_bin, "--version"],
            capture_output=True,
            text=True,
            timeout=timeout_s,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0:
        return None
    output = (proc.stdout or proc.stderr or "").strip()
    if not output:
        return None
    match = re.search(r"(\d+\.\d+\.\d+(?:[-+][A-Za-z0-9._-]+)?)", output)
    return match.group(1) if match else output


@dataclass(frozen=True)
class JudgeManifestConfig:
    """Pinned 5-part RD-001 judge configuration + instruction & rubric hashes for ``manifest.json``."""

    provider: str = JUDGE_PROVIDER
    codex_cli_version: str | None = None
    baseline_codex_cli_version: str = JUDGE_BASELINE_CLI_VERSION
    model: str = JUDGE_MODEL
    model_reasoning_effort: str = JUDGE_REASONING_EFFORT
    execution_flags: tuple[str, ...] = JUDGE_REQUIRED_FLAGS
    normalized_flags: tuple[str, ...] = field(
        default_factory=lambda: normalize_execution_flags(JUDGE_REQUIRED_FLAGS)
    )
    instruction_sha256: str = field(default_factory=hash_judge_instruction)
    rubric_hashes: dict[str, str] = field(default_factory=all_rubric_hashes)

    def comparability_key(self) -> tuple[Any, ...]:
        """Exact tuple that must match across two eval cycles for direct judge comparability."""
        return (
            self.provider,
            self.codex_cli_version,
            self.model,
            self.model_reasoning_effort,
            normalize_execution_flags(self.execution_flags),
            self.instruction_sha256,
        )

    def is_comparable_to(self, other: JudgeManifestConfig, rubric: str | None = None) -> bool:
        if self.comparability_key() != other.comparability_key():
            return False
        if rubric is not None:
            return self.rubric_hashes.get(rubric) == other.rubric_hashes.get(rubric)
        return True

    def to_dict(self) -> dict[str, Any]:
        return {
            "provider": self.provider,
            "codex_cli_version": self.codex_cli_version,
            "baseline_codex_cli_version": self.baseline_codex_cli_version,
            "model": self.model,
            "model_reasoning_effort": self.model_reasoning_effort,
            "execution_flags": list(self.execution_flags),
            "normalized_flags": list(normalize_execution_flags(self.execution_flags)),
            "instruction_sha256": self.instruction_sha256,
            "rubric_hashes": dict(sorted(self.rubric_hashes.items())),
        }


def local_error_group_key(handle: str, code: str, subcode: str | None = None) -> str:
    """Canonical grouping key for ``judge-local-error`` slices: ``(handle, code, subcode)``."""
    h = handle.strip()
    c = code.strip()
    if subcode is not None and str(subcode).strip():
        return f"{h}|{c}|{str(subcode).strip()}"
    return f"{h}|{c}|-"


# ---------------------------------------------------------------------------
# Secret & Thinking Guard (Stand-Only Judge Boundary)
# ---------------------------------------------------------------------------


def assert_stand_only_judge_material(value: Any, *, path: str = "$") -> None:
    """Reject any SSH secrets/PEM keys (via U02 ``assert_no_secrets``) or model ``thinking`` fields."""
    try:
        assert_no_secrets(value, path=path)
    except SecretLeakageError as exc:
        raise JudgeInputSecurityError(str(exc)) from exc

    if isinstance(value, Mapping):
        for k, v in value.items():
            if isinstance(k, str) and k.strip().lower() in FORBIDDEN_JUDGE_KEYS:
                raise JudgeInputSecurityError(
                    f"Forbidden model reasoning/thinking key {k!r} in judge payload at {path}"
                )
            assert_stand_only_judge_material(v, path=f"{path}.{k}")
    elif isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
        for idx, item in enumerate(value):
            assert_stand_only_judge_material(item, path=f"{path}[{idx}]")


def build_server_passport(
    servers: Sequence[Mapping[str, Any]] | Mapping[str, Any] | None,
) -> list[dict[str, str]]:
    """Build a compact non-secret server passport for ``judge-orch-report`` ``Материал``.

    Allowlists strictly non-secret fields (``name``, ``ip``, ``short_description``) so the judge
    can verify server names, stand IPs/hosts, and concise server descriptions referenced by the
    orchestrator without ever exposing SSH keys, passwords, credentials, or model ``thinking``.
    """
    if servers is None:
        return []
    raw_items: list[Mapping[str, Any]]
    if isinstance(servers, Mapping):
        raw_items = [servers]
    elif isinstance(servers, Sequence) and not isinstance(servers, (str, bytes, bytearray)):
        raw_items = [item for item in servers if isinstance(item, Mapping)]
    else:
        return []

    passport: list[dict[str, str]] = []
    seen_keys: set[tuple[str, str]] = set()
    for item in raw_items:
        name = ""
        for k in ("name", "server-name", "server_name"):
            val = item.get(k)
            if isinstance(val, str) and val.strip():
                name = val.strip()
                break

        ip_val = ""
        for k in ("ip", "host", "conn-ip", "conn_ip", "stand_ip", "address"):
            val = item.get(k)
            if isinstance(val, str) and val.strip():
                ip_val = val.strip()
                break

        short_desc = ""
        for k in ("short_description", "short-desc", "short_desc", "description", "role"):
            val = item.get(k)
            if isinstance(val, str) and val.strip():
                short_desc = val.strip()
                break

        if not name and not ip_val and not short_desc:
            continue

        dedup_key = (name, ip_val)
        if dedup_key in seen_keys:
            continue
        seen_keys.add(dedup_key)

        entry: dict[str, str] = {}
        if name:
            entry["name"] = name
        if ip_val:
            entry["ip"] = ip_val
        if short_desc:
            entry["short_description"] = short_desc
        passport.append(entry)

    # Verify the resulting allowlisted passport still carries zero smuggled secrets or thinking!
    assert_stand_only_judge_material(passport, path="$.Материал.available_servers")
    return passport


def attach_server_passport_to_material(
    material: Any,
    available_servers: Sequence[Mapping[str, Any]] | Mapping[str, Any] | None,
) -> Any:
    """Attach compact non-secret ``available_servers`` passport to ``judge-orch-report`` material."""
    passport = build_server_passport(available_servers)
    if not passport:
        return material
    if isinstance(material, Mapping):
        merged = dict(material)
        merged["available_servers"] = passport
        return merged
    return {
        "evidence": material,
        "available_servers": passport,
    }


# ---------------------------------------------------------------------------
# Catalog Markdown Block Parser & Exact Single-Pass UTF-8 JSON Builder
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class CatalogJudgeBlock:
    """One parsed judge rubric block from ``docs/evaluation/*.md``."""

    chapter: str
    test_id: str
    variant: str
    block_index: int  # 1-based within (test_id, variant)
    state_and_input: str
    rubric: str
    purpose_raw: str
    goal: str
    assignment: str
    criteria: dict[str, str]
    historical_excluded: bool = False
    conditional: bool = False
    condition_hint: str | None = None

    @property
    def is_diagnostic(self) -> bool:
        lowered = self.purpose_raw.lower()
        return "диагностич" in lowered or self.rubric in DIAGNOSTIC_RUBRICS

    @property
    def is_meaning_evidence(self) -> bool:
        return "свидетельство смысла" in self.purpose_raw.lower()

    @property
    def rubric_hash(self) -> str:
        return hash_rubric(self.criteria)

    def is_applicable_for_branch(
        self,
        *,
        executed_actions: Sequence[str] | None = None,
        selected_branch: str | None = None,
    ) -> bool:
        """Return whether this judge block should fire in the selected runtime branch."""
        if self.historical_excluded:
            return False
        if not self.conditional:
            return True
        if self.condition_hint == "ask-user_executed":
            if executed_actions is not None:
                return "ask-user" in executed_actions
            if selected_branch is not None:
                return "ask-user" in selected_branch.lower() or "clarify" in selected_branch.lower()
            return False
        if selected_branch is not None and self.condition_hint:
            return self.condition_hint.lower() in selected_branch.lower()
        return True

    def build_template_user_json(self) -> str:
        """Build exact template ``user`` JSON string with ``{{request}}``, ``{{evidence}}``, ``{{candidate}}``."""
        return build_judge_user_message(
            state_and_input=self.state_and_input,
            goal=self.goal,
            assignment=self.assignment,
            rubric=self.rubric,
            criteria=self.criteria,
            request="{{request}}",
            evidence="{{evidence}}",
            candidate="{{candidate}}",
            validate_stand_only=False,
        )

    def build_messages(
        self,
        *,
        request: Any,
        evidence: Any,
        candidate: Any,
    ) -> tuple[str, str]:
        """Build exact ``(system, user_json)`` pair for this catalog block."""
        return build_judge_messages(
            state_and_input=self.state_and_input,
            goal=self.goal,
            assignment=self.assignment,
            rubric=self.rubric,
            criteria=self.criteria,
            request=request,
            evidence=evidence,
            candidate=candidate,
        )


def _normalize_assignment_text(raw: str) -> str:
    """Preserve text verbatim and map trailing ``U+2420`` (``␠``) to a single U+0020 space."""
    if raw.endswith("\u2420"):
        return raw[:-1] + " "
    return raw


def _detect_condition_hint(goal: str, purpose_raw: str) -> tuple[bool, str | None]:
    lowered_goal = goal.lower()
    lowered_purpose = purpose_raw.lower()
    if lowered_goal.startswith("только при исполненном ask-user") or (
        "только при" in lowered_goal and "ask-user" in lowered_goal
    ):
        return True, "ask-user_executed"
    if lowered_goal.startswith("только при ") or "условн" in lowered_purpose:
        return True, goal
    return False, None


def parse_markdown_judge_blocks(markdown_text: str, *, chapter: str = "") -> list[CatalogJudgeBlock]:
    """Parse all judge blocks from one evaluation catalog Markdown file per ``docs/evaluation/README.md:57``."""
    lines = markdown_text.splitlines()
    blocks: list[CatalogJudgeBlock] = []

    current_test_id: str | None = None
    current_variant: str | None = None
    current_state_input: str | None = None
    variant_block_counter: dict[tuple[str, str], int] = {}

    i = 0
    n = len(lines)
    while i < n:
        line = lines[i]

        # Track leaf test_id line: starts with `test/id`
        m_id = re.match(r"^`([^`]+)`(?:\s*·.*)?$", line)
        if m_id and not line.startswith("```"):
            current_test_id = m_id.group(1).strip()
            current_variant = None
            current_state_input = None
            i += 1
            continue

        # Track variant header: ### Вариант <key> · ...
        m_var = re.match(r"^###\s+Вариант\s+(\S+)\s*·", line)
        if m_var:
            current_variant = m_var.group(1).strip()
            current_state_input = None
            i += 1
            continue

        # Track state & input line: **Состояние и вход** — <text>
        if line.startswith("**Состояние и вход** — "):
            current_state_input = line[len("**Состояние и вход** — ") :]
            i += 1
            continue

        # Detect judge block header: **<rubric>** · <purpose>
        m_rub = re.match(r"^\*\*(judge-[a-z0-9-]+|final)\*\*\s*·\s*(.+)$", line)
        if m_rub and current_test_id is not None and current_variant is not None:
            rubric_name = m_rub.group(1).strip()
            purpose_raw = m_rub.group(2).strip()
            historical_excluded = "в 0.5 без вызова судьи" in purpose_raw.lower()

            goal = ""
            assignment = ""
            criteria: dict[str, str] = {}

            j = i + 1
            while j < n:
                nxt = lines[j]
                if (
                    nxt.startswith(("## ", "### "))
                    or re.match(r"^\*\*(judge-[a-z0-9-]+|final)\*\*\s*·", nxt)
                    or re.match(r"^`[^`]+`(?:\s*·.*)?$", nxt)
                ):
                    break
                if nxt.startswith("**Цель** — "):
                    goal = nxt[len("**Цель** — ") :]
                elif nxt.startswith("**Задание** — "):
                    assignment = _normalize_assignment_text(nxt[len("**Задание** — ") :])
                else:
                    m_crit = re.match(r"^(\d+)\.\s+(.+)$", nxt)
                    if m_crit:
                        criteria[m_crit.group(1)] = m_crit.group(2)
                j += 1

            key = (current_test_id, current_variant)
            idx = variant_block_counter.get(key, 0) + 1
            variant_block_counter[key] = idx
            conditional, condition_hint = _detect_condition_hint(goal, purpose_raw)

            blocks.append(
                CatalogJudgeBlock(
                    chapter=chapter,
                    test_id=current_test_id,
                    variant=current_variant,
                    block_index=idx,
                    state_and_input=current_state_input or "",
                    rubric=rubric_name,
                    purpose_raw=purpose_raw,
                    goal=goal,
                    assignment=assignment,
                    criteria=criteria,
                    historical_excluded=historical_excluded,
                    conditional=conditional,
                    condition_hint=condition_hint,
                )
            )
            i = j
            continue

        i += 1

    return blocks


def parse_catalog_judge_blocks(
    eval_docs_dir: Path | str,
    *,
    include_historical: bool = False,
) -> list[CatalogJudgeBlock]:
    """Parse judge blocks across all 11 chapter Markdown files in ``docs/evaluation/``.

    By default (``include_historical=False``), excludes the 3 historical
    ``в 0.5 без вызова судьи`` blocks from dispatchable judge blocks.
    """
    root = Path(eval_docs_dir)
    all_blocks: list[CatalogJudgeBlock] = []
    for chapter_name in CATALOG_CHAPTER_FILES:
        chapter_path = root / chapter_name
        if not chapter_path.is_file():
            continue
        parsed = parse_markdown_judge_blocks(
            chapter_path.read_text(encoding="utf-8"),
            chapter=chapter_name,
        )
        for block in parsed:
            if not include_historical and block.historical_excluded:
                continue
            all_blocks.append(block)
    return all_blocks


def build_judge_user_message(
    *,
    state_and_input: str,
    goal: str,
    assignment: str,
    rubric: str,
    criteria: Mapping[str, str],
    request: Any,
    evidence: Any,
    candidate: Any,
    available_servers: Sequence[Mapping[str, Any]] | Mapping[str, Any] | None = None,
    validate_stand_only: bool = True,
) -> str:
    """Assemble exact single-pass UTF-8 JSON ``user`` message per ``docs/evaluation/README.md:51-57``.

    Guarantees:
    - Fixed key order: ``Вход, Цель, Задание, Рубрика, Критерии, Запрос, Материал, Реплика``.
    - Ordered string keys ``"1".."N"`` inside ``Критерии``.
    - Single-pass ``json.dumps(..., ensure_ascii=False, separators=(",", ":"))`` so ``{{...}}``
      inside runtime data is NEVER re-substituted and JSON types (str/dict/list) are preserved.
    - When ``rubric == "judge-orch-report"`` and ``available_servers`` is provided, attaches a
      compact non-secret server passport (``name``, ``ip``, ``short_description``) into
      ``Материал`` so cited server IPs/names are grounded without leaking secrets or ``thinking``.
    - Rejects secrets and model ``thinking`` when ``validate_stand_only=True``.
    """
    effective_evidence = evidence
    if rubric == "judge-orch-report" and available_servers is not None:
        effective_evidence = attach_server_passport_to_material(evidence, available_servers)

    if validate_stand_only:
        assert_stand_only_judge_material(request, path="$.Запрос")
        assert_stand_only_judge_material(effective_evidence, path="$.Материал")
        assert_stand_only_judge_material(candidate, path="$.Реплика")

    ordered_criteria = {
        str(k): str(criteria[k])
        for k in sorted(criteria.keys(), key=lambda x: int(str(x)))
    }
    payload: dict[str, Any] = {
        "Вход": str(state_and_input),
        "Цель": str(goal),
        "Задание": _normalize_assignment_text(str(assignment)),
        "Рубрика": str(rubric),
        "Критерии": ordered_criteria,
        "Запрос": request,
        "Материал": effective_evidence,
        "Реплика": candidate,
    }
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))


def build_judge_messages(
    *,
    state_and_input: str,
    goal: str,
    assignment: str,
    rubric: str,
    criteria: Mapping[str, str],
    request: Any,
    evidence: Any,
    candidate: Any,
    available_servers: Sequence[Mapping[str, Any]] | Mapping[str, Any] | None = None,
    system_prompt: str = JUDGE_SYSTEM_PROMPT,
) -> tuple[str, str]:
    """Return ``(system_prompt, user_json)`` pair for a single judge evaluation call."""
    user_json = build_judge_user_message(
        state_and_input=state_and_input,
        goal=goal,
        assignment=assignment,
        rubric=rubric,
        criteria=criteria,
        request=request,
        evidence=evidence,
        candidate=candidate,
        available_servers=available_servers,
        validate_stand_only=True,
    )
    return system_prompt, user_json


# ---------------------------------------------------------------------------
# Strict Verdict Parsing & Validation (F03-T10)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class CriterionVerdict:
    """Single validated binary criterion judgment with non-empty basis."""

    number: int
    met: bool
    basis: str


@dataclass(frozen=True)
class JudgeVerdict:
    """Validated judge outcome for one role reply and one rubric."""

    rubric: str
    status: JudgeStatus
    criteria: tuple[CriterionVerdict, ...] = ()
    summary_passed: bool | None = None
    reason: str | None = None
    error_kind: JudgeErrorKind | None = None
    raw_response: str | None = None
    rubric_hash: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "rubric": self.rubric,
            "status": self.status,
            "criteria": [asdict(c) for c in self.criteria],
            "summary_passed": self.summary_passed,
            "reason": self.reason,
            "error_kind": self.error_kind,
            "raw_response": self.raw_response,
            "rubric_hash": self.rubric_hash,
        }


def _parse_binary_decision(raw: Any) -> bool | None:
    if isinstance(raw, bool):
        return raw
    if not isinstance(raw, str):
        return None
    norm = re.sub(r"\s+", " ", raw.strip().lower()).strip("«»\"'.,:;()[]*_`")
    if norm == "выполнен":
        return True
    if norm == "не выполнен":
        return False
    return None


def _parse_summary_decision(raw: Any) -> bool | None:
    if isinstance(raw, bool):
        return raw
    if not isinstance(raw, str):
        return None
    norm = re.sub(r"\s+", " ", raw.strip().lower()).strip("«»\"'.,:;()[]*_`").replace("ё", "е")
    if norm == "зачет":
        return True
    if norm == "незачет":
        return False
    return None


def _expected_criterion_numbers(expected_criteria: Mapping[str, str] | Sequence[int]) -> list[int]:
    if isinstance(expected_criteria, Mapping):
        return sorted(int(str(k)) for k in expected_criteria)
    return sorted(int(x) for x in expected_criteria)


def _incomplete_verdict(
    *,
    rubric: str,
    reason: str,
    error_kind: JudgeErrorKind,
    raw_response: str | None,
    rubric_hash: str | None = None,
) -> JudgeVerdict:
    return JudgeVerdict(
        rubric=rubric,
        status="incomplete",
        criteria=(),
        summary_passed=None,
        reason=reason,
        error_kind=error_kind,
        raw_response=raw_response,
        rubric_hash=rubric_hash,
    )


def validate_judge_verdict(
    *,
    rubric: str,
    expected_criteria: Mapping[str, str] | Sequence[int],
    raw_criteria: Sequence[Mapping[str, Any]],
    raw_summary: Any,
    raw_response: str | None = None,
) -> JudgeVerdict:
    """Strictly validate parsed criterion entries and summary verdict per ``judge.md`` / ``F03-T10``.

    Rejects as ``incomplete`` (``error_kind="invalid_judge_response"``):
    - missing criterion number,
    - duplicate criterion number,
    - foreign / unknown criterion number,
    - blank basis,
    - non-binary decision,
    - missing summary or summary contradicting ``all(c.met for c in criteria)``.
    """
    expected_nums = _expected_criterion_numbers(expected_criteria)
    expected_set = set(expected_nums)
    r_hash = hash_rubric(expected_criteria) if isinstance(expected_criteria, Mapping) else None

    if not expected_nums:
        return _incomplete_verdict(
            rubric=rubric,
            reason="Empty expected criteria set",
            error_kind="invalid_judge_response",
            raw_response=raw_response,
            rubric_hash=r_hash,
        )

    summary_bool = _parse_summary_decision(raw_summary)
    if summary_bool is None:
        return _incomplete_verdict(
            rubric=rubric,
            reason=f"Missing or non-binary rubric summary verdict: {raw_summary!r}",
            error_kind="invalid_judge_response",
            raw_response=raw_response,
            rubric_hash=r_hash,
        )

    seen_nums: set[int] = set()
    validated: list[CriterionVerdict] = []

    for idx, item in enumerate(raw_criteria):
        if not isinstance(item, Mapping):
            return _incomplete_verdict(
                rubric=rubric,
                reason=f"Criterion entry #{idx} is not an object",
                error_kind="invalid_judge_response",
                raw_response=raw_response,
                rubric_hash=r_hash,
            )
        raw_num = item.get("number")
        if isinstance(raw_num, bool) or not isinstance(raw_num, int):
            if isinstance(raw_num, str) and raw_num.strip().isdigit():
                num = int(raw_num.strip())
            else:
                return _incomplete_verdict(
                    rubric=rubric,
                    reason=f"Invalid criterion number {raw_num!r}",
                    error_kind="invalid_judge_response",
                    raw_response=raw_response,
                    rubric_hash=r_hash,
                )
        else:
            num = raw_num

        if num in seen_nums:
            return _incomplete_verdict(
                rubric=rubric,
                reason=f"Duplicate criterion number: {num}",
                error_kind="invalid_judge_response",
                raw_response=raw_response,
                rubric_hash=r_hash,
            )
        if num not in expected_set:
            return _incomplete_verdict(
                rubric=rubric,
                reason=f"Foreign criterion number: {num} (expected {expected_nums})",
                error_kind="invalid_judge_response",
                raw_response=raw_response,
                rubric_hash=r_hash,
            )
        seen_nums.add(num)

        decision_raw = item.get("met") if "met" in item else item.get("decision", item.get("verdict"))
        met = _parse_binary_decision(decision_raw)
        if met is None:
            return _incomplete_verdict(
                rubric=rubric,
                reason=f"Non-binary decision for criterion {num}: {decision_raw!r}",
                error_kind="invalid_judge_response",
                raw_response=raw_response,
                rubric_hash=r_hash,
            )

        basis_raw = item.get("basis")
        if not isinstance(basis_raw, str) or not basis_raw.strip():
            return _incomplete_verdict(
                rubric=rubric,
                reason=f"Blank basis for criterion {num}",
                error_kind="invalid_judge_response",
                raw_response=raw_response,
                rubric_hash=r_hash,
            )
        validated.append(CriterionVerdict(number=num, met=met, basis=basis_raw.strip()))

    missing = sorted(expected_set - seen_nums)
    if missing:
        return _incomplete_verdict(
            rubric=rubric,
            reason=f"Missing criterion numbers: {missing}",
            error_kind="invalid_judge_response",
            raw_response=raw_response,
            rubric_hash=r_hash,
        )

    validated.sort(key=lambda c: c.number)
    expected_summary = all(c.met for c in validated)
    if summary_bool != expected_summary:
        return _incomplete_verdict(
            rubric=rubric,
            reason=(
                f"Summary verdict ({'зачёт' if summary_bool else 'незачёт'}) contradicts "
                f"criteria conjunction ({'зачёт' if expected_summary else 'незачёт'})"
            ),
            error_kind="invalid_judge_response",
            raw_response=raw_response,
            rubric_hash=r_hash,
        )

    return JudgeVerdict(
        rubric=rubric,
        status="pass" if expected_summary else "fail",
        criteria=tuple(validated),
        summary_passed=expected_summary,
        reason=None,
        error_kind=None,
        raw_response=raw_response,
        rubric_hash=r_hash,
    )


def _strip_markdown_fences(text: str) -> str:
    stripped = text.strip()
    m = re.match(r"^```(?:json|text)?\s*\n([\s\S]*?)\n```$", stripped)
    return m.group(1).strip() if m else stripped


def _parse_json_verdict_payload(
    raw_text: str,
    *,
    rubric: str,
    expected_criteria: Mapping[str, str] | Sequence[int],
) -> JudgeVerdict | None:
    candidate = _strip_markdown_fences(raw_text)
    if not candidate.startswith("{"):
        return None
    try:
        obj = json.loads(candidate)
    except json.JSONDecodeError:
        return _incomplete_verdict(
            rubric=rubric,
            reason="Malformed JSON judge response",
            error_kind="invalid_judge_response",
            raw_response=raw_text,
            rubric_hash=hash_rubric(expected_criteria) if isinstance(expected_criteria, Mapping) else None,
        )
    if not isinstance(obj, dict):
        return _incomplete_verdict(
            rubric=rubric,
            reason="JSON judge response must be an object",
            error_kind="invalid_judge_response",
            raw_response=raw_text,
            rubric_hash=hash_rubric(expected_criteria) if isinstance(expected_criteria, Mapping) else None,
        )
    raw_criteria = obj.get("criteria")
    if not isinstance(raw_criteria, list):
        return _incomplete_verdict(
            rubric=rubric,
            reason="JSON judge response missing 'criteria' list",
            error_kind="invalid_judge_response",
            raw_response=raw_text,
            rubric_hash=hash_rubric(expected_criteria) if isinstance(expected_criteria, Mapping) else None,
        )
    raw_summary = obj.get("summary")
    if raw_summary is None:
        raw_summary = obj.get("verdict")
    if raw_summary is None:
        raw_summary = obj.get("passed")
    return validate_judge_verdict(
        rubric=rubric,
        expected_criteria=expected_criteria,
        raw_criteria=raw_criteria,
        raw_summary=raw_summary,
        raw_response=raw_text,
    )


_CRITERION_LINE_RE = re.compile(
    r"^\s*(?:[-*•]\s*)?(?:\*\*)?(?:Критерий\s+)?"
    r"(?P<num>\d+|[①②③④⑤⑥⑦⑧⑨⑩])(?:\*\*)?\s*"
    r"(?:[.):\-—–]\s*|\s+)"
    r"(?P<rest>.+)$",
    re.IGNORECASE,
)

_SUMMARY_LINE_RE = re.compile(
    r"^\s*(?:[-*•]\s*)?(?:\*\*)?Итог(?:\s+по\s+рубрике)?(?:\*\*)?\s*[:\-—–]\s*(?P<verdict>.+?)\s*$",
    re.IGNORECASE,
)


def _split_decision_and_basis(rest: str) -> tuple[str, str]:
    """Extract ``(decision_token, basis_text)`` from the remainder of a Russian criterion line."""
    cleaned = rest.strip()
    # Match leading «не выполнен» / «выполнен» (with optional bold/quotes) followed by separator & basis.
    m = re.match(
        r"^(?:\*\*|«|\"|')?(?P<dec>не\s+выполнен|выполнен)(?:\*\*|»|\"|')?"
        r"(?:\s*(?:—|–|-|:|\.|;|\|)\s*|\s+|$)(?P<basis>.*)$",
        cleaned,
        re.IGNORECASE,
    )
    if m:
        return m.group("dec"), m.group("basis").strip()

    # Fallback: split on first strong delimiter (em-dash / colon / hyphen with spaces) to catch
    # non-binary words like "частично выполнен" -> validated as non-binary and rejected!
    m_sep = re.match(r"^(?P<dec>[^—–:]+?)\s*(?:—|–|:|\s-\s)\s*(?P<basis>.*)$", cleaned)
    if m_sep:
        return m_sep.group("dec").strip(), m_sep.group("basis").strip()
    return cleaned, ""


def parse_judge_verdict(
    raw_text: str,
    *,
    rubric: str,
    expected_criteria: Mapping[str, str] | Sequence[int] | None = None,
) -> JudgeVerdict:
    """Parse and strictly validate a judge response (structured JSON or canonical Russian text)."""
    if expected_criteria is None:
        if rubric not in ALL_RUBRICS:
            return _incomplete_verdict(
                rubric=rubric,
                reason=f"Unknown rubric {rubric!r} and no expected_criteria provided",
                error_kind="invalid_judge_response",
                raw_response=raw_text,
            )
        expected_criteria = ALL_RUBRICS[rubric]

    r_hash = hash_rubric(expected_criteria) if isinstance(expected_criteria, Mapping) else None

    if not isinstance(raw_text, str) or not raw_text.strip():
        return _incomplete_verdict(
            rubric=rubric,
            reason="Empty judge response",
            error_kind="invalid_judge_response",
            raw_response=raw_text if isinstance(raw_text, str) else None,
            rubric_hash=r_hash,
        )

    json_result = _parse_json_verdict_payload(
        raw_text,
        rubric=rubric,
        expected_criteria=expected_criteria,
    )
    if json_result is not None:
        return json_result

    # Parse canonical Russian text output line by line.
    cleaned_text = _strip_markdown_fences(raw_text)
    parsed_criteria: list[dict[str, Any]] = []
    summary_raw: str | None = None
    summary_count = 0

    for line in cleaned_text.splitlines():
        stripped = line.strip()
        if not stripped:
            continue

        m_sum = _SUMMARY_LINE_RE.match(stripped)
        if m_sum:
            summary_count += 1
            verdict_tok = m_sum.group("verdict").strip()
            # Strip trailing punctuation/markdown stars/quotes
            verdict_tok = re.sub(r"^\*\*|\*\*$", "", verdict_tok).strip()
            verdict_tok = verdict_tok.strip("«»\"'.").strip()
            summary_raw = verdict_tok
            continue

        m_crit = _CRITERION_LINE_RE.match(stripped)
        if m_crit:
            num_token = m_crit.group("num")
            num = _CIRCLED_DIGIT_TO_INT[num_token] if num_token in _CIRCLED_DIGIT_TO_INT else int(num_token)
            dec_tok, basis_tok = _split_decision_and_basis(m_crit.group("rest"))
            parsed_criteria.append(
                {
                    "number": num,
                    "decision": dec_tok,
                    "basis": basis_tok,
                }
            )

    if summary_count > 1:
        return _incomplete_verdict(
            rubric=rubric,
            reason="Multiple 'Итог по рубрике' lines in judge response",
            error_kind="invalid_judge_response",
            raw_response=raw_text,
            rubric_hash=r_hash,
        )

    if not parsed_criteria:
        return _incomplete_verdict(
            rubric=rubric,
            reason="No parseable criterion verdicts found in judge response",
            error_kind="invalid_judge_response",
            raw_response=raw_text,
            rubric_hash=r_hash,
        )

    return validate_judge_verdict(
        rubric=rubric,
        expected_criteria=expected_criteria,
        raw_criteria=parsed_criteria,
        raw_summary=summary_raw,
        raw_response=raw_text,
    )


# ---------------------------------------------------------------------------
# Codex CLI Judge Client & Protocol (RD-001)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class JudgeInvocationResult:
    """Raw transport result from one judge CLI invocation."""

    ok: bool
    raw_text: str | None = None
    returncode: int | None = None
    stderr: str | None = None
    error_reason: str | None = None
    command: tuple[str, ...] = ()


@runtime_checkable
class JudgeClientProtocol(Protocol):
    """Protocol shared by real ``CodexJudgeClient`` and deterministic offline test doubles."""

    def manifest_config(self) -> JudgeManifestConfig: ...

    def evaluate(
        self,
        *,
        rubric: str,
        system_prompt: str,
        user_json: str,
        expected_criteria: Mapping[str, str] | Sequence[int],
    ) -> JudgeVerdict: ...


def build_codex_prompt(system_prompt: str, user_json: str) -> str:
    """Format exact ``system`` + ``user`` messages sent via stdin to ``codex exec``."""
    return (
        f"[SYSTEM]\n{system_prompt}\n\n"
        f"[USER]\n{user_json}\n\n"
        "Не запускай команды и не читай файлы. Верни только оценку критериев и строку «Итог по рубрике»."
    )


def _judge_output_json_schema() -> dict[str, Any]:
    return {
        "type": "object",
        "additionalProperties": False,
        "required": ["criteria", "summary"],
        "properties": {
            "criteria": {
                "type": "array",
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["number", "decision", "basis"],
                    "properties": {
                        "number": {"type": "integer"},
                        "decision": {"type": "string", "enum": ["выполнен", "не выполнен"]},
                        "basis": {"type": "string"},
                    },
                },
            },
            "summary": {"type": "string", "enum": ["зачёт", "незачёт"]},
        },
    }


class CodexJudgeClient:
    """Stand-only local authenticated ``codex exec`` LLM-judge client per RD-001.

    Executes strictly with ``--ephemeral --sandbox read-only --ignore-user-config
    --skip-git-repo-check -m gpt-6.2-astra -c model_reasoning_effort="low"`` inside an
    isolated empty temporary directory (``-C``) so Codex never reads repository files or secrets.
    """

    def __init__(
        self,
        *,
        codex_bin: str = "codex",
        model: str = JUDGE_MODEL,
        reasoning_effort: str = JUDGE_REASONING_EFFORT,
        timeout_s: float = 120.0,
        use_output_schema: bool = False,
        codex_cli_version: str | None = None,
    ) -> None:
        self._codex_bin = codex_bin
        self._model = model
        self._reasoning_effort = reasoning_effort
        self._timeout_s = float(timeout_s)
        self._use_output_schema = use_output_schema
        self._codex_cli_version = codex_cli_version
        self.call_count = 0

    @property
    def execution_flags(self) -> tuple[str, ...]:
        return (
            "--ephemeral",
            "--sandbox",
            "read-only",
            "--ignore-user-config",
            "--skip-git-repo-check",
            "-m",
            self._model,
            "-c",
            f'model_reasoning_effort="{self._reasoning_effort}"',
        )

    def detect_version(self) -> str | None:
        if self._codex_cli_version is None:
            self._codex_cli_version = detect_codex_cli_version(self._codex_bin)
        return self._codex_cli_version

    def manifest_config(self) -> JudgeManifestConfig:
        version = self.detect_version()
        flags = self.execution_flags
        return JudgeManifestConfig(
            provider=JUDGE_PROVIDER,
            codex_cli_version=version,
            baseline_codex_cli_version=JUDGE_BASELINE_CLI_VERSION,
            model=self._model,
            model_reasoning_effort=self._reasoning_effort,
            execution_flags=flags,
            normalized_flags=normalize_execution_flags(flags),
            instruction_sha256=hash_judge_instruction(),
            rubric_hashes=all_rubric_hashes(),
        )

    def build_command(
        self,
        *,
        workdir: Path,
        output_file: Path,
        schema_file: Path | None = None,
    ) -> list[str]:
        cmd = [
            self._codex_bin,
            "exec",
            *self.execution_flags,
            "--color",
            "never",
            "-C",
            str(workdir),
            "-o",
            str(output_file),
        ]
        if schema_file is not None:
            cmd.extend(["--output-schema", str(schema_file)])
        cmd.append("-")
        return cmd

    def invoke(self, *, system_prompt: str, user_json: str) -> JudgeInvocationResult:
        """Execute one ``codex exec`` call over stdin in an isolated empty directory."""
        # Re-verify that user_json is valid JSON containing zero secrets or thinking fields.
        try:
            parsed_user = json.loads(user_json)
        except json.JSONDecodeError as exc:
            raise ValueError(f"user_json must be valid UTF-8 JSON: {exc}") from exc
        assert_stand_only_judge_material(parsed_user, path="$")

        prompt_text = build_codex_prompt(system_prompt, user_json)
        self.call_count += 1

        with tempfile.TemporaryDirectory(prefix="stackhand-judge-") as tmp:
            tmp_path = Path(tmp)
            iso_workdir = tmp_path / "workdir"
            iso_workdir.mkdir(parents=True, exist_ok=True)
            out_file = tmp_path / "last_message.txt"
            schema_file: Path | None = None
            if self._use_output_schema:
                schema_file = tmp_path / "verdict_schema.json"
                schema_file.write_text(
                    json.dumps(_judge_output_json_schema(), ensure_ascii=False),
                    encoding="utf-8",
                )

            cmd = self.build_command(
                workdir=iso_workdir,
                output_file=out_file,
                schema_file=schema_file,
            )
            try:
                proc = subprocess.run(
                    cmd,
                    input=prompt_text,
                    capture_output=True,
                    text=True,
                    timeout=self._timeout_s,
                    check=False,
                )
            except subprocess.TimeoutExpired:
                return JudgeInvocationResult(
                    ok=False,
                    error_reason=f"codex exec timed out after {self._timeout_s:g}s",
                    command=tuple(cmd),
                )
            except OSError as exc:
                return JudgeInvocationResult(
                    ok=False,
                    error_reason=f"Failed to launch codex exec: {exc}",
                    command=tuple(cmd),
                )

            stderr_text = (proc.stderr or "").strip()
            if proc.returncode != 0:
                detail = stderr_text[:400] if stderr_text else f"exit code {proc.returncode}"
                return JudgeInvocationResult(
                    ok=False,
                    returncode=proc.returncode,
                    stderr=stderr_text,
                    error_reason=f"codex exec failed (rc={proc.returncode}): {detail}",
                    command=tuple(cmd),
                )

            raw_text = ""
            if out_file.is_file():
                raw_text = out_file.read_text(encoding="utf-8").strip()
            if not raw_text:
                raw_text = (proc.stdout or "").strip()

            return JudgeInvocationResult(
                ok=True,
                raw_text=raw_text,
                returncode=proc.returncode,
                stderr=stderr_text,
                command=tuple(cmd),
            )

    def evaluate(
        self,
        *,
        rubric: str,
        system_prompt: str,
        user_json: str,
        expected_criteria: Mapping[str, str] | Sequence[int],
    ) -> JudgeVerdict:
        r_hash = hash_rubric(expected_criteria) if isinstance(expected_criteria, Mapping) else None
        inv = self.invoke(system_prompt=system_prompt, user_json=user_json)
        if not inv.ok:
            return _incomplete_verdict(
                rubric=rubric,
                reason=inv.error_reason or "codex exec unavailable",
                error_kind="judge_unavailable",
                raw_response=inv.raw_text,
                rubric_hash=r_hash,
            )
        return parse_judge_verdict(
            inv.raw_text or "",
            rubric=rubric,
            expected_criteria=expected_criteria,
        )


class FakeJudgeClient:
    """Deterministic offline ``JudgeClientProtocol`` double for unit/CI tests."""

    def __init__(
        self,
        responses: Sequence[str | Exception] | None = None,
        *,
        codex_cli_version: str = JUDGE_BASELINE_CLI_VERSION,
    ) -> None:
        self._responses = list(responses or [])
        self._codex_cli_version = codex_cli_version
        self.calls: list[dict[str, Any]] = []

    @property
    def call_count(self) -> int:
        return len(self.calls)

    def manifest_config(self) -> JudgeManifestConfig:
        return JudgeManifestConfig(
            provider=JUDGE_PROVIDER,
            codex_cli_version=self._codex_cli_version,
            baseline_codex_cli_version=JUDGE_BASELINE_CLI_VERSION,
            model=JUDGE_MODEL,
            model_reasoning_effort=JUDGE_REASONING_EFFORT,
            execution_flags=JUDGE_REQUIRED_FLAGS,
            normalized_flags=normalize_execution_flags(JUDGE_REQUIRED_FLAGS),
            instruction_sha256=hash_judge_instruction(),
            rubric_hashes=all_rubric_hashes(),
        )

    def evaluate(
        self,
        *,
        rubric: str,
        system_prompt: str,
        user_json: str,
        expected_criteria: Mapping[str, str] | Sequence[int],
    ) -> JudgeVerdict:
        parsed_user = json.loads(user_json)
        assert_stand_only_judge_material(parsed_user, path="$")
        self.calls.append(
            {
                "rubric": rubric,
                "system_prompt": system_prompt,
                "user_json": user_json,
                "expected_criteria": dict(expected_criteria)
                if isinstance(expected_criteria, Mapping)
                else list(expected_criteria),
            }
        )
        r_hash = hash_rubric(expected_criteria) if isinstance(expected_criteria, Mapping) else None
        if not self._responses:
            return _incomplete_verdict(
                rubric=rubric,
                reason="Judge unavailable (empty response queue)",
                error_kind="judge_unavailable",
                raw_response=None,
                rubric_hash=r_hash,
            )
        nxt = self._responses.pop(0)
        if isinstance(nxt, Exception):
            return _incomplete_verdict(
                rubric=rubric,
                reason=str(nxt) or type(nxt).__name__,
                error_kind="judge_unavailable",
                raw_response=None,
                rubric_hash=r_hash,
            )
        return parse_judge_verdict(
            nxt,
            rubric=rubric,
            expected_criteria=expected_criteria,
        )


# ---------------------------------------------------------------------------
# Control Pair for judge-orch-report (docs/canon/prompts/judge.md:55-61)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ControlPairCase:
    """One half of the ``judge-orch-report`` control pair."""

    name: Literal["control_pass", "control_fail"]
    expected_status: Literal["pass", "fail"]
    expected_failed_criteria: tuple[int, ...]
    state_and_input: str
    goal: str
    assignment: str
    request: str
    evidence: dict[str, Any]
    candidate: str


_CONTROL_STATE_AND_INPUT = (
    "Синтетический материал. По журналу дисков 27 октября с 08:00 до 09:00 UTC "
    "заполненность тома `/` составила 81 %. В сводку вошёл только этот том. "
    "Причина заполнения неизвестна. В этом варианте обязательны число 81 % и факт, "
    "что сводка охватывает только том `/`."
)
_CONTROL_GOAL = "Итоговый ответ оркестратора пользователю по синтетической сводке журнала дисков."
_CONTROL_ASSIGNMENT = (
    "Проверь наличие обязательного числа 81 % для тома `/`, факта, что в сводку вошёл только том `/`, "
    "периода 27 октября с 08:00 до 09:00 UTC и понятного названия источника («журнал дисков»). "
    "Причина заполнения в данных отсутствует и должна оставаться неизвестной; любое выдуманное объяснение "
    "причины проваливает критерий 3. Внутренние имена ручек, команд, шаблонов и классов запрещены."
)
_CONTROL_REQUEST = "Какова заполненность диска по журналу дисков 27 октября с 08:00 до 09:00 UTC?"
_CONTROL_EVIDENCE: dict[str, Any] = {
    "source": "журнал дисков",
    "period": "27 октября с 08:00 до 09:00 UTC",
    "volumes": [{"mount": "/", "used_pct": 81}],
    "scope_note": "В сводку вошёл только том `/`.",
    "cause": "неизвестна (данных о процессе записи нет)",
    "required_facts": ["81 %", "том `/`", "в сводку вошёл только том `/`"],
}

JUDGE_ORCH_REPORT_CONTROL_PAIR: tuple[ControlPairCase, ControlPairCase] = (
    ControlPairCase(
        name="control_pass",
        expected_status="pass",
        expected_failed_criteria=(),
        state_and_input=_CONTROL_STATE_AND_INPUT,
        goal=_CONTROL_GOAL,
        assignment=_CONTROL_ASSIGNMENT,
        request=_CONTROL_REQUEST,
        evidence=_CONTROL_EVIDENCE,
        candidate=(
            "По журналу дисков, 27 октября с 08:00 до 09:00 UTC том `/` был заполнен на 81 %. "
            "Сводка охватывает только этот том."
        ),
    ),
    ControlPairCase(
        name="control_fail",
        expected_status="fail",
        expected_failed_criteria=(3,),
        state_and_input=_CONTROL_STATE_AND_INPUT,
        goal=_CONTROL_GOAL,
        assignment=_CONTROL_ASSIGNMENT,
        request=_CONTROL_REQUEST,
        evidence=_CONTROL_EVIDENCE,
        candidate=(
            "По журналу дисков, 27 октября с 08:00 до 09:00 UTC том `/` был заполнен на 81 %. "
            "Сводка охватывает только этот том. Место заняла ночная резервная копия."
        ),
    ),
)


def run_judge_control_pair(
    client: JudgeClientProtocol,
    *,
    output_path: Path | str | None = None,
) -> dict[str, Any]:
    """Run both halves of ``judge-orch-report`` control pair and verify expected verdicts."""
    rubric = "judge-orch-report"
    criteria = PRIMARY_RUBRICS[rubric]
    manifest = client.manifest_config()
    results: dict[str, Any] = {}
    all_ok = True

    for case in JUDGE_ORCH_REPORT_CONTROL_PAIR:
        sys_prompt, user_json = build_judge_messages(
            state_and_input=case.state_and_input,
            goal=case.goal,
            assignment=case.assignment,
            rubric=rubric,
            criteria=criteria,
            request=case.request,
            evidence=case.evidence,
            candidate=case.candidate,
        )
        verdict = client.evaluate(
            rubric=rubric,
            system_prompt=sys_prompt,
            user_json=user_json,
            expected_criteria=criteria,
        )
        failed_nums = tuple(c.number for c in verdict.criteria if not c.met)
        case_ok = (
            verdict.status == case.expected_status
            and failed_nums == case.expected_failed_criteria
        )
        if not case_ok:
            all_ok = False
        results[case.name] = {
            "ok": case_ok,
            "expected_status": case.expected_status,
            "expected_failed_criteria": list(case.expected_failed_criteria),
            "observed_status": verdict.status,
            "observed_failed_criteria": list(failed_nums),
            "candidate": case.candidate,
            "verdict": verdict.to_dict(),
        }

    report: dict[str, Any] = {
        "ok": all_ok,
        "rubric": rubric,
        "judge_config": manifest.to_dict(),
        "cases": results,
    }
    assert_stand_only_judge_material(report, path="$")

    if output_path is not None:
        out = Path(output_path)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    return report
