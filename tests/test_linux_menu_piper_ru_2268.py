"""#2268: the Linux menu counts an installed Piper Russian voice as "Russian voice present"."""
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
MENU = ROOT / "scripts" / "linux_menu.sh"


def _block() -> str:
    # the real Russian-voice check + prompt, cut out of the menu (from have_vosk() up to LISTEN_LANG)
    txt = MENU.read_text("utf-8")
    return txt[txt.index("have_vosk() {"):txt.index("LISTEN_LANG=")]


def _run(tmp_path, vosk: bool, piper: bool, answers: str = "") -> tuple[str, list[str]]:
    models = tmp_path / "models"
    models.mkdir()
    if vosk:
        (models / "vosk-model-tts-ru-0.7-multi").mkdir()
    if piper:
        d = models / "piper-ru_RU-dmitri-medium"
        d.mkdir()
        (d / "v.onnx").write_bytes(b"x")
        (d / "v.onnx.json").write_text("{}")
    log = tmp_path / "log"
    script = f"""
m() {{ echo "SHOWN $1" >> "{log}"; }}
mp() {{ echo "$1"; }}
tlwu-setup() {{ echo "SETUP $*" >> "{log}"; }}
mode=2; SPEAK=ru; FOLLOW_LANGS=""; VOSK_MODEL="{tmp_path}/none"
{_block()}
echo "MODEL=$VOSK_MODEL OFF=$VOSK_OFF" >> "{log}"
"""
    env = {**os.environ, "TLWU_MODELS": str(models), "PYTHONPATH": str(ROOT / "src" / "core"), "PATH": os.environ["PATH"]}
    # `python` in the menu must be the interpreter running this test
    bindir = tmp_path / "bin"
    bindir.mkdir()
    (bindir / "python").symlink_to(sys.executable)
    env["PATH"] = f"{bindir}:{env['PATH']}"
    subprocess.run(["bash", "-c", script], input=answers, text=True, env=env, check=True, capture_output=True)
    lines = log.read_text().splitlines() if log.exists() else []
    return lines[-1], lines[:-1]


def test_vosk_only_no_prompt(tmp_path):
    last, rest = _run(tmp_path, vosk=True, piper=False)
    assert rest == [] and "OFF=0" in last


def test_piper_only_no_prompt_and_model_is_piper_dir(tmp_path):
    last, rest = _run(tmp_path, vosk=False, piper=True)
    assert rest == [] and "OFF=0" in last and "piper-ru_RU-dmitri-medium" in last


def test_both_no_prompt(tmp_path):
    last, rest = _run(tmp_path, vosk=True, piper=True)
    assert rest == [] and "OFF=0" in last


def test_neither_offers_piper_first_then_licence_warning_for_vosk(tmp_path):
    last, rest = _run(tmp_path, vosk=False, piper=False, answers="n\nn\n")
    assert rest == ["SHOWN M_VOSK_LICENSE", "SHOWN M_VOSK_OPTIN"] and "OFF=1" in last  # Piper asked first, then Vosk with its licence warning


def test_neither_yes_to_piper_runs_piper_setup_without_licence_warning(tmp_path):
    _, rest = _run(tmp_path, vosk=False, piper=False, answers="y\n")
    assert rest[0] == "SETUP --piper-ru" and "SHOWN M_VOSK_LICENSE" in rest  # fake setup installs nothing -> falls back


@pytest.mark.parametrize("ui", ["en", "zh-TW", "ru", "ja"])
def test_piper_prompt_in_every_menu_language(ui):
    out = subprocess.run(["bash", "-c", f'. "{ROOT}/scripts/i18n/{ui}.sh"; printf %s "$M_ASK_PIPER_RU"'],
                         capture_output=True, text=True, check=True).stdout
    assert "[y/N]" in out and "Piper" in out


def test_menu_still_parses():
    assert subprocess.run(["bash", "-n", str(MENU)]).returncode == 0
