"""ASR engine selection with a whisper.cpp Vulkan option (#782, part 1 of #747).

cuda > vulkan > cpu, same order and TLWU_DEVICE override as the MT backend (mt_backend.choose_backend). The Vulkan
recognizer loads its backend lazily (#783: vulkan-pack/whisper/ holds the whisper.cpp Vulkan build, part 2); any init failure
falls back to the CPU engine with exactly one stderr line, never a crash.
"""
from __future__ import annotations

import ctypes
import math
import os
import sys
import threading
from pathlib import Path
from typing import NamedTuple

import numpy as np

from . import mt_backend
from .asr import SAMPLE_RATE, WARMUP_S, FasterWhisperRecognizer, Recognizer, Transcript, token_cap
from .langfollow import SPEAK_LANGS, clear_lang, script_lang, write_lang
from .repeat import filter_hallucination
from .vulkan_hint import fallback_line


WHISPER_DIR = "whisper"  # vulkan-pack/whisper/: the whisper.cpp build, apart from llama.cpp's own ggml libraries
WHISPER_LIB = "tlwu-whisper.dll" if sys.platform == "win32" else "libtlwu-whisper.so"
WHISPER_ABI = 1  # = TLWU_WHISPER_ABI in scripts/whisper_vulkan/tlwu_whisper.cpp
MODEL_DIR = "whisper-cpp"  # models/whisper-cpp/ggml-<size>.bin (whisper.cpp needs its own ggml model files)
_TEXT_MAX = 8192

# #2312 TLWU_ASR_FIT=1: encode a window just longer than the segment instead of Whisper's fixed 30 s.
FIT_MARGIN_S = 2.0                  # silence kept after the segment
FIT_MIN_S, FIT_MAX_S = 5.0, 30.0    # window limits; 30 s = the full window
AUDIO_CTX_PER_S = 50                # Whisper encoder positions per second (1500 = 30 s)
DEFAULT_TEMP_INC = -1.0             # "whisper.cpp's own temperature_inc" in tlwu_whisper_transcribe2


class DecodeLimits(NamedTuple):
    """Per-call settings of tlwu_whisper_transcribe2 (#2312)."""
    audio_ctx: int = 0                          # encoder positions, 0 = full window
    max_tokens: int = 0                         # 0 = no cap
    temperature_inc: float = DEFAULT_TEMP_INC   # 0 = one decode pass


def fit_enabled() -> bool:
    return os.environ.get("TLWU_ASR_FIT", "").strip() == "1"


def fit_limits(seconds: float, live: bool) -> DecodeLimits:
    """The limits for one segment: a window fitted to its length; live adds one pass and the CPU engine's token cap."""
    window = min(FIT_MAX_S, max(FIT_MIN_S, seconds + FIT_MARGIN_S))
    ctx = math.ceil(window * AUDIO_CTX_PER_S)
    return DecodeLimits(ctx, token_cap(seconds), 0.0) if live else DecodeLimits(ctx)


