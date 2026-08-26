import json
from pathlib import Path
import shutil
import subprocess

import pytest

from app.media import (
    FRAME_CAPS,
    Framing,
    MediaProcessingError,
    MediaProbe,
    crop_box,
    fit_canvas,
    frame_cap,
    normalize_media,
    probe_media,
    render_media,
)


def probe_json(
    *,
    codec: str,
    width: int,
    height: int,
    audio: str | None,
    container: str,
    pixel_format: str = "yuv420p",
    bit_depth: int = 8,
) -> str:
    streams: list[dict[str, object]] = [
        {
            "codec_type": "video",
            "codec_name": codec,
            "width": width,
            "height": height,
            "pix_fmt": pixel_format,
            "bits_per_raw_sample": str(bit_depth),
        }
    ]
    if audio:
        streams.append({"codec_type": "audio", "codec_name": audio})
    return json.dumps({"format": {"format_name": container}, "streams": streams})


def rotated_source(
    tmp_path: Path,
    *,
    width: int,
    height: int,
    rotation: int,
) -> Path:
    base = tmp_path / f"base-{rotation}.mp4"
    source = tmp_path / f"rotated-{rotation}.mp4"
    subprocess.run(
        [
            "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
            "-f", "lavfi", "-i", f"testsrc=size={width}x{height}:rate=5:duration=0.4",
            "-f", "lavfi", "-i", "sine=frequency=1000:duration=0.4",
            "-map", "0:v:0", "-map", "1:a:0",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(base),
        ],
        check=True,
        timeout=30,
    )
    decoded_video = subprocess.run(
        [
            "ffprobe", "-v", "error", "-select_streams", "v:0",
            "-show_entries", "stream=codec_type", "-of", "csv=p=0", str(base),
        ],
        capture_output=True,
        text=True,
        check=True,
        timeout=30,
    )
    assert decoded_video.stdout.strip() == "video"
    ffmpeg_help = subprocess.run(
        ["ffmpeg", "-hide_banner", "-h", "full"],
        capture_output=True,
        text=True,
        check=True,
        timeout=30,
    )
    remux_args = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y"]
    if "-display_rotation" in ffmpeg_help.stdout + ffmpeg_help.stderr:
        remux_args.extend(["-display_rotation:v:0", str(rotation), "-i", str(base), "-c", "copy"])
    else:
        remux_args.extend(
            ["-i", str(base), "-c", "copy", "-metadata:s:v:0", f"rotate={rotation}"]
        )
    subprocess.run([*remux_args, str(source)], check=True, timeout=30)
    return source


def make_test_video(path: Path, *, size: tuple[int, int] = (600, 400)) -> Path:
    width, height = size
    subprocess.run(
        [
            "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
            "-f", "lavfi", "-i", (
                f"color=c=red:size={width // 2}x{height}:rate=5:duration=0.3[left];"
                f"color=c=blue:size={width - width // 2}x{height}:rate=5:duration=0.3[right];"
                "[left][right]hstack=inputs=2"
            ),
            "-f", "lavfi", "-i", "sine=frequency=1000:duration=0.3",
            "-map", "0:v:0", "-map", "1:a:0", "-c:v", "ffv1",
            "-c:a", "pcm_s16le", "-shortest", str(path),
        ],
        check=True,
        timeout=30,
    )
    return path


def make_pattern_video(path: Path) -> Path:
    subprocess.run(
        [
            "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
            "-f", "lavfi", "-i", (
                "color=c=red:size=400x300:rate=5:duration=0.4[top_left];"
                "color=c=green:size=800x300:rate=5:duration=0.4[top_right];"
                "color=c=blue:size=700x500:rate=5:duration=0.4[bottom_left];"
                "color=c=yellow:size=500x500:rate=5:duration=0.4[bottom_right];"
                "[top_left][top_right]hstack=inputs=2[top];"
                "[bottom_left][bottom_right]hstack=inputs=2[bottom];"
                "[top][bottom]vstack=inputs=2"
            ),
            "-f", "lavfi", "-i", "sine=frequency=1000:duration=0.4",
            "-map", "0:v:0", "-map", "1:a:0", "-c:v", "ffv1",
            "-c:a", "pcm_s16le", "-shortest", str(path),
        ],
        check=True,
        timeout=30,
    )
    return path


