"""#2119: listen-side baseline for the simultaneous-interpreting note (docs/simultaneous.md).

Rules section 20 wants >= 10 runs of the current build before any timing becomes acceptance. This script
1. `build`  : joins the pinned FLEURS smoke clips of one language (eval/ci_smoke.json) into one paced clip;
2. `run`    : replays it N times with `tlwu --file --paced --preset meeting --latency-jsonl` (one JSONL per run);
              `--stream` runs under `script` so stdout is a terminal and drafts are on (make_draft needs a TTY);
3. `summary`: pools every run's records and prints p50 / p95 per stage as a markdown table;
4. `ab`     : (#2124 / #2126) replays a baseline and a test arm in turn on this machine (GitHub runners differ by
              more than the effect, so arms are never compared across jobs) and prints one table with the ticket's
              limits: latency, WER / chrF of the shown lines vs. the smoke references, fragment rate. Report only.
`build` and `ab` take `--min-words N` / `--max-clips K` (#2124 round 2): only clips whose reference has at least N
words, at most K of them, so the clause cut is tested on long sentences (e.g. the 20 ru clips of eval/matrix_pins.json).

  python scripts/bench/simul_baseline.py build --data eval_data/smoke --lang ru --out ru.wav
  python scripts/bench/simul_baseline.py run --audio ru.wav --lang ru --runs 10 --out-dir runs/ru [--stream]
  python scripts/bench/simul_baseline.py summary runs/ru/*.jsonl --label "ru cpu"
  python scripts/bench/simul_baseline.py ab --test clause-cut --data eval_data/smoke --audio ru.wav --lang ru --out-dir ab
  python scripts/bench/simul_baseline.py build --data eval_data/matrix_pins --lang ru --min-words 13 --max-clips 10 --out l.wav
"""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import shlex
import shutil
import subprocess
import sys
import threading
import time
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

# A/B tests: tlwu_cmd options and extra environment of the test arm (the base arm runs without `arm` / `env`), and the
# acceptance limits (metric -> least allowed gain, + = better) copied from the ticket.
TESTS = {
    "clause-cut": {"issue": 2124, "name": "--clause-cut 12", "both": {}, "arm": {"clause_cut": 12}, "env": {},
                   "limits": {"total_p95": 1.0, "fragments": -1.0, "chrf": -1.0}},
    "la-commit": {"issue": 2126, "name": "TLWU_LA_COMMIT=1", "both": {"stream": True}, "arm": {},
                  "env": {"TLWU_LA_COMMIT": "1"}, "limits": {"total_p50": 0.5, "wer": -1.0}},
    # #2319: recognize during the pause; the table counts tentative decodes started / used so "never fired" shows
    "spec-asr": {"issue": 2319, "name": "TLWU_SPEC_ASR=1", "both": {}, "arm": {}, "env": {"TLWU_SPEC_ASR": "1"},
                 "limits": {"total_p50": 0.4, "wer": -1.0}},
}
# metric -> (table row, True when higher is better or None for information only)
AB_ROWS = {"total_p50": ("speech end -> final line p50, s", False), "total_p95": ("speech end -> final line p95, s", False),
           "held_p50": ("segment's ASR text ready -> first shown p50, s", False),
           "held_p95": ("segment's ASR text ready -> first shown p95, s", False),
           "wer": ("WER of the shown source lines, %", False), "chrf": ("chrF of the shown translation", True),
           "fragments": ("fragment rate (lines under 3 words), %", False), "lines": ("lines per run", None),
           "forced": ("final ASR calls with a committed prefix, per run", None),
           # #2126 diagnosis (TLWU_LA_COMMIT=1 arm only): why the other final ASR calls had no prefix
           "none_no-agree": ("  no prefix: no two partials agreed, per run", None),
           "none_catch-up": ("  no prefix: catch-up join, per run", None),
           "none_carry": ("  no prefix: budget-cut tail, per run", None),
           "none_other": ("  no prefix: model / language, per run", None),
           "partials": ("partials per segment at its final ASR call", None),
           "cuts": ("early clause cuts per run", None),
           "spec_started": ("tentative decodes started per run", None),
           "spec_used": ("tentative decodes used per run", None)}
LA_NONE_RE = re.compile(r"la-commit none: (\S+) \((\d+) partials\)")
MIN_WORDS = 3  # the meeting preset's --min-words = the default of scripts/bench/fragment_rate.py
RUN_LIMIT_S = 240  # one replay is about 50 s of audio plus model load; a hung run is killed and reported
_WORDS = re.compile(r"\w+(?:[-\u2010\u2011]\w+)*", re.UNICODE)
_CUTS = re.compile(r"latency: clause cuts (\d+)")
_SPEC = re.compile(r"latency: spec-asr started (\d+) used (\d+)")


