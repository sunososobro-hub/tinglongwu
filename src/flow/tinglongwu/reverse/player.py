"""Speak-mode audio output (split from proto.py, #663): the Player thread and the VRAM sampler."""
from __future__ import annotations

import queue
import subprocess
import sys
import threading

import numpy as np


def vram_used_mib() -> int | None:
    try:
        out = subprocess.run(["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
                             capture_output=True, text=True, timeout=10, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
        return int(out.strip().splitlines()[0])
    except Exception:  # noqa: BLE001
        return None


class VramSampler:
    def __init__(self, period: float = 0.25):
        self.period, self.peak, self._stop = period, 0, threading.Event()
        self.t = threading.Thread(target=self._run, daemon=True)

    def _run(self):
        while not self._stop.is_set():
            v = vram_used_mib()
            if v:
                self.peak = max(self.peak, v)
            self._stop.wait(self.period)

    def __enter__(self):
        self.t.start()
        return self

    def __exit__(self, *a):
        self._stop.set()
        self.t.join(2)


PLAY_BLOCK_S = 0.1  # #427: a piece is written in blocks this long, so abort() is noticed within one block
ABORT_JOIN_S = 2.0  # after abort(): wait for the playback thread (one PLAY_BLOCK_S block + closing the stream)


def output_blocksize(platform: str | None = None) -> int | None:
    """#1555: CoreAudio caps the block at the device's frames-per-slice limit (512 on every tested Mac output), so
    on macOS let soundcard use the device's own buffer size; Windows and Linux keep 1024."""
    return None if (platform or sys.platform) == "darwin" else 1024


MIX_BACKLOG_S = 0.3  # #24: at most this much mic audio waits for the output; older audio is dropped (clock drift)


class MicMix:
    """#24 voice-over on Windows / macOS: the live mic (fed from the capture thread) at `percent`% volume, read by
    the player thread one output block at a time. Missing mic audio reads as silence; the backlog is capped so the
    original voice never drifts behind the speaker (the mic and output clocks are not locked)."""

    def __init__(self, percent: int, out_sr: int = 48000, backlog_s: float = MIX_BACKLOG_S):
        self.gain = max(0, min(100, int(percent))) / 100.0
        self.out_sr, self.cap = out_sr, max(1, int(out_sr * backlog_s))
        self._buf = np.zeros(0, np.float32)
        self._lock = threading.Lock()

    def feed(self, frames: np.ndarray, sr: int = 16000) -> None:
        """Capture thread: a block of mic samples (mono, or the first channel is used)."""
        from .logic import resample

        x = np.asarray(frames, dtype=np.float32)
        if x.ndim > 1:
            x = x[:, 0]
        x = resample(x, sr, self.out_sr) * self.gain
        with self._lock:
            self._buf = np.concatenate([self._buf, x])[-self.cap:]

    def take(self, n: int) -> np.ndarray:
        """Player thread: the next n samples (zero-padded when the mic is behind)."""
        out = np.zeros(n, np.float32)
        with self._lock:
            k = min(n, len(self._buf))
            out[:k], self._buf = self._buf[:k], self._buf[k:]
        return out


class Player:
    """Plays 24 kHz mono float chunks on the chosen output device (resampled to `out_sr`) from a worker thread.
    mix (#24, MicMix): the output stream runs continuously and every block also carries the mic at low volume."""

    def __init__(self, device: str | None, out_sr: int = 48000, enabled: bool = True, mix: MicMix | None = None):
        self.out_sr, self.enabled, self.q, self.mix = out_sr, enabled, queue.Queue(), mix
        # macOS: BlackHole 16ch has 16 channels; a mono stream may reach only channel 1, so send identical L/R
        self.ch = 2 if sys.platform == "darwin" else 1
        self.speaker_name = None
        self.notice: str | None = None
        from .live import PlaybackGate

        self.gate = PlaybackGate()
        self._abort = threading.Event()
        if enabled:
            import soundcard as sc

            from ..capture._soundcard import patch_mixformat
            from .logic import match_device
            from .vmic import loop_prone_output

            patch_mixformat()  # #130: players hit the same soundcard mix-format assert as recorders
            speakers = sc.all_speakers()
            try:
                idx = match_device([s.name for s in speakers], device)
            except LookupError:  # #896: a missing output (e.g. no VB-CABLE) must not block listening
                from ..i18n import t

                self.notice = t("player_no_device", device=device)
                print(f"tlwu: {self.notice}", file=sys.stderr, flush=True)
                self.enabled = False
                return
            spk = speakers[idx] if idx is not None else sc.default_speaker()
            self.speaker_name = spk.name
            if sys.platform == "darwin" and loop_prone_output(spk.name):
                raise RuntimeError(
                    f"output device {spk.name!r} is the system-audio capture path (it would be heard by the "
                    f"listen side and loop back). Pass --device with your headphones / 'BlackHole 16ch' "
                    f"(see --list-speakers).")
            self.t = threading.Thread(target=self._run_mixed if mix is not None else self._run, args=(spk,),
                                      daemon=True)
            self.t.start()

    def _run_mixed(self, spk):
        with spk.player(samplerate=self.out_sr, channels=self.ch, blocksize=output_blocksize()) as p:
            self._mixed_loop(p.play)

    def _mixed_loop(self, play) -> None:
        """#24: one PLAY_BLOCK_S block per turn = mic (MicMix) + the current TTS piece (or silence). The None
        sentinel ends the loop after the pieces queued before it; abort() drops what is queued."""
        step = max(1, int(self.out_sr * PLAY_BLOCK_S))
        cur, pos = None, 0
        while True:
            if self._abort.is_set():
                if cur is not None:
                    self.gate.end()
                while (item := self.q.get()) is not None:  # abort() always queues the None sentinel
                    self.gate.end()
                return
            if cur is None:
                try:
                    item = self.q.get_nowait()
                except queue.Empty:
                    item = False
                if item is None:
                    return
                if item is not False:
                    cur, pos = np.asarray(item, np.float32), 0
            block = self.mix.take(step)
            if cur is not None:
                part = cur[pos:pos + step]
                block[:len(part)] += part
                pos += len(part)
            play(np.repeat(np.clip(block, -1.0, 1.0).reshape(-1, 1), self.ch, axis=1))
            if cur is not None and pos >= len(cur):
                cur = None
                self.gate.end()

    def _run(self, spk):
        with spk.player(samplerate=self.out_sr, channels=self.ch, blocksize=output_blocksize()) as p:
            while True:
                item = self.q.get()
                if item is None or self._abort.is_set():
                    if item is not None:
                        self.gate.end()
                        continue  # drop what was queued before / during abort(); the None sentinel follows
                    return
                try:
                    data = np.repeat(item.reshape(-1, 1), self.ch, axis=1)
                    step = max(1, int(self.out_sr * PLAY_BLOCK_S))
                    for i in range(0, len(data), step):
                        if self._abort.is_set():  # #427: leave a long piece within one block on Ctrl+C
                            break
                        p.play(data[i:i + step])
                finally:
                    self.gate.end()

    def push(self, audio: np.ndarray, sr: int) -> None:
        if self.enabled:
            from .logic import resample

            self.gate.start()
            self.q.put(resample(audio, sr, self.out_sr))

    def abort(self) -> None:
        """#427 (Ctrl+C): mute, drop the queued audio and let the playback thread leave the output stream."""
        self.enabled = False
        self._abort.set()
        if getattr(self, "t", None) is not None:
            self.q.put(None)  # the thread drops anything queued before it (gate released per item)

    def close(self, timeout: float = 60) -> None:
        """Play what is queued, then stop the playback thread. After abort() it only waits for that thread (#427:
        a playback thread still inside the PulseAudio stream at interpreter exit could hang the process)."""
        t = getattr(self, "t", None)
        if t is None:
            return
        if self.enabled:
            self.q.put(None)
        t.join(timeout if self.enabled else min(timeout, ABORT_JOIN_S))
        if t.is_alive():
            print("tlwu: audio output did not stop in time", file=sys.stderr, flush=True)
