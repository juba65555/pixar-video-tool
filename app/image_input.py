"""Validation for optional image-to-video input (PNG/JPEG, base64)."""
from __future__ import annotations

import base64
import binascii
import hashlib
import io

from PIL import Image

MAX_IMAGE_BYTES = 5 * 1024 * 1024  # 5 MiB decoded
ALLOWED_FORMATS = {"PNG", "JPEG"}
MIN_DIMENSION = 16
MAX_DIMENSION = 4096


class InvalidImageError(ValueError):
    """Raised with a client-safe message when image_base64 is invalid."""


def decode_image_base64(value: str) -> tuple[bytes, dict]:
    """Decode + validate. Returns (raw_bytes, public metadata dict).

    Accepts a bare base64 string or a data: URI. Raises InvalidImageError
    for bad base64, oversize payloads, non-PNG/JPEG data, or bad dimensions.
    """
    text = value.strip()
    if text.startswith("data:"):
        head, sep, text = text.partition(",")
        if not sep or ";base64" not in head:
            raise InvalidImageError("image_base64 data URI must be base64-encoded")
    # Cheap size gate before decoding (~4/3 expansion)
    if len(text) > (MAX_IMAGE_BYTES * 4 // 3) + 1024:
        raise InvalidImageError(
            f"image too large: decoded size must be <= {MAX_IMAGE_BYTES} bytes")
    try:
        raw = base64.b64decode(text, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise InvalidImageError("image_base64 is not valid base64") from exc
    if not raw:
        raise InvalidImageError("image_base64 is empty")
    if len(raw) > MAX_IMAGE_BYTES:
        raise InvalidImageError(
            f"image too large: decoded size must be <= {MAX_IMAGE_BYTES} bytes")
    try:
        with Image.open(io.BytesIO(raw)) as img:
            fmt = img.format
            width, height = img.size
            img.verify()
    except Exception as exc:  # noqa: BLE001 - any decode failure is a client error
        raise InvalidImageError("image_base64 does not contain a valid image") from exc
    if fmt not in ALLOWED_FORMATS:
        raise InvalidImageError(
            f"unsupported image type {fmt or 'unknown'}: only PNG and JPEG are accepted")
    if not (MIN_DIMENSION <= width <= MAX_DIMENSION
            and MIN_DIMENSION <= height <= MAX_DIMENSION):
        raise InvalidImageError(
            f"image dimensions {width}x{height} out of range "
            f"({MIN_DIMENSION}..{MAX_DIMENSION} px per side)")
    meta = {
        "format": fmt.lower(),
        "width": width,
        "height": height,
        "size_bytes": len(raw),
        "sha256": hashlib.sha256(raw).hexdigest(),
    }
    return raw, meta
