"""Linux virtual microphone for reverse mode (PipeWire via pipewire-pulse, or PulseAudio).

Creates a null sink `tlwu_sink` and a source `tlwu_mic` remapped from its monitor; the Russian TTS audio is
played to `tlwu_sink`, and Google Meet / Zoom pick `tlwu_mic` as their microphone. The modules are unloaded on exit.
Windows keeps VB-CABLE.  macOS: no module loading; the TTS is played to the installed "BlackHole 16ch" device, which
Meet/Zoom pick as their microphone ("BlackHole 2ch" is reserved for capturing system audio, see capture/macos.py).
EXPERIMENTAL: written without a Linux or macOS machine to test on.
"""
from __future__ import annotations

from .. import diag as _diag
from ..vbcable import WIN_CABLE, match_device_index, pick_win_cable  # noqa: F401 - #1664

import atexit
import subprocess
import sys

SINK = "tlwu_sink"
MIC = "tlwu_mic"


def is_linux() -> bool:
    return sys.platform.startswith("linux")


MAC_VMIC = "BlackHole 16ch"   # speak side: TTS goes here, Meet's microphone = this device
MAC_CAPTURE = "BlackHole 2ch"  # listen side: system audio (Multi-Output Device) is recorded from this one
# Output names that feed the listen side (or are not a real speaker): playing TTS there would loop into listening.
_MAC_LOOP_PRONE = ("blackhole 2ch", "multi-output", "多重輸出", "多輸出", "aggregate", "聚集", "tlwu-out")


def is_macos() -> bool:
    return sys.platform == "darwin"


def pick_mac_vmic(names: list[str], want: str = MAC_VMIC) -> str:
    """Output device name to use as the macOS virtual microphone (first name containing `want`, case-insensitive)."""
    for n in names:
        if want.casefold() in n.casefold():
            return n
    raise RuntimeError(
        f"virtual microphone {want!r} not found among the output devices {list(names)}.\n"
        f"Install it with:  brew install --cask blackhole-16ch   (then restart the Mac so CoreAudio sees it); "
        f"or use --no-vmic and choose --device yourself.")


def loop_prone_output(name: str | None) -> bool:
    """True if playing TTS on this macOS output would be recorded by the listen side (BlackHole 2ch / Multi-Output)."""
    n = (name or "").casefold()
    return any(k in n for k in _MAC_LOOP_PRONE)


def load_commands(sink: str = SINK, mic: str = MIC) -> list[list[str]]:
    """The two `pactl load-module` calls (each prints the new module id on stdout)."""
    return [
        ["pactl", "load-module", "module-null-sink", f"sink_name={sink}",
         f"sink_properties=device.description={sink}"],
        ["pactl", "load-module", "module-remap-source", f"master={sink}.monitor", f"source_name={mic}",
         f"source_properties=device.description={mic}"],
    ]


def unload_command(module_id: str) -> list[str]:
    return ["pactl", "unload-module", str(module_id)]


class VirtualMic:
    """Context manager / explicit open()+close(); `run` is injectable for tests (default subprocess.run)."""

    def __init__(self, sink: str = SINK, mic: str = MIC, run=None):
        self.sink, self.mic = sink, mic
        self._run = run or (lambda cmd: subprocess.run(cmd, capture_output=True, text=True, timeout=15))
        self.ids: list[str] = []

    def open(self) -> VirtualMic:
        try:
            for cmd in load_commands(self.sink, self.mic):
                r = self._run(cmd)
                if r.returncode != 0:
                    raise RuntimeError(f"{' '.join(cmd[:3])} failed: {(r.stderr or r.stdout or '').strip()}")
                self.ids.append(r.stdout.strip())
        except FileNotFoundError as e:  # pactl missing
            self.close()
            raise RuntimeError("pactl not found; install pulseaudio-utils (PipeWire: pipewire-pulse) ") from e
        except BaseException:
            self.close()
            raise
        atexit.register(self.close)
        return self

    def close(self) -> None:
        """Unload in reverse order (the remap source depends on the sink). Safe to call twice."""
        while self.ids:
            mid = self.ids.pop()
            try:
                self._run(unload_command(mid))
            except Exception:  # noqa: BLE001 - best effort on exit
                _diag.swallowed(__name__)
                pass

    def __enter__(self) -> VirtualMic:
        return self.open()

    def __exit__(self, *a) -> None:
        self.close()


