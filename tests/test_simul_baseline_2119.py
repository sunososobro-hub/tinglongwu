"""#2119: scripts/bench/simul_baseline.py pools >= 10 paced replay runs into p50 / p95 per listen-side stage."""
import importlib.util
import json
import shlex
import subprocess
import sys
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("simul_baseline", ROOT / "scripts/bench/simul_baseline.py")
sb = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sb)


def _rec(total, draft=None, **kw):
    r = {"vad": 0.6, "asr": 1.0, "merge": total - 2.0, "mt": 0.4, "total": total, "draft": draft, "side": "listen"}
    r.update(kw)
    return r


def _write(path: Path, recs, junk=False):
    lines = [json.dumps(r) for r in recs] + (["not json", json.dumps({"no_total": 1})] if junk else [])
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def test_pools_runs_into_nearest_rank_p50_p95(tmp_path):
    files = [_write(tmp_path / f"run{i}.jsonl", [_rec(2.0 + i), _rec(3.0 + i, draft=1.0 + i / 10)], junk=True)
             for i in range(10)]
    s = sb.summarize(sb.load(files))
    assert (s["runs"], s["lines"]) == (10, 20)  # junk lines and records without `total` are skipped
    totals = sorted([2.0 + i for i in range(10)] + [3.0 + i for i in range(10)])
    assert s["total"] == {"n": 20, "p50": totals[9], "p95": totals[18]}
    assert s["draft"]["n"] == 10 and s["draft"]["p50"] == pytest.approx(1.4)  # null drafts are not counted
    assert s["vad"]["p95"] == 0.6


def test_markdown_shows_every_stage_and_dash_for_missing_drafts(tmp_path):
    s = sb.summarize(sb.load([_write(tmp_path / "a.jsonl", [_rec(4.0), _rec(6.0)])]))
    md = sb.markdown(s, "ru cpu")
    assert "**ru cpu**: 1 runs, 2 lines" in md
    assert "| speech end -> final line | 2 | 4.00 | 6.00 |" in md
    assert "| speech start -> first draft | 0 | - | - |" in md
    assert md.count("\n|") == len(sb.STAGES) + 2  # header + separator + one row per stage


def test_summary_cli_prints_the_table(tmp_path, capsys):
    f = _write(tmp_path / "a.jsonl", [_rec(5.0)])
    assert sb.main(["summary", str(f), "--label", "en cpu"]) == 0
    assert "| speech end -> final line | 1 | 5.00 | 5.00 |" in capsys.readouterr().out


def test_replay_command_is_paced_meeting_and_stream_gets_a_terminal(tmp_path):
    cmd = sb.tlwu_cmd("clip.wav", "ru", "r.jsonl", models_dir="m", model="small")
    assert cmd[1:3] == ["-m", "tinglongwu"]
    for a, b in (("--file", "clip.wav"), ("--lang", "ru"), ("--preset", "meeting"), ("--latency-jsonl", "r.jsonl"),
                 ("--models-dir", "m"), ("--model", "small"), ("--device", "cpu")):
        assert cmd[cmd.index(a) + 1] == b
    assert "--paced" in cmd and "--stream" not in cmd and "--engine" not in cmd
    wrapped = sb.tlwu_cmd("clip.wav", "ru", "r.jsonl", stream=True)
    assert wrapped[0] == "script" and wrapped[-1] == "/dev/null"
    inner = shlex.split(wrapped[2])
    assert inner[-1] == "--stream" and "--paced" in inner


@pytest.mark.skipif(sys.platform != "linux", reason="util-linux script")
def test_script_wrapper_gives_the_child_a_terminal(tmp_path):
    probe = [sys.executable, "-c", "import sys; open(sys.argv[1], 'w').write(str(sys.stdout.isatty()))",
             str(tmp_path / "tty.txt")]
    wrapped = ["script", "-qefc", shlex.join(probe), "/dev/null"]
    assert subprocess.run(wrapped, stdout=subprocess.DEVNULL, check=False, timeout=30).returncode == 0
    assert (tmp_path / "tty.txt").read_text() == "True"


