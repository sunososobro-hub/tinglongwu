#!/usr/bin/env python3
"""#1608 A/B: SILENCE_RMS 1e-3 (-60 dBFS) vs 1e-4 (-80 dBFS) on quiet speech, room noise / fan hum and music.

  python scripts/bench/make_ci_smoke.py --pins eval/matrix_pins.json --out DATA     # FLEURS clips, pinned by sha256
  python scripts/bench/fetch_nonspeech.py --out DATA                                # noise + music, pinned by sha256
  python scripts/bench/silence_floor_ab.py --data DATA [--model small] [--n 20] [--device auto] [--out table.md]
(a) quiet speech: FLEURS ru clips (DATA/manifest.jsonl, else DATA/fleurs_ru as fleurs_asr.py) rescaled to SPEECH_DB
    -> lines shown, words recovered (words of the transcript found in order in the shown lines).
(b) room noise / fan hum at NOISE_DB and (c) instrumental music at MUSIC_DB -> false lines per minute. Recordings from
    DATA/nonspeech cut into CLIP_S pieces; without that folder, seeded synthetic signals (no download).
Two paths: `whole clip` hands each clip to the floor and then ASR (worst case, no VAD); `app VAD` first cuts it with the
listen-mode Silero segmenter, as pipeline.py does, so its rows are what a user would see. Audio reaches ASR only when its
RMS >= the floor (as stream.py / pipeline.py do); lines that is_hallucination() drops are not counted. Report-only.
Runs in the tlwu venv; the report is also written to $GITHUB_STEP_SUMMARY. Hosted: .github/workflows/eval-silence-floor.yml"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import wer  # noqa: E402
from tinglongwu.hallucination import is_hallucination  # noqa: E402

SR = 16000
FLOORS = (1e-3, 1e-4)
CLIP_S = 10.0
# no level sits exactly on a floor (-60 / -80): float rounding would decide it. The levels between the floors are the
# ones where the two differ; the level above -60 is the control (both floors let it through).
SPEECH_DB = (-61.0, -63.0, -66.0)
NOISE_DB = (-50.0, -62.0, -68.0, -75.0)
MUSIC_DB = (-40.0, -55.0, -62.0, -70.0)
PIECES = 2  # CLIP_S pieces per recording and level
LIMIT_FPM = 1.0  # #1608 acceptance: more false lines per minute than this added by -80 dBFS needs a fix
MAX_SHOWN = 30  # false lines listed in the report


def rms(x: np.ndarray) -> float:
    return float(np.sqrt(np.mean(np.square(x, dtype=np.float64)))) if len(x) else 0.0


def scale_to_dbfs(x: np.ndarray, dbfs: float) -> np.ndarray:
    r = rms(x)
    return (x * (10 ** (dbfs / 20) / r)).astype(np.float32) if r > 0 else x.astype(np.float32)


def synth(kind: str, dbfs: float, seconds: float = CLIP_S, seed: int = 0) -> np.ndarray:
    """Deterministic non-speech: 'noise' (pink-ish room), 'hum' (120 Hz fan + harmonics + hiss), 'music' (chord with note envelope)."""
    rng = np.random.default_rng(seed)
    n, t = int(seconds * SR), np.arange(int(seconds * SR)) / SR
    if kind == "noise":
        spec = np.fft.rfft(rng.standard_normal(n))
        spec /= np.sqrt(np.maximum(np.arange(len(spec)), 1))
        x = np.fft.irfft(spec, n)
    elif kind == "hum":
        x = sum(np.sin(2 * np.pi * 120 * k * t) / k for k in (1, 2, 3)) + 0.05 * rng.standard_normal(n)
    elif kind == "music":
        x = np.zeros(n)
        for i, f in enumerate((261.6, 329.6, 392.0, 523.3)):
            x += np.sin(2 * np.pi * f * t) * (0.6 + 0.4 * np.sin(2 * np.pi * (0.5 + 0.1 * i) * t)) ** 2
    else:
        raise ValueError(kind)
    return scale_to_dbfs(x, dbfs)


def reaches_asr(clip: np.ndarray, floor: float) -> bool:
    return rms(clip) >= floor


def app_vad(clip: np.ndarray) -> list[np.ndarray]:
    """The listen-mode segments of one clip: cli.listen_segmenter's live defaults (chunk 10 s, step 0.25 s, pad 0.1 s)."""
    from tinglongwu.segment import Segmenter

    n = SR // 10
    return list(Segmenter(CLIP_S, True, step=0.25, vad_pad=0.1).segments(clip[i:i + n] for i in range(0, len(clip), n)))


