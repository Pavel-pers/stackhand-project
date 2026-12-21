"""CLI entrypoint for ``python -m stackhand.inference.baseline`` (Subsystem F)."""

from __future__ import annotations

import argparse
import json
from collections.abc import Sequence
from pathlib import Path

from ._common import (
    DEFAULT_ADR008_JSON_FILENAME,
    DEFAULT_ADR008_MD_FILENAME,
    DEFAULT_GPU_HOURLY_RATE_USD,
    I12_README_MARKER,
    load_eval_cycle,
)
from .adr008_report import build_i12_adr008_analysis, write_i12_adr008_artifacts
from .comparison import (
    analyze_eval_cycle,
    evaluate_adr008_decision,
    render_adr008_markdown,
)
from .events import load_journal_events, summarize_model_calls
from .gpu_cost import compute_gpu_cost
from .latency import compute_baseline_latency


def _build_cli_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m stackhand.inference.baseline",
        description="Group I deterministic baseline latency (I11), GPU cost, comparability & ADR 008 analyzer (I12).",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_run = sub.add_parser("analyze-run", help="Analyze a single runs/<id>/ evaluation cycle.")
    p_run.add_argument("run_dir", type=Path, help="Path to runs/<id>/ directory.")
    p_run.add_argument("--stand-report", type=Path, default=None, help="Optional I-5 stand report JSON.")
    p_run.add_argument("--rate-usd", type=float, default=DEFAULT_GPU_HOURLY_RATE_USD, help="GPU hourly rate in USD.")
    p_run.add_argument("--no-tariff", action="store_true", help="Omit GPU tariff (report GPU-seconds only).")
    p_run.add_argument("--diagnostic-only", action="store_true", help="Flag cycle as non-canonical diagnostic.")

    p_j = sub.add_parser("analyze-journal", help="Analyze a SQLite technical journal directly (I11).")
    p_j.add_argument("sqlite_path", type=Path, help="Path to SQLite journal database.")
    p_j.add_argument("--env", default=None, help="Optional env filter (client|eval).")
    p_j.add_argument("--series-id", default=None, help="Optional series_id filter.")
    p_j.add_argument("--rate-usd", type=float, default=DEFAULT_GPU_HOURLY_RATE_USD, help="GPU hourly rate in USD.")
    p_j.add_argument("--no-tariff", action="store_true", help="Omit GPU tariff.")

    p_cmp = sub.add_parser("compare", help="Compare two runs/<id>/ cycles and evaluate ADR 008.")
    p_cmp.add_argument("run_dir_a", type=Path, help="First runs/<id>/ directory.")
    p_cmp.add_argument("run_dir_b", type=Path, help="Second runs/<id>/ directory.")
    p_cmp.add_argument("--stand-report-a", type=Path, default=None, help="Optional I-5 stand report JSON for A.")
    p_cmp.add_argument("--stand-report-b", type=Path, default=None, help="Optional I-5 stand report JSON for B.")
    p_cmp.add_argument("--diagnostic-a", action="store_true", help="Mark cycle A as non-canonical diagnostic.")
    p_cmp.add_argument("--diagnostic-b", action="store_true", help="Mark cycle B as non-canonical diagnostic.")
    p_cmp.add_argument("--rate-usd", type=float, default=DEFAULT_GPU_HOURLY_RATE_USD, help="GPU hourly rate in USD.")
    p_cmp.add_argument("--no-tariff", action="store_true", help="Omit GPU tariff.")
    p_cmp.add_argument("--adr-md", type=Path, default=None, help="Optional output path for Russian ADR 008 Markdown.")
    p_cmp.add_argument("--prefer", choices=("quality", "latency"), default="quality", help="Tradeoff preference.")

    p_adr = sub.add_parser(
        "adr008",
        help="Run independent I12 E17 + I11 reconciliation and emit joint ADR 008 JSON/Markdown artifacts.",
    )
    p_adr.add_argument("run_a_dir", type=Path, help="Primary candidate E17 runs/<id>/ directory (e.g. e17-qwen38-27b).")
    p_adr.add_argument(
        "run_b_dir",
        type=Path,
        help="Alternative candidate E17 runs/<id>/ directory (e.g. e17-qwen36-35b-a3b-r38).",
    )
    p_adr.add_argument(
        "--i11-report",
        type=Path,
        required=True,
        help="Path to models/inference/stand_reports/i11_live_paths.json.",
    )
    p_adr.add_argument(
        "--stand-reports-dir",
        type=Path,
        required=True,
        help="Path to models/inference/stand_reports/ directory.",
    )
    p_adr.add_argument(
        "--group-e-comparison",
        type=Path,
        default=None,
        help="Optional Group E comparison JSON (e.g. e17-r1-comparison-qwen38-vs-qwen36.json) for cross-audit.",
    )
    p_adr.add_argument(
        "--adr008-evidence",
        type=Path,
        default=None,
        help="Optional Group E adr008-evidence.json (e.g. runs/e19-a10-release/adr008-evidence.json) for cross-audit.",
    )
    p_adr.add_argument(
        "--kt4-budgets",
        type=Path,
        default=None,
        help="Optional Group E kt4-budgets.json (e.g. runs/e19-a10-release/kt4-budgets.json) for cross-audit.",
    )
    p_adr.add_argument(
        "--stand-cleanup-audit",
        type=Path,
        default=None,
        help="Optional Stand I cleanup audit JSON (e.g. runs/e19-a10-stand-cleanup-audit.json).",
    )
    p_adr.add_argument(
        "--repeat-scheme",
        default=None,
        help="Optional repeat scheme override (e.g. 3/2/1; auto-detected when R3 is present).",
    )
    p_adr.add_argument("--rate-usd", type=float, default=DEFAULT_GPU_HOURLY_RATE_USD, help="GPU hourly rate in USD.")
    p_adr.add_argument("--phase", default="I-6-part-2b", help="Phase label stored in analysis metadata.")
    p_adr.add_argument("--cycle-label", default=None, help="Cycle label (e.g. E19-A10 or E17).")
    p_adr.add_argument(
        "--output-dir",
        type=Path,
        default=None,
        help="Optional output directory to persist ADR 008 JSON/Markdown and update README.md.",
    )
    p_adr.add_argument(
        "--json-filename",
        default=DEFAULT_ADR008_JSON_FILENAME,
        help="Output JSON filename inside --output-dir.",
    )
    p_adr.add_argument(
        "--md-filename",
        default=DEFAULT_ADR008_MD_FILENAME,
        help="Output Markdown filename inside --output-dir.",
    )
    p_adr.add_argument(
        "--readme-marker",
        default=I12_README_MARKER,
        help="HTML comment marker for README.md upsert.",
    )
    p_adr.add_argument(
        "--forbidden-public-ip",
        action="append",
        default=[],
        help="Additional external public IPv4 literals explicitly forbidden in output artifacts.",
    )
    p_adr.add_argument(
        "--no-update-readme",
        action="store_true",
        help="When --output-dir is given, write JSON/Markdown without touching README.md.",
    )

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_cli_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)
    rate: float | None = None if getattr(args, "no_tariff", False) else float(args.rate_usd)

    if args.command == "analyze-run":
        cycle = load_eval_cycle(
            args.run_dir,
            stand_report=args.stand_report,
            is_diagnostic_only=True if args.diagnostic_only else None,
        )
        res = analyze_eval_cycle(cycle, hourly_rate_usd=rate)
        print(json.dumps(res.to_dict(), ensure_ascii=False, indent=2))
        return 0

    if args.command == "analyze-journal":
        events = load_journal_events(args.sqlite_path, env=args.env, series_id=args.series_id)
        out = {
            "event_count": len(events),
            "call_accounting": summarize_model_calls(events).to_dict(),
            "latency": compute_baseline_latency(events).to_dict(),
            "gpu_cost": compute_gpu_cost(events, hourly_rate_usd=rate).to_dict(),
        }
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return 0

    if args.command == "compare":
        cycle_a = load_eval_cycle(
            args.run_dir_a,
            stand_report=args.stand_report_a,
            is_diagnostic_only=True if args.diagnostic_a else None,
        )
        cycle_b = load_eval_cycle(
            args.run_dir_b,
            stand_report=args.stand_report_b,
            is_diagnostic_only=True if args.diagnostic_b else None,
        )
        decision = evaluate_adr008_decision(
            cycle_a,
            cycle_b,
            hourly_rate_usd=rate,
            prefer_criterion=args.prefer,
        )
        if args.adr_md is not None:
            args.adr_md.parent.mkdir(parents=True, exist_ok=True)
            args.adr_md.write_text(render_adr008_markdown(decision), encoding="utf-8")
        print(json.dumps(decision.to_dict(), ensure_ascii=False, indent=2))
        return 0

    if args.command == "adr008":
        analysis = build_i12_adr008_analysis(
            args.run_a_dir,
            args.run_b_dir,
            i11_report_path=args.i11_report,
            stand_reports_dir=args.stand_reports_dir,
            group_e_comparison_path=args.group_e_comparison,
            adr008_evidence_path=args.adr008_evidence,
            kt4_budgets_path=args.kt4_budgets,
            stand_cleanup_audit_path=args.stand_cleanup_audit,
            planned_repeat_scheme=args.repeat_scheme,
            hourly_rate_usd=float(args.rate_usd),
            phase_label=str(args.phase),
            cycle_label=args.cycle_label,
        )
        if args.output_dir is not None:
            j_path, m_path, r_path = write_i12_adr008_artifacts(
                analysis,
                args.output_dir,
                forbidden_public_ips=tuple(args.forbidden_public_ip),
                update_readme=not args.no_update_readme,
                json_filename=str(args.json_filename),
                md_filename=str(args.md_filename),
                readme_marker=str(args.readme_marker),
            )
            summary_out = {
                "json_path": str(j_path),
                "markdown_path": str(m_path),
                "readme_path": str(r_path) if r_path is not None else None,
                "audit_passed": analysis["reconciliation_audit"]["audit_passed"],
                "total_checks": analysis["reconciliation_audit"]["total_checks"],
                "matched_checks": analysis["reconciliation_audit"]["matched_checks"],
                "unexplained_discrepancy_count": analysis["reconciliation_audit"]["unexplained_discrepancy_count"],
                "preliminary_decision_status": analysis["adr008_recommendation"]["preliminary_decision_status"],
                "recommended_model_tag": analysis["adr008_recommendation"]["recommended_model_tag"],
            }
            print(json.dumps(summary_out, ensure_ascii=False, indent=2))
        else:
            print(json.dumps(analysis, ensure_ascii=False, indent=2))
        return 0

    parser.print_help()
    return 2
