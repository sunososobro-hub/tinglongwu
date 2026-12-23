"""#24: speak_selftest --original-voice N measures the source clip in the cable recording (synthetic audio only)."""
import importlib.util
import types
from pathlib import Path

import numpy as np
import pytest

pytest.importorskip("scipy")
_spec = importlib.util.spec_from_file_location(
    "speak_selftest_ov", Path(__file__).resolve().parent.parent / "scripts" / "speak_selftest.py")
st = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(st)

CLIP_SR, REC_SR = 16000, 48000


def voice(seconds, sr, seed, on=1.5, off=0.6):
    """Band-limited noise bursts: speech-like, and two seeds are uncorrelated (the clip vs the TTS voice)."""
    rng = np.random.default_rng(seed)
    n = int(sr * seconds)
    x = np.convolve(rng.standard_normal(n), np.ones(6) / 6, mode="same")
    t = np.arange(n) / sr
    x = x * ((t % (on + off)) < on)
    return (0.3 * x / (np.abs(x).max() + 1e-9)).astype(np.float32)


def up(x):
    from scipy.signal import resample_poly

    return resample_poly(x, REC_SR // CLIP_SR, 1).astype(np.float32)  # 16 k -> 48 k, as the cable path resamples


def recording(percent, lag_s=0.7, tts_seed=2, drift_ms=0.0):
    """What CABLE Output would hold: the TTS voice plus the clip at percent %, delayed by lag_s (plus a slow drift)."""
    clip = voice(20, CLIP_SR, seed=1)
    tts = up(voice(22, CLIP_SR, seed=tts_seed))
    rec = tts.copy()
    if percent:
        c = up(clip) * (percent / 100.0)
        if drift_ms:  # the clip clock runs drift_ms slower over the whole clip
            src = np.arange(len(c)) * (1 - drift_ms / 1000 / 20)
            c = np.interp(src, np.arange(len(c)), c).astype(np.float32)
        a0 = int(lag_s * REC_SR)
        rec[a0:a0 + len(c)] += c[:len(rec) - a0]
    return rec, clip, tts


@pytest.mark.parametrize("percent", [25, 50])
def test_gain_matches_the_mixed_in_percent(percent):
    rec, clip, _ = recording(percent, drift_ms=2.0)
    m = st.mix_presence(rec, REC_SR, clip, CLIP_SR)
    assert m["gain"] == pytest.approx(percent / 100, rel=0.1)
    assert m["lag_s"] == pytest.approx(0.7, abs=0.01)
    assert m["windows"] >= 10
    assert st.mix_verdict(percent, m["gain"], m["windows"]) == []


def test_no_clip_reads_as_absent_and_fails_a_mix_run():
    rec, clip, _ = recording(0)
    m = st.mix_presence(rec, REC_SR, clip, CLIP_SR)
    assert abs(m["gain"]) < st.MIX_OFF_MAX_GAIN
    assert st.mix_verdict(0, m["gain"], m["windows"]) == []
    assert st.mix_verdict(25, m["gain"], m["windows"])  # --original-voice 25 but nothing mixed in -> FAIL


def test_clip_present_in_an_off_run_fails():
    rec, clip, _ = recording(25)
    m = st.mix_presence(rec, REC_SR, clip, CLIP_SR)
    assert st.mix_verdict(0, m["gain"], m["windows"])


def test_residual_keeps_the_tts_and_drops_the_clip():
    rec, clip, tts = recording(25)
    m = st.mix_presence(rec, REC_SR, clip, CLIP_SR)
    tts_s = st.speech_stats(tts, REC_SR)["speech_s"]
    got = st.speech_stats(m["residual"], st.MIX_SR)
    assert got["speech_s"] == pytest.approx(tts_s, rel=0.05)
    # the clip alone at 25 % with no TTS: almost nothing is left once it is subtracted
    only = np.zeros(int(22 * REC_SR), np.float32)
    c = up(clip) * 0.25
    only[int(0.7 * REC_SR):int(0.7 * REC_SR) + len(c)] = c
    m2 = st.mix_presence(only, REC_SR, clip, CLIP_SR)
    assert st.speech_stats(m2["residual"], st.MIX_SR)["rms_all_dbfs"] < st.speech_stats(only, REC_SR)["rms_all_dbfs"] - 20


def test_proto_args_pass_the_flag_only_when_asked():
    a = types.SimpleNamespace(tts_python="py", tts_model="m", models_dir=None, to="en", mt="auto", whisper=None)
    assert "--original-voice" not in st._proto_args(a, "win32")
    a.original_voice = 25
    args = st._proto_args(a, "win32")
    assert args[args.index("--original-voice") + 1] == "25"
    assert args[args.index("--device") + 1] == st.CABLE_IN


def test_clip_blocks_fit_the_mic_mix_backlog():
    """0.5 s clip blocks overflow MicMix's 0.3 s backlog and lose clip audio; the mix run feeds 100 ms blocks."""
    from tinglongwu.reverse.player import MicMix

    def kept(block_s):
        mm = MicMix(100, out_sr=REC_SR)
        x = np.ones(int(CLIP_SR * block_s), np.float32)
        mm.feed(x, CLIP_SR)
        return float(np.count_nonzero(mm.take(REC_SR))) / (block_s * REC_SR)

    assert kept(0.5) < 0.7
    assert kept(st.MIX_CLIP_BLOCK_S) == pytest.approx(1.0, abs=0.01)


def test_cli_refuses_the_mix_check_off_windows(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(st.sys, "platform", "linux")
    assert st.main(["--clip", str(tmp_path / "x.wav"), "--original-voice", "25"]) == 1
    assert "Windows-only" in capsys.readouterr().err
