"""Phase I-2 acceptance tests: reproducible builds, GGUF tokenizer parity, 57344/57345 gate, H02 counter.

Covers ALL 5 acceptance rows of `docs/plans/I/I-2-context.md` for BOTH baseline candidates
(`qwen38-27b` Q8_0 and `qwen36-35b-a3b` Q8_0) strictly on CPU with ZERO network calls.
"""

from __future__ import annotations

import copy
import gzip
import json
import socket
from pathlib import Path
from typing import Any

import httpx
import pytest
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage

from pytests.inference.fixtures import (
    H02_LOAD_PROFILE_TRUNCATED,
    H02_LOG_EXCERPT_OBSERVED,
    H02_NOW_RESOURCES_1,
)
from pytests.inference.gguf_reference import ReferenceGGUFTokenizer
from stackhand.handles import Observation, Window, available, excerpt_entry
from stackhand.inference import (
    BUILD_PROFILES,
    DEFAULT_MAX_INPUT_TOKENS,
    DEFAULT_NUM_CTX,
    DEFAULT_NUM_PREDICT,
    DEFAULT_TEMPERATURE,
    DEFAULT_THINK,
    DEFAULT_TOP_K,
    DEFAULT_TOP_P,
    OLLAMA_TARGET_VERSION,
    QWEN36_35B_A3B_PROFILE,
    QWEN36_35B_A3B_R38_PROFILE,
    QWEN38_27B_PROFILE,
    RAW_TOOL_CALLS_KEY,
    REASONING_CONTENT_KEY,
    BuildProfile,
    ContextBudgetGate,
    InferencePreflightError,
    ModelConfig,
    ModelInput,
    NotSent,
    PreparedRequest,
    RequestPreparationError,
    RequestRenderError,
    TokenizationError,
    build_exact_token_control_input,
    check_context_budget,
    default_repo_root,
    get_build_profile,
    load_text_token_counter,
    load_tokenizer,
    prepare_request,
    sha256_bytes,
)
from stackhand.inference.calibration import build_calibration_cases, build_short_control_input
from stackhand.inference.profiles import parse_modelfile, sha256_file
from stackhand.inference.renderer import QWEN38_LOW_REASONING_INSTRUCTIONS
from stackhand.inference.tokenizer import clear_tokenizer_cache

CANDIDATE_IDS = ("qwen38-27b", "qwen36-35b-a3b", "qwen36-35b-a3b-r38")


@pytest.fixture(scope="module")
def reference_tokenizers() -> dict[str, ReferenceGGUFTokenizer]:
    """Build independent pure-Python GGUF reference tokenizers once per candidate."""
    return {
        cid: ReferenceGGUFTokenizer(profile.metadata_path())
        for cid, profile in BUILD_PROFILES.items()
    }


@pytest.fixture(scope="module")
def gates() -> dict[str, ContextBudgetGate]:
    """Build verified ContextBudgetGate instances once per candidate."""
    return {cid: ContextBudgetGate(profile) for cid, profile in BUILD_PROFILES.items()}


# ===========================================================================
# Acceptance Row 1: Профили (Modelfiles, baseline params, provenance, tamper)
# ===========================================================================


