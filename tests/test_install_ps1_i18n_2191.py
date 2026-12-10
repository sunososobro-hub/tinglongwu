"""#2191: install.ps1 step titles come from scripts/i18n/<lang>.psd1 (INST_STEP1..8) for ru / ja."""
from __future__ import annotations

import re
import shutil
from pathlib import Path

import pytest
from _pwsh import run_pwsh

ROOT = Path(__file__).resolve().parents[1]
I18N = ROOT / "scripts" / "i18n"
PWSH = shutil.which("pwsh")
LANGS = ["en", "ru", "zh-TW", "ja"]
KEYS = [f"INST_STEP{n}" for n in range(1, 9)] + [f"INST_DIE{n}" for n in range(1, 7)] \
    + [f"INST_WARN{n}" for n in range(1, 16)]


def _keys(lang: str) -> dict[str, str]:
    text = (I18N / f"{lang}.psd1").read_text("utf-8-sig")
    return dict(re.findall(r"^\s*(INST_\w+) = '(.*)'\s*$", text, re.M))


@pytest.mark.parametrize("lang", LANGS)
def test_every_inst_key_exists_in_all_four_files(lang):
    got = _keys(lang)
    assert list(got) == KEYS
    assert all(v.strip() for v in got.values())


def test_ru_and_ja_titles_are_translated():
    en = _keys("en")
    for lang in ("ru", "ja"):
        got = _keys(lang)
        assert all(got[k] != en[k] for k in KEYS), lang


def test_en_titles_match_the_step_calls_in_install_ps1():
    text = (ROOT / "scripts" / "install.ps1").read_text("utf-8-sig")
    en = _keys("en")
    for n in range(1, 9):
        m = re.search(rf"^Step {n} '[^']*' '([^']*)'", text, re.M)
        assert m and m.group(1) == en[f"INST_STEP{n}"], n


def _func() -> str:
    text = (ROOT / "scripts" / "install.ps1").read_text("utf-8-sig")
    m = re.search(r"^function Get-InstText.*?^\}\n", text, re.S | re.M)
    assert m
    return m.group(0)


@pytest.mark.skipif(PWSH is None, reason="pwsh not installed")
@pytest.mark.parametrize("lang,expect", [("ru", _keys("ru")["INST_STEP1"]), ("ja", _keys("ja")["INST_STEP1"]),
                                         ("en", "FALLBACK"), ("zh-TW", "FALLBACK")])
def test_get_inst_text_runs_in_pwsh(lang, expect):
    script = f"$Root = '{ROOT}'; $Lang = '{lang}'\n{_func()}\nWrite-Output (Get-InstText 'INST_STEP1' 'FALLBACK')"
    r = run_pwsh(["-Command", script], pwsh=PWSH, text=True, encoding="utf-8", timeout=120)
    assert r.returncode == 0, r.stdout + r.stderr
    assert r.stdout.strip() == expect


def _die_func() -> str:
    text = (ROOT / "scripts" / "install.ps1").read_text("utf-8-sig")
    m = re.search(r"^function Die.*?^\}\n", text, re.S | re.M)
    assert m
    return m.group(0)


def test_every_die_call_names_a_key_present_in_en():
    text = (ROOT / "scripts" / "install.ps1").read_text("utf-8-sig")
    used = re.findall(r"Die .*?'(INST_DIE\d+)'", text)
    assert used == [f"INST_DIE{n}" for n in range(1, 7)]


@pytest.mark.skipif(PWSH is None, reason="pwsh not installed")
@pytest.mark.parametrize("lang", ["ru", "ja", "en"])
def test_die_prints_localized_text_in_pwsh(lang):
    script = (f"$Root = '{ROOT}'; $Lang = '{lang}'\n{_func()}\n"
              "function Loc($zh, $en, $both = $null) { if ($Lang -like 'zh*') { return $zh } return $en }\n"
              f"{_die_func()}\nDie 'ZH' 'EN-FALLBACK' 'INST_DIE5' @('http://x.test')")
    r = run_pwsh(["-Command", script], pwsh=PWSH, text=True, encoding="utf-8", timeout=120)
    assert r.returncode == 1, r.stdout + r.stderr
    if lang == "en":
        assert "EN-FALLBACK" in r.stdout
    else:
        want = _keys(lang)["INST_DIE5"].replace("{0}", "http://x.test")
        assert want in r.stdout


def test_every_warn_call_names_a_key_in_order_and_keeps_its_placeholders():
    text = (ROOT / "scripts" / "install.ps1").read_text("utf-8-sig")
    used = re.findall(r"Warn .*?'(INST_WARN\d+)'", text)
    assert used == [f"INST_WARN{n}" for n in range(1, 16)]
    en = _keys("en")
    for lang in ("ru", "ja", "zh-TW"):
        got = _keys(lang)
        for n in range(1, 16):
            k = f"INST_WARN{n}"
            assert sorted(re.findall(r"\{\d\}", got[k])) == sorted(re.findall(r"\{\d\}", en[k])), (lang, k)


def _warn_func() -> str:
    text = (ROOT / "scripts" / "install.ps1").read_text("utf-8-sig")
    m = re.search(r"^function Test-InstLoc.*?^function Warn.*?^\}\n", text, re.S | re.M)
    assert m
    return m.group(0)


@pytest.mark.skipif(PWSH is None, reason="pwsh not installed")
@pytest.mark.parametrize("lang", ["ru", "ja", "en"])
def test_warn_prints_localized_text_in_pwsh(lang):
    script = (f"$Root = '{ROOT}'; $Lang = '{lang}'; $Warnings = New-Object System.Collections.ArrayList\n{_func()}\n"
              f"{_warn_func()}\nWarn 'EN-FALLBACK' 'INST_WARN4' @('http://x.test')")
    r = run_pwsh(["-Command", script], pwsh=PWSH, text=True, encoding="utf-8", timeout=120)
    assert r.returncode == 0, r.stdout + r.stderr
    if lang == "en":
        assert "EN-FALLBACK" in r.stdout
    else:
        assert _keys(lang)["INST_WARN4"].replace("{0}", "http://x.test") in r.stdout