class WhisperCppBackend:
    """ctypes binding of the pack's tlwu-whisper library (#783). Only plain types cross the boundary; the C side
    builds whisper_full_params against the pinned whisper.h. One whisper context, calls serialized (not thread safe)."""

    def __init__(self, lib_path: Path, model_path: Path, use_gpu: bool = True, load=ctypes.CDLL, threads=None):
        self._lock = threading.Lock()  # first: close() (also via __del__) takes it even when __init__ raised
        self._ctx = None
        if not Path(lib_path).is_file():
            raise ImportError(f"whisper.cpp Vulkan library not found: {lib_path}")
        if not Path(model_path).is_file():
            raise FileNotFoundError(f"whisper.cpp model not found: {model_path}")
        lib = load(str(lib_path))
        lib.tlwu_whisper_abi.restype = ctypes.c_int
        abi = lib.tlwu_whisper_abi()
        if abi != WHISPER_ABI:
            raise ImportError(f"{Path(lib_path).name}: C API version {abi}, the app needs {WHISPER_ABI}")
        lib.tlwu_whisper_init.restype = ctypes.c_void_p
        lib.tlwu_whisper_init.argtypes = [ctypes.c_char_p, ctypes.c_int]
        lib.tlwu_whisper_free.argtypes = [ctypes.c_void_p]
        lib.tlwu_whisper_transcribe.restype = ctypes.c_int
        f = ctypes.POINTER(ctypes.c_float)
        lib.tlwu_whisper_transcribe.argtypes = [ctypes.c_void_p, f, ctypes.c_int, ctypes.c_char_p, ctypes.c_int,
                                                ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_int, f, f]
        self._lib = lib
        self._threads = threads or min(4, os.cpu_count() or 1)
        self._ctx = lib.tlwu_whisper_init(str(model_path).encode("utf-8"), 1 if use_gpu else 0)
        if not self._ctx:
            raise RuntimeError(f"whisper.cpp could not load {Path(model_path).name}")

    def _transcribe2(self):
        """#2312: the C function that takes DecodeLimits, or None when the pack's library predates it."""
        fn = getattr(self, "_fn2", None)
        if fn is None:
            try:
                fn = self._lib.tlwu_whisper_transcribe2
            except AttributeError:
                fn = False
            else:
                f = ctypes.POINTER(ctypes.c_float)
                fn.restype = ctypes.c_int
                fn.argtypes = [ctypes.c_void_p, f, ctypes.c_int, ctypes.c_char_p, ctypes.c_int,
                               ctypes.c_int, ctypes.c_int, ctypes.c_float,
                               ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_int, f, f]
            self._fn2 = fn
        return fn or None

    def can_fit(self) -> bool:
        """#2312: the installed library honours DecodeLimits (TLWU_ASR_FIT=1 has an effect)."""
        return self._transcribe2() is not None

    def transcribe(self, audio: np.ndarray, language: str | None, limits: DecodeLimits | None = None):
        """(text, lang, no_speech_prob, avg_logprob), or None when whisper.cpp found no text. limits (#2312): None =
        the C side's fixed settings; a library without tlwu_whisper_transcribe2 ignores them, with one note."""
        pcm = np.ascontiguousarray(audio, dtype=np.float32)
        text = ctypes.create_string_buffer(_TEXT_MAX)
        lang = ctypes.create_string_buffer(16)
        no_speech, logprob = ctypes.c_float(0.0), ctypes.c_float(0.0)
        with self._lock:
            if not self._ctx:
                raise RuntimeError("whisper.cpp context is closed")
            fn, extra = self._lib.tlwu_whisper_transcribe, ()
            if limits is not None:
                fn2 = self._transcribe2()
                if fn2 is not None:
                    fn, extra = fn2, tuple(limits)
                elif not getattr(self, "_fit_noted", False):
                    self._fit_noted = True
                    print("tlwu: TLWU_ASR_FIT=1 has no effect: the installed Vulkan pack is too old for it",
                          file=sys.stderr, flush=True)
            rc = fn(self._ctx, pcm.ctypes.data_as(ctypes.POINTER(ctypes.c_float)), int(pcm.size),
                    (language or "auto").encode("ascii"), self._threads, *extra, text, _TEXT_MAX, lang, 16,
                    ctypes.byref(no_speech), ctypes.byref(logprob))
        if rc != 0:
            raise RuntimeError(f"whisper.cpp transcribe failed (rc={rc})")
        out = text.value.decode("utf-8", "replace").strip()
        if not out:
            return None
        return out, lang.value.decode("ascii", "replace"), float(no_speech.value), float(logprob.value)

    def detect_language(self, audio: np.ndarray):
        """#2118: (most probable language, its probability) from whisper.cpp's language detection, or None when the
        pack's library predates tlwu_whisper_lang_detect (the leak check is then skipped, never an error)."""
        fn = getattr(self, "_detect", None)
        if fn is None:
            try:
                fn = self._lib.tlwu_whisper_lang_detect
            except AttributeError:
                fn = False
            else:
                f = ctypes.POINTER(ctypes.c_float)
                fn.restype = ctypes.c_int
                fn.argtypes = [ctypes.c_void_p, f, ctypes.c_int, ctypes.c_int, ctypes.c_char_p, ctypes.c_int, f]
            self._detect = fn
        if not fn:
            return None
        pcm = np.ascontiguousarray(audio, dtype=np.float32)
        lang = ctypes.create_string_buffer(16)
        prob = ctypes.c_float(0.0)
        with self._lock:
            if not self._ctx:
                raise RuntimeError("whisper.cpp context is closed")
            rc = fn(self._ctx, pcm.ctypes.data_as(ctypes.POINTER(ctypes.c_float)), int(pcm.size), self._threads,
                    lang, 16, ctypes.byref(prob))
        code = lang.value.decode("ascii", "replace")
        return (code, float(prob.value)) if rc == 0 and code else None

    def close(self):
        lock = getattr(self, "_lock", None)
        if lock is None:
            return
        with lock:  # never free the context while a transcribe call is using it
            ctx, self._ctx = self._ctx, None
            if ctx:
                self._lib.tlwu_whisper_free(ctx)

    __del__ = close


