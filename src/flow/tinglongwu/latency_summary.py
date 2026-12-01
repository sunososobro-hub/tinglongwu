"""#2114: per-line timing for the listen side of meeting mode, and `python -m tinglongwu.latency_summary`.

The listen side prints `   [vad X | asr X | merge X | mt X | total X s]` under each `◀` line (same style as the
speak side's `[vad | stt | mt | tts_first | total]`). The numbers come from the #323 latency record. The JSONL the
menu writes next to the transcript holds numbers and the backend split only (`public_record`), never text.
The summary reads those files, or terminal output pasted on stdin, and prints p50 / p95 of `total` per side."""
from __future__ import annotations

import json
import math
import os
import re
import sys

STAGES = ("vad", "asr", "merge", "mt")
TEXT_KEYS = ("text", "src", "source", "original", "translation", "translated", "tgt", "target")
# listen: [vad 0.60 | asr 1.10 | merge 0.00 | mt 0.20 | total 1.90 s]; speak: [vad | stt | mt | tts_first | total]
_LISTEN_RE = re.compile(r"\[vad ([\d.-]+) \| asr ([\d.-]+) \| merge ([\d.-]+) \| mt ([\d.-]+) \| total ([\d.]+) s\]")
_SPEAK_RE = re.compile(r"\[vad ([\d.-]+) \| stt ([\d.-]+) \| mt ([\d.-]+) \|(?: tts(?:_first)? ([\d.-]+) \|)? total ([\d.]+) s\]")


def listen_timing_enabled(env=None) -> bool:
    """On by default in meeting mode; TLWU_LISTEN_TIMING=0 hides the line."""
    return (os.environ if env is None else env).get("TLWU_LISTEN_TIMING", "1").strip() != "0"


def listen_timing_line(rec: dict) -> str:
    """'   [vad 0.60 | asr 1.10 | merge 0.00 | mt 0.20 | total 1.90 s]' from a #323 latency record."""
    parts = " | ".join(f"{k} {rec[k]:.2f}" if rec.get(k) is not None else f"{k} -" for k in STAGES)
    return f"   [{parts} | total {rec['total']:.2f} s]"


def public_record(rec: dict, side: str = "listen", split: str | None = None) -> dict:
    """The record without any text field, plus the side and the ASR backend split (numbers / names only)."""
    out = {k: v for k, v in rec.items() if k not in TEXT_KEYS}
    out["side"] = side
    out["split"] = split or os.environ.get("TLWU_ASR_SPLIT") or "-"
    return out


def _pct(vals: list, q: float) -> float:
    v = sorted(vals)
    k = max(0, math.ceil(q * len(v)) - 1)
    return v[k]


def _stats(totals: list) -> str:
    if not totals:
        return "no lines"
    return f"{len(totals)} lines, p50 {_pct(totals, .5):.2f} s, p95 {_pct(totals, .95):.2f} s"


def summarize_records(recs) -> dict:
    """{'splits': sorted split names, 'speak': [total...], 'listen': [total...]} from JSONL records. A record
    without a `side` is speak when it has `tts_first_audio` (reverse.logic.speak_record), else listen."""
    out = {"splits": set(), "speak": [], "listen": []}
    for r in recs:
        if not isinstance(r, dict) or not isinstance(r.get("total"), (int, float)):
            continue
        side = r.get("side") or ("speak" if "tts_first_audio" in r else "listen")
        if side in ("speak", "listen"):
            out[side].append(float(r["total"]))
        if r.get("split") not in (None, "-"):
            out["splits"].add(str(r["split"]))
    out["splits"] = sorted(out["splits"])
    return out


def summarize_text(text: str) -> dict:
    """Same summary from pasted terminal output: listen timing lines are ◀, the speak side's are ▶."""
    out = {"splits": [], "speak": [], "listen": []}
    for ln in text.splitlines():
        m = _LISTEN_RE.search(ln)
        if m:
            out["listen"].append(float(m.group(5)))
            continue
        m = _SPEAK_RE.search(ln)
        if m:
            out["speak"].append(float(m.group(5)))
    return out


def format_summary(name: str, s: dict) -> str:
    split = ",".join(s["splits"]) or "-"
    return (f"{name}: split {split} | speak ▶ {_stats(s['speak'])} | listen ◀ {_stats(s['listen'])}")


def main(argv=None) -> int:
    args = sys.argv[1:] if argv is None else list(argv)
    if not args:
        if sys.stdin.isatty():
            print("usage: python -m tinglongwu.latency_summary FILE... (or pipe terminal output on stdin)",
                  file=sys.stderr)
            return 2
        print(format_summary("stdin", summarize_text(sys.stdin.read())))
        return 0
    rc = 0
    for path in args:
        try:
            with open(path, encoding="utf-8") as fh:
                recs = []
                for ln in fh:
                    try:
                        recs.append(json.loads(ln))
                    except ValueError:
                        continue
        except OSError as e:
            print(f"{path}: {e.strerror or e}", file=sys.stderr)
            rc = 1
            continue
        print(format_summary(os.path.basename(path), summarize_records(recs)))
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
