"""#2413: each saved line carries the recognizer's confidence and its name; unknown = no field, never 0."""
import json
import math
from types import SimpleNamespace

import numpy as np
import pytest

from tinglongwu import asr_gigaam, asr_vulkan
from tinglongwu.asr import Transcript
from tinglongwu.confidence import Score, merge_scores, score_of
from tinglongwu.gui import history
from tinglongwu.merge import SentenceMerger
from tinglongwu.pipeline import run
from tinglongwu.sink import JsonlSaveSink, Result, Sink

W = "faster-whisper/small"


class Quiet(Sink):
    def write(self, r):
        pass


def rows(path):
    return [json.loads(x) for x in path.read_text("utf-8").splitlines()]


def save(path, *results):
    s = JsonlSaveSink(Quiet(), path)
    for r in results:
        s.write(r)
    s.finish()
    s.f.close()
    return rows(path)


def test_saved_line_has_confidence_and_recognizer_name(tmp_path):
    r, _done = save(tmp_path / "a.jsonl", Result("ru", "привет", None, "你好", score=Score(math.log(0.5), W)))
    assert r["conf"] == 0.5 and r["asr"] == W


def test_unknown_confidence_is_left_out_and_never_zero(tmp_path):
    a, b, c, _done = save(tmp_path / "a.jsonl", Result("ru", "раз", None, "一"),
                          Result("ru", "два", None, "二", score=Score(None, W)),
                          Result("ru", "три", None, "三", score=Score(-50.0, W)))
    assert "conf" not in a and "asr" not in a
    assert "conf" not in b and b["asr"] == W
    assert c["conf"] > 0


def test_merged_score_is_the_mean_logprob_weighted_by_characters():
    s = merge_scores([(Score(-0.2, W), 30), (Score(-1.0, W), 10)])
    assert s.logprob == pytest.approx(-0.4) and s.recognizer == W


def test_merged_score_is_unknown_when_a_segment_has_none_or_the_recognizer_changed():
    assert merge_scores([(Score(-0.2, W), 3), (Score(None, W), 1)]) == Score(None, W)
    assert merge_scores([(Score(-0.2, W), 3), (Score(-0.2, "whisper.cpp/small"), 1)]) == Score()
    assert merge_scores([(None, 3)]) == Score() and merge_scores([]) == Score()


def test_score_of_reads_whisper_and_other_recognizers():
    rec = SimpleNamespace(asr_name=W)
    assert score_of(Transcript("x", "ru", avg_logprob=-0.3), rec) == Score(-0.3, W)
    assert score_of(Transcript("x", "ru"), rec) == Score(None, W)  # avg_logprob 0.0 = unknown
    assert score_of(Transcript("x", "ru", token_logprob=0.0), rec) == Score(0.0, W)  # a real score of 1.0
    assert score_of(Transcript("x", "ru", avg_logprob=float("nan")), object()) == Score()


def test_merger_says_how_much_of_a_line_each_segment_gave():
    m = SentenceMerger(min_words=0)
    assert m.add("Мы едем", "ru", 0.0, tag="a") == []
    one, two = m.add("домой. Там тепло.", "ru", 0.1, tag="b")
    assert (one.text, one.parts) == ("Мы едем домой.", (("a", 6), ("b", 6)))
    assert (two.text, two.parts) == ("Там тепло.", (("b", 9),))
    m.add("А завтра мы", "ru", 0.2, tag="c")
    m.add("снова", "ru", 0.3, tag="d")
    assert [u.parts for u in m.flush()] == [(("c", 9), ("d", 5))]


class Src:
    def __init__(self, n):
        self.n = n

    def frames(self):
        for _ in range(self.n):
            yield 0.1 * np.ones(16000, dtype=np.float32)

    def close(self):
        pass


class Whole:
    """One segment per second of audio."""

    def segments(self, frames):
        yield from frames


class Asr:
    asr_name = W

    def __init__(self, *said):
        self.said = list(said)

    def transcribe(self, audio):
        text, lp = self.said.pop(0)
        return Transcript(text, "ru", avg_logprob=lp)


class Mt:
    def translate(self, text, src, tgt):
        from tinglongwu.translate import Translation

        return Translation(None, f"<{text}>")


def run_saved(tmp_path, *said):
    sink = JsonlSaveSink(Quiet(), tmp_path / "s.jsonl")
    run(Src(len(said)), Whole(), Asr(*said), Mt(), sink, merger=SentenceMerger(min_words=3), audio_clock=True)
    sink.f.close()
    return rows(tmp_path / "s.jsonl")


