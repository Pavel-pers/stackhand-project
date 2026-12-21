"""Shared fixtures, canonical repo paths, and typed test doubles for ``pytests/eval``."""

from __future__ import annotations

import asyncio
import inspect
import json
from collections.abc import Awaitable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

from stackhand.eval.judge import (
    CriterionVerdict,
    JudgeManifestConfig,
    JudgeVerdict,
    hash_rubric,
    validate_judge_verdict,
)

REPO_ROOT: Path = Path(__file__).resolve().parents[2]
TESTS_DIR: Path = REPO_ROOT / "tests"
HOLDOUT_TESTS_DIR: Path = REPO_ROOT / "tests_holdout"
PROMPTS_DIR: Path = REPO_ROOT / "stackhand" / "agents" / "prompts"
RUNS_DIR: Path = REPO_ROOT / "runs"
TOPOLOGY_PATH: Path = REPO_ROOT / "infra" / "topology.json"
STAND_REPORTS_DIR: Path = REPO_ROOT / "models" / "inference" / "stand_reports"

def resolve_maybe_awaitable[T](value: Awaitable[T] | T) -> T:
    """Resolve an executor return value that may be synchronous or an awaitable coroutine."""
    if inspect.isawaitable(value):
        async def _await_value() -> T:
            return await value

        return asyncio.run(_await_value())
    return value


async def aresolve_maybe_awaitable[T](value: Awaitable[T] | T) -> T:
    """Await an executor return value inside an async test if it is awaitable."""
    if inspect.isawaitable(value):
        return await value
    return value


@dataclass
class CapturedJudgeCall:
    """Recorded payload passed into an offline ``StaticPassJudgeClient``."""

    rubric: str
    system_prompt: str
    user_json: str
    user_payload: dict[str, Any]


class StaticPassJudgeClient:
    """Offline ``JudgeClientProtocol`` test double returning all-pass validated verdicts."""

    def __init__(self, *, codex_cli_version: str = "0.172.0") -> None:
        self._codex_cli_version = codex_cli_version
        self.calls: list[CapturedJudgeCall] = []

    def manifest_config(self) -> JudgeManifestConfig:
        return JudgeManifestConfig(codex_cli_version=self._codex_cli_version)

    def evaluate(
        self,
        *,
        rubric: str,
        system_prompt: str,
        user_json: str,
        expected_criteria: Mapping[str, str] | Sequence[int],
    ) -> JudgeVerdict:
        payload = json.loads(user_json) if user_json.strip() else {}
        self.calls.append(
            CapturedJudgeCall(
                rubric=rubric,
                system_prompt=system_prompt,
                user_json=user_json,
                user_payload=payload if isinstance(payload, dict) else {},
            )
        )
        if isinstance(expected_criteria, Mapping):
            numbers = sorted(int(str(k)) for k in expected_criteria)
            raw_criteria = [
                {"number": num, "decision": "выполнен", "basis": f"Подтверждено критерием {num}."}
                for num in numbers
            ]
            return validate_judge_verdict(
                rubric=rubric,
                expected_criteria=expected_criteria,
                raw_criteria=raw_criteria,
                raw_summary="зачёт",
                raw_response=json.dumps({"criteria": raw_criteria, "summary": "зачёт"}, ensure_ascii=False),
            )
        numbers = sorted(int(num) for num in expected_criteria)
        crits = tuple(
            CriterionVerdict(number=num, met=True, basis=f"Подтверждено критерием {num}.")
            for num in numbers
        )
        return JudgeVerdict(
            rubric=rubric,
            status="pass",
            criteria=crits,
            summary_passed=True,
            rubric_hash=hash_rubric(rubric) if rubric else None,
        )


@pytest.fixture(scope="session")
def repo_root() -> Path:
    return REPO_ROOT


@pytest.fixture(scope="session")
def eval_tests_dir() -> Path:
    return TESTS_DIR


@pytest.fixture(scope="session")
def eval_prompts_dir() -> Path:
    return PROMPTS_DIR


@pytest.fixture(scope="session")
def eval_runs_dir() -> Path:
    return RUNS_DIR


@pytest.fixture(scope="session")
def eval_topology_path() -> Path:
    return TOPOLOGY_PATH


@pytest.fixture
def static_pass_judge() -> StaticPassJudgeClient:
    return StaticPassJudgeClient()
