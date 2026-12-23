"""#2116: meeting mode option D, both sides share ONE whisper.cpp Vulkan model behind one priority queue.

With each side on its own whisper.cpp Vulkan context, the two sides submit to the iGPU at once and both slow down
5-7x (owner A/B on an AMD 760M, #2116). Here one model is loaded once and one worker thread runs every decode, so
the iGPU only ever sees one job.

Order (SharedASR.pick):
1. a side that already waited behind one request of another side goes next (no starvation either way);
2. otherwise a final segment (the speaker just stopped) before a streaming draft (partial);
3. otherwise the oldest request. Within a side requests are FIFO.

Per-side settings stay per side: each side keeps its own WhisperCppVulkanRecognizer (language lock, candidates,
glossary, lang_file) and passes its language with every request. If the shared Vulkan model cannot be loaded, both
sides fall back to the CPU (faster-whisper) with exactly one warning."""
from __future__ import annotations

import itertools
import sys
import threading
from collections import deque
from pathlib import Path

from .asr_vulkan import WhisperCppVulkanRecognizer, _load_backend
from .vulkan_hint import fallback_line

SHARED_LINE = "tlwu: ASR shared on vulkan (one model, both sides)"


class _Req:
    __slots__ = ("side", "audio", "language", "final", "seq", "done", "result", "error", "op", "limits")

    def __init__(self, side, audio, language, final, seq, op="transcribe", limits=None):
        self.side, self.audio, self.language, self.final, self.seq = side, audio, language, bool(final), seq
        self.op = op  # "transcribe" | "detect" (#2118: the speak side's language check, queued like a final)
        self.limits = limits  # asr_vulkan.DecodeLimits (#2312) or None = the backend's fixed settings
        self.done = threading.Event()
        self.result = None
        self.error: BaseException | None = None


class SharedASR:
    """One backend (`transcribe(audio, language)`), one worker thread, one queue per side. start=False leaves the
    worker off so tests can drive the queue with step()."""

    def __init__(self, backend, *, start: bool = True):
        self.backend = backend
        self._cv = threading.Condition()
        self._q: dict[str, deque] = {}
        self._waited: dict[str, int] = {}  # side -> requests of other sides served while this side had one queued
        self._seq = itertools.count()
        self._closed = False
        self._thread = None
        if start:
            self._thread = threading.Thread(target=self._loop, name="tlwu-asr-shared", daemon=True)
            self._thread.start()

    def enqueue(self, side: str, audio, language, final: bool = True, op: str = "transcribe", limits=None) -> _Req:
        with self._cv:
            if self._closed:
                raise RuntimeError("shared ASR is closed")
            r = _Req(side, audio, language, final, next(self._seq), op, limits)
            self._q.setdefault(side, deque()).append(r)
            self._waited.setdefault(side, 0)
            self._cv.notify()
            return r

    def submit(self, side: str, audio, language, final: bool = True, op: str = "transcribe", limits=None):
        """Queue one decode and block until the worker ran it; returns the backend's result (or raises its error)."""
        r = self.enqueue(side, audio, language, final, op, limits)
        if self._thread is None:  # no worker (tests): run the queue in this thread
            while not r.done.is_set():
                self.step()
        r.done.wait()
        if r.error is not None:
            raise r.error
        return r.result

    def pick(self):
        """The next request (removed from its queue), or None. Caller holds self._cv."""
        heads = [q[0] for q in self._q.values() if q]
        if not heads:
            return None
        starved = [r for r in heads if self._waited.get(r.side, 0) >= 1]
        r = min(starved, key=lambda x: x.seq) if starved else min(heads, key=lambda x: (not x.final, x.seq))
        self._q[r.side].popleft()
        self._waited[r.side] = 0
        for side, q in self._q.items():
            if side != r.side and q:
                self._waited[side] = self._waited.get(side, 0) + 1
        return r

    def _run(self, r: _Req) -> None:
        try:
            if r.op == "detect":
                fn = getattr(self.backend, "detect_language", None)
                r.result = fn(r.audio) if fn is not None else None
            else:
                kw = {} if r.limits is None else {"limits": r.limits}
                r.result = self.backend.transcribe(r.audio, r.language, **kw)
        except BaseException as e:  # noqa: BLE001 - handed to the waiting side, the worker keeps running
            r.error = e
        finally:
            r.audio = None
            r.done.set()

    def step(self) -> _Req | None:
        """Run the next request in this thread (the worker's body; tests call it directly)."""
        with self._cv:
            r = self.pick()
        if r is not None:
            self._run(r)
        return r

    def _loop(self) -> None:
        while True:
            with self._cv:
                while not self._closed and not any(self._q.values()):
                    self._cv.wait()
                if self._closed:
                    return
                r = self.pick()
            self._run(r)

    def close(self) -> None:
        with self._cv:
            self._closed = True
            pending = [r for q in self._q.values() for r in q]
            for q in self._q.values():
                q.clear()
            self._cv.notify_all()
        for r in pending:
            r.error = RuntimeError("shared ASR is closed")
            r.done.set()
        close = getattr(self.backend, "close", None)
        if close is not None:
            close()


