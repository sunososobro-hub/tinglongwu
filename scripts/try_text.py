#!/usr/bin/env python3
"""Try the shipped MT (and optionally TTS + ASR round trip) on typed text, no audio file needed (#2066).

  python scripts/try_text.py "我們先看一下 log" --from zh --to en
  python scripts/try_text.py --file lines.txt --from zh --to en --builtin-glossary
  python scripts/try_text.py "..." --from zh --to en --speak [--check]
  python scripts/try_text.py "..." --from zh --to en --play

One block per sentence: source, translation, engine. --speak only WRITES out/NN.wav (nothing is heard) with the
shipped Kokoro / Piper voice; --play does --speak and then PLAYS each wav on the default output device, one
sentence at a time (winsound on Windows, paplay / aplay / afplay elsewhere); --speak --check also transcribes that wav with the shipped local Whisper and prints CER / WER against the
translation (scoring is scripts/wer.py's `score`, shared with #2065). Everything runs offline on local models.
"""
from __future__ import annotations

import argparse
import sys
import wave
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
for _p in (HERE, *(HERE.parent / "src" / layer for layer in ("core", "flow", "ui", "system"))):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import wer  # noqa: E402  (scripts/wer.py: the one scoring implementation)


def read_sentences(texts: list[str], file: str | None) -> list[str]:
    out = [t.strip() for t in texts if t and t.strip()]
    if file:
        out += [ln.strip() for ln in Path(file).read_text("utf-8-sig").splitlines() if ln.strip()]
    return out


def engine_label(translator) -> str:
    from tinglongwu.hymt import active_path

    name = type(translator).__name__
    path = active_path(translator)
    return f"{name} ({path[0]}, {path[1]} threads)" if path else name


def build_glossary(src: str, tgt: str, glossary_file: str | None, builtin: bool):
    """Same glossary the app builds: --glossary file first, then (with --builtin-glossary) cli.merge_builtin_terms."""
    from tinglongwu.glossary import load as load_glossary

    g = load_glossary(glossary_file) if glossary_file else None
    if builtin:
        from tinglongwu.cli import merge_builtin_terms

        g = merge_builtin_terms(g, SimpleNamespace(lang=src, to=tgt, zh_variant=None, face_to_face=None,
                                                   term_scenario=None))
    return g


def build_translator(a, glossary):
    from tinglongwu.cli import apply_glossary, make_translator
    from tinglongwu.models import models_dir

    mdir = models_dir(a.models)
    tr = make_translator("auto", mdir, a.zh_variant, a.device, say=lambda *m, **k: print(*m, file=sys.stderr))
    if glossary is not None:
        apply_glossary(tr, glossary)
    tr.preload(a.src, a.to)
    return tr


def synth(tts, text: str, lang: str):
    """Run one sentence through a TTSClient -> (float32 mono samples, sample rate) or raise RuntimeError."""
    import numpy as np

    parts, sr = [], 24000
    for h, data in tts.speak(text, lang):
        if h["t"] == "chunk" and data:
            parts.append(np.frombuffer(data, dtype=np.float32))
            sr = int(h.get("sr", sr))
        elif h["t"] == "error":
            raise RuntimeError(h.get("msg", "TTS error"))
    if not parts:
        raise RuntimeError("TTS returned no audio")
    return np.concatenate(parts), sr


def write_wav(path: Path, samples, sr: int) -> None:
    import numpy as np

    path.parent.mkdir(parents=True, exist_ok=True)
    pcm = (np.clip(samples, -1.0, 1.0) * 32767).astype("<i2")
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(pcm.tobytes())


def to_16k(samples, sr: int):
    import numpy as np

    if sr == 16000:
        return samples.astype(np.float32)
    n = max(1, round(len(samples) * 16000 / sr))
    return np.interp(np.linspace(0, len(samples) - 1, n), np.arange(len(samples)), samples).astype(np.float32)


def find_player() -> list[str] | None:
    """Command prefix of an installed wav player (non-Windows), or None."""
    import shutil

    for exe in ("afplay", "paplay", "aplay"):
        if shutil.which(exe):
            return [exe]
    return None


def play_wav(path) -> bool:
    """Play one wav on the default output device, blocking. False (nothing played) when no player is available."""
    if sys.platform == "win32":
        import winsound

        winsound.PlaySound(str(path), winsound.SND_FILENAME)
        return True
    import subprocess

    cmd = find_player()
    if cmd is None:
        return False
    subprocess.run([*cmd, str(path)], check=True, timeout=600)
    return True


def format_block(i: int, src_text: str, translation: str, engine: str, extra: list[str] | None = None) -> str:
    lines = [f"[{i:02d}] source:      {src_text}", f"     translation: {translation}", f"     engine:      {engine}"]
    return "\n".join(lines + [f"     {e}" for e in (extra or [])])


