"""#2192: one speak-language table feeds reverse/args.py (--to choices, --follow-langs, per-engine checks)."""
from types import SimpleNamespace

import pytest

from tinglongwu import speak_langs
from tinglongwu.reverse import args as rargs


def _choices(flag):
    for act in rargs.build_parser()._actions:
        if flag in act.option_strings:
            return list(act.choices)
    raise AssertionError(flag)


def _ns(**kw):
    base = dict(to="ru", src="zh", tts_engine="kokoro", tts_model="", no_tts=True, end_silence=None, follow_langs="en,ru",
                speaker=None, voice=None, vosk_model="")
    base.update(kw)
    return SimpleNamespace(**base)


def test_today_table_matches_old_hardcoded_lists():
    assert _choices("--to") == ["ru", "en", "ja", "zh", "follow"]
    assert speak_langs.follow_codes() == ("en", "ru", "ja", "de")
    assert speak_langs.engine_langs("kokoro") == ("en", "ja", "zh")
    assert speak_langs.engine_langs("vosk") == ("ru",)
    assert speak_langs.engine_langs("piper") == ("ru",)


def test_follow_langs_set_and_error_text_come_from_table():
    assert rargs.check_args(_ns(follow_langs="de,ja", tts_engine="vosk")) is None
    err = rargs.check_args(_ns(follow_langs="xx", tts_engine="vosk"))
    assert "takes en, ru, ja, de" in err


@pytest.mark.parametrize("engine,bad_to", [("kokoro", "ru"), ("vosk", "en"), ("piper", "en")])
def test_engine_rejects_other_languages(engine, bad_to):
    assert rargs.check_args(_ns(tts_engine=engine, to=bad_to, no_tts=False, tts_model="/x")) is not None


def test_new_row_is_accepted(monkeypatch):
    row = speak_langs.SpeakLang("fr", "French", ("kokoro",), "pivot", True, 5)
    monkeypatch.setattr(speak_langs, "SPEAK_LANGS", speak_langs.SPEAK_LANGS + [row])
    assert "fr" in _choices("--to")
    assert "fr" in speak_langs.follow_codes()
    assert rargs.check_args(_ns(to="fr", tts_engine="kokoro", no_tts=False, tts_model="/x")) is None
    assert rargs.check_args(_ns(follow_langs="fr", tts_engine="vosk")) is None