def timed_runner(
    args: list[str],
    **kwargs: object,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(args, timeout=30, **kwargs)  # type: ignore[arg-type]


def first_rgb_frame(
    path: Path,
    *,
    width: int,
    height: int,
    video_filter: str | None = None,
) -> bytes:
    args = [
        "ffmpeg", "-hide_banner", "-loglevel", "error", "-i", str(path),
        "-map", "0:v:0", "-frames:v", "1",
    ]
    if video_filter:
        args.extend(["-vf", video_filter])
    args.extend(["-f", "rawvideo", "-pix_fmt", "rgb24", "pipe:1"])
    completed = subprocess.run(
        args,
        capture_output=True,
        check=True,
        timeout=30,
    )
    assert len(completed.stdout) == width * height * 3
    return completed.stdout


def crop_rgb_frame(
    frame: bytes,
    *,
    frame_width: int,
    left: int,
    top: int,
    width: int,
    height: int,
) -> bytes:
    stride = frame_width * 3
    return b"".join(
        frame[(top + row) * stride + left * 3:(top + row) * stride + (left + width) * 3]
        for row in range(height)
    )


def mean_absolute_error(left: bytes, right: bytes) -> float:
    assert len(left) == len(right)
    return sum(abs(a - b) for a, b in zip(left, right, strict=True)) / len(left)


@pytest.fixture(scope="module")
def real_ffmpeg_source(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return make_test_video(tmp_path_factory.mktemp("real-ffmpeg") / "source.mkv")


@pytest.fixture(scope="module")
def patterned_ffmpeg_source(tmp_path_factory: pytest.TempPathFactory) -> Path:
    source = make_pattern_video(tmp_path_factory.mktemp("patterned-ffmpeg") / "source.mkv")
    first_rgb_frame(source, width=1200, height=800)
    return source


@pytest.mark.parametrize(
    ("ratio", "expected"),
    [
        ("16:9", (1920, 1080)),
        ("4:3", (1440, 1080)),
        ("4:5", (1080, 1350)),
        ("3:4", (1080, 1440)),
        ("2:3", (1080, 1620)),
        ("1:1", (1080, 1080)),
        ("9:16", (1080, 1920)),
    ],
)
def test_frame_cap_returns_all_supported_caps(ratio: str, expected: tuple[int, int]) -> None:
    assert FRAME_CAPS[ratio] == expected
    assert frame_cap(ratio) == expected


def test_framing_validates_original_and_framed_modes() -> None:
    Framing().validate()
    Framing(ratio="16:9", mode="fit").validate()
    Framing(ratio="4:3", mode="fit").validate()
    Framing(ratio="3:4", mode="crop", focus_x=0.0, focus_y=1.0).validate()
    Framing(ratio="9:16", mode="crop", focus_x=0.0, focus_y=1.0).validate()


@pytest.mark.parametrize(
    "framing",
    [
        Framing(ratio="3:2", mode="fit"),
        Framing(ratio="original", mode="fit"),
        Framing(ratio="1:1"),
        Framing(ratio="1:1", mode="stretch"),
        Framing(ratio="1:1", mode="crop", focus_x=float("nan")),
        Framing(ratio="1:1", mode="crop", focus_x=float("inf")),
        Framing(ratio="1:1", mode="crop", focus_y=float("-inf")),
        Framing(ratio="1:1", mode="crop", focus_x=-0.01),
        Framing(ratio="1:1", mode="crop", focus_y=1.01),
    ],
)
def test_framing_rejects_invalid_ratio_mode_and_focus(framing: Framing) -> None:
    with pytest.raises(ValueError):
        framing.validate()


@pytest.mark.parametrize(
    ("width", "height", "ratio", "expected"),
    [
        (1920, 1080, "1:1", (1080, 1080)),
        (1080, 1920, "16:9", (1920, 1080)),
        (800, 600, "4:3", (800, 600)),
        (600, 800, "3:4", (600, 800)),
        (320, 240, "9:16", (306, 544)),
        (1080, 1350, "4:5", (1080, 1350)),
    ],
)
def test_fit_canvas_is_exact_even_capped_and_does_not_upscale(
    width: int, height: int, ratio: str, expected: tuple[int, int]
) -> None:
    canvas_width, canvas_height = fit_canvas(width, height, ratio)
    ratio_width, ratio_height = map(int, ratio.split(":"))

    assert (canvas_width, canvas_height) == expected
    assert canvas_width * ratio_height == canvas_height * ratio_width
    assert canvas_width % 2 == canvas_height % 2 == 0
    assert canvas_width <= frame_cap(ratio)[0]
    assert canvas_height <= frame_cap(ratio)[1]
    assert min(canvas_width / width, canvas_height / height) <= 1.0


@pytest.mark.parametrize(
    ("width", "height", "ratio"),
    [(0, 100, "1:1"), (100, -1, "1:1"), (100, 100, "3:2"), (1, 1, "1:1")],
)
def test_fit_canvas_rejects_invalid_or_impossible_dimensions(
    width: int, height: int, ratio: str
) -> None:
    with pytest.raises(MediaProcessingError):
        fit_canvas(width, height, ratio)


@pytest.mark.parametrize(("focus", "expected_x"), [(0.0, 0), (0.5, 500), (1.0, 1000)])
def test_crop_box_moves_horizontally_for_a_wide_source(
    focus: float, expected_x: int
) -> None:
    assert crop_box(2000, 1000, "1:1", focus, 0.9) == (expected_x, 0, 1000, 1000)


@pytest.mark.parametrize(("focus", "expected_y"), [(0.0, 0), (0.5, 500), (1.0, 1000)])
def test_crop_box_moves_vertically_for_a_tall_source(
    focus: float, expected_y: int
) -> None:
    assert crop_box(1000, 2000, "1:1", 0.9, focus) == (0, expected_y, 1000, 1000)


def test_crop_box_preserves_an_exact_ratio_and_even_bounded_dimensions() -> None:
    x, y, width, height = crop_box(1080, 1350, "4:5", 0.0, 1.0)

    assert (x, y, width, height) == (0, 0, 1080, 1350)
    assert width % 2 == height % 2 == 0
    assert 0 <= x <= 1080 - width
    assert 0 <= y <= 1350 - height


def test_crop_box_ignores_focus_on_the_non_overflow_axis() -> None:
    wide_top = crop_box(2001, 1001, "1:1", 0.5, 0.0)
    wide_bottom = crop_box(2001, 1001, "1:1", 0.5, 1.0)
    tall_left = crop_box(1001, 2001, "1:1", 0.0, 0.5)
    tall_right = crop_box(1001, 2001, "1:1", 1.0, 0.5)

    assert wide_top == wide_bottom
    assert tall_left == tall_right


@pytest.mark.parametrize(
    ("width", "height", "ratio", "focus_x", "focus_y"),
    [
        (0, 100, "1:1", 0.5, 0.5),
        (100, 100, "3:2", 0.5, 0.5),
        (100, 100, "1:1", float("nan"), 0.5),
        (100, 100, "1:1", 0.5, 1.1),
    ],
)
def test_crop_box_rejects_invalid_dimensions_ratio_and_focus(
    width: int, height: int, ratio: str, focus_x: float, focus_y: float
) -> None:
    with pytest.raises(MediaProcessingError):
        crop_box(width, height, ratio, focus_x, focus_y)


def test_probe_media_uses_argument_list_and_parses_video_and_audio(tmp_path: Path) -> None:
    source = tmp_path / "source.mkv"
    source.write_bytes(b"media")
    calls: list[list[str]] = []

    def runner(args: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        calls.append(args)
        assert kwargs == {"capture_output": True, "text": True, "check": True}
        return subprocess.CompletedProcess(
            args, 0, probe_json(codec="vp9", width=1080, height=1920, audio="opus", container="matroska"), ""
        )

    result = probe_media(source, ffprobe="custom-ffprobe", runner=runner)

    assert result == MediaProbe(
        container="matroska",
        video_codec="vp9",
        width=1080,
        height=1920,
        has_audio=True,
        audio_codec="opus",
        pixel_format="yuv420p",
        bit_depth=8,
    )
    assert calls[0][0] == "custom-ffprobe"
    assert calls[0][-1] == str(source)


def test_probe_media_falls_back_to_tag_only_rotation(tmp_path: Path) -> None:
    source = tmp_path / "tag-rotated.mp4"
    source.write_bytes(b"media")
    payload = json.loads(
        probe_json(
            codec="h264", width=96, height=64, audio="aac",
            container="mov,mp4,m4a,3gp,3g2,mj2",
        )
    )
    payload["streams"][0]["tags"] = {"rotate": "-90"}

    def runner(args: list[str], **_: object) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(args, 0, json.dumps(payload), "")

    result = probe_media(source, runner=runner)

    assert (result.width, result.height) == (64, 96)
    assert result.rotation == 270


def test_normalize_media_transcodes_to_bounded_h264_aac_mp4(tmp_path: Path) -> None:
    source = tmp_path / "source.mkv"
    output = tmp_path / "normalized.mp4"
    source.write_bytes(b"source")
    calls: list[list[str]] = []
    probes = iter(
        [
            probe_json(codec="vp9", width=1200, height=2000, audio="opus", container="matroska"),
            probe_json(codec="h264", width=1080, height=1800, audio="aac", container="mov,mp4,m4a,3gp,3g2,mj2"),
        ]
    )

    def runner(args: list[str], **_: object) -> subprocess.CompletedProcess[str]:
        calls.append(args)
        if args[0] == "ffprobe":
            return subprocess.CompletedProcess(args, 0, next(probes), "")
        output.write_bytes(b"normalized")
        return subprocess.CompletedProcess(args, 0, "", "")

    result = normalize_media(source, output, runner=runner)

    ffmpeg_args = next(args for args in calls if args[0] == "ffmpeg")
    assert result.path == output
    assert result.probe.video_codec == "h264"
    assert result.probe.audio_codec == "aac"
    assert "libx264" in ffmpeg_args
    assert "aac" in ffmpeg_args
    assert ffmpeg_args[ffmpeg_args.index("-vf") + 1] == "scale=1080:1800"
    assert "+faststart" in ffmpeg_args


def test_normalize_media_rejects_source_without_audio(tmp_path: Path) -> None:
    source = tmp_path / "source.mp4"
    output = tmp_path / "normalized.mp4"
    source.write_bytes(b"source")
    calls: list[list[str]] = []
    compatible = probe_json(codec="h264", width=1280, height=720, audio=None, container="mov,mp4,m4a,3gp,3g2,mj2")

    def runner(args: list[str], **_: object) -> subprocess.CompletedProcess[str]:
        calls.append(args)
        if args[0] == "ffprobe":
            return subprocess.CompletedProcess(args, 0, compatible, "")
        output.write_bytes(b"normalized")
        return subprocess.CompletedProcess(args, 0, "", "")

    with pytest.raises(MediaProcessingError, match="audio"):
        normalize_media(source, output, runner=runner)

    assert [args[0] for args in calls] == ["ffprobe"]
    assert not output.exists()


def test_normalize_media_rejects_successful_ffmpeg_output_without_audio(tmp_path: Path) -> None:
    source = tmp_path / "source.mp4"
    output = tmp_path / "normalized.mp4"
    source.write_bytes(b"source")
    calls: list[list[str]] = []
    probes = iter(
        [
            probe_json(codec="h264", width=1280, height=720, audio="aac", container="mov,mp4,m4a,3gp,3g2,mj2"),
            probe_json(codec="h264", width=1280, height=720, audio=None, container="mov,mp4,m4a,3gp,3g2,mj2"),
        ]
    )

    def runner(args: list[str], **_: object) -> subprocess.CompletedProcess[str]:
        calls.append(args)
        if args[0] == "ffprobe":
            return subprocess.CompletedProcess(args, 0, next(probes), "")
        output.write_bytes(b"silent")
        return subprocess.CompletedProcess(args, 0, "", "")

    with pytest.raises(MediaProcessingError, match="compatibility rules"):
        normalize_media(source, output, runner=runner)

    assert any(args[0] == "ffmpeg" for args in calls)
    assert output.read_bytes() == b"silent"


def test_normalize_media_copies_h264_yuvj420p_as_browser_compatible(tmp_path: Path) -> None:
    source = tmp_path / "source.mp4"
    output = tmp_path / "normalized.mp4"
    source.write_bytes(b"source")
    compatible = probe_json(
        codec="h264", width=720, height=1280, audio="aac",
        container="mov,mp4,m4a,3gp,3g2,mj2", pixel_format="yuvj420p",
        bit_depth=8,
    )
    calls: list[list[str]] = []

    def runner(args: list[str], **_: object) -> subprocess.CompletedProcess[str]:
        calls.append(args)
        if args[0] == "ffprobe":
            return subprocess.CompletedProcess(args, 0, compatible, "")
        output.write_bytes(b"normalized")
        return subprocess.CompletedProcess(args, 0, "", "")

    result = normalize_media(source, output, runner=runner)

    ffmpeg_args = next(args for args in calls if args[0] == "ffmpeg")
    assert ffmpeg_args[ffmpeg_args.index("-c:v") + 1] == "copy"
    assert result.probe.pixel_format == "yuvj420p"
    assert result.probe.bit_depth == 8


@pytest.mark.parametrize(
    ("pixel_format", "bit_depth"),
    [("yuv444p", 8), ("yuv420p10le", 10)],
)
def test_normalize_media_transcodes_h264_with_incompatible_pixel_layout(
    tmp_path: Path, pixel_format: str, bit_depth: int
) -> None:
    source = tmp_path / "source.mp4"
    output = tmp_path / "normalized.mp4"
    source.write_bytes(b"source")
    probes = iter(
        [
            probe_json(
                codec="h264", width=1280, height=720, audio="aac",
                container="mov,mp4,m4a,3gp,3g2,mj2", pixel_format=pixel_format,
                bit_depth=bit_depth,
            ),
            probe_json(
                codec="h264", width=1280, height=720, audio="aac",
                container="mov,mp4,m4a,3gp,3g2,mj2",
            ),
        ]
    )
    calls: list[list[str]] = []

    def runner(args: list[str], **_: object) -> subprocess.CompletedProcess[str]:
        calls.append(args)
        if args[0] == "ffprobe":
            return subprocess.CompletedProcess(args, 0, next(probes), "")
        output.write_bytes(b"normalized")
        return subprocess.CompletedProcess(args, 0, "", "")

    result = normalize_media(source, output, runner=runner)

    ffmpeg_args = next(args for args in calls if args[0] == "ffmpeg")
    assert ffmpeg_args[ffmpeg_args.index("-c:v") + 1] == "libx264"
    assert ffmpeg_args[ffmpeg_args.index("-pix_fmt") + 1] == "yuv420p"
    assert result.probe.pixel_format == "yuv420p"
    assert result.probe.bit_depth == 8


def test_normalize_media_wraps_ffmpeg_failure_without_shell_text(tmp_path: Path) -> None:
    source = tmp_path / "source.mkv"
    source.write_bytes(b"source")
    source_probe = probe_json(codec="vp9", width=640, height=360, audio="opus", container="matroska")

    def runner(args: list[str], **_: object) -> subprocess.CompletedProcess[str]:
        if args[0] == "ffprobe":
            return subprocess.CompletedProcess(args, 0, source_probe, "")
        raise subprocess.CalledProcessError(1, args, stderr="secret diagnostic")

    with pytest.raises(MediaProcessingError, match="FFmpeg could not normalize") as error:
        normalize_media(source, tmp_path / "output.mp4", runner=runner)

    assert isinstance(error.value.cause, subprocess.CalledProcessError)
    assert "secret diagnostic" not in str(error.value)


def test_render_media_builds_fit_filter_graph_and_maps_filtered_video(tmp_path: Path) -> None:
    source = tmp_path / "source.mp4"
    output = tmp_path / "fit.mp4"
    source.write_bytes(b"source")
    calls: list[list[str]] = []
    probes = iter(
        [
            probe_json(
                codec="h264", width=1920, height=1080, audio="aac",
                container="mov,mp4,m4a,3gp,3g2,mj2",
            ),
            probe_json(
                codec="h264", width=1080, height=1080, audio="aac",
                container="mov,mp4,m4a,3gp,3g2,mj2",
            ),
        ]
    )

    def runner(args: list[str], **_: object) -> subprocess.CompletedProcess[str]:
        calls.append(args)
        if args[0] == "ffprobe":
            return subprocess.CompletedProcess(args, 0, next(probes), "")
        output.write_bytes(b"fit")
        return subprocess.CompletedProcess(args, 0, "", "")

    result = render_media(source, output, Framing(ratio="1:1", mode="fit"), runner=runner)

    args = next(call for call in calls if call[0] == "ffmpeg")
    graph = args[args.index("-filter_complex") + 1]
    assert result.probe.width == result.probe.height == 1080
    assert "split=2" in graph
    assert "scale=1080:1080:force_original_aspect_ratio=increase" in graph
    assert "crop=1080:1080" in graph
    assert (
        "boxblur=luma_radius=min(20\\,(min(w\\,h)-1)/2):luma_power=10:"
        "chroma_radius=min(20\\,(min(cw\\,ch)-1)/2):chroma_power=10"
    ) in graph
    assert "eq=brightness=-0.08" in graph
    assert "scale=1080:1080:force_original_aspect_ratio=decrease" in graph
    assert "overlay=(W-w)/2:(H-h)/2" in graph
    assert graph.endswith("format=yuv420p[v]")
    assert args[args.index("-map") + 1] == "[v]"
    assert "0:v:0" not in args
    assert "0:a:0" in args
    assert args[args.index("-c:v") + 1] == "libx264"
    assert args[args.index("-c:a") + 1] == "copy"
    assert args[args.index("-pix_fmt") + 1] == "yuv420p"
    assert "+faststart" in args


def test_render_media_builds_focused_crop_filter_and_maps_source_video(tmp_path: Path) -> None:
    source = tmp_path / "source.mkv"
    output = tmp_path / "crop.mp4"
    source.write_bytes(b"source")
    calls: list[list[str]] = []
    probes = iter(
        [
            probe_json(codec="vp9", width=2000, height=1000, audio="opus", container="matroska"),
            probe_json(
                codec="h264", width=1000, height=1000, audio="aac",
                container="mov,mp4,m4a,3gp,3g2,mj2",
            ),
        ]
    )

    def runner(args: list[str], **_: object) -> subprocess.CompletedProcess[str]:
        calls.append(args)
        if args[0] == "ffprobe":
            return subprocess.CompletedProcess(args, 0, next(probes), "")
        output.write_bytes(b"crop")
        return subprocess.CompletedProcess(args, 0, "", "")

    result = render_media(
        source,
        output,
        Framing(ratio="1:1", mode="crop", focus_x=1.0, focus_y=0.0),
        runner=runner,
    )

    args = next(call for call in calls if call[0] == "ffmpeg")
    assert (result.probe.width, result.probe.height) == (1000, 1000)
    assert args[args.index("-vf") + 1] == (
        "crop=1000:1000:1000:0,scale=1000:1000,format=yuv420p"
    )
    first_map = args.index("-map")
    assert args[first_map + 1] == "0:v:0"
    assert args[first_map + 3] == "0:a:0"
    assert args[args.index("-c:v") + 1] == "libx264"
    assert args[args.index("-c:a") + 1] == "aac"
    assert args[args.index("-pix_fmt") + 1] == "yuv420p"
    assert "+faststart" in args


def test_render_media_original_keeps_compatible_fast_path(tmp_path: Path) -> None:
    source = tmp_path / "source.mp4"
    output = tmp_path / "original.mp4"
    source.write_bytes(b"source")
    compatible = probe_json(
        codec="h264", width=1280, height=720, audio="aac",
        container="mov,mp4,m4a,3gp,3g2,mj2",
    )
    calls: list[list[str]] = []

    def runner(args: list[str], **_: object) -> subprocess.CompletedProcess[str]:
        calls.append(args)
        if args[0] == "ffprobe":
            return subprocess.CompletedProcess(args, 0, compatible, "")
        output.write_bytes(b"original")
        return subprocess.CompletedProcess(args, 0, "", "")

    render_media(source, output, runner=runner)

    args = next(call for call in calls if call[0] == "ffmpeg")
    assert args[args.index("-map") + 1] == "0:v:0"
    assert args[args.index("-c:v") + 1] == "copy"
    assert args[args.index("-c:a") + 1] == "copy"
    assert "-vf" not in args
    assert "-filter_complex" not in args
    assert "+faststart" in args


@pytest.mark.parametrize("wrong_dimensions", [(1000, 1000), (1080, 1078)])
def test_render_media_rejects_framed_output_with_wrong_dimensions_or_ratio(
    tmp_path: Path, wrong_dimensions: tuple[int, int]
) -> None:
    source = tmp_path / "source.mp4"
    output = tmp_path / "fit.mp4"
    source.write_bytes(b"source")
    probes = iter(
        [
            probe_json(
                codec="h264", width=1920, height=1080, audio="aac",
                container="mov,mp4,m4a,3gp,3g2,mj2",
            ),
            probe_json(
                codec="h264", width=wrong_dimensions[0], height=wrong_dimensions[1], audio="aac",
                container="mov,mp4,m4a,3gp,3g2,mj2",
            ),
        ]
    )

    def runner(args: list[str], **_: object) -> subprocess.CompletedProcess[str]:
        if args[0] == "ffprobe":
            return subprocess.CompletedProcess(args, 0, next(probes), "")
        output.write_bytes(b"wrong")
        return subprocess.CompletedProcess(args, 0, "", "")

    with pytest.raises(MediaProcessingError, match="compatibility rules"):
        render_media(source, output, Framing(ratio="1:1", mode="fit"), runner=runner)


@pytest.mark.skipif(not shutil.which("ffmpeg") or not shutil.which("ffprobe"), reason="FFmpeg tools are absent")
@pytest.mark.parametrize(
    ("rotation", "coded_size", "framing", "expected_size"),
    [
        (90, (96, 64), Framing(ratio="16:9", mode="crop"), (64, 36)),
        (270, (192, 128), Framing(ratio="4:5", mode="fit"), (152, 190)),
    ],
)
def test_real_ffmpeg_frames_rotated_video_in_display_orientation(
    tmp_path: Path,
    rotation: int,
    coded_size: tuple[int, int],
    framing: Framing,
    expected_size: tuple[int, int],
) -> None:
    source = rotated_source(
        tmp_path,
        width=coded_size[0],
        height=coded_size[1],
        rotation=rotation,
    )

    source_probe = probe_media(source)
    result = render_media(source, tmp_path / f"framed-{rotation}.mp4", framing)

    assert (source_probe.width, source_probe.height) == (coded_size[1], coded_size[0])
    assert source_probe.rotation == rotation
    assert (result.probe.width, result.probe.height) == expected_size
    assert result.probe.rotation == 0


@pytest.mark.skipif(not shutil.which("ffmpeg") or not shutil.which("ffprobe"), reason="FFmpeg tools are absent")
@pytest.mark.parametrize(
    ("ratio", "mode", "expected_size"),
    [
        ("16:9", "fit", (704, 396)),
        ("16:9", "crop", (576, 324)),
        ("4:3", "fit", (600, 450)),
        ("4:3", "crop", (528, 396)),
        ("4:5", "fit", (600, 750)),
        ("4:5", "crop", (320, 400)),
        ("3:4", "fit", (600, 800)),
        ("3:4", "crop", (300, 400)),
        ("2:3", "fit", (600, 900)),
        ("2:3", "crop", (264, 396)),
        ("1:1", "fit", (600, 600)),
        ("1:1", "crop", (400, 400)),
        ("9:16", "fit", (594, 1056)),
        ("9:16", "crop", (216, 384)),
    ],
)
def test_real_ffmpeg_renders_bounded_ratio_with_audio(
    tmp_path: Path,
    real_ffmpeg_source: Path,
    ratio: str,
    mode: str,
    expected_size: tuple[int, int],
) -> None:
    output = tmp_path / f"{ratio.replace(':', '-')}-{mode}.mp4"
    result = render_media(
        real_ffmpeg_source,
        output,
        Framing(ratio, mode),
        runner=timed_runner,
    )
    width, height = result.probe.width, result.probe.height
    ratio_width, ratio_height = map(int, ratio.split(":"))
    cap_width, cap_height = frame_cap(ratio)

    assert (width, height) == expected_size
    assert width * ratio_height == height * ratio_width
    assert width > 0 and height > 0
    assert width % 2 == height % 2 == 0
    assert width <= cap_width and height <= cap_height
    if mode == "fit":
        assert expected_size == fit_canvas(600, 400, ratio)
    else:
        _, _, crop_width, crop_height = crop_box(600, 400, ratio, 0.5, 0.5)
        assert expected_size == (crop_width, crop_height)
        main_content_scale = min(width / crop_width, height / crop_height)
        assert main_content_scale <= 1.0
    assert "mp4" in result.probe.container.split(",")
    assert result.probe.video_codec == "h264"
    assert result.probe.pixel_format == "yuv420p"
    assert result.probe.bit_depth == 8
    assert result.probe.has_audio
    assert result.probe.audio_codec == "aac"
    assert result.probe.rotation == 0
    assert result.path == output
    assert output.is_file() and output.stat().st_size > 0


@pytest.mark.skipif(not shutil.which("ffmpeg") or not shutil.which("ffprobe"), reason="FFmpeg tools are absent")
def test_real_ffmpeg_crop_focus_selects_the_expected_colored_side(
    tmp_path: Path,
    real_ffmpeg_source: Path,
) -> None:
    left = render_media(
        real_ffmpeg_source,
        tmp_path / "focus-left.mp4",
        Framing(ratio="1:1", mode="crop", focus_x=0.0),
        runner=timed_runner,
    )
    right = render_media(
        real_ffmpeg_source,
        tmp_path / "focus-right.mp4",
        Framing(ratio="1:1", mode="crop", focus_x=1.0),
        runner=timed_runner,
    )

    left_frame = first_rgb_frame(left.path, width=400, height=400)
    right_frame = first_rgb_frame(right.path, width=400, height=400)
    left_red, left_blue = sum(left_frame[0::3]), sum(left_frame[2::3])
    right_red, right_blue = sum(right_frame[0::3]), sum(right_frame[2::3])

    assert left_red > left_blue * 2
    assert right_blue > right_red * 2


@pytest.mark.skipif(not shutil.which("ffmpeg") or not shutil.which("ffprobe"), reason="FFmpeg tools are absent")
def test_real_ffmpeg_fit_preserves_foreground_geometry(
    tmp_path: Path,
    patterned_ffmpeg_source: Path,
) -> None:
    source_width, source_height = 1200, 800
    canvas_width, canvas_height = 1080, 1350
    scale = min(1.0, canvas_width / source_width, canvas_height / source_height)
    foreground_width = round(source_width * scale)
    foreground_height = round(source_height * scale)
    foreground_width -= foreground_width % 2
    foreground_height -= foreground_height % 2
    left = (canvas_width - foreground_width) // 2
    top = (canvas_height - foreground_height) // 2

    result = render_media(
        patterned_ffmpeg_source,
        tmp_path / "pattern-fit.mp4",
        Framing(ratio="4:5", mode="fit"),
        runner=timed_runner,
    )
    output_frame = first_rgb_frame(
        result.path,
        width=canvas_width,
        height=canvas_height,
    )
    actual_foreground = crop_rgb_frame(
        output_frame,
        frame_width=canvas_width,
        left=left,
        top=top,
        width=foreground_width,
        height=foreground_height,
    )
    expected_foreground = first_rgb_frame(
        patterned_ffmpeg_source,
        width=foreground_width,
        height=foreground_height,
        video_filter=f"scale={foreground_width}:{foreground_height}",
    )
    foreground_mae = mean_absolute_error(actual_foreground, expected_foreground)

    assert (result.probe.width, result.probe.height) == (canvas_width, canvas_height)
    assert (foreground_width, foreground_height) == (1080, 720)
    assert foreground_width * source_height == foreground_height * source_width
    assert foreground_width <= source_width and foreground_height <= source_height
    assert left == 0 and top == 315
    assert top > 0 and top + foreground_height < canvas_height
    # H.264 baseline stays below 1 MAE; stretching this fixture raises it above 15.
    assert foreground_mae < 4.0


@pytest.mark.skipif(not shutil.which("ffmpeg") or not shutil.which("ffprobe"), reason="FFmpeg tools are absent")
@pytest.mark.parametrize(
    ("ratio", "source_size", "expected_size"),
    [
        ("16:9", (32, 18), (32, 18)),
        ("4:3", (8, 6), (8, 6)),
        ("4:5", (8, 10), (8, 10)),
        ("3:4", (6, 8), (6, 8)),
        ("2:3", (4, 6), (4, 6)),
        ("1:1", (2, 2), (2, 2)),
        ("9:16", (18, 32), (18, 32)),
        ("4:5", (66, 98), (72, 90)),
    ],
)
def test_real_ffmpeg_fit_blur_is_safe_for_small_canvas(
    tmp_path: Path,
    ratio: str,
    source_size: tuple[int, int],
    expected_size: tuple[int, int],
) -> None:
    source = tmp_path / f"small-fit-{source_size[0]}x{source_size[1]}.mkv"
    subprocess.run(
        [
            "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
            "-f", "lavfi", "-i", (
                f"color=size={source_size[0]}x{source_size[1]}:rate=1:duration=0.1"
            ),
            "-f", "lavfi", "-i", "sine=frequency=1000:duration=0.1",
            "-c:v", "ffv1", "-c:a", "pcm_s16le", str(source),
        ],
        check=True,
        timeout=30,
    )

    result = render_media(
        source,
        tmp_path / f"small-fit-{source_size[0]}x{source_size[1]}.mp4",
        Framing(ratio=ratio, mode="fit"),
    )

    assert (result.probe.width, result.probe.height) == expected_size
    assert result.probe.video_codec == "h264"
    assert result.probe.pixel_format == "yuv420p"
    assert result.probe.audio_codec == "aac"


@pytest.mark.skipif(not shutil.which("ffmpeg") or not shutil.which("ffprobe"), reason="FFmpeg tools are absent")
def test_real_ffmpeg_normalizes_noncompatible_portrait_source(tmp_path: Path) -> None:
    source = tmp_path / "source.mkv"
    subprocess.run(
        [
            "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
            "-f", "lavfi", "-i", "color=size=1090x1930:rate=1:duration=0.1",
            "-f", "lavfi", "-i", "sine=frequency=1000:duration=0.1",
            "-c:v", "ffv1", "-c:a", "pcm_s16le", str(source),
        ],
        check=True,
        timeout=30,
    )

    result = normalize_media(source, tmp_path / "normalized.mp4")

    assert result.path.suffix == ".mp4"
    assert result.probe.video_codec == "h264"
    assert result.probe.audio_codec == "aac"
    assert result.probe.width <= 1080
    assert result.probe.height <= 1920
    assert result.probe.width < result.probe.height
    assert abs(result.probe.width / result.probe.height - 1090 / 1930) < 0.01


@pytest.mark.skipif(not shutil.which("ffmpeg") or not shutil.which("ffprobe"), reason="FFmpeg tools are absent")
def test_real_ffmpeg_does_not_upscale_a_small_incompatible_source(tmp_path: Path) -> None:
    source = tmp_path / "small.mkv"
    subprocess.run(
        [
            "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
            "-f", "lavfi", "-i", "color=size=64x96:rate=1:duration=0.1",
            "-f", "lavfi", "-i", "sine=frequency=1000:duration=0.1",
            "-c:v", "ffv1", "-c:a", "pcm_s16le", str(source),
        ],
        check=True,
        timeout=30,
    )

    result = normalize_media(source, tmp_path / "normalized.mp4")

    assert (result.probe.width, result.probe.height) == (64, 96)


@pytest.mark.skipif(not shutil.which("ffmpeg") or not shutil.which("ffprobe"), reason="FFmpeg tools are absent")
def test_real_ffmpeg_transcodes_h264_yuv444p_to_browser_compatible_yuv420p(tmp_path: Path) -> None:
    source = tmp_path / "yuv444.mp4"
    subprocess.run(
        [
            "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
            "-f", "lavfi", "-i", "testsrc=size=64x96:rate=1:duration=0.1",
            "-f", "lavfi", "-i", "sine=frequency=1000:duration=0.1",
            "-c:v", "libx264", "-pix_fmt", "yuv444p", "-c:a", "aac", str(source),
        ],
        check=True,
        timeout=30,
    )

    source_probe = probe_media(source)
    result = normalize_media(source, tmp_path / "normalized.mp4")

    assert source_probe.video_codec == "h264"
    assert source_probe.pixel_format == "yuv444p"
    assert result.probe.pixel_format == "yuv420p"
    assert result.probe.bit_depth in {None, 8}
