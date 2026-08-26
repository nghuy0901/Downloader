# Accept Browser-Compatible `yuvj420p` Video

## Problem

Instagram reel `DQOQHO2CavX` downloads as MP4 with H.264 video, AAC audio, and
the 8-bit 4:2:0 pixel format `yuvj420p`. FFmpeg successfully creates the preview,
but the post-render compatibility check accepts only the equivalent limited-range
name `yuv420p`, so preview preparation ends with the generic FFmpeg error.

## Decision

Treat both `yuv420p` and `yuvj420p` as browser-compatible 8-bit 4:2:0 pixel
formats. Use the same check when deciding whether the source video can be copied
and when validating the rendered MP4. This avoids an unnecessary lossy transcode
and accepts the successful FFmpeg output.

Forcing full-range video into limited range was rejected because it adds a
transcode and changes pixel values without improving browser compatibility.
Changing only the error message was rejected because it would leave the valid
video unusable.

## Scope

- Change only media compatibility detection in `app/media.py`.
- Add a focused regression test in `tests/test_media.py` proving that an
  H.264/AAC MP4 reported as `yuvj420p` is accepted without video transcoding.
- Keep rejection of higher bit depths and other chroma formats unchanged.
- Do not change the downloader, API contract, UI text, or FFmpeg version.

## Verification

Run the focused media tests, the full pytest suite, and the real Instagram reel
reproduction inside the Docker container. The reproduction succeeds when preview
normalization returns a compatible MP4 instead of raising `MediaProcessingError`.