def _load_backend(pack_dir: Path | None, model_dir: Path, size: str, load=ctypes.CDLL):
    """The pack's whisper/<WHISPER_LIB> with models/whisper-cpp/ggml-<size>.bin. ImportError when the pack has no
    whisper build, FileNotFoundError without the model: select_recognizer then falls back to the CPU engine."""
    if pack_dir is None:
        raise ImportError("no Vulkan pack installed")
    lib = Path(pack_dir) / WHISPER_DIR / WHISPER_LIB
    return WhisperCppBackend(lib, Path(model_dir) / MODEL_DIR / f"ggml-{size}.bin", load=load)


class WhisperCppVulkanRecognizer(Recognizer):
    """Recognizer backed by whisper.cpp built with Vulkan. `backend.transcribe(audio, language)` must return
    (text, lang, no_speech_prob, avg_logprob) or None for no speech.

    #1759: the live session's recognizer attributes, so cli._run_session can use it in place of faster-whisper:
    - device: "vulkan" (the session keeps its own "cpu" device for MT and CPU-mode settings).
    - live: only with TLWU_ASR_FIT=1 (#2312): one decode pass and a token cap per segment. Without the flag a no-op
      (the C side's fixed settings). Never a per-sentence time budget.
    - warm_up(): one throw-away decode, so Vulkan shader setup is paid before "ready".
    - glossary: number normalization applied to the text; hotwords are a no-op (the C API has no prompt).
    - candidates: whisper.cpp auto-detects; a language outside the set is decoded again with the current /
      first candidate. lang_file gets every SPEAK_LANGS result, as in faster-whisper's candidate mode.
    - beam, threads: accepted, no-op (whisper.cpp's sampling strategy and thread count are set by the C side).
    - lang "auto" without candidates locks onto the first detected language, as faster-whisper does."""

    device = "vulkan"
    _draft_kw: dict = {}  # #2116: extra backend args for partial() drafts (asr_shared queues them behind finals)

    def __init__(self, models_dir: Path, size: str = "small", lang: str = "auto", pack_dir: Path | None = None,
                 backend_loader=None, glossary=None, candidates=None, lang_file=None, beam=None, threads=None,
                 live: bool = False):
        self.lang = None if lang == "auto" else lang
        self.auto = lang == "auto"
        self.size = size
        self.asr_name = f"whisper.cpp/{size}"  # #2413
        self.glossary = glossary
        self.candidates = tuple(candidates) if (candidates and lang == "auto") else None
        self.lang_file = lang_file if self.candidates else None
        self.beam, self.threads, self.live = beam, threads, bool(live)
        self._cur = None
        self._models_dir = Path(models_dir)
        self._pack_dir = pack_dir or mt_backend.vulkan_pack_dir()
        self._loader = backend_loader or _load_backend
        self._backend = None
        self._load()  # fail early so the caller can fall back; the heavy import is still lazy until here
        if self.lang_file:
            clear_lang(self.lang_file)  # no stale language from an earlier session

    def _load(self):
        if self._backend is None:
            self._backend = self._loader(self._pack_dir, self._models_dir, self.size)
        return self._backend

    def warm_up(self) -> None:
        audio = (np.random.default_rng(0).standard_normal(int(WARMUP_S * SAMPLE_RATE)) * 1e-3).astype(np.float32)
        self._load().transcribe(audio, self.lang or "en")

    def detect_language(self, audio: np.ndarray):
        """#2118: (language, probability) from the backend's language detection; None when it has none."""
        fn = getattr(self._load(), "detect_language", None)
        return fn(audio) if fn is not None else None

    def _fit_kw(self, audio: np.ndarray) -> dict:
        """#2312: {} (today's call) unless TLWU_ASR_FIT=1."""
        return {"limits": fit_limits(len(audio) / SAMPLE_RATE, self.live)} if fit_enabled() else {}

    def _post(self, text: str) -> str:
        text = filter_hallucination(str(text).strip())
        return self.glossary.normalize_numbers(text) if self.glossary else text

    def partial(self, audio: np.ndarray) -> Transcript | None:
        """Streaming draft: decodes in the locked / current language and never commits language state (no lock,
        no _cur, no lang_file), like faster-whisper's partial()."""
        lang = self.lang or (self._cur if self.candidates else None)
        r = self._load().transcribe(audio, lang, **self._draft_kw, **self._fit_kw(audio))
        if not r or not str(r[0]).strip():
            return None
        text = self._post(r[0])
        return Transcript(text=text, lang=script_lang(text, lang or r[1] or ""), no_speech=r[2],
                          avg_logprob=r[3]) if text else None

    def transcribe(self, audio: np.ndarray) -> Transcript | None:
        r = self._load().transcribe(audio, self.lang, **self._fit_kw(audio))
        if not r or not str(r[0]).strip():
            return None
        text, lang, no_speech, logprob = r
        if self.candidates:
            lang = script_lang(str(text), lang or "")
            if lang not in self.candidates:  # whisper.cpp has no candidate set: decode again in a candidate language
                lang = self._cur if self._cur in self.candidates else self.candidates[0]
                r = self._load().transcribe(audio, lang, **self._fit_kw(audio))
                if not r or not str(r[0]).strip():
                    return None
                text, _l, no_speech, logprob = r
            text = self._post(text)
            if not text:
                return None
            self._cur = lang
            if lang in SPEAK_LANGS and self.lang_file:
                write_lang(self.lang_file, lang)
            return Transcript(text=text, lang=lang, no_speech=no_speech, avg_logprob=logprob)
        text = self._post(text)
        if not text:
            return None
        if self.lang is None and self.auto and lang:
            self.lang = script_lang(text, lang)  # auto: lock after the first speech
        return Transcript(text=text, lang=script_lang(text, lang or self.lang or ""), no_speech=no_speech,
                          avg_logprob=logprob)


