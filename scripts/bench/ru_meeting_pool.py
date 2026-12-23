#!/usr/bin/env python3
"""#2261 / #2222 / #2260: pool several ru_meeting_ab.py runs into one table per question (ru-meeting-bench.yml).

Piper speaks a little differently on every synthesis and single A/B runs on 44 lines contradict each other (#2222),
so each question is measured on several spoken copies ("takes") of the same public meeting and the takes are pooled.
Dev tool, numbers only; the tables print no recognized text.

  python scripts/bench/ru_meeting_pool.py models small=R1,R2 medium=R3,R4 ...   # #2261: WER, RTF, term hits, verdict
  python scripts/bench/ru_meeting_pool.py ab OFF1,OFF2 ON1,ON2                  # #2222: pooled A/B + the default rule
  python scripts/bench/ru_meeting_pool.py join --data TAKE --gap 0.2 --out M.wav --ref REF.txt     # #2260: one long file
  python scripts/bench/ru_meeting_pool.py seams paused:OFF1,OFF2:ON1,ON2 ...    # #2260: `breakdown --json` files
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ru_meeting_ab as mab  # noqa: E402

LIVE_RTF = 0.7  # #2261 Goal: "real-time factor <= 0.7 so there is headroom"


def _paths(arg: str) -> list[Path]:
    return [Path(p) for p in arg.split(",") if p]


def pool(runs: list[Path]) -> list[dict]:
    """All rows of several runs; ids get the run's index, so the same line of two takes stays two lines."""
    return [dict(r, id=f"{i}/{r['id']}") for i, d in enumerate(runs) for r in mab.read_run(d)]


def verdict(rtf: float | None, wer: float, wer_small: float | None) -> str:
    """#2261 one-line verdict: fast enough for live, else offline only; a bigger model that is not more accurate than
    small is not worth using."""
    if wer_small is not None and wer >= wer_small:
        return "not usable (WER not below small)"
    if rtf is None:
        return "n/a (no timing)"
    return "usable live" if rtf <= LIVE_RTF else "offline only"


def models_table(groups: list[tuple[str, list[Path]]]) -> str:
    rows = [(name, pool(runs), runs) for name, runs in groups]
    small = next((mab.wer(r) for name, r, _ in rows if name == "small"), None)
    out = ["| model | takes | WER | WER per take | RTF | zh term hits | verdict |", "|---|---|---|---|---|---|---|"]
    for name, r, runs in rows:
        w, rtf = mab.wer(r), mab.rtf_stats(r)["rtf"]
        per = " / ".join(f"{100 * mab.wer(mab.read_run(d)):.1f}" for d in runs)
        hits, terms = sum(mab.term_hits(x, x.get("zh", "")) for x in r), sum(len(x.get("terms", [])) for x in r)
        out.append(f"| {name} | {len(runs)} | {100 * w:.1f}% | {per} | {'n/a' if rtf is None else f'{rtf:.2f}'} | "
                   f"{hits} of {terms} | {verdict(rtf, w, None if name == 'small' else small)} |")
    return "\n".join(out)


def flag_rule(s: dict) -> bool:
    """#2222 Acceptance: default on only if WER(on) < WER(off) and MT worse <= MT better."""
    return s["wer_b"] < s["wer_a"] and s["mt_worse"] <= s["mt_better"]


def ab_table(off: list[Path], on: list[Path]) -> str:
    if len(off) != len(on):
        sys.exit(f"ru_meeting_pool: {len(off)} off runs but {len(on)} on runs")
    s = mab.compare(pool(off), pool(on))
    per = [mab.compare(mab.read_run(a), mab.read_run(b)) for a, b in zip(off, on)]
    return "\n".join([
        mab.table(s, "off", "scenario"), "",
        "Per take (WER off -> on, MT better / worse): " + "; ".join(
            f"{100 * p['wer_a']:.1f} -> {100 * p['wer_b']:.1f}, {p['mt_better']} / {p['mt_worse']}" for p in per), "",
        f"Rule (WER on < off, MT worse <= better), pooled: {'met' if flag_rule(s) else 'not met'}"])


