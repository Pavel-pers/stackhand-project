"""Tests for H01 & H06: handle catalog, strict Pydantic/JSON schemas, descriptions, and E02 fixtures."""

from __future__ import annotations

import importlib.util
import json
import math
import re
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest
from jsonschema import Draft202012Validator
from pydantic import ValidationError

from stackhand.handles import (
    CATALOG,
    HANDLES_BY_NAME,
    HandleError,
    Window,
    available,
    format_iso_datetime,
    get_handle,
    normalize_tags,
    parse_iso_datetime,
    validate_handle_arguments,
)
from stackhand.handles.catalog import (
    LoadPeaksArgs,
    WebAccessExcerptArgs,
    WebErrorsArgs,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
FORBIDDEN_CREDENTIAL_FIELDS = frozenset(
    {
        "server",
        "server_id",
        "server_name",
        "server-name",
        "host",
        "ip",
        "conn_ip",
        "conn-ip",
        "user",
        "conn_user",
        "conn-user",
        "ssh_key",
        "conn_ssh_key",
        "conn-ssh-key",
        "private_key",
        "password",
        "credentials",
        "known_hosts",
    }
)


def _assert_rejected_both(model_cls: type[Any], payload: dict[str, Any]) -> None:
    """Assert payload fails BOTH model_validate(dict) and model_validate_json(raw_json)."""
    with pytest.raises(ValidationError):
        model_cls.model_validate(payload)
    raw_json = json.dumps(payload, allow_nan=False)
    with pytest.raises(ValidationError):
        model_cls.model_validate_json(raw_json)


def _iter_object_schemas(schema: dict[str, Any], prefix: str = "root") -> list[tuple[str, dict[str, Any]]]:
    """Recursively collect root and every nested object schema (properties, anyOf/oneOf/allOf, $defs)."""
    objects: list[tuple[str, dict[str, Any]]] = []
    if schema.get("type") == "object":
        objects.append((prefix, schema))
    for prop_name, prop_schema in schema.get("properties", {}).items():
        if isinstance(prop_schema, dict):
            objects.extend(_iter_object_schemas(prop_schema, f"{prefix}.properties.{prop_name}"))
    for branch_key in ("anyOf", "oneOf", "allOf"):
        branches = schema.get(branch_key)
        if isinstance(branches, list):
            for idx, branch in enumerate(branches):
                if isinstance(branch, dict):
                    objects.extend(_iter_object_schemas(branch, f"{prefix}.{branch_key}[{idx}]"))
    items = schema.get("items")
    if isinstance(items, dict):
        objects.extend(_iter_object_schemas(items, f"{prefix}.items"))
    for def_name, def_schema in schema.get("$defs", {}).items():
        if isinstance(def_schema, dict):
            objects.extend(_iter_object_schemas(def_schema, f"{prefix}.$defs.{def_name}"))
    return objects


def _find_keys_recursive(node: Any, target_keys: frozenset[str], path: str = "root") -> list[str]:
    hits: list[str] = []
    if isinstance(node, dict):
        for key, val in node.items():
            if key in target_keys:
                hits.append(f"{path}.{key}")
            hits.extend(_find_keys_recursive(val, target_keys, f"{path}.{key}"))
    elif isinstance(node, list):
        for idx, item in enumerate(node):
            hits.extend(_find_keys_recursive(item, target_keys, f"{path}[{idx}]"))
    return hits


def _has_cyrillic(text: str) -> bool:
    return bool(re.search(r"[А-Яа-яЁё]", text))


# ---------------------------------------------------------------------------
# H-P1-T01: Role & tag filtering
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("tags", "expected_count", "expected_families"),
    [
        ((), 15, frozenset({"host"})),
        (["host"], 15, frozenset({"host"})),
        (["web"], 20, frozenset({"host", "web"})),
        (["host", "web"], 20, frozenset({"host", "web"})),
        (["host", "web/nginx"], 20, frozenset({"host", "web"})),
        (["host", "web/apache"], 20, frozenset({"host", "web"})),
        (["web/nginx", "web/apache", "web"], 20, frozenset({"host", "web"})),
        (["host", "docker"], 19, frozenset({"host", "docker"})),
        (["docker"], 19, frozenset({"host", "docker"})),
        (["host", "web", "docker"], 24, frozenset({"host", "web", "docker"})),
        (["host", "web/nginx", "docker"], 24, frozenset({"host", "web", "docker"})),
        (["host", "unsupported:db"], 15, frozenset({"host"})),
        (["host", "unsupported:1c"], 15, frozenset({"host"})),
        (["host", "unsupported:db", "unsupported:1c", "1c/cluster", "db/pg", "backup", "web/unknown"], 15, frozenset({"host"})),
        (["host", "web/nginx", "unsupported:db", "unsupported:1c", "unsupported:provider-hv"], 20, frozenset({"host", "web"})),
        (["host", "docker", "unsupported:db"], 19, frozenset({"host", "docker"})),
        (["host", "web/apache", "docker", "unsupported:db", "unsupported:1c"], 24, frozenset({"host", "web", "docker"})),
    ],
)
def test_available_counts_by_role_and_tags(
    tags: list[str] | tuple[str, ...],
    expected_count: int,
    expected_families: frozenset[str],
) -> None:
    """H-P1-T01: local handle selection matches supported tag families; unsupported tags add 0."""
    assert normalize_tags(tags) == expected_families
    resolved = available("local", tags)
    assert len(resolved) == expected_count
    assert not any(name.startswith("insp.") for name in resolved)
    assert all(h.role == "local" and h.tag_family in expected_families for h in resolved.values())


