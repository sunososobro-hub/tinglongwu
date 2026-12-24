"""#2310: TLWU_ASR_FIT=1 makes the CPU engine encode a window just longer than the segment, not a full 30 s.

The real faster-whisper code runs (feature extractor, padding, decode loop, language detection); only the CTranslate2
model under it is a fake that records what the encoder receives. No model download."""
from __future__ import annotations

import types

import faster_whisper
import numpy as np
import pytest
from faster_whisper.feature_extractor import FeatureExtractor

import tinglongwu.asr as asr

FULL = 3000
SPECIAL = {"<|endoftext|>": 1, "<|startoftranscript|>": 2, "<|en|>": 3, "<|transcribe|>": 4, "<|translate|>": 5,
           "<|startoflm|>": 6, "<|startofprev|>": 7, "<|nospeech|>": 8, "<|notimestamps|>": 9}
WORD = 0  # any text token; timestamps start at 10


class FakeTokenizer:
    def token_to_id(self, token):
        return SPECIAL.get(token)

    def encode(self, text, add_special_tokens=False):
        return types.SimpleNamespace(ids=[WORD])

    def decode(self, ids, **kw):
        return " hello" if ids else ""


class FakeCT2:
    """Records the features of every encoder call."""

    is_multilingual = True
    device_index = [0]

    def __init__(self, device):
        self.device, self.seen = device, []

    def encode(self, features, to_cpu=False):
        self.seen.append(np.array(features))
        if self.device == "cuda":
            raise RuntimeError("Library cublas64_12.dll is not found")
        return "encoded"

    def detect_language(self, encoded):
        return [[("<|en|>", 0.9)]]

    def generate(self, encoded, prompts, **kw):
        return [types.SimpleNamespace(sequences_ids=[[WORD]], scores=[-0.1], no_speech_prob=0.0)]


class FakeWhisper(faster_whisper.WhisperModel):
    built: list = []

    def __init__(self, path, device="cpu", compute_type="int8", **kw):
        self.logger = faster_whisper.transcribe.get_logger()
        self.model, self.hf_tokenizer = FakeCT2(device), FakeTokenizer()
        self.feature_extractor = FeatureExtractor()
        self.input_stride, self.frames_per_second, self.tokens_per_second = 2, 100, 50
        self.time_precision, self.max_length = 0.02, 448
        FakeWhisper.built.append(self)


@pytest.fixture
def make(monkeypatch, tmp_path):
    monkeypatch.setattr(faster_whisper, "WhisperModel", FakeWhisper)
    monkeypatch.setattr(FakeWhisper, "built", [])
    monkeypatch.setattr(asr, "require", lambda p, *a, **k: p)
    monkeypatch.setattr(asr, "resolve_device", lambda choice: choice)
    monkeypatch.setattr(asr, "asr_compute_type", lambda dev, *a, **k: "int8")
    monkeypatch.setattr(asr, "cpu_fallback_settings", lambda b, t, **k: (2, 4))
    monkeypatch.delenv("TLWU_ASR_FIT_MARGIN", raising=False)

    def _make(fit, device="cpu", **kw):
        if fit is None:
            monkeypatch.delenv("TLWU_ASR_FIT", raising=False)
        else:
            monkeypatch.setenv("TLWU_ASR_FIT", fit)
        return asr.FasterWhisperRecognizer(tmp_path, device=device, **kw)

    return _make


def tone(seconds: float) -> np.ndarray:
    n = int(seconds * asr.SAMPLE_RATE)
    return (0.1 * np.sin(2 * np.pi * 440 * np.arange(n) / asr.SAMPLE_RATE)).astype(np.float32)


CALLS = {
    "transcribe": (dict(lang="en"), lambda r, a: r.transcribe(a)),
    "partial": (dict(lang="en"), lambda r, a: r.partial(a)),
    "detect_language": (dict(lang="en"), lambda r, a: r.detect_language(a)),
    "auto": (dict(lang="auto"), lambda r, a: r.transcribe(a)),  # detection, then the decode
    "candidates": (dict(lang="auto", candidates=("en", "ru")), lambda r, a: r.transcribe(a)),
}