def join(waves: list, gap: int):
    """The lines as one recording, `gap` samples of silence between them (none after the last)."""
    import numpy as np

    out = []
    for i, w in enumerate(waves):
        out += [np.zeros(gap, np.float32)] * bool(i) + [np.asarray(w, np.float32)]
    return np.concatenate(out)


def cmd_join(a) -> int:
    from india_eval import load_audio
    from term_eval import write_wav

    rows = [json.loads(x) for x in (Path(a.data) / "manifest.jsonl").read_text("utf-8").splitlines() if x.strip()]
    x = join([load_audio(Path(a.data) / r["wav"]) for r in rows], int(a.gap * mab.SAMPLE_RATE))
    write_wav(Path(a.out), x, mab.SAMPLE_RATE)
    Path(a.ref).write_text("".join(r["ref_text"] + "\n" for r in rows), "utf-8")
    print(f"ru_meeting_pool: {len(rows)} lines, {len(x) / mab.SAMPLE_RATE:.0f} s, gap {a.gap} s -> {a.out}")
    return 0


def add_breakdowns(files: list[Path]) -> dict:
    """Word counts of several `breakdown --json` files summed; WER over all their reference words."""
    bs = [json.loads(p.read_text("utf-8")) for p in files]
    t = {k: sum(b[k] for b in bs) for k in ("ref_words", "sub", "missed", "extra")}
    t["edge"] = sum(b["missed_by"]["segment_edge"] + b["extra_by"]["segment_edge"] + b["extra_by"]["repeat_seam"]
                    for b in bs)
    t["wer"] = (t["sub"] + t["missed"] + t["extra"]) / t["ref_words"] if t["ref_words"] else 0.0
    return t


def seams_table(groups: list[tuple[str, list[Path], list[Path]]]) -> str:
    out = ["| speech | seam cut | ref words | WER | substituted | missed | extra | missed / extra at a seam |",
           "|---|---|---|---|---|---|---|---|"]
    err, ref = {"0": 0, "1": 0}, {"0": 0, "1": 0}
    for name, off, on in groups:
        if len(off) != len(on):
            sys.exit(f"ru_meeting_pool: {name}: {len(off)} off runs but {len(on)} on runs")
        for v, files in (("0", off), ("1", on)):
            t = add_breakdowns(files)
            err[v] += t["sub"] + t["missed"] + t["extra"]
            ref[v] += t["ref_words"]
            out.append(f"| {name} | {v} | {t['ref_words']} | {100 * t['wer']:.1f}% | {t['sub']} | {t['missed']} | "
                       f"{t['extra']} | {t['edge']} |")
    w0, w1 = (err[v] / ref[v] if ref[v] else 0.0 for v in "01")
    ok = "met" if w1 <= w0 else "not met"
    return "\n".join(out + ["", f"All speech pooled: WER {100 * w0:.1f}% (0) -> {100 * w1:.1f}% (1). "
                                f"Rule (seam cut on is not worse, file input), pooled: {ok}"])


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    m = sub.add_parser("models")
    m.add_argument("groups", nargs="+", metavar="NAME=RUN,RUN")
    b = sub.add_parser("ab")
    b.add_argument("off")
    b.add_argument("on")
    j = sub.add_parser("join")
    j.add_argument("--data", required=True)
    j.add_argument("--gap", type=float, required=True, help="silence between two lines, seconds")
    j.add_argument("--out", required=True)
    j.add_argument("--ref", required=True)
    s = sub.add_parser("seams")
    s.add_argument("groups", nargs="+", metavar="NAME:OFF,OFF:ON,ON")
    a = ap.parse_args(argv)
    if a.cmd == "join":
        return cmd_join(a)
    if a.cmd == "ab":
        print(ab_table(_paths(a.off), _paths(a.on)))
    elif a.cmd == "models":
        print(models_table([(n, _paths(p)) for n, p in (g.split("=", 1) for g in a.groups)]))
    else:
        print(seams_table([(n, _paths(x), _paths(y)) for n, x, y in (g.split(":") for g in a.groups)]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
