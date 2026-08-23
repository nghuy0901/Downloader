from pathlib import Path

from app.library import Library
from app.thumbnails import fetch_thumbnail


class Response:
    def __init__(self, content: bytes, max_chunk: int | None = None) -> None:
        self.content = content
        self.offset = 0
        self.max_chunk = max_chunk

    def __enter__(self) -> "Response":
        return self

    def __exit__(self, *_: object) -> None:
        pass

    def read(self, size: int) -> bytes:
        if self.max_chunk is not None:
            size = min(size, self.max_chunk)
        chunk = self.content[self.offset : self.offset + size]
        self.offset += len(chunk)
        return chunk


def test_fetch_thumbnail_writes_a_bounded_root_relative_jpeg(tmp_path: Path) -> None:
    library = Library(tmp_path)
    library.ensure_structure()
    calls: list[tuple[str, float]] = []

    def opener(url: str, *, timeout: float) -> Response:
        calls.append((url, timeout))
        return Response(b"jpeg bytes")

    result = fetch_thumbnail(
        "https://cdn.example/thumb.jpg",
        library,
        "youtube",
        "abc123",
        timeout=3.0,
        max_bytes=20,
        opener=opener,
    )

    assert result == Path(".downloader/thumbnails/youtube_abc123.jpg")
    assert library.resolve_relative_path(result).read_bytes() == b"jpeg bytes"
    assert calls == [("https://cdn.example/thumb.jpg", 3.0)]


def test_fetch_thumbnail_failure_or_oversize_is_nonfatal(tmp_path: Path) -> None:
    library = Library(tmp_path)
    library.ensure_structure()

    def broken(*_: object, **__: object) -> Response:
        raise TimeoutError("offline")

    assert fetch_thumbnail("https://cdn.example/thumb.jpg", library, "youtube", "abc", opener=broken) is None
    assert fetch_thumbnail("ftp://cdn.example/thumb.jpg", library, "youtube", "abc", opener=broken) is None
    assert (
        fetch_thumbnail(
            "https://cdn.example/thumb.jpg",
            library,
            "youtube",
            "abc",
            max_bytes=4,
            opener=lambda *_args, **_kwargs: Response(b"too large"),
        )
        is None
    )
    assert list(library.thumbnails_dir.iterdir()) == []


def test_fetch_thumbnail_reads_chunked_responses_until_eof(tmp_path: Path) -> None:
    library = Library(tmp_path)
    library.ensure_structure()

    result = fetch_thumbnail(
        "https://cdn.example/thumb.jpg",
        library,
        "youtube",
        "abc",
        max_bytes=20,
        opener=lambda *_args, **_kwargs: Response(b"complete jpeg", max_chunk=2),
    )

    assert result is not None
    assert library.resolve_relative_path(result).read_bytes() == b"complete jpeg"


def test_fetch_thumbnail_stops_a_drip_response_at_the_overall_deadline(tmp_path: Path) -> None:
    library = Library(tmp_path)
    library.ensure_structure()

    class Clock:
        now = 0.0

        def __call__(self) -> float:
            return self.now

    clock = Clock()

    class DripResponse(Response):
        read_calls = 0
        read1_calls = 0

        def read(self, size: int) -> bytes:
            self.read_calls += 1
            return b"x"

        def read1(self, size: int) -> bytes:
            self.read1_calls += 1
            clock.now += 0.6
            return b"x"

    response = DripResponse(b"")

    result = fetch_thumbnail(
        "https://cdn.example/thumb.jpg",
        library,
        "youtube",
        "abc",
        timeout=1.0,
        opener=lambda *_args, **_kwargs: response,
        clock=clock,
    )

    assert result is None
    assert response.read_calls == 0
    assert response.read1_calls == 2
    assert list(library.thumbnails_dir.iterdir()) == []
