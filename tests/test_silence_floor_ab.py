import importlib.util
import math
from pathlib import Path

import numpy as np

_spec = importlib.util.spec_from_file_location("silence_floor_ab", Path(__file__).resolve().parents[1] / "scripts/bench/silence_floor_ab.py")
ab = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ab)


class T:
    def __init__(self, text, no_speech=0.0):
        self.text, self.no_speech = text, no_speech


def test_scale_and_synth_hit_target_level():
    for kind in ("noise", "hum", "music"):
        x = ab.synth(kind, -63.0, seconds=2)
        assert abs(20 * math.log10(ab.rms(x)) + 63.0) < 0.1
    assert np.array_equal(ab.synth("noise", -60, 1, seed=3), ab.synth("noise", -60, 1, seed=3))


def test_floor_decides_what_reaches_asr():
    quiet = ab.synth("noise", -70.0, seconds=1)  # -70 dBFS: below -60 floor, above -80 floor
    assert not ab.reaches_asr(quiet, 1e-3)
    assert ab.reaches_asr(quiet, 1e-4)
    calls = []

    def asr(c):
        calls.append(1)
        return T("some invented line")

    assert ab.count_false_lines([quiet], 1e-3, asr) == 0 and not calls
    assert ab.count_false_lines([quiet], 1e-4, asr) == 1


def test_hallucination_filter_lines_not_counted_and_speech_stats():
    c = ab.synth("hum", -60.0, seconds=1)
    assert ab.count_false_lines([c], 1e-4, lambda x: T("Субтитры сделал DimaTorzok")) == 0
    assert ab.speech_stats([c, c], 1e-4, lambda x: T("one two three")) == (2, 6)
    assert ab.speech_stats([c], 1e-1, lambda x: T("one")) == (0, 0)
    assert "| x | app VAD | -80 | 1 | - | 0.50 |" in ab.table([("x", "app VAD", 1e-4, 1, None, None, 0.5)])


def test_words_recovered_counts_reference_words_in_order_not_invented_ones():
    assert ab.words_recovered("Мама мыла раму.", "мама и папа мыла раму") == 3
    assert ab.words_recovered("Мама мыла раму.", "совсем другой текст") == 0
    c = ab.synth("hum", -63.0, seconds=1)
    assert ab.speech_stats([c], 1e-4, lambda x: T("one two three"), refs=["one three"]) == (1, 2)


def test_split_pieces_are_judged_on_their_own_level():
    loud, quiet = ab.synth("noise", -50.0, seconds=1), ab.synth("noise", -70.0, seconds=1)
    clip = np.concatenate([loud, quiet])
    halves = lambda c: [c[:ab.SR], c[ab.SR:]]  # noqa: E731
    assert ab.count_false_lines([clip], 1e-3, lambda x: T("line"), halves) == 1
    assert ab.count_false_lines([clip], 1e-4, lambda x: T("line"), halves) == 2
    assert ab.count_false_lines([clip], 1e-4, lambda x: T("line"), lambda c: []) == 0  # the VAD heard no speech


def test_no_level_sits_on_a_floor():
    for db in ab.SPEECH_DB + ab.NOISE_DB + ab.MUSIC_DB:
        assert all(abs(db - 20 * math.log10(f)) >= 1 for f in ab.FLOORS)


def test_quote_makes_asr_text_inert():
    assert ab.quote("hi `x`\n@someone") == "`hi 'x' @someone`"


def _speech_set(root):
    import json

    import soundfile as sf
    sf.write(root / "ru_001.wav", ab.synth("music", -20.0, seconds=2), ab.SR)
    rows = [{"lang": "en", "wav": "none.wav", "ref_text": "skip"}, {"lang": "ru", "wav": "ru_001.wav", "ref_text": "раз два"}]
    (root / "manifest.jsonl").write_text("\n".join(json.dumps(r) for r in rows), "utf-8")


def test_main_reports_both_paths_and_the_added_false_lines(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    monkeypatch.setattr(ab, "app_vad", lambda c: [])  # the VAD drops everything
    _speech_set(tmp_path)

    class Rec:
        def transcribe(self, x):
            return T("раз два")

    out = tmp_path / "t.md"
    assert ab.main(["--data", str(tmp_path), "--out", str(out)], recognizer=Rec) == 0
    text = out.read_text("utf-8")
    assert "| (a) quiet speech | whole clip | -60 | 0 | 0/2 | - |" in text
    assert "| (a) quiet speech | whole clip | -80 | 1 | 2/2 | - |" in text
    # 4 noise levels, one above -60 dBFS: the lower floor lets the other 3 of 4 clips through, 6 clips per minute
    assert "- (b) room noise / fan hum, whole clip: -80 dBFS adds +4.50 false lines/min (over the limit of 1)" in text
    assert "- (b) room noise / fan hum, app VAD: -80 dBFS adds +0.00 false lines/min (within the limit of 1)" in text
    assert text.count("\n- whole clip, floor") == ab.MAX_SHOWN


def test_recordings_are_cut_and_scaled(tmp_path):
    import soundfile as sf
    from fetch_nonspeech import CLIPS
    (tmp_path / "nonspeech").mkdir()
    for name, *_ in CLIPS:
        sf.write(tmp_path / "nonspeech" / name, ab.synth("noise", -30.0, seconds=25), ab.SR)
    got = ab.nonspeech_clips(tmp_path, "music", (-40.0, -70.0))
    assert len(got) == sum(c[1] == "music" for c in CLIPS) * ab.PIECES * 2
    assert {len(c) for _, c in got} == {int(ab.CLIP_S * ab.SR)}
    assert abs(20 * math.log10(ab.rms(got[1][1])) + 70.0) < 0.1 and got[1][0].endswith("-70 dBFS")


def test_fetch_checks_the_pin(tmp_path):
    import hashlib

    import pytest
    from fetch_nonspeech import fetch
    good = ("a.wav", "noise", "https://x/", "a (b).wav", hashlib.sha256(b"ok").hexdigest())
    urls = []
    d = fetch(tmp_path, lambda u: urls.append(u) or b"ok", (good,))
    assert (d / "a.wav").read_bytes() == b"ok" and urls == ["https://x/a%20%28b%29.wav"]
    fetch(tmp_path, lambda u: 1 / 0, (good,))  # already there with the right hash: no download
    with pytest.raises(SystemExit, match="differs from the pin"):
        fetch(tmp_path / "other", lambda u: b"changed", (good,))
    assert not (tmp_path / "other" / "nonspeech" / "a.wav").exists()


def test_empty_speech_dir_is_an_error(tmp_path):
    import pytest
    with pytest.raises(SystemExit):
        ab.speech_clips(tmp_path, 5)
