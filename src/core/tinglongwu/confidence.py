"""#2413: how sure the recognizer was of a line, for the --save transcript.

The saved number is the geometric mean probability of the line's tokens, exp(mean log-probability): above 0, at most 1.
Recognizers compute it differently (Whisper counts its end token in faster-whisper and not in whisper.cpp; GigaAM is a
transducer), so a number is comparable only with numbers of the same recognizer and model; the line names it.

A line made of several ASR segments: the mean log-probability of its segments, each weighted by the characters it gave
to the line, so one scale fits lines of one segment and of three. When one of the segments has no score, or the
recognizer changed inside the line, the line has no score: a number for part of a line would read as the whole."""
from __future__ import annotations

import math
from collections.abc import Iterable
from dataclasses import dataclass


@dataclass(frozen=True)
class Score:
    logprob: float | None = None  # mean token log-probability; None = the recognizer gave none
    recognizer: str = ""  # Recognizer.asr_name, e.g. "faster-whisper/small"; "" = unknown

    @property
    def confidence(self) -> float | None:
        """The saved number, or None when unknown (never 0: a hopeless line rounds up to 0.0001)."""
        return None if self.logprob is None else max(0.0001, round(min(1.0, math.exp(self.logprob)), 4))


NO_SCORE = Score()


def score_of(transcript, recognizer) -> Score:
    """Score of one decoded segment. Transcript.token_logprob wins; else Whisper's avg_logprob, where 0.0 = unknown."""
    lp = getattr(transcript, "token_logprob", None)
    if lp is None:
        lp = getattr(transcript, "avg_logprob", 0.0) or None
    name = getattr(recognizer, "asr_name", "")
    return Score(float(lp) if lp is not None and math.isfinite(lp) else None, name if isinstance(name, str) else "")


def merge_scores(parts: Iterable[tuple[Score | None, int]]) -> Score:
    """Score of a line from (segment score, characters the segment gave to the line) pairs; rule: module docstring."""
    kept = [(s or NO_SCORE, n) for s, n in parts if n > 0]
    if not kept or len({s.recognizer for s, _ in kept}) > 1:
        return NO_SCORE
    name = kept[0][0].recognizer
    if any(s.logprob is None for s, _ in kept):
        return Score(None, name)
    return Score(sum(s.logprob * n for s, n in kept) / sum(n for _, n in kept), name)
