"""#2123 diagnosis (owner 2026-12-09: no timing fix before these numbers): with --stream, each final ASR section
reports how long it waited on a draft ASR pass's lock and how many seconds a draft MT ran while it held the model
(CPU contention). The numbers reach the --latency-jsonl record and the simul-baseline table; no timing changes."""
from __future__ import annotations

import io
import threading
import time

import numpy as np

from tinglongwu.capture.base import SAMPLE_RATE
from tinglongwu.pipeline import _record
from tinglongwu.stream import DraftEngine, DraftRenderer
from tinglongwu.translate import Translation

from tests.test_draft_locks_2123 import _Asr


def _engine(mt):
    state = {"live": (0, np.ones(SAMPLE_RATE, np.float32) * 0.1)}
    eng = DraftEngine(_Asr(), mt, DraftRenderer(io.StringIO(), columns=lambda: 80), lambda: state["live"], "zh",
                      clock=lambda: 0.0)
    now = [0.0]
    eng.wall = lambda: now[0]
    return eng, now


class _Mt:
    def translate(self, text, src, tgt, **kw):
        return Translation(None, "譯" + text)


def test_final_asr_records_its_wait_on_the_draft_asr_lock():
    eng, now = _engine(_Mt())
    eng.asr_lock.acquire()  # a draft ASR pass holds the model

    def final():
        with eng.final_section("asr"):
            now[0] += 0.25  # the final ASR call itself

    th = threading.Thread(target=final, daemon=True)
    th.start()
    for _ in range(200):  # the final is queued on the lock
        if eng.final_waiting:
            break
        time.sleep(0.005)
    time.sleep(0.05)
    now[0] = 0.5  # the draft pass ends 0.5 s later
    eng.asr_lock.release()
    th.join(2)
    got = eng.last_final["asr"]
    assert abs(got["wait"] - 0.5) < 1e-9 and abs(got["held"] - 0.25) < 1e-9 and got["other_draft"] == 0.0


def test_final_asr_counts_a_draft_mt_running_during_it():
    eng = None

    class _SlowDraftMt(_Mt):
        def draft(self, text, src, tgt, **kw):
            now[0] += 0.1  # draft MT already running before the final starts
            with eng.final_section("asr"):  # the next segment's final ASR runs meanwhile (other model, no lock)
                now[0] += 0.3
            now[0] += 0.2
            return Translation(None, "譯" + text)

    eng, now = _engine(_SlowDraftMt())
    assert eng.tick() and eng.translate_pending()
    got = eng.last_final["asr"]
    assert got["wait"] == 0.0 and abs(got["held"] - 0.3) < 1e-9 and abs(got["other_draft"] - 0.3) < 1e-9
    assert abs(eng.draft_busy("mt") - 0.6) < 1e-9 and eng.draft_busy("asr") == 0.0


def test_final_asr_without_drafts_running_reports_zero():
    eng, now = _engine(_Mt())
    with eng.final_section("asr"):
        now[0] += 1.0
    assert eng.last_final["asr"] == {"wait": 0.0, "held": 1.0, "other_draft": 0.0}


def _item(marks):
    return ("привет", "ru", 0, 10.0, 0.0, 0.0, marks, None)


def test_latency_record_carries_the_diagnosis_only_with_drafts():
    plain = _record(_item((1.0, 2.0, 4.0)), 12.0)
    assert plain["asr"] == 2.0 and "asr_lock_wait" not in plain
    rec = _record(_item((1.0, 2.0, 4.0, {"wait": 0.75, "held": 1.25, "other_draft": 0.5})), 12.0)
    assert rec["asr"] == 2.0 and rec["total"] == 11.0
    assert (rec["asr_lock_wait"], rec["asr_call"], rec["asr_draft_mt"]) == (0.75, 1.25, 0.5)


def test_simul_baseline_table_reports_the_diagnosis_rows(tmp_path):
    import importlib.util
    from pathlib import Path

    spec = importlib.util.spec_from_file_location(
        "simul_baseline", Path(__file__).resolve().parents[1] / "scripts" / "bench" / "simul_baseline.py")
    sb = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(sb)
    p = tmp_path / "run01.jsonl"
    p.write_text('{"total": 2.0, "asr": 1.0, "asr_lock_wait": 0.4, "asr_call": 0.6, "asr_draft_mt": 0.3}\n'
                 '{"total": 3.0, "asr": 1.0}\n', encoding="utf-8")
    s = sb.summarize(sb.load([p]))
    assert s["asr_lock_wait"] == {"n": 1, "p50": 0.4, "p95": 0.4} and s["asr_draft_mt"]["p50"] == 0.3
    md = sb.markdown(s, "ru stream")
    assert "final asr: wait on draft asr lock | 1 | 0.40 | 0.40 |" in md