@pytest.mark.parametrize("candidate_id", CANDIDATE_IDS)
def test_profiles_and_modelfiles_match_baseline(candidate_id: str) -> None:
    """Acceptance Row 1 (Профили): Modelfiles, profiles, SHA256SUMS, and prepared requests match baseline."""
    profile: BuildProfile = get_build_profile(candidate_id)
    repo_root = default_repo_root()

    assert profile.ollama_version == OLLAMA_TARGET_VERSION == "0.40.21"
    assert profile.quantization == "Q8_0"
    assert profile.num_ctx == DEFAULT_NUM_CTX == 65536
    assert profile.num_predict == DEFAULT_NUM_PREDICT == 8192
    assert profile.max_input_tokens == DEFAULT_MAX_INPUT_TOKENS == 57344
    assert profile.temperature == DEFAULT_TEMPERATURE == 1.0
    assert profile.top_p == DEFAULT_TOP_P == 0.95
    assert profile.top_k == DEFAULT_TOP_K == 20
    assert profile.think == DEFAULT_THINK == "low"
    assert profile.truncate is False
    assert profile.runtime_tag_digest is None

    # Exact upstream GGUF revisions, sizes, and SHA-256s from docs/canon/design/ollama-baseline.md.
    if candidate_id == "qwen38-27b":
        assert profile is QWEN38_27B_PROFILE
        assert profile.gguf_commit == "04022f6"
        assert profile.gguf_size_bytes == 28_595_758_336
        assert (
            profile.expected_gguf_sha256
            == "33adc1230e22c8b7acfc075e4fdb0f115ce3d396c1494f7b623dea4d672660d7"
        )
        assert profile.renderer_name == "qwen3.8"
        assert profile.parser_name == "qwen3.5"
    elif candidate_id == "qwen36-35b-a3b":
        assert profile is QWEN36_35B_A3B_PROFILE
        assert profile.gguf_commit == "eb0b3cc"
        assert profile.gguf_size_bytes == 36_903_139_616
        assert (
            profile.expected_gguf_sha256
            == "f189cedbe18dc524dd74014b23431081262bc9fcc57c18fec7a7a25149246570"
        )
        assert profile.renderer_name == "qwen3.5"
        assert profile.parser_name == "qwen3.5"
    else:
        assert candidate_id == "qwen36-35b-a3b-r38"
        assert profile is QWEN36_35B_A3B_R38_PROFILE
        assert profile.model_tag == "stackhand-qwen36-35b-a3b:q8-r38"
        assert profile.gguf_commit == QWEN36_35B_A3B_PROFILE.gguf_commit == "eb0b3cc"
        assert profile.gguf_size_bytes == QWEN36_35B_A3B_PROFILE.gguf_size_bytes == 36_903_139_616
        assert (
            profile.expected_gguf_sha256
            == QWEN36_35B_A3B_PROFILE.expected_gguf_sha256
            == "f189cedbe18dc524dd74014b23431081262bc9fcc57c18fec7a7a25149246570"
        )
        assert profile.metadata_relpath == QWEN36_35B_A3B_PROFILE.metadata_relpath
        assert (
            profile.expected_metadata_gz_sha256
            == QWEN36_35B_A3B_PROFILE.expected_metadata_gz_sha256
        )
        assert (
            profile.expected_metadata_json_sha256
            == QWEN36_35B_A3B_PROFILE.expected_metadata_json_sha256
        )
        assert profile.renderer_name == "qwen3.8"
        assert profile.parser_name == "qwen3.5"

    # Tracked Modelfile exists and matches baseline directives & parameters exactly.
    modelfile_path = profile.modelfile_path(repo_root)
    assert modelfile_path.is_file()
    parsed = parse_modelfile(modelfile_path)
    assert parsed.from_target == profile.gguf_target_path
    assert parsed.from_target.endswith("/" + profile.gguf_filename)
    assert parsed.renderer == profile.renderer_name
    assert parsed.parser == profile.parser_name
    assert parsed.parameters == {
        "num_ctx": 65536,
        "num_predict": 8192,
        "temperature": 1.0,
        "top_p": 0.95,
        "top_k": 20,
    }

    # Tracked GGUF SHA256SUMS contains exact pinned hash for this candidate's GGUF filename.
    gguf_sums_path = repo_root / "models" / "inference" / "SHA256SUMS"
    assert gguf_sums_path.is_file()
    gguf_sums = dict(
        line.split()[::-1]
        for line in gguf_sums_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    )
    assert gguf_sums[profile.gguf_filename] == profile.expected_gguf_sha256

    # Prepared request from profile config transmits exact baseline parameters + think="low" + seed.
    config = profile.to_model_config(seed=17)
    prepared = prepare_request(build_short_control_input(), config)
    assert prepared.payload["model"] == profile.model_tag
    assert prepared.payload["think"] == "low"
    assert prepared.payload["stream"] is False
    assert prepared.payload["truncate"] is False
    assert prepared.payload["options"] == {
        "num_ctx": 65536,
        "num_predict": 8192,
        "temperature": 1.0,
        "top_p": 0.95,
        "top_k": 20,
        "seed": 17,
    }


@pytest.mark.parametrize("candidate_id", CANDIDATE_IDS)
def test_manifest_identity_distinguishes_gguf_modelfile_metadata_and_runtime_digest(
    candidate_id: str,
) -> None:
    """Provenance keeps GGUF hash, Modelfile hash, metadata hashes, and runtime tag digest distinct."""
    profile = get_build_profile(candidate_id)
    identity = profile.manifest_identity()

    assert identity["runtime_tag_digest"] is None
    assert identity["expected_gguf_sha256"] == profile.expected_gguf_sha256
    assert identity["modelfile_sha256"] == sha256_file(profile.modelfile_path())
    assert identity["expected_metadata_gz_sha256"] == sha256_file(profile.metadata_path())
    assert len(
        {
            identity["expected_gguf_sha256"],
            identity["modelfile_sha256"],
            identity["expected_metadata_gz_sha256"],
            identity["expected_metadata_json_sha256"],
        }
    ) == 4

    # Attaching two different runtime tag digests under the same model tag distinguishes builds.
    build_a = profile.with_runtime_tag_digest("sha256:aaaa1111")
    build_b = profile.with_runtime_tag_digest("sha256:bbbb2222")
    assert build_a.model_tag == build_b.model_tag == profile.model_tag
    assert build_a.runtime_tag_digest != build_b.runtime_tag_digest
    assert profile.runtime_tag_digest is None


