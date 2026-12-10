"""#1369 cloud verify: latency records carry when each line was shown ("at"), and scripts/eval_livelag.py turns
them into the translated-subtitle lag at 60 s / 180 s with the Acceptance bounds (<= 11 s, growth <= 4.5 s, #2008 / #2236) and the
music-only check. The real-model run with a busy core is the eval.yml low-end-cpu step."""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import numpy as np
import pytest

from tinglongwu.capture.base import SAMPLE_RATE
from tinglongwu.pipeline import run
from tinglongwu.segment import Segmenter
from tinglongwu.stream import PacedSource

from test_latency_record import SPEECH_S, TOL, _Asr, _Clip, _Mt, _Sink, _Stamped, _vad

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import eval_livelag as ll  # noqa: E402


def test_record_has_shown_time_since_start():
    clip, sink, records = _Clip(), _Sink(), []
    seg = Segmenter(chunk=10.0, use_vad=True, step=0.25, vad_fn=_vad)
    t0 = time.monotonic()
    run(_Stamped(PacedSource(clip), clip), seg, _Asr(), _Mt(), sink, "zh", merger=None, audio_clock=False,
        on_record=records.append)
    assert len(records) == 1
    rec = records[0]
    assert rec["at"] == pytest.approx(sink.lines[0][0] - t0, abs=TOL)
    # at - total is the end of speech on the same clock: the audio position of the line (0.5 s into the clip)
    assert rec["at"] - rec["total"] == pytest.approx(SPEECH_S, abs=TOL)


def _recs(delay):
    """One translated line per 3 s segment, shown `delay(eos)` seconds after its speech ended."""
    out = []
    for i in range(60):
        eos = 3.0 * (i + 1)
        out.append({"at": eos + delay(eos), "total": delay(eos), "text": f"line {i}.", "mt_skipped": False})
    return out


def test_steady_lag_passes():
    res = ll.score(_recs(lambda e: 4.0))
    assert res["pass"], res
    assert 4.0 <= res["lag_60_s"] <= 7.0 and abs(res["lag_180_s"] - res["lag_60_s"]) < 0.5


def test_growing_lag_fails_like_the_field_test():
    res = ll.score(_recs(lambda e: 2.0 + 0.3 * e))  # the old 30 s hold: further behind every second
    assert not res["pass"]
    assert any("grew" in f for f in res["fails"]), res["fails"]


def test_measured_fixed_build_growth_passes_and_the_25_s_drift_fails():
    # #1369: runs 44431043878 / 44436697731 measured lag 7.31 s at 60 s and 9.45 s at 180 s (growth 2.14 s)
    def ramp(total):  # delay rising linearly over the clip; lag at 60 s ~7 s as measured
        return lambda e: 5.5 + total * max(0.0, e - 40.0) / 140.0
    ok = ll.score(_recs(ramp(2.14)))
    assert ok["pass"], ok
    assert 1.5 < ok["lag_180_s"] - ok["lag_60_s"] < 3.0  # ~ the measured 2.14 s (the 20 s window average smooths the ramp)
    bad = ll.score(_recs(ramp(25.0)))  # the field-test drift (~25 s) must still fail after #2008 widened the limits
    assert not bad["pass"] and any("grew" in f for f in bad["fails"]), bad


def test_baseline_noise_8_4_s_at_60_passes_and_limits_follow_the_baseline():
    # #2236: 13 baseline runs: lag 60 s p95 9.81 s (max 10.37), growth p95 3.32 s (max 4.11) + margin
    assert ll.LAG_AT_60_MAX == 11.0 and ll.GROWTH_MAX == 4.5
    res = ll.score(_recs(lambda e: 6.8))  # lag 8.05 s: failed under the old 8.0 s limit (fix/1917-r4)
    assert res["pass"] and 8.0 < res["lag_60_s"] < 8.1, res


def test_lag_over_11_s_at_60_fails():
    res = ll.score(_recs(lambda e: 12.0))
    assert not res["pass"] and any("lag at 60 s" in f for f in res["fails"])


def test_untranslated_catchup_lines_do_not_count_as_translated():
    recs = _recs(lambda e: 4.0)
    for r in recs[10:]:
        r["mt_skipped"] = True  # only the first 30 s got translated
    res = ll.score(recs)
    assert not res["pass"] and res["lag_180_s"] > 140


def test_music_only_line_fails():
    recs = _recs(lambda e: 4.0)
    recs[20]["text"] = "Music. Music."
    res = ll.score(recs)
    assert not res["pass"] and res["music_lines"] == ["Music. Music."]
    assert "music-only" in ll.report(res)


def test_no_translated_line_fails():
    assert not ll.score([])["pass"]


def test_score_cli_exit_codes(tmp_path, capsys):
    good, bad = tmp_path / "g.jsonl", tmp_path / "b.jsonl"
    good.write_text("\n".join(json.dumps(r) for r in _recs(lambda e: 3.0)), "utf-8")
    bad.write_text("\n".join(json.dumps(r) for r in _recs(lambda e: 1.0 + 0.3 * e)), "utf-8")
    assert ll.main(["score", "--jsonl", str(good)]) == 0
    assert "PASS" in capsys.readouterr().out
    assert ll.main(["score", "--jsonl", str(bad)]) == 1


