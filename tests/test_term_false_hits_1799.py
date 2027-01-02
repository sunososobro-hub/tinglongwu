"""#1799: with the `tech` tables on by default for a ru source, everyday ru lines from the eval set must not pull
term entries into the MT prompt (the audit of eval-fragments run 48099066011 found the hits below), while the
technical sense of real terms still fires."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src" / "core"))
from tinglongwu.glossary import Entry, _WORD, _norm, load_builtin_pair, scenario_domains  # noqa: E402


@pytest.fixture(scope="module")
def tech():
    return load_builtin_pair("ru", "zh", scenario_domains("tech"))


def _targets(g, *texts):
    return {e.target for e in g.relevant(*texts)}


@pytest.mark.parametrize("text", [
    "Тут без поллитры не разберёшься.",  # idiom-ru-07: поллить -> 輪詢
    "при этом на соседних",  # fragment-ru-12: ПР (merge request) + ending -и
    "Давайте начнём с отчёта по тестам.",  # complete-ru-02: everyday отчёт -> 報告
    "Но всё пошло коту под хвост.",  # idiom-ru-08: хвосты (carry-over) on хвост
    "Пока она сырая.",  # polysemy-ru-18: пок (PoC) + ending -а
    "Он недавно переехал в Казань.",  # #2405: moved house, not carried over to the next sprint
])
def test_everyday_lines_get_no_new_tech_entries(tech, text):
    assert _targets(tech, text) <= {"測試"}  # тесты = 測試 is in the always-on built-in list too


def test_technical_terms_still_fire(tech):
    assert "輪詢" in _targets(tech, "Тут нужен поллинг статуса.")
    assert "延到下期" in _targets(tech, "Задача переехала в следующий спринт.")  # #2405
    assert "閘道" in _targets(tech, "Пингуйте шлюз и посмотрите на ответ.")
    assert "封包遺失" in _targets(tech, "Мы видим потерю пакетов на канале шесть.")


def test_cyrillic_acronym_matches_only_itself():
    e = Entry(["ПР"], "合併請求", ru_noun=True, whole_short=True)
    words = lambda t: [_norm(w) for w in _WORD.findall(t)]  # noqa: E731
    assert e.matches(words("Посмотри мой ПР"))
    assert not e.matches(words("при этом"))
    assert Entry(["ОС"], "作業系統", ru_noun=True).matches(words("обнови ОС"))
    assert not Entry(["ОС"], "作業系統", ru_noun=True).matches(words("осы летают"))
