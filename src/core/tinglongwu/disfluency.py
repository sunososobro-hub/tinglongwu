"""#2062: optional pre-MT disfluency cleaner (stutters, restarts, fillers), off by default (`--clean-disfluency`).

A stuttered ASR line ("I I I think the the s- server is, is down") is translated 1:1, so the translation is just
as broken. `clean` removes fillers ("uh", "э-э", "嗯"), stutter fragments ("s- server", "w-we"), repeated words and
restarted phrases ("to the, to the server"), CJK char stutters ("我我我"). It only ever deletes: `is_reduction`
checks the result is a subsequence of the input's tokens and `terms_kept` that every built-in glossary term of the
input survives, else the raw line is used. `mode="llm"` adds a pass with the shipped Hy-MT2 model (no new
download), guarded the same way. Numbers: `python -m tlwu_eval --disfluency-cases eval/disfluency_cases.jsonl`.
"""
from __future__ import annotations

import re
import time

from .translate import Translation

_CJK_CH = "぀-ヿ㐀-鿿가-힯"
_TOKEN = re.compile(rf"[{_CJK_CH}]|[^\W{_CJK_CH}]+", re.UNICODE)
_CJK = re.compile(rf"[{_CJK_CH}]")
FILLERS = {
    "en": {"uh", "um", "umm", "uhm", "erm", "er", "ah", "hmm", "mm"},
    "ru": {"э", "ээ", "эээ", "эм", "эмм", "мм", "ммм", "а-а", "ну-у"},
    "zh": {"嗯", "呃", "额", "額", "欸"},
}
MAX_RESTART_WORDS = 4  # "to the, to the server": a restart repeats at most this many words
STUTTER_MAX_CHARS = 3  # "s-" / "w-we" / "п-привет": a cut-off start of the next word is this short
_CJK_UNIT_LOOP = re.compile(rf"([{_CJK_CH}]{{2,4}})(?:[\s，,、]*\1)+")  # 這個，這個問題 -> 這個問題
_CJK_CHAR_LOOP = re.compile(rf"([{_CJK_CH}])\1{{2,}}")  # 我我我 -> 我 (two in a row is reduplication: 謝謝, 看看)
_FILLER_ZH = re.compile(r"(?:[%s][，,、\s]*)+" % "".join(FILLERS["zh"]))


def _base(lang: str | None) -> str:
    return (lang or "").lower().split("-")[0]


def _norm(tok: str) -> str:
    return re.sub(r"[^\w-]", "", tok.lower().replace("ё", "е"))


def tokens(text: str) -> list[str]:
    """Comparison units: one per CJK char, one per word elsewhere (punctuation and hyphens split words)."""
    return [t.lower().replace("ё", "е") for t in _TOKEN.findall(text)]


def is_reduction(raw: str, out: str) -> bool:
    """out's tokens are a non-empty subsequence of raw's: nothing added, changed or reordered."""
    it = iter(tokens(raw))
    out_t = tokens(out)
    return bool(out_t) and all(any(t == r for r in it) for t in out_t)


def terms_kept(raw: str, out: str, glossary) -> bool:
    if not glossary:
        return True
    have = {id(e) for e in glossary.relevant(out)}
    return all(id(e) in have for e in glossary.relevant(raw))


def _is_filler(tok: str, fillers: set[str]) -> bool:
    n = _norm(tok)
    return n in fillers or (bool(n) and all(p in fillers for p in n.split("-") if p) and "-" in n)


def _words(text: str, lang: str) -> str:
    fillers = FILLERS.get(lang, set()) | FILLERS["en"]
    words = [w for w in text.split() if not _is_filler(w, fillers)]
    out: list[str] = []
    for i, w in enumerate(words):  # stutter fragments: "s- server", "w-we"
        nxt = _norm(words[i + 1]) if i + 1 < len(words) else ""
        n = _norm(w)
        if n.endswith("-") and 0 < len(n) - 1 <= STUTTER_MAX_CHARS and nxt.startswith(n[:-1]):
            continue
        head, _, rest = w.partition("-")
        if rest and 0 < len(head) <= STUTTER_MAX_CHARS and _norm(rest).startswith(_norm(head)) and head.isalpha():
            w = rest
        out.append(w)
    i, kept = 0, []
    while i < len(out):  # repeats / restarts: keep the last copy of a 1..MAX_RESTART_WORDS word unit said again
        for L in range(MAX_RESTART_WORDS, 0, -1):
            unit = [_norm(w) for w in out[i:i + L]]
            if len(unit) == L and all(unit) and [_norm(w) for w in out[i + L:i + 2 * L]] == unit:
                i += L
                break
        else:
            kept.append(out[i])
            i += 1
    return " ".join(kept)


