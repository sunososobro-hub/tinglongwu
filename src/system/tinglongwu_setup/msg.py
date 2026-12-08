"""#2188: tlwu-setup output in the UI language. The text lives in tinglongwu/i18n_setup.py, loaded here by file path:
setup never imports the `tinglongwu` package (its offline guard blocks the network). UI language: env TLWU_UI_LANG,
else the OS locale (LC_ALL / LC_MESSAGES / LANG), else en."""
from __future__ import annotations

import importlib.util
import os
import re
from pathlib import Path

_FILE = Path(__file__).resolve().parent.parent / "tinglongwu" / "i18n_setup.py"
_table: dict[str, dict[str, str]] | None = None


def _messages() -> dict[str, dict[str, str]]:
    global _table
    if _table is None:
        try:
            spec = importlib.util.spec_from_file_location("_tlwu_i18n_setup", _FILE)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            _table = mod.MESSAGES
        except Exception:  # noqa: BLE001  # a missing / broken file must never stop setup: fall back to key text
            _table = {}
    return _table


def lang(env=None) -> str:
    env = os.environ if env is None else env
    tag = (env.get("TLWU_UI_LANG") or "").strip()
    if not tag or tag == "auto":
        tag = next((env[k] for k in ("LC_ALL", "LC_MESSAGES", "LANG") if env.get(k)), "")
    t = tag.strip().lower().replace("_", "-")
    if t.startswith("ru"):
        return "ru"
    if re.match(r"ja(?![a-z])", t):
        return "ja"
    if t.startswith("zh"):
        return "zh-TW"
    return "en"


def t(key: str, **kw) -> str:
    table = _messages()
    s = table.get(lang(), {}).get(key) or table.get("en", {}).get(key) or key
    return s.format(**kw) if kw else s
