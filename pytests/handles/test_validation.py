"""Tests for H02 & H06: post-dispatch semantic validation, verbatim 9-row texts, and precedence."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from stackhand.handles import (
    HANDLE_SEMANTIC_CHECKS,
    HANDLES_BY_NAME,
    INVALID_PARAM_MESSAGES,
    ValidationContext,
    Window,
    check_backup_paths,
    check_container_ambiguity,
    check_dir_type,
    check_log_type,
    check_path_representable,
    check_site,
    check_unit,
    check_window,
    get_handle,
    infra_error,
    invalid_param,
    validate_handle_arguments,
)
from stackhand.handles.catalog import InspectPathCheckArgs, LoadPeaksArgs

REPO_ROOT = Path(__file__).resolve().parents[2]


# ---------------------------------------------------------------------------
# H-P1-T04: Window ordering and cross-offset equality
# ---------------------------------------------------------------------------


def test_window_reversed_and_equal_different_offsets() -> None:
    """H-P1-T04: swapped bounds preserve exact offsets; equal instants across offsets yield row 2."""
    # Example 1: host.load_peaks with +03:00 offsets (verbatim example from handle-argument-errors.md)
    peaks_cls = get_handle("host.load_peaks").arguments
    peaks_args = peaks_cls.model_validate_json(
        '{"resource":"cpu","threshold_pct":80,'
        '"window":{"start":"2026-10-27T10:00:00+03:00","end":"2026-10-26T10:00:00+03:00"}}'
    )
    err_rev = validate_handle_arguments("host.load_peaks", peaks_args)
    assert err_rev is not None
    assert err_rev.code == "invalid-param"
    assert err_rev.subcode is None
    assert err_rev.comment == "Начало окна должно быть раньше конца."
    assert err_rev.example == "start=2026-10-26T10:00:00+03:00, end=2026-10-27T10:00:00+03:00"
    assert err_rev.wire() == (
        '{"code":"invalid-param","comment":"Начало окна должно быть раньше конца.",'
        '"example":"start=2026-10-26T10:00:00+03:00, end=2026-10-27T10:00:00+03:00"}'
    )
    # Arguments must NOT be mutated by validation
    assert isinstance(peaks_args, LoadPeaksArgs)
    assert peaks_args.window.start == "2026-10-27T10:00:00+03:00"
    assert peaks_args.window.end == "2026-10-26T10:00:00+03:00"

    # Example 2: host.load_profile with Z offsets (verbatim example from handle-argument-errors.md)
    profile_cls = get_handle("host.load_profile").arguments
    profile_args = profile_cls.model_validate_json(
        '{"resource":"cpu","step":"hour",'
        '"window":{"start":"2026-10-28T00:00:00Z","end":"2026-10-27T00:00:00Z"}}'
    )
    err_z = validate_handle_arguments("host.load_profile", profile_args)
    assert err_z is not None
    assert err_z.wire() == (
        '{"code":"invalid-param","comment":"Начало окна должно быть раньше конца.",'
        '"example":"start=2026-10-27T00:00:00Z, end=2026-10-28T00:00:00Z"}'
    )

    # Example 3: reversed across DIFFERENT offsets (+03:00 vs Z) preserves BOTH original offsets
    mixed_rev = Window.model_validate_json(
        '{"start":"2026-10-27T11:00:00+03:00","end":"2026-10-27T07:00:00Z"}'
    )
    err_mixed = check_window(mixed_rev)
    assert err_mixed is not None
    assert err_mixed.comment == "Начало окна должно быть раньше конца."
    assert err_mixed.example == "start=2026-10-27T07:00:00Z, end=2026-10-27T11:00:00+03:00"

    # Example 4: same UTC instant with different offsets (10:00+03:00 == 07:00Z) -> distinct row 2
    equal_args = profile_cls.model_validate_json(
        '{"resource":"cpu","step":"hour",'
        '"window":{"start":"2026-10-27T10:00:00+03:00","end":"2026-10-27T07:00:00Z"}}'
    )
    err_eq = validate_handle_arguments("host.load_profile", equal_args)
    assert err_eq is not None
    assert err_eq.code == "invalid-param"
    assert err_eq.subcode is None
    assert err_eq.comment == "Границы окна совпадают. Начало окна должно быть раньше конца."
    assert err_eq.example == (
        "Возьмите из исходного запроса две разные границы. "
        "В start передайте начало периода, в end — его конец."
    )
    assert err_eq.comment != err_rev.comment
    assert err_eq.example != err_rev.example

    # Valid cross-offset window (10:00+03:00 == 07:00Z < 08:00Z) passes
    ok_win = Window.model_validate_json(
        '{"start":"2026-10-27T10:00:00+03:00","end":"2026-10-27T08:00:00Z"}'
    )
    assert check_window(ok_win) is None


# ---------------------------------------------------------------------------
# H-P1-T05: Path representability (U+0000 vs literal "\u0000")
# ---------------------------------------------------------------------------


def test_path_nul_vs_literal_escape_sequence() -> None:
    """H-P1-T05: decoded U+0000 gives invalid-param; literal backslash + u0000 passes path check."""
    insp_cls = get_handle("insp.path_check").arguments

    # JSON \u0000 decodes to real U+0000 character ("\x00")
    args_with_nul = insp_cls.model_validate_json(r'{"path": "/backup/pg\u0000/latest"}')
    assert isinstance(args_with_nul, InspectPathCheckArgs)
    assert "\x00" in args_with_nul.path
    err = validate_handle_arguments("insp.path_check", args_with_nul)
    assert err is not None
    assert err.code == "invalid-param"
    assert err.subcode is None
    assert err.comment == "В path недопустим нулевой символ. Нужен путь Linux без U+0000."
    assert err.example == "Передайте точный путь из описания или вопроса без добавленного нулевого символа."

    # JSON \\u0000 decodes to literal text r"\u0000" (6 characters, NO U+0000)
    args_literal = insp_cls.model_validate_json(r'{"path": "/backup/pg\\u0000/latest"}')
    assert isinstance(args_literal, InspectPathCheckArgs)
    assert args_literal.path == r"/backup/pg\u0000/latest"
    assert "\x00" not in args_literal.path
    assert validate_handle_arguments("insp.path_check", args_literal) is None

    # Also verify all other path-bearing handles apply the same rule
    for handle_name, raw_json_nul, raw_json_lit in (
        ("host.path_size", r'{"path": "/var/log\u0000"}', r'{"path": "/var/log\\u0000"}'),
        ("host.backup_files", r'{"path": "/backup\u0000"}', r'{"path": "/backup\\u0000"}'),
        (
            "host.log_excerpt",
            r'{"filter":"err","window":{"start":"2026-10-27T06:00:00Z","end":"2026-10-27T07:00:00Z"},"max_lines":10,"path":"/var/log/a\u0000.log"}',
            r'{"filter":"err","window":{"start":"2026-10-27T06:00:00Z","end":"2026-10-27T07:00:00Z"},"max_lines":10,"path":"/var/log/a\\u0000.log"}',
        ),
    ):
        cls = get_handle(handle_name).arguments
        err_nul = validate_handle_arguments(handle_name, cls.model_validate_json(raw_json_nul))
        assert err_nul is not None
        assert err_nul.comment == INVALID_PARAM_MESSAGES["path_nul"].comment
        assert validate_handle_arguments(handle_name, cls.model_validate_json(raw_json_lit)) is None


# ---------------------------------------------------------------------------
# H-P1-T06: web.cert_expiry (unknown site vs infra/permission-denied & source-missing)
# ---------------------------------------------------------------------------


def test_web_cert_expiry_unknown_site_vs_infra_errors() -> None:
    """H-P1-T06: unknown site -> invalid-param; known site passes semantic check for infra outcomes."""
    cert_cls = get_handle("web.cert_expiry").arguments
    ctx = ValidationContext(configured_https_sites=("portal", "shop.test"))

    # Unknown site against complete list -> invalid-param ("сайт")
    unknown_args = cert_cls.model_validate({"site": "legacy.test", "as_of": "2026-12-08T12:00:00Z"})
    err = validate_handle_arguments("web.cert_expiry", unknown_args, ctx)
    assert err is not None
    assert err.code == "invalid-param"
    assert err.subcode is None
    assert err.comment == (
        "В site допустим идентификатор настроенного HTTPS-сайта этого сервера. "
        "Указанного сайта в перечне нет."
    )
    assert err.example == (
        "Для одного сайта передайте его идентификатор из описания. "
        "Для обзора всех HTTPS-сайтов опустите site."
    )

    # Empty complete list with explicit site -> invalid-param; with site=None -> valid (returns data=[])
    empty_ctx = ValidationContext(configured_https_sites=())
    assert validate_handle_arguments("web.cert_expiry", cert_cls.model_validate({"site": "portal"}), empty_ctx) == err
    assert validate_handle_arguments("web.cert_expiry", cert_cls.model_validate({"site": None}), empty_ctx) is None
    assert validate_handle_arguments("web.cert_expiry", cert_cls.model_validate({}), empty_ctx) is None

    # Known site with any valid as_of (including expired/future dates) passes semantic validation
    for as_of in (None, "2020-01-01T00:00:00Z", "2026-12-08T12:00:00Z", "2035-01-01T00:00:00+03:00"):
        known_args = cert_cls.model_validate({"site": "portal", "as_of": as_of})
        assert validate_handle_arguments("web.cert_expiry", known_args, ctx) is None

    # When certificate read for known site fails, outcome is infra/permission-denied or infra/source-missing
    perm_err = infra_error(
        "permission-denied",
        "Учётка не может прочитать файл сертификата сайта portal.",
        "Проверьте права чтения сертификата для выбранного сайта.",
    )
    assert perm_err.code == "infra"
    assert perm_err.subcode == "permission-denied"

    missing_err = infra_error(
        "source-missing",
        "Файл сертификата настроенного сайта portal отсутствует.",
        "Источник сертификата сайта недоступен по настроенному пути.",
    )
    assert missing_err.code == "infra"
    assert missing_err.subcode == "source-missing"


# ---------------------------------------------------------------------------
# All remaining dictionary rows & nuanced semantic boundaries
# ---------------------------------------------------------------------------


def test_all_remaining_dictionary_rows_and_edge_cases() -> None:
    """Verify backup_paths, dir_type, log_type, unit (complete vs general journal), and container."""
    valid_win = {"start": "2026-10-26T07:00:00Z", "end": "2026-10-27T07:00:00Z"}

    # Row 4: каталог из паспорта (host.backup_files with omitted/null path and empty backup_paths)
    backup_cls = get_handle("host.backup_files").arguments
    for payload in ({}, {"path": None}):
        args = backup_cls.model_validate(payload)
        err_no_passport = validate_handle_arguments(
            "host.backup_files", args, ValidationContext(backup_paths=())
        )
        assert err_no_passport is not None
        assert err_no_passport.comment == INVALID_PARAM_MESSAGES["backup_paths_missing"].comment
        assert err_no_passport.example == INVALID_PARAM_MESSAGES["backup_paths_missing"].example

        # With passport backup paths populated -> valid (even if path_kind were somehow set)
        assert (
            validate_handle_arguments(
                "host.backup_files",
                args,
                ValidationContext(backup_paths=("/backup/pg",), path_kind="file"),
            )
            is None
        )

    # Row 5: тип каталога (host.backup_files explicit path & host.path_size)
    err_backup_file = validate_handle_arguments(
        "host.backup_files",
        backup_cls.model_validate({"path": "/backup/pg/dump.sql"}),
        ValidationContext(path_kind="file"),
    )
    assert err_backup_file is not None
    assert err_backup_file.comment == INVALID_PARAM_MESSAGES["path_not_dir"].comment
    assert err_backup_file.example == INVALID_PARAM_MESSAGES["path_not_dir"].example

    path_size_cls = get_handle("host.path_size").arguments
    err_size_file = validate_handle_arguments(
        "host.path_size",
        path_size_cls.model_validate({"path": "/etc/hosts"}),
        ValidationContext(path_kind="file"),
    )
    assert err_size_file == err_backup_file
    assert (
        validate_handle_arguments(
            "host.path_size",
            path_size_cls.model_validate({"path": "/var/backups"}),
            ValidationContext(path_kind="directory"),
        )
        is None
    )
    # Missing object is NOT invalid-param (it maps to infra/source-missing at read time)
    assert (
        validate_handle_arguments(
            "host.path_size",
            path_size_cls.model_validate({"path": "/nonexistent"}),
            ValidationContext(path_kind="missing"),
        )
        is None
    )

    # Row 6: тип журнала (host.log_excerpt)
    excerpt_cls = get_handle("host.log_excerpt").arguments
    excerpt_args = excerpt_cls.model_validate(
        {"filter": "", "window": valid_win, "max_lines": 10, "path": "/var/log"}
    )
    err_log_dir = validate_handle_arguments(
        "host.log_excerpt", excerpt_args, ValidationContext(path_kind="directory")
    )
    assert err_log_dir is not None
    assert err_log_dir.comment == INVALID_PARAM_MESSAGES["path_not_log"].comment
    assert err_log_dir.example == INVALID_PARAM_MESSAGES["path_not_log"].example
    assert (
        validate_handle_arguments(
            "host.log_excerpt", excerpt_args, ValidationContext(path_kind="file")
        )
        is None
    )
    assert (
        validate_handle_arguments(
            "host.log_excerpt", excerpt_args, ValidationContext(path_kind="missing")
        )
        is None
    )

    # Row 7: служба (host.log_errors: complete observed_units vs general journal filter mode)
    log_err_cls = get_handle("host.log_errors").arguments
    log_err_args = log_err_cls.model_validate({"window": valid_win, "unit": "billing.service"})
    # General system journal (no explicit complete observed_units) -> unit is a filter, NOT invalid-param!
    assert validate_handle_arguments("host.log_errors", log_err_args, ValidationContext()) is None
    assert (
        validate_handle_arguments(
            "host.log_errors", log_err_args, ValidationContext(observed_units=None)
        )
        is None
    )
    # Explicit complete observed_units excluding billing.service -> invalid-param ("служба")
    err_unit = validate_handle_arguments(
        "host.log_errors",
        log_err_args,
        ValidationContext(observed_units=("nginx.service", "cron.service")),
    )
    assert err_unit is not None
    assert err_unit.comment == INVALID_PARAM_MESSAGES["unit_unknown"].comment
    assert err_unit.example == INVALID_PARAM_MESSAGES["unit_unknown"].example
    # unit omitted or null -> overview mode, always valid even with restricted observed_units
    assert (
        validate_handle_arguments(
            "host.log_errors",
            log_err_cls.model_validate({"window": None, "unit": None}),
            ValidationContext(observed_units=("nginx.service",)),
        )
        is None
    )

    # Row 9: контейнер (docker.log_excerpt: ambiguous >1 vs unique 1 vs missing 0)
    docker_cls = get_handle("docker.log_excerpt").arguments
    docker_args = docker_cls.model_validate(
        {"filter": "err", "window": valid_win, "max_lines": 20, "container": "acc"}
    )
    err_amb_flag = validate_handle_arguments(
        "docker.log_excerpt", docker_args, ValidationContext(container_ambiguous=True)
    )
    err_amb_list = validate_handle_arguments(
        "docker.log_excerpt",
        docker_args,
        ValidationContext(container_matches=("acc-api", "acc-worker")),
    )
    assert err_amb_flag is not None
    assert err_amb_flag == err_amb_list
    assert err_amb_flag.comment == INVALID_PARAM_MESSAGES["container_ambiguous"].comment
    assert err_amb_flag.example == INVALID_PARAM_MESSAGES["container_ambiguous"].example
    # 0 matches -> infra/source-missing at read time, NOT invalid-param; 1 match -> valid
    assert (
        validate_handle_arguments(
            "docker.log_excerpt", docker_args, ValidationContext(container_matches=())
        )
        is None
    )
    assert (
        validate_handle_arguments(
            "docker.log_excerpt", docker_args, ValidationContext(container_matches=("acc-api",))
        )
        is None
    )

    # Standalone helper sanity checks
    assert check_path_representable(None) is None
    assert check_backup_paths("/backup", ()) is None
    assert check_dir_type("directory") is None
    assert check_log_type("regular") is None
    assert check_unit("a.service", ("a.service",)) is None
    assert check_site("portal", ("portal",)) is None
    assert check_container_ambiguity(False, ("only-one",)) is None


def test_validation_precedence_first_defect_wins() -> None:
    """Invariant 4: strict order (1) window UTC -> (2) path U+0000 -> (3) object facts; first defect wins."""
    reversed_win = {"start": "2026-10-27T10:00:00+03:00", "end": "2026-10-26T10:00:00+03:00"}
    valid_win = {"start": "2026-10-26T10:00:00+03:00", "end": "2026-10-27T10:00:00+03:00"}

    # host.log_errors: reversed window + unknown unit -> window error FIRST (explicit canon example!)
    log_err_cls = get_handle("host.log_errors").arguments
    err1 = validate_handle_arguments(
        "host.log_errors",
        log_err_cls.model_validate({"window": reversed_win, "unit": "missing.service"}),
        ValidationContext(observed_units=("nginx.service",)),
    )
    assert err1 is not None
    assert err1.comment == INVALID_PARAM_MESSAGES["window_reversed"].comment

    # host.log_excerpt: reversed window + U+0000 path + directory -> window error FIRST
    excerpt_cls = get_handle("host.log_excerpt").arguments
    err2 = validate_handle_arguments(
        "host.log_excerpt",
        excerpt_cls.model_validate(
            {"filter": "err", "window": reversed_win, "max_lines": 5, "path": "/var/log\x00"}
        ),
        ValidationContext(path_kind="directory"),
    )
    assert err2 is not None
    assert err2.comment == INVALID_PARAM_MESSAGES["window_reversed"].comment

    # host.log_excerpt: valid window + U+0000 path + directory -> path NUL error BEFORE log_type
    err3 = validate_handle_arguments(
        "host.log_excerpt",
        excerpt_cls.model_validate(
            {"filter": "err", "window": valid_win, "max_lines": 5, "path": "/var/log\x00"}
        ),
        ValidationContext(path_kind="directory"),
    )
    assert err3 is not None
    assert err3.comment == INVALID_PARAM_MESSAGES["path_nul"].comment

    # host.backup_files: U+0000 path + file kind -> path NUL BEFORE dir_type
    backup_cls = get_handle("host.backup_files").arguments
    err4 = validate_handle_arguments(
        "host.backup_files",
        backup_cls.model_validate({"path": "/backup\x00/file"}),
        ValidationContext(path_kind="file"),
    )
    assert err4 is not None
    assert err4.comment == INVALID_PARAM_MESSAGES["path_nul"].comment

    # docker.log_excerpt: equal window + ambiguous container -> window BEFORE container
    docker_cls = get_handle("docker.log_excerpt").arguments
    err5 = validate_handle_arguments(
        "docker.log_excerpt",
        docker_cls.model_validate(
            {
                "filter": "",
                "window": {"start": "2026-10-27T10:00:00+03:00", "end": "2026-10-27T07:00:00Z"},
                "max_lines": 10,
                "container": "acc",
            }
        ),
        ValidationContext(container_ambiguous=True),
    )
    assert err5 is not None
    assert err5.comment == INVALID_PARAM_MESSAGES["window_equal"].comment

    # Wrong handle name or mismatched Arguments type raises loudly
    with pytest.raises(KeyError):
        validate_handle_arguments("host.does_not_exist", backup_cls.model_validate({}))
    with pytest.raises(TypeError):
        validate_handle_arguments("host.path_size", backup_cls.model_validate({}))


# ---------------------------------------------------------------------------
# Independent canon oracle against docs/canon/design/handle-argument-errors.md
# ---------------------------------------------------------------------------


def test_canon_dictionary_and_applicability_oracle() -> None:
    """Directly verify all 9 dictionary rows and all 36 applicability rows against canon Markdown."""
    text = (REPO_ROOT / "docs/canon/design/handle-argument-errors.md").read_text(encoding="utf-8")

    # 1. Extract the 9-row dictionary table under "# Точные тексты для модели"
    dict_section = text.split("# Точные тексты для модели")[1].split("# Проверки всех ручек")[0]
    canon_rows: list[tuple[str, str, str]] = []
    for line in dict_section.splitlines():
        stripped = line.strip()
        if not stripped.startswith("|") or stripped.startswith(("| Проверка", "|---")):
            continue
        cols = [c.strip() for c in stripped.strip("|").split("|")]
        if len(cols) == 4:
            canon_rows.append((cols[0], cols[2], cols[3]))

    assert len(canon_rows) == 9
    impl_rows = [(m.rule, m.comment, m.example) for m in INVALID_PARAM_MESSAGES.values()]
    assert impl_rows == canon_rows

    # 2. Extract all 36 handle applicability rows under "# Проверки всех ручек"
    checks_section = text.split("# Проверки всех ручек")[1].split("# Что получает следующий ход")[0]
    label_to_kind = {
        "окно": "window",
        "путь": "path",
        "каталог из паспорта": "backup_paths",
        "тип каталога": "dir_type",
        "тип журнала": "log_type",
        "служба": "unit",
        "сайт": "site",
        "контейнер": "container",
    }
    canon_applicability: dict[str, tuple[str, ...]] = {}
    for line in checks_section.splitlines():
        stripped = line.strip()
        if not stripped.startswith("| `"):
            continue
        cols = [c.strip() for c in stripped.strip("|").split("|")]
        match = re.fullmatch(r"`((?:host|web|docker|insp)\.[a-z_]+)`", cols[0])
        if not match:
            continue
        handle_name = match.group(1)
        raw_rules = cols[1]
        if raw_rules == "—":
            canon_applicability[handle_name] = ()
        else:
            rules = tuple(label_to_kind[part.strip()] for part in raw_rules.split(","))
            canon_applicability[handle_name] = rules

    assert len(canon_applicability) == 36
    assert set(HANDLE_SEMANTIC_CHECKS) == set(HANDLES_BY_NAME)
    assert dict(HANDLE_SEMANTIC_CHECKS) == canon_applicability

    # Verify JSON wire serialization of every one of the 9 rows has exact 3 keys and verbatim text
    for msg in INVALID_PARAM_MESSAGES.values():
        example = (
            msg.example.format(end="2026-10-26T07:00:00Z", start="2026-10-27T07:00:00Z")
            if "{end}" in msg.example
            else msg.example
        )
        wire_obj = json.loads(invalid_param(msg.comment, example).wire())
        assert wire_obj == {
            "code": "invalid-param",
            "comment": msg.comment,
            "example": example,
        }
