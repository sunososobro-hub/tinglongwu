#!/usr/bin/env python3
"""#2315: one command that measures live speed of small / medium / turbo on an AMD or Intel iGPU (parent #2261).

Dev tool (not part of the offline runtime). Run it on a real laptop with the Vulkan pack:

  python scripts/bench/igpu_check.py            # about 15 minutes; --quick uses 10 lines

It checks the machine first (Vulkan pack with the whisper.cpp build, Vulkan device, Piper ru voice + its venv, Hy-MT2,
ggml models). Anything missing ends with exit code 2 and ONE `tlwu-setup ...` line; this script downloads nothing.
The audio is only the public set of ru_meeting_ab.py (synthetic Piper speech, built in a temporary folder that is
deleted at the end, also after Ctrl+C). Per installed ggml model it prints lines, WER, real-time factor alone and real-
time factor while Hy-MT2 translates on Vulkan at the same time. The output holds numbers and model names only.
"""
from __future__ import annotations

import argparse
import importlib.util
import math
import os
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SIZES = ("small", "medium", "large-v3-turbo")
SUFFIXES = ("", "-q5_0", "-q8_0")
QUICK_LINES = 10
NA = "n/a"
FIT_ENV = "TLWU_ASR_FIT"


def _ab():
    spec = importlib.util.spec_from_file_location("ru_meeting_ab", Path(__file__).resolve().parent / "ru_meeting_ab.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


# ---------- pure ----------

def installed_models(ggml_dir: Path) -> list[str]:
    """Model names with a ggml file in `ggml_dir`: small / medium / large-v3-turbo plus -q5_0 / -q8_0 files, in order."""
    return [s + x for s in SIZES for x in SUFFIXES if (Path(ggml_dir) / f"ggml-{s}{x}.bin").is_file()]


def setup_line(have: dict) -> str:
    """The one copy-paste line that fetches everything `have` reports missing ("" when nothing is missing). `have`:
    pack, mt, piper (bool) and models (installed model names)."""
    parts = []
    if not have.get("pack"):
        parts.append("--vulkan-pack")
    for s in SIZES:
        if s not in have.get("models", ()):
            parts += ["--whisper-cpp", s]
    if not have.get("mt"):
        parts.append("--hymt")
    if not have.get("piper"):
        parts += ["--piper-engine", "--piper-ru"]
    return ("tlwu-setup " + " ".join(parts)) if parts else ""


def fmt(v, nd: int = 3) -> str:
    return NA if v is None else f"{v:.{nd}f}"


def row_text(r: dict) -> str:
    return (f"{r['model']:<22}{r.get('lines', 0):>6}{fmt(r.get('wer')):>8}"
            f"{fmt(r.get('rtf_alone')):>12}{fmt(r.get('rtf_mt')):>12}")


def table(rows: list[dict]) -> str:
    head = f"{'model':<22}{'lines':>6}{'WER':>8}{'RTF alone':>12}{'RTF + MT':>12}"
    return "\n".join([head, *(row_text(r) for r in rows)])


def expected_minutes(n_models: int, audio_s: float) -> int:
    """Rough total: two decode passes per model at about real time, plus loading and warm-up."""
    return max(1, math.ceil((n_models * (2 * audio_s * 1.0 + 40) + 90) / 60))


class _NoMT:
    """Stands in for the translator while the recognizer alone is timed."""
    def translate(self, text, src, tgt):
        return type("T", (), {"text": ""})()


def measure(model: str, rows: list[dict], make_asr, load_audio, make_mt=None, ab=None, clock=time.perf_counter) -> dict:
    """One table row. `make_asr(model)` -> recognizer (any failure, or a device other than "vulkan", gives an n/a row:
    a CPU fallback is never reported as Vulkan). `make_mt()` -> translator running on Vulkan, or None / raising -> the
    "+ MT" column is n/a. The same lines are decoded twice on one recognizer: alone, then with the MT looping."""
    ab = ab or _ab()
    out = {"model": model, "lines": len(rows), "wer": None, "rtf_alone": None, "rtf_mt": None}
    try:
        asr = make_asr(model)
        if getattr(asr, "device", "") != "vulkan":
            return out
        if hasattr(asr, "warm_up"):
            asr.warm_up()
        alone = ab.run_lines(rows, asr, _NoMT(), load_audio, clock)
    except Exception:  # noqa: BLE001 - a model that fails to load or decode is one n/a row, the run goes on
        return out
    out["wer"], out["rtf_alone"] = ab.wer(alone), ab.rtf_stats(alone)["rtf"]
    try:
        tr = make_mt() if make_mt else None
    except Exception:  # noqa: BLE001
        tr = None
    if tr is None:
        return out
    stop = threading.Event()

    def _mt_loop():
        i = 0
        while not stop.is_set():
            try:
                tr.translate(rows[i % len(rows)]["ref_text"], "ru", "zh")
            except Exception:  # noqa: BLE001
                return
            i += 1

    th = threading.Thread(target=_mt_loop, daemon=True)
    th.start()
    try:
        both = ab.run_lines(rows, asr, _NoMT(), load_audio, clock)
        out["rtf_mt"] = ab.rtf_stats(both)["rtf"]
    except Exception:  # noqa: BLE001
        pass
    finally:
        stop.set()
        th.join(timeout=60)
    return out


def fit_supported() -> bool:
    """The fitted-window row needs a whisper.cpp library that knows TLWU_ASR_FIT (the build exports FIT_ENV)."""
    try:
        from tinglongwu import asr_vulkan
        return getattr(asr_vulkan, "FIT_ENV", None) == FIT_ENV
    except Exception:  # noqa: BLE001
        return False


# ---------- machine ----------

def check_machine(mdir: Path) -> tuple[dict, list[str]]:
    """(have, hard problems no setup line fixes). Reads the machine only."""
    from tinglongwu import asr_vulkan, mt_backend
    from tinglongwu.hymt import hymt_path
    from tinglongwu.models import default_piper_ru

    have = {"pack": asr_vulkan.pack_has_whisper(),
            "mt": hymt_path(mdir).is_file(),
            "piper": bool(default_piper_ru(str(mdir))) and bool(_tts_python()),
            "models": installed_models(mdir / asr_vulkan.MODEL_DIR)}
    problems = [] if mt_backend.vulkan_device_present() else ["no Vulkan device found"]
    return have, problems


def _tts_python() -> str | None:
    from tinglongwu_setup import talk
    py = talk.venv_python(talk.default_venv())
    root = Path(py).parent.parent
    ok = Path(py).is_file() and (any(root.glob("lib/python*/site-packages/piper"))
                                 or (root / "Lib" / "site-packages" / "piper").is_dir())
    return str(py) if ok else None


def synth(data: Path, mdir: Path) -> None:
    from tinglongwu.models import default_piper_ru, piper_onnx

    voice = piper_onnx(default_piper_ru(str(mdir)))
    r = subprocess.run([_tts_python(), str(Path(__file__).resolve().parent / "ru_meeting_ab.py"), "synth",
                        "--voice", str(voice.parent), "--data", str(data)], capture_output=True, text=True)
    if r.returncode:
        raise RuntimeError("could not build the public set with the Piper voice")


# ---------- main ----------

def run(a, have: dict, problems: list[str], mdir: Path, data: Path | None = None, say=print, make_asr=None,
        make_mt=None, load_audio=None) -> int:
    line = setup_line(have)
    if problems or line:
        for p in problems:
            say(f"igpu_check: {p}")
        if line:
            say(f"igpu_check: missing pieces. Run this, then run igpu_check again:\n  {line}")
        return 2
    ab = _ab()
    for p in ("core", "flow", "ui", "system"):
        sys.path.insert(0, str(REPO / "src" / p))
    rows_all = ab.lines()
    n = QUICK_LINES if a.quick else len(rows_all)
    models = have["models"]
    est = expected_minutes(len(models), n * 4.0)
    say(f"igpu_check: {len(models)} model(s), {n} lines, expected total about {est} min")
    with tempfile.TemporaryDirectory(prefix="igpu_check_") as tmp:
        try:
            if data is None:
                data = Path(tmp) / "data"
                synth(data, mdir)
            import json
            manifest = [json.loads(x) for x in (data / "manifest.jsonl").read_text("utf-8").splitlines() if x.strip()]
            rows = manifest[:n]
            if load_audio is None:
                sys.path.insert(0, str(Path(__file__).resolve().parent))
                from india_eval import load_audio as _la
                load_audio = lambda r: _la(data / r["wav"])  # noqa: E731
            if make_asr is None:
                from tinglongwu.asr_vulkan import WhisperCppVulkanRecognizer
                g = ab.session_glossary("off")
                make_asr = lambda m: WhisperCppVulkanRecognizer(mdir, m, "ru", glossary=g)  # noqa: E731
            if make_mt is None:
                make_mt = _make_mt(mdir, ab)
            out = []
            for i, m in enumerate(models, 1):
                say(f"igpu_check: [{i}/{len(models)}] {m}")
                out.append(measure(m, rows, make_asr, load_audio, make_mt, ab))
            if not fit_supported():
                out.append({"model": "fitted window", "lines": 0})
            say(table(out))
        except KeyboardInterrupt:
            say("igpu_check: stopped, temporary files removed")
            return 130
        except RuntimeError as e:
            say(f"igpu_check: {e}")
            return 1
    return 0


def _make_mt(mdir: Path, ab):
    def make():
        os.environ.setdefault("TLWU_DEVICE", "vulkan")
        from tinglongwu import mt_backend
        from tinglongwu.hymt import HyMtTranslator
        tr = HyMtTranslator(mdir, "tw", "cpu")
        tr.glossary = ab.session_glossary("off")
        tr.preload()
        return tr if mt_backend.last_backend == "vulkan" else None
    return make


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--quick", action="store_true", help=f"{QUICK_LINES} lines only")
    a = ap.parse_args(argv)
    for p in ("core", "flow", "ui", "system"):
        sys.path.insert(0, str(REPO / "src" / p))
    from tinglongwu.models import models_dir

    mdir = models_dir()
    have, problems = check_machine(mdir)
    return run(a, have, problems, mdir)


if __name__ == "__main__":
    sys.exit(main())
