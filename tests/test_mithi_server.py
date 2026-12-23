import wave
from pathlib import Path

import numpy as np
import pytest

from tools.mithi_server import MAX_TEXT_CHARS, MithiRuntime, wav_file_to_pcm16


def write_wav(path: Path, samples: np.ndarray, sample_rate: int = 24000):
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(sample_rate)
        wav.writeframes(samples.astype("<i2").tobytes())


def test_wav_file_to_pcm16_returns_expected_raw_audio(tmp_path: Path):
    path = tmp_path / "sample.wav"
    samples = np.array([0, 1000, -1000, 32767, -32768], dtype=np.int16)
    write_wav(path, samples)
    pcm = wav_file_to_pcm16(path)
    assert pcm == samples.astype("<i2").tobytes()


def test_wav_file_to_pcm16_rejects_non_24khz_audio(tmp_path: Path):
    path = tmp_path / "wrong-rate.wav"
    write_wav(path, np.zeros(100, dtype=np.int16), 16000)
    with pytest.raises(RuntimeError, match="expected 24000 Hz"):
        wav_file_to_pcm16(path)


def test_mithi_runtime_checks_model_folder_before_loading(tmp_path: Path):
    runtime = MithiRuntime(tmp_path)
    with pytest.raises(FileNotFoundError, match="install-local-tts.bat"):
        runtime.load()


def test_mithi_runtime_rejects_unknown_voice_before_inference(tmp_path: Path):
    runtime = MithiRuntime(tmp_path)
    with pytest.raises(ValueError, match="Unknown Mithi Edge voice"):
        runtime.synthesize("hello", "en", "unknown")


def test_mithi_runtime_rejects_oversized_text_before_inference(tmp_path: Path):
    runtime = MithiRuntime(tmp_path)
    with pytest.raises(ValueError, match="per-request limit"):
        runtime.synthesize("x" * (MAX_TEXT_CHARS + 1), "en", "siddhant")
