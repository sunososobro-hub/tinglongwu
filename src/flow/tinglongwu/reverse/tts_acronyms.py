"""#2073: respell engineering acronyms before English TTS so the voice says them the way engineers do.

The map is the data file data/tts-acronyms-en.txt (ACRONYM<TAB>respelling, one per line, `#` comments), so
contributors add terms without touching code. Text without a listed acronym is returned unchanged."""
from __future__ import annotations

import re
from functools import lru_cache

from tinglongwu.paths import DATA_DIR

MAP_PATH = DATA_DIR / "tts-acronyms-en.txt"


def parse_map(text: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for line in text.splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        key, sep, val = line.partition("\t")
        if sep and key.strip() and val.strip():
            out.setdefault(key.strip(), val.strip())
    return out


@lru_cache(maxsize=1)
def load_map() -> dict[str, str]:
    try:
        return parse_map(MAP_PATH.read_text("utf-8"))
    except OSError:
        return {}


def build_regex(mapping: dict[str, str]):
    if not mapping:
        return None
    keys = sorted(mapping, key=len, reverse=True)
    return re.compile(r"(?<![A-Za-z0-9])(?:" + "|".join(re.escape(k) for k in keys) + r")(?![A-Za-z0-9])")


def respell(text: str, lang: str | None = "en", mapping: dict[str, str] | None = None) -> str:
    """Respell listed acronyms (whole word, case-sensitive; `KASAN's` and `DFS,` match). English only."""
    if lang not in (None, "en") or not text:
        return text
    mapping = load_map() if mapping is None else mapping
    rx = build_regex(mapping)
    return rx.sub(lambda m: mapping[m.group(0)], text) if rx else text