def select(rows: list[dict], lang: str, min_words: int = 0, max_clips: int = 0) -> list[dict]:
    """The manifest rows of `lang` whose reference has >= min_words words, the first max_clips of them (0 = all).

    `build` and `ab` both pick clips here, so the joined clip and the references always match."""
    rows = [r for r in rows if r["lang"] == lang and len(_WORDS.findall(r["ref_text"])) >= min_words]
    return rows[:max_clips] if max_clips > 0 else rows


def clause_cuts(log: list[tuple[float, str]]):
    """#2124: early clause cuts the replay reported (`latency: clause cuts N`); None when it printed none (cut off)."""
    hits = [int(m.group(1)) for _, line in log for m in [_CUTS.search(line)] if m]
    return hits[-1] if hits else None


def spec_counts(log: list[tuple[float, str]]) -> dict:
    """#2319: tentative decodes the replay started / used (`latency: spec-asr started N used M`); None when it printed
    none (cut off, or the flag did not take)."""
    hits = [m for _, line in log for m in [_SPEC.search(line)] if m]
    m = hits[-1] if hits else None
    return {"spec_started": int(m.group(1)) if m else None, "spec_used": int(m.group(2)) if m else None}


def la_commit_counts(lines) -> dict:
    """#2126: per run, final ASR calls with a forced prefix and the reasons of those without one (from the
    --debug-latency log lines), plus the mean partial count per segment; {} when the run logged no la-commit line."""
    out = {k: 0 for k in AB_ROWS if k == "forced" or k.startswith("none_")}
    parts = []
    for line in lines:
        if "chars forced" in line:
            out["forced"] += 1
        elif m := LA_NONE_RE.search(line):
            key = f"none_{m.group(1)}"
            out[key if key in out else "none_other"] += 1
            parts.append(int(m.group(2)))
    if not parts and not out["forced"]:
        return {}
    out["partials"] = sum(parts) / len(parts) if parts else None
    return out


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
             models_dir=None, stream: bool = False, clause_cut=None, max_wait=None, save=None) -> list[str]:
    """The paced replay command; with `stream` it is wrapped in `script` (util-linux) to get a pseudo terminal.

    `clause_cut` / `max_wait` pass through to the CLI for the #2124 A/B (unset = the meeting preset as is).
    `save` also keeps the shown lines (--save) and turns the timing log on, for `ab`."""
    cmd = [sys.executable, "-m", "tinglongwu", "--file", str(audio), "--lang", lang, "--to", to,
           "--device", device, "--preset", "meeting", "--paced", "--latency-jsonl", str(jsonl)]
    for flag, val in (("--engine", engine), ("--model", model), ("--models-dir", models_dir)):
        if val:
            cmd += [flag, str(val)]
    for flag, val in (("--clause-cut", clause_cut), ("--max-wait", max_wait)):
        if val is not None:
            cmd += [flag, f"{val:g}"]
    if save:
        cmd += ["--save", str(save), "--debug-latency"]
    if stream:
        cmd.append("--stream")
        return ["script", "-qefc", shlex.join(cmd), "/dev/null"]
    return cmd


def build(data_dir, lang: str, out, min_words: int = 0, max_clips: int = 0) -> Path:
    import numpy as np
    import soundfile as sf

    sys.path.insert(0, str(ROOT / "eval"))
    from tlwu_eval.runner import load_manifest, read_wav

    clips = [read_wav(r["wav"])[0].astype("float32") for r in select(load_manifest(data_dir), lang, min_words, max_clips)]
    if not clips:
        raise SystemExit(f"no {lang} clips in the manifest")
    gap = np.zeros(int(GAP_S * SR), dtype="float32")
    sf.write(str(out), np.concatenate([x for c in clips for x in (c, gap)]), SR)
    return Path(out)


def run_logged(cmd: list[str], log_path: Path, stream: bool, env: dict,
               extra_s: float = 0.0) -> tuple[int, list[tuple[float, str]]]:
    """Run one replay -> (exit code, its log as (arrival time, line)); the log is kept in `log_path`.

    It is killed after RUN_LIMIT_S plus `extra_s` (the clip's length beyond the 50 s smoke clip, for longer sets)."""
    # under `script` everything arrives on stdout; otherwise the timing log is stderr and stdout is not needed
    out, err = (subprocess.PIPE, subprocess.STDOUT) if stream else (subprocess.DEVNULL, subprocess.PIPE)
    p = subprocess.Popen(cmd, stdout=out, stderr=err, text=True, encoding="utf-8", errors="replace",
                         env={**os.environ, **env})
    killer = threading.Timer(RUN_LIMIT_S + extra_s, p.kill)
    killer.start()
    try:
        log = [(time.monotonic(), line.rstrip("\n")) for line in (p.stdout if stream else p.stderr)]
        rc = p.wait()
    finally:
        killer.cancel()
    log_path.write_text("".join(f"{t:.3f} {line}\n" for t, line in log), encoding="utf-8")
    return rc, log


