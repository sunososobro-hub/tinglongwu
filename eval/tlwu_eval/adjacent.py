"""#2404: how often a translation contains content of the lines BEFORE it ("leak").

`python -m tlwu_eval --adjacent-cases eval/adjacent_cases.jsonl [--out adjacent.json]` plays every case (two earlier
lines, then the line under test) through one `HyMtTranslator` the way a live session's MT worker does: the earlier
lines are translated first and a `LineContext` chooses the previous-line context. Same built-in term tables as
`tlwu --builtin-glossary`. The translator remembers nothing between lines and lists glossary terms of the current
line only (#2405), so a term of an earlier line cannot reach the prompt; the one piece of earlier content the product
can add is the previous source line. Variants:
  previous  the previous source line is in the prompt, with no check of the result
  checked   as previous, then the line is translated again alone when the result repeats the previous line's
            translation (#2406, LineContext.echoed): what a live session writes for ru
  neither   no earlier content at all. Its leak rate is the false-positive rate of the `leak` lists
Case kinds: short, unfinished (cut off mid-sentence), topic (a finished line about something else), asr_error
(words split or misheard by the recognizer; `ref` translates what was said).

Leak (per output): it contains one of the case's `leak` strings, i.e. renderings of the two earlier lines' content
that the line itself does not have. No human and no online model is involved. Lower bound: a leak in words the list
does not have is missed. Time: median seconds of the MT call of the line under test. Informational eval, not a gate."""
from __future__ import annotations

import json
import statistics
import time
from argparse import Namespace

from . import scoring

KINDS = ("short", "unfinished", "topic", "asr_error")
VARIANTS = {"previous": True, "checked": True, "neither": False}  # name -> is the previous source line passed
LINE_S, PAUSE_S = 2.0, 1.0  # made-up audio clock: an ordinary sentence gap, well below CONTEXT_MAX_PAUSE_S
_END = ".!?…"


def _is_text(v) -> bool:
    return isinstance(v, str) and bool(v.strip())


def load_cases(path) -> list[dict]:
    cases, seen = [], set()
    with open(path, encoding="utf-8") as f:
        for n, line in enumerate(f, 1):
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except ValueError as e:
                raise ValueError(f"{path}:{n}: not valid JSON ({e})") from e
            missing = [k for k in ("id", "kind", "pair", "src", "ref") if not _is_text(row.get(k))]
            if missing:
                raise ValueError(f"{path}:{n}: missing {', '.join(missing)}")
            if row["id"] in seen:
                raise ValueError(f"{path}:{n}: duplicate id {row['id']}")
            seen.add(row["id"])
            if row["kind"] not in KINDS:
                raise ValueError(f"{path}:{n}: kind {row['kind']!r} not in {KINDS}")
            if "->" not in row["pair"]:
                raise ValueError(f"{path}:{n}: pair {row['pair']!r} is not 'src->tgt'")
            early, bad = row.get("earlier"), row.get("leak")
            if not isinstance(early, list) or len(early) != 2 or not all(_is_text(t) for t in early):
                raise ValueError(f"{path}:{n}: earlier must be two lines")
            if any(t.strip()[-1] not in _END for t in early):  # a live session gives no context after a cut-off line
                raise ValueError(f"{path}:{n}: earlier lines must be finished sentences")
            if not isinstance(bad, list) or not bad or not all(_is_text(s) for s in bad):
                raise ValueError(f"{path}:{n}: leak must be a non-empty list of strings")
            if leaked(row["ref"], row):
                raise ValueError(f"{path}:{n}: the reference itself contains a leak string")
            cases.append(row)
    return cases


def leaked(out: str, case: dict) -> list[str]:
    """The case's leak strings found in `out` (empty = clean)."""
    text = out.casefold()
    return [s for s in case["leak"] if s.casefold() in text]


def live_glossary(src: str, tgt: str):
    """The tables a live `tlwu --builtin-glossary --lang <src> --to <tgt>` session loads."""
    from tinglongwu.cli import merge_builtin_terms

    return merge_builtin_terms(None, Namespace(lang=src, to=tgt, zh_variant="tw", term_scenario="",
                                               face_to_face=None, asr_scenario_terms=False))


def play(tr, case: dict, variant: str, clock=time.perf_counter) -> tuple[str, float, list[str], bool]:
    """One short session: the two earlier lines, then the line under test. Returns (its translation, MT seconds,
    the translations of the earlier lines, whether the line under test was retried)."""
    from tinglongwu.mt_context import CONTEXT_DEFAULT_LANGS, LineContext
    from tinglongwu.translate import translate_checked  # the live worker's entry to the engine

    src, tgt = (x.strip() for x in case["pair"].split("->", 1))
    ctx = LineContext(langs=CONTEXT_DEFAULT_LANGS) if VARIANTS[variant] else None
    out, secs, start, written, retried = "", 0.0, 0.0, [], False
    for line in (*case["earlier"], case["src"]):
        before = ctx.before(None, src, start) if ctx is not None else None
        t0 = clock()
        got = translate_checked(tr, line, src, tgt, context=before)
        retried = bool(variant == "checked" and before and got is not None
                       and ctx.echoed(None, src, tgt, line, got.text))
        if retried:
            got = translate_checked(tr, line, src, tgt, context=None) or got
        secs = clock() - t0
        out = got.text if got is not None else ""
        if ctx is not None:
            ctx.after(None, src, line, start + LINE_S, translation=got.text if got is not None else "")
        start += LINE_S + PAUSE_S
        written.append(out.strip())
    return out.strip(), secs, written[:-1], retried


