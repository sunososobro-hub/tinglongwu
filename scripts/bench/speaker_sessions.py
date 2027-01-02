#!/usr/bin/env python3
"""Long public meetings with 6-10 speakers for the speaker labels (#2408). Report only: it never fails on a number.

scripts/bench/diarization_clip.py (#1256) feeds ready-cut clean pieces, so it cannot show what a long session does.
This lays LibriSpeech test-clean readers (CC-BY 4.0, real speaker ids) out on one audio timeline, cuts it with the
listen Segmenter (Silero VAD, the live meeting defaults of cli.listen_segmenter) and labels every line. The padding of
the Segmenter counts as line length, so most interjections pass the 1 s minimum and get an embedding, like in the app.
A line belongs to the person who speaks most in it.

Conditions, each alone, then together ("all"), then together with quick turn changes ("all+quick"):
  plain     full sentences, 1-2 s between turns, so a line holds one person
  short     + half of the turns are short replies (1-2 s) or interjections (0.4-0.9 s)
  pauses    + a 30-60 s pause after every 12th turn
  channel   + a speaker's level, bandwidth or noise changes during the session
  quick     0.2-1 s between turns: the Segmenter often puts two people on one line
Seeds are fixed: the same archive gives the same sessions.

    python scripts/bench/speaker_sessions.py --fetch readers                   # download only (CI)
    python scripts/bench/speaker_sessions.py --readers readers --model-dir M --npz lines.npz  # build, embed, report
    python scripts/bench/speaker_sessions.py --from-npz lines.npz              # score the clustering again, no audio

The npz holds speaker id, seconds and embedding per line (no audio), so a clustering change is measured in seconds on
exactly the same lines (#2409, #2410).
"""
from __future__ import annotations

import argparse
import collections
import math
import os
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for p in (ROOT, ROOT / "scripts", ROOT / "scripts" / "bench"):
    sys.path.insert(0, str(p))

SR = 16000
CONDITIONS = {"plain": (), "short": ("short",), "pauses": ("pauses",), "channel": ("channel",),
              "quick": ("quick",), "all": ("short", "pauses", "channel"),
              "all+quick": ("short", "pauses", "channel", "quick")}
SIZES, SEEDS = (6, 8, 10), (1, 2, 3)
ONE_CAUSE_SIZES = (8,)  # the single conditions explain "all"; one size keeps the CI job at about half of --full
TURNS_MAIN, TURNS_OTHER = 24, 8  # half of the people hold most of the meeting
LONG_PAUSE_EVERY, LONG_PAUSE = 12, (30.0, 60.0)
FLOOR = 10 ** (-65 / 20)  # room noise under everything, so a pause is not digital silence
# (gain dB, band Hz or None, SNR dB or None): headset, far from the microphone, phone line, cheap microphone, noisy room
CHANNELS = ((0, None, None), (-15, None, 20), (-6, (300, 3400), None), (-3, (100, 4000), 20), (-6, None, 10))
CHANGE_AFTER_PAUSE, CHANGE_ANY_TURN = 0.5, 0.1  # chance that a speaker's channel is drawn again


