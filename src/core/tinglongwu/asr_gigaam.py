"""#2361: GigaAM v3 (Russian only, MIT) through sherpa-onnx on the CPU: `tlwu --lang ru`.

#2431: the default for a Russian source, with Whisper as the fallback (`--asr-engine whisper` keeps Whisper). The model
is never downloaded without consent, and sherpa-onnx is imported only when this recognizer is built. The model comes from
`tlwu-setup --gigaam-ru` (models/gigaam-v3-ru/), the runtime is the one the speaker pack uses. Offline.
"""
from __future__ import annotations

import os
import tempfile
from functools import partial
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
# #2384: spelled acronyms (API, USB) as hotwords under modified beam search. Measured 2026-12-24 (sherpa-onnx 2.0.1, the
# 38 acronym_eval.py lines x 2 Piper voices, 44 meeting lines x 4 takes): acronyms right 21 of 76 greedy, 30 of 76 at
# score 1.0, 31 at 1.5; meeting WER 13.7% greedy, 13.7% at 1.0, 14.0% at 1.5. 2.0 cuts sentences short: do not raise.
HOTWORDS = Path(__file__).with_name("data") / "hotwords-ru.txt"  # the Whisper default list (#1397), acronyms only
HOTWORDS_SCORE = 1.0
BEAM_PATHS = 4  # sherpa-onnx's default max_active_paths


class Unavailable(RuntimeError):
    """GigaAM cannot run here; the message is one plain sentence for the user."""


def vocab(tokens_path) -> dict[str, int]:
    """tokens.txt: `<token> <id>` per line."""
    out = {}
    for line in Path(tokens_path).read_text(encoding="utf-8").splitlines():
        tok, _, i = line.rpartition(" ")
        if tok:
            out[tok] = int(i)
    return out


def bpe(word: str, ids: dict[str, int]) -> list[str] | None:
    """`word` in the model's own pieces: start from letters after the word mark, then keep joining the neighbouring
    pair whose join is the earliest piece of the vocabulary (lowest id), as sentencepiece BPE does. None when a letter
    is not in the vocabulary."""
    parts = list("\u2581" + word)
    if any(p not in ids for p in parts):
        return None
    while True:
        joins = [(ids[a + b], k) for k, (a, b) in enumerate(zip(parts, parts[1:])) if a + b in ids]
        if not joins:
            return parts
        k = min(joins)[1]
        parts[k:k + 2] = [parts[k] + parts[k + 1]]


def hotword_lines(tokens_path, path=HOTWORDS) -> list[str]:
    """One line of space-separated pieces per hotword of `path` (`#` starts a comment); words the model cannot spell
    are left out."""
    ids = vocab(tokens_path)
    words = [w for w in (raw.split("#")[0].strip() for raw in Path(path).read_text(encoding="utf-8").splitlines()) if w]
    return [" ".join(p) for p in map(lambda w: bpe(w, ids), words) if p]


def _make(sherpa_onnx, paths: dict[str, str], threads: int, decoding_method="greedy_search", **extra):
    return sherpa_onnx.OfflineRecognizer.from_transducer(
        encoder=paths["encoder.int8.onnx"], decoder=paths["decoder.onnx"], joiner=paths["joiner.onnx"],
        tokens=paths["tokens.txt"], num_threads=threads, sample_rate=SAMPLE_RATE, decoding_method=decoding_method,
        model_type="nemo_transducer", provider="cpu", **extra)


def _load(paths: dict[str, str], threads: int, hotwords=HOTWORDS, beam_paths=BEAM_PATHS):
    """Beam search with the acronym hotwords (#2384); greedy as before when `hotwords` is None, or when this sherpa-onnx
    or the model refuses them (the user sees no error, only the old accuracy)."""
    import sherpa_onnx

    if hotwords is None:
        return _make(sherpa_onnx, paths, threads)
    fd, name = tempfile.mkstemp(prefix="tlwu-gigaam-hotwords-", suffix=".txt")
    try:
        lines = hotword_lines(paths["tokens.txt"], hotwords)
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write("".join(line + "\n" for line in lines))
        if not lines:
            raise ValueError("no hotword can be spelled with this model")
        # cjkchar: every space-separated piece is looked up in tokens.txt as it is; a piece it lacks drops only its line
        return _make(sherpa_onnx, paths, threads, decoding_method="modified_beam_search", max_active_paths=beam_paths,
                       hotwords_file=name, hotwords_score=HOTWORDS_SCORE, modeling_unit="cjkchar")
    except Exception:  # noqa: BLE001 - an older sherpa-onnx or an odd model: greedy, as before #2384
        return _make(sherpa_onnx, paths, threads)
    finally:
        try:
            os.unlink(name)
        except OSError:
            pass


