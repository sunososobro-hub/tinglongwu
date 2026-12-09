"""#2072: the always-on debug-verbs table gives zh -> en the debugging sense of 重現 / 釋放 / 踩到 / 掛掉 / 卡死 / 單步
in the MT prompt (the app's --builtin-glossary path), and stays silent on everyday sentences and other pairs."""
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from tinglongwu.cli import merge_builtin_terms

OWNER = "我懷疑是 timer 在釋放之後又被呼叫，所以要加上 KASAN 再重現一次。"


def builtin(src, tgt, variant=None, scenario=None, face_to_face=None):
    return merge_builtin_terms(None, SimpleNamespace(lang=src, to=tgt, zh_variant=variant, face_to_face=face_to_face,
                                                     term_scenario=scenario))


def test_owner_sentence_gets_reproduce_and_freed():
    block = builtin("zh", "en").prompt_block(OWNER)
    assert "= reproduce" in block and "= freed" in block
    assert "repeat" not in block


@pytest.mark.parametrize("line, target", [
    ("我們在實驗室一直重現不了。", "reproduce"),
    ("這個問題要先復現才好查。", "reproduce"),
    ("我们先复现一下这个问题。", "reproduce"),
    ("我們今天又踩到 bug 了。", "hit a bug"),
    ("程式掛掉了，要重開。", "crashed"),
    ("畫面卡死了，滑鼠動不了。", "hangs"),
    ("我們單步執行看看變數怎麼變。", "step through"),
])
def test_debugging_verbs_fire_zh_to_en(line, target):
    assert f"= {target}" in builtin("zh", "en").prompt_block(line)


def test_simplified_column_for_cn_variant():
    assert "= reproduce" in builtin("zh", "en", "cn").prompt_block("我怀疑要加上 KASAN 再重现一次。")


@pytest.mark.parametrize("line", ["歷史又重現了。", "他掛掉電話就走了。", "運動可以釋放壓力。", "我踩到他的腳了。",
                                  "車門卡住了。", "這首歌讓那段回憶重現眼前。"])
def test_everyday_sentences_do_not_fire(line):
    assert builtin("zh", "en").prompt_block(line) == ""


def test_english_side_is_target_only():
    """en cells are `*`: an English sentence never pulls these rows in (reproduce in biology, freed hostages)."""
    g = builtin("en", "zh")
    assert not any(e.target in ("重現一次", "复现") for e in g.relevant("Cells reproduce. The hostages were freed."))


def test_on_with_term_scenario_none_too():
    """Always-on means `--term-scenario none` keeps it (it only turns the scenario tables off)."""
    assert "= reproduce" in builtin("zh", "en", scenario="none").prompt_block(OWNER)


def test_eval_none_is_every_table_off():
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "eval"))
    from tlwu_eval import __main__ as ev

    ev._TERMS.clear()
    assert not ev.term_glossary("none", "zh", "en").relevant(OWNER)
    assert ev.term_glossary("", "zh", "en").relevant(OWNER)
