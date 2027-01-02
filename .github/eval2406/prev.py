"""Translation of the line BEFORE the line under test, as the live MT worker wrote it (for an output-overlap check)."""
import json
from argparse import Namespace

from tinglongwu.translate import translate_checked
from tlwu_eval import adjacent, fragments
from tlwu_eval.__main__ import hymt_engine, hymt_translate


def esc(s):
    return s.replace('%', '%25').replace('\r', '%0D').replace('\n', '%0A')


def emit(title, lines):
    chunk, n = [], 0
    for line in lines + [None]:
        if chunk and (line is None or len("\n".join(chunk + [line]).encode()) > 3400):
            print(f"::notice title={title}-{n}::" + esc("\n".join(chunk)))
            chunk, n = [], n + 1
        if line is not None:
            chunk.append(line)


a = Namespace(models_dir=None, device="cpu", term_scenario="default")
frag = hymt_translate(a)
rows = []
for c in fragments.load_cases("eval/fragment_cases.jsonl"):
    src, tgt = (x.strip() for x in c["pair"].split("->", 1))
    if src == "ru":
        rows.append(c["id"] + "\t" + frag(c["prev"], src, tgt, None).replace("\n", " "))
emit("fragprev", rows)

tr = hymt_engine(a)
rows, done = [], {}
for c in adjacent.load_cases("eval/adjacent_cases.jsonl"):
    src, tgt = (x.strip() for x in c["pair"].split("->", 1))
    key = tuple(c["earlier"])
    if key not in done:
        tr.glossary = adjacent.live_glossary(src, tgt)
        translate_checked(tr, key[0], src, tgt, context=None)
        got = translate_checked(tr, key[1], src, tgt, context=key[0])
        done[key] = got.text.replace("\n", " ") if got is not None else ""
        rows.append(c["id"] + "\t" + done[key])
emit("adjprev", rows)
