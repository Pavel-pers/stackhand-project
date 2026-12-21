"""Strict 3/2/1 & 5x repeat schedule validation, equal-weight metrics & series integrity."""

from __future__ import annotations

import hashlib
import json
import math
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, field
from typing import Any, NoReturn

from ._common import (
    _BUILD_PARAM_KEYS,
    _CANONICAL_POS_INT_STR_RE,
    _FORMAT_METRIC_NAMES,
    _SHA256_HEX_RE,
    DEFAULT_LEGACY_PLANNED_REPEATS,
    DEFAULT_LEGACY_PLANNED_UNITS_TOTAL,
    DEFAULT_LEGACY_REPEAT_SCHEDULE,
    STRICT_REPEAT_SCHEDULE_REQUIRED_KEYS,
    SUPPORTED_REPEAT_SCHEDULES,
    EvalCycleData,
    _as_mapping,
    _is_non_neg_int,
    _is_strict_non_neg_int,
    _is_strict_pos_int,
    _optional_str,
)
from .events import BaselineEvent, aggregate_statuses_mandatory, normalize_baseline_event


@dataclass(frozen=True)
class RepeatScheduleSpec:
    """Normalized E-F12 / RD-007 repeat schedule parsed from ``manifest.json`` (with legacy ``5x`` fallback)."""

    repeat_schedule: str = DEFAULT_LEGACY_REPEAT_SCHEDULE
    repeat_schedule_version: str | None = None
    repeat_schedule_hash: str | None = None
    expected_repeat_schedule_hash: str | None = None
    hash_valid: bool | None = None
    is_legacy_default: bool = True
    promoted_to_3x: tuple[str, ...] = ()
    repeats_by_test_id: dict[str, int] = field(default_factory=dict)
    raw_repeats_by_test_id: dict[str, int] = field(default_factory=dict)
    planned_runs_by_repeat: dict[str, int] = field(default_factory=dict)
    planned_repeats: int = DEFAULT_LEGACY_PLANNED_REPEATS
    planned_units_total: int = DEFAULT_LEGACY_PLANNED_UNITS_TOTAL

    @property
    def has_per_test_schedule(self) -> bool:
        return bool(self.repeats_by_test_id or self.raw_repeats_by_test_id)

    def planned_repeats_for(self, test_id: str, *, test_hash: str | None = None) -> int | None:
        """Return planned repeat count for ``test_id``, resolving ``hash:`` secret-safe manifest keys."""
        if test_id in self.repeats_by_test_id:
            return self.repeats_by_test_id[test_id]
        if test_hash:
            by_thash = self.raw_repeats_by_test_id.get(f"hash:{test_hash}")
            if by_thash is not None:
                return by_thash
        by_tid_sha = self.raw_repeats_by_test_id.get(
            f"hash:{hashlib.sha256(test_id.encode('utf-8')).hexdigest()}"
        )
        if by_tid_sha is not None:
            return by_tid_sha
        return None

    def to_dict(self) -> dict[str, Any]:
        """Serialize schedule safely (list-form ``repeats_by_test`` preserves ``assert_no_secrets`` safety)."""
        return {
            "repeat_schedule": self.repeat_schedule,
            "repeat_schedule_version": self.repeat_schedule_version,
            "repeat_schedule_hash": self.repeat_schedule_hash,
            "expected_repeat_schedule_hash": self.expected_repeat_schedule_hash,
            "hash_valid": self.hash_valid,
            "is_legacy_default": self.is_legacy_default,
            "promoted_to_3x": list(self.promoted_to_3x),
            "planned_runs_by_repeat": dict(self.planned_runs_by_repeat),
            "planned_repeats": self.planned_repeats,
            "planned_units_total": self.planned_units_total,
            "scheduled_test_count": len(self.repeats_by_test_id),
            "repeats_by_test": [
                {"test_id": tid, "planned_repeats": rep}
                for tid, rep in sorted(self.repeats_by_test_id.items())
            ],
        }


def compute_repeat_schedule_hash(
    *,
    repeat_schedule: str,
    repeat_schedule_version: str,
    promoted_to_3x: Sequence[str],
    repeats_by_test_id: Mapping[str, int],
) -> str:
    """Compute 64-char lowercase SHA-256 of canonical sorted E-F12 / RD-007 schedule JSON."""
    payload = {
        "promoted_to_3x": sorted({str(item).strip() for item in promoted_to_3x if str(item).strip()}),
        "repeat_schedule": str(repeat_schedule),
        "repeat_schedule_version": str(repeat_schedule_version),
        "repeats_by_test_id": {str(k): int(v) for k, v in sorted(repeats_by_test_id.items())},
    }
    canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def normalize_coverage_status(status: Any) -> str | None:
    """Normalize ``coverage_status``, accepting legacy ``full`` alias as equivalent to ``complete``."""
    if not isinstance(status, str) or not status.strip():
        return None
    norm = status.strip().lower()
    if norm == "full":
        return "complete"
    return norm


def _raise_strict_validation_error(prefix: str, detail: str) -> NoReturn:
    raise ValueError(f"{prefix}: {detail}")


