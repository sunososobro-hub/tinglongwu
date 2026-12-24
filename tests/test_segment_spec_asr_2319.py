"""#2319 (spike, TLWU_SPEC_ASR): the segmenter announces a tentative segment during a pause, once per pause, and the
real cut reports the same (epoch, speech end) when the speaker really stopped."""
import numpy as np

from tinglongwu.segment import TENTATIVE_S, Segmenter

SR = 16000


def _vad(buf):
    """Fake Silero: loud samples are speech; gaps over 0.3 s split spans."""
    on = np.flatnonzero(np.abs(buf) >= 0.2)
    if not len(on):
        return []
    spans, a, prev = [], on[0], on[0]
    for i in on[1:]:
        if i - prev > int(0.3 * SR):
            spans.append((int(a), int(prev) + 1))
            a = i
        prev = i
    spans.append((int(a), int(prev) + 1))
    return spans


def _audio(*parts):
    return np.concatenate([np.full(int(sec * SR), v, np.float32) for v, sec in parts])


def _run(audio, spec=True):
    seg = Segmenter(chunk=10.0, vad_fn=_vad)
    told, cuts = [], []
    if spec:
        seg.on_tentative = lambda a, ep, end: told.append((ep, end, len(a)))
    for out in seg.segments(audio[i:i + SR // 10] for i in range(0, len(audio), SR // 10)):
        cuts.append((seg.epoch - 1, seg.last_speech_end, len(out)))
    return told, cuts


def test_spec_asr_one_tentative_per_pause_and_the_cut_matches_it():
    told, cuts = _run(_audio((0.6, 2.0), (0.0, 1.5)))
    assert len(told) == 1  # at most once per pause, though several steps see the silence before the cut
    ep, end, _ = told[0]
    assert (ep, end) == (0, 2 * SR)
    assert cuts[0][:2] == (0, 2 * SR)  # same epoch and speech end -> the consumer may use the tentative result


def test_spec_asr_speech_resumes_after_a_tentative_one_is_discarded():
    told, cuts = _run(_audio((0.6, 2.0), (0.0, 0.55), (0.6, 1.0), (0.0, 1.5)))  # 0.55 s: below min_silence 0.6
    assert [t[:2] for t in told] == [(0, 2 * SR), (0, int(3.55 * SR))]  # a new pause after more speech: new one
    assert len(cuts) == 1 and cuts[0][:2] == (0, int(3.55 * SR))
    assert told[0][1] != cuts[0][1]  # the first tentative no longer matches the real cut: it is discarded


def test_spec_asr_off_or_on_yields_the_same_segments():
    audio = _audio((0.6, 2.0), (0.0, 0.45), (0.6, 1.0), (0.0, 1.5), (0.6, 1.2), (0.0, 1.0))
    assert _run(audio, spec=False)[1] == _run(audio, spec=True)[1]
    assert _run(audio, spec=False)[0] == []


def test_spec_asr_waits_for_tentative_s_of_silence_and_forced_cuts_have_no_speech_end():
    told, _ = _run(_audio((0.6, 2.0), (0.0, TENTATIVE_S - 0.1), (0.6, 1.0)))
    assert told == []  # a 0.15 s gap is no pause
    seg = Segmenter(chunk=2.0, vad_fn=_vad)
    seg.last_speech_end = 123
    audio = _audio((0.6, 5.0))
    forced = [seg.last_speech_end for _ in seg.segments(audio[i:i + SR // 10] for i in range(0, len(audio), SR // 10))
              if seg.last_forced]
    assert forced and all(e is None for e in forced)
