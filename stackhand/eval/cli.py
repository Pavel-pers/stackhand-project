"""Unified Stackhand evaluation CLI (``stackhand-eval`` / ``python -m stackhand.eval.cli``).

Provides ONE unified command-line entry point across ``node-isolate``, ``e2e``, ``system``, and
``chain`` evaluations where baseline and experiment configurations differ strictly by flags.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from collections.abc import Sequence
from pathlib import Path

from stackhand.eval.history_gen import validate_jsonl_stream
from stackhand.eval.inventory import verify_eval_tree
from stackhand.eval.judge import CodexJudgeClient, run_judge_control_pair
from stackhand.eval.package import compute_denominators
from stackhand.eval.probe_host import write_sanitized_json
from stackhand.eval.replay import (
    localize_first_divergence,
    replay_handle_call_stand_free,
)
from stackhand.eval.results import (
    compare_with_references,
    recompute_reproducible_summary,
)
from stackhand.eval.runner import (
    EvalRunConfig,
    execute_eval_run,
    recompute_run_summary,
)
from stackhand.eval.sandbox import build_stand_sqlite_copy
from stackhand.eval.stand_provision import (
    DEFAULT_EVAL_SEED_KEY_PATH,
    DEFAULT_EVALBOT_KEY_PATH,
    DEFAULT_KNOWN_HOSTS_PATH,
    DEFAULT_TOPOLOGY_PATH,
    capture_stand_baselines,
    generate_wireguard_overlay,
    load_stand_topology,
    render_host_provision_script,
    render_stand_provision_plan,
    verify_all_stand_hosts,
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

    # 2. Score recomputation subcommand (legacy alias + full E16 recompute)
    p_score = sub.add_parser(
        "score",
        help="Recompute summary.json strictly from runs/<id>/manifest.json and observations.jsonl.",
    )
    p_score.add_argument("run_dir", type=Path, help="Path to runs/<id>/ directory.")
    p_score.add_argument("--no-write", action="store_true", help="Compute summary without overwriting summary.json.")

    p_recompute = sub.add_parser(
        "recompute",
        help="Deterministically recompute summary.json, cost/latency, and integrity proofs from runs/<id>/ (E16).",
    )
    p_recompute.add_argument("run_dir", type=Path, help="Path to runs/<id>/ directory.")
    p_recompute.add_argument(
        "--gpu-rate",
        type=float,
        default=None,
        help="Optional GPU hourly rate in USD (defaults to manifest pricing or $0.50/h per RD-003).",
    )
    p_recompute.add_argument(
        "--no-write",
        action="store_true",
        help="Recompute summary without overwriting summary.json.",
    )

    p_compare = sub.add_parser(
        "compare",
        help="Compare current eval cycle against previous_accepted and/or baseline cycles (E16).",
    )
    p_compare.add_argument("current_run_dir", type=Path, help="Path to current runs/<id>/ directory.")
    p_compare.add_argument(
        "--previous-accepted",
        type=Path,
        default=None,
        help="Path to previous accepted runs/<id>/ directory.",
    )
    p_compare.add_argument(
        "--baseline",
        type=Path,
        default=None,
        help="Path to baseline runs/<id>/ directory.",
    )
    p_compare.add_argument("--output", type=Path, default=None, help="Optional JSON output file path.")

    p_localize = sub.add_parser(
        "localize",
        help="Localize first divergence, trace handoffs, map to node-isolate leaf, and extract Phoenix trace IDs (E14).",
    )
    p_localize.add_argument("bundle_dir", type=Path, help="Path to exported U-P3 observations bundle directory.")
    p_localize.add_argument("--session-id", required=True, help="Target session_id inside the observations bundle.")
    p_localize.add_argument("--run-id", default=None, help="Optional local_agent run_id filter.")
    p_localize.add_argument("--call-id", default=None, help="Optional handle or delegate call_id.")
    p_localize.add_argument("--scenario-code", default=None, help="Optional scenario code override (e.g. MR-1e).")
    p_localize.add_argument("--expected-substring", action="append", default=[], help="Expected substring in output.")
    p_localize.add_argument("--forbidden-substring", action="append", default=[], help="Forbidden substring in output.")
    p_localize.add_argument("--tests-dir", type=Path, default=Path("tests"), help="Tests directory for _registry.jsonl.")

    p_replay = sub.add_parser(
        "replay",
        help="Stand-free offline replay of one saved handle or pre-agent delegate outcome with zero SSH (E14).",
    )
    p_replay.add_argument("bundle_dir", type=Path, help="Path to exported U-P3 observations bundle directory.")
    p_replay.add_argument("--session-id", required=True, help="Session ID inside the bundle.")
    p_replay.add_argument("--run-id", default=None, help="Child agent run_id (omit for pre-agent delegate infra refusal).")
    p_replay.add_argument("--call-id", required=True, help="Tool or delegate call_id.")
    p_replay.add_argument("--handle", required=True, help="Expected handle or tool name (e.g. host.volumes_usage).")
    p_replay.add_argument(
        "--args-json",
        default="{}",
        help="Expected JSON object of tool arguments including exact window.start and window.end.",
    )
    p_replay.add_argument("--replay-manifest", type=Path, default=None, help="Optional replay manifest.json to diff.")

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

    # 5. Sandbox stands M/I/K/K-20 subcommand group (E08/E09/E10)
    p_sb = sub.add_parser(
        "sandbox",
        help="Manage Stand M/I/K/K-20 provisioning, SQLite copies, history validation, and verification.",
    )
    sb_sub = p_sb.add_subparsers(dest="sandbox_command", required=True)

    p_sb_topo = sb_sub.add_parser(
        "topology",
        help="Show sanitized 6-VPS stand topology (strictly excluding clean-probe).",
    )
    p_sb_topo.add_argument("--topology", type=Path, default=DEFAULT_TOPOLOGY_PATH)

    p_sb_plan = sb_sub.add_parser(
        "provision-plan",
        help="Print auditable 6-VPS stand provisioning plan (no private keys, excludes clean-probe).",
    )
    p_sb_plan.add_argument("--topology", type=Path, default=DEFAULT_TOPOLOGY_PATH)

    p_sb_render = sb_sub.add_parser(
        "render-provision",
        help="Render idempotent Stand I provisioning script for one of the 6 stand hosts.",
    )
    p_sb_render.add_argument("--host", required=True, help="One of bastion-svc, web-01, srv-1c, acc-01, gw-01, cafe-05.")
    p_sb_render.add_argument("--topology", type=Path, default=DEFAULT_TOPOLOGY_PATH)
    p_sb_render.add_argument("--with-wireguard", action="store_true", help="Include WireGuard template block.")

    p_sb_sql = sb_sub.add_parser(
        "init-sqlite",
        help="Build an isolated SQLite stand copy (M, I, K, K-20) via real ServerRepository.",
    )
    p_sb_sql.add_argument("--stand", choices=("M", "I", "K", "K-20"), required=True)
    p_sb_sql.add_argument("--out", type=Path, required=True, help="Output SQLite file path.")

    p_sb_hist = sb_sub.add_parser(
        "validate-history",
        help="Validate a JSONL observation history file against observation-source.md schema.",
    )
    p_sb_hist.add_argument("jsonl_path", type=Path, help="Path to JSONL file.")
    p_sb_hist.add_argument("--expected-v", default="1")
    p_sb_hist.add_argument("--expected-src", default=None)

    p_sb_ver = sb_sub.add_parser(
        "verify",
        help="Verify all 6 stand VPSes over SSH (never touches clean-probe).",
    )
    p_sb_ver.add_argument("--topology", type=Path, default=DEFAULT_TOPOLOGY_PATH)
    p_sb_ver.add_argument("--evalbot-key", type=Path, default=DEFAULT_EVALBOT_KEY_PATH)
    p_sb_ver.add_argument("--eval-seed-key", type=Path, default=DEFAULT_EVAL_SEED_KEY_PATH)
    p_sb_ver.add_argument("--known-hosts", type=Path, default=DEFAULT_KNOWN_HOSTS_PATH)
    p_sb_ver.add_argument("--expect-telegraf-m", action="store_true")
    p_sb_ver.add_argument("--out", type=Path, default=None)

    p_sb_base = sb_sub.add_parser(
        "capture-baselines",
        help="Capture sanitized Stand I baselines (before.json + manifest.json) for all 6 stand VPSes.",
    )
    p_sb_base.add_argument("--topology", type=Path, default=DEFAULT_TOPOLOGY_PATH)
    p_sb_base.add_argument("--eval-seed-key", type=Path, default=DEFAULT_EVAL_SEED_KEY_PATH)
    p_sb_base.add_argument("--known-hosts", type=Path, default=DEFAULT_KNOWN_HOSTS_PATH)
    p_sb_base.add_argument("--out-dir", type=Path, default=Path("runs/e08-stand"))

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

    if args.command == "recompute":
        summary = recompute_reproducible_summary(
            args.run_dir,
            gpu_hourly_rate_usd=args.gpu_rate,
            write=not args.no_write,
        )
        print(json.dumps(summary, ensure_ascii=False, indent=2))
        return 0

    if args.command == "compare":
        comp = compare_with_references(
            args.current_run_dir,
            previous_accepted=args.previous_accepted,
            baseline=args.baseline,
        )
        if args.output is not None:
            write_sanitized_json(args.output, comp)
        print(json.dumps(comp, ensure_ascii=False, indent=2))
        return 0

    if args.command == "localize":
        loc = localize_first_divergence(
            args.bundle_dir,
            session_id=args.session_id,
            run_id=args.run_id,
            call_id=args.call_id,
            expected_substrings=tuple(args.expected_substring),
            forbidden_substrings=tuple(args.forbidden_substring),
            scenario_code=args.scenario_code,
            tests_dir=args.tests_dir,
        )
        print(json.dumps(loc.to_dict(), ensure_ascii=False, indent=2))
        return 0

    if args.command == "replay":
        parsed_args = json.loads(args.args_json)
        rep_manifest = (
            json.loads(args.replay_manifest.read_text(encoding="utf-8"))
            if args.replay_manifest is not None
            else None
        )
        res = replay_handle_call_stand_free(
            args.bundle_dir,
            session_id=args.session_id,
            run_id=args.run_id,
            call_id=args.call_id,
            handle_name=args.handle,
            args=parsed_args,
            replay_manifest=rep_manifest,
        )
        print(json.dumps(res.to_dict(), ensure_ascii=False, indent=2))
        return 0 if res.ok else 1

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

    if args.command == "sandbox":
        if args.sandbox_command == "topology":
            topo = load_stand_topology(args.topology)
            print(json.dumps(topo.to_sanitized_dict(), ensure_ascii=False, indent=2))
            return 0
        if args.sandbox_command == "provision-plan":
            topo = load_stand_topology(args.topology)
            plan = render_stand_provision_plan(topo)
            print(json.dumps(plan, ensure_ascii=False, indent=2))
            return 0
        if args.sandbox_command == "render-provision":
            topo = load_stand_topology(args.topology)
            overlay = generate_wireguard_overlay(topo) if args.with_wireguard else None
            script = render_host_provision_script(args.host, topo, overlay=overlay)
            print(script, end="")
            return 0
        if args.sandbox_command == "init-sqlite":
            db_path, committed = build_stand_sqlite_copy(stand=args.stand, db_path=args.out)
            print(
                json.dumps(
                    {
                        "stand": args.stand,
                        "db_path": str(db_path),
                        "server_count": len(committed),
                        "servers": committed,
                    },
                    ensure_ascii=False,
                    indent=2,
                )
            )
            return 0
        if args.sandbox_command == "validate-history":
            lines = Path(args.jsonl_path).read_text(encoding="utf-8").splitlines()
            vrep = validate_jsonl_stream(
                lines,
                expected_v=args.expected_v,
                expected_src=args.expected_src,
            )
            print(
                json.dumps(
                    {
                        "ok": vrep.ok,
                        "total_lines": vrep.total_lines,
                        "valid_lines": vrep.valid_lines,
                        "invalid_lines": vrep.invalid_lines,
                        "coverage_lines": vrep.coverage_lines,
                        "data_lines": vrep.data_lines,
                        "errors_by_line": {str(k): list(v) for k, v in vrep.errors_by_line.items()},
                    },
                    ensure_ascii=False,
                    indent=2,
                )
            )
            return 0 if vrep.ok else 1
        if args.sandbox_command == "verify":
            topo = load_stand_topology(args.topology)
            rep = asyncio.run(
                verify_all_stand_hosts(
                    topo,
                    evalbot_key_path=args.evalbot_key,
                    eval_seed_key_path=args.eval_seed_key,
                    known_hosts=args.known_hosts,
                    expect_telegraf_on_m_hosts=bool(args.expect_telegraf_m),
                )
            )
            if args.out is not None:
                write_sanitized_json(args.out, rep)
            print(json.dumps(rep, ensure_ascii=False, indent=2))
            return 0 if rep.get("ok") else 1
        if args.sandbox_command == "capture-baselines":
            topo = load_stand_topology(args.topology)
            manifest = asyncio.run(
                capture_stand_baselines(
                    out_dir=args.out_dir,
                    topology=topo,
                    eval_seed_key_path=args.eval_seed_key,
                    known_hosts=args.known_hosts,
                )
            )
            print(json.dumps(manifest, ensure_ascii=False, indent=2))
            return 0

    parser.print_help()
    return 2


if __name__ == "__main__":
    sys.exit(main())