def _extract_manifest_repeat_schedule_strict(
    manifest: Mapping[str, Any],
    *,
    expected_repeat_schedule: str | None = None,
    expected_repeat_schedule_hash: str | None = None,
    expected_promoted_to_3x: Sequence[str] | None = None,
    expected_repeats_by_test_id: Mapping[str, int] | None = None,
) -> RepeatScheduleSpec:
    """Strictly validate all 7 raw RD-007 / O-06 manifest schedule fields BEFORE any normalization."""
    err_prefix = "Strict repeat schedule validation failed"
    if not isinstance(manifest, Mapping):
        _raise_strict_validation_error(err_prefix, f"manifest must be a Mapping, got {type(manifest).__name__}")

    # 1. All 7 raw to_manifest_fields keys MUST be present and non-None BEFORE normalization.
    missing_or_null = [
        key for key in STRICT_REPEAT_SCHEDULE_REQUIRED_KEYS if key not in manifest or manifest[key] is None
    ]
    if missing_or_null:
        raise ValueError(
            "Strict repeat schedule validation failed: missing or null required manifest key(s): "
            + ", ".join(missing_or_null)
        )

    # 2. Strict type checks (NEVER accept bool as int, float as int, or non-string metadata).
    raw_sched = manifest["repeat_schedule"]
    if not isinstance(raw_sched, str) or not raw_sched.strip() or raw_sched != raw_sched.strip():
        raise ValueError(
            f"Strict repeat schedule validation failed: repeat_schedule must be a canonical non-empty str, got {raw_sched!r}"
        )
    if raw_sched not in SUPPORTED_REPEAT_SCHEDULES:
        raise ValueError(
            f"Strict repeat schedule validation failed: unsupported repeat_schedule {raw_sched!r}; "
            f"expected one of {sorted(SUPPORTED_REPEAT_SCHEDULES)}"
        )
    repeat_schedule = raw_sched

    raw_ver = manifest["repeat_schedule_version"]
    if not isinstance(raw_ver, str) or not raw_ver.strip() or raw_ver != raw_ver.strip():
        raise ValueError(
            "Strict repeat schedule validation failed: repeat_schedule_version must be a non-empty str, "
            f"got {raw_ver!r}"
        )
    repeat_schedule_version = raw_ver

    raw_hash = manifest["repeat_schedule_hash"]
    if not isinstance(raw_hash, str) or not _SHA256_HEX_RE.fullmatch(raw_hash):
        raise ValueError(
            "Strict repeat schedule validation failed: repeat_schedule_hash must be a 64-char lowercase hex sha256, "
            f"got {raw_hash!r}"
        )

    raw_prom = manifest["promoted_to_3x"]
    if not isinstance(raw_prom, (list, tuple)):
        _raise_strict_validation_error(
            err_prefix,
            f"promoted_to_3x must be a list or tuple of distinct strings, got {type(raw_prom).__name__}",
        )
    seen_prom: set[str] = set()
    prom_list: list[str] = []
    for idx, entry in enumerate(raw_prom):
        if not isinstance(entry, str) or not entry.strip() or entry != entry.strip():
            raise ValueError(
                f"Strict repeat schedule validation failed: promoted_to_3x[{idx}] must be a non-empty str, got {entry!r}"
            )
        if entry in seen_prom:
            raise ValueError(
                f"Strict repeat schedule validation failed: duplicate test_id {entry!r} in promoted_to_3x"
            )
        seen_prom.add(entry)
        prom_list.append(entry)
    if repeat_schedule == "5x" and prom_list:
        raise ValueError(
            "Strict repeat schedule validation failed: promoted_to_3x must be empty for repeat_schedule='5x'"
        )
    promoted_to_3x = tuple(prom_list)

    raw_rbt = manifest["repeats_by_test_id"]
    if not isinstance(raw_rbt, Mapping) or len(raw_rbt) == 0:
        raise ValueError(
            "Strict repeat schedule validation failed: repeats_by_test_id must be a non-empty Mapping"
        )
    raw_repeats_by_test_id: dict[str, int] = {}
    for k, v in raw_rbt.items():
        if not isinstance(k, str) or not k.strip() or k != k.strip():
            raise ValueError(
                f"Strict repeat schedule validation failed: repeats_by_test_id key must be a non-empty str, got {k!r}"
            )
        if not _is_strict_pos_int(v):
            raise ValueError(
                f"Strict repeat schedule validation failed: repeats_by_test_id[{k!r}] must be a strict positive int "
                f"(bool/float rejected), got {v!r} ({type(v).__name__})"
            )
        raw_repeats_by_test_id[k] = v

    raw_pbr = manifest["planned_runs_by_repeat"]
    if not isinstance(raw_pbr, Mapping) or len(raw_pbr) == 0:
        raise ValueError(
            "Strict repeat schedule validation failed: planned_runs_by_repeat must be a non-empty Mapping"
        )
    planned_runs_by_repeat_unsorted: dict[int, int] = {}
    for rk, rv in raw_pbr.items():
        if not isinstance(rk, str) or not _CANONICAL_POS_INT_STR_RE.fullmatch(rk):
            raise ValueError(
                "Strict repeat schedule validation failed: planned_runs_by_repeat key must be a canonical "
                f"positive integer string ('1', '2', ...), got {rk!r} ({type(rk).__name__})"
            )
        if not _is_strict_non_neg_int(rv):
            raise ValueError(
                f"Strict repeat schedule validation failed: planned_runs_by_repeat[{rk!r}] must be a strict "
                f"non-negative int (bool/float rejected), got {rv!r} ({type(rv).__name__})"
            )
        planned_runs_by_repeat_unsorted[int(rk)] = rv
    planned_runs_by_repeat: dict[str, int] = {
        str(rk_int): planned_runs_by_repeat_unsorted[rk_int]
        for rk_int in sorted(planned_runs_by_repeat_unsorted.keys())
    }

    raw_put = manifest["planned_units_total"]
    if not _is_strict_pos_int(raw_put):
        raise ValueError(
            "Strict repeat schedule validation failed: planned_units_total must be a strict positive int "
            f"(bool/float rejected), got {raw_put!r} ({type(raw_put).__name__})"
        )
    planned_units_total = raw_put

    # 3. Decode secret-safe hash:<test_hash> / hash:<sha256(test_id)> aliases via selection.selected_leaves.
    hash_to_tid: dict[str, str] = {}
    leaf_variant_counts: dict[str, int] = {}
    sel_raw = manifest.get("selection")
    if sel_raw is not None and not isinstance(sel_raw, Mapping):
        raise ValueError(
            f"Strict repeat schedule validation failed: selection must be a Mapping when present, got {type(sel_raw).__name__}"
        )
    sel = sel_raw if isinstance(sel_raw, Mapping) else {}
    selected_leaves = sel.get("selected_leaves")
    if selected_leaves is not None:
        if not isinstance(selected_leaves, Sequence) or isinstance(selected_leaves, (str, bytes)):
            raise ValueError(
                "Strict repeat schedule validation failed: selection.selected_leaves must be a sequence when present"
            )
        if len(selected_leaves) == 0:
            raise ValueError(
                "Strict repeat schedule validation failed: selection.selected_leaves must be non-empty when present"
            )
        for idx, leaf in enumerate(selected_leaves):
            if not isinstance(leaf, Mapping):
                _raise_strict_validation_error(
                    err_prefix,
                    f"selection.selected_leaves[{idx}] must be a Mapping",
                )
            tid_raw = leaf.get("test_id")
            if not isinstance(tid_raw, str) or not tid_raw.strip() or tid_raw != tid_raw.strip():
                raise ValueError(
                    f"Strict repeat schedule validation failed: selection.selected_leaves[{idx}].test_id must be a non-empty str"
                )
            if tid_raw in leaf_variant_counts:
                raise ValueError(
                    f"Strict repeat schedule validation failed: duplicate test_id {tid_raw!r} in selection.selected_leaves"
                )
            thash_opt = _optional_str(leaf.get("test_hash"))
            if thash_opt is not None:
                hash_to_tid[f"hash:{thash_opt}"] = tid_raw
            hash_to_tid[f"hash:{hashlib.sha256(tid_raw.encode('utf-8')).hexdigest()}"] = tid_raw

            app_vars = leaf.get("applicable_variants")
            if app_vars is None:
                leaf_variant_counts[tid_raw] = 1
            else:
                if not isinstance(app_vars, Sequence) or isinstance(app_vars, (str, bytes)) or len(app_vars) == 0:
                    raise ValueError(
                        f"Strict repeat schedule validation failed: selection.selected_leaves[{idx}].applicable_variants "
                        "must be a non-empty sequence of strings"
                    )
                seen_vars: set[str] = set()
                for var_entry in app_vars:
                    if not isinstance(var_entry, str) or not var_entry.strip():
                        raise ValueError(
                            f"Strict repeat schedule validation failed: invalid variant {var_entry!r} for {tid_raw!r}"
                        )
                    if var_entry in seen_vars:
                        raise ValueError(
                            f"Strict repeat schedule validation failed: duplicate variant {var_entry!r} for {tid_raw!r}"
                        )
                    seen_vars.add(var_entry)
                leaf_variant_counts[tid_raw] = len(seen_vars)

    resolved_repeats_by_test_id: dict[str, int] = {}
    for raw_k, rep_val in raw_repeats_by_test_id.items():
        if raw_k.startswith("hash:"):
            logical_tid = hash_to_tid.get(raw_k)
            if logical_tid is None:
                raise ValueError(
                    f"Strict repeat schedule validation failed: unresolved secret-safe hash alias {raw_k!r} "
                    "in repeats_by_test_id (cannot verify canonical repeat_schedule_hash without raw test_id)"
                )
        else:
            logical_tid = raw_k
        if logical_tid in resolved_repeats_by_test_id:
            raise ValueError(
                f"Strict repeat schedule validation failed: duplicate logical test_id {logical_tid!r} "
                "in repeats_by_test_id after decoding hash aliases"
            )
        resolved_repeats_by_test_id[logical_tid] = rep_val

    # 4. Recompute canonical SHA-256 repeat_schedule_hash directly from decoded map + metadata.
    expected_hash = compute_repeat_schedule_hash(
        repeat_schedule=repeat_schedule,
        repeat_schedule_version=repeat_schedule_version,
        promoted_to_3x=promoted_to_3x,
        repeats_by_test_id=resolved_repeats_by_test_id,
    )
    if raw_hash != expected_hash:
        raise ValueError(
            "Strict repeat schedule validation failed: repeat_schedule_hash mismatch "
            f"(stored={raw_hash!r}, recomputed={expected_hash!r})"
        )

    # 5. Cross-check planned sums, repeat keys, promoted_to_3x, and selected_leaves consistency.
    sum_pbr = sum(planned_runs_by_repeat.values())
    if planned_units_total != sum_pbr:
        raise ValueError(
            "Strict repeat schedule validation failed: planned_units_total does not match "
            f"sum(planned_runs_by_repeat.values()) ({planned_units_total} != {sum_pbr})"
        )

    for prom_tid in promoted_to_3x:
        if prom_tid not in resolved_repeats_by_test_id:
            raise ValueError(
                f"Strict repeat schedule validation failed: promoted_to_3x entry {prom_tid!r} "
                "is missing from repeats_by_test_id"
            )
        if resolved_repeats_by_test_id[prom_tid] != 3:
            raise ValueError(
                f"Strict repeat schedule validation failed: promoted_to_3x entry {prom_tid!r} "
                f"must have repeat count 3, got {resolved_repeats_by_test_id[prom_tid]}"
            )

    max_rep_map = max(resolved_repeats_by_test_id.values())
    expected_rep_keys = {str(r) for r in range(1, max_rep_map + 1)}
    actual_rep_keys = set(planned_runs_by_repeat.keys())
    if actual_rep_keys != expected_rep_keys:
        raise ValueError(
            "Strict repeat schedule validation failed: planned_runs_by_repeat keys mismatch "
            f"(actual={sorted(actual_rep_keys)}, expected={sorted(expected_rep_keys)})"
        )

    for rep in range(1, max_rep_map + 1):
        min_tests_at_rep = sum(1 for k_i in resolved_repeats_by_test_id.values() if k_i >= rep)
        actual_at_rep = planned_runs_by_repeat[str(rep)]
        if actual_at_rep < min_tests_at_rep:
            raise ValueError(
                f"Strict repeat schedule validation failed: planned_runs_by_repeat[{str(rep)!r}]={actual_at_rep} "
                f"is less than scheduled test count {min_tests_at_rep} at repeat {rep}"
            )
        if rep < max_rep_map and actual_at_rep < planned_runs_by_repeat[str(rep + 1)]:
            raise ValueError(
                f"Strict repeat schedule validation failed: planned_runs_by_repeat is non-monotonic "
                f"(R{rep}={actual_at_rep} < R{rep + 1}={planned_runs_by_repeat[str(rep + 1)]})"
            )

    if leaf_variant_counts:
        missing_in_map = sorted(set(leaf_variant_counts.keys()) - set(resolved_repeats_by_test_id.keys()))
        if missing_in_map:
            raise ValueError(
                "Strict repeat schedule validation failed: selection.selected_leaves test_id(s) missing from "
                "repeats_by_test_id: " + ", ".join(missing_in_map)
            )
        extra_in_map = sorted(set(resolved_repeats_by_test_id.keys()) - set(leaf_variant_counts.keys()))
        if extra_in_map:
            raise ValueError(
                "Strict repeat schedule validation failed: repeats_by_test_id test_id(s) missing from "
                "selection.selected_leaves: " + ", ".join(extra_in_map)
            )
        expected_runs_by_repeat = {
            str(r): sum(
                leaf_variant_counts[tid]
                for tid, k_i in resolved_repeats_by_test_id.items()
                if k_i >= r
            )
            for r in range(1, max_rep_map + 1)
        }
        expected_units_total = sum(expected_runs_by_repeat.values())
        if planned_runs_by_repeat != expected_runs_by_repeat:
            raise ValueError(
                "Strict repeat schedule validation failed: planned_runs_by_repeat mismatch against "
                f"selection.selected_leaves (stored={planned_runs_by_repeat}, expected={expected_runs_by_repeat})"
            )
        if planned_units_total != expected_units_total:
            raise ValueError(
                "Strict repeat schedule validation failed: planned_units_total mismatch against "
                f"selection.selected_leaves (stored={planned_units_total}, expected={expected_units_total})"
            )

    # Optional independent-plan cross-checks (for pre-send & --resume gates).
    if expected_repeat_schedule is not None and repeat_schedule != expected_repeat_schedule:
        raise ValueError(
            f"Strict repeat schedule validation failed: repeat_schedule mismatch "
            f"(stored={repeat_schedule!r}, expected={expected_repeat_schedule!r})"
        )
    if expected_repeat_schedule_hash is not None and raw_hash != expected_repeat_schedule_hash:
        raise ValueError(
            f"Strict repeat schedule validation failed: repeat_schedule_hash does not match expected plan "
            f"(stored={raw_hash!r}, expected={expected_repeat_schedule_hash!r})"
        )
    if expected_promoted_to_3x is not None:
        exp_prom_sorted = sorted({str(t).strip() for t in expected_promoted_to_3x if str(t).strip()})
        if sorted(promoted_to_3x) != exp_prom_sorted:
            raise ValueError(
                f"Strict repeat schedule validation failed: promoted_to_3x mismatch "
                f"(stored={sorted(promoted_to_3x)!r}, expected={exp_prom_sorted!r})"
            )
    if expected_repeats_by_test_id is not None:
        exp_rbt = {str(k): int(v) for k, v in sorted(expected_repeats_by_test_id.items())}
        if dict(sorted(resolved_repeats_by_test_id.items())) != exp_rbt:
            raise ValueError(
                "Strict repeat schedule validation failed: decoded repeats_by_test_id does not match expected plan"
            )

    return RepeatScheduleSpec(
        repeat_schedule=repeat_schedule,
        repeat_schedule_version=repeat_schedule_version,
        repeat_schedule_hash=raw_hash,
        expected_repeat_schedule_hash=expected_hash,
        hash_valid=True,
        is_legacy_default=False,
        promoted_to_3x=promoted_to_3x,
        repeats_by_test_id=dict(sorted(resolved_repeats_by_test_id.items())),
        raw_repeats_by_test_id=dict(sorted(raw_repeats_by_test_id.items())),
        planned_runs_by_repeat=planned_runs_by_repeat,
        planned_repeats=max_rep_map,
        planned_units_total=planned_units_total,
    )


