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


def test_de_piper_uses_tts_python_not_vosk_python(monkeypatch):  # #2148
    from types import SimpleNamespace

    from tinglongwu.reverse import proto, tts_client

    seen = []
    monkeypatch.setattr(tts_client, "TTSClient", lambda *args: seen.append(args) or object())
    a = SimpleNamespace(tts_python="TTSPY", tts_model="k", speaker=None, ru_voice=True, vosk_python="VOSKPY",
                        vosk_model="v", de_model="/m/de")
    proto.follow_tts_factories(a)["de"]()
    assert seen == [("TTSPY", "/m/de", "piper", 0, "de")]


def test_de_voice_failure_hint_names_de_not_ru(monkeypatch, tmp_path):  # #2148
    from types import SimpleNamespace

    from tinglongwu import reverse, voice
    from tinglongwu.reverse import proto, tts_client

    class P:
        speaker_name = "spk"

        def close(self):
            pass

    monkeypatch.setattr(proto, "Player", lambda *x: P())
    monkeypatch.setattr(voice, "resolve_capture", lambda *x: (None, False))
    monkeypatch.setattr(voice, "voice_output_problem", lambda *x, **k: None)
    monkeypatch.setattr(voice, "kokoro_paths", lambda *x: ("py", "m"))

    def boom(*x):
        raise OSError("no worker")

    monkeypatch.setattr(tts_client, "TTSClient", boom)
    from tinglongwu import models

    monkeypatch.setattr(models, "default_piper_de", lambda d: tmp_path)
    monkeypatch.setattr(models, "piper_onnx", lambda m: False)
    a = SimpleNamespace(to="de", voice_device=None, file=None, mic=None, device=None, tts_python="",
                        tts_model=None, voice_speaker=0)
    try:
        voice.open_voice(a, tmp_path, None, print)
    except voice.VoiceUnavailable as e:
        assert "--piper-ru" not in str(e) and "--piper-de" in str(e)
    else:
        raise AssertionError("expected VoiceUnavailable")
