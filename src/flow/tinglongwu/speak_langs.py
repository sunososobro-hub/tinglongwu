"""One table of the languages speak mode can voice (#2192, part of #19).

Row = code, display name, the TTS engines that voice it, how MT reaches it from the speaker's language, whether
`--to` takes it directly and its place in the `--follow-langs` list (0 = not allowed there). reverse/args.py reads
its `--to` choices, the `--follow-langs` set and each engine's language check from here; doctor.py, voice.py and
langfollow.py read their language lists from here too (#2193); add a row to add a language.
"""
from __future__ import annotations

from typing import NamedTuple


class SpeakLang(NamedTuple):
    code: str
    name: str
    engines: tuple[str, ...]  # TTS engines that voice it
    mt: str  # "direct" (Hy-MT2 pair) or "pivot"
    to: bool  # selectable with --to
    follow: int  # position in the --follow-langs list, 0 = not allowed


SPEAK_LANGS: list[SpeakLang] = [
    SpeakLang("ru", "Russian", ("vosk", "piper"), "direct", True, 2),
    SpeakLang("en", "English", ("kokoro",), "direct", True, 1),
    SpeakLang("ja", "Japanese", ("kokoro",), "direct", True, 3),
    SpeakLang("zh", "Chinese", ("kokoro",), "direct", True, 0),
    SpeakLang("de", "German", ("piper",), "direct", False, 4),  # opt-in voice, follow mode only (#2145)
]


def to_choices() -> list[str]:
    """`--to` choices: the table's `--to` languages plus the `follow` mode."""
    return [r.code for r in SPEAK_LANGS if r.to] + ["follow"]


def follow_codes() -> tuple[str, ...]:
    """Codes `--follow-langs` accepts, in the order the help and error text list them."""
    return tuple(r.code for r in sorted((r for r in SPEAK_LANGS if r.follow), key=lambda r: r.follow))


def engine_langs(engine: str) -> tuple[str, ...]:
    """`--to` languages `engine` speaks (the check_args per-engine rule)."""
    return tuple(r.code for r in SPEAK_LANGS if r.to and engine in r.engines)


def voice_codes() -> tuple[str, ...]:
    """Every language some built-in TTS engine voices, including follow-only ones such as de (doctor, voice)."""
    return tuple(r.code for r in SPEAK_LANGS if r.engines)