def extract_manifest_repeat_schedule(
    manifest: Mapping[str, Any],
    *,
    strict: bool = False,
    expected_repeat_schedule: str | None = None,
    expected_repeat_schedule_hash: str | None = None,
    expected_promoted_to_3x: Sequence[str] | None = None,
    expected_repeats_by_test_id: Mapping[str, int] | None = None,
) -> RepeatScheduleSpec:
    """Extract E-F12 / RD-007 repeat schedule from ``manifest.json``.

    - ``strict=False`` (default): 100% backward-compatible with legacy pre-E-F12 manifests
      lacking ``repeat_schedule`` (deterministic legacy ``5x`` / ``1075`` fallback).
    - ``strict=True`` (O-06 pre-send & ``--resume`` gate): requires all 7 raw ``to_manifest_fields``
      keys BEFORE normalization, enforces strict JSON integer/string types, decodes ``hash:``
      secret-safe aliases, recomputes SHA-256 ``repeat_schedule_hash``, and cross-checks sums
      and ``selection.selected_leaves`` consistency.
    """
    if strict:
        return _extract_manifest_repeat_schedule_strict(
            manifest,
            expected_repeat_schedule=expected_repeat_schedule,
            expected_repeat_schedule_hash=expected_repeat_schedule_hash,
            expected_promoted_to_3x=expected_promoted_to_3x,
            expected_repeats_by_test_id=expected_repeats_by_test_id,
        )

    cov_d = _as_mapping(manifest.get("coverage_detail"))
    sel = _as_mapping(manifest.get("selection"))

    raw_sched = manifest.get("repeat_schedule")
    is_legacy_default = not (isinstance(raw_sched, str) and raw_sched.strip())
    repeat_schedule = DEFAULT_LEGACY_REPEAT_SCHEDULE if is_legacy_default else str(raw_sched).strip()
    repeat_schedule_version = None if is_legacy_default else _optional_str(manifest.get("repeat_schedule_version"))

    promoted_raw = manifest.get("promoted_to_3x")
    promoted_to_3x: tuple[str, ...] = (
        tuple(str(x) for x in promoted_raw if isinstance(x, str) and x.strip())
        if (
            not is_legacy_default
            and isinstance(promoted_raw, Sequence)
            and not isinstance(promoted_raw, (str, bytes))
        )
        else ()
    )

    # Map secret-safe hash:<test_hash> / hash:<sha256(test_id)> aliases back to logical test_ids.
    hash_to_tid: dict[str, str] = {}
    selected_leaves = sel.get("selected_leaves")
    if isinstance(selected_leaves, Sequence) and not isinstance(selected_leaves, (str, bytes)):
        for leaf in selected_leaves:
            if not isinstance(leaf, Mapping):
                continue
            tid_opt = _optional_str(leaf.get("test_id"))
            if tid_opt is None:
                continue
            thash_opt = _optional_str(leaf.get("test_hash"))
            if thash_opt is not None:
                hash_to_tid[f"hash:{thash_opt}"] = tid_opt
            hash_to_tid[f"hash:{hashlib.sha256(tid_opt.encode('utf-8')).hexdigest()}"] = tid_opt

    raw_repeats_by_test_id: dict[str, int] = {}
    resolved_repeats_by_test_id: dict[str, int] = {}
    raw_rbt = manifest.get("repeats_by_test_id")
    if isinstance(raw_rbt, Mapping):
        for k, v in raw_rbt.items():
            if _is_non_neg_int(v):
                k_str = str(k)
                raw_repeats_by_test_id[k_str] = int(v)
                logical_tid = hash_to_tid.get(k_str, k_str)
                resolved_repeats_by_test_id[logical_tid] = int(v)
    elif isinstance(raw_rbt, Sequence) and not isinstance(raw_rbt, (str, bytes)):
        for item in raw_rbt:
            if not isinstance(item, Mapping):
                continue
            tid_opt = _optional_str(item.get("test_id"))
            pr_val = item.get("planned_repeats")
            if tid_opt is not None and _is_non_neg_int(pr_val):
                raw_repeats_by_test_id[tid_opt] = int(pr_val)
                resolved_repeats_by_test_id[tid_opt] = int(pr_val)

    if not is_legacy_default and isinstance(selected_leaves, Sequence) and not isinstance(selected_leaves, (str, bytes)):
        for leaf in selected_leaves:
            if not isinstance(leaf, Mapping):
                continue
            tid_opt = _optional_str(leaf.get("test_id"))
            pr_val = leaf.get("planned_repeats")
            if tid_opt is not None and _is_non_neg_int(pr_val) and tid_opt not in resolved_repeats_by_test_id:
                resolved_repeats_by_test_id[tid_opt] = int(pr_val)

    planned_runs_by_repeat: dict[str, int] = {}
    raw_pbr = manifest.get("planned_runs_by_repeat")
    if isinstance(raw_pbr, Mapping):
        parsed_pairs: list[tuple[int, int]] = []
        for rk, rv in raw_pbr.items():
            if not _is_non_neg_int(rv):
                continue
            try:
                rk_int = int(rk)
            except (TypeError, ValueError):
                continue
            parsed_pairs.append((rk_int, int(rv)))
        for rk_int, rv_int in sorted(parsed_pairs):
            planned_runs_by_repeat[str(rk_int)] = rv_int

    # Resolve planned_repeats
    raw_man_pr = manifest.get("planned_repeats")
    raw_cov_pr = cov_d.get("planned_repeats")
    raw_sel_pr = sel.get("repeats")
    if planned_runs_by_repeat:
        planned_repeats = max((int(k) for k, v in planned_runs_by_repeat.items() if v > 0), default=0)
    elif resolved_repeats_by_test_id:
        planned_repeats = max(resolved_repeats_by_test_id.values(), default=0)
    elif _is_non_neg_int(raw_man_pr) and raw_man_pr > 0:
        planned_repeats = int(raw_man_pr)
    elif _is_non_neg_int(raw_cov_pr) and raw_cov_pr > 0:
        planned_repeats = int(raw_cov_pr)
    elif _is_non_neg_int(raw_sel_pr) and raw_sel_pr > 0:
        planned_repeats = int(raw_sel_pr)
    else:
        planned_repeats = 3 if repeat_schedule == "3-2-1" else DEFAULT_LEGACY_PLANNED_REPEATS

    # Resolve planned_units_total
    raw_man_put = manifest.get("planned_units_total")
    raw_cov_put = cov_d.get("planned_units_total")
    if _is_non_neg_int(raw_man_put):
        planned_units_total = int(raw_man_put)
    elif _is_non_neg_int(raw_cov_put):
        planned_units_total = int(raw_cov_put)
    elif planned_runs_by_repeat:
        planned_units_total = sum(planned_runs_by_repeat.values())
    else:
        planned_units_total = 489 if repeat_schedule == "3-2-1" else DEFAULT_LEGACY_PLANNED_UNITS_TOTAL

    # Validate repeat_schedule_hash when declared
    raw_hash_present = "repeat_schedule_hash" in manifest and manifest.get("repeat_schedule_hash") is not None
    raw_hash_val = manifest.get("repeat_schedule_hash") if raw_hash_present else None
    repeat_schedule_hash: str | None = str(raw_hash_val) if raw_hash_present else None
    expected_hash: str | None = None
    hash_valid: bool | None = None

    if raw_hash_present:
        is_64_hex = isinstance(raw_hash_val, str) and bool(_SHA256_HEX_RE.fullmatch(raw_hash_val))
        ver_str = repeat_schedule_version if repeat_schedule_version is not None else "1"
        if raw_repeats_by_test_id:
            exp_raw = compute_repeat_schedule_hash(
                repeat_schedule=repeat_schedule,
                repeat_schedule_version=ver_str,
                promoted_to_3x=promoted_to_3x,
                repeats_by_test_id=raw_repeats_by_test_id,
            )
            exp_resolved = (
                compute_repeat_schedule_hash(
                    repeat_schedule=repeat_schedule,
                    repeat_schedule_version=ver_str,
                    promoted_to_3x=promoted_to_3x,
                    repeats_by_test_id=resolved_repeats_by_test_id,
                )
                if resolved_repeats_by_test_id != raw_repeats_by_test_id
                else exp_raw
            )
            if is_64_hex and (raw_hash_val == exp_raw or raw_hash_val == exp_resolved):
                hash_valid = True
                expected_hash = exp_resolved if raw_hash_val == exp_resolved else exp_raw
            else:
                hash_valid = False
                expected_hash = exp_resolved if resolved_repeats_by_test_id != raw_repeats_by_test_id else exp_raw
        else:
            hash_valid = is_64_hex

    return RepeatScheduleSpec(
        repeat_schedule=repeat_schedule,
        repeat_schedule_version=repeat_schedule_version,
        repeat_schedule_hash=repeat_schedule_hash,
        expected_repeat_schedule_hash=expected_hash,
        hash_valid=hash_valid,
        is_legacy_default=is_legacy_default,
        promoted_to_3x=promoted_to_3x,
        repeats_by_test_id=resolved_repeats_by_test_id,
        raw_repeats_by_test_id=raw_repeats_by_test_id,
        planned_runs_by_repeat=planned_runs_by_repeat,
        planned_repeats=planned_repeats,
        planned_units_total=planned_units_total,
    )