def run(sentences, src, tgt, translator, engine, *, speak=False, check=False, out_dir="out",
        tts=None, asr=None, say=print, play=False, player=None) -> int:
    """Translate each sentence and print one block. Returns the number of sentences that failed (exit code)."""
    from tinglongwu.translate import translate_checked

    failed = 0
    speak = speak or play
    player = player or play_wav
    no_player_said = False
    for i, text in enumerate(sentences, 1):
        try:
            tr = translate_checked(translator, text, src, tgt)
        except Exception as e:  # noqa: BLE001 - one bad sentence must not stop the rest
            say(format_block(i, text, f"(error: {str(e)[:120]})", engine))
            failed += 1
            continue
        if tr is None:
            say(format_block(i, text, "(no usable translation: engine echoed the source)", engine))
            failed += 1
            continue
        extra = []
        if speak and tts is not None:
            try:
                samples, sr = synth(tts, tr.text, tgt)
                path = Path(out_dir) / f"{i:02d}.wav"
                write_wav(path, samples, sr)
                extra.append(f"wav:         {path}")
                if play:
                    if player(path):
                        extra.append("played:      yes")
                    elif not no_player_said:
                        no_player_said = True
                        extra.append("played:      no (no audio player found: install paplay, aplay or afplay)")
                if check and asr is not None:
                    heard = asr.transcribe(to_16k(samples, sr))
                    heard_text = heard.text if heard else ""
                    r = wer.score(tr.text, heard_text, tgt.split("-")[0])
                    extra.append(f"heard:       {heard_text}")
                    extra.append(f"{r['metric']}:         {r['rate'] * 100:.1f}% ({r['errors']}/{r['ref_units']})")
            except Exception as e:  # noqa: BLE001
                extra.append(f"speak:       failed ({str(e)[:120]})")
                failed += 1
        say(format_block(i, text, tr.text, engine, extra))
    return failed


def parse_args(argv=None):
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("text", nargs="*", help="sentence(s) to translate (repeat for several)")
    p.add_argument("--file", help="text file, one sentence per line")
    p.add_argument("--from", dest="src", required=True, help="source language, e.g. zh")
    p.add_argument("--to", required=True, help="target language, e.g. en")
    p.add_argument("--zh-variant", default="tw", choices=["tw", "cn"])
    p.add_argument("--builtin-glossary", action="store_true", help="same built-in terms as `tlwu --builtin-glossary`")
    p.add_argument("--glossary", help="glossary file (same format as `tlwu --glossary`)")
    p.add_argument("--speak", action="store_true",
                   help="also WRITE out/NN.wav with the shipped TTS voice (writes a file only, plays nothing)")
    p.add_argument("--play", action="store_true",
                   help="like --speak, then PLAY each wav on the default output device (blocking, per sentence)")
    p.add_argument("--check", action="store_true", help="with --speak: transcribe the wav, print CER / WER")
    p.add_argument("--out", default="out", help="folder for the wav files (default out/)")
    p.add_argument("--models", help="models folder (default: the app's)")
    p.add_argument("--device", default="cpu", choices=["cpu", "cuda"])
    p.add_argument("--whisper", default="small", help="Whisper size for --check")
    a = p.parse_args(argv)
    a.speak = a.speak or a.play
    a.sentences = read_sentences(a.text, a.file)
    if not a.sentences:
        p.error("give at least one sentence (or --file)")
    if a.check and not a.speak:
        p.error("--check needs --speak")
    return a


def main(argv=None) -> int:
    a = parse_args(argv)
    glossary = build_glossary(a.src, a.to, a.glossary, a.builtin_glossary)
    translator = build_translator(a, glossary)
    tts = asr = None
    if a.speak:
        from tinglongwu.models import models_dir
        from tinglongwu.reverse.tts_client import TTSClient
        from tinglongwu.voice import kokoro_paths, voice_lang

        lang = voice_lang(a.to)
        if lang is None or lang == "ru":
            print(f"try_text: no built-in {a.to} voice for --speak here (Kokoro: en, ja, zh)", file=sys.stderr)
            return 2
        py, model = kokoro_paths(models_dir(a.models))
        tts = TTSClient(py, model, "kokoro", 4, lang)
        if a.check:
            from tinglongwu.asr import FasterWhisperRecognizer

            asr = FasterWhisperRecognizer(models_dir(a.models), a.whisper, lang=lang, device=a.device)
    try:
        failed = run(a.sentences, a.src, a.to, translator, engine_label(translator), speak=a.speak, check=a.check, play=a.play,
                     out_dir=a.out, tts=tts, asr=asr)
    finally:
        if tts is not None:
            tts.close()
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
