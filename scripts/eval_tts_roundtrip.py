#!/usr/bin/env python3
"""#2065: local TTS round-trip check: text -> shipped TTS wav -> shipped local ASR -> CER (zh/ja/ko) / WER (en/ru).

  python scripts/bench/fetch_data.py --out DATA --fleurs en_us,cmn_hans_cn,ru_ru     # once, needs the network
  python scripts/eval_tts_roundtrip.py --data DATA --langs en,zh,ru --limit 5 [--json out.json]

Cases (eval/tts_roundtrip_cases.jsonl): FLORES sentences that FLEURS recorded (the `fleurs` row: first N distinct
sentences of DATA/fleurs_<xx>/test.tsv) + engineering-glossary sentences (`glossary` rows, terms of the built-in
glossary). Baseline (noise floor): the same ASR on the FLEURS human recordings of those FLORES sentences; the TTS
round-trip error is judged against it, not against zero. Per case: wav RMS above SILENT_DBFS and seconds per
character inside the min..max of the baseline recordings, else it is listed under `flags`.
Report-only (rules section 20): no pass/fail limit until >= 10 baseline runs exist. The hosted baseline runs:
.github/workflows/eval-tts-roundtrip.yml (N runs, then `--summarize run*.json` prints one median (min..max) table).
Runs offline: importing tinglongwu installs the network guard; models and DATA must already be on disk.

Attribution: FLEURS (Conneau et al. 2022, https://huggingface.co/datasets/google/fleurs), CC-BY 4.0; FLORES-200
(NLLB team, Meta), CC-BY-SA 4.0. Audio and text are downloaded by fetch_data.py, never committed (docs/testing.md).
"""
from __future__ import annotations

import argparse
import json
import math
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import wer  # noqa: E402

CASES = ROOT / "eval" / "tts_roundtrip_cases.jsonl"
FLEURS = {"en": "en_us", "zh": "cmn_hans_cn", "ru": "ru_ru", "ja": "ja_jp", "ko": "ko_kr"}
CER_LANGS = {"zh", "ja", "ko"}
SILENT_DBFS = -40.0  # whole-wav RMS at or below this = silent (speaksmoke.MIN_RMS_DBFS is -35 over speech frames)


def tokens(text: str, lang: str) -> list[str]:
    if lang == "zh":
        try:
            from tinglongwu.translate import zh_convert

            text = zh_convert(text, "cn")  # Kokoro reads Traditional, Whisper may write either script
        except ImportError:
            pass
    return wer.tokenize(text, "zh" if lang in CER_LANGS else lang)


def metric(lang: str) -> str:
    return "CER" if lang in CER_LANGS else "WER"


def n_chars(text: str, lang: str) -> int:
    return max(1, len("".join(wer.tokenize(text, "zh"))))


def rms_dbfs(x) -> float:
    import numpy as np

    x = np.asarray(x, np.float64).reshape(-1)
    r = float(np.sqrt(np.mean(x * x))) if x.size else 0.0
    return round(20 * math.log10(r), 1) if r > 1e-9 else -120.0


def load_cases(path: Path = CASES) -> tuple[dict, list[dict]]:
    """(fleurs selector row, glossary rows)."""
    rows = [json.loads(line) for line in path.read_text("utf-8").splitlines() if line.strip()]
    fl = next((r for r in rows if r["kind"] == "fleurs"), {"n": 30})
    return fl, [r for r in rows if r["kind"] == "glossary"]


def fleurs_rows(data: Path, lang: str, n: int) -> list[dict]:
    """First n distinct sentences of FLEURS <lang> test: {id, text, wav}; one recording per sentence."""
    d = data / f"fleurs_{FLEURS[lang].split('_')[0]}"
    index = {p.name: p for p in (d / "audio").rglob("*.wav")}
    out, seen = [], set()
    for line in (d / "test.tsv").read_text("utf-8").splitlines():
        c = line.split("\t")
        if len(c) < 3 or c[0] in seen or c[1] not in index:
            continue
        seen.add(c[0])
        out.append({"id": f"fleurs:{c[0]}", "text": c[2], "wav": index[c[1]]})
        if len(out) >= n:
            break
    return out


def score_case(ref: str, hyp: str, lang: str) -> dict:
    r, h = tokens(ref, lang), tokens(hyp, lang)
    return {"errors": wer.edit_distance(r, h), "ref_len": len(r)}


def aggregate(rows: list[dict]) -> float | None:
    n = sum(r["ref_len"] for r in rows)
    return round(100 * sum(r["errors"] for r in rows) / n, 2) if n else None