def test_build_joins_one_language_with_gaps(tmp_path):
    np = pytest.importorskip("numpy")
    sf = pytest.importorskip("soundfile")
    rows = []
    for i, lang in enumerate(("ru", "en", "ru")):
        sf.write(str(tmp_path / f"c{i}.wav"), np.full(16000, 0.1, dtype="float32"), 16000)
        rows.append({"id": f"c{i}", "lang": lang, "wav": f"c{i}.wav", "ref_text": "x"})
    (tmp_path / "manifest.jsonl").write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    out = sb.build(tmp_path, "ru", tmp_path / "ru.wav")
    audio, sr = sf.read(str(out))
    assert sr == 16000 and len(audio) == 2 * (16000 + int(sb.GAP_S * 16000))
    with pytest.raises(SystemExit):
        sb.build(tmp_path, "ja", tmp_path / "ja.wav")


def test_ab_arm_passes_clause_cut_and_max_wait_through():
    """#2124: the A/B arm reaches the CLI; unset keeps the plain meeting preset."""
    base = sb.tlwu_cmd("clip.wav", "ru", "r.jsonl")
    assert "--clause-cut" not in base and "--max-wait" not in base
    cmd = sb.tlwu_cmd("clip.wav", "ru", "r.jsonl", clause_cut=12, max_wait=3.0)
    assert cmd[cmd.index("--clause-cut") + 1] == "12"
    assert cmd[cmd.index("--max-wait") + 1] == "3"
    assert cmd[cmd.index("--preset") + 1] == "meeting"


def test_run_cli_forwards_ab_flags(tmp_path, monkeypatch):
    seen = []

    def fake_run(cmd, **kw):
        seen.append(cmd)
        return types.SimpleNamespace(returncode=0)

    monkeypatch.setattr(sb.subprocess, "run", fake_run)
    rc = sb.main(["run", "--audio", "a.wav", "--lang", "ru", "--runs", "2", "--out-dir", str(tmp_path),
                  "--clause-cut", "12", "--max-wait", "3.5"])
    assert rc == 0 and len(seen) == 2
    for cmd in seen:
        assert cmd[cmd.index("--clause-cut") + 1] == "12" and cmd[cmd.index("--max-wait") + 1] == "3.5"


FAKE = """import json, sys, time
jsonl, saved, test, rc = sys.argv[1], sys.argv[2], sys.argv[3] == "1", int(sys.argv[4])
if rc:
    print("tlwu: boom", file=sys.stderr); sys.exit(rc)
rec = {"vad": 0.8, "asr": 1.0, "merge": 0.0, "mt": 0.0, "total": 2.0 if test else 4.0, "text": "x"}
open(jsonl, "w").write(json.dumps(rec) + "\\n")
src = ["один два,", "три четыре пять."] if test else ["один два три четыре."]
with open(saved, "w", encoding="utf-8") as f:
    for s in src:
        f.write(json.dumps({"src": s, "dst": "一二三四"}) + "\\n")
    f.write(json.dumps({"done": True}) + "\\n")
print("latency: asr 900 ms for 8.0 s of audio (0 line(s) waiting for MT)", file=sys.stderr, flush=True)
print("latency: line " + json.dumps(rec), file=sys.stderr, flush=True)
"""


