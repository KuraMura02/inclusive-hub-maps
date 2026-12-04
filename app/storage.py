"""Safe photo storage.

- Photos are stored as re-encoded, EXIF-stripped JPEGs under a private directory.
- Filenames are random UUIDs (no user-controlled path components) -> no traversal.
- Originals are never stored; nothing is served publicly from this directory.
- Path is recorded internally for audit; it is not exposed as a URL.
"""

from __future__ import annotations

import hashlib
import os
import uuid
from dataclasses import dataclass
from pathlib import Path


@dataclass
class StoredImage:
    sha256: str
    stored_path: str | None


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def store_processed_jpeg(jpeg_bytes: bytes, *, storage_dir: str, enabled: bool) -> StoredImage:
    digest = sha256_bytes(jpeg_bytes)
    if not enabled:
        return StoredImage(sha256=digest, stored_path=None)
    root = Path(storage_dir).resolve()
    root.mkdir(parents=True, exist_ok=True)
    name = f"{uuid.uuid4().hex}.jpg"
    path = (root / name).resolve()
    # Defensive: ensure we never escape the storage root.
    if not str(path).startswith(str(root) + os.sep) and path != root:
        raise ValueError("Refusing to write outside storage directory.")
    path.write_bytes(jpeg_bytes)
    return StoredImage(sha256=digest, stored_path=str(path))
