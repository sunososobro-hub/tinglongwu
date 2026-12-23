"""#2312: TLWU_ASR_FIT=1 gives the whisper.cpp engine an encoder window fitted to the segment and, live, one decode
pass with a token cap. Off by default: then the C call is the one from before."""
from __future__ import annotations

import ctypes

import numpy as np
import pytest

from tinglongwu import asr, asr_shared, asr_vulkan as av
from tinglongwu.reverse import speak_asr

SR = asr.SAMPLE_RATE


class Fn:
    def __init__(self, impl):
        self.impl = impl

    def __call__(self, *a):
        return self.impl(*a)


class FakeLib:
    """tlwu-whisper with both transcribe functions (or only the old one); records (function, plain arguments)."""

    def __init__(self, new=True, lang=b"en"):
        self.calls = []

        def reply(name, text, lang_out, ns, lp, args):
            self.calls.append((name, args))
            text.value, lang_out.value, ns._obj.value, lp._obj.value = b" hello ", lang, 0.25, -0.5
            return 0

        self.tlwu_whisper_abi = Fn(lambda: av.WHISPER_ABI)
        self.tlwu_whisper_init = Fn(lambda path, gpu: 1)
        self.tlwu_whisper_free = Fn(lambda c: None)
        self.tlwu_whisper_transcribe = Fn(lambda c, pcm, n, lng, th, text, tl, lo, ll, ns, lp: reply(
            "v1", text, lo, ns, lp, (n, lng, th, tl, ll)))
        if new:
            self.tlwu_whisper_transcribe2 = Fn(lambda c, pcm, n, lng, th, ctx, cap, inc, text, tl, lo, ll, ns, lp: reply(
                "v2", text, lo, ns, lp, (n, lng, ctx, cap, inc)))


def _backend(tmp_path, lib):
    for name in ("lib", "model"):
        (tmp_path / name).write_bytes(b"x")
    return av.WhisperCppBackend(tmp_path / "lib", tmp_path / "model", load=lambda p: lib, threads=3)


def _rec(tmp_path, lib, lang="en", **kw):
    b = _backend(tmp_path, lib)
    return av.WhisperCppVulkanRecognizer("m", "small", lang, pack_dir="p", backend_loader=lambda *_: b, **kw)


def _audio(seconds):
    return np.zeros(int(seconds * SR), np.float32)


@pytest.mark.parametrize("flag", [None, "0", ""])
def test_flag_off_makes_the_same_c_call_as_before(tmp_path, monkeypatch, flag):
    monkeypatch.delenv("TLWU_ASR_FIT", raising=False)
    if flag is not None:
        monkeypatch.setenv("TLWU_ASR_FIT", flag)
    lib = FakeLib()
    r = _rec(tmp_path, lib, live=True)
    assert r.transcribe(_audio(3)).text == "hello" and r.partial(_audio(2)).text == "hello"
    assert lib.calls == [("v1", (3 * SR, b"en", 3, av._TEXT_MAX, 16)), ("v1", (2 * SR, b"en", 3, av._TEXT_MAX, 16))]


@pytest.mark.parametrize("seconds, ctx", [(0.5, 250), (3, 250), (3.01, 251), (8, 500), (28, 1500), (45, 1500)])
def test_window_is_the_segment_plus_margin_within_limits(seconds, ctx):
    assert av.fit_limits(seconds, live=False) == (ctx, 0, av.DEFAULT_TEMP_INC)
    assert av.fit_limits(seconds, live=True) == (ctx, asr.token_cap(seconds), 0.0)


def test_flag_on_fits_every_decode_and_only_live_limits_passes(tmp_path, monkeypatch):
    monkeypatch.setenv("TLWU_ASR_FIT", "1")
    lib = FakeLib()
    r = _rec(tmp_path, lib)
    r.transcribe(_audio(8))
    r.live = True  # as cli._run_session sets it
    r.transcribe(_audio(8))
    r.partial(_audio(1))
    assert lib.calls == [("v2", (8 * SR, b"en", 500, 0, -1.0)), ("v2", (8 * SR, b"en", 500, asr.token_cap(8), 0.0)),
                         ("v2", (SR, b"en", 250, asr.token_cap(1), 0.0))]


def test_candidate_redecode_is_fitted_too(tmp_path, monkeypatch):
    monkeypatch.setenv("TLWU_ASR_FIT", "1")
    lib = FakeLib(lang=b"fr")
    _rec(tmp_path, lib, "auto", candidates=("ja", "ru"), live=True).transcribe(_audio(2))
    assert [(n, a[1], a[2]) for n, a in lib.calls] == [("v2", b"auto", 250), ("v2", b"ja", 250)]


def test_older_library_keeps_working_with_one_note(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("TLWU_ASR_FIT", "1")
    lib = FakeLib(new=False)
    b = _backend(tmp_path, lib)
    assert not b.can_fit() and _backend(tmp_path, FakeLib()).can_fit()
    r = av.WhisperCppVulkanRecognizer("m", "small", "en", pack_dir="p", backend_loader=lambda *_: b)
    assert [r.transcribe(_audio(1)).text for _ in range(2)] == ["hello", "hello"]
    assert [n for n, _ in lib.calls] == ["v1", "v1"]
    assert capsys.readouterr().err.count("TLWU_ASR_FIT=1 has no effect") == 1


def test_c_signature_is_declared(tmp_path):
    lib = FakeLib()
    assert _backend(tmp_path, lib).can_fit()
    types = lib.tlwu_whisper_transcribe2.argtypes
    assert len(types) == 14 and types[5:8] == [ctypes.c_int, ctypes.c_int, ctypes.c_float]


def test_shared_model_passes_each_sides_limits_through_the_queue(tmp_path, monkeypatch):
    lib = FakeLib()
    shared = asr_shared.SharedASR(_backend(tmp_path, lib), start=False)

    def side(name, live):
        return asr_shared.SharedSideRecognizer("m", "small", "en", pack_dir="p", live=live,
                                               backend_loader=lambda *_: asr_shared.SideBackend(shared, name))
    listen, speak = side("listen", True), side("speak", False)
    listen.transcribe(_audio(1))
    monkeypatch.setenv("TLWU_ASR_FIT", "1")
    listen.partial(_audio(1))
    speak.transcribe(_audio(1))
    assert [(n, a[2:]) for n, a in lib.calls] == [("v1", (3, av._TEXT_MAX, 16)),
                                                  ("v2", (250, asr.token_cap(1), 0.0)), ("v2", (250, 0, -1.0))]


@pytest.mark.parametrize("live", [True, False])
@pytest.mark.parametrize("choice", ["shared", "vulkan"])
def test_speak_side_hands_its_live_mode_to_the_vulkan_engine(monkeypatch, live, choice):
    from types import SimpleNamespace

    seen = {}
    monkeypatch.setattr(asr_shared, "side_recognizer", lambda *a, **kw: (seen.update(kw), ("rec", "vulkan"))[1])
    monkeypatch.setattr(av, "WhisperCppVulkanRecognizer",
                        lambda *a, **kw: (seen.update(kw), SimpleNamespace(device="vulkan"))[1])
    a = SimpleNamespace(whisper="small", src="zh", speak_device=choice)
    _rec_, used = speak_asr.speak_recognizer(a, "m", "cpu", live, env={}, cuda=lambda: False, vulkan=lambda: True,
                                             ready=lambda *_: True, allowed=lambda: True, say=lambda m: None)
    assert used == "vulkan" and seen["live"] is live
