"""#2188: tlwu-setup output (cli / packs / talk) follows TLWU_UI_LANG; en stays byte for byte."""
import pytest

from tinglongwu import i18n, i18n_setup
from tinglongwu_setup import cli, msg, packs


def test_every_key_exists_in_all_four_languages():
    assert tuple(i18n_setup.MESSAGES) == i18n.LANGS
    en = list(i18n_setup.MESSAGES["en"])
    for lang in i18n.LANGS:
        assert list(i18n_setup.MESSAGES[lang]) == en, lang
        assert all(i18n_setup.MESSAGES[lang][k].strip() for k in en)
    assert i18n.MESSAGES["ja"]["setup_pack_installed"] == i18n_setup.MESSAGES["ja"]["setup_pack_installed"]


def test_placeholders_match_english():
    import string
    f = string.Formatter()
    for k, en in i18n_setup.MESSAGES["en"].items():
        names = {n for _, n, _, _ in f.parse(en) if n}
        for lang in ("ru", "zh-TW", "ja"):
            got = {n for _, n, _, _ in f.parse(i18n_setup.MESSAGES[lang][k]) if n}
            assert got == names, (k, lang)


def _fake_packs(monkeypatch, tmp_path):
    monkeypatch.setattr(packs, "PACKS", {"ja": ["m1"]})
    monkeypatch.setattr(packs, "missing", lambda lang, mdir: ["m1"])
    monkeypatch.setattr(packs, "pack_size_mb", lambda lang: 12)
    return tmp_path


@pytest.mark.parametrize("lang,word", [("ru", "отсутствует"), ("ja", "未インストール"), ("zh-TW", "缺少")])
def test_list_packs_prints_in_the_ui_language(monkeypatch, tmp_path, capsys, lang, word):
    monkeypatch.setenv("TLWU_UI_LANG", lang)
    packs.list_packs(_fake_packs(monkeypatch, tmp_path))
    assert word in capsys.readouterr().out


@pytest.mark.parametrize("lang,word", [("ru", "tlwu-setup нужна сеть"), ("ja", "ネットワークが必要"), ("zh-TW", "需要網路")])
def test_offline_refusal_in_each_language(monkeypatch, capsys, lang, word):
    monkeypatch.setenv("TLWU_UI_LANG", lang)
    monkeypatch.setenv("TLWU_OFFLINE", "1")
    assert cli.main(["--deps"]) == 2
    assert word in capsys.readouterr().err


@pytest.mark.parametrize("lang,word", [("ru", "небезопасный"), ("ja", "安全でない"), ("zh-TW", "不安全")])
def test_unsafe_pack_path_exit_text(monkeypatch, tmp_path, lang, word):
    import zipfile
    monkeypatch.setenv("TLWU_UI_LANG", lang)
    z = tmp_path / "b.zip"
    with zipfile.ZipFile(z, "w") as f:
        f.writestr("../evil", "x")
    with pytest.raises(SystemExit) as e:
        cli.safe_extract(z, tmp_path / "out")
    assert word in str(e.value)


def test_english_is_unchanged(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("TLWU_UI_LANG", "en")
    packs.list_packs(_fake_packs(monkeypatch, tmp_path))
    assert capsys.readouterr().out == "ja  missing (~12 MB): m1\n"
    monkeypatch.setenv("TLWU_OFFLINE", "1")
    cli.main(["--deps"])
    assert capsys.readouterr().err == ("TLWU_OFFLINE=1: tlwu-setup needs the network and refuses to run. Add --online "
                                       "to allow it (or unset TLWU_OFFLINE).\n")
    with pytest.raises(SystemExit) as e:
        packs.export("xx", tmp_path / "o.zip", tmp_path)
    assert str(e.value) == "unknown language pack(s): ['xx']; available: ja"


def test_locale_fallback_and_unknown_language(monkeypatch):
    monkeypatch.delenv("TLWU_UI_LANG", raising=False)
    monkeypatch.setenv("LANG", "ja_JP.UTF-8")
    monkeypatch.delenv("LC_ALL", raising=False)
    monkeypatch.delenv("LC_MESSAGES", raising=False)
    assert msg.lang() == "ja"
    monkeypatch.setenv("TLWU_UI_LANG", "fr")
    assert msg.lang() == "en"
