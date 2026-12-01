"""#2127: incremental vs. full draft MT on the CI smoke set (ru, en -> zh, CPU, Hy-MT2 1.8B).

Each reference sentence is replayed as growing partial hypotheses (+STEP words per pass, like a Whisper partial
about every 0.6 s); the draft source per pass is built exactly as stream.DraftEngine does (LocalAgreement +
mask_tail). Mode "full" translates every draft from scratch; mode "inc" forces the agreed target prefix
(stream.IncrementalDraft). Reported: draft MT ms per pass (p50 / p95) and chrF of the last draft vs. the final
line (the normal full translation of the whole sentence).

  python scripts/bench/draft_inc_bench.py --data eval_data/smoke --models-dir ~/tlwu-models --langs ru,en
"""
from __future__ import annotations

import argparse
import json
import statistics
import time
from pathlib import Path

from tinglongwu.hymt import HyMtTranslator
from tinglongwu.stream import IncrementalDraft, LocalAgreement, is_cjk_text, mask_tail
from tinglongwu.translate import translate_checked

STEP = 2


def passes(sentence: str, lang: str):
    """(draft source, committed source) per pass for a sentence heard STEP words at a time."""
    cjk = is_cjk_text(sentence, lang)
    words = list(sentence) if cjk else sentence.split()
    agree = LocalAgreement()
    for n in range(STEP, len(words) + STEP, STEP):
        hyp = ("" if cjk else " ").join(words[:n])
        conf, tail = agree.update(hyp, cjk)
        yield mask_tail(conf, tail, cjk), conf


def run_mode(hy, sentences, lang: str, tgt: str, incremental: bool):
    ms, last = [], []
    for s in sentences:
        inc = IncrementalDraft() if incremental else None
        out, prev = "", None
        for text, conf in passes(s, lang):
            if text == prev:
                continue
            prev = text
            prefix = inc.prefix_for(conf) if inc else ""
            t0 = time.perf_counter()
            tr = translate_checked(hy, text, lang, tgt, draft=True, prefix=prefix or None)
            ms.append((time.perf_counter() - t0) * 1000)
            if tr is None:
                continue
            if inc:
                inc.done(conf, tr.raw, tgt in ("zh", "ja", "ko"))
            out = tr.text
        last.append(out)
    return ms, last


def pct(xs, q):
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(round(q * (len(xs) - 1))))] if xs else 0.0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--data", required=True)
    ap.add_argument("--models-dir", required=True)
    ap.add_argument("--langs", default="ru,en")
    ap.add_argument("--tgt", default="zh")
    ap.add_argument("--out", default="draft_inc.json")
    a = ap.parse_args()
    from sacrebleu.metrics import CHRF

    rows = [json.loads(x) for x in (Path(a.data) / "manifest.jsonl").read_text(encoding="utf-8").splitlines() if x.strip()]
    hy = HyMtTranslator(Path(a.models_dir).expanduser(), device="cpu")
    lines = ["| src | mode | passes | MT ms/pass p50 | p95 | chrF last draft vs final |", "|---|---|---|---|---|---|"]
    result = {}
    for lang in a.langs.split(","):
        sents = [r["ref_text"] for r in rows if r["lang"] == lang]
        finals = [hy.translate(s, lang, a.tgt).text for s in sents]
        hy.history.clear()
        res = {}
        for mode in ("full", "inc"):
            ms, last = run_mode(hy, sents, lang, a.tgt, mode == "inc")
            chrf = CHRF().corpus_score(last, [finals]).score
            res[mode] = {"passes": len(ms), "p50": pct(ms, 0.5), "p95": pct(ms, 0.95), "chrf": round(chrf, 2)}
            lines.append(f"| {lang} | {mode} | {len(ms)} | {res[mode]['p50']:.0f} | {res[mode]['p95']:.0f} | {chrf:.2f} |")
        drop = 1 - res["inc"]["p50"] / res["full"]["p50"] if res["full"]["p50"] else 0.0
        res["p50_drop"], res["chrf_drop"] = round(drop, 3), round(res["full"]["chrf"] - res["inc"]["chrf"], 2)
        lines.append(f"| {lang} | **inc vs full** | | **{drop:.0%} faster** | | **{-res['chrf_drop']:+.2f}** |")
        result[lang] = res
    Path(a.out).write_text(json.dumps(result, indent=1), encoding="utf-8")
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
