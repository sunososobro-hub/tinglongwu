#!/usr/bin/env python3
"""Speaker-label evaluation for --speakers (#219/#223).

Usage: python scripts/eval_diarization.py AUDIO_DIR LABELS.csv [--model-dir DIR] [--png out.png]
       python scripts/eval_diarization.py --transcript SESSION.jsonl   (#384: a --save file with speaker fixes)
  LABELS.csv: header-less or headed rows "file,speaker" (file relative to AUDIO_DIR). Rows are fed in
  CSV order, like a conversation, through the same SpeakerLabeler that `tlwu --speakers` uses.
Prints accuracy (x100, 2 decimals; clusters are mapped to true labels by the optimal 1:1 assignment) and the
p50 of per-sentence spk time in seconds, over sentences >= 1 s. Writes a PNG bar chart. No audio is stored in the repo.
"""
from __future__ import annotations

import argparse
import csv
import os
import statistics
import struct
import sys
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))  # run from anywhere: the tinglongwu package

MIN_SECONDS = 1.0
SR = 16000
TARGET_ACC, TARGET_P50 = 85.0, 0.05  # owner's acceptance numbers (#219), drawn as markers in the chart


def best_mapping_accuracy(true, pred) -> float:
    """Percent of items whose cluster, after the best 1:1 cluster->true-label assignment, equals the truth."""
    if not true:
        return 0.0
    import numpy as np
    from scipy.optimize import linear_sum_assignment

    ts, ps = sorted(set(true)), sorted(set(pred))
    m = np.zeros((len(ps), len(ts)), dtype=int)
    for t, p in zip(true, pred):
        m[ps.index(p), ts.index(t)] += 1
    r, c = linear_sum_assignment(-m)
    return 100.0 * m[r, c].sum() / len(true)


def label_errors(true, seen) -> dict:
    """#2408: both label errors over all lines of a session (the real speaker and the label shown, per line).
    Too many labels: labels, ratio = labels / real speakers, one_line = labels shown on a single line only.
    People mixed: mixed_share = % of lines whose label holds lines of two or more people (one stray line is enough),
    wrong_share = % of lines under a label that belongs mostly to somebody else, people_lost = real speakers who are
    not the main person of any label. A line without a label ("?") counts as a line only."""
    from collections import Counter, defaultdict

    from tinglongwu.speakers import UNKNOWN

    by = defaultdict(Counter)
    for t, p in zip(true, seen):
        if p and p != UNKNOWN:
            by[p][t] += 1
    n, people = len(true), set(true)
    share = lambda k: round(100.0 * k / n, 2) if n else 0.0  # noqa: E731
    return {"lines": n, "speakers": len(people), "labels": len(by),
            "ratio": len(by) / len(people) if people else 0.0,
            "one_line": sum(1 for c in by.values() if sum(c.values()) == 1),
            "mixed_share": share(sum(sum(c.values()) for c in by.values() if len(c) > 1)),
            "wrong_share": share(sum(sum(c.values()) - max(c.values()) for c in by.values())),
            "people_lost": len(people - {c.most_common(1)[0][0] for c in by.values()})}


def evaluate(items, labeler, clock=None):
    """items: [(true_label, float32 mono 16 kHz seg)] in order. Returns dict(accuracy, p50_s, n, skipped, speakers,
    labels, labels_raw). #1256: labels = distinct labels a user sees at the end (a label merged into an older one by
    the clusterer counts as that one; accuracy is scored on these too); labels_raw = distinct labels ever handed out;
    speakers = distinct true speakers among the scored sentences."""
    true, pred, times, skipped = [], [], [], 0
    for lab, seg in items:
        if len(seg) / SR < MIN_SECONDS:
            skipped += 1
            continue
        name, dt = labeler.label(seg)
        true.append(lab)
        pred.append(name)
        times.append(dt)
    clusterer = getattr(labeler, "clusterer", None)
    seen = [clusterer.kept(p) if clusterer is not None else p for p in pred]
    from tinglongwu.speakers import UNKNOWN, split_guess

    # #2409: a "N?" line is shown as speaker N (marked), so it is scored as N, and N? is not one more label
    pred, seen = [split_guess(p)[0] for p in pred], [split_guess(p)[0] for p in seen]

    return {"accuracy": round(best_mapping_accuracy(true, seen), 2),
            "p50_s": round(statistics.median(times), 4) if times else 0.0,
            "n": len(true), "skipped": skipped, "speakers": len(set(true)),
            "labels": len({p for p in seen if p and p != UNKNOWN}),
            "labels_raw": len({p for p in pred if p and p != UNKNOWN})}


