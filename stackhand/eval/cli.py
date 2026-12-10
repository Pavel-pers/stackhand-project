"""Unified Stackhand evaluation CLI (``stackhand-eval`` / ``python -m stackhand.eval.cli``).

Provides ONE unified command-line entry point across ``node-isolate``, ``e2e``, ``system``, and
``chain`` evaluations where baseline and experiment configurations differ strictly by flags.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path

from stackhand.eval.inventory import verify_eval_tree
from stackhand.eval.judge import CodexJudgeClient, run_judge_control_pair
from stackhand.eval.package import compute_denominators
from stackhand.eval.runner import (
    EvalRunConfig,
    execute_eval_run,
    recompute_run_summary,
)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="stackhand-eval",
        description="Unified Stackhand evaluation runner, Codex CLI LLM-judge, and scoring CLI.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    # 1. Unified run subcommand
    p_run = sub.add_parser(
        "run",
        help="Run node-isolate, e2e, system, or chain evaluation with one unified configuration.",
    )
    p_run.add_argument(
        "--mode",
        choices=("node-isolate", "e2e", "system", "chain", "all"),
        default="all",
        help="Execution mode (default: all).",
    )
    p_run.add_argument(
        "--portion",
        choices=("minimum", "1c-db", "system", "all"),
        default="minimum",
        help="Dataset portion filter (default: minimum).",
    )
    p_run.add_argument(
        "--test-id",
        action="append",
        default=[],
        help="Explicit test_id relative to tests/ (repeatable; supports uncoded leaves).",
    )
    p_run.add_argument(
        "--code",
        action="append",
        default=[],
        help="Scenario code from _registry.jsonl / scenarios.json (repeatable; e.g. MR-1e, SYS).",
    )
    p_run.add_argument(
        "--variant",
        action="append",
        default=[],
        help="Optional variant key filter (repeatable).",
    )
    p_run.add_argument("--repeats", type=int, default=1, help="Number of repeats per leaf (default: 1).")
    p_run.add_argument(
        "--model-profile",
        default="qwen38-27b",
        help="Pinned Group I build profile (default: qwen38-27b).",
    )
    p_run.add_argument("--model-tag", default=None, help="Optional Ollama model tag override.")
    p_run.add_argument(
        "--ollama-url",
        default="http://127.0.0.1:11434",
        help="Local Ollama API base URL (default: http://127.0.0.1:11434).",
    )
    p_run.add_argument("--temperature", type=float, default=None, help="Optional sampling temperature override.")
    p_run.add_argument("--think", default=None, help="Optional thinking mode override (e.g. low).")
    p_run.add_argument(
        "--judge",
        action=argparse.BooleanOptionalAction,
        default=False,
        help="Enable stand-only Codex CLI LLM-judge evaluation (default: disabled).",
    )
    p_run.add_argument("--codex-bin", default="codex", help="Path to local codex CLI binary (default: codex).")
    p_run.add_argument("--tests-dir", type=Path, default=Path("tests"), help="Tests directory (default: tests).")
    p_run.add_argument("--runs-dir", type=Path, default=Path("runs"), help="Runs output directory (default: runs).")
    p_run.add_argument(
        "--prompts-dir",
        type=Path,
        default=Path("docs/canon/prompts"),
        help="Canonical role prompt directory.",
    )
    p_run.add_argument(
        "--eval-docs-dir",
        type=Path,
        default=Path("docs/evaluation"),
        help="Evaluation catalog Markdown directory.",
    )
    p_run.add_argument("--run-id", default=None, help="Explicit run ID under runs/<id>/.")
    p_run.add_argument(
        "--label",
        default="baseline",
        help="Run configuration label (e.g. baseline, experiment-x; same code, flags only).",
    )
    p_run.add_argument("--max-node-steps", type=int, default=8, help="Max steps in node-isolate loop.")
    p_run.add_argument(
        "--dry-run",
        action="store_true",
        help="Resolve selection, verify hashes & denominators, and print plan without executing.",
    )
    p_run.add_argument("--json", action="store_true", help="Emit machine-readable JSON output.")

    # 2. Score recomputation subcommand
    p_score = sub.add_parser(
        "score",
        help="Recompute summary.json strictly from runs/<id>/manifest.json and observations.jsonl.",
    )
    p_score.add_argument("run_dir", type=Path, help="Path to runs/<id>/ directory.")
    p_score.add_argument("--no-write", action="store_true", help="Compute summary without overwriting summary.json.")

    # 3. Live Codex CLI control-pair verification subcommand
    p_ctrl = sub.add_parser(
        "judge-control-pair",
        help="Run local authenticated codex exec on the judge-orch-report control pair (RD-001).",
    )
    p_ctrl.add_argument("--codex-bin", default="codex", help="Path to local codex CLI binary.")
    p_ctrl.add_argument("--output", type=Path, default=None, help="Optional path to save sanitized JSON report.")

    # 4. Dataset verification subcommand
    p_ver = sub.add_parser(
        "verify-dataset",
        help="Verify tests/ v0.5 inventory, hashes, and pre-run denominators.",
    )
    p_ver.add_argument("--tests-dir", type=Path, default=Path("tests"), help="Tests directory.")

    return parser


def build_config_from_args(args: argparse.Namespace) -> EvalRunConfig:
    """Construct unified ``EvalRunConfig`` from parsed CLI arguments."""
    return EvalRunConfig(
        tests_dir=args.tests_dir,
        runs_dir=args.runs_dir,
        eval_docs_dir=args.eval_docs_dir,
        prompts_dir=args.prompts_dir,
        mode=args.mode,
        portion=args.portion,
        test_ids=tuple(args.test_id),
        codes=tuple(args.code),
        variants=tuple(args.variant),
        repeats=int(args.repeats),
        model_profile=str(args.model_profile),
        model_tag=args.model_tag,
        ollama_url=str(args.ollama_url),
        temperature=args.temperature,
        think=args.think,
        judge_enabled=bool(args.judge),
        codex_bin=str(args.codex_bin),
        run_id=args.run_id,
        label=str(args.label),
        max_node_steps=int(args.max_node_steps),
        dry_run=bool(args.dry_run),
    )


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)

    if args.command == "run":
        cfg = build_config_from_args(args)
        result = execute_eval_run(cfg)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0

    if args.command == "score":
        summary = recompute_run_summary(args.run_dir, write=not args.no_write)
        print(json.dumps(summary, ensure_ascii=False, indent=2))
        return 0

    if args.command == "judge-control-pair":
        client = CodexJudgeClient(codex_bin=args.codex_bin)
        report = run_judge_control_pair(client, output_path=args.output)
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0 if report.get("ok") else 1

    if args.command == "verify-dataset":
        vrep = verify_eval_tree(args.tests_dir)
        denom = compute_denominators(args.tests_dir)
        out = {"verification": vrep.to_dict(), "denominators": denom.to_dict()}
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return 0 if vrep.ok else 1

    parser.print_help()
    return 2


if __name__ == "__main__":
    sys.exit(main())
