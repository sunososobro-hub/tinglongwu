"""#2073: the acronym round-trip report (behaviour: import and call, fake voice and recognizer)."""
import importlib.util
from pathlib import Path

from tinglongwu.reverse import tts_acronyms, tts_client

_p = Path(__file__).resolve().parents[1] / "scripts" / "eval_tts_acronyms.py"
_spec = importlib.util.spec_from_file_location("eval_tts_acronyms", _p)
ev = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ev)


def test_15_core_acronyms_all_in_the_shipped_map_and_every_sentence_has_only_its_acronym():
    cases = ev.load_cases()
    core = {c["acronym"] for c in cases if c["set"] == "core"}
    assert len(core) == 15 and {"KASAN", "DFS", "UAF", "MLO", "WFDMA"} <= core  # the ones the issue names
    mapped = [c for c in cases if not c.get("accept")]  # a case with an accepted spoken form is left to the voice
    assert {c["acronym"] for c in mapped} <= set(tts_acronyms.load_map()) and len(tts_acronyms.load_map()) >= 15
    rx = tts_acronyms.build_regex(tts_acronyms.load_map())
    assert all(rx.findall(c["en"]) == [c["acronym"]] for c in mapped)
    assert all(rx.findall(c["en"]) == [] for c in cases if c.get("accept"))


def test_judge():
    assert ev.judge("DFS", "Check DFS now.") == "exact"
    assert ev.judge("DFS", "Check D.F.S. now.") == ev.judge("DFS", "check d-f-s now") == "exact"
    assert ev.judge("DFS", "Check D F S now.") == "spelled"
    assert ev.judge("MU-MIMO", "tested MU MIMO with") == "spelled"
    assert ev.judge("KASAN", "add Casin to") == ev.judge("KASAN", "") == "miss"
    assert ev.judge("DMA", "the WFDMA block") == "miss"  # inside another word


def test_judge_accepts_the_spoken_form_of_a_case():
    """#2073: NAPI is said "nappy"; the map leaves it alone and the case accepts that reading."""
    napi = next(c for c in ev.load_cases() if c["acronym"] == "NAPI")
    assert ev.judge("NAPI", "The network driver uses Nappy to receive packets.", napi["accept"]) == "exact"
    assert ev.judge("NAPI", "uses Nappy to", ()) == "miss"
    assert ev.judge("NAPI", "uses NIPI to", napi["accept"]) == "miss"
    from tinglongwu.reverse import tts_acronyms as ta
    assert "NAPI" not in ta.load_map() and ta.respell("uses NAPI to") == "uses NAPI to"


def test_main_counts_core_only_and_turns_the_map_off_for_the_control(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    sent, closed = [], []

    def speak(text, speaker):
        sent.append((speaker, tts_client.respell(text, "en")))
        return text, speaker

    def hear(text, speaker):
        if speaker == 0 and ("KASAN" in text or "DFS" in text):
            return "a | `b` @c"
        return text

    out = tmp_path / "t.md"
    assert ev.main(["--out", str(out)], (speak, hear, lambda: closed.append(1))) == 0
    md = out.read_text("utf-8")
    assert closed == [1] and len(sent) == 60
    assert "kay-san" in sent[0][1] and "KASAN" in sent[40][1]
    assert "- try_text voice 4 (bm_george): core exact 15/15 (needs 14: met), 0 more spelled apart; extra exact 5/5" in md
    assert "- app default voice 0 (am_michael): core exact 13/15 (needs 14: not met)" in md
    assert "| KASAN | core | exact | miss: `a / 'b' @c` | exact |" in md
    assert tts_client.respell is tts_acronyms.respell  # restored


def test_recheck_re_hears_only_non_exact_clips_and_never_changes_the_counts(tmp_path, monkeypatch):
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    again = []

    def speak(text, speaker):
        return text, speaker

    def hear(text, speaker):
        return "add Casin" if speaker == 0 and "KASAN" in text else text

    def recheck(text, speaker):
        again.append((text, speaker))
        return "Please add KASAN to the debug build."

    out = tmp_path / "t.md"
    assert ev.main(["--out", str(out), "--recheck", "medium"], (speak, hear, lambda: None, recheck)) == 0
    md = out.read_text("utf-8")
    assert len(again) == 1 and again[0][1] == 0  # the one miss, same audio
    assert "- app default voice 0 (am_michael): core exact 14/15 (needs 14: met)" in md
    assert "Non-exact clips re-heard with whisper-medium (not counted): 1/1 exact" in md
    assert "- KASAN, app default voice 0 (am_michael): exact" in md
    out2 = tmp_path / "u.md"
    assert ev.main(["--out", str(out2)], (speak, hear, lambda: None, recheck)) == 0  # no --recheck: off
    assert len(again) == 1 and "re-heard" not in out2.read_text("utf-8")