def installed_sizes(models_dir) -> list[str]:
    """#1759: Whisper sizes with a whisper.cpp model (models/whisper-cpp/ggml-<size>.bin), smallest first."""
    from .models import WHISPER_SIZES

    d = Path(models_dir) / MODEL_DIR
    return [s for s in WHISPER_SIZES if (d / f"ggml-{s}.bin").is_file()]


def pack_has_whisper(pack_dir: Path | None = None) -> bool:
    """#1761: the Vulkan pack carries the whisper.cpp build."""
    pack = pack_dir if pack_dir is not None else mt_backend.vulkan_pack_dir()
    return pack is not None and (Path(pack) / WHISPER_DIR / WHISPER_LIB).is_file()


def vulkan_ready(models_dir, size: str, pack_dir: Path | None = None) -> bool:
    """#1759: the pack has the whisper.cpp build and the ggml model for `size` is on disk (auto picks Vulkan ASR
    only then, so a machine without them gets no warning on every start)."""
    pack = pack_dir if pack_dir is not None else mt_backend.vulkan_pack_dir()
    return (pack is not None and (Path(pack) / WHISPER_DIR / WHISPER_LIB).is_file()
            and (Path(models_dir) / MODEL_DIR / f"ggml-{size}.bin").is_file())


def choose_asr_backend(*, cuda: bool, vulkan: bool, env=None) -> str:
    """"cuda" | "vulkan" | "cpu" (pure): TLWU_DEVICE=vulkan|cuda|cpu forces a usable backend."""
    return mt_backend.choose_backend(cuda=cuda, vulkan=vulkan, env=env)


def select_recognizer(models_dir, size="small", lang="auto", *, cuda: bool | None = None, vulkan: bool | None = None,
                      env=None, cpu_factory=None, vulkan_factory=None, warn=lambda m: print(m, file=sys.stderr),
                      **kw):
    """Build the ASR engine. CUDA present -> faster-whisper (GPU); no CUDA + Vulkan pack -> whisper.cpp Vulkan;
    Vulkan init raises -> the CPU engine plus one warning. Returns (recognizer, backend used)."""
    if cuda is None:
        from .device import cuda_device_count
        cuda = cuda_device_count() > 0
    if vulkan is None:
        vulkan = mt_backend.vulkan_available()
    cpu_factory = cpu_factory or (lambda device: FasterWhisperRecognizer(models_dir, size, lang, device, **kw))
    vulkan_factory = vulkan_factory or (lambda: WhisperCppVulkanRecognizer(models_dir, size, lang))
    backend = choose_asr_backend(cuda=cuda, vulkan=vulkan, env=env)
    if backend == "vulkan":
        try:
            return vulkan_factory(), "vulkan"
        except Exception as e:  # noqa: BLE001 - missing binding, driver / ICD, out of memory
            if isinstance(e, FileNotFoundError):  # _load_backend: models/whisper-cpp/ggml-<size>.bin is not there
                warn(fallback_line("missing_model", use="ASR", size=size))
            else:
                warn(fallback_line("init_failed", use="ASR", error=f"{type(e).__name__}: {e}"))
            return cpu_factory("cpu"), "cpu"
    return cpu_factory("cuda" if backend == "cuda" else "cpu"), backend
