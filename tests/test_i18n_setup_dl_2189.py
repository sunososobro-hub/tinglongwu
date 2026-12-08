"""#2189: tlwu-setup downloader / self-update / VB-Cable messages follow TLWU_UI_LANG (en / ru / zh-TW / ja)."""
import hashlib
import importlib.util
from pathlib import Path

import pytest

from tinglongwu_setup import downloader, selfupdate, setupmsg, vbcable

LANGS = ("en", "ru", "zh-TW", "ja")
TOPIC = Path(setupmsg.__file__).resolve().parent.parent / "tinglongwu" / "i18n_setup_dl.py"


def _messages():
    spec = importlib.util.spec_from_file_location("_topic_under_test", TOPIC)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.MESSAGES


def test_every_key_exists_in_all_four_languages():
    m = _messages()
    assert tuple(m) == LANGS
    for lang in LANGS:
        assert list(m[lang]) == list(m["en"]), lang
    assert "{key}" in m["en"]["dl_verified"]


def test_placeholders_match_english_in_every_language():
    import string

    m = _messages()
    names = lambda s: {f for _, f, _, _ in string.Formatter().parse(s) if f}  # noqa: E731
    for lang in LANGS:
        for k, v in m[lang].items():
            assert names(v) == names(m["en"][k]), (lang, k)


def test_topic_is_merged_into_runtime_i18n():
    from tinglongwu import i18n

    assert i18n_topic_keys() <= set(i18n.MESSAGES["ja"])


def i18n_topic_keys():
    return set(_messages()["en"])


def test_english_downloader_text_is_unchanged(monkeypatch, capsys):
    monkeypatch.setenv("TLWU_UI_LANG", "en")
    print(setupmsg.t("i18n_setup_dl", "dl_pinned", key="k", n=3))
    print(setupmsg.t("i18n_setup_dl", "dl_downloading", name="m.bin", mb=12))
    assert capsys.readouterr().out == "pinned k (3 files)\ndownloading m.bin (~12 MB)\n"


@pytest.mark.parametrize("lang,pinned,word", [("ru", "зафиксировано", "загрузка"), ("ja", "固定しました", "ダウンロード"),
                                              ("zh-TW", "已鎖定", "下載")])
def test_downloader_messages_in_language(monkeypatch, capsys, tmp_path, lang, pinned, word):
    monkeypatch.setenv("TLWU_UI_LANG", lang)
    d = tmp_path / "m"
    d.mkdir()
    (d / "a.bin").write_bytes(b"x")
    man = {}
    downloader.pin_or_verify(man, "mod", d, {})  # pinned
    downloader.pin_or_verify(man, "mod", d, {})  # verified
    out = capsys.readouterr().out
    assert out.startswith(pinned) and "pinned" not in out and "verified" not in out
    assert setupmsg.t("i18n_setup_dl", "dl_downloading", name="a", mb=1)[:12].count(word) == 1
    with pytest.raises(SystemExit) as e:
        downloader.pin_or_verify({"mod": {"files": {}}}, "mod", d, {})
    assert "SHA256" in str(e.value) and "Delete" not in str(e.value)


@pytest.mark.parametrize("lang,fragment", [("en", "FAIL offline (TLWU_OFFLINE=1)"), ("ru", "FAIL офлайн"),
                                           ("ja", "FAIL オフライン"), ("zh-TW", "FAIL 離線")])
def test_selfupdate_keeps_fail_token_and_translates_reason(monkeypatch, capsys, tmp_path, lang, fragment):
    monkeypatch.setenv("TLWU_UI_LANG", lang)
    monkeypatch.setenv("TLWU_OFFLINE", "1")
    assert selfupdate.main(["--download", str(tmp_path)]) == 1
    assert capsys.readouterr().out.startswith(fragment)


@pytest.mark.parametrize("lang,fragment", [("en", "FAIL SHA-256 mismatch: nothing was run"), ("ru", "FAIL SHA-256 не совпадает"),
                                           ("ja", "FAIL SHA-256 が一致しません"), ("zh-TW", "FAIL SHA-256 不符")])
def test_vbcable_messages_in_language(monkeypatch, capsys, tmp_path, lang, fragment):
    monkeypatch.setenv("TLWU_UI_LANG", lang)
    z = tmp_path / "p.zip"
    z.write_bytes(b"not a zip")
    assert vbcable.install(z, hashlib.sha256(b"other").hexdigest()) == 1
    assert capsys.readouterr().out.startswith(fragment)
    monkeypatch.setenv("TLWU_OFFLINE", "1")
    assert vbcable.main(["--download", str(tmp_path), "--url", "http://x/y", "--sha256", "ab"]) == 2
    assert capsys.readouterr().out.startswith("FAIL ")


def test_english_whisper_cpp_verify_text_is_unchanged(monkeypatch):
    monkeypatch.setenv("TLWU_UI_LANG", "en")
    assert setupmsg.t("i18n_setup_dl", "dl_verified", key="whisper-cpp-tiny", n=1) == "verified whisper-cpp-tiny (1 files)"
    assert setupmsg.t("i18n_setup_dl", "dl_mismatch_local", key="k", bad=["f"], path="P") == \
        "SHA256 MISMATCH for k: ['f'] - refusing. Delete P to re-download."
