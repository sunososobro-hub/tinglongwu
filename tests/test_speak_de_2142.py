from tinglongwu.langfollow import SPEAK_LANGS, read_lang, write_lang
from tinglongwu.reverse.synth import FollowTTS


class _C:
    def __init__(self, tag):
        self.tag = tag

    def speak(self, text, lang=None):
        return iter([({"t": "chunk"}, (self.tag, text, lang))])


def test_de_is_speak_lang(tmp_path):
    assert "de" in SPEAK_LANGS
    f = tmp_path / "lang"
    write_lang(f, "de")
    assert read_lang(f) == "de"


def test_follow_tts_routes_de_to_de_voice():
    t = FollowTTS({"en": lambda: _C("en"), "de": lambda: _C("de")})
    assert list(t.speak("Guten Tag", lang="de"))[0][1][0] == "de"
    assert list(t.speak("Hello"))[0][1][0] == "en"


def test_follow_tts_de_without_pack_is_subtitles_only():
    t = FollowTTS({"en": lambda: _C("en")})
    assert list(t.speak("Guten Tag", lang="de")) == []


def test_synth_sentences_passes_de_to_follow_tts():
    from tinglongwu.reverse.synth import _synth_sentences

    seen = []

    class T(FollowTTS):
        def speak(self, text, lang=None):
            seen.append(lang)
            return iter(())

    list(_synth_sentences(T({"en": lambda: _C("en")}), "Guten Tag.", lang="de"))
    list(_synth_sentences(T({"en": lambda: _C("en")}), "Hello.", lang="en"))
    assert seen == ["de", None]