def test_qwen36_r38_modelfile_is_single_variable_renderer_change() -> None:
    """RD-006: `qwen36-35b-a3b-r38` differs from stock `qwen36-35b-a3b` ONLY in `RENDERER qwen3.8`."""
    stock_spec = parse_modelfile(QWEN36_35B_A3B_PROFILE.modelfile_path())
    r38_spec = parse_modelfile(QWEN36_35B_A3B_R38_PROFILE.modelfile_path())

    assert stock_spec.from_target == r38_spec.from_target
    assert stock_spec.parser == r38_spec.parser == "qwen3.5"
    assert stock_spec.parameters == r38_spec.parameters
    assert stock_spec.renderer == "qwen3.5"
    assert r38_spec.renderer == "qwen3.8"

    # Distinct Modelfile SHA-256 while preserving non-destructive lookup for all 3 profiles.
    assert QWEN36_35B_A3B_PROFILE.modelfile_sha256() != QWEN36_35B_A3B_R38_PROFILE.modelfile_sha256()
    assert get_build_profile("Qwen3.6-35B-A3B") is QWEN36_35B_A3B_PROFILE
    assert get_build_profile("stackhand-qwen36-35b-a3b:q8") is QWEN36_35B_A3B_PROFILE
    assert get_build_profile("qwen36-35b-a3b-r38") is QWEN36_35B_A3B_R38_PROFILE
    assert get_build_profile("stackhand-qwen36-35b-a3b:q8-r38") is QWEN36_35B_A3B_R38_PROFILE
    assert (
        get_build_profile(QWEN36_35B_A3B_R38_PROFILE.display_name)
        is QWEN36_35B_A3B_R38_PROFILE
    )


def test_metadata_sha256sums_file_validates_all_tracked_metadata_files() -> None:
    """`models/inference/metadata/SHA256SUMS` has zero stale entries and matches all metadata files."""
    repo_root = default_repo_root()
    meta_dir = repo_root / "models" / "inference" / "metadata"
    sums_file = meta_dir / "SHA256SUMS"
    assert sums_file.is_file()

    entries: dict[str, str] = {}
    for raw_line in sums_file.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        digest, relpath = line.split(None, 1)
        relpath = relpath.strip()
        assert relpath not in entries, f"Duplicate entry in SHA256SUMS: {relpath}"
        target = repo_root / relpath
        assert target.is_file(), f"Stale/missing path in SHA256SUMS: {relpath}"
        assert sha256_file(target) == digest
        entries[relpath] = digest

    actual_files = {
        f"models/inference/metadata/{p.name}"
        for p in meta_dir.iterdir()
        if p.is_file() and p.name != "SHA256SUMS"
    }
    assert set(entries.keys()) == actual_files


@pytest.mark.parametrize("candidate_id", CANDIDATE_IDS)
def test_corrupted_metadata_copy_fails_loudly_without_fallback(
    candidate_id: str,
    tmp_path: Path,
) -> None:
    """Acceptance Row 1 (Профили): corrupting a copy stops loading with TokenizationError, no fallback."""
    profile = get_build_profile(candidate_id)
    src = profile.metadata_path()

    # Case A: Single-byte flip in compressed archive fails archive SHA-256 check immediately.
    tampered_gz = tmp_path / f"{candidate_id}-tampered.json.gz"
    raw = bytearray(src.read_bytes())
    raw[-1] ^= 0xFF
    tampered_gz.write_bytes(bytes(raw))

    with pytest.raises(TokenizationError) as exc_info:
        load_tokenizer(profile, metadata_path=tampered_gz)
    assert exc_info.value.step == "tokenize"
    assert exc_info.value.input_tokens is None
    assert "SHA-256 mismatch" in str(exc_info.value)

    # Case B: Modify uncompressed JSON vocabulary and re-gzip; even if archive hash were overridden,
    # uncompressed JSON SHA-256 check STILL catches tampering with zero fallback!
    decompressed = json.loads(gzip.decompress(src.read_bytes()).decode("utf-8"))
    decompressed["tokenizer.ggml.tokens"][0] = "TAMPERED_TOKEN"
    recompressed = gzip.compress(json.dumps(decompressed).encode("utf-8"))
    tampered_json_gz = tmp_path / f"{candidate_id}-tampered-json.json.gz"
    tampered_json_gz.write_bytes(recompressed)

    with pytest.raises(TokenizationError) as exc_json_info:
        load_tokenizer(
            profile,
            metadata_path=tampered_json_gz,
            expected_gz_sha256=sha256_bytes(recompressed),
        )
    assert exc_json_info.value.step == "tokenize"
    assert exc_json_info.value.input_tokens is None
    assert "JSON SHA-256 mismatch" in str(exc_json_info.value)

    # Case C: Missing metadata file fails cleanly with TokenizationError(step="tokenize").
    with pytest.raises(TokenizationError) as exc_missing:
        load_tokenizer(profile, metadata_path=tmp_path / "does-not-exist.json.gz")
    assert exc_missing.value.step == "tokenize"
    assert exc_missing.value.input_tokens is None


# ===========================================================================
# Acceptance Row 2: Короткий вход (render & token IDs + mutations)
# ===========================================================================


