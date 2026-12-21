"""Reproducible Ollama 0.40.21 build profiles and provenance metadata (I04 / Phase I-2)."""

from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Literal

from stackhand.inference.types import (
    DEFAULT_NUM_CTX,
    DEFAULT_NUM_PREDICT,
    DEFAULT_TEMPERATURE,
    DEFAULT_THINK,
    DEFAULT_TOP_K,
    DEFAULT_TOP_P,
    OLLAMA_TARGET_VERSION,
    ModelConfig,
)

CandidateId = Literal["qwen38-27b", "qwen36-35b-a3b", "qwen36-35b-a3b-r38"]
RendererName = Literal["qwen3.8", "qwen3.5"]
ParserName = Literal["qwen3.5"]


def default_repo_root() -> Path:
    """Return the repository root containing tracked ``models/inference/`` artifacts.

    Checks ``STACKHAND_REPO_ROOT`` first (allowing wheel/installed deployments outside
    a source checkout to locate tracked artifacts) and falls back to
    ``Path(__file__).resolve().parents[2]``.
    """
    env_root = os.environ.get("STACKHAND_REPO_ROOT", "").strip()
    if env_root:
        root = Path(env_root).expanduser().resolve()
    else:
        root = Path(__file__).resolve().parents[2]
    if not (root / "models" / "inference").is_dir():
        source = (
            f"STACKHAND_REPO_ROOT={env_root!r}"
            if env_root
            else f"package path fallback ({root})"
        )
        raise FileNotFoundError(
            f"Tracked inference artifacts directory 'models/inference/' not found under {root} "
            f"(resolved from {source}). Set the STACKHAND_REPO_ROOT environment variable to a "
            "repository checkout containing models/inference/ or pass repo_root explicitly."
        )
    return root


