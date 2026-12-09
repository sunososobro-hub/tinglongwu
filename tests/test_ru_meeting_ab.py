"""#2220: the public ru technical-meeting A/B set and its report (scripts/bench/ru_meeting_ab.py)."""
import importlib.util
import json
import re
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
SCRIPT = REPO / "scripts" / "bench" / "ru_meeting_ab.py"


@pytest.fixture(scope="module")
def mab():
    spec = importlib.util.spec_from_file_location("ru_meeting_ab", SCRIPT)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def _write(path: Path, rows):
    path.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), "utf-8")


T_GW = {"id": "net.default_gateway", "zh": ["預設閘道"]}
T_PING = {"id": "net.ping", "zh": ["ping 測試"]}
T_LOSS = {"id": "net.packet_loss", "zh": ["封包遺失"]}
A_ROWS = [
    {"id": "l0", "ref_text": "Шлюз по умолчанию указан.", "terms": [T_GW],
     "asr": "Шлюз по умолчанию указан", "zh": "預設閘道已指定"},
    {"id": "l1", "ref_text": "Пинг проходит, потеря пакетов есть.", "terms": [T_PING, T_LOSS],
     "asr": "Пинк проходит потеря пакетов", "zh": "粉紅色通過，封包遺失"},
    {"id": "l2", "ref_text": "Ёлка стоит.", "terms": [], "asr": "елка стоит", "zh": "樹立著"},
    {"id": "l3", "ref_text": "Маска верна.", "terms": [], "asr": "Маска верна", "zh": "遮罩正確"},
]
B_ROWS = [
    {"id": "l0", "ref_text": "Шлюз по умолчанию указан.", "terms": [T_GW],
     "asr": "Шлюз по умолчанию указан", "zh": "閘道已指定"},  # changed, lost the term: worse
    {"id": "l1", "ref_text": "Пинг проходит, потеря пакетов есть.", "terms": [T_PING, T_LOSS],
     "asr": "Пинг проходит, потеря пакетов есть", "zh": "ping 測試通過，有封包遺失"},  # better (1 -> 2)
    {"id": "l2", "ref_text": "Ёлка стоит.", "terms": [], "asr": "елка стоит", "zh": "樹在那裡"},  # neutral
    {"id": "l3", "ref_text": "Маска верна.", "terms": [], "asr": "Маска верна", "zh": "遮罩正確"},  # same
]


def test_report_numbers_on_fixture_runs(mab, tmp_path, capsys):
    a, b = tmp_path / "off", tmp_path / "scenario"
    a.mkdir()
    b.mkdir()
    _write(a / "meeting.jsonl", A_ROWS)
    _write(b / "meeting.jsonl", B_ROWS)
    out = tmp_path / "s.json"
    assert mab.main(["report", str(a), str(b), "--json", str(out)]) == 0
    s = json.loads(out.read_text("utf-8"))
    # 13 reference words; A: l1 has 1 substitution (Пинк) + 1 deletion (есть) = 2 errors, l2 ё = е -> 0
    assert s["lines"] == 4 and s["terms"] == 3
    assert s["wer_a"] == round(2 / 13, 4) and s["wer_b"] == 0.0
    assert (s["asr_changed"], s["mt_changed"], s["mt_better"], s["mt_worse"], s["mt_neutral"]) == (1, 3, 1, 1, 1)
    assert (s["term_hits_a"], s["term_hits_b"]) == (2, 2)
    txt = capsys.readouterr().out
    assert "| ASR WER | 15.4% | 0.0% | -15.4 pt |" in txt
    assert "MT lines changed: 3 (better 1, worse 1, neutral 1)" in txt


def test_report_joins_by_id_and_accepts_files(mab, tmp_path):
    a, b = tmp_path / "a.jsonl", tmp_path / "b.jsonl"
    _write(a, A_ROWS)
    _write(b, list(reversed(B_ROWS[:2])))  # other order, fewer lines: only shared ids count
    s = mab.compare(mab.read_run(a), mab.read_run(b))
    assert s["lines"] == 2 and (s["mt_better"], s["mt_worse"]) == (1, 1)


def test_edit_distance(mab):
    assert mab.edit_distance(list("abc"), list("abc")) == 0
    assert mab.edit_distance(list("abc"), list("axcd")) == 2
    assert mab.edit_distance([], list("ab")) == 2


def test_set_has_40_plus_lines_with_table_terms_heard_by_the_session_matcher(mab):
    from tinglongwu.glossary import Entry

    rows = mab.lines()
    assert len(rows) >= 40
    assert len({r["ref_text"] for r in rows}) == len(rows)
    info = mab.term_rows({t["id"] for r in rows for t in r["terms"]})
    for r in rows:
        assert r["terms"], r["id"]
        assert re.search("[а-яё]", r["ref_text"], re.I) and not re.search("[a-z]", r["ref_text"], re.I), r
        words = [w.lower() for w in re.findall(r"\w+", r["ref_text"])]
        for t in r["terms"]:
            assert t["zh"], t  # the term table has a zh-TW cell
            e = Entry(info[t["id"]]["ru"], t["zh"][0], ru_noun=True, whole_short=True)
            assert e.matches(words), (t["id"], r["ref_text"])  # the built-in ru entry fires on this sentence


def test_session_glossary_off_is_the_cli_builtin_ru_session(mab):
    g = mab.session_glossary("off")
    assert len(g.entries) > 100
    assert any(e.target == "預設閘道" for e in g.entries)  # tech table, zh-TW target
    assert g.hotwords()  # default ru hotwords are on


def test_run_lines_carries_recognizer_and_clears_mt_history(mab):
    class Asr:
        glossary = None

        def __init__(self):
            self.seen = []

        def transcribe(self, x):
            self.seen.append(len(x))
            return type("T", (), {"text": f" text{len(self.seen)} "})()

    class Tr:
        def __init__(self):
            self.history = ["old"]
            self.calls = []

        def translate(self, text, src, tgt):
            assert self.history == []
            self.calls.append((text, src, tgt))
            self.history.append(text)
            return type("R", (), {"text": f"zh:{text}"})()

    rows = [{"id": "l0", "ref_text": "a"}, {"id": "l1", "ref_text": "b"}]
    ticks = iter([0.0, 0.5, 1.0, 1.25])
    asr, tr = Asr(), Tr()
    out = mab.run_lines(rows, asr, tr, lambda r: [0.0] * 16000, clock=lambda: next(ticks))
    assert [d["asr"] for d in out] == ["text1", "text2"]
    assert [d["zh"] for d in out] == ["zh:text1", "zh:text2"]
    assert [d["asr_s"] for d in out] == [0.5, 0.25] and out[0]["audio_s"] == 1.0
    assert tr.calls[0][1:] == ("ru", "zh")


def test_text_command_prints_the_reference(mab, capsys):
    assert mab.main(["text"]) == 0
    assert len(capsys.readouterr().out.strip().splitlines()) == len(mab.MEETING)


def test_script_runs_as_cli(tmp_path):
    import subprocess

    a = tmp_path / "a.jsonl"
    _write(a, A_ROWS)
    p = subprocess.run([sys.executable, str(SCRIPT), "report", str(a), str(a)], capture_output=True, text=True,
                       cwd=REPO, timeout=60)
    assert p.returncode == 0, p.stderr
    assert "MT lines changed: 0" in p.stdout
