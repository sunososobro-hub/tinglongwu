"""#2381: English tech terms GigaAM hears in Russian speech are written as the term; other words are never touched."""
import importlib.util
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from tinglongwu import asr_gigaam, cli, ru_terms as rt
from tinglongwu.glossary import Entry, Glossary

FIX = rt.TermFixer()


@pytest.mark.parametrize("heard,want", [  # as GigaAM v3 wrote them for synthetic speech
    ("Мы переносим сервис Кубернейтис.", "Мы переносим сервис Kubernetes."),
    ("Я открыл мершреквест вчера.", "Я открыл merge request вчера."),
    ("Твой меч-реквест ещё никто не смотрел.", "Твой merge request ещё никто не смотрел."),
    ("Сборка в Джинкинс снова упала.", "Сборка в Jenkins снова упала."),
    ("Мы нашли Memori Rick в драйвере.", "Мы нашли memory leak в драйвере."),
    ("Снова Кэрни паник.", "Снова kernel panic."),
    ("Нам нужен новый докер-контейнер.", "Нам нужен новый Docker-контейнер."),
    ("Образ Докера весит много, команда Bekend.", "Образ Docker весит много, команда backend."),
])
def test_a_near_sounding_non_word_becomes_the_term(heard, want):
    assert FIX(heard) == want
    assert FIX(want) == want


@pytest.mark.parametrize("line", [
    "Он работает фермером на юге, а графиня живёт в городе.",
    "Питон съел мышь, паутина висит в углу.",
    "В мемориале к вечеру пусто, мы прошли мимо релиза.",
    "Кадровая служба и кибернетика, бунт и бинты.",
    "Кто присылал чейндж-реквест?",
    "Open the window, the python and the farewell letter are behind the Internet weekend.",
    "15 минут, 2.4 ГГц",
    "",
])
def test_ordinary_words_and_other_terms_stay(line):
    assert FIX(line) == line


def test_a_glossary_entry_on_the_cyrillic_spelling_still_applies():
    g = Glossary([Entry(["файрвол"], "防火牆")])
    out = rt.TermFixer(glossary=g)("Соединение блокирует файрвел.")
    assert out == "Соединение блокирует файрвол." and g.relevant(out)
    assert FIX("Соединение блокирует файрвел.") == "Соединение блокирует firewall."


def test_the_recognizer_writes_the_term(tmp_path):
    d = tmp_path / asr_gigaam.MODEL_DIR
    d.mkdir()
    for n in asr_gigaam.FILES:
        (d / n).write_bytes(b"x")

    class Rec:
        def create_stream(self):
            return SimpleNamespace(accept_waveform=lambda sr, w: None, result=SimpleNamespace(text=""))

        def decode_stream(self, s):
            s.result.text = "Сервис в Кубернитис."

    asr = asr_gigaam.make(cli.parse_args(["--lang", "ru", "--asr-engine", "gigaam"]), tmp_path, say=lambda m: None,
                          loader=lambda p, t: Rec())
    assert asr.transcribe(np.ones(1600, np.float32)).text == "Сервис в Kubernetes."


def test_the_list_is_well_formed():
    terms = rt.load()
    assert len({t.latin for t in terms}) == len(terms) >= 30
    for t in terms:
        assert 0 <= t.limit <= rt.MAX_LIMIT and 0 <= t.latin_limit <= rt.MAX_LIMIT and t.words <= 2, t
        assert all(FIX(s) == t.latin for s in t.spellings), t


def test_limits_script_uses_the_same_distance():
    path = Path(__file__).resolve().parents[1] / "scripts" / "bench" / "ru_term_limits.py"
    spec = importlib.util.spec_from_file_location("ru_term_limits", path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    groups = m.by_length({"фермером", "докер", "стол"})
    docker, firmware = (next(t for t in rt.load() if t.latin == n) for n in ("Docker", "firmware"))
    assert m.nearest(docker, groups) == []  # its own spelling is no competitor
    (d, word), = m.nearest(firmware, groups)
    assert word == "фермером" and d == pytest.approx(min(rt.distance(rt.sound("фермер"), k) for k in firmware.keys), abs=1e-4)
    assert m.limit([(d, word)]) < d and m.limit([(0.03, "x")]) == 0 and m.limit([]) == rt.MAX_LIMIT
