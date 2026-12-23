"""#2124: opt-in early clause cut: a long unfinished sentence is released up to its last clause boundary at once."""
import subprocess
import sys
from pathlib import Path

from tinglongwu import cli
from tinglongwu.merge import SentenceMerger, split_clause_early

ROOT = Path(__file__).resolve().parents[1]
LONG = "Мы обсудили с коллегами из отдела новый план развития, и теперь нужно решить"


def texts(units):
    return [u.text for u in units]


def test_off_by_default_holds_unfinished_sentence():
    m = SentenceMerger(max_wait=6, min_words=3)
    assert m.add(LONG, "ru", 0) == []
    assert m.buf == LONG


def test_long_buffer_released_at_comma_rest_waits():
    m = SentenceMerger(max_wait=6, min_words=3, clause_cut=10)
    out = m.add(LONG, "ru", 0, tag=1)
    assert texts(out) == ["Мы обсудили с коллегами из отдела новый план развития,"]
    assert out[0].forced and out[0].tag == 1
    assert m.buf == "и теперь нужно решить" and m.deadline == 6
    assert texts(m.add("что делать дальше.", "ru", 2)) == ["и теперь нужно решить что делать дальше."]


def test_short_buffer_not_cut():
    m = SentenceMerger(max_wait=6, clause_cut=12)
    assert m.add("Мы обсудили план, и теперь", "ru", 0) == []


def test_cut_before_conjunction_without_comma():
    head, rest = split_clause_early("we talked about the new plan but nobody wanted it", "en")
    assert (head, rest) == ("we talked about the new plan", "but nobody wanted it")
    m = SentenceMerger(max_wait=6, clause_cut=8)
    assert texts(m.add("Мы долго обсуждали этот новый план но никто", "ru", 0)) == \
        ["Мы долго обсуждали этот новый план"]
    assert m.buf == "но никто"


def test_and_is_not_a_cut_point_and_short_head_kept():
    assert split_clause_early("Москва и Петербург и Казань и Самара и Омск", "ru") == \
        ("", "Москва и Петербург и Казань и Самара и Омск")
    assert split_clause_early("Да, но мы не знаем пока ничего", "ru")[0] == ""  # head < 3 words


def test_finished_sentence_unchanged_with_cut_on():
    m = SentenceMerger(max_wait=6, min_words=3, clause_cut=6)
    s = "Мы обсудили с коллегами новый план, и теперь всё ясно."
    assert texts(m.add(s, "ru", 0)) == [s]


def test_whole_mode_ignores_clause_cut():
    m = SentenceMerger(max_wait=6, whole=True, clause_cut=6)
    assert m.add(LONG, "ru", 0) == []


def test_cli_flag_reaches_merger_default_off():
    assert cli.parse_args(["--file", "x.wav"]).clause_cut == 0
    assert cli.parse_args(["--file", "x.wav", "--clause-cut", "12"]).clause_cut == 12


def test_fragment_rate_bench_reports_clause_row(tmp_path):
    seg = tmp_path / "s.txt"
    seg.write_text("0\tМы обсудили с коллегами из отдела новый план развития, и теперь нужно\n"
                   "3\tрешить что делать дальше с этим проектом.\n", encoding="utf-8")
    r = subprocess.run([sys.executable, str(ROOT / "scripts/bench/fragment_rate.py"), str(seg), "--clause-cut", "10"],
                       capture_output=True, text=True, check=True)
    row = [x for x in r.stdout.splitlines() if "clause_cut=10" in x]
    assert row and "units=2" in row[0] and "added_latency_p50=-" in row[0]


def test_merger_counts_the_cuts_that_fired():
    """Round 2 of #2124: the A/B reports how often the cut fired, so a 0 s gain from a cut that never ran is visible."""
    m = SentenceMerger(max_wait=6, min_words=3, clause_cut=10)
    assert m.clause_cuts == 0
    m.add(LONG, "ru", 0)
    assert m.clause_cuts == 1
    m.add("что делать дальше.", "ru", 2)  # the sentence end releases the rest: not a cut
    assert m.clause_cuts == 1
    off = SentenceMerger(max_wait=6, min_words=3)
    off.add(LONG, "ru", 0)
    assert off.clause_cuts == 0


def test_pipeline_logs_the_cut_count_only_with_clause_cut_on(tmp_path):
    """The replay's timing log carries `latency: clause cuts N`, which scripts/bench/simul_baseline.py ab reads."""
    import io

    sys.path.insert(0, str(ROOT / "tests"))
    from test_fixes_device_merge import ScriptASR, Src, _tr
    from tinglongwu.pipeline import run
    from tinglongwu.segment import Segmenter
    from tinglongwu.sink import TextSink

    def logged(merger):
        lines = []
        run(Src(2), Segmenter(chunk=1.0, use_vad=False), ScriptASR([LONG, "что делать дальше."]), _tr(tmp_path),
            TextSink(io.StringIO()), merger=merger, audio_clock=True, log=lines.append)
        return [x for x in lines if "clause cuts" in x]

    assert logged(SentenceMerger(max_wait=6, min_words=3, clause_cut=10)) == ["latency: clause cuts 1"]
    assert logged(SentenceMerger(max_wait=6, min_words=3)) == []
