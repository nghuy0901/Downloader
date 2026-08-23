"""FFprobe/FFmpeg media normalization with a small typed boundary."""

from collections.abc import Callable
from dataclasses import dataclass
import json
from pathlib import Path
import re
import subprocess


class MediaProcessingError(RuntimeError):
    """Media probing or normalization failed without exposing tool diagnostics."""

    def __init__(self, message: str, *, cause: Exception | None = None) -> None:
        super().__init__(message)
        self.cause = cause


@dataclass(frozen=True, slots=True)
class MediaProbe:
    container: str
    video_codec: str
    width: int
    height: int
    has_audio: bool
    audio_codec: str | None
    pixel_format: str | None = None
    bit_depth: int | None = None


@dataclass(frozen=True, slots=True)
class MediaResult:
    path: Path
    probe: MediaProbe


Runner = Callable[..., subprocess.CompletedProcess[str]]


def probe_media(
    path: Path,
    *,
    ffprobe: str = "ffprobe",
    runner: Runner = subprocess.run,
) -> MediaProbe:
    """Inspect the first video and optional first audio stream."""
    args = [
        ffprobe,
        "-v",
        "error",
        "-show_entries",
        "format=format_name:stream=codec_type,codec_name,width,height,pix_fmt,bits_per_raw_sample",
        "-of",
        "json",
        str(path),
    ]
    try:
        completed = runner(args, capture_output=True, text=True, check=True)
        payload = json.loads(completed.stdout)
        streams = payload.get("streams") or []
        video = next(stream for stream in streams if stream.get("codec_type") == "video")
        audio = next((stream for stream in streams if stream.get("codec_type") == "audio"), None)
        width = int(video["width"])
        height = int(video["height"])
        codec = str(video["codec_name"])
        container = str(payload["format"]["format_name"])
        pixel_format = str(video["pix_fmt"]) if video.get("pix_fmt") else None
        if width <= 0 or height <= 0 or not codec or not container:
            raise ValueError("incomplete media probe")
        return MediaProbe(
            container=container,
            video_codec=codec,
            width=width,
            height=height,
            has_audio=audio is not None,
            audio_codec=str(audio["codec_name"]) if audio else None,
            pixel_format=pixel_format,
            bit_depth=_bit_depth(video.get("bits_per_raw_sample"), pixel_format),
        )
    except Exception as error:
        raise MediaProcessingError("FFprobe could not inspect the downloaded media", cause=error) from error


def normalize_media(
    source: Path,
    output: Path,
    *,
    ffmpeg: str = "ffmpeg",
    ffprobe: str = "ffprobe",
    runner: Runner = subprocess.run,
) -> MediaResult:
    """Create a bounded MP4 with H.264 video and source-preserving AAC audio."""
    source_probe = probe_media(source, ffprobe=ffprobe, runner=runner)
    output.parent.mkdir(parents=True, exist_ok=True)
    dimensions_compatible = _within_cap(source_probe) and not (
        source_probe.width % 2 or source_probe.height % 2
    )
    pixels_compatible = (
        source_probe.pixel_format == "yuv420p" and source_probe.bit_depth in {None, 8}
    )
    video_compatible = (
        source_probe.video_codec == "h264" and dimensions_compatible and pixels_compatible
    )
    audio_compatible = not source_probe.has_audio or source_probe.audio_codec == "aac"
    args = [ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-i", str(source), "-map", "0:v:0"]
    if source_probe.has_audio:
        args.extend(["-map", "0:a:0"])
    else:
        args.append("-an")
    if video_compatible:
        args.extend(["-c:v", "copy"])
    else:
        if not dimensions_compatible:
            width, height = _target_dimensions(source_probe)
            args.extend(["-vf", f"scale={width}:{height}"])
        args.extend(["-c:v", "libx264", "-pix_fmt", "yuv420p"])
    if source_probe.has_audio:
        args.extend(["-c:a", "copy" if audio_compatible else "aac"])
    args.extend(["-movflags", "+faststart", "-f", "mp4", str(output)])
    try:
        runner(args, capture_output=True, text=True, check=True)
    except Exception as error:
        raise MediaProcessingError("FFmpeg could not normalize the downloaded media", cause=error) from error
    result_probe = probe_media(output, ffprobe=ffprobe, runner=runner)
    if not _valid_result(source_probe, result_probe):
        raise MediaProcessingError("FFmpeg produced media that does not meet the MP4 compatibility rules")
    return MediaResult(path=output, probe=result_probe)


def _within_cap(probe: MediaProbe) -> bool:
    if probe.width >= probe.height:
        return probe.width <= 1920 and probe.height <= 1080
    return probe.width <= 1080 and probe.height <= 1920


def _valid_result(source: MediaProbe, result: MediaProbe) -> bool:
    return (
        "mp4" in result.container.split(",")
        and result.video_codec == "h264"
        and result.pixel_format == "yuv420p"
        and result.bit_depth in {None, 8}
        and _within_cap(result)
        and result.has_audio == source.has_audio
        and (not source.has_audio or result.audio_codec == "aac")
    )


def _target_dimensions(probe: MediaProbe) -> tuple[int, int]:
    cap_width, cap_height = (1920, 1080) if probe.width >= probe.height else (1080, 1920)
    scale = min(1.0, cap_width / probe.width, cap_height / probe.height)
    width = max(2, int(probe.width * scale))
    height = max(2, int(probe.height * scale))
    return width - width % 2, height - height % 2


def _bit_depth(raw_value: object, pixel_format: str | None) -> int | None:
    try:
        value = int(raw_value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        value = 0
    if value > 0:
        return value
    match = re.search(r"(?:p|gray)(10|12|14|16)", pixel_format or "")
    if match:
        return int(match.group(1))
    return 8 if pixel_format else None
