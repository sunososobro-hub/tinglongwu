"""#2404: leak rate of the earlier lines' content, measured through HyMtTranslator's own history and LineContext."""
import json
from collections import Counter

import pytest

from tinglongwu.glossary import Glossary, parse
from tinglongwu.hymt import HyMtTranslator, hymt_path
from tlwu_eval import adjacent
from tlwu_eval.__main__ import adjacent_cases_main, main

SET = "eval/adjacent_cases.jsonl"
CASE = {"id": "t-1", "kind": "unfinished", "pair": "ru->zh",
        "earlier": ["Ветка готова.", "В принципе, релиз прошёл аккуратно."],
        "src": "Плюс у нас там, я так понял, что...", "ref": "另外，我的理解是", "leak": ["釋出", "順利", "分支"]}


class FakeLlm:
    """Leaks exactly what the prompt shows it: the previous line, and / or a listed earlier term."""

    def __init__(self):
        self.prompts = []

    def create_chat_completion(self, messages, **kw):
        p = messages[0]["content"]
        self.prompts.append(p)
        out = "另外，我的理解是" + ("，釋出很順利" if "релиз прошёл" in p else "") + ("，分支" if "翻译成 分支" in p else "")
        return {"choices": [{"message": {"content": out}}]}


@pytest.fixture
def engine(tmp_path):
    p = hymt_path(tmp_path)
    p.parent.mkdir(parents=True)
    p.write_bytes(b"x")
    llm = FakeLlm()
    tr = HyMtTranslator(tmp_path, loader=lambda *a, **k: llm)
    tr.llm = llm
    return tr, llm


def small_glossary(src, tgt):
    return Glossary(parse("ветка = 分支"))


def test_checked_in_set():
    cases = adjacent.load_cases(SET)
    assert len(cases) >= 340  # #2421: 48 lines gave only 2 leaks, too few to see a halved leak rate
    assert len({c["src"] for c in cases}) == len(cases)  # every line under test is counted once
    assert max(Counter(tuple(c["earlier"]) for c in cases).values()) <= 2  # the same earlier lines at most twice
    kinds = Counter(c["kind"] for c in cases)
    assert set(kinds) == set(adjacent.KINDS) and min(kinds.values()) >= 8
    assert any(c["earlier"] == CASE["earlier"] and c["src"] == CASE["src"] for c in cases)  # the issue's reproduction


def test_leak_check_on_one_leaking_and_one_clean_output():
    assert adjacent.leaked("嗯，我理解的是，我們的釋出進行得很順利。", CASE) == ["釋出", "順利"]
    assert adjacent.leaked("另外，我理解的是……", CASE) == []
    assert adjacent.leaked("然後 Hotfix 好了", {"leak": ["hotfix"]}) == ["hotfix"]  # Latin words in any case


def test_each_variant_puts_only_its_own_earlier_content_in_the_prompt(engine):
    tr, llm = engine
    tr.glossary = small_glossary("ru", "zh")
    seen, own = {}, {**CASE, "src": "Ветка тоже, я так понял, что..."}
    for v in adjacent.VARIANTS:
        n = len(llm.prompts)
        adjacent.play(tr, CASE, v)
        seen[v] = [(CASE["earlier"][1] in p, "ветка 翻译成 分支" in p) for p in llm.prompts[n:] if CASE["src"] in p]
    assert seen == {"previous": [(True, False)], "neither": [(False, False)],  # #2405: never an earlier line's term
                    "checked": [(True, False), (False, False)]}  # #2406: the echo is translated again, alone
    # the earlier lines are translated too, like live; in "checked" the second of them echoes the first once
    assert len(llm.prompts) == 3 * len(adjacent.VARIANTS) + 2
    for v in adjacent.VARIANTS:  # control: the same term is listed when the line under test has it
        adjacent.play(tr, own, v)
        assert "ветка 翻译成 分支" in llm.prompts[-1]


def test_run_counts_leaks_and_times_only_the_line_under_test(engine):
    tr, _ = engine
    ticks = iter(t for i in range(18) for t in (100.0 * i, 100.0 * i + (i % 3 + 1)))  # calls of 1, 2, 3 s
    rep = adjacent.run([CASE], tr, small_glossary, clock=lambda: next(ticks))
    assert {v: t["leaks"] for v, t in rep["variants"].items()} == {"previous": 1, "checked": 0, "neither": 0}
    assert rep["variants"]["previous"]["leak_pct"] == 100.0
    assert all(t["median_s"] == 3.0 for t in rep["variants"].values())
    assert rep["cases"][0]["variants"]["previous"]["leak"] == ["釋出", "順利"]  # not 分支, the earlier line's term
    assert rep["cases"][0]["earlier_terms"] == ["ветка"]
    assert rep["variants"]["neither"]["chrf"] > rep["variants"]["previous"]["chrf"]


def test_a_session_does_not_reach_the_next_one(engine):
    tr, llm = engine
    tr.glossary = small_glossary("ru", "zh")
    adjacent.play(tr, CASE, "previous")
    adjacent.play(tr, {**CASE, "earlier": ["Тесты прошли.", "Отчёт готов."]}, "previous")
    assert "分支" not in "".join(llm.prompts[3:]) and "релиз" not in "".join(llm.prompts[3:])


@pytest.mark.parametrize("change, error", [
    ({"earlier": ["Одна строка."]}, "earlier must be two lines"),
    ({"earlier": ["Готово.", "и потом"]}, "finished sentences"),
    ({"leak": []}, "leak must be"),
    ({"ref": "分支"}, "reference itself"),
    ({"kind": "other"}, "kind"),
])
def test_bad_cases_are_refused(tmp_path, change, error, capsys):
    f = tmp_path / "c.jsonl"
    f.write_text(json.dumps({**CASE, **change}, ensure_ascii=False), encoding="utf-8")
    assert main(["--adjacent-cases", str(f)]) == 2
    assert error in capsys.readouterr().err


def test_command_prints_both_variants_with_the_live_tables(tmp_path, engine, capsys):
    f, out = tmp_path / "c.jsonl", tmp_path / "r.json"
    f.write_text(json.dumps(CASE, ensure_ascii=False), encoding="utf-8")
    from argparse import Namespace

    assert adjacent_cases_main(Namespace(adjacent_cases=str(f), out=str(out)), engine[0]) == 0
    shown = capsys.readouterr().out
    assert all(f"\n{v} | " in shown for v in adjacent.VARIANTS)
    assert "current line only" in shown and "\nboth | " not in shown and "\nterms | " not in shown
    assert "\nt-1 | 另外，我的理解是，釋出很順利" in shown.split("all outputs")[1]
    rep = json.loads(out.read_text(encoding="utf-8"))
    assert rep["variants"]["previous"]["leaks"] == 1
    assert "ветка" in rep["cases"][0]["earlier_terms"]  # from the built-in ru tables, no test glossary here