def test_inspector_orchestrator_curator_role_isolation() -> None:
    """H-P1-T01: inspector gets all 12 insp.* handles; orchestrator and curator get 0."""
    insp_no_tags = available("inspector")
    insp_with_tags = available("inspector", ["host", "web", "docker", "unsupported:db"])
    assert len(insp_no_tags) == 12
    assert insp_no_tags == insp_with_tags
    assert all(name.startswith("insp.") and h.kind == "inspection" for name, h in insp_no_tags.items())

    for non_handle_role in ("orchestrator", "curator", "unknown"):
        assert available(non_handle_role) == {}
        assert available(non_handle_role, ["host", "web", "docker"]) == {}


def test_no_server_or_credential_fields_in_any_schema() -> None:
    """Invariant 1: server ID, IP, user, and SSH key never appear in model-visible arguments."""
    for handle in CATALOG:
        params = handle.tool_schema()["function"]["parameters"]
        for scope, obj_schema in _iter_object_schemas(params):
            props = set(obj_schema.get("properties", {}))
            leaked = props & FORBIDDEN_CREDENTIAL_FIELDS
            assert not leaked, f"{handle.name} ({scope}) exposes forbidden fields: {leaked}"


# ---------------------------------------------------------------------------
# H-P1-T02: Complete catalog composition & CPU history vs current distinction
# ---------------------------------------------------------------------------


def test_catalog_composition_and_cpu_descriptions() -> None:
    """H-P1-T02: 36 handles = 14 A (with host.log_errors) + 10 B (with ssh_access & cert_expiry) + 12 insp.*."""
    assert len(CATALOG) == 36
    assert len(HANDLES_BY_NAME) == 36

    local_all = available("local", ["host", "web", "docker"])
    type_a = {name for name, h in local_all.items() if h.kind == "A"}
    type_b = {name for name, h in local_all.items() if h.kind == "B"}
    insp = set(available("inspector"))

    assert len(type_a) == 14
    assert len(type_b) == 10
    assert len(insp) == 12
    assert type_a.isdisjoint(type_b)
    assert (type_a | type_b).isdisjoint(insp)
    assert type_a | type_b | insp == set(HANDLES_BY_NAME)

    # Three H12 additions are in their canonical kinds and tag families.
    assert "host.log_errors" in type_a
    assert get_handle("host.log_errors").tag_family == "host"
    assert "host.ssh_access" in type_b
    assert get_handle("host.ssh_access").tag_family == "host"
    assert "web.cert_expiry" in type_b
    assert get_handle("web.cert_expiry").tag_family == "web"

    # CPU hourly history vs current one-shot measurement are unambiguously distinguished.
    profile = get_handle("host.load_profile")
    now_res = get_handle("host.now_resources")
    assert "hour" in profile.description
    assert "cpu" in profile.description.lower()
    assert "истор" in profile.description.lower()
    assert "host.now_resources({})" in profile.description
    assert "step" in profile.arguments.model_fields
    assert "hour" in (profile.arguments.model_fields["step"].description or "")
    assert "текущ" in now_res.description.lower()
    assert "сейчас" in now_res.description.lower()
    assert "observed_at" in now_res.description
    assert "{}" in now_res.description
    assert "host.load_profile" in now_res.description
    assert now_res.arguments.model_fields == {}


# ---------------------------------------------------------------------------
# H-P1-T03: Strict schema enforcement (model_validate AND model_validate_json)
# ---------------------------------------------------------------------------


