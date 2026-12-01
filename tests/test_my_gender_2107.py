"""#2107: --my-gender tells Hy-MT2 the speaker's gender for Russian first-person forms; menu asks it once."""
import os
import subprocess
from pathlib import Path

import pytest

from tinglongwu import hymt
from tinglongwu.hymt import GENDER_HINTS, build_prompt
from tinglongwu.reverse.args import build_parser
from tlwu_eval import gender as ev

COMMON = Path(__file__).resolve().parent.parent / "scripts" / "tlwu_common.sh"


def test_my_gender_flag_parsing():
    p = build_parser()
    assert p.parse_args(["--mic"]).my_gender == "unset"
    assert p.parse_args(["--mic", "--my-gender", "male"]).my_gender == "male"
    assert p.parse_args(["--mic", "--my-gender", "female"]).my_gender == "female"
    with pytest.raises(SystemExit):
        p.parse_args(["--mic", "--my-gender", "x"])


def test_unset_prompt_is_unchanged():
    base = build_prompt("我知道了。", "zh", "ru")
    for g in (None, "unset", ""):
        assert build_prompt("我知道了。", "zh", "ru", speaker=g) == base
    assert "男" not in base


@pytest.mark.parametrize("g,word,ex", [("male", "男性", "Я вернулся"), ("female", "女性", "Я вернулась")])
def test_gender_line_goes_into_the_card_context_form(g, word, ex):
    p = build_prompt("我知道了。", "zh", "ru", speaker=g)
    assert p.startswith("参考下面的翻译：\n") and f"我回来了 翻译成 {ex}" in p  # ru: three examples of that gender
    assert p.endswith(f"{GENDER_HINTS[g]}\n参考上面的信息，把下面的文本翻译成俄语，注意不需要翻译上文，也不要额外解释：\n我知道了。")
    assert word in p
    # a gendered target without examples: the line alone, in the card's contextual form
    assert build_prompt("我知道了。", "zh", "uk", speaker=g).startswith(f"{GENDER_HINTS[g]}\n参考上面的信息")


def test_gender_line_keeps_the_previous_sentence_context_and_terms():
    p = build_prompt("我也去了。", "zh", "ru", context="他去了台北。", speaker="male")
    assert GENDER_HINTS["male"] + "\n他去了台北。\n参考上面的信息" in p
    p = build_prompt("我用了 Zoom。", "zh", "ru", terms=[("Zoom", "Zoom")], speaker="female")
    assert p.startswith("参考下面的翻译：\nZoom 翻译成 Zoom\n") and GENDER_HINTS["female"] in p


@pytest.mark.parametrize("tgt", ["en", "ja", "zh", "ko"])
def test_no_gender_line_for_targets_without_gendered_first_person(tgt):
    assert build_prompt("我知道了。", "zh", tgt, speaker="male") == build_prompt("我知道了。", "zh", tgt)


def test_translator_sends_the_gender_line_only_when_set(tmp_path):
    p = hymt.hymt_path(tmp_path)
    p.parent.mkdir(parents=True)
    p.write_bytes(b"gguf")
    seen = []

    class LLM:
        def create_chat_completion(self, msgs, **kw):
            seen.append(msgs[0]["content"])
            return {"choices": [{"message": {"content": "Я понял."}}]}

    t = hymt.HyMtTranslator(tmp_path, loader=lambda *a, **k: LLM())
    t.llm = LLM()
    t.translate("我知道了。", "zh", "ru")
    t.speaker_gender = "male"
    assert t.translate("我知道了。", "zh", "ru").text == "Я понял."
    t.translate("我知道了。", "zh", "en")  # a target without gendered first person: no line
    assert GENDER_HINTS["male"] not in seen[0] and GENDER_HINTS["male"] in seen[1]
    assert GENDER_HINTS["male"] not in seen[2]


def test_build_translator_sets_the_speaker_gender(tmp_path, monkeypatch):
    from tinglongwu.reverse import translator as tr

    p = hymt.hymt_path(tmp_path)
    p.parent.mkdir(parents=True)
    p.write_bytes(b"gguf")

    class Hy:
        def __init__(self, *a, **k):
            self.speaker_gender = None

        def preload(self, *a):
            pass

    mt = tr.build_translator("auto", "cpu", tmp_path, "ru", hy_factory=Hy, warn=lambda m: None, my_gender="male")
    assert mt.hy.speaker_gender == "male"
    mt = tr.build_translator("auto", "cpu", tmp_path, "ru", hy_factory=Hy, warn=lambda m: None, my_gender="unset")
    assert mt.hy.speaker_gender is None


@pytest.mark.parametrize("ru,want", [
    ("Я понял.", "m"), ("Я поняла.", "f"), ("Я уже давно забыл.", "m"), ("Я научилась говорить по-китайски.", "f"),
    ("Я учился играть на пианино.", "m"), ("Я нашёл работу.", "m"), ("Я пришла домой.", "f"), ("Понял.", "m"),
    ("Я похудела.", "f"), ("Я знаю.", None), ("Я в больнице.", None),
])
def test_verb_gender_suffix_rule(ru, want):
    assert ev.verb_gender(ru) == want


def test_eval_run_counts_and_pass_line():
    out = {None: "Я поняла.", "male": "Я понял.", "female": "Я поняла."}
    rep = ev.run(lambda zh, g: out[g])
    assert len(ev.CASES) == 20 and rep["pass"]
    assert rep["settings"]["unset"]["feminine"] == 20 and rep["settings"]["male"]["masculine"] == 20
    assert "| male | 20 of 20 | 0 of 20 | 0 |" in ev.format_report(rep)
    assert not ev.run(lambda zh, g: "Я поняла.")["pass"]


def _menu(script, tmp_path, lang="en", stdin=""):
    env = {**os.environ, "TLWU_UI_LANG": lang, "TLWU_CONFIG_DIR": str(tmp_path)}
    r = subprocess.run(["bash", "-c", f'. "{COMMON.as_posix()}"; tlwu_load_i18n; {script}'], env=env, input=stdin,
                       capture_output=True, text=True, encoding="utf-8", check=True)
    return r.stdout


@pytest.mark.parametrize("lang,male,unset", [("en", "male", "not set"), ("zh-TW", "男", "未設定")])
def test_menu_asks_once_remembers_and_shows_it(tmp_path, lang, male, unset):
    head = 'm M_HEAD_GENDER "$(tlwu_my_gender_label)"'
    assert unset in _menu(head, tmp_path, lang) and "S" in _menu(head, tmp_path, lang)
    assert _menu("tlwu_my_gender", tmp_path).strip() == ""  # not asked yet
    assert _menu("tlwu_my_gender_args", tmp_path) == ""
    _menu("tlwu_ask_my_gender", tmp_path, lang, stdin="m\n")
    assert (tmp_path / "config").read_text().strip() == "my_gender=male"
    assert male in _menu(head, tmp_path, lang)
    assert _menu("tlwu_my_gender_args", tmp_path).split() == ["--my-gender", "male"]
    _menu("tlwu_ask_my_gender", tmp_path, lang, stdin="\n")  # Enter = unset, remembered: not asked again
    assert _menu("tlwu_my_gender", tmp_path).strip() == "unset" and _menu("tlwu_my_gender_args", tmp_path) == ""
    _menu("tlwu_ask_my_gender", tmp_path, lang, stdin="f\n")
    assert _menu("tlwu_my_gender_args", tmp_path).split() == ["--my-gender", "female"]