def run(rec, call, seconds):
    assert CALLS[call][1](rec, tone(seconds))
    return rec.model.model.seen


@pytest.mark.parametrize("seconds,frames", [
    (0.0, 500), (1.0, 500), (3.0, 500), (3.01, 502), (9.1, 1110), (10.0, 1200), (27.99, 3000), (28.0, 3000),
    (30.0, 3000), (45.0, 3000)])
def test_fit_frames(monkeypatch, seconds, frames):
    monkeypatch.delenv("TLWU_ASR_FIT_MARGIN", raising=False)
    assert asr.fit_frames(seconds) == frames


def test_fit_margin_from_env(monkeypatch):
    monkeypatch.setenv("TLWU_ASR_FIT_MARGIN", "4.5")
    assert asr.fit_frames(10.0) == 1450
    monkeypatch.setenv("TLWU_ASR_FIT_MARGIN", "nonsense")
    assert asr.fit_frames(10.0) == 1200


@pytest.mark.parametrize("call", CALLS)
@pytest.mark.parametrize("seconds", [0.6, 3.0, 3.005, 8.0, 12.34, 27.5])
def test_fit_on_encodes_at_most_the_window_and_all_of_the_speech(make, call, seconds):
    rec, today = make("1", **CALLS[call][0]), make(None, **CALLS[call][0])
    fitted, full = run(rec, call, seconds), run(today, call, seconds)
    assert len(fitted) == len(full) >= 1
    for f, t in zip(fitted, full):
        n = f.shape[-1]
        assert n <= asr.fit_frames(seconds) and n % 2 == 0
        assert np.array_equal(f, t[..., :n]) and not t[..., n:].any()  # only padding was cut


@pytest.mark.parametrize("call", CALLS)
@pytest.mark.parametrize("seconds", [28.0, 29.5])
def test_fit_on_long_segment_is_encoded_as_today(make, call, seconds):
    fitted = run(make("1", **CALLS[call][0]), call, seconds)
    full = run(make(None, **CALLS[call][0]), call, seconds)
    assert [f.shape for f in fitted] == [(1, 80, FULL)] * len(full)
    assert all(np.array_equal(f, t) for f, t in zip(fitted, full))


def test_fit_on_second_window_of_a_long_file_is_fitted(make):
    seen = run(make("1", lang="en"), "transcribe", 40.0)
    assert [f.shape[-1] for f in seen] == [FULL, 1200]  # 30 s, then the remaining 10 s + margin


@pytest.mark.parametrize("fit", [None, "", "0"])
@pytest.mark.parametrize("call", CALLS)
def test_fit_off_is_the_library_unchanged(make, call, fit):
    rec = make(fit, **CALLS[call][0])
    assert "encode" not in vars(rec.model)
    assert all(f.shape == (1, 80, FULL) for f in run(rec, call, 3.0))


def test_fit_survives_the_cpu_rebuild_and_leaves_cuda_alone(make):
    rec = make("1", device="cuda", lang="en")
    assert rec.transcribe(tone(3.0)).text == "hello"  # the GPU decode fails, the CPU rebuild answers
    gpu, cpu = FakeWhisper.built
    assert (gpu.model.device, cpu.model.device) == ("cuda", "cpu")
    assert [f.shape[-1] for f in gpu.model.seen] == [FULL]
    assert [f.shape[-1] for f in cpu.model.seen] == [500]


def test_fit_applies_when_the_gpu_model_does_not_load(make, monkeypatch):
    init = FakeWhisper.__init__

    def no_gpu(self, path, device="cpu", **kw):
        if device == "cuda":
            raise RuntimeError("CUDA failed with error out of memory")
        init(self, path, device=device, **kw)

    monkeypatch.setattr(FakeWhisper, "__init__", no_gpu)
    assert run(make("1", device="cuda", lang="en"), "transcribe", 3.0)[0].shape[-1] == 500
