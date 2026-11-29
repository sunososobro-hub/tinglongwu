"""#2065: TTS round-trip eval: case file, FLEURS selection, scoring, sanity flags, report (fake TTS / ASR)."""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("eval_tts_roundtrip", ROOT / "scripts" / "eval_tts_roundtrip.py")
ev = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ev)


def glossary_forms():
    forms = {}
    for tsv in (ROOT / "src/core/tinglongwu/data/terms").glob("*.tsv"):
        head = None
        for line in tsv.read_text("utf-8").splitlines():
            if line.startswith("#") or not line.strip():
                continue
            c = line.split("\t")
            if head is None:
                head = c
                continue
            row = dict(zip(head, c))
            forms[row["id"]] = {k: [f.strip().lstrip("*").lower() for f in row.get(k, "").split("|") if f.strip()]
                                for k in ("en", "ru", "zh-TW")}
    return forms


def test_cases_file_has_20_glossary_sentences_per_language_with_a_builtin_term():
    sel, gl = ev.load_cases()
    assert sel["n"] >= 30 and {"en", "zh", "ru"} <= set(sel["langs"])
    assert len(gl) >= 20
    forms = glossary_forms()
    for g in gl:
        f = forms[g["term"]]
        for lang, col in (("en", "en"), ("ru", "ru"), ("zh", "zh-TW")):
            assert any(x in g[lang].lower() for x in f[col]), (g["id"], lang)


def write_fleurs(tmp: Path, lang: str, rows):
    d = tmp / f"fleurs_{ev.FLEURS[lang].split('_')[0]}"
    (d / "audio" / "test").mkdir(parents=True)
    lines = []
    for i, (sid, text) in enumerate(rows):
        name = f"{i}.wav"
        (d / "audio" / "test" / name).write_bytes(b"")
        lines.append(f"{sid}\t{name}\t{text}\t{text.lower()}\tx\t1\tFEMALE")
    (d / "test.tsv").write_text("\n".join(lines) + "\n", "utf-8")


def test_fleurs_rows_one_recording_per_sentence_first_n(tmp_path):
    write_fleurs(tmp_path, "en", [("7", "A cat."), ("7", "A cat."), ("9", "A dog."), ("11", "A cow.")])
    rows = ev.fleurs_rows(tmp_path, "en", 2)
    assert [r["id"] for r in rows] == ["fleurs:7", "fleurs:9"]
    assert rows[1]["text"] == "A dog." and rows[1]["wav"].name == "2.wav"


def test_metric_and_scoring():
    assert ev.metric("zh") == "CER" and ev.metric("ru") == "WER"
    assert ev.score_case("The cat sat.", "the cat sat", "en") == {"errors": 0, "ref_len": 3}
    assert ev.score_case("今天很好", "今天不好", "zh") == {"errors": 1, "ref_len": 4}
    assert ev.aggregate([{"errors": 1, "ref_len": 4}, {"errors": 1, "ref_len": 6}]) == 20.0
    assert ev.aggregate([]) is None


def tone(sec, sr=16000, amp=0.3):
    return (amp * np.sin(np.arange(int(sec * sr)) / 5)).astype(np.float32), sr


def test_run_lang_flags_silence_and_length_and_reports_baseline(tmp_path):
    write_fleurs(tmp_path, "en", [("1", "one two three"), ("2", "four five six")])
    fl = ev.fleurs_rows(tmp_path, "en", 30)
    durs = {"0.wav": 1.1, "1.wav": 2.2}  # 11 chars each -> 0.1..0.2 s/char baseline
    gl = [{"id": "g1", "en": "silent line here"}, {"id": "g2", "en": "too long line"}, {"id": "g3", "en": "fine"}]

    def tts(text, lang):
        if text == "silent line here":
            return np.zeros(16000, np.float32), 16000
        if text == "too long line":
            return tone(5.0)
        return tone(0.15 * ev.n_chars(text, lang))

    def asr(x, sr, lang):
        return "one two three" if len(x) in (17600, 35200) else "fine"

    r = ev.run_lang("en", fl, gl, tts, asr, lambda p: tone(durs[p.name]))
    assert r["n_baseline"] == 2 and r["n_tts"] == 5
    assert r["baseline"] == 50.0  # second recording heard as "one two three": 3 of 6 words wrong
    assert r["tts_glossary"] is not None and r["metric"] == "WER"
    assert any(f.startswith("g1: silent") for f in r["flags"])
    assert any(f.startswith("g2:") and "outside baseline" in f for f in r["flags"])
    assert not any(f.startswith("g3") for f in r["flags"])


def test_main_writes_table_json_and_step_summary(tmp_path, monkeypatch):
    write_fleurs(tmp_path, "en", [("1", "hello world")])
    write_fleurs(tmp_path, "zh", [("1", "你好世界")])
    summary = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    monkeypatch.setattr(ev, "read_wav", lambda p: tone(1.0))
    closed = []
    engines = (lambda text, lang: tone(1.0), lambda x, sr, lang: "hello world" if lang == "en" else "你好世界",
               lambda: closed.append(1), "small")
    out = tmp_path / "r.json"
    assert ev.main(["--data", str(tmp_path), "--langs", "en,zh", "--limit", "5", "--json", str(out)], engines) == 0
    data = json.loads(out.read_text("utf-8"))
    assert [r["lang"] for r in data["results"]] == ["en", "zh"]
    assert data["results"][0]["baseline"] == 0.0 and data["results"][1]["metric"] == "CER"
    assert data["results"][0]["n_tts"] == 1 + 20
    text = summary.read_text("utf-8")
    assert "| en | WER | 0.00 |" in text and "| zh | CER | 0.00 |" in text and closed == [1]


def test_summarize_three_runs_median_min_max_and_run_links(tmp_path, monkeypatch):
    # #2065 r2: the hosted baseline runs each write one JSON; --summarize turns N of them into one table
    write_fleurs(tmp_path, "en", [("1", "hello world")])
    monkeypatch.setattr(ev, "read_wav", lambda p: tone(1.0))
    hyps = ["hello world", "hello word", "yellow word"]  # TTS round-trip WER 0 / 50 / 100 on the FLORES case
    paths = []
    for i, h in enumerate(hyps):
        engines = (lambda text, lang: tone(1.0), lambda x, sr, lang, h=h: h, lambda: None, "small")
        out = tmp_path / f"run{i}.json"
        assert ev.main(["--data", str(tmp_path), "--langs", "en", "--limit", "1", "--json", str(out),
                        "--where", f"https://example.invalid/runs/{i}"], engines) == 0
        paths.append(str(out))
    summary = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    assert ev.main(["--data", "unused", "--summarize", *paths]) == 0
    text = summary.read_text("utf-8")
    assert "over 3 runs" in text
    row = next(line for line in text.splitlines() if line.startswith("| en |"))
    cells = [c.strip() for c in row.strip("|").split("|")]
    assert cells[:3] == ["en", "WER", "3"]
    assert cells[3] == "50.00 (0.00..100.00)"  # baseline uses the same fake ASR: 0 / 50 / 100 too
    assert cells[4] == "50.00 (0.00..100.00)"
    assert all(f"https://example.invalid/runs/{i}" in text for i in range(3))


def test_summarize_without_files_is_an_error():
    import pytest

    with pytest.raises(SystemExit):
        ev.summarize([])
