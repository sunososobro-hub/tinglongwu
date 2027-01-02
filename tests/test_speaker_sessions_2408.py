"""#2408: long public sessions with 6-10 speakers and the label errors in both directions (scripts/bench, no model)."""
import importlib.util
import random
import sys
from pathlib import Path

import numpy as np
import pytest

from tinglongwu.segment import Segmenter
from tinglongwu.speakers import SpeakerClusterer

pytestmark = pytest.mark.usefixtures("short_lines_open_speakers")

ROOT = Path(__file__).resolve().parents[1]
SR = 16000


def _load(name, rel):
    spec = importlib.util.spec_from_file_location(name, ROOT / rel)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


ed = _load("eval_diarization", "scripts/eval_diarization.py")
ss = _load("speaker_sessions", "scripts/bench/speaker_sessions.py")


def tone(hz, seconds=4.0):
    return (0.3 * np.sin(2 * np.pi * hz * np.arange(int(SR * seconds)) / SR)).astype(np.float32)


UTTS = {"a": [tone(300)], "b": [tone(600)], "c": [tone(1200)], "d": [tone(2400)]}


def loud_spans(x, gap=int(0.3 * SR)):
    """A VAD stand-in: spans louder than the room noise, joined over gaps under 0.3 s like Silero's setting."""
    idx = np.flatnonzero(np.abs(x) > 0.01)
    if not len(idx):
        return []
    cut = np.flatnonzero(np.diff(idx) > gap)
    return list(zip(idx[np.r_[0, cut + 1]].tolist(), (idx[np.r_[cut, len(idx) - 1]] + 1).tolist()))


def lines_of(audio, turns):
    return ss.cut_lines(audio, turns, Segmenter(8.0, step=0.25, vad_pad=0.1, vad_fn=loud_spans))


def test_label_errors_counts_both_directions():
    # a: split over A and B (B on one line); b and c share C; d only ever appears under C; "?" is no label
    true = ["a", "a", "a", "b", "b", "b", "c", "c", "a"]
    seen = ["A", "A", "B", "C", "C", "C", "C", "C", "?"]
    r = ed.label_errors(true, seen)
    assert (r["lines"], r["speakers"], r["labels"], r["ratio"], r["one_line"]) == (9, 3, 3, 1.0, 1)
    assert r["mixed_share"] == pytest.approx(100 * 5 / 9, abs=0.01)  # every line under C
    assert r["wrong_share"] == pytest.approx(100 * 2 / 9, abs=0.01)  # the two c lines under b's label
    assert r["people_lost"] == 1  # c is nobody's main person


def test_label_errors_perfect_and_empty():
    r = ed.label_errors(["a", "b", "a"], ["X", "Y", "X"])
    assert (r["ratio"], r["mixed_share"], r["wrong_share"], r["people_lost"]) == (1.0, 0.0, 0.0, 0)
    assert ed.label_errors([], [])["ratio"] == 0.0


def test_turn_order_gives_everyone_their_turns_without_repeats():
    order = ss.turn_order("abcdef", random.Random(3))
    counts = sorted(order.count(s) for s in "abcdef")
    assert counts == [ss.TURNS_OTHER] * 3 + [ss.TURNS_MAIN] * 3
    assert sum(1 for x, y in zip(order, order[1:]) if x == y) <= 2  # only when nobody else is left


def test_session_is_repeatable_and_conditions_change_it():
    plain, turns = ss.session(UTTS, (), 1)
    again, turns2 = ss.session(UTTS, (), 1)
    assert np.array_equal(plain, again) and turns == turns2
    gaps = lambda t: [(y[1] - x[2]) / SR for x, y in zip(t, t[1:])]  # noqa: E731
    assert 1.0 <= min(gaps(turns)) and max(gaps(turns)) <= 2.0
    _, paused = ss.session(UTTS, ("pauses",), 1)
    longest = [g for g in gaps(paused) if g >= 30.0]
    assert len(longest) == (len(paused) - 1) // ss.LONG_PAUSE_EVERY
    _, short = ss.session(UTTS, ("short",), 1)
    secs = [(e - b) / SR for _s, b, e in short]
    assert any(x < 0.95 for x in secs) and any(1.0 <= x <= 2.0 for x in secs) and any(x > 3.5 for x in secs)
    assert max(gaps(ss.session(UTTS, ("quick",), 1)[1])) <= 1.0


def test_channels_change_level_band_and_noise():
    noise, x = np.random.default_rng(0), tone(1000) + tone(6000)
    power = lambda y, hz: np.abs(np.fft.rfft(y))[int(hz * len(y) / SR)]  # noqa: E731
    assert np.array_equal(ss.through_channel(x, (0, None, None), noise), x)
    quiet = ss.through_channel(x, (-20, None, None), noise)
    assert np.max(np.abs(quiet)) == pytest.approx(0.1 * np.max(np.abs(x)), rel=1e-3)
    phone = ss.through_channel(x, (0, (300, 3400), None), noise)
    assert power(phone, 6000) < 0.1 * power(x, 6000) and power(phone, 1000) > 0.9 * power(x, 1000)
    added = ss.through_channel(x, (0, None, 10), noise) - x
    assert 10 * np.log10(np.mean(x ** 2) / np.mean(added ** 2)) == pytest.approx(10, abs=0.3)