def test_strict_schema_rejections_validate_and_json() -> None:
    """H-P1-T03: strict types, enums, bounds, extra fields, and ISO 8601 format rejected before execution."""
    valid_win = {"start": "2026-10-26T07:00:00Z", "end": "2026-10-27T07:00:00Z"}

    # host.load_profile: invalid step, extra root field, extra nested window field, bad timestamps
    profile_cls = get_handle("host.load_profile").arguments
    for bad_payload in (
        {"resource": "cpu", "window": valid_win, "step": "minute"},
        {"resource": "processor", "window": valid_win, "step": "hour"},
        {"resource": "cpu", "window": valid_win, "step": "hour", "extra": 1},
        {"resource": "cpu", "window": {**valid_win, "tz": "UTC"}, "step": "hour"},
        {"resource": "cpu", "window": {"start": "2026-10-26T07:00:00", "end": valid_win["end"]}, "step": "hour"},
        {"resource": "cpu", "window": {"start": "2026-10-26", "end": valid_win["end"]}, "step": "hour"},
        {"resource": "cpu", "window": {"start": "2026-02-30T00:00:00Z", "end": valid_win["end"]}, "step": "hour"},
        {"resource": "cpu", "window": {"start": "2026-10-26T07:00:00+03:99", "end": valid_win["end"]}, "step": "hour"},
        {"resource": "cpu", "window": {"start": "2026-10-26T07:00:00+24:00", "end": valid_win["end"]}, "step": "hour"},
        {"resource": "cpu", "window": {"start": "1700000000", "end": valid_win["end"]}, "step": "hour"},
        {"resource": "cpu", "window": {"start": 1700000000, "end": valid_win["end"]}, "step": "hour"},
        {"resource": "cpu", "window": {"start": " 2026-10-26T07:00:00Z", "end": valid_win["end"]}, "step": "hour"},
        {"resource": "cpu", "window": {"start": "2026-10-26T07:00:00Z\n", "end": valid_win["end"]}, "step": "hour"},
        {"resource": "cpu", "window": {"start": ["2026-10-26T07:00:00Z"], "end": valid_win["end"]}, "step": "hour"},
        {"resource": "cpu", "window": valid_win, "step": None},
    ):
        _assert_rejected_both(profile_cls, bad_payload)

    # web.errors: strict integer status 400..599 | None, no site field
    web_errors_cls = get_handle("web.errors").arguments
    for bad_status in ("502", "5xx", 502.0, True, False, 200, 399, 600, [502]):
        _assert_rejected_both(web_errors_cls, {"window": valid_win, "status": bad_status})
    # Scientific notation in raw JSON must also be rejected for strict integer
    with pytest.raises(ValidationError):
        web_errors_cls.model_validate_json(
            json.dumps({"window": valid_win})[:-1] + ',"status":5e2}'
        )
    # Four fixed-target web handles forbid unknown `site`
    _assert_rejected_both(web_errors_cls, {"window": valid_win, "site": "shop"})
    _assert_rejected_both(get_handle("web.probes").arguments, {"window": valid_win, "site": "shop"})
    _assert_rejected_both(get_handle("web.now_probe").arguments, {"site": "shop"})
    _assert_rejected_both(
        get_handle("web.access_excerpt").arguments,
        {"filter": "502", "window": valid_win, "max_lines": 10, "site": "shop"},
    )

    # Excerpt handles: strict filter (str, not null/int/bool), strict positive int max_lines
    log_excerpt_cls = get_handle("host.log_excerpt").arguments
    for bad_filter in (None, 502, True, ["502"]):
        _assert_rejected_both(
            log_excerpt_cls,
            {"filter": bad_filter, "window": valid_win, "max_lines": 10, "path": "/var/log/syslog"},
        )
    for bad_lines in (0, -5, True, False, 1.0, "10", None):
        _assert_rejected_both(
            log_excerpt_cls,
            {"filter": "err", "window": valid_win, "max_lines": bad_lines, "path": "/var/log/syslog"},
        )
    _assert_rejected_both(
        log_excerpt_cls,
        {"filter": "err", "window": valid_win, "max_lines": 10, "path": ""},
    )

    # host.load_peaks: threshold_pct strict JSON number 0..100 (rejects bool, str, out-of-range, NaN/Inf)
    peaks_cls = get_handle("host.load_peaks").arguments
    for bad_pct in (-0.1, 100.1, True, False, "80", None):
        _assert_rejected_both(peaks_cls, {"resource": "cpu", "threshold_pct": bad_pct, "window": valid_win})
    for bad_float in (math.nan, math.inf, -math.inf):
        with pytest.raises(ValidationError):
            peaks_cls.model_validate({"resource": "cpu", "threshold_pct": bad_float, "window": valid_win})

    # web.cert_expiry.as_of: rejects naive date, numeric timestamp, impossible date
    cert_cls = get_handle("web.cert_expiry").arguments
    for bad_as_of in ("2026-12-08", "2026-12-08T12:00:00", "1700000000", 1700000000, "2026-02-30T12:00:00Z", ""):
        _assert_rejected_both(cert_cls, {"site": "portal", "as_of": bad_as_of})
    _assert_rejected_both(cert_cls, {"site": ""})

    # Parameterless handles: reject ANY argument
    _assert_rejected_both(get_handle("host.now_resources").arguments, {"window": valid_win})
    _assert_rejected_both(get_handle("host.ssh_access").arguments, {"account": "root"})