def held_waits(log: list[tuple[float, str]]) -> list[float]:
    """Seconds from each segment's ASR result to the first line that shows text of it.

    `total` starts at the end of a line's NEWEST segment, so the time an older, unfinished segment waited in the merger
    (what --clause-cut shortens) is not in it; this is taken from the arrival times of the timing log instead."""
    ready, waits = [], []
    for t, line in log:
        if re.search(r"latency: asr \d+ ms for", line):
            ready.append(t)
        elif "latency: line {" in line:
            r = json.loads(line[line.index("{"):])
            asr_done = t - r["mt"] - r["merge"] + 0.25  # 0.25 s: log delivery; two ASR results are never that close
            waits += [t - s for s in ready if s <= asr_done]
            ready = [s for s in ready if s > asr_done]
    return waits


def score_run(rows: list[dict], refs: list[dict], lang: str) -> dict:
    """WER, chrF and fragment rate of one replay's saved lines against the smoke references of the joined clips."""
    sys.path.insert(0, str(ROOT / "eval"))
    from tinglongwu.merge import SentenceMerger
    from tlwu_eval.scoring import chrf, error_rate

    src = [r["src"] for r in rows]
    frag = SentenceMerger(min_words=MIN_WORDS)._is_fragment
    return {"wer": 100 * error_rate([(" ".join(r["ref_text"] for r in refs), " ".join(src))], lang),
            "chrf": chrf([("".join(r["ref_zh"] for r in refs), "".join(r["dst"] for r in rows))]),
            "fragments": 100 * sum(map(frag, src)) / max(1, len(src)), "lines": len(src)}


def pool(runs: list[dict]) -> dict:
    """AB_ROWS metric -> value of one arm: latencies pooled over its runs, scores averaged; None = not measured."""
    out = {}
    for key in ("total", "held"):
        vals = [v for r in runs for v in r[key]]
        out[f"{key}_p50"], out[f"{key}_p95"] = (pct(vals, .5), pct(vals, .95)) if vals else (None, None)
    for key in ("wer", "chrf", "fragments", "lines", *(k for k in AB_ROWS if k == "forced" or k.startswith("none_")),
                "partials", "cuts", "spec_started", "spec_used"):
        vals = [r[key] for r in runs if r.get(key) is not None]
        out[key] = sum(vals) / len(vals) if vals else None
    return out


def ab_markdown(test: str, lang: str, base: list[dict], arm: list[dict], runs: int) -> str:
    """Base vs. test arm as one table; `gain` is positive when the test arm is better."""
    spec, b, a = TESTS[test], pool(base), pool(arm)
    rows = [f"**{lang}: base vs. `{spec['name']}`**, {len(base)} / {len(arm)} of {runs} runs completed, arms alternated on "
            "one runner", "", f"| metric | base | test | gain (+ = better) | #{spec['issue']} limit |", "|---|---|---|---|---|"]
    for key, (name, higher) in AB_ROWS.items():
        if b[key] is None and a[key] is None or higher is not None and (b[key] is None or a[key] is None):
            continue
        if b[key] is None or a[key] is None:  # information only, measured in one arm (#2126 la-commit lines)
            rows.append(f"| {name} | {'' if b[key] is None else f'{b[key]:.2f}'} | "
                        f"{'' if a[key] is None else f'{a[key]:.2f}'} |  |  |")
            continue
        gain = None if higher is None else round((a[key] - b[key]) * (1 if higher else -1), 2) + 0.0  # no "-0.00"
        limit = spec["limits"].get(key)
        verdict = "" if limit is None else f">= {limit:+.1f}: {'met' if gain >= limit else 'NOT met'}"
        rows.append(f"| {name} | {b[key]:.2f} | {a[key]:.2f} | {'' if gain is None else f'{gain:+.2f}'} | {verdict} |")
    key = next(k for k in spec["limits"] if k.startswith("total"))
    gains = [pool([x])[key] - pool([y])[key] for x, y in zip(base, arm)]
    if gains:
        need = spec["limits"][key]
        rows += ["", f"Run by run, the {key[-3:]} gain is {min(gains):+.2f} to {max(gains):+.2f} s and reaches {need} s in "
                     f"{sum(g >= need for g in gains)} of {len(gains)} pairs."]
    return "\n".join(rows)


def audio_seconds(path) -> float:
    """Length of the replayed clip in seconds; 0 when it cannot be read (the plain RUN_LIMIT_S applies)."""
    try:
        import soundfile as sf

        return float(sf.info(str(path)).duration)
    except Exception:  # noqa: BLE001 - only widens the hang limit
        return 0.0


