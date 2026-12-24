"""Validated cinema export profiles and FFmpeg mastering settings."""
from __future__ import annotations

from typing import Any

_RESOLUTIONS = {
    "720p": {"label": "720p HD", "height": 720},
    "1080p": {"label": "1080p Full HD", "height": 1080},
    "2k_dci": {"label": "2K DCI tier", "height": 1080},
    "qhd": {"label": "QHD", "height": 1440},
    "4k_uhd": {"label": "4K UHD", "height": 2160},
    "4k_dci": {"label": "4K DCI tier", "height": 2160},
}
_ASPECTS = {
    "1.43": {"label": "Large-format 1.43:1", "ratio": 1.43},
    "1.90": {"label": "Digital large-format 1.90:1", "ratio": 1.90},
    "2.39": {"label": "CinemaScope widescreen 2.39:1", "ratio": 2.39},
    "16:9": {"label": "Widescreen 16:9", "ratio": 16 / 9},
    "9:16": {"label": "Legacy portrait 9:16", "ratio": 9 / 16},
}
_AUDIO_TRACKS = {
    "dual_ac3": [
        {"title": "AC-3 5.1 Surround", "codec": "ac3", "channels": 6,
         "channel_layout": "5.1(side)", "bitrate_bps": 640000, "sample_rate": 48000},
        {"title": "AC-3 Stereo 2.0", "codec": "ac3", "channels": 2,
         "channel_layout": "stereo", "bitrate_bps": 224000, "sample_rate": 48000},
    ],
    "stereo_aac": [
        {"title": "AAC Stereo 2.0", "codec": "aac", "channels": 2,
         "channel_layout": "stereo", "bitrate_bps": 320000, "sample_rate": 48000},
    ],
    "surround_ac3": [
        {"title": "AC-3 5.1 Surround", "codec": "ac3", "channels": 6,
         "channel_layout": "5.1(side)", "bitrate_bps": 640000, "sample_rate": 48000},
    ],
    "wav_master": [
        {"title": "AAC Stereo 2.0 delivery", "codec": "aac", "channels": 2,
         "channel_layout": "stereo", "bitrate_bps": 320000, "sample_rate": 48000},
    ],
}


def normalize_export_profile(
    *,
    resolution: str = "720p",
    frame_rate: int = 24,
    aspect_ratio: str = "16:9",
    fit_mode: str = "fit",
    video_codec: str = "h264",
    audio_profile: str = "stereo_aac",
) -> dict[str, Any]:
    """Validate selections and resolve the exact final output dimensions."""
    if resolution not in _RESOLUTIONS:
        raise ValueError("Choose 720p, 1080p, 2K DCI, QHD, 4K UHD or 4K DCI.")
    if frame_rate not in (24, 60):
        raise ValueError("Frame rate must be 24 or 60 FPS.")
    if aspect_ratio not in _ASPECTS:
        raise ValueError("Choose 1.43:1, 1.90:1, 2.39:1 or 16:9.")
    if fit_mode not in {"fit", "fill"}:
        raise ValueError("Aspect handling must be Fit or Fill/Crop.")
    if video_codec not in {"h264", "hevc"}:
        raise ValueError("Video codec must be H.264 or H.265/HEVC.")
    if audio_profile not in _AUDIO_TRACKS:
        raise ValueError("Choose dual AC-3, stereo AAC, 5.1 AC-3 or WAV master.")

    base_height = int(_RESOLUTIONS[resolution]["height"])
    ratio = float(_ASPECTS[aspect_ratio]["ratio"])
    if resolution == "2k_dci":
        width = 2048
        height = 1080 if aspect_ratio == "1.90" else int(round((width / ratio) / 2.0) * 2)
    elif resolution == "4k_dci":
        width = 4096
        height = 2160 if aspect_ratio == "1.90" else int(round((width / ratio) / 2.0) * 2)
    elif aspect_ratio == "9:16":
        width = base_height
        height = int(round((base_height / ratio) / 2.0) * 2)
    else:
        height = base_height
        width = max(2, int(round((height * ratio) / 2.0) * 2))

    raster_standard = "custom aspect-ratio raster"
    if resolution == "2k_dci" and aspect_ratio == "1.90":
        raster_standard = "DCI 2K scope raster"
    elif resolution == "4k_dci" and aspect_ratio == "1.90":
        raster_standard = "DCI 4K scope raster"
    elif resolution == "2k_dci":
        raster_standard = "2K 2048px width · custom aspect raster"
    elif resolution == "4k_dci":
        raster_standard = "4K 4096px width · custom aspect raster"
    elif resolution == "720p" and aspect_ratio == "16:9":
        raster_standard = "HD 720p"
    elif resolution == "1080p" and aspect_ratio == "16:9":
        raster_standard = "Full HD 1080p"
    elif resolution == "qhd" and aspect_ratio == "16:9":
        raster_standard = "QHD 2560x1440"
    elif resolution == "4k_uhd" and aspect_ratio == "16:9":
        raster_standard = "UHD 4K 3840x2160"

    return {
        "resolution": resolution,
        "resolution_label": _RESOLUTIONS[resolution]["label"],
        "width": width,
        "height": height,
        "aspect_ratio": aspect_ratio,
        "aspect_ratio_label": _ASPECTS[aspect_ratio]["label"],
        "actual_aspect_ratio": round(width / height, 6),
        "raster_standard": raster_standard,
        "frame_rate": int(frame_rate),
        "frame_interpolation": "motion_compensated" if frame_rate == 60 else "none",
        "fit_mode": fit_mode,
        "video_codec": video_codec,
        "audio_profile": audio_profile,
        "audio_tracks": [dict(track) for track in _AUDIO_TRACKS[audio_profile]],
        "audio_master": "separate 24-bit PCM 5.1 WAV" if audio_profile == "wav_master" else None,
        "audio_sample_rate": 48000,
        "pixel_format": "yuv420p",
        "paired_standard_view": aspect_ratio in {"1.43", "1.90", "2.39"},
        "source_frame_ratio": "16:9",
        "expansion_direction": "vertical" if aspect_ratio == "1.43" else ("horizontal" if aspect_ratio in {"1.90", "2.39"} else "none"),
    }


def build_video_filter(profile: dict[str, Any], *, interpolate: bool = True) -> str:
    """Build a no-stretch fit/fill filter and a real constant-frame-rate conversion."""
    width, height = int(profile["width"]), int(profile["height"])
    if width <= 0 or height <= 0 or width % 2 or height % 2:
        raise ValueError("Final video dimensions must be positive even numbers.")
    if profile["fit_mode"] == "fill":
        sizing = (
            f"scale={width}:{height}:force_original_aspect_ratio=increase:flags=lanczos,"
            f"crop={width}:{height}"
        )
    else:
        sizing = (
            f"scale={width}:{height}:force_original_aspect_ratio=decrease:flags=lanczos,"
            f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:color=black"
        )
    fps = int(profile["frame_rate"])
    if fps == 60 and interpolate:
        rate_filter = (
            "minterpolate=fps=60:mi_mode=mci:mc_mode=aobmc:"
            "me_mode=bidir:vsbmc=1"
        )
    else:
        rate_filter = f"fps={fps}"
    return f"{rate_filter},{sizing},setsar=1,format=yuv420p"


def video_encoder_args(profile: dict[str, Any]) -> list[str]:
    if profile["video_codec"] == "hevc":
        return [
            "-c:v", "libx265", "-preset", "fast", "-crf", "24",
            "-pix_fmt", "yuv420p", "-tag:v", "hvc1",
        ]
    return [
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "21",
        "-pix_fmt", "yuv420p",
    ]
