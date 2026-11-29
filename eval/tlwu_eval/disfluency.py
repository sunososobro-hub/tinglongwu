"""#2062: the pre-MT disfluency cleaner on eval/disfluency_cases.jsonl, with vs without. Report only, no gate.

`python -m tlwu_eval --disfluency-cases eval/disfluency_cases.jsonl [--disfluency-mode rules|llm] [--no-mt]`
reports, per condition (raw = today, clean = the cleaner before MT):
  src_chrf    chrF of the line given to MT against the case's hand-cleaned `clean` source
  mt_chrf     chrF of the Hy-MT2 output against `ref` (skipped with --no-mt or when no translate is given)
  terms_kept  % of cases whose built-in glossary terms all survive the cleaner (must be 100)
  clean_ms    median / max ms the cleaner adds per line (this machine; rules §20: report only)"""
from __future__ import annotations

import json
import statistics
import time

from . import scoring

REQUIRED = ("id", "pair", "src", "clean", "ref")


def load_cases(path) -> list[dict]:
    cases = []
    with open(path, encoding="utf-8") as f:
        for n, line in enumerate(f, 1):
            if not line.strip():
                continue
            row = json.loads(line)
            missing = [k for k in REQUIRED if not isinstance(row.get(k), str) or not row[k].strip()]
            if missing or "->" not in row.get("pair", ""):
                raise ValueError(f"{path}:{n}: missing {', '.join(missing) or 'pair src->tgt'}")
            cases.append(row)
    return cases


def run(cases, clean, glossary_for, translate=None, clock=time.perf_counter) -> dict:
    """clean(text, lang, glossary) -> str; glossary_for(lang) -> Glossary; translate(text, src, tgt) -> str."""
    from tinglongwu.disfluency import terms_kept

    rows = []
    for c in cases:
        src, tgt = (x.strip() for x in c["pair"].split("->", 1))
        g = glossary_for(src)
        t0 = clock()
        cleaned = clean(c["src"], src, g)
        ms = (clock() - t0) * 1000
        row = {"id": c["id"], "pair": c["pair"], "cleaned": cleaned, "clean_ms": round(ms, 3),
               "terms_kept": terms_kept(c["src"], cleaned, g)}
        if translate is not None:
            row["mt"] = {"raw": translate(c["src"], src, tgt).strip(), "clean": translate(cleaned, src, tgt).strip()}
        rows.append(row)
    rep = {"n": len(rows), "src_chrf": {"raw": round(scoring.chrf([(c["clean"], c["src"]) for c in cases]), 1),
                                        "clean": round(scoring.chrf([(c["clean"], r["cleaned"])
                                                                     for c, r in zip(cases, rows)]), 1)},
           "terms_kept": round(100 * sum(r["terms_kept"] for r in rows) / len(rows), 1) if rows else 100.0,
           "clean_ms": {"median": round(statistics.median(r["clean_ms"] for r in rows), 3) if rows else 0.0,
                        "max": round(max((r["clean_ms"] for r in rows), default=0.0), 3)},
           "cases": rows}
    if translate is not None:
        rep["mt_chrf"] = {k: round(scoring.chrf([(c["ref"], r["mt"][k]) for c, r in zip(cases, rows)]), 1)
                          for k in ("raw", "clean")}
    return rep


def format_report(rep: dict) -> str:
    lines = ["condition | n | src chrF | MT chrF", "---|---|---|---"]
    for k in ("raw", "clean"):
        mt = rep.get("mt_chrf", {}).get(k, "n/a")
        lines.append(f"{k} | {rep['n']} | {rep['src_chrf'][k]} | {mt}")
    lines += ["", f"glossary terms kept: {rep['terms_kept']}% of cases",
              f"cleaner time per line: median {rep['clean_ms']['median']} ms, max {rep['clean_ms']['max']} ms"]
    if rep.get("mode"):
        lines.append(f"cleaner mode: {rep['mode']}")
    if rep.get("backend"):
        lines.append(f"MT backend: {rep['backend']}")
    return "\n".join(lines)
