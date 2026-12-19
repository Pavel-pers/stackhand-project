"""Unified Stackhand evaluation CLI (``stackhand-eval`` / ``python -m stackhand.eval.cli``).

Provides ONE unified command-line entry point across ``node-isolate``, ``e2e``, ``system``, and
``chain`` evaluations where baseline and experiment configurations differ strictly by flags.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path

from stackhand.eval.admission import (
    BASELINE_PLANNED_REPEATS,
    compute_baseline_admission_plan,
    run_live_f06_admission,
)
from stackhand.eval.baseline_cycle import (
    DEFAULT_JUDGE_WORKERS,
    DEFAULT_STAND_REPORTS_DIR,
    STAGE_EXECUTION_ORDER,
    BaselineCycleConfig,
    BaselineCycleOrchestrator,
    ExecutionStage,
    O06PreSendValidationError,
    StandExecutionConfig,
    build_baseline_cycle_plan,
    build_live_stand_reset_hook,
    check_pair_compatibility_for_low_mode,
    resolve_default_stand_report_path,
    resolve_holdout_cycle_inputs,
    validate_o06_pre_send_config,
    verify_candidate_provenance,
    verify_i10_long_context,
)
from stackhand.eval.chains_runner import (
    run_all_chains,
    run_memory_scenarios,
    run_new_handles_verification,
)
from stackhand.eval.history_gen import validate_jsonl_stream
from stackhand.eval.holdout import HOLDOUT_SPLIT_CANONICAL, normalize_eval_split
from stackhand.eval.inventory import verify_eval_tree
from stackhand.eval.judge import CodexJudgeClient, JudgeManifestConfig, run_judge_control_pair
from stackhand.eval.package import compute_denominators
from stackhand.eval.probe_host import write_sanitized_json
from stackhand.eval.release_gate import (
    build_adr008_evidence_package,
    evaluate_release_canary,
    extract_kt4_role_budgets,
    propose_section_82_experiments,
    record_author_decision,
)
from stackhand.eval.repeat_schedule import (
    DEFAULT_REPEAT_SCHEDULE,
    parse_promote_to_3x_args,
)
from stackhand.eval.replay import (
    localize_first_divergence,
    replay_handle_call_stand_free,
    replay_trace_strict,
)
from stackhand.eval.results import (
    DEFAULT_GPU_HOURLY_RATE_USD,
    compare_with_references,
    recompute_reproducible_summary,
)
from stackhand.eval.runner import (
    DEFAULT_ROLE_PROMPTS_DIR,
    EvalRunConfig,
    execute_eval_run,
    load_role_prompts,
    recompute_run_summary,
    resolve_handle_variant,
    resolve_prompt_candidate,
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
from stackhand.eval.system_suite import (
    list_system_variants,
    run_full_system_suite,
    run_system_variant,
    verify_model_shares_exclude_system_fixtures,
)
from stackhand.observability.replay_bundle import BundleRegistryAnchor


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
        default=DEFAULT_ROLE_PROMPTS_DIR,
        help="Production role prompt directory (default: stackhand/agents/prompts).",
    )
    p_run.add_argument(
        "--prompt-candidate",
        default=None,
        help="Named prompt candidate under <prompts-dir>/candidates/<name>/ (overrides STACKHAND_PROMPT_CANDIDATE).",
    )
    p_run.add_argument(
        "--handle-variant",
        default=None,
        help="Optional handle catalog variant label recorded in manifest.json (overrides STACKHAND_HANDLE_VARIANT).",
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

    p_replay_trace = sub.add_parser(
        "replay-trace",
        help="Strict full-task offline replay of one saved trace_id from a strict v2 O-04 bundle (O-04).",
    )
    p_replay_trace.add_argument(
        "--bundle-dir",
        type=Path,
        required=True,
        help="Path to strict v2 O-04 replay bundle directory.",
    )
    p_replay_trace.add_argument(
        "--trace-id",
        required=True,
        help="Target trace_id to verify and replay offline.",
    )
    p_replay_trace.add_argument(
        "--expected-inventory-sha256",
        default=None,
        help="Optional external BundleRegistryAnchor SHA-256 of bundle_inventory.json.",
    )
    p_replay_trace.add_argument(
        "--anchors-file",
        type=Path,
        default=None,
        help="Optional bundle_anchors.json path mapping bundle_id -> inventory_sha256.",
    )
    p_replay_trace.add_argument(
        "--runtime-manifest",
        type=Path,
        default=None,
        help="Optional runtime manifest.json for 12-axis compatibility verification.",
    )
    p_replay_trace.add_argument(
        "--allow-partial-dispatch-validations",
        action="store_true",
        help="Still run control replay when original model_dispatch_validations has missing rows (marks full_replay_verified=False).",
    )
    p_replay_trace.add_argument(
        "--json",
        action="store_true",
        help="Emit machine-readable JSON output.",
    )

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

    # 6. E11 Full System Suite, E13 7 Multi-Turn Chains & E15 Baseline Admission Gate
    p_sys = sub.add_parser(
        "system-suite",
        help="Run E11 system verification suite across all 40 applicable v0.5 system variants (F06-T01..T09, T12, T18).",
    )
    p_sys.add_argument("--tests-dir", type=Path, default=Path("tests"), help="Tests directory (default: tests).")
    p_sys.add_argument("--work-dir", type=Path, default=None, help="Optional scratch directory for SQLite/exports.")
    p_sys.add_argument("--test-id", action="append", default=[], help="Optional system test_id filter (repeatable).")
    p_sys.add_argument("--variant", action="append", default=[], help="Optional variant filter (repeatable).")
    p_sys.add_argument("--output", type=Path, default=None, help="Optional sanitized JSON output path.")

    p_ch = sub.add_parser(
        "chains",
        help="Run E13 all 7 §7.4 multi-turn chains (8 variants + decline branch), optional F06-T17 & F06-T19.",
    )
    p_ch.add_argument("--tests-dir", type=Path, default=Path("tests"), help="Tests directory (default: tests).")
    p_ch.add_argument(
        "--prompts-dir",
        type=Path,
        default=DEFAULT_ROLE_PROMPTS_DIR,
        help="Role prompts directory (default: stackhand/agents/prompts).",
    )
    p_ch.add_argument(
        "--prompt-candidate",
        default=None,
        help="Named prompt candidate under <prompts-dir>/candidates/<name>/ (overrides STACKHAND_PROMPT_CANDIDATE).",
    )
    p_ch.add_argument("--work-dir", type=Path, default=None, help="Optional scratch directory for SQLite/exports.")
    p_ch.add_argument("--with-memory", action="store_true", help="Also execute F06-T17 memory verification scenarios.")
    p_ch.add_argument("--with-new-handles", action="store_true", help="Also execute F06-T19 3 new handles & 12 H12 cards.")
    p_ch.add_argument("--output", type=Path, default=None, help="Optional sanitized JSON output path.")

    p_adm = sub.add_parser(
        "admit",
        help="Run E15 baseline admission gate (E11 + E13 + F06-T17/T19/T20/T21 + optional live Ollama/SSH/Codex).",
    )
    p_adm.add_argument(
        "--output-dir",
        type=Path,
        default=Path("runs/e-f06-admission"),
        help="Output directory for manifest, observations, summary, admission-report & judge-spot-check.md.",
    )
    p_adm.add_argument("--tests-dir", type=Path, default=Path("tests"), help="Tests directory (default: tests).")
    p_adm.add_argument(
        "--prompts-dir",
        type=Path,
        default=DEFAULT_ROLE_PROMPTS_DIR,
        help="Role prompts directory (default: stackhand/agents/prompts).",
    )
    p_adm.add_argument(
        "--plan-only",
        action="store_true",
        help="Compute F06-T20/T21 baseline admission plan & planned 5-repeat denominators without running E11/E13.",
    )
    p_adm.add_argument(
        "--repeats",
        type=int,
        default=BASELINE_PLANNED_REPEATS,
        help=f"Planned baseline repeats for --plan-only (default: {BASELINE_PLANNED_REPEATS}).",
    )
    p_adm.add_argument(
        "--live-ollama",
        action=argparse.BooleanOptionalAction,
        default=False,
        help="Enable live L40 Ollama verification slice (default: disabled).",
    )
    p_adm.add_argument(
        "--live-ssh",
        action=argparse.BooleanOptionalAction,
        default=False,
        help="Enable live read-only stand SSH probes (never touches clean-probe; default: disabled).",
    )
    p_adm.add_argument(
        "--codex-judge",
        action=argparse.BooleanOptionalAction,
        default=False,
        help="Enable live local Codex CLI judge spot-check verdicts (default: disabled).",
    )
    p_adm.add_argument("--ollama-url", default="http://127.0.0.1:11434", help="Local Ollama base URL.")
    p_adm.add_argument("--codex-bin", default="codex", help="Local codex CLI binary path.")
    p_adm.add_argument("--topology", type=Path, default=DEFAULT_TOPOLOGY_PATH)
    p_adm.add_argument("--evalbot-key", type=Path, default=DEFAULT_EVALBOT_KEY_PATH)
    p_adm.add_argument("--known-hosts", type=Path, default=DEFAULT_KNOWN_HOSTS_PATH)

    # 7. E17 Staged Baseline Cycle Orchestrator & Pre-Run Provenance/I10 Gate
    p_base = sub.add_parser(
        "baseline",
        help="Run or plan staged, crash-safe E17 baseline cycle with decoupled --phase infer|judge|all and --resume.",
    )
    p_base.add_argument("--candidate", default="qwen38-27b", help="Pinned candidate profile ID (default: qwen38-27b).")
    p_base.add_argument("--verify-pair", default=None, help="Optional second candidate ID for F07-T01 pair gate.")
    p_base.add_argument("--run-id", default=None, help="Explicit run ID under runs/<id>/.")
    p_base.add_argument("--runs-dir", type=Path, default=Path("runs"), help="Runs directory (default: runs).")
    p_base.add_argument("--tests-dir", type=Path, default=Path("tests"), help="Tests directory (default: tests).")
    p_base.add_argument(
        "--split",
        choices=("main", "closed_holdout", "holdout"),
        default="main",
        help="Evaluation dataset split: 'main' (open v0.5) or 'closed_holdout' (alias: 'holdout').",
    )
    p_base.add_argument(
        "--holdout-tests-dir",
        type=Path,
        default=None,
        help="Holdout dataset directory when --split closed_holdout|holdout is active (default: tests_holdout).",
    )
    p_base.add_argument(
        "--prompts-dir",
        type=Path,
        default=DEFAULT_ROLE_PROMPTS_DIR,
        help="Production role prompts directory (default: stackhand/agents/prompts).",
    )
    p_base.add_argument(
        "--prompt-candidate",
        default=None,
        help="Named prompt candidate under <prompts-dir>/candidates/<name>/ (overrides STACKHAND_PROMPT_CANDIDATE).",
    )
    p_base.add_argument(
        "--handle-variant",
        default=None,
        help="Optional handle catalog variant label recorded in manifest.json (overrides STACKHAND_HANDLE_VARIANT).",
    )
    p_base.add_argument(
        "--screening-slice",
        nargs="?",
        const="all",
        default=None,
        choices=("all", "axis1", "axis2", "axis3"),
        help="Select canonical 20-leaf / 24-variant E-F08 screening slice ('all', 'axis1', 'axis2', or 'axis3').",
    )
    p_base.add_argument("--stand-reports-dir", type=Path, default=DEFAULT_STAND_REPORTS_DIR)
    p_base.add_argument("--stand-report", type=Path, default=None, help="Optional explicit stand report JSON path.")
    p_base.add_argument(
        "--repeat-schedule",
        choices=("5x", "3-2-1"),
        default=None,
        help="Canonical RD-007 repeat schedule: '5x' (default, 1075 runs) or '3-2-1' (489 runs).",
    )
    p_base.add_argument(
        "--o06-leader-only",
        action="store_true",
        help="Enforce strict O-06 leader-only (qwen38-27b) & explicit 3-2-1 pre-send guards (rejects --verify-pair and default 5x fallback).",
    )
    p_base.add_argument(
        "--custom-repeat-registry",
        type=Path,
        default=None,
        help="Optional YAML path for a versioned closed/holdout repeats_by_test_id registry (strict YAML).",
    )
    p_base.add_argument(
        "--registry-version",
        default=None,
        help="Optional explicit version string for --custom-repeat-registry.",
    )
    p_base.add_argument(
        "--promote-to-3x",
        action="append",
        default=[],
        help="Pre-start promotion of 1x/2x test_id(s) to 3x in '3-2-1' mode (comma-separated or repeated flag).",
    )
    p_base.add_argument(
        "--planned-repeats",
        type=int,
        default=None,
        help="Planned uniform repeats for '5x' mode (default: 5; '3-2-1' uses schedule max 3).",
    )
    p_base.add_argument(
        "--repeats",
        type=int,
        default=None,
        help="Execute/plan repeats 1..N (default: all scheduled repeats for --plan-only or 3-2-1; 1 for 5x execution).",
    )
    p_base.add_argument("--repeat-list", default=None, help="Explicit comma-separated repeat list (e.g. 2,3).")
    p_base.add_argument("--phase", choices=("infer", "judge", "all"), default="all")
    p_base.add_argument("--resume", action="store_true", help="Resume existing run verifying manifest compatibility.")
    p_base.add_argument("--judge-workers", type=int, default=DEFAULT_JUDGE_WORKERS)
    p_base.add_argument("--codex-bin", default="codex")
    p_base.add_argument("--gpu-rate", type=float, default=DEFAULT_GPU_HOURLY_RATE_USD)
    p_base.add_argument(
        "--ollama-url",
        default="http://127.0.0.1:11434",
        help="Local Ollama API base URL (default: http://127.0.0.1:11434).",
    )
    p_base.add_argument(
        "--gpu-ssh-target",
        default=None,
        help="Optional SSH target for Group I HardwareGpuSampler.for_ssh (e.g. ubuntu@62.169.158.50).",
    )
    p_base.add_argument(
        "--gpu-ssh-key",
        type=Path,
        default=None,
        help="Optional SSH private key path for HardwareGpuSampler.for_ssh.",
    )
    p_base.add_argument(
        "--gpu-interval-ms",
        type=int,
        default=100,
        help="GPU sampling interval in ms for HardwareGpuSampler (default: 100).",
    )
    p_base.add_argument("--topology", type=Path, default=DEFAULT_TOPOLOGY_PATH)
    p_base.add_argument("--evalbot-key", type=Path, default=DEFAULT_EVALBOT_KEY_PATH)
    p_base.add_argument("--eval-seed-key", type=Path, default=DEFAULT_EVAL_SEED_KEY_PATH)
    p_base.add_argument("--known-hosts", type=Path, default=DEFAULT_KNOWN_HOSTS_PATH)
    p_base.add_argument(
        "--phoenix-url",
        default=None,
        help="Optional Arize Phoenix OTLP HTTP endpoint for eval trace correlation.",
    )
    p_base.add_argument(
        "--stand-mode",
        choices=("live", "virtual"),
        default="live",
        help="Execution backend for stand hosts: live (6 VPSes) or virtual (offline sandbox).",
    )
    p_base.add_argument(
        "--stages",
        default=None,
        help="Optional comma-separated stages subset (canonical order: add_server_e2e,working_e2e,node_isolate,chains).",
    )
    p_base.add_argument(
        "--context-gate",
        choices=("real", "permissive"),
        default="real",
        help="Context budget gate mode: real (Group I ContextBudgetGate) or permissive.",
    )
    p_base.add_argument(
        "--infer-concurrency",
        type=int,
        default=1,
        help="Concurrent read-only SSH e2e items while strictly serializing L40 GPU via shared mutex (default: 1).",
    )
    p_base.add_argument(
        "--step-timeout",
        type=float,
        default=900.0,
        help="Per-step wall timeout in seconds for e2e/chain wait points (default: 900.0).",
    )
    p_base.add_argument(
        "--stratified-order",
        action="store_true",
        help="Execute Root-approved stratified order: Priority 1 add slice -> working_e2e -> chains -> node_isolate -> remaining add_server_e2e.",
    )
    p_base.add_argument(
        "--skip-p5",
        action="store_true",
        help="With --stratified-order, stop cleanly after Priority 4 (node_isolate) without running Priority 5 remaining add_server_e2e.",
    )
    p_base.add_argument(
        "--option1-order",
        action="store_true",
        help="Root-approved Option 1 order: P1 (6 add) -> P2 (26 working_e2e) -> P4 (155 whole-leaf metric round-robin node_isolate) -> P3 (8 chains).",
    )
    p_base.add_argument(
        "--p4-first",
        action="store_true",
        help="Execute whole-leaf metric round-robin P4 (node_isolate) first, then P2 (working_e2e), P3 (chains), P1 (add_server_e2e).",
    )
    p_base.add_argument(
        "--priority-test-ids",
        default=None,
        help="Optional comma-separated test_id list to execute in exact order while keeping full 215-variant manifest intact.",
    )
    p_base.add_argument(
        "--deadline-utc",
        default=None,
        help="Optional hard UTC ISO-8601 cutoff (e.g. 2026-12-10T14:15:00Z); stops cleanly on checkpoint.",
    )
    p_base.add_argument("--stage", action="append", choices=STAGE_EXECUTION_ORDER, default=[])
    p_base.add_argument("--test-id", action="append", default=[])
    p_base.add_argument("--canary", action="store_true", help="Mark cycle as dedicated release canary.")
    p_base.add_argument(
        "--plan-only",
        action="store_true",
        help="Verify F07-T01 provenance + F07-T02 I10 and output deterministic Program-Minimum plan offline.",
    )

    # 8. E18 + I12 Joint ADR 008 Evidence Package
    p_adr = sub.add_parser(
        "adr008",
        help="Build joint E17/I12 ADR 008 evidence package (and optionally record author decision & rollback pointers).",
    )
    p_adr.add_argument("cycle_a", type=Path, help="First baseline cycle runs/<id>/ directory.")
    p_adr.add_argument("cycle_b", type=Path, nargs="?", default=None, help="Optional second baseline cycle directory.")
    p_adr.add_argument("--stand-report-a", type=Path, default=None)
    p_adr.add_argument("--stand-report-b", type=Path, default=None)
    p_adr.add_argument("--gpu-rate", type=float, default=DEFAULT_GPU_HOURLY_RATE_USD)
    p_adr.add_argument("--output-dir", type=Path, default=None, help="Write adr008-evidence.{json,md} here.")
    p_adr.add_argument("--record-decision", choices=("accepted", "rejected", "rollback"), default=None)
    p_adr.add_argument("--chosen-model", default=None)
    p_adr.add_argument("--chosen-run-id", default=None)
    p_adr.add_argument("--rationale", default=None)
    p_adr.add_argument("--decided-by", default=None)

    # 9. E18 Release Canary Gate
    p_can = sub.add_parser(
        "canary",
        help="Evaluate release canary summary, clean/residual install-failure gate, spot-check & Package-E self-check.",
    )
    p_can.add_argument("canary_run_dir", type=Path, help="Dedicated runs/<canary_id>/ directory.")
    p_can.add_argument("--tests-dir", type=Path, default=Path("tests"))
    p_can.add_argument("--clean-audit-json", type=Path, default=None)
    p_can.add_argument("--residual-audit-json", type=Path, default=None)
    p_can.add_argument("--use-group-h-inventory", action="store_true")
    p_can.add_argument("--previous-accepted", type=Path, default=None)
    p_can.add_argument("--baseline", type=Path, default=None)
    p_can.add_argument(
        "--holdout-run-dir",
        type=Path,
        default=None,
        help="Optional closed-holdout run directory for closed_split_status verification.",
    )
    p_can.add_argument("--no-write", action="store_true")

    # 10. KT-4 Per-Role Input Lengths & Token Budgets
    p_kt4 = sub.add_parser(
        "kt4-budgets",
        help="Extract KT-4 per-role actual input lengths & token budgets linked to runs/events (zero pilot data).",
    )
    p_kt4.add_argument("sources", nargs="+", type=Path, help="One or more runs/<id>/ dirs or observations.jsonl files.")
    p_kt4.add_argument("--output-dir", type=Path, default=None, help="Write kt4-budgets.{json,md} here.")

    # 11. §8.2 Next-Experiment Proposals
    p_exp = sub.add_parser(
        "next-experiment",
        help="Generate single-factor §8.2 next-experiment proposals from observed violations / unmet §3.1 goals.",
    )
    p_exp.add_argument("source_json", type=Path, help="Path to summary.json or adr008-evidence.json.")
    p_exp.add_argument("--companion-json", type=Path, default=None, help="Optional second candidate summary.json.")
    p_exp.add_argument("--catalog-overflow", action="store_true")
    p_exp.add_argument("--output-dir", type=Path, default=None, help="Write next-experiment.{json,md} here.")

    return parser


def build_config_from_args(args: argparse.Namespace) -> EvalRunConfig:
    """Construct unified ``EvalRunConfig`` from parsed CLI arguments."""
    return EvalRunConfig(
        tests_dir=args.tests_dir,
        runs_dir=args.runs_dir,
        eval_docs_dir=args.eval_docs_dir,
        prompts_dir=args.prompts_dir,
        prompt_candidate=getattr(args, "prompt_candidate", None),
        handle_variant=getattr(args, "handle_variant", None),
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

    if args.command == "replay-trace":
        rt_manifest = (
            json.loads(args.runtime_manifest.read_text(encoding="utf-8"))
            if args.runtime_manifest is not None
            else None
        )
        anchor_obj: BundleRegistryAnchor | None = None
        if args.anchors_file is not None:
            raw_anc = json.loads(args.anchors_file.read_text(encoding="utf-8"))
            anchors_map: dict[str, str] = {}
            if isinstance(raw_anc, Mapping):
                has_structured = isinstance(raw_anc.get("anchors"), Mapping) or isinstance(
                    raw_anc.get("entries"), list
                )
                if has_structured:
                    raw_dict_anchors = raw_anc.get("anchors")
                    if isinstance(raw_dict_anchors, Mapping):
                        for k, v in raw_dict_anchors.items():
                            if isinstance(k, str) and k.strip() and isinstance(v, str) and v.strip():
                                anchors_map[k.strip()] = v.strip()
                    raw_entries = raw_anc.get("entries")
                    if isinstance(raw_entries, list):
                        for entry in raw_entries:
                            if not isinstance(entry, Mapping):
                                continue
                            sha = entry.get("inventory_sha256")
                            if not isinstance(sha, str) or not sha.strip():
                                continue
                            sha_clean = sha.strip()
                            for id_field in ("bundle_id", "inventory_bundle_id"):
                                bid = entry.get(id_field)
                                if isinstance(bid, str) and bid.strip():
                                    anchors_map[bid.strip()] = sha_clean
                            raw_tids = entry.get("trace_ids")
                            if isinstance(raw_tids, list):
                                for tid_v in raw_tids:
                                    if isinstance(tid_v, str) and tid_v.strip():
                                        anchors_map[tid_v.strip()] = sha_clean
                else:
                    for k, v in raw_anc.items():
                        if isinstance(k, str) and k.strip() and isinstance(v, str) and v.strip():
                            anchors_map[k.strip()] = v.strip()
            anchor_obj = BundleRegistryAnchor(anchors_map)
        report = replay_trace_strict(
            args.bundle_dir,
            trace_id=args.trace_id,
            expected_inventory_sha256=args.expected_inventory_sha256,
            registry_anchor=anchor_obj,
            runtime_manifest=rt_manifest,
            allow_partial_dispatch_validations=bool(args.allow_partial_dispatch_validations),
        )
        print(json.dumps(report.to_dict(), ensure_ascii=False, indent=2))
        return 0 if report.status == "matched" else 1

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

    if args.command == "system-suite":
        if args.test_id or args.variant:
            specs = list_system_variants(args.tests_dir)
            if args.test_id:
                wanted_ids = set(args.test_id)
                specs = [s for s in specs if s.test_id in wanted_ids]
            if args.variant:
                wanted_vars = set(args.variant)
                specs = [s for s in specs if s.variant in wanted_vars]

            async def _run_subset() -> dict[str, object]:
                results = []
                for idx, sp in enumerate(specs, start=1):
                    sub_dir = (args.work_dir / f"s{idx:02d}") if args.work_dir is not None else None
                    results.append(await run_system_variant(sp, work_dir=sub_dir))
                return {
                    "subset": True,
                    "executed": len(results),
                    "passed": sum(1 for r in results if r.status == "pass"),
                    "failed": sum(1 for r in results if r.status == "fail"),
                    "incomplete": sum(1 for r in results if r.status == "incomplete"),
                    "results": [
                        {
                            "test_id": r.test_id,
                            "variant": r.variant,
                            "acceptance_id": r.acceptance_id,
                            "status": r.status,
                            "reason": r.reason,
                            "details": r.details,
                        }
                        for r in results
                    ],
                }

            payload = asyncio.run(_run_subset())
            if args.output is not None:
                write_sanitized_json(args.output, payload)
            print(json.dumps(payload, ensure_ascii=False, indent=2))
            return 0 if payload["failed"] == 0 and payload["incomplete"] == 0 else 1

        report = asyncio.run(run_full_system_suite(args.tests_dir, work_dir=args.work_dir))
        payload = {
            **report.to_dict(),
            "fixture_exclusion": verify_model_shares_exclude_system_fixtures(report),
        }
        if args.output is not None:
            write_sanitized_json(args.output, payload)
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0 if (not report.release_blocked and not report.release_incomplete) else 1

    if args.command == "chains":
        async def _run_chains_cmd() -> dict[str, object]:
            crep = await run_all_chains(args.tests_dir, work_dir=args.work_dir)
            out: dict[str, object] = {"chains": crep.to_dict()}
            all_ok = crep.failed == 0 and crep.incomplete == 0 and bool(crep.decline_branch_result.get("passed"))
            if args.with_memory:
                mrep = await run_memory_scenarios(
                    args.tests_dir,
                    prompts_dir=args.prompts_dir,
                    prompt_candidate=args.prompt_candidate,
                    work_dir=(args.work_dir / "t17") if args.work_dir is not None else None,
                )
                out["memory_t17"] = mrep.to_dict()
                all_ok = all_ok and mrep.all_passed
            if args.with_new_handles:
                nrep = await run_new_handles_verification(
                    args.tests_dir,
                    prompts_dir=args.prompts_dir,
                    prompt_candidate=args.prompt_candidate,
                    work_dir=(args.work_dir / "t19") if args.work_dir is not None else None,
                )
                out["new_handles_t19"] = nrep.to_dict()
                all_ok = all_ok and nrep.all_passed
            out["all_passed"] = all_ok
            return out

        payload = asyncio.run(_run_chains_cmd())
        if args.output is not None:
            write_sanitized_json(args.output, payload)
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0 if payload["all_passed"] else 1

    if args.command == "admit":
        if args.plan_only:
            plan = compute_baseline_admission_plan(args.tests_dir, repeats=int(args.repeats))
            payload = plan.to_dict()
            print(json.dumps(payload, ensure_ascii=False, indent=2))
            return 0 if plan.srv_1c_portioning.get("portioning_ok") else 1

        res = asyncio.run(
            run_live_f06_admission(
                output_dir=args.output_dir,
                tests_dir=args.tests_dir,
                prompts_dir=args.prompts_dir,
                topology_path=args.topology,
                evalbot_key_path=args.evalbot_key,
                known_hosts_path=args.known_hosts,
                ollama_url=str(args.ollama_url),
                codex_bin=str(args.codex_bin),
                use_live_ollama=bool(args.live_ollama),
                use_live_ssh=bool(args.live_ssh),
                use_codex_judge=bool(args.codex_judge),
            )
        )
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0 if res.get("admitted") else 1

    if args.command == "baseline":
        repeat_schedule_explicit = args.repeat_schedule is not None
        repeat_schedule = args.repeat_schedule if repeat_schedule_explicit else DEFAULT_REPEAT_SCHEDULE
        promoted_to_3x = parse_promote_to_3x_args(args.promote_to_3x)
        eff_planned_repeats = (
            int(args.planned_repeats)
            if args.planned_repeats is not None
            else (3 if repeat_schedule == "3-2-1" else BASELINE_PLANNED_REPEATS)
        )
        if args.repeat_list:
            rep_tuple: tuple[int, ...] | None = tuple(
                int(tok.strip()) for tok in str(args.repeat_list).split(",") if tok.strip()
            )
        elif args.repeats is not None:
            rep_tuple = tuple(range(1, int(args.repeats) + 1))
        elif args.plan_only or args.o06_leader_only:
            rep_tuple = None
        else:
            rep_tuple = (1, 2, 3) if repeat_schedule == "3-2-1" else (1,)

        if args.o06_leader_only:
            try:
                validate_o06_pre_send_config(
                    candidate_profile=str(args.candidate),
                    repeat_schedule=args.repeat_schedule,
                    repeat_schedule_explicit=repeat_schedule_explicit,
                    verify_pair=args.verify_pair,
                    repeat_list=rep_tuple,
                    is_resume=bool(args.resume),
                )
            except O06PreSendValidationError as exc:
                print(
                    json.dumps(
                        {"ok": False, "error": "o06_pre_send_guard_rejected", "detail": str(exc)},
                        ensure_ascii=False,
                        indent=2,
                    ),
                    file=sys.stderr,
                )
                return 2

        try:
            (
                resolved_split,
                eff_tests_dir,
                eff_custom_registry,
                eff_registry_version,
                holdout_contam_report,
            ) = resolve_holdout_cycle_inputs(
                split=args.split,
                tests_dir=args.tests_dir,
                holdout_tests_dir=args.holdout_tests_dir,
                open_tests_dir=args.tests_dir if normalize_eval_split(args.split) == HOLDOUT_SPLIT_CANONICAL else Path("tests"),
                custom_repeats_by_test_id=args.custom_repeat_registry,
                registry_version=args.registry_version,
            )
        except O06PreSendValidationError as exc:
            print(
                json.dumps(
                    {"ok": False, "error": "holdout_decontamination_rejected", "detail": str(exc)},
                    ensure_ascii=False,
                    indent=2,
                ),
                file=sys.stderr,
            )
            return 2

        selected_stages: list[ExecutionStage] = []
        if args.stages:
            for tok in str(args.stages).split(","):
                cleaned = tok.strip()
                if not cleaned:
                    continue
                if cleaned not in STAGE_EXECUTION_ORDER:
                    parser.error(
                        f"Invalid stage {cleaned!r} in --stages; expected subset of {','.join(STAGE_EXECUTION_ORDER)}"
                    )
                if cleaned not in selected_stages:
                    selected_stages.append(cleaned)  # type: ignore[arg-type]
        for st in args.stage:
            if st not in selected_stages:
                selected_stages.append(st)
        stages_tuple: tuple[ExecutionStage, ...] | None = (
            tuple(s for s in STAGE_EXECUTION_ORDER if s in selected_stages)
            if selected_stages
            else None
        )

        if args.plan_only:
            resolved_prompt_cand = resolve_prompt_candidate(args.prompt_candidate)
            resolved_handle_var = resolve_handle_variant(args.handle_variant)
            _, raw_prompt_hashes = load_role_prompts(
                args.prompts_dir,
                prompt_candidate=resolved_prompt_cand,
            )
            norm_prompt_hashes = dict(
                sorted(
                    (("local_agent" if k == "local" else str(k)), str(v))
                    for k, v in raw_prompt_hashes.items()
                )
            )
            sr_path = (
                args.stand_report
                if args.stand_report is not None
                else resolve_default_stand_report_path(
                    args.candidate, stand_reports_dir=args.stand_reports_dir
                )
            )
            prov = verify_candidate_provenance(
                args.candidate,
                stand_report=sr_path,
                stand_reports_dir=args.stand_reports_dir,
            )
            i10 = verify_i10_long_context(sr_path, candidate_id=prov.candidate_id)
            plan = build_baseline_cycle_plan(
                eff_tests_dir,
                planned_repeats=eff_planned_repeats,
                repeat_list=rep_tuple,
                repeat_schedule=repeat_schedule,
                promoted_to_3x=promoted_to_3x,
                custom_repeats_by_test_id=eff_custom_registry,
                registry_version=eff_registry_version,
                stages=stages_tuple,
                test_ids=tuple(args.test_id) if args.test_id else None,
                screening_slice=args.screening_slice,
                include_chains=(resolved_split != HOLDOUT_SPLIT_CANONICAL),
            )
            plan_dict = plan.to_dict()
            out: dict[str, object] = {
                "prompt_candidate": resolved_prompt_cand,
                "role_prompt_hashes": norm_prompt_hashes,
                "prompt_hashes": dict(norm_prompt_hashes),
                "repeat_schedule": plan_dict["repeat_schedule"],
                "repeat_schedule_version": plan_dict["repeat_schedule_version"],
                "repeat_schedule_hash": plan_dict["repeat_schedule_hash"],
                "promoted_to_3x": plan_dict["promoted_to_3x"],
                "repeats_by_test_id": plan_dict["repeats_by_test_id"],
                "planned_runs_by_repeat": plan_dict["planned_runs_by_repeat"],
                "planned_units_total": plan_dict["planned_units_total"],
                "provenance_gate": prov.to_dict(),
                "i10_verification": i10.to_dict(),
                "plan": plan_dict,
            }
            if resolved_split == HOLDOUT_SPLIT_CANONICAL:
                out["split"] = HOLDOUT_SPLIT_CANONICAL
                out["dataset_split"] = HOLDOUT_SPLIT_CANONICAL
                out["holdout_registry_version"] = eff_registry_version or plan_dict["repeat_schedule_version"]
                if holdout_contam_report is not None:
                    out["holdout_contamination_report"] = holdout_contam_report.to_dict()
                plan_run_id = str(args.run_id or f"holdout-plan-{args.candidate}")
                plan_cfg = BaselineCycleConfig(
                    run_id=plan_run_id,
                    candidate_profile=str(args.candidate),
                    runs_dir=args.runs_dir,
                    tests_dir=args.tests_dir,
                    split=resolved_split,
                    holdout_tests_dir=eff_tests_dir,
                    open_tests_dir=args.tests_dir,
                    prompts_dir=args.prompts_dir,
                    prompt_candidate=args.prompt_candidate,
                    handle_variant=args.handle_variant,
                    stand_reports_dir=args.stand_reports_dir,
                    stand_report_path=sr_path,
                    planned_repeats=eff_planned_repeats,
                    repeat_list=rep_tuple,
                    repeat_schedule=repeat_schedule,
                    repeat_schedule_explicit=repeat_schedule_explicit,
                    promoted_to_3x=promoted_to_3x,
                    custom_repeats_by_test_id=eff_custom_registry,
                    registry_version=eff_registry_version,
                    o06_leader_only=bool(args.o06_leader_only),
                    require_compatible_low_mode=False,
                )
                plan_orch = BaselineCycleOrchestrator(plan_cfg)
                profile_obj, _, _, build_id_obj = plan_orch._build_identity_and_gates()
                plan_manifest = plan_orch._build_manifest_payload(
                    plan_full=plan,
                    plan_stage=plan,
                    profile=profile_obj,
                    prov=prov,
                    i10=i10,
                    build_id=build_id_obj,
                    prompt_hashes=norm_prompt_hashes,
                    judge_cfg=JudgeManifestConfig(codex_cli_version=None),
                    coverage={
                        "executed_repeats": [],
                        "coverage_status": "partial",
                        "planned_units_total": plan_dict["planned_units_total"],
                        "scheduled_completed_units": 0,
                        "pending_judge_units": 0,
                    },
                    prompt_candidate=resolved_prompt_cand,
                    handle_variant=resolved_handle_var,
                    resolved_split=resolved_split,
                    holdout_registry_version=eff_registry_version,
                    holdout_contamination_report=holdout_contam_report,
                )
                out["manifest"] = plan_manifest
                if args.run_id is not None:
                    plan_run_dir = args.runs_dir / plan_run_id
                    plan_run_dir.mkdir(parents=True, exist_ok=True)
                    mpath = plan_run_dir / "manifest.json"
                    write_sanitized_json(mpath, plan_manifest)
                    out["manifest_path"] = str(mpath)
            if resolved_handle_var is not None:
                out["handle_variant"] = resolved_handle_var
            if plan.slice_name is not None:
                out["slice_name"] = plan.slice_name
                out["coverage_status"] = "partial"
            pair_ok = prov.compatible_for_low_mode
            if args.verify_pair:
                prov_b = verify_candidate_provenance(
                    args.verify_pair,
                    stand_reports_dir=args.stand_reports_dir,
                )
                pair_verdict = check_pair_compatibility_for_low_mode(prov, prov_b)
                out["pair_compatibility"] = pair_verdict.to_dict()
                pair_ok = pair_verdict.comparable_in_low_mode
            print(json.dumps(out, ensure_ascii=False, indent=2))
            return 0 if pair_ok else 1

        run_id = str(args.run_id or f"baseline-{args.candidate}")
        stand_cfg = StandExecutionConfig(
            stand_mode=args.stand_mode,
            ollama_url=str(args.ollama_url),
            topology_path=args.topology,
            evalbot_key_path=args.evalbot_key,
            eval_seed_key_path=args.eval_seed_key,
            known_hosts_path=args.known_hosts,
            phoenix_url=args.phoenix_url,
            context_gate_mode=args.context_gate,
            gpu_ssh_target=args.gpu_ssh_target,
            gpu_ssh_key=args.gpu_ssh_key,
            gpu_interval_ms=int(args.gpu_interval_ms),
            step_timeout_s=float(args.step_timeout),
            infer_concurrency=max(1, int(args.infer_concurrency)),
            work_root=args.runs_dir / run_id / "sandbox_work",
            prompt_candidate=args.prompt_candidate,
            handle_variant=args.handle_variant,
        )
        cfg = BaselineCycleConfig(
            run_id=run_id,
            candidate_profile=str(args.candidate),
            runs_dir=args.runs_dir,
            tests_dir=args.tests_dir,
            split=resolved_split,
            holdout_tests_dir=args.holdout_tests_dir,
            open_tests_dir=args.tests_dir if resolved_split == HOLDOUT_SPLIT_CANONICAL else Path("tests"),
            prompts_dir=args.prompts_dir,
            prompt_candidate=args.prompt_candidate,
            handle_variant=args.handle_variant,
            screening_slice=args.screening_slice,
            stand_reports_dir=args.stand_reports_dir,
            stand_report_path=args.stand_report,
            planned_repeats=eff_planned_repeats,
            repeat_list=rep_tuple,
            repeat_schedule=repeat_schedule,
            repeat_schedule_explicit=repeat_schedule_explicit,
            promoted_to_3x=promoted_to_3x,
            custom_repeats_by_test_id=args.custom_repeat_registry,
            registry_version=args.registry_version,
            o06_leader_only=bool(args.o06_leader_only),
            verify_pair=args.verify_pair,
            phase=args.phase,
            resume=bool(args.resume),
            judge_workers=int(args.judge_workers),
            gpu_hourly_rate_usd=float(args.gpu_rate),
            ollama_url=str(args.ollama_url),
            codex_bin=str(args.codex_bin),
            stages=stages_tuple,
            test_ids=tuple(args.test_id),
            is_canary=bool(args.canary),
            stratified_order=bool(args.stratified_order),
            option1_order=bool(args.option1_order),
            p4_first_order=bool(args.p4_first),
            priority_test_ids=tuple(
                tok.strip() for tok in str(args.priority_test_ids).split(",") if tok.strip()
            )
            if args.priority_test_ids
            else (),
            skip_stratified_p5=bool(args.skip_p5),
            deadline_utc=args.deadline_utc,
            stand_config=stand_cfg,
        )
        orch = BaselineCycleOrchestrator(
            cfg,
            stand_reset_hook=(
                build_live_stand_reset_hook(stand_cfg)
                if stand_cfg.stand_mode == "live" and args.phase in ("infer", "all")
                else None
            ),
        )
        res = orch.run()
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0

    if args.command == "adr008":
        pkg = build_adr008_evidence_package(
            args.cycle_a,
            args.cycle_b,
            stand_report_a=args.stand_report_a,
            stand_report_b=args.stand_report_b,
            hourly_rate_usd=float(args.gpu_rate),
            output_dir=args.output_dir,
        )
        if args.record_decision is not None:
            pkg = record_author_decision(
                pkg,
                decision_status=args.record_decision,
                chosen_model=args.chosen_model,
                chosen_run_id=args.chosen_run_id,
                rationale=str(args.rationale or ""),
                decided_by=str(args.decided_by or ""),
                write_path=(args.output_dir / "adr008-evidence.json") if args.output_dir else None,
            )
        print(json.dumps(pkg, ensure_ascii=False, indent=2))
        return 0

    if args.command == "canary":
        clean_audit = (
            json.loads(args.clean_audit_json.read_text(encoding="utf-8"))
            if args.clean_audit_json is not None
            else None
        )
        residual_audit = (
            json.loads(args.residual_audit_json.read_text(encoding="utf-8"))
            if args.residual_audit_json is not None
            else None
        )
        res = evaluate_release_canary(
            args.canary_run_dir,
            tests_dir=args.tests_dir,
            clean_install_audit=clean_audit,
            residual_install_audit=residual_audit,
            use_default_group_h_inventory=bool(args.use_group_h_inventory),
            previous_accepted_dir=args.previous_accepted,
            baseline_dir=args.baseline,
            holdout_run_dir=args.holdout_run_dir,
            write_summary=not args.no_write,
        )
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0 if (not res.get("release_blocked") and not res.get("canary_incomplete")) else 1

    if args.command == "kt4-budgets":
        report = extract_kt4_role_budgets(args.sources, output_dir=args.output_dir)
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0

    if args.command == "next-experiment":
        src_doc = json.loads(args.source_json.read_text(encoding="utf-8"))
        comp_doc = (
            json.loads(args.companion_json.read_text(encoding="utf-8"))
            if args.companion_json is not None
            else None
        )
        report = propose_section_82_experiments(
            src_doc,
            companion_summary=comp_doc,
            catalog_overflow_observed=bool(args.catalog_overflow),
            output_dir=args.output_dir,
        )
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0

    parser.print_help()
    return 2


if __name__ == "__main__":
    sys.exit(main())
