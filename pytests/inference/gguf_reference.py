"""Independent pure-Python stdlib GGUF BPE/special-token reference encoder for I-2 tests.

Uses ZERO `tokenizers` / HuggingFace libraries so tests can independently cross-verify
exact token ID sequences produced by `stackhand.inference.tokenizer.VerifiedGGUFTokenizer`
directly against the candidate's GGUF header metadata.
"""

from __future__ import annotations

import gzip
import json
import re
import unicodedata
from pathlib import Path


def _bytes_to_unicode() -> dict[int, str]:
    """Standard GPT-2 reversible byte-to-unicode table used by GGUF `gpt2` vocabularies."""
    bs = (
        list(range(ord("!"), ord("~") + 1))
        + list(range(ord("¡"), ord("¬") + 1))
        + list(range(ord("®"), ord("ÿ") + 1))
    )
    cs = bs[:]
    n = 0
    for b in range(256):
        if b not in bs:
            bs.append(b)
            cs.append(256 + n)
            n += 1
    return {b: chr(c) for b, c in zip(bs, cs, strict=True)}


_BYTE_TO_UNICODE = _bytes_to_unicode()
_CONTRACTIONS_2 = frozenset({"'s", "'t", "'m", "'d"})
_CONTRACTIONS_3 = frozenset({"'re", "'ve", "'ll"})


def _is_letter(ch: str) -> bool:
    return unicodedata.category(ch)[0] == "L"


def _is_mark(ch: str) -> bool:
    return unicodedata.category(ch)[0] == "M"


def _is_number(ch: str) -> bool:
    return unicodedata.category(ch)[0] == "N"


def _is_letter_or_mark(ch: str) -> bool:
    cat = unicodedata.category(ch)[0]
    return cat == "L" or cat == "M"


def _is_non_space_non_lmn(ch: str) -> bool:
    if ch.isspace():
        return False
    cat = unicodedata.category(ch)[0]
    return cat not in ("L", "M", "N")


def qwen35_pre_tokenize(text: str) -> list[str]:
    r"""Pure-Python scanner implementing llama.cpp `LLAMA_VOCAB_PRE_TYPE_QWEN35`.

    Matches the exact 7-alternative ordered alternation:
      (?i:'s|'t|'re|'ve|'m|'ll|'d)
      | [^\r\n\p{L}\p{N}]?[\p{L}\p{M}]+
      | \p{N}
      |  ?[^\s\p{L}\p{M}\p{N}]+[\r\n]*
      | \s*[\r\n]+
      | \s+(?!\S)
      | \s+
    """
    pieces: list[str] = []
    n = len(text)
    pos = 0

    while pos < n:
        ch = text[pos]

        # 1. (?i:'s|'t|'re|'ve|'m|'ll|'d)
        if ch == "'":
            if pos + 2 <= n and text[pos : pos + 2].lower() in _CONTRACTIONS_2:
                pieces.append(text[pos : pos + 2])
                pos += 2
                continue
            if pos + 3 <= n and text[pos : pos + 3].lower() in _CONTRACTIONS_3:
                pieces.append(text[pos : pos + 3])
                pos += 3
                continue

        # 2. [^\r\n\p{L}\p{N}]?[\p{L}\p{M}]+
        if _is_letter_or_mark(ch):
            end = pos + 1
            while end < n and _is_letter_or_mark(text[end]):
                end += 1
            pieces.append(text[pos:end])
            pos = end
            continue
        if (
            ch not in ("\r", "\n")
            and not _is_letter(ch)
            and not _is_number(ch)
            and pos + 1 < n
            and _is_letter_or_mark(text[pos + 1])
        ):
            end = pos + 2
            while end < n and _is_letter_or_mark(text[end]):
                end += 1
            pieces.append(text[pos:end])
            pos = end
            continue

        # 3. \p{N}
        if _is_number(ch):
            pieces.append(ch)
            pos += 1
            continue

        # 4.  ?[^\s\p{L}\p{M}\p{N}]+[\r\n]*
        start_non_lmn = pos + 1 if ch == " " else pos
        if start_non_lmn < n and _is_non_space_non_lmn(text[start_non_lmn]):
            end = start_non_lmn + 1
            while end < n and _is_non_space_non_lmn(text[end]):
                end += 1
            while end < n and text[end] in ("\r", "\n"):
                end += 1
            pieces.append(text[pos:end])
            pos = end
            continue

        # 5. \s*[\r\n]+
        if ch.isspace():
            scan = pos
            last_crlf = -1
            while scan < n and text[scan].isspace():
                if text[scan] in ("\r", "\n"):
                    last_crlf = scan
                scan += 1
            if last_crlf != -1:
                pieces.append(text[pos : last_crlf + 1])
                pos = last_crlf + 1
                continue

            # 6. \s+(?!\S)
            if scan == n:
                pieces.append(text[pos:scan])
                pos = scan
                continue
            if scan - 1 > pos:
                pieces.append(text[pos : scan - 1])
                pos = scan - 1
                continue

            # 7. \s+
            pieces.append(text[pos:scan])
            pos = scan
            continue

        raise AssertionError(f"Unmatched character at index {pos}: {ch!r}")

    return pieces


