import json
from pathlib import Path
import shutil
import subprocess

import pytest

from app.media import MediaProcessingError, MediaProbe, normalize_media, probe_media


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
