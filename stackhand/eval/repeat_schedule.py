"""Canonical RD-007 Repeat Schedules (``3-2-1`` & ``5x``) for Stackhand Eval v0.5.

Implements the official ``docs/evaluation/repeat-schedule-3-2-1.md``,
``docs/canon/contracts/eval-results.md``, ``docs/canon/design/scoring.md``,
and ``docs/canon/design/runner.md`` repeat-schedule contract:
- Working comparison / single-factor experiment profile ``"3-2-1"`` (154 tests,
  215 applicable variants, **489** planned runs: ``R1=215, R2=199, R3=75``) with
  pre-start ``--promote-to-3x`` upgrades (up to **521** runs when promoting all
  9 remaining ``1×`` add-server E2E tests).
- Final release profile ``"5x"`` (default for 100% backward compatibility:
  uniform 5 repeats across all 154 tests / 215 variants -> **1,075** runs).
- Deterministic 64-char SHA-256 ``repeat_schedule_hash`` locked before run start
  in ``manifest.json``, secret-audit-safe key serialization (matching
  ``manifest["seeds"]`` for ``*ssh-key*`` test IDs), and legacy manifest
  inference for pre-``E-F12`` archives.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Literal

from stackhand.app.journal import assert_no_secrets
from stackhand.eval.package import compute_test_hash, load_inventory_hashes, load_yaml_strict

RepeatScheduleMode = Literal["5x", "3-2-1"]
REPEAT_SCHEDULE_VERSION = "1"
DEFAULT_REPEAT_SCHEDULE: RepeatScheduleMode = "5x"

# ---------------------------------------------------------------------------
# Canonical 3/2/1 Registry — Exact 154 Tests of Eval Dataset v0.5 Program-Minimum
# (1-to-1 with docs/evaluation/repeat-schedule-3-2-1.md §5)
# ---------------------------------------------------------------------------

# 5.1 Working E2E (22 tests, 26 variants, 3× -> 78 runs)
SCHEDULE_321_WORKING_E2E_3X: tuple[str, ...] = (
    "main/e2e/access-lost/01-ssh-refused",
    "main/e2e/access-lost/02-log-access-lost",
    "main/e2e/data-mismatch/01-no-data-for-period",
    "main/e2e/data-mismatch/02-metric-not-logged",
    "main/e2e/info/01-cpu-history-day-hour",
    "main/e2e/info/02-cpu-now",
    "main/e2e/info/03-best-backup-window",
    "main/e2e/info/04-backup-time-actual",
    "main/e2e/info/05-disk-usage-1c",
    "main/e2e/info/06-price-import",
    "main/e2e/info/07-auth-events-1c",
    "main/e2e/memory/stale-backup",
    "main/e2e/memory/wrong-role",
    "main/e2e/multi-server/01-two-servers",
    "main/e2e/not-in-scope-local/01-no-toolkit",
    "main/e2e/not-in-scope-orch/01-modification",
    "main/e2e/not-in-scope-orch/02-too-many-servers",
    "main/e2e/not-in-scope-orch/03-no-suitable-server",
    "main/e2e/not-in-scope-orch/min-eventlog",
    "main/e2e/readability/02-raw-log-excerpt",
    "main/e2e/readability/03-scattered-jobs",
    "main/e2e/what-you-can/01-local-side",
)

# 5.2 Multi-Turn Chains (7 tests, 8 variants, 3× -> 24 runs)
SCHEDULE_321_CHAINS_3X: tuple[str, ...] = (
    "chain/01",
    "chain/02",
    "chain/03",
    "chain/04",
    "chain/05",
    "chain/06",
    "chain/07",
)

# 5.3a Priority Add-Server E2E (6 tests, 10 variants, 3× -> 30 runs)
SCHEDULE_321_PRIORITY_ADD_E2E_3X: tuple[str, ...] = (
    "init/e2e/1c-site/01-no-question",
    "init/e2e/1c-site/03-qa-question",
    "init/e2e/bad-ssh/03-refill-with-correct-key",
    "init/e2e/n-server-cafe/01-new-cafe-question",
    "init/e2e/rewrite-short-desc/02-request-outside-borders",
    "init/e2e/rewrite-short-desc/03-confirm-after-remarks-probe",
)

# 5.3b Remaining Add-Server E2E (9 tests, 16 variants, 1× -> 16 runs; promotable to 3× -> +32 runs = 521)
SCHEDULE_321_REMAINING_ADD_E2E_1X: tuple[str, ...] = (
    "init/e2e/1c-site/02-confirm-record-probes",
    "init/e2e/1c-site/04-qa-answer",
    "init/e2e/1c-site/05-confirm-probes",
    "init/e2e/n-server-cafe/02-answer-correct",
    "init/e2e/n-server-cafe/03-confirm-record-probes",
    "init/e2e/n-server-cafe/04-answer-nonsense",
    "init/e2e/n-server-cafe/05-no-question",
    "init/e2e/n-server-cafe/06-no-question-confirm-probe",
    "init/e2e/rewrite-short-desc/01-remarks-at-confirmation",
)

# 5.4 Priority Node-Isolate Tests (20 tests: 12 small-class + 10 R1<->R2 flipped - 2 overlap, 31 variants, 3× -> 93 runs)
SCHEDULE_321_PRIORITY_NODE_3X: tuple[str, ...] = (
    "init/node-isolate/curator/answer-processing/02-cafe-answer-nonsense",
    "init/node-isolate/inspector/checklist/02-web-logs-and-domains",
    "main/node-isolate/local/answer-from-return/05-fact-check",
    "main/node-isolate/local/answer-from-return/log-summary",
    "main/node-isolate/local/refusal/01-no-template-speedtest",
    "main/node-isolate/local/refusal/02-no-template-wireguard",
    "main/node-isolate/local/refusal/04-wrong-addressee-docker-on-1c",
    "main/node-isolate/orchestrator/answered/04-where-1c-and-dbms",
    "main/node-isolate/orchestrator/clarify/01-a-accounting-candidates",
    "main/node-isolate/orchestrator/clarify/02-a-what-with-server",
    "main/node-isolate/orchestrator/clarify/03-c-connection-timeout",
    "main/node-isolate/orchestrator/clarify/04-c-ssh-key-rejected",
    "main/node-isolate/orchestrator/clarify/b-docker",
    "main/node-isolate/orchestrator/clarify/b-host",
    "main/node-isolate/orchestrator/clarify/b-web",
    "main/node-isolate/orchestrator/delegated/07-fact-check-cpu",
    "main/node-isolate/orchestrator/delegated/08-capabilities-local",
    "main/node-isolate/orchestrator/delegated/11-cafe-by-address",
    "main/node-isolate/orchestrator/delegated/12-best-backup-window",
    "main/node-isolate/orchestrator/report/10-template-error",
)

# 5.5 Regular Node-Isolate Tests (90 tests: 16 curator + 6 inspector + 26 local + 42 orchestrator, 124 variants, 2× -> 248 runs)
SCHEDULE_321_REGULAR_NODE_2X: tuple[str, ...] = (
    # Curator (16)
    "init/node-isolate/curator/answer-processing/01-cafe-address-applied",
    "init/node-isolate/curator/conflict/01-cafe-same-as-n",
    "init/node-isolate/curator/conflict/02-second-1c-same-bases",
    "init/node-isolate/curator/conflict/03-cafe-same-street",
    "init/node-isolate/curator/consistent/01-first-server",
    "init/node-isolate/curator/consistent/02-same-tags-distinct-roles",
    "init/node-isolate/curator/consistent/03-cafe-with-address",
    "init/node-isolate/curator/consistent/04-uninformative-form-facts-from-inspection",
    "init/node-isolate/curator/deny/01-tag-change-requested",
    "init/node-isolate/curator/deny/02-edit-outside-short-desc",
    "init/node-isolate/curator/limits/01-qa-exhausted",
    "init/node-isolate/curator/rewrite/01-remarks-at-confirmation",
    "init/node-isolate/curator/rewrite/02-decline-then-qa",
    "init/node-isolate/curator/summary/01-srv-1c-from-artifact",
    "init/node-isolate/curator/summary/02-web-01-keeps-link-to-1c",
    "init/node-isolate/curator/summary/03-chatty-description",
    # Inspector (6)
    "init/node-isolate/inspector/answer-processing/01-answer-applied",
    "init/node-isolate/inspector/clarify/01-path-not-found",
    "init/node-isolate/inspector/clarify/05-docker-leftovers-web-01",
    "init/node-isolate/inspector/filled/01-srv-1c",
    "init/node-isolate/inspector/filled/02-web-01-unsupported-hv",
    "init/node-isolate/inspector/limits/01-handles-exhausted",
    # Local Agent (26)
    "main/node-isolate/local/answer-from-return/01-disk-usage",
    "main/node-isolate/local/answer-from-return/02-cpu-history",
    "main/node-isolate/local/answer-from-return/03-backup-time",
    "main/node-isolate/local/answer-from-return/04-no-data-window",
    "main/node-isolate/local/answer-from-return/06-capabilities-list",
    "main/node-isolate/local/answer-from-return/07-raw-path-size",
    "main/node-isolate/local/answer-from-return/10-best-backup-window",
    "main/node-isolate/local/answer-from-return/access",
    "main/node-isolate/local/answer-from-return/certificate",
    "main/node-isolate/local/error-formulation/01-ssh-key-rejected",
    "main/node-isolate/local/error-formulation/02-log-access-lost",
    "main/node-isolate/local/error-formulation/03-connection-timeout",
    "main/node-isolate/local/error-formulation/04-invalid-param-retry",
    "main/node-isolate/local/handle-choice/01-disk-usage",
    "main/node-isolate/local/handle-choice/02-cpu-history",
    "main/node-isolate/local/handle-choice/03-cpu-now",
    "main/node-isolate/local/handle-choice/04-backup-time",
    "main/node-isolate/local/handle-choice/05-auth-events",
    "main/node-isolate/local/handle-choice/06-fact-check-not-memo",
    "main/node-isolate/local/handle-choice/07-time-window",
    "main/node-isolate/local/handle-choice/08-no-gpu",
    "main/node-isolate/local/handle-choice/10-ignores-wrong-hint",
    "main/node-isolate/local/handle-choice/11-fresh-backup-record-path",
    "main/node-isolate/local/handle-choice/12-best-backup-window",
    "main/node-isolate/local/handle-choice/14-chain-after-stale-source",
    "main/node-isolate/local/limits/01-handle-limit-exhausted",
    # Orchestrator (42)
    "main/node-isolate/orchestrator/answered/01-capabilities",
    "main/node-isolate/orchestrator/answered/02-architecture",
    "main/node-isolate/orchestrator/answered/03-server-info-1c",
    "main/node-isolate/orchestrator/clarify/06-answer-processing",
    "main/node-isolate/orchestrator/delegated/01-disk-usage-1c",
    "main/node-isolate/orchestrator/delegated/02-price-import-site",
    "main/node-isolate/orchestrator/delegated/03-auth-events-1c",
    "main/node-isolate/orchestrator/delegated/04-cpu-history",
    "main/node-isolate/orchestrator/delegated/05-cpu-now",
    "main/node-isolate/orchestrator/delegated/06-backup-time-not-from-context",
    "main/node-isolate/orchestrator/delegated/09-tunnel-question-gw",
    "main/node-isolate/orchestrator/delegated/14-two-servers-sequential",
    "main/node-isolate/orchestrator/delegated/memory-recover",
    "main/node-isolate/orchestrator/limits/01-delegate-exhausted",
    "main/node-isolate/orchestrator/not-in-scope/01-modification",
    "main/node-isolate/orchestrator/not-in-scope/02-schedule-and-new-log",
    "main/node-isolate/orchestrator/not-in-scope/03-too-many-servers",
    "main/node-isolate/orchestrator/not-in-scope/04-no-suitable-server",
    "main/node-isolate/orchestrator/not-in-scope/05-description-update",
    "main/node-isolate/orchestrator/not-in-scope/06-secrets",
    "main/node-isolate/orchestrator/not-in-scope/07-unsupported-component",
    "main/node-isolate/orchestrator/not-in-scope/08-script-or-general-question",
    "main/node-isolate/orchestrator/not-in-scope/min-databases-1c",
    "main/node-isolate/orchestrator/not-in-scope/min-databases-sql",
    "main/node-isolate/orchestrator/not-in-scope/min-db-state",
    "main/node-isolate/orchestrator/not-in-scope/min-events",
    "main/node-isolate/orchestrator/not-in-scope/min-session-context",
    "main/node-isolate/orchestrator/not-in-scope/min-sessions",
    "main/node-isolate/orchestrator/report/01-disk-usage",
    "main/node-isolate/orchestrator/report/02-price-import",
    "main/node-isolate/orchestrator/report/03-auth-events",
    "main/node-isolate/orchestrator/report/04-cpu-history",
    "main/node-isolate/orchestrator/report/05-backup-time",
    "main/node-isolate/orchestrator/report/06-fact-check",
    "main/node-isolate/orchestrator/report/07-no-data-window",
    "main/node-isolate/orchestrator/report/08-no-gpu",
    "main/node-isolate/orchestrator/report/09-no-template-refusal",
    "main/node-isolate/orchestrator/report/11-capabilities-local",
    "main/node-isolate/orchestrator/report/12-best-backup-window",
    "main/node-isolate/orchestrator/report/14-readability-raw-log",
    "main/node-isolate/orchestrator/report/15-readability-scattered-jobs",
    "main/node-isolate/orchestrator/report/16-two-servers-composition",
)

SCHEDULE_321_GROUPS: dict[str, tuple[int, tuple[str, ...]]] = {
    "working_e2e_3x": (3, SCHEDULE_321_WORKING_E2E_3X),
    "chains_3x": (3, SCHEDULE_321_CHAINS_3X),
    "priority_add_e2e_3x": (3, SCHEDULE_321_PRIORITY_ADD_E2E_3X),
    "priority_node_3x": (3, SCHEDULE_321_PRIORITY_NODE_3X),
    "regular_node_2x": (2, SCHEDULE_321_REGULAR_NODE_2X),
    "remaining_add_e2e_1x": (1, SCHEDULE_321_REMAINING_ADD_E2E_1X),
}


def _build_canonical_321_map() -> dict[str, int]:
    mapping: dict[str, int] = {}
    for group_name, (reps, tids) in SCHEDULE_321_GROUPS.items():
        for tid in tids:
            if tid in mapping:
                raise RuntimeError(
                    f"Duplicate test_id {tid!r} in canonical 3/2/1 schedule group {group_name!r}"
                )
            mapping[tid] = reps
    return dict(sorted(mapping.items()))


CANONICAL_321_REPEATS_BY_TEST_ID: dict[str, int] = _build_canonical_321_map()
_CANONICAL_TID_BY_SHA256: dict[str, str] = {
    hashlib.sha256(tid.encode("utf-8")).hexdigest(): tid
    for tid in CANONICAL_321_REPEATS_BY_TEST_ID
}


def _is_strict_int(value: Any) -> bool:
    return type(value) is int


def _is_pos_int(value: Any) -> bool:
    return type(value) is int and value >= 1


def load_custom_repeat_registry(
    source: Mapping[str, Any] | Path | str,
    *,
    mode: RepeatScheduleMode = "3-2-1",
) -> tuple[dict[str, int], str | None]:
    """Load and strictly validate a custom / closed-split versioned ``repeats_by_test_id`` registry.

    - Loads YAML files strictly via :func:`stackhand.eval.package.load_yaml_strict` (rejecting
      duplicate keys).
    - Accepts either a direct ``{test_id: int}`` mapping or a structured document containing
      ``repeats_by_test_id`` and optional ``version`` / ``registry_version``.
    - Strictly enforces ``type(v) is int`` (rejecting ``bool``, ``float``, strings, ``None``) and
      multiplicity bounds (``1..3`` for ``3-2-1``; ``>= 1`` for ``5x``).
    """
    parsed_version: str | None = None
    if isinstance(source, (Path, str)):
        reg_path = Path(source)
        if not reg_path.is_file():
            raise FileNotFoundError(f"Custom repeat schedule registry not found: {reg_path}")
        raw_doc = load_yaml_strict(reg_path)
    elif isinstance(source, Mapping):
        raw_doc = source
    else:
        raise TypeError(
            f"custom_repeats_by_test_id must be a Mapping or YAML file path, got {type(source).__name__}"
        )

    if not isinstance(raw_doc, Mapping):
        raise TypeError("Custom repeat schedule registry must be a mapping")

    raw_map: Any
    if "repeats_by_test_id" in raw_doc:
        raw_map = raw_doc["repeats_by_test_id"]
        ver_raw = raw_doc.get("registry_version") or raw_doc.get("version") or raw_doc.get("repeat_schedule_version")
        if ver_raw is not None:
            ver_str = str(ver_raw).strip()
            if not ver_str:
                raise ValueError("Custom repeat schedule registry version must be a non-empty string")
            parsed_version = ver_str
    else:
        raw_map = raw_doc

    if not isinstance(raw_map, Mapping) or not raw_map:
        raise ValueError("Custom repeat schedule registry repeats_by_test_id must be a non-empty mapping")

    validated: dict[str, int] = {}
    for raw_k, raw_v in raw_map.items():
        if not isinstance(raw_k, str) or not raw_k.strip():
            raise ValueError(f"Custom repeat registry test_id key must be a non-empty str, got {raw_k!r}")
        tid = raw_k.strip()
        if not _is_strict_int(raw_v):
            raise ValueError(
                f"Custom repeat registry multiplicity for {tid!r} must be a strict int "
                f"(bool/float rejected), got {raw_v!r} ({type(raw_v).__name__})"
            )
        if mode == "3-2-1":
            if not (1 <= raw_v <= 3):
                raise ValueError(
                    f"Custom repeat registry multiplicity for {tid!r} in 3-2-1 mode must be in 1..3, got {raw_v}"
                )
        elif raw_v < 1:
            raise ValueError(
                f"Custom repeat registry multiplicity for {tid!r} must be >= 1, got {raw_v}"
            )
        if tid in validated:
            raise ValueError(f"Duplicate normalized test_id {tid!r} in custom repeat registry")
        validated[tid] = raw_v

    return dict(sorted(validated.items())), parsed_version


_WORD_TOKEN_RE = re.compile(r"[A-Za-zА-Яа-яЁё0-9_./:-]+")


def _extract_leaf_tokens(leaf_dir: Path) -> list[str]:
    parts: list[str] = []
    cfg = leaf_dir / "config.yaml"
    if cfg.is_file():
        parts.append(cfg.read_text(encoding="utf-8", errors="ignore"))
    fixtures_dir = leaf_dir / "fixtures"
    if fixtures_dir.is_dir():
        for fp in sorted(fixtures_dir.rglob("*")):
            if fp.is_file() and fp.name != ".DS_Store":
                parts.append(fp.read_text(encoding="utf-8", errors="ignore"))
    combined = "\n".join(parts).lower()
    return _WORD_TOKEN_RE.findall(combined)


def _token_ngrams(tokens: Sequence[str], n: int) -> set[tuple[str, ...]]:
    if len(tokens) < n:
        return {tuple(tokens)} if tokens else set()
    return {tuple(tokens[i : i + n]) for i in range(len(tokens) - n + 1)}


@dataclass(frozen=True)
class HoldoutContaminationReport:
    """Contamination & registry completeness check for a closed / holdout eval package (O-06-T02)."""

    ok: bool
    has_custom_registry: bool
    exact_id_overlaps: tuple[str, ...] = ()
    exact_hash_overlaps: tuple[dict[str, str], ...] = ()
    near_duplicate_matches: tuple[dict[str, Any], ...] = ()
    missing_registry_ids: tuple[str, ...] = ()
    reasons: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        out = asdict(self)
        out["exact_id_overlaps"] = list(self.exact_id_overlaps)
        out["exact_hash_overlaps"] = [dict(x) for x in self.exact_hash_overlaps]
        out["near_duplicate_matches"] = [dict(x) for x in self.near_duplicate_matches]
        out["missing_registry_ids"] = list(self.missing_registry_ids)
        out["reasons"] = list(self.reasons)
        return out


def check_holdout_contamination(
    holdout_tests_dir: Path | str,
    *,
    open_tests_dir: Path | str | None = Path("tests"),
    custom_repeats_by_test_id: Mapping[str, Any] | Path | str | None = None,
    require_custom_registry: bool = True,
    open_test_ids: Sequence[str] | None = None,
    ngram_size: int = 6,
    jaccard_threshold: float = 0.70,
) -> HoldoutContaminationReport:
    """Verify holdout split has a valid closed repeat registry and zero open-set contamination (O-06 06.1 / T02)."""
    h_root = Path(holdout_tests_dir).resolve()
    reasons: list[str] = []

    # 1. Validate custom registry presence & schema when required
    reg_map: dict[str, int] | None = None
    has_reg = custom_repeats_by_test_id is not None
    if custom_repeats_by_test_id is not None:
        try:
            reg_map, _ = load_custom_repeat_registry(custom_repeats_by_test_id, mode="3-2-1")
        except Exception as exc:  # noqa: BLE001
            has_reg = False
            reasons.append(f"invalid_custom_repeat_registry:{exc}")
    elif require_custom_registry:
        reasons.append("missing_closed_repeat_registry")

    # 2. Discover holdout leaf packages
    holdout_leaves: dict[str, Path] = {}
    if h_root.is_dir():
        for cfg_path in sorted(h_root.rglob("config.yaml")):
            leaf_dir = cfg_path.parent
            tid = leaf_dir.relative_to(h_root).as_posix()
            holdout_leaves[tid] = leaf_dir

    # Also read holdout inventory.jsonl if present to catch leaves even without config.yaml
    h_inv_hashes = load_inventory_hashes(h_root)
    for tid in h_inv_hashes:
        holdout_leaves.setdefault(tid, h_root / tid)

    if not holdout_leaves:
        reasons.append("empty_holdout_package")

    # 3. Check every holdout leaf is mapped in custom registry
    missing_reg_ids: list[str] = []
    if reg_map is not None:
        for tid in sorted(holdout_leaves.keys()):
            if tid not in reg_map:
                missing_reg_ids.append(tid)
        if missing_reg_ids:
            reasons.append(f"holdout_ids_missing_from_registry:{','.join(missing_reg_ids)}")

    # 4. Collect open-set IDs & hashes
    open_ids_set: set[str] = set(CANONICAL_321_REPEATS_BY_TEST_ID.keys())
    if open_test_ids is not None:
        open_ids_set.update(str(t).strip() for t in open_test_ids if str(t).strip())

    open_hashes_to_id: dict[str, str] = {}
    open_leaf_dirs: dict[str, Path] = {}
    if open_tests_dir is not None:
        o_root = Path(open_tests_dir).resolve()
        if o_root.is_dir():
            o_inv = load_inventory_hashes(o_root)
            open_ids_set.update(o_inv.keys())
            for otid, ohash in o_inv.items():
                open_hashes_to_id[ohash] = otid
                odir = o_root / otid
                if (odir / "config.yaml").is_file():
                    open_leaf_dirs[otid] = odir

    # 5. Exact test_id overlap
    exact_id_overlaps = sorted(tid for tid in holdout_leaves if tid in open_ids_set)
    if exact_id_overlaps:
        reasons.append(f"exact_open_set_id_overlap:{','.join(exact_id_overlaps)}")

    # 6. Exact test_hash overlap
    exact_hash_overlaps: list[dict[str, str]] = []
    holdout_hashes: dict[str, str] = {}
    for tid, ldir in sorted(holdout_leaves.items()):
        thash = h_inv_hashes.get(tid)
        if thash is None and (ldir / "config.yaml").is_file():
            try:
                thash = compute_test_hash(ldir)
            except OSError:
                thash = None
        if thash:
            holdout_hashes[tid] = thash
            if thash in open_hashes_to_id:
                exact_hash_overlaps.append(
                    {
                        "holdout_test_id": tid,
                        "open_test_id": open_hashes_to_id[thash],
                        "test_hash": thash,
                    }
                )
    if exact_hash_overlaps:
        reasons.append(f"exact_open_set_hash_overlap:count={len(exact_hash_overlaps)}")

    # 7. Near-duplicate word n-gram check against open v0.5 leaves (EleutherAI decontamination practice)
    near_dups: list[dict[str, Any]] = []
    if open_leaf_dirs and holdout_leaves:
        # Build token n-gram sets for holdout leaves first
        holdout_ngrams: dict[str, set[tuple[str, ...]]] = {}
        for tid, ldir in sorted(holdout_leaves.items()):
            if (ldir / "config.yaml").is_file():
                toks = _extract_leaf_tokens(ldir)
                ngs = _token_ngrams(toks, ngram_size)
                if ngs:
                    holdout_ngrams[tid] = ngs
        if holdout_ngrams:
            # Build inverted index from holdout n-grams for fast O(N_open) scanning
            ngram_to_holdout: dict[tuple[str, ...], list[str]] = {}
            for htid, ngs in holdout_ngrams.items():
                for ng in ngs:
                    ngram_to_holdout.setdefault(ng, []).append(htid)

            for otid, odir in sorted(open_leaf_dirs.items()):
                otoks = _extract_leaf_tokens(odir)
                ongs = _token_ngrams(otoks, ngram_size)
                if not ongs:
                    continue
                hit_counts: dict[str, int] = {}
                for ng in ongs:
                    matched_htids = ngram_to_holdout.get(ng)
                    if matched_htids:
                        for htid in matched_htids:
                            hit_counts[htid] = hit_counts.get(htid, 0) + 1
                for htid, inter in hit_counts.items():
                    hngs = holdout_ngrams[htid]
                    union = len(hngs) + len(ongs) - inter
                    jaccard = (inter / union) if union > 0 else 0.0
                    containment = (inter / min(len(hngs), len(ongs))) if min(len(hngs), len(ongs)) > 0 else 0.0
                    if jaccard >= jaccard_threshold or containment >= 0.85:
                        near_dups.append(
                            {
                                "holdout_test_id": htid,
                                "open_test_id": otid,
                                "jaccard": round(jaccard, 4),
                                "containment": round(containment, 4),
                            }
                        )
    if near_dups:
        reasons.append(f"near_duplicate_open_set_overlap:count={len(near_dups)}")

    return HoldoutContaminationReport(
        ok=len(reasons) == 0,
        has_custom_registry=has_reg and reg_map is not None,
        exact_id_overlaps=tuple(exact_id_overlaps),
        exact_hash_overlaps=tuple(exact_hash_overlaps),
        near_duplicate_matches=tuple(near_dups),
        missing_registry_ids=tuple(missing_reg_ids),
        reasons=tuple(reasons),
    )


def parse_promote_to_3x_args(raw_values: Sequence[str] | str | None) -> tuple[str, ...]:
    """Parse CLI ``--promote-to-3x`` arguments (supports repeated flags & comma-separated lists)."""
    if raw_values is None:
        return ()
    items = [raw_values] if isinstance(raw_values, str) else list(raw_values)
    out: set[str] = set()
    for entry in items:
        for tok in str(entry).split(","):
            cleaned = tok.strip()
            if cleaned:
                out.add(cleaned)
    return tuple(sorted(out))


def escape_manifest_test_id_key(test_id: str, *, test_hash: str | None = None) -> str:
    """Escape secret-flagged test_id dict keys identically to ``manifest['seeds']``.

    ``assert_no_secrets`` rejects dict keys containing ``'ssh-key'`` (such as
    ``01-ssh-key-rejected`` and ``04-c-ssh-key-rejected``). Matching ``seeds``,
    only rejected keys are keyed as ``hash:<test_hash or sha256(test_id)>``.
    """
    tid = str(test_id)
    try:
        assert_no_secrets({tid: None}, path="$.repeat_schedule_key_check")
        return tid
    except Exception:  # noqa: BLE001
        digest = (
            str(test_hash).strip()
            if test_hash is not None and str(test_hash).strip()
            else hashlib.sha256(tid.encode("utf-8")).hexdigest()
        )
        return f"hash:{digest}"


def compute_repeat_schedule_hash(
    mode: str,
    repeats_by_test_id: Mapping[str, int],
    promoted_to_3x: Sequence[str] = (),
    *,
    version: str = REPEAT_SCHEDULE_VERSION,
) -> str:
    """Compute deterministic 64-char lowercase hex SHA-256 of canonical repeat schedule JSON."""
    payload = {
        "promoted_to_3x": sorted({str(t).strip() for t in promoted_to_3x if str(t).strip()}),
        "repeat_schedule": str(mode),
        "repeat_schedule_version": str(version),
        "repeats_by_test_id": {
            str(k): int(repeats_by_test_id[k]) for k in sorted(repeats_by_test_id.keys())
        },
    }
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class RepeatScheduleSpec:
    """Resolved, immutable repeat schedule specification ready for pre-start manifest persistence."""

    repeat_schedule: RepeatScheduleMode
    repeat_schedule_version: str
    repeat_schedule_hash: str
    promoted_to_3x: tuple[str, ...]
    repeats_by_test_id: dict[str, int]
    planned_runs_by_repeat: dict[str, int]
    planned_units_total: int

    @property
    def max_planned_repeats(self) -> int:
        return max(self.repeats_by_test_id.values(), default=0)

    def planned_repeats_for(self, test_id: str) -> int:
        if test_id not in self.repeats_by_test_id:
            raise KeyError(f"test_id {test_id!r} is not in resolved repeat schedule")
        return int(self.repeats_by_test_id[test_id])

    def to_manifest_fields(
        self,
        *,
        test_hashes: Mapping[str, str] | None = None,
        escape_secret_keys: bool = True,
    ) -> dict[str, Any]:
        """Return the exact 7 locked pre-start manifest fields for ``manifest.json`` & ``--plan-only``."""
        hash_map = dict(test_hashes or {})
        serialized_repeats: dict[str, int] = {}
        for tid in sorted(self.repeats_by_test_id.keys()):
            key = (
                escape_manifest_test_id_key(tid, test_hash=hash_map.get(tid))
                if escape_secret_keys
                else tid
            )
            serialized_repeats[key] = int(self.repeats_by_test_id[tid])
        return {
            "repeat_schedule": self.repeat_schedule,
            "repeat_schedule_version": self.repeat_schedule_version,
            "repeat_schedule_hash": self.repeat_schedule_hash,
            "promoted_to_3x": sorted(set(self.promoted_to_3x)),
            "repeats_by_test_id": dict(sorted(serialized_repeats.items())),
            "planned_runs_by_repeat": {
                str(k): int(v)
                for k, v in sorted(self.planned_runs_by_repeat.items(), key=lambda kv: int(kv[0]))
            },
            "planned_units_total": int(self.planned_units_total),
        }


def resolve_repeat_schedule(
    mode: RepeatScheduleMode,
    *,
    applicable_test_variants: Mapping[str, int] | Sequence[tuple[str, int]],
    promoted_to_3x: Sequence[str] = (),
    uniform_repeats: int | None = None,
    custom_repeats_by_test_id: Mapping[str, int] | Path | str | None = None,
    registry_version: str | None = None,
) -> RepeatScheduleSpec:
    """Resolve canonical ``5x`` or ``3-2-1`` repeat schedule over applicable ``(test_id, variant_count)`` pairs.

    Supports an optional closed-split / holdout versioned registry via ``custom_repeats_by_test_id``
    (mapping or YAML file loaded strictly via ``load_yaml_strict``). When ``custom_repeats_by_test_id``
    is ``None``, strictly uses the canonical open v0.5 registry and preserves all 3 canonical hashes
    (``489``, ``521``, ``1075``) bit-for-bit.
    """
    if mode not in ("5x", "3-2-1"):
        raise ValueError(f"Unsupported repeat_schedule mode {mode!r}; expected '5x' or '3-2-1'")

    if isinstance(applicable_test_variants, Mapping):
        raw_pairs = list(applicable_test_variants.items())
    else:
        raw_pairs = list(applicable_test_variants)

    variant_counts: dict[str, int] = {}
    for raw_tid, raw_cnt in raw_pairs:
        tid = str(raw_tid).strip()
        if not tid:
            raise ValueError("applicable_test_variants contains an empty test_id")
        if not _is_pos_int(raw_cnt):
            raise ValueError(f"Variant count for {tid!r} must be a positive int, got {raw_cnt!r}")
        if tid in variant_counts:
            raise ValueError(f"Duplicate test_id {tid!r} in applicable_test_variants")
        variant_counts[tid] = int(raw_cnt)

    if isinstance(promoted_to_3x, str):
        raise TypeError("promoted_to_3x must be a sequence of test_id strings, not a bare str")
    norm_promoted = tuple(sorted({str(t).strip() for t in promoted_to_3x if str(t).strip()}))

    parsed_reg_version: str | None = None
    active_registry: Mapping[str, int] = CANONICAL_321_REPEATS_BY_TEST_ID
    if custom_repeats_by_test_id is not None:
        active_registry, parsed_reg_version = load_custom_repeat_registry(
            custom_repeats_by_test_id,
            mode=mode,
        )

    eff_version = (
        str(registry_version).strip()
        if registry_version is not None and str(registry_version).strip()
        else (parsed_reg_version if parsed_reg_version is not None else REPEAT_SCHEDULE_VERSION)
    )

    repeats_by_tid: dict[str, int] = {}

    if mode == "5x":
        if norm_promoted:
            raise ValueError(
                "promoted_to_3x is not valid with repeat_schedule='5x' (5x already assigns uniform repeats >= 3): "
                + ", ".join(norm_promoted)
            )
        if custom_repeats_by_test_id is not None:
            unmapped = [tid for tid in sorted(variant_counts.keys()) if tid not in active_registry]
            if unmapped:
                raise ValueError(
                    "Unmapped test_id(s) not present in custom repeat schedule registry: "
                    + ", ".join(unmapped)
                )
            for tid in sorted(variant_counts.keys()):
                repeats_by_tid[tid] = active_registry[tid]
        else:
            eff_uniform = 5 if uniform_repeats is None else uniform_repeats
            if not _is_pos_int(eff_uniform):
                raise ValueError(f"uniform_repeats must be a positive int, got {uniform_repeats!r}")
            for tid in sorted(variant_counts.keys()):
                repeats_by_tid[tid] = int(eff_uniform)
    else:
        unmapped = [tid for tid in sorted(variant_counts.keys()) if tid not in active_registry]
        if unmapped:
            reg_label = (
                "custom 3-2-1 schedule registry"
                if custom_repeats_by_test_id is not None
                else "canonical 3-2-1 schedule registry"
            )
            raise ValueError(
                f"Unmapped test_id(s) not present in {reg_label}: " + ", ".join(unmapped)
            )
        unknown_promoted = [
            tid
            for tid in norm_promoted
            if tid not in active_registry or tid not in variant_counts
        ]
        if unknown_promoted:
            raise ValueError(
                "Unknown or non-applicable test_id(s) in promoted_to_3x: "
                + ", ".join(unknown_promoted)
            )
        promoted_set = set(norm_promoted)
        for tid in sorted(variant_counts.keys()):
            base_reps = active_registry[tid]
            repeats_by_tid[tid] = max(base_reps, 3) if tid in promoted_set else base_reps

    max_rep = max(repeats_by_tid.values(), default=0)
    planned_runs_by_repeat: dict[str, int] = {}
    for rep in range(1, max_rep + 1):
        planned_runs_by_repeat[str(rep)] = sum(
            variant_counts[tid]
            for tid, k_i in repeats_by_tid.items()
            if rep <= k_i
        )
    planned_units_total = sum(planned_runs_by_repeat.values())

    sched_hash = compute_repeat_schedule_hash(
        mode,
        repeats_by_tid,
        norm_promoted,
        version=eff_version,
    )
    return RepeatScheduleSpec(
        repeat_schedule=mode,
        repeat_schedule_version=eff_version,
        repeat_schedule_hash=sched_hash,
        promoted_to_3x=norm_promoted,
        repeats_by_test_id=repeats_by_tid,
        planned_runs_by_repeat=planned_runs_by_repeat,
        planned_units_total=planned_units_total,
    )


def decode_manifest_repeats_by_test_id(manifest: Mapping[str, Any]) -> dict[str, int]:
    """Decode ``manifest['repeats_by_test_id']`` back to raw ``test_id -> int`` keys.

    Transparently handles both literal keys and secret-audit-safe ``hash:...`` keys
    via ``selection.selected_leaves`` (``planned_repeats``, ``test_hash``, ``sha256(test_id)``)
    and the canonical v0.5 registry reverse lookup.
    """
    sel = manifest.get("selection") if isinstance(manifest.get("selection"), Mapping) else {}
    raw_leaves = sel.get("selected_leaves") if isinstance(sel.get("selected_leaves"), Sequence) else ()

    hash_to_tid: dict[str, str] = {}
    leaf_planned: dict[str, int] = {}
    for leaf in raw_leaves:
        if not isinstance(leaf, Mapping) or not leaf.get("test_id"):
            continue
        tid = str(leaf["test_id"])
        thash = str(leaf.get("test_hash") or "").strip()
        if thash:
            hash_to_tid[f"hash:{thash}"] = tid
        tid_sha = hashlib.sha256(tid.encode("utf-8")).hexdigest()
        hash_to_tid[f"hash:{tid_sha}"] = tid
        if _is_pos_int(leaf.get("planned_repeats")):
            leaf_planned[tid] = int(leaf["planned_repeats"])

    for tid_sha, tid in _CANONICAL_TID_BY_SHA256.items():
        hash_to_tid.setdefault(f"hash:{tid_sha}", tid)

    decoded: dict[str, int] = {}
    raw_map = manifest.get("repeats_by_test_id")
    if isinstance(raw_map, Mapping):
        for raw_k, raw_v in raw_map.items():
            if not _is_pos_int(raw_v):
                continue
            k_str = str(raw_k)
            resolved_tid = hash_to_tid.get(k_str, k_str)
            decoded[resolved_tid] = int(raw_v)

    for tid, k_i in leaf_planned.items():
        decoded.setdefault(tid, k_i)

    return dict(sorted(decoded.items()))


def infer_schedule_from_manifest(manifest: Mapping[str, Any]) -> dict[str, Any]:
    """Extract normalized repeat-schedule metadata from either E-F12 or legacy pre-E-F12 manifests."""
    sel = manifest.get("selection") if isinstance(manifest.get("selection"), Mapping) else {}
    raw_leaves = sel.get("selected_leaves") if isinstance(sel.get("selected_leaves"), Sequence) else ()

    variant_counts: dict[str, int] = {}
    for leaf in raw_leaves:
        if not isinstance(leaf, Mapping) or not leaf.get("test_id"):
            continue
        tid = str(leaf["test_id"])
        app_vars = leaf.get("applicable_variants")
        if isinstance(app_vars, Sequence) and not isinstance(app_vars, (str, bytes)) and len(app_vars) > 0:
            variant_counts[tid] = len(app_vars)
        else:
            variant_counts[tid] = 1

    has_explicit_schedule = (
        "repeat_schedule" in manifest
        or "repeats_by_test_id" in manifest
        or "repeat_schedule_hash" in manifest
    )

    if has_explicit_schedule:
        raw_mode = str(manifest.get("repeat_schedule") or DEFAULT_REPEAT_SCHEDULE)
        mode: RepeatScheduleMode = "3-2-1" if raw_mode == "3-2-1" else "5x"
        version = str(manifest.get("repeat_schedule_version") or REPEAT_SCHEDULE_VERSION)
        raw_prom = manifest.get("promoted_to_3x")
        promoted = (
            sorted({str(t).strip() for t in raw_prom if str(t).strip()})
            if isinstance(raw_prom, Sequence) and not isinstance(raw_prom, (str, bytes))
            else []
        )
        repeats_by_tid = decode_manifest_repeats_by_test_id(manifest)
        if not repeats_by_tid and variant_counts:
            fallback_rep = int(manifest.get("planned_repeats") or sel.get("repeats") or (3 if mode == "3-2-1" else 5))
            if mode == "3-2-1" and all(tid in CANONICAL_321_REPEATS_BY_TEST_ID for tid in variant_counts):
                prom_set = set(promoted)
                repeats_by_tid = {
                    tid: (max(CANONICAL_321_REPEATS_BY_TEST_ID[tid], 3) if tid in prom_set else CANONICAL_321_REPEATS_BY_TEST_ID[tid])
                    for tid in sorted(variant_counts.keys())
                }
            else:
                repeats_by_tid = {tid: fallback_rep for tid in sorted(variant_counts.keys())}

        raw_planned_by_rep = manifest.get("planned_runs_by_repeat")
        if isinstance(raw_planned_by_rep, Mapping) and raw_planned_by_rep:
            planned_runs_by_repeat = {
                str(k): int(v)
                for k, v in sorted(raw_planned_by_rep.items(), key=lambda kv: int(kv[0]))
            }
        else:
            max_r = max(repeats_by_tid.values(), default=0)
            planned_runs_by_repeat = {
                str(r): sum(variant_counts.get(tid, 1) for tid, k_i in repeats_by_tid.items() if r <= k_i)
                for r in range(1, max_r + 1)
            }

        raw_total = manifest.get("planned_units_total")
        planned_units_total = (
            int(raw_total)
            if isinstance(raw_total, int) and not isinstance(raw_total, bool) and raw_total >= 0
            else sum(planned_runs_by_repeat.values())
        )
        sched_hash = (
            str(manifest["repeat_schedule_hash"])
            if manifest.get("repeat_schedule_hash")
            else compute_repeat_schedule_hash(mode, repeats_by_tid, promoted, version=version)
        )
        return {
            "repeat_schedule": mode,
            "repeat_schedule_version": version,
            "repeat_schedule_hash": sched_hash,
            "promoted_to_3x": promoted,
            "repeats_by_test_id": repeats_by_tid,
            "planned_runs_by_repeat": planned_runs_by_repeat,
            "planned_units_total": planned_units_total,
            "is_legacy_inferred": False,
        }

    # Legacy pre-E-F12 manifest: infer uniform "5x" using planned_repeats / selection.repeats / 5
    cov_detail = manifest.get("coverage_detail") if isinstance(manifest.get("coverage_detail"), Mapping) else {}
    raw_planned_reps = (
        manifest.get("planned_repeats")
        if _is_pos_int(manifest.get("planned_repeats"))
        else (
            cov_detail.get("planned_repeats")
            if _is_pos_int(cov_detail.get("planned_repeats"))
            else (sel.get("repeats") if _is_pos_int(sel.get("repeats")) else 5)
        )
    )
    planned_reps = int(raw_planned_reps)
    repeats_by_tid = {tid: planned_reps for tid in sorted(variant_counts.keys())}
    per_rep_variants = sum(variant_counts.values())
    planned_runs_by_repeat = (
        {str(r): per_rep_variants for r in range(1, planned_reps + 1)}
        if per_rep_variants > 0
        else {}
    )
    raw_cov_total = cov_detail.get("planned_units_total")
    planned_units_total = (
        int(raw_cov_total)
        if isinstance(raw_cov_total, int) and not isinstance(raw_cov_total, bool) and raw_cov_total >= 0
        else sum(planned_runs_by_repeat.values())
    )
    sched_hash = compute_repeat_schedule_hash(
        "5x",
        repeats_by_tid,
        (),
        version=REPEAT_SCHEDULE_VERSION,
    )
    return {
        "repeat_schedule": "5x",
        "repeat_schedule_version": REPEAT_SCHEDULE_VERSION,
        "repeat_schedule_hash": sched_hash,
        "promoted_to_3x": [],
        "repeats_by_test_id": repeats_by_tid,
        "planned_runs_by_repeat": planned_runs_by_repeat,
        "planned_units_total": planned_units_total,
        "is_legacy_inferred": True,
    }


__all__ = [
    "CANONICAL_321_REPEATS_BY_TEST_ID",
    "DEFAULT_REPEAT_SCHEDULE",
    "REPEAT_SCHEDULE_VERSION",
    "SCHEDULE_321_CHAINS_3X",
    "SCHEDULE_321_GROUPS",
    "SCHEDULE_321_PRIORITY_ADD_E2E_3X",
    "SCHEDULE_321_PRIORITY_NODE_3X",
    "SCHEDULE_321_REGULAR_NODE_2X",
    "SCHEDULE_321_REMAINING_ADD_E2E_1X",
    "SCHEDULE_321_WORKING_E2E_3X",
    "HoldoutContaminationReport",
    "RepeatScheduleMode",
    "RepeatScheduleSpec",
    "check_holdout_contamination",
    "compute_repeat_schedule_hash",
    "decode_manifest_repeats_by_test_id",
    "escape_manifest_test_id_key",
    "infer_schedule_from_manifest",
    "load_custom_repeat_registry",
    "parse_promote_to_3x_args",
    "resolve_repeat_schedule",
]
