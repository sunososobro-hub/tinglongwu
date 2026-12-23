"""#2261 / #2222 / #2260: pooled tables of the ru meeting bench (scripts/bench/ru_meeting_pool.py) and the report step
of ru-meeting-bench.yml, run on made-up runs."""
import importlib.util
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
SCRIPT = REPO / "scripts" / "bench" / "ru_meeting_pool.py"
T = {"id": "net.default_gateway", "zh": ["預設閘道"]}


@pytest.fixture(scope="module")
def mp():
    spec = importlib.util.spec_from_file_location("ru_meeting_pool", SCRIPT)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def _run(d: Path, errors: int = 0, asr_s: float = 5.0, zh: str = "預設閘道"):
    """One 10-word, 10 s line with `errors` wrong words."""
    d.mkdir(parents=True)
    ref = [f"слово{i}" for i in range(10)]
    row = {"id": "line-00", "ref_text": " ".join(ref), "terms": [T], "asr": " ".join(["мимо"] * errors + ref[errors:]),
           "zh": zh, "asr_s": asr_s, "audio_s": 10.0}
    (d / "meeting.jsonl").write_text(json.dumps(row, ensure_ascii=False) + "\n", "utf-8")
    return d


def _breakdown(p: Path, sub: int, missed: int, extra: int, edge: int = 0):
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"ref_words": 100, "sub": sub, "missed": missed, "extra": extra,
                             "missed_by": {"segment_edge": edge},
                             "extra_by": {"segment_edge": 0, "repeat_seam": 0}}), "utf-8")
    return p


def test_models_table_pools_takes_and_gives_a_verdict(mp, tmp_path):
    g = [("small", [_run(tmp_path / "s1", 3, 4.0), _run(tmp_path / "s2", 2, 6.0)]),
         ("medium", [_run(tmp_path / "m1", 1, 7.0)]),
         ("large-v3-turbo", [_run(tmp_path / "t1", 1, 7.1, zh="閘道")]),
         ("bad", [_run(tmp_path / "b1", 3, 1.0)])]
    rows = mp.models_table(g).splitlines()[2:]
    assert rows[0] == "| small | 2 | 25.0% | 30.0 / 20.0 | 0.50 | 2 of 2 | usable live |"
    assert rows[1] == "| medium | 1 | 10.0% | 10.0 | 0.70 | 1 of 1 | usable live |"  # 0.7 still counts
    assert rows[2] == "| large-v3-turbo | 1 | 10.0% | 10.0 | 0.71 | 0 of 1 | offline only |"
    assert rows[3].endswith("| not usable (WER not below small) |")


def test_ab_pools_takes_before_the_rule(mp, tmp_path, capsys):
    off = [_run(tmp_path / "a1", 2), _run(tmp_path / "a2", 2, zh="閘道")]
    on = [_run(tmp_path / "b1", 2, zh="閘道"), _run(tmp_path / "b2", 1)]
    assert mp.main(["ab", ",".join(map(str, off)), ",".join(map(str, on))]) == 0
    out = capsys.readouterr().out
    assert "Lines: 2, reference terms: 2" in out  # same line id in two takes stays two lines
    assert "| ASR WER | 20.0% | 15.0% | -5.0 pt |" in out
    assert "20.0 -> 20.0, 0 / 1; 20.0 -> 10.0, 1 / 0" in out and out.rstrip().endswith("pooled: met")
    with pytest.raises(SystemExit):
        mp.ab_table(off, on[:1])


@pytest.mark.parametrize("wer_b, better, worse, ok", [(0.1, 1, 1, True), (0.1, 0, 1, False), (0.2, 3, 0, False)])
def test_flag_rule(mp, wer_b, better, worse, ok):
    assert mp.flag_rule({"wer_a": 0.2, "wer_b": wer_b, "mt_better": better, "mt_worse": worse}) is ok


