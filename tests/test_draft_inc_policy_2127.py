"""#2127 r2: incremental draft prefix policies (agree / clause / prev + rollback) and the env switch."""
import importlib.util
import sys
import types
from pathlib import Path

import pytest

from tinglongwu import hymt
from tinglongwu.stream import IncrementalDraft, incremental_from_env


def feed(inc, drafts, cjk=True):
    """Run (committed, raw) drafts through `inc`; returns the prefix forced before each draft."""
    forced = []
    for committed, raw in drafts:
        forced.append(inc.prefix_for(committed))
        inc.done(committed, raw, cjk)
    return forced


DRAFTS = [("a", "我们昨天，在实验室。"), ("a b", "我们昨天，在实验室测试。"), ("a b c", "我们昨天，在实验室测试了新板。"),
          ("a b c d", "我们昨天，在实验室测试了新板子。")]


def test_agree_forces_the_agreed_prefix_from_the_third_draft():
    assert feed(IncrementalDraft("agree"), DRAFTS) == ["", "", "我们昨天，在实验室", "我们昨天，在实验室测试"]


def test_clause_cuts_the_agreed_prefix_back_to_its_last_clause_mark():
    assert feed(IncrementalDraft("clause"), DRAFTS) == ["", "", "我们昨天，", "我们昨天，"]


def test_prev_forces_the_previous_draft_minus_rollback_from_the_second_draft():
    assert feed(IncrementalDraft("prev", 2), DRAFTS) == ["", "我们昨天，在实", "我们昨天，在实验室", "我们昨天，在实验室测试了"]


def test_rollback_counts_words_for_a_non_cjk_target():
    inc = IncrementalDraft("prev", 1)
    assert feed(inc, [("a", "we tested the board."), ("a b", "we tested the new board.")], cjk=False) == ["", "we tested the"]


def test_prefix_follows_a_changed_answer_and_resets_on_a_changed_source():
    inc = IncrementalDraft("agree")
    feed(inc, DRAFTS[:3])
    assert inc.prefix_for("a b c d") == "我们昨天，在实验室测试"
    inc.done("a b c d", "我们昨天，在实验室里", True)  # answer no longer starts with the prefix: new agreement
    assert inc.prefix_for("a b c d e") == "我们昨天，在实验室"
    assert inc.prefix_for("x y") == ""  # committed source not an extension: full translation


def test_clause_prefix_is_kept_while_the_answer_still_starts_with_it():
    inc = IncrementalDraft("clause")
    feed(inc, [("a", "甲，乙，丙"), ("a b", "甲，乙，丁")])
    assert inc.prefix == "甲，乙，"
    inc.done("a b c", "甲，乙，戊", True)  # agreement "甲，乙，" again; never shorter while it still fits
    assert inc.prefix_for("a b c d") == "甲，乙，"


def test_bad_policy_raises_and_env_switch_falls_back_to_agree(monkeypatch):
    with pytest.raises(ValueError):
        IncrementalDraft("guess")
    monkeypatch.setenv("TLWU_DRAFT_INC_POLICY", "prev:3")
    inc = incremental_from_env()
    assert (inc.policy, inc.rollback) == ("prev", 3)
    monkeypatch.setenv("TLWU_DRAFT_INC_POLICY", "nonsense")
    assert incremental_from_env().policy == "agree"
    monkeypatch.delenv("TLWU_DRAFT_INC_POLICY")
    assert (incremental_from_env().policy, incremental_from_env().rollback) == ("agree", 0)


def test_chat_template_is_compiled_once(monkeypatch):
    class Llm:
        metadata = {"tokenizer.chat_template": "{% for m in messages %}<u>{{ m.content }}{% endfor %}<a>"}

        def token_eos(self):
            return 2

        def token_bos(self):
            return 1

        def detokenize(self, toks, special=False):
            return {1: b"<s>", 2: b"</s>"}[toks[0]]

    # CI's `.[dev]` install has no jinja2 (llama-cpp-python brings it in the app): a fake sandbox keeps this test
    # about compile-once, not about which packages the runner has.
    compiled = []

    class Env:
        def __init__(self, **kw):
            pass

        def from_string(self, tpl):
            compiled.append(tpl)

            class T:
                def render(self, messages, **kw):
                    return "".join(f"<u>{m['content']}" for m in messages) + "<a>"
            return T()

    sandbox = types.ModuleType("jinja2.sandbox")
    sandbox.ImmutableSandboxedEnvironment = Env
    monkeypatch.setitem(sys.modules, "jinja2", types.ModuleType("jinja2"))
    monkeypatch.setitem(sys.modules, "jinja2.sandbox", sandbox)
    hymt._template.cache_clear()
    llm = Llm()
    assert hymt.chat_prompt(llm, [{"role": "user", "content": "x"}])[0] == "<u>x<a>"
    assert hymt.chat_prompt(llm, [{"role": "user", "content": "y"}])[0] == "<u>y<a>"
    info = hymt._template.cache_info()
    assert (info.misses, info.hits) == (1, 1)
    assert compiled == [Llm.metadata["tokenizer.chat_template"]]
    hymt._template.cache_clear()


def _bench():
    path = Path(__file__).resolve().parents[1] / "scripts" / "bench" / "draft_inc_bench.py"
    spec = importlib.util.spec_from_file_location("draft_inc_bench", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_bench_modes_and_flores_sentences(tmp_path):
    b = _bench()
    assert b.make_inc("full") is None
    inc = b.make_inc("prev:2")
    assert (inc.policy, inc.rollback) == ("prev", 2)
    (tmp_path / "devtest").mkdir()
    (tmp_path / "devtest" / "rus_Cyrl.devtest").write_text("один\nдва\n\nтри\n", encoding="utf-8")
    assert b.flores_sentences(str(tmp_path), "ru", 2) == ["один", "два"]
    assert b.flores_sentences(None, "ru", 2) == []
    assert b.flores_sentences(str(tmp_path), "ja", 2) == []
