#!/usr/bin/env python3
"""#2413: does a low saved confidence mean a worse line? WER by confidence on FLEURS ru_ru test (CC-BY 4.0, real
readers), one recording = one line, through the product's recognizers and tinglongwu.confidence. Report only.

  python scripts/bench/fetch_data.py --out DATA --fleurs ru_ru
  python scripts/bench/ru_confidence_bench.py run --engine fw-small --data DATA --n 400 --models-dir M --out fw-small.json
  python scripts/bench/ru_confidence_bench.py table fw-small.json wcpp-small.json gigaam.json

Engines: fw-small (faster-whisper small, CPU int8, live settings); wcpp-small (the Vulkan pack's whisper.cpp library:
--whisper-lib, built with --cpu on a runner without a GPU; the score comes from the same C code); gigaam (--gigaam-dir).
"""
from __future__ import annotations

import argparse
import json
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for _p in ("scripts", "src/core", "src/flow", "src/ui", "src/system", "eval"):
    sys.path.insert(0, str(ROOT / _p))

ENGINES = ("fw-small", "wcpp-small", "gigaam")
LOW = 0.2  # the acceptance: the lowest 20% of lines by confidence against the rest
BOOTSTRAP = 2000


def line_row(ref: str, hyp: str, conf: float | None) -> dict:
    import wer

    r, h = ((wer.tokenize(t.replace("ё", "е").replace("Ё", "Е"), "ru")) for t in (ref, hyp))
    return {"errors": wer.edit_distance(r, h), "words": len(r), "conf": conf}


def rate(rows) -> float:
    return sum(r["errors"] for r in rows) / max(1, sum(r["words"] for r in rows))


def split_low(rows: list[dict], low: float = LOW) -> tuple[list[dict], list[dict]]:
    """(lowest `low` share by confidence, the rest); rows without a confidence are in neither."""
    known = sorted((r for r in rows if r["conf"] is not None), key=lambda r: r["conf"])
    k = round(len(known) * low)
    return known[:k], known[k:]


def gap_ci(rows: list[dict], n: int = BOOTSTRAP, seed: int = 0) -> tuple[float, float]:
    """95% bootstrap interval (over lines) of WER(lowest 20%) - WER(rest)."""
    rng, gaps = random.Random(seed), []
    for _ in range(n):
        lo, hi = split_low(rng.choices(rows, k=len(rows)))
        gaps.append(rate(lo) - rate(hi))
    gaps.sort()
    return gaps[int(0.025 * n)], gaps[int(0.975 * n) - 1]


def table(runs: list[dict]) -> str:
    out = ["| Recognizer | Lines (no score) | WER all | WER lowest 20% | WER rest | Ratio | Gap, 95% interval | "
           "WER by fifth, lowest to highest confidence | Confidence at the 20% cut |", "|---|---|---|---|---|---|---|---|---|"]
    for run in runs:
        rows = run["rows"]
        lo, hi = split_low(rows)
        known = lo + hi
        a, b = gap_ci(known)
        fifths = [known[len(known) * i // 5:len(known) * (i + 1) // 5] for i in range(5)]
        out.append(f"| {run['recognizer']} | {len(rows)} ({len(rows) - len(known)}) | {rate(rows):.1%} | {rate(lo):.1%} | "
                   f"{rate(hi):.1%} | {rate(lo) / max(rate(hi), 1e-9):.1f}x | {a * 100:+.1f} to {b * 100:+.1f} points | "
                   f"{' / '.join(f'{rate(f):.1%}' for f in fifths)} | {hi[0]['conf']:.3f} |")
    return "\n".join(out)


def make(a):
    if a.engine == "gigaam":
        from tinglongwu.asr_gigaam import GigaAMRecognizer
        from tlwu_eval.gigaam import check_dir

        check_dir(a.gigaam_dir)
        return GigaAMRecognizer(a.gigaam_dir, model_dir="")
    if a.engine == "wcpp-small":
        from tinglongwu.asr_vulkan import MODEL_DIR, WhisperCppBackend, WhisperCppVulkanRecognizer

        model = Path(a.models_dir) / MODEL_DIR / "ggml-small.bin"
        return WhisperCppVulkanRecognizer(Path(a.models_dir), "small", "ru", pack_dir=Path(a.whisper_lib).parent,
                                          backend_loader=lambda *_a: WhisperCppBackend(a.whisper_lib, model, use_gpu=False))
    from tinglongwu.asr import FasterWhisperRecognizer

    return FasterWhisperRecognizer(Path(a.models_dir), "small", "ru", "cpu", live=True)


def cmd_run(a) -> int:
    import soundfile as sf
    from tinglongwu.confidence import score_of

    d = Path(a.data) / "fleurs_ru"
    wavs = {p.name: p for p in (d / "audio").rglob("*.wav")}
    clips = [c.split("\t") for c in (d / "test.tsv").read_text("utf-8").splitlines()][:a.n]
    asr, rows = make(a), []
    for c in clips:
        audio, sr = sf.read(str(wavs[c[1]]), dtype="float32")
        assert sr == 16000, sr
        if hasattr(asr, "_last"):
            asr._last = ""  # FLEURS lines are unrelated: no previous-line prompt
        t = asr.transcribe(audio)
        rows.append(line_row(c[2], t.text if t else "", score_of(t, asr).confidence if t else None))
        if len(rows) % 50 == 0:
            print(f"{a.engine}: {len(rows)} of {len(clips)}", flush=True)
    Path(a.out).write_text(json.dumps({"recognizer": asr.asr_name, "rows": rows}), "utf-8")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--engine", choices=ENGINES, required=True)
    r.add_argument("--data", required=True)
    r.add_argument("--n", type=int, default=400)
    r.add_argument("--models-dir", default="")
    r.add_argument("--whisper-lib", default="")
    r.add_argument("--gigaam-dir", default="")
    r.add_argument("--out", required=True)
    t = sub.add_parser("table")
    t.add_argument("runs", nargs="+")
    a = ap.parse_args(argv)
    if a.cmd == "run":
        return cmd_run(a)
    print(table([json.loads(Path(p).read_text("utf-8")) for p in a.runs]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
