"""Structured API errors with stable codes. API errors are ALWAYS JSON, never HTML."""
from __future__ import annotations


class ApiError(Exception):
    def __init__(self, status_code: int, code: str, message: str, details=None):
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.details = details or {}


# Stable error codes (documented in README.md / API_SPEC.yaml — never rename)
VALIDATION_ERROR = "VALIDATION_ERROR"
RATE_LIMITED = "RATE_LIMITED"
JOB_NOT_FOUND = "JOB_NOT_FOUND"
JOB_NOT_READY = "JOB_NOT_READY"
IDEMPOTENCY_CONFLICT = "IDEMPOTENCY_CONFLICT"
MODEL_UNAVAILABLE = "MODEL_UNAVAILABLE"
GENERATION_FAILED = "GENERATION_FAILED"
GENERATION_TIMEOUT = "GENERATION_TIMEOUT"
INTERNAL_ERROR = "INTERNAL_ERROR"
