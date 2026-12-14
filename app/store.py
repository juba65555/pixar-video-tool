"""Job store with persistence to disk (JSON file, atomic writes)."""
from __future__ import annotations

import json
import threading
import time
import uuid
from pathlib import Path


class JobStore:
    def __init__(self, jobs_file: Path):
        self.jobs_file = jobs_file
        self.jobs_file.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._jobs: dict[str, dict] = {}
        self._idempotency: dict[str, str] = {}  # key -> job_id
        self._load()

    def _load(self) -> None:
        if self.jobs_file.exists():
            try:
                data = json.loads(self.jobs_file.read_text(encoding="utf-8"))
                self._jobs = data.get("jobs", {})
                self._idempotency = data.get("idempotency", {})
                # Jobs that were running when the process died are failed
                # honestly, never left hanging forever.
                for job in self._jobs.values():
                    if job.get("status") in ("queued", "running"):
                        job["status"] = "failed"
                        job["error"] = {"code": "GENERATION_FAILED",
                                        "message": "service restarted while job was in flight"}
            except Exception:
                self._jobs, self._idempotency = {}, {}

    def _save_locked(self) -> None:
        tmp = self.jobs_file.with_suffix(".tmp")
        tmp.write_text(json.dumps({"jobs": self._jobs, "idempotency": self._idempotency},
                                  ensure_ascii=False), encoding="utf-8")
        tmp.replace(self.jobs_file)

    def create(self, payload: dict, idempotency_key: str | None) -> tuple[dict, bool]:
        """Returns (job, created). Existing idempotency key returns old job."""
        with self._lock:
            if idempotency_key and idempotency_key in self._idempotency:
                return dict(self._jobs[self._idempotency[idempotency_key]]), False
            job_id = uuid.uuid4().hex[:16]
            now = time.time()
            job = {
                "job_id": job_id,
                "status": "queued",
                "created_at": now,
                "updated_at": now,
                "request": payload,
                "result": None,
                "error": None,
                "attempts": [],
            }
            self._jobs[job_id] = job
            if idempotency_key:
                self._idempotency[idempotency_key] = job_id
            self._save_locked()
            return dict(job), True

    def get(self, job_id: str) -> dict | None:
        with self._lock:
            job = self._jobs.get(job_id)
            return dict(job) if job else None

    def update(self, job_id: str, **fields) -> None:
        with self._lock:
            if job_id in self._jobs:
                self._jobs[job_id].update(fields)
                self._jobs[job_id]["updated_at"] = time.time()
                self._save_locked()

    def counts(self) -> dict:
        with self._lock:
            out: dict[str, int] = {}
            for job in self._jobs.values():
                out[job["status"]] = out.get(job["status"], 0) + 1
            return out
