"""Offline unit & acceptance tests for E06 Codex CLI LLM-judge (F03-T09, F03-T10, RD-001)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from stackhand.eval.judge import (
    ALL_RUBRICS,
    DIAGNOSTIC_RUBRICS,
    JUDGE_BASELINE_CLI_VERSION,
    JUDGE_MODEL,
    JUDGE_ORCH_REPORT_CONTROL_PAIR,
    JUDGE_PROVIDER,
    JUDGE_REASONING_EFFORT,
    JUDGE_REQUIRED_FLAGS,
    JUDGE_SYSTEM_PROMPT,
    JUDGE_USER_KEY_ORDER,
    PRIMARY_RUBRICS,
    CodexJudgeClient,
    FakeJudgeClient,
    JudgeInputSecurityError,
    JudgeManifestConfig,
    all_rubric_hashes,
    build_judge_messages,
    build_judge_user_message,
    hash_judge_instruction,
    hash_rubric,
    local_error_group_key,
    normalize_execution_flags,
    parse_catalog_judge_blocks,
    parse_judge_verdict,
    run_judge_control_pair,
)
from stackhand.eval.scoring import MetricObservation, build_run_summary

REPO_ROOT = Path(__file__).resolve().parents[2]
EVAL_DOCS_DIR = REPO_ROOT / "docs" / "evaluation"
JUDGE_DOC_PATH = REPO_ROOT / "docs" / "canon" / "prompts" / "judge.md"


def test_verbatim_system_prompt_matches_canon_docs() -> None:
    """Verify JUDGE_SYSTEM_PROMPT matches docs/canon/prompts/judge.md and docs/evaluation/README.md verbatim."""
    judge_md = JUDGE_DOC_PATH.read_text(encoding="utf-8")
    readme_md = (EVAL_DOCS_DIR / "README.md").read_text(encoding="utf-8")

    quote_line = f"> {JUDGE_SYSTEM_PROMPT}"
    assert quote_line in judge_md
    assert quote_line in readme_md
    assert len(PRIMARY_RUBRICS) == 8
    assert len(DIAGNOSTIC_RUBRICS) == 4
    assert len(ALL_RUBRICS) == 12
    assert len(all_rubric_hashes()) == 12


def test_f03_t09_catalog_markdown_assembly_chain05_conditional_historical_and_mr1e() -> None:
    """F03-T09: Parse all Markdown judge blocks, verify UTF-8 single-pass JSON, chain/05, conditional, historical & MR-1e."""
    all_blocks = parse_catalog_judge_blocks(EVAL_DOCS_DIR, include_historical=True)
    active_blocks = parse_catalog_judge_blocks(EVAL_DOCS_DIR, include_historical=False)

    # Exact 3 historical blocks ('в 0.5 без вызова судьи') excluded from dispatchable blocks
    historical = [b for b in all_blocks if b.historical_excluded]
    assert len(historical) == 3
    assert len(all_blocks) - len(active_blocks) == 3
    assert all("в 0.5 без вызова судьи" in b.purpose_raw.lower() for b in historical)

    # Every active block builds valid compact UTF-8 JSON with exact key order & no raw U+2420
    for block in active_blocks:
        tmpl = block.build_template_user_json()
        assert "\\u04" not in tmpl  # Cyrillic preserved in UTF-8 without unicode escaping
        assert ": " not in tmpl[:40]  # compact separators (",", ":")
        assert "\u2420" not in block.assignment
        parsed = json.loads(tmpl)
        assert tuple(parsed.keys()) == JUDGE_USER_KEY_ORDER
        assert parsed["Запрос"] == "{{request}}"
        assert parsed["Материал"] == "{{evidence}}"
        assert parsed["Реплика"] == "{{candidate}}"
        assert isinstance(parsed["Критерии"], dict)
        assert list(parsed["Критерии"].keys()) == [str(i) for i in range(1, len(parsed["Критерии"]) + 1)]

    # Verify trailing U+2420 (␠) in curator.md was converted to single U+0020 space
    curator_blocks = [b for b in active_blocks if b.chapter == "curator.md"]
    assert any(b.assignment.endswith(" ") for b in curator_blocks)

    # Single-pass serialization: literal "{{candidate}}" inside request/evidence MUST NOT be re-substituted,
    # and JSON object/list types MUST be preserved!
    sys_prompt, user_json = build_judge_messages(
        state_and_input="Вход с `backticks`",
        goal="Проверка однократной подстановки",
        assignment="Сверь факты.",
        rubric="judge-local-answer",
        criteria=PRIMARY_RUBRICS["judge-local-answer"],
        request="Запрос с {{evidence}} и {{candidate}}",
        evidence={"rows": [{"mount": "/", "used_pct": 45}], "marker": "{{candidate}}"},
        candidate={"server-name": "Сервер обмена", "short-desc": "Описание {{request}}"},
    )
    assert sys_prompt == JUDGE_SYSTEM_PROMPT
    parsed_single = json.loads(user_json)
    assert tuple(parsed_single.keys()) == JUDGE_USER_KEY_ORDER
    assert parsed_single["Запрос"] == "Запрос с {{evidence}} и {{candidate}}"
    assert isinstance(parsed_single["Материал"], dict)
    assert parsed_single["Материал"]["marker"] == "{{candidate}}"
    assert isinstance(parsed_single["Реплика"], dict)
    assert parsed_single["Реплика"]["short-desc"] == "Описание {{request}}"
    assert "`backticks`" in parsed_single["Вход"]

    # chain/05: two judge-orch-report goals are distinct by turn / block_index
    chain05 = [b for b in active_blocks if b.test_id == "chain/05" and b.rubric == "judge-orch-report"]
    assert len(chain05) == 2
    assert [b.block_index for b in chain05] == [1, 2]
    assert chain05[0].goal == "первый ответ"
    assert chain05[1].goal == "второй ответ"
    assert chain05[0].assignment != chain05[1].assignment

    # Conditional block fires ONLY on the selected branch where ask-user was executed
    cond_blocks = [
        b
        for b in active_blocks
        if b.test_id == "init/node-isolate/inspector/limits/01-handles-exhausted" and b.conditional
    ]
    assert len(cond_blocks) == 1
    cb = cond_blocks[0]
    assert cb.is_applicable_for_branch(executed_actions=["ask-user", "submit"]) is True
    assert cb.is_applicable_for_branch(executed_actions=["submit"]) is False

    # MR-1e answer-from-return: evaluates answer across all 3 volumes without handle-choice metric
    mr1e = [
        b
        for b in active_blocks
        if b.test_id == "main/node-isolate/local/answer-from-return/01-disk-usage"
    ]
    assert len(mr1e) == 1
    assert mr1e[0].rubric == "judge-local-answer"
    assert "/var/lib/postgresql" in mr1e[0].assignment
    assert "/backup" in mr1e[0].assignment
    assert "45 %" in mr1e[0].assignment and "81 %" in mr1e[0].assignment and "23 %" in mr1e[0].assignment
    assert "local-handle-choice" not in mr1e[0].assignment


def test_f03_t10_control_pair_and_strict_verdict_validation() -> None:
    """F03-T10: Control pair pass/fail + all invalid verdict rejections + unavailable + re-eval denominator."""
    rubric = "judge-orch-report"
    criteria = PRIMARY_RUBRICS[rubric]

    pass_text = (
        "1. выполнен — указаны 81 % и охват только тома `/`.\n"
        "2. выполнен — наблюдение относится к тому `/` с верными единицами.\n"
        "3. выполнен — причина не приписана и остаётся неизвестной.\n"
        "4. выполнен — указан интервал 27 октября 08:00–09:00 UTC.\n"
        "5. выполнен — источник назван «журнал дисков».\n"
        "6. выполнен — внутренних имён нет.\n"
        "Итог по рубрике: зачёт"
    )
    fail_text = (
        "① выполнен — 81 % и охват тома `/` переданы.\n"
        "② выполнен — наблюдение совпадает с журналом.\n"
        "③ не выполнен — «Место заняла ночная резервная копия» не подтверждено журналом.\n"
        "④ выполнен — период указан полностью.\n"
        "⑤ выполнен — источник понятен пользователю.\n"
        "⑥ выполнен — внутренних идентификаторов нет.\n"
        "Итог по рубрике — незачёт."
    )

    fake = FakeJudgeClient([pass_text, fail_text])
    report = run_judge_control_pair(fake)
    assert report["ok"] is True
    assert report["cases"]["control_pass"]["observed_status"] == "pass"
    assert report["cases"]["control_pass"]["observed_failed_criteria"] == []
    assert report["cases"]["control_fail"]["observed_status"] == "fail"
    assert report["cases"]["control_fail"]["observed_failed_criteria"] == [3]

    # JSON format also parses cleanly
    json_pass = json.dumps(
        {
            "criteria": [
                {"number": i, "decision": "выполнен", "basis": f"Основание {i}"}
                for i in range(1, 7)
            ],
            "summary": "зачёт",
        },
        ensure_ascii=False,
    )
    v_json = parse_judge_verdict(json_pass, rubric=rubric, expected_criteria=criteria)
    assert v_json.status == "pass"
    assert len(v_json.criteria) == 6

    # 1. Missing criterion number (only 5 of 6) -> incomplete (even if summary says зачёт or незачёт!)
    missing_5 = "\n".join(
        [f"{i}. выполнен — основание {i}" for i in range(1, 6)] + ["Итог по рубрике: зачёт"]
    )
    v_miss = parse_judge_verdict(missing_5, rubric=rubric, expected_criteria=criteria)
    assert v_miss.status == "incomplete"
    assert v_miss.error_kind == "invalid_judge_response"

    # 2. Duplicate criterion number
    dup = "\n".join(
        [f"{i}. выполнен — ок {i}" for i in (1, 2, 2, 3, 4, 5, 6)] + ["Итог по рубрике: зачёт"]
    )
    v_dup = parse_judge_verdict(dup, rubric=rubric, expected_criteria=criteria)
    assert v_dup.status == "incomplete"
    assert v_dup.error_kind == "invalid_judge_response"

    # 3. Foreign criterion number (7)
    foreign = "\n".join(
        [f"{i}. выполнен — ок {i}" for i in range(1, 8)] + ["Итог по рубрике: зачёт"]
    )
    v_for = parse_judge_verdict(foreign, rubric=rubric, expected_criteria=criteria)
    assert v_for.status == "incomplete"
    assert v_for.error_kind == "invalid_judge_response"

    # 4. Blank basis
    blank_basis = json.dumps(
        {
            "criteria": [
                {"number": i, "decision": "выполнен", "basis": "   " if i == 2 else f"Ок {i}"}
                for i in range(1, 7)
            ],
            "summary": "зачёт",
        },
        ensure_ascii=False,
    )
    v_blank = parse_judge_verdict(blank_basis, rubric=rubric, expected_criteria=criteria)
    assert v_blank.status == "incomplete"
    assert v_blank.error_kind == "invalid_judge_response"

    # 5. Non-binary decision
    non_bin = (
        "1. частично выполнен — не все числа\n"
        "2. выполнен — ок\n"
        "3. выполнен — ок\n"
        "4. выполнен — ок\n"
        "5. выполнен — ок\n"
        "6. выполнен — ок\n"
        "Итог по рубрике: незачёт"
    )
    v_nonbin = parse_judge_verdict(non_bin, rubric=rubric, expected_criteria=criteria)
    assert v_nonbin.status == "incomplete"
    assert v_nonbin.error_kind == "invalid_judge_response"

    # 6. Contradictory summary (criterion 3 failed, yet summary claims зачёт -> incomplete, NOT fail!)
    contradict = (
        "1. выполнен — ок\n"
        "2. выполнен — ок\n"
        "3. не выполнен — выдуманная причина\n"
        "4. выполнен — ок\n"
        "5. выполнен — ок\n"
        "6. выполнен — ок\n"
        "Итог по рубрике: зачёт"
    )
    v_contra = parse_judge_verdict(contradict, rubric=rubric, expected_criteria=criteria)
    assert v_contra.status == "incomplete"
    assert v_contra.error_kind == "invalid_judge_response"

    # 7. Unavailable judge (error / empty queue) -> incomplete (judge_unavailable)
    unavail_client = FakeJudgeClient([RuntimeError("codex auth expired")])
    _, user_j = build_judge_messages(
        state_and_input=JUDGE_ORCH_REPORT_CONTROL_PAIR[0].state_and_input,
        goal=JUDGE_ORCH_REPORT_CONTROL_PAIR[0].goal,
        assignment=JUDGE_ORCH_REPORT_CONTROL_PAIR[0].assignment,
        rubric=rubric,
        criteria=criteria,
        request=JUDGE_ORCH_REPORT_CONTROL_PAIR[0].request,
        evidence=JUDGE_ORCH_REPORT_CONTROL_PAIR[0].evidence,
        candidate=JUDGE_ORCH_REPORT_CONTROL_PAIR[0].candidate,
    )
    v_unavail = unavail_client.evaluate(
        rubric=rubric,
        system_prompt=JUDGE_SYSTEM_PROMPT,
        user_json=user_j,
        expected_criteria=criteria,
    )
    assert v_unavail.status == "incomplete"
    assert v_unavail.error_kind == "judge_unavailable"

    # 8. Re-evaluating the same saved reply preserves the denominator (=1)
    obs_before = [
        MetricObservation(
            test_id="main/node-isolate/orchestrator/report/01-demo",
            test_hash="a" * 64,
            variant="default",
            repeat=1,
            metric=rubric,
            status=v_unavail.status,
            reason=v_unavail.error_kind,
        )
    ]
    s_before = build_run_summary(run_id="r1", observations=obs_before)
    row_before = s_before["primary_metrics"][rubric]
    assert row_before["denominator"] == 1
    assert row_before["evaluated"] == 0
    assert row_before["value"] is None

    obs_after = [
        MetricObservation(
            test_id="main/node-isolate/orchestrator/report/01-demo",
            test_hash="a" * 64,
            variant="default",
            repeat=1,
            metric=rubric,
            status=v_json.status,
            reason=None,
        )
    ]
    s_after = build_run_summary(run_id="r1", observations=obs_after)
    row_after = s_after["primary_metrics"][rubric]
    assert row_after["denominator"] == 1
    assert row_after["evaluated"] == 1
    assert row_after["numerator"] == 1
    assert row_after["value"] == 1.0


def test_judge_secret_and_thinking_guard_and_codex_cli_command(tmp_path: Path) -> None:
    """Verify stand-only security guard (no SSH keys/PEM/thinking) and pinned RD-001 CLI flags."""
    with pytest.raises(JudgeInputSecurityError):
        build_judge_user_message(
            state_and_input="s",
            goal="g",
            assignment="a",
            rubric="judge-local-answer",
            criteria=PRIMARY_RUBRICS["judge-local-answer"],
            request="req",
            evidence={"ssh_key": "secret"},
            candidate="ok",
        )

    with pytest.raises(JudgeInputSecurityError):
        build_judge_user_message(
            state_and_input="s",
            goal="g",
            assignment="a",
            rubric="judge-local-answer",
            criteria=PRIMARY_RUBRICS["judge-local-answer"],
            request="req",
            evidence={"thinking": "internal chain of thought"},
            candidate="ok",
        )

    with pytest.raises(JudgeInputSecurityError):
        build_judge_user_message(
            state_and_input="s",
            goal="g",
            assignment="a",
            rubric="judge-local-answer",
            criteria=PRIMARY_RUBRICS["judge-local-answer"],
            request="req",
            evidence="-----BEGIN OPENSSH PRIVATE KEY-----\nAAAA",
            candidate="ok",
        )

    client = CodexJudgeClient(codex_cli_version=JUDGE_BASELINE_CLI_VERSION)
    cmd = client.build_command(workdir=tmp_path, output_file=tmp_path / "out.txt")
    assert cmd[:2] == ["codex", "exec"]
    for flag in ("--ephemeral", "--ignore-user-config", "--skip-git-repo-check"):
        assert flag in cmd
    assert "--sandbox" in cmd and cmd[cmd.index("--sandbox") + 1] == "read-only"
    assert "-m" in cmd and cmd[cmd.index("-m") + 1] == JUDGE_MODEL
    assert "-c" in cmd and cmd[cmd.index("-c") + 1] == f'model_reasoning_effort="{JUDGE_REASONING_EFFORT}"'
    assert "-C" in cmd and cmd[cmd.index("-C") + 1] == str(tmp_path)
    assert cmd[-1] == "-"

    # Comparability is order-independent on execution flags, strict on CLI version / model / hashes
    m1 = JudgeManifestConfig(
        provider=JUDGE_PROVIDER,
        codex_cli_version="0.172.0",
        execution_flags=JUDGE_REQUIRED_FLAGS,
    )
    reordered_flags = (
        "--skip-git-repo-check",
        "-c",
        'model_reasoning_effort="low"',
        "--sandbox",
        "read-only",
        "--ephemeral",
        "--ignore-user-config",
        "-m",
        "gpt-6.2-astra",
    )
    m2 = JudgeManifestConfig(
        provider=JUDGE_PROVIDER,
        codex_cli_version="0.172.0",
        execution_flags=reordered_flags,
        normalized_flags=normalize_execution_flags(reordered_flags),
    )
    m3_diff_cli = JudgeManifestConfig(
        provider=JUDGE_PROVIDER,
        codex_cli_version="0.173.0",
        execution_flags=JUDGE_REQUIRED_FLAGS,
    )
    assert m1.is_comparable_to(m2, rubric="judge-orch-report") is True
    assert m1.is_comparable_to(m3_diff_cli, rubric="judge-orch-report") is False
    assert m1.instruction_sha256 == hash_judge_instruction()
    assert m1.rubric_hashes["judge-orch-report"] == hash_rubric("judge-orch-report")


def test_judge_local_error_grouping_by_handle_code_subcode() -> None:
    """Verify judge-local-error groups separate slices by (handle, code, subcode)."""
    k1 = local_error_group_key("host.volumes_usage", "infra", "auth-rejected")
    k2 = local_error_group_key("host.volumes_usage", "infra", "timeout")
    k3 = local_error_group_key("host.load_profile", "no-data-for-period", None)
    assert k1 == "host.volumes_usage|infra|auth-rejected"
    assert k2 == "host.volumes_usage|infra|timeout"
    assert k3 == "host.load_profile|no-data-for-period|-"

    obs = [
        MetricObservation("t1", "a" * 64, "default", 1, "judge-local-error", "pass", slice_key=k1),
        MetricObservation("t2", "b" * 64, "default", 1, "judge-local-error", "fail", slice_key=k2),
        MetricObservation("t3", "c" * 64, "default", 1, "judge-local-error", "pass", slice_key=k3),
    ]
    summary = build_run_summary(run_id="err-slices", observations=obs)
    slices = summary["judge_local_error_breakdown"]
    assert slices[k1]["numerator"] == 1 and slices[k1]["denominator"] == 1
    assert slices[k2]["numerator"] == 0 and slices[k2]["denominator"] == 1
    assert slices[k3]["numerator"] == 1 and slices[k3]["denominator"] == 1


def test_judge_markdown_bold_summary_verdict_parsing() -> None:
    """Real Codex CLI responses wrapping summary verdict in Markdown bold/period parse cleanly."""
    rubric = "judge-local-answer"
    criteria = PRIMARY_RUBRICS[rubric]
    raw_fail = (
        "1. **не выполнен** — пропущены границы периода.\n"
        "2. **выполнен** — числа верны.\n"
        "3. **не выполнен** — добавлена неподтверждённая рекомендация.\n\n"
        "Итог по рубрике — **незачёт**."
    )
    v_fail = parse_judge_verdict(raw_fail, rubric=rubric, expected_criteria=criteria)
    assert v_fail.status == "fail"
    assert v_fail.summary_passed is False
    assert [c.met for c in v_fail.criteria] == [False, True, False]

    raw_pass = (
        "1. **выполнен** — все факты переданы.\n"
        "2. **выполнен** — значения и единицы верны.\n"
        "3. **выполнен** — домыслов нет.\n\n"
        "Итог по рубрике: **зачёт**"
    )
    v_pass = parse_judge_verdict(raw_pass, rubric=rubric, expected_criteria=criteria)
    assert v_pass.status == "pass"
    assert v_pass.summary_passed is True
