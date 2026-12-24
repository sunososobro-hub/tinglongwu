"""#2384: GigaAM decodes with the spelled-acronym hotwords under beam search, and falls back to greedy when the
installed sherpa-onnx refuses them (stub sherpa-onnx, no download)."""
import importlib.util
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace

import pytest

from tinglongwu import asr_gigaam as g

# a tiny tokens.txt in the model's layout: ids in BPE merge order, joins listed before the letters they come from
TOKENS = ["<unk>", "▁", "▁C", "PU", "▁A", "P", "I", "C", "U", "S", "B", "D", "A", "<blk>"]
SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "bench" / "ru_gigaam_bench.py"


@pytest.fixture
def model(tmp_path):
    d = tmp_path / g.MODEL_DIR
    d.mkdir()
    for n in g.FILES:
        (d / n).write_bytes(b"x")
    (d / "tokens.txt").write_text("".join(f"{t} {i}\n" for i, t in enumerate(TOKENS)), encoding="utf-8")
    return tmp_path


class Sherpa(ModuleType):
    """Records every from_transducer call and the hotwords file it was given; `refuse` makes beam search raise."""

    def __init__(self, refuse=None):
        super().__init__("sherpa_onnx")
        self.calls, self.files = [], []
        outer = self

        class OfflineRecognizer:
            @staticmethod
            def from_transducer(**kw):
                outer.calls.append(kw)
                if kw.get("hotwords_file"):
                    outer.files.append(Path(kw["hotwords_file"]).read_text(encoding="utf-8"))
                    if refuse is not None:
                        raise refuse
                return SimpleNamespace(method=kw["decoding_method"])

        self.OfflineRecognizer = OfflineRecognizer


def build(monkeypatch, model, sherpa, **kw):
    monkeypatch.setitem(sys.modules, "sherpa_onnx", sherpa)
    monkeypatch.setattr("tinglongwu.speaker_pylib.activate", lambda d: None)
    return g.GigaAMRecognizer(model, threads=2, **kw)


@pytest.mark.parametrize("word,want", [("CPU", ["▁C", "PU"]), ("API", ["▁A", "P", "I"]), ("USB", ["▁", "U", "S", "B"])])
def test_bpe_joins_in_vocabulary_order(word, want):
    assert g.bpe(word, {t: i for i, t in enumerate(TOKENS)}) == want


def test_bpe_none_for_a_letter_the_model_lacks():
    assert g.bpe("JSON", {t: i for i, t in enumerate(TOKENS)}) is None


def test_hotword_lines_skip_comments_and_unspellable(model, tmp_path):
    hw = tmp_path / "hw.txt"
    hw.write_text("# comment\nCPU\n\nJSON  # no J in this model\nUSB\n", encoding="utf-8")
    assert g.hotword_lines(model / g.MODEL_DIR / "tokens.txt", hw) == ["▁C PU", "▁ U S B"]


def test_shipped_list_is_acronyms_only():
    words = [w for w in (x.split("#")[0].strip() for x in g.HOTWORDS.read_text(encoding="utf-8").splitlines()) if w]
    assert len(words) >= 30 and all(w.isascii() and w.isupper() for w in words)


def test_beam_search_with_hotwords_by_default(monkeypatch, model):
    sh = Sherpa()
    rec = build(monkeypatch, model, sh)
    kw = sh.calls[-1]
    assert rec._rec.method == "modified_beam_search" and len(sh.calls) == 1
    assert (kw["hotwords_score"], kw["modeling_unit"], kw["max_active_paths"]) == (1.0, "cjkchar", g.BEAM_PATHS)
    assert "▁C PU\n" in sh.files[0] and "▁A P I\n" in sh.files[0]
    assert not Path(kw["hotwords_file"]).exists()  # the temporary list is gone once the model is loaded


def test_greedy_when_hotwords_off(monkeypatch, model):
    sh = Sherpa()
    rec = build(monkeypatch, model, sh, hotwords=None)
    assert rec._rec.method == "greedy_search" and "hotwords_file" not in sh.calls[-1]


@pytest.mark.parametrize("err", [TypeError("unexpected keyword argument 'hotwords_file'"), RuntimeError("bad hotwords")])
def test_refused_hotwords_fall_back_to_greedy(monkeypatch, model, err):
    sh = Sherpa(refuse=err)
    monkeypatch.setitem(sys.modules, "sherpa_onnx", sh)
    monkeypatch.setattr("tinglongwu.speaker_pylib.activate", lambda d: None)
    said = []
    rec = g.make(SimpleNamespace(lang="ru", cpu_threads=2), model, say=said.append)
    assert rec._rec.method == "greedy_search" and len(sh.calls) == 2
    assert said == ["tlwu: speech model GigaAM v3 (Russian) on CPU"]  # no error line, the session just runs
    assert not Path(sh.calls[0]["hotwords_file"]).exists()


def test_no_spellable_hotword_means_greedy(monkeypatch, model, tmp_path):
    hw = tmp_path / "hw.txt"
    hw.write_text("JSON\n", encoding="utf-8")
    sh = Sherpa()
    rec = build(monkeypatch, model, sh, hotwords=hw)
    assert rec._rec.method == "greedy_search"


