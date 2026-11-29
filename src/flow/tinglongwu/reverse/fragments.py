"""#2083: speak mode holds the unfinished tail of a force-cut segment (cut by --max-seg, speech goes on) and merges it
with the next segment, so a sentence cut in the middle is translated and spoken once, whole. Finished sentences in a
force-cut segment (ending in . ? ! 。 ？ ！) go out at once: people do not pause between sentences (owner, #2083).
A held tail waits at most HOLD_S seconds of silence for a continuation, then is sent anyway. Pause cuts are never held.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

HOLD_S = 2.0  # #2083 Acceptance: "held at most 2 s for a continuation, then sent anyway"
OVERLAP_WORDS = 5  # the segmenter's 0.5 s cut overlap holds about 1-2 words; a repeat this long or shorter is dropped
OVERLAP_CHARS = 6

_TRAIL = re.compile(r"(\.\.\.|…)+\s*$")  # Whisper marks a cut-off fragment with "..."
# a sentence end: . ? ! (not "..."), or CJK 。？！, optionally followed by closing quotes / brackets
_END = re.compile(r"(?<!\.)[.?!](?!\.)[\"'”’)\]]*(?=\s|$)|[。？！][」』”’）]*")
_WORD = re.compile(r"[\w']+")
_CJK = re.compile(r"[぀-ヿ㐀-鿿가-힯]")


@dataclass
class Quiet:
    """Silence (s) after the newest segment's speech so far (Segmenter.on_quiet), passed down the segment stream."""
    seconds: float


def split_finished(text: str) -> tuple[str, str]:
    """(finished sentences, unfinished tail) of `text`; either may be empty."""
    text = text.strip()
    if not text or _TRAIL.search(text):
        ends = [m.end() for m in _END.finditer(_TRAIL.sub("", text))]
    else:
        ends = [m.end() for m in _END.finditer(text)]
    if not ends:
        return "", text
    k = ends[-1]
    return text[:k].strip(), text[k:].strip()


def _norm(w: str) -> str:
    return w.casefold().strip(".,!?;:'\"")


def join_text(a: str, b: str) -> str:
    """`a` (a held fragment) + `b` (its continuation): drops Whisper's trailing "..." and the words both repeat
    (the segmenter's cut overlap is heard twice); CJK text joins without a space."""
    a, b = _TRAIL.sub("", a.strip()).rstrip(" ,"), b.strip()
    if not a:
        return b
    if not b:
        return a
    if _CJK.search(a[-1:]) or _CJK.search(b[:1]):
        for n in range(min(OVERLAP_CHARS, len(a), len(b)), 1, -1):
            if a[-n:] == b[:n]:
                b = b[n:]
                break
        return a + b
    wa, wb = a.split(), b.split()
    for n in range(min(OVERLAP_WORDS, len(wa), len(wb)), 0, -1):
        if [_norm(w) for w in wa[-n:]] == [_norm(w) for w in wb[:n]] and all(_WORD.search(w) for w in wb[:n]):
            wb = wb[n:]
            break
    return " ".join(wa + wb)


class FragmentHold:
    """push(text, forced, seconds) -> lines to send now; quiet(seconds) / flush() -> the held tail when it is due."""

    def __init__(self, hold_s: float = HOLD_S):
        self.hold_s = hold_s
        self.held, self.held_s = "", 0.0

    @property
    def pending(self) -> bool:
        return bool(self.held)

    def peek(self, text: str) -> str:
        """The line the held tail and `text` would make (gate.py judges this, not the short tail alone)."""
        return join_text(self.held, text) if self.held else text

    def push(self, text: str, forced: bool, seconds: float = 0.0) -> list[str]:
        line, dur = self.peek(text), self.held_s + seconds
        self.held, self.held_s = "", 0.0
        if not forced:
            return [line] if line.strip() else []
        done, tail = split_finished(line)
        if tail:
            self.held, self.held_s = tail, dur
        return [done] if done else []

    def quiet(self, seconds: float) -> list[str]:
        return self.flush() if self.held and seconds >= self.hold_s else []

    def flush(self) -> list[str]:
        line = _TRAIL.sub("", self.held).strip()
        self.held, self.held_s = "", 0.0
        return [line] if line else []