def test_cut_lines_gives_each_line_its_real_speaker():
    audio, turns = ss.session(UTTS, (), 2)
    lines = lines_of(audio, turns)
    assert [s for s, *_ in lines] == [s for s, *_ in turns] and all(n == 1 for *_, n in lines)
    hz = {"a": 300, "b": 600, "c": 1200, "d": 2400}
    for who, secs, x, _n in lines:  # the audio of the line really is that speaker's tone
        assert abs(np.argmax(np.abs(np.fft.rfft(x))) * SR / len(x) - hz[who]) < 5 and secs == len(x) / SR
    quick = lines_of(*ss.session(UTTS, ("quick",), 2))
    assert any(n > 1 for *_, n in quick)  # two people on one line


def test_short_line_is_not_embedded_and_reuses_the_last_label():
    x = np.zeros(SR, np.float32)
    lines = [("a", 3.0, x, 1), (None, 2.0, x, 0), ("b", 0.8, x, 1), ("b", 3.0, x + 1, 1)]
    rows = ss.embed_lines(lines, lambda s: [1.0, 0.0] if s[0] == 0 else [0.0, 1.0])
    assert rows == [("a", 3.0, [1.0, 0.0]), ("b", 0.8, [0.0]), ("b", 3.0, [0.0, 1.0])]
    seen = ss.label_lines(rows, SpeakerClusterer())
    assert seen[0] == seen[1] != seen[2]


def _sessions():
    """Two people; "a" also has one line that is 0.55 close to the rest of a: a one-line label at threshold 0.6."""
    a, b = [1.0, 0.0, 0.0], [0.0, 1.0, 0.0]
    rows = [("a", 3.0, a), ("b", 3.0, b)] * 6 + [("a", 3.0, [0.55, 0.0, 0.835]), ("b", 0.5, [0.0])]
    return {("all", 6, 1): rows, ("all", 6, 2): rows[:12]}


def test_score_and_report_follow_the_threshold(tmp_path, capsys):
    s = _sessions()
    r = ss.score(s["all", 6, 1], SpeakerClusterer(threshold=0.6))
    assert (r["labels"], r["one_line"], r["ratio"]) == (3, 0, 1.5)  # the 0.5 s line of b follows a's stray label
    assert r["wrong_share"] == pytest.approx(100 / 14, abs=0.01)
    assert ss.score(s["all", 6, 1], SpeakerClusterer(threshold=0.5))["labels"] == 2
    near = ss.score(s["all", 6, 1][:13], SpeakerClusterer(threshold=0.9))
    assert (near["one_line"], near["one_line_near_main"]) == (1, 0)
    f = tmp_path / "lines.npz"
    ss.save_sessions(f, s)
    back = ss.load_sessions(f)
    assert list(back) == list(s)
    assert ss.score(back["all", 6, 1], SpeakerClusterer()) == ss.score(s["all", 6, 1], SpeakerClusterer())
    assert ss.main(["--from-npz", str(f)]) == 0  # report only: 1.5x labels is printed, not failed
    out = capsys.readouterr().out
    assert "| all | 6 | 13 | 1.25 | 2.5 |" in out and "1.00-1.50" in out and "threshold 0.5" in out


def test_fetched_readers_load_back(tmp_path):
    import io
    import tarfile

    import soundfile as sf

    b = io.BytesIO()
    with tarfile.open(fileobj=b, mode="w:gz") as t:
        for spk in ("11", "22", "33"):
            for i in range(2):
                wav = io.BytesIO()
                sf.write(wav, tone(300, 0.2 + i), SR, format="FLAC")
                info = tarfile.TarInfo(f"LibriSpeech/test-clean/{spk}/1/{spk}-1-{i:04d}.flac")
                info.size = len(wav.getvalue())
                t.addfile(info, io.BytesIO(wav.getvalue()))
    assert ss.fetch(tmp_path, 2, fetch=lambda _url: io.BytesIO(b.getvalue()), urls=("u",)) == 2
    got = ss.load_readers(tmp_path)
    assert {s: [len(x) for x in v] for s, v in got.items()} == {s: [3200, 19200] for s in ("11", "22")}


def test_fetch_step_works_without_the_offline_package():
    """The package's network guard blocks downloads once it is loaded, so the download step must not load it."""
    import subprocess

    code = (f"import sys; sys.path.insert(0, {str(ROOT / 'scripts' / 'bench')!r}); import speaker_sessions as ss; "
            "from pathlib import Path; ss.fetch = lambda out, n: n; rc = ss.main(['--fetch', 'x']); "
            "sys.exit(rc or 'tinglongwu' in sys.modules)")
    assert subprocess.run([sys.executable, "-c", code], capture_output=True).returncode == 0


def test_plan_covers_all_sizes_and_is_part_of_the_full_plan():
    short, full = ss.plan(), ss.plan(full=True)
    assert set(short) < set(full) and len(full) == len(ss.CONDITIONS) * 9
    for cond in ("all", "all+quick"):
        assert {n for c, n, _s in short if c == cond} == {6, 8, 10}
    assert {c for c, *_ in short} == set(ss.CONDITIONS)


def test_main_needs_a_source():
    with pytest.raises(SystemExit):
        ss.main([])