def shown_lines(clip, floor, transcribe, split=None) -> list[str]:
    """Subtitle lines of one clip: each piece (split; default the whole clip) passes the floor, ASR returns text and the
    hallucination filter keeps it."""
    out = []
    for seg in ([clip] if split is None else split(clip)):
        if not reaches_asr(seg, floor):
            continue
        t = transcribe(seg)
        if t is not None and t.text.strip() and not is_hallucination(t.text, rms(seg), t.no_speech):
            out.append(t.text.strip())
    return out


def count_false_lines(clips, floor, transcribe, split=None) -> int:
    """Lines shown for non-speech clips."""
    return sum(len(shown_lines(c, floor, transcribe, split)) for c in clips)


def words_recovered(ref: str, hyp: str, lang: str = "ru") -> int:
    """Words of `ref` found in `hyp` in order (longest common subsequence of the normalised words)."""
    r, h = wer.tokenize(ref, lang), wer.tokenize(hyp, lang)
    prev = [0] * (len(h) + 1)
    for x in r:
        cur = [0]
        for j, y in enumerate(h, 1):
            cur.append(prev[j - 1] + 1 if x == y else max(prev[j], cur[j - 1]))
        prev = cur
    return prev[-1]


def speech_stats(clips, floor, transcribe, refs=None, split=None):
    """(lines shown, words) over quiet-speech clips; words = recovered against `refs`, or emitted without refs."""
    lines = words = 0
    for i, c in enumerate(clips):
        got = shown_lines(c, floor, transcribe, split)
        lines += len(got)
        words += words_recovered(refs[i], " ".join(got)) if refs else sum(len(t.split()) for t in got)
    return lines, words


def table(rows) -> str:
    """rows: (set, path, floor, lines, words | None, words spoken | None, false lines per minute | None)."""
    out = ["| set | path | floor (dBFS) | lines shown | words recovered | false lines/min |", "|---|---|---|---|---|---|"]
    for name, path, floor, lines, words, spoken, fpm in rows:
        w = "-" if words is None else f"{words}/{spoken}" if spoken else str(words)
        out.append(f"| {name} | {path} | {20 * np.log10(floor):.0f} | {lines} | {w} | "
                   f"{f'{fpm:.2f}' if fpm is not None else '-'} |")
    return "\n".join(out)


def verdict(rows) -> list[str]:
    """One line per non-speech set and path: false lines per minute that the lower floor adds, against LIMIT_FPM."""
    fpm = {(name, path, floor): v for name, path, floor, *_, v in rows if v is not None}
    out = []
    for name, path in dict.fromkeys((n, p) for n, p, _ in fpm):
        add = fpm[name, path, FLOORS[1]] - fpm[name, path, FLOORS[0]]
        out.append(f"- {name}, {path}: -80 dBFS adds {add:+.2f} false lines/min "
                   f"({'over' if add > LIMIT_FPM else 'within'} the limit of {LIMIT_FPM:g})")
    return out


def quote(text: str, limit: int = 120) -> str:
    """ASR text as inline code (it is posted to an issue: no mentions, links or line breaks)."""
    return "`" + " ".join(text.replace("`", "'").split())[:limit] + "`"


def speech_clips(root: Path, n: int):
    """(clips at SPEECH_DB, transcripts) of the first n FLEURS ru recordings."""
    man = root / "manifest.jsonl"
    if man.exists():
        rows = [json.loads(x) for x in man.read_text("utf-8").splitlines() if x.strip()]
        items = [(root / r["wav"], r["ref_text"]) for r in rows if r["lang"] == "ru"][:n]
    else:
        paths = sorted((root / "fleurs_ru" / "audio").rglob("*.wav"))[:n]
        tsv = root / "fleurs_ru" / "test.tsv"
        text = {c[1]: c[2] for c in (x.split("\t") for x in tsv.read_text("utf-8").splitlines()) if len(c) > 2} if paths else {}
        items = [(p, text[p.name]) for p in paths if p.name in text]
    if not items:
        raise SystemExit(f"no FLEURS ru clips in {man} or under {root / 'fleurs_ru' / 'audio'}")
    import soundfile as sf
    clips = []
    for i, (p, _) in enumerate(items):
        x, sr = sf.read(str(p), dtype="float32")
        assert sr == SR
        clips.append(scale_to_dbfs(x, SPEECH_DB[i % len(SPEECH_DB)]))
    return clips, [t for _, t in items]