@pytest.mark.parametrize("candidate_id", CANDIDATE_IDS)
def test_short_input_render_and_token_ids_match_gguf_reference(
    candidate_id: str,
    gates: dict[str, ContextBudgetGate],
    reference_tokenizers: dict[str, ReferenceGGUFTokenizer],
) -> None:
    """Acceptance Row 2 (Короткий вход): render & exact token IDs match independent GGUF reference."""
    profile = get_build_profile(candidate_id)
    gate = gates[candidate_id]
    ref = reference_tokenizers[candidate_id]

    short_input = build_short_control_input()
    config = profile.to_model_config(seed=42)
    result = gate.check_request(short_input, config)

    assert result.allowed is True
    assert result.not_sent is None
    assert result.output_reserve == 8192
    assert result.num_ctx == 65536
    assert result.max_input_tokens == 57344

    # Rendered prompt visibly carries schemas (with nested additionalProperties: false),
    # instructions, user task, prior thinking, tool call + arguments, and H02 tool result.
    rendered = result.rendered_prompt
    assert '"additionalProperties": false' in rendered
    assert "Инструкция локального агента Stackhand." in rendered
    assert "Собери профиль загрузки CPU на web-01" in rendered
    assert "Нужно сверить почасовой профиль CPU на web-01" in rendered
    assert "<function=host.load_profile>" in rendered
    assert "<tool_response>" in rendered
    assert '"truncated":true' in rendered
    assert rendered.endswith("<|im_start|>assistant\n<think>\n")

    if profile.renderer_name == "qwen3.8":
        assert QWEN38_LOW_REASONING_INSTRUCTIONS in rendered
    else:
        assert QWEN38_LOW_REASONING_INSTRUCTIONS not in rendered

    # Exact token ID sequence equality against independent pure-Python GGUF reference encoder!
    got_ids = gate.tokenizer.encode_ids(rendered)
    ref_ids = ref.encode_ids(rendered)
    assert got_ids == ref_ids
    assert result.input_tokens == len(ref_ids)


@pytest.mark.parametrize("candidate_id", CANDIDATE_IDS)
def test_mutations_to_schema_thinking_and_tool_result_change_render_and_match_reference(
    candidate_id: str,
    gates: dict[str, ContextBudgetGate],
    reference_tokenizers: dict[str, ReferenceGGUFTokenizer],
) -> None:
    """Acceptance Row 2 (Короткий вход): mutating schema, thinking, or tool result changes render & matches ref."""
    profile = get_build_profile(candidate_id)
    gate = gates[candidate_id]
    ref = reference_tokenizers[candidate_id]
    config = profile.to_model_config(seed=42)

    base_input = build_short_control_input()
    base_res = gate.check_request(base_input, config)

    # Mutation (a): mutate nested `window` tool schema inside `host.load_profile`.
    mutated_tools = copy.deepcopy(list(base_input.tools))
    mutated_tools[1]["function"]["parameters"]["properties"]["window"]["properties"]["timezone"] = {
        "type": "string",
        "description": "Явный часовой пояс окна",
    }
    schema_input = ModelInput(messages=base_input.messages, tools=mutated_tools)
    schema_res = gate.check_request(schema_input, config)
    assert schema_res.rendered_prompt != base_res.rendered_prompt
    assert "Явный часовой пояс окна" in schema_res.rendered_prompt
    assert schema_res.input_tokens > base_res.input_tokens
    assert gate.tokenizer.encode_ids(schema_res.rendered_prompt) == ref.encode_ids(
        schema_res.rendered_prompt
    )

    # Mutation (b): mutate assistant `reasoning_content` thinking.
    mutated_thinking_msgs = list(base_input.messages)
    orig_ai = mutated_thinking_msgs[2]
    assert isinstance(orig_ai, AIMessage)
    mutated_thinking_msgs[2] = AIMessage(
        content=orig_ai.content,
        tool_calls=copy.deepcopy(orig_ai.tool_calls),
        additional_kwargs={
            **copy.deepcopy(orig_ai.additional_kwargs),
            REASONING_CONTENT_KEY: "Изменённый маркер thinking: проверить пик в 07:00 UTC и нагрузку worker.",
        },
    )
    thinking_input = ModelInput(messages=mutated_thinking_msgs, tools=base_input.tools)
    thinking_res = gate.check_request(thinking_input, config)
    assert thinking_res.rendered_prompt != base_res.rendered_prompt
    assert "Изменённый маркер thinking" in thinking_res.rendered_prompt
    assert gate.tokenizer.encode_ids(thinking_res.rendered_prompt) == ref.encode_ids(
        thinking_res.rendered_prompt
    )

    # Mutation (c): mutate `ToolMessage` content.
    mutated_tool_msgs = list(base_input.messages)
    orig_tool = mutated_tool_msgs[3]
    assert isinstance(orig_tool, ToolMessage)
    mutated_tool_msgs[3] = ToolMessage(
        name=orig_tool.name,
        tool_call_id=orig_tool.tool_call_id,
        content=json.dumps(
            {
                "data": [{"bucket": "2026-10-27T08:00:00Z", "avg_pct": 93.4, "p95_pct": 97.1, "max_pct": 99.8}],
                "period": {"start": "2026-10-27T00:00:00Z", "end": "2026-10-28T00:00:00Z"},
                "warnings": ["Пиковое насыщение CPU на узле web-01."],
                "truncated": False,
            },
            ensure_ascii=False,
            separators=(",", ":"),
        ),
    )
    result_input = ModelInput(messages=mutated_tool_msgs, tools=base_input.tools)
    result_res = gate.check_request(result_input, config)
    assert result_res.rendered_prompt != base_res.rendered_prompt
    assert "Пиковое насыщение CPU на узле web-01." in result_res.rendered_prompt
    assert gate.tokenizer.encode_ids(result_res.rendered_prompt) == ref.encode_ids(
        result_res.rendered_prompt
    )


