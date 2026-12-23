"""Deterministic, CPU-only 5.1 / stereo spatial audio mixer for StudioVoice.

The mixer works from user-owned audio files. Point sources can be positioned and
moved around the horizontal 5.1 sound field; diffuse ambience feeds the front
and surround speakers. Standard 5.1 has no height channel, so this module never
claims to render true overhead/Atmos positioning.
"""
from __future__ import annotations

import json
import math
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

SAMPLE_RATE = 48_000
CHANNELS_51 = 6


class SpatialAudioError(RuntimeError):
    """Raised when an audio source cannot be decoded or mixed safely."""


@dataclass
class PreparedCue:
    raw_path: Path
    sample_count: int
    start_sample: int
    source_channels: int
    from_azimuth: float
    to_azimuth: float
    gain: float
    fade_in_samples: int
    fade_out_samples: int
    mode: str
    lfe_path: Path | None = None
    lfe_send: float = 0.0


def _run(command: list[str], timeout: int = 1800) -> str:
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise SpatialAudioError(f"Audio tool failed to run: {exc}") from exc
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or "No diagnostic returned.")[-3000:]
        raise SpatialAudioError(f"Audio processing failed: {detail}")
    return result.stdout


def _probe(path: Path) -> tuple[float, int]:
    raw = _run([
        "ffprobe", "-v", "error", "-select_streams", "a:0",
        "-show_entries", "stream=channels,duration:format=duration",
        "-of", "json", str(path),
    ])
    try:
        metadata = json.loads(raw)
        streams = metadata.get("streams", [])
        if not streams:
            raise ValueError("No audio stream")
        stream = streams[0]
        duration = float(stream.get("duration") or metadata.get("format", {}).get("duration") or 0)
        channels = int(stream.get("channels") or 0)
    except (ValueError, TypeError, KeyError, json.JSONDecodeError) as exc:
        raise SpatialAudioError(f"Could not inspect audio source {path.name}: {exc}") from exc
    if duration <= 0 or channels not in {1, 2, 3, 4, 5, 6, 7, 8}:
        raise SpatialAudioError(f"Audio source {path.name} has an unsupported stream layout or duration.")
    return duration, channels


def _decode(
    path: Path,
    destination: Path,
    channels: int,
    lowpass_hz: int | None = None,
    duration_seconds: float | None = None,
) -> int:
    filters = []
    if lowpass_hz:
        filters.append(f"lowpass=f={int(lowpass_hz)}")
    command = ["ffmpeg", "-nostdin", "-y", "-v", "error", "-i", str(path),
               "-map", "0:a:0", "-vn"]
    if filters:
        command.extend(["-af", ",".join(filters)])
    if duration_seconds is not None:
        command.extend(["-t", f"{max(0.001, float(duration_seconds)):.6f}"])
    command.extend(["-ar", str(SAMPLE_RATE), "-ac", str(channels),
                    "-f", "f32le", "-c:a", "pcm_f32le", str(destination)])
    _run(command)
    expected_bytes_per_sample = 4 * channels
    size = destination.stat().st_size
    if not size or size % expected_bytes_per_sample:
        raise SpatialAudioError(f"Decoded audio source {path.name} is empty or malformed.")
    return size // expected_bytes_per_sample