def embed_rows(items, embed, min_seconds: float = MIN_SECONDS):
    """#1256: [(true_label, seconds, embedding list)] for the scored sentences (>= min_seconds), in conversation order,
    so clusterer settings can be replayed (sweep) without the model."""
    rows = []
    for lab, seg in items:
        secs = len(seg) / SR
        if secs >= min_seconds:
            rows.append((lab, secs, [float(x) for x in embed(seg)]))
    return rows


def replay(rows, clusterer) -> dict:
    """#1256: feed embedding rows through one SpeakerClusterer; labels / ratio / accuracy as evaluate() scores them."""
    from tinglongwu.speakers import UNKNOWN

    true, pred = [], []
    for lab, secs, emb in rows:
        true.append(lab)
        pred.append(clusterer.assign(emb, secs))
    seen = [clusterer.kept(p) for p in pred]
    r = {"accuracy": round(best_mapping_accuracy(true, seen), 2), "speakers": len(set(true)),
         "labels": len({p for p in seen if p and p != UNKNOWN})}
    r["ratio"] = label_ratio(r)  # unrounded: the sweep cap must agree with the audio gate; rounded only when printed
    return r


SWEEP_STEPS = (0.4, 0.45, 0.5, 0.55, 0.6, 0.65, 0.7, 0.75, 0.8)


def sweep(rows, steps=SWEEP_STEPS, max_ratio: float = 1.5) -> list[dict]:
    """#1256: replay rows for every (threshold, short_threshold <= threshold, merge_threshold) on the grid. Sorted best
    first: ratio <= max_ratio, then accuracy, then fewer labels."""
    from tinglongwu.speakers import SpeakerClusterer

    out = []
    for t in steps:
        for s in (x for x in steps if x <= t):
            for m in steps:
                r = replay(rows, SpeakerClusterer(threshold=t, short_threshold=s, merge_threshold=m))
                out.append({"threshold": t, "short_threshold": s, "merge_threshold": m, **r})
    out.sort(key=lambda r: (not r["labels"] or r["ratio"] > max_ratio, -r["accuracy"], r["labels"], -r["threshold"]))
    return out


def format_sweep(rows, results, top: int = 15, max_ratio: float = 1.5) -> str:
    """The shipped defaults' row, then the best `top` grid rows."""
    from tinglongwu.speakers import SpeakerClusterer

    cur = SpeakerClusterer()
    d = replay(rows, SpeakerClusterer())
    head = "threshold short merge | labels ratio accuracy"
    lines = [f"sweep over {len(rows)} sentences (#1256)", head,
             f"{cur.threshold:.2f} {cur.short_threshold:.2f} {cur.merge_threshold:.2f} | {d['labels']} {d['ratio']:.2f} "
             f"{d['accuracy']:.2f}  (shipped defaults)"]
    row = lambda r: (f"{r['threshold']:.2f} {r['short_threshold']:.2f} {r['merge_threshold']:.2f} | {r['labels']} "  # noqa: E731
                     f"{r['ratio']:.2f} {r['accuracy']:.2f}")
    if not any(r["labels"] and r["ratio"] <= max_ratio for r in results):
        lines.append(f"no setting on the grid gives 1..{max_ratio:g}x labels per speaker")
    lines += [row(r) for r in results[:top]]
    lines.append("best per merge_threshold (where merging stops helping):")
    for m in sorted({r["merge_threshold"] for r in results}):
        lines.append(row(next(r for r in results if r["merge_threshold"] == m)))  # results are sorted best first
    return "\n".join(lines)


