"""Wave 0B Group A targeted tests: AG-04 prompt discovery/validation, AG-08 shim cleanup, AG-12 live guard."""

from __future__ import annotations

import ast
import importlib
from pathlib import Path
from typing import Any, get_type_hints

import httpx
import pytest

import stackhand.agents as agents_pkg
import stackhand.agents.observability as agents_obs_mod
from stackhand.agents import (
    AVAILABLE_PROMPT_CANDIDATES,
    BASELINE_PROMPT_CANDIDATE_ALIASES,
    BASELINE_PROMPT_CANDIDATE_LABEL,
    PROMPT_CANDIDATE_ENV_VAR,
    AddLangGraphState,
    ConsentHandoffResult,
    HandleFamily,
    SpeakerKind,
    WorkLangGraphState,
    discover_prompt_candidates,
    list_prompt_candidates,
    load_prompt_set,
    load_role_prompt,
    normalize_working_handle_families,
    resolve_prompt_candidate,
    resolve_prompt_candidate_label,
)
from stackhand.agents.observability import collect_ssh_attempts_compat
from stackhand.handles.telemetry import SshConnectAttempt, emit_ssh_attempt
from stackhand.inference import OllamaAttempt

from .helpers_a03 import default_test_model_config

REPO_ROOT = Path(__file__).resolve().parents[2]
AGENTS_DIR = REPO_ROOT / "stackhand" / "agents"


def _write_candidate_dir(root: Path, name: str, *, skip_role: str | None = None) -> Path:
    cdir = root / name
    cdir.mkdir(parents=True, exist_ok=True)
    for role_file in ("orchestrator.md", "local_agent.md", "inspector.md", "curator.md"):
        if role_file == skip_role:
            continue
        (cdir / role_file).write_text(
            f"Тестовая инструкция {name} для {role_file}.\n",
            encoding="utf-8",
        )
    return cdir


# ---------------------------------------------------------------------------
# AG-04: Canonical Prompt Candidate Discovery, Validation & Resolution
# ---------------------------------------------------------------------------


