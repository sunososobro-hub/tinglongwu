"""#2271: check_model classifies a Whisper model as keeps-up / borderline / too-slow from its real-time factor.
Fake clock + fake transcriber, no download."""
from __future__ import annotations

import numpy as np
import pytest
import soundfile as sf

from tinglongwu import speedprobe


@pytest.fixture
def clip(tmp_path):
    p = tmp_path / "clip.wav"
    sf.write(str(p), np.zeros(32000, dtype="float32"), 16000)  # 2 s
    return p


class Fake:
    def __init__(self, rtf):
        self.rtf, self.now, self.loaded = rtf, 0.0, []

    def __call__(self):
        return self.now

    def make_asr(self, models_dir, size):
        self.loaded.append(size)

        def transcribe(audio):
            self.now += self.rtf * len(audio) / 16000
        return transcribe


@pytest.mark.parametrize("rtf,verdict", [(0.3, "keeps-up"), (0.5, "keeps-up"), (0.8, "borderline"),
                                          (1.0, "borderline"), (2.37, "too-slow")])
def test_verdicts(clip, tmp_path, rtf, verdict):
    f = Fake(rtf)
    v, got = speedprobe.check_model("small", tmp_path, make_asr=f.make_asr, clip=clip, clock=f, installed=["small"])
    assert v == verdict
    assert got == pytest.approx(rtf)
    assert f.loaded == ["small"]


def test_not_installed_is_not_timed(clip, tmp_path):
    f = Fake(0.1)
    assert speedprobe.check_model("medium", tmp_path, make_asr=f.make_asr, clip=clip, clock=f,
                                  installed=["small"]) == ("not-installed", None)
    assert f.loaded == []


def test_not_installed_from_models_dir(clip, tmp_path):
    (tmp_path / "whisper-tiny").mkdir()
    f = Fake(0.1)
    assert speedprobe.check_model("base", tmp_path, make_asr=f.make_asr, clip=clip, clock=f)[0] == "not-installed"
    assert speedprobe.check_model("tiny", tmp_path, make_asr=f.make_asr, clip=clip, clock=f)[0] == "keeps-up"


# --- #2316: the check times the engine a live session would really use -------------------------------------------
class VkFake(Fake):
    """Vulkan engine at `rtf`; its CPU engine (make_asr) runs at `cpu_rtf` on the same fake clock."""

    def __init__(self, rtf, fail=False, cpu_rtf=9.0):
        super().__init__(cpu_rtf)
        self.vk_rtf, self.fail, self.calls = rtf, fail, 0

    def make_vulkan(self, models_dir, size):
        if self.fail:
            raise RuntimeError("vulkan init failed")
        self.loaded.append("vulkan:" + size)

        def transcribe(audio):
            self.calls += 1
            self.now += self.vk_rtf * len(audio) / 16000
        return transcribe


def _check(f, clip, tmp_path, vk, installed):
    return speedprobe.check_model("turbo", tmp_path, make_asr=f.make_asr, clip=clip, clock=f,
                                  installed=installed, make_vulkan=f.make_vulkan, use_vulkan=lambda s, d: vk)


def test_vulkan_chosen_is_warmed_up_and_timed_alone(clip, tmp_path):
    f = VkFake(0.4, cpu_rtf=5.0)
    v, rtf = _check(f, clip, tmp_path, True, ["turbo"])
    assert (v, rtf) == ("keeps-up", pytest.approx(0.4))
    assert f.loaded == ["vulkan:turbo"]
    assert f.calls == 2  # one warm-up decode + the timed pass


def test_cpu_chosen_when_vulkan_is_not_used(clip, tmp_path):
    f = VkFake(0.1, cpu_rtf=2.0)
    assert _check(f, clip, tmp_path, False, ["turbo"])[0] == "too-slow"
    assert f.loaded == ["turbo"]  # only the CPU engine was built


def test_ggml_only_size_counts_as_installed_when_vulkan_is_used(clip, tmp_path):
    f = VkFake(0.3)
    assert _check(f, clip, tmp_path, True, [])[0] == "keeps-up"
    assert _check(VkFake(0.3), clip, tmp_path, False, [])[0] == "not-installed"


def test_vulkan_load_failure_times_the_cpu_engine_or_is_not_installed(clip, tmp_path):
    f = VkFake(0.1, fail=True, cpu_rtf=0.6)
    assert _check(f, clip, tmp_path, True, ["turbo"]) == ("borderline", pytest.approx(0.6))
    assert f.loaded == ["turbo"]
    assert _check(VkFake(0.1, fail=True, cpu_rtf=0.6), clip, tmp_path, True, []) == ("not-installed", None)


def test_use_vulkan_rules(tmp_path):
    ok = dict(cuda=lambda: False, vulkan=lambda: True, ready=lambda d, s: True, allowed=lambda: True)
    assert speedprobe._use_vulkan("turbo", tmp_path, env={}, **ok)
    assert not speedprobe._use_vulkan("turbo", tmp_path, env={"TLWU_DEVICE": "cpu"}, **ok)
    assert not speedprobe._use_vulkan("turbo", tmp_path, env={}, **{**ok, "cuda": lambda: True})
    assert not speedprobe._use_vulkan("turbo", tmp_path, env={}, **{**ok, "vulkan": lambda: False})
    assert not speedprobe._use_vulkan("turbo", tmp_path, env={}, **{**ok, "ready": lambda d, s: False})
    assert not speedprobe._use_vulkan("turbo", tmp_path, env={}, **{**ok, "allowed": lambda: False})
    boom = lambda: 1 / 0  # noqa: E731
    assert not speedprobe._use_vulkan("turbo", tmp_path, env={}, **{**ok, "vulkan": boom})
