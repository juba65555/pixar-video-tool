from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


@dataclass
class GenerationRequest:
    prompt: str
    duration_seconds: float = 4.0
    width: int = 640
    height: int = 360
    seed: int = 42
    fps: int = 24


@dataclass
class GenerationResult:
    path: Path
    model: str
    width: int
    height: int
    duration_seconds: float
    fps: int


class GeneratorUnavailable(RuntimeError):
    """Raised when an optional generator cannot run in this environment."""


class GeneratorFailed(RuntimeError):
    """Raised when a generator ran but failed to produce a valid video."""
