"""FFprobe/FFmpeg media normalization with a small typed boundary."""

from collections.abc import Callable
from dataclasses import dataclass
import json
import math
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
    rotation: int = 0


@dataclass(frozen=True, slots=True)
class MediaResult:
    path: Path
    probe: MediaProbe


FRAME_CAPS = {
    "16:9": (1920, 1080),
    "4:3": (1440, 1080),
    "4:5": (1080, 1350),
    "3:4": (1080, 1440),
    "2:3": (1080, 1620),
    "1:1": (1080, 1080),
    "9:16": (1080, 1920),
}


@dataclass(frozen=True, slots=True)
class Framing:
    ratio: str = "original"
    mode: str | None = None
    focus_x: float = 0.5
    focus_y: float = 0.5

    def validate(self) -> None:
        if self.ratio != "original" and self.ratio not in FRAME_CAPS:
            raise ValueError("The selected frame ratio is not supported")
        if self.ratio == "original":
            if self.mode is not None:
                raise ValueError("Original framing does not accept a fit mode")
        elif self.mode not in {"fit", "crop"}:
            raise ValueError("Framed video requires fit or crop mode")
        try:
            _validate_focus(self.focus_x)
            _validate_focus(self.focus_y)
        except MediaProcessingError as error:
            raise ValueError(str(error)) from error


Runner = Callable[..., subprocess.CompletedProcess[str]]


def frame_cap(ratio: str) -> tuple[int, int]:
    try:
        return FRAME_CAPS[ratio]
    except KeyError as error:
        raise MediaProcessingError("The selected frame ratio is not supported") from error


def fit_canvas(width: int, height: int, ratio: str) -> tuple[int, int]:
    """Return the largest capped frame that cannot upscale fitted foreground."""
    _validate_dimensions(width, height)
    cap_width, cap_height = frame_cap(ratio)
    ratio_width, ratio_height = _ratio_parts(ratio)
    if width * ratio_height > height * ratio_width:
        cap_width = min(width, cap_width)
    elif width * ratio_height < height * ratio_width:
        cap_height = min(height, cap_height)
    else:
        cap_width = min(width, cap_width)
        cap_height = min(height, cap_height)
    return _ratio_size(cap_width, cap_height, ratio)


def crop_box(
    width: int,
    height: int,
    ratio: str,
    focus_x: float,
    focus_y: float,
) -> tuple[int, int, int, int]:
    """Return the largest exact-ratio crop positioned by normalized focus."""
    _validate_dimensions(width, height)
    _validate_focus(focus_x)
    _validate_focus(focus_y)
    crop_width, crop_height = _ratio_size(width, height, ratio)
    overflow_x = width - crop_width
    overflow_y = height - crop_height
    ratio_width, ratio_height = _ratio_parts(ratio)
    if width * ratio_height > height * ratio_width:
        x = min(overflow_x, max(0, round(overflow_x * focus_x)))
        y = overflow_y // 2
    elif width * ratio_height < height * ratio_width:
        x = overflow_x // 2
        y = min(overflow_y, max(0, round(overflow_y * focus_y)))
    else:
        x = overflow_x // 2
        y = overflow_y // 2
    return x, y, crop_width, crop_height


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
        (
            "format=format_name:stream=codec_type,codec_name,width,height,pix_fmt,"
            "bits_per_raw_sample:stream_tags=rotate:stream_side_data_list"
        ),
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
        rotation = _rotation(video)
        if rotation % 180 == 90:
            width, height = height, width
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
            rotation=rotation,
        )
    except Exception as error:
        raise MediaProcessingError("FFprobe could not inspect the downloaded media", cause=error) from error