def test_build_makes_a_3_min_clip_with_music(tmp_path):
    sf = pytest.importorskip("soundfile")
    data = tmp_path / "smoke"
    data.mkdir()
    rng = np.random.default_rng(1)
    for i in range(2):
        sf.write(str(data / f"en{i}.wav"), rng.uniform(-0.1, 0.1, 5 * SAMPLE_RATE).astype("float32"), SAMPLE_RATE)
    (data / "manifest.jsonl").write_text("\n".join(json.dumps(
        {"id": f"en{i}", "lang": "en", "wav": f"en{i}.wav", "ref_text": "x"}) for i in range(2)), "utf-8")
    out = ll.build(data, tmp_path / "clip.wav")
    audio, sr = sf.read(str(out))
    assert sr == SAMPLE_RATE and len(audio) == int(ll.CLIP_S * SAMPLE_RATE)


def test_eval_engine_names_are_accepted_by_the_cli_1517():
    """#1517: eval.yml passes `--engine hymt2-cpu`; the tinglongwu CLI must accept the mapped name (exit 2 before)."""
    from tinglongwu import cli
    from tinglongwu.engines import ENGINES

    for name in ("hymt2", "hymt2-cpu", "hymt2-7b", "auto"):
        assert ll.cli_engine(name) in ENGINES
        args = cli.parse_args(["--file", "x.wav", "--engine", ll.cli_engine(name)])
        assert args.engine == ll.cli_engine(name)


def test_report_names_the_runner_cpu_2208(tmp_path):
    cpuinfo = tmp_path / "cpuinfo"
    cpuinfo.write_text("processor\t: 0\nmodel name\t: Fake EPYC 7763\n\nprocessor\t: 1\nmodel name\t: Fake EPYC 7763\n")
    info = ll.cpu_info(str(cpuinfo))
    assert info == {"cpu_model": "Fake EPYC 7763", "cpu_cores": 2}
    res = {"lag_60s": 8.0, "pass": True, "fails": [], "lines": 5, "skipped": 0, "music_lines": [], "busy_cores": 1, **info}
    line = ll.report(res)
    assert "Fake EPYC 7763" in line and "2 logical cores" in line and "1 busy core(s)" in line
    assert ll.LAG_AT_60_MAX == 11.0 and ll.GROWTH_MAX == 4.5


PASS_LINE = ("2026-12-09T15:00:02.3041816Z Live lag on a busy CPU (#1369): 60 s: 8.05 s, 180 s: 10.15 s; median shown "
             "after end of speech: source 2.6 s, translation 4.67 s; 26 lines, 0 shown untranslated to catch up; "
             "music-only lines: 0. PASS CPU: Intel(R) Xeon(R) 6975P-C, 4 logical cores, 1 busy core(s).")
FAIL_LINE = ("2026-12-09T14:06:42Z Live lag on a busy CPU (#1369): 60 s: 10.37 s, 180 s: 12.84 s; median shown after "
             "end of speech: source 4.58 s, translation 7.2 s; 25 lines, 0 shown untranslated to catch up; music-only "
             "lines: 0. FAIL: lag at 60 s 10.4 s > 9.5 s CPU: AMD EPYC 7763 64-Core Processor, 4 logical cores, 1 busy core(s).")


def test_parse_log_line_pass_and_fail_formats_2236():
    ok, bad = ll.parse_log_line(PASS_LINE), ll.parse_log_line(FAIL_LINE)
    assert ok == {"lag_60": 8.05, "lag_180": 10.15, "growth": 2.1, "verdict": "PASS", "cpu": "Intel(R) Xeon(R) 6975P-C"}
    assert bad["verdict"] == "FAIL" and bad["growth"] == 2.47 and bad["cpu"].startswith("AMD EPYC 7763")
    assert ll.parse_log_line("some other log line") is None


def test_baseline_table_has_links_and_percentiles_2236(tmp_path, capsys):
    (tmp_path / "111.log").write_text("noise\n" + PASS_LINE + "\n")
    (tmp_path / "222.log").write_text(FAIL_LINE + "\n")
    (tmp_path / "333.log").write_text("step skipped, no report line\n")
    assert ll.main(["baseline", str(tmp_path / "111.log"), str(tmp_path / "222.log"), str(tmp_path / "333.log")]) == 0
    out = capsys.readouterr().out
    assert "actions/runs/111 |" in out and "actions/runs/222 |" in out and "runs/333" not in out
    assert "p50 (2 runs) | | 9.21 | 11.50 | 2.29" in out
    assert ll.percentile([1.0, 2.0, 3.0, 4.0], 50) == 2.5


def test_cpu_info_without_cpuinfo_still_has_fields_2208(tmp_path):
    info = ll.cpu_info(str(tmp_path / "missing"))
    assert info["cpu_model"] and info["cpu_cores"] >= 1
