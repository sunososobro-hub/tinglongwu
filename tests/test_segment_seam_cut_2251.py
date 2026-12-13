"""#2251 child 2: overlap-free seams (TLWU_SEAM_CUT, default on since #2260; =0 opts out). Owner ru meeting run: 38 extra + 10 missed words sat at
segment edges. With seam_cut a forced cut splits in the quietest gap between words and no audio is decoded twice."""
from types import SimpleNamespace

import numpy as np

from tinglongwu.cli import listen_segmenter
from tinglongwu.segment import Segmenter, quiet_point

SR = 16000
WORD, GAP = 0.5, 0.02  # loud word, soft (still voiced) gap between words


def _vad(buf):
    """Fake Silero: anything above the noise floor is speech, so words with short gaps are one long span."""
    on = np.flatnonzero(np.abs(buf) >= 0.01)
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


def _speech(seconds, word=0.27, gap=0.07):
    """Continuous speech: words of `word` s split by voiced gaps of `gap` s; returns audio and the gap centres (s)."""
    parts, gaps, t = [], [], 0.0
    while t < seconds:
        parts.append(np.full(int(word * SR), WORD, np.float32))
        t += word
        parts.append(np.full(int(gap * SR), GAP, np.float32))
        gaps.append(t + gap / 2)
        t += gap
    return np.concatenate(parts), gaps


def _spans(audio, seg):
    read = [0]

    def frames():
        n = SR // 10
        for i in range(0, len(audio), n):
            read[0] += len(audio[i:i + n])
            yield audio[i:i + n]

    out = []
    for s in seg.segments(frames()):
        end = (read[0] - seg.last_trail) / SR
        out.append((round(end - len(s) / SR, 4), round(end, 4)))
    return out


def _audio(speech):
    return np.concatenate([np.zeros(SR // 2, np.float32), speech, np.zeros(2 * SR, np.float32)])


def test_default_forced_cut_resends_the_overlap():
    speech, _ = _speech(10.0)
    spans = _spans(_audio(speech), Segmenter(chunk=3.0, step=0.25, vad_fn=_vad))
    assert len(spans) >= 3
    overlaps = [round(a[1] - b[0], 2) for a, b in zip(spans, spans[1:])]
    assert max(overlaps) >= 0.5  # unchanged default: 0.5 s of speech decoded twice at each forced cut


def test_seam_cut_forced_cuts_land_in_word_gaps_and_never_overlap():
    speech, gaps = _speech(10.0)
    spans = _spans(_audio(speech), Segmenter(chunk=3.0, step=0.25, vad_fn=_vad, seam_cut=True))
    assert len(spans) >= 3
    for a, b in zip(spans, spans[1:]):
        assert abs(a[1] - b[0]) < 1e-3  # contiguous: nothing re-sent, nothing dropped
        cut = a[1] - 0.5  # speech clock (audio starts with 0.5 s silence)
        assert min(abs(cut - g) for g in gaps) <= 0.035 + 1e-3, cut  # inside a gap, not mid-word
    assert spans[0][0] <= 0.5 and spans[-1][1] >= 0.5 + len(speech) / SR  # all speech covered


def test_seam_cut_pause_cut_next_segment_starts_at_previous_end():
    loud = np.full(int(1.0 * SR), WORD, np.float32)
    audio = np.concatenate([np.zeros(SR // 2, np.float32), loud, np.zeros(int(0.8 * SR), np.float32), loud,
                            np.zeros(2 * SR, np.float32)])
    off = _spans(audio, Segmenter(chunk=10.0, step=0.25, vad_fn=_vad))
    on = _spans(audio, Segmenter(chunk=10.0, step=0.25, vad_fn=_vad, seam_cut=True))
    assert len(off) == len(on) == 2
    assert off[1][0] < off[0][1]  # default: the next segment re-sends the previous one's trailing overlap
    assert abs(on[1][0] - on[0][1]) < 1e-3


def test_quiet_point_picks_the_lowest_energy_window():
    buf = np.full(2 * SR, WORD, np.float32)
    buf[int(1.6 * SR):int(1.65 * SR)] = 0.0
    p = quiet_point(buf, 0, len(buf))
    assert int(1.6 * SR) <= p <= int(1.65 * SR)
    assert quiet_point(buf, len(buf) - 10, len(buf)) == len(buf)  # range shorter than one window


def test_listen_segmenter_seam_cut_default_on_for_file_with_opt_out(monkeypatch):
    a = SimpleNamespace(chunk=10.0, no_vad=False, vad_pad=0.1, end_silence=None, file="talk.wav", paced=False)
    monkeypatch.delenv("TLWU_SEAM_CUT", raising=False)
    assert listen_segmenter(a).seam_cut is True  # #2260: default on for file input
    monkeypatch.setenv("TLWU_SEAM_CUT", "1")
    assert listen_segmenter(a).seam_cut is True
    monkeypatch.setenv("TLWU_SEAM_CUT", "0")
    assert listen_segmenter(a).seam_cut is False  # opt-out


def test_listen_segmenter_seam_cut_default_off_on_live_path_2288(monkeypatch):
    """#2288: live mic WER regressed to x1.28-x1.52 of file WER with seams on; live input defaults off."""
    monkeypatch.delenv("TLWU_SEAM_CUT", raising=False)
    mic = SimpleNamespace(chunk=10.0, no_vad=False, vad_pad=0.1, end_silence=None, file=None, mic=True)
    paced = SimpleNamespace(chunk=10.0, no_vad=False, vad_pad=0.1, end_silence=None, file="talk.wav", paced=True)
    assert listen_segmenter(mic).seam_cut is False
    assert listen_segmenter(paced).seam_cut is False  # --paced runs on the live clock
    monkeypatch.setenv("TLWU_SEAM_CUT", "1")
    assert listen_segmenter(mic).seam_cut is True  # explicit opt-in still wins
    monkeypatch.setenv("TLWU_SEAM_CUT", "0")
    assert listen_segmenter(mic).seam_cut is False
