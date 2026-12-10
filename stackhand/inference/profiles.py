"""Reproducible Ollama 0.40.21 build profiles and provenance metadata (I04 / Phase I-2)."""

from __future__ import annotations

import hashlib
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

CandidateId = Literal["qwen38-27b", "qwen36-35b-a3b"]
RendererName = Literal["qwen3.8", "qwen3.5"]
ParserName = Literal["qwen3.5"]


def default_repo_root() -> Path:
    """Return the repository root containing tracked `models/inference/` artifacts."""
    return Path(__file__).resolve().parents[2]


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

BUILD_PROFILES: dict[CandidateId, BuildProfile] = {
    "qwen38-27b": QWEN38_27B_PROFILE,
    "qwen36-35b-a3b": QWEN36_35B_A3B_PROFILE,
}

_PROFILE_LOOKUP: dict[str, BuildProfile] = {
    QWEN38_27B_PROFILE.candidate_id: QWEN38_27B_PROFILE,
    QWEN38_27B_PROFILE.model_tag: QWEN38_27B_PROFILE,
    QWEN38_27B_PROFILE.display_name: QWEN38_27B_PROFILE,
    QWEN36_35B_A3B_PROFILE.candidate_id: QWEN36_35B_A3B_PROFILE,
    QWEN36_35B_A3B_PROFILE.model_tag: QWEN36_35B_A3B_PROFILE,
    QWEN36_35B_A3B_PROFILE.display_name: QWEN36_35B_A3B_PROFILE,
}


def get_build_profile(profile: str | BuildProfile) -> BuildProfile:
    """Resolve a candidate ID, Ollama model tag, display name, or `BuildProfile` instance."""
    if isinstance(profile, BuildProfile):
        return profile
    if isinstance(profile, str) and profile in _PROFILE_LOOKUP:
        return _PROFILE_LOOKUP[profile]
    known = ", ".join(sorted(BUILD_PROFILES))
    raise KeyError(f"Unknown Stackhand inference build profile {profile!r}; expected one of: {known}")
