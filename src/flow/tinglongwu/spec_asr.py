"""#2319 (spike, TLWU_SPEC_ASR=1, off by default): recognize during the pause, before the cut.

The segmenter announces a tentative segment (`Segmenter.on_tentative`) once per pause, about 0.35 s before the real
cut. When nothing else waits for ASR, the pipeline decodes it right away and keeps the result. At the real cut the
kept result is used when the cut has the same epoch and speech end (the speaker really stopped), so the final line
does not wait for a decode; otherwise it is discarded and the recognizer's state is put back as if it had never run.
"""
from __future__ import annotations

import copy
import os
from typing import NamedTuple

import numpy as np

from .segment import SPEC_ASR_ENV

# Recognizer state one decode changes (asr.FasterWhisperRecognizer / asr_vulkan): previous-text prompt, locked
# language, candidate language, budget-cut tail and counters. Heard scenario terms live on the glossary (`recent`).
STATE_KEYS = ("_last", "lang", "_cur", "_tail", "_was_cut", "dropped", "cut")
_MISSING = object()


def enabled(draft=None) -> bool:
    """TLWU_SPEC_ASR=1, and no --stream drafts (they share the model lock; out of scope for the spike)."""
    return os.environ.get(SPEC_ASR_ENV, "").strip() == "1" and draft is None


class Tentative(NamedTuple):
    """Queue item: the segment a pause cut would yield now, its epoch and speech end (absolute input sample)."""

    audio: np.ndarray
    epoch: int
    speech_end: int


def snapshot(rec) -> tuple[dict, list | None]:
    """The recognizer state a transcribe() may change, copied so restore() can undo that call."""
    d = getattr(rec, "__dict__", {})
    st = {}
    for k in STATE_KEYS:
        v = d.get(k, _MISSING)
        st[k] = v if v is _MISSING else copy.copy(v)
    g = getattr(rec, "glossary", None)
    heard = list(g.recent) if g is not None and isinstance(getattr(g, "recent", None), list) else None
    return st, heard


def restore(rec, snap: tuple[dict, list | None]) -> None:
    """Put back the state snapshot() saw (a key that did not exist then is removed again)."""
    st, heard = snap
    d = getattr(rec, "__dict__", None)
    if d is not None:
        for k, v in st.items():
            if v is _MISSING:
                d.pop(k, None)
            else:
                d[k] = v
    if heard is not None:
        rec.glossary.recent = heard


class Spec:
    """The one kept tentative decode (consumer thread only) and the per-run counts."""

    def __init__(self):
        self.started = 0
        self.used = 0
        self.hold = None  # (epoch, speech_end, transcript, recognizer, snapshot) of the kept decode

    def decode(self, item: Tentative, rec) -> None:
        """Transcribe the tentative segment with `rec` and keep the result; a budget cut (undecoded tail) is not
        kept, since the real cut would then decode the tail too."""
        self.drop()  # an older kept decode no longer matches anything: speech went on after it
        snap = snapshot(rec)
        self.started += 1
        try:
            t = rec.transcribe(item.audio)
        except BaseException:
            restore(rec, snap)
            raise
        pop_tail = getattr(rec, "pop_tail", None)
        tail = pop_tail() if callable(pop_tail) else None
        if tail is not None and len(tail):
            restore(rec, snap)
            return
        self.hold = (item.epoch, item.speech_end, t, rec, snap)

    def take(self, epoch, speech_end, rec, whole: bool):
        """At a real segment: (True, transcript) when the kept decode is for this very cut (same epoch and speech
        end, same model, a whole segment: no catch-up join or budget-cut tail); otherwise (False, None) and the kept
        decode is discarded with the recognizer state restored."""
        h = self.hold
        if h is not None and whole and speech_end is not None and (h[0], h[1]) == (epoch, speech_end) and h[3] is rec:
            self.hold = None
            self.used += 1
            return True, h[2]
        self.drop()
        return False, None

    def drop(self) -> None:
        if self.hold is not None:
            restore(self.hold[3], self.hold[4])
            self.hold = None