def sha256_bytes(data: bytes) -> str:
    """Compute lowercase hexadecimal SHA-256 digest of `data`."""
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    """Compute lowercase hexadecimal SHA-256 digest of file at `path`."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


@dataclass(frozen=True)
class ModelfileSpec:
    """Parsed directives from a tracked Ollama Modelfile."""

    from_target: str
    renderer: str | None
    parser: str | None
    parameters: dict[str, int | float | str]


def _parse_parameter_value(raw: str) -> int | float | str:
    try:
        return int(raw)
    except ValueError:
        pass
    try:
        return float(raw)
    except ValueError:
        return raw


def parse_modelfile(path: Path) -> ModelfileSpec:
    """Parse `FROM`, `RENDERER`, `PARSER`, and `PARAMETER` directives from a Modelfile."""
    from_target: str | None = None
    renderer: str | None = None
    parser: str | None = None
    parameters: dict[str, int | float | str] = {}

    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split(None, 2)
        directive = parts[0].upper()
        if directive == "FROM" and len(parts) >= 2:
            from_target = line.split(None, 1)[1].strip()
        elif directive == "RENDERER" and len(parts) >= 2:
            renderer = line.split(None, 1)[1].strip()
        elif directive == "PARSER" and len(parts) >= 2:
            parser = line.split(None, 1)[1].strip()
        elif directive == "PARAMETER" and len(parts) == 3:
            parameters[parts[1]] = _parse_parameter_value(parts[2].strip())
        else:
            raise ValueError(f"Unsupported Modelfile directive in {path}: {raw_line!r}")

    if from_target is None:
        raise ValueError(f"Missing FROM directive in Modelfile: {path}")

    return ModelfileSpec(
        from_target=from_target,
        renderer=renderer,
        parser=parser,
        parameters=parameters,
    )


@dataclass(frozen=True)
class BuildProfile:
    """Pinned build provenance, GGUF metadata digests, and baseline parameters for one candidate.

    Distinct identity hashes are tracked separately:
    - `expected_gguf_sha256`: expected SHA-256 of the upstream GGUF weights file.
    - `modelfile_sha256()`: SHA-256 of the tracked Modelfile in Git.
    - `expected_metadata_gz_sha256` / `expected_metadata_json_sha256`: SHA-256 of the
      GGUF tokenizer header metadata verified before loading the local tokenizer.
    - `runtime_tag_digest`: digest of the installed Ollama tag from `/api/tags`,
      populated only from live Ollama in Phase I-5 (`None` during local CPU checks).
    """

    candidate_id: CandidateId
    display_name: str
    model_tag: str
    quantization: str
    ollama_version: str
    renderer_name: RendererName
    parser_name: ParserName
    gguf_repo: str
    gguf_commit: str
    gguf_commit_full: str
    gguf_filename: str
    gguf_size_bytes: int
    expected_gguf_sha256: str
    gguf_target_path: str
    modelfile_relpath: str
    metadata_relpath: str
    expected_metadata_gz_sha256: str
    expected_metadata_json_sha256: str
    num_ctx: int = DEFAULT_NUM_CTX
    num_predict: int = DEFAULT_NUM_PREDICT
    temperature: float = DEFAULT_TEMPERATURE
    top_p: float = DEFAULT_TOP_P
    top_k: int = DEFAULT_TOP_K
    think: str | bool | None = DEFAULT_THINK
    truncate: bool | None = False
    runtime_tag_digest: str | None = None

    @property
    def max_input_tokens(self) -> int:
        """Maximum allowed rendered input tokens (`num_ctx - num_predict`, 57344 for baseline)."""
        return self.num_ctx - self.num_predict

    def modelfile_path(self, repo_root: Path | None = None) -> Path:
        root = repo_root if repo_root is not None else default_repo_root()
        return root / self.modelfile_relpath

    def metadata_path(self, repo_root: Path | None = None) -> Path:
        root = repo_root if repo_root is not None else default_repo_root()
        return root / self.metadata_relpath

    def modelfile_sha256(self, repo_root: Path | None = None) -> str:
        return sha256_file(self.modelfile_path(repo_root))

    def to_model_config(self, seed: int) -> ModelConfig:
        """Build a per-run `ModelConfig` with this candidate's pinned baseline parameters."""
        return ModelConfig(
            model=self.model_tag,
            seed=seed,
            think=self.think,
            num_ctx=self.num_ctx,
            num_predict=self.num_predict,
            temperature=self.temperature,
            top_p=self.top_p,
            top_k=self.top_k,
            truncate=self.truncate,
        )

    def with_runtime_tag_digest(self, digest: str) -> BuildProfile:
        """Return a copy bound to a live Ollama tag digest (used in Phase I-5 / eval manifest)."""
        if not isinstance(digest, str) or not digest.strip():
            raise ValueError("runtime_tag_digest must be a non-empty string")
        return replace(self, runtime_tag_digest=digest.strip())

    def manifest_identity(self, repo_root: Path | None = None) -> dict[str, Any]:
        """Return structured provenance dict for eval/calibration manifests."""
        return {
            "candidate_id": self.candidate_id,
            "display_name": self.display_name,
            "model_tag": self.model_tag,
            "quantization": self.quantization,
            "ollama_version": self.ollama_version,
            "renderer_name": self.renderer_name,
            "parser_name": self.parser_name,
            "gguf_repo": self.gguf_repo,
            "gguf_commit": self.gguf_commit,
            "gguf_commit_full": self.gguf_commit_full,
            "gguf_filename": self.gguf_filename,
            "gguf_size_bytes": self.gguf_size_bytes,
            "expected_gguf_sha256": self.expected_gguf_sha256,
            "gguf_target_path": self.gguf_target_path,
            "modelfile_path": self.modelfile_relpath,
            "modelfile_sha256": self.modelfile_sha256(repo_root),
            "metadata_path": self.metadata_relpath,
            "expected_metadata_gz_sha256": self.expected_metadata_gz_sha256,
            "expected_metadata_json_sha256": self.expected_metadata_json_sha256,
            "runtime_tag_digest": self.runtime_tag_digest,
            "parameters": {
                "num_ctx": self.num_ctx,
                "num_predict": self.num_predict,
                "max_input_tokens": self.max_input_tokens,
                "temperature": self.temperature,
                "top_p": self.top_p,
                "top_k": self.top_k,
                "think": self.think,
                "truncate": self.truncate,
            },
        }


