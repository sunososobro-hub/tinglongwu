"""#2077: with --voice the voice output device is never part of the listened (loopback) set."""
from types import SimpleNamespace

import pytest

from tinglongwu import cli
from tinglongwu.capture import select_backend
from tinglongwu.capture.wasapi import WasapiLoopbackSource, listen_names

DEVICES = ["Speakers (Realtek Audio)", "耳機 (WH-1000XM4)", "LG Monitor (NVIDIA High Definition Audio)",
           "Headset Earphone (USB Audio)"]


def args(**k):
    base = dict(voice=True, voice_device="耳機", device=None, file=None, mic=False)
    base.update(k)
    return SimpleNamespace(**base)


def test_voice_device_dropped_from_four_outputs():
    assert listen_names(DEVICES, ("耳機",)) == [DEVICES[0], DEVICES[2], DEVICES[3]]
    assert listen_names(DEVICES) == DEVICES  # no voice: all four


def test_check_returns_exclusion_and_backend_uses_it():
    ex = cli.check_voice_listen(args(), platform="win32", outputs=lambda: DEVICES)
    assert ex == ("耳機",)
    src = select_backend(platform="win32", exclude=ex)
    assert isinstance(src, WasapiLoopbackSource) and src.exclude == ("耳機",)


def test_capture_device_is_voice_device_exits():
    with pytest.raises(RuntimeError, match="voice output.*cannot also be listened to"):
        cli.check_voice_listen(args(device="耳機 (WH"), platform="win32", outputs=lambda: DEVICES)
    with pytest.raises(RuntimeError, match="cannot also be listened to"):  # every platform, not only Windows
        cli.check_voice_listen(args(device="耳機"), platform="linux", outputs=lambda: DEVICES)


def test_nothing_left_to_listen_exits():
    with pytest.raises(RuntimeError, match="no output left to listen to"):
        cli.check_voice_listen(args(), platform="win32", outputs=lambda: ["耳機 (WH-1000XM4)", "CABLE Input"])


def test_no_check_without_voice_device_or_for_mic_and_file():
    boom = lambda: pytest.fail("outputs listed")  # noqa: E731
    assert cli.check_voice_listen(args(voice=False), platform="win32", outputs=boom) == ()
    assert cli.check_voice_listen(args(voice_device=None), platform="win32", outputs=boom) == ()
    assert cli.check_voice_listen(args(mic=True, device="耳機"), platform="win32", outputs=boom) == ()
    assert cli.check_voice_listen(args(file="x.wav"), platform="win32", outputs=boom) == ()
    # an unlistable audio stack skips the empty-set check but still excludes the voice device
    assert cli.check_voice_listen(args(), platform="win32", outputs=lambda: None) == ("耳機",)


def test_named_capture_of_voice_device_refused_by_source():
    class Spk:
        def __init__(self, name):
            self.name, self.id = name, name

    class SC:
        def all_speakers(self):
            return [Spk(n) for n in DEVICES]

    src = WasapiLoopbackSource("耳機", exclude=("耳機",))
    with pytest.raises(RuntimeError, match="our own voice output"):
        src._pick_microphone(SC())
