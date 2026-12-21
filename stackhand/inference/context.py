"""Full-model-input context window gate (I05 / Phase I-2)."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from stackhand.inference.codec import prepare_request
from stackhand.inference.profiles import BuildProfile, get_build_profile, sha256_bytes
from stackhand.inference.renderer import render_prepared_request
from stackhand.inference.tokenizer import VerifiedGGUFTokenizer, load_tokenizer
from stackhand.inference.types import (
    ModelConfig,
    ModelInput,
    NotSent,
    PreparedRequest,
    RequestPreparationError,
)


@dataclass(frozen=True)
class ContextBudgetResult:
    """Outcome of local full-prompt context window verification before admission/POST."""

    allowed: bool
    prepared: PreparedRequest
    rendered_prompt: str
    rendered_sha256: str
    request_body_sha256: str
    input_tokens: int
    output_reserve: int
    num_ctx: int
    max_input_tokens: int
    not_sent: NotSent | None
    profile: BuildProfile


class ContextBudgetGate:
    """Single-source preflight gate: I-1 prepare -> Ollama 0.40.21 render -> GGUF tokenize.

    Performs zero network/HTTP calls, never mutates or truncates caller history, and shares
    the exact same SHA-256-verified GGUF vocabulary with raw-text token counting for H02.
    """

    def __init__(
        self,
        profile: str | BuildProfile,
        *,
        tokenizer: VerifiedGGUFTokenizer | None = None,
        metadata_path: Path | None = None,
        repo_root: Path | None = None,
    ) -> None:
        self._profile = get_build_profile(profile)
        self._tokenizer = (
            tokenizer
            if tokenizer is not None
            else load_tokenizer(
                self._profile,
                metadata_path=metadata_path,
                repo_root=repo_root,
            )
        )

    @property
    def profile(self) -> BuildProfile:
        return self._profile

    @property
    def tokenizer(self) -> VerifiedGGUFTokenizer:
        return self._tokenizer

    def count_text_tokens(self, text: str) -> int:
        """Count raw-text tokens directly without chat template wrapping (Group H H02)."""
        return self._tokenizer.count_tokens(text)

    def check_prepared(
        self,
        prepared: PreparedRequest,
        *,
        num_ctx: int | None = None,
        num_predict: int | None = None,
    ) -> ContextBudgetResult:
        """Render and tokenize an already-prepared I-1 `PreparedRequest` against the context gate."""
        if not isinstance(prepared, PreparedRequest):
            raise RequestPreparationError(
                f"Expected PreparedRequest, got {type(prepared).__name__}"
            )

        options = prepared.payload.get("options") if isinstance(prepared.payload, dict) else None
        resolved_ctx = num_ctx
        if resolved_ctx is None:
            raw_ctx = options.get("num_ctx") if isinstance(options, dict) else None
            resolved_ctx = raw_ctx if type(raw_ctx) is int else self._profile.num_ctx

        resolved_reserve = num_predict
        if resolved_reserve is None:
            raw_predict = options.get("num_predict") if isinstance(options, dict) else None
            resolved_reserve = (
                raw_predict if type(raw_predict) is int else self._profile.num_predict
            )

        if type(resolved_ctx) is not int or resolved_ctx <= 0:
            raise RequestPreparationError("num_ctx must be a positive int")
        if type(resolved_reserve) is not int or resolved_reserve <= 0:
            raise RequestPreparationError("num_predict must be a positive int")
        if resolved_reserve >= resolved_ctx:
            raise RequestPreparationError(
                f"Output reserve ({resolved_reserve}) must be smaller than num_ctx ({resolved_ctx})"
            )

        rendered = render_prepared_request(prepared, self._profile.renderer_name)
        token_ids = self._tokenizer.encode_ids(rendered)
        input_tokens = len(token_ids)
        max_input_tokens = resolved_ctx - resolved_reserve
        allowed = (input_tokens + resolved_reserve) <= resolved_ctx
        not_sent = (
            None
            if allowed
            else NotSent(
                reason="context_overflow",
                input_tokens=input_tokens,
                attempts_sent=0,
            )
        )
        return ContextBudgetResult(
            allowed=allowed,
            prepared=prepared,
            rendered_prompt=rendered,
            rendered_sha256=sha256_bytes(rendered.encode("utf-8")),
            request_body_sha256=sha256_bytes(prepared.body),
            input_tokens=input_tokens,
            output_reserve=resolved_reserve,
            num_ctx=resolved_ctx,
            max_input_tokens=max_input_tokens,
            not_sent=not_sent,
            profile=self._profile,
        )

    def check_request(
        self,
        request: ModelInput,
        config: ModelConfig,
    ) -> ContextBudgetResult:
        """Prepare `request` once via I-1, render, tokenize whole sequence, and evaluate budget."""
        if not isinstance(config, ModelConfig):
            raise RequestPreparationError(
                f"Expected ModelConfig, got {type(config).__name__}"
            )
        if config.num_predict >= config.num_ctx:
            raise RequestPreparationError(
                f"Output reserve ({config.num_predict}) must be smaller than num_ctx ({config.num_ctx})"
            )
        prepared = prepare_request(request, config)
        return self.check_prepared(
            prepared,
            num_ctx=config.num_ctx,
            num_predict=config.num_predict,
        )


def check_context_budget(
    request: ModelInput,
    config: ModelConfig,
    profile: str | BuildProfile,
    *,
    tokenizer: VerifiedGGUFTokenizer | None = None,
    metadata_path: Path | None = None,
    repo_root: Path | None = None,
) -> ContextBudgetResult:
    """Functional wrapper for one-shot full-request context budget verification."""
    gate = ContextBudgetGate(
        profile,
        tokenizer=tokenizer,
        metadata_path=metadata_path,
        repo_root=repo_root,
    )
    return gate.check_request(request, config)


__all__ = [
    "ContextBudgetGate",
    "ContextBudgetResult",
    "check_context_budget",
]