def save_rows(path, rows) -> None:
    import numpy as np

    with open(path, "wb") as f:  # a file object: numpy would append .npz to a bare path the CLI then reports wrongly
        np.savez_compressed(f, labels=np.array([r[0] for r in rows]), seconds=np.array([r[1] for r in rows]),
                            embeddings=np.array([r[2] for r in rows], dtype=np.float64))  # float64: replays decide alike


def load_rows(path):
    import numpy as np

    z = np.load(path)
    return [(str(lab), float(secs), [float(x) for x in emb])
            for lab, secs, emb in zip(z["labels"], z["seconds"], z["embeddings"])]


# (new_seconds, fold_threshold) of the late labelling table (#2409); (0, None) = what ships today
LATE_GRID = ((0.0, None), *((n, f) for n in (4.0, 5.0) for f in (None, 0.6)))


def late_replay(rows, clusterer) -> tuple[list[str], list[str]]:
    """#2409: (each line's label when first shown, its label after late labelling); merges applied to both."""
    first, now = [], [None] * len(rows)
    for i, (_who, secs, emb) in enumerate(rows):
        got = clusterer.assign(emb, secs, on_late=lambda lab, i=i: now.__setitem__(i, lab))
        first.append(got)
        now[i] = now[i] or got
    return [clusterer.kept(x) for x in first], [clusterer.kept(x) for x in now]


def late_scores(rows, clusterer) -> dict:
    """#2409: one session's numbers as first shown and after late labelling. A "N?" line counts as speaker N for
    right %, and as no label for labels per speaker and mixing (as on the #2408 sessions)."""
    from tinglongwu.speakers import UNKNOWN, split_guess

    true = [r[0] for r in rows]
    first, after = late_replay(rows, clusterer)
    base = lambda labels: [split_guess(x)[0] for x in labels]  # noqa: E731
    solid = lambda labels: [UNKNOWN if split_guess(x)[1] else x for x in labels]  # noqa: E731
    errors = label_errors(true, solid(after))
    share = lambda n: 100.0 * n / len(rows) if rows else 0.0  # noqa: E731
    return {"right_first": best_mapping_accuracy(true, base(first)),
            "right": best_mapping_accuracy(true, base(after)), "ratio": errors["ratio"],
            "mixed_first": label_errors(true, solid(first))["mixed_share"], "mixed": errors["mixed_share"],
            "wrong": label_errors(true, base(after))["wrong_share"],
            "mixed_incl": label_errors(true, base(after))["mixed_share"],  # if "N?" counted as N for mixing too
            "guess": share(sum(1 for x in after if split_guess(x)[1])),
            "unknown": share(sum(1 for x in after if x == UNKNOWN))}


def late_table(groups: dict, grid=LATE_GRID) -> list[str]:
    """#2409: groups {name: {column: [rows of one session, ...]}}. One line per setting and name; the values of the
    columns (numbers of speakers) are joined with "/", each the mean over its sessions."""
    from tinglongwu.speakers import SpeakerClusterer

    keys = (("right_first", 1), ("right", 1), ("ratio", 2), ("mixed_first", 1), ("mixed", 1), ("wrong", 1), ("mixed_incl", 1),
            ("guess", 1), ("unknown", 1))
    out = ["new fold confirm set | " + " | ".join(k for k, _d in keys)]
    for new, fold in grid:
        for confirm in (2.0,) if new else (0.0,):  # 2.0 = a guess is only ever replaced by a better guess
            make = lambda: SpeakerClusterer(new_seconds=new, fold_threshold=fold, reguess=bool(new),  # noqa: E731
                                            confirm=confirm)
            for name, columns in groups.items():
                got = [[late_scores(rows, make()) for rows in sessions] for sessions in columns.values()]
                out.append(f"{new:g} {fold or 'off'} {confirm:g} {name} | " + " | ".join(
                    "/".join(f"{sum(r[k] for r in rs) / len(rs):.{d}f}" for rs in got) for k, d in keys))
    return out


