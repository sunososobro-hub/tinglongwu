"""#2118: meeting mode drops the other side's speech leaking into the mic (language check + far-end gate)."""
from __future__ import annotations

import ctypes

import numpy as np

from tinglongwu import asr_shared
from tinglongwu.asr import FasterWhisperRecognizer, Transcript
from tinglongwu.asr_vulkan import WhisperCppBackend, WhisperCppVulkanRecognizer
from tinglongwu.reverse import leakguard
from tinglongwu.reverse.gate import DropReport
from tinglongwu.reverse.leakguard import FarEnd, LeakGuard, TapSource, other_language
from tinglongwu.reverse.live import recognize_utterances

SR = 16000


def _clip(level: float, seconds: float = 1.5, seed: int = 0) -> np.ndarray:
    """Speech-like noise at a given RMS (the guard only looks at level and the stubbed detection)."""
    x = np.random.default_rng(seed).standard_normal(int(SR * seconds))
    return (x / np.sqrt(np.mean(x ** 2)) * level).astype(np.float32)


class FakeASR:
    """Whisper with language forced to zh: every segment comes out as Chinese text (a leak is "translated"),
    and detect_language answers from the stubbed table, like the real model's top language and probability."""

    def __init__(self, table):
        self.table = table  # id(segment) -> (text, (top language, probability))
        self.decoded: list[str] = []

    def detect_language(self, seg):
        return self.table[id(seg)][1]

    def transcribe(self, seg):
        text = self.table[id(seg)][0]
        self.decoded.append(text)
        return Transcript(text=text, lang="zh")


# The fixture: the owner's meeting case (Russian leak at a low level) and real Chinese lines, including ones
# whose detection is ambiguous (short / accented: another language on top but below LEAK_LANG_P).
LEAKS = [("我們下週再討論這個計畫", ("ru", 0.93)), ("價格已經包含運費了", ("ru", 0.81)), ("請大家看一下螢幕", ("ru", 0.66))]
CHINESE = [("我覺得這個方案可以", ("zh", 0.97)), ("那我們先這樣決定", ("zh", 0.88)), ("好的沒問題", ("ja", 0.45)),
           ("這個版本下週上線", ("en", 0.38)), ("我這邊聽得很清楚", ("yue", 0.71)), ("謝謝大家今天的時間", ("zh", 0.99))]


def _run(items, far=None, lang="zh"):
    segs, table = [], {}
    for i, (text, det, level) in enumerate(items):
        seg = _clip(level, seed=i)
        segs.append(seg)
        table[id(seg)] = (text, det)
    lines: list[str] = []
    rep = DropReport(out=lines.append)
    asr = FakeASR(table)
    out = list(recognize_utterances(segs, asr, src=lang, report=rep, leak=LeakGuard(lang, far, out=lines.append)))
    return out, lines, asr


def test_leak_guard_russian_leak_is_dropped_chinese_lines_pass():
    items = [(t, d, 0.01) for t, d in LEAKS] + [(t, d, 0.05) for t, d in CHINESE]
    out, lines, asr = _run(items)
    assert out == [t for t, _ in CHINESE]  # 0 of the fixture's 6 real Chinese lines wrongly dropped
    assert lines.count("speak gate: dropped 1 segment(s) (other_language=ru)") == len(LEAKS)
    assert not set(asr.decoded) & {t for t, _ in LEAKS}  # dropped before the decode: no Whisper time spent on it


def test_leak_guard_other_language_rules():
    assert other_language("ru", 0.93, "zh") == "ru"
    assert other_language("ru", 0.49, "zh") is None  # below LEAK_LANG_P
    assert other_language("zh", 0.99, "zh") is None
    assert other_language("yue", 0.8, "zh") is None and other_language("zh", 0.9, "zh-tw") is None
    assert other_language("zh", 0.9, "en") == "zh"
    assert other_language("ru", 0.99, "auto") is None  # nothing forced, nothing to check
    assert leakguard.LEAK_LANG_P == 0.5


def test_leak_guard_detection_missing_or_failing_never_drops():
    class NoDetect:
        pass

    class Broken:
        def detect_language(self, seg):
            raise RuntimeError("boom")

    g = LeakGuard("zh")
    assert g.check(_clip(0.05), 0.05, NoDetect()) == ""
    assert g.check(_clip(0.05), 0.05, Broken()) == ""


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


def _far(clock):
    return FarEnd(hold=1.5, margin_db=6.0, min_n=10, clock=clock)


def test_leak_guard_far_end_gate_rms_sequences():
    c = Clock()
    f = _far(c)
    assert not f.active() and not f.is_leak(0.001)
    for _ in range(20):  # far end talks; the mic hears only its leak at RMS 0.01
        f.far_frame(np.full(480, 0.2, np.float32))
        f.mic_frame(np.full(480, 0.01, np.float32))
        c.t += 0.03
    assert abs(f.leak_level() - 0.01) < 1e-6
    assert f.is_leak(0.012)  # 1.6 dB over the leak: the leak itself
    assert not f.is_leak(0.03)  # 9.5 dB over it: the wearer talking over them
    c.t += 1.6  # the far end has been quiet longer than FAR_END_HOLD_S
    assert not f.active() and not f.is_leak(0.012)
    f.mic_frame(np.full(480, 0.5, np.float32))  # mic frames while they are quiet never count as leak
    assert abs(f.leak_level() - 0.01) < 1e-6


