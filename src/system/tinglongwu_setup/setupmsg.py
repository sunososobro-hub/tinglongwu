"""tlwu-setup UI text in the UI language (#2189). setup never imports `tinglongwu` (that installs the network guard),
so the pure-data topic module is loaded from its file instead. Language: TLWU_UI_LANG, else the OS locale, else en.
A topic file that cannot be found leaves the key name (never a crash in the middle of a download)."""
from __future__ import annotations

import importlib.util
import os
from functools import cache
from pathlib import Path

_HERE = Path(__file__).resolve().parent


def ui_lang(env=None) -> str:
    env = os.environ if env is None else env
    raw = env.get("TLWU_UI_LANG", "").strip()
    if not raw or raw == "auto":
        raw = next((env[k] for k in ("LC_ALL", "LC_MESSAGES", "LANG") if env.get(k)), "")
    raw = raw.lower().replace("_", "-")
    if raw.startswith("ru"):
        return "ru"
    if raw.startswith("ja"):
        return "ja"
    return "zh-TW" if raw.startswith("zh") else "en"


@cache
def _table(topic: str) -> dict:
    for d in (_HERE.parent / "tinglongwu", _HERE / "tinglongwu", _HERE):
        f = d / f"{topic}.py"
        if f.is_file():
            spec = importlib.util.spec_from_file_location(f"_tlwu_msg_{topic}", f)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            return mod.MESSAGES
    return {}


def t(topic: str, key: str, /, **kw) -> str:
    tables = _table(topic)
    s = (tables.get(ui_lang()) or {}).get(key) or (tables.get("en") or {}).get(key) or key
    return s.format(**kw) if kw else s
