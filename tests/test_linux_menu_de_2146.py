"""#2146: the Linux menu accepts German (de) and tells the user how to get the German voice."""
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
MENU = ROOT / "scripts" / "linux_menu.sh"


def _speak_ok(lang: str) -> int:
    # run the real speak_ok function: pull its one-line definition out of the menu and call it in bash
    line = next(ln for ln in MENU.read_text("utf-8").splitlines() if ln.startswith("speak_ok()"))
    return subprocess.run(["bash", "-c", f'{line}\nspeak_ok "{lang}"']).returncode


@pytest.mark.parametrize("lang,rc", [("de", 0), ("auto", 0), ("en", 0), ("ru", 0), ("ja", 0), ("fr", 1), ("ko", 1)])
def test_speak_ok(lang, rc):
    assert _speak_ok(lang) == rc


@pytest.mark.parametrize("ui", ["en", "zh-TW", "ru", "ja"])
def test_missing_voice_hint_in_every_menu_language(ui):
    out = subprocess.run(["bash", "-c", f'. "{ROOT}/scripts/i18n/{ui}.sh"; printf %s "$M_NO_PIPER_DE"'],
                         capture_output=True, text=True, check=True).stdout
    assert "tlwu-setup --piper-de" in out


def test_menu_still_parses():
    assert subprocess.run(["bash", "-n", str(MENU)]).returncode == 0
