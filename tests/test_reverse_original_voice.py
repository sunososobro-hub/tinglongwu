"""#2104 / #24: --original-voice N mixes the real microphone under the translation (voice-over): Linux pactl loopback into tlwu_sink, Windows / macOS in-process MicMix into the virtual cable."""
import os
import queue
import subprocess
import threading
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from tinglongwu.reverse import proto, vmic
from tinglongwu.reverse.player import MicMix, Player
from tinglongwu.reverse.args import build_parser

COMMON = Path(__file__).resolve().parent.parent / "scripts" / "tlwu_common.sh"

PW_LISTING = """Sink Input #57
\tDriver: protocol-native.c
\tOwner Module: 12
\tProperties:
\t\tmedia.name = "Playback"
Sink Input #91
\tDriver: PipeWire
\tOwner Module: n/a
\tProperties:
\t\tmedia.name = "tlwu_original_voice"
"""
PA_LISTING = """Sink Input #5
\tOwner Module: 30
Sink Input #8
\tOwner Module: 31
"""


def _fake(calls, listing=PA_LISTING, fail_on=None):
    def run(cmd):
        calls.append(cmd)
        if fail_on and fail_on in cmd:
            return SimpleNamespace(returncode=1, stdout="", stderr="boom")
        if cmd[:3] == ["pactl", "list", "sink-inputs"]:
            return SimpleNamespace(returncode=0, stdout=listing, stderr="")
        return SimpleNamespace(returncode=0, stdout="31\n", stderr="")
    return run


def test_original_voice_flag_parsing():
    p = build_parser()
    assert p.parse_args(["--mic"]).original_voice == 0
    assert p.parse_args(["--mic", "--original-voice", "25"]).original_voice == 25
    for bad in ("101", "-1", "x"):
        with pytest.raises(SystemExit):
            p.parse_args(["--mic", "--original-voice", bad])


def test_original_voice_loopback_command_exact():
    assert vmic.loopback_command("alsa_input.usb-mic") == [
        "pactl", "load-module", "module-loopback", "source=alsa_input.usb-mic", "sink=tlwu_sink", "latency_msec=30",
        "sink_input_properties=media.name=tlwu_original_voice", "source_dont_move=true", "sink_dont_move=true"]
    assert vmic.volume_command("8", 25) == ["pactl", "set-sink-input-volume", "8", "25%"]


def test_original_voice_find_sink_input_pulse_and_pipewire():
    assert vmic.find_sink_input(PA_LISTING, "31") == "8"
    assert vmic.find_sink_input(PW_LISTING, "77") == "91"  # pipewire-pulse: matched by the media.name tag
    assert vmic.find_sink_input("Sink Input #3\n\tOwner Module: 4\n", "77") is None


def test_original_voice_open_sets_volume_and_close_unloads_once():
    calls = []
    ov = vmic.OriginalVoice("alsa_input.x", 25, run=_fake(calls)).open()
    assert calls[0][:3] == ["pactl", "load-module", "module-loopback"]
    assert calls[2] == ["pactl", "set-sink-input-volume", "8", "25%"]
    ov.close()
    ov.close()  # idempotent (atexit + finally)
    assert calls[3:] == [["pactl", "unload-module", "31"]]


def test_original_voice_no_sink_input_unloads_and_raises():
    calls = []
    with pytest.raises(RuntimeError, match="sink input"):
        vmic.OriginalVoice("src", 25, run=_fake(calls, listing="")).open()
    assert calls[-1] == ["pactl", "unload-module", "31"]  # never left playing at 100 %


def test_original_voice_volume_failure_rolls_back():
    calls = []
    with pytest.raises(RuntimeError, match="boom"):
        vmic.OriginalVoice("src", 25, run=_fake(calls, fail_on="set-sink-input-volume")).open()
    assert calls[-1] == ["pactl", "unload-module", "31"]


def test_original_voice_skip_reasons():
    assert vmic.original_voice_skip_reason(0, True, True, True) is None
    assert vmic.original_voice_skip_reason(25, True, True, True) is None
    for linux, vm in ((False, False), (True, False)):  # Windows / macOS on speakers, or --no-vmic / --device
        assert "needs the virtual mic" in vmic.original_voice_skip_reason(25, linux, vm, True)
    assert "--mic" in vmic.original_voice_skip_reason(25, True, True, False)
    # #24: Windows / macOS with VB-CABLE / BlackHole 16ch mix in-process; Linux keeps needing tlwu_mic
    assert vmic.original_voice_skip_reason(25, False, False, True, virtual_out=True) is None
    assert "--mic" in vmic.original_voice_skip_reason(25, False, False, False, virtual_out=True)
    assert vmic.original_voice_skip_reason(25, True, False, True, virtual_out=True) is not None


@pytest.mark.parametrize("platform,device", [("win32", "CABLE Input (VB-Audio Virtual Cable)"),
                                             ("darwin", "BlackHole 16ch")])
def test_original_voice_mixes_in_process_on_windows_macos(monkeypatch, capsys, platform, device):
    monkeypatch.setattr(vmic.sys, "platform", platform)
    a, vm = _args(device=device, preview_device=None, out_sr=48000), []
    assert proto._start_original_voice(a, vm, False, True, factory=_OV)
    assert vm == [] and isinstance(a.mic_mix, MicMix) and a.mic_mix.gain == 0.25  # no pactl loopback
    assert "25%" in capsys.readouterr().out


