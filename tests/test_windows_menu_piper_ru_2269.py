"""#2269: the Windows menu counts an installed Piper Russian voice (or the Vosk model) as "Russian voice present"."""
import itertools
import os
import re
import shutil
from pathlib import Path

import pytest

from _pwsh import run_pwsh

ROOT = Path(__file__).resolve().parent.parent
MENU = ROOT / "scripts" / "windows_menu.ps1"
PWSH = shutil.which("pwsh")


def _functions(*names: str) -> str:
    """The source of the named top-level functions of the menu script (brace matched)."""
    src = MENU.read_text("utf-8-sig")
    out = []
    for name in names:
        m = re.search(rf"^function {name} \{{", src, re.M)
        assert m, name
        depth, i = 0, m.end() - 1
        while True:
            depth += {"{": 1, "}": -1}.get(src[i], 0)
            i += 1
            if depth == 0:
                break
        out.append(src[m.start():i])
    return "\n".join(out)


@pytest.mark.skipif(PWSH is None, reason="pwsh not installed")
@pytest.mark.parametrize("vosk,piper", list(itertools.product([False, True], repeat=2)))
def test_ru_voice_check_vosk_piper_neither_both(tmp_path, vosk, piper):
    vdir, pdir = tmp_path / "vosk-model", tmp_path / "piper-ru"
    vdir.mkdir()
    pdir.mkdir()
    script = (
        # `$py` stands in for python: answers the two one-liners the functions run
        "$py = { $a = $args -join ' '\n"
        "  if ($a -match 'default_piper_ru') { if ($env:T_PIPER -eq '1') { $env:T_PDIR } else { '' } }\n"
        "  elseif ($a -match 'VOSK_TTS_RU_DIR') { '' } }\n"
        f"$script:voskModel = if ($env:T_VOSK -eq '1') {{ $env:T_VDIR }} else {{ Join-Path $env:T_VDIR 'missing' }}\n"
        + _functions("Test-Vosk", "Test-Piper", "Test-RuVoice")
        + "\nWrite-Host ('RU=' + [bool](Test-RuVoice) + ' PIPER=' + $script:piperRu)\n"
    )
    env = {**os.environ, "T_VOSK": str(int(vosk)), "T_PIPER": str(int(piper)), "T_VDIR": str(vdir), "T_PDIR": str(pdir),
           "POWERSHELL_TELEMETRY_OPTOUT": "1"}
    r = run_pwsh(["-Command", script], pwsh=PWSH, text=True, encoding="utf-8", timeout=120, env=env, cwd=str(ROOT))
    assert r.returncode == 0, r.stderr
    want = f"RU={vosk or piper} PIPER={pdir if piper and not vosk else ''}"
    if piper and vosk:  # Test-Vosk short-circuits: Piper is never probed when the Vosk model exists
        want = "RU=True PIPER="
    assert want in r.stdout


def test_prompt_offers_piper_first_and_vosk_only_when_neither():
    src = MENU.read_text("utf-8-sig")
    gate = src[src.index("-not (Test-RuVoice)"):src.index("$ruVosk =")]
    assert gate.index("ASK_PIPER") < gate.index("--piper-engine --piper-ru") < gate.index("VOSK_LICENSE") \
        < gate.index("ASK_VOSK") < gate.index("--vosk-tts-ru")
    assert "-not (Test-Vosk)" not in src  # the old Vosk-only gate is gone


@pytest.mark.parametrize("lang", ["en", "ja", "ru", "zh-TW"])
def test_ask_piper_string_in_every_language(lang):
    assert re.search(r"^\s*ASK_PIPER = '.*\[y/N\] '", (ROOT / f"scripts/i18n/{lang}.psd1").read_text("utf-8-sig"), re.M)
