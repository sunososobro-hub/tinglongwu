"""eval-fragments polysemy lines as a live session writes them: context result, then LineContext.echoed."""
from argparse import Namespace

from tinglongwu.mt_context import LineContext
from tlwu_eval import fragments
from tlwu_eval.__main__ import hymt_translate

tr = hymt_translate(Namespace(models_dir=None, device="cpu", term_scenario="default"))
rows, n, before, after = [], 0, 0, 0
for c in fragments.load_cases("eval/fragment_cases.jsonl"):
    src, tgt = (x.strip() for x in c["pair"].split("->", 1))
    if c["kind"] != "polysemy" or src != "ru" or tgt != "zh":
        continue
    ctx = LineContext()
    ctx.after(None, src, c["prev"], 0.0, translation=tr(c["prev"], src, tgt, None).strip())
    out = tr(c["src"], src, tgt, c["prev"]).strip()
    final = tr(c["src"], src, tgt, None).strip() if ctx.echoed(None, src, tgt, c["src"], out) else out
    b, a = fragments.invented(out, c), fragments.invented(final, c)
    n, before, after = n + 1, before + b, after + a
    rows.append(f"{c['id']} {int(b)}->{int(a)} {out} | {final}")
print(f"::notice title=poly::POLY wrong-sense dev {before}/{n} fix {after}/{n}; changed: " + "; ".join(r for r in rows if r.split(' | ')[0].split(' ', 2)[2] != r.split(' | ')[1]))