QWEN38_27B_PROFILE = BuildProfile(
    candidate_id="qwen38-27b",
    display_name="Qwen3.8-27B",
    model_tag="stackhand-qwen38-27b:q8",
    quantization="Q8_0",
    ollama_version=OLLAMA_TARGET_VERSION,
    renderer_name="qwen3.8",
    parser_name="qwen3.5",
    gguf_repo="ggml-org/Qwen3.8-27B-GGUF",
    gguf_commit="04022f6",
    gguf_commit_full="04022f64f79dd60cc01a1916a0021683f6bf5a06",
    gguf_filename="Qwen3.8-27B-Q8_0.gguf",
    gguf_size_bytes=28_595_758_336,
    expected_gguf_sha256="33adc1230e22c8b7acfc075e4fdb0f115ce3d396c1494f7b623dea4d672660d7",
    gguf_target_path="/mnt/storage/gguf/Qwen3.8-27B-Q8_0.gguf",
    modelfile_relpath="models/inference/qwen38-27b.Modelfile",
    metadata_relpath="models/inference/metadata/qwen38-27b-gguf-meta.json.gz",
    expected_metadata_gz_sha256="023900ce655f33437a08688d7513c50583baa45b71715a45edcb2d0eabdc4238",
    expected_metadata_json_sha256="a1d4fda1faa7f2033669b26e87ed3fd5327a17281d0bc077c8540f6b8148d166",
)

QWEN36_35B_A3B_PROFILE = BuildProfile(
    candidate_id="qwen36-35b-a3b",
    display_name="Qwen3.6-35B-A3B",
    model_tag="stackhand-qwen36-35b-a3b:q8",
    quantization="Q8_0",
    ollama_version=OLLAMA_TARGET_VERSION,
    renderer_name="qwen3.5",
    parser_name="qwen3.5",
    gguf_repo="ggml-org/Qwen3.6-35B-A3B-GGUF",
    gguf_commit="eb0b3cc",
    gguf_commit_full="eb0b3cc97fecddab7eee6e6ffdbe92d2a00afcea",
    gguf_filename="Qwen3.6-35B-A3B-Q8_0.gguf",
    gguf_size_bytes=36_903_139_616,
    expected_gguf_sha256="f189cedbe18dc524dd74014b23431081262bc9fcc57c18fec7a7a25149246570",
    gguf_target_path="/mnt/storage/gguf/Qwen3.6-35B-A3B-Q8_0.gguf",
    modelfile_relpath="models/inference/qwen36-35b-a3b.Modelfile",
    metadata_relpath="models/inference/metadata/qwen36-35b-a3b-gguf-meta.json.gz",
    expected_metadata_gz_sha256="f2e41b9f77153f7b0b7b05dd3ffbd7993dd30449a3aae599413deaab876fb5f2",
    expected_metadata_json_sha256="0291eb9df5e439af3ac8b5a19ba6ca90e22c4e956b89a40bfdf51d03f9c2918d",
)

# Controlled single-variable RD-006 build cycle (ollama-baseline.md §«Изменение конфигурации»):
# identical verified Qwen3.6-35B-A3B Q8_0 GGUF weights and tokenizer metadata, switching ONLY
# `RENDERER qwen3.5` -> `RENDERER qwen3.8` to verify named `think="low"` and thinking retention.
QWEN36_35B_A3B_R38_PROFILE = BuildProfile(
    candidate_id="qwen36-35b-a3b-r38",
    display_name="Qwen3.6-35B-A3B (qwen3.8 renderer)",
    model_tag="stackhand-qwen36-35b-a3b:q8-r38",
    quantization="Q8_0",
    ollama_version=OLLAMA_TARGET_VERSION,
    renderer_name="qwen3.8",
    parser_name="qwen3.5",
    gguf_repo="ggml-org/Qwen3.6-35B-A3B-GGUF",
    gguf_commit="eb0b3cc",
    gguf_commit_full="eb0b3cc97fecddab7eee6e6ffdbe92d2a00afcea",
    gguf_filename="Qwen3.6-35B-A3B-Q8_0.gguf",
    gguf_size_bytes=36_903_139_616,
    expected_gguf_sha256="f189cedbe18dc524dd74014b23431081262bc9fcc57c18fec7a7a25149246570",
    gguf_target_path="/mnt/storage/gguf/Qwen3.6-35B-A3B-Q8_0.gguf",
    modelfile_relpath="models/inference/qwen36-35b-a3b-r38.Modelfile",
    metadata_relpath="models/inference/metadata/qwen36-35b-a3b-gguf-meta.json.gz",
    expected_metadata_gz_sha256="f2e41b9f77153f7b0b7b05dd3ffbd7993dd30449a3aae599413deaab876fb5f2",
    expected_metadata_json_sha256="0291eb9df5e439af3ac8b5a19ba6ca90e22c4e956b89a40bfdf51d03f9c2918d",
)

