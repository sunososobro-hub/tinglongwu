"""#2381: English tech terms in Russian speech, as GigaAM v3 hears them.

GigaAM has no usable hotwords: a bias strong enough to help cuts sentences short (#2381). It does hear the terms but
writes a near-sounding non-word ("Кубернейтис", "мершреквест", "Rinux"). `TermFixer` compares one or two neighbouring
words with a fixed term list by sound and writes the term; every other word stays as it was. Each term has its own
limits, set so that no other word reaches it (scripts/bench/ru_term_limits.py). Pure text, no model.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

PATH = Path(__file__).with_name("data") / "ru-terms.txt"
MAX_LIMIT = 0.2      # a word this far from a term (share of its sound) is never the term
MIN_PART = 3         # letters each word of a two-word match needs: "мемориале к" is not "memory leak"
PAIR_LIMIT = 0.1     # two words, unless the second one is the term's own ("меч реквест"): "мимо релиза" is 0.15 away
MIN_STEM = 4         # letters left after a case ending is taken off
VOWELS = frozenset("aoiu")
CLOSE, NEAR, VOWEL_SWAP, VOWEL_GAP = 0.3, 0.6, 0.3, 0.5  # edit costs; any other edit costs 1

_CYR = dict(zip("абвгдежзийклмнопрстуфхцчшщъыьэюяё",
                ["a", "b", "v", "g", "d", "i", "Z", "z", "i", "i", "k", "l", "m", "n", "o", "p", "r", "s", "t", "u", "f",
                 "h", "c", "C", "S", "S", "", "i", "", "i", "u", "a", "o"], strict=True))
_LATIN = (("tch", "C"), ("sch", "S"), ("sh", "S"), ("ch", "C"), ("th", "t"), ("ph", "f"), ("ck", "k"), ("oo", "u"),
          ("ee", "i"), ("ea", "i"), ("ou", "u"), ("qu", "kv"), ("x", "ks"), ("j", "dZ"), ("w", "v"), ("y", "i"),
          ("c", "k"), ("q", "k"), ("e", "i"))
_COST = {frozenset(p): cost for pairs, cost in (("bp vf dt gk zs ZS CS ZC", CLOSE), ("mn rl cs hk cC pt kt", NEAR))
         for p in pairs.split()}
_ENDINGS = ("ами", "ах", "ам", "ом", "ов", "ой", "а", "у", "е", "ы", "и", "ю", "я")
_WORD = re.compile(r"[^\W\d_]+")
_JOIN = re.compile(r"[ -]")  # what may stand between the two words of one term


def sound(word: str) -> str:
    """A rough phonetic key: one symbol per sound, the same alphabet for Cyrillic and Latin, no doubled sounds."""
    w = word.lower()
    if re.search("[a-z]", w):
        for a, b in _LATIN:
            w = w.replace(a, b)
    else:
        w = "".join(_CYR.get(c, "") for c in w)
    return re.sub(r"(.)\1+", r"\1", w)


def gap(c: str) -> float:
    return VOWEL_GAP if c in VOWELS else 1.0


def swap(a: str, b: str) -> float:
    if a == b:
        return 0.0
    return VOWEL_SWAP if a in VOWELS and b in VOWELS else _COST.get(frozenset(a + b), 1.0)


def weight(key: str) -> float:
    return sum(map(gap, key))


def distance(key: str, term: str) -> float:
    """Weighted edit distance of two sound keys as a share of the term's weight."""
    prev = [0.0]
    for c in term:
        prev.append(prev[-1] + gap(c))
    total = prev[-1]
    for a in key:
        cur = [prev[0] + gap(a)]
        for j, c in enumerate(term, 1):
            cur.append(min(prev[j] + gap(a), cur[-1] + gap(c), prev[j - 1] + swap(a, c)))
        prev = cur
    return prev[-1] / total


def stems(word: str) -> set[str]:
    """The word, and the word without a Russian case ending."""
    return {word} | {word[:-len(e)] for e in _ENDINGS if word.endswith(e) and len(word) - len(e) >= MIN_STEM}


@dataclass(frozen=True)
class Term:
    latin: str                # what is written
    spellings: tuple[str, ...]  # how it is usually written in Cyrillic; always recognized
    limit: float              # for a word in Cyrillic letters; 0 = the listed spellings only
    latin_limit: float        # for a word in Latin letters

    @property
    def words(self) -> int:
        return len(self.latin.split())

    @property
    def tails(self) -> frozenset[str]:
        """The sound of the last word of a two-word term."""
        return frozenset(sound(s.split()[-1]) for s in self.spellings if " " in s)

    @property
    def keys(self) -> tuple[str, ...]:
        return tuple(sound(re.sub(r"[ -]", "", s)) for s in self.spellings)


def load(path=PATH) -> list[Term]:
    """`Latin = spelling | spelling ; limit ; latin limit` per line."""
    out = []
    for raw in Path(path).read_text(encoding="utf-8").splitlines():
        line = raw.split("#")[0].strip()
        if line:
            latin, rest = line.split("=")
            spell, limit, latin_limit = rest.split(";")
            out.append(Term(latin.strip(), tuple(s.strip() for s in spell.split("|")), float(limit), float(latin_limit)))
    return out


class TermFixer:
    """`glossary`: when one of its entries is keyed on the Cyrillic spelling (файрвол = 防火牆), that spelling is
    written instead of the Latin one, so the entry still reaches the translator."""

    def __init__(self, terms: list[Term] | None = None, glossary=None):
        self.terms = []
        for t in load() if terms is None else terms:
            keyed = glossary is not None and glossary.relevant(t.spellings[0])
            exact = {re.sub(r"[ -]", "", s).replace("ё", "е") for s in t.spellings}
            self.terms.append((t, t.spellings[0] if keyed else t.latin, exact, [(k, weight(k)) for k in t.keys], t.tails))

    def _find(self, parts: list[str]) -> str | None:
        """What to write for these neighbouring words, or None when they are not a term."""
        word = "".join(parts).lower().replace("ё", "е")
        latin = re.fullmatch("[a-z]+", word) is not None
        forms = stems(word)
        sounds, best = {sound(f) for f in forms}, None
        tail = {sound(f) for f in stems(parts[-1].lower())}
        for t, out, exact, keys, tails in self.terms:
            if len(parts) > t.words:
                continue
            if forms & exact:
                return out
            limit = t.latin_limit if latin else t.limit
            if len(parts) == 2 and tails.isdisjoint(tail):
                limit = min(limit, PAIR_LIMIT)
            if not limit:
                continue
            for s in sounds:
                for key, w in keys:
                    if abs(weight(s) - w) > limit * w:
                        continue
                    d = distance(s, key)
                    if d <= limit and (best is None or d < best[0]):
                        best = d, out
        return best and best[1]

    def __call__(self, text: str) -> str:
        words, out, end, i = list(_WORD.finditer(text)), [], 0, 0
        known = {w.lower() for t, *_ in self.terms for w in t.latin.replace("-", " ").split()}
        while i < len(words):
            for n in (2, 1):
                span = words[i:i + n]
                parts = [m.group() for m in span]
                if len(span) < n or all(p.lower() in known for p in parts):
                    continue
                if n == 2 and (min(map(len, parts)) < MIN_PART
                               or not _JOIN.fullmatch(text[span[0].end():span[1].start()])):
                    continue
                new = self._find(parts)
                if new:
                    out += [text[end:span[0].start()], new]
                    end = span[-1].end()
                    i += n
                    break
            else:
                i += 1
        return "".join(out) + text[end:]
