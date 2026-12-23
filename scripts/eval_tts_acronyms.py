#!/usr/bin/env python3
"""#2073: do engineering acronyms survive text -> shipped Kokoro English voice -> shipped Whisper?

  tlwu-setup --talk && tlwu-setup --whisper small      # once, needs the network
  python scripts/eval_tts_acronyms.py [--out table.md] [--json out.json]

One fixed sentence per acronym (eval/tts_acronym_cases.jsonl). `core` = the 15 acronyms the acceptance counts: the first
15 lines of data/tts-acronyms-en.txt, chosen before any number existed; `extra` = the rest of the map, reported only.
Same path as `try_text.py --speak --check` (its synth / to_16k, one new recognizer per sentence, so no sentence primes
the next one), for the voices in VOICES, plus the app's default voice without the map as the control.
  exact   the acronym is one word of the Whisper text after wer.py's normalisation ("D.F.S." and "D-F-S" count) =
          WER 0 for the acronym token; this is what the acceptance counts
  spelled only as separate words ("D F S"): heard correctly but written apart, so not exact
--recheck SIZE re-hears every non-exact clip with a larger Whisper and lists it under the table, to tell a voice miss
from a small-model miss; it never changes the counts (the acceptance is try_text.py --check's Whisper small).
Report-only: exit 0 whatever the numbers. Runs offline. Hosted: .github/workflows/eval-tts-acronyms.yml"""
from __future__ import annotations

import argparse
import contextlib
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import try_text  # noqa: E402
import wer  # noqa: E402

CASES = ROOT / "eval" / "tts_acronym_cases.jsonl"
NEED = 14  # #2073 acceptance: exact on >= 14 of the 15 core acronyms
# (column, Kokoro speaker id, respelling map on)
VOICES = (("try_text voice 4 (bm_george)", 4, True), ("app default voice 0 (am_michael)", 0, True),
          ("voice 4, map off", 4, False))


def load_cases(path: Path = CASES) -> list[dict]:
    return [json.loads(x) for x in Path(path).read_text("utf-8").splitlines() if x.strip()]


def judge(acronym: str, heard: str, accept=()) -> str:
    """'exact' | 'spelled' | 'miss' (see the module docstring). `accept`: other spellings of the way engineers say the
    acronym that count as exact (a case's "accept" list, e.g. NAPI said as "nappy")."""
    key = "".join(wer.tokenize(acronym, "en"))
    toks = wer.tokenize(heard, "en")
    if key in toks or any("".join(wer.tokenize(a, "en")) in toks for a in accept):
        return "exact"
    for i in range(len(toks)):
        joined = ""
        for t in toks[i:]:
            joined += t
            if joined == key:
                return "spelled"
            if len(joined) >= len(key):
                break
    return "miss"


@contextlib.contextmanager
def respelling(on: bool):
    """Turn the pronunciation map off for the control column (TTSClient.speak calls tts_client.respell)."""
    from tinglongwu.reverse import tts_client

    keep = tts_client.respell
    if not on:
        tts_client.respell = lambda text, lang=None: text
    try:
        yield
    finally:
        tts_client.respell = keep


def run(cases: list[dict], speak, hear, recheck=None) -> list[dict]:
    """speak(text, speaker) -> (samples, sr); hear(samples, sr) -> text; recheck: a larger hear, non-exact clips only."""
    out = []
    for name, speaker, use_map in VOICES:
        with respelling(use_map):
            for c in cases:
                audio = speak(c["en"], speaker)
                heard = hear(*audio)
                out.append({**c, "voice": name, "heard": heard, "result": judge(c["acronym"], heard, c.get("accept", ())),
                            "wer": wer.score(c["en"], heard, "en")["rate"]})
                if recheck and out[-1]["result"] != "exact":
                    again = recheck(*audio)
                    out[-1]["recheck"] = {"heard": again, "result": judge(c["acronym"], again, c.get("accept", ()))}
                print(f"{name}: {c['acronym']}: {out[-1]['result']}: {heard}", file=sys.stderr, flush=True)
    return out


