"""Offline unit tests for Wave I-13 (O-06 06.2 / 06.7 / O-06-T01 / O-06-T02 / O-06-T09).

Covers:
1. Strict RD-007 repeat-schedule validation (``extract_manifest_repeat_schedule(..., strict=True)``)
   against Group E canonical ``3-2-1`` (489 runs) & promoted ``3-2-1`` (521 runs) hashes, custom
   closed-split versioned maps, all 7 raw required keys, strict int/bool/float type rejection,
   secret-safe ``hash:`` alias resolution, stale-hash mutation rejection (map, totals, sum-preserving
   per-repeat tampering), and ``validate_strict_manifest_schedule_and_params`` (temperature, stream,
   seeds, model_tag, runtime_tag_digest).
2. 100% backward compatibility (``strict=False``) on archived ``runs/e19-a10-qwen38-27b`` and
   ``runs/e17-qwen38-27b`` legacy manifests vs strict rejection under ``strict=True``.
3. Start-anchored GPU observation normalization & cycle cost accounting
   (``build_gpu_observations_from_model_events``, ``compute_gpu_cost``, ``summarize_cycle_gpu_costs``):
   unterminated attempts yielding ``1/2`` coverage with ``total_cost_usd=None`` and confirmed lower
   bound ``known_cost_usd``, redelivery deduplication (zero double-counting), conflicting duplicates,
   ``gpu_complete=False`` handling, orphan ``model.finished`` preservation, ``planned``/``extra``/``judge``
   bucket separation + per-role & per-repeat breakdowns, and measured idle ``0 ns`` vs missing distinction.
"""

from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path
from typing import Any

import pytest