@pytest.fixture(scope="module")
def bench():
    spec = importlib.util.spec_from_file_location("ru_gigaam_bench", SCRIPT)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def test_bench_counts_acronyms_and_lines_worse_than_greedy(bench):
    def run(engine, asr):
        rows = [{"id": "m1", "take": 0, "ref_text": "мы начали встречу вовремя", "asr": asr[0], "terms": []},
                {"id": "acr-api-0", "take": 0, "ref_text": "Документация к API", "asr": asr[1], "terms": [],
                 "acronym": "API"},
                {"id": "acr-none-0", "take": 0, "ref_text": "Ай, забыл", "asr": asr[2], "terms": [], "acronym": None}]
        return {"engine": engine, "takes": 1, "rows": [dict(r, asr_s=0.1, audio_s=1.0, zh="") for r in rows]}

    greedy = run("gigaam-greedy", ["мы начали встречу вовремя", "документация к эйпиай", "Ай, забыл"])
    beam = run("gigaam", ["встречу вовремя", "Документация к API", "IP, забыл"])
    s = bench.summary(beam)
    assert (s["acr_hits"], s["acr_said"], s["acr_false"], s["acr_quiet"], s["acr_false_meeting"]) == (1, 1, 1, 1, 0)
    assert bench.summary(greedy)["acr_hits"] == 0
    assert bench.worse_lines(beam, greedy) == [2]
    assert s["wer"] == 0.5  # acronym lines are not meeting lines
    table = bench.tables([greedy, beam])
    assert "| gigaam | 1 of 1 | 1 of 1 | 0 | 1 of 1 | 2 | 1 of 1 | 2 |" in table
    assert "| gigaam-greedy | 0 of 1 | 0 of 1 | 0 | n/a | n/a | n/a | n/a |" in table


def test_bench_lines_include_the_acronym_set(bench, monkeypatch):
    monkeypatch.setattr(bench.mab, "lines", lambda: [{"id": "m", "ref_text": "да", "terms": []}])
    lines = bench.all_lines()
    acr = [r for r in lines if "acronym" in r]
    assert len(acr) == len(bench.acr.ACRONYMS) + len(bench.acr.DISTRACTORS)
    assert all(r["say"] != r["ref_text"] for r in acr if r["acronym"])


def test_beam_paths_reach_sherpa(monkeypatch, model):
    sh = Sherpa()
    build(monkeypatch, model, sh)
    build(monkeypatch, model, sh, beam_paths=8)
    assert [c["max_active_paths"] for c in sh.calls] == [g.BEAM_PATHS, 8]


def test_bench_table_lists_the_lines_worse_than_greedy(bench):
    def run(engine, texts):
        rows = [{"id": f"m{i}", "take": 0, "ref_text": "мы начали встречу вовремя", "asr": t, "terms": [],
                 "asr_s": 0.1, "audio_s": 1.0, "zh": ""} for i, t in enumerate(texts)]
        return {"engine": engine, "takes": 1, "rows": rows}

    greedy = run("gigaam-greedy", ["мы начали встречу вовремя", "мы начали встречу вовремя"])
    beam = run("gigaam", ["встречу вовремя", "мы начали | встречу"])
    assert bench.worse_detail(beam, greedy) == [
        "| gigaam | 0 | m0 | +2 | мы начали встречу вовремя | мы начали встречу вовремя | встречу вовремя |"]
    assert bench.worse_detail(greedy, greedy) == []
    table = bench.tables([greedy, beam])
    assert "| recognizer | take | line | edits | reference | greedy | this recognizer |" in table
    assert "| gigaam | 0 | m0 | +2 |" in table and "m1" not in table
    assert "this recognizer" not in bench.tables([greedy, greedy | {"engine": "gigaam-raw"}])


def test_lost_words_counts_dropped_words_not_insertions(bench):
    # The one line of bench run 51561183189 that beam made 2 edits worse: a word inserted and an ending changed,
    # but only one word greedy had right is gone.
    ref = "Хеш-функция для подписи прошивки уже выбрана."
    greedy = "Хэш-функция для подписи прошивки уже выбрана."
    beam = "Хэш-функция для подписи в прошивке уже выбрана."
    assert bench.lost_words(ref, greedy, beam) == 1
    assert bench.lost_words("мы начали встречу вовремя", "мы начали встречу вовремя", "встречу вовремя") == 2
    assert bench.lost_words("да да нет", "да да нет", "да нет нет") == 1  # repeated words counted per copy
    assert bench.lost_words("мы начали", "мы", "мы начали") == 0  # a word greedy missed is not lost


def test_bench_table_counts_lines_losing_words(bench):
    def run(engine, texts):
        rows = [{"id": f"m{i}", "take": 0, "ref_text": ref, "asr": t, "terms": [], "asr_s": 0.1, "audio_s": 1.0,
                 "zh": ""} for i, (ref, t) in enumerate(texts)]
        return {"engine": engine, "takes": 1, "rows": rows}

    ref = "Хеш-функция для подписи прошивки уже выбрана."
    greedy = run("gigaam-greedy", [(ref, "Хэш-функция для подписи прошивки уже выбрана."), ("мы начали встречу", "мы начали встречу")])
    beam = run("gigaam", [(ref, "Хэш-функция для подписи в прошивке уже выбрана."), ("мы начали встречу", "мы начали встречу")])
    assert bench.lost_lines(beam, greedy) == [1, 0]
    assert "| gigaam | 0 of 0 | 0 of 0 | 0 | 1 of 2 | 2 | 0 of 2 | 1 |" in bench.tables([greedy, beam])
