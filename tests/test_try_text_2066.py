"""#2066: scripts/try_text.py output format, speak + check round trip, and input handling (MT / TTS / ASR stubs)."""
import wave

import numpy as np
import pytest
import try_text

from tinglongwu.translate import Translation, Translator

SENTENCES = ["我們先看一下 log", "會議十點開始", "請把網路切到備援線路"]
ANSWERS = {SENTENCES[0]: "Let's look at the log first", SENTENCES[1]: "The meeting starts at ten",
           SENTENCES[2]: "Please switch the network to the backup line"}


class StubMT(Translator):
    def translate(self, text, src, tgt):
        return Translation(None, ANSWERS[text])


class StubTTS:
    def speak(self, text, lang=None):
        yield {"t": "chunk", "sr": 24000, "n": 4 * 2400}, np.full(2400, 0.1, dtype=np.float32).tobytes()
        yield {"t": "done"}, None


class StubASR:
    def __init__(self, heard):
        self.heard, self.lens = heard, []

    def transcribe(self, audio):
        self.lens.append(len(audio))
        from tinglongwu.asr import Transcript

        return Transcript(self.heard, "en")


def test_three_sentences_one_block_each():
    lines = []
    failed = try_text.run(SENTENCES, "zh", "en", StubMT(), "StubMT", say=lines.append)
    assert failed == 0 and len(lines) == 3
    for i, (block, src) in enumerate(zip(lines, SENTENCES), 1):
        rows = block.splitlines()
        assert rows[0] == f"[{i:02d}] source:      {src}"
        assert rows[1] == f"     translation: {ANSWERS[src]}"
        assert rows[2] == "     engine:      StubMT"


def test_speak_writes_wav_and_check_prints_cer_wer(tmp_path):
    lines, asr = [], StubASR("let's look at the log first")
    failed = try_text.run(SENTENCES[:1], "zh", "en", StubMT(), "StubMT", speak=True, check=True,
                          out_dir=str(tmp_path / "out"), tts=StubTTS(), asr=asr, say=lines.append)
    assert failed == 0
    with wave.open(str(tmp_path / "out" / "01.wav")) as w:
        assert w.getframerate() == 24000 and w.getnframes() == 2400
    assert asr.lens == [1600]  # 24 kHz -> 16 kHz before ASR
    assert "WER:         0.0% (0/6)" in lines[0]  # same scoring as scripts/wer.py: case / punctuation ignored


def test_check_reports_errors_zh_uses_cer():
    class ZhMT(Translator):
        def translate(self, text, src, tgt):
            return Translation(None, "今天天气很好")

    lines = []
    try_text.run(["x"], "en", "zh", ZhMT(), "ZhMT", speak=True, check=True, out_dir="unused",
                 tts=StubTTS(), asr=StubASR("今天天汽很好"), say=lines.append)
    assert "CER:         16.7% (1/6)" in lines[0]


def test_failed_sentence_does_not_stop_the_rest():
    class Flaky(StubMT):
        def translate(self, text, src, tgt):
            if text == SENTENCES[1]:
                raise RuntimeError("boom")
            return super().translate(text, src, tgt)

    lines = []
    failed = try_text.run(SENTENCES, "zh", "en", Flaky(), "Flaky", say=lines.append)
    assert failed == 1 and "(error: boom)" in lines[1] and ANSWERS[SENTENCES[2]] in lines[2]


def test_read_sentences_args_and_file(tmp_path):
    f = tmp_path / "lines.txt"
    f.write_text("第一句\n\n第二句\n", "utf-8")
    assert try_text.read_sentences(["甲", " "], str(f)) == ["甲", "第一句", "第二句"]


def test_cli_requires_input_and_check_needs_speak(capsys):
    with pytest.raises(SystemExit):
        try_text.parse_args(["--from", "zh", "--to", "en"])
    with pytest.raises(SystemExit):
        try_text.parse_args(["x", "--from", "zh", "--to", "en", "--check"])
    a = try_text.parse_args(["a", "b", "--from", "zh", "--to", "en", "--builtin-glossary"])
    assert a.sentences == ["a", "b"] and a.builtin_glossary


def test_builtin_glossary_uses_app_merge():
    g = try_text.build_glossary("zh", "en", None, True)
    assert g is not None and len(g.entries) > 0
    assert try_text.build_glossary("zh", "en", None, False) is None


def test_play_implies_speak_and_calls_player_once_per_sentence(tmp_path):  # #2070
    played, lines = [], []
    failed = try_text.run(SENTENCES, "zh", "en", StubMT(), "StubMT", play=True, out_dir=str(tmp_path / "out"),
                          tts=StubTTS(), say=lines.append, player=lambda p: played.append(p) or True)
    assert failed == 0
    assert played == [tmp_path / "out" / f"{i:02d}.wav" for i in (1, 2, 3)]
    assert all((tmp_path / "out" / f"{i:02d}.wav").exists() for i in (1, 2, 3))  # the wav is still written


def test_no_play_never_calls_player(tmp_path):
    played = []
    try_text.run(SENTENCES[:1], "zh", "en", StubMT(), "StubMT", speak=True, out_dir=str(tmp_path),
                 tts=StubTTS(), say=lambda s: None, player=lambda p: played.append(p) or True)
    assert played == []


def test_no_player_available_prints_one_line_and_continues(tmp_path):
    lines = []
    failed = try_text.run(SENTENCES, "zh", "en", StubMT(), "StubMT", play=True, out_dir=str(tmp_path),
                          tts=StubTTS(), say=lines.append, player=lambda p: False)
    assert failed == 0 and len(lines) == 3
    assert sum("no audio player found" in b for b in lines) == 1


def test_play_flag_parses_as_speak_and_help_explains(capsys):
    a = try_text.parse_args(["x", "--from", "zh", "--to", "en", "--play"])
    assert a.play and a.speak
    assert not try_text.parse_args(["x", "--from", "zh", "--to", "en"]).play
    with pytest.raises(SystemExit):
        try_text.parse_args(["--help"])
    out = capsys.readouterr().out
    assert "WRITE" in out and "PLAY" in out


def test_play_wav_without_player_returns_false(monkeypatch, tmp_path):
    monkeypatch.setattr(try_text.sys, "platform", "linux")
    monkeypatch.setattr(try_text, "find_player", lambda: None)
    assert try_text.play_wav(tmp_path / "x.wav") is False


def test_read_sentences_ignores_utf8_bom(tmp_path):  # #2074
    plain, bom = tmp_path / "plain.txt", tmp_path / "bom.txt"
    plain.write_bytes("我們先看一下 log\n會議十點開始\n".encode("utf-8"))
    bom.write_bytes(b"\xef\xbb\xbf" + "我們先看一下 log\n會議十點開始\n".encode("utf-8"))
    assert try_text.read_sentences([], str(bom)) == try_text.read_sentences([], str(plain)) == ["我們先看一下 log", "會議十點開始"]
    assert "﻿" not in try_text.read_sentences([], str(bom))[0]