def run_ab(a) -> int:
    """Replay base and test arm in turn (the order flips every round), print the table, 1 when any run failed."""
    sys.path.insert(0, str(ROOT / "eval"))
    from tlwu_eval.runner import load_manifest

    spec, out = TESTS[a.test], Path(a.out_dir).resolve()
    refs = select(load_manifest(a.data), a.lang, a.min_words, a.max_clips)
    out.mkdir(parents=True, exist_ok=True)
    extra = max(0.0, audio_seconds(a.audio) - 50.0)
    stream, done, failed = spec["both"].get("stream", False), {"base": [], "test": []}, 0
    for i in range(1, a.runs + 1):
        got = {}
        for name in ("base", "test") if i % 2 else ("test", "base"):
            stem = out / f"{name}{i:02d}"
            opts, env = (spec["arm"], spec["env"]) if name == "test" else ({}, {})
            jsonl, saved = stem.with_suffix(".jsonl"), stem.with_suffix(".lines.jsonl")
            cmd = tlwu_cmd(Path(a.audio).resolve(), a.lang, jsonl, a.to, a.device, a.engine, a.model,
                           Path(a.models_dir).resolve() if a.models_dir else None, save=saved, **spec["both"], **opts)
            rc, log = run_logged(cmd, stem.with_suffix(".log"), stream, env, extra)
            recs = load([jsonl])[0] if jsonl.exists() else []
            print(f"{name} {i}/{a.runs}: rc={rc} lines={len(recs)}", file=sys.stderr, flush=True)
            if rc or not recs:
                failed += 1
                print("\n".join(line for _, line in log[-20:]), file=sys.stderr, flush=True)
                continue
            rows = [r for r in map(json.loads, saved.read_text(encoding="utf-8").splitlines()) if "src" in r]
            got[name] = {"total": [r["total"] for r in recs], "held": [] if stream else held_waits(log),
                         **(la_commit_counts(line for _, line in log) if stream else {}),
                         # the base arm runs without --clause-cut, so it never cuts
                         "cuts": (clause_cuts(log) if name == "test" else 0) if spec["arm"].get("clause_cut") else None,
                         # the base arm runs without TLWU_SPEC_ASR, so it never decodes during a pause
                         **((spec_counts(log) if name == "test" else {"spec_started": 0, "spec_used": 0})
                            if spec["env"].get("TLWU_SPEC_ASR") else {}),
                         **score_run(rows, refs, a.lang)}
        if len(got) == 2:  # a round counts only when both arms finished
            for name, r in got.items():
                done[name].append(r)
    print(ab_markdown(a.test, a.lang, done["base"], done["test"], a.runs))
    return 1 if failed else 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build")
    b.add_argument("--data", required=True)
    b.add_argument("--lang", required=True)
    b.add_argument("--out", required=True)
    r = sub.add_parser("run")
    r.add_argument("--stream", action="store_true")
    r.add_argument("--clause-cut", type=int, help="pass --clause-cut N to tinglongwu (A/B arm of #2124)")
    r.add_argument("--max-wait", type=float, help="pass --max-wait S to tinglongwu (overrides the meeting preset)")
    t = sub.add_parser("ab")
    t.add_argument("--test", choices=sorted(TESTS), required=True)
    t.add_argument("--data", required=True, help="smoke set folder (references)")
    for p in (b, t):
        p.add_argument("--min-words", type=int, default=0, help="only clips whose reference has >= N words")
        p.add_argument("--max-clips", type=int, default=0, help="at most K clips (0 = all)")
    for p in (r, t):
        p.add_argument("--audio", required=True)
        p.add_argument("--lang", required=True)
        p.add_argument("--runs", type=int, default=10)
        p.add_argument("--out-dir", required=True)
        p.add_argument("--to", default="zh")
        p.add_argument("--device", default="cpu")
        p.add_argument("--engine")
        p.add_argument("--model")
        p.add_argument("--models-dir")
    s = sub.add_parser("summary")
    s.add_argument("jsonl", nargs="+")
    s.add_argument("--label", default="baseline")
    a = ap.parse_args(argv)
    if a.cmd == "build":
        print(build(a.data, a.lang, a.out, a.min_words, a.max_clips))
        return 0
    if a.cmd == "summary":
        print(markdown(summarize(load(a.jsonl)), a.label))
        return 0
    if (a.stream if a.cmd == "run" else TESTS[a.test]["both"].get("stream")) and not shutil.which("script"):
        raise SystemExit("--stream needs `script` (util-linux) for a pseudo terminal")
    if a.cmd == "ab":
        return run_ab(a)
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