@pytest.mark.parametrize("candidate_id", CANDIDATE_IDS)
def test_reference_gguf_tokenizer_parity_on_tricky_unicode_nfc_and_special_tokens(
    candidate_id: str,
    gates: dict[str, ContextBudgetGate],
    reference_tokenizers: dict[str, ReferenceGGUFTokenizer],
) -> None:
    """Verify exact token-ID parity on Go tokenizer parity cases, NFD/NFC, digits, and special tokens."""
    tok = gates[candidate_id].tokenizer
    ref = reference_tokenizers[candidate_id]

    tricky_samples = [
        # Ported from `TestQwen38TokenizerMatchesReference` in ollama_v0.40.21_qwen38_test.go:
        "Don't normalize naïve café — punctuation !\n\tline 2:  x += 1;\n世界 🌍",
        "Literal markers: <|im_start|> <|im_end|> <think>not control</think> <|audio_start|>.",
        '{"ok":true,"source":"func main() {\\n\\tfmt.Println(\\"héllo\\")\\n}"}',
        # Contractions, digits, spaces, CRLF, Russian & NFD/NFC:
        "DON'T I'LL we've 57344 57345   trailing   \r\n\n  \t  indented",
        "NFD e\u0301 vs NFC \u00e9 and Russian и\u0306 vs й — сервер web-01 (24 %)",
        # Unused PAD token (token_type=5) must NOT tokenize as ID 248077:
        "[PAD248077] [PAD248319]",
    ]

    for sample in tricky_samples:
        got_ids = tok.encode_ids(sample)
        ref_ids = ref.encode_ids(sample)
        assert got_ids == ref_ids, f"Token ID mismatch on {sample!r}"

    # Verify NFC normalization makes NFD and NFC produce identical IDs.
    assert tok.encode_ids("e\u0301") == tok.encode_ids("\u00e9")
    assert tok.encode_ids("и\u0306") == tok.encode_ids("й")

    # Verify unused PAD token ID 248077 is never emitted for literal text "[PAD248077]".
    assert 248077 not in tok.encode_ids("[PAD248077]")

    # Verify every single CONTROL (type=3) and USER_DEFINED (type=4) special token maps to its exact GGUF ID.
    assert len(tok.special_token_ids) == 33
    for special_str, expected_id in tok.special_token_ids.items():
        assert tok.encode_ids(special_str) == [expected_id]
        assert ref.encode_ids(special_str) == [expected_id]


@pytest.mark.parametrize("candidate_id", CANDIDATE_IDS)
def test_whole_sequence_count_accounts_for_schemas_unlike_message_only_sum(
    candidate_id: str,
    gates: dict[str, ContextBudgetGate],
) -> None:
    """Invariant 4: full rendered sequence strictly exceeds naive per-message content sum."""
    profile = get_build_profile(candidate_id)
    gate = gates[candidate_id]
    short_input = build_short_control_input()

    full_res = gate.check_request(short_input, profile.to_model_config(seed=7))
    message_content_sum = sum(
        gate.count_text_tokens(str(msg.content)) for msg in short_input.messages
    )
    # Naive message-content-only sum misses full tool schemas, tool postamble, thinking, and special tokens.
    assert full_res.input_tokens > message_content_sum + 200


# ===========================================================================
# Acceptance Row 3: Граница (57344 passes vs 57345 context_overflow)
# ===========================================================================


@pytest.mark.parametrize("candidate_id", CANDIDATE_IDS)
def test_boundary_57344_passes_and_57345_overflows_with_reference_parity(
    candidate_id: str,
    gates: dict[str, ContextBudgetGate],
    reference_tokenizers: dict[str, ReferenceGGUFTokenizer],
) -> None:
    """Acceptance Row 3 (Граница): exact 57344 passes preserving bytes; 57345 returns context_overflow."""
    profile = get_build_profile(candidate_id)
    gate = gates[candidate_id]
    ref = reference_tokenizers[candidate_id]
    config = profile.to_model_config(seed=42)

    ok_input, ok_build = build_exact_token_control_input(gate, config, 57344)
    overflow_input, overflow_build = build_exact_token_control_input(gate, config, 57345)

    # Cross-verify exact token ID sequences of both 57k-token inputs against independent GGUF reference!
    ok_ref_ids = ref.encode_ids(ok_build.rendered_prompt)
    overflow_ref_ids = ref.encode_ids(overflow_build.rendered_prompt)
    assert len(ok_ref_ids) == 57344
    assert len(overflow_ref_ids) == 57345
    assert gate.tokenizer.encode_ids(ok_build.rendered_prompt) == ok_ref_ids
    assert gate.tokenizer.encode_ids(overflow_build.rendered_prompt) == overflow_ref_ids

    # Pass both through ContextBudgetGate.check_request:
    ok_res = gate.check_request(ok_input, config)
    assert ok_res.allowed is True
    assert ok_res.input_tokens == 57344
    assert ok_res.output_reserve == 8192
    assert ok_res.num_ctx == 65536
    assert ok_res.not_sent is None
    # Exact I-1 wire bytes are preserved untouched for the next step (I-3 POST /api/chat).
    expected_ok_prepared = prepare_request(ok_input, config)
    assert ok_res.prepared.body == expected_ok_prepared.body
    assert ok_res.request_body_sha256 == sha256_bytes(expected_ok_prepared.body)

    overflow_res = gate.check_request(overflow_input, config)
    assert overflow_res.allowed is False
    assert overflow_res.input_tokens == 57345
    assert overflow_res.not_sent == NotSent(
        reason="context_overflow",
        input_tokens=57345,
        attempts_sent=0,
    )