class SideBackend:
    """What one side's recognizer sees as its backend: the WhisperCppBackend call shape, routed through the queue."""

    def __init__(self, shared: SharedASR, side: str):
        self.shared, self.side = shared, side

    def transcribe(self, audio, language, final: bool = True, limits=None):
        return self.shared.submit(self.side, audio, language, final, limits=limits)

    def detect_language(self, audio):
        return self.shared.submit(self.side, audio, None, True, op="detect")


class SharedSideRecognizer(WhisperCppVulkanRecognizer):
    """A side's recognizer on the shared model: its drafts (partial) are queued as drafts, so finals go first."""

    shared = True
    _draft_kw = {"final": False}


_lock = threading.Lock()
_state: dict = {"shared": None, "failed": False}


def _default_load(mdir, size):
    from . import mt_backend

    if not mt_backend.vulkan_available():
        raise ImportError("no Vulkan loader")
    return _load_backend(mt_backend.vulkan_pack_dir(), Path(mdir), size)


def get_shared(mdir, size: str, *, load=None, say=None, start: bool = True) -> SharedASR | None:
    """The process's shared model: loaded by the first side that asks, reused by the other (its size wins). None when
    the load failed: one warning for the first side, silence for the second (both then use the CPU)."""
    say = say or (lambda m: print(m, file=sys.stderr, flush=True))
    with _lock:
        if _state["shared"] is not None or _state["failed"]:
            return _state["shared"]
        try:
            backend = (load or _default_load)(mdir, size)
        except Exception as e:  # noqa: BLE001 - missing pack / model, driver, out of memory: CPU for both sides
            _state["failed"] = True
            if isinstance(e, FileNotFoundError):
                say(fallback_line("missing_model", use="ASR", size=size))
            else:
                say(fallback_line("init_failed", use="ASR", error=f"{type(e).__name__}: {e}"))
            return None
        _state["shared"] = SharedASR(backend, start=start)
        say(SHARED_LINE)
        return _state["shared"]


def reset() -> None:
    """Forget the process's shared model (tests; a new meeting in the same process)."""
    with _lock:
        shared, _state["shared"], _state["failed"] = _state["shared"], None, False
    if shared is not None:
        shared.close()


def side_recognizer(side: str, mdir, size: str, lang: str, *, cpu_factory, load=None, say=None, **kw):
    """(recognizer, backend) for one side: the shared Vulkan model when it loads ("vulkan"), else
    cpu_factory("cpu") ("cpu"). kw = the side's own WhisperCppVulkanRecognizer settings (glossary, candidates,
    lang_file, ...)."""
    shared = get_shared(mdir, size, load=load, say=say)
    if shared is None:
        return cpu_factory("cpu"), "cpu"
    handle = SideBackend(shared, side)
    # pack_dir is not used: the loader hands back this side's handle on the already loaded model
    rec = SharedSideRecognizer(mdir, size, lang, pack_dir=Path(mdir), backend_loader=lambda *_a: handle, **kw)
    return rec, "vulkan"
