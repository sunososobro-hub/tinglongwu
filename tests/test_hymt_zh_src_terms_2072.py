"""#2072: Hy-MT2 put glossary term lines in its prompt only for zh OUTPUT, so the zh->en debug-verbs table
(再重現一次 -> reproduce) never reached the model and eval-fragments showed identical output off / on."""
from types import SimpleNamespace

from tinglongwu.cli import merge_builtin_terms
from tinglongwu.hymt import HyMtTranslator, hymt_path

OWNER = "我懷疑是 timer 在釋放之後又被呼叫，所以要加上 KASAN 再重現一次。"


class FakeLlm:
    def __init__(self):
        self.calls = []

    def create_chat_completion(self, messages, **kw):
        self.calls.append(messages[0]["content"])
        return {"choices": [{"message": {"content": "ok"}}]}


def _tr(tmp_path, src, tgt):
    p = hymt_path(tmp_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(b"x")
    fake = FakeLlm()
    tr = HyMtTranslator(tmp_path, "tw", "cpu", loader=lambda p, g: fake)
    tr.glossary = merge_builtin_terms(None, SimpleNamespace(lang=src, to=tgt, zh_variant=None, face_to_face=None,
                                                            term_scenario=None))
    return tr, fake


def test_zh_to_en_prompt_carries_the_debug_verb_terms(tmp_path):
    tr, fake = _tr(tmp_path, "zh", "en")
    tr.translate(OWNER, "zh", "en")
    prompt = fake.calls[-1]
    assert "再重現" in prompt or "重現一次" in prompt
    assert "reproduce" in prompt and "freed" in prompt


def test_matched_spelling_is_the_one_in_the_prompt(tmp_path):
    tr, fake = _tr(tmp_path, "zh", "en")
    tr.translate("我們在實驗室一直重現不了。", "zh", "en")
    assert "重現不了" in fake.calls[-1] and "reproduce" in fake.calls[-1]
    assert "重現一次" not in fake.calls[-1]


def test_everyday_zh_line_and_other_pairs_get_no_term_lines(tmp_path):
    tr, fake = _tr(tmp_path, "zh", "en")
    tr.translate("歷史重現在眼前。", "zh", "en")
    assert "reproduce" not in fake.calls[-1]
    tr2, fake2 = _tr(tmp_path / "b", "en", "ja")
    assert tr2._terms("reproduce the bug", "ja", (), "en") == []