def test_leak_guard_far_end_gate_needs_a_measured_leak_level():
    c = Clock()
    f = _far(c)
    f.far_frame(np.full(480, 0.2, np.float32))
    for _ in range(9):
        f.mic_frame(np.full(480, 0.01, np.float32))
    assert f.active() and f.leak_level() is None and not f.is_leak(0.005)  # < LEAK_MIN frames: pass
    f.far_frame(np.zeros(480, np.float32))  # loopback silence never marks far-end speech
    c.t += 2.0
    assert not f.active()


def test_leak_guard_far_end_drop_in_recognize_utterances():
    c = Clock()
    f = _far(c)
    for _ in range(20):
        f.far_frame(np.full(480, 0.2, np.float32))
        f.mic_frame(np.full(480, 0.01, np.float32))
    # a same-language leak (detection says zh) is still caught by its level; the wearer's own line passes
    out, lines, asr = _run([("你好我是對方", ("zh", 0.95), 0.011), ("我聽到了謝謝", ("zh", 0.97), 0.05)], far=f)
    assert out == ["我聽到了謝謝"]
    assert lines == ["speak gate: dropped 1 segment(s) (far_end)"]
    assert asr.decoded == ["我聽到了謝謝"]


def test_leak_guard_tap_source_feeds_frames_and_forwards():
    class Src:
        name = "mic"

        def frames(self):
            yield from (np.zeros(4), np.ones(4))

    seen = []
    t = TapSource(Src(), seen.append)
    assert len(list(t.frames())) == 2 and len(seen) == 2 and t.name == "mic"


def test_leak_guard_faster_whisper_and_vulkan_recognizers_detect():
    class Model:
        def detect_language(self, audio):
            return "ru", 0.9, [("ru", 0.9), ("zh", 0.05)]

    fw = FasterWhisperRecognizer.__new__(FasterWhisperRecognizer)
    fw.model = Model()
    assert fw.detect_language(_clip(0.01)) == ("ru", 0.9)

    class Backend:
        def transcribe(self, audio, language):
            return None

        def detect_language(self, audio):
            return "ru", 0.8

    vk = WhisperCppVulkanRecognizer("/nonexistent", "small", "zh", pack_dir=".", backend_loader=lambda *a: Backend())
    assert vk.detect_language(_clip(0.01)) == ("ru", 0.8)
    old = WhisperCppVulkanRecognizer("/nonexistent", "small", "zh", pack_dir=".",
                                     backend_loader=lambda *a: type("Old", (), {"transcribe": Backend.transcribe})())
    assert old.detect_language(_clip(0.01)) is None  # an older pack: no check, no error


def _bare_backend(lib):
    b = WhisperCppBackend.__new__(WhisperCppBackend)
    b._lock = __import__("threading").Lock()
    b._ctx, b._lib, b._threads = 1, lib, 2
    return b


def test_leak_guard_whisper_cpp_backend_lang_detect():
    class Fn:
        def __call__(self, ctx, pcm, n, threads, lang_out, lang_len, prob):
            lang_out.value = b"ru"
            ctypes.cast(prob, ctypes.POINTER(ctypes.c_float)).contents.value = 0.875
            self.n = n
            return 0

    lib = type("Lib", (), {"tlwu_whisper_free": staticmethod(lambda ctx: None)})()
    lib.tlwu_whisper_lang_detect = Fn()
    b = _bare_backend(lib)
    assert b.detect_language(_clip(0.01, seconds=1.0)) == ("ru", 0.875)
    assert lib.tlwu_whisper_lang_detect.n == SR
    old = _bare_backend(type("OldLib", (), {"tlwu_whisper_free": staticmethod(lambda ctx: None)})())  # pre-#2118 lib
    assert old.detect_language(_clip(0.01)) is None


def test_leak_guard_shared_queue_routes_detection_to_the_one_model():
    class Backend:
        def __init__(self):
            self.calls = []

        def transcribe(self, audio, language):
            self.calls.append(("transcribe", language))
            return ("文字", language or "zh", 0.0, -0.2)

        def detect_language(self, audio):
            self.calls.append(("detect", None))
            return "ru", 0.9

    be = Backend()
    shared = asr_shared.SharedASR(be, start=False)
    speak = asr_shared.SideBackend(shared, "speak")
    assert speak.detect_language(_clip(0.01)) == ("ru", 0.9)
    assert speak.transcribe(_clip(0.01), "zh")[0] == "文字"
    assert be.calls == [("detect", None), ("transcribe", "zh")]


def test_leak_guard_flag_and_meeting_default():
    from tinglongwu.reverse.args import build_parser

    assert build_parser().parse_args(["--no-leak-guard"]).no_leak_guard is True
    assert build_parser().parse_args([]).no_leak_guard is False
