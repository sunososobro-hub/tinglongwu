"""#2127: incremental vs. full draft MT on the CI smoke set (ru, en -> zh, CPU, Hy-MT2 1.8B).

Each reference sentence is replayed as growing partial hypotheses (+STEP words per pass, like a Whisper partial
about every 0.6 s); the draft source per pass is built exactly as stream.DraftEngine does (LocalAgreement +
mask_tail). Mode "full" translates every draft from scratch; every other mode is a stream.IncrementalDraft
policy (`agree`, `clause`, `prev`, optionally `:<rollback>`, e.g. `prev:2`) that forces a target prefix.
Reported per mode: draft MT ms per pass (p50 / p95) and chrF of the last draft vs. the final line (the normal full
translation of the whole sentence). r2: --flores adds the first --limit FLORES-200 devtest sentences per language
(the 5 smoke sentences alone are too few for a chrF difference).

  python scripts/bench/draft_inc_bench.py --data eval_data/smoke --models-dir ~/tlwu-models --langs ru,en \
      [--flores DATA/flores200_dataset --limit 20] [--modes full,agree,clause,prev:2,prev:4]
"""
from __future__ import annotations

import argparse
import json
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


FLORES = {"ru": "rus_Cyrl", "en": "eng_Latn"}


def make_inc(mode: str) -> IncrementalDraft | None:
    """None for "full", else the IncrementalDraft for "<policy>[:<rollback>]"."""
    if mode == "full":
        return None
    policy, _, n = mode.partition(":")
    return IncrementalDraft(policy, int(n or 0))


def flores_sentences(root: str | None, lang: str, limit: int) -> list[str]:
    if not root or lang not in FLORES:
        return []
    path = Path(root) / "devtest" / f"{FLORES[lang]}.devtest"
    return [x for x in path.read_text(encoding="utf-8").splitlines() if x.strip()][:limit]


def run_mode(hy, sentences, lang: str, tgt: str, mode: str):
    ms, last = [], []
    for s in sentences:
        inc = make_inc(mode)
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
    ap.add_argument("--flores", help="FLORES-200 dataset dir (fetch_data.py --fleurs '')")
    ap.add_argument("--limit", type=int, default=20, help="FLORES sentences per language")
    ap.add_argument("--modes", default="full,agree,clause,prev:2,prev:4", help="full first, then IncrementalDraft policies")
    a = ap.parse_args()
    modes = [m.strip() for m in a.modes.split(",") if m.strip()]
    if modes[0] != "full":
        modes.insert(0, "full")
    for m in modes:
        make_inc(m)  # a bad policy fails here, before the model loads
    from sacrebleu.metrics import CHRF

    rows = [json.loads(x) for x in (Path(a.data) / "manifest.jsonl").read_text(encoding="utf-8").splitlines() if x.strip()]
    hy = HyMtTranslator(Path(a.models_dir).expanduser(), device="cpu")
    lines = ["| src | mode | passes | MT ms/pass p50 | p95 | chrF last draft vs final |", "|---|---|---|---|---|---|"]
    result = {}
    for lang in a.langs.split(","):
        sents = [r["ref_text"] for r in rows if r["lang"] == lang] + flores_sentences(a.flores, lang, a.limit)
        finals = [hy.translate(s, lang, a.tgt).text for s in sents]
        hy.history.clear()
        res = {}
        for mode in modes:
            ms, last = run_mode(hy, sents, lang, a.tgt, mode)
            chrf = CHRF().corpus_score(last, [finals]).score
            res[mode] = {"passes": len(ms), "p50": pct(ms, 0.5), "p95": pct(ms, 0.95), "chrf": round(chrf, 2)}
            if mode != "full":
                full = res["full"]
                drop = 1 - res[mode]["p50"] / full["p50"] if full["p50"] else 0.0
                res[mode]["p50_drop"], res[mode]["chrf_drop"] = round(drop, 3), round(full["chrf"] - chrf, 2)
            vs = (f" ({res[mode]['p50_drop']:.0%} faster, chrF {-res[mode]['chrf_drop']:+.2f})"
                  if mode != "full" else "")
            lines.append(f"| {lang} ({len(sents)}) | {mode}{vs} | {len(ms)} | {res[mode]['p50']:.0f} "
                         f"| {res[mode]['p95']:.0f} | {chrf:.2f} |")
        result[lang] = res
    Path(a.out).write_text(json.dumps(result, indent=1), encoding="utf-8")
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
