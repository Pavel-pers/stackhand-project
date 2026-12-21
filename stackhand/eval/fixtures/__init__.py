"""Canonical anonymized evaluation fixtures packaged under ``stackhand.eval.fixtures``."""

from __future__ import annotations

from pathlib import Path

FIXTURES_DIR: Path = Path(__file__).resolve().parent
H07_LIVE_SAMPLES_PATH: Path = FIXTURES_DIR / "h07_live_samples.json"

__all__ = [
    "FIXTURES_DIR",
    "H07_LIVE_SAMPLES_PATH",
]
