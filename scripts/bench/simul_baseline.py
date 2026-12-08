"""#2119: listen-side baseline for the simultaneous-interpreting note (docs/simultaneous.md).

Rules section 20 wants >= 10 runs of the current build before any timing becomes acceptance. This script
1. `build`  : joins the pinned FLEURS smoke clips of one language (eval/ci_smoke.json) into one paced clip;
2. `run`    : replays it N times with `tlwu --file --paced --preset meeting --latency-jsonl` (one JSONL per run);
              `--stream` runs under `script` so stdout is a terminal and drafts are on (make_draft needs a TTY);
3. `summary`: pools every run's records and prints p50 / p95 per stage as a markdown table.

  python scripts/bench/simul_baseline.py build --data eval_data/smoke --lang ru --out ru.wav
  python scripts/bench/simul_baseline.py run --audio ru.wav --lang ru --runs 10 --out-dir runs/ru [--stream]
  python scripts/bench/simul_baseline.py summary runs/ru/*.jsonl --label "ru cpu"
"""
from __future__ import annotations

import argparse
import json
import math
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SR = 16000
GAP_S = 0.6  # pause between joined clips, as scripts/eval_livelag.py
# (record field, table row): the #323 record splits `total` (speech end -> final line) into vad / asr / merge / mt;
# `draft` is speech start -> first --stream draft (#511), null when no draft was shown.
STAGES = (("total", "speech end -> final line"), ("vad", "  vad (end of speech -> cut)"),
          ("asr", "  asr (cut -> text, incl. queue)"), ("merge", "  merge (sentence wait)"),
          ("mt", "  mt (release -> line shown)"), ("draft", "speech start -> first draft"),
          # #2123 diagnosis, --stream runs only: parts of "asr" (wait on a draft ASR pass's lock, the final ASR call
          # itself) and the seconds a draft MT ran during that call (CPU contention); n = 0 without --stream
          ("asr_lock_wait", "  final asr: wait on draft asr lock"), ("asr_call", "  final asr: call"),
          ("asr_draft_mt", "  final asr: draft mt running meanwhile"))


def pct(vals: list, q: float) -> float:
    """Nearest-rank percentile, as tinglongwu.latency_summary."""
    v = sorted(vals)
    return v[max(0, math.ceil(q * len(v)) - 1)]


def load(paths) -> list[list[dict]]:
    """One list of records per JSONL file (one file = one run); bad lines are skipped."""
    runs = []
    for p in paths:
        recs = []
        for line in Path(p).read_text(encoding="utf-8").splitlines():
            try:
                r = json.loads(line)
            except ValueError:
                continue
            if isinstance(r, dict) and isinstance(r.get("total"), (int, float)):
                recs.append(r)
        runs.append(recs)
    return runs


def summarize(runs: list[list[dict]]) -> dict:
    """{'runs': n, 'lines': n, field: {'n', 'p50', 'p95'} or None} pooled over all runs."""
    out = {"runs": len(runs), "lines": sum(len(r) for r in runs)}
    for key, _ in STAGES:
        vals = [r[key] for run in runs for r in run if isinstance(r.get(key), (int, float))]
        out[key] = {"n": len(vals), "p50": pct(vals, .5), "p95": pct(vals, .95)} if vals else None
    return out


def markdown(s: dict, label: str) -> str:
    rows = [f"**{label}**: {s['runs']} runs, {s['lines']} lines", "", "| stage | n | p50 s | p95 s |",
            "|---|---|---|---|"]
    for key, name in STAGES:
        v = s[key]
        rows.append(f"| {name} | 0 | - | - |" if v is None else f"| {name} | {v['n']} | {v['p50']:.2f} | {v['p95']:.2f} |")
    return "\n".join(rows)


def tlwu_cmd(audio, lang: str, jsonl, to: str = "zh", device: str = "cpu", engine=None, model=None,
             models_dir=None, stream: bool = False, clause_cut=None, max_wait=None) -> list[str]:
    """The paced replay command; with `stream` it is wrapped in `script` (util-linux) to get a pseudo terminal.

    `clause_cut` / `max_wait` pass through to the CLI for the #2124 A/B (unset = the meeting preset as is)."""
    cmd = [sys.executable, "-m", "tinglongwu", "--file", str(audio), "--lang", lang, "--to", to,
           "--device", device, "--preset", "meeting", "--paced", "--latency-jsonl", str(jsonl)]
    for flag, val in (("--engine", engine), ("--model", model), ("--models-dir", models_dir)):
        if val:
            cmd += [flag, str(val)]
    for flag, val in (("--clause-cut", clause_cut), ("--max-wait", max_wait)):
        if val is not None:
            cmd += [flag, f"{val:g}"]
    if stream:
        cmd.append("--stream")
        return ["script", "-qefc", shlex.join(cmd), "/dev/null"]
    return cmd


def build(data_dir, lang: str, out) -> Path:
    import numpy as np
    import soundfile as sf

    sys.path.insert(0, str(ROOT / "eval"))
    from tlwu_eval.runner import load_manifest, read_wav

    clips = [read_wav(r["wav"])[0].astype("float32") for r in load_manifest(data_dir) if r["lang"] == lang]
    if not clips:
        raise SystemExit(f"no {lang} clips in the manifest")
    gap = np.zeros(int(GAP_S * SR), dtype="float32")
    sf.write(str(out), np.concatenate([x for c in clips for x in (c, gap)]), SR)
    return Path(out)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build")
    b.add_argument("--data", required=True)
    b.add_argument("--lang", required=True)
    b.add_argument("--out", required=True)
    r = sub.add_parser("run")
    r.add_argument("--audio", required=True)
    r.add_argument("--lang", required=True)
    r.add_argument("--runs", type=int, default=10)
    r.add_argument("--out-dir", required=True)
    r.add_argument("--to", default="zh")
    r.add_argument("--device", default="cpu")
    r.add_argument("--engine")
    r.add_argument("--model")
    r.add_argument("--models-dir")
    r.add_argument("--stream", action="store_true")
    r.add_argument("--clause-cut", type=int, help="pass --clause-cut N to tinglongwu (A/B arm of #2124)")
    r.add_argument("--max-wait", type=float, help="pass --max-wait S to tinglongwu (overrides the meeting preset)")
    s = sub.add_parser("summary")
    s.add_argument("jsonl", nargs="+")
    s.add_argument("--label", default="baseline")
    a = ap.parse_args(argv)
    if a.cmd == "build":
        print(build(a.data, a.lang, a.out))
        return 0
    if a.cmd == "summary":
        print(markdown(summarize(load(a.jsonl)), a.label))
        return 0
    if a.stream and not shutil.which("script"):
        raise SystemExit("--stream needs `script` (util-linux) for a pseudo terminal")
    out = Path(a.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    failed = 0
    for i in range(1, a.runs + 1):
        jsonl = out / f"run{i:02d}.jsonl"
        cmd = tlwu_cmd(Path(a.audio).resolve(), a.lang, jsonl.resolve(), a.to, a.device, a.engine, a.model,
                       Path(a.models_dir).resolve() if a.models_dir else None, a.stream, a.clause_cut, a.max_wait)
        rc = subprocess.run(cmd, stdout=subprocess.DEVNULL, check=False).returncode
        print(f"run {i}/{a.runs}: rc={rc} lines={len(load([jsonl])[0]) if jsonl.exists() else 0}", flush=True)
        failed += rc != 0
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