@pytest.mark.parametrize("candidate_id", CANDIDATE_IDS)
def test_overflow_preserves_caller_history_and_model_input_intact(
    candidate_id: str,
    gates: dict[str, ContextBudgetGate],
) -> None:
    """Invariant 5: overflowing input (57345) never mutates or silently truncates caller history."""
    profile = get_build_profile(candidate_id)
    gate = gates[candidate_id]
    config = profile.to_model_config(seed=99)

    overflow_input, _ = build_exact_token_control_input(gate, config, 57345)
    before_messages = copy.deepcopy(overflow_input.messages)
    before_tools = copy.deepcopy(overflow_input.tools)

    result = gate.check_request(overflow_input, config)
    assert result.allowed is False
    assert result.not_sent == NotSent("context_overflow", 57345, 0)
    assert overflow_input.messages == before_messages
    assert overflow_input.tools == before_tools


@pytest.mark.parametrize("candidate_id", CANDIDATE_IDS)
def test_single_prepare_feeds_both_renderer_and_exact_wire_bytes(
    candidate_id: str,
    gates: dict[str, ContextBudgetGate],
) -> None:
    """Invariant 3: single I-1 `prepare_request` drives both `check_prepared` and wire transmission."""
    profile = get_build_profile(candidate_id)
    gate = gates[candidate_id]
    config = profile.to_model_config(seed=13)
    short_input = build_short_control_input()

    prepared = prepare_request(short_input, config)
    res_from_prepared = gate.check_prepared(prepared)
    res_from_request = check_context_budget(short_input, config, profile, tokenizer=gate.tokenizer)

    assert res_from_prepared.prepared.body == prepared.body == res_from_request.prepared.body
    assert res_from_prepared.rendered_sha256 == res_from_request.rendered_sha256
    assert res_from_prepared.input_tokens == res_from_request.input_tokens


@pytest.mark.parametrize("candidate_id", CANDIDATE_IDS)
def test_calibration_cases_record_hashes_and_provenance_for_i5(
    candidate_id: str,
) -> None:
    """Package state for I-5: 3 control cases carry exact wire bytes, hashes, length, and provenance."""
    profile = get_build_profile(candidate_id)
    cases = build_calibration_cases(profile, seed=42)

    assert set(cases.keys()) == {"short", "boundary_ok_57344", "boundary_overflow_57345"}
    assert cases["short"].expected_allowed is True
    assert 500 < cases["short"].input_tokens < 3000
    assert cases["boundary_ok_57344"].input_tokens == 57344
    assert cases["boundary_ok_57344"].expected_allowed is True
    assert cases["boundary_overflow_57345"].input_tokens == 57345
    assert cases["boundary_overflow_57345"].expected_allowed is False

    for name, case in cases.items():
        assert case.name == name
        assert case.request_body_sha256 == sha256_bytes(case.prepared.body)
        assert case.rendered_sha256 == sha256_bytes(case.rendered_prompt.encode("utf-8"))
        summary = case.summary_record()
        # Summary record is cleanly JSON-serializable for I-5 calibration artifacts.
        encoded = json.dumps(summary, ensure_ascii=False)
        assert profile.gguf_commit in encoded
        assert profile.expected_gguf_sha256 in encoded
        assert summary["provenance"]["renderer_name"] == profile.renderer_name
        assert summary["provenance"]["modelfile_sha256"] == profile.modelfile_sha256()
        assert summary["provenance"]["runtime_tag_digest"] is None


# ===========================================================================
# Acceptance Row 4: Сбой (prepare / render / tokenize step-tagged errors)
# ===========================================================================


