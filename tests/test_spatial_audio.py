from __future__ import annotations

import json
import math
import subprocess
import wave
from pathlib import Path

import numpy as np
import pytest

from workers.conventional.spatial_audio import (
    SAMPLE_RATE,
    SpatialAudioError,
    _speaker_gains,
    render_spatial_audio_mix,
)
from workers.production_runtime import _run as run_production_command


def make_wav(path: Path, seconds: float = 2.0, channels: int = 1, frequency: float = 440.0) -> Path:
    count = int(SAMPLE_RATE * seconds)
    time = np.arange(count, dtype=np.float32) / SAMPLE_RATE
    tone = (0.15 * np.sin(2 * math.pi * frequency * time)).astype(np.float32)
    samples = np.stack([tone] * channels, axis=1) if channels > 1 else tone[:, None]
    pcm = np.clip(samples * 32767, -32768, 32767).astype("<i2")
    with wave.open(str(path), "wb") as output:
        output.setnchannels(channels)
        output.setsampwidth(2)
        output.setframerate(SAMPLE_RATE)
        output.writeframes(pcm.tobytes())
    return path


def probe_audio(path: Path) -> dict:
    result = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "a:0", "-show_entries",
         "stream=channels,channel_layout,sample_rate", "-of", "json", str(path)],
        check=True, capture_output=True, text=True,
    )
    return json.loads(result.stdout)["streams"][0]



def read_float_audio(path: Path, channels: int) -> np.ndarray:
    result = subprocess.run(
        ["ffmpeg", "-nostdin", "-v", "error", "-i", str(path),
         "-map", "0:a:0", "-ar", str(SAMPLE_RATE), "-ac", str(channels),
         "-f", "f32le", "-c:a", "pcm_f32le", "pipe:1"],
        check=True, capture_output=True,
    )
    return np.frombuffer(result.stdout, dtype="<f4").reshape(-1, channels)


def test_equal_power_pan_places_left_and_right_sources():
    left_idx, left_gain = _speaker_gains(np.array([-30.0], dtype=np.float32))
    right_idx, right_gain = _speaker_gains(np.array([30.0], dtype=np.float32))
    assert left_idx.tolist() == [[0, 2]]  # Front-left then centre.
    assert left_gain[0, 0] == pytest.approx(1.0)
    assert left_gain[0, 1] == pytest.approx(0.0, abs=1e-6)
    assert right_idx.tolist() == [[1, 5]]  # Front-right then surround-right.
    assert right_gain[0, 0] == pytest.approx(1.0)
    assert right_gain[0, 1] == pytest.approx(0.0, abs=1e-6)


def test_mixes_multiple_cues_to_six_and_two_channels(tmp_path: Path):
    voice = make_wav(tmp_path / "voice.wav", frequency=220)
    bus = make_wav(tmp_path / "bus.wav", frequency=330)
    rain = make_wav(tmp_path / "rain.wav", channels=2, frequency=550)
    out_51 = tmp_path / "mix-51.wav"
    out_stereo = tmp_path / "mix-stereo.wav"

    result = render_spatial_audio_mix(
        [
            {"source_path": str(voice), "mode": "point", "from_azimuth": 180,
             "to_azimuth": 180, "gain_db": -3},
            {"source_path": str(bus), "mode": "point", "from_azimuth": -90,
             "to_azimuth": 90, "gain_db": -6, "lfe_send": 0.25},
            {"source_path": str(rain), "mode": "ambience", "gain_db": -12},
        ],
        2.0, out_51, out_stereo, tmp_path / "work", chunk_seconds=1,
    )

    assert result["audio_cues"] == 3
    assert probe_audio(out_51)["channels"] == 6
    assert probe_audio(out_stereo)["channels"] == 2
    assert probe_audio(out_51)["sample_rate"] == "48000"
    assert probe_audio(out_stereo)["sample_rate"] == "48000"
    assert out_51.stat().st_size > 100_000
    assert out_stereo.stat().st_size > 50_000


def test_rejects_cue_with_out_of_range_azimuth(tmp_path: Path):
    source = make_wav(tmp_path / "voice.wav")
    with pytest.raises(SpatialAudioError, match="azimuth"):
        render_spatial_audio_mix(
            [{"source_path": str(source), "from_azimuth": 181}],
            2.0, tmp_path / "51.wav", tmp_path / "2.wav", tmp_path / "work",
        )