class ReferenceGGUFTokenizer:
    """Pure-Python GGUF GPT-2/Qwen3.5 BPE encoder loaded straight from `*-gguf-meta.json.gz`."""

    def __init__(self, metadata_path: Path) -> None:
        raw_bytes = metadata_path.read_bytes()
        if metadata_path.suffix == ".gz":
            raw_bytes = gzip.decompress(raw_bytes)
        meta = json.loads(raw_bytes.decode("utf-8"))

        tokens: list[str] = meta["tokenizer.ggml.tokens"]
        merges: list[str] = meta["tokenizer.ggml.merges"]
        token_types: list[int] = meta["tokenizer.ggml.token_type"]

        self.nfc_normalized: bool = bool(meta.get("tokenizer.ggml.normalizer.nfc", False))
        self.vocab: dict[str, int] = {tok: idx for idx, tok in enumerate(tokens)}
        self.merge_ranks: dict[tuple[str, str], int] = {
            (a, b): rank for rank, (a, b) in enumerate(m.split(" ") for m in merges)
        }
        self.special_tokens: dict[str, int] = {
            tok: idx
            for idx, (tok, tt) in enumerate(zip(tokens, token_types, strict=True))
            if tt in (3, 4)
        }
        sorted_specials = sorted(self.special_tokens.keys(), key=len, reverse=True)
        self._special_re = (
            re.compile("|".join(re.escape(tok) for tok in sorted_specials))
            if sorted_specials
            else None
        )
        self._bpe_cache: dict[str, tuple[int, ...]] = {}

    def _bpe_encode_piece(self, piece: str) -> tuple[int, ...]:
        cached = self._bpe_cache.get(piece)
        if cached is not None:
            return cached

        word = tuple(_BYTE_TO_UNICODE[b] for b in piece.encode("utf-8"))
        if len(word) <= 1:
            result = tuple(self.vocab[sym] for sym in word)
            self._bpe_cache[piece] = result
            return result

        ranks = self.merge_ranks
        while len(word) > 1:
            best_pair: tuple[str, str] | None = None
            best_rank: int | None = None
            for i in range(len(word) - 1):
                pair = (word[i], word[i + 1])
                rank = ranks.get(pair)
                if rank is not None and (best_rank is None or rank < best_rank):
                    best_rank = rank
                    best_pair = pair
            if best_pair is None:
                break

            first, second = best_pair
            merged: list[str] = []
            i = 0
            length = len(word)
            while i < length:
                if i < length - 1 and word[i] == first and word[i + 1] == second:
                    merged.append(first + second)
                    i += 2
                else:
                    merged.append(word[i])
                    i += 1
            word = tuple(merged)

        result = tuple(self.vocab[sym] for sym in word)
        self._bpe_cache[piece] = result
        return result

    def encode_ids(self, text: str) -> list[int]:
        """Encode `text` into exact GGUF token IDs without adding BOS/EOS."""
        if not text:
            return []

        ids: list[int] = []
        if self._special_re is None:
            segments: list[tuple[bool, str]] = [(False, text)]
        else:
            segments = []
            last = 0
            for match in self._special_re.finditer(text):
                if match.start() > last:
                    segments.append((False, text[last : match.start()]))
                segments.append((True, match.group(0)))
                last = match.end()
            if last < len(text):
                segments.append((False, text[last:]))

        for is_special, seg in segments:
            if is_special:
                ids.append(self.special_tokens[seg])
            else:
                normalized = unicodedata.normalize("NFC", seg) if self.nfc_normalized else seg
                for piece in qwen35_pre_tokenize(normalized):
                    ids.extend(self._bpe_encode_piece(piece))
        return ids
