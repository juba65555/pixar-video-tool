"""Configuration from environment variables only. No secrets in code."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


@dataclass
class Settings:
    data_dir: Path
    rate_limit_per_minute: int = 30
    max_concurrent_jobs: int = 2
    generation_timeout_seconds: int = 300
    max_retries: int = 2
    cors_origins: str = "*"
    wan_model_path: str = ""
    animatediff_model_path: str = ""
    public_base_url: str = ""

    @classmethod
    def from_env(cls, data_dir: str | Path | None = None) -> "Settings":
        root = Path(data_dir or os.getenv("PIXAR_DATA_DIR", "data"))
        return cls(
            data_dir=root,
            rate_limit_per_minute=int(os.getenv("PIXAR_RATE_LIMIT_PER_MINUTE", "30")),
            max_concurrent_jobs=int(os.getenv("PIXAR_MAX_CONCURRENT_JOBS", "2")),
            generation_timeout_seconds=int(os.getenv("PIXAR_GENERATION_TIMEOUT_SECONDS", "300")),
            max_retries=int(os.getenv("PIXAR_MAX_RETRIES", "2")),
            cors_origins=os.getenv("PIXAR_CORS_ORIGINS", "*"),
            wan_model_path=os.getenv("WAN_MODEL_PATH", ""),
            animatediff_model_path=os.getenv("ANIMATEDIFF_MODEL_PATH", ""),
            public_base_url=os.getenv("PUBLIC_BASE_URL", "").rstrip("/"),
        )

    @property
    def videos_dir(self) -> Path:
        return self.data_dir / "videos"

    @property
    def jobs_file(self) -> Path:
        return self.data_dir / "jobs.json"
