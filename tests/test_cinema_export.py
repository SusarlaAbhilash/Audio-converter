from __future__ import annotations

import pytest

from backend.app.cinema_export import build_video_filter, normalize_export_profile, video_encoder_args


@pytest.mark.parametrize("resolution", ["720p", "1080p", "2k_dci", "qhd", "4k_uhd", "4k_dci"])
@pytest.mark.parametrize("aspect", ["1.43", "1.90", "2.39", "16:9"])
def test_canvas_dimensions_are_even_and_match_aspect(resolution, aspect):
    profile = normalize_export_profile(resolution=resolution, aspect_ratio=aspect)
    expected_ratio = {"1.43": 1.43, "1.90": 1.90, "2.39": 2.39, "16:9": 16 / 9}[aspect]
    if resolution == "2k_dci":
        expected_width = 2048
        expected_height = 1080 if aspect == "1.90" else int(round((2048 / expected_ratio) / 2) * 2)
    elif resolution == "4k_dci":
        expected_width = 4096
        expected_height = 2160 if aspect == "1.90" else int(round((4096 / expected_ratio) / 2) * 2)
    else:
        expected_height = {"720p": 720, "1080p": 1080, "qhd": 1440, "4k_uhd": 2160}[resolution]
        expected_width = int(round((expected_height * expected_ratio) / 2) * 2)
    assert (profile["width"], profile["height"]) == (expected_width, expected_height)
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
    rendered_filter = build_video_filter(profile)
    assert fragment in rendered_filter
    if frame_rate == 60:
        assert rendered_filter.index("minterpolate") < rendered_filter.index("scale=")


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
    {"frame_rate": 30}, {"resolution": "8k"}, {"aspect_ratio": "2.20"},
    {"fit_mode": "smart"}, {"video_codec": "prores"}, {"audio_profile": "atmos"},
])
def test_invalid_export_selection_is_rejected(kwargs):
    with pytest.raises(ValueError):
        normalize_export_profile(**kwargs)


def test_default_profile_is_economical_720p_24fps_stereo():
    profile = normalize_export_profile()
    assert (profile["width"], profile["height"]) == (1280, 720)
    assert profile["frame_rate"] == 24
    assert profile["aspect_ratio"] == "16:9"
    assert profile["video_codec"] == "h264"
    assert profile["audio_profile"] == "stereo_aac"
    assert profile["audio_tracks"][0]["codec"] == "aac"
    assert profile["audio_tracks"][0]["channels"] == 2


def test_large_format_profiles_request_paired_standard_view():
    assert normalize_export_profile(aspect_ratio="1.43")["paired_standard_view"] is True
    assert normalize_export_profile(aspect_ratio="1.90")["paired_standard_view"] is True
    assert normalize_export_profile(aspect_ratio="2.39")["paired_standard_view"] is True
    assert normalize_export_profile()["paired_standard_view"] is False