def turn_order(speakers, rng: random.Random) -> list:
    """Every speaker's turns in random order, the same one twice in a row only when nobody else has turns left."""
    speakers = sorted(speakers)
    rng.shuffle(speakers)
    left = {s: TURNS_MAIN if i < (len(speakers) + 1) // 2 else TURNS_OTHER for i, s in enumerate(speakers)}
    out = []
    while any(left.values()):
        pool = [s for s in speakers if left[s] and (not out or s != out[-1])] or [s for s in speakers if left[s]]
        s = rng.choices(pool, [left[x] for x in pool])[0]
        left[s] -= 1
        out.append(s)
    return out


def through_channel(x, channel, noise):
    """Speech `x` through (gain dB, band, SNR dB); noise: numpy Generator."""
    import numpy as np

    gain, band, snr = channel
    if band:
        from scipy.signal import butter, sosfilt

        x = sosfilt(butter(4, band, "bandpass", fs=SR, output="sos"), x)
    if snr is not None:
        x = x + noise.normal(0, np.sqrt(np.mean(np.square(x)) + 1e-12) * 10 ** (-snr / 20), len(x))
    return (x * 10 ** (gain / 20)).astype(np.float32)


def trim(x, rel: float = 0.05):
    """Drop the quiet start of a reading, so a short reply holds speech and not the silence before it."""
    import numpy as np

    loud = np.flatnonzero(np.abs(x) > rel * np.max(np.abs(x), initial=0.0))
    return x[max(0, loud[0] - SR // 20):] if len(loud) else x


def session(utts: dict, parts, seed: int):
    """utts {speaker: [audio, ...]} -> (float32 mono session, [(speaker, start sample, end sample)])."""
    import numpy as np

    rng, noise = random.Random(seed), np.random.default_rng(seed)
    nxt, chan = collections.Counter(), {s: CHANNELS[0] for s in utts}
    chunks, turns, pos = [], [], 0
    for n, s in enumerate(turn_order(utts, rng), 1):
        x = trim(utts[s][nxt[s] % len(utts[s])])
        nxt[s] += 1
        kind = rng.random() if "short" in parts else 1.0
        if kind < 0.5:
            x = x[:int(SR * (rng.uniform(0.4, 0.9) if kind < 0.25 else rng.uniform(1.0, 2.0)))]
        if "channel" in parts:
            if rng.random() < CHANGE_ANY_TURN:
                chan[s] = rng.choice(CHANNELS)
            x = through_channel(x, chan[s], noise)
        gap = rng.uniform(*((0.2, 1.0) if "quick" in parts else (1.0, 2.0)))
        if n % LONG_PAUSE_EVERY == 0:  # people come back on another device also when the pause itself is not simulated
            if "pauses" in parts:
                gap = rng.uniform(*LONG_PAUSE)
            for who in sorted(chan) if "channel" in parts else ():
                if rng.random() < CHANGE_AFTER_PAUSE:
                    chan[who] = rng.choice(CHANNELS)
        turns.append((s, pos, pos + len(x)))
        chunks += [x, np.zeros(int(gap * SR), np.float32)]
        pos += len(x) + len(chunks[-1])
    audio = np.concatenate(chunks)
    return audio + noise.normal(0, FLOOR, len(audio)).astype(np.float32), turns


def cut_lines(audio, turns, segmenter=None) -> list[tuple[str | None, float, object, int]]:
    """[(person who speaks most, seconds, audio, people with >= 0.3 s in it)] as the listen Segmenter cuts it."""
    from tinglongwu.segment import Segmenter

    seg = segmenter or Segmenter(8.0, step=0.25, vad_pad=0.1)  # cli.listen_segmenter: live, preset meeting
    block, read, out = SR // 4, 0, []

    def feed():
        nonlocal read
        for i in range(0, len(audio), block):
            read = min(len(audio), i + block)
            yield audio[i:i + block]
    for x in seg.segments(feed()):
        end = read - seg.last_trail
        talk = collections.Counter()
        for s, b, e in turns:
            if b < end and e > end - len(x):
                talk[s] += (min(e, end) - max(b, end - len(x))) / SR
        who = talk.most_common(1)[0][0] if talk else None
        out.append((who, len(x) / SR, x, sum(1 for v in talk.values() if v >= 0.3)))
    return out


def embed_lines(lines, embed, min_seconds: float = 1.0):
    """-> eval_diarization rows [(speaker, seconds, embedding)]; [0.0] for a line too short to embed. Lines without
    any speech are left out (the app drops them after recognition)."""
    return [(who, secs, [float(v) for v in embed(x)] if secs >= min_seconds else [0.0])
            for who, secs, x, _n in lines if who is not None]


def label_lines(rows, clusterer) -> list[str]:
    """The label each line shows at the end of the session (merges resolved)."""
    got = [clusterer.assign(emb, secs) for _s, secs, emb in rows]
    return [clusterer.kept(g) for g in got]


def guess_stats(rows, clusterer) -> dict:
    """#2409: the "N?" lines of one session as counts. right: the guessed label belongs mostly to that person at the
    end. late: a guessed line that a later state of a cluster matches at the level it first missed (a simulation of
    labelling earlier lines afterwards; the app does not do this), late_right of them correct. near / near_right: the
    guesses whose cosine to the guessed cluster was at least 0.25."""
    from eval_diarization import label_errors
    from tinglongwu.speakers import cosine, split_guess

    got, pending, late, near = [], [], {}, set()
    for i, (_who, secs, emb) in enumerate(rows):
        got.append(clusterer.assign(emb, secs))
        base, mark = split_guess(got[-1])
        live = [(k, c) for k, c in enumerate(clusterer._sums) if c is not None]
        for j, e, need in list(pending):
            sim, k = max((cosine(e, c), k) for k, c in live)
            if sim >= need:
                late[j] = clusterer._label(k)
                pending.remove((j, e, need))
        if mark and secs >= clusterer.min_seconds:
            pending.append((i, emb, clusterer.short_threshold if secs < clusterer.short_seconds
                            else clusterer.threshold))
            if cosine(emb, clusterer._sums[int(base[len("說話者"):]) - 1]) >= 0.25:
                near.add(i)
    end = [split_guess(clusterer.kept(g)) for g in got]
    own = collections.defaultdict(collections.Counter)
    for (who, *_), (lab, mark) in zip(rows, end):
        if not mark and lab != "?":
            own[lab][who] += 1
    main = {lab: c.most_common(1)[0][0] for lab, c in own.items()}
    right = [i for i, (lab, mark) in enumerate(end) if mark and main.get(lab) == rows[i][0]]
    return {"guess": sum(1 for _l, m in end if m), "guess_right": len(right), "near": len(near),
            "near_right": len(near & set(right)), "late": len(late),
            "late_right": sum(1 for i, lab in late.items() if main.get(clusterer.kept(lab)) == rows[i][0]),
            "wrong_all": label_errors([w for w, *_ in rows], [lab for lab, _m in end])["wrong_share"]}


def score(rows, clusterer) -> dict:
    """What the user sees for one session: eval_diarization.label_errors plus the closeness of the one-line labels."""
    from eval_diarization import label_errors
    from tinglongwu.speakers import cosine, split_guess

    shown = label_lines(rows, clusterer)
    seen = ["?" if split_guess(x)[1] else x for x in shown]  # #2409: a guess is not a label
    r = label_errors([s for s, *_ in rows], seen)
    sums = {}
    for lab, (_s, secs, emb) in zip(seen, rows):
        if secs >= 1.0:
            n, c = sums.get(lab, (0, [0.0] * len(emb)))
            sums[lab] = (n + 1, [a + b for a, b in zip(c, emb)])
    main = [c for n, c in sums.values() if n >= 5]
    once = {lab for lab, n in collections.Counter(seen).items() if n == 1}
    r["unknown_share"] = round(100.0 * sum(1 for x in shown if x == "?") / len(shown), 2) if shown else 0.0
    r["guess_share"] = round(100.0 * sum(1 for x in shown if split_guess(x)[1]) / len(shown), 2) if shown else 0.0
    r["one_line_near_main"] = sum(1 for lab, (_s, secs, emb) in zip(seen, rows) if lab in once and secs >= 1.0
                                  and any(cosine(emb, c) >= 0.6 for c in main))
    return r


COLUMNS = (("ratio", "labels / speakers", "{:.2f}"), ("labels", "labels", "{:.1f}"),
           ("one_line", "one-line labels", "{:.1f}"), ("one_line_near_main", "of them near a main label", "{:.1f}"),
           ("mixed_share", "lines under a mixed label %", "{:.1f}"), ("wrong_share", "wrong-person lines %", "{:.1f}"),
           ("people_lost", "people without a label", "{:.1f}"),
           ("unknown_share", "lines shown as ? %", "{:.1f}"), ("guess_share", "lines shown as a guess N? %", "{:.1f}"))


def report(sessions: dict, make_clusterer) -> str:
    """Markdown table: mean over the seeds per condition and number of speakers, with the ratio's range."""
    groups = collections.defaultdict(list)
    for (cond, size, _seed), rows in sessions.items():
        groups[cond, size].append(score(rows, make_clusterer()))
    out = ["| condition | speakers | lines | " + " | ".join(t for _k, t, _f in COLUMNS) + " | ratio min-max |",
           "|---" * (len(COLUMNS) + 4) + "|"]
    for (cond, size), rs in groups.items():
        mean = lambda k: sum(r[k] for r in rs) / len(rs)  # noqa: E731
        out.append(f"| {cond} | {size} | {mean('lines'):.0f} | " + " | ".join(f.format(mean(k)) for k, _t, f in COLUMNS)
                   + f" | {min(r['ratio'] for r in rs):.2f}-{max(r['ratio'] for r in rs):.2f} |")
    return "\n".join(out)


NEW_GRID, FOLD_GRID = (0.0, 4.0, 5.0, 6.0), (None, 0.6)  # new 0 = what ships today
SWEEP_CONDITIONS = ("all", "all+quick")


def merge_errors(rows, clusterer) -> tuple[int, int, int]:
    """#2409: (merges, merges of clusters whose main speakers differ, such merges while a side had one line)."""
    members, done, total, wrong, single = collections.defaultdict(collections.Counter), 0, 0, 0, 0
    for who, secs, emb in rows:
        got = clusterer.assign(emb, secs)
        edges = clusterer.merge_edges()
        # this line joined its cluster before any merge of this step, under the label that survived or was retired
        if secs >= clusterer.min_seconds and not got.endswith("?"):
            members[got][who] += 1
        for old, kept in edges[done:]:
            a, b = members.pop(old, None), members[kept]
            if a and b:
                total += 1
                if a.most_common(1)[0][0] != b.most_common(1)[0][0]:
                    wrong += 1
                    single += min(sum(a.values()), sum(b.values())) == 1
            if a:
                members[kept] += a
        done = len(edges)
    return total, wrong, single


def sweep_variants(sessions: dict, new_grid=NEW_GRID, fold_grid=FOLD_GRID) -> str:
    """#2409: one line per (new_seconds, fold_threshold, condition), values for 6 / 8 / 10 speakers."""
    from tinglongwu import speakers
    from tinglongwu.speakers import SpeakerClusterer

    if hasattr(math, "sumprod"):  # same cosine, about 10x faster: 20 variants replay every session
        speakers.cosine = lambda a, b: (math.sumprod(a, b) / math.sqrt(math.sumprod(a, a) * math.sumprod(b, b))
                                        if any(a) and any(b) else 0.0)
    keys = ("ratio", "mixed_share", "wrong_share", "guess_share", "unknown_share", "people_lost")
    out = ["new fold condition | " + " | ".join(keys)
           + " | guess right % | right % / share % of guesses at cos>=.25 | late % / right % | wrong incl. guesses %"
           + " | merges wrong(one-line)"]
    pct = lambda k, n: f"{100.0 * k / n:.0f}" if n else "-"  # noqa: E731
    for new in new_grid:
        for fold in fold_grid:
            if fold and not new:
                continue
            make = lambda: SpeakerClusterer(new_seconds=new, fold_threshold=fold)  # noqa: E731
            for cond in SWEEP_CONDITIONS:
                sizes, extra = collections.defaultdict(list), collections.defaultdict(list)
                merges, g = [0, 0, 0], collections.Counter()
                for (c, size, _seed), rows in sessions.items():
                    if c == cond:
                        sizes[size].append(score(rows, make()))
                        merges = [a + b for a, b in zip(merges, merge_errors(rows, make()))]
                        st = guess_stats(rows, make())
                        extra[size].append(st.pop("wrong_all"))
                        g.update(st)
                if sizes:
                    cols = ["/".join(f"{sum(r[k] for r in sizes[n]) / len(sizes[n]):.{2 if k == 'ratio' else 1}f}"
                                     for n in sorted(sizes)) for k in keys]
                    out.append(f"{new:g} {fold or 'off'} {cond} | " + " | ".join(cols)
                               + f" | {pct(g['guess_right'], g['guess'])}"
                               + f" | {pct(g['near_right'], g['near'])} / {pct(g['near'], g['guess'])}"
                               + f" | {pct(g['late'], g['guess'])} / {pct(g['late_right'], g['late'])}"
                               + " | " + "/".join(f"{sum(extra[n]) / len(extra[n]):.1f}" for n in sorted(extra))
                               + f" | {merges[0]} {merges[1]}({merges[2]})")
    return "\n".join(out)


def save_sessions(path, sessions: dict) -> None:
    import numpy as np

    dim = max(len(r[2]) for rows in sessions.values() for r in rows)
    flat = [("/".join(map(str, key)), *r) for key, rows in sessions.items() for r in rows]
    with open(path, "wb") as f:
        np.savez_compressed(f, session=np.array([r[0] for r in flat]), labels=np.array([r[1] for r in flat]),
                            seconds=np.array([r[2] for r in flat]),
                            embeddings=np.array([r[3] if len(r[3]) == dim else [0.0] * dim for r in flat], np.float32))


def load_sessions(path) -> dict:
    import numpy as np

    z, out = np.load(path), {}
    for key, lab, secs, emb in zip(z["session"], z["labels"], z["seconds"], z["embeddings"]):
        cond, size, seed = str(key).split("/")
        out.setdefault((cond, int(size), int(seed)), []).append((str(lab), float(secs), emb.tolist()))
    return out


def fetch(out: Path, n_speakers: int, **kw) -> int:
    """Readers' FLAC files to OUT/<speaker>/NNN.flac. A step of its own that never imports tinglongwu: the package is
    offline-only and its network guard blocks downloads in any process that loaded it."""
    import diarization_clip as dc

    raw = dc.fetch_speakers(n_speakers, per_speaker=TURNS_MAIN, max_bytes=300 << 20, **kw)
    for s, files in raw.items():
        (out / s).mkdir(parents=True, exist_ok=True)
        for i, data in enumerate(files):
            (out / s / f"{i:03d}.flac").write_bytes(data)
    return len(raw)


def load_readers(path: Path) -> dict:
    import diarization_clip as dc

    return {d.name: [dc.decode(f.read_bytes()) for f in sorted(d.glob("*.flac"))]
            for d in sorted(path.iterdir()) if d.is_dir()}


_UTTS: dict = {}  # shared with the forked workers


def _run(job):
    (cond, size, seed), mdir = job
    from tinglongwu.speaker_embed import SherpaEmbedder

    who = random.Random(seed * 100 + size).sample(sorted(_UTTS), size)
    audio, turns = session({s: _UTTS[s] for s in who}, CONDITIONS[cond], seed)
    lines = cut_lines(audio, turns)
    stats = (len(audio) / SR / 60, len(lines), sum(1 for x in lines if x[3] > 1), sum(1 for x in lines if x[1] < 1.0))
    return (cond, size, seed), embed_lines(lines, SherpaEmbedder(mdir)), stats


def plan(full: bool = False) -> list[tuple[str, int, int]]:
    """(condition, speakers, seed) to build; a session is the same one in both plans."""
    return [(c, n, s) for c in CONDITIONS for n in (SIZES if full or c.startswith("all") else ONE_CAUSE_SIZES)
            for s in SEEDS]


def build(utts: dict, mdir, keys, jobs: int = 1) -> dict:
    import multiprocessing as mp

    _UTTS.clear()
    _UTTS.update(utts)
    todo = [(key, str(mdir)) for key in keys]
    out = {}
    with mp.get_context("fork").Pool(jobs) as pool:
        for key, rows, (minutes, n, two, short) in pool.imap(_run, todo):
            out[key] = rows
            print(f"{'/'.join(map(str, key))}: {minutes:.1f} min, {n} lines, {two} hold two people, {short} under 1 s",
                  file=sys.stderr, flush=True)
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--fetch", type=Path, metavar="DIR", help="only download the LibriSpeech readers into DIR")
    ap.add_argument("--readers", type=Path, metavar="DIR", help="build the sessions from a --fetch DIR")
    ap.add_argument("--model-dir", default="models", help="models dir holding speaker/ (tlwu-setup --speaker-model)")
    ap.add_argument("--npz", help="save the lines (speaker id, seconds, embedding; no audio)")
    ap.add_argument("--from-npz", help="score the lines of an earlier --npz instead of building sessions")
    ap.add_argument("--pool", type=int, default=20, help="LibriSpeech readers the sessions draw their people from")
    ap.add_argument("--full", action="store_true", help="every condition with 6, 8 and 10 speakers (54 sessions)")
    ap.add_argument("--jobs", type=int, default=1)
    a = ap.parse_args(argv)
    if a.fetch:
        print(f"{fetch(a.fetch, a.pool)} readers -> {a.fetch}")
        return 0
    from tinglongwu.speakers import SpeakerClusterer

    if a.from_npz:
        sessions = load_sessions(a.from_npz)
    elif a.readers:
        sessions = build(load_readers(a.readers), a.model_dir, plan(a.full), jobs=a.jobs)
    else:
        ap.error("--fetch, --readers or --from-npz is required")
    if a.npz:
        save_sessions(a.npz, sessions)
    cur = SpeakerClusterer()
    print(f"Shipped clustering (threshold {cur.threshold:g}, short {cur.short_threshold:g}, merge "
          f"{cur.merge_threshold:g}), mean of {len({k[2] for k in sessions})} sessions per row\n")
    print(report(sessions, SpeakerClusterer))
    print("\nSame lines, threshold 0.5 (how sensitive the count is; not a proposal)\n")
    print(report(sessions, lambda: SpeakerClusterer(threshold=0.5)))
    from eval_diarization import annotate, late_table

    groups = {c: {n: [rows for (cond, size, _seed), rows in sessions.items() if (cond, size) == (c, n)]
                  for n in SIZES} for c in SWEEP_CONDITIONS}
    groups = {c: {n: v for n, v in g.items() if v} for c, g in groups.items()}
    if hasattr(math, "sumprod"):  # same cosine, about 10x faster: every setting replays every session
        from tinglongwu import speakers

        speakers.cosine = lambda a, b: (math.sumprod(a, b) / math.sqrt(math.sumprod(a, a) * math.sumprod(b, b))
                                        if any(a) and any(b) else 0.0)
    table = late_table({c: g for c, g in groups.items() if g})
    print("\nLate labelling (#2409): 6/8/10 speakers\n")
    print("\n".join(table))
    if os.environ.get("GITHUB_ACTIONS"):
        annotate("late labelling sessions", table)
    return 0


if __name__ == "__main__":
    sys.exit(main())
