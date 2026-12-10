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
