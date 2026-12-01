"""#2103: meeting mode picks each side's ASR backend (--speak-device for the speak side, --device after --listen for
the listen side) and the Linux menu cycles the split with key D. No hardware: every backend probe is faked."""
from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from tinglongwu import asr_vulkan, cli
from tinglongwu.reverse.args import build_parser
from tinglongwu.reverse.speak_asr import speak_recognizer

COMMON = Path(__file__).resolve().parent.parent / "scripts" / "tlwu_common.sh"


class Rec:
    def __init__(self, device):
        self.device = device


def _speak(a, *, vk=True, ready=True, cuda=False, vk_fails=False, env=None, dev="cpu"):
    said, built = [], []

    def cpu_factory(device):
        built.append(device)
        return Rec(device)

    def vulkan_factory():
        if vk_fails:
            raise RuntimeError("no ICD")
        built.append("vulkan")
        return Rec("cpu")

    rec, backend = speak_recognizer(a, Path("/m"), dev, True, env=env or {}, cuda=lambda: cuda,
                                    vulkan=lambda: vk, ready=lambda m, s: ready, allowed=lambda: True,
                                    cpu_factory=cpu_factory, vulkan_factory=vulkan_factory, say=said.append)
    return backend, built, said


def _speak_args(argv):
    a = build_parser().parse_args(["--mic", "--to", "ru", *argv])
    a.whisper = "small"
    return a


def test_speak_device_flag_parses_and_defaults_to_unset():
    assert _speak_args([]).speak_device is None
    for c in ("auto", "cpu", "vulkan", "cuda"):
        assert _speak_args(["--speak-device", c]).speak_device == c
    with pytest.raises(SystemExit):
        _speak_args(["--speak-device", "gpu"])


def test_listen_device_accepts_vulkan():
    assert cli.parse_args(["--device", "vulkan"]).compute == "vulkan"
    assert cli.parse_args([]).compute == "auto"


def test_speak_device_unset_keeps_the_compute_device():
    backend, built, _ = _speak(_speak_args([]), dev="cpu")  # Vulkan ready, but the old path never used it
    assert (backend, built) == ("cpu", ["cpu"])


@pytest.mark.parametrize("choice,kw,want", [
    ("cpu", {}, "cpu"),
    ("auto", {}, "vulkan"),
    ("auto", {"ready": False}, "cpu"),          # no whisper.cpp model: auto stays on the CPU
    ("auto", {"cuda": True}, "cuda"),           # cuda > vulkan
    ("vulkan", {"ready": False}, "vulkan"),     # forced: the speed check / readiness gate is skipped
    ("vulkan", {"cuda": True}, "vulkan"),       # forced beats cuda, as TLWU_DEVICE=vulkan does
    ("vulkan", {"vk_fails": True}, "cpu"),      # init failure -> CPU, never an error
    ("cuda", {}, "cpu"),                        # no CUDA -> CPU
    ("cuda", {"cuda": True}, "cuda"),
])
def test_speak_backend_per_choice(choice, kw, want):
    backend, _, _ = _speak(_speak_args(["--speak-device", choice]), **kw)
    assert backend == want


def test_forced_vulkan_without_vulkan_says_why_and_uses_cpu():
    backend, built, said = _speak(_speak_args(["--speak-device", "vulkan"]), vk=False)
    assert (backend, built) == ("cpu", ["cpu"]) and len(said) == 1


def test_speak_vulkan_does_not_touch_the_process_env(monkeypatch):
    monkeypatch.delenv("TLWU_DEVICE", raising=False)
    speak_recognizer(_speak_args(["--speak-device", "vulkan"]), Path("/m"), "cpu", True, cuda=lambda: False,
                     vulkan=lambda: True, ready=lambda m, s: True, allowed=lambda: True,
                     cpu_factory=Rec, vulkan_factory=lambda: Rec("cpu"), say=lambda m: None)
    assert "TLWU_DEVICE" not in os.environ


def _listen_backend(argv, *, vk=True, ready=True, cuda=False):
    a = cli.parse_args(argv)
    a.model = "small"
    seen = {}

    def select(mdir, size, lang, *, cuda, vulkan, env, **kw):
        seen["env"] = env
        b = asr_vulkan.choose_asr_backend(cuda=cuda, vulkan=vulkan, env=env)
        return Rec("cuda" if b == "cuda" else "cpu"), b

    _, backend = cli.live_recognizer(a, Path("/m"), "cuda" if cuda else "cpu", select=select, env={},
                                     vulkan=lambda: vk, ready=lambda m, s: ready, allowed=lambda: True,
                                     say=lambda m: None)
    return backend


@pytest.mark.parametrize("argv,kw,want", [
    ([], {}, "vulkan"),
    ([], {"ready": False}, "cpu"),
    (["--device", "cpu"], {}, "cpu"),
    (["--device", "vulkan"], {"ready": False}, "vulkan"),
    (["--device", "vulkan"], {"cuda": True}, "vulkan"),
    (["--device", "vulkan"], {"vk": False}, "cpu"),
])
def test_listen_backend_per_device(argv, kw, want):
    assert _listen_backend(argv, **kw) == want


def _menu(script, cfg, lang="en"):
    env = {**os.environ, "TLWU_CONFIG_DIR": str(cfg), "TLWU_UI_LANG": lang}
    r = subprocess.run(["bash", "-c", f'. "{COMMON.as_posix()}"; tlwu_load_i18n; {script}'], env=env,
                       capture_output=True, text=True, encoding="utf-8", check=True)
    return r.stdout


def _split_args(split, cfg):
    sp = _menu(f"tlwu_asr_speak_args {split}", cfg).split()
    li = _menu(f"tlwu_asr_listen_args {split}", cfg).split()
    return sp, li


def test_menu_default_is_todays_split_and_cycles(tmp_path):
    assert _menu("tlwu_asr_split", tmp_path) == "speak_cpu"
    seen = []
    for _ in range(4):
        _menu("tlwu_toggle_asr_split", tmp_path)
        seen.append(_menu("tlwu_asr_split", tmp_path))
    assert seen == ["shared", "auto", "listen_cpu", "speak_cpu"]  # #2116: C -> D -> A -> B -> C
    assert "meet_asr=speak_cpu" in (tmp_path / "config").read_text()


def test_menu_labels_zh_tw(tmp_path):
    got = [_menu(f'tlwu_asr_label {s}', tmp_path, "zh-TW") for s in ("auto", "listen_cpu", "speak_cpu", "shared")]
    assert got == ["A: 都用內顯 (auto)", "B: 說=內顯 聽=CPU", "C: 說=CPU 聽=內顯", "D: 共用內顯（排隊）"]  # #2116
    assert "speak=CPU listen=iGPU" in _menu("tlwu_asr_label speak_cpu", tmp_path, "en")


@pytest.mark.parametrize("split,want", [
    ("auto", ("vulkan", "vulkan")),
    ("speak_cpu", ("cpu", "vulkan")),
    ("listen_cpu", ("vulkan", "cpu")),
])
def test_each_menu_choice_gives_each_side_its_backend(split, want, tmp_path):
    sp, li = _split_args(split, tmp_path)
    speak, _, _ = _speak(_speak_args(sp))
    assert (speak, _listen_backend(li)) == want
