"""#2361: GigaAM v3 (Russian only, MIT) through sherpa-onnx on the CPU: `tlwu --lang ru --asr-engine gigaam`.

Opt-in: Whisper stays the default and sherpa-onnx is imported only when this recognizer is built. The model comes from
`tlwu-setup --gigaam-ru` (models/gigaam-v3-ru/), the runtime is the one the speaker pack uses. Offline.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np

from . import threads as thread_budget
from .asr import SAMPLE_RATE, WARMUP_S, Recognizer, Transcript
from .repeat import filter_hallucination
from .ru_terms import TermFixer

LANG = "ru"
MODEL_DIR = "gigaam-v3-ru"  # keep in sync with tinglongwu_setup.gigaam.DIR
FILES = ("encoder.int8.onnx", "decoder.onnx", "joiner.onnx", "tokens.txt")
SETUP = "tlwu-setup --gigaam-ru"
MAX_THREADS = 4  # the int8 encoder runs at 0.04x real time on 2 threads (#2359); more would only take cores from MT
TAIL_S = 0.3     # silence added after the speech: 13.3% WER with it, 13.8% without (132 public synthetic lines, #2361)


class Unavailable(RuntimeError):
    """GigaAM cannot run here; the message is one plain sentence for the user."""


def _load(paths: dict[str, str], threads: int):
    import sherpa_onnx

    return sherpa_onnx.OfflineRecognizer.from_transducer(
        encoder=paths["encoder.int8.onnx"], decoder=paths["decoder.onnx"], joiner=paths["joiner.onnx"],
        tokens=paths["tokens.txt"], num_threads=threads, sample_rate=SAMPLE_RATE, decoding_method="greedy_search",
        model_type="nemo_transducer", provider="cpu")


def _threads(asked: int | None) -> int:
    n = thread_budget.current()["asr"] if thread_budget.both() else asked or thread_budget.cpu_count()
    return max(1, min(MAX_THREADS, n))


class GigaAMRecognizer(Recognizer):
    """The live session's recognizer. It has no prompt, hotwords, language detection or time budget: `glossary` only
    normalizes numbers and decides how a term is written, and `live` is accepted and ignored. English tech terms are
    put right in the text (#2381, ru_terms.py). A decode never changes any state."""

    device = "cpu"
    lang = LANG
    auto = False

    def __init__(self, models_dir, threads: int | None = None, glossary=None, loader=None,
                 model_dir: str = MODEL_DIR):
        d = Path(models_dir) / model_dir
        if any(not (d / n).is_file() or not (d / n).stat().st_size for n in FILES):
            raise Unavailable(f"the GigaAM model is not installed (run: {SETUP})")
        if loader is None:
            from .speaker_pylib import activate

            activate(models_dir)  # packaged build: models/speaker/pylib on sys.path (no-op when absent)
        try:
            self._rec = (loader or _load)({n: str(d / n) for n in FILES}, _threads(threads))
        except ImportError as e:
            raise Unavailable(f"sherpa-onnx, which GigaAM needs, is not installed (run: {SETUP})") from e
        except Exception as e:  # noqa: BLE001 - any load problem means Whisper, never a dead session
            raise Unavailable(f"GigaAM could not start ({(str(e).splitlines() or [type(e).__name__])[0][:160]})") from e
        self.glossary = glossary
        self.fix_terms = TermFixer(glossary=glossary)
        self.live = False

    def _text(self, audio: np.ndarray) -> str:
        s = self._rec.create_stream()
        tail = np.zeros(int(TAIL_S * SAMPLE_RATE), dtype=np.float32)
        s.accept_waveform(SAMPLE_RATE, np.concatenate([np.asarray(audio, dtype=np.float32), tail]))
        self._rec.decode_stream(s)
        return (s.result.text or "").strip()

    def warm_up(self) -> None:
        self._text((np.random.default_rng(0).standard_normal(int(WARMUP_S * SAMPLE_RATE)) * 1e-3).astype(np.float32))

    def transcribe(self, audio: np.ndarray) -> Transcript | None:
        if audio is None or not len(audio):
            return None
        text = filter_hallucination(self._text(audio))
        text = self.fix_terms(text) if text else text
        if text and self.glossary is not None:
            text = self.glossary.normalize_numbers(text)
        return Transcript(text, LANG) if text else None


def make(a, mdir, glossary=None, say=print, loader=None) -> GigaAMRecognizer | None:
    """The recognizer for `--asr-engine gigaam`, or None after one plain line saying why this session uses Whisper."""
    if a.lang != LANG:
        say("tlwu: GigaAM only understands Russian (--lang ru), so this session uses Whisper")
        return None
    try:
        rec = GigaAMRecognizer(mdir, threads=getattr(a, "cpu_threads", None), glossary=glossary, loader=loader)
    except Unavailable as e:
        say(f"tlwu: {e}; this session uses Whisper")
        return None
    say("tlwu: speech model GigaAM v3 (Russian) on CPU")
    return rec
