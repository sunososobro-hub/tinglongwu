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
    for i, k in enumerate(bso.turn_plan(2)):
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