import stackhand.inference as inference_pkg
import stackhand.inference.baseline as baseline_mod
from stackhand.eval.judge import JudgeManifestConfig
from stackhand.eval.repeat_schedule import (
    SCHEDULE_321_REMAINING_ADD_E2E_1X,
    resolve_repeat_schedule,
)
from stackhand.eval.repeat_schedule import (
    compute_repeat_schedule_hash as eval_compute_repeat_schedule_hash,
)
from stackhand.eval.results import (
    build_reproducible_manifest,
    load_model_identity_from_stand_report,
    validate_reproducible_manifest,
)
from stackhand.inference import (
    DEFAULT_GPU_HOURLY_RATE_USD,
    GPU_MEASUREMENT_SOURCE,
    STRICT_REPEAT_SCHEDULE_REQUIRED_KEYS,
    GpuMeasurementObservation,
    RepeatScheduleSpec,
    RunBuildIdentity,
    assert_adr008_artifact_clean,
    build_gpu_observations_from_model_events,
    compute_gpu_cost,
    compute_repeat_schedule_hash,
    extract_manifest_repeat_schedule,
    get_build_profile,
    summarize_cycle_gpu_costs,
    validate_strict_manifest_schedule_and_params,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
E19_27B_MANIFEST_PATH = REPO_ROOT / "runs" / "e19-a10-qwen38-27b" / "manifest.json"
E17_27B_MANIFEST_PATH = REPO_ROOT / "runs" / "e17-qwen38-27b" / "manifest.json"

EXPECTED_CANONICAL_321_HASH_PREFIX = "75f54805"
EXPECTED_PROMOTED_521_HASH_PREFIX = "68b033de"
LEADER_MODEL_TAG = "stackhand-qwen38-27b:q8"
LEADER_DIGEST = "fc2c2411d9ff75b1c256321f77b6bbfd0a6048cb44fe19b2fba4d959d94d486b"
LEADER_CANDIDATE_ID = "qwen38-27b"


def _load_v05_selected_leaves() -> list[dict[str, Any]]:
    raw = json.loads(E19_27B_MANIFEST_PATH.read_text(encoding="utf-8"))
    leaves = raw["selection"]["selected_leaves"]
    assert isinstance(leaves, list) and len(leaves) == 154
    return copy.deepcopy(leaves)


def _build_canonical_321_manifest(
    *,
    promoted_to_3x: tuple[str, ...] = (),
) -> tuple[dict[str, Any], str]:
    """Build a complete locked O-06 manifest using Group E's canonical ``resolve_repeat_schedule``."""
    leaves = _load_v05_selected_leaves()
    applicable_variants = {
        str(leaf["test_id"]): len(leaf.get("applicable_variants") or ["default"])
        for leaf in leaves
    }
    test_hashes = {str(leaf["test_id"]): str(leaf["test_hash"]) for leaf in leaves}

    eval_spec = resolve_repeat_schedule(
        "3-2-1",
        applicable_test_variants=applicable_variants,
        promoted_to_3x=promoted_to_3x,
    )
    fields = eval_spec.to_manifest_fields(test_hashes=test_hashes, escape_secret_keys=True)

    manifest: dict[str, Any] = {
        "run_id": "o06-27b-canonical" if not promoted_to_3x else "o06-27b-promoted",
        "selection": {
            "portion": "minimum",
            "repeats": eval_spec.max_planned_repeats,
            "selected_leaves": leaves,
        },
        "seeds": {
            "chain/01": {"1": 11, "2": 22, "3": 33},
            "init/e2e/1c-site/01-no-question": {"1": 101, "2": 102, "3": 103},
        },
        "model": {
            "candidate_id": LEADER_CANDIDATE_ID,
            "model_tag": LEADER_MODEL_TAG,
            "version": LEADER_MODEL_TAG,
            "runtime_tag_digest": LEADER_DIGEST,
            "sampling_params": {
                "num_ctx": 65536,
                "num_predict": 8192,
                "temperature": 1.0,
                "top_p": 0.95,
                "top_k": 20,
                "think": "low",
                "truncate": False,
                "stream": False,
            },
            "parameters": {
                "num_ctx": 65536,
                "num_predict": 8192,
                "temperature": 1.0,
                "top_p": 0.95,
                "top_k": 20,
                "think": "low",
                "truncate": False,
                "stream": False,
                "seed": 11,
            },
        },
        "provenance_gate": {
            "candidate_id": LEADER_CANDIDATE_ID,
            "model_tag": LEADER_MODEL_TAG,
            "runtime_tag_digest": LEADER_DIGEST,
        },
        **fields,
    }
    return manifest, eval_spec.repeat_schedule_hash


def _build_small_strict_manifest() -> dict[str, Any]:
    """Build a compact valid strict manifest (3 custom tests x 2 variants -> 6+4+2 = 12 runs)."""
    ssh_tid = "closed/holdout/01-ssh-key-check"
    ssh_hash = "b" * 64
    logical_rbt = {
        "closed/holdout/01-network-diag": 3,
        "closed/holdout/02-service-logs": 2,
        ssh_tid: 1,
    }
    sanitized_rbt = {
        "closed/holdout/01-network-diag": 3,
        "closed/holdout/02-service-logs": 2,
        f"hash:{ssh_hash}": 1,
    }
    sched_hash = compute_repeat_schedule_hash(
        repeat_schedule="3-2-1",
        repeat_schedule_version="closed-2026.1",
        promoted_to_3x=[],
        repeats_by_test_id=logical_rbt,
    )
    return {
        "run_id": "o06-closed-holdout",
        "repeat_schedule": "3-2-1",
        "repeat_schedule_version": "closed-2026.1",
        "repeat_schedule_hash": sched_hash,
        "promoted_to_3x": [],
        "repeats_by_test_id": sanitized_rbt,
        "planned_runs_by_repeat": {"1": 6, "2": 4, "3": 2},
        "planned_units_total": 12,
        "selection": {
            "selected_leaves": [
                {
                    "test_id": "closed/holdout/01-network-diag",
                    "test_hash": "1" * 64,
                    "applicable_variants": ["default", "alt"],
                },
                {
                    "test_id": "closed/holdout/02-service-logs",
                    "test_hash": "2" * 64,
                    "applicable_variants": ["default", "alt"],
                },
                {
                    "test_id": ssh_tid,
                    "test_hash": ssh_hash,
                    "applicable_variants": ["default", "alt"],
                },
            ]
        },
        "seeds": {
            "closed/holdout/01-network-diag": {"1": 11, "2": 12, "3": 13},
            "closed/holdout/02-service-logs": {"1": 21, "2": 22},
            f"hash:{ssh_hash}": {"1": 31},
        },
        "model": {
            "candidate_id": LEADER_CANDIDATE_ID,
            "model_tag": LEADER_MODEL_TAG,
            "version": LEADER_MODEL_TAG,
            "runtime_tag_digest": LEADER_DIGEST,
            "sampling_params": {
                "temperature": 1.0,
                "stream": False,
                "truncate": False,
            },
            "parameters": {
                "temperature": 1.0,
                "stream": False,
                "truncate": False,
                "seed": 11,
            },
        },
    }


def _make_model_started(
    *,
    event_id: str,
    scope_id: str = "sess-o06-1",
    model_call_id: str | None = "mc-1",
    attempt_no: int = 1,
    seq: int = 1,
    role: str = "orchestrator",
    repeat: int | None = 1,
    is_fixture: bool = False,
    attempt_id: str | None = None,
    category: str | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {"attempt_no": attempt_no, "model": LEADER_MODEL_TAG}
    if attempt_id is not None:
        payload["attempt_id"] = attempt_id
    if category is not None:
        payload["category"] = category
    ev: dict[str, Any] = {
        "event_id": event_id,
        "scope_kind": "session",
        "scope_id": scope_id,
        "seq": seq,
        "kind": "model.started",
        "role": role,
        "model_call_id": model_call_id,
        "attempt_no": attempt_no,
        "is_fixture": is_fixture,
        "payload": payload,
    }
    if repeat is not None:
        ev["repeat"] = repeat
    return ev


def _make_model_finished(
    *,
    event_id: str,
    scope_id: str = "sess-o06-1",
    model_call_id: str | None = "mc-1",
    attempt_no: int = 1,
    seq: int = 2,
    role: str = "orchestrator",
    repeat: int | None = 1,
    active_gpu_time_ns: int | None = 1_800_000_000,
    gpu_complete: bool | None = True,
    gpu_source: str | None = GPU_MEASUREMENT_SOURCE,
    gpu_missing_reason: str | None = None,
    elapsed_ns: int = 2_500_000_000,
    is_fixture: bool = False,
    attempt_id: str | None = None,
    category: str | None = None,
    include_legacy_gpu_ns: bool = False,
    extra_payload: dict[str, Any] | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "attempt_no": attempt_no,
        "status": "ok",
        "elapsed_ns": elapsed_ns,
        "prompt_eval_duration": 200_000_000,
        "eval_duration": 1_800_000_000,
        "load_duration": 0,
        "total_duration": 2_000_000_000,
    }
    if active_gpu_time_ns is not None:
        payload["active_gpu_time_ns"] = active_gpu_time_ns
        if include_legacy_gpu_ns:
            payload["gpu_ns"] = active_gpu_time_ns
    if gpu_complete is not None:
        payload["gpu_complete"] = gpu_complete
    if gpu_source is not None:
        payload["gpu_source"] = gpu_source
    if gpu_missing_reason is not None:
        payload["gpu_missing_reason"] = gpu_missing_reason
    if attempt_id is not None:
        payload["attempt_id"] = attempt_id
    if category is not None:
        payload["category"] = category
    if extra_payload:
        payload.update(extra_payload)
    ev: dict[str, Any] = {
        "event_id": event_id,
        "scope_kind": "session",
        "scope_id": scope_id,
        "seq": seq,
        "kind": "model.finished",
        "role": role,
        "model_call_id": model_call_id,
        "attempt_no": attempt_no,
        "is_fixture": is_fixture,
        "payload": payload,
    }
    if repeat is not None:
        ev["repeat"] = repeat
    return ev


# ---------------------------------------------------------------------------
# 1. Strict Repeat-Schedule Validation (O-06 06.2 / O-06-T01 / O-06-T02)
# ---------------------------------------------------------------------------


def test_public_exports_identical_between_package_and_baseline() -> None:
    """All Wave I-13 exports are exposed identically via stackhand.inference and baseline."""
    assert inference_pkg.STRICT_REPEAT_SCHEDULE_REQUIRED_KEYS is baseline_mod.STRICT_REPEAT_SCHEDULE_REQUIRED_KEYS
    assert inference_pkg.validate_strict_manifest_schedule_and_params is baseline_mod.validate_strict_manifest_schedule_and_params
    assert inference_pkg.build_gpu_observations_from_model_events is baseline_mod.build_gpu_observations_from_model_events
    assert inference_pkg.summarize_cycle_gpu_costs is baseline_mod.summarize_cycle_gpu_costs
    assert len(STRICT_REPEAT_SCHEDULE_REQUIRED_KEYS) == 7


def test_strict_valid_canonical_321_and_promoted_521_match_group_e_hashes() -> None:
    """O-06-T01: Canonical 3-2-1 (489) and all-9-promoted 3-2-1 (521) pass strict=True and match Group E hashes."""
    man_489, hash_489 = _build_canonical_321_manifest()
    assert hash_489.startswith(EXPECTED_CANONICAL_321_HASH_PREFIX)
    # Confirm secret-safe hash: escaping is actually exercised on ssh-key test IDs!
    assert any(k.startswith("hash:") for k in man_489["repeats_by_test_id"])

    spec_489 = extract_manifest_repeat_schedule(man_489, strict=True)
    assert isinstance(spec_489, RepeatScheduleSpec)
    assert spec_489.repeat_schedule == "3-2-1"
    assert spec_489.repeat_schedule_version == "1"
    assert spec_489.repeat_schedule_hash == hash_489
    assert spec_489.expected_repeat_schedule_hash == hash_489
    assert spec_489.hash_valid is True
    assert spec_489.is_legacy_default is False
    assert spec_489.planned_runs_by_repeat == {"1": 215, "2": 199, "3": 75}
    assert spec_489.planned_units_total == 489
    assert spec_489.planned_repeats == 3
    assert len(spec_489.repeats_by_test_id) == 154
    assert spec_489.repeats_by_test_id["main/node-isolate/local/error-formulation/01-ssh-key-rejected"] == 2
    assert spec_489.repeats_by_test_id["main/node-isolate/orchestrator/clarify/04-c-ssh-key-rejected"] == 3
    assert_adr008_artifact_clean(spec_489.to_dict(), context="strict_321_489_spec")

    validated_489 = validate_strict_manifest_schedule_and_params(
        man_489,
        expected_model_tag=LEADER_MODEL_TAG,
        expected_digest=LEADER_DIGEST,
        expected_candidate_id=LEADER_CANDIDATE_ID,
    )
    assert validated_489.planned_units_total == 489

    # Promoted: all 9 remaining 1x add-server E2E promoted -> 215 + 215 + 91 = 521
    man_521, hash_521 = _build_canonical_321_manifest(
        promoted_to_3x=SCHEDULE_321_REMAINING_ADD_E2E_1X
    )
    assert hash_521.startswith(EXPECTED_PROMOTED_521_HASH_PREFIX)
    spec_521 = extract_manifest_repeat_schedule(man_521, strict=True)
    assert spec_521.repeat_schedule_hash == hash_521
    assert spec_521.planned_runs_by_repeat == {"1": 215, "2": 215, "3": 91}
    assert spec_521.planned_units_total == 521
    assert len(spec_521.promoted_to_3x) == 9
    for tid in SCHEDULE_321_REMAINING_ADD_E2E_1X:
        assert spec_521.repeats_by_test_id[tid] == 3

    # Verify Group I compute_repeat_schedule_hash matches Group E regardless of promoted_to_3x order.
    reversed_promoted = list(reversed(SCHEDULE_321_REMAINING_ADD_E2E_1X))
    i_hash = compute_repeat_schedule_hash(
        repeat_schedule="3-2-1",
        repeat_schedule_version="1",
        promoted_to_3x=reversed_promoted,
        repeats_by_test_id=spec_521.repeats_by_test_id,
    )
    e_hash = eval_compute_repeat_schedule_hash(
        "3-2-1",
        spec_521.repeats_by_test_id,
        reversed_promoted,
        version="1",
    )
    assert i_hash == e_hash == hash_521


def test_strict_custom_closed_split_schedule_and_resume_drift_rejection() -> None:
    """O-06-T02: Custom/closed-split 3 tests x 2 variants (6+4+2=12) passes strict=True; drift rejected."""
    manifest = _build_small_strict_manifest()
    spec = extract_manifest_repeat_schedule(manifest, strict=True)
    assert spec.repeat_schedule == "3-2-1"
    assert spec.repeat_schedule_version == "closed-2026.1"
    assert spec.planned_runs_by_repeat == {"1": 6, "2": 4, "3": 2}
    assert spec.planned_units_total == 12
    assert spec.planned_repeats == 3
    assert spec.repeats_by_test_id == {
        "closed/holdout/01-network-diag": 3,
        "closed/holdout/01-ssh-key-check": 1,
        "closed/holdout/02-service-logs": 2,
    }
    assert_adr008_artifact_clean(spec.to_dict(), context="strict_custom_closed_split")

    # Mutate 1 test's repeat count under stale hash -> REJECTED!
    mutated_stale = copy.deepcopy(manifest)
    mutated_stale["repeats_by_test_id"]["closed/holdout/02-service-logs"] = 3
    with pytest.raises(ValueError, match="repeat_schedule_hash mismatch"):
        extract_manifest_repeat_schedule(mutated_stale, strict=True)

    # Even if attacker re-hashes a modified resume schedule, cross-check against locked initial plan REJECTS!
    mutated_rehashed = copy.deepcopy(manifest)
    mutated_rehashed["repeats_by_test_id"]["closed/holdout/02-service-logs"] = 3
    mutated_rehashed["planned_runs_by_repeat"] = {"1": 6, "2": 4, "3": 4}
    mutated_rehashed["planned_units_total"] = 14
    new_logical = {**spec.repeats_by_test_id, "closed/holdout/02-service-logs": 3}
    mutated_rehashed["repeat_schedule_hash"] = compute_repeat_schedule_hash(
        repeat_schedule="3-2-1",
        repeat_schedule_version="closed-2026.1",
        promoted_to_3x=[],
        repeats_by_test_id=new_logical,
    )
    # Self-consistent in isolation, but rejected against locked expected plan on --resume!
    assert extract_manifest_repeat_schedule(mutated_rehashed, strict=True).planned_units_total == 14
    with pytest.raises(ValueError, match="expected plan"):
        extract_manifest_repeat_schedule(
            mutated_rehashed,
            strict=True,
            expected_repeat_schedule_hash=spec.repeat_schedule_hash,
            expected_repeats_by_test_id=spec.repeats_by_test_id,
        )


@pytest.mark.parametrize("required_key", STRICT_REPEAT_SCHEDULE_REQUIRED_KEYS)
@pytest.mark.parametrize("mode", ["missing", "null"])
def test_strict_rejects_each_missing_or_null_required_key(required_key: str, mode: str) -> None:
    """O-06-T01: All 7 raw to_manifest_fields keys MUST be present and non-null before normalization."""
    manifest = _build_small_strict_manifest()
    if mode == "missing":
        del manifest[required_key]
    else:
        manifest[required_key] = None

    with pytest.raises(ValueError, match=required_key):
        extract_manifest_repeat_schedule(manifest, strict=True)


def test_strict_rejects_empty_map_malformed_hash_and_unresolved_alias() -> None:
    """O-06-T01: Reject empty repeats_by_test_id, malformed hash, unresolved hash: alias, bad promoted_to_3x."""
    base = _build_small_strict_manifest()

    # Empty repeats_by_test_id: {}
    empty_rbt = copy.deepcopy(base)
    empty_rbt["repeats_by_test_id"] = {}
    with pytest.raises(ValueError, match="repeats_by_test_id must be a non-empty Mapping"):
        extract_manifest_repeat_schedule(empty_rbt, strict=True)

    # Non-mapping repeats_by_test_id
    list_rbt = copy.deepcopy(base)
    list_rbt["repeats_by_test_id"] = [{"test_id": "a", "planned_repeats": 1}]
    with pytest.raises(ValueError, match="repeats_by_test_id must be a non-empty Mapping"):
        extract_manifest_repeat_schedule(list_rbt, strict=True)

    # Empty planned_runs_by_repeat
    empty_pbr = copy.deepcopy(base)
    empty_pbr["planned_runs_by_repeat"] = {}
    with pytest.raises(ValueError, match="planned_runs_by_repeat must be a non-empty Mapping"):
        extract_manifest_repeat_schedule(empty_pbr, strict=True)

    # Malformed hashes: short, uppercase, non-hex, empty
    for bad_hash in ("", "abc123", "A" * 64, "g" * 64, 12345):
        m_hash = copy.deepcopy(base)
        m_hash["repeat_schedule_hash"] = bad_hash
        with pytest.raises(ValueError, match="repeat_schedule_hash"):
            extract_manifest_repeat_schedule(m_hash, strict=True)

    # Unresolved hash: alias (remove selected_leaves so hash: cannot be decoded!)
    unresolved = copy.deepcopy(base)
    del unresolved["selection"]
    with pytest.raises(ValueError, match="unresolved secret-safe hash alias"):
        extract_manifest_repeat_schedule(unresolved, strict=True)

    # Duplicate logical test_id via both literal and hash:sha256(test_id)
    dup_alias = copy.deepcopy(base)
    tid_a = "closed/holdout/01-network-diag"
    dup_alias["repeats_by_test_id"][f"hash:{hashlib.sha256(tid_a.encode('utf-8')).hexdigest()}"] = 3
    with pytest.raises(ValueError, match="duplicate logical test_id"):
        extract_manifest_repeat_schedule(dup_alias, strict=True)

    # Duplicate promoted_to_3x
    dup_prom = copy.deepcopy(base)
    dup_prom["promoted_to_3x"] = ["closed/holdout/01-network-diag", "closed/holdout/01-network-diag"]
    with pytest.raises(ValueError, match="duplicate test_id"):
        extract_manifest_repeat_schedule(dup_prom, strict=True)

    # Non-list promoted_to_3x (bare string)
    str_prom = copy.deepcopy(base)
    str_prom["promoted_to_3x"] = "closed/holdout/01-network-diag"
    with pytest.raises(ValueError, match="promoted_to_3x must be a list or tuple"):
        extract_manifest_repeat_schedule(str_prom, strict=True)

    # Promoted test whose repeat count is NOT 3 (even with matching hash!)
    bad_prom_rep = copy.deepcopy(base)
    bad_prom_rep["promoted_to_3x"] = ["closed/holdout/02-service-logs"]
    bad_prom_rep["repeat_schedule_hash"] = compute_repeat_schedule_hash(
        repeat_schedule="3-2-1",
        repeat_schedule_version="closed-2026.1",
        promoted_to_3x=["closed/holdout/02-service-logs"],
        repeats_by_test_id={
            "closed/holdout/01-network-diag": 3,
            "closed/holdout/01-ssh-key-check": 1,
            "closed/holdout/02-service-logs": 2,
        },
    )
    with pytest.raises(ValueError, match="must have repeat count 3"):
        extract_manifest_repeat_schedule(bad_prom_rep, strict=True)

    # Unsupported repeat_schedule mode
    bad_mode = copy.deepcopy(base)
    bad_mode["repeat_schedule"] = "4x"
    with pytest.raises(ValueError, match="unsupported repeat_schedule"):
        extract_manifest_repeat_schedule(bad_mode, strict=True)


def test_strict_rejects_mutated_map_and_sums_under_stale_hash() -> None:
    """O-06-T01: Reject mutated repeats_by_test_id, planned_units_total, and sum-breaking/sum-preserving planned_runs_by_repeat."""
    man_489, _ = _build_canonical_321_manifest()

    # 1. Mutated repeats_by_test_id under stale hash
    m1 = copy.deepcopy(man_489)
    m1["repeats_by_test_id"]["chain/01"] = 2
    with pytest.raises(ValueError, match="repeat_schedule_hash mismatch"):
        extract_manifest_repeat_schedule(m1, strict=True)

    # 2. Mutated planned_units_total under stale hash (489 -> 490)
    m2 = copy.deepcopy(man_489)
    m2["planned_units_total"] = 490
    with pytest.raises(ValueError, match="planned_units_total does not match"):
        extract_manifest_repeat_schedule(m2, strict=True)

    # 3. Mutated planned_runs_by_repeat (sum-breaking: R1 215 -> 216) under stale hash
    m3 = copy.deepcopy(man_489)
    m3["planned_runs_by_repeat"]["1"] = 216
    with pytest.raises(ValueError, match="planned_units_total does not match"):
        extract_manifest_repeat_schedule(m3, strict=True)

    # 4. Mutated planned_runs_by_repeat (SUM-PRESERVING: R1 214, R2 200, R3 75 -> sum STILL 489!)
    m4 = copy.deepcopy(man_489)
    m4["planned_runs_by_repeat"] = {"1": 214, "2": 200, "3": 75}
    assert sum(m4["planned_runs_by_repeat"].values()) == 489
    with pytest.raises(ValueError, match="planned_runs_by_repeat mismatch against selection.selected_leaves"):
        extract_manifest_repeat_schedule(m4, strict=True)

    # 5. Missing repeat key ("2") in planned_runs_by_repeat
    m5 = copy.deepcopy(man_489)
    m5["planned_runs_by_repeat"] = {"1": 414, "3": 75}
    with pytest.raises(ValueError, match="planned_runs_by_repeat keys mismatch"):
        extract_manifest_repeat_schedule(m5, strict=True)

    # 6. selection.selected_leaves contains a test_id missing from repeats_by_test_id
    m6 = _build_small_strict_manifest()
    m6["selection"]["selected_leaves"].append(
        {"test_id": "closed/holdout/99-unmapped", "test_hash": "9" * 64, "applicable_variants": ["default"]}
    )
    with pytest.raises(ValueError, match="missing from repeats_by_test_id"):
        extract_manifest_repeat_schedule(m6, strict=True)

    # 7. Empty selection.selected_leaves: [] rejected when explicitly present
    m7 = _build_small_strict_manifest()
    m7["selection"]["selected_leaves"] = []
    with pytest.raises(ValueError, match="selected_leaves must be non-empty"):
        extract_manifest_repeat_schedule(m7, strict=True)


def test_strict_rejects_bool_and_float_masquerading_as_int_in_schedule() -> None:
    """O-06-T01: Strictly reject bool (True/False) and float (3.0/215.0/489.0) masquerading as int."""
    base = _build_small_strict_manifest()

    for bad_val in (True, False, 3.0, 1.0, 0, -1, "3"):
        m = copy.deepcopy(base)
        m["repeats_by_test_id"]["closed/holdout/01-network-diag"] = bad_val
        with pytest.raises(ValueError, match="repeats_by_test_id"):
            extract_manifest_repeat_schedule(m, strict=True)

    for bad_val in (True, False, 6.0, -1, "6"):
        m = copy.deepcopy(base)
        m["planned_runs_by_repeat"]["1"] = bad_val
        with pytest.raises(ValueError, match="planned_runs_by_repeat"):
            extract_manifest_repeat_schedule(m, strict=True)

    # Non-canonical repeat keys (int 1, "01", "0")
    for bad_key in (1, "01", "0"):
        m = copy.deepcopy(base)
        m["planned_runs_by_repeat"] = {bad_key: 6, "2": 4, "3": 2}
        with pytest.raises(ValueError, match="planned_runs_by_repeat key"):
            extract_manifest_repeat_schedule(m, strict=True)

    for bad_total in (True, False, 12.0, 0, -12, "12"):
        m = copy.deepcopy(base)
        m["planned_units_total"] = bad_total
        with pytest.raises(ValueError, match="planned_units_total"):
            extract_manifest_repeat_schedule(m, strict=True)


def test_validate_strict_manifest_params_rejects_bad_temp_stream_seed_tag_digest() -> None:
    """O-06-T01: validate_strict_manifest_schedule_and_params rejects temp<=0, stream=0, float/bool seeds, tag/digest drift."""
    base = _build_small_strict_manifest()

    # Positive check passes cleanly
    spec = validate_strict_manifest_schedule_and_params(
        base,
        expected_model_tag=LEADER_MODEL_TAG,
        expected_digest=LEADER_DIGEST,
        expected_candidate_id=LEADER_CANDIDATE_ID,
    )
    assert spec.planned_units_total == 12

    # 1. Non-positive / missing / bool temperature rejected
    for bad_temp in (0, 0.0, -0.5, True, False, "1.0", float("nan")):
        m = copy.deepcopy(base)
        m["model"]["sampling_params"]["temperature"] = bad_temp
        m["model"]["parameters"]["temperature"] = bad_temp
        with pytest.raises(ValueError, match="temperature"):
            validate_strict_manifest_schedule_and_params(m)

    m_no_temp = copy.deepcopy(base)
    del m_no_temp["model"]["sampling_params"]["temperature"]
    del m_no_temp["model"]["parameters"]["temperature"]
    with pytest.raises(ValueError, match="missing temperature"):
        validate_strict_manifest_schedule_and_params(m_no_temp)

    # 2. stream given as int 0 (or 1 / "false") instead of False rejected!
    for bad_stream in (0, 1, "false", None):
        m = copy.deepcopy(base)
        m["model"]["sampling_params"]["stream"] = bad_stream
        with pytest.raises(ValueError, match="stream"):
            validate_strict_manifest_schedule_and_params(m)

    # truncate given as int 0 instead of False rejected!
    m_trunc = copy.deepcopy(base)
    m_trunc["model"]["parameters"]["truncate"] = 0
    with pytest.raises(ValueError, match="truncate"):
        validate_strict_manifest_schedule_and_params(m_trunc)

    # 3. Float 11.0 or bool True/False masquerading as integer seed rejected everywhere!
    for bad_seed in (11.0, True, False, "11", -1):
        m_seeds = copy.deepcopy(base)
        m_seeds["seeds"]["closed/holdout/01-network-diag"]["1"] = bad_seed
        with pytest.raises(ValueError, match="seed"):
            validate_strict_manifest_schedule_and_params(m_seeds)

        m_param_seed = copy.deepcopy(base)
        m_param_seed["model"]["parameters"]["seed"] = bad_seed
        with pytest.raises(ValueError, match="seed"):
            validate_strict_manifest_schedule_and_params(m_param_seed)

        m_leaf_seed = copy.deepcopy(base)
        m_leaf_seed["selection"]["selected_leaves"][0]["seed"] = bad_seed
        with pytest.raises(ValueError, match="seed"):
            validate_strict_manifest_schedule_and_params(m_leaf_seed)

    # 4. Wrong model_tag, swapped runtime_tag_digest, wrong candidate_id rejected!
    with pytest.raises(ValueError, match="model_tag mismatch"):
        validate_strict_manifest_schedule_and_params(
            base,
            expected_model_tag="stackhand-qwen36-35b-a3b:q8",
        )

    m_swapped_digest = copy.deepcopy(base)
    m_swapped_digest["model"]["runtime_tag_digest"] = "0" * 64
    with pytest.raises(ValueError, match="runtime_tag_digest mismatch"):
        validate_strict_manifest_schedule_and_params(
            m_swapped_digest,
            expected_model_tag=LEADER_MODEL_TAG,
            expected_digest=LEADER_DIGEST,
        )

    with pytest.raises(ValueError, match="candidate_id mismatch"):
        validate_strict_manifest_schedule_and_params(
            base,
            expected_candidate_id="qwen36-35b-a3b-r38",
        )


def _build_real_eval_321_manifest(
    *,
    model_override: dict[str, Any] | None = None,
    use_build_identity: bool = False,
) -> dict[str, Any]:
    """Build a genuine cross-group manifest via Group E ``build_reproducible_manifest`` + Group I ``get_build_profile``."""
    leaves = _load_v05_selected_leaves()
    applicable_variants = {
        str(leaf["test_id"]): len(leaf.get("applicable_variants") or ["default"])
        for leaf in leaves
    }
    eval_spec = resolve_repeat_schedule("3-2-1", applicable_test_variants=applicable_variants)
    seeds: dict[str, dict[str, int]] = {}
    for idx, leaf in enumerate(leaves, start=1):
        tid = str(leaf["test_id"])
        k_i = eval_spec.planned_repeats_for(tid)
        seeds[tid] = {str(r): idx * 100 + r for r in range(1, k_i + 1)}

    profile = get_build_profile(LEADER_CANDIDATE_ID)
    profile_with_digest = profile.with_runtime_tag_digest(LEADER_DIGEST)
    build_identity = (
        RunBuildIdentity.from_profile(profile, seed=11, runtime_tag_digest=LEADER_DIGEST)
        if use_build_identity
        else None
    )
    return build_reproducible_manifest(
        run_id="o06-cp02-cross-group-regression",
        portion="minimum",
        modes=("node-isolate", "e2e", "chain"),
        selected_leaves=leaves,
        repeats=eval_spec.max_planned_repeats,
        seeds=seeds,
        dataset_hash="a" * 64,
        role_prompt_hashes={
            "orchestrator": "1" * 64,
            "local_agent": "2" * 64,
            "inspector": "3" * 64,
            "curator": "4" * 64,
        },
        model=model_override,
        build_identity=build_identity,
        build_profile=profile if use_build_identity else profile_with_digest,
        judge_config=JudgeManifestConfig(codex_cli_version="0.172.0"),
        repeat_schedule_spec=eval_spec,
    )


def test_real_build_reproducible_manifest_passes_strict_validator_with_quantization_version() -> None:
    """Wave I-13b / CP-O2 Peer Bug #1: real ``build_reproducible_manifest`` (version='Q8_0') passes strict gate cleanly."""
    # 1. Default build_reproducible_manifest(..., build_profile=get_build_profile("qwen38-27b"))
    manifest_default = _build_real_eval_321_manifest()
    assert validate_reproducible_manifest(manifest_default, require_live_model_digest=True).ok is True
    assert manifest_default["model"]["model_tag"] == LEADER_MODEL_TAG
    assert manifest_default["model"]["version"] == "Q8_0"
    assert "quantization" not in manifest_default["model"]

    spec_default = validate_strict_manifest_schedule_and_params(
        manifest_default,
        expected_model_tag=LEADER_MODEL_TAG,
        expected_digest=LEADER_DIGEST,
        expected_candidate_id=LEADER_CANDIDATE_ID,
        expected_repeat_schedule="3-2-1",
    )
    assert spec_default.planned_units_total == 489
    assert spec_default.planned_runs_by_repeat == {"1": 215, "2": 199, "3": 75}
    assert spec_default.repeat_schedule_hash is not None
    assert spec_default.repeat_schedule_hash.startswith(EXPECTED_CANONICAL_321_HASH_PREFIX)

    # 2. Explicit quantization="Q8_0" alongside version="Q8_0" and model_tag="stackhand-qwen38-27b:q8"
    manifest_quant = _build_real_eval_321_manifest(model_override={"quantization": "Q8_0"})
    assert manifest_quant["model"]["model_tag"] == LEADER_MODEL_TAG
    assert manifest_quant["model"]["version"] == "Q8_0"
    assert manifest_quant["model"]["quantization"] == "Q8_0"
    spec_quant = validate_strict_manifest_schedule_and_params(
        manifest_quant,
        expected_model_tag=LEADER_MODEL_TAG,
        expected_digest=LEADER_DIGEST,
        expected_candidate_id=LEADER_CANDIDATE_ID,
        expected_repeat_schedule="3-2-1",
    )
    assert spec_quant.planned_units_total == 489

    # 3. With RunBuildIdentity + BuildProfile (matches admission / replay / test_o06_strict_eval)
    manifest_with_bid = _build_real_eval_321_manifest(use_build_identity=True)
    assert manifest_with_bid["model"]["model_tag"] == LEADER_MODEL_TAG
    assert manifest_with_bid["model"]["version"] == "Q8_0"
    spec_bid = validate_strict_manifest_schedule_and_params(
        manifest_with_bid,
        expected_model_tag=LEADER_MODEL_TAG,
        expected_digest=LEADER_DIGEST,
        expected_candidate_id=LEADER_CANDIDATE_ID,
        expected_repeat_schedule="3-2-1",
    )
    assert spec_bid.planned_units_total == 489

    # 4. With real stand report model identity overlay
    stand_model = load_model_identity_from_stand_report(
        REPO_ROOT / "models" / "inference" / "stand_reports" / "qwen38-27b.json",
        profile=get_build_profile(LEADER_CANDIDATE_ID),
    )
    assert stand_model["model_tag"] == LEADER_MODEL_TAG
    manifest_stand = _build_real_eval_321_manifest(model_override=stand_model)
    assert manifest_stand["model"]["version"] == "Q8_0"
    spec_stand = validate_strict_manifest_schedule_and_params(
        manifest_stand,
        expected_model_tag=LEADER_MODEL_TAG,
        expected_digest=str(manifest_stand["model"]["runtime_tag_digest"]),
        expected_candidate_id=LEADER_CANDIDATE_ID,
        expected_repeat_schedule="3-2-1",
    )
    assert spec_stand.planned_units_total == 489


def test_real_build_reproducible_manifest_rejects_conflicting_version_tag_and_missing_model_tag() -> None:
    """Wave I-13b / CP-O2 Peer Bug #1: reject conflicting tag in version, missing model_tag with Q8_0/wrong tag, and wrong model_tag."""
    base = _build_real_eval_321_manifest(model_override={"quantization": "Q8_0"})
    wrong_tag = "stackhand-qwen36-35b-a3b:q8-r38"

    # 1. Conflicting Ollama tag string in model.version MUST still be rejected!
    m_conflict_ver = copy.deepcopy(base)
    m_conflict_ver["model"]["version"] = wrong_tag
    with pytest.raises(ValueError, match="model.version mismatch"):
        validate_strict_manifest_schedule_and_params(
            m_conflict_ver,
            expected_model_tag=LEADER_MODEL_TAG,
            expected_digest=LEADER_DIGEST,
            expected_repeat_schedule="3-2-1",
        )

    # 2. Missing model_tag + model.version="Q8_0" MUST be rejected!
    m_no_tag_quant = copy.deepcopy(base)
    del m_no_tag_quant["model"]["model_tag"]
    assert m_no_tag_quant["model"]["version"] == "Q8_0"
    with pytest.raises(ValueError, match="model.version mismatch"):
        validate_strict_manifest_schedule_and_params(
            m_no_tag_quant,
            expected_model_tag=LEADER_MODEL_TAG,
            expected_digest=LEADER_DIGEST,
            expected_repeat_schedule="3-2-1",
        )

    # 3. Missing model_tag + wrong tag in model.version MUST be rejected!
    m_no_tag_wrong_ver = copy.deepcopy(base)
    del m_no_tag_wrong_ver["model"]["model_tag"]
    m_no_tag_wrong_ver["model"]["version"] = wrong_tag
    with pytest.raises(ValueError, match="model.version mismatch"):
        validate_strict_manifest_schedule_and_params(
            m_no_tag_wrong_ver,
            expected_model_tag=LEADER_MODEL_TAG,
            expected_digest=LEADER_DIGEST,
            expected_repeat_schedule="3-2-1",
        )

    # 4. Missing BOTH model_tag and model.version MUST be rejected!
    m_no_tag_no_ver = copy.deepcopy(base)
    del m_no_tag_no_ver["model"]["model_tag"]
    del m_no_tag_no_ver["model"]["version"]
    with pytest.raises(ValueError, match="model_tag mismatch"):
        validate_strict_manifest_schedule_and_params(
            m_no_tag_no_ver,
            expected_model_tag=LEADER_MODEL_TAG,
            expected_digest=LEADER_DIGEST,
            expected_repeat_schedule="3-2-1",
        )

    # 5. Wrong model_tag MUST be rejected (even when version="Q8_0" or version==expected_model_tag)!
    for ver_value in ("Q8_0", LEADER_MODEL_TAG):
        m_wrong_tag = copy.deepcopy(base)
        m_wrong_tag["model"]["model_tag"] = wrong_tag
        m_wrong_tag["model"]["version"] = ver_value
        with pytest.raises(ValueError, match="model_tag mismatch"):
            validate_strict_manifest_schedule_and_params(
                m_wrong_tag,
                expected_model_tag=LEADER_MODEL_TAG,
                expected_digest=LEADER_DIGEST,
                expected_repeat_schedule="3-2-1",
            )

    # 6. Missing model_tag with exact matching model.version == expected_model_tag passes cleanly.
    m_no_tag_exact_ver = copy.deepcopy(base)
    del m_no_tag_exact_ver["model"]["model_tag"]
    m_no_tag_exact_ver["model"]["version"] = LEADER_MODEL_TAG
    spec_fallback = validate_strict_manifest_schedule_and_params(
        m_no_tag_exact_ver,
        expected_model_tag=LEADER_MODEL_TAG,
        expected_digest=LEADER_DIGEST,
        expected_repeat_schedule="3-2-1",
    )
    assert spec_fallback.planned_units_total == 489


# ---------------------------------------------------------------------------
# 2. Backward Compatibility on Archived Legacy Manifests (strict=False vs True)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "manifest_path",
    [E19_27B_MANIFEST_PATH, E17_27B_MANIFEST_PATH],
    ids=["e19-a10-qwen38-27b", "e17-qwen38-27b"],
)
def test_legacy_archived_manifests_backward_compat_vs_strict_rejection(manifest_path: Path) -> None:
    """Archived pre-E-F12 manifests parse cleanly as legacy 5x under strict=False and fail cleanly under strict=True."""
    assert manifest_path.is_file()
    raw = json.loads(manifest_path.read_text(encoding="utf-8"))

    legacy_spec = extract_manifest_repeat_schedule(raw, strict=False)
    assert legacy_spec.repeat_schedule == "5x"
    assert legacy_spec.is_legacy_default is True
    assert legacy_spec.planned_repeats == 5
    assert legacy_spec.planned_units_total == 1075

    with pytest.raises(ValueError, match="missing or null required manifest key") as exc_info:
        extract_manifest_repeat_schedule(raw, strict=True)
    msg = str(exc_info.value)
    for key in STRICT_REPEAT_SCHEDULE_REQUIRED_KEYS:
        assert key in msg


# ---------------------------------------------------------------------------
# 3. Start-Anchored GPU Observation Normalization & Cost Accounting (O-06 06.7)
# ---------------------------------------------------------------------------


def test_start_anchored_gpu_cost_counts_unterminated_attempt_as_1_of_2() -> None:
    """O-06 06.7 / O-06-T09: 2 model.started (1 finished 1.8s @ $0.50/h + 1 unterminated) -> 1/2 coverage, total=None, known=$0.00025."""
    events: list[dict[str, Any]] = [
        # Preflight NotSent (zero POST sent) -> MUST NOT enter GPU attempt denominator!
        {
            "event_id": "ev-pre-0",
            "scope_kind": "session",
            "scope_id": "sess-o06-1",
            "seq": 1,
            "kind": "model.preflight",
            "role": "orchestrator",
            "model_call_id": "mc-preflight-blocked",
            "payload": {"sent": False, "reason": "context_budget"},
        },
        # Attempt 1: started + finished with 1.8 GPU-s (1_800_000_000 ns)
        _make_model_started(event_id="ev-s1", model_call_id="mc-1", attempt_no=1, seq=2, role="orchestrator", repeat=1),
        _make_model_finished(
            event_id="ev-f1",
            model_call_id="mc-1",
            attempt_no=1,
            seq=3,
            role="orchestrator",
            repeat=1,
            active_gpu_time_ns=1_800_000_000,
            gpu_complete=True,
        ),
        # Attempt 2: started ONLY (unterminated due to crash/loss before model.finished!)
        _make_model_started(event_id="ev-s2", model_call_id="mc-2", attempt_no=1, seq=4, role="local", repeat=1),
    ]

    obs = build_gpu_observations_from_model_events(events)
    assert len(obs) == 2
    assert obs[0].attempt_key == "session:sess-o06-1:mc-1:a1"
    assert obs[0].complete is True
    assert obs[0].gpu_ns == 1_800_000_000
    assert obs[0].gpu_seconds == pytest.approx(1.8)
    assert obs[0].missing_reason is None
    assert obs[0].orphan_finished is False

    assert obs[1].attempt_key == "session:sess-o06-1:mc-2:a1"
    assert obs[1].complete is False
    assert obs[1].gpu_ns is None
    assert obs[1].gpu_seconds is None
    assert obs[1].missing_reason == "unterminated_attempt"
    assert obs[1].orphan_finished is False

    # Verify BOTH passing built observations AND passing raw events directly to compute_gpu_cost!
    for report in (
        compute_gpu_cost(obs, hourly_rate_usd=DEFAULT_GPU_HOURLY_RATE_USD),
        compute_gpu_cost(events, hourly_rate_usd=DEFAULT_GPU_HOURLY_RATE_USD),
    ):
        assert report.coverage == pytest.approx(0.5)
        assert report.coverage_label == "1/2"
        assert report.covered_count == 1
        assert report.measured_count == 1
        assert report.total_count == 2
        assert report.total_attempts == 2
        assert report.missing_count == 1
        assert report.coverage_complete is False
        assert report.total_gpu_seconds is None
        assert report.total_cost_usd is None
        assert report.known_gpu_seconds == pytest.approx(1.8)
        assert report.known_cost_usd == pytest.approx(0.00025, abs=1e-12)
        assert "unterminated_attempt" in report.missing_reasons
        assert report.cost_status == "incomplete_gpu_measurements"

    # Also verify attempt_id fallback pairing when model_call_id is absent.
    fallback_events = [
        _make_model_started(event_id="fb-s1", model_call_id=None, attempt_id="att-fb-1", seq=1),
        _make_model_finished(
            event_id="fb-f1",
            model_call_id=None,
            attempt_id="att-fb-1",
            seq=2,
            active_gpu_time_ns=900_000_000,
        ),
        _make_model_started(event_id="fb-s2", model_call_id=None, attempt_id="att-fb-2", seq=3),
    ]
    fb_rep = compute_gpu_cost(fallback_events, hourly_rate_usd=0.50)
    assert fb_rep.coverage_label == "1/2"
    assert fb_rep.known_gpu_seconds == pytest.approx(0.9)
    assert fb_rep.total_cost_usd is None
    assert "unterminated_attempt" in fb_rep.missing_reasons


def test_gpu_event_deduplication_conflicts_incomplete_and_orphan_finished() -> None:
    """O-06 06.7: Redeliveries deduplicated (zero double-counting); conflicts & gpu_complete=False stay incomplete; orphans preserved."""
    # 1. Exact duplicate event_id AND distinct-event_id redelivery of same physical attempt -> ZERO double-counting!
    started_1 = _make_model_started(event_id="s1", model_call_id="mc-dup", attempt_no=1, seq=1)
    started_1_redelivered = _make_model_started(event_id="s1-redelivered", model_call_id="mc-dup", attempt_no=1, seq=1)
    finished_1 = _make_model_finished(
        event_id="f1",
        model_call_id="mc-dup",
        attempt_no=1,
        seq=2,
        active_gpu_time_ns=1_800_000_000,
    )
    finished_1_redelivered = _make_model_finished(
        event_id="f1-redelivered",
        model_call_id="mc-dup",
        attempt_no=1,
        seq=2,
        active_gpu_time_ns=1_800_000_000,
    )
    # Also include an unterminated scripted fixture -> excluded into excluded_fixture_count!
    fix_started = _make_model_started(
        event_id="fix-s1",
        model_call_id="mc-fixture",
        attempt_no=1,
        seq=3,
        is_fixture=True,
    )
    dedup_events = [started_1, started_1, started_1_redelivered, finished_1, finished_1, finished_1_redelivered, fix_started]
    dedup_obs = build_gpu_observations_from_model_events(dedup_events)
    assert len(dedup_obs) == 2
    dedup_rep = compute_gpu_cost(dedup_events, hourly_rate_usd=0.50)
    assert dedup_rep.total_count == 1
    assert dedup_rep.covered_count == 1
    assert dedup_rep.excluded_fixture_count == 1
    assert dedup_rep.total_gpu_seconds == pytest.approx(1.8)
    assert dedup_rep.total_cost_usd == pytest.approx(0.00025, abs=1e-12)
    assert dedup_rep.cost_status == "complete"

    # 2. Conflicting duplicate model.finished (same physical attempt, different GPU ns) -> incomplete, NEVER double-counted!
    conflict_events = [
        _make_model_started(event_id="cs1", model_call_id="mc-conflict", attempt_no=1, seq=1),
        _make_model_finished(event_id="cf1", model_call_id="mc-conflict", attempt_no=1, seq=2, active_gpu_time_ns=1_000_000_000),
        _make_model_finished(event_id="cf2", model_call_id="mc-conflict", attempt_no=1, seq=3, active_gpu_time_ns=2_000_000_000),
    ]
    conflict_rep = compute_gpu_cost(conflict_events, hourly_rate_usd=0.50)
    assert conflict_rep.total_count == 1
    assert conflict_rep.covered_count == 0
    assert conflict_rep.missing_count == 1
    assert conflict_rep.total_cost_usd is None
    assert "conflicting_duplicate_model_finished" in conflict_rep.missing_reasons

    # 3. gpu_complete=False (even if active_gpu_time_ns=0 or numeric) MUST be treated as missing/incomplete!
    incomplete_events = [
        _make_model_started(event_id="is1", model_call_id="mc-gap", attempt_no=1, seq=1),
        _make_model_finished(
            event_id="if1",
            model_call_id="mc-gap",
            attempt_no=1,
            seq=2,
            active_gpu_time_ns=0,
            gpu_complete=False,
            gpu_missing_reason="sampler_gap",
        ),
    ]
    inc_obs = build_gpu_observations_from_model_events(incomplete_events)
    assert len(inc_obs) == 1
    assert inc_obs[0].complete is False
    assert inc_obs[0].gpu_ns is None
    assert inc_obs[0].missing_reason == "sampler_gap"
    inc_rep = compute_gpu_cost(incomplete_events, hourly_rate_usd=0.50)
    assert inc_rep.covered_count == 0
    assert inc_rep.missing_count == 1
    assert inc_rep.total_cost_usd is None
    assert "sampler_gap" in inc_rep.missing_reasons

    # 4. Orphan model.finished (without model.started) preserved once with orphan_finished=True, redelivered deduplicated!
    orphan_f1 = _make_model_finished(event_id="of1", model_call_id="mc-orphan", attempt_no=1, seq=10, active_gpu_time_ns=3_600_000_000)
    orphan_f2 = _make_model_finished(event_id="of1-dup", model_call_id="mc-orphan", attempt_no=1, seq=10, active_gpu_time_ns=3_600_000_000)
    orphan_obs = build_gpu_observations_from_model_events([orphan_f1, orphan_f2])
    assert len(orphan_obs) == 1
    assert orphan_obs[0].orphan_finished is True
    assert orphan_obs[0].complete is True
    orphan_rep = compute_gpu_cost(orphan_obs, hourly_rate_usd=0.50)
    assert orphan_rep.total_count == 1
    assert orphan_rep.total_gpu_seconds == pytest.approx(3.6)
    assert orphan_rep.total_cost_usd == pytest.approx(0.0005, abs=1e-12)

    # 5. util_weighted_gpu_time_ns alone is NEVER substituted into GPU cost!
    util_only_events = [
        _make_model_started(event_id="us1", model_call_id="mc-util", attempt_no=1, seq=1),
        _make_model_finished(
            event_id="uf1",
            model_call_id="mc-util",
            attempt_no=1,
            seq=2,
            active_gpu_time_ns=None,
            gpu_complete=None,
            extra_payload={"util_weighted_gpu_time_ns": 5_000_000_000},
        ),
    ]
    util_rep = compute_gpu_cost(util_only_events, hourly_rate_usd=0.50)
    assert util_rep.covered_count == 0
    assert util_rep.missing_count == 1
    assert util_rep.total_cost_usd is None


def test_summarize_cycle_gpu_costs_separates_buckets_roles_repeats_without_double_count() -> None:
    """O-06 06.7: Separate planned/extra/judge buckets + per-role & per-repeat planned breakdowns + unique overall."""
    events: list[dict[str, Any]] = [
        # Planned R1 orchestrator: 1.8 GPU-s ($0.00025 @ $0.50/h)
        _make_model_started(event_id="p1-s", scope_id="s-r1", model_call_id="mc-p1", seq=1, role="orchestrator", repeat=1),
        _make_model_finished(event_id="p1-f", scope_id="s-r1", model_call_id="mc-p1", seq=2, role="orchestrator", repeat=1, active_gpu_time_ns=1_800_000_000),
        # Planned R1 local: 3.6 GPU-s ($0.00050 @ $0.50/h)
        _make_model_started(event_id="p2-s", scope_id="s-r1", model_call_id="mc-p2", seq=3, role="local", repeat=1),
        _make_model_finished(event_id="p2-f", scope_id="s-r1", model_call_id="mc-p2", seq=4, role="local", repeat=1, active_gpu_time_ns=3_600_000_000),
        # Planned R2 local: 1.8 GPU-s ($0.00025 @ $0.50/h)
        _make_model_started(event_id="p3-s", scope_id="s-r2", model_call_id="mc-p3", seq=1, role="local", repeat=2),
        _make_model_finished(event_id="p3-f", scope_id="s-r2", model_call_id="mc-p3", seq=2, role="local", repeat=2, active_gpu_time_ns=1_800_000_000),
        # Extra attempt 1 (measured 7.2 GPU-s) & Extra attempt 2 (UNTERMINATED!) -> MUST NOT contaminate planned!
        _make_model_started(event_id="e1-s", scope_id="s-extra", model_call_id="mc-e1", seq=1, role="orchestrator", repeat=4),
        _make_model_finished(event_id="e1-f", scope_id="s-extra", model_call_id="mc-e1", seq=2, role="orchestrator", repeat=4, active_gpu_time_ns=7_200_000_000),
        _make_model_started(event_id="e2-s", scope_id="s-extra", model_call_id="mc-e2", seq=3, role="orchestrator", repeat=4),
        # Judge attempt (measured 0.9 GPU-s) -> MUST NOT contaminate planned!
        _make_model_started(event_id="j1-s", scope_id="s-judge", model_call_id="mc-j1", seq=1, role="judge", repeat=1),
        _make_model_finished(event_id="j1-f", scope_id="s-judge", model_call_id="mc-j1", seq=2, role="judge", repeat=1, active_gpu_time_ns=900_000_000),
    ]

    obs = build_gpu_observations_from_model_events(
        events,
        extra_attempt_keys=("session:s-extra:mc-e1:a1", "session:s-extra:mc-e2:a1"),
        judge_attempt_keys=("session:s-judge:mc-j1:a1",),
    )
    assert len(obs) == 6

    # Intentionally append a duplicate of obs[0] to confirm summarize_cycle_gpu_costs deduplicates without double-counting!
    summary = summarize_cycle_gpu_costs(
        [*obs, obs[0]],
        rate_usd_per_hour=0.50,
        rate_source="RD-003 (L40 48 GiB)",
    )
    assert_adr008_artifact_clean(summary, context="o06_cycle_gpu_costs")

    assert summary["unique_attempts_total"] == 6
    assert summary["duplicate_attempts_collapsed"] == 1
    assert summary["duplicate_attempt_conflicts"] == []
    assert summary["bucket_attempt_counts"] == {"planned": 3, "extra": 2, "judge": 1}

    # Planned bucket: 100% complete (3/3), 1.8 + 3.6 + 1.8 = 7.2 GPU-s = $0.0010 — ZERO contamination from extra/judge!
    planned = summary["planned"]
    assert planned["coverage_complete"] is True
    assert planned["coverage_label"] == "3/3"
    assert planned["total_gpu_seconds"] == pytest.approx(7.2)
    assert planned["total_cost_usd"] == pytest.approx(0.001, abs=1e-12)

    # Extra bucket: 1/2 incomplete because mc-e2 is unterminated!
    extra = summary["extra"]
    assert extra["coverage_complete"] is False
    assert extra["coverage_label"] == "1/2"
    assert extra["coverage"] == pytest.approx(0.5)
    assert extra["total_cost_usd"] is None
    assert extra["known_gpu_seconds"] == pytest.approx(7.2)
    assert extra["known_cost_usd"] == pytest.approx(0.001, abs=1e-12)
    assert "unterminated_attempt" in extra["missing_reasons"]

    # Judge bucket: 1/1 complete, 0.9 GPU-s = $0.000125
    judge = summary["judge"]
    assert judge["coverage_complete"] is True
    assert judge["coverage_label"] == "1/1"
    assert judge["total_gpu_seconds"] == pytest.approx(0.9)
    assert judge["total_cost_usd"] == pytest.approx(0.000125, abs=1e-12)

    # Planned per-role breakdown (only planned roles: local & orchestrator — NO judge!)
    by_role = summary["planned_by_role"]
    assert sorted(by_role.keys()) == ["local", "orchestrator"]
    assert by_role["orchestrator"]["total_gpu_seconds"] == pytest.approx(1.8)
    assert by_role["local"]["total_gpu_seconds"] == pytest.approx(5.4)

    # Planned per-repeat breakdown (only R1 & R2 — NO R4 extra!)
    by_repeat = summary["planned_by_repeat"]
    assert list(by_repeat.keys()) == ["1", "2"]
    assert by_repeat["1"]["total_gpu_seconds"] == pytest.approx(5.4)
    assert by_repeat["2"]["total_gpu_seconds"] == pytest.approx(1.8)

    # Overall unique-attempt total: 5/6 measured (1 unterminated extra), known = 7.2 + 7.2 + 0.9 = 15.3 GPU-s, ZERO double-count!
    overall = summary["overall"]
    assert overall["total_count"] == 6
    assert overall["covered_count"] == 5
    assert overall["missing_count"] == 1
    assert overall["coverage_label"] == "5/6"
    assert overall["coverage_complete"] is False
    assert overall["total_cost_usd"] is None
    assert overall["known_gpu_seconds"] == pytest.approx(15.3)
    assert overall["known_cost_usd"] == pytest.approx(15.3 * 0.50 / 3600.0, abs=1e-12)

    # Overlapping extra & judge keys rejected cleanly
    with pytest.raises(ValueError, match="cannot belong to both"):
        build_gpu_observations_from_model_events(
            events,
            extra_attempt_keys=("session:s-r1:mc-p1:a1",),
            judge_attempt_keys=("session:s-r1:mc-p1:a1",),
        )


def test_measured_zero_ns_distinct_from_missing_gpu_cost() -> None:
    """Invariant 6 / O-06 06.7: Measured idle 0 ns (complete=True) yields $0.0, strictly distinct from missing (None)."""
    idle_obs = [
        GpuMeasurementObservation(
            key="idle-1",
            gpu_ns=0,
            gpu_measurement_source=GPU_MEASUREMENT_SOURCE,
            complete=True,
        )
    ]
    idle_rep = compute_gpu_cost(idle_obs, hourly_rate_usd=0.50)
    assert idle_rep.coverage_complete is True
    assert idle_rep.coverage_label == "1/1"
    assert idle_rep.total_gpu_seconds == 0.0
    assert idle_rep.total_cost_usd == 0.0
    assert idle_rep.known_cost_usd == 0.0
    assert idle_rep.cost_status == "complete"

    # Event-based measured 0 ns (gpu_complete=True) ALSO yields $0.0
    idle_events = [
        _make_model_started(event_id="z-s1", model_call_id="mc-zero", seq=1),
        _make_model_finished(
            event_id="z-f1",
            model_call_id="mc-zero",
            seq=2,
            active_gpu_time_ns=0,
            gpu_complete=True,
        ),
    ]
    idle_ev_rep = compute_gpu_cost(idle_events, hourly_rate_usd=0.50)
    assert idle_ev_rep.total_cost_usd == 0.0
    assert idle_ev_rep.cost_status == "complete"

    # Missing / incomplete (even if gpu_ns=0 was supplied alongside complete=False!) yields total_cost_usd=None!
    incomplete_zero_obs = [
        GpuMeasurementObservation(
            key="inc-zero-1",
            gpu_ns=0,
            gpu_measurement_source=GPU_MEASUREMENT_SOURCE,
            complete=False,
            missing_reason="sampler_gap",
        )
    ]
    inc_rep = compute_gpu_cost(incomplete_zero_obs, hourly_rate_usd=0.50)
    assert inc_rep.coverage_complete is False
    assert inc_rep.covered_count == 0
    assert inc_rep.missing_count == 1
    assert inc_rep.total_gpu_seconds is None
    assert inc_rep.total_cost_usd is None
    assert inc_rep.known_cost_usd is None
    assert inc_rep.cost_status == "incomplete_gpu_measurements"
    assert "sampler_gap" in inc_rep.missing_reasons