def test_bus_sound_moves_from_left_to_right_in_5_1(tmp_path: Path):
    bus = make_wav(tmp_path / "bus.wav", seconds=2.0, frequency=330)
    surround = tmp_path / "moving-bus-51.wav"
    stereo = tmp_path / "moving-bus-stereo.wav"
    render_spatial_audio_mix(
        [{"source_path": str(bus), "mode": "point", "from_azimuth": -30,
          "to_azimuth": 30, "gain_db": -3}],
        2.0, surround, stereo, tmp_path / "work", chunk_seconds=1,
    )
    samples = read_float_audio(surround, 6)
    start = samples[:SAMPLE_RATE // 10]
    end = samples[-SAMPLE_RATE // 10:]
    start_left = np.sqrt(np.mean(start[:, 0] ** 2 + start[:, 4] ** 2))
    start_right = np.sqrt(np.mean(start[:, 1] ** 2 + start[:, 5] ** 2))
    end_left = np.sqrt(np.mean(end[:, 0] ** 2 + end[:, 4] ** 2))
    end_right = np.sqrt(np.mean(end[:, 1] ** 2 + end[:, 5] ** 2))
    assert start_left > start_right * 4
    assert end_right > end_left * 4


def test_optional_lfe_send_routes_filtered_low_frequency_effects(tmp_path: Path):
    rumble = make_wav(tmp_path / "rumble.wav", seconds=1.0, frequency=60)
    surround = tmp_path / "rumble-51.wav"
    stereo = tmp_path / "rumble-stereo.wav"
    render_spatial_audio_mix(
        [{"source_path": str(rumble), "mode": "point", "from_azimuth": 0,
          "to_azimuth": 0, "lfe_send": 1.0}],
        1.0, surround, stereo, tmp_path / "work",
    )
    samples = read_float_audio(surround, 6)
    lfe_rms = np.sqrt(np.mean(samples[:, 3] ** 2))
    assert lfe_rms > 0


def test_silent_movie_exports_two_selectable_ac3_tracks_with_subtitles(tmp_path: Path):
    video = tmp_path / "silent-video.mp4"
    surround = tmp_path / "surround.wav"
    stereo = tmp_path / "stereo.wav"
    output = tmp_path / "dual-track.mp4"
    subtitles = tmp_path / "captions.srt"
    subtitles.write_text("1\n00:00:00,000 --> 00:00:00,800\nSample caption\n", encoding="utf-8")
    bus = make_wav(tmp_path / "bus.wav", seconds=1.0, frequency=330)
    subprocess.run(
        ["ffmpeg", "-nostdin", "-y", "-v", "error", "-f", "lavfi", "-i",
         "color=c=black:s=320x180:r=24", "-t", "1", "-an", "-c:v", "libx264",
         "-pix_fmt", "yuv420p", str(video)],
        check=True, capture_output=True,
    )
    render_spatial_audio_mix(
        [{"source_path": str(bus), "mode": "point", "from_azimuth": -90,
          "to_azimuth": 90, "gain_db": -3}],
        1.0, surround, stereo, tmp_path / "work",
    )
    mux_result = subprocess.run(
        ["ffmpeg", "-nostdin", "-y", "-v", "error", "-i", str(video),
         "-i", str(surround), "-i", str(stereo), "-i", str(subtitles),
         "-map", "0:v:0", "-map", "1:a:0", "-map", "2:a:0", "-map", "3:s:0",
         "-c:v", "copy", "-c:s", "mov_text", "-c:a:0", "ac3", "-b:a:0", "640k",
         "-ar:a:0", "48000", "-ac:a:0", "6", "-tag:a:0", "ac-3",
         "-metadata:s:a:0", "title=AC-3 5.1 Surround · 640 kbps", "-disposition:a:0", "default",
         "-c:a:1", "ac3", "-b:a:1", "224k", "-ar:a:1", "48000", "-ac:a:1", "2",
         "-tag:a:1", "ac-3", "-metadata:s:a:1", "title=AC-3 Stereo 2.0 · 224 kbps",
         "-disposition:a:1", "0", "-movflags", "+faststart", str(output)],
        capture_output=True, text=True,
    )
    assert mux_result.returncode == 0, mux_result.stderr
    probe = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "a", "-show_entries",
         "stream=codec_name,channels,sample_rate,bit_rate", "-of", "json", str(output)],
        check=True, capture_output=True, text=True,
    )
    tracks = json.loads(probe.stdout)["streams"]
    assert len(tracks) == 2
    assert [(track["codec_name"], track["channels"], int(track["bit_rate"])) for track in tracks] == [
        ("ac3", 6, 640000), ("ac3", 2, 224000)
    ]
    assert all(track["sample_rate"] == "48000" for track in tracks)
    decoded = tmp_path / "decoded-51.f32"
    subprocess.run(
        ["ffmpeg", "-nostdin", "-y", "-v", "error", "-i", str(output),
         "-map", "0:a:0", "-ar", "48000", "-ac", "6", "-f", "f32le", str(decoded)],
        check=True, capture_output=True,
    )
    samples = np.fromfile(decoded, dtype="<f4").reshape(-1, 6)
    start = samples[:SAMPLE_RATE // 10]
    end = samples[-SAMPLE_RATE // 10:]
    start_left = np.sqrt(np.mean(start[:, 0] ** 2 + start[:, 4] ** 2))
    start_right = np.sqrt(np.mean(start[:, 1] ** 2 + start[:, 5] ** 2))
    end_left = np.sqrt(np.mean(end[:, 0] ** 2 + end[:, 4] ** 2))
    end_right = np.sqrt(np.mean(end[:, 1] ** 2 + end[:, 5] ** 2))
    assert start_left > start_right * 4
    assert end_right > end_left * 4


def test_azimuth_maps_to_expected_surround_and_rear_speakers():
    rear_left_idx, rear_left_gain = _speaker_gains(np.array([-110.0], dtype=np.float32))
    rear_right_idx, rear_right_gain = _speaker_gains(np.array([110.0], dtype=np.float32))
    rear_center_idx, rear_center_gain = _speaker_gains(np.array([180.0], dtype=np.float32))

    assert rear_left_idx[0, 0] == 4
    assert rear_left_gain[0, 0] == pytest.approx(1.0)
    assert rear_left_idx[0, 1] == 0
    assert rear_left_gain[0, 1] == pytest.approx(0.0, abs=1e-6)
    assert rear_right_idx[0, 0] == 5
    assert rear_right_gain[0, 0] == pytest.approx(1.0)
    assert rear_right_idx[0, 1] == 4
    assert rear_right_gain[0, 1] == pytest.approx(0.0, abs=1e-6)
    assert set(rear_center_idx[0].tolist()) == {4, 5}
    assert rear_center_gain[0, 0] == pytest.approx(2 ** -0.5, abs=1e-6)
    assert rear_center_gain[0, 1] == pytest.approx(2 ** -0.5, abs=1e-6)


def test_final_mp4_contains_two_selectable_ac3_audio_tracks(tmp_path: Path):
    dialogue = make_wav(tmp_path / "dialogue.wav", seconds=1.0, frequency=220)
    effects = make_wav(tmp_path / "effects.wav", seconds=1.0, frequency=880)
    surround = tmp_path / "master-51.wav"
    stereo = tmp_path / "master-stereo.wav"
    render_spatial_audio_mix(
        [
            {"source_path": str(dialogue), "mode": "point", "from_azimuth": 180,
             "to_azimuth": 180, "gain_db": -3},
            {"source_path": str(effects), "mode": "point", "from_azimuth": -90,
             "to_azimuth": 90, "gain_db": -6},
        ],
        1.0, surround, stereo, tmp_path / "mix-work", chunk_seconds=1,
    )
    video = tmp_path / "silent.mp4"
    subprocess.run(
        ["ffmpeg", "-nostdin", "-y", "-v", "error", "-f", "lavfi", "-i",
         "color=c=black:s=320x180:r=24:d=1", "-c:v", "libx264",
         "-pix_fmt", "yuv420p", str(video)],
        check=True, capture_output=True, text=True,
    )
    output = tmp_path / "two-audio-tracks.mp4"
    subprocess.run(
        ["ffmpeg", "-nostdin", "-y", "-v", "error",
         "-i", str(video), "-i", str(surround), "-i", str(stereo),
         "-map", "0:v:0", "-map", "1:a:0", "-map", "2:a:0",
         "-c:v", "copy", "-c:a:0", "ac3", "-b:a:0", "640k",
         "-ar:a:0", "48000", "-ac:a:0", "6", "-disposition:a:0", "default",
         "-metadata:s:a:0", "title=AC-3 5.1 Surround",
         "-c:a:1", "ac3", "-b:a:1", "224k",
         "-ar:a:1", "48000", "-ac:a:1", "2", "-disposition:a:1", "0",
         "-metadata:s:a:1", "title=AC-3 Stereo 2.0",
         "-t", "1", "-movflags", "+faststart", str(output)],
        check=True, capture_output=True, text=True,
    )
    probe = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "a",
         "-show_entries", "stream=codec_name,channels,channel_layout,sample_rate,bit_rate",
         "-of", "json", str(output)],
        check=True, capture_output=True, text=True,
    )
    streams = json.loads(probe.stdout)["streams"]
    assert len(streams) == 2
    assert [(s["codec_name"], s["channels"], s["sample_rate"], s["bit_rate"])
            for s in streams] == [
                ("ac3", 6, "48000", "640000"),
                ("ac3", 2, "48000", "224000"),
            ]
    assert streams[0]["channel_layout"] == "5.1(side)"
    assert streams[1]["channel_layout"] == "stereo"