def _threads(asked: int | None) -> int:
    n = thread_budget.current()["asr"] if thread_budget.both() else asked or thread_budget.cpu_count()
    return max(1, min(MAX_THREADS, n))


class GigaAMRecognizer(Recognizer):
    """The live session's recognizer. It has no prompt, language detection or time budget: `glossary` only normalizes
    numbers and decides how a term is written, and `live` is accepted and ignored. Spelled acronyms are fixed hotwords
    of the beam search (#2384, `hotwords=None`: greedy as before); English tech terms are put right in the text (#2381,
    ru_terms.py). A decode never changes any state."""

    device = "cpu"
    asr_name = f"sherpa-onnx/{MODEL_DIR}"  # #2413
    lang = LANG
    auto = False

    def __init__(self, models_dir, threads: int | None = None, glossary=None, loader=None,
                 model_dir: str = MODEL_DIR, hotwords=HOTWORDS, beam_paths=BEAM_PATHS):
        d = Path(models_dir) / model_dir
        if any(not (d / n).is_file() or not (d / n).stat().st_size for n in FILES):
            raise Unavailable(f"the GigaAM model is not installed (run: {SETUP})")
        if loader is None:
            from .speaker_pylib import activate

            activate(models_dir)  # packaged build: models/speaker/pylib on sys.path (no-op when absent)
        try:
            shipped = hotwords == HOTWORDS and beam_paths == BEAM_PATHS
            load = loader or (_load if shipped else partial(_load, hotwords=hotwords, beam_paths=beam_paths))
            self._rec = load({n: str(d / n) for n in FILES}, _threads(threads))
        except ImportError as e:
            raise Unavailable(f"sherpa-onnx, which GigaAM needs, is not installed (run: {SETUP})") from e
        except Exception as e:  # noqa: BLE001 - any load problem means Whisper, never a dead session
            raise Unavailable(f"GigaAM could not start ({(str(e).splitlines() or [type(e).__name__])[0][:160]})") from e
        self.glossary = glossary
        self.fix_terms = TermFixer(glossary=glossary)
        self.live = False

    def _decode(self, audio: np.ndarray) -> tuple[str, float | None]:
        """(text, mean token log-probability or None). #2413: sherpa-onnx 2.0.1 fills ys_log_probs, one per token, in
        greedy and beam search; an older one without the field, or a count that does not fit, gives None."""
        s = self._rec.create_stream()
        tail = np.zeros(int(TAIL_S * SAMPLE_RATE), dtype=np.float32)
        s.accept_waveform(SAMPLE_RATE, np.concatenate([np.asarray(audio, dtype=np.float32), tail]))
        self._rec.decode_stream(s)
        r = s.result
        lp, tokens = list(getattr(r, "ys_log_probs", None) or ()), getattr(r, "tokens", None) or ()
        return (r.text or "").strip(), sum(lp) / len(lp) if lp and len(lp) == len(tokens) else None

    def warm_up(self) -> None:
        self._decode((np.random.default_rng(0).standard_normal(int(WARMUP_S * SAMPLE_RATE)) * 1e-3).astype(np.float32))

    def transcribe(self, audio: np.ndarray) -> Transcript | None:
        if audio is None or not len(audio):
            return None
        text, logprob = self._decode(audio)
        text = filter_hallucination(text)
        text = self.fix_terms(text) if text else text
        if text and self.glossary is not None:
            text = self.glossary.normalize_numbers(text)
        return Transcript(text, LANG, token_logprob=logprob) if text else None


def make(a, mdir, glossary=None, say=print, loader=None) -> GigaAMRecognizer | None:
    """The GigaAM recognizer (the caller decided it is wanted), or None after one plain line saying why this session uses Whisper."""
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
