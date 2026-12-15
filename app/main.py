"""Free Pixar-style animation video generation API.

Run locally:  uvicorn app.main:app --host 0.0.0.0 --port 7860
Contract:     /v1 is stable and never broken. All errors are structured JSON.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import tempfile
import time
import uuid
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout
from pathlib import Path

from fastapi import FastAPI, Header, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from starlette.concurrency import run_in_threadpool
from pydantic import BaseModel, Field, field_validator, model_validator

from . import __version__
from .config import Settings
from .errors import (
    ApiError, GENERATION_FAILED, GENERATION_TIMEOUT, IDEMPOTENCY_CONFLICT,
    INTERNAL_ERROR, JOB_NOT_FOUND, JOB_NOT_READY, RATE_LIMITED, VALIDATION_ERROR,
)
from .generators.base import GenerationRequest
from .image_input import MAX_IMAGE_BYTES, InvalidImageError, decode_image_base64
from .generators.chain import FallbackChain
from .logging_setup import get_logger
from .rate_limit import RateLimiter
from .store import JobStore

log = get_logger()
START_TIME = time.time()
ALLOWED_SIZES = {(512, 512), (640, 360), (360, 640), (768, 432), (1280, 720)}


class GenerateBody(BaseModel):
    # prompt is optional when image_base64 is provided (image-to-video);
    # prompt-only requests keep working exactly as before (backward compatible).
    prompt: str | None = Field(None, max_length=500,
                               description="Scene description, English or Arabic. "
                                           "Optional when image_base64 is given.")
    image_base64: str | None = Field(
        None, max_length=(MAX_IMAGE_BYTES * 4 // 3) + 4096,
        description="Optional PNG/JPEG image, base64 (or data: URI), max 5 MiB "
                    "decoded. When given, the image is animated into the video.")
    duration_seconds: float = Field(4.0, ge=3.0, le=5.0)
    width: int = 1280
    height: int = 720
    seed: int = Field(42, ge=0, le=2_147_483_647)
    style: str = Field("pixar-inspired", max_length=50)
    idempotency_key: str | None = Field(None, max_length=128)

    @field_validator("prompt")
    @classmethod
    def prompt_clean(cls, v: str | None) -> str | None:
        if v is None or not v.strip():
            return None
        v = v.strip()
        if len(v) < 3:
            raise ValueError("prompt must be at least 3 characters")
        return v

    @model_validator(mode="after")
    def prompt_or_image_required(self):
        if not self.prompt and not self.image_base64:
            raise ValueError("either prompt or image_base64 is required")
        return self


def _error_response(status: int, code: str, message: str, request_id: str,
                    details=None) -> JSONResponse:
    return JSONResponse(status_code=status, content={
        "error": {"code": code, "message": message,
                  "request_id": request_id, "details": details or {}}
    })


def create_app(settings: Settings | None = None,
               force_fail: set[str] | None = None) -> FastAPI:
    settings = settings or Settings.from_env()
    settings.videos_dir.mkdir(parents=True, exist_ok=True)
    store = JobStore(settings.jobs_file)
    chain = FallbackChain(settings.wan_model_path, settings.animatediff_model_path,
                          max_retries=settings.max_retries)
    limiter = RateLimiter(settings.rate_limit_per_minute)
    executor = ThreadPoolExecutor(max_workers=settings.max_concurrent_jobs,
                                  thread_name_prefix="generate")

    app = FastAPI(title="Pixar-Style Video Generation API", version=__version__,
                  description="Free async API for Pixar-inspired animation videos.")
    app.state.settings, app.state.store, app.state.chain = settings, store, chain

    origins = [o.strip() for o in settings.cors_origins.split(",") if o.strip()] or ["*"]
    app.add_middleware(CORSMiddleware, allow_origins=origins, allow_methods=["*"],
                       allow_headers=["*"])

    @app.middleware("http")
    async def request_context(request: Request, call_next):
        request_id = request.headers.get("x-request-id") or uuid.uuid4().hex[:16]
        request.state.request_id = request_id
        started = time.monotonic()
        try:
            response = await call_next(request)
        except Exception:  # noqa: BLE001 - last-resort structured error, never HTML
            log.exception("unhandled error", extra={"request_id": request_id,
                                                    "error_code": INTERNAL_ERROR})
            return _error_response(500, INTERNAL_ERROR, "internal server error", request_id)
        response.headers["x-request-id"] = request_id
        log.info("request", extra={
            "request_id": request_id, "path": request.url.path,
            "status": response.status_code,
            "duration_ms": round((time.monotonic() - started) * 1000, 1),
        })
        return response

    @app.exception_handler(ApiError)
    async def api_error_handler(request: Request, exc: ApiError):
        return _error_response(exc.status_code, exc.code, exc.message,
                               getattr(request.state, "request_id", "-"), exc.details)

    @app.exception_handler(RequestValidationError)
    async def validation_handler(request: Request, exc: RequestValidationError):
        return _error_response(422, VALIDATION_ERROR, "invalid request input",
                               getattr(request.state, "request_id", "-"),
                               {"errors": json.loads(json.dumps(exc.errors(), default=str))})

    @app.exception_handler(404)
    async def not_found_handler(request: Request, exc):
        return _error_response(404, JOB_NOT_FOUND, "resource not found",
                               getattr(request.state, "request_id", "-"))

    # ------------------------------------------------------------------ jobs
    def run_job(job_id: str, payload: dict) -> None:
        store.update(job_id, status="running")
        out_path = settings.videos_dir / f"{job_id}.mp4"
        req = GenerationRequest(
            prompt=payload.get("prompt") or "", duration_seconds=payload["duration_seconds"],
            width=payload["width"], height=payload["height"], seed=payload["seed"],
            image_bytes=payload.get("_image_bytes"),
        )
        started = time.monotonic()
        try:
            result, attempts = chain.generate(req, out_path, force_fail=force_fail)
            store.update(job_id, status="succeeded", attempts=attempts, result={
                "video_path": str(out_path),
                "video_url": f"{settings.public_base_url}/v1/jobs/{job_id}/download",
                "model": result.model,
                "width": result.width, "height": result.height,
                "duration_seconds": result.duration_seconds, "fps": result.fps,
                "size_bytes": out_path.stat().st_size,
                "generation_ms": round((time.monotonic() - started) * 1000),
            })
            log.info("job succeeded", extra={"job_id": job_id, "model": result.model,
                                             "duration_ms": round((time.monotonic() - started) * 1000)})
        except Exception as exc:  # noqa: BLE001 - recorded, never silent
            store.update(job_id, status="failed",
                         error={"code": GENERATION_FAILED, "message": str(exc)[:500]})
            log.warning("job failed", extra={"job_id": job_id,
                                             "error_code": GENERATION_FAILED})

    # -------------------------------------------------------------- endpoints
    @app.get("/", response_class=HTMLResponse, include_in_schema=False)
    async def index():
        return ("<html><head><title>Pixar-Style Video API</title></head><body>"
                "<h1>Pixar-Style Video Generation API</h1>"
                "<p>Free async API. See <a href='/docs'>/docs</a>, "
                "<a href='/health'>/health</a>, <a href='/v1/models'>/v1/models</a>.</p>"
                "</body></html>")

    @app.get("/health")
    async def health():
        return {"status": "ok", "version": __version__,
                "uptime_seconds": round(time.time() - START_TIME)}

    @app.get("/ready")
    async def ready():
        models = chain.models_info()
        any_ready = any(m["available"] for m in models)
        body = {"ready": any_ready, "models": models, "jobs": store.counts()}
        return JSONResponse(status_code=200 if any_ready else 503, content=body)

    @app.post("/v1/warmup")
    async def warmup():
        """Wake a sleeping free host and pre-check generators."""
        return {"status": "warm", "models": chain.models_info()}

    @app.get("/v1/models")
    async def models():
        return {"models": chain.models_info(),
                "fallback_chain": [g.name for g in chain.generators]}

    @app.get("/v1/limits")
    async def limits():
        return {
            "rate_limit_per_minute": settings.rate_limit_per_minute,
            "max_concurrent_jobs": settings.max_concurrent_jobs,
            "prompt_max_chars": 500,
            "image_input": {"formats": ["png", "jpeg"],
                            "max_decoded_bytes": MAX_IMAGE_BYTES,
                            "field": "image_base64",
                            "prompt_optional_with_image": True},
            "duration_seconds": {"min": 3, "max": 5},
            "allowed_sizes": [list(s) for s in sorted(ALLOWED_SIZES)],
            "generation_timeout_seconds": settings.generation_timeout_seconds,
            "price": "free",
        }


    def _validate_and_decode(body: GenerateBody, request: Request):
        """Rate-limit + size + image validation shared by async and sync paths."""
        client = request.client.host if request.client else "unknown"
        allowed, retry_after = limiter.check(client)
        if not allowed:
            raise ApiError(429, RATE_LIMITED, "rate limit exceeded",
                           {"retry_after_seconds": retry_after})
        if (body.width, body.height) not in ALLOWED_SIZES:
            raise ApiError(422, VALIDATION_ERROR,
                           f"size {body.width}x{body.height} not allowed",
                           {"allowed_sizes": [list(s) for s in sorted(ALLOWED_SIZES)]})
        image_bytes, image_meta = None, None
        if body.image_base64:
            try:
                image_bytes, image_meta = decode_image_base64(body.image_base64)
            except InvalidImageError as exc:
                raise ApiError(422, VALIDATION_ERROR, str(exc),
                               {"field": "image_base64"}) from exc
        return image_bytes, image_meta

    @app.post("/v1/generate", status_code=202)
    async def generate(body: GenerateBody, request: Request,
                       idempotency_key: str | None = Header(None, alias="Idempotency-Key")):
        image_bytes, image_meta = _validate_and_decode(body, request)
        # Never persist the raw image: stored request keeps metadata only.
        payload = body.model_dump(exclude={"idempotency_key", "image_base64"})
        if image_meta:
            payload["image"] = image_meta
        key = idempotency_key or body.idempotency_key
        fingerprint = hashlib.sha256(
            json.dumps(payload, sort_keys=True).encode()).hexdigest()
        job, created = store.create({**payload, "_fingerprint": fingerprint}, key)
        if not created:
            if job["request"].get("_fingerprint") != fingerprint:
                raise ApiError(409, IDEMPOTENCY_CONFLICT,
                               "idempotency_key already used with a different payload")
            return {"job_id": job["job_id"], "status": job["status"],
                    "idempotent_replay": True}
        future = executor.submit(run_job, job["job_id"],
                                 {**payload, "_image_bytes": image_bytes})
        # Surface unexpected worker crashes into the job record (no silent failure)
        def _done(fut, jid=job["job_id"]):
            exc = fut.exception()
            if exc is not None:
                store.update(jid, status="failed",
                             error={"code": INTERNAL_ERROR, "message": str(exc)[:500]})
        future.add_done_callback(_done)
        return {"job_id": job["job_id"], "status": "queued",
                "poll_url": f"/v1/jobs/{job['job_id']}"}


    @app.post("/v1/generate-sync")
    async def generate_sync(body: GenerateBody, request: Request):
        """Synchronous generation: returns the MP4 directly (video/mp4).

        This is the agent-callable path on serverless hosts (e.g. Vercel
        free tier) where async job storage/files do not persist between
        invocations. Same body as POST /v1/generate. Errors are the same
        structured JSON as everywhere else, never HTML.
        """
        image_bytes, _meta = _validate_and_decode(body, request)
        req = GenerationRequest(
            prompt=body.prompt or "", duration_seconds=body.duration_seconds,
            width=body.width, height=body.height, seed=body.seed,
            image_bytes=image_bytes,
        )
        settings.videos_dir.mkdir(parents=True, exist_ok=True)
        tmp = tempfile.NamedTemporaryFile(
            dir=settings.videos_dir, suffix=".mp4", delete=False)
        out_path = Path(tmp.name)
        tmp.close()
        started = time.monotonic()
        try:
            result, attempts = await asyncio.wait_for(
                run_in_threadpool(chain.generate, req, out_path,
                                  force_fail=force_fail),
                timeout=settings.generation_timeout_seconds)
            data = out_path.read_bytes()
        except asyncio.TimeoutError as exc:
            raise ApiError(504, GENERATION_TIMEOUT,
                           "generation timed out",
                           {"timeout_seconds": settings.generation_timeout_seconds}) from exc
        except ApiError:
            raise
        except Exception as exc:  # noqa: BLE001 - structured, never silent
            raise ApiError(502, GENERATION_FAILED,
                           f"generation failed: {str(exc)[:400]}") from exc
        finally:
            out_path.unlink(missing_ok=True)
        return Response(content=data, media_type="video/mp4", headers={
            "Content-Disposition": 'attachment; filename="pixar-video.mp4"',
            "X-Model": result.model,
            "X-Width": str(result.width), "X-Height": str(result.height),
            "X-Generation-Ms": str(round((time.monotonic() - started) * 1000)),
            "X-Attempts": json.dumps(attempts),
        })

    @app.get("/v1/jobs/{job_id}")
    async def get_job(job_id: str):
        job = store.get(job_id)
        if job is None:
            raise ApiError(404, JOB_NOT_FOUND, f"job {job_id} not found")
        request_payload = {k: v for k, v in job["request"].items()
                           if not k.startswith("_")}
        return {"job_id": job["job_id"], "status": job["status"],
                "created_at": job["created_at"], "updated_at": job["updated_at"],
                "request": request_payload, "result": job["result"],
                "error": job["error"], "attempts": job["attempts"]}

    @app.get("/v1/jobs/{job_id}/download")
    async def download(job_id: str):
        job = store.get(job_id)
        if job is None:
            raise ApiError(404, JOB_NOT_FOUND, f"job {job_id} not found")
        if job["status"] != "succeeded" or not job["result"]:
            raise ApiError(409, JOB_NOT_READY,
                           f"job is {job['status']}, video not ready yet")
        path = Path(job["result"]["video_path"])
        if not path.exists():
            raise ApiError(404, JOB_NOT_FOUND, "video file no longer exists")
        return FileResponse(path, media_type="video/mp4",
                            filename=f"{job_id}.mp4")

    return app


app = create_app()