def _ab(tmp_path, monkeypatch, runs, rc_of=lambda n: 0, fake=FAKE):
    """`ab --test clause-cut` with tinglongwu replaced by FAKE; -> (exit code, arms in the order they ran)."""
    (tmp_path / "fake.py").write_text(fake, encoding="utf-8")
    row = {"id": "a", "lang": "ru", "wav": "a.wav", "ref_text": "один два три четыре", "ref_zh": "一二三四"}
    (tmp_path / "manifest.jsonl").write_text(json.dumps(row) + "\n", encoding="utf-8")
    order = []

    def fake_cmd(audio, lang, jsonl, *a, save=None, clause_cut=None, **kw):
        order.append("test" if clause_cut == 12 else "base")
        return [sys.executable, str(tmp_path / "fake.py"), str(jsonl), str(save), str(int(clause_cut == 12)),
                str(rc_of(len(order)))]

    monkeypatch.setattr(sb, "tlwu_cmd", fake_cmd)
    rc = sb.main(["ab", "--test", "clause-cut", "--data", str(tmp_path), "--audio", "a.wav", "--lang", "ru",
                  "--runs", str(runs), "--out-dir", str(tmp_path / "out")])
    return rc, order


def test_ab_alternates_the_arms_and_checks_the_ticket_limits(tmp_path, monkeypatch, capsys):
    rc, order = _ab(tmp_path, monkeypatch, 2)
    assert rc == 0 and order == ["base", "test", "test", "base"]
    md = capsys.readouterr().out
    assert "2 / 2 of 2 runs completed" in md
    assert "| speech end -> final line p95, s | 4.00 | 2.00 | +2.00 | >= +1.0: met |" in md
    assert "| WER of the shown source lines, % | 0.00 | 25.00 | -25.00 |  |" in md  # one inserted word of four
    assert "| fragment rate (lines under 3 words), % | 0.00 | 50.00 | -50.00 | >= -1.0: NOT met |" in md
    assert "reaches 1.0 s in 2 of 2 pairs" in md
    assert "committed prefix" not in md  # only measured with --stream


def test_ab_drops_the_pair_of_a_failed_run_and_exits_1(tmp_path, monkeypatch, capsys):
    rc, _ = _ab(tmp_path, monkeypatch, 2, rc_of=lambda n: 3 if n == 1 else 0)
    cap = capsys.readouterr()
    assert rc == 1 and "1 / 1 of 2 runs completed" in cap.out and "tlwu: boom" in cap.err


def test_held_wait_counts_a_segment_until_its_text_is_first_shown():
    """A segment held for the next one waits longer than the line's own `merge`, which is 0 in the record."""
    asr, rec = "latency: asr 900 ms for 8.0 s of audio", 'latency: line {"mt": 1.0, "merge": 0.0, "total": 3.0}'
    held = [(10.0, asr), (13.0, asr), (14.0, rec)]
    cut = [(10.0, asr), (11.0, rec), (13.0, asr), (14.0, rec)]
    assert sb.held_waits(held) == [4.0, 1.0]
    assert sb.held_waits(cut) == [1.0, 1.0]
    assert sb.held_waits([(10.0, asr), (10.8, asr), (11.0, rec), (11.8, rec)]) == [1.0, 1.0]  # 2nd ASR during 1st MT


def test_la_commit_arm_differs_only_by_the_environment():
    t = sb.TESTS["la-commit"]
    assert (t["both"], t["arm"], t["env"]) == ({"stream": True}, {}, {"TLWU_LA_COMMIT": "1"})
    inner = shlex.split(sb.tlwu_cmd("a.wav", "ru", "r.jsonl", save="s.jsonl", stream=True)[2])
    assert inner[inner.index("--save") + 1] == "s.jsonl" and "--debug-latency" in inner


def test_a_hung_replay_is_killed(tmp_path, monkeypatch):
    monkeypatch.setattr(sb, "RUN_LIMIT_S", 0.5)
    rc, _ = sb.run_logged([sys.executable, "-c", "import time; time.sleep(60)"], tmp_path / "x.log", False, {})
    assert rc != 0