BUILD_PROFILES: dict[CandidateId, BuildProfile] = {
    "qwen38-27b": QWEN38_27B_PROFILE,
    "qwen36-35b-a3b": QWEN36_35B_A3B_PROFILE,
    "qwen36-35b-a3b-r38": QWEN36_35B_A3B_R38_PROFILE,
}

_PROFILE_LOOKUP: dict[str, BuildProfile] = {
    QWEN38_27B_PROFILE.candidate_id: QWEN38_27B_PROFILE,
    QWEN38_27B_PROFILE.model_tag: QWEN38_27B_PROFILE,
    QWEN38_27B_PROFILE.display_name: QWEN38_27B_PROFILE,
    QWEN36_35B_A3B_PROFILE.candidate_id: QWEN36_35B_A3B_PROFILE,
    QWEN36_35B_A3B_PROFILE.model_tag: QWEN36_35B_A3B_PROFILE,
    QWEN36_35B_A3B_PROFILE.display_name: QWEN36_35B_A3B_PROFILE,
    QWEN36_35B_A3B_R38_PROFILE.candidate_id: QWEN36_35B_A3B_R38_PROFILE,
    QWEN36_35B_A3B_R38_PROFILE.model_tag: QWEN36_35B_A3B_R38_PROFILE,
    QWEN36_35B_A3B_R38_PROFILE.display_name: QWEN36_35B_A3B_R38_PROFILE,
}


def get_build_profile(profile: str | BuildProfile) -> BuildProfile:
    """Resolve a candidate ID, Ollama model tag, display name, or `BuildProfile` instance."""
    if isinstance(profile, BuildProfile):
        return profile
    if isinstance(profile, str) and profile in _PROFILE_LOOKUP:
        return _PROFILE_LOOKUP[profile]
    known = ", ".join(sorted(BUILD_PROFILES))
    raise KeyError(f"Unknown Stackhand inference build profile {profile!r}; expected one of: {known}")


def hash_prompt_instruction(instruction: str) -> str:
    """Compute canonical lowercase SHA-256 hex digest of a role's static prompt instruction.

    Two turns of the same role with different histories or dynamic quotas/diagnostics
    produce the exact same `prompt_hash` when the static role instruction is unchanged.
    """
    if not isinstance(instruction, str) or not instruction.strip():
        raise ValueError("instruction must be a non-empty string")
    return sha256_bytes(instruction.encode("utf-8"))


