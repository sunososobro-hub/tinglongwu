"""#2193: doctor, voice and langfollow read their language lists from the speak_langs table."""
import pytest

from tinglongwu import doctor, langfollow, speak_langs, voice


def test_three_lists_come_from_the_table():
    assert doctor.VOICE_LANGS == speak_langs.voice_codes()
    assert voice.VOICE_LANGS == speak_langs.voice_codes()
    assert langfollow.SPEAK_LANGS == speak_langs.follow_codes()
    assert set(voice.VOICE_LANGS) == {r.code for r in speak_langs.SPEAK_LANGS}


def test_meanings_are_kept():
    assert set(langfollow.SPEAK_LANGS) == {"en", "ru", "ja", "de"}  # follow candidates, zh excluded
    assert set(voice.VOICE_LANGS) == {"zh", "en", "ja", "ru", "de"}  # voiceable targets


def test_doctor_to_accepts_de(monkeypatch):
    seen = []
    monkeypatch.setattr(doctor, "run_checks", lambda to, models_dir: seen.append(to) or [])
    assert doctor.main(["--to", "de"]) == 0
    assert seen == ["de"]
    with pytest.raises(SystemExit):
        doctor.main(["--to", "xx"])
