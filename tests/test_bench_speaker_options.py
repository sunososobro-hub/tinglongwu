"""#2234 child 1: the speaker-option survey script scores a fake model without audio models or TTS."""
import importlib.util
import sys
from pathlib import Path

import pytest

np = pytest.importorskip("numpy")
pytest.importorskip("scipy")

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
spec = importlib.util.spec_from_file_location("bench_speaker_options", ROOT / "scripts" / "bench_speaker_options.py")
bso = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bso)


def test_turn_plan_is_meeting_like_and_uses_every_speaker():
    plan = bso.turn_plan(2)
    assert len(plan) == len(bso.SENTENCES)
    assert set(plan) == {0, 1}
    assert plan[:6] == [0, 1, 0, 0, 1, 0]
    with pytest.raises(ValueError):
        bso.turn_plan(0)


def test_cost_from_fake_clock():
    ticks = iter([0.0, 0.02, 1.0, 1.04])
    run, log = bso.timed(lambda seg: [1.0], clock=lambda: next(ticks))
    run(np.zeros(bso.SR * 2, dtype=np.float32))
    run(np.zeros(bso.SR * 4, dtype=np.float32))
    c = bso.cost(log)
    assert c["n"] == 2
    assert c["p50_ms"] == pytest.approx(30.0)
    assert c["p95_ms"] == pytest.approx(40.0)
    assert c["rtf"] == pytest.approx(0.06 / 6, abs=1e-4)
    assert bso.cost([])["n"] == 0


def test_score_separates_two_fake_voices_and_reports_table():
    rng = np.random.default_rng(0)
    va, vb = rng.normal(size=64), rng.normal(size=64)
    items = []
    for k in bso.turn_plan(2):
        seg = np.full(bso.SR * 2, 0.1 if k == 0 else -0.1, dtype=np.float32)
        items.append((f"S{k + 1}", seg))

    def embed(seg):  # voice by the sign of the samples, plus a little noise
        base = va if seg[0] > 0 else vb
        return list(base + 0.05 * rng.normal(size=64))

    r = bso.score("fake", embed, items)
    assert r["acc_default"] == 100.0
    assert r["labels_default"] == 2 and r["speakers"] == 2
    assert r["n"] == len(items)
    out = bso.table([r])
    assert "| fake |" in out and "2/2" in out


def _result(**kw):
    r = {"model": "m", "acc_default": 100.0, "labels_default": 2, "speakers": 2, "p50_ms": 31.0, "p95_ms": 45.0,
         "rtf": 0.013, "acc_best": 100.0, "labels_best": 2}
    r.update(kw)
    return r


def test_gate_passes_the_child1_numbers_and_names_each_miss():
    assert bso.gate(_result()) == []
    assert bso.gate_line(_result()) == "m: default-on gate: PASS"
    assert bso.gate(_result(acc_default=85.0, labels_default=3, p50_ms=50.0)) == []  # limits are inclusive
    miss = bso.gate(_result(acc_default=84.9, labels_default=4, p50_ms=50.1))
    assert len(miss) == 3
    assert "accuracy 84.9" in miss[0] and "labels 4" in miss[1] and "p50 50.1" in miss[2]
    assert bso.gate(_result(speakers=0, labels_default=0)) == ["no scored sentences"]
    assert bso.gate_line(_result(p50_ms=80.0)).startswith("m: default-on gate: FAIL (embed p50 80.0")


def test_main_gate_prints_verdict_and_exits_zero(monkeypatch, capsys, tmp_path):
    model = tmp_path / "fake.onnx"
    model.write_bytes(b"x" * 10)
    monkeypatch.setattr(bso, "synth", lambda tts_dir, sids, cache: [("S1", np.zeros(bso.SR, dtype=np.float32))])
    monkeypatch.setattr(bso, "sherpa_embed", lambda m, threads: None)
    monkeypatch.setattr(bso, "score", lambda name, embed, items: _result(model=name, p50_ms=99.0))
    assert bso.main(["--tts-dir", str(tmp_path), "--model", str(model), "--gate"]) == 0
    out = capsys.readouterr().out
    assert "fake: default-on gate: FAIL (embed p50 99.0 ms > 50.0)" in out
