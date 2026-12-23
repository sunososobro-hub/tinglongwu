"""#2083 live check scoring (eval/tlwu_eval/speak_cut_2083.py): which runs count as a pass, on fake records."""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "eval"))
from tlwu_eval import speak_cut_2083 as sc  # noqa: E402

ENDS = [7.0, 9.0, 11.5, 13.2, 16.0]  # sentence ends in the clip (s)
T0 = 100.0
S = sc.SCRIPT


def rec(source, text="一句話", at=4.0):
    return {"source": source, "text": text, "first_audio_at": None if at is None else T0 + at}


def good():
    return [rec(S[0], "大家好，這是我翻譯工具的展示，翻譯在我自己的筆電上執行，所以我能聽到中文。", 8.0),
            rec(" ".join(S[1:4]), at=12.0), rec(S[4], at=18.0)]


def test_whole_script_spoken_passes():
    r = sc.score(good(), T0, ENDS)
    assert r["pass"] and r["laptop"] and r["back_to_back"] and r["none_lost"] and r["early"]
    assert r["first_start_s"] == 12.0 and r["third_end_s"] == 13.2


def test_laptop_sentence_cut_in_two_fails():
    """The owner's field-test failure: '...runs on my own' sent, then 'laptop so I can hear Chinese.'."""
    recs = [rec("Hello, this is a demo of my translation tool, the translation runs on my own...", at=6.0),
            rec("laptop so I can hear Chinese.", "筆電，所以我能聽到中文。", 8.0)] + good()[1:]
    r = sc.score(recs, T0, ENDS)
    assert not r["laptop"] and not r["laptop_whole"] and not r["pass"]


def test_laptop_sent_twice_fails():
    r = sc.score(good() + [rec("on my own laptop so I can hear Chinese.", "筆電", 9.0)], T0, ENDS)
    assert r["laptop_lines"] == 2 and not r["laptop"]


def test_laptop_missing_from_the_chinese_fails():
    recs = good()
    recs[0]["text"] = "大家好，這是展示。"
    assert not sc.score(recs, T0, ENDS)["laptop"]


def test_lost_sentence_after_a_forced_cut_fails():
    """Owner field test 3: the sentences after a forced cut produced no line at all."""
    recs = good()[:1] + [rec(S[1] + " " + S[2], at=12.0)]
    r = sc.score(recs, T0, ENDS)
    assert not r["back_to_back"] and not r["none_lost"] and r["found"] == [True, True, True, False, False]


def test_line_with_no_audio_is_not_spoken():
    recs = good()
    recs[2]["first_audio_at"] = None
    r = sc.score(recs, T0, ENDS)
    assert r["back_to_back"] and not r["none_lost"]


def test_late_start_fails_only_early():
    recs = good()
    recs[1]["first_audio_at"] = T0 + 14.0  # after the third sentence ended at 13.2 s
    r = sc.score(recs, T0, ENDS)
    assert not r["early"] and r["laptop"] and r["none_lost"] and not r["pass"]
    assert "start-time line" in sc.markdown([r], ENDS)


def test_key_phrases_are_ordered_words_not_substrings():
    assert sc.has_keys("I hope this tool can help them!", sc.KEYS[3])
    assert not sc.has_keys("help them, I hope", sc.KEYS[3])
    assert not sc.has_keys("It is free and open sourced", ("open source",))


def test_clip_sentences_are_joined_without_pause():
    one = np.concatenate([np.zeros(8000, np.float32), np.full(16000, 0.5, np.float32), np.zeros(8000, np.float32)])
    parts = [sc.trim(one), sc.trim(one)]
    clip, ends = sc.join(parts, lead=1.0, tail=1.0)
    k = int(0.03 * sc.SR)
    assert len(parts[0]) == 16000 + 2 * k  # 0.5 s of silence each side cut to 0.03 s
    assert ends == [pytest.approx(1.0 + len(parts[0]) / sc.SR, abs=1e-3), pytest.approx(1.0 + 2 * len(parts[0]) / sc.SR,
                                                                                         abs=1e-3)]
    assert len(clip) == 2 * sc.SR + 2 * len(parts[0])
    assert sc.trim(np.zeros(100, np.float32)).size == 0


def test_speak_cmd_runs_the_owner_settings(tmp_path):
    from types import SimpleNamespace

    a = SimpleNamespace(mic="Room-Mic-2083", max_seg=6.0, out_device="tlwu_out2083", kokoro_python="py",
                        kokoro_model="km", models_dir=None, whisper=None)
    cmd = sc.speak_cmd(tmp_path / "r.jsonl", a)
    i = cmd.index("--max-seg")
    assert cmd[i + 1] == "6.0" and "--debug-latency" in cmd and "--end-silence" not in cmd
    assert cmd[cmd.index("--from") + 1] == "en" and cmd[cmd.index("--to") + 1] == "zh"
    assert cmd[cmd.index("--device") + 1].startswith("tlwu_")  # echo-free output, as the owner's virtual mic
