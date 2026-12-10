"""Hash-verified GGUF-faithful tokenizer and raw-text token counter (I05 / H02 / Phase I-2).

Loads vocabulary, BPE merges, NFC normalization flag, and control/user-defined special
tokens directly from each candidate's SHA-256-verified GGUF header metadata. Any hash
mismatch or malformed metadata raises `TokenizationError(step="tokenize")` immediately
with zero fallback to another vocabulary or heuristic.
"""

from __future__ import annotations

import gzip
import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from tokenizers import (
    AddedToken,
    Regex,
    Tokenizer,
    decoders,
    models,
    normalizers,
    pre_tokenizers,
)

from stackhand.inference.profiles import (
    BuildProfile,
    CandidateId,
    get_build_profile,
    sha256_bytes,
)
from stackhand.inference.types import TokenizationError

# Exact llama.cpp `LLAMA_VOCAB_PRE_TYPE_QWEN35` / Qwen3.5–3.8 HF tokenizer pre-tokenization regex.
QWEN35_PRE_TOKENIZER_PATTERN = (
    r"(?i:'s|'t|'re|'ve|'m|'ll|'d)"
    r"|[^\r\n\p{L}\p{N}]?[\p{L}\p{M}]+"
    r"|\p{N}"
    r"| ?[^\s\p{L}\p{M}\p{N}]+[\r\n]*"
    r"|\s*[\r\n]+"
    r"|\s+(?!\S)"
    r"|\s+"
)

GGUF_TOKEN_TYPE_NORMAL = 1
GGUF_TOKEN_TYPE_CONTROL = 3
GGUF_TOKEN_TYPE_USER_DEFINED = 4
GGUF_TOKEN_TYPE_UNUSED = 5

_GZIP_MAGIC = b"\x1f\x8b"


@dataclass(frozen=True)
class GGUFTokenizerMetadata:
    """Validated GGUF header tokenizer arrays and metadata provenance."""

    file_name: str
    architecture: str
    model_type: str
    pre_tokenizer_type: str
    nfc_normalized: bool
    add_bos_token: bool
    add_eos_token: bool
    tokens: tuple[str, ...]
    merges: tuple[tuple[str, str], ...]
    token_types: tuple[int, ...]
    metadata_gz_sha256: str
    metadata_json_sha256: str