def run_lang(lang: str, fleurs: list[dict], glossary: list[dict], tts, asr, read_wav) -> dict:
    """tts(text, lang) -> (samples, sr); asr(samples, sr, lang) -> text; read_wav(path) -> (samples, sr)."""
    base = []
    for c in fleurs:
        x, sr = read_wav(c["wav"])
        hyp = asr(x, sr, lang)
        base.append({"id": c["id"], "ref": c["text"], "hyp": hyp, "s_per_char": len(x) / sr / n_chars(c["text"], lang),
                     **score_case(c["text"], hyp, lang)})
    lo = min((b["s_per_char"] for b in base), default=None)
    hi = max((b["s_per_char"] for b in base), default=None)
    cases = [{"id": c["id"], "set": "flores", "text": c["text"]} for c in fleurs]
    cases += [{"id": g["id"], "set": "glossary", "text": g[lang]} for g in glossary if g.get(lang)]
    tts_rows, flags = [], []
    for c in cases:
        x, sr = tts(c["text"], lang)
        dur = len(x) / sr if sr else 0.0
        row = {**c, "rms_dbfs": rms_dbfs(x), "s_per_char": round(dur / n_chars(c["text"], lang), 4)}
        row["hyp"] = asr(x, sr, lang) if len(x) else ""
        row.update(score_case(c["text"], row["hyp"], lang))
        if row["rms_dbfs"] <= SILENT_DBFS:
            flags.append(f"{c['id']}: silent (RMS {row['rms_dbfs']} dBFS <= {SILENT_DBFS})")
        if lo is not None and not lo <= row["s_per_char"] <= hi:
            flags.append(f"{c['id']}: {row['s_per_char']} s/char outside baseline {lo:.4f}..{hi:.4f}")
        tts_rows.append(row)
    return {"lang": lang, "metric": metric(lang), "baseline": aggregate(base),
            "tts_flores": aggregate([r for r in tts_rows if r["set"] == "flores"]),
            "tts_glossary": aggregate([r for r in tts_rows if r["set"] == "glossary"]),
            "n_baseline": len(base), "n_tts": len(tts_rows), "s_per_char_range": [lo, hi], "flags": flags,
            "baseline_cases": base, "tts_cases": tts_rows}


def table(results: list[dict]) -> str:
    lines = ["| lang | metric | FLEURS human (baseline) | TTS FLORES | TTS glossary | cases | flags |",
             "|---|---|---|---|---|---|---|"]
    for r in results:
        f = lambda v: "-" if v is None else f"{v:.2f}"  # noqa: E731
        lines.append(f"| {r['lang']} | {r['metric']} | {f(r['baseline'])} | {f(r['tts_flores'])} | "
                     f"{f(r['tts_glossary'])} | {r['n_baseline']}+{r['n_tts']} | {len(r['flags'])} |")
    for r in results:
        lines += [f"- {r['lang']}: {x}" for x in r["flags"]]
    return "\n".join(lines) + "\n"


