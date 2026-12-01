"""#2126: LocalAgreement-2 commit of streaming ASR partials (TLWU_LA_COMMIT=1, default off). Words two consecutive
partials agree on are committed, the committed prefix never shrinks, and the final ASR of that segment forces them
as its prefix so only the rest is decoded. Fakes only (no model)."""
from __future__ import annotations

import contextlib

import numpy as np
import pytest

from tinglongwu import asr
from tinglongwu.asr import Transcript, join_prefix
from tinglongwu.pipeline import run
from tinglongwu.segment import Segmenter
from tinglongwu.stream import AgreementCommit, DraftEngine, la_commit_default

from test_draft_locks_2123 import _FinalMt, _Sink, _TwoSegments, _vad


@pytest.fixture(autouse=True)
def _no_flag(monkeypatch):
    monkeypatch.delenv("TLWU_LA_COMMIT", raising=False)


def test_local_agreement_commits_exactly_the_agreed_words_and_never_shrinks():
    c = AgreementCommit()
    script = [
        ("hello wor", ""),  # one hypothesis: nothing agreed yet
        ("hello world how", "hello"),  # "wor" != "world"
        ("hello world how are", "hello world how"),
        ("hello word who are you", "hello world how"),  # contradicts the commit: nothing new, nothing removed
        ("hello world how are you", "hello world how"),  # previous one disagreed with the commit: no agreement
        ("hello world how are you today", "hello world how are you"),
    ]
    seen = []
    for hyp, want in script:
        got = c.update(hyp)
        assert got == want, (hyp, got)
        seen.append(got.split())
    for a, b in zip(seen, seen[1:]):
        assert b[:len(a)] == a  # each commit extends the previous one


def test_local_agreement_cjk_commits_characters():
    c = AgreementCommit()
    assert c.update("你好世", cjk=True) == ""
    assert c.update("你好世界", cjk=True) == "你好世"
    assert c.update("你好世界我们", cjk=True) == "你好世界"


def test_local_agreement_flag_is_off_by_default(monkeypatch):
    assert la_commit_default() is False
    d = DraftEngine(None, None, None, lambda: None, "zh")
    assert d.commit is None and d.committed_for(0) is None
    monkeypatch.setenv("TLWU_LA_COMMIT", "1")
    assert DraftEngine(None, None, None, lambda: None, "zh").commit is not None


class _Renderer:
    import threading

    lock = threading.RLock()

    def draw(self, *a, **k):
        pass

    def clear(self):
        pass


class _PartialAsr:
    def __init__(self, hyps):
        self.hyps = list(hyps)

    def partial(self, audio):
        return Transcript(self.hyps.pop(0), "en", 0.0)


def test_local_agreement_draft_engine_records_commit_per_epoch():
    buf = [0, np.full(1600, 0.1, np.float32)]
    clock = [0.0]
    d = DraftEngine(_PartialAsr(["one two", "one two three", "one two three four"]), None, _Renderer(),
                    lambda: tuple(buf), "zh", interval=0.0, clock=lambda: clock[0], la_commit=True)
    for _ in range(3):
        buf[1] = np.concatenate([buf[1], np.full(1600, 0.1, np.float32)])
        assert d.tick()
    assert d.committed_for(0) == ("one two three", "en")
    assert d.committed_for(0) is None  # taken once


class _Seg:
    def __init__(self, text):
        self.text, self.no_speech_prob, self.avg_logprob = text, 0.1, -0.2


class _Model:
    def __init__(self, out):
        self.out, self.calls = out, []

    def transcribe(self, audio, **kw):
        self.calls.append(kw)
        return iter([_Seg(x) for x in self.out]), type("I", (), {"language": "en"})()


def _rec(out):
    r = asr.FasterWhisperRecognizer.__new__(asr.FasterWhisperRecognizer)
    r.model = _Model(out)
    r.lang, r._last, r.glossary, r.live = "en", "", None, False
    return r


def test_local_agreement_prefix_is_forced_and_joined_into_the_final_text():
    r = _rec(["are you today."])
    t = r.transcribe(np.zeros(16000, np.float32), prefix="hello world how")
    assert r.model.calls[0]["prefix"] == "hello world how"
    assert t.text == "hello world how are you today."
    r = _rec(["hello world"])
    r.transcribe(np.zeros(16000, np.float32))
    assert "prefix" not in r.model.calls[0]  # default path: the decode call is unchanged


def test_local_agreement_join_prefix():
    assert join_prefix(None, "a b") == "a b"
    assert join_prefix("a b", "a b c") == "a b c"  # an engine that echoes the prefix
    assert join_prefix("a b", "") == "a b"
    assert join_prefix("你好", "世界") == "你好世界"


class _CommitDraft:
    """DraftEngine stand-in that hands every segment a committed prefix."""

    def __init__(self):
        self.asked = []
        self.renderer = type("R", (), {"clear": lambda self: None})()
        self.last_first_draft = None

    @contextlib.contextmanager
    def final_section(self, kind="asr"):
        yield

    def committed_for(self, epoch):
        self.asked.append(epoch)
        return ("привет", "ru")

    def start(self, stop):
        pass

    def final_written(self, epoch=None):
        pass

    def flicker_line(self):
        return ""


class _PrefixAsr:
    supports_prefix = True
    lang = "ru"

    def __init__(self):
        self.prefixes = []

    def transcribe(self, audio, prefix=None):
        self.prefixes.append(prefix)
        return Transcript(join_prefix(prefix, "мир."), "ru", 0.0)


def test_local_agreement_pipeline_forces_the_segment_commit_into_final_asr():
    d, a, sink = _CommitDraft(), _PrefixAsr(), _Sink()
    run(_TwoSegments(), Segmenter(chunk=10.0, use_vad=True, step=0.25, vad_fn=_vad), a, _FinalMt(), sink,
        "zh", merger=None, audio_clock=True, draft=d)
    assert d.asked == [0, 1] and a.prefixes == ["привет", "привет"]
    assert sink.lines[0].original == "привет мир."  # committed words + the decoded rest