def test_ag04_dynamic_prompt_candidate_discovery_and_custom_dir(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Valid 4-role candidate directories on disk are discovered dynamically without hardcoding."""
    monkeypatch.delenv(PROMPT_CANDIDATE_ENV_VAR, raising=False)

    # Default repo candidates are discovered dynamically and match AVAILABLE_PROMPT_CANDIDATES.
    assert discover_prompt_candidates() == (
        "cand_1_bookended",
        "cand_2_grounded",
        "cand_3_compact_zeroshot",
    )
    assert AVAILABLE_PROMPT_CANDIDATES == discover_prompt_candidates()
    assert list_prompt_candidates() == AVAILABLE_PROMPT_CANDIDATES

    # Missing candidates directory (e.g., excluded in production wheel) returns empty tuple safely.
    assert discover_prompt_candidates(tmp_path / "does_not_exist") == ()

    # Create a custom candidates root with a brand-new candidate + noise/incomplete dirs.
    cands_root = tmp_path / "candidates"
    _write_candidate_dir(cands_root, "cand_4_dynamic_exp")
    _write_candidate_dir(cands_root, "cand_5_extra.v1")
    _write_candidate_dir(cands_root, "cand_incomplete", skip_role="curator.md")
    _write_candidate_dir(cands_root, ".hidden_cand")
    _write_candidate_dir(cands_root, "bad space name")
    (cands_root / "README.md").write_text("not a dir", encoding="utf-8")

    discovered = discover_prompt_candidates(cands_root)
    assert discovered == ("cand_4_dynamic_exp", "cand_5_extra.v1")
    assert list_prompt_candidates(cands_root) == discovered

    # Dynamically discovered candidate resolves and loads cleanly across all 4 roles.
    assert resolve_prompt_candidate("cand_4_dynamic_exp", candidates_dir=cands_root) == "cand_4_dynamic_exp"
    assert (
        resolve_prompt_candidate_label("cand_4_dynamic_exp", candidates_dir=cands_root)
        == "cand_4_dynamic_exp"
    )
    pset = load_prompt_set("cand_4_dynamic_exp", candidates_dir=cands_root)
    assert set(pset.keys()) == {"orchestrator", "local_agent", "inspector", "curator"}
    assert "cand_4_dynamic_exp" in pset["orchestrator"].text
    assert (
        load_role_prompt("curator", candidate="cand_5_extra.v1", candidates_dir=cands_root).text
        == "Тестовая инструкция cand_5_extra.v1 для curator.md."
    )

    # Incomplete candidate directory is NOT listed -> rejected when allow_unlisted=False.
    with pytest.raises(ValueError, match="Unknown prompt candidate"):
        resolve_prompt_candidate("cand_incomplete", candidates_dir=cands_root)
    # But syntactically valid names pass when allow_unlisted=True (for eval custom-dir loaders).
    assert (
        resolve_prompt_candidate("cand_incomplete", candidates_dir=cands_root, allow_unlisted=True)
        == "cand_incomplete"
    )


def test_ag04_baseline_aliases_env_precedence_and_path_traversal_guards(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Baseline aliases resolve to None / 'baseline' and path traversal / invalid chars fail loudly."""
    assert BASELINE_PROMPT_CANDIDATE_LABEL == "baseline"
    assert BASELINE_PROMPT_CANDIDATE_ALIASES == frozenset({"", "default", "baseline"})

    monkeypatch.delenv(PROMPT_CANDIDATE_ENV_VAR, raising=False)
    for alias in (None, "", "   ", "baseline", "BASELINE", "default", "DEFAULT", "  default  "):
        assert resolve_prompt_candidate(alias) is None
        assert resolve_prompt_candidate_label(alias) == "baseline"

    # Env var "default" resolves to baseline.
    monkeypatch.setenv(PROMPT_CANDIDATE_ENV_VAR, "default")
    assert resolve_prompt_candidate() is None
    assert resolve_prompt_candidate_label() == "baseline"

    # Explicit "default" / "baseline" / "" override an active env candidate.
    monkeypatch.setenv(PROMPT_CANDIDATE_ENV_VAR, "cand_1_bookended")
    assert resolve_prompt_candidate() == "cand_1_bookended"
    for override in ("", "default", "DEFAULT", "baseline", "BASELINE"):
        assert resolve_prompt_candidate(override) is None
        assert resolve_prompt_candidate_label(override) == "baseline"

    # Path traversal and invalid directory names fail loudly EVEN with allow_unlisted=True.
    bad_names = (
        "../escape",
        "..",
        ".",
        "foo/bar",
        "foo\\bar",
        "cand..2",
        ".hidden",
        "cand with spaces",
        "cand\t1",
        "cand\n1",
        "cand\x00bad",
        "-leading-dash",
    )
    for bad in bad_names:
        with pytest.raises(ValueError, match="Invalid prompt candidate"):
            resolve_prompt_candidate(bad)
        with pytest.raises(ValueError, match="Invalid prompt candidate"):
            resolve_prompt_candidate(bad, allow_unlisted=True)
        with pytest.raises(ValueError, match="Invalid prompt candidate"):
            resolve_prompt_candidate_label(bad, allow_unlisted=True)

    with pytest.raises(TypeError, match="Prompt candidate must be str or None"):
        resolve_prompt_candidate(123)  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# AG-08: Dead Code, Reflection Shims, TurnContext & Static Typing Audit
# ---------------------------------------------------------------------------


def test_ag08_dead_symbols_and_reflection_shims_removed() -> None:
    """Zero dead SSH/reflection shims remain in stackhand/agents/ and TurnContext has no dead parent_context."""
    for removed in (
        "_LOCAL_SSH_ATTEMPTS",
        "record_local_ssh_attempt",
        "call_with_supported_kwargs",
        "call_method_with_supported_kwargs",
    ):
        assert not hasattr(agents_obs_mod, removed), f"Dead symbol {removed!r} still in observability.py"
        assert not hasattr(agents_pkg, removed), f"Dead symbol {removed!r} still in stackhand.agents"

    forbidden_tokens = (
        "_LOCAL_SSH_ATTEMPTS",
        "record_local_ssh_attempt",
        "call_with_supported_kwargs",
        "call_method_with_supported_kwargs",
        "get_active_turn_span",
    )
    for py_file in sorted(AGENTS_DIR.rglob("*.py")):
        src = py_file.read_text(encoding="utf-8")
        for token in forbidden_tokens:
            assert token not in src, f"Forbidden dead token {token!r} found in {py_file}"
        assert 'getattr(self._executor, "execute_with_telemetry"' not in src
        assert 'getattr(self._handle_executor, "execute_with_telemetry"' not in src

    # Verify runtime.py constructs TurnContext directly without dead parent_context kwarg.
    runtime_tree = ast.parse((AGENTS_DIR / "runtime.py").read_text(encoding="utf-8"))
    turn_ctx_calls = [
        node
        for node in ast.walk(runtime_tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "TurnContext"
    ]
    assert len(turn_ctx_calls) == 1
    kw_names = {kw.arg for kw in turn_ctx_calls[0].keywords if kw.arg is not None}
    assert "parent_context" not in kw_names
    assert {"session_id", "role", "turn_id", "model_call_id"}.issubset(kw_names)


def test_ag08_collect_ssh_attempts_compat_delegates_to_handles() -> None:
    """collect_ssh_attempts_compat() delegates directly to stackhand.handles.collect_ssh_attempts."""
    with collect_ssh_attempts_compat() as collected:
        emit_ssh_attempt(
            SshConnectAttempt(
                attempt_no=1,
                outcome="timeout",
                duration_ns=12_345,
                terminates_retry=False,
                error_code="timeout",
            )
        )
        emit_ssh_attempt(
            SshConnectAttempt(
                attempt_no=2,
                outcome="ok",
                duration_ns=5_000,
                terminates_retry=False,
                error_code=None,
            )
        )

    assert len(collected) == 2
    assert collected[0]["attempt_no"] == 1
    assert collected[0]["outcome"] == "timeout"
    assert collected[0]["duration_ns"] == 12_345
    assert collected[1]["attempt_no"] == 2
    assert collected[1]["outcome"] == "ok"


def test_ag08_speaker_kind_and_handle_family_static_typing() -> None:
    """SpeakerKind and HandleFamily are actively used in static annotations across stackhand.agents."""
    hints = get_type_hints(normalize_working_handle_families)
    assert hints["return"] == frozenset[HandleFamily]
    assert normalize_working_handle_families(["host", "web/nginx", "docker", "unsupported:1c"]) == frozenset(
        {"host", "web", "docker"}
    )

    work_hints = get_type_hints(WorkLangGraphState)
    add_hints = get_type_hints(AddLangGraphState)
    consent_hints = get_type_hints(ConsentHandoffResult)
    assert work_hints["final_speaker"] == SpeakerKind
    assert add_hints["final_speaker"] == SpeakerKind
    assert consent_hints["final_speaker"] == SpeakerKind


# ---------------------------------------------------------------------------
# AG-12: Live Marker & Offline OllamaAttempt Network Guard
# ---------------------------------------------------------------------------


def test_ag12_live_l40_module_marked_live_and_skipif() -> None:
    """test_live_l40_prompts_a07.py carries both pytest.mark.live and pytest.mark.skipif."""
    mod = importlib.import_module("pytests.agents.test_live_l40_prompts_a07")
    raw_marks = getattr(mod, "pytestmark", ())
    marks = raw_marks if isinstance(raw_marks, (list, tuple)) else [raw_marks]
    mark_names = {m.name for m in marks}
    assert "live" in mark_names
    assert "skipif" in mark_names


def test_ag12_offline_guard_blocks_unmocked_ollama_attempt_and_allows_mock_transport() -> None:
    """Autouse conftest guard fails unmocked OllamaAttempt in offline tests but permits MockTransport."""
    config = default_test_model_config()

    # 1. Unmocked OllamaAttempt(...) fails loudly.
    with pytest.raises(pytest.fail.Exception, match="without @pytest.mark.live"):
        OllamaAttempt(config)

    # 2. Unmocked OllamaAttempt.for_model(...) also fails loudly.
    with pytest.raises(pytest.fail.Exception, match="without @pytest.mark.live"):
        OllamaAttempt.for_model("stackhand-qwen38-27b:q8", 42)

    # 3. Real httpx.AsyncHTTPTransport() is NOT a mock transport -> still blocked!
    with pytest.raises(pytest.fail.Exception, match="without @pytest.mark.live"):
        OllamaAttempt(config, transport=httpx.AsyncHTTPTransport())

    # 4. Offline mocked httpx.MockTransport IS allowed (zero false positives).
    def _mock_handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"done": True})

    mock_client: Any = OllamaAttempt(config, transport=httpx.MockTransport(_mock_handler))
    assert mock_client.config == config