@dataclass(frozen=True)
class RunBuildIdentity:
    """Immutable build, weights, Ollama version, and generation-parameter identity for a run.

    Cleanly distinguishes two different `runtime_tag_digest` values under the same model tag
    and any drift in GGUF SHA-256, Modelfile SHA-256, Ollama version, or generation parameters.
    Supplies U02 journal (`model`, `model_hash`) and E16 `manifest` provenance.
    """

    candidate_id: str | None
    model_tag: str
    runtime_tag_digest: str | None
    gguf_sha256: str
    modelfile_sha256: str
    ollama_version: str
    num_ctx: int
    num_predict: int
    temperature: float
    top_p: float
    top_k: int
    think: str | bool | None
    truncate: bool | None
    seed: int
    gguf_sha256_verified: bool = False
    modelfile_path: str | None = None
    renderer_name: str | None = None
    parser_name: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.model_tag, str) or not self.model_tag.strip():
            raise ValueError("RunBuildIdentity.model_tag must be a non-empty string")
        if self.runtime_tag_digest is not None and (
            not isinstance(self.runtime_tag_digest, str) or not self.runtime_tag_digest.strip()
        ):
            raise ValueError("RunBuildIdentity.runtime_tag_digest must be a non-empty string or None")
        if not isinstance(self.gguf_sha256, str) or not self.gguf_sha256.strip():
            raise ValueError("RunBuildIdentity.gguf_sha256 must be a non-empty string")
        if not isinstance(self.modelfile_sha256, str) or not self.modelfile_sha256.strip():
            raise ValueError("RunBuildIdentity.modelfile_sha256 must be a non-empty string")
        if not isinstance(self.ollama_version, str) or not self.ollama_version.strip():
            raise ValueError("RunBuildIdentity.ollama_version must be a non-empty string")
        if type(self.seed) is not int:
            raise TypeError("RunBuildIdentity.seed must be an int")
        if type(self.num_ctx) is not int or self.num_ctx <= 0:
            raise ValueError("RunBuildIdentity.num_ctx must be a positive int")
        if type(self.num_predict) is not int or self.num_predict <= 0:
            raise ValueError("RunBuildIdentity.num_predict must be a positive int")
        if self.num_predict >= self.num_ctx:
            raise ValueError("RunBuildIdentity.num_predict must be smaller than num_ctx")
        if isinstance(self.temperature, bool) or not isinstance(self.temperature, (int, float)):
            raise TypeError("RunBuildIdentity.temperature must be a number")
        if isinstance(self.top_p, bool) or not isinstance(self.top_p, (int, float)):
            raise TypeError("RunBuildIdentity.top_p must be a number")
        if type(self.top_k) is not int or self.top_k <= 0:
            raise ValueError("RunBuildIdentity.top_k must be a positive int")
        if self.think is not None and not isinstance(self.think, (str, bool)):
            raise TypeError("RunBuildIdentity.think must be a str, bool, or None")
        if self.truncate is not None and type(self.truncate) is not bool:
            raise TypeError("RunBuildIdentity.truncate must be a bool or None")
        if type(self.gguf_sha256_verified) is not bool:
            raise TypeError("RunBuildIdentity.gguf_sha256_verified must be a bool")

    @classmethod
    def from_profile(
        cls,
        profile: str | BuildProfile,
        config: ModelConfig | None = None,
        *,
        seed: int | None = None,
        runtime_tag_digest: str | None = None,
        verified_gguf_sha256: str | None = None,
        ollama_version: str | None = None,
        repo_root: Path | None = None,
    ) -> RunBuildIdentity:
        """Build a `RunBuildIdentity` from a pinned `BuildProfile` and optional `ModelConfig`."""
        resolved_profile = get_build_profile(profile)
        if config is None:
            if seed is None:
                raise ValueError("Either config or seed must be provided to RunBuildIdentity.from_profile")
            resolved_config = resolved_profile.to_model_config(seed=seed)
        else:
            if not isinstance(config, ModelConfig):
                raise TypeError(f"Expected ModelConfig, got {type(config).__name__}")
            if seed is not None and config.seed != seed:
                raise ValueError(
                    f"Conflicting seed ({seed}) and config.seed ({config.seed})"
                )
            resolved_config = config

        resolved_digest = (
            runtime_tag_digest.strip()
            if runtime_tag_digest is not None
            else resolved_profile.runtime_tag_digest
        )
        if verified_gguf_sha256 is not None:
            gguf_hash = verified_gguf_sha256.strip()
            gguf_verified = True
        else:
            gguf_hash = resolved_profile.expected_gguf_sha256
            gguf_verified = False

        return cls(
            candidate_id=resolved_profile.candidate_id,
            model_tag=resolved_config.model,
            runtime_tag_digest=resolved_digest,
            gguf_sha256=gguf_hash,
            modelfile_sha256=resolved_profile.modelfile_sha256(repo_root),
            ollama_version=(
                ollama_version.strip()
                if ollama_version is not None
                else resolved_profile.ollama_version
            ),
            num_ctx=resolved_config.num_ctx,
            num_predict=resolved_config.num_predict,
            temperature=float(resolved_config.temperature),
            top_p=float(resolved_config.top_p),
            top_k=resolved_config.top_k,
            think=resolved_config.think,
            truncate=resolved_config.truncate,
            seed=resolved_config.seed,
            gguf_sha256_verified=gguf_verified,
            modelfile_path=resolved_profile.modelfile_relpath,
            renderer_name=resolved_profile.renderer_name,
            parser_name=resolved_profile.parser_name,
        )

    @property
    def expected_gguf_sha256(self) -> str:
        """GGUF SHA-256 hash (pinned expected or live-verified in Phase I-5)."""
        return self.gguf_sha256

    @property
    def max_input_tokens(self) -> int:
        return self.num_ctx - self.num_predict

    @property
    def parameters(self) -> dict[str, Any]:
        """Generation parameters including per-run `seed`."""
        return {
            "num_ctx": self.num_ctx,
            "num_predict": self.num_predict,
            "max_input_tokens": self.max_input_tokens,
            "temperature": self.temperature,
            "top_p": self.top_p,
            "top_k": self.top_k,
            "think": self.think,
            "truncate": self.truncate,
            "seed": self.seed,
        }

    @property
    def build_hash(self) -> str:
        """Deterministic 64-char SHA-256 hex identifying build + generation config (excluding seed).

        Changes immediately if `runtime_tag_digest`, GGUF SHA-256, Modelfile SHA-256,
        Ollama version, model tag, or any sampling/context parameter changes.
        """
        fingerprint = {
            "model_tag": self.model_tag,
            "runtime_tag_digest": self.runtime_tag_digest,
            "gguf_sha256": self.gguf_sha256,
            "modelfile_sha256": self.modelfile_sha256,
            "ollama_version": self.ollama_version,
            "renderer_name": self.renderer_name,
            "parser_name": self.parser_name,
            "parameters": {
                "num_ctx": self.num_ctx,
                "num_predict": self.num_predict,
                "temperature": self.temperature,
                "top_p": self.top_p,
                "top_k": self.top_k,
                "think": self.think,
                "truncate": self.truncate,
            },
        }
        canonical = json.dumps(fingerprint, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        return sha256_bytes(canonical.encode("utf-8"))

    @property
    def model_hash(self) -> str:
        """Canonical 64-char SHA-256 build hash recorded in U02 journal `model_hash`."""
        return self.build_hash

    def same_series_configuration(self, other: RunBuildIdentity) -> bool:
        """Return True iff `other` belongs to the exact same build & generation config (ignoring seed)."""
        if not isinstance(other, RunBuildIdentity):
            return False
        return self.build_hash == other.build_hash

    def with_seed(self, seed: int) -> RunBuildIdentity:
        """Return a copy bound to a new per-repeat `seed` under the same build configuration."""
        if type(seed) is not int:
            raise TypeError("seed must be an int")
        return replace(self, seed=seed)

    def with_runtime_tag_digest(self, digest: str) -> RunBuildIdentity:
        """Return a copy bound to a live Ollama `/api/tags` digest."""
        if not isinstance(digest, str) or not digest.strip():
            raise ValueError("runtime_tag_digest must be a non-empty string")
        return replace(self, runtime_tag_digest=digest.strip())

    def to_model_config(self) -> ModelConfig:
        """Build a matching `ModelConfig` for `OllamaAttempt` / `prepare_request`."""
        return ModelConfig(
            model=self.model_tag,
            seed=self.seed,
            think=self.think,
            num_ctx=self.num_ctx,
            num_predict=self.num_predict,
            temperature=self.temperature,
            top_p=self.top_p,
            top_k=self.top_k,
            truncate=self.truncate,
        )

    def manifest_dict(self) -> dict[str, Any]:
        """Return JSON-serializable build & generation record for E16 `runs/<id>/manifest`."""
        return {
            "candidate_id": self.candidate_id,
            "model_tag": self.model_tag,
            "runtime_tag_digest": self.runtime_tag_digest,
            "gguf_sha256": self.gguf_sha256,
            "expected_gguf_sha256": self.gguf_sha256,
            "gguf_sha256_verified": self.gguf_sha256_verified,
            "modelfile_path": self.modelfile_path,
            "modelfile_sha256": self.modelfile_sha256,
            "ollama_version": self.ollama_version,
            "renderer_name": self.renderer_name,
            "parser_name": self.parser_name,
            "seed": self.seed,
            "parameters": self.parameters,
            "build_hash": self.build_hash,
            "model_hash": self.model_hash,
        }
