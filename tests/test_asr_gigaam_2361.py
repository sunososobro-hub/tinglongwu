"""#2361: GigaAM v3 as the opt-in Russian recognizer (stub sherpa-onnx, no download)."""
import sys
from types import SimpleNamespace

import numpy as np
import pytest

from tinglongwu import asr_gigaam as g, cli

AUDIO = np.full(16000, 0.1, dtype=np.float32)


class StubRec:
    def __init__(self, text="привет"):
        self.text, self.waves = text, []

    def create_stream(self):
        return SimpleNamespace(accept_waveform=lambda sr, w: self.waves.append((sr, w)), result=SimpleNamespace(text=""))

    def decode_stream(self, s):
        s.result.text = self.text


@pytest.fixture
def mdir(tmp_path):
    d = tmp_path / g.MODEL_DIR
    d.mkdir()
    for n in g.FILES:
        (d / n).write_bytes(b"x")
    return tmp_path


def args(*extra):
    return cli.parse_args(["--lang", "ru", *extra])


def no_whisper(*a, **k):
    raise AssertionError("Whisper was loaded")


def whisper(*a, **k):
    return SimpleNamespace(device="cpu"), "cpu"


def test_default_is_whisper_and_never_loads_sherpa(mdir, monkeypatch):
    monkeypatch.setattr(g, "make", no_whisper)
    monkeypatch.delitem(sys.modules, "sherpa_onnx", raising=False)
    a = args()
    assert a.asr_engine == "whisper"
    assert cli.live_recognizer(a, mdir, "cpu", select=whisper, vulkan=lambda: False, env={}, say=lambda m: None)[1] == "cpu"
    assert "sherpa_onnx" not in sys.modules


@pytest.mark.parametrize("compute,dev", [("cpu", "cpu"), ("auto", "cuda"), ("shared", "cpu"), ("vulkan", "cpu")])
def test_flag_uses_gigaam_on_every_device_setting(mdir, monkeypatch, compute, dev):
    rec, said = StubRec(), []
    monkeypatch.setattr(g, "_load", lambda paths, threads: rec)
    asr, backend = cli.live_recognizer(args("--asr-engine", "gigaam", "--device", compute), mdir, dev, select=no_whisper,
                                       env={}, say=said.append)
    assert backend == "gigaam" and asr.device == "cpu" and said == ["tlwu: speech model GigaAM v3 (Russian) on CPU"]
    asr.live = True
    asr.warm_up()
    assert (asr.transcribe(AUDIO).text, asr.partial(AUDIO).lang, asr.pop_tail()) == ("привет", "ru", None)
    assert rec.waves[-1][0] == 16000 and len(rec.waves[-1][1]) == 16000 + int(g.TAIL_S * 16000)


@pytest.mark.parametrize("lang", ["auto", "en"])
def test_other_languages_say_so_and_use_whisper(mdir, lang):
    said = []
    a = cli.parse_args(["--lang", lang, "--asr-engine", "gigaam"])
    assert cli.live_recognizer(a, mdir, "cpu", select=whisper, vulkan=lambda: False, env={}, say=said.append)[1] == "cpu"
    assert "only understands Russian" in said[0]


def test_missing_model_or_runtime_names_the_setup_command_and_uses_whisper(mdir, monkeypatch):
    def broken(paths, threads):
        raise ImportError("no sherpa_onnx")
    a = args("--asr-engine", "gigaam")
    for prepare in (lambda: monkeypatch.setattr(g, "_load", broken), lambda: (mdir / g.MODEL_DIR / "joiner.onnx").unlink()):
        prepare()
        said = []
        assert cli.live_recognizer(a, mdir, "cpu", select=whisper, vulkan=lambda: False, env={}, say=said.append)[1] == "cpu"
        assert g.SETUP in said[0] and said[0].endswith("this session uses Whisper")


def test_a_model_that_does_not_load_falls_back(mdir):
    def bad(paths, threads):
        raise RuntimeError("bad onnx\nstack")
    said = []
    assert g.make(args("--asr-engine", "gigaam"), mdir, say=said.append, loader=bad) is None and "bad onnx" in said[0]


def test_the_latency_controller_never_swaps_it_for_whisper(mdir, monkeypatch):
    monkeypatch.setattr("tinglongwu.models.whisper_installed", lambda m=None: ["small", "base", "tiny"])
    a = args("--asr-engine", "gigaam", "--model", "small")
    asr = object()
    got, _t, ctl = cli.make_adaptive(a, asr, None, mdir, "cpu", **cli.vulkan_ladder(a, mdir, None, None, "gigaam"))
    assert got is asr and ctl is None


def test_loops_silence_and_numbers(mdir):
    rec = StubRec()
    asr = g.GigaAMRecognizer(mdir, loader=lambda p, t: rec, glossary=SimpleNamespace(normalize_numbers=lambda s: s + "!",
                                                                                     relevant=lambda *t: []))
    assert asr.transcribe(AUDIO).text == "привет!"
    rec.text = "да да да " * 30
    t = asr.transcribe(AUDIO)
    assert t is None or len(t.text) < 30
    rec.text = "  "
    assert asr.transcribe(AUDIO) is None and asr.transcribe(AUDIO[:0]) is None


def test_threads_are_capped(monkeypatch):
    monkeypatch.setattr(g.thread_budget, "both", lambda: False)
    assert (g._threads(2), g._threads(64)) == (2, g.MAX_THREADS)
    monkeypatch.setattr(g.thread_budget, "both", lambda: True)
    monkeypatch.setattr(g.thread_budget, "current", lambda: {"asr": 1})
    assert g._threads(8) == 1


def test_setup_and_runtime_use_the_same_folder():
    setup = pytest.importorskip("tinglongwu_setup.gigaam", reason="merges separately (#2360)")
    assert (setup.DIR, tuple(setup.FILES)) == (g.MODEL_DIR, g.FILES)
