"""#2424: the languages the user wants to understand, and the recognizer recommended for each of them.

Standard library only and no package imports, so tlwu-setup (which never imports `tinglongwu`) can load this file by
path, as tinglongwu_setup/msg.py does with i18n_setup.py. Nothing here downloads; `tlwu --asr-engine auto` (the default)
follows the table (#2431).

The answer shares chosen_langs.json in the models folder with the installer's language question:
  "langs"   packs the user agreed to download in tlwu-setup; written by setup only
  "listen"  the answer given in the app; setup ignores it, so it can never start a download
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import NamedTuple


class Recognizers(NamedTuple):
    recommended: str
    fallback: str


WHISPER = "whisper"  # the general model
GIGAAM = "gigaam"  # GigaAM v3, Russian only (the `--asr-engine` name)

# The one table: to recommend a dedicated model for a language, add its row here.
DEDICATED = {
    "ru": Recognizers(GIGAAM, WHISPER),
}
GENERAL = Recognizers(WHISPER, WHISPER)

SAVED_FILE = "chosen_langs.json"  # keep in sync with tinglongwu_setup.packs.SAVED_FILE


def recognizers_for(lang: str) -> Recognizers:
    return DEDICATED.get(lang, GENERAL)


def _read(mdir: Path) -> dict:
    try:
        data = json.loads((Path(mdir) / SAVED_FILE).read_text("utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def saved(mdir: Path) -> list[str]:
    """The answer given in the app, else the one given at install time, else []."""
    data = _read(mdir)
    for key in ("listen", "langs"):
        v = data.get(key)
        if isinstance(v, list):
            langs = [x for x in v if isinstance(x, str) and x]
            if langs:
                return langs
    return []


def save(mdir: Path, langs: list[str]) -> bool:
    """Store the in-app answer and keep the installer's own entry as it is. False if the file cannot be written."""
    mdir = Path(mdir)
    f = mdir / SAVED_FILE
    tmp = f.with_name(SAVED_FILE + ".tmp")
    try:
        mdir.mkdir(parents=True, exist_ok=True)
        tmp.write_text(json.dumps({**_read(mdir), "listen": list(langs)}), "utf-8")
        os.replace(tmp, f)
    except OSError:
        return False
    return True


def should_ask(asked: bool, mdir: Path) -> bool:
    """Ask once: not after an answer or a skip, and not when the installer already asked."""
    return not asked and not saved(mdir)
