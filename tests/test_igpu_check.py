"""#2315: scripts/bench/igpu_check.py with fake recognizers (no GPU, no model, no Piper)."""
import importlib.util
import json
import sys
from pathlib import Path

import numpy as np
import pytest

REPO = Path(__file__).resolve().parents[1]
SCRIPT = REPO / "scripts" / "bench" / "igpu_check.py"
for _p in ("core", "flow", "ui", "system"):
    sys.path.insert(0, str(REPO / "src" / _p))


@pytest.fixture(scope="module")
def ic():
    spec = importlib.util.spec_from_file_location("igpu_check", SCRIPT)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


class FakeASR:
    def __init__(self, device="vulkan", text=None):
        self.device, self.text = device, text

    def warm_up(self):
        pass

    def transcribe(self, audio):
        return type("T", (), {"text": self.text if self.text is not None else self.ref})()


class FakeMT:
    def __init__(self):
        self.calls = 0

    def translate(self, text, src, tgt):
        self.calls += 1
        return type("T", (), {"text": "x"})()


def _rows(ic, n=3):
    return [dict(r, wav=f"wav/{r['id']}.wav") for r in ic._ab().lines()[:n]]


def _load(r):
    return np.zeros(32000, np.float32)  # 2 s


def _clock():
    t = [0.0]

    def c():
        t[0] += 0.5
        return t[0]
    return c


class Perfect(FakeASR):
    """Returns each line's own reference text, in order."""
    def __init__(self, rows, device="vulkan"):
        super().__init__(device)
        self.it = iter(rows * 2)

    def transcribe(self, audio):
        return type("T", (), {"text": next(self.it)["ref_text"]})()


def test_installed_models_orders_and_finds_quant(ic, tmp_path):
    for n in ("large-v3-turbo-q5_0", "small", "medium", "tiny"):
        (tmp_path / f"ggml-{n}.bin").write_bytes(b"x")
    assert ic.installed_models(tmp_path) == ["small", "medium", "large-v3-turbo-q5_0"]


def test_setup_line_lists_only_what_is_missing(ic):
    full = {"pack": True, "mt": True, "piper": True, "models": list(ic.SIZES)}
    assert ic.setup_line(full) == ""
    line = ic.setup_line({"pack": False, "mt": True, "piper": False, "models": ["small"]})
    assert line == ("tlwu-setup --vulkan-pack --whisper-cpp medium --whisper-cpp large-v3-turbo "
                    "--piper-engine --piper-ru")


def test_missing_prerequisite_exits_2_with_one_line_and_does_no_work(ic, tmp_path):
    out = []
    a = type("A", (), {"quick": True})()
    have = {"pack": False, "mt": False, "piper": True, "models": ["small"]}
    rc = ic.run(a, have, [], tmp_path, say=out.append, make_asr=lambda m: pytest.fail("must not run"))
    assert rc == 2
    cmds = [x for x in "\n".join(out).splitlines() if "tlwu-setup" in x]
    assert len(cmds) == 1 and "--vulkan-pack" in cmds[0] and "--hymt" in cmds[0]


def test_no_vulkan_device_exits_2(ic, tmp_path):
    out = []
    have = {"pack": True, "mt": True, "piper": True, "models": list(ic.SIZES)}
    assert ic.run(type("A", (), {"quick": True})(), have, ["no Vulkan device found"], tmp_path, say=out.append) == 2


def test_measure_row_numbers_and_mt_runs_during_second_pass(ic):
    rows = _rows(ic)
    mt = FakeMT()
    r = ic.measure("small", rows, lambda m: Perfect(rows), _load, lambda: mt, clock=_clock())
    assert r["wer"] == 0.0 and r["lines"] == 3
    assert r["rtf_alone"] == pytest.approx(0.25) and r["rtf_mt"] == pytest.approx(0.25)


def test_failed_load_and_cpu_fallback_are_na_rows(ic):
    rows = _rows(ic)

    def boom(m):
        raise OSError("no gpu")

    bad = ic.measure("medium", rows, boom, _load, clock=_clock())
    cpu = ic.measure("small", rows, lambda m: Perfect(rows, device="cpu"), _load, clock=_clock())
    for r in (bad, cpu):
        assert r["wer"] is None and r["rtf_alone"] is None and r["rtf_mt"] is None
        assert ic.row_text(r).count("n/a") == 3


def test_mt_missing_gives_na_only_in_mt_column(ic):
    rows = _rows(ic)
    r = ic.measure("small", rows, lambda m: Perfect(rows), _load, lambda: None, clock=_clock())
    assert r["rtf_alone"] is not None and r["rtf_mt"] is None


def _data(ic, root):
    (root / "wav").mkdir(parents=True)
    (root / "manifest.jsonl").write_text(
        "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in _rows(ic, 12)), "utf-8")


def test_output_has_no_path_text_or_names_and_na_fit_row(ic, tmp_path):
    data = tmp_path / "secret-dir" / "data"
    _data(ic, data)
    out = []
    have = {"pack": True, "mt": True, "piper": True, "models": list(ic.SIZES)}
    rows = _rows(ic, 12)
    rc = ic.run(type("A", (), {"quick": True})(), have, [], tmp_path, data=data, say=out.append,
                make_asr=lambda m: Perfect(rows[:10]) if m == "small" else (_ for _ in ()).throw(OSError("x")),
                make_mt=lambda: FakeMT(), load_audio=_load)
    text = "\n".join(out)
    assert rc == 0
    assert "secret-dir" not in text and str(tmp_path) not in text
    assert not any("\u0400" <= ch <= "\u04ff" for ch in text)  # no ru transcript
    assert "medium" in text and text.count("n/a") >= 8  # failed model + fitted-window row
    assert "fitted window" in text


def test_ctrl_c_removes_the_temp_folder(ic, tmp_path, monkeypatch):
    made = []

    def fake_synth(data, mdir):
        _data(ic, data)
        made.append(data)

    def interrupt(m):
        raise KeyboardInterrupt

    monkeypatch.setattr(ic, "synth", fake_synth)
    have = {"pack": True, "mt": True, "piper": True, "models": list(ic.SIZES)}
    rc = ic.run(type("A", (), {"quick": True})(), have, [], tmp_path, say=lambda s: None,
                make_asr=interrupt, make_mt=lambda: None, load_audio=_load)
    assert rc == 130 and made and not made[0].exists()