def spread(vals: list) -> str:
    """median (min..max) of the non-None values, '-' when none."""
    v = sorted(x for x in vals if x is not None)
    if not v:
        return "-"
    m = v[len(v) // 2] if len(v) % 2 else (v[len(v) // 2 - 1] + v[len(v) // 2]) / 2
    return f"{m:.2f} ({v[0]:.2f}..{v[-1]:.2f})"


def summarize(paths: list[Path]) -> str:
    """#2065: one table over N run JSONs (the hosted baseline runs): per language median (min..max) of each column,
    the largest flag count of any run, and where each run came from. Report-only: no limit is applied."""
    runs = [json.loads(Path(p).read_text("utf-8")) for p in paths]
    if not runs:
        raise SystemExit("eval_tts_roundtrip --summarize: no run JSON files given")
    by_lang: dict[str, list[dict]] = {}
    for run in runs:
        for r in run["results"]:
            by_lang.setdefault(r["lang"], []).append(r)
    sizes = sorted({str(run.get("whisper")) for run in runs})
    lines = [f"### TTS round-trip over {len(runs)} runs (ASR whisper-{'/'.join(sizes)}, report-only, "
             "median (min..max))", "",
             "| lang | metric | runs | FLEURS human (baseline) | TTS FLORES | TTS glossary | max flags |",
             "|---|---|---|---|---|---|---|"]
    for lang, rs in by_lang.items():
        lines.append(f"| {lang} | {rs[0]['metric']} | {len(rs)} | {spread([r['baseline'] for r in rs])} | "
                     f"{spread([r['tts_flores'] for r in rs])} | {spread([r['tts_glossary'] for r in rs])} | "
                     f"{max(len(r['flags']) for r in rs)} |")
    lines += ["", "Runs:"] + [f"- {run.get('where') or Path(p).name}" for run, p in zip(runs, paths)]
    return "\n".join(lines) + "\n"


def shipped_engines(mdir: Path, whisper: str | None, device: str):
    """(tts, asr) closures over the app's own TTS worker (Kokoro en/zh/ja, Piper ru) and FasterWhisperRecognizer."""
    import numpy as np

    from tinglongwu.asr import FasterWhisperRecognizer
    from tinglongwu.capture.base import to_mono_16k
    from tinglongwu.device import resolve_device
    from tinglongwu.models import default_piper_ru
    from tinglongwu.reverse.args import default_whisper
    from tinglongwu.reverse.tts_client import TTSClient
    from tinglongwu.voice import VOICE_LANGS, kokoro_paths

    dev = resolve_device(device)
    size = default_whisper(whisper, dev, mdir)
    clients, recognizers = {}, {}

    def tts(text, lang):
        if lang not in VOICE_LANGS:
            raise SystemExit(f"eval_tts_roundtrip: no shipped voice for {lang!r} (voices: {', '.join(VOICE_LANGS)})")
        if lang not in clients:
            py, model = kokoro_paths(mdir)
            if lang == "ru":
                model = default_piper_ru(str(mdir))
                if not model:
                    raise SystemExit("eval_tts_roundtrip: no Russian voice; run tlwu-setup --piper-engine --piper-ru")
            clients[lang] = TTSClient(py, str(model), "piper" if lang == "ru" else "kokoro", 0, lang)
        parts, sr = [], 24000
        for h, data in clients[lang].speak(text):
            if h["t"] == "chunk" and data:
                sr = int(h.get("sr", sr))
                parts.append(np.frombuffer(data, dtype=np.float32))
        return (np.concatenate(parts) if parts else np.zeros(0, np.float32)), sr

    def asr(x, sr, lang):
        if lang not in recognizers:
            recognizers[lang] = FasterWhisperRecognizer(mdir, size, lang, dev)
        t = recognizers[lang].transcribe(to_mono_16k(np.asarray(x, np.float32).reshape(len(x), -1), sr))
        return t.text if t else ""

    def close():
        for c in clients.values():
            c.close()

    return tts, asr, close, size


def read_wav(p):
    import soundfile as sf

    x, sr = sf.read(str(p), dtype="float32")
    return (x.mean(axis=1) if x.ndim > 1 else x), sr


def main(argv=None, engines=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--data", required=True, help="fetch_data.py --out dir (fleurs_<xx>/test.tsv + audio)")
    ap.add_argument("--langs", default="en,zh,ru", help=f"comma list of {','.join(FLEURS)}")
    ap.add_argument("--limit", type=int, default=0, help="FLORES sentences per language (0 = the cases file's n)")
    ap.add_argument("--cases", default=str(CASES))
    ap.add_argument("--models-dir", default=None)
    ap.add_argument("--whisper", default=None, help="Whisper size (default: the app's default for the device)")
    ap.add_argument("--device", default="auto")
    ap.add_argument("--json", default="tts_roundtrip.json")
    ap.add_argument("--where", default="", help="where this run happened (runner, sha, run link), kept in the JSON")
    ap.add_argument("--summarize", nargs="+", metavar="JSON", default=None,
                    help="only print one median (min..max) table over these run JSON files (the baseline runs)")
    a = ap.parse_args(argv)
    if a.summarize:
        md = summarize([Path(x) for x in a.summarize])
        print(md, flush=True)
        if os.environ.get("GITHUB_STEP_SUMMARY"):
            with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as f:
                f.write(md)
        return 0
    langs = [x.strip() for x in a.langs.split(",") if x.strip()]
    if bad := [x for x in langs if x not in FLEURS]:
        raise SystemExit(f"eval_tts_roundtrip: unknown langs {bad}; known: {','.join(FLEURS)}")
    sel, glossary = load_cases(Path(a.cases))
    n = a.limit or int(sel.get("n", 30))
    if engines is None:
        from tinglongwu.models import models_dir

        engines = shipped_engines(models_dir(a.models_dir), a.whisper, a.device)
    tts, asr, close, size = engines
    try:
        results = [run_lang(lg, fleurs_rows(Path(a.data), lg, n), glossary, tts, asr, read_wav) for lg in langs]
    finally:
        close()
    md = f"### TTS round-trip (ASR whisper-{size}, report-only)\n\n" + table(results)
    print(md, flush=True)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as f:
            f.write(md)
    Path(a.json).write_text(json.dumps({"whisper": size, "where": a.where, "results": results}, ensure_ascii=False, indent=1,
                                       default=str), "utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
