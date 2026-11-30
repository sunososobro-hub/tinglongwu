"""#2062: optional pre-MT disfluency cleaner (deletes only, glossary terms kept, off by default) + its eval set."""
import json

from tinglongwu import disfluency as d
from tinglongwu.cli import parse_args
from tinglongwu.glossary import load_builtin
from tinglongwu.gui.core import settings_to_argv
from tinglongwu.settings import DEFAULTS
from tinglongwu.translate import Translation
from tlwu_eval import disfluency as ev
from tlwu_eval.__main__ import main

SET = "eval/disfluency_cases.jsonl"


class FakeLlm:
    def __init__(self, reply=None, boom=False):
        self.reply, self.boom, self.calls = reply, boom, 0

    def create_chat_completion(self, messages, **kw):
        self.calls += 1
        if self.boom:
            raise RuntimeError("model gone")
        return {"choices": [{"message": {"content": self.reply}}]}


class Echo:
    takes_context = True

    def __init__(self):
        self.seen, self.glossary, self.llm = [], None, None

    def translate(self, text, src, tgt, context=None):
        self.seen.append((text, context))
        return Translation(None, text.upper())

    def draft(self, text, src, tgt):
        self.seen.append((text, "draft"))
        return Translation(None, text)


def test_disfluency_rules_clean_stutters_restarts_fillers():
    g = load_builtin("en")
    assert d.clean("I I I think the the s- server is, is down", "en", g) == "I think the server is down"
    assert d.clean("Um, so we we need to, we need to restart the daemon", "en", g) == \
        "So we need to restart the daemon"
    assert d.clean("W-we deployed the uh driver", "en", g) == "We deployed the driver"
    assert d.clean("Э-э, мы мы проверили, мы проверили прошивку", "ru", load_builtin("ru")) == "Мы проверили прошивку"
    assert d.clean("我我我覺得這個，這個問題要重啟", "zh", load_builtin("zh")) == "我覺得這個問題要重啟"
    assert d.clean("謝謝大家，我們看看", "zh", None) == "謝謝大家，我們看看"  # two in a row is reduplication
    assert d.clean("The server is down.", "en", g) == "The server is down."  # fluent line untouched


def test_disfluency_reduction_guard_rejects_paraphrase_and_reorder():
    assert d.is_reduction("the the server is down", "the server is down")
    assert not d.is_reduction("the server is down", "the host is down")  # changed word
    assert not d.is_reduction("the server is down", "is the server down")  # reordered
    assert not d.is_reduction("the server is down", "")
    assert not d.is_reduction("我覺得", "我認為")


def test_disfluency_falls_back_to_raw_when_a_rule_loses_a_glossary_term(monkeypatch):
    monkeypatch.setattr(d, "rule_clean", lambda text, lang: "we restart the")  # a reduction that drops "daemon"
    raw = "we restart the daemon"
    assert d.clean(raw, "en", load_builtin("en")) == raw
    assert d.clean(raw, "en", None) == "we restart the"  # same rule result is kept when no term is at stake


def test_disfluency_llm_pass_is_guarded():
    g = load_builtin("en")
    raw = "So, like, we need to restart the daemon"
    assert d.clean(raw, "en", g, FakeLlm("So we need to restart the daemon")) == "So we need to restart the daemon"
    assert d.clean(raw, "en", g, FakeLlm("We must reboot the service")) == raw  # paraphrase -> rule result
    assert d.clean(raw, "en", g, FakeLlm("So we need to restart the")) == raw  # lost a glossary term
    assert d.clean(raw, "en", g, FakeLlm(boom=True)) == raw  # model error -> rule result


def test_disfluency_off_by_default_and_wrapper_only_when_on():
    assert DEFAULTS["clean_disfluency"] is False
    s = dict(DEFAULTS)
    assert "--clean-disfluency" not in settings_to_argv(s)
    assert "--clean-disfluency" in settings_to_argv({**s, "clean_disfluency": True})
    assert parse_args([]).clean_disfluency is None
    assert parse_args(["--clean-disfluency"]).clean_disfluency == "rules"
    assert parse_args(["--clean-disfluency", "llm"]).clean_disfluency == "llm"


def test_disfluency_translator_cleans_before_mt_and_forwards():
    inner = Echo()
    tr = d.DisfluencyTranslator(inner, glossary_for=lambda lang: None)
    assert tr.translate("uh the the server", "en", "zh", context="prev").text == "THE SERVER"
    assert tr.draft("the the server", "en", "zh").text == "the server"
    assert inner.seen == [("the server", "prev"), ("the server", "draft")]
    assert tr.takes_context is True and len(tr.clean_ms) == 2
    tr.glossary = "G"
    assert inner.glossary == "G" and tr.glossary == "G"
    llm_inner = Echo()
    llm_inner.llm = FakeLlm("the server")
    d.DisfluencyTranslator(llm_inner, "rules", lambda lang: None).translate("the server", "en", "zh")
    assert llm_inner.llm.calls == 0  # rules mode never calls the model
    d.DisfluencyTranslator(llm_inner, "llm", lambda lang: None).translate("the server", "en", "zh")
    assert llm_inner.llm.calls == 1


def test_disfluency_eval_set_shape():
    cases = ev.load_cases(SET)
    assert len(cases) >= 30
    langs = {c["pair"].split("->")[0] for c in cases}
    assert {"en", "ru", "zh"} <= langs
    assert all(c["src"] != c["clean"] for c in cases)  # every line is disfluent
    terms = sum(bool(load_builtin(c["pair"].split("->")[0]).relevant(c["src"])) for c in cases)
    assert terms >= 5  # engineering terms included


def test_disfluency_eval_report_with_and_without_mt(tmp_path, capsys):
    cases = ev.load_cases(SET)
    rep = ev.run(cases, d.clean, load_builtin, translate=lambda t, s, g: t)
    assert rep["n"] == len(cases) and rep["terms_kept"] == 100.0
    assert rep["src_chrf"]["clean"] > rep["src_chrf"]["raw"]
    assert set(rep["mt_chrf"]) == {"raw", "clean"}
    out = tmp_path / "dis.json"
    assert main(["--disfluency-cases", SET, "--no-mt", "--out", str(out)]) == 0
    saved = json.loads(out.read_text(encoding="utf-8"))
    assert "mt_chrf" not in saved and saved["mode"] == "rules"
    assert "glossary terms kept: 100.0%" in capsys.readouterr().out


def test_disfluency_eval_report_names_mode_and_mt_backend(tmp_path, capsys, monkeypatch):
    from tinglongwu import mt_backend

    monkeypatch.setattr(mt_backend, "last_backend", "vulkan")
    out = tmp_path / "dis.json"
    assert main(["--disfluency-cases", SET, "--disfluency-mode", "llm", "--out", str(out)],
                translate=lambda t, s, g: t) == 0
    saved = json.loads(out.read_text(encoding="utf-8"))
    assert saved["backend"] == "vulkan" and saved["mode"] == "llm"
    text = capsys.readouterr().out
    assert "MT backend: vulkan" in text and "cleaner mode: llm" in text
    assert main(["--disfluency-cases", SET, "--no-mt", "--out", str(out)]) == 0
    assert "backend" not in json.loads(out.read_text(encoding="utf-8"))
