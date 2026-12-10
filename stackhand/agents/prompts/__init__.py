"""Versioned Russian role instruction templates and loaders (A13, A14, A15, A16) + candidate sets."""

from __future__ import annotations

import os
from pathlib import Path

from stackhand.inference import hash_prompt_instruction

from ..context import InstructionTemplate
from ..types import ContextAssemblyError, RoleName

PROMPTS_DIR: Path = Path(__file__).resolve().parent
PROMPT_CANDIDATES_DIR: Path = PROMPTS_DIR / "candidates"
PROMPT_CANDIDATE_ENV_VAR: str = "STACKHAND_PROMPT_CANDIDATE"
AVAILABLE_PROMPT_CANDIDATES: tuple[str, ...] = (
    "cand_1_bookended",
    "cand_2_grounded",
    "cand_3_compact_zeroshot",
)

ORCHESTRATOR_PROMPT_PATH: Path = PROMPTS_DIR / "orchestrator.md"
LOCAL_AGENT_PROMPT_PATH: Path = PROMPTS_DIR / "local_agent.md"
INSPECTOR_PROMPT_PATH: Path = PROMPTS_DIR / "inspector.md"
CURATOR_PROMPT_PATH: Path = PROMPTS_DIR / "curator.md"

_ROLE_FILENAMES: dict[RoleName, str] = {
    "orchestrator": "orchestrator.md",
    "local_agent": "local_agent.md",
    "inspector": "inspector.md",
    "curator": "curator.md",
}


def list_prompt_candidates() -> tuple[str, ...]:
    """Return the canonical ordered tuple of registered prompt candidate set names."""
    return AVAILABLE_PROMPT_CANDIDATES


def resolve_prompt_candidate(candidate: str | None = None) -> str | None:
    """Resolve an explicit or env-configured prompt candidate name.

    - ``None`` checks ``os.environ.get(PROMPT_CANDIDATE_ENV_VAR)``.
    - ``None``, ``""`` (or whitespace), and ``"baseline"`` resolve to ``None`` (base prompts).
    - Known candidate names return the canonical candidate string.
    - Any unknown non-empty candidate name raises ``ValueError``.
    """
    raw = os.environ.get(PROMPT_CANDIDATE_ENV_VAR) if candidate is None else candidate
    if raw is None:
        return None
    if not isinstance(raw, str):
        raise TypeError(
            f"Prompt candidate must be str or None, got {type(raw).__name__}"
        )
    cleaned = raw.strip()
    if not cleaned or cleaned == "baseline":
        return None
    if cleaned not in AVAILABLE_PROMPT_CANDIDATES:
        raise ValueError(
            f"Unknown prompt candidate {cleaned!r}; expected 'baseline' or one of "
            f"{AVAILABLE_PROMPT_CANDIDATES!r}"
        )
    return cleaned


def _resolve_role_prompt_path(role: RoleName, candidate: str | None) -> Path:
    if role not in _ROLE_FILENAMES:
        raise ContextAssemblyError(
            f"No tracked prompt file registered for role {role!r} "
            "(expected one of: 'orchestrator', 'local_agent', 'inspector', 'curator')"
        )
    resolved_candidate = resolve_prompt_candidate(candidate)
    filename = _ROLE_FILENAMES[role]
    if resolved_candidate is None:
        return PROMPTS_DIR / filename
    return PROMPT_CANDIDATES_DIR / resolved_candidate / filename


def load_instruction_file(role: RoleName, path: Path) -> InstructionTemplate:
    """Load a versioned UTF-8 Russian role prompt from ``path`` with canonical SHA-256 hash."""
    if not path.is_file():
        raise ContextAssemblyError(f"Role prompt file not found for {role!r}: {path}")
    text = path.read_text(encoding="utf-8").strip()
    if not text:
        raise ContextAssemblyError(f"Role prompt file for {role!r} is empty: {path}")
    return InstructionTemplate(
        role=role,
        text=text,
        version_hash=hash_prompt_instruction(text),
    )


def load_orchestrator_prompt(
    path: Path | None = None,
    *,
    candidate: str | None = None,
) -> InstructionTemplate:
    """Load the tracked A13 Russian orchestrator instruction with its SHA-256 ``version_hash``."""
    target = path if path is not None else _resolve_role_prompt_path("orchestrator", candidate)
    return load_instruction_file("orchestrator", target)


def load_local_agent_prompt(
    path: Path | None = None,
    *,
    candidate: str | None = None,
) -> InstructionTemplate:
    """Load the tracked A14 Russian local agent instruction with its SHA-256 ``version_hash``."""
    target = path if path is not None else _resolve_role_prompt_path("local_agent", candidate)
    return load_instruction_file("local_agent", target)


def load_inspector_prompt(
    path: Path | None = None,
    *,
    candidate: str | None = None,
) -> InstructionTemplate:
    """Load the tracked A15 Russian inspector instruction with its SHA-256 ``version_hash``."""
    target = path if path is not None else _resolve_role_prompt_path("inspector", candidate)
    return load_instruction_file("inspector", target)


def load_curator_prompt(
    path: Path | None = None,
    *,
    candidate: str | None = None,
) -> InstructionTemplate:
    """Load the tracked A16 Russian curator instruction with its SHA-256 ``version_hash``."""
    target = path if path is not None else _resolve_role_prompt_path("curator", candidate)
    return load_instruction_file("curator", target)


def load_role_prompt(
    role: RoleName,
    *,
    path: Path | None = None,
    candidate: str | None = None,
) -> InstructionTemplate:
    """Load the tracked Russian instruction template for any of the four canonical roles."""
    if path is not None:
        return load_instruction_file(role, path)
    if role == "orchestrator":
        return load_orchestrator_prompt(candidate=candidate)
    if role == "local_agent":
        return load_local_agent_prompt(candidate=candidate)
    if role == "inspector":
        return load_inspector_prompt(candidate=candidate)
    if role == "curator":
        return load_curator_prompt(candidate=candidate)
    raise ContextAssemblyError(
        f"No tracked prompt file registered for role {role!r} "
        "(expected one of: 'orchestrator', 'local_agent', 'inspector', 'curator')"
    )


def load_prompt_set(candidate: str | None = None) -> dict[RoleName, InstructionTemplate]:
    """Load all 4 canonical role prompts for ``baseline`` or a named candidate set."""
    resolved = resolve_prompt_candidate(candidate)
    effective = "baseline" if resolved is None else resolved
    return {
        "orchestrator": load_orchestrator_prompt(candidate=effective),
        "local_agent": load_local_agent_prompt(candidate=effective),
        "inspector": load_inspector_prompt(candidate=effective),
        "curator": load_curator_prompt(candidate=effective),
    }


__all__ = [
    "AVAILABLE_PROMPT_CANDIDATES",
    "CURATOR_PROMPT_PATH",
    "INSPECTOR_PROMPT_PATH",
    "LOCAL_AGENT_PROMPT_PATH",
    "ORCHESTRATOR_PROMPT_PATH",
    "PROMPTS_DIR",
    "PROMPT_CANDIDATES_DIR",
    "PROMPT_CANDIDATE_ENV_VAR",
    "list_prompt_candidates",
    "load_curator_prompt",
    "load_inspector_prompt",
    "load_instruction_file",
    "load_local_agent_prompt",
    "load_orchestrator_prompt",
    "load_prompt_set",
    "load_role_prompt",
    "resolve_prompt_candidate",
]
