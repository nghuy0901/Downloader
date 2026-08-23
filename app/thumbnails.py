"""Best-effort bounded thumbnail downloads from extractor-provided URLs."""

import os
from pathlib import Path
import re
import tempfile
import time
from collections.abc import Callable
from typing import Any
from urllib.parse import urlsplit
from urllib.request import urlopen

from app.library import Library


def fetch_thumbnail(
    url: str | None,
    library: Library,
    platform: str,
    video_id: str,
    *,
    timeout: float = 10.0,
    max_bytes: int = 5 * 1024 * 1024,
    opener: Any = urlopen,
    clock: Callable[[], float] = time.monotonic,
) -> Path | None:
    """Store one JPEG-named thumbnail, returning None for every remote failure."""
    if (
        not url
        or timeout <= 0
        or max_bytes < 0
        or urlsplit(url).scheme.lower() not in {"http", "https"}
    ):
        return None
    name = f"{_component(platform)}_{_component(video_id)}.jpg"
    destination = library.thumbnails_dir / name
    temporary: Path | None = None
    try:
        deadline = clock() + timeout
        with opener(url, timeout=timeout) as response:
            chunks: list[bytes] = []
            remaining = max_bytes + 1
            reader = getattr(response, "read1", response.read)
            while remaining:
                time_left = deadline - clock()
                if time_left <= 0:
                    return None
                _set_read_timeout(response, time_left)
                chunk = reader(min(64 * 1024, remaining))
                if clock() >= deadline:
                    return None
                if not chunk:
                    break
                chunks.append(chunk)
                remaining -= len(chunk)
            content = b"".join(chunks)
        if len(content) > max_bytes:
            return None
        with tempfile.NamedTemporaryFile(dir=library.thumbnails_dir, delete=False) as file:
            temporary = Path(file.name)
            file.write(content)
            file.flush()
            os.fsync(file.fileno())
        os.replace(temporary, destination)
        return destination.relative_to(library.root)
    except Exception:
        if temporary is not None:
            try:
                temporary.unlink()
            except FileNotFoundError:
                pass
        return None


def _component(value: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]", "_", value)[:100] or "video"


def _set_read_timeout(response: Any, timeout: float) -> None:
    """Tighten urllib's socket timeout to the remaining overall deadline."""
    candidates = (
        getattr(getattr(getattr(response, "fp", None), "raw", None), "_sock", None),
        getattr(getattr(response, "fp", None), "raw", None),
        getattr(response, "fp", None),
    )
    for candidate in candidates:
        setter = getattr(candidate, "settimeout", None)
        if setter is not None:
            setter(max(timeout, 0.001))
            return
