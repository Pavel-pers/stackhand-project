"""Versioned Russian role instruction templates and loaders (A13, A14, A15, A16) + candidate sets.

Canonical source of truth for prompt candidate discovery, validation, and resolution:
- ``PROMPT_CANDIDATE_ENV_VAR`` (``STACKHAND_PROMPT_CANDIDATE``)
- ``PROMPT_CANDIDATES_DIR`` (``stackhand/agents/prompts/candidates``)
- ``BASELINE_PROMPT_CANDIDATE_LABEL`` (``"baseline"``) and ``BASELINE_PROMPT_CANDIDATE_ALIASES``
- ``discover_prompt_candidates(candidates_dir=...)`` / ``list_prompt_candidates(...)``
- ``resolve_prompt_candidate(candidate=None, *, candidates_dir=None, allow_unlisted=False)`` -> ``str | None``
  (returns ``None`` for baseline/default/empty)
- ``resolve_prompt_candidate_label(...)`` -> ``str`` (returns ``"baseline"`` for baseline/default/empty)
"""

from __future__ import annotations

import os
import re
from pathlib import Path

from stackhand.inference import hash_prompt_instruction

from ..context import InstructionTemplate
from ..types import ContextAssemblyError, RoleName

PROMPTS_DIR: Path = Path(__file__).resolve().parent
PROMPT_CANDIDATES_DIR: Path = PROMPTS_DIR / "candidates"
PROMPT_CANDIDATE_ENV_VAR: str = "STACKHAND_PROMPT_CANDIDATE"
BASELINE_PROMPT_CANDIDATE_LABEL: str = "baseline"
BASELINE_PROMPT_CANDIDATE_ALIASES: frozenset[str] = frozenset({"", "default", "baseline"})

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

_CANDIDATE_NAME_RE: re.Pattern[str] = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")


def _is_valid_candidate_name(name: str) -> bool:
    """Return True iff ``name`` is a safe single-segment candidate directory identifier."""
    if not name or "/" in name or "\\" in name or ".." in name:
        return False
    return _CANDIDATE_NAME_RE.fullmatch(name) is not None


def discover_prompt_candidates(candidates_dir: Path | None = None) -> tuple[str, ...]:
    """Dynamically discover valid prompt candidate directories containing all 4 canonical role `.md` files."""
    root = PROMPT_CANDIDATES_DIR if candidates_dir is None else Path(candidates_dir)
    if not root.is_dir():
        return ()
    required_files = tuple(_ROLE_FILENAMES.values())
    found: list[str] = []
    for entry in root.iterdir():
        if not entry.is_dir():
            continue
        if not _is_valid_candidate_name(entry.name):
            continue
        if all((entry / filename).is_file() for filename in required_files):
            found.append(entry.name)
    return tuple(sorted(found))


AVAILABLE_PROMPT_CANDIDATES: tuple[str, ...] = discover_prompt_candidates()


def list_prompt_candidates(candidates_dir: Path | None = None) -> tuple[str, ...]:
    """Return the canonical ordered tuple of discovered prompt candidate set names on disk."""
    return discover_prompt_candidates(candidates_dir)


def resolve_prompt_candidate(
    candidate: str | None = None,
    *,
    candidates_dir: Path | None = None,
    allow_unlisted: bool = False,
) -> str | None:
    """Resolve an explicit or env-configured prompt candidate name.

    - ``None`` checks ``os.environ.get(PROMPT_CANDIDATE_ENV_VAR)``.
    - ``None``, ``""`` (or whitespace), ``"baseline"``, and ``"default"`` (case-insensitive)
      resolve to ``None`` (base prompts in ``PROMPTS_DIR``).
    - Candidate names are strictly validated against path traversal (``..``, ``/``, ``\\``),
      leading dots, whitespace, and non-identifier characters (raising ``ValueError`` with
      ``"Invalid prompt candidate name ..."``).
    - When ``allow_unlisted=False`` (default), the candidate must exist as a complete 4-role
      directory under ``candidates_dir`` (default ``PROMPT_CANDIDATES_DIR``), discovered
      dynamically on disk; otherwise raises ``ValueError`` with ``"Unknown prompt candidate ..."``.
    - When ``allow_unlisted=True``, returns the syntax-validated candidate name without requiring
      it to be present under ``PROMPT_CANDIDATES_DIR`` (for eval callers resolving custom
      ``prompts_dir`` roots that raise ``PromptCandidateNotFoundError`` on missing files).
    """
    raw = os.environ.get(PROMPT_CANDIDATE_ENV_VAR) if candidate is None else candidate
    if raw is None:
        return None
    if not isinstance(raw, str):
        raise TypeError(
            f"Prompt candidate must be str or None, got {type(raw).__name__}"
        )
    cleaned = raw.strip()
    if cleaned.lower() in BASELINE_PROMPT_CANDIDATE_ALIASES:
        return None
    if not _is_valid_candidate_name(cleaned):
        raise ValueError(
            f"Invalid prompt candidate name {cleaned!r}: must be a simple directory name"
        )
    if allow_unlisted:
        return cleaned
    discovered = discover_prompt_candidates(candidates_dir)
    if cleaned not in discovered:
        raise ValueError(
            f"Unknown prompt candidate {cleaned!r}; expected 'baseline', 'default', or one of "
            f"{discovered!r}"
        )
    return cleaned