def test_valid_edge_cases_null_filter_and_iso_preservation() -> None:
    """H-P1-T03 & HD-002: valid integer status, null==omitted, verbatim filter & ISO offsets."""
    valid_win = {"start": "2026-10-26T10:00:00+03:00", "end": "2026-10-27T07:00:00Z"}

    # web.errors: 502 valid, omitted == null
    web_errors_cls = get_handle("web.errors").arguments
    assert web_errors_cls is WebErrorsArgs
    parsed_502 = web_errors_cls.model_validate_json(json.dumps({"window": valid_win, "status": 502}))
    assert isinstance(parsed_502, WebErrorsArgs)
    assert parsed_502.status == 502
    assert parsed_502.window.start == "2026-10-26T10:00:00+03:00"
    assert parsed_502.window.end == "2026-10-27T07:00:00Z"
    omitted_err = web_errors_cls.model_validate({"window": valid_win})
    null_err = web_errors_cls.model_validate_json(json.dumps({"window": valid_win, "status": None}))
    assert isinstance(omitted_err, WebErrorsArgs) and omitted_err.status is None
    assert isinstance(null_err, WebErrorsArgs) and null_err.status is None

    # Optional fields treat JSON null identically to omission
    for handle_name, optional_field in (
        ("host.sched_jobs", "job"),
        ("host.backup_files", "path"),
        ("host.log_errors", "window"),
        ("host.log_errors", "unit"),
        ("web.errors", "status"),
        ("web.cert_expiry", "site"),
        ("web.cert_expiry", "as_of"),
    ):
        handle = get_handle(handle_name)
        base_payload = {k: v for k, v in handle.example_arguments.items() if k != optional_field}
        omitted = handle.arguments.model_validate(base_payload)
        with_null = handle.arguments.model_validate_json(json.dumps({**base_payload, optional_field: None}))
        assert getattr(omitted, optional_field) is None
        assert getattr(with_null, optional_field) is None
        assert omitted == with_null

    # filter preserves empty string and leading whitespace verbatim
    access_cls = get_handle("web.access_excerpt").arguments
    assert access_cls is WebAccessExcerptArgs
    for flt in ("", " 5", " 502 "):
        obj_dict = access_cls.model_validate({"filter": flt, "window": valid_win, "max_lines": 25})
        obj_json = access_cls.model_validate_json(json.dumps({"filter": flt, "window": valid_win, "max_lines": 25}))
        assert isinstance(obj_dict, WebAccessExcerptArgs) and obj_dict.filter == flt
        assert isinstance(obj_json, WebAccessExcerptArgs) and obj_json.filter == flt

    # threshold_pct accepts both int and float JSON numbers (0, 80, 80.5, 100)
    peaks_cls = get_handle("host.load_peaks").arguments
    assert peaks_cls is LoadPeaksArgs
    for pct in (0, 80, 80.5, 100):
        obj = peaks_cls.model_validate_json(json.dumps({"resource": "cpu", "threshold_pct": pct, "window": valid_win}))
        assert isinstance(obj, LoadPeaksArgs) and obj.threshold_pct == pct

    # Window does NOT reject reversed/equal valid datetimes at schema level (post-dispatch check in H)
    swapped = Window.model_validate_json(
        json.dumps({"start": "2026-10-27T10:00:00+03:00", "end": "2026-10-26T10:00:00+03:00"})
    )
    assert swapped.start == "2026-10-27T10:00:00+03:00"
    assert swapped.end == "2026-10-26T10:00:00+03:00"
    assert swapped.start_utc > swapped.end_utc

    # Window.from_datetimes and parse/format round-trip
    start_dt = datetime(2026, 10, 26, 10, 0, tzinfo=timezone(timedelta(hours=3)))
    end_dt = datetime(2026, 10, 27, 7, 0, tzinfo=UTC)
    win = Window.from_datetimes(start_dt, end_dt)
    assert win.start == "2026-10-26T10:00:00+03:00"
    assert win.end == "2026-10-27T07:00:00Z"
    assert win.start_utc == parse_iso_datetime("2026-10-26T07:00:00Z")
    assert win.end_utc == end_dt
    assert format_iso_datetime(end_dt) == "2026-10-27T07:00:00Z"
    with pytest.raises(ValueError):
        format_iso_datetime(datetime(2026, 10, 27, 7, 0))  # naive rejected
    with pytest.raises(TypeError):
        parse_iso_datetime(1700000000)  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# H-P1-T10: Exhaustive check of all 36 schemas, descriptions, examples & canon oracles
