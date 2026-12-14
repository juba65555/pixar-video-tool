"""Fallback chain with retries, exponential backoff and circuit breakers.

Order: Wan2.1+Pixar LoRA -> AnimateDiff -> procedural CPU fallback.
No silent failures: every skip/failure reason is returned to the caller.
"""
from __future__ import annotations

import time
from pathlib import Path

from ..circuit import CircuitBreaker
from ..logging_setup import get_logger
from .base import GenerationRequest, GenerationResult, GeneratorFailed, GeneratorUnavailable
from .gpu import AnimateDiffGenerator, WanGenerator
from .procedural import ProceduralGenerator

log = get_logger()


class FallbackChain:
    def __init__(self, wan_path: str = "", animatediff_path: str = "", max_retries: int = 2):
        self.generators = [
            WanGenerator(wan_path),
            AnimateDiffGenerator(animatediff_path),
            ProceduralGenerator(),
        ]
        self.breakers = {g.name: CircuitBreaker() for g in self.generators}
        self.max_retries = max(0, max_retries)

    def models_info(self) -> list[dict]:
        info = []
        for g in self.generators:
            ok, reason = g.available()
            info.append({
                "id": g.name,
                "label": g.label,
                "available": ok,
                "status": reason,
                "circuit_breaker": self.breakers[g.name].state,
            })
        return info

    def generate(self, req: GenerationRequest, out_path: Path,
                 force_fail: set[str] | None = None) -> tuple[GenerationResult, list[dict]]:
        """Returns (result, attempts). force_fail is for failure-injection tests."""
        attempts: list[dict] = []
        last_error: Exception | None = None
        for gen in self.generators:
            breaker = self.breakers[gen.name]
            if not breaker.allow():
                attempts.append({"model": gen.name, "outcome": "skipped",
                                 "reason": "circuit breaker open"})
                continue
            for attempt in range(self.max_retries + 1):
                try:
                    if force_fail and gen.name in force_fail:
                        raise GeneratorFailed(f"injected failure in {gen.name}")
                    result = gen.generate(req, out_path)
                    breaker.record_success()
                    attempts.append({"model": gen.name, "outcome": "succeeded",
                                     "attempt": attempt + 1})
                    return result, attempts
                except GeneratorUnavailable as exc:
                    attempts.append({"model": gen.name, "outcome": "unavailable",
                                     "reason": str(exc)})
                    last_error = exc
                    break  # unavailable: do not retry, fall through
                except Exception as exc:  # noqa: BLE001
                    last_error = exc
                    breaker.record_failure()
                    attempts.append({"model": gen.name, "outcome": "failed",
                                     "attempt": attempt + 1, "reason": str(exc)[:300]})
                    log.warning("generator failed", extra={"model": gen.name,
                                                           "error_code": "GENERATION_FAILED"})
                    if attempt < self.max_retries:
                        time.sleep(min(2 ** attempt * 0.25, 2.0))  # exponential backoff
        raise GeneratorFailed(
            f"all generators failed; last error: {last_error}; attempts={attempts}"
        )
