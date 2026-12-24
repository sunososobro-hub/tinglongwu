"""#2319 (spike, TLWU_SPEC_ASR=1): the pipeline decodes the tentative segment during the pause, uses the result at
the real cut when epoch and speech end match, and otherwise discards it with the recognizer state put back."""
import threading
import time

import numpy as np

from tinglongwu.asr import Transcript
from tinglongwu.capture.base import AudioSource
from tinglongwu.pipeline import run
from tinglongwu.sink import Sink

SR = 16000


class OneFrame(AudioSource):
    def frames(self):
        yield np.zeros(160, np.float32)

    def close(self):
        pass


def speech(sec, v=0.5):
    return np.full(int(sec * SR), v, np.float32)


class Scripted:
    """Fake segmenter: plays ("tent", audio, epoch, end) / ("cut", audio, epoch, end) events in order."""

    def __init__(self, events, gate=None):
        self.events, self.gate = events, gate
        self.on_tentative = None
        self.epoch = 0
        self.last_forced, self.last_pause, self.last_trail, self.last_speech_end = False, 0.6, 0, None

    def segments(self, frames):
        for _ in frames:
            pass
        for kind, audio, ep, end in self.events:
            if kind == "tent":
                if self.on_tentative is not None:
                    self.on_tentative(audio, ep, end)
                if self.gate is not None:  # let the consumer reach the tentative item before the cut arrives
                    self.gate.wait(2)
                    self.gate.clear()
                continue
            self.epoch, self.last_speech_end = ep + 1, end
            yield audio


class Rec:
    """Fake recognizer with the state the real one keeps (prompt, locked language, cut tail, heard terms)."""

    class Gloss:
        def __init__(self):
            self.recent = []

    def __init__(self, texts, done=None):
        self.texts, self.calls, self.done = list(texts), [], done
        self._last, self.lang, self._tail = "", None, None
        self.glossary = self.Gloss()

    def transcribe(self, audio):
        text = self.texts.pop(0)
        self.calls.append((len(audio), self._last, self.lang, list(self.glossary.recent)))
        self._last, self.lang = text, "en"
        self.glossary.recent = [text] + self.glossary.recent
        if self.done is not None:
            self.done.set()
        return Transcript(text, "en", 0.0)

    def pop_tail(self):
        tail, self._tail = self._tail, None
        return tail


class Lines(Sink):
    def __init__(self):
        self.out = []

    def write(self, r):
        self.out.append(r.original)


def _run(events, texts, monkeypatch, on=True, gated=True):
    if on:
        monkeypatch.setenv("TLWU_SPEC_ASR", "1")
    else:
        monkeypatch.delenv("TLWU_SPEC_ASR", raising=False)
    gate = threading.Event() if gated else None
    rec, sink, log = Rec(texts, gate), Lines(), []
    run(OneFrame(), Scripted(events, gate), rec, None, sink, log=log.append)
    return rec, sink.out, log


def test_spec_asr_used_once_when_the_speaker_really_stopped(monkeypatch):
    a = speech(2.0)
    rec, out, log = _run([("tent", a[:-1600], 0, 32000), ("cut", a, 0, 32000)], ["hello there"], monkeypatch)
    assert out == ["hello there"]
    assert len(rec.calls) == 1 and rec.calls[0][0] == len(a) - 1600  # the tentative audio, decoded once
    assert "latency: spec-asr used" in log and "latency: spec-asr started 1 used 1" in log


def test_spec_asr_discarded_when_speech_went_on_and_state_is_restored(monkeypatch):
    a, b = speech(2.0), speech(3.0)
    rec, out, log = _run([("tent", a, 0, 32000), ("cut", b, 0, 48000)], ["wrong guess", "the real line"],
                         monkeypatch)
    assert out == ["the real line"]
    assert len(rec.calls) == 2 and rec.calls[1][0] == len(b)
    # the final decode saw the state from before the tentative one: no prompt, no locked language, no heard terms
    assert rec.calls[1][1:] == ("", None, [])
    assert "latency: spec-asr started 1 used 0" in log


def test_spec_asr_speech_resumes_into_a_second_pause(monkeypatch):
    a, b = speech(1.0), speech(2.5)
    events = [("tent", a, 0, 16000), ("tent", b[:-800], 0, 40000), ("cut", b, 0, 40000)]
    rec, out, log = _run(events, ["first try", "full sentence"], monkeypatch)
    assert out == ["full sentence"]
    assert len(rec.calls) == 2 and rec.calls[1][1:] == ("", None, [])  # the first try left no trace
    assert "latency: spec-asr started 2 used 1" in log


def test_spec_asr_kept_decode_without_a_cut_is_rolled_back_at_the_end(monkeypatch):
    rec, out, log = _run([("tent", speech(1.0), 0, 16000)], ["never cut"], monkeypatch)
    assert out == [] and (rec._last, rec.lang, rec.glossary.recent) == ("", None, [])
    assert "latency: spec-asr started 1 used 0" in log


def test_spec_asr_budget_cut_tentative_is_not_used(monkeypatch):
    class TailRec(Rec):
        def transcribe(self, audio):
            t = super().transcribe(audio)
            if len(self.calls) == 1:
                self._tail = audio[-8000:]
            return t

    monkeypatch.setenv("TLWU_SPEC_ASR", "1")
    a, gate = speech(2.0), threading.Event()
    rec, sink = TailRec(["cut short", "whole line"], gate), Lines()
    run(OneFrame(), Scripted([("tent", a, 0, 32000), ("cut", a, 0, 32000)], gate), rec, None, sink)
    assert sink.out == ["whole line"] and rec.calls[1][1:] == ("", None, [])


def test_spec_asr_off_is_unchanged(monkeypatch):
    a = speech(2.0)
    rec, out, log = _run([("tent", a[:-1600], 0, 32000), ("cut", a, 0, 32000)], ["hello there"], monkeypatch,
                         on=False, gated=False)
    assert out == ["hello there"] and len(rec.calls) == 1 and rec.calls[0][0] == len(a)
    assert not any("spec-asr" in m for m in log)


def test_spec_asr_stop_during_a_tentative_decode_ends_the_run(monkeypatch):
    monkeypatch.setenv("TLWU_SPEC_ASR", "1")
    stop, started = threading.Event(), threading.Event()

    class SlowRec(Rec):
        def transcribe(self, audio):
            started.set()
            time.sleep(0.5)
            return super().transcribe(audio)

    class Live(AudioSource):
        def frames(self):
            while not stop.is_set():
                time.sleep(0.02)
                yield np.zeros(320, np.float32)

        def close(self):
            pass

    class Seg(Scripted):
        def segments(self, frames):
            for i, _ in enumerate(frames):
                if i == 2:
                    self.on_tentative(speech(1.0), 0, 16000)

    rec = SlowRec(["late"])
    th = threading.Thread(target=run, args=(Live(), Seg([]), rec, None, Lines()), kwargs={"stop_event": stop},
                          daemon=True)
    th.start()
    assert started.wait(3)
    stop.set()
    th.join(3)
    assert not th.is_alive()
    assert (rec._last, rec.lang) == ("", None)  # the kept decode was rolled back at Stop