def load_verified_gguf_metadata(
    metadata_path: Path,
    *,
    expected_gz_sha256: str | None = None,
    expected_json_sha256: str | None = None,
) -> GGUFTokenizerMetadata:
    """Read, SHA-256-verify, and structurally validate a candidate's GGUF header metadata."""
    try:
        file_bytes = metadata_path.read_bytes()
    except OSError as exc:
        raise TokenizationError(
            f"Unable to read GGUF tokenizer metadata at {metadata_path}: {exc}"
        ) from exc

    actual_gz_sha256 = sha256_bytes(file_bytes)
    if expected_gz_sha256 is not None and actual_gz_sha256 != expected_gz_sha256:
        raise TokenizationError(
            f"GGUF metadata archive SHA-256 mismatch for {metadata_path}: "
            f"expected {expected_gz_sha256}, got {actual_gz_sha256}"
        )

    if metadata_path.suffix == ".gz" or file_bytes.startswith(_GZIP_MAGIC):
        try:
            raw_json_bytes = gzip.decompress(file_bytes)
        except OSError as exc:
            raise TokenizationError(
                f"Corrupt gzip GGUF metadata archive at {metadata_path}: {exc}"
            ) from exc
    else:
        raw_json_bytes = file_bytes

    actual_json_sha256 = sha256_bytes(raw_json_bytes)
    if expected_json_sha256 is not None and actual_json_sha256 != expected_json_sha256:
        raise TokenizationError(
            f"GGUF metadata JSON SHA-256 mismatch for {metadata_path}: "
            f"expected {expected_json_sha256}, got {actual_json_sha256}"
        )

    try:
        raw: Any = json.loads(raw_json_bytes.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise TokenizationError(
            f"Invalid JSON in GGUF tokenizer metadata at {metadata_path}: {exc}"
        ) from exc

    if not isinstance(raw, dict):
        raise TokenizationError("GGUF tokenizer metadata root must be a JSON object")

    model_type = raw.get("tokenizer.ggml.model")
    if model_type != "gpt2":
        raise TokenizationError(
            f"Unsupported tokenizer.ggml.model {model_type!r}; expected 'gpt2'"
        )
    pre_type = raw.get("tokenizer.ggml.pre")
    if pre_type != "qwen35":
        raise TokenizationError(
            f"Unsupported tokenizer.ggml.pre {pre_type!r}; expected 'qwen35'"
        )

    nfc_flag = raw.get("tokenizer.ggml.normalizer.nfc", False)
    if type(nfc_flag) is not bool:
        raise TokenizationError("tokenizer.ggml.normalizer.nfc must be a bool")

    add_bos = raw.get("tokenizer.ggml.add_bos_token", False)
    add_eos = raw.get("tokenizer.ggml.add_eos_token", False)
    if type(add_bos) is not bool or type(add_eos) is not bool:
        raise TokenizationError("tokenizer.ggml.add_bos_token / add_eos_token must be bools")
    if add_bos or add_eos:
        raise TokenizationError(
            f"Unexpected BOS/EOS insertion flags: add_bos={add_bos}, add_eos={add_eos}"
        )

    raw_tokens = raw.get("tokenizer.ggml.tokens")
    raw_merges = raw.get("tokenizer.ggml.merges")
    raw_types = raw.get("tokenizer.ggml.token_type")

    if not isinstance(raw_tokens, list) or not raw_tokens or not all(
        isinstance(tok, str) for tok in raw_tokens
    ):
        raise TokenizationError("tokenizer.ggml.tokens must be a non-empty list of strings")
    if len(set(raw_tokens)) != len(raw_tokens):
        raise TokenizationError("tokenizer.ggml.tokens contains duplicate entries")

    if not isinstance(raw_types, list) or len(raw_types) != len(raw_tokens) or not all(
        type(tt) is int for tt in raw_types
    ):
        raise TokenizationError(
            "tokenizer.ggml.token_type must be a list of ints matching tokenizer.ggml.tokens"
        )

    if not isinstance(raw_merges, list) or not all(isinstance(m, str) for m in raw_merges):
        raise TokenizationError("tokenizer.ggml.merges must be a list of merge strings")

    parsed_merges: list[tuple[str, str]] = []
    for idx, entry in enumerate(raw_merges):
        parts = entry.split(" ")
        if len(parts) != 2 or not parts[0] or not parts[1]:
            raise TokenizationError(
                f"Malformed BPE merge entry at index {idx}: {entry!r}"
            )
        parsed_merges.append((parts[0], parts[1]))

    file_name = raw.get("_file_name")
    architecture = raw.get("general.architecture")
    if not isinstance(file_name, str) or not file_name:
        raise TokenizationError("GGUF metadata missing _file_name")
    if not isinstance(architecture, str) or not architecture:
        raise TokenizationError("GGUF metadata missing general.architecture")

    return GGUFTokenizerMetadata(
        file_name=file_name,
        architecture=architecture,
        model_type=model_type,
        pre_tokenizer_type=pre_type,
        nfc_normalized=nfc_flag,
        add_bos_token=add_bos,
        add_eos_token=add_eos,
        tokens=tuple(raw_tokens),
        merges=tuple(parsed_merges),
        token_types=tuple(raw_types),
        metadata_gz_sha256=actual_gz_sha256,
        metadata_json_sha256=actual_json_sha256,
    )


class VerifiedGGUFTokenizer:
    """Hash-verified Qwen3.5/Qwen3.8 GGUF tokenizer backed by Rust `tokenizers`.

    Callable directly as `Callable[[str], int]` (raw-text count without chat template)
    so Group H (`Observation.bounded`) and Group I (`ContextBudgetGate`) share the
    exact same verified vocabulary.
    """

    def __init__(
        self,
        *,
        profile: BuildProfile,
        metadata_path: Path,
        metadata: GGUFTokenizerMetadata,
    ) -> None:
        self._profile = profile
        self._metadata_path = metadata_path
        self._metadata = metadata
        self._special_token_ids: dict[str, int] = {}

        try:
            vocab = {tok: idx for idx, tok in enumerate(metadata.tokens)}
            tokenizer = Tokenizer(
                models.BPE(vocab=vocab, merges=list(metadata.merges), byte_fallback=False)
            )
            if metadata.nfc_normalized:
                tokenizer.normalizer = normalizers.NFC()
            tokenizer.pre_tokenizer = pre_tokenizers.Sequence(
                [
                    pre_tokenizers.Split(
                        Regex(QWEN35_PRE_TOKENIZER_PATTERN),
                        behavior="isolated",
                        invert=False,
                    ),
                    pre_tokenizers.ByteLevel(add_prefix_space=False, use_regex=False),
                ]
            )
            tokenizer.decoder = decoders.ByteLevel()

            added_tokens: list[AddedToken] = []
            for idx, (tok, tt) in enumerate(
                zip(metadata.tokens, metadata.token_types, strict=True)
            ):
                if tt == GGUF_TOKEN_TYPE_CONTROL:
                    self._special_token_ids[tok] = idx
                    added_tokens.append(
                        AddedToken(
                            tok,
                            single_word=False,
                            lstrip=False,
                            rstrip=False,
                            normalized=False,
                            special=True,
                        )
                    )
                elif tt == GGUF_TOKEN_TYPE_USER_DEFINED:
                    self._special_token_ids[tok] = idx
                    added_tokens.append(
                        AddedToken(
                            tok,
                            single_word=False,
                            lstrip=False,
                            rstrip=False,
                            normalized=False,
                            special=False,
                        )
                    )
            if added_tokens:
                tokenizer.add_tokens(added_tokens)

            if tokenizer.get_vocab_size(with_added_tokens=True) != len(metadata.tokens):
                raise TokenizationError(
                    "Built tokenizer vocab size does not match GGUF metadata vocab size"
                )
            for tok, expected_id in self._special_token_ids.items():
                actual_id = tokenizer.token_to_id(tok)
                if actual_id != expected_id:
                    raise TokenizationError(
                        f"Special token {tok!r} ID mismatch: expected {expected_id}, got {actual_id}"
                    )
        except TokenizationError:
            raise
        except Exception as exc:
            raise TokenizationError(
                f"Failed to construct GGUF tokenizer for {profile.candidate_id}: {exc}"
            ) from exc

        self._tokenizer = tokenizer

    @property
    def profile(self) -> BuildProfile:
        return self._profile

    @property
    def metadata_path(self) -> Path:
        return self._metadata_path

    @property
    def metadata_gz_sha256(self) -> str:
        return self._metadata.metadata_gz_sha256

    @property
    def metadata_json_sha256(self) -> str:
        return self._metadata.metadata_json_sha256

    @property
    def vocab_size(self) -> int:
        return len(self._metadata.tokens)

    @property
    def merges_count(self) -> int:
        return len(self._metadata.merges)

    @property
    def pre_tokenizer_type(self) -> str:
        return self._metadata.pre_tokenizer_type

    @property
    def nfc_normalized(self) -> bool:
        return self._metadata.nfc_normalized

    @property
    def special_token_ids(self) -> Mapping[str, int]:
        return dict(self._special_token_ids)

    def encode_ids(self, text: str) -> list[int]:
        """Encode `text` directly as a whole sequence into exact GGUF token IDs."""
        if not isinstance(text, str):
            raise TokenizationError(f"Expected str to tokenize, got {type(text).__name__}")
        try:
            encoding = self._tokenizer.encode(text, add_special_tokens=False)
            return list(encoding.ids)
        except Exception as exc:
            raise TokenizationError(f"Tokenization failed: {exc}") from exc

    def count_tokens(self, text: str) -> int:
        """Count raw-text tokens using this candidate's verified vocabulary (no chat template)."""
        return len(self.encode_ids(text))

    def __call__(self, text: str) -> int:
        """`Callable[[str], int]` entrypoint compatible with Group H `Observation.bounded`."""
        return self.count_tokens(text)


_TOKENIZER_CACHE: dict[tuple[CandidateId, str, str], VerifiedGGUFTokenizer] = {}


def clear_tokenizer_cache() -> None:
    """Clear the verified tokenizer cache (mainly for isolated tests)."""
    _TOKENIZER_CACHE.clear()


def load_tokenizer(
    profile: str | BuildProfile,
    *,
    metadata_path: Path | None = None,
    repo_root: Path | None = None,
    expected_gz_sha256: str | None = None,
    expected_json_sha256: str | None = None,
) -> VerifiedGGUFTokenizer:
    """Load and SHA-256-verify the GGUF-faithful tokenizer for `profile`.

    Always verifies the file digest on disk before returning a cached or newly built
    tokenizer, so any on-disk corruption fails loudly with `TokenizationError(step="tokenize")`
    without falling back to another vocabulary.
    """
    resolved_profile = get_build_profile(profile)
    path = (
        metadata_path
        if metadata_path is not None
        else resolved_profile.metadata_path(repo_root)
    )
    want_gz = (
        expected_gz_sha256
        if expected_gz_sha256 is not None
        else resolved_profile.expected_metadata_gz_sha256
    )
    want_json = (
        expected_json_sha256
        if expected_json_sha256 is not None
        else resolved_profile.expected_metadata_json_sha256
    )

    try:
        archive_bytes = path.read_bytes()
    except OSError as exc:
        raise TokenizationError(
            f"Unable to read GGUF tokenizer metadata at {path}: {exc}"
        ) from exc

    actual_gz = sha256_bytes(archive_bytes)
    if actual_gz != want_gz:
        raise TokenizationError(
            f"GGUF metadata archive SHA-256 mismatch for {path}: "
            f"expected {want_gz}, got {actual_gz}"
        )

    cache_key = (resolved_profile.candidate_id, actual_gz, want_json)
    cached = _TOKENIZER_CACHE.get(cache_key)
    if cached is not None and cached.metadata_path == path:
        return cached

    metadata = load_verified_gguf_metadata(
        path,
        expected_gz_sha256=want_gz,
        expected_json_sha256=want_json,
    )
    tokenizer = VerifiedGGUFTokenizer(
        profile=resolved_profile,
        metadata_path=path,
        metadata=metadata,
    )
    _TOKENIZER_CACHE[cache_key] = tokenizer
    return tokenizer


def load_text_token_counter(
    profile: str | BuildProfile,
    *,
    metadata_path: Path | None = None,
    repo_root: Path | None = None,
) -> Callable[[str], int]:
    """Return a raw-text `str -> int` token counter for Group H (`H02` / `Observation.bounded`).

    Tokenizes the full provided string directly with the selected candidate's SHA-256-verified
    GGUF vocabulary without applying any chat template and without mutating the text.
    """
    tokenizer = load_tokenizer(
        profile,
        metadata_path=metadata_path,
        repo_root=repo_root,
    )

    def _count_text_tokens(text: str) -> int:
        return tokenizer.count_tokens(text)

    return _count_text_tokens
