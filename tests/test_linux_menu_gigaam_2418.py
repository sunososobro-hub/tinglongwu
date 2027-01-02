"""#2418: the Linux menu offers GigaAM (key R) for a Russian source: the real menu runs with fake tlwu / tlwu-setup."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
pytestmark = pytest.mark.skipif(not sys.platform.startswith("linux") or not shutil.which("bash"), reason="the Linux menu")

GIGAAM_FILES = ("encoder.int8.onnx", "decoder.onnx", "joiner.onnx", "tokens.txt")


def _exe(path: Path, body: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/usr/bin/env bash\n" + body, "utf-8")
    path.chmod(0o755)


class Menu:
    """A throw-away tree: copied scripts, symlinked src, fake model files and commands; `log` records what ran."""

    def __init__(self, tmp: Path):
        self.tmp, self.log, self.models = tmp, tmp / "log", tmp / "models"
        (tmp / ".venv" / "bin").mkdir(parents=True)
        (tmp / ".venv" / "bin" / "activate").write_text("")
        shutil.copytree(ROOT / "scripts", tmp / "scripts")
        (tmp / "src").symlink_to(ROOT / "src")
        hymt = self.models / "hymt2-1.8b" / "Hy-MT2-1.8B-Q4_K_M.gguf"
        hymt.parent.mkdir(parents=True)
        hymt.write_bytes(b"x")
        (tmp / "vosk").mkdir()
        _exe(tmp / "tts-python", "exit 0\n")
        for n in ("kokoro-v1.0.int8.onnx", "voices-v1.0.bin"):
            (tmp / "kokoro").mkdir(exist_ok=True)
            (tmp / "kokoro" / n).write_bytes(b"x")
        _exe(tmp / "bin" / "tlwu", f'echo "RUN tlwu $*" >> "{self.log}"\n')
        _exe(tmp / "bin" / "tlwu-setup", f'''echo "SETUP $*" >> "{self.log}"
[ "$*" = "--gigaam-ru" ] || exit 0
[ -z "${{FAKE_SETUP_FAILS:-}}" ] || exit 1
mkdir -p "{self.models}/gigaam-v3-ru"
for f in {" ".join(GIGAAM_FILES)}; do echo x > "{self.models}/gigaam-v3-ru/$f"; done
''')
        # the speak side is `python -m tinglongwu.reverse.proto`, and llama-cpp-python is not needed here
        _exe(tmp / "bin" / "python", f'''case "$*" in
  *tinglongwu.reverse.proto*) echo "RUN proto $*" >> "{self.log}"; exit 0 ;;
  *import_llama*) exit 0 ;;
esac
exec "{sys.executable}" "$@"
''')
        self.runtime(True)
        # bash prints a `read -p` prompt only on a terminal: echo it, so the test sees what the menu asks
        (tmp / "show_prompts").write_text(
            'read() { local _a=("$@") _i; for ((_i = 0; _i < ${#_a[@]}; _i++)); do\n'
            '  [ "${_a[_i]}" != "-rp" ] || printf \'%s\\n\' "${_a[_i+1]}"; done; builtin read "$@"; }\n')

    def model(self) -> None:
        d = self.models / "gigaam-v3-ru"
        d.mkdir(exist_ok=True)
        for n in GIGAAM_FILES:
            (d / n).write_bytes(b"x")

    def runtime(self, ok: bool) -> None:  # a stand-in sherpa_onnx that imports, or fails to
        d = self.tmp / "fakepkg" / "sherpa_onnx"
        d.mkdir(parents=True, exist_ok=True)
        (d / "__init__.py").write_text("" if ok else "raise ImportError('not here')\n")

    def run(self, *answers: str, lang: str = "ru", ui: str = "en", **env_extra: str) -> str:
        pypath = os.pathsep.join([str(self.tmp / "fakepkg"), *(str(p) for p in sorted((ROOT / "src").iterdir()) if p.is_dir())])
        env = {"PATH": f"{self.tmp / 'bin'}:{os.environ['PATH']}", "HOME": str(self.tmp), "PYTHONPATH": pypath,
               "TLWU_NO_UPDATE": "1", "TLWU_UI_LANG": ui, "TLWU_LANG": lang, "TLWU_MODELS": str(self.models),
               "TLWU_CONFIG_DIR": str(self.tmp / "cfg"), "VOSK_MODEL": str(self.tmp / "vosk"),
               "KOKORO_PY": str(self.tmp / "tts-python"), "KOKORO_MODEL": str(self.tmp / "kokoro"),
               "BASH_ENV": str(self.tmp / "show_prompts"), **env_extra}
        self.log.unlink(missing_ok=True)
        r = subprocess.run(["bash", "scripts/linux_menu.sh"], cwd=self.tmp, env=env, capture_output=True, text=True,
                           input="".join(a + "\n" for a in answers), timeout=120)
        return r.stdout + r.stderr

    def ran(self, prefix: str) -> list[str]:
        lines = self.log.read_text().splitlines() if self.log.exists() else []
        return [ln for ln in lines if ln.startswith(prefix)]

    def saved(self) -> str:
        f = self.tmp / "cfg" / "config"
        return f.read_text() if f.exists() else ""


LISTEN = ("3", "", "", "", "")  # listen only; no save / record / extras
MEETING = ("1", "", "", "m", "")  # meeting; no save / record; gender male


def _option_lines(out: str) -> list[str]:
    return [ln for ln in out.splitlines() if ln.startswith("  R)")]


@pytest.mark.parametrize("ui, words", [("en", "Better Russian, fewer misheard words: off"),
                                       ("ru", "меньше ошибок в словах: выкл"), ("zh-TW", "聽錯的字更少：關"),
                                       ("ja", "聞き間違いが減ります：オフ")])
def test_option_in_every_menu_language_for_a_russian_source(tmp_path, ui, words):
    lines = _option_lines(Menu(tmp_path).run(ui=ui))
    assert len(lines) == 1 and words in lines[0], lines


@pytest.mark.parametrize("lang", ["en", "ja", "de", "auto"])
def test_no_option_and_no_flag_for_other_sources_even_when_saved(tmp_path, lang):
    m = Menu(tmp_path)
    m.model()
    (tmp_path / "cfg").mkdir()
    (tmp_path / "cfg" / "config").write_text("ru_asr=gigaam\n")
    out = m.run("r", *LISTEN, lang=lang)
    assert _option_lines(out) == [] and "No such option" in out
    assert m.ran("RUN tlwu") and "--asr-engine" not in m.ran("RUN tlwu")[0], out


def test_without_the_model_whisper_is_named_explicitly(tmp_path):
    m = Menu(tmp_path)
    out = m.run(*LISTEN)
    assert "--asr-engine whisper" in m.ran("RUN tlwu")[0], out
    assert "ru_asr" not in m.saved()


def test_installed_model_is_the_default_and_r_switches_it_off(tmp_path):
    m = Menu(tmp_path)
    m.model()
    m.runtime(True)
    out = m.run(*LISTEN)
    assert "--lang ru --asr-engine gigaam" in m.ran("RUN tlwu")[0], out
    assert "ru_asr" not in m.saved() and not m.ran("SETUP --gigaam-ru")
    m.run("r", *LISTEN)
    assert "--asr-engine whisper" in m.ran("RUN tlwu")[0] and "ru_asr=whisper" in m.saved()
    m.run(*LISTEN)  # next start: remembered
    assert "--asr-engine whisper" in m.ran("RUN tlwu")[0]
    m.run("r", *LISTEN)
    assert "--asr-engine gigaam" in m.ran("RUN tlwu")[0] and "ru_asr=gigaam" in m.saved()


def test_meeting_mode_gets_the_flag_on_the_listen_side_only(tmp_path):
    m = Menu(tmp_path)
    m.model()
    m.runtime(True)
    out = m.run(*MEETING)
    assert m.ran("RUN proto"), out
    speak, listen = m.ran("RUN proto")[0].split(" --listen ", 1)
    assert "--asr-engine" not in speak and "--lang ru --asr-engine gigaam" in listen


@pytest.mark.parametrize("model, runtime, mb", [(False, False, 189), (False, True, 170), (True, False, 19)])
def test_missing_pieces_say_the_size_and_yes_runs_the_setup(tmp_path, model, runtime, mb):
    m = Menu(tmp_path)
    if model:
        m.model()
    m.runtime(runtime)
    out = m.run("r", "y")
    assert f"about {mb} MB" in out and m.ran("SETUP --gigaam-ru") == ["SETUP --gigaam-ru"], out
    assert "ru_asr=gigaam" in m.saved()


@pytest.mark.parametrize("answers, env", [(("r", "n"), {}), (("r", ""), {}), (("r", "y"), {"FAKE_SETUP_FAILS": "1"}),
                                          (("r",), {"TLWU_OFFLINE": "1"})])
def test_declined_failed_or_offline_stays_on_whisper(tmp_path, answers, env):
    m = Menu(tmp_path)
    out = m.run(*answers, *LISTEN, **env)
    assert "ru_asr" not in m.saved() and "--asr-engine whisper" in m.ran("RUN tlwu")[0], out
    assert len(m.ran("SETUP --gigaam-ru")) == (1 if env.get("FAKE_SETUP_FAILS") else 0)


def test_saved_choice_with_the_model_gone_offers_it_again(tmp_path):
    m = Menu(tmp_path)
    (tmp_path / "cfg").mkdir()
    (tmp_path / "cfg" / "config").write_text("ru_asr=gigaam\n")
    out = m.run("3", "y", "", "", "", "")
    assert "about 170 MB" in out and m.ran("SETUP --gigaam-ru")
    assert "--asr-engine gigaam" in m.ran("RUN tlwu")[0]