@pytest.mark.parametrize("device,preview", [("Speakers (Realtek)", None), ("CABLE Input", "Headphones")])
def test_original_voice_never_mixed_into_audible_output(monkeypatch, capsys, device, preview):
    monkeypatch.setattr(vmic.sys, "platform", "win32")
    a = _args(device=device, preview_device=preview)
    assert not proto._start_original_voice(a, [], False, True, factory=_OV)
    assert not hasattr(a, "mic_mix") and "ignored" in capsys.readouterr().out


def test_micmix_resamples_scales_and_caps_backlog():
    m = MicMix(50, out_sr=48000, backlog_s=0.3)
    m.feed(np.full(1600, 0.4, np.float32))  # 0.1 s at 16 kHz -> 4800 samples at 48 kHz
    got = m.take(6000)
    assert np.allclose(got[100:4700], 0.2, atol=1e-3) and np.all(got[4800:] == 0)  # silence when the mic is behind
    for _ in range(10):  # 1 s fed, nothing read: only the newest 0.3 s is kept
        m.feed(np.full(1600, 0.4, np.float32))
    assert len(m.take(48000).nonzero()[0]) <= int(48000 * 0.3)


class _Gate:
    def __init__(self):
        self.ended = 0

    def end(self):
        self.ended += 1


def _mixed_player(mix, ch=1):
    p = Player.__new__(Player)
    p.out_sr, p.ch, p.mix, p.q, p.gate, p._abort = 1000, ch, mix, queue.Queue(), _Gate(), threading.Event()
    return p


def test_mixed_player_adds_tts_on_top_of_mic_and_plays_queue_before_stopping():
    mix = MicMix(10, out_sr=1000)
    mix.feed(np.full(1000, 1.0, np.float32), sr=1000)  # 0.3 s backlog cap -> 300 samples of 0.1
    p = _mixed_player(mix)
    p.q.put(np.full(150, 0.5, np.float32))
    p.q.put(None)
    blocks = []
    p._mixed_loop(lambda b: blocks.append(b[:, 0].copy()))
    out = np.concatenate(blocks)
    assert np.allclose(out[:100], 0.6)  # block 1 (PLAY_BLOCK_S = 100 samples): TTS 0.5 + mic 0.1
    assert np.allclose(out[100:150], 0.6) and np.allclose(out[150:200], 0.1)  # TTS ends mid-block, mic goes on
    assert p.gate.ended == 1 and len(out) == 200  # the sentinel ends the stream after the queued piece


def test_mixed_player_abort_drops_queue_and_releases_gate():
    p = _mixed_player(MicMix(25, out_sr=1000))
    p.q.put(np.zeros(500, np.float32))
    p.q.put(np.zeros(500, np.float32))
    p._abort.set()
    p.q.put(None)
    played = []
    p._mixed_loop(played.append)
    assert played == [] and p.gate.ended == 2 and p.q.empty()


class _OV:
    def __init__(self, source, pct):
        self.source, self.pct = source, pct

    def open(self):
        return self


def _args(**kw):
    return SimpleNamespace(**{"original_voice": 25, "mic": "", "mic_name": "USB Mic", "allow_monitor": False, **kw})


def test_original_voice_start_goes_first_in_cleanup_list(monkeypatch, capsys):
    monkeypatch.setattr(vmic.sys, "platform", "linux")
    vm = ["virtual-mic", "listen"]
    assert proto._start_original_voice(_args(), vm, True, True, source_id=lambda n, m: "alsa.usb", factory=_OV)
    assert isinstance(vm[0], _OV) and vm[0].source == "alsa.usb" and vm[0].pct == 25  # unloaded before tlwu_sink
    assert "25%" in capsys.readouterr().out


@pytest.mark.parametrize("platform,vmic_on", [("win32", False), ("darwin", False), ("linux", False)])
def test_original_voice_ignored_with_one_line(monkeypatch, capsys, platform, vmic_on):
    monkeypatch.setattr(vmic.sys, "platform", platform)
    vm = []
    assert not proto._start_original_voice(_args(), vm, vmic_on, True, factory=_OV)
    out = capsys.readouterr().out.strip().splitlines()
    assert vm == [] and len(out) == 1 and "ignored" in out[0]


def test_original_voice_pactl_failure_does_not_stop_session(monkeypatch, capsys):
    monkeypatch.setattr(vmic.sys, "platform", "linux")

    class Bad(_OV):
        def open(self):
            raise RuntimeError("pactl not found")

    vm = []
    assert not proto._start_original_voice(_args(), vm, True, True, source_id=lambda n, m: "s", factory=Bad)
    assert vm == [] and "not mixed in" in capsys.readouterr().err


def _menu(script, tmp_path, lang="en"):
    env = {**os.environ, "TLWU_UI_LANG": lang, "TLWU_CONFIG_DIR": str(tmp_path)}
    r = subprocess.run(["bash", "-c", f'. "{COMMON.as_posix()}"; tlwu_load_i18n; {script}'], env=env,
                       capture_output=True, text=True, encoding="utf-8", check=True)
    return r.stdout


@pytest.mark.parametrize("lang,off", [("en", "off"), ("zh-TW", "關")])
def test_original_voice_menu_toggle_is_remembered(tmp_path, lang, off):
    show = 'm M_OPT_ORIGVOICE "$(tlwu_original_voice_label)"'
    assert off in _menu(show, tmp_path, lang) and "V)" in _menu(show, tmp_path, lang)
    _menu("tlwu_toggle_original_voice", tmp_path)
    assert (tmp_path / "config").read_text().strip() == "original_voice=25"
    assert "25%" in _menu(show, tmp_path, lang)
    assert _menu("tlwu_original_voice", tmp_path).strip() == "25"
    _menu("tlwu_toggle_original_voice", tmp_path)
    assert _menu("tlwu_original_voice", tmp_path).strip() == "0"

