"""#2083: speak mode holds the unfinished tail of a force-cut (--max-seg) segment and merges it with the next one."""
import threading
from types import SimpleNamespace

import numpy as np

from tinglongwu.reverse.fragments import FragmentHold, Quiet, join_text, split_finished
from tinglongwu.reverse.live import capture_segments, echo_free_output, recognize_utterances
from tinglongwu.segment import Segmenter

SR = 16000


def test_cut_sentence_is_sent_once_whole():
    h = FragmentHold()
    assert h.push("Hello, this is a demo of my translation tool, the translation runs on my own", True, 6) == []
    out = h.push("own laptop so I can hear Chinese.", False, 4)
    assert out == ["Hello, this is a demo of my translation tool, the translation runs on my own laptop so I can "
                   "hear Chinese."]
    assert not h.pending


def test_back_to_back_sentences_finished_ones_go_out_at_once():
    h = FragmentHold()
    sent = h.push("I speak English and you hear Chinese. Many people find it hard", True, 10)
    assert sent == ["I speak English and you hear Chinese."]  # before the third sentence is even spoken
    sent += h.push("to talk with foreigners. I hope this tool can help them.", True, 10)
    assert sent == ["I speak English and you hear Chinese.",
                    "Many people find it hard to talk with foreigners. I hope this tool can help them."]
    assert not h.pending


def test_held_tail_waits_at_most_two_seconds_of_silence():
    h = FragmentHold()
    assert h.push("It is free and...", True, 10) == []
    assert h.quiet(1.5) == []
    assert h.quiet(2.0) == ["It is free and"]
    assert h.flush() == []


def test_pause_cut_and_finished_forced_cut_are_not_delayed():
    h = FragmentHold()
    assert h.push("Thank you for watching", False, 2) == ["Thank you for watching"]
    assert h.push("It runs on my laptop.", True, 6) == ["It runs on my laptop."]
    assert not h.pending


def test_split_and_join_helpers():
    assert split_finished("It is free and...") == ("", "It is free and...")
    assert split_finished("Done. Next one") == ("Done.", "Next one")
    assert split_finished("你好。我是") == ("你好。", "我是")
    assert join_text("It is free and...", "open source") == "It is free and open source"
    assert join_text("我在我的", "我的電腦上") == "我在我的電腦上"


class _Asr:
    def __init__(self, items):
        self.items = list(items)

    def transcribe(self, seg):
        text, logprob = self.items.pop(0)
        return SimpleNamespace(text=text, no_speech=0.0, avg_logprob=logprob)


def _loud(seconds):
    return (np.ones(int(seconds * SR)) * 0.1).astype(np.float32)


def test_short_low_confidence_tail_is_merged_not_dropped():
    asr = _Asr([("It is free and...", -0.3), ("open source.", -1.5)])
    segs = [(_loud(10), True), (_loud(0.2), False)]  # 0.2 s < gate.MIN_DUR_S and logprob < gate.LOGPROB_MIN alone
    assert list(recognize_utterances(segs, asr, src="en", hold=FragmentHold())) == ["It is free and open source."]


def test_same_tail_alone_is_still_dropped_without_a_held_fragment():
    asr = _Asr([("open source.", -1.5)])
    assert list(recognize_utterances([(_loud(1), False)], asr, src="en", hold=FragmentHold())) == []


def test_held_tail_sent_after_quiet_items_and_at_end_of_input():
    asr = _Asr([("It is free and", -0.3)])
    out = recognize_utterances([(_loud(6), True), Quiet(1.0), Quiet(2.0)], asr, src="en", hold=FragmentHold())
    assert list(out) == ["It is free and"]
    asr = _Asr([("It is free and", -0.3)])
    assert list(recognize_utterances([(_loud(6), True)], asr, src="en", hold=FragmentHold())) == ["It is free and"]


def test_capture_segments_meta_passes_forced_flag_and_quiet():
    class Seg:
        on_quiet, last_forced, last_pause = None, False, 0.0

        def segments(self, frames):
            list(frames)
            self.last_forced = True
            yield _loud(1)
            self.on_quiet(0.5)
            self.last_forced = False
            yield _loud(1)

    src = SimpleNamespace(frames=lambda: iter([np.zeros(10, np.float32)]))
    got = list(capture_segments(src, Seg(), threading.Event(), meta=True))
    assert [type(g).__name__ for g in got] == ["tuple", "Quiet", "tuple"]
    assert [g[1] for g in got if isinstance(g, tuple)] == [True, False]
    assert got[1].seconds == 0.5


def test_no_audio_lost_after_a_forced_cut_when_vad_misses_a_step():
    n = int(0.5 * SR)  # one 0.5 s frame per segmenter step
    talk_end = 10 * n  # 5 s of speech with no pause, then 2 s of silence
    calls = [0]

    def vad(buf):  # sample value = its index in the input, so the fake VAD knows where speech is
        k = calls[0]
        calls[0] += 1
        if k in (4, 5):  # the two steps right after the forced cut (2 s chunk): Silero misses a mid-word restart
            return []
        speech = np.flatnonzero(buf < talk_end)
        return [(int(speech[0]), int(speech[-1]) + 1)] if len(speech) else []

    s = Segmenter(chunk=2.0, min_silence=0.6, step=0.5, overlap=0.5, vad_fn=vad)
    audio = np.arange(14 * n, dtype=np.float32)
    segs = list(s.segments(iter([audio[i * n:(i + 1) * n] for i in range(14)])))
    held = set(np.concatenate(segs).astype(int).tolist())
    assert set(range(talk_end)) <= held  # every speech sample reached a segment (none trimmed away)


def test_echo_free_output_only_for_virtual_devices_without_preview():
    assert echo_free_output("tlwu_sink")
    assert echo_free_output("CABLE Input (VB-Audio Virtual Cable)")
    assert echo_free_output("BlackHole 16ch")
    assert not echo_free_output(None)
    assert not echo_free_output("Speakers (Realtek)")
    assert not echo_free_output("tlwu_sink", SimpleNamespace(enabled=True))
