"""#2123: with --stream, final ASR and final MT hold different model locks, so the next segment's ASR never queues
behind the previous line's MT (one shared lock made ru final lines 15 % slower at p50 on CPU, simul-baseline run
46625949138). Drafts still skip while a final of their own model is busy, and yield while any final is active."""
from __future__ import annotations

import contextlib
import io
import threading

import numpy as np

from tinglongwu.asr import Transcript
from tinglongwu.capture.base import SAMPLE_RATE, AudioSource
from tinglongwu.pipeline import run
from tinglongwu.segment import Segmenter
from tinglongwu.sink import Sink
from tinglongwu.stream import DraftEngine, DraftRenderer
from tinglongwu.translate import Translation


class _Asr:
    def __init__(self):
        self.calls = 0

    def partial(self, audio):
        self.calls += 1
        return Transcript("x y", "ru", 0.0)


class _Mt:
    def __init__(self):
        self.drafts = []

    def translate(self, text, src, tgt, **kw):
        return Translation(None, "譯" + text)

    def draft(self, text, src, tgt, **kw):
        self.drafts.append(text)
        return Translation(None, "譯" + text)


def _engine():
    state = {"live": (0, (np.ones(SAMPLE_RATE, np.float32) * 0.1))}
    eng = DraftEngine(_Asr(), _Mt(), DraftRenderer(io.StringIO(), columns=lambda: 80), lambda: state["live"], "zh",
                      clock=lambda: 0.0)
    return eng


def _enters_within(ctx, seconds=1.0) -> bool:
    got = threading.Event()

    def go():
        with ctx:
            got.set()

    th = threading.Thread(target=go, daemon=True)
    th.start()
    ok = got.wait(seconds)
    th.join(2)
    return ok


def test_final_asr_does_not_wait_for_final_mt():
    eng = _engine()
    with eng.final_section("mt"):  # line N is being translated
        assert _enters_within(eng.final_section("asr"))  # segment N+1 is transcribed meanwhile
    with eng.final_section("asr"):
        assert _enters_within(eng.final_section("mt"))


def test_final_of_one_model_still_waits_for_the_same_model():
    eng = _engine()
    with eng.final_section("mt"):
        assert not _enters_within(eng.final_section("mt"), 0.2)
    with eng.final_section("asr"):
        assert not _enters_within(eng.final_section("asr"), 0.2)


def test_drafts_skip_per_model_lock():
    eng = _engine()
    with eng.mt_lock:  # only the MT model is busy: the ASR partial still runs, the draft MT request stays queued
        assert eng.tick() and eng.asr.calls == 1
        assert eng.translate_pending() is False and eng._slot is not None
    assert eng.translate_pending() and eng.translator.drafts
    eng._next = -1.0
    eng.live = lambda: (0, np.ones(SAMPLE_RATE * 2, np.float32) * 0.1)
    with eng.asr_lock:
        assert eng.tick() is False and eng.asr.calls == 1


def test_drafts_yield_while_any_final_is_active():
    eng = _engine()
    with eng.final_section("mt"):
        assert eng.tick() is False and eng.asr.calls == 0


class _TwoSegments(AudioSource):
    """Two 0.4 s noise bursts separated by silence (fed as fast as the pipeline reads)."""

    def frames(self):
        rng = np.random.default_rng(0)
        f = SAMPLE_RATE // 20
        for _burst in range(2):
            for _ in range(8):
                yield rng.uniform(-0.2, 0.2, f).astype(np.float32)
            for _ in range(20):
                yield np.zeros(f, np.float32)


class _FinalAsr:
    def __init__(self):
        self.n = 0

    def transcribe(self, audio):
        self.n += 1
        return Transcript(f"привет мир номер {self.n}.", "ru", 0.0)


class _FinalMt:
    def translate(self, text, src, tgt, **kw):
        return Translation(None, "你好世界。")


class _Sink(Sink):
    def __init__(self):
        self.lines = []

    def write(self, r):
        self.lines.append(r)


def _vad(buf):  # energy VAD: one span over the samples above 0.01 (no Silero model needed)
    idx = np.flatnonzero(np.abs(buf) > 0.01)
    return [(int(idx[0]), int(idx[-1]) + 1)] if len(idx) else []


class _RecDraft:
    """DraftEngine stand-in: records which model each final section asked for."""

    def __init__(self):
        self.kinds = []
        self.renderer = type("R", (), {"clear": lambda self: None})()
        self.last_first_draft = None

    @contextlib.contextmanager
    def final_section(self, kind="asr"):
        self.kinds.append(kind)
        yield

    def start(self, stop):
        pass

    def final_written(self, epoch=None):
        pass

    def flicker_line(self):
        return ""


def test_pipeline_takes_the_asr_lock_for_asr_and_the_mt_lock_for_mt():
    d, sink = _RecDraft(), _Sink()
    run(_TwoSegments(), Segmenter(chunk=10.0, use_vad=True, step=0.25, vad_fn=_vad), _FinalAsr(), _FinalMt(), sink,
        "zh", merger=None, audio_clock=True, draft=d)
    assert len(sink.lines) == 2
    assert d.kinds.count("asr") == 2 and d.kinds.count("mt") == 2