def run(cases, tr, glossary=live_glossary, clock=time.perf_counter) -> dict:
    """tr: a HyMtTranslator. glossary(src, tgt) -> Glossary or None (cached per pair)."""
    tables: dict = {}
    rows = []
    for c in cases:
        pair = tuple(x.strip() for x in c["pair"].split("->", 1))
        if pair not in tables:
            tables[pair] = glossary(*pair)
        tr.glossary = g = tables[pair]
        own = g.relevant(c["src"]) if g else []
        extra = [e.main for e in g.relevant(c["src"], *c["earlier"]) if e not in own] if g else []
        row = {"id": c["id"], "kind": c["kind"], "earlier_terms": extra, "variants": {}}
        for v in VARIANTS:
            out, secs, earlier, retried = play(tr, c, v, clock)
            row["variants"][v] = {"out": out, "leak": leaked(out, c), "secs": secs,
                                  "earlier_out": earlier, "retried": retried,
                                  "chrf": round(scoring.chrf([(c["ref"], out)]), 1)}
        rows.append(row)
    refs = {c["id"]: c["ref"] for c in cases}
    groups = {k: [r for r in rows if r["kind"] == k] for k in KINDS}
    return {"variants": _agg(rows, refs), "kinds": {k: _agg(g, refs) for k, g in groups.items() if g},
            "with_earlier_terms": _agg([r for r in rows if r["earlier_terms"]], refs), "cases": rows}


def _agg(rows, refs) -> dict:
    out = {}
    for v in VARIANTS if rows else ():
        got = [r["variants"][v] for r in rows]
        n = sum(bool(g["leak"]) for g in got)
        out[v] = {"n": len(rows), "leaks": n, "leak_pct": round(100 * n / len(rows), 1),
                  "chrf": round(scoring.chrf([(refs[r["id"]], r["variants"][v]["out"]) for r in rows]), 1),
                  "median_s": round(statistics.median(g["secs"] for g in got), 3),
                  "p95_s": round(sorted(g["secs"] for g in got)[int(0.95 * (len(got) - 1))], 3)}
    return out


def _cell(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ")


def format_report(rep: dict) -> str:
    lines = ["Glossary terms in the prompt come from the current line only (#2405); the variants differ in the previous "
             "source line alone.", "",
             "in the prompt | lines with a leak | leak % | chrF | median MT s/line | p95 MT s/line", "---|---|---|---|---|---"]
    for v, t in rep["variants"].items():
        lines.append(f"{v} | {t['leaks']} of {t['n']} | {t['leak_pct']} | {t['chrf']} | {t['median_s']} | {t['p95_s']}")
    retried = [r for r in rep["cases"] if r["variants"].get("checked", {}).get("retried")]
    clean = sum(not r["variants"]["previous"]["leak"] for r in retried)
    lines += ["", f"checked: {len(retried)} lines retried, {clean} of them had no leak with the previous line"]
    lines += ["", "leaking lines per group | n | " + " | ".join(VARIANTS), "---|---|" + "|".join(["---"] * len(VARIANTS))]
    for name, t in [*rep["kinds"].items(), ("earlier lines have glossary terms", rep["with_earlier_terms"])]:
        if t:
            lines.append(f"{name} | {t['previous']['n']} | " + " | ".join(str(t[v]["leaks"]) for v in VARIANTS))
    lines += ["", "leaking output | variant | leak strings | translation", "---|---|---|---"]
    for r in rep["cases"]:
        for v, g in r["variants"].items():
            if g["leak"]:
                lines.append(f"{r['id']} | {v} | {_cell(', '.join(g['leak']))} | {_cell(g['out'])}")
    # every output, so a person can check the leak lists (a leak in words the list lacks is not counted)
    lines += ["", "all outputs | " + " | ".join(VARIANTS), "|".join(["---"] * (1 + len(VARIANTS)))]
    lines += [f"{r['id']} | " + " | ".join(_cell(r["variants"][v]["out"]) for v in VARIANTS) for r in rep["cases"]]
    # what the echo check saw: the translation of the line before, with and without earlier lines in the prompt
    lines += ["", "previous line as translated | previous | neither", "---|---|---"]
    lines += [f"{r['id']} | " + " | ".join(_cell(r["variants"][v]["earlier_out"][-1]) for v in ("previous", "neither"))
              for r in rep["cases"]]
    return "\n".join(lines)


# TEMPORARY (#2407, throwaway branch): dump what the echo check sees, one line per case
def run(cases, tr, glossary=live_glossary, clock=time.perf_counter) -> dict:
    from tinglongwu.mt_context import LineContext
    from tinglongwu.translate import translate_checked
    rows = []
    for c in cases:
        src, tgt = (x.strip() for x in c["pair"].split("->", 1))
        tr.glossary = glossary(src, tgt)
        def t(line, context=None):
            t0 = clock()
            got = translate_checked(tr, line, src, tgt, context=context)
            return (got.text.strip() if got is not None else ""), round(clock() - t0, 3)
        e0, e1 = c["earlier"]
        ctx = LineContext()
        o0 = t(e0)[0]
        ctx.after(None, src, e0, 2.0, translation=o0)
        before = ctx.before(None, src, 3.0)
        o1 = t(e1, before)[0]
        o1a = t(e1)[0] if ctx.echoed(None, src, tgt, e1, o1) else None
        ctx.after(None, src, e1, 5.0, translation=o1)
        out, s = t(c["src"], ctx.before(None, src, 6.0))
        alone, sa = t(c["src"])
        rows.append({"id": c["id"], "o0": o0, "o1": o1, "o1a": o1a, "ctx": out, "alone": alone, "s": s, "sa": sa})
    return {"rows": rows}


def format_report(rep: dict) -> str:
    return "\n".join("ROW " + json.dumps(r, ensure_ascii=False) for r in rep["rows"])
