"""#2431: GigaAM v3 is the default for a Russian source, Whisper the fallback (no download, no sherpa-onnx)."""
import json

import pytest

from tinglongwu import asr_gigaam as g
from tinglongwu import cli, i18n
from tinglongwu.gui import core, ru_asr
from tinglongwu.settings import load_settings, save_settings


@pytest.fixture
def mdir(tmp_path):
    (tmp_path / g.MODEL_DIR).mkdir()
    for n in g.FILES:
        (tmp_path / g.MODEL_DIR / n).write_bytes(b"1 1\n")
    return tmp_path


def backend(argv, mdir, said):
    return cli.live_recognizer(cli.parse_args(argv), mdir, "cpu", select=lambda *a, **k: (object(), "cpu"),
                               vulkan=lambda: False, env={}, say=said.append)[1]


def test_russian_uses_gigaam_by_default(mdir, monkeypatch):
    monkeypatch.setattr(g, "_load", lambda paths, threads: object())
    for extra in ([], ["--quality", "quality"], ["--asr-engine", "auto", "--model", "small"]):
        assert backend(["--lang", "ru", *extra], mdir, []) == "gigaam"


@pytest.mark.parametrize("argv", [["--lang", "ru", "--asr-engine", "whisper"], ["--lang", "ru", "--model", "small"],
                                  ["--lang", "en"], ["--lang", "auto"], []])
def test_whisper_choice_and_other_languages_never_try_gigaam(mdir, monkeypatch, argv):
    monkeypatch.setattr(g, "make", lambda *a, **k: 1 / 0)
    said = []
    assert backend(argv, mdir, said) == "cpu" and len(said) == 1


def test_without_the_pack_whisper_runs_and_the_command_is_named(tmp_path):
    said = []
    assert backend(["--lang", "ru"], tmp_path, said) == "cpu"
    assert g.SETUP in said[0] and "uses Whisper" in said[0]


def test_a_failed_load_falls_back_with_the_reason(mdir, monkeypatch):
    def bad(paths, threads):
        raise RuntimeError("bad onnx")
    monkeypatch.setattr(g, "_load", bad)
    said = []
    assert backend(["--lang", "ru"], mdir, said) == "cpu" and "bad onnx" in said[0]


def test_window_keeps_an_explicit_choice_even_with_manual_quality():
    for value, engine in ((None, "auto"), (True, "gigaam"), (False, "whisper")):
        s = dict(core.DEFAULTS, lang="ru", quality="manual", ru_asr=value)
        a = cli.parse_args(core.settings_to_argv(s))
        assert a.asr_engine == engine and cli.wants_gigaam(a) is (value is not False)


def test_saved_false_is_a_choice_only_with_the_add_on(mdir, tmp_path_factory):
    empty = tmp_path_factory.mktemp("empty")
    assert ru_asr.saved_choice(False, empty) is None and ru_asr.saved_choice(False, mdir) is False
    assert ru_asr.switch_on(None, mdir) and not ru_asr.switch_on(False, mdir) and not ru_asr.switch_on(None, empty)


def test_setting_round_trip(tmp_path):
    f = tmp_path / "gui.json"
    for v in (None, True, False):
        assert save_settings(dict(core.DEFAULTS, ru_asr=v), f) and load_settings(f, gpu=lambda: False)["ru_asr"] is v
    f.write_text(json.dumps({"ru_asr": 1}), "utf-8")
    assert load_settings(f, gpu=lambda: False)["ru_asr"] is None


@pytest.mark.parametrize("lang", i18n.LANGS)
def test_window_notice_is_plain(lang):
    text = i18n.MESSAGES[lang]["ru_asr_fallback"]
    assert not any(w in text for w in ("GigaAM", "Whisper", "sherpa"))