# ---------------------------------------------------------------------------


def _parse_canon_handles_md() -> dict[str, tuple[str, set[str]]]:
    """Extract (kind, parameter_names) for all 36 handles from docs/canon/contracts/handles.md."""
    text = (REPO_ROOT / "docs/canon/contracts/handles.md").read_text(encoding="utf-8")
    sections = {
        "## История · тип A": "A",
        "## Состояние сейчас и выдержки · тип B": "B",
        "## Осмотр": "inspection",
    }
    parsed: dict[str, tuple[str, set[str]]] = {}
    current_kind: str | None = None
    for line in text.splitlines():
        stripped = line.strip()
        if stripped in sections:
            current_kind = sections[stripped]
            continue
        if stripped.startswith("## ") and stripped not in sections:
            current_kind = None
            continue
        if current_kind is None or not stripped.startswith("| `"):
            continue
        cols = [c.strip() for c in stripped.strip("|").split("|")]
        if len(cols) < 2:
            continue
        match = re.fullmatch(r"`((?:host|web|docker|insp)\.[a-z_]+)`", cols[0])
        if not match:
            continue
        name = match.group(1)
        raw_params = cols[1]
        if raw_params == "—":
            param_names: set[str] = set()
        else:
            param_names = {
                token.strip("`? ")
                for token in raw_params.split(",")
                if token.strip("`? ")
            }
        parsed[name] = (current_kind, param_names)
    return parsed


def test_all_36_schemas_and_examples_match_catalog() -> None:
    """H-P1-T10: every one of 36 schemas matches catalog metadata, Draft 2020-12, examples, and canon."""
    canon_handles = _parse_canon_handles_md()
    assert len(canon_handles) == 36
    assert set(HANDLES_BY_NAME) == set(canon_handles)

    parameterless_count = 0
    for handle in CATALOG:
        canon_kind, canon_params = canon_handles[handle.name]
        assert handle.kind == canon_kind, f"{handle.name}: kind mismatch"
        assert set(handle.arguments.model_fields) == canon_params, f"{handle.name}: params mismatch"
        assert handle.timeout_s == 30
        assert _has_cyrillic(handle.description), f"{handle.name}: missing Russian description"
        assert _has_cyrillic(handle.source), f"{handle.name}: missing Russian source precondition"
        assert _has_cyrillic(handle.result), f"{handle.name}: missing Russian result shape"
        assert handle.default_window is not None and _has_cyrillic(handle.default_window)

        tool = handle.tool_schema()
        assert tool["type"] == "function"
        fn = tool["function"]
        assert fn["name"] == handle.name
        assert fn["description"] == handle.description
        params_schema = fn["parameters"]

        # Valid Draft 2020-12 JSON Schema
        Draft202012Validator.check_schema(params_schema)

        # additionalProperties: false at root and in every nested object ($defs.Window)
        # Also ensure no internal English docstrings or .md doc names leak into emitted schema descriptions.
        for scope, obj_schema in _iter_object_schemas(params_schema):
            assert obj_schema.get("additionalProperties") is False, (
                f"{handle.name} ({scope}) missing additionalProperties: false"
            )
            obj_desc = obj_schema.get("description")
            if obj_desc is not None:
                assert isinstance(obj_desc, str) and _has_cyrillic(obj_desc) and ".md" not in obj_desc, (
                    f"{handle.name} ({scope}) leaked non-Russian or internal description: {obj_desc!r}"
                )
            for field_name, field_schema in obj_schema.get("properties", {}).items():
                desc = field_schema.get("description", "")
                assert isinstance(desc, str) and desc.strip() and _has_cyrillic(desc), (
                    f"{handle.name} ({scope}.{field_name}) missing Russian field description"
                )

        # Required fields in JSON Schema match Pydantic field requiredness
        expected_required = [
            fname for fname, finfo in handle.arguments.model_fields.items() if finfo.is_required()
        ]
        assert params_schema.get("required", []) == expected_required

        # Example arguments pass Pydantic (dict & JSON), Draft 2020-12 JSON Schema, and semantic validation
        validated_dict = handle.arguments.model_validate(handle.example_arguments)
        validated_json = handle.arguments.model_validate_json(json.dumps(handle.example_arguments))
        assert validated_dict == validated_json
        Draft202012Validator(params_schema).validate(handle.example_arguments)
        assert validate_handle_arguments(handle.name, validated_dict) is None

        # All 16 parameterless handles accept ONLY {}
        if not canon_params:
            parameterless_count += 1
            assert handle.example_arguments == {}
            assert handle.arguments.model_validate({}) is not None
            assert handle.arguments.model_validate_json("{}") is not None
            _assert_rejected_both(handle.arguments, {"unexpected": True})

    assert parameterless_count == 16


