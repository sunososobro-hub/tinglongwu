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


def test_default_piper_de_needs_onnx_and_json(tmp_path):
    from tinglongwu.models import PIPER_DE_DIR, default_piper_de

    assert default_piper_de(str(tmp_path)) is None
    d = tmp_path / PIPER_DE_DIR
    d.mkdir()
    (d / "x.onnx").write_bytes(b"")
    assert default_piper_de(str(tmp_path)) is None  # no .onnx.json yet
    (d / "x.onnx.json").write_text("{}")
    assert default_piper_de(str(tmp_path)) == d
    assert d.name == "piper-de_DE-thorsten-medium"


def test_resolve_follow_registers_de_model_only_when_installed(tmp_path):
    from types import SimpleNamespace

    from tinglongwu.models import PIPER_DE_DIR
    from tinglongwu.reverse.args import resolve_tts_engine

    def args():
        return SimpleNamespace(to="follow", models_dir=str(tmp_path), vosk_model=None)

    a = args()
    resolve_tts_engine(a)
    assert a.de_model is None
    d = tmp_path / PIPER_DE_DIR
    d.mkdir()
    (d / "x.onnx").write_bytes(b"")
    (d / "x.onnx.json").write_text("{}")
    a = args()
    resolve_tts_engine(a)
    assert a.de_model == str(d)


def test_voice_lang_de():
    from tinglongwu import voice

    assert voice.voice_lang("de") == "de" and "de" in voice.VOICE_LANGS