def rule_clean(text: str, lang: str | None) -> str:
    t = " ".join(text.split())
    if _CJK.search(t):
        t = _FILLER_ZH.sub("", t)
        t = _CJK_CHAR_LOOP.sub(r"\1", _CJK_UNIT_LOOP.sub(r"\1", t))
    t = _words(t, _base(lang))
    return t[:1].upper() + t[1:] if text[:1].isupper() and t[:1].islower() else t


LLM_PROMPT = ("Remove stutters, repeated words, false starts and filler words from the sentence below. Do not "
              "translate, paraphrase, add or reorder words; keep technical terms exactly. Output only the sentence."
              "\n\n{text}")


def llm_clean(llm, text: str) -> str:
    r = llm.create_chat_completion([{"role": "user", "content": LLM_PROMPT.format(text=text)}],
                                   max_tokens=2 * len(text) + 16, temperature=0.0)
    lines = (r["choices"][0]["message"]["content"] or "").strip().splitlines()
    return lines[0].strip() if lines else ""


def clean(text: str, lang: str | None, glossary=None, llm=None) -> str:
    """The cleaned line, or `text` unchanged when a pass would do more than delete or would lose a glossary term."""
    def ok(a: str, b: str) -> bool:
        return is_reduction(a, b) and terms_kept(a, b, glossary)

    out = rule_clean(text, lang)
    if not ok(text, out):
        out = text
    if llm is not None and out.strip():
        try:
            cand = llm_clean(llm, out)
        except Exception:  # noqa: BLE001 - the model pass is optional; keep the rule result
            cand = ""
        if cand and ok(out, cand):
            out = cand
    return out


CLEAN_ARG_HELP = ("remove stutters, repeated words, restarts and fillers from each line before it is "
                  "translated (deletes only; a line that would lose a glossary term is kept as heard). "
                  "`llm` adds a pass with the loaded Hy-MT2 model. Off by default (#2062)")
CLEAN_ARG = {"nargs": "?", "const": "rules", "default": None, "choices": ["rules", "llm"], "help": CLEAN_ARG_HELP}
_DONE_MAX = 16  # cleaned lines remembered, so a line cleaned upstream (speak mode shows it) is not cleaned twice


class DisfluencyTranslator:
    """Wraps a Translator: each line is cleaned before it is translated. `clean_ms` keeps the time per line."""

    _OWN = {"_inner", "mode", "clean_ms", "only_src", "_glossary_for", "_gl", "_done"}

    def __init__(self, inner, mode: str = "rules", glossary_for=None, only_src: str | None = None):
        # only_src (#2079 speak mode): clean lines in this language only; the back-translation of the other side's
        # reply (translated text, not speech) goes through untouched
        self._inner, self.mode, self.clean_ms, self.only_src = inner, mode, [], only_src
        if glossary_for is None:
            from .glossary import load_builtin as glossary_for
        self._glossary_for, self._gl, self._done = glossary_for, {}, {}

    def clean_line(self, text: str, src: str) -> str:
        """The cleaned line (the one that is translated); a line this wrapper already produced is returned as is."""
        return self._clean(text, src)

    def _clean(self, text: str, src: str) -> str:
        if (self.only_src and src != self.only_src) or (text, src) in self._done:
            return text
        t0 = time.perf_counter()
        if src not in self._gl:
            self._gl[src] = self._glossary_for(src)
        llm = getattr(self._inner, "llm", None) if self.mode == "llm" else None
        out = clean(text, src, self._gl[src], llm)
        self.clean_ms.append((time.perf_counter() - t0) * 1000)
        self._done[(out, src)] = None
        if len(self._done) > _DONE_MAX:
            self._done.pop(next(iter(self._done)))
        return out

    @property
    def glossary(self):
        return getattr(self._inner, "glossary", None)

    @glossary.setter
    def glossary(self, value) -> None:
        self._inner.glossary = value

    def translate(self, text: str, src: str, tgt: str, **kw) -> Translation:
        return self._inner.translate(self._clean(text, src), src, tgt, **kw)

    def draft(self, text: str, src: str, tgt: str) -> Translation:
        return self._inner.draft(self._clean(text, src), src, tgt)

    def __setattr__(self, name, value):  # state the callers keep on the engine (confirm's `_pair`) stays on the engine
        if name in self._OWN or hasattr(type(self), name):
            object.__setattr__(self, name, value)
        else:
            setattr(self._inner, name, value)

    def __getattr__(self, name):  # takes_context, preload, step times, ... of the wrapped engine
        inner = self.__dict__.get("_inner")
        if inner is None:
            raise AttributeError(name)
        return getattr(inner, name)