def write_split_stereo_wav(path: Path, seconds: float = 1.0) -> Path:
    count = int(SAMPLE_RATE * seconds)
    time = np.arange(count, dtype=np.float32) / SAMPLE_RATE
    left = (0.12 * np.sin(2 * math.pi * 220 * time)).astype(np.float32)
    right = (0.12 * np.sin(2 * math.pi * 880 * time)).astype(np.float32)
    samples = np.stack([left, right], axis=1)
    pcm = np.clip(samples * 32767, -32768, 32767).astype("<i2")
    with wave.open(str(path), "wb") as output:
        output.setnchannels(2)
        output.setsampwidth(2)
        output.setframerate(SAMPLE_RATE)
        output.writeframes(pcm.tobytes())
    return path


def read_51_rms(path: Path) -> np.ndarray:
    # FFmpeg WAV output may use WAVE_FORMAT_EXTENSIBLE (65534), which the
    # Python 3.11 wave reader does not support. Decode through FFmpeg so the
    # same channel-level assertions run on Python 3.11 and 3.12.
    samples = read_float_audio(path, 6)
    return np.sqrt(np.mean(samples ** 2, axis=0))


def test_rear_voice_and_lfe_send_reach_the_requested_channels(tmp_path: Path):
    voice = make_wav(tmp_path / "rear-voice.wav", seconds=1.0, frequency=180)
    rumble = make_wav(tmp_path / "low-frequency-rumble.wav", seconds=1.0, frequency=60)
    surround = tmp_path / "rear-voice-51.wav"
    stereo = tmp_path / "rear-voice-stereo.wav"
    render_spatial_audio_mix(
        [
            {"source_path": str(voice), "mode": "point", "from_azimuth": 180,
             "to_azimuth": 180, "gain_db": -3},
            {"source_path": str(rumble), "mode": "point", "from_azimuth": 180,
             "to_azimuth": 180, "gain_db": -6, "lfe_send": 0.8},
        ],
        1.0, surround, stereo, tmp_path / "rear-work", chunk_seconds=1,
    )
    rms = read_51_rms(surround)
    assert rms[4] > 0.01
    assert rms[5] > 0.01
    assert rms[4] == pytest.approx(rms[5], rel=0.03)
    assert rms[3] > 0.0001
    assert rms[0] < 1e-5 and rms[1] < 1e-5 and rms[2] < 1e-5


