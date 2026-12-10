"""Versioned Russian role instruction templates and loaders (A13, A14+)."""

from __future__ import annotations

from pathlib import Path

from stackhand.inference import hash_prompt_instruction

from ..context import InstructionTemplate
from ..types import ContextAssemblyError, RoleName

PROMPTS_DIR: Path = Path(__file__).resolve().parent
ORCHESTRATOR_PROMPT_PATH: Path = PROMPTS_DIR / "orchestrator.md"
LOCAL_AGENT_PROMPT_PATH: Path = PROMPTS_DIR / "local_agent.md"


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


def load_orchestrator_prompt(path: Path | None = None) -> InstructionTemplate:
    """Load the tracked A13 Russian orchestrator instruction with its SHA-256 ``version_hash``."""
    return load_instruction_file("orchestrator", path or ORCHESTRATOR_PROMPT_PATH)


def load_local_agent_prompt(path: Path | None = None) -> InstructionTemplate:
    """Load the tracked A14 Russian local agent instruction with its SHA-256 ``version_hash``."""
    return load_instruction_file("local_agent", path or LOCAL_AGENT_PROMPT_PATH)


def load_role_prompt(role: RoleName, *, path: Path | None = None) -> InstructionTemplate:
    """Load the tracked Russian instruction template for ``role``."""
    if path is not None:
        return load_instruction_file(role, path)
    if role == "orchestrator":
        return load_orchestrator_prompt()
    if role == "local_agent":
        return load_local_agent_prompt()
    raise ContextAssemblyError(
        f"No tracked prompt file registered yet for role {role!r} "
        "(available in A-04: 'orchestrator', 'local_agent')"
    )


__all__ = [
    "LOCAL_AGENT_PROMPT_PATH",
    "ORCHESTRATOR_PROMPT_PATH",
    "PROMPTS_DIR",
    "load_instruction_file",
    "load_local_agent_prompt",
    "load_orchestrator_prompt",
    "load_role_prompt",
]