def test_seams_table_sums_breakdowns(mp, tmp_path):
    a = [_breakdown(tmp_path / f"a{i}.json", 10, 5, 5, 4) for i in (1, 2)]
    b = [_breakdown(tmp_path / f"b{i}.json", 10, 4, 2, 1) for i in (1, 2)]
    out = mp.seams_table([("pause-0.2s", a, b)])
    assert "| pause-0.2s | 0 | 200 | 20.0% | 20 | 10 | 10 | 8 |" in out
    assert "| pause-0.2s | 1 | 200 | 16.0% | 20 | 8 | 4 | 2 |" in out
    assert out.endswith("20.0% (0) -> 16.0% (1). Rule (seam cut on is not worse, file input), pooled: met")
    assert mp.seams_table([("x", b, a)]).endswith("not met")


def test_join_puts_the_gap_between_lines_only(mp):
    np = pytest.importorskip("numpy")
    x = mp.join([np.ones(3), np.ones(2)], 4)
    assert x.tolist() == [1, 1, 1, 0, 0, 0, 0, 1, 1] and x.dtype == np.float32


def test_live_cpu_uses_the_live_beam_and_threads(mp, monkeypatch, tmp_path):
    for p in ("core", "flow", "ui", "system"):
        monkeypatch.syspath_prepend(str(REPO / "src" / p))
    from tinglongwu import hwprobe, threads

    monkeypatch.setattr(threads, "cpu_count", lambda: 4)
    monkeypatch.setattr(hwprobe, "ram_mib", lambda: 15 * 1024)
    st = mp.mab.live_cpu_settings()
    want = hwprobe.cpu_mode_settings(4, 15)
    assert st == {"beam": want.beam, "threads": want.threads}
    seen = {}
    mp.mab.make_recognizer("cpu", tmp_path, "small", "G", cpu_cls=lambda *a, **k: seen.update(k), cpu_settings=st)
    assert seen == {"glossary": "G", **st}


@pytest.mark.skipif(sys.platform == "win32", reason="the step runs on ubuntu only")
def test_report_step_builds_the_three_tables_and_skips_unfinished_takes(tmp_path):
    yaml = pytest.importorskip("yaml")
    wf = yaml.safe_load((REPO / ".github" / "workflows" / "ru-meeting-bench.yml").read_text("utf-8"))
    step = next(s for s in wf["jobs"]["report"]["steps"] if s.get("name") == "Tables")
    out = tmp_path / "out"
    for t in (1, 2):
        _run(out / "small" / f"off-{t}", 3)
        _run(out / "small" / f"live-{t}", 3)
    _run(out / "small" / "scenario-1", 2)  # take 2 has no scenario run: not in the A/B
    _breakdown(out / "seam" / "gap0.2-seam0-1.json", 10, 5, 5)
    _breakdown(out / "seam" / "gap0.2-seam1-1.json", 10, 5, 5)
    (tmp_path / "scripts").mkdir()
    shutil.copytree(REPO / "scripts" / "bench", tmp_path / "scripts" / "bench")
    (tmp_path / "bin").mkdir()
    (tmp_path / "bin" / "python").symlink_to(sys.executable)
    env = {**os.environ, "TAKES": "1 2 3", "GITHUB_STEP_SUMMARY": str(tmp_path / "sum.md"), "PYTHONUTF8": "1",
           "SHA": "abc", "RUN_URL": "https://example.test/run/1", "PATH": f"{tmp_path / 'bin'}:{os.environ['PATH']}"}
    r = subprocess.run(["bash", "-eo", "pipefail", "-c", step["run"]], cwd=tmp_path, env=env, capture_output=True,
                       text=True, encoding="utf-8")
    assert r.returncode == 0, r.stderr
    md = {n: (tmp_path / "md" / f"{n}.md").read_text("utf-8") for n in (2261, 2222, 2260)}
    assert all("Commit abc, run: https://example.test/run/1" in x for x in md.values())
    assert md[2261].count("| small | 2 | 30.0% |") == 2 and "| medium |" not in md[2261]
    assert "Lines: 1," in md[2222] and "pooled: met" in md[2222]
    assert md[2222].count("no data") == 1  # large-v3-turbo leg missing
    assert "| pause-0.2s | 1 | 100 | 20.0% |" in md[2260] and "pause-0.8s" not in md[2260]