# #2104 voice-over: the user's real microphone quietly under the translation, mixed into tlwu_sink (Linux only).
# The listen side records the default speaker's monitor and skips tlwu_ sinks (capture/pulse.py), so the loopback
# never reaches it; the speak side's ASR still reads the real microphone directly.
ORIG_TAG = "tlwu_original_voice"


def loopback_command(source: str, sink: str = SINK, latency_msec: int = 30) -> list[str]:
    """`pactl load-module module-loopback` from the --mic source into our sink (prints the module id)."""
    return ["pactl", "load-module", "module-loopback", f"source={source}", f"sink={sink}",
            f"latency_msec={int(latency_msec)}", f"sink_input_properties=media.name={ORIG_TAG}",
            "source_dont_move=true", "sink_dont_move=true"]


def volume_command(sink_input: str, percent: int) -> list[str]:
    return ["pactl", "set-sink-input-volume", str(sink_input), f"{int(percent)}%"]


def find_sink_input(listing: str, module_id: str, tag: str = ORIG_TAG) -> str | None:
    """Sink input id of our loopback in `pactl list sink-inputs` output: `Owner Module: <id>` (PulseAudio) or the
    media.name tag (pipewire-pulse may not report the owner module)."""
    cur, by_tag = None, None
    for line in listing.splitlines():
        s = line.strip()
        if s.startswith("Sink Input #"):
            cur = s[len("Sink Input #"):].strip()
        elif cur and s == f"Owner Module: {module_id}":
            return cur
        elif cur and by_tag is None and s.replace(" ", "") == f'media.name="{tag}"':
            by_tag = cur
    return by_tag


def clamp_percent(n) -> int:
    return max(0, min(100, int(n)))


class OriginalVoice:
    """#2104: module-loopback <mic> -> tlwu_sink at `percent`% volume; open()/close() like VirtualMic (close is
    idempotent and also registered with atexit). `run` is injectable for tests."""

    def __init__(self, source: str, percent: int, sink: str = SINK, run=None):
        self.source, self.percent, self.sink = source, clamp_percent(percent), sink
        self._run = run or (lambda cmd: subprocess.run(cmd, capture_output=True, text=True, timeout=15))
        self.ids: list[str] = []

    def _ok(self, cmd: list[str]):
        r = self._run(cmd)
        if r.returncode != 0:
            raise RuntimeError(f"{' '.join(cmd[:3])} failed: {(r.stderr or r.stdout or '').strip()}")
        return r

    def open(self) -> OriginalVoice:
        try:
            self.ids.append(self._ok(loopback_command(self.source, self.sink)).stdout.strip())
            sid = find_sink_input(self._ok(["pactl", "list", "sink-inputs"]).stdout, self.ids[0])
            if sid is None:  # never leave the original voice at full volume
                raise RuntimeError("could not find the loopback's sink input to set its volume")
            self._ok(volume_command(sid, self.percent))
        except FileNotFoundError as e:
            self.close()
            raise RuntimeError("pactl not found; install pulseaudio-utils (PipeWire: pipewire-pulse) ") from e
        except BaseException:
            self.close()
            raise
        atexit.register(self.close)
        return self

    def close(self) -> None:
        while self.ids:
            mid = self.ids.pop()
            try:
                self._run(unload_command(mid))
            except Exception:  # noqa: BLE001 - best effort on exit
                _diag.swallowed(__name__)


def original_voice_skip_reason(percent: int, linux: bool, vmic_on: bool, live: bool,
                               virtual_out: bool = False) -> str | None:
    """None = mix it in (Linux virtual mic: pactl loopback; #24 Windows / macOS with a virtual output: in-process
    MicMix); otherwise the one line printed when --original-voice N > 0 is ignored. virtual_out: the speech goes
    only to VB-CABLE "CABLE Input" / "BlackHole 16ch", never to speakers (the mic would hear itself)."""
    if percent <= 0:
        return None
    if not (linux and vmic_on) and (linux or not virtual_out):
        return ("--original-voice needs the virtual mic (Linux tlwu_mic, Windows 'CABLE Input', macOS "
                "'BlackHole 16ch'); ignored (--no-vmic, another --device, or no voice output)")
    if not live:
        return "--original-voice needs live input (--mic); ignored"
    return None