def test_select_keeps_long_references_of_the_language():
    """#2124 round 2: build and ab pick the same long-sentence clips."""
    rows = [{"lang": "ru", "ref_text": "раз два три"}, {"lang": "en", "ref_text": "one two three four five"},
            {"lang": "ru", "ref_text": "раз два три четыре пять"}, {"lang": "ru", "ref_text": "кто-то раз два три"},
            {"lang": "ru", "ref_text": "а б в г д е"}]
    assert sb.select(rows, "ru") == [r for r in rows if r["lang"] == "ru"]
    assert sb.select(rows, "ru", min_words=5) == [rows[2], rows[4]]  # "кто-то" is one word
    assert sb.select(rows, "ru", min_words=5, max_clips=1) == [rows[2]]


def test_clause_cuts_read_from_the_replay_log():
    assert sb.clause_cuts([(1.0, "latency: asr 900 ms"), (2.0, "latency: clause cuts 3")]) == 3
    assert sb.clause_cuts([(1.0, "latency: asr 900 ms")]) is None


def test_ab_table_counts_the_cuts_of_the_test_arm(tmp_path, monkeypatch, capsys):
    rc, _ = _ab(tmp_path, monkeypatch, 2, fake=FAKE + 'if test: print("latency: clause cuts 2", file=sys.stderr)\n')
    assert rc == 0
    assert "| early clause cuts per run | 0.00 | 2.00 |  |  |" in capsys.readouterr().out


def test_spec_counts_read_from_the_replay_log():
    assert sb.spec_counts([(1.0, "latency: asr 900 ms"), (2.0, "latency: spec-asr started 5 used 3")]) == \
        {"spec_started": 5, "spec_used": 3}
    assert sb.spec_counts([(1.0, "latency: asr 900 ms")]) == {"spec_started": None, "spec_used": None}


def test_spec_asr_ab_sets_the_flag_only_in_the_test_arm_and_counts_tentative_decodes(tmp_path, monkeypatch, capsys):
    """#2319: the arms differ only by TLWU_SPEC_ASR=1, and the table shows how often a tentative decode ran / was used."""
    fake = FAKE.replace('test, rc = sys.argv[1], sys.argv[2], sys.argv[3] == "1"',
                        'test, rc = sys.argv[1], sys.argv[2], __import__("os").environ.get("TLWU_SPEC_ASR") == "1"')
    fake += 'if test: print("latency: spec-asr started 4 used 3", file=sys.stderr)\n'
    (tmp_path / "fake.py").write_text(fake, encoding="utf-8")
    row = {"id": "a", "lang": "ru", "wav": "a.wav", "ref_text": "один два три четыре", "ref_zh": "一二三四"}
    (tmp_path / "manifest.jsonl").write_text(json.dumps(row) + "\n", encoding="utf-8")
    monkeypatch.delenv("TLWU_SPEC_ASR", raising=False)
    seen = []

    def fake_cmd(audio, lang, jsonl, *a, save=None, **kw):
        seen.append(kw)
        return [sys.executable, str(tmp_path / "fake.py"), str(jsonl), str(save), "0", "0"]

    monkeypatch.setattr(sb, "tlwu_cmd", fake_cmd)
    rc = sb.main(["ab", "--test", "spec-asr", "--data", str(tmp_path), "--audio", "a.wav", "--lang", "ru",
                  "--runs", "2", "--out-dir", str(tmp_path / "out")])
    md = capsys.readouterr().out
    assert rc == 0 and all(kw == {} for kw in seen)  # same CLI options in both arms
    assert "base vs. `TLWU_SPEC_ASR=1`" in md and "#2319 limit" in md
    assert "| speech end -> final line p50, s | 4.00 | 2.00 | +2.00 | >= +0.4: met |" in md
    assert "| WER of the shown source lines, % | 0.00 | 25.00 | -25.00 | >= -1.0: NOT met |" in md
    assert "| tentative decodes started per run | 0.00 | 4.00 |  |  |" in md
    assert "| tentative decodes used per run | 0.00 | 3.00 |  |  |" in md
    assert "early clause cuts" not in md
