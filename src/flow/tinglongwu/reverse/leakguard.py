"""#2118: meeting mode, the other side's speech leaking from the headset into the mic must never be sent.

Whisper decoding foreign speech with the language forced to ours writes a translation of it (model behaviour), so
the leak came out as a fluent "own" line, went through MT and was spoken back into the meeting. Two guards run on
each speak-side segment before the decode (both on in meeting mode; --no-leak-guard turns them off):
- far-end gate (cheap, first): while the listen side's capture had speech within FAR_END_HOLD_S s, a mic segment is
  dropped unless its RMS is at least NEAR_OVER_FAR_DB dB above the leak level, the median mic frame RMS measured
  while the far end talks (needs LEAK_MIN frames; unknown -> the gate passes everything). Reason `far_end`.
- language check: Whisper's own language detection on the segment (faster-whisper detect_language, whisper.cpp
  tlwu_whisper_lang_detect on the Vulkan path). Our language not on top and the top one >= LEAK_LANG_P ->
  `other_language=<code>`. A backend without detection, or a detection error, never drops anything.

Where the numbers come from:
- LEAK_LANG_P 0.5: the top language then outweighs all others together, ours included, so the detector is not torn
  between our language and another one. Whisper's detection on clean speech in a supported language is far above it
  (the leak in the owner's meeting was plain Russian). The test fixture (tests/test_leak_guard_2118.py) keeps its
  ambiguous Chinese cases (ja 0.45, en 0.38 on top) below it: 0 real lines dropped.
- FAR_SPEECH_RMS 1e-3: gate.MIN_RMS, the silence floor the speak side already uses; the loopback is digital audio.
- FAR_END_HOLD_S 1.5: a leaked word reaches the mic within the same audio block as the loopback; 1.5 s covers the
  gaps between the far end's words, so a phrase that ends a moment after them is still judged against them.
- NEAR_OVER_FAR_DB 6.0: twice the leak's amplitude. A headset mic picks the wearer's voice up far louder than its own
  earpiece's leak, so a real line clears 6 dB easily while the leak (0 dB by definition) never does.
- LEAK_WINDOW 400 frames (a few seconds of far-end talk at the capture's block size), LEAK_MIN 10: the median of the
  recent window follows a level change and ignores the short moments both sides talk at once."""
from __future__ import annotations

import sys
import threading
import time
from collections import deque

import numpy as np

LEAK_LANG_P = 0.5
FAR_SPEECH_RMS = 1e-3
FAR_END_HOLD_S = 1.5
NEAR_OVER_FAR_DB = 6.0
LEAK_WINDOW = 400
LEAK_MIN = 10
_FAMILY = {"yue": "zh"}  # Whisper may call Taiwanese / Cantonese-accented Mandarin "yue": still our Chinese


def _base(lang: str | None) -> str:
    code = (lang or "").lower().replace("_", "-").split("-")[0]
    return _FAMILY.get(code, code)


def other_language(top: str | None, p: float, user_lang: str | None, p_min: float = LEAK_LANG_P) -> str | None:
    """The leaked language's code when `top` (probability p) is not the user's language and p >= p_min, else None."""
    mine = _base(user_lang)
    if not top or mine in ("", "auto") or _base(top) == mine or p < p_min:
        return None
    return _base(top)


def _rms(frame) -> float:
    x = np.asarray(frame, dtype=np.float64).ravel()
    return float(np.sqrt(np.mean(np.square(x)))) if x.size else 0.0


class FarEnd:
    """When the far end (the listen side's capture) last talked, and the mic's leak level while it talks.
    far_frame() is fed by the listen side's capture thread, mic_frame() by the speak side's."""

    def __init__(self, hold: float = FAR_END_HOLD_S, margin_db: float = NEAR_OVER_FAR_DB,
                 speech_rms: float = FAR_SPEECH_RMS, window: int = LEAK_WINDOW, min_n: int = LEAK_MIN,
                 clock=time.monotonic):
        self.hold, self.margin_db, self.speech_rms, self.min_n, self.clock = hold, margin_db, speech_rms, min_n, clock
        self._last = float("-inf")
        self._leak: deque = deque(maxlen=window)
        self._lock = threading.Lock()

    def far_frame(self, frame) -> None:
        if _rms(frame) >= self.speech_rms:
            with self._lock:
                self._last = self.clock()

    def active(self, now: float | None = None) -> bool:
        now = self.clock() if now is None else now
        with self._lock:
            return now - self._last <= self.hold

    def mic_frame(self, frame) -> None:
        if self.active():
            r = _rms(frame)
            with self._lock:
                self._leak.append(r)

    def leak_level(self) -> float | None:
        with self._lock:
            return float(np.median(self._leak)) if len(self._leak) >= self.min_n else None

    def is_leak(self, rms: float, now: float | None = None) -> bool:
        """True for a mic segment of this RMS heard while the far end talks and not margin_db above the leak."""
        if not self.active(now):
            return False
        leak = self.leak_level()
        return bool(leak) and rms < leak * 10 ** (self.margin_db / 20.0)


class LeakGuard:
    """Both guards for one speak side; check() -> "" (send on) or the drop reason."""

    def __init__(self, user_lang: str, far: FarEnd | None = None, p_min: float = LEAK_LANG_P, out=None):
        self.user_lang, self.far, self.p_min = user_lang, far, p_min
        self.out = out or (lambda m: print(m, file=sys.stderr, flush=True))

    def announce(self) -> None:
        f = self.far or FarEnd()
        self.out(f"tlwu: leak guard on (other language p>={self.p_min:g}; far end hold {f.hold:g} s, "
                 f"near over far {f.margin_db:g} dB; --no-leak-guard turns it off)")

    def check(self, seg, rms: float, asr) -> str:
        if self.far is not None and self.far.is_leak(rms):
            return "far_end"
        detect = getattr(asr, "detect_language", None)
        if detect is None:
            return ""
        try:
            r = detect(seg)
        except Exception:  # noqa: BLE001 - the check must never stop the speak side
            return ""
        if not r:
            return ""
        code = other_language(r[0], float(r[1]), self.user_lang, self.p_min)
        return f"other_language={code}" if code else ""


class TapSource:
    """A capture source whose frames also go to tap(frame) (FarEnd.far_frame / mic_frame)."""

    def __init__(self, source, tap):
        self.source, self.tap = source, tap

    def frames(self):
        for f in self.source.frames():
            self.tap(f)
            yield f

    def __getattr__(self, name):
        return getattr(self.source, name)


_far = FarEnd()


def far_end() -> FarEnd:
    """The process-wide far-end state (meeting mode: listen and speak sides run in one process)."""
    return _far