def _prepare_cues(cues: list[dict[str, Any]], duration_seconds: float, work_dir: Path) -> list[PreparedCue]:
    prepared: list[PreparedCue] = []
    movie_samples = int(math.ceil(duration_seconds * SAMPLE_RATE))
    for index, cue in enumerate(cues):
        source = Path(str(cue.get("source_path") or ""))
        if not source.is_file():
            raise SpatialAudioError(f"Audio cue {index + 1} is missing its source file.")
        source_duration, source_channels = _probe(source)
        start_seconds = float(cue.get("start_seconds", 0))
        requested_duration = float(cue.get("duration_seconds") or source_duration)
        if not math.isfinite(start_seconds) or start_seconds < 0 or start_seconds >= duration_seconds:
            raise SpatialAudioError(f"Audio cue {index + 1} has an invalid start time.")
        if not math.isfinite(requested_duration) or requested_duration <= 0:
            raise SpatialAudioError(f"Audio cue {index + 1} has an invalid duration.")
        actual_duration = min(requested_duration, source_duration, duration_seconds - start_seconds)
        if actual_duration <= 0:
            continue

        mode = str(cue.get("mode", "auto"))
        if mode == "auto":
            mode = "stereo_bed" if source_channels == 2 else "point"
        if mode not in {"point", "ambience", "stereo_bed"}:
            raise SpatialAudioError(f"Audio cue {index + 1} has an unsupported spatial mode.")
        decode_channels = 2 if mode == "stereo_bed" else 1
        raw_path = work_dir / f"cue-{index:04d}.f32"
        sample_count = _decode(source, raw_path, decode_channels, duration_seconds=actual_duration)
        sample_count = min(sample_count, int(math.ceil(actual_duration * SAMPLE_RATE)))
        if sample_count <= 0:
            continue

        from_azimuth = float(cue.get("from_azimuth", 0))
        to_azimuth = float(cue.get("to_azimuth", from_azimuth))
        gain_db = float(cue.get("gain_db", 0))
        lfe_send = float(cue.get("lfe_send", 0))
        fade_in_ms = int(cue.get("fade_in_ms", 0))
        fade_out_ms = int(cue.get("fade_out_ms", 0))
        for name, value in (("from_azimuth", from_azimuth), ("to_azimuth", to_azimuth)):
            if not math.isfinite(value) or value < -180 or value > 180:
                raise SpatialAudioError(f"Audio cue {index + 1} {name} must be between -180 and 180 degrees.")
        if not math.isfinite(gain_db) or not -60 <= gain_db <= 12:
            raise SpatialAudioError(f"Audio cue {index + 1} gain must be between -60 and +12 dB.")
        if not math.isfinite(lfe_send) or not 0 <= lfe_send <= 1:
            raise SpatialAudioError(f"Audio cue {index + 1} LFE send must be between 0 and 1.")
        if not 0 <= fade_in_ms <= 30_000 or not 0 <= fade_out_ms <= 30_000:
            raise SpatialAudioError(f"Audio cue {index + 1} fade durations must be between 0 and 30000 ms.")
        start_sample = min(movie_samples, int(round(start_seconds * SAMPLE_RATE)))
        sample_count = min(sample_count, movie_samples - start_sample)
        if sample_count <= 0:
            continue

        lfe_path = None
        if lfe_send > 0:
            lfe_path = work_dir / f"cue-{index:04d}-lfe.f32"
            _decode(source, lfe_path, 1, lowpass_hz=120, duration_seconds=actual_duration)
        prepared.append(PreparedCue(
            raw_path=raw_path,
            sample_count=sample_count,
            start_sample=start_sample,
            source_channels=decode_channels,
            from_azimuth=from_azimuth,
            to_azimuth=to_azimuth,
            gain=10 ** (gain_db / 20.0),
            fade_in_samples=int(fade_in_ms * SAMPLE_RATE / 1000),
            fade_out_samples=int(fade_out_ms * SAMPLE_RATE / 1000),
            mode=mode,
            lfe_path=lfe_path,
            lfe_send=lfe_send,
        ))
    return prepared


