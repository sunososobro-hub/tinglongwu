"""#2190: mac_install.sh prints its post-clone lines from scripts/i18n/<lang>.sh (M_INST_* keys)."""
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
I18N = ROOT / "scripts" / "i18n"
LANGS = ["en", "ru", "zh-TW", "ja"]
KEY_RE = re.compile(r"^(M_INST_[A-Z0-9_]+)=", re.M)
BASH = shutil.which("bash")
pytestmark = pytest.mark.skipif(BASH is None, reason="needs bash")


def _keys(lang):
    return KEY_RE.findall((I18N / f"{lang}.sh").read_text(encoding="utf-8"))


def test_every_inst_key_exists_in_all_four_files():
    base = _keys("en")
    assert len(base) >= 16
    for lang in LANGS:
        assert sorted(_keys(lang)) == sorted(base), lang


def test_every_inst_key_is_used_by_the_installer():
    src = (ROOT / "scripts" / "mac_install.sh").read_text(encoding="utf-8")
    for key in _keys("en"):
        assert f"im {key} " in src, key


def _run(lang, call, home):
    # source the installer functions only (TLWU_SOURCE_ONLY), load the i18n like step 4 does, then call a function
    script = (
        'set -u; TLWU_SOURCE_ONLY=1 . scripts/mac_install.sh; . scripts/tlwu_common.sh; tlwu_load_i18n; ' + call
    )
    env = {"PATH": "/usr/bin:/bin", "HOME": str(home), "TLWU_UI_LANG": lang, "TLWU_CONFIG_DIR": str(home / "cfg")}
    return subprocess.run([BASH, "-c", script], cwd=ROOT, env=env, capture_output=True, text=True, timeout=60)


@pytest.mark.parametrize("lang", LANGS)
def test_converted_lines_follow_ui_lang(lang, tmp_path):
    expect = {}
    for line in (I18N / f"{lang}.sh").read_text(encoding="utf-8").splitlines():
        m = re.match(r"M_INST_(STEP7|BH2_OK|WARN_TAG)='(.*)'$", line)
        if m:
            expect[m.group(1)] = m.group(2)
    r = _run(lang, 'say "$(im M_INST_STEP7 x)"; info "$(im M_INST_BH2_OK x)"; warn "w"', tmp_path)
    assert r.returncode == 0, r.stderr
    assert expect["STEP7"] in r.stdout and expect["BH2_OK"] in r.stdout
    assert expect["WARN_TAG"] in r.stderr
    assert "x" not in r.stdout.replace(expect["STEP7"], "").replace(expect["BH2_OK"], "").replace("==>", "").strip()


def test_russian_run_prints_russian_and_en_prints_english(tmp_path):
    ru = _run("ru", 'say "$(im M_INST_STEP8 x)"', tmp_path).stdout
    en = _run("en", 'say "$(im M_INST_STEP8 x)"', tmp_path).stdout
    assert "Проверка аудиоустройств" in ru
    assert "Checking audio devices" in en


def test_format_args_and_missing_key_default(tmp_path):
    r = _run("ja", 'im M_INST_NO_BIN_DIR "d %s" /x/y; echo; im M_INST_NOPE "fallback %s" z', tmp_path)
    assert r.stdout.splitlines() == ["/x/y を作成できません", "fallback z"]


def test_die_uses_translated_tags_and_exits_1(tmp_path):
    r = _run("ru", '(die "boom") ; echo rc=$?', tmp_path)
    assert "[ошибка] boom" in r.stderr and "Просто вставьте команду" in r.stderr
    assert "rc=1" in r.stdout


def test_no_home_writes(tmp_path):
    _run("ru", 'say "$(im M_INST_STEP7 x)"; warn w', tmp_path)
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("lang,want", [("en", "Downloading x.onnx (about 7 MB)"), ("ru", "Загрузка x.onnx (около 7 МБ)"),
                                       ("ja", "x.onnx をダウンロード中（約 7 MB）"), ("zh-TW", "下載 x.onnx（約 7 MB）")])
def test_part2_download_line_and_args_per_language(lang, want, tmp_path):
    r = _run(lang, 'info "$(im M_INST_MODEL_DL x x.onnx 7)"', tmp_path)
    assert r.returncode == 0, r.stderr
    assert want in r.stdout


def test_part2_die_message_is_translated_and_no_chinese_leaks_in_en(tmp_path):
    r = _run("en", '(die "$(im M_INST_SETUP_FAIL x)"); echo rc=$?', tmp_path)
    assert "tlwu-setup could not download the models" in r.stderr and "rc=1" in r.stdout
    assert not re.search(r"[一-鿿]", r.stderr)
