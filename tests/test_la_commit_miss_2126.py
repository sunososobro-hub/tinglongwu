"""#2126 diagnosis: run 51333611853 forced no committed prefix in any final ASR call, and run 51400660287 lost every
A/B pair to exit code 134 ("terminate called without an active exception") under --stream. Each final ASR call under
TLWU_LA_COMMIT=1 that decodes without a prefix now logs why (with the segment's partial count), simul_baseline counts
the reasons per run, and the pipeline joins the draft thread before it returns. Fakes only (no model)."""
from __future__ import annotations

import importlib.util
import threading
import time
from pathlib import Path

import numpy as np
import pytest

from tinglongwu.asr import Transcript
from tinglongwu.pipeline import la_commit_miss, run
from tinglongwu.segment import Segmenter
from tinglongwu.stream import DraftEngine

from test_draft_locks_2123 import _FinalMt, _Sink, _TwoSegments, _vad
from test_local_agreement_commit_2126 import _CommitDraft, _PartialAsr, _PrefixAsr, _Renderer

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("simul_baseline_2126", ROOT / "scripts/bench/simul_baseline.py")
sb = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sb)


@pytest.fixture(autouse=True)
def _no_flag(monkeypatch):
    monkeypatch.delenv("TLWU_LA_COMMIT", raising=False)


def test_la_commit_miss_names_the_first_reason():
    a = _PrefixAsr()
    assert la_commit_miss(("x", "ru"), a, True, True) == "carry"
    assert la_commit_miss(("x", "ru"), a, False, True) == "catch-up"
    assert la_commit_miss(None, a, False, False) == "no-agree"
    assert la_commit_miss(("x", "ru"), object(), False, False) == "no-prefix-support"
    assert la_commit_miss(("x", "en"), a, False, False) == "lang"


def test_draft_engine_counts_partials_per_segment_until_its_final_asks():
    buf = [0, np.full(1600, 0.1, np.float32)]
    d = DraftEngine(_PartialAsr(["one", "two", "three"]), None, _Renderer(), lambda: tuple(buf), "zh",
                    interval=0.0, clock=lambda: 0.0, la_commit=True)
    for _ in range(3):
        buf[1] = np.concatenate([buf[1], np.full(1600, 0.1, np.float32)])
        assert d.tick()
    assert d.committed_for(0) is None and d.last_partials == 3  # three partials, no two agreed
    assert d.committed_for(0) is None and d.last_partials == 0  # taken once


class _NoCommitDraft(_CommitDraft):
    commit = object()  # the flag is on
    last_partials = 1

    def committed_for(self, epoch):
        self.asked.append(epoch)
        return None


def test_pipeline_logs_why_a_final_had_no_prefix():
    d, a, sink, log = _NoCommitDraft(), _PrefixAsr(), _Sink(), []
    run(_TwoSegments(), Segmenter(chunk=10.0, use_vad=True, step=0.25, vad_fn=_vad), a, _FinalMt(), sink,
        "zh", merger=None, audio_clock=True, draft=d, log=log.append)
    assert a.prefixes == [None, None]
    assert sum("la-commit none: no-agree (1 partials)" in m for m in log) == 2
    log.clear()
    run(_TwoSegments(), Segmenter(chunk=10.0, use_vad=True, step=0.25, vad_fn=_vad), a, _FinalMt(), _Sink(),
        "zh", merger=None, audio_clock=True, draft=_CommitDraft(), log=log.append)
    assert not any("la-commit none" in m for m in log)  # a forced prefix logs "chars forced" only
    assert sum("chars forced" in m for m in log) == 2


class _SlowPartialAsr:
    """A partial pass that is still running when the pipeline stops (as a CTranslate2 call at exit)."""

    def __init__(self):
        self.inside = threading.Event()

    def partial(self, audio):
        self.inside.set()
        time.sleep(0.5)
        return Transcript("x", "en", 0.0)


def test_draft_join_waits_for_the_pass_in_progress():
    buf = (0, np.full(16000, 0.1, np.float32))
    a = _SlowPartialAsr()
    d = DraftEngine(a, None, _Renderer(), lambda: buf, "zh", interval=0.0)
    stop = threading.Event()
    d.start(stop)
    assert a.inside.wait(5)
    stop.set()
    assert d.join(5) and not d._thread.is_alive()
    assert DraftEngine(a, None, _Renderer(), lambda: None, "zh").join(0) is True  # never started


class _JoinDraft(_CommitDraft):
    def __init__(self):
        super().__init__()
        self.joined = 0

    def join(self, timeout=None):
        self.joined += 1
        return True


def test_pipeline_joins_the_draft_thread_before_it_returns():
    d = _JoinDraft()
    run(_TwoSegments(), Segmenter(chunk=10.0, use_vad=True, step=0.25, vad_fn=_vad), _PrefixAsr(), _FinalMt(),
        _Sink(), "zh", merger=None, audio_clock=True, draft=d)
    assert d.joined == 1


def test_bench_counts_la_commit_reasons_per_run():
    lines = ["latency: la-commit 12 chars forced", "latency: la-commit none: no-agree (1 partials)",
             "latency: la-commit none: no-agree (3 partials)", "latency: la-commit none: catch-up (0 partials)",
             "latency: la-commit none: lang (2 partials)", "latency: asr 900 ms for 8.0 s of audio"]
    got = sb.la_commit_counts(lines)
    assert got == {"forced": 1, "none_no-agree": 2, "none_catch-up": 1, "none_carry": 0, "none_other": 1,
                   "partials": 1.5}
    assert sb.la_commit_counts(["latency: asr 900 ms for 8.0 s of audio"]) == {}  # flag off: no rows


def test_ab_table_shows_la_commit_rows_measured_in_the_test_arm_only():
    base = {"total": [4.0], "held": [], "wer": 10.0, "chrf": 30.0, "fragments": 0.0, "lines": 6}
    test = dict(base, total=[3.0], **sb.la_commit_counts(["latency: la-commit none: no-agree (1 partials)"] * 6))
    md = sb.ab_markdown("la-commit", "ru", [base], [test], 1)
    assert "|   no prefix: no two partials agreed, per run |  | 6.00 |  |  |" in md
    assert "| partials per segment at its final ASR call |  | 1.00 |  |  |" in md
    assert "| speech end -> final line p50, s | 4.00 | 3.00 | +1.00 | >= +0.5: met |" in md
