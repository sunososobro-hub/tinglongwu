"""#2221: opt-in --asr-scenario-terms: scenario terms heard in recent lines become Whisper hotwords (length-capped),
after the user / default hotwords; flag off = the hotwords are exactly what they were."""
from __future__ import annotations

from types import SimpleNamespace

import numpy as np

from tinglongwu import asr as asr_mod
from tinglongwu import cli, glossary

ON = {glossary.DEFAULT_HOTWORDS_ENV: "1"}
LINE = "Мы обновили репозиторий и перезапустили контейнер."


def _session(flag: bool) -> glossary.Glossary:
    """The glossary a ru -> zh-TW --builtin-glossary session builds (cli.merge_builtin_terms + default hotwords)."""
    a = SimpleNamespace(lang="ru", to="zh-TW", term_scenario="", face_to_face=None, zh_variant=None,
                        asr_scenario_terms=flag)
    return glossary.with_default_hotwords(cli.merge_builtin_terms(None, a), "ru", env=ON)


def test_flag_off_hotwords_never_change():
    g = _session(False)
    before = g.hotwords()
    assert before and before == _session(True).hotwords()  # nothing heard: flag on/off give the same string
    g.note_heard(LINE)
    assert g.recent == [] and g.hotwords() == before


def test_flag_on_heard_terms_join_the_hotwords_within_the_budget():
    g = _session(True)
    defaults = g.hotwords().split(", ")  # nothing heard yet
    g.note_heard(LINE)
    hw = g.hotwords()
    terms = hw.split(", ")
    assert "репозиторий" in terms and "контейнер" in terms
    assert len(hw) <= glossary.HOTWORDS_MAX_CHARS
    n = terms.index("репозиторий")
    assert terms[:n] == defaults[:n]  # the existing hotwords keep their place in front


def test_recent_terms_newest_first_and_capped():
    words = ["альфа", "браво", "гамма", "дельта", "эпсилон", "зета", "кедр", "лимон", "манго", "нектар", "орхидея"]
    assert len(words) > glossary.RECENT_TERMS_MAX
    g = glossary.Glossary([glossary.Entry([w], "x", asr_hint=False, recent_hint=True) for w in words])
    for w in words:
        g.note_heard(f"тут {w}")
    assert len(g.recent) == glossary.RECENT_TERMS_MAX
    assert g.recent[0].main == words[-1]
    g.note_heard(f"снова {words[3]}")
    assert g.recent[0].main == words[3] and len(g.recent) == glossary.RECENT_TERMS_MAX


class _Model:
    def __init__(self, text):
        self.text, self.kw = text, []

    def transcribe(self, audio, **kw):
        self.kw.append(kw)
        seg = SimpleNamespace(text=self.text, no_speech_prob=0.0, avg_logprob=-0.2, start=0.0, end=1.0)
        return iter([seg]), SimpleNamespace(language="ru")


def _recognizer(g, text):
    r = asr_mod.FasterWhisperRecognizer.__new__(asr_mod.FasterWhisperRecognizer)
    r.model, r.lang, r.candidates, r.glossary, r._last, r.live = _Model(text), "ru", None, g, "", False
    return r


def test_recognizer_feeds_heard_terms_to_the_next_decode():
    r = _recognizer(_session(True), LINE)
    audio = np.zeros(16000, np.float32)
    r.transcribe(audio)
    assert "репозиторий" not in r.model.kw[-1]["hotwords"]  # first line: not heard yet
    r.transcribe(audio)
    assert "репозиторий" in r.model.kw[-1]["hotwords"].split(", ")

    off = _recognizer(_session(False), LINE)
    off.transcribe(audio)
    off.transcribe(audio)
    assert off.model.kw[-1]["hotwords"] == _session(False).hotwords()


def test_cli_flag_parses():
    assert cli.parse_args(["--asr-scenario-terms"]).asr_scenario_terms is True
    assert cli.parse_args([]).asr_scenario_terms is False
