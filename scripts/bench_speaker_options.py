#!/usr/bin/env python3
"""Speaker-recognition option survey (#2234 child 1): CPU cost + label accuracy per embedding model.

Usage: python scripts/bench_speaker_options.py --tts-dir DIR --model A.onnx [--model B.onnx ...]
           [--sids 0,50] [--threads 1] [--cache DIR] [--json out.json] [--gate]
  --tts-dir: a sherpa-onnx multi-speaker VITS/piper model folder (e.g. vits-vctk, CC-BY-4.0 VCTK voices, public,
  GitHub release `tts-models`). Each --sids voice reads the fixed English sentences below in a turn-taking order, so
  the clips are synthetic and public: no private audio is used or stored (#2234).
Per model it prints the per-sentence embedding time (p50 / p95 ms, real-time factor) at --threads and the label
accuracy of the shipped SpeakerClusterer defaults plus the best (threshold, short, merge) grid point (#1256 sweep).
--gate adds one `default-on gate: PASS|FAIL` line per model against the docs/speaker-recognition.md numbers (#2240).
It is a report, never an exit code: a timing limit only becomes a check after 10 baseline runs (rules section 20).
"""
from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))  # the tinglongwu package, as eval_diarization.py does

from eval_diarization import SR, embed_rows, replay, sweep  # noqa: E402

SENTENCES = (
    "Good morning, can everyone hear me clearly?",
    "Yes.",
    "Let's start with the budget for the next quarter, because the numbers changed again last week.",
    "I sent the updated sheet on Friday afternoon.",
    "Okay, thanks.",
    "The hardware order is late, so the test lab will not be ready before the end of the month.",
    "Can we move the review to Thursday?",
    "Thursday works for me, but only after two o'clock.",
    "Then let's say three, and I will send a new invitation to the whole team.",
    "One more thing about the customer visit next Tuesday.",
    "They asked for a short demo of the translation feature in a real meeting room.",
    "Sure, I can prepare that.",
    "Please bring the small microphone, the big one picks up the air conditioning.",
    "Got it.",
    "Anything else before we close?",
    "No, that's all from my side, thank you everyone.",
)


