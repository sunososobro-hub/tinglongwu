"""#2362: scoring, timing and tables of scripts/bench/ru_gigaam_bench.py (no model, no audio files)."""
import importlib.util
import re
import time
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "bench" / "ru_gigaam_bench.py"


@pytest.fixture(scope="module")
def b():
    spec = importlib.util.spec_from_file_location("ru_gigaam_bench", SCRIPT)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def test_mixed_lines_are_consistent(b):
    assert len(b.MIXED) >= 15
    for ref, say, terms in b.MIXED:
        assert not re.search("[a-z]", say.lower()), say
        for latin, cyr in terms.items():
            assert b.term_script(ref, latin, cyr) == "latin", ref
            assert b.term_script(say, latin, cyr) == "cyrillic", say


@pytest.mark.parametrize("asr,want", [("открыл Merge-Request", "latin"), ("открыл мёрдж-реквест", "cyrillic"), ("открыл мир", "missed")])
def test_term_script(b, asr, want):
    assert b.term_script(asr, *next(iter(b.MIXED[0][2].items()))) == want


class Asr:
    def transcribe(self, x):
        return SimpleNamespace(text="15 минут")


class Tr:
    calls = 0

    def translate(self, text, src, tgt):
        self.calls += 1
        time.sleep(0.001)
        return SimpleNamespace(text="Docker")


def rows(b):
    return [{"id": "a", "ref_text": "пятнадцать минут", "terms": []}, {"id": "b", "ref_text": "всего минут", "terms": []},
            {"id": "c", "ref_text": "Docker", "terms": [], "mixed": {"docker": "докер"}}]


def test_measure_and_tables(b):
    tr = Tr()
    run = b.measure("gigaam", [(rows(b), lambda r: np.zeros(16000, np.float32))] * 2, Asr, tr)
    s = b.summary(run)
    assert (s["takes"], s["wer"], s["wer_plain"], s["per_take"]) == (2, 0.5, 0.5, [0.5, 0.5])
    assert s["rtf"] is not None and s["rtf_mt"] is not None and tr.calls > 6  # 6 lines + the background load
    assert (s["latin"], s["missed"], s["zh_latin"]) == (0, 2, 2)
    text = b.tables([run])
    assert "| gigaam | 2 | 50.0% |" in text and "usable live" in text


def test_a_dead_translator_is_an_error_not_a_good_time(b):
    class Dead:
        def translate(self, *a):
            raise OSError("gone")
    with pytest.raises(RuntimeError, match="gone"):
        b.timed_while_translating(rows(b), Asr(), Dead(), lambda r: np.zeros(1600, np.float32))


def test_slow_is_offline_only(b):
    assert b.verdict({"rtf": 0.4, "rtf_mt": 0.9}) == "offline only"