def test_pipeline_scores_a_line_made_of_two_segments(tmp_path):
    (r,) = run_saved(tmp_path, ("завтра утром мы все едем", -0.1), ("на дачу в лес.", -0.7))
    assert r["src"] == "завтра утром мы все едем на дачу в лес."
    assert r["conf"] == pytest.approx(math.exp((-0.1 * 20 - 0.7 * 11) / 31), abs=1e-4) and r["asr"] == W


def test_pipeline_rescores_a_line_that_a_late_fragment_extends(tmp_path):
    (r,) = run_saved(tmp_path, ("Это папка для нашего.", -0.1), ("Проекта.", -0.9))
    assert r["src"] == "Это папка для нашего проекта."
    assert r["conf"] == pytest.approx(math.exp((-0.1 * 18 - 0.9 * 8) / 26), abs=1e-4)


def test_pipeline_leaves_out_an_unknown_score(tmp_path):
    (r,) = run_saved(tmp_path, ("Это была очень длинная строка.", 0.0))
    assert "conf" not in r and r["asr"] == W


def gigaam(tmp_path, result):
    d = tmp_path / asr_gigaam.MODEL_DIR
    d.mkdir()
    for n in asr_gigaam.FILES:
        (d / n).write_text("x")
    stream = SimpleNamespace(accept_waveform=lambda *_a: None, result=result)
    rec = SimpleNamespace(create_stream=lambda: stream, decode_stream=lambda _s: None)
    return asr_gigaam.GigaAMRecognizer(tmp_path, loader=lambda *_a: rec)


def test_gigaam_scores_a_line_with_its_token_scores(tmp_path):
    r = gigaam(tmp_path, SimpleNamespace(text="привет всем", tokens=["привет", " всем"], ys_log_probs=[-0.1, -0.5]))
    t = r.transcribe(np.zeros(16000, np.float32))
    assert score_of(t, r).logprob == pytest.approx(-0.3) and r.asr_name == "sherpa-onnx/gigaam-v3-ru"
    assert t.avg_logprob == 0.0  # Whisper's gates keep seeing "unknown"


def test_gigaam_without_token_scores_has_no_confidence(tmp_path):
    r = gigaam(tmp_path, SimpleNamespace(text="привет"))  # an older sherpa-onnx
    assert score_of(r.transcribe(np.zeros(16000, np.float32)), r).confidence is None


def test_whisper_cpp_line_gets_its_score_and_name(tmp_path):
    be = SimpleNamespace(transcribe=lambda *_a, **_k: ("привет", "ru", 0.0, -0.25))
    r = asr_vulkan.WhisperCppVulkanRecognizer(tmp_path, "small", "ru", pack_dir=tmp_path, backend_loader=lambda *_a: be)
    assert score_of(r.transcribe(np.zeros(16000, np.float32)), r) == Score(-0.25, "whisper.cpp/small")


def test_history_opens_old_and_new_transcripts(tmp_path):
    save(tmp_path / "new.jsonl", Result("ru", "привет", None, "你好", score=Score(-0.5, W)))
    old = {"t": 1.0, "wall": "2026-10-01T10:00:00+08:00", "side": "them", "lang": "ru", "src": "пока", "dst": "再見"}
    (tmp_path / "old.jsonl").write_text(json.dumps(old, ensure_ascii=False) + "\n", "utf-8")
    assert sorted((s.title, s.lines) for s in history.scan(tmp_path)) == [("пока", 1), ("привет", 1)]


def bench():
    import importlib.util
    from pathlib import Path

    p = Path(__file__).resolve().parents[1] / "scripts" / "bench" / "ru_confidence_bench.py"
    spec = importlib.util.spec_from_file_location("ru_confidence_bench", p)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_bench_table_compares_the_lowest_fifth_with_the_rest():
    b = bench()
    assert b.line_row("Ещё один тест.", "еще один текст", 0.5) == {"errors": 1, "words": 3, "conf": 0.5}
    rows = [{"errors": 5 if i < 2 else 1, "words": 10, "conf": 0.1 + i / 20} for i in range(10)]
    rows.append({"errors": 10, "words": 10, "conf": None})  # no score: counted in WER all only
    out = b.table([{"recognizer": W, "rows": rows}]).splitlines()[-1]
    assert "| 11 (1) | 25.5% | 50.0% | 10.0% | 5.0x |" in out