def _validate_strict_seed_value(value: Any, *, location: str) -> None:
    if not _is_strict_non_neg_int(value):
        raise ValueError(
            f"Strict manifest parameter validation failed: seed at {location} must be a strict non-negative int "
            f"(bool/float rejected), got {value!r} ({type(value).__name__})"
        )


def _validate_strict_seeds_container(raw_seeds: Any, *, location: str) -> None:
    if isinstance(raw_seeds, Mapping):
        for k, v in raw_seeds.items():
            if not isinstance(k, str) or not k.strip():
                raise ValueError(
                    f"Strict manifest parameter validation failed: invalid key {k!r} in {location}"
                )
            if isinstance(v, Mapping):
                for rk, sv in v.items():
                    if not isinstance(rk, str) or not _CANONICAL_POS_INT_STR_RE.fullmatch(rk):
                        raise ValueError(
                            f"Strict manifest parameter validation failed: repeat key {rk!r} at {location}[{k!r}] "
                            "must be a canonical positive integer string"
                        )
                    _validate_strict_seed_value(sv, location=f"{location}[{k!r}][{rk!r}]")
            elif isinstance(v, Sequence) and not isinstance(v, (str, bytes)):
                for idx, sv in enumerate(v):
                    _validate_strict_seed_value(sv, location=f"{location}[{k!r}][{idx}]")
            else:
                _validate_strict_seed_value(v, location=f"{location}[{k!r}]")
    elif isinstance(raw_seeds, Sequence) and not isinstance(raw_seeds, (str, bytes)):
        for idx, sv in enumerate(raw_seeds):
            _validate_strict_seed_value(sv, location=f"{location}[{idx}]")
    else:
        _raise_strict_validation_error(
            "Strict manifest parameter validation failed",
            f"{location} must be a Mapping or Sequence of strict ints, got {type(raw_seeds).__name__}",
        )


