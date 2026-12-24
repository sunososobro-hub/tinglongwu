#!/usr/bin/env python3
"""#2381: the limits in src/core/tinglongwu/data/ru-terms.txt, from every Russian word form and an English dictionary.

Dev tool. A term may take over a non-word that sounds like it, never a real word. For each term this finds the nearest
other word and puts the limit just below it, at most ru_terms.MAX_LIMIT. Words in Cyrillic: the OpenCorpora dictionary
(pymorphy3, about 3 million forms) and the ru cells of the built-in term tables. Words in Latin letters: the web2 and
GCIDE word lists with plurals, and the en cells of the tables.

  pip install numpy pymorphy3 pymorphy3-dicts-ru english-words
  python scripts/bench/ru_term_limits.py            # limits in the file, computed limits, nearest words
  python scripts/bench/ru_term_limits.py --write    # put the computed limits into the file
"""
from __future__ import annotations

import argparse
import math
import re
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src" / "core"))
from tinglongwu import ru_terms as rt  # noqa: E402

MIN_USEFUL = 0.05  # a lower limit only separates homophones: listed spellings only
MARGIN = 0.005


def table_cells(lang: str) -> set[str]:
    """Every spelling of the built-in term tables, written as one word."""
    from tinglongwu.glossary import spellings, term_tables

    cells = (x for tb in term_tables() for r in tb.rows for x in spellings(r.get(lang) or "", source=True))
    return {w for w in (re.sub("[ -]", "", c).lower() for c in cells) if w.isalpha()}


def russian() -> set[str]:
    import pymorphy3

    words = {w for w, *_ in pymorphy3.MorphAnalyzer().dictionary.words.iteritems() if w.isalpha()}
    return {w for w in words | table_cells("ru") if not re.search("[a-z]", w)}


def english() -> set[str]:
    from english_words import get_english_words_set

    words = get_english_words_set(["web2", "gcide"], lower=True, alpha=True)
    return {w for w in words | {w + "s" for w in words} | table_cells("en") if re.fullmatch("[a-z]+", w)}


def by_length(words) -> dict[int, tuple[list[str], np.ndarray]]:
    """Sound-key length -> (one word per key, keys as an array of character codes)."""
    keys = {}
    for w in words:
        for s in rt.stems(w):
            keys.setdefault(rt.sound(s), w)
    groups = defaultdict(list)
    for k, w in keys.items():
        if k:
            groups[len(k)].append((k, w))
    return {n: ([w for _, w in g], np.array([[ord(c) for c in k] for k, _ in g], np.uint8)) for n, g in groups.items()}


def distances(keys: np.ndarray, term: str) -> np.ndarray:
    """rt.distance of many keys of one length to `term`."""
    gaps = np.array([rt.gap(chr(c)) for c in range(128)], np.float32)
    prev = [np.full(len(keys), rt.weight(term[:j]), np.float32) for j in range(len(term) + 1)]
    for col in keys.T:
        g = gaps[col]
        cur = [prev[0] + g]
        for j, c in enumerate(term, 1):
            sw = np.array([rt.swap(chr(x), c) for x in range(128)], np.float32)[col]
            cur.append(np.minimum(np.minimum(prev[j] + g, cur[-1] + rt.gap(c)), prev[j - 1] + sw))
        prev = cur
    return prev[-1] / rt.weight(term)


def nearest(term: rt.Term, groups, top: int = 3) -> list[tuple[float, str]]:
    own = {re.sub("[ -]", "", s).lower().replace("ё", "е") for s in (*term.spellings, term.latin)}
    own |= {w + "s" for w in own}
    out = {}
    for key in term.keys:
        for words, arr in groups.values():
            d = distances(arr, key)
            for i in np.flatnonzero(d <= rt.MAX_LIMIT + MARGIN):
                if not rt.stems(words[i].replace("ё", "е")) & own:
                    out[words[i]] = min(float(d[i]), out.get(words[i], 9.0))
    return sorted((d, w) for w, d in out.items())[:top]


def limit(near: list[tuple[float, str]]) -> float:
    if not near:
        return rt.MAX_LIMIT
    v = min(rt.MAX_LIMIT, math.floor((near[0][0] - MARGIN) * 100) / 100)
    return v if v >= MIN_USEFUL else 0.0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--write", action="store_true")
    a = ap.parse_args(argv)
    ru, en, text = by_length(russian()), by_length(english()), rt.PATH.read_text("utf-8")
    for t in rt.load():
        near = [nearest(t, g) for g in (ru, en)]
        new = " ; ".join(f"{limit(n):g}" for n in near)
        print(f"{t.latin}: {t.limit:g} ; {t.latin_limit:g} -> {new}  " + ", ".join(f"{w} {d:.2f}" for n in near for d, w in n))
        text = re.sub(rf"(?m)^({re.escape(t.latin)} = [^;]*; ).*$", rf"\g<1>{new}", text)
    if a.write:
        rt.PATH.write_text(text, encoding="utf-8", newline="\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
