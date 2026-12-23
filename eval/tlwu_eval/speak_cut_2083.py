"""#2083 live check: a force-cut English sentence is spoken once and whole, back-to-back sentences are not lost.

    python -m tlwu_eval.speak_cut_2083 --runs 10 --models-dir ~/tlwu-models --kokoro-python ~/tts-kokoro/bin/python \
        --kokoro-model ~/tlwu-models/kokoro --play-device room_2083 --mic Room-Mic-2083 --out-device tlwu_out2083 \
        --work /tmp/cut2083 --md report.md

What runs (the owner's field test, no owner mic needed): the demo script (SCRIPT, 5 English sentences) is synthesized
with Kokoro (af_heart, en-us), each sentence trimmed to its speech and joined with NO pause, then played with
`paplay` into a PulseAudio sink whose monitor is remapped as a microphone, while
`python -m tinglongwu.reverse.proto --mic <that mic> --from en --to zh --max-seg 6 --debug-latency --no-confirm`
listens on it. The speech goes to a `tlwu_*` null sink (`--no-vmic --device`), as with the owner's virtual mic, so
the mic cannot hear it. Per spoken line the #434 `--latency-jsonl` record carries the English source text and the
clock time of its first audio (`first_audio_at`, time.perf_counter: CLOCK_MONOTONIC on Linux, so it compares with
this script's clock).

Checks per run (score()):
- laptop: exactly one spoken line holds "laptop", it holds the whole sentence ("demo" ... "laptop" ... "hear") and
  its Chinese contains a word for laptop.
- back_to_back: sentences 2-4 (spoken with no pause) each found whole in one spoken line.
- none_lost: all 5 sentences found whole in spoken lines.
- early: the line holding sentence 2 started its audio before sentence 4 ended in the clip.
The tally is printed and written as markdown; the report never fails on a number (rules section 20).
"""
from __future__ import annotations

import argparse
import json
import os
import re
import signal
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

import numpy as np

SR = 16000
SCRIPT = (
    "Hello, this is a demo of my translation tool, the translation runs on my own laptop so I can hear Chinese.",
    "I speak English and you hear Chinese.",
    "Many people find it hard to talk with foreigners.",
    "I hope this tool can help them.",
    "It is free and open source, and anyone can try it.",
)
# key phrases of each sentence, in order; a sentence is "found" when one spoken line holds all of them
KEYS = (
    ("demo", "translation tool", "laptop", "hear chinese"),
    ("speak english", "hear chinese"),
    ("many people", "foreigners"),
    ("hope", "help them"),
    ("open source", "try it"),
)
LAPTOP, BACK_TO_BACK = 0, (1, 2, 3)
LAPTOP_ZH = ("電腦", "电脑", "筆電", "笔电", "筆記本", "笔记本", "筆記型", "笔记型", "手提")
KOKORO_CODE = (  # runs with the Kokoro venv's python: argv = model dir, out dir, sentences...
    "import sys, soundfile as sf\n"
    "from kokoro_onnx import Kokoro\n"
    "d = sys.argv[1]\n"
    "k = Kokoro(d + '/kokoro-v1.0.int8.onnx', d + '/voices-v1.0.bin')\n"
    "for i, t in enumerate(sys.argv[3:]):\n"
    "    a, sr = k.create(t, voice='af_heart', speed=1.0, lang='en-us')\n"
    "    sf.write(f'{sys.argv[2]}/{i:02d}.wav', a, sr)\n")


def norm(text: str) -> str:
    """lower case, words only, single spaces: 'Hello, this...' -> 'hello this'."""
    return " ".join(re.findall(r"[a-z0-9']+", (text or "").casefold()))


def has_keys(text: str, keys) -> bool:
    """All key phrases occur in `text` (normalized), in this order."""
    t, at = f" {norm(text)} ", 0
    for k in keys:
        i = t.find(f" {k} ", at)
        if i < 0:
            return False
        at = i + len(k) + 1
    return True


def trim(x: np.ndarray, floor: float = 0.01, keep_s: float = 0.03) -> np.ndarray:
    """Cut the leading / trailing silence of one sentence, keeping keep_s: sentences joined with no pause."""
    x = np.asarray(x, np.float32).reshape(-1)
    loud = np.flatnonzero(np.abs(x) > floor)
    if not len(loud):
        return x[:0]
    k = int(keep_s * SR)
    return x[max(0, loud[0] - k): loud[-1] + k + 1]