def _speaker_gains(azimuths: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Return equal-power gains for the adjacent speakers on a 5.1 ring.

    Channel order is FFmpeg's 5.1(side) order: FL, FR, FC, LFE, SL, SR.
    Angles are clockwise from the screen centre; +/-180 degrees is between
    the two surround speakers because 5.1 has no discrete rear-centre speaker.
    """
    # Horizontal ring order: surround-left, front-left, centre, front-right,
    # surround-right, then back around to surround-left. FFmpeg channel order:
    # FL, FR, FC, LFE, BL, BR. Rear-centre positions are interpolated equally
    # between BL and BR, since a 5.1 layout has no discrete rear-centre speaker.
    positions = np.array([-110.0, -30.0, 0.0, 30.0, 110.0, 250.0])
    channel_indices = np.array([4, 0, 2, 1, 5, 4])
    angles = (azimuths + 180.0) % 360.0 - 180.0
    angles = np.where(angles < -110.0, angles + 360.0, angles)
    left_idx = np.searchsorted(positions, angles, side="right") - 1
    left_idx = np.clip(left_idx, 0, len(positions) - 2)
    right_idx = left_idx + 1
    span = positions[right_idx] - positions[left_idx]
    fraction = np.clip((angles - positions[left_idx]) / span, 0.0, 1.0)
    left_gain = np.cos(fraction * (np.pi / 2.0))
    right_gain = np.sin(fraction * (np.pi / 2.0))
    return np.stack([channel_indices[left_idx], channel_indices[right_idx]], axis=1), np.stack([left_gain, right_gain], axis=1)


def _envelope(start: int, count: int, total: int, fade_in: int, fade_out: int) -> np.ndarray:
    positions = np.arange(start, start + count, dtype=np.float32)
    gain = np.ones(count, dtype=np.float32)
    if fade_in:
        gain *= np.minimum(1.0, positions / float(fade_in))
    if fade_out:
        remaining = np.maximum(0.0, (total - positions) / float(fade_out))
        gain *= np.minimum(1.0, remaining)
    return gain


def _raw_to_wav(raw_path: Path, output_path: Path, channels: int, peak: float) -> None:
    # Preserve mix balance with one global peak trim. The limiter catches rare
    # inter-sample peaks after AC-3 encoding; no per-cue pumping is introduced.
    gain = min(1.0, 0.94 / peak) if peak > 0 else 1.0
    command = ["ffmpeg", "-nostdin", "-y", "-v", "error", "-f", "f32le",
               "-ar", str(SAMPLE_RATE), "-ac", str(channels), "-i", str(raw_path),
               "-af", f"volume={gain:.10f},alimiter=limit=0.94:level=0",
               "-ar", str(SAMPLE_RATE), "-c:a", "pcm_s16le", str(output_path)]
    _run(command)
    probe = json.loads(_run([
        "ffprobe", "-v", "error", "-select_streams", "a:0",
        "-show_entries", "stream=codec_name,channels,sample_rate",
        "-of", "json", str(output_path),
    ]))
    streams = probe.get("streams", [])
    if not streams:
        raise SpatialAudioError(f"Rendered {channels}-channel WAV has no audio stream.")
    stream = streams[0]
    if (
        stream.get("codec_name") != "pcm_s16le"
        or int(stream.get("channels", 0)) != channels
        or int(stream.get("sample_rate", 0)) != SAMPLE_RATE
    ):
        raise SpatialAudioError(f"Rendered {channels}-channel WAV has an unexpected PCM format.")


def render_spatial_audio_mix(
    cues: list[dict[str, Any]],
    duration_seconds: float,
    output_51_wav: str | Path,
    output_stereo_wav: str | Path,
    work_dir: str | Path,
    *,
    chunk_seconds: int = 5,
) -> dict[str, Any]:
    """Render project-owned cues into discrete 5.1 and 2.0 PCM masters.

    Cue fields: source_path, start_seconds, duration_seconds, from_azimuth,
    to_azimuth, gain_db, fade_in_ms, fade_out_ms, mode (point/ambience/stereo_bed),
    and optional lfe_send. A stereo bed stays in the front L/R channels. A point
    source moves between speakers using equal-power panning. Diffuse ambience
    feeds front L/R and both surround channels; it is not a height-channel mix.
    """
    if not math.isfinite(float(duration_seconds)) or not 0 < float(duration_seconds) <= 43_200:
        raise SpatialAudioError("Movie duration must be between 0 and 12 hours.")
    if chunk_seconds < 1 or chunk_seconds > 30:
        raise SpatialAudioError("Audio mixing chunk size must be between 1 and 30 seconds.")
    work = Path(work_dir)
    work.mkdir(parents=True, exist_ok=True)
    destination_51 = Path(output_51_wav)
    destination_stereo = Path(output_stereo_wav)
    destination_51.parent.mkdir(parents=True, exist_ok=True)
    destination_stereo.parent.mkdir(parents=True, exist_ok=True)
    movie_samples = int(math.ceil(float(duration_seconds) * SAMPLE_RATE))
    prepared = _prepare_cues(cues, float(duration_seconds), work)
    raw_51 = work / "mix-5.1.f32"
    raw_stereo = work / "mix-stereo.f32"
    peak_51 = 0.0
    peak_stereo = 0.0

    source_maps: list[np.memmap] = []
    lfe_maps: list[np.memmap | None] = []
    try:
        for cue in prepared:
            source = np.memmap(
                cue.raw_path, dtype=np.float32, mode="r",
                shape=(cue.sample_count, cue.source_channels),
            )
            source_maps.append(source)
            if cue.lfe_path:
                lfe_maps.append(np.memmap(cue.lfe_path, dtype=np.float32, mode="r"))
            else:
                lfe_maps.append(None)

        block_samples = chunk_seconds * SAMPLE_RATE
        with raw_51.open("wb") as out_51, raw_stereo.open("wb") as out_stereo:
            for block_start in range(0, movie_samples, block_samples):
                count = min(block_samples, movie_samples - block_start)
                mix = np.zeros((count, CHANNELS_51), dtype=np.float32)
                for cue_index, cue in enumerate(prepared):
                    cue_start = cue.start_sample
                    cue_end = cue_start + cue.sample_count
                    overlap_start = max(block_start, cue_start)
                    overlap_end = min(block_start + count, cue_end)
                    if overlap_end <= overlap_start:
                        continue
                    target_start = overlap_start - block_start
                    target_end = target_start + (overlap_end - overlap_start)
                    source_start = overlap_start - cue_start
                    source_end = source_start + (overlap_end - overlap_start)
                    values = np.asarray(
                        source_maps[cue_index][source_start:source_end], dtype=np.float32
                    )
                    envelope = _envelope(
                        source_start, source_end - source_start, cue.sample_count,
                        cue.fade_in_samples, cue.fade_out_samples,
                    )
                    values = values * envelope[:, None] * cue.gain
                    target = mix[target_start:target_end]
                    if cue.mode == "stereo_bed":
                        target[:, 0] += values[:, 0]
                        target[:, 1] += values[:, 1]
                    elif cue.mode == "ambience":
                        # Diffuse horizontal surround bed. No height/overhead claim.
                        target[:, 0] += values[:, 0] * 0.35
                        target[:, 1] += values[:, 0] * 0.35
                        target[:, 2] += values[:, 0] * 0.15
                        target[:, 4] += values[:, 0] * 0.70
                        target[:, 5] += values[:, 0] * 0.70
                    else:
                        progress = (
                            np.zeros(values.size, dtype=np.float32)
                            if cue.sample_count <= 1
                            else np.arange(source_start, source_end, dtype=np.float32) / float(cue.sample_count - 1)
                        )
                        azimuth = cue.from_azimuth + (cue.to_azimuth - cue.from_azimuth) * progress
                        indices, gains = _speaker_gains(azimuth)
                        mono_values = values[:, 0]
                        target[np.arange(values.size), indices[:, 0]] += mono_values * gains[:, 0]
                        target[np.arange(values.size), indices[:, 1]] += mono_values * gains[:, 1]
                    if cue.lfe_send > 0 and lfe_maps[cue_index] is not None:
                        lfe_source = lfe_maps[cue_index]
                        lfe_values = np.asarray(lfe_source[source_start:source_end], dtype=np.float32)
                        target[:, 3] += lfe_values * envelope * cue.gain * cue.lfe_send

                # Conventional 5.1 fold-down: centre and surround are attenuated
                # into their nearest stereo side; LFE is included conservatively.
                stereo = np.empty((count, 2), dtype=np.float32)
                stereo[:, 0] = mix[:, 0] + 0.70710678 * mix[:, 2] + 0.70710678 * mix[:, 4] + 0.5 * mix[:, 3]
                stereo[:, 1] = mix[:, 1] + 0.70710678 * mix[:, 2] + 0.70710678 * mix[:, 5] + 0.5 * mix[:, 3]
                peak_51 = max(peak_51, float(np.max(np.abs(mix), initial=0.0)))
                peak_stereo = max(peak_stereo, float(np.max(np.abs(stereo), initial=0.0)))
                out_51.write(mix.astype("<f4", copy=False).tobytes())
                out_stereo.write(stereo.astype("<f4", copy=False).tobytes())
    finally:
        for mmap in source_maps:
            mmap._mmap.close()
        for mmap in lfe_maps:
            if mmap is not None:
                mmap._mmap.close()

    # Convert and remove each large raw intermediate immediately to limit peak
    # scratch-disk usage on long films. Decoded cue cache files are no longer
    # needed after the mix has been committed to the two PCM masters.
    _raw_to_wav(raw_51, destination_51, 6, peak_51)
    raw_51.unlink(missing_ok=True)
    _raw_to_wav(raw_stereo, destination_stereo, 2, peak_stereo)
    raw_stereo.unlink(missing_ok=True)
    for cue in prepared:
        cue.raw_path.unlink(missing_ok=True)
        if cue.lfe_path:
            cue.lfe_path.unlink(missing_ok=True)
    return {
        "duration_seconds": float(duration_seconds),
        "sample_rate": SAMPLE_RATE,
        "audio_cues": len(prepared),
        "surround_channels": 6,
        "stereo_channels": 2,
        "surround_peak": peak_51,
        "stereo_peak": peak_stereo,
        "surround_layout": "5.1",
        "stereo_layout": "stereo",
    }
