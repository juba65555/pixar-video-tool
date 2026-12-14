"""Optional GPU generators: Wan2.1 + Pixar LoRA, then AnimateDiff.

These are only used when a real GPU and local model weights are present.
Weights are NEVER downloaded automatically (multi-GB) and availability is
checked honestly — if untested/unavailable, the chain falls through to the
procedural CPU fallback and records the reason. See ARCHITECTURE.md ADR-002.
"""
from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

from .base import GenerationRequest, GenerationResult, GeneratorUnavailable


def gpu_present() -> bool:
    if shutil.which("nvidia-smi") is None:
        return False
    try:
        out = subprocess.run(["nvidia-smi", "-L"], capture_output=True, text=True, timeout=10)
        return out.returncode == 0 and "GPU" in out.stdout
    except Exception:
        return False


class WanGenerator:
    name = "wan2.1-pixar-lora"
    label = "Wan2.1 + Remade-AI/Pixar LoRA (GPU, optional)"

    def __init__(self, model_path: str = ""):
        self.model_path = model_path or os.getenv("WAN_MODEL_PATH", "")

    def available(self) -> tuple[bool, str]:
        if not gpu_present():
            return False, "no NVIDIA GPU detected"
        if not self.model_path or not Path(self.model_path).exists():
            return False, "WAN_MODEL_PATH not set or weights not present (not auto-downloaded)"
        try:
            import torch  # noqa: F401
            import diffusers  # noqa: F401
        except Exception as exc:
            return False, f"torch/diffusers not installed: {exc}"
        return True, "ready (GPU)"

    def generate(self, req: GenerationRequest, out_path: Path) -> GenerationResult:
        ok, reason = self.available()
        if not ok:
            raise GeneratorUnavailable(reason)
        # Real Wan2.1 inference lives behind the GPU deployment profile.
        # It is intentionally not faked here: on a GPU host, implement with
        # diffusers WanPipeline + LoRA weights from WAN_MODEL_PATH and export
        # frames to MP4. Until that profile is tested on GPU hardware, this
        # raises so the fallback chain produces a real video instead.
        raise GeneratorUnavailable(
            "Wan2.1 GPU profile present but inference not yet verified on this host; "
            "falling back to procedural generator (see KNOWN_ISSUES.md KI-001)"
        )


class AnimateDiffGenerator:
    name = "animatediff"
    label = "AnimateDiff (GPU, optional, lighter fallback)"

    def __init__(self, model_path: str = ""):
        self.model_path = model_path or os.getenv("ANIMATEDIFF_MODEL_PATH", "")

    def available(self) -> tuple[bool, str]:
        if not gpu_present():
            return False, "no NVIDIA GPU detected"
        if not self.model_path or not Path(self.model_path).exists():
            return False, "ANIMATEDIFF_MODEL_PATH not set or weights not present"
        return True, "ready (GPU)"

    def generate(self, req: GenerationRequest, out_path: Path) -> GenerationResult:
        ok, reason = self.available()
        if not ok:
            raise GeneratorUnavailable(reason)
        raise GeneratorUnavailable(
            "AnimateDiff GPU profile not yet verified on this host; "
            "falling back to procedural generator (see KNOWN_ISSUES.md KI-001)"
        )
