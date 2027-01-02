"""#1750 --mt-context (revives #1394): give the translator the previous finished source sentence of the same stream.

Hy-MT2 sees one line at a time, so a line like "Удали старую ветку." (twig or branch?) is translated without the
line before it that says it is about a repository. With the switch on, the MT worker passes that previous line into
the model card's contextual prompt (`hymt.build_prompt(context=...)`). Rules:
  - source text only, never a translation, and at most one sentence (the last one of the previous line);
  - only a finished line counts: a unit the merger released at a cap / timeout (`forced`) is not a finished
    sentence, so it is not used and it clears the remembered line;
  - the same stream only: the same speaker label (None = one stream) and the same language (a line in another
    language replaces the memory, so after a language change there is no context);
  - never across a long pause: when this line starts CONTEXT_MAX_PAUSE_S or more after the previous line ended
    (audio clock), there is no context;
  - the context is only part of the prompt: it is never shown, saved or counted as part of the current line.
#2406: with the previous line in the prompt the model sometimes writes that line's content into this line. Such a
translation (ru -> zh only, the one pair measured) is made again without the context when it shares two Chinese
characters in a row with the previous line's translation and the two source lines have no word in common that would
explain it (`echoed`). Rules on the line itself (length, missing sentence end) were measured too and did worse.
#2407: such a check also fires on a line that rightly continues the topic, where the context chose the word sense. So
the second translation is used only when it mostly keeps the first one's wording (`retry_keeps`): taking leaked
content out leaves the rest of the line as it was, while a line that needed the context comes back rewritten.

On by default for a Russian source (CONTEXT_DEFAULT_LANGS: the language it was measured on, #1795); `--no-mt-context`
turns it off, `--mt-context` turns it on for every language. Numbers: docs/benchmarks.md ("Previous sentence as MT
context, live", #1394, and the Vulkan re-measurement, #1795)."""
from __future__ import annotations

import re

# A pause this long between two lines usually means a new turn or topic, where the previous line misleads more than
# it helps. Longer than the merger's pause-send (0.8 s, ja 0.5) so ordinary sentence gaps keep the context. #1750
# Goal ("not across a >= 4 s pause"), the value the #1394 wiring used; not tuned on data.
CONTEXT_MAX_PAUSE_S = 4.0

# Languages whose lines get context when the user did not choose (#1795): Russian only, the one language measured
# (ru polysemy wrong-sense 30.4% -> 8.7% on Vulkan, +1.8% MT time). `--mt-context` forces every language.
CONTEXT_DEFAULT_LANGS = frozenset({"ru"})

# #2406: where the echo check was measured (eval/adjacent_cases.jsonl, docs/benchmarks.md), and its size: a run of
# 1 character is common between unrelated lines (83 of 348), runs of 3 caught 2 of the 5 leaks, runs of 2 caught 3.
ECHO_LANGS, ECHO_TARGETS, ECHO_CHARS = frozenset({"ru"}), frozenset({"zh"}), 2
# #2407: fitted on the retried lines of both eval sets (docs/benchmarks.md): the 3 removed leaks keep 0.67 or more,
# the 3 retries that read worse keep 0.55 or less. Small sample.
RETRY_KEEP = 0.6

_SENT = re.compile(r"[^.!?。！？…]+[.!?。！？…]*")
_HAN = re.compile(r"[\u3400-\u9fff]+")
_WORD = re.compile(r"[^\W\d_]{4,}")


def _han_runs(text: str) -> set:
    return {run[i:i + ECHO_CHARS] for run in _HAN.findall(text) for i in range(len(run) - ECHO_CHARS + 1)}


def _share_word(a: str, b: str) -> bool:
    """Do the two source lines have a word in common, inflection aside (a shared start of 4+ letters and at most 3
    letters after it on both sides)?"""
    words = [_WORD.findall(t.casefold().replace("ё", "е")) for t in (a, b)]
    for x in words[0]:
        for y in words[1]:
            n = 0
            while n < min(len(x), len(y)) and x[n] == y[n]:
                n += 1
            if n >= 4 and max(len(x), len(y)) - n <= 3:
                return True
    return False


def retry_keeps(first: str, retry: str) -> bool:
    """#2407: are at least RETRY_KEEP of the Chinese characters of `retry` found, in the same order, in `first`?"""
    a, b = ("".join(_HAN.findall(t)) for t in (retry, first))
    row = [0] * (len(b) + 1)  # longest common subsequence
    for x in a:
        diag = 0
        for j, y in enumerate(b, 1):
            diag, row[j] = row[j], diag + 1 if x == y else max(row[j], row[j - 1])
    return bool(a) and row[-1] / len(a) >= RETRY_KEEP


def last_sentence(text: str) -> str:
    """The last sentence of `text` (the whole text when it has no sentence-final punctuation inside)."""
    parts = [p.strip() for p in _SENT.findall(text.strip()) if p.strip(" .!?。！？…")]
    return parts[-1] if parts else text.strip()


class LineContext:
    """Remembers the previous finished line per speaker. Used by the single MT worker thread only."""

    def __init__(self, max_pause: float = CONTEXT_MAX_PAUSE_S, langs: frozenset | None = None):
        self.max_pause = max_pause
        self.langs = langs  # None = every language; else only lines in these languages get context (#1795)
        # who -> (lang, sentence, end on the audio clock, the entry it followed: for a #1395 replacement line, translation)
        self._last: dict = {}

    def _ok(self, entry, lang: str, start: float | None) -> str | None:
        if entry is None or start is None:
            return None
        e_lang, text, end = entry[:3]
        if e_lang != lang or not text or end is None or start - end >= self.max_pause:
            return None
        return text

    def before(self, who, lang: str, start: float | None, replaces: bool = False) -> str | None:
        """Context for a line of `who` in `lang` that starts at `start` (audio seconds); None = translate alone.
        replaces (#1395): the line re-sends the previous line plus a late fragment, so its context is the line
        before the one it replaces."""
        if self.langs is not None and lang not in self.langs:
            return None
        return self._ok(self._entry(who, replaces), lang, start)

    def _entry(self, who, replaces: bool):
        entry = self._last.get(who)
        if replaces:
            entry = entry[3] if entry is not None else None
        return entry

    def echoed(self, who, lang: str, tgt: str, line: str, out: str, replaces: bool = False) -> bool:
        """#2406: `out`, translated with the context `before` gave for `line`, repeats the previous line's translation
        although the two source lines share no word: translate `line` again, alone."""
        entry = self._entry(who, replaces)
        if lang not in ECHO_LANGS or tgt not in ECHO_TARGETS or entry is None:
            return False
        return bool(_han_runs(out) & _han_runs(entry[4])) and not _share_word(entry[1], line)

    def after(self, who, lang: str, text: str, end: float | None, finished: bool = True,
              replaces: bool = False, translation: str = "") -> None:
        """Record the line just handled (translated, skipped or shown as is). An unfinished (forced) line clears it.
        translation (#2406): what was written for it; "" when it was not translated."""
        entry = self._last.get(who)
        prev = (entry[3] if entry is not None else None) if replaces else entry
        if not finished or not text.strip():
            self._last.pop(who, None)
            return
        older = prev[:3] + (None, prev[4]) if prev is not None else None
        self._last[who] = (lang, last_sentence(text), end, older, translation or "")
