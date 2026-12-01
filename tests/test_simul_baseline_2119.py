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