@pytest.mark.parametrize("candidate_id", CANDIDATE_IDS)
def test_step_tagged_failures_in_prepare_render_and_tokenize_leave_input_tokens_none(
    candidate_id: str,
    gates: dict[str, ContextBudgetGate],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Acceptance Row 4 (Сбой): prepare, render, and tokenize failures report exact step and input_tokens=None."""
    profile = get_build_profile(candidate_id)
    gate = gates[candidate_id]
    config = profile.to_model_config(seed=5)

    # 1. `prepare` failure: empty messages / invalid ToolMessage / invalid reserve >= num_ctx.
    with pytest.raises(RequestPreparationError) as prep_exc:
        gate.check_request(ModelInput(messages=()), config)
    assert isinstance(prep_exc.value, InferencePreflightError)
    assert prep_exc.value.step == "prepare"
    assert prep_exc.value.input_tokens is None

    bad_budget_config = ModelConfig(
        model=profile.model_tag,
        seed=5,
        num_ctx=4096,
        num_predict=4096,
    )
    with pytest.raises(RequestPreparationError) as prep_budget_exc:
        gate.check_request(build_short_control_input(), bad_budget_config)
    assert prep_budget_exc.value.step == "prepare"
    assert prep_budget_exc.value.input_tokens is None

    # 2. `render` failure: malformed PreparedRequest payload (invalid think value / malformed tool_call).
    bad_think_prepared = PreparedRequest(
        payload={
            "model": profile.model_tag,
            "messages": [{"role": "user", "content": "Привет"}],
            "think": "",
            "options": {"num_ctx": 65536, "num_predict": 8192},
        },
        body=b"{}",
        model=profile.model_tag,
        seed=5,
    )
    with pytest.raises(RequestRenderError) as render_exc:
        gate.check_prepared(bad_think_prepared)
    assert isinstance(render_exc.value, InferencePreflightError)
    assert render_exc.value.step == "render"
    assert render_exc.value.input_tokens is None

    bad_call_prepared = PreparedRequest(
        payload={
            "model": profile.model_tag,
            "messages": [
                {"role": "user", "content": "Привет"},
                {"role": "assistant", "content": "", "tool_calls": [{"function": {"name": ""}}]},
            ],
            "think": "low",
            "options": {"num_ctx": 65536, "num_predict": 8192},
        },
        body=b"{}",
        model=profile.model_tag,
        seed=5,
    )
    with pytest.raises(RequestRenderError) as render_call_exc:
        gate.check_prepared(bad_call_prepared)
    assert render_call_exc.value.step == "render"
    assert render_call_exc.value.input_tokens is None

    # 3. `tokenize` failure: failing tokenizer backend during `check_request` propagates step="tokenize".
    def _broken_encode(_text: str, *, add_special_tokens: bool = False) -> Any:
        raise RuntimeError("simulated tokenizer backend failure")

    monkeypatch.setattr(gate.tokenizer._tokenizer, "encode", _broken_encode)
    with pytest.raises(TokenizationError) as tok_exc:
        gate.check_request(build_short_control_input(), config)
    assert isinstance(tok_exc.value, InferencePreflightError)
    assert tok_exc.value.step == "tokenize"
    assert tok_exc.value.input_tokens is None


# ===========================================================================
# Acceptance Row 5: Сводка H02 (raw-text counter + live Group H integration)
# ===========================================================================


@pytest.mark.parametrize("candidate_id", CANDIDATE_IDS)
def test_h02_raw_text_counter_matches_direct_gguf_tokenization(
    candidate_id: str,
    reference_tokenizers: dict[str, ReferenceGGUFTokenizer],
) -> None:
    """Acceptance Row 5 (Сводка H02): counts full H02 wrappers with period/observed_at, no template, text untouched."""
    ref = reference_tokenizers[candidate_id]
    count_text = load_text_token_counter(candidate_id)

    # Wrapper 1: historical `period` + non-empty `warnings` + `truncated=true`.
    period_wrapper = json.dumps(
        H02_LOAD_PROFILE_TRUNCATED,
        ensure_ascii=False,
        separators=(",", ":"),
    )
    period_snapshot = str(period_wrapper)
    period_tokens = count_text(period_wrapper)
    period_ref_ids = ref.encode_ids(period_wrapper)
    assert period_tokens == len(period_ref_ids)
    assert period_wrapper == period_snapshot

    # Wrapper 2: point-in-time `observed_at` + non-empty `warnings` + `truncated=true`.
    observed_wrapper = json.dumps(
        H02_LOG_EXCERPT_OBSERVED,
        ensure_ascii=False,
        separators=(",", ":"),
    )
    observed_snapshot = str(observed_wrapper)
    observed_tokens = count_text(observed_wrapper)
    observed_ref_ids = ref.encode_ids(observed_wrapper)
    assert observed_tokens == len(observed_ref_ids)
    assert observed_wrapper == observed_snapshot

    # Wrapper 3: minimal `observed_at` wrapper (`host.now_resources`) — verify NO chat template tokens added.
    now_wrapper = json.dumps(
        H02_NOW_RESOURCES_1,
        ensure_ascii=False,
        separators=(",", ":"),
    )
    tok = load_tokenizer(candidate_id)
    now_ids = tok.encode_ids(now_wrapper)
    assert count_text(now_wrapper) == len(now_ids) == len(ref.encode_ids(now_wrapper))
    assert tok.special_token_ids["<|im_start|>"] not in now_ids
    assert tok.special_token_ids["<|im_end|>"] not in now_ids
    assert tok.special_token_ids["<think>"] not in now_ids


@pytest.mark.parametrize("candidate_id", CANDIDATE_IDS)
def test_h02_counter_integrates_directly_with_stackhand_handles_observation_bounded(
    candidate_id: str,
    gates: dict[str, ContextBudgetGate],
    reference_tokenizers: dict[str, ReferenceGGUFTokenizer],
) -> None:
    """Consumer check against merged Group H `Observation.bounded` and `Handle.tool_schema()`."""
    count_text = load_text_token_counter(candidate_id)
    ref = reference_tokenizers[candidate_id]
    gate = gates[candidate_id]
    profile = get_build_profile(candidate_id)

    # 1. Oversized tabular Observation bounded to <= 2000 real GGUF tokens by Group H `Observation.bounded`.
    period = Window(start="2026-10-27T00:00:00Z", end="2026-10-28T00:00:00Z")
    oversized_tabular = Observation(
        data=[
            {
                "bucket": f"2026-10-27T{(i // 60) % 24:02d}:{i % 60:02d}:00Z",
                "avg_pct": 25.5,
                "p95_pct": 71.2,
                "max_pct": 94.8,
                "top_process": f"worker-{i}",
            }
            for i in range(400)
        ],
        period=period,
        warnings=["Часть метрик за 02:00..02:15 UTC отсутствует."],
        truncated=False,
    )
    assert count_text(oversized_tabular.wire()) > 2000
    bounded_tabular = oversized_tabular.bounded(count_tokens=count_text, limit=2000)
    bounded_wire = bounded_tabular.wire()
    assert bounded_tabular.truncated is True
    assert bounded_tabular.period == period
    assert bounded_tabular.warnings == ["Часть метрик за 02:00..02:15 UTC отсутствует."]
    assert 0 < len(bounded_tabular.data) < 400
    assert count_text(bounded_wire) == len(ref.encode_ids(bounded_wire)) <= 2000

    # 2. Oversized excerpt Observation (`observed_at` + lines) bounded to <= 2000 real GGUF tokens.
    oversized_excerpt = Observation(
        data=[
            excerpt_entry(
                "/var/log/nginx/error.log",
                Window(start="2026-10-27T06:00:00Z", end="2026-10-27T07:00:00Z"),
                [
                    f"2026/10/27 06:{i % 60:02d}:11 [error] req={i} 502 Bad Gateway upstream timed out on /api/orders"
                    for i in range(300)
                ],
                site="portal",
            )
        ],
        observed_at="2026-10-27T07:01:00Z",
        warnings=["Проверен только активный файл без архивов."],
        truncated=False,
    )
    bounded_excerpt = oversized_excerpt.bounded(count_tokens=count_text, limit=2000)
    excerpt_wire = bounded_excerpt.wire()
    assert bounded_excerpt.truncated is True
    assert bounded_excerpt.observed_at == "2026-10-27T07:01:00Z"
    assert bounded_excerpt.warnings == ["Проверен только активный файл без архивов."]
    assert count_text(excerpt_wire) == len(ref.encode_ids(excerpt_wire)) <= 2000

    # 3. Real Group H `Handle.tool_schema()` catalog for `local` (host + web = 20 handles)
    # feeds cleanly through I-1 `prepare_request` + I-2 `ContextBudgetGate`.
    real_schemas = [h.tool_schema() for h in available("local", tags=("host", "web")).values()]
    assert len(real_schemas) == 20
    real_input = ModelInput(
        messages=(
            SystemMessage("Инструкция локального агента Stackhand."),
            HumanMessage("Проверь нагрузку и ошибки сайта portal за последние сутки."),
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "id": "call-h01-1",
                        "name": "host.load_profile",
                        "args": {
                            "resource": "cpu",
                            "step": "hour",
                            "window": {
                                "start": "2026-10-27T00:00:00Z",
                                "end": "2026-10-28T00:00:00Z",
                            },
                        },
                        "type": "tool_call",
                    }
                ],
                additional_kwargs={
                    RAW_TOOL_CALLS_KEY: [
                        {
                            "id": "call-h01-1",
                            "function": {
                                "name": "host.load_profile",
                                "arguments": {
                                    "resource": "cpu",
                                    "step": "hour",
                                    "window": {
                                        "start": "2026-10-27T00:00:00Z",
                                        "end": "2026-10-28T00:00:00Z",
                                    },
                                },
                            },
                        }
                    ],
                    REASONING_CONTENT_KEY: "Соберу почасовой профиль CPU.",
                },
            ),
            ToolMessage(
                name="host.load_profile",
                tool_call_id="call-h01-1",
                content=bounded_wire,
            ),
        ),
        tools=real_schemas,
    )
    res = gate.check_request(real_input, profile.to_model_config(seed=101))
    assert res.allowed is True
    assert res.input_tokens == len(ref.encode_ids(res.rendered_prompt))
    assert '"additionalProperties": false' in res.rendered_prompt


# ===========================================================================
# Zero-Network Enforcement Across All I-2 Operations
# ===========================================================================


def test_i2_local_checks_perform_zero_network_calls(monkeypatch: pytest.MonkeyPatch) -> None:
    """Phase I-2 must perform ZERO socket/HTTP requests even if Ollama is reachable locally."""

    def _forbid_network(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("Phase I-2 local CPU checks must never open network sockets or HTTP requests")

    monkeypatch.setattr(socket.socket, "connect", _forbid_network)
    monkeypatch.setattr(socket.socket, "connect_ex", _forbid_network)
    monkeypatch.setattr(socket, "create_connection", _forbid_network)
    monkeypatch.setattr(httpx.Client, "send", _forbid_network)
    monkeypatch.setattr(httpx.AsyncClient, "send", _forbid_network)

    clear_tokenizer_cache()
    for cid in CANDIDATE_IDS:
        profile = get_build_profile(cid)
        gate = ContextBudgetGate(profile)
        config = profile.to_model_config(seed=7)

        short_res = gate.check_request(build_short_control_input(), config)
        assert short_res.allowed is True

        ok_input, _ = build_exact_token_control_input(gate, config, 57344)
        assert gate.check_request(ok_input, config).allowed is True

        overflow_input, _ = build_exact_token_control_input(gate, config, 57345)
        assert gate.check_request(overflow_input, config).not_sent == NotSent(
            "context_overflow", 57345, 0
        )

        count_text = load_text_token_counter(profile)
        assert count_text(json.dumps(H02_NOW_RESOURCES_1, ensure_ascii=False)) > 0