def render_media(
    source: Path,
    output: Path,
    framing: Framing = Framing(),
    *,
    ffmpeg: str = "ffmpeg",
    ffprobe: str = "ffprobe",
    runner: Runner = subprocess.run,
) -> MediaResult:
    """Create a browser-compatible MP4 with optional fit or focused crop framing."""
    framing.validate()
    source_probe = probe_media(source, ffprobe=ffprobe, runner=runner)
    if not source_probe.has_audio:
        raise MediaProcessingError("The downloaded media does not contain an audio stream")
    output.parent.mkdir(parents=True, exist_ok=True)
    audio_compatible = source_probe.audio_codec == "aac"
    expected_dimensions: tuple[int, int] | None = None
    args = [ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-i", str(source)]

    if framing.ratio == "original":
        dimensions_compatible = _within_cap(source_probe) and not (
            source_probe.width % 2 or source_probe.height % 2
        )
        pixels_compatible = _compatible_pixels(source_probe)
        video_compatible = (
            source_probe.video_codec == "h264" and dimensions_compatible and pixels_compatible
        )
        args.extend(["-map", "0:v:0", "-map", "0:a:0"])
        if video_compatible:
            args.extend(["-c:v", "copy"])
        else:
            if not dimensions_compatible:
                width, height = _target_dimensions(source_probe)
                args.extend(["-vf", f"scale={width}:{height}"])
            args.extend(["-c:v", "libx264", "-pix_fmt", "yuv420p"])
    elif framing.mode == "fit":
        expected_dimensions = fit_canvas(source_probe.width, source_probe.height, framing.ratio)
        width, height = expected_dimensions
        graph = (
            "[0:v:0]split=2[bg][fg];"
            f"[bg]scale={width}:{height}:force_original_aspect_ratio=increase:"
            f"force_divisible_by=2,crop={width}:{height},"
            "boxblur=luma_radius=min(20\\,(min(w\\,h)-1)/2):luma_power=10:"
            "chroma_radius=min(20\\,(min(cw\\,ch)-1)/2):chroma_power=10,"
            "eq=brightness=-0.08[blurred];"
            f"[fg]scale={width}:{height}:force_original_aspect_ratio=decrease:"
            "force_divisible_by=2[foreground];"
            "[blurred][foreground]overlay=(W-w)/2:(H-h)/2,format=yuv420p[v]"
        )
        args.extend(
            [
                "-filter_complex",
                graph,
                "-map",
                "[v]",
                "-map",
                "0:a:0",
                "-c:v",
                "libx264",
                "-pix_fmt",
                "yuv420p",
            ]
        )
    else:
        x, y, crop_width, crop_height = crop_box(
            source_probe.width,
            source_probe.height,
            framing.ratio,
            framing.focus_x,
            framing.focus_y,
        )
        expected_dimensions = _crop_output_size(crop_width, crop_height, framing.ratio)
        width, height = expected_dimensions
        args.extend(
            [
                "-vf",
                f"crop={crop_width}:{crop_height}:{x}:{y},"
                f"scale={width}:{height},format=yuv420p",
                "-map",
                "0:v:0",
                "-map",
                "0:a:0",
                "-c:v",
                "libx264",
                "-pix_fmt",
                "yuv420p",
            ]
        )

    args.extend(["-c:a", "copy" if audio_compatible else "aac"])
    args.extend(["-movflags", "+faststart", "-f", "mp4", str(output)])
    try:
        runner(args, capture_output=True, text=True, check=True)
    except Exception as error:
        raise MediaProcessingError("FFmpeg could not normalize the downloaded media", cause=error) from error
    result_probe = probe_media(output, ffprobe=ffprobe, runner=runner)
    if not _valid_result(result_probe) or (
        expected_dimensions is not None
        and (
            (result_probe.width, result_probe.height) != expected_dimensions
            or result_probe.rotation != 0
        )
    ):
        raise MediaProcessingError("FFmpeg produced media that does not meet the MP4 compatibility rules")
    return MediaResult(path=output, probe=result_probe)


def normalize_media(
    source: Path,
    output: Path,
    *,
    ffmpeg: str = "ffmpeg",
    ffprobe: str = "ffprobe",
    runner: Runner = subprocess.run,
) -> MediaResult:
    """Create a bounded MP4 while preserving the original aspect ratio."""
    return render_media(
        source,
        output,
        Framing(),
        ffmpeg=ffmpeg,
        ffprobe=ffprobe,
        runner=runner,
    )


def _ratio_size(limit_width: int, limit_height: int, ratio: str) -> tuple[int, int]:
    _validate_dimensions(limit_width, limit_height)
    ratio_width, ratio_height = _ratio_parts(ratio)
    unit = min(limit_width // ratio_width, limit_height // ratio_height)
    unit -= unit % 2
    if unit <= 0:
        raise MediaProcessingError("The source is too small for an even frame at this ratio")
    return ratio_width * unit, ratio_height * unit


def _crop_output_size(width: int, height: int, ratio: str) -> tuple[int, int]:
    cap_width, cap_height = frame_cap(ratio)
    return _ratio_size(min(width, cap_width), min(height, cap_height), ratio)


def _ratio_parts(ratio: str) -> tuple[int, int]:
    frame_cap(ratio)
    width, height = ratio.split(":")
    return int(width), int(height)


def _validate_dimensions(width: int, height: int) -> None:
    if (
        not isinstance(width, int)
        or isinstance(width, bool)
        or not isinstance(height, int)
        or isinstance(height, bool)
        or width <= 0
        or height <= 0
    ):
        raise MediaProcessingError("Media dimensions must be positive integers")


def _validate_focus(value: float) -> None:
    if (
        not isinstance(value, (int, float))
        or isinstance(value, bool)
        or not math.isfinite(value)
        or not 0.0 <= value <= 1.0
    ):
        raise MediaProcessingError("Frame focus must be finite and between zero and one")


def _within_cap(probe: MediaProbe) -> bool:
    if probe.width >= probe.height:
        return probe.width <= 1920 and probe.height <= 1080
    return probe.width <= 1080 and probe.height <= 1920


def _valid_result(result: MediaProbe) -> bool:
    return (
        "mp4" in result.container.split(",")
        and result.video_codec == "h264"
        and _compatible_pixels(result)
        and _within_cap(result)
        and result.has_audio
        and result.audio_codec == "aac"
    )


def _compatible_pixels(probe: MediaProbe) -> bool:
    return probe.pixel_format in {"yuv420p", "yuvj420p"} and probe.bit_depth in {None, 8}


def _target_dimensions(probe: MediaProbe) -> tuple[int, int]:
    cap_width, cap_height = (1920, 1080) if probe.width >= probe.height else (1080, 1920)
    scale = min(1.0, cap_width / probe.width, cap_height / probe.height)
    width = max(2, int(probe.width * scale))
    height = max(2, int(probe.height * scale))
    return width - width % 2, height - height % 2


def _rotation(video: dict[str, object]) -> int:
    side_data = video.get("side_data_list") or []
    raw_value = next(
        (
            item.get("rotation")
            for item in side_data
            if isinstance(item, dict) and item.get("rotation") is not None
        ),
        None,
    )
    if raw_value is None:
        tags = video.get("tags") or {}
        raw_value = tags.get("rotate") if isinstance(tags, dict) else None
    try:
        return int(round(float(raw_value))) % 360
    except (TypeError, ValueError):
        return 0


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
