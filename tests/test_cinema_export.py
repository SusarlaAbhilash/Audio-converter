from __future__ import annotations

import pytest

from backend.app.cinema_export import build_video_filter, normalize_export_profile, video_encoder_args


@pytest.mark.parametrize("resolution,height", [
    ("720p", 720), ("1080p", 1080), ("2k_dci", 1080),
    ("qhd", 1440), ("4k_uhd", 2160), ("4k_dci", 2160),
])
@pytest.mark.parametrize("aspect", ["1.43", "1.90", "16:9"])
def test_canvas_dimensions_are_even_and_match_aspect(resolution, height, aspect):
    profile = normalize_export_profile(resolution=resolution, aspect_ratio=aspect)
    expected_ratio = {"1.43": 1.43, "1.90": 1.90, "16:9": 16 / 9}[aspect]
    assert profile["height"] == height
    assert profile["width"] > 0 and profile["width"] % 2 == 0
    assert profile["height"] % 2 == 0
    assert abs(profile["actual_aspect_ratio"] - expected_ratio) < 0.01


def test_dci_scope_presets_keep_exact_rasters():
    profile_2k = normalize_export_profile(resolution="2k_dci", aspect_ratio="1.90")
    profile_4k = normalize_export_profile(resolution="4k_dci", aspect_ratio="1.90")
    assert (profile_2k["width"], profile_2k["height"]) == (2048, 1080)
    assert (profile_4k["width"], profile_4k["height"]) == (4096, 2160)


@pytest.mark.parametrize("frame_rate,fragment", [
    (24, "fps=24"),
    (60, "minterpolate=fps=60:mi_mode=mci"),
])
def test_selected_fps_is_real_ffmpeg_filter(frame_rate, fragment):
    profile = normalize_export_profile(frame_rate=frame_rate)
    assert fragment in build_video_filter(profile)


def test_fit_preserves_picture_and_fill_crops_without_stretching():
    fit = build_video_filter(normalize_export_profile(fit_mode="fit"))
    fill = build_video_filter(normalize_export_profile(fit_mode="fill"))
    assert "pad=" in fit
    assert "crop=" in fill
    assert "setsar=1" in fit and "setsar=1" in fill


def test_video_codec_selects_real_encoder():
    h264 = video_encoder_args(normalize_export_profile(video_codec="h264"))
    hevc = video_encoder_args(normalize_export_profile(video_codec="hevc"))
    assert h264[h264.index("-c:v") + 1] == "libx264"
    assert hevc[hevc.index("-c:v") + 1] == "libx265"


@pytest.mark.parametrize("kwargs", [
    {"frame_rate": 30}, {"resolution": "8k"}, {"aspect_ratio": "2.39"},
    {"fit_mode": "smart"}, {"video_codec": "prores"}, {"audio_profile": "atmos"},
])
def test_invalid_export_selection_is_rejected(kwargs):
    with pytest.raises(ValueError):
        normalize_export_profile(**kwargs)