def nonspeech_clips(root: Path, kind: str, levels):
    """[(label, clip)]: PIECES pieces of CLIP_S per recording of `kind` in DATA/nonspeech, spread over the recording,
    each at every level; without the folder the synthetic signals."""
    d = root / "nonspeech"
    if not d.is_dir():
        kinds = ("noise", "hum") if kind == "noise" else ("music",)
        return [(f"synthetic {k} {db:.0f} dBFS", synth(k, db, seed=i))
                for k in kinds for db in levels for i in range(2 * PIECES)]
    import soundfile as sf
    from fetch_nonspeech import CLIPS

    from tinglongwu.capture.base import to_mono_16k
    out, n = [], int(CLIP_S * SR)
    for name, k, *_ in CLIPS:
        if k != kind:
            continue
        x, sr = sf.read(str(d / name), dtype="float32")
        x = to_mono_16k(x, sr)
        for i in range(PIECES):
            start = (len(x) - n) * (i + 1) // (PIECES + 1)
            out += [(f"{Path(name).stem}@{start / SR:.0f}s {db:.0f} dBFS", scale_to_dbfs(x[start:start + n], db)) for db in levels]
    return out


def main(argv=None, recognizer=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", required=True)
    ap.add_argument("--model", default="small")
    ap.add_argument("--n", type=int, default=20)
    ap.add_argument("--device", default="auto")
    ap.add_argument("--out", default="")
    a = ap.parse_args(argv)
    root = Path(a.data)
    speech, refs = speech_clips(root, a.n)
    if recognizer is None:
        from tinglongwu.asr import FasterWhisperRecognizer
        from tinglongwu.device import resolve_device
        from tinglongwu.models import models_dir
        dev = resolve_device(a.device)

        def recognizer():
            return FasterWhisperRecognizer(models_dir(None), a.model, "auto", dev)
    # the recognizer keeps state between calls (prompt, language): a new one per set, path and floor
    spoken = sum(len(wer.tokenize(r, "ru")) for r in refs)
    rows, false_lines = [], []
    sets = (("(b) room noise / fan hum", nonspeech_clips(root, "noise", NOISE_DB)),
            ("(c) instrumental music", nonspeech_clips(root, "music", MUSIC_DB)))
    for path, split in (("whole clip", None), ("app VAD", app_vad)):
        for floor in FLOORS:
            lines, words = speech_stats(speech, floor, recognizer().transcribe, refs, split)
            rows.append(("(a) quiet speech", path, floor, lines, words, spoken, None))
            print(rows[-1], file=sys.stderr, flush=True)
        for name, clips in sets:
            minutes = sum(len(c) for _, c in clips) / SR / 60
            for floor in FLOORS:
                asr, n = recognizer(), 0
                for label, c in clips:
                    got = shown_lines(c, floor, asr.transcribe, split)
                    n += len(got)
                    false_lines += [f"- {path}, floor {20 * np.log10(floor):.0f}, {label}: {quote(t)}" for t in got]
                rows.append((name, path, floor, n, None, None, n / minutes))
                print(rows[-1], file=sys.stderr, flush=True)
    mins = ", ".join(f"{name} {sum(len(c) for _, c in clips) / SR / 60:.1f} min" for name, clips in sets)
    text = "\n".join([f"### SILENCE_RMS -60 vs -80 dBFS, whisper-{a.model} (#1608, report-only)", "", table(rows), "",
                      *verdict(rows), "", f"Audio: (a) {len(speech)} clips, {mins}. `app VAD` = what the app shows.", "",
                      f"False lines ({len(false_lines)}, first {MAX_SHOWN}):", *false_lines[:MAX_SHOWN]])
    print(text)
    for dest in (a.out, os.environ.get("GITHUB_STEP_SUMMARY", "")):
        if dest:
            with open(dest, "a", encoding="utf-8") as fh:
                fh.write(text + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