def annotate(title: str, lines: list[str]) -> None:
    """GitHub annotations (readable over the API); the API cuts a long one at about 4 KB."""
    for i in range(0, len(lines), 30):
        part = "%0A".join(x.replace("%", "%25") for x in lines[i:i + 30])
        print(f"::notice title={title} {i // 30 + 1}::{part}", file=sys.stderr)


def format_report(r: dict) -> str:
    out = (f"sentences >= {MIN_SECONDS:g}s: {r['n']} (skipped shorter: {r['skipped']})\n"
           f"accuracy x100: {r['accuracy']:.2f}  (target >= {TARGET_ACC:.2f})\n"
           f"spk p50 s: {r['p50_s']:.4f}  (target <= {TARGET_P50:.2f})")
    if "labels" in r:
        out += (f"\nspeakers: {r['speakers']}  labels: {r['labels']} (handed out before merges: {r['labels_raw']})  "
                f"ratio: {label_ratio(r):.2f}")
    return out


def label_ratio(r: dict) -> float:
    """#1256: labels a user sees per real speaker (0 when no speaker was scored)."""
    return r["labels"] / r["speakers"] if r.get("speakers") else 0.0


def write_png(path, r: dict) -> None:
    """Two horizontal bars (accuracy %, p50 as % of its target) on a 400x120 canvas; pure python, no plotting lib."""
    w, h = 400, 120
    px = [[(255, 255, 255)] * w for _ in range(h)]

    def rect(x0, y0, x1, y1, col):
        for y in range(y0, y1):
            for x in range(x0, x1):
                px[y][x] = col

    acc = max(0.0, min(100.0, r["accuracy"]))
    p50 = max(0.0, min(200.0, 100.0 * r["p50_s"] / TARGET_P50)) / 2  # 100 % of target sits at half width
    for y0, frac, ok, mark in ((15, acc / 100, r["accuracy"] >= TARGET_ACC, TARGET_ACC / 100),
                               (65, p50 / 100, r["p50_s"] <= TARGET_P50, 0.5)):
        rect(10, y0, 10 + int(380 * frac), y0 + 30, (60, 160, 80) if ok else (200, 70, 60))
        mx = 10 + int(380 * mark)
        rect(mx, y0 - 5, mx + 2, y0 + 35, (0, 0, 0))
    raw = b"".join(b"\x00" + bytes(c for p in row for c in p) for row in px)

    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)

    Path(path).write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
                           + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


def score_transcript(path) -> dict:
    """#384: accuracy of the auto speaker labels in a --save JSONL against the user's corrections in it.

    Result lines carry "speaker" (auto label); "fix" lines are replayed in order through SpeakerBook (rename /
    relabel / merge; a relabel index counts result lines from 0). Lines without an auto label are not scored."""
    import json

    from tinglongwu.speakers import SpeakerBook

    book = SpeakerBook()
    with open(path, encoding="utf-8") as f:
        for line in f:
            if not line.strip():
                continue
            rec = json.loads(line)
            if "fix" in rec:
                book.apply(rec["fix"])
            elif "src" in rec:
                book.add(rec.get("speaker"))
    pairs = [(book.corrected(i), auto) for i, (auto, _fixed) in enumerate(book.lines) if auto]
    return {"accuracy": round(best_mapping_accuracy([t for t, _ in pairs], [p for _, p in pairs]), 2),
            "n": len(pairs), "corrected": sum(1 for t, p in pairs if t != p)}