def validate_strict_manifest_schedule_and_params(
    manifest: Mapping[str, Any],
    *,
    expected_model_tag: str | None = None,
    expected_digest: str | None = None,
    expected_candidate_id: str | None = None,
    expected_repeat_schedule: str | None = None,
    expected_repeat_schedule_hash: str | None = None,
    expected_promoted_to_3x: Sequence[str] | None = None,
    expected_repeats_by_test_id: Mapping[str, int] | None = None,
    require_positive_temperature: bool = True,
) -> RepeatScheduleSpec:
    """Strictly validate RD-007 schedule, model identity, sampling parameters, and seed/bool types (O-06-T01).

    Designed for O-06 pre-send and ``--resume`` gates BEFORE any HTTP POST is dispatched:
    - Enforces ``extract_manifest_repeat_schedule(manifest, strict=True)``.
    - Rejects missing, bool, non-numeric, non-finite, or ``<= 0`` ``temperature``
      (when ``require_positive_temperature=True``).
    - Rejects ``bool`` or ``float`` (e.g. ``11.0``, ``True``, ``False``) in ``manifest["seeds"]``,
      ``selection.selected_leaves`` seeds, and sampling/options ``seed`` fields.
    - Rejects non-bool ``stream`` / ``truncate`` values (e.g. ``0`` instead of ``False``).
    - Validates exact ``expected_model_tag``, ``expected_digest``, and ``expected_candidate_id`` when provided
      (when ``model.model_tag`` is present and matches, non-tag quantization metadata in ``model.version``
      such as ``"Q8_0"`` emitted by ``stackhand.eval.results.normalize_model_manifest_block`` is accepted
      while conflicting tag strings in ``model.version`` are still rejected).
    """
    spec = extract_manifest_repeat_schedule(
        manifest,
        strict=True,
        expected_repeat_schedule=expected_repeat_schedule,
        expected_repeat_schedule_hash=expected_repeat_schedule_hash,
        expected_promoted_to_3x=expected_promoted_to_3x,
        expected_repeats_by_test_id=expected_repeats_by_test_id,
    )

    model_block = _as_mapping(manifest.get("model"))
    prov_gate = _as_mapping(manifest.get("provenance_gate"))

    if expected_model_tag is not None:
        actual_tag = (
            _optional_str(model_block.get("model_tag"))
            or _optional_str(model_block.get("model"))
            or _optional_str(manifest.get("model_tag"))
        )
        ver_tag = _optional_str(model_block.get("version"))
        if actual_tag is not None:
            if actual_tag != expected_model_tag:
                raise ValueError(
                    "Strict manifest parameter validation failed: model_tag mismatch "
                    f"(expected={expected_model_tag!r}, observed={actual_tag!r})"
                )
            if ver_tag is not None:
                quant_val = _optional_str(model_block.get("quantization"))
                is_quant_metadata = (":" not in ver_tag) or (
                    quant_val is not None and ver_tag == quant_val
                )
                if not is_quant_metadata and ver_tag != expected_model_tag:
                    raise ValueError(
                        "Strict manifest parameter validation failed: model.version mismatch "
                        f"(expected={expected_model_tag!r}, observed={ver_tag!r})"
                    )
        else:
            if ver_tag is None:
                raise ValueError(
                    "Strict manifest parameter validation failed: model_tag mismatch "
                    f"(expected={expected_model_tag!r}, observed=None)"
                )
            if ver_tag != expected_model_tag:
                raise ValueError(
                    "Strict manifest parameter validation failed: model.version mismatch "
                    f"(expected={expected_model_tag!r}, observed={ver_tag!r})"
                )
        prov_tag = _optional_str(prov_gate.get("model_tag"))
        if prov_tag is not None and prov_tag != expected_model_tag:
            raise ValueError(
                "Strict manifest parameter validation failed: provenance_gate.model_tag mismatch "
                f"(expected={expected_model_tag!r}, observed={prov_tag!r})"
            )

    if expected_digest is not None:
        actual_digest = _optional_str(
            model_block.get("runtime_tag_digest")
            or model_block.get("digest")
            or manifest.get("runtime_tag_digest")
        )
        if actual_digest != expected_digest:
            raise ValueError(
                "Strict manifest parameter validation failed: runtime_tag_digest mismatch "
                f"(expected={expected_digest!r}, observed={actual_digest!r})"
            )
        prov_digest = _optional_str(prov_gate.get("runtime_tag_digest"))
        if prov_digest is not None and prov_digest != expected_digest:
            raise ValueError(
                "Strict manifest parameter validation failed: provenance_gate.runtime_tag_digest mismatch "
                f"(expected={expected_digest!r}, observed={prov_digest!r})"
            )

    if expected_candidate_id is not None:
        actual_cand = _optional_str(model_block.get("candidate_id") or manifest.get("candidate_id"))
        if actual_cand != expected_candidate_id:
            raise ValueError(
                "Strict manifest parameter validation failed: candidate_id mismatch "
                f"(expected={expected_candidate_id!r}, observed={actual_cand!r})"
            )
        prov_cand = _optional_str(prov_gate.get("candidate_id"))
        if prov_cand is not None and prov_cand != expected_candidate_id:
            raise ValueError(
                "Strict manifest parameter validation failed: provenance_gate.candidate_id mismatch "
                f"(expected={expected_candidate_id!r}, observed={prov_cand!r})"
            )

    req_body = _as_mapping(manifest.get("request_body"))
    param_blocks: list[tuple[str, Mapping[str, Any]]] = [
        ("manifest", manifest),
        ("model", model_block),
        ("model.sampling_params", _as_mapping(model_block.get("sampling_params"))),
        ("model.parameters", _as_mapping(model_block.get("parameters"))),
        ("model.options", _as_mapping(model_block.get("options"))),
        ("sampling_params", _as_mapping(manifest.get("sampling_params"))),
        ("parameters", _as_mapping(manifest.get("parameters"))),
        ("options", _as_mapping(manifest.get("options"))),
        ("request_body", req_body),
        ("request_body.options", _as_mapping(req_body.get("options"))),
    ]

    observed_temps: list[tuple[str, float]] = []
    for loc, block in param_blocks:
        if not block:
            continue
        if "temperature" in block:
            raw_temp = block["temperature"]
            if (
                isinstance(raw_temp, bool)
                or not isinstance(raw_temp, (int, float))
                or not math.isfinite(float(raw_temp))
            ):
                raise ValueError(
                    f"Strict manifest parameter validation failed: temperature at {loc} must be a finite number "
                    f"(bool rejected), got {raw_temp!r} ({type(raw_temp).__name__})"
                )
            temp_f = float(raw_temp)
            if require_positive_temperature and temp_f <= 0.0:
                raise ValueError(
                    f"Strict manifest parameter validation failed: temperature at {loc} must be > 0, got {raw_temp!r}"
                )
            if not require_positive_temperature and temp_f < 0.0:
                raise ValueError(
                    f"Strict manifest parameter validation failed: temperature at {loc} must be >= 0, got {raw_temp!r}"
                )
            observed_temps.append((loc, temp_f))

        for bool_key in ("stream", "truncate"):
            if bool_key in block:
                raw_b = block[bool_key]
                if type(raw_b) is not bool:
                    raise ValueError(
                        f"Strict manifest parameter validation failed: {bool_key} at {loc} must be a strict bool "
                        f"(int 0/1 rejected), got {raw_b!r} ({type(raw_b).__name__})"
                    )

        if "seed" in block and block["seed"] is not None:
            _validate_strict_seed_value(block["seed"], location=f"{loc}.seed")

    if not observed_temps:
        raise ValueError(
            "Strict manifest parameter validation failed: missing temperature in manifest/model sampling parameters"
        )
    distinct_temps = {val for _, val in observed_temps}
    if len(distinct_temps) > 1:
        raise ValueError(
            f"Strict manifest parameter validation failed: inconsistent temperature values across blocks: {observed_temps!r}"
        )

    if "seeds" in manifest and manifest["seeds"] is not None:
        _validate_strict_seeds_container(manifest["seeds"], location="manifest.seeds")

    sel = _as_mapping(manifest.get("selection"))
    selected_leaves = sel.get("selected_leaves")
    if isinstance(selected_leaves, Sequence) and not isinstance(selected_leaves, (str, bytes)):
        for idx, leaf in enumerate(selected_leaves):
            if not isinstance(leaf, Mapping):
                continue
            if "seed" in leaf and leaf["seed"] is not None:
                _validate_strict_seed_value(leaf["seed"], location=f"selection.selected_leaves[{idx}].seed")
            if "seeds" in leaf and leaf["seeds"] is not None:
                _validate_strict_seeds_container(leaf["seeds"], location=f"selection.selected_leaves[{idx}].seeds")

    return spec