def resolve_prompt_candidate_label(
    candidate: str | None = None,
    *,
    candidates_dir: Path | None = None,
    allow_unlisted: bool = False,
) -> str:
    """Resolve prompt candidate to a non-empty string label (``"baseline"`` for default prompts)."""
    resolved = resolve_prompt_candidate(
        candidate,
        candidates_dir=candidates_dir,
        allow_unlisted=allow_unlisted,
    )
    return BASELINE_PROMPT_CANDIDATE_LABEL if resolved is None else resolved


def _resolve_role_prompt_path(
    role: RoleName,
    candidate: str | None,
    *,
    candidates_dir: Path | None = None,
) -> Path:
    if role not in _ROLE_FILENAMES:
        raise ContextAssemblyError(
            f"No tracked prompt file registered for role {role!r} "
            "(expected one of: 'orchestrator', 'local_agent', 'inspector', 'curator')"
        )
    resolved_candidate = resolve_prompt_candidate(candidate, candidates_dir=candidates_dir)
    filename = _ROLE_FILENAMES[role]
    if resolved_candidate is None:
        return PROMPTS_DIR / filename
    root = PROMPT_CANDIDATES_DIR if candidates_dir is None else Path(candidates_dir)
    return root / resolved_candidate / filename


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
    candidates_dir: Path | None = None,
) -> InstructionTemplate:
    """Load the tracked A13 Russian orchestrator instruction with its SHA-256 ``version_hash``."""
    target = (
        path
        if path is not None
        else _resolve_role_prompt_path("orchestrator", candidate, candidates_dir=candidates_dir)
    )
    return load_instruction_file("orchestrator", target)


def load_local_agent_prompt(
    path: Path | None = None,
    *,
    candidate: str | None = None,
    candidates_dir: Path | None = None,
) -> InstructionTemplate:
    """Load the tracked A14 Russian local agent instruction with its SHA-256 ``version_hash``."""
    target = (
        path
        if path is not None
        else _resolve_role_prompt_path("local_agent", candidate, candidates_dir=candidates_dir)
    )
    return load_instruction_file("local_agent", target)


def load_inspector_prompt(
    path: Path | None = None,
    *,
    candidate: str | None = None,
    candidates_dir: Path | None = None,
) -> InstructionTemplate:
    """Load the tracked A15 Russian inspector instruction with its SHA-256 ``version_hash``."""
    target = (
        path
        if path is not None
        else _resolve_role_prompt_path("inspector", candidate, candidates_dir=candidates_dir)
    )
    return load_instruction_file("inspector", target)


def load_curator_prompt(
    path: Path | None = None,
    *,
    candidate: str | None = None,
    candidates_dir: Path | None = None,
) -> InstructionTemplate:
    """Load the tracked A16 Russian curator instruction with its SHA-256 ``version_hash``."""
    target = (
        path
        if path is not None
        else _resolve_role_prompt_path("curator", candidate, candidates_dir=candidates_dir)
    )
    return load_instruction_file("curator", target)


def load_role_prompt(
    role: RoleName,
    *,
    path: Path | None = None,
    candidate: str | None = None,
    candidates_dir: Path | None = None,
) -> InstructionTemplate:
    """Load the tracked Russian instruction template for any of the four canonical roles."""
    if path is not None:
        return load_instruction_file(role, path)
    if role == "orchestrator":
        return load_orchestrator_prompt(candidate=candidate, candidates_dir=candidates_dir)
    if role == "local_agent":
        return load_local_agent_prompt(candidate=candidate, candidates_dir=candidates_dir)
    if role == "inspector":
        return load_inspector_prompt(candidate=candidate, candidates_dir=candidates_dir)
    if role == "curator":
        return load_curator_prompt(candidate=candidate, candidates_dir=candidates_dir)
    raise ContextAssemblyError(
        f"No tracked prompt file registered for role {role!r} "
        "(expected one of: 'orchestrator', 'local_agent', 'inspector', 'curator')"
    )


def load_prompt_set(
    candidate: str | None = None,
    *,
    candidates_dir: Path | None = None,
) -> dict[RoleName, InstructionTemplate]:
    """Load all 4 canonical role prompts for ``baseline`` or a named candidate set."""
    resolved = resolve_prompt_candidate(candidate, candidates_dir=candidates_dir)
    effective = BASELINE_PROMPT_CANDIDATE_LABEL if resolved is None else resolved
    return {
        "orchestrator": load_orchestrator_prompt(candidate=effective, candidates_dir=candidates_dir),
        "local_agent": load_local_agent_prompt(candidate=effective, candidates_dir=candidates_dir),
        "inspector": load_inspector_prompt(candidate=effective, candidates_dir=candidates_dir),
        "curator": load_curator_prompt(candidate=effective, candidates_dir=candidates_dir),
    }


__all__ = [
    "AVAILABLE_PROMPT_CANDIDATES",
    "BASELINE_PROMPT_CANDIDATE_ALIASES",
    "BASELINE_PROMPT_CANDIDATE_LABEL",
    "CURATOR_PROMPT_PATH",
    "INSPECTOR_PROMPT_PATH",
    "LOCAL_AGENT_PROMPT_PATH",
    "ORCHESTRATOR_PROMPT_PATH",
    "PROMPTS_DIR",
    "PROMPT_CANDIDATES_DIR",
    "PROMPT_CANDIDATE_ENV_VAR",
    "discover_prompt_candidates",
    "list_prompt_candidates",
    "load_curator_prompt",
    "load_inspector_prompt",
    "load_instruction_file",
    "load_local_agent_prompt",
    "load_orchestrator_prompt",
    "load_prompt_set",
    "load_role_prompt",
    "resolve_prompt_candidate",
    "resolve_prompt_candidate_label",
]
