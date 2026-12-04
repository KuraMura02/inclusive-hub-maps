"""Cheap photo quality heuristics. They cannot tell whether the subject is right,
only that the picture is too small, dark, washed out or soft to judge details."""

from __future__ import annotations

import io

from PIL import Image, ImageFilter, ImageStat

MIN_SIDE_PX = 400
DARK_MEAN = 40
BRIGHT_MEAN = 225
MIN_EDGE_VARIANCE = 40.0


def assess_quality(jpeg_bytes: bytes) -> list[str]:
    """Returns human-readable problems (empty list = no obvious problem)."""
    img = Image.open(io.BytesIO(jpeg_bytes)).convert("L")
    issues = []
    if min(img.size) < MIN_SIDE_PX:
        issues.append(f"низкое разрешение ({img.width}×{img.height})")
    img.thumbnail((512, 512))
    mean = ImageStat.Stat(img).mean[0]
    if mean < DARK_MEAN:
        issues.append("слишком тёмный снимок")
    elif mean > BRIGHT_MEAN:
        issues.append("пересвеченный снимок")
    edges = img.filter(ImageFilter.FIND_EDGES)
    if edges.width > 4 and edges.height > 4:
        edges = edges.crop((2, 2, edges.width - 2, edges.height - 2))
    if ImageStat.Stat(edges).var[0] < MIN_EDGE_VARIANCE:
        issues.append("размытый или малодетальный снимок")
    return issues