def join(parts, lead: float = 1.0, tail: float = 1.0) -> tuple[np.ndarray, list[float]]:
    """(clip, end time in s of each sentence in the clip): lead silence, the sentences with no pause, tail."""
    out, ends, t = [np.zeros(int(lead * SR), np.float32)], [], lead
    for p in parts:
        out.append(np.asarray(p, np.float32))
        t += len(p) / SR
        ends.append(round(t, 3))
    out.append(np.zeros(int(tail * SR), np.float32))
    return np.concatenate(out), ends


def script_clip(out: Path, kokoro_python: str, kokoro_model: str) -> list[float]:
    import soundfile as sf

    from .speak_ready import to16k

    with tempfile.TemporaryDirectory(prefix="tlwu-2083-") as td:
        subprocess.run([kokoro_python, "-c", KOKORO_CODE, kokoro_model, td, *SCRIPT], check=True)
        parts = [trim(to16k(*sf.read(str(p), dtype="float32"))) for p in sorted(Path(td).glob("*.wav"))]
    clip, ends = join(parts)
    sf.write(str(out), clip, SR)
    return ends


def find(records: list[dict], keys) -> dict | None:
    """The first spoken record whose source holds every key phrase, else None."""
    return next((r for r in records if r.get("first_audio_at") is not None and has_keys(r.get("source", ""), keys)),
                None)


def score(records: list[dict], t0: float, ends: list[float]) -> dict:
    """One run's checks (module doc). t0: this script's perf_counter when the clip started playing;
    ends: end of each sentence in the clip (s)."""
    spoken = [r for r in records if r.get("first_audio_at") is not None]
    lap = [r for r in spoken if " laptop " in f" {norm(r.get('source', ''))} "]
    whole = len(lap) == 1 and has_keys(lap[0].get("source", ""), KEYS[LAPTOP])
    laptop = whole and any(w in (lap[0].get("text") or "") for w in LAPTOP_ZH)
    found = [find(spoken, k) for k in KEYS]
    b2b = all(found[i] is not None for i in BACK_TO_BACK)
    first = found[BACK_TO_BACK[0]]
    start = None if first is None else round(first["first_audio_at"] - t0, 3)
    early = start is not None and start < ends[BACK_TO_BACK[-1]]
    return {"laptop": laptop, "laptop_lines": len(lap), "laptop_whole": whole, "back_to_back": b2b,
            "none_lost": all(f is not None for f in found), "found": [f is not None for f in found],
            "early": early, "first_start_s": start, "third_end_s": ends[BACK_TO_BACK[-1]],
            "lines": [{"source": r.get("source"), "text": r.get("text"),
                       "at_s": None if r.get("first_audio_at") is None else round(r["first_audio_at"] - t0, 3)}
                      for r in records],
            "pass": laptop and b2b and all(f is not None for f in found) and early}


def speak_cmd(jsonl: Path, a) -> list[str]:
    cmd = [sys.executable, "-m", "tinglongwu.reverse.proto", "--mic", a.mic, "--from", "en", "--to", "zh",
           "--max-seg", str(a.max_seg), "--debug-latency", "--no-confirm", "--no-vmic", "--device", a.out_device,
           "--compute", "cpu", "--tts-engine", "kokoro", "--tts-python", a.kokoro_python,
           "--tts-model", a.kokoro_model, "--latency-jsonl", str(jsonl)]
    if a.models_dir:
        cmd += ["--models-dir", a.models_dir]
    return cmd + (["--whisper", a.whisper] if a.whisper else [])


def _read(stream, sink: list, ready: threading.Event) -> None:
    for line in stream:
        sink.append(line)
        if line.startswith("listening..."):
            ready.set()


def run_one(clip: Path, ends: list[float], work: Path, n: int, a) -> dict:
    """Start proto on the mic, play the clip into the room once it listens, wait until the lines settle, Ctrl+C."""
    jsonl, log = work / f"run{n:02d}.jsonl", work / f"run{n:02d}.log"
    jsonl.unlink(missing_ok=True)
    env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1", "TLWU_NO_UPDATE": "1"}
    p = subprocess.Popen(speak_cmd(jsonl, a), env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                         encoding="utf-8", errors="replace")
    lines: list[str] = []
    ready = threading.Event()
    th = threading.Thread(target=_read, args=(p.stdout, lines, ready), daemon=True)
    th.start()
    err = None
    if not ready.wait(a.start_timeout) or p.poll() is not None:
        err = "proto did not start listening"
        t0 = time.perf_counter()
    else:
        time.sleep(1.0)  # the capture stream is open
        t0 = time.perf_counter()
        subprocess.run(["paplay", f"--device={a.play_device}", str(clip)], check=False)
        last, size = time.perf_counter(), -1
        while time.perf_counter() - last < a.settle and time.perf_counter() - t0 < a.run_timeout:
            s = jsonl.stat().st_size if jsonl.is_file() else 0
            if s != size:
                last, size = time.perf_counter(), s
            time.sleep(0.5)
    if p.poll() is None:
        p.send_signal(signal.SIGINT)
        try:
            p.wait(30)
        except subprocess.TimeoutExpired:
            p.kill()
            p.wait()
    th.join(5)
    log.write_text("".join(lines), encoding="utf-8")
    recs = [json.loads(x) for x in jsonl.read_text(encoding="utf-8").splitlines() if x.strip()] \
        if jsonl.is_file() else []
    out = score(recs, t0, ends)
    if err:
        out["error"] = err + ": " + "".join(lines)[-300:]
    return out