def turn_plan(n_speakers: int, n_sentences: int = len(SENTENCES)) -> list[int]:
    """Speaker index per sentence: runs of 1-2 lines per speaker, like a meeting, deterministic."""
    if n_speakers < 1:
        raise ValueError("need at least one speaker")
    return [(i + i // 3) % n_speakers for i in range(n_sentences)]


def timed(embed, clock=time.perf_counter):
    """Wrap embed(seg) -> vector; returns (wrapped, log) where log collects (seconds_of_audio, seconds_spent)."""
    log: list[tuple[float, float]] = []

    def run(seg):
        t0 = clock()
        out = embed(seg)
        log.append((len(seg) / SR, clock() - t0))
        return out

    return run, log


def cost(log) -> dict:
    """p50 / p95 per-sentence ms and real-time factor (compute seconds per audio second) from a timed() log."""
    if not log:
        return {"p50_ms": 0.0, "p95_ms": 0.0, "rtf": 0.0, "n": 0}
    ms = sorted(dt * 1000.0 for _, dt in log)
    p95 = ms[min(len(ms) - 1, round(0.95 * (len(ms) - 1)))]
    audio = sum(a for a, _ in log)
    return {"p50_ms": round(statistics.median(ms), 1), "p95_ms": round(p95, 1),
            "rtf": round(sum(dt for _, dt in log) / audio, 4) if audio else 0.0, "n": len(log)}


def score(name: str, embed, items) -> dict:
    """Embed the scored sentences once, then replay them through the shipped clusterer and the #1256 grid."""
    from tinglongwu.speakers import SpeakerClusterer

    run, log = timed(embed)
    rows = embed_rows(items, run)
    default = replay(rows, SpeakerClusterer())
    best = sweep(rows)[0] if rows else {"accuracy": 0.0, "labels": 0}
    return {"model": name, **cost(log), "acc_default": default["accuracy"], "labels_default": default["labels"],
            "acc_best": best["accuracy"], "labels_best": best["labels"],
            "best": [best.get("threshold"), best.get("short_threshold"), best.get("merge_threshold")],
            "speakers": default["speakers"]}


def synth(tts_dir: Path, sids: list[int], cache: Path | None):
    """[(speaker label, float32 mono 16 kHz)] for the turn plan; clips cached as .npy under cache."""
    import numpy as np

    plan = turn_plan(len(sids))
    tts = None
    out = []
    for i, (text, k) in enumerate(zip(SENTENCES, plan)):
        f = cache / f"sid{sids[k]}_{i:02d}.npy" if cache else None
        if f is not None and f.exists():
            seg = np.load(f)
        else:
            if tts is None:
                import sherpa_onnx

                onnx = sorted(tts_dir.glob("*.onnx"), key=lambda p: ("int8" in p.name, p.name))[0]
                lex = tts_dir / "lexicon.txt"  # sherpa-onnx 2.x VITS needs a lexicon (no espeak frontend)
                vits = sherpa_onnx.OfflineTtsVitsModelConfig(model=str(onnx), tokens=str(tts_dir / "tokens.txt"),
                                                             lexicon=str(lex) if lex.exists() else "",
                                                             data_dir=str(tts_dir / "espeak-ng-data"))
                tts = sherpa_onnx.OfflineTts(sherpa_onnx.OfflineTtsConfig(
                    model=sherpa_onnx.OfflineTtsModelConfig(vits=vits, num_threads=2)))
            a = tts.generate(text, sid=sids[k], speed=1.0)
            src = np.asarray(a.samples, dtype=np.float32)
            n = int(round(len(src) * SR / a.sample_rate))
            seg = np.interp(np.linspace(0, len(src) - 1, n), np.arange(len(src)), src).astype(np.float32)
            if f is not None:
                f.parent.mkdir(parents=True, exist_ok=True)
                np.save(f, seg)
        out.append((f"S{k + 1}", seg))
    return out


def sherpa_embed(model: Path, threads: int):
    import sherpa_onnx

    ex = sherpa_onnx.SpeakerEmbeddingExtractor(sherpa_onnx.SpeakerEmbeddingExtractorConfig(
        model=str(model), num_threads=threads, provider="cpu"))

    def embed(seg):
        s = ex.create_stream()
        s.accept_waveform(SR, seg)
        s.input_finished()
        return ex.compute(s)

    return embed


# docs/speaker-recognition.md "Choice" (#2234 child 1): what `speaker_id` must meet before it may become default-on.
GATE_MIN_ACCURACY = 85.0
GATE_MAX_LABEL_RATIO = 1.5
GATE_MAX_P50_MS = 50.0


def gate(r: dict) -> list[str]:
    """Reasons one score() result misses the default-on numbers; empty = meets them (on this set)."""
    miss = []
    if r["acc_default"] < GATE_MIN_ACCURACY:
        miss.append(f"accuracy {r['acc_default']} < {GATE_MIN_ACCURACY}")
    if r["speakers"] and r["labels_default"] > GATE_MAX_LABEL_RATIO * r["speakers"]:
        miss.append(f"labels {r['labels_default']} > {GATE_MAX_LABEL_RATIO}x {r['speakers']} speakers")
    if not r["speakers"]:
        miss.append("no scored sentences")
    if r["p50_ms"] > GATE_MAX_P50_MS:
        miss.append(f"embed p50 {r['p50_ms']} ms > {GATE_MAX_P50_MS}")
    return miss


def gate_line(r: dict) -> str:
    miss = gate(r)
    return f"{r['model']}: default-on gate: {'FAIL (' + '; '.join(miss) + ')' if miss else 'PASS'}"


def table(results) -> str:
    head = ("| model | MB | p50 ms | p95 ms | RTF | acc (shipped thresholds) | labels | best grid acc | labels |\n"
            "|---|---|---|---|---|---|---|---|---|")
    rows = [f"| {r['model']} | {r.get('mb', '')} | {r['p50_ms']} | {r['p95_ms']} | {r['rtf']} | {r['acc_default']} "
            f"| {r['labels_default']}/{r['speakers']} | {r['acc_best']} | {r['labels_best']}/{r['speakers']} |"
            for r in results]
    return "\n".join([head, *rows])


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--tts-dir", type=Path, required=True)
    ap.add_argument("--model", type=Path, action="append", required=True)
    ap.add_argument("--sids", default="0,10")
    ap.add_argument("--threads", type=int, default=1)
    ap.add_argument("--cache", type=Path)
    ap.add_argument("--json", type=Path)
    ap.add_argument("--gate", action="store_true", help="print the default-on gate verdict per model (report only)")
    a = ap.parse_args(argv)
    items = synth(a.tts_dir, [int(x) for x in a.sids.split(",")], a.cache)
    results = []
    for m in a.model:
        r = score(m.stem, sherpa_embed(m, a.threads), items)
        r["mb"] = round(m.stat().st_size / 1e6, 1)
        results.append(r)
    print(f"{len(items)} sentences, voices {a.sids}, threads={a.threads}")
    print(table(results))
    if a.gate:
        print()
        for r in results:
            print(gate_line(r))
    if a.json:
        a.json.write_text(json.dumps(results, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
