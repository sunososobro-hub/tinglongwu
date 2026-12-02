"""#2127 incremental draft MT: forced target prefix while the committed source only grows (flag, default off)."""
import importlib.util
import threading

import numpy as np

from tinglongwu import hymt
from tinglongwu.stream import DraftEngine, IncrementalDraft, _agreed_prefix
from tinglongwu.translate import Translation, translate_checked


class Renderer:
    def __init__(self):
        self.lock = threading.Lock()

    def draw(self, *a, **k):
        pass

    def clear(self):
        pass


class FakeEngine:
    """Upper-cases the words; with a prefix it returns prefix + the rest of that answer, like a forced prefix."""
    takes_prefix = True

    def __init__(self):
        self.prefixes, self.finals = [], []

    def _out(self, text):
        return " ".join(w.upper() for w in text.split()) + "."

    def translate(self, text, src, tgt, **k):
        self.finals.append(k)
        return Translation(None, self._out(text))

    def draft(self, text, src, tgt, prefix=None):
        self.prefixes.append(prefix)
        out = self._out(text)
        if prefix:
            out = prefix + out[len(prefix):] if out.startswith(prefix) else prefix + " ?"
        return Translation(None, out, raw=out)


def engine(tr, incremental):
    return DraftEngine(None, tr, Renderer(), lambda: (1, np.zeros(10)), "en", incremental=incremental)


def run(d, text, committed):
    d.epoch = 1
    d._slot = (1, text, "ru", committed)
    assert d.translate_pending() is True


def test_next_prompt_starts_with_agreed_prefix_and_falls_back_when_committed_changes():
    tr = FakeEngine()
    d = engine(tr, True)
    run(d, "a b c", "a")
    run(d, "a b c d", "a b")
    assert tr.prefixes == [None, None]  # one answer is not an agreement yet
    run(d, "a b c d e", "a b c")
    assert tr.prefixes[-1] == "A B C"  # pass k+1 starts with what passes k-1 and k agree on
    assert d.translation == "A B C D E."
    run(d, "a b c d e f", "a b c d")
    assert tr.prefixes[-1] == "A B C D"
    run(d, "a x y", "a x")  # committed source is no longer an extension: full translation
    assert tr.prefixes[-1] is None
    assert d.inc.prefix == "" and d.inc.src == "a x"


def test_nothing_committed_means_full_translations():
    tr = FakeEngine()
    d = engine(tr, True)
    for text in ("a b", "a b c", "a b c d"):
        run(d, text, "")
    assert tr.prefixes == [None, None, None]


def test_default_off(monkeypatch):
    monkeypatch.delenv("TLWU_DRAFT_INCREMENTAL", raising=False)
    tr = FakeEngine()
    d = DraftEngine(None, tr, Renderer(), lambda: (1, np.zeros(10)), "en")
    assert d.inc is None
    for text, c in (("a b c", "a"), ("a b c d", "a b"), ("a b c d e", "a b c")):
        run(d, text, c)
    assert tr.prefixes == [None, None, None]
    monkeypatch.setenv("TLWU_DRAFT_INCREMENTAL", "1")
    assert DraftEngine(None, tr, Renderer(), lambda: (1, np.zeros(10)), "en").inc is not None


def test_final_lines_never_get_a_prefix():
    tr = FakeEngine()
    translate_checked(tr, "a b", "ru", "en", draft=False, prefix="A")
    assert tr.finals == [{}] and tr.prefixes == []


def test_agreed_prefix_cuts_words_and_punctuation():
    assert _agreed_prefix("I go home.", "I go homeward now.", False) == "I go"
    assert _agreed_prefix("I go.", "I go home.", False) == "I go"
    assert _agreed_prefix("我今天去。", "我今天去了商店。", True) == "我今天去"
    inc = IncrementalDraft()
    inc.done("a", None, True)  # engine without raw output: stays on full translations
    assert inc.prefix_for("a b") == ""


class FakeLlm:
    metadata = {"tokenizer.chat_template": "{% for m in messages %}<u>{{ m.content }}{% endfor %}<a>"}

    def __init__(self):
        self.calls = []

    def token_eos(self):
        return 2

    def token_bos(self):
        return 1

    def detokenize(self, toks, special=False):
        return {1: b"<s>", 2: b"</s>"}[toks[0]]

    def tokenize(self, b, add_bos=True, special=False):
        self.calls.append(("tok", b.decode()))
        return list(b)

    def create_completion(self, toks, **k):
        self.calls.append(("completion", k.get("stop")))
        return {"choices": [{"text": "商店。"}]}

    def create_chat_completion(self, msgs, **k):
        self.calls.append(("chat", None))
        return {"choices": [{"message": {"content": "我去商店。"}}]}


def make_hy(tmp_path, llm):
    p = hymt.hymt_path(tmp_path)
    p.parent.mkdir(parents=True)
    p.write_bytes(b"x")
    return hymt.HyMtTranslator(tmp_path, loader=lambda path, gpu: llm)


def test_hymt_continues_forced_prefix(tmp_path, monkeypatch):
    llm = FakeLlm()
    hy = make_hy(tmp_path, llm)
    monkeypatch.setattr(hymt, "chat_prompt", lambda m, msgs: ("<u>PROMPT<a>", "</s>"))
    tr = hy.draft("я иду в магазин", "ru", "zh", prefix="我去")
    assert ("tok", "<u>PROMPT<a>我去") in llm.calls and ("completion", ["</s>"]) in llm.calls
    assert tr.raw == "我去商店。" and tr.text == "我去商店。"
    assert not hy.history  # a draft never adds to the context


def test_hymt_without_template_translates_in_full(tmp_path, monkeypatch):
    llm = FakeLlm()
    hy = make_hy(tmp_path, llm)
    monkeypatch.setattr(hymt, "chat_prompt", lambda m, msgs: None)
    tr = hy.draft("я иду в магазин", "ru", "zh", prefix="我去")
    assert [c[0] for c in llm.calls] == ["chat"] and tr.raw == "我去商店。"


def test_chat_prompt_renders_gguf_template():
    out = hymt.chat_prompt(FakeLlm(), [{"role": "user", "content": "hi"}])
    if importlib.util.find_spec("jinja2") is None:
        assert out is None
    else:
        assert out == ("<u>hi<a>", "</s>")