def markdown(runs: list[dict], ends: list[float], where: str = "") -> str:
    n = len(runs)
    c = lambda k: sum(1 for r in runs if r.get(k))  # noqa: E731
    out = [f"## #2083 speak force-cut live check: {c('pass')} of {n} runs pass",
           "", f"Clip: 5 English sentences, no pause, `--max-seg 6`; sentence ends at {ends} s. {where}".rstrip(), "",
           f"- laptop sentence spoken once and whole: {c('laptop')} of {n}",
           f"- 3 back-to-back sentences all spoken: {c('back_to_back')} of {n}",
           f"- no sentence lost (all 5): {c('none_lost')} of {n}",
           f"- first of the 3 started before the third ended: {c('early')} of {n}", "",
           "| run | pass | laptop | b2b | none lost | early | first start s | lines |",
           "|---|---|---|---|---|---|---|---|"]
    for i, r in enumerate(runs, 1):
        yn = lambda k: "yes" if r.get(k) else "no"  # noqa: E731, B023
        out.append(f"| {i} | {yn('pass')} | {yn('laptop')} | {yn('back_to_back')} | {yn('none_lost')} | "
                   f"{yn('early')} | {r.get('first_start_s')} | {len(r.get('lines', []))} |")
    only_time = [r for r in runs if not r.get("pass") and r.get("laptop") and r.get("none_lost")]
    if only_time:
        out += ["", f"{len(only_time)} run(s) failed only on the start-time line (slow runner CPU?): measure that "
                    "line in hw-tests."]
    return "\n".join(out) + "\n"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--runs", type=int, default=10)
    ap.add_argument("--models-dir", default=None)
    ap.add_argument("--whisper", default=None)
    ap.add_argument("--kokoro-python", required=True)
    ap.add_argument("--kokoro-model", required=True)
    ap.add_argument("--play-device", required=True, help="PulseAudio sink the clip is played into (the room)")
    ap.add_argument("--mic", required=True, help="microphone name substring (the room sink's remapped monitor)")
    ap.add_argument("--out-device", required=True, help="tlwu_* sink the speech goes to")
    ap.add_argument("--max-seg", type=float, default=6.0)
    ap.add_argument("--work", required=True)
    ap.add_argument("--start-timeout", type=float, default=300.0)
    ap.add_argument("--settle", type=float, default=20.0, help="stop after this many seconds with no new line")
    ap.add_argument("--run-timeout", type=float, default=240.0)
    ap.add_argument("--where", default="")
    ap.add_argument("--json", default=None)
    ap.add_argument("--md", default=None)
    a = ap.parse_args(argv)
    work = Path(a.work)
    work.mkdir(parents=True, exist_ok=True)
    clip = work / "script_en.wav"
    ends = script_clip(clip, a.kokoro_python, a.kokoro_model)
    runs = []
    for n in range(1, a.runs + 1):
        r = run_one(clip, ends, work, n, a)
        runs.append(r)
        print(f"run {n}: pass={r['pass']} laptop={r['laptop']} back_to_back={r['back_to_back']} "
              f"none_lost={r['none_lost']} early={r['early']} first_start={r['first_start_s']}s "
              f"third_end={r['third_end_s']}s{' error=' + r['error'] if r.get('error') else ''}", flush=True)
        for ln in r["lines"]:
            print(f"    {ln['at_s']}s  {ln['source']}  ->  {ln['text']}", flush=True)
    md = markdown(runs, ends, a.where)
    print(f"tally: {sum(r['pass'] for r in runs)} of {len(runs)} runs pass", flush=True)
    if a.md:
        Path(a.md).write_text(md, encoding="utf-8")
    if a.json:
        Path(a.json).write_text(json.dumps({"ends": ends, "runs": runs}, ensure_ascii=False, indent=1),
                                encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