def test_legacy_21_handles_match_common_py() -> None:
    """H-P1-T10 cross-check: baseline 21 handles in tests/_generator/common.py agree with CATALOG."""
    common_path = REPO_ROOT / "tests/_generator/common.py"
    spec = importlib.util.spec_from_file_location("legacy_common", common_path)
    assert spec is not None and spec.loader is not None
    legacy = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(legacy)

    checked = 0
    for tag in ("host", "web", "docker"):
        tag_catalog = available("local", [tag])
        for kind, rows in legacy.HANDLES[tag].items():
            for name, params_text, _ in rows:
                handle = tag_catalog[name]
                assert handle.kind == kind
                assert handle.timeout_s == 30
                expected_fields = (
                    set()
                    if params_text == "—"
                    else {part.strip().split(" ")[0] for part in params_text.split(",")}
                )
                assert set(handle.arguments.model_fields) == expected_fields
                checked += 1
    assert checked == 21


def test_e02_contract_examples_catalog_and_errors() -> None:
    """Cross-group consumer check: all E02 fixture calls and infra errors validate against H01/H02."""
    e02_path = REPO_ROOT / "docs/sources/attachments/E/stackhand-E02-contract-examples.json"
    payload = json.loads(e02_path.read_text(encoding="utf-8"))
    cases = payload["cases"]
    assert len(cases) == 14

    call_checks = 0
    infra_checks = 0
    for case in cases:
        tags = case.get("tags", [])
        if "catalog_check_after_clarification" in case:
            local_catalog = available("local", tags)
            for item in case["catalog_check_after_clarification"]:
                handle = local_catalog[item["handle"]]
                args_obj = handle.arguments.model_validate(item["arguments"])
                args_json = handle.arguments.model_validate_json(json.dumps(item["arguments"]))
                assert args_obj == args_json
                assert validate_handle_arguments(handle.name, args_obj) is None
                call_checks += 1

        if case["id"].startswith("E02-min-"):
            local_catalog = available("local", tags)
            assert len(local_catalog) == 20  # host (15) + web/apache (5), unsupported:1c/db add 0
            assert not any(name.startswith(("1c.", "db.")) for name in local_catalog)

        if case["id"].startswith("E02-control-"):
            local_catalog = available("local", tags)
            assert "host.volumes_usage" in local_catalog
            assert "host.auth_events" in local_catalog

        if isinstance(case.get("fixture"), dict) and "code" in case["fixture"]:
            err = HandleError.model_validate(case["fixture"])
            assert HandleError.model_validate_json(err.wire()) == err
            assert err.code == "infra"
            assert err.subcode in case["expected"]["required_facts"]
            infra_checks += 1

        prior = case.get("prior")
        if isinstance(prior, dict) and isinstance(prior.get("error"), dict):
            err = HandleError.model_validate(prior["error"])
            assert HandleError.model_validate_json(err.wire()) == err
            assert err.code == "infra"
            infra_checks += 1

    assert call_checks == 6
    assert infra_checks == 4