def load_items(audio_dir, labels_csv):
    import numpy as np
    import soundfile as sf

    items = []
    with open(labels_csv, newline="", encoding="utf-8") as f:
        for row in csv.reader(f):
            if len(row) < 2 or row[0].strip().lower() == "file":
                continue
            data, sr = sf.read(str(Path(audio_dir) / row[0].strip()), dtype="float32", always_2d=True)
            seg = data.mean(axis=1)
            if sr != SR:
                from scipy.signal import resample_poly
                from math import gcd

                g = gcd(sr, SR)
                seg = resample_poly(seg, SR // g, sr // g).astype(np.float32)
            items.append((row[1].strip(), seg))
    return items


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("audio_dir", nargs="?")
    ap.add_argument("labels_csv", nargs="?")
    ap.add_argument("--transcript", help="score a --save JSONL with speaker corrections instead (#384)")
    ap.add_argument("--model-dir", default="models", help="models dir holding speaker/ (tlwu-setup --speaker-model)")
    ap.add_argument("--png", default="diarization_eval.png")
    ap.add_argument("--max-label-ratio", type=float, default=0.0,
                    help="#1256, audio mode only: exit 1 when labels / real speakers is above this, or when no "
                         "label was produced (0 = report only)")
    ap.add_argument("--dump-embeddings", metavar="NPZ",
                    help="#1256, audio mode: save the scored sentences' labels, seconds and embeddings (no audio)")
    ap.add_argument("--sweep", action="store_true",
                    help="#1256, audio mode: also replay the embeddings over a clusterer threshold grid and print it")
    ap.add_argument("--sweep-from", metavar="NPZ", help="#1256: print the threshold grid for a --dump-embeddings file "
                    "(no model needed)")
    ap.add_argument("--min-speakers", type=int, default=0,
                    help="#1256, with --max-label-ratio: also fail when fewer real speakers were scored")
    a = ap.parse_args(argv)
    import math

    if not math.isfinite(a.max_label_ratio) or a.max_label_ratio < 0:
        ap.error("--max-label-ratio must be a finite number >= 0")
    if a.transcript and a.sweep_from:
        ap.error("--sweep-from and --transcript are separate modes")
    if a.transcript and a.max_label_ratio:
        ap.error("--max-label-ratio applies to AUDIO_DIR mode, not --transcript")
    if a.sweep_from:
        rows = load_rows(a.sweep_from)
        print(format_sweep(rows, sweep(rows, max_ratio=a.max_label_ratio or 1.5), max_ratio=a.max_label_ratio or 1.5))
        return 0
    if a.transcript:
        r = score_transcript(a.transcript)
        print(f"lines with a speaker: {r['n']} (corrected by the user: {r['corrected']})\n"
              f"accuracy x100: {r['accuracy']:.2f}  (target >= {TARGET_ACC:.2f})")
        return 0
    if not (a.audio_dir and a.labels_csv):
        ap.error("AUDIO_DIR and LABELS.csv are required without --transcript")
    from tinglongwu.speaker_embed import make_labeler

    items = load_items(a.audio_dir, a.labels_csv)
    labeler = make_labeler(a.model_dir)
    r = evaluate(items, labeler)
    print(format_report(r))
    write_png(a.png, r)
    print(f"chart: {a.png}")
    if a.dump_embeddings or a.sweep:
        rows = embed_rows(items, labeler.embed)
        if a.dump_embeddings:
            save_rows(a.dump_embeddings, rows)
            print(f"embeddings: {a.dump_embeddings}")
        if a.sweep:
            table = late_table({"clip": {len({x[0] for x in rows}): [rows]}})
            print("late labelling (#2409)")
            print("\n".join(table))
            if os.environ.get("GITHUB_ACTIONS"):
                annotate("late labelling clip", table)
            print(format_sweep(rows, sweep(rows, max_ratio=a.max_label_ratio or 1.5), max_ratio=a.max_label_ratio or 1.5))
    if a.max_label_ratio:
        why = None
        if r["speakers"] < max(1, a.min_speakers):
            why = f"only {r['speakers']} speakers scored, need {max(1, a.min_speakers)}"
        elif not r["labels"]:
            why = "no speaker label produced"
        elif label_ratio(r) > a.max_label_ratio:
            why = f"{label_ratio(r):.2f}x > {a.max_label_ratio:g}x"
        if why:
            print(f"FAIL: {r['labels']} labels for {r['speakers']} speakers ({why}, #1256)")
            return 1
        print(f"PASS: {r['labels']} labels for {r['speakers']} speakers ({label_ratio(r):.2f}x <= "
              f"{a.max_label_ratio:g}x, #1256)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
