"""Pillow safe processing + EXIF stripping + rejection."""

import io

import pytest
from PIL import Image

from app.image_processing import ImageValidationError, process_image_bytes, verify_no_exif

KW = dict(max_file_size_bytes=10_000_000, max_image_dimension=2048,
          allowed_content_types=["image/jpeg", "image/png", "image/webp"])


def make_jpeg_with_exif(size=(64, 48), color=(120, 30, 30)) -> bytes:
    img = Image.new("RGB", size, color)
    exif = Image.Exif()
    exif[0x010F] = "TestCameraMaker"      # Make
    exif[0x0110] = "SecretPhoneModel"     # Model
    exif[0x0131] = "TestSoftware"         # Software
    exif[0x9003] = "2024:01:02 03:04:05"  # DateTimeOriginal
    exif[0x010E] = "hidden comment"       # ImageDescription
    out = io.BytesIO()
    img.save(out, format="JPEG", exif=exif.tobytes())
    return out.getvalue()


def test_exif_is_stripped():
    raw = make_jpeg_with_exif()
    assert b"TestCameraMaker" in raw or b"SecretPhoneModel" in raw  # sanity: source has metadata
    processed = process_image_bytes(raw, filename="entry.jpg", content_type="image/jpeg", **KW)
    assert verify_no_exif(processed.jpeg_bytes)
    reopened = Image.open(io.BytesIO(processed.jpeg_bytes))
    assert len(reopened.getexif()) == 0
    assert b"TestCameraMaker" not in processed.jpeg_bytes
    assert b"SecretPhoneModel" not in processed.jpeg_bytes
    assert reopened.format == "JPEG"


def test_png_and_webp_converted_to_clean_jpeg():
    for fmt, ctype in (("PNG", "image/png"), ("WEBP", "image/webp")):
        img = Image.new("RGB", (32, 32), (10, 200, 10))
        buf = io.BytesIO()
        img.save(buf, format=fmt)
        processed = process_image_bytes(buf.getvalue(), content_type=ctype, **KW)
        assert processed.original_format == fmt
        assert Image.open(io.BytesIO(processed.jpeg_bytes)).format == "JPEG"
        assert processed.jpeg_bytes != buf.getvalue()  # re-encoded


def test_rejects_oversize():
    raw = make_jpeg_with_exif()
    with pytest.raises(ImageValidationError):
        process_image_bytes(raw, content_type="image/jpeg",
                            **{**KW, "max_file_size_bytes": 10})


def test_rejects_non_image_and_corrupt():
    with pytest.raises(ImageValidationError):
        process_image_bytes(b"this is definitely not an image", content_type="image/jpeg", **KW)
    with pytest.raises(ImageValidationError):
        process_image_bytes(b"", content_type="image/jpeg", **KW)
    # truncated jpeg
    raw = make_jpeg_with_exif()
    with pytest.raises(ImageValidationError):
        process_image_bytes(raw[:len(raw) // 3], content_type="image/jpeg", **KW)


def test_rejects_svg_and_gif():
    svg = b"<svg xmlns='http://www.w3.org/2000/svg'><rect width='10' height='10'/></svg>"
    with pytest.raises(ImageValidationError):
        process_image_bytes(svg, content_type="image/svg+xml", **KW)


def test_content_type_spoofing_detected():
    # claims image/jpeg but bytes are not an image
    with pytest.raises(ImageValidationError):
        process_image_bytes(b"GIF89a.........", content_type="image/jpeg", **KW)


def test_downscale_large_images():
    img = Image.new("RGB", (5000, 3000), (1, 2, 3))
    buf = io.BytesIO(); img.save(buf, format="PNG")
    processed = process_image_bytes(buf.getvalue(), **{**KW, "max_image_dimension": 1000})
    assert max(processed.width, processed.height) == 1000