def test_iso_datetime_edge_cases_and_group_a_schema_contracts() -> None:
    """Verify HD-002 ISO 8601 edge cases and Group A validation-feedback.md schema expectations."""
    # Valid ISO 8601 forms preserve verbatim strings
    for good in (
        "2026-10-27T07:00:00Z",
        "2026-10-27T07:00:00z",
        "2026-10-27T07:00:00+00:00",
        "2026-10-27T07:00:00-00:00",
        "2026-10-27T10:00:00+03:00",
        "2026-10-27T01:30:00-05:30",
        "2026-10-27T07:00:00.123456Z",
        "2024-02-29T23:59:59Z",  # leap year
    ):
        win = Window.model_validate_json(json.dumps({"start": good, "end": "2026-12-31T23:59:59Z"}))
        assert win.start == good
        assert parse_iso_datetime(good).tzinfo is not None

    # Invalid ISO 8601 forms rejected in both validate and validate_json
    for bad in (
        "2026-02-29T00:00:00Z",  # non-leap year
        "2026-10-27T07:00:00+0300",  # missing colon in offset
        "2026-W44-2T00:00:00Z",  # week date
        "20261027T000000Z",  # compact basic format
        "2026-10-27T24:00:00Z",  # hour 24
        "2026-10-27T07:60:00Z",  # minute 60
        "2026-10-27T07:00:60Z",  # second 60
    ):
        _assert_rejected_both(Window, {"start": bad, "end": "2026-12-31T23:59:59Z"})

    # Group A validation-feedback.md exact schema contract checks:
    # 1. host.load_profile property order: resource, window, step; inline Window order: start, end with format: date-time
    profile_params = get_handle("host.load_profile").tool_schema()["function"]["parameters"]
    assert list(profile_params["properties"].keys()) == ["resource", "window", "step"]
    window_def = profile_params["properties"]["window"]
    assert window_def["type"] == "object"
    assert list(window_def["properties"].keys()) == ["start", "end"]
    assert window_def["properties"]["start"]["format"] == "date-time"
    assert window_def["properties"]["end"]["format"] == "date-time"
    assert window_def["additionalProperties"] is False

    # 2. web.errors.status exposes integer [400..599] | null with minimum/maximum keys
    web_err_params = get_handle("web.errors").tool_schema()["function"]["parameters"]
    status_any_of = web_err_params["properties"]["status"]["anyOf"]
    assert {"type": "integer", "minimum": 400, "maximum": 599} in status_any_of
    assert {"type": "null"} in status_any_of

    # 3. web.cert_expiry.as_of exposes string format: date-time | null
    cert_params = get_handle("web.cert_expiry").tool_schema()["function"]["parameters"]
    as_of_any_of = cert_params["properties"]["as_of"]["anyOf"]
    assert {"type": "string", "format": "date-time"} in as_of_any_of
    assert {"type": "null"} in as_of_any_of

    # 4. Handles with all-optional parameters accept {} cleanly
    for opt_only in ("host.backup_files", "host.log_errors", "web.cert_expiry"):
        cls = get_handle(opt_only).arguments
        assert cls.model_validate({}) == cls.model_validate_json("{}")


def test_ollama_v04021_no_refs_and_inlined_window_schemas() -> None:
    """Regression for Ollama v0.40.21 qwen3.5 XML parser: 0 $ref/$defs, explicit inline object schemas."""
    required_window_handles: list[str] = []
    optional_window_handles: list[str] = []

    for handle in CATALOG:
        direct_schema = handle.arguments.model_json_schema()
        tool_params = handle.tool_schema()["function"]["parameters"]
        assert direct_schema == tool_params, f"{handle.name}: model_json_schema != tool_schema parameters"

        # Strictly zero $ref and zero $defs anywhere in the schema tree
        leaked_refs = _find_keys_recursive(tool_params, frozenset({"$ref", "$defs"}))
        assert leaked_refs == [], f"{handle.name}: leaked $ref/$defs at {leaked_refs}"

        # Must remain valid Draft 2020-12 JSON Schema
        Draft202012Validator.check_schema(tool_params)

        props = tool_params.get("properties", {})
        if "window" in props:
            win_prop = props["window"]
            assert isinstance(win_prop.get("description"), str) and _has_cyrillic(win_prop["description"])
            if "window" in tool_params.get("required", []):
                required_window_handles.append(handle.name)
                assert win_prop["type"] == "object"
                assert list(win_prop["properties"].keys()) == ["start", "end"]
                assert win_prop["required"] == ["start", "end"]
                assert win_prop["additionalProperties"] is False
                assert win_prop["properties"]["start"]["format"] == "date-time"
                assert win_prop["properties"]["end"]["format"] == "date-time"
            else:
                optional_window_handles.append(handle.name)

    assert len(required_window_handles) == 14
    assert optional_window_handles == ["host.log_errors"]

    # host.log_errors: anyOf[0] is inline Window object schema (no $ref), anyOf[1] is null
    log_err_win = get_handle("host.log_errors").tool_schema()["function"]["parameters"]["properties"]["window"]
    assert log_err_win["default"] is None
    assert "anyOf" in log_err_win and len(log_err_win["anyOf"]) == 2
    win_branch, null_branch = log_err_win["anyOf"]
    assert win_branch["type"] == "object"
    assert list(win_branch["properties"].keys()) == ["start", "end"]
    assert win_branch["required"] == ["start", "end"]
    assert win_branch["additionalProperties"] is False
    assert _has_cyrillic(win_branch["description"])
    assert null_branch == {"type": "null"}

    # web.errors: status preserves anyOf[integer 400..599, null]
    status_schema = get_handle("web.errors").tool_schema()["function"]["parameters"]["properties"]["status"]
    assert status_schema["anyOf"] == [
        {"maximum": 599, "minimum": 400, "type": "integer"},
        {"type": "null"},
    ]


