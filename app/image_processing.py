"""Safe image validation + Pillow processing.

Security / privacy:
- Validate real content, not just client-supplied Content-Type / extension.
- Reject files over the size limit and non-image content.
- Protect against decompression bombs (Pillow MAX_IMAGE_PIXELS + size checks).
- Strip ALL metadata incl. EXIF (GPS, camera, timestamps) by re-encoding pixels only.
- Re-encoded output is a fresh JPEG; original bytes are never stored.
"""

from __future__ import annotations

import io
from dataclasses import dataclass

from PIL import Image, UnidentifiedImageError

# Hard cap against decompression bombs.
Image.MAX_IMAGE_PIXELS = 50_000_000

ALLOWED_PIL_FORMATS = {"JPEG", "PNG", "WEBP"}


class ImageValidationError(ValueError):
    """Raised when an uploaded file is not a safe, supported image."""


@dataclass
class ProcessedImage:
    jpeg_bytes: bytes
    width: int
    height: int
    original_format: str
    original_filename: str | None


def _check_magic(data: bytes) -> None:
    if data.startswith(b"\xff\xd8\xff"):  # JPEG
        return
    if data.startswith(b"\x89PNG\r\n\x1a\n"):  # PNG
        return
    if data.startswith(b"RIFF") and data[8:12] == b"WEBP":  # WEBP
        return
    raise ImageValidationError(
        "Unsupported or corrupted image. Allowed formats: JPEG, PNG, WEBP."
    )


def process_image_bytes(
    data: bytes,
    *,
    filename: str | None = None,
    content_type: str | None = None,
    max_file_size_bytes: int,
    max_image_dimension: int,
    allowed_content_types: list[str] | None = None,
) -> ProcessedImage:
    if data is None or len(data) == 0:
        raise ImageValidationError("Empty file.")
    if len(data) > max_file_size_bytes:
        raise ImageValidationError(
            f"File too large: {len(data)} bytes (limit {max_file_size_bytes} bytes)."
        )
    if content_type:
        ct = content_type.split(";")[0].strip().lower()
        if allowed_content_types and ct not in allowed_content_types and not ct.startswith("image/"):
            raise ImageValidationError(f"Unsupported content type: {ct}")

    _check_magic(data)

    try:
        probe = Image.open(io.BytesIO(data))
        probe.verify()  # detect truncated / corrupt files
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        raise ImageValidationError("File is not a valid image.") from exc

    try:
        img = Image.open(io.BytesIO(data))
        original_format = (img.format or "").upper()
        if original_format not in ALLOWED_PIL_FORMATS:
            raise ImageValidationError(
                f"Unsupported image format '{original_format}'. Allowed: JPEG, PNG, WEBP."
            )
        img.load()
    except ImageValidationError:
        raise
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        raise ImageValidationError("File is not a valid image.") from exc

    # Drop EXIF/metadata completely: rebuild a clean pixel-only image.
    if img.mode not in ("RGB", "L"):
        img = img.convert("RGB")
    else:
        img = img.copy()
    # Remove any ancillary metadata Pillow might carry over.
    img.info.clear()

    width, height = img.size
    if width <= 0 or height <= 0:
        raise ImageValidationError("Invalid image dimensions.")

    # Downscale large images to bound payload size.
    longest = max(width, height)
    if longest > max_image_dimension:
        scale = max_image_dimension / float(longest)
        new_size = (max(1, int(width * scale)), max(1, int(height * scale)))
        img = img.resize(new_size, Image.LANCZOS)
        width, height = img.size

    out = io.BytesIO()
    # No exif=... passed => no EXIF in output. Pixels only.
    img.save(out, format="JPEG", quality=85, optimize=True)
    return ProcessedImage(
        jpeg_bytes=out.getvalue(),
        width=width,
        height=height,
        original_format=original_format,
        original_filename=filename,
    )


def verify_no_exif(jpeg_bytes: bytes) -> bool:
    """Sanity check used in tests: re-encoded output carries no EXIF."""
    img = Image.open(io.BytesIO(jpeg_bytes))
    exif = img.getexif()
    return len(exif) == 0 and b"exif" not in jpeg_bytes[:100].lower()