def test_stereo_music_bed_preserves_left_right_channels(tmp_path: Path):
    source = write_split_stereo_wav(tmp_path / "stereo-music.wav")
    surround = tmp_path / "music-51.wav"
    stereo = tmp_path / "music-stereo.wav"
    render_spatial_audio_mix(
        [{"source_path": str(source), "mode": "stereo_bed", "gain_db": -3}],
        1.0, surround, stereo, tmp_path / "music-work", chunk_seconds=1,
    )
    rms = read_51_rms(surround)
    assert rms[0] > 0.01
    assert rms[1] > 0.01
    assert rms[0] == pytest.approx(rms[1], rel=0.08)
    assert rms[2] < 1e-5 and rms[3] < 1e-5 and rms[4] < 1e-5 and rms[5] < 1e-5


def test_diffuse_rain_ambience_reaches_front_and_surround_channels(tmp_path: Path):
    rain = make_wav(tmp_path / "rain.wav", seconds=1.0, frequency=620)
    surround = tmp_path / "rain-51.wav"
    stereo = tmp_path / "rain-stereo.wav"
    render_spatial_audio_mix(
        [{"source_path": str(rain), "mode": "ambience", "gain_db": -6}],
        1.0, surround, stereo, tmp_path / "rain-work", chunk_seconds=1,
    )
    rms = read_51_rms(surround)
    assert all(rms[index] > 0.001 for index in (0, 1, 2, 4, 5))
    assert rms[3] < 1e-6


def test_production_command_runner_returns_ffprobe_json(tmp_path: Path):
    source = make_wav(tmp_path / "probe.wav", seconds=0.5)
    output = run_production_command([
        "ffprobe", "-v", "error", "-select_streams", "a:0",
        "-show_entries", "stream=channels,sample_rate",
        "-of", "json", str(source),
    ])
    details = json.loads(output)
    assert details["streams"][0]["channels"] == 1
    assert details["streams"][0]["sample_rate"] == "48000"
