"""Vercel serverless entrypoint (free tier, no credit card).

Vercel's filesystem is read-only except /tmp, and nothing persists between
invocations, so:
- data dir defaults to /tmp (job store / temp videos),
- agents should call POST /v1/generate-sync, which returns the MP4 in the
  same response instead of relying on async job storage.
All routes are rewritten to this function by vercel.json.
"""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("PIXAR_DATA_DIR", "/tmp/pixar-video-tool-data")

from app.main import app  # noqa: E402,F401  (Vercel looks for `app`)
