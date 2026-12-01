"""#2109: the Linux menu prints the G (GUI) line once, and each i18n file defines M_OPT_GUI once."""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
pytestmark = pytest.mark.skipif(sys.platform == "win32" or not shutil.which("bash"), reason="needs bash")


def _menu(tmp_path: Path, lang: str) -> str:
    """Run the real menu (stdin at EOF) in a throw-away tree: copied scripts, symlinked src, empty venv."""
    (tmp_path / ".venv" / "bin").mkdir(parents=True)
    (tmp_path / ".venv" / "bin" / "activate").write_text("")
    (tmp_path / "home").mkdir()
    shutil.copytree(ROOT / "scripts", tmp_path / "scripts")
    (tmp_path / "src").symlink_to(ROOT / "src")
    pypath = os.pathsep.join(str(p) for p in sorted((ROOT / "src").iterdir()) if p.is_dir())
    env = {"PATH": os.environ["PATH"], "HOME": str(tmp_path / "home"), "TLWU_NO_UPDATE": "1", "TLWU_UI_LANG": lang,
           "PYTHONPATH": pypath}
    r = subprocess.run(["bash", "scripts/linux_menu.sh"], cwd=tmp_path, env=env, stdin=subprocess.DEVNULL,
                       capture_output=True, text=True, timeout=60)
    return r.stdout


@pytest.mark.parametrize("lang", ["en", "ja", "ru", "zh-TW"])
def test_menu_shows_the_g_line_exactly_once(tmp_path, lang):
    out = _menu(tmp_path, lang)
    assert len([ln for ln in out.splitlines() if ln.startswith("  G)")]) == 1, out


def test_each_i18n_file_defines_m_opt_gui_once():
    files = sorted((ROOT / "scripts" / "i18n").glob("*.sh"))
    assert files
    for f in files:
        assert len(re.findall(r"^M_OPT_GUI=", f.read_text("utf-8"), re.M)) == 1, f.name
