"""#2123: a --stream draft pass is skipped when the segment only grew by silence since the last pass. Such a decode
adds no words, and it is the one that holds the ASR model when the VAD cuts the segment, so the final ASR of that
segment queued behind it (ru final lines +11 % p50 / +42 % p95 with drafts, simul-baseline run 46637307615)."""
from __future__ import annotations

import io

import numpy as np

from tinglongwu.asr import Transcript
from tinglongwu.capture.base import SAMPLE_RATE
from tinglongwu.stream import DraftEngine, DraftRenderer
from tinglongwu.translate import Translation


class _Asr:
    def __init__(self):
        self.calls = 0

    def partial(self, audio):
        self.calls += 1
        return Transcript("privet mir", "ru", 0.0)


class _Mt:
    def translate(self, text, src, tgt, **kw):
        return Translation(None, "譯" + text)

    def draft(self, text, src, tgt, **kw):
        return Translation(None, "譯" + text)


def _speech(s: float) -> np.ndarray:
    return np.ones(int(SAMPLE_RATE * s), np.float32) * 0.1


def _silence(s: float) -> np.ndarray:
    return np.zeros(int(SAMPLE_RATE * s), np.float32)


def _engine():
    st = {"live": (0, _speech(1.0)), "t": 0.0}
    asr = _Asr()
    eng = DraftEngine(asr, _Mt(), DraftRenderer(io.StringIO(), columns=lambda: 80), lambda: st["live"], "zh",
                      clock=lambda: st["t"])
    return eng, asr, st


def _later(st, audio):
    st["t"] += 1.0  # past DRAFT_INTERVAL
    st["live"] = (st["live"][0], audio)


def test_silence_only_growth_skips_the_decode():
    eng, asr, st = _engine()
    assert eng.tick() and asr.calls == 1
    _later(st, np.concatenate([_speech(1.0), _silence(0.5)]))
    assert eng.tick() is False
    assert asr.calls == 1
    assert not eng.asr_lock.locked()


def test_speech_after_the_pause_decodes_again():
    eng, asr, st = _engine()
    eng.tick()
    _later(st, np.concatenate([_speech(1.0), _silence(0.5)]))
    eng.tick()
    _later(st, np.concatenate([_speech(1.0), _silence(0.5), _speech(0.4)]))
    assert eng.tick() and asr.calls == 2


def test_new_speech_since_last_pass_still_decodes():
    eng, asr, st = _engine()
    eng.tick()
    _later(st, _speech(1.6))
    assert eng.tick() and asr.calls == 2


def test_new_segment_ending_in_silence_still_gets_its_first_pass():
    eng, asr, st = _engine()
    eng.tick()
    st["t"] += 1.0
    st["live"] = (1, np.concatenate([_speech(1.0), _silence(0.5)]))
    assert eng.tick() and asr.calls == 2