# ---------------------------------------------------------------------------
# H-P8: 4 E17-grounded handle description guards & schema token diet budget
# ---------------------------------------------------------------------------


def test_e17_handle_description_guards() -> None:
    """H-P8: all 4 E17-grounded Russian clarifications appear in emitted tool_schema()."""
    # 1. web.cert_expiry.site: forbid empty string "", instruct omit or null for all sites
    cert_tool = get_handle("web.cert_expiry").tool_schema()
    site_desc = cert_tool["function"]["parameters"]["properties"]["site"]["description"]
    assert 'Не передавайте пустую строку ""' in site_desc
    assert "опустите поле или передайте null" in site_desc
    assert "всех сайтов" in site_desc
    _assert_rejected_both(get_handle("web.cert_expiry").arguments, {"site": ""})

    # 2. host.volumes_usage: last_snapshot is last snapshot time, NOT requested period.end
    vol_desc = get_handle("host.volumes_usage").tool_schema()["function"]["description"]
    assert "last_snapshot" in vol_desc
    assert "period.end" in vol_desc
    assert "последнего снимка" in vol_desc
    assert "не конец" in vol_desc

    # 3. host.sched_jobs: exit_code & duration apply only to last_start..last_end, not all runs
    sched_tool = get_handle("host.sched_jobs").tool_schema()
    sched_desc = sched_tool["function"]["description"]
    assert "exit_code" in sched_desc
    assert "длительность" in sched_desc
    assert "last_start..last_end" in sched_desc
    assert "не обобщать на все запуски" in sched_desc
    # Canon handle-descriptions.md line 74: window description states 7-day default
    sched_win_desc = sched_tool["function"]["parameters"]["properties"]["window"]["description"]
    assert "7 сут" in sched_win_desc

    # 4. web.errors: top_url is most frequent URL among errors, not necessarily majority or all errors
    web_err_desc = get_handle("web.errors").tool_schema()["function"]["description"]
    assert "top_url" in web_err_desc
    assert "наиболее частый URL" in web_err_desc
    assert "не обязательно большинство или все ошибки" in web_err_desc


def test_schema_token_diet_and_concise_window_descriptions() -> None:
    """H-P8: 24 local tool schemas stay compact under real GGUF tokenizers with 1-line Window fields."""
    from stackhand.inference import load_text_token_counter

    local_handles = available("local", ("host", "web", "docker"))
    assert len(local_handles) == 24
    local_schemas = [h.tool_schema() for h in local_handles.values()]
    compact_local_json = json.dumps(local_schemas, ensure_ascii=False, separators=(",", ":"))

    # Tight post-diet ceiling (pre-diet was 9,384 tokens; post-diet is ~5,039 tokens)
    for candidate_id in ("qwen38-27b", "qwen36-35b-a3b"):
        count_tokens = load_text_token_counter(candidate_id)
        tokens = count_tokens(compact_local_json)
        assert tokens <= 5500, (
            f"24 local tool schemas regressed token budget for {candidate_id}: {tokens} > 5500"
        )

    # Every windowed handle must keep Window.start / Window.end concise 1-liners (<= 80 chars)
    # and zero $ref / $defs anywhere in CATALOG.
    window_checked = 0
    for handle in CATALOG:
        params = handle.tool_schema()["function"]["parameters"]
        assert _find_keys_recursive(params, frozenset({"$ref", "$defs"})) == []
        win_prop = params.get("properties", {}).get("window")
        if win_prop is None:
            continue
        win_obj = win_prop if win_prop.get("type") == "object" else win_prop["anyOf"][0]
        for bound_field in ("start", "end"):
            desc = win_obj["properties"][bound_field]["description"]
            assert isinstance(desc, str) and _has_cyrillic(desc)
            assert "\n" not in desc
            assert len(desc) <= 80, f"{handle.name}.window.{bound_field} too verbose: {len(desc)} chars"
        if win_prop is not win_obj:
            obj_desc = win_obj.get("description", "")
            assert isinstance(obj_desc, str) and _has_cyrillic(obj_desc) and len(obj_desc) <= 80
        window_checked += 1

    assert window_checked == 15