def _derive_observation_status(rec: Mapping[str, Any]) -> str:
    direct = _optional_str(rec.get("status"))
    if direct is not None:
        return direct
    chain_obj = rec.get("chain_report") or rec.get("chain_outcome")
    if isinstance(chain_obj, Mapping):
        cst = _optional_str(chain_obj.get("status"))
        if cst is not None:
            return cst
    statuses = [
        str(mo.get("status") or "incomplete")
        for mo in (rec.get("metric_observations") or ())
        if isinstance(mo, Mapping) and not mo.get("is_e2e_diagnostic_link")
    ]
    if statuses:
        return aggregate_statuses_mandatory(statuses)
    return "incomplete"


def partition_scheduled_and_extra_observations(
    observations: Sequence[Mapping[str, Any]],
    schedule: RepeatScheduleSpec,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """Partition non-system observations into ``(scheduled_records, extra_records, extra_items)``.

    Any observation exceeding ``repeats_by_test_id[test_id]`` (or with an unscheduled ``test_id``
    when a per-test schedule map is active, or exceeding ``planned_repeats`` otherwise) is strictly
    classified as an extra/unscheduled observation.
    """
    scheduled: list[dict[str, Any]] = []
    extra_records: list[dict[str, Any]] = []
    extra_items: list[dict[str, Any]] = []

    for rec in observations:
        if rec.get("kind") == "system":
            continue
        rec_dict = dict(rec)
        tid = str(rec.get("test_id") or "")
        var = str(rec.get("variant") or "default")
        rep = int(rec.get("repeat") or 1)
        thash = _optional_str(rec.get("test_hash"))
        planned = schedule.planned_repeats_for(tid, test_hash=thash)

        is_extra = False
        reason: str | None = None
        planned_for_item: int = schedule.planned_repeats
        if schedule.has_per_test_schedule:
            if planned is None:
                is_extra = True
                reason = "unscheduled_test_id"
                planned_for_item = 0
            elif rep > planned:
                is_extra = True
                reason = "repeat_exceeds_planned_schedule"
                planned_for_item = planned
        elif schedule.planned_repeats > 0 and rep > schedule.planned_repeats:
            is_extra = True
            reason = "repeat_exceeds_planned_schedule"
            planned_for_item = schedule.planned_repeats

        if is_extra:
            extra_records.append(rec_dict)
            extra_items.append(
                {
                    "test_id": tid,
                    "variant": var,
                    "repeat": rep,
                    "planned_repeats": planned_for_item,
                    "reason": reason or "repeat_exceeds_planned_schedule",
                    "status": _derive_observation_status(rec),
                    "seed": rec.get("seed"),
                }
            )
        else:
            scheduled.append(rec_dict)

    extra_items.sort(key=lambda it: (str(it["test_id"]), str(it["variant"]), int(it["repeat"])))
    return scheduled, extra_records, extra_items


def compute_equal_weight_metrics(
    observations: Sequence[Mapping[str, Any]],
    *,
    schedule: RepeatScheduleSpec | None = None,
    manifest: Mapping[str, Any] | None = None,
) -> dict[str, dict[str, Any]]:
    """Independently compute ``equal_weight_metrics`` over scheduled observations only.

    - Strictly excludes ``extra_observations`` (``repeat > repeats_by_test_id[test_id]`` or unscheduled ``test_id``).
    - Groups node & E2E metrics by ``test_id``, aggregating multi-variant leaves per ``(test_id, repeat)``
      via the mandatory leaf-outcome rule.
    - Averages per-test ``test_pass_rate`` equally across tests (never pair-weighted across unequal repeat tiers).
    - Emits ``by_test`` strictly as a sorted ``list[dict]`` (NEVER a dict keyed by ``test_id``) to preserve
      ``assert_no_secrets`` safety for test IDs like ``01-ssh-key-rejected``.
    """
    eff_sched = schedule if schedule is not None else (
        extract_manifest_repeat_schedule(manifest) if manifest is not None else None
    )
    if eff_sched is not None:
        sched_obs, _, _ = partition_scheduled_and_extra_observations(observations, eff_sched)
    else:
        sched_obs = [dict(r) for r in observations if r.get("kind") != "system"]

    by_metric_test_rep: dict[str, dict[str, dict[int, dict[str, list[str]]]]] = defaultdict(
        lambda: defaultdict(lambda: defaultdict(lambda: defaultdict(list)))
    )
    test_hash_by_tid: dict[str, str] = {}

    for rec in sched_obs:
        tid = str(rec.get("test_id") or "")
        var = str(rec.get("variant") or "default")
        rep = int(rec.get("repeat") or 1)
        thash = _optional_str(rec.get("test_hash"))
        if tid and thash and tid not in test_hash_by_tid:
            test_hash_by_tid[tid] = thash
        for mo in rec.get("metric_observations") or ():
            if not isinstance(mo, Mapping):
                continue
            if mo.get("is_e2e_diagnostic_link") or mo.get("is_fixture"):
                continue
            mname_raw = mo.get("metric")
            if not mname_raw:
                continue
            mname = str(mname_raw)
            if mname in _FORMAT_METRIC_NAMES:
                continue
            by_metric_test_rep[mname][tid][rep][var].append(str(mo.get("status") or "incomplete"))

    out: dict[str, dict[str, Any]] = {}
    for mname in sorted(by_metric_test_rep.keys()):
        by_test: list[dict[str, Any]] = []
        complete_rates: list[float] = []
        for tid in sorted(by_metric_test_rep[mname].keys()):
            rep_map = by_metric_test_rep[mname][tid]
            if eff_sched is not None:
                p_rep = eff_sched.planned_repeats_for(tid, test_hash=test_hash_by_tid.get(tid))
                planned_rep = p_rep if p_rep is not None else eff_sched.planned_repeats
            else:
                planned_rep = max(rep_map.keys()) if rep_map else 0

            passed_rep = 0
            failed_rep = 0
            repeat_outcomes: dict[str, str] = {}
            for r in sorted(rep_map.keys()):
                if planned_rep > 0 and r > planned_rep:
                    continue
                var_outcomes = [aggregate_statuses_mandatory(st) for st in rep_map[r].values()]
                overall = aggregate_statuses_mandatory(var_outcomes)
                repeat_outcomes[str(r)] = overall
                if overall == "pass":
                    passed_rep += 1
                elif overall == "fail":
                    failed_rep += 1

            evaluated_rep = passed_rep + failed_rep
            incomplete_rep = max(0, planned_rep - evaluated_rep)
            test_pass_rate: float | None = (
                (passed_rep / planned_rep) if (planned_rep > 0 and incomplete_rep == 0) else None
            )
            if test_pass_rate is not None:
                complete_rates.append(test_pass_rate)

            by_test.append(
                {
                    "test_id": tid,
                    "planned_repeats": planned_rep,
                    "evaluated_repeats": evaluated_rep,
                    "passed_repeats": passed_rep,
                    "failed_repeats": failed_rep,
                    "incomplete_repeats": incomplete_rep,
                    "test_pass_rate": test_pass_rate,
                    "repeat_outcomes": repeat_outcomes,
                }
            )

        applicable_tests = len(by_test)
        complete_tests = len(complete_rates)
        incomplete_tests = applicable_tests - complete_tests
        confirmed_value: float | None = (
            (sum(complete_rates) / complete_tests) if complete_tests > 0 else None
        )
        value: float | None = (
            confirmed_value if (applicable_tests > 0 and incomplete_tests == 0) else None
        )
        out[mname] = {
            "metric": mname,
            "aggregation": "equal_weight_by_test",
            "applicable_tests": applicable_tests,
            "complete_tests": complete_tests,
            "incomplete_tests": incomplete_tests,
            "value": value,
            "confirmed_value": confirmed_value,
            "by_test": by_test,
        }

    return out


def build_schedule_diff(
    reference_manifest: Mapping[str, Any],
    current_manifest: Mapping[str, Any],
) -> dict[str, Any]:
    """Compute E-F12 / RD-007 ``schedule_diff`` between reference (cycle A) and current (cycle B) manifests."""
    ref_sched = extract_manifest_repeat_schedule(reference_manifest)
    cur_sched = extract_manifest_repeat_schedule(current_manifest)
    changed = (
        cur_sched.repeat_schedule != ref_sched.repeat_schedule
        or cur_sched.repeat_schedule_hash != ref_sched.repeat_schedule_hash
    )
    return {
        "current_schedule": cur_sched.repeat_schedule,
        "reference_schedule": ref_sched.repeat_schedule,
        "current_repeat_schedule_hash": cur_sched.repeat_schedule_hash,
        "reference_repeat_schedule_hash": ref_sched.repeat_schedule_hash,
        "repeat_schedule_changed": changed,
    }


@dataclass(frozen=True)
class SeriesIntegrityViolation:
    """Concrete build/configuration drift detected inside a single evaluation series."""

    field: str
    expected: Any
    observed: Any
    location: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class SeriesIntegrityReport:
    """Validation result proving whether a single series has one uniform build configuration."""

    run_id: str
    series_valid: bool
    fit_for_comparison: bool
    canonical_compatible: bool
    is_diagnostic_only: bool
    diagnostic_reason: str | None
    expected_build_fingerprint: dict[str, Any]
    violations: tuple[SeriesIntegrityViolation, ...]
    scripted_model_observations_excluded: int
    handle_fixture_observations_retained: int
    repeat_schedule: str = DEFAULT_LEGACY_REPEAT_SCHEDULE
    repeat_schedule_version: str | None = None
    repeat_schedule_hash: str | None = None
    repeat_schedule_is_legacy_default: bool = True
    planned_units_total: int = DEFAULT_LEGACY_PLANNED_UNITS_TOTAL

    def to_dict(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "series_valid": self.series_valid,
            "fit_for_comparison": self.fit_for_comparison,
            "canonical_compatible": self.canonical_compatible,
            "is_diagnostic_only": self.is_diagnostic_only,
            "diagnostic_reason": self.diagnostic_reason,
            "expected_build_fingerprint": dict(self.expected_build_fingerprint),
            "violations": [v.to_dict() for v in self.violations],
            "scripted_model_observations_excluded": self.scripted_model_observations_excluded,
            "handle_fixture_observations_retained": self.handle_fixture_observations_retained,
            "repeat_schedule": self.repeat_schedule,
            "repeat_schedule_version": self.repeat_schedule_version,
            "repeat_schedule_hash": self.repeat_schedule_hash,
            "repeat_schedule_is_legacy_default": self.repeat_schedule_is_legacy_default,
            "planned_units_total": self.planned_units_total,
        }


def _extract_model_fingerprint(model_block: Mapping[str, Any] | None) -> dict[str, Any]:
    if not isinstance(model_block, Mapping):
        return {}
    params_raw = _as_mapping(model_block.get("parameters"))
    params = {k: params_raw[k] for k in _BUILD_PARAM_KEYS if k in params_raw and params_raw[k] is not None}
    fp: dict[str, Any] = {}
    for key, aliases in (
        ("model_tag", ("model_tag", "model")),
        ("runtime_tag_digest", ("runtime_tag_digest", "digest")),
        ("model_hash", ("model_hash", "build_hash")),
        ("gguf_sha256", ("gguf_sha256", "expected_gguf_sha256")),
        ("modelfile_sha256", ("modelfile_sha256",)),
        ("ollama_version", ("ollama_version",)),
        ("renderer_name", ("renderer_name",)),
    ):
        for alias in aliases:
            val = _optional_str(model_block.get(alias))
            if val is not None:
                fp[key] = val
                break
    if params:
        fp["parameters"] = params
    return fp


def _iter_cycle_events(cycle: EvalCycleData) -> list[BaselineEvent]:
    events: list[BaselineEvent] = []
    idx = 0
    for rec in cycle.observations:
        raw_evs = rec.get("new_events")
        if raw_evs is None:
            raw_evs = rec.get("events") or ()
        for ev_raw in raw_evs:
            if not isinstance(ev_raw, Mapping):
                continue
            enriched = dict(ev_raw)
            if "scope_id" not in enriched and "session_id" not in enriched and rec.get("session_id"):
                enriched["session_id"] = rec["session_id"]
            for meta_key in ("test_id", "test_hash", "variant", "repeat"):
                if meta_key not in enriched and meta_key in rec:
                    enriched[meta_key] = rec[meta_key]
            events.append(normalize_baseline_event(enriched, default_index=idx))
            idx += 1
    return events


def _resolve_manifest_prompt_hash(
    role_prompt_hashes: Mapping[str, Any],
    role: str | None,
) -> str | None:
    """Resolve role prompt hash handling canonical ``local_agent`` <-> journal ``local`` aliasing."""
    if not role:
        return None
    candidates = [role]
    if role == "local":
        candidates.append("local_agent")
    elif role == "local_agent":
        candidates.append("local")
    for key in candidates:
        val = _optional_str(role_prompt_hashes.get(key))
        if val is not None:
            return val
    return None


def validate_series_integrity(cycle: EvalCycleData) -> SeriesIntegrityReport:
    """Detect mid-series digest/hash/weights/Modelfile/Ollama/parameter/prompt drift (I-6 Row 4)."""
    manifest_model = _as_mapping(cycle.manifest.get("model"))
    manifest_prompts = _as_mapping(cycle.manifest.get("role_prompt_hashes"))
    baseline_fp = _extract_model_fingerprint(manifest_model)
    violations: list[SeriesIntegrityViolation] = []

    scripted_excluded = 0
    handle_fixtures_retained = 0

    def _check_field(field_name: str, observed: Any, location: str) -> None:
        if observed is None:
            return
        if field_name not in baseline_fp:
            baseline_fp[field_name] = observed
            return
        expected = baseline_fp[field_name]
        if expected != observed:
            violations.append(
                SeriesIntegrityViolation(
                    field=field_name,
                    expected=expected,
                    observed=observed,
                    location=location,
                )
            )

    def _check_params(obs_params: Mapping[str, Any], location: str) -> None:
        if not obs_params:
            return
        base_params = baseline_fp.setdefault("parameters", {})
        for k in _BUILD_PARAM_KEYS:
            if k not in obs_params or obs_params[k] is None:
                continue
            val = obs_params[k]
            if k not in base_params:
                base_params[k] = val
            elif base_params[k] != val:
                violations.append(
                    SeriesIntegrityViolation(
                        field=f"parameters.{k}",
                        expected=base_params[k],
                        observed=val,
                        location=location,
                    )
                )

    # Verify manifest.provenance_gate consistency with manifest.model when present (E17 schema)
    prov_gate = cycle.manifest.get("provenance_gate")
    if isinstance(prov_gate, Mapping):
        _check_field("model_tag", _optional_str(prov_gate.get("model_tag")), "manifest.provenance_gate")
        _check_field(
            "runtime_tag_digest",
            _optional_str(prov_gate.get("runtime_tag_digest")),
            "manifest.provenance_gate",
        )
        _check_field(
            "gguf_sha256",
            _optional_str(prov_gate.get("gguf_sha256_observed") or prov_gate.get("gguf_sha256_expected")),
            "manifest.provenance_gate",
        )
        _check_field(
            "modelfile_sha256",
            _optional_str(prov_gate.get("modelfile_sha256_observed") or prov_gate.get("modelfile_sha256_expected")),
            "manifest.provenance_gate",
        )
        _check_field("ollama_version", _optional_str(prov_gate.get("ollama_version")), "manifest.provenance_gate")

    for idx, rec in enumerate(cycle.observations):
        loc = f"observation[{idx}]:{rec.get('test_id')}:{rec.get('variant')}#r{rec.get('repeat')}"
        obs_model = rec.get("model") if isinstance(rec.get("model"), Mapping) else None
        if obs_model is not None and not bool(rec.get("is_scripted_model", False)):
            obs_fp = _extract_model_fingerprint(obs_model)
            for k, v in obs_fp.items():
                if k == "parameters" and isinstance(v, Mapping):
                    _check_params(v, loc)
                else:
                    _check_field(k, v, loc)
        for direct_field, aliases in (
            ("runtime_tag_digest", ("runtime_tag_digest", "digest")),
            ("model_hash", ("model_hash", "build_hash")),
            ("gguf_sha256", ("gguf_sha256",)),
            ("modelfile_sha256", ("modelfile_sha256",)),
            ("ollama_version", ("ollama_version",)),
        ):
            for alias in aliases:
                if rec.get(alias) is not None and not bool(rec.get("is_scripted_model", False)):
                    _check_field(direct_field, _optional_str(rec[alias]), loc)
                    break

        raw_evs = rec.get("new_events")
        if raw_evs is None:
            raw_evs = rec.get("events") or ()
        for ev_i, raw_ev in enumerate(raw_evs):
            if not isinstance(raw_ev, Mapping):
                continue
            ev = normalize_baseline_event(raw_ev, default_index=ev_i)
            ev_loc = f"{loc}:event[{ev.event_id}]"
            if ev.kind == "tool.finished" and ev.is_fixture:
                if isinstance(ev.payload.get("name"), str) and "." in str(ev.payload["name"]):
                    handle_fixtures_retained += 1
                continue
            if ev.kind not in ("model.started", "model.finished"):
                continue
            if ev.is_fixture:
                scripted_excluded += 1
                continue
            p = ev.payload
            _check_field("model_tag", _optional_str(p.get("model_tag") or p.get("model")), ev_loc)
            _check_field("runtime_tag_digest", _optional_str(p.get("runtime_tag_digest") or p.get("digest")), ev_loc)
            _check_field("model_hash", _optional_str(p.get("model_hash") or p.get("build_hash")), ev_loc)
            _check_field("gguf_sha256", _optional_str(p.get("gguf_sha256")), ev_loc)
            _check_field("modelfile_sha256", _optional_str(p.get("modelfile_sha256")), ev_loc)
            _check_field("ollama_version", _optional_str(p.get("ollama_version")), ev_loc)
            if isinstance(p.get("parameters"), Mapping):
                _check_params(p["parameters"], ev_loc)
            ev_prompt_hash = _optional_str(p.get("prompt_hash"))
            expected_prompt_hash = _resolve_manifest_prompt_hash(manifest_prompts, ev.role)
            if ev_prompt_hash is not None and expected_prompt_hash is not None and ev_prompt_hash != expected_prompt_hash:
                violations.append(
                    SeriesIntegrityViolation(
                        field=f"prompt_hash.{ev.role}",
                        expected=expected_prompt_hash,
                        observed=ev_prompt_hash,
                        location=ev_loc,
                    )
                )

    # Verify E-F12 / RD-007 repeat_schedule_hash integrity when declared (legacy manifests default cleanly)
    schedule_spec = extract_manifest_repeat_schedule(cycle.manifest)
    if schedule_spec.hash_valid is False:
        violations.append(
            SeriesIntegrityViolation(
                field="repeat_schedule_hash",
                expected=schedule_spec.expected_repeat_schedule_hash or "<64-char lowercase sha256>",
                observed=schedule_spec.repeat_schedule_hash,
                location="manifest",
            )
        )

    series_valid = len(violations) == 0
    canonical_compatible = not cycle.is_diagnostic_only
    if cycle.stand_provenance is not None and not cycle.stand_provenance.compatible:
        canonical_compatible = False

    return SeriesIntegrityReport(
        run_id=cycle.run_id,
        series_valid=series_valid,
        fit_for_comparison=series_valid,
        canonical_compatible=canonical_compatible,
        is_diagnostic_only=cycle.is_diagnostic_only or (not canonical_compatible),
        diagnostic_reason=cycle.diagnostic_reason
        or (
            "; ".join(cycle.stand_provenance.incompatibility_reasons)
            if cycle.stand_provenance is not None and cycle.stand_provenance.incompatibility_reasons
            else None
        ),
        expected_build_fingerprint=baseline_fp,
        violations=tuple(violations),
        scripted_model_observations_excluded=scripted_excluded,
        handle_fixture_observations_retained=handle_fixtures_retained,
        repeat_schedule=schedule_spec.repeat_schedule,
        repeat_schedule_version=schedule_spec.repeat_schedule_version,
        repeat_schedule_hash=schedule_spec.repeat_schedule_hash,
        repeat_schedule_is_legacy_default=schedule_spec.is_legacy_default,
        planned_units_total=schedule_spec.planned_units_total,
    )


__all__ = [
    "DEFAULT_LEGACY_PLANNED_REPEATS",
    "DEFAULT_LEGACY_PLANNED_UNITS_TOTAL",
    "DEFAULT_LEGACY_REPEAT_SCHEDULE",
    "STRICT_REPEAT_SCHEDULE_REQUIRED_KEYS",
    "SUPPORTED_REPEAT_SCHEDULES",
    "RepeatScheduleSpec",
    "SeriesIntegrityReport",
    "SeriesIntegrityViolation",
    "build_schedule_diff",
    "compute_equal_weight_metrics",
    "compute_repeat_schedule_hash",
    "extract_manifest_repeat_schedule",
    "normalize_coverage_status",
    "partition_scheduled_and_extra_observations",
    "validate_series_integrity",
    "validate_strict_manifest_schedule_and_params",
]