def cell(row: dict) -> str:
    """`exact`, or the result with the whole text as inline code (posted to an issue: no mentions, links or pipes)."""
    if row["result"] == "exact":
        return "exact"
    text = " ".join(row["heard"].replace("`", "'").replace("|", "/").split())[:120]
    return f"{row['result']}: `{text or '(nothing)'}`"


def report(rows: list[dict], whisper: str, recheck: str = "") -> str:
    names = [v[0] for v in VOICES]
    by = {(r["voice"], r["acronym"]): r for r in rows}
    lines = [f"### Acronym round trip, Kokoro en -> whisper-{whisper} (#2073, report-only)", "",
             "| acronym | set | " + " | ".join(names) + " |", "|---|---|" + "---|" * len(names)]
    for a, s in dict.fromkeys((r["acronym"], r["set"]) for r in rows):
        lines.append(f"| {a} | {s} | " + " | ".join(cell(by[n, a]) for n in names) + " |")
    lines.append("")
    for n in names:
        core = [r for r in rows if r["voice"] == n and r["set"] == "core"]
        extra = [r for r in rows if r["voice"] == n and r["set"] != "core"]
        exact, spelled = (sum(r["result"] == k for r in core) for k in ("exact", "spelled"))
        lines.append(f"- {n}: core exact {exact}/{len(core)} (needs {NEED}: {'met' if exact >= NEED else 'not met'}), "
                     f"{spelled} more spelled apart; extra exact {sum(r['result'] == 'exact' for r in extra)}/{len(extra)}")
    again = [r for r in rows if "recheck" in r]
    if recheck:
        lines += ["", f"Non-exact clips re-heard with whisper-{recheck} (not counted): "
                  + ("none" if not again else f"{sum(r['recheck']['result'] == 'exact' for r in again)}/{len(again)} exact")]
        lines += [f"- {r['acronym']}, {r['voice']}: {cell(r['recheck'])}" for r in again]
    return "\n".join(lines) + "\n"


def shipped(whisper: str, device: str, recheck: str = ""):
    """(speak, hear, close) over the app's own Kokoro worker and FasterWhisperRecognizer, as try_text.py --speak --check."""
    from tinglongwu.asr import FasterWhisperRecognizer
    from tinglongwu.models import models_dir
    from tinglongwu.reverse.tts_client import TTSClient
    from tinglongwu.voice import kokoro_paths

    mdir = models_dir(None)
    py, model = kokoro_paths(mdir)
    tts = TTSClient(py, model, "kokoro", 4, "en")

    def speak(text, speaker):
        tts.speaker = speaker
        return try_text.synth(tts, text, "en")

    def hearer(size):
        def hear(samples, sr):
            t = FasterWhisperRecognizer(mdir, size, lang="en", device=device).transcribe(try_text.to_16k(samples, sr))
            return t.text if t else ""
        return hear

    return speak, hearer(whisper), tts.close, (hearer(recheck) if recheck else None)


def main(argv=None, engines=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--cases", default=str(CASES))
    ap.add_argument("--whisper", default="small", help="Whisper size (default small, as try_text.py --check)")
    ap.add_argument("--recheck", default="", help="larger Whisper size for non-exact clips, e.g. medium (report only)")
    ap.add_argument("--device", default="cpu")
    ap.add_argument("--out", default="")
    ap.add_argument("--json", default="")
    a = ap.parse_args(argv)
    speak, hear, close, recheck = (*engines, None)[:4] if engines else shipped(a.whisper, a.device, a.recheck)
    try:
        rows = run(load_cases(Path(a.cases)), speak, hear, recheck if a.recheck else None)
    finally:
        close()
    md = report(rows, a.whisper, a.recheck)
    print(md, flush=True)
    for dest in (a.out, os.environ.get("GITHUB_STEP_SUMMARY", "")):
        if dest:
            with open(dest, "a", encoding="utf-8") as f:
                f.write(md)
    if a.json:
        Path(a.json).write_text(json.dumps(rows, ensure_ascii=False, indent=1), "utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
