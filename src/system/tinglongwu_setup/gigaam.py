"""#2360: GigaAM v3, the opt-in Russian recognizer (`tlwu-setup --gigaam-ru`) -> models/gigaam-v3-ru/.

MIT (salute-developers/GigaAM). The sherpa-onnx project's int8 export, one pinned release archive: its SHA256 is checked
before anything is unpacked, then size + SHA256 of every file. Only the four files below are taken out of it.
"""
from __future__ import annotations

import importlib.util
import os
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path, PurePosixPath

DIR = "gigaam-v3-ru"  # keep in sync with tinglongwu (setup does not import it)
ARCHIVE = "sherpa-onnx-nemo-transducer-punct-giga-am-v3-russian-2025-12-16"
URL = f"https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/{ARCHIVE}.tar.bz2"
ARCHIVE_SHA256 = "f9620a0099019c6afcee26525ef9ed3297fa50dd5691c1902af0c948fc1a470b"
ARCHIVE_BYTES = 170_197_019
FILES = {  # name -> (size, sha256); same pins as eval/tlwu_eval/gigaam.py (tests/test_setup_gigaam_2360.py)
    "encoder.int8.onnx": (224570820, "369f35a71bf288d3b8e0391fabd8dba5f2314088d440bca474056b7b4b6e66bf"),
    "decoder.onnx": (4600132, "38fc7475443ea2a26f63211ca350f73ac50fff824ab7a3876ee2bd610c53bbc4"),
    "joiner.onnx": (2712896, "602ff7017a93311aad34df1437c8d7f49911353c13d6eae7a6ee7b041339465c"),
    "tokens.txt": (13354, "39abae20e692998290c574e606f11a9edef2902a1995463fcff63d1490cf22b7"),
}


def _bad(d: Path, files: dict) -> list[str]:
    from .downloader import sha256

    return [n for n, (size, sha) in files.items()
            if not (d / n).is_file() or (d / n).stat().st_size != size or sha256(d / n) != sha]


def unpack(archive: Path, dest: Path, files: dict) -> None:
    """Write the wanted files of `archive` into `dest`. Any entry with an unsafe path refuses the whole archive; links
    and other files are never written."""
    with tarfile.open(archive, "r:bz2") as t:
        for m in t:
            p = PurePosixPath(m.name.replace("\\", "/"))
            if p.is_absolute() or ".." in p.parts or ":" in m.name:
                sys.exit(f"unsafe path in archive: {m.name}")
            if m.isfile() and p.name in files and len([x for x in p.parts if x != "."]) == 2:
                with t.extractfile(m) as src, open(dest / p.name, "wb") as out:
                    shutil.copyfileobj(src, out)


def get(man: dict, mdir: Path, fetch=None, files=None, archive_sha=ARCHIVE_SHA256) -> None:
    """Download, verify and install the model. Good local files = no download; a stopped download is resumed."""
    from . import resume
    from .downloader import pin_or_verify

    files = FILES if files is None else files
    dest = Path(mdir) / DIR
    if _bad(dest, files):
        tar = Path(mdir) / f"{DIR}.tar.bz2"
        try:
            (fetch or resume.fetch)(URL, tar, archive_sha, label="GigaAM v3 ru")
        except ValueError as e:  # resume.fetch deleted the bad file already
            sys.exit(f"{e} - refusing. Run setup again.")
        stage = Path(mdir) / f"{DIR}.new"  # unpack beside the target, rename into place when everything is verified
        shutil.rmtree(stage, ignore_errors=True)
        stage.mkdir(parents=True)
        try:
            unpack(tar, stage, files)
            bad = _bad(stage, files)
            if bad:
                sys.exit(f"SHA256 MISMATCH vs committed pin for {', '.join(bad)} - deleted, refusing. Run setup again.")
            shutil.rmtree(dest, ignore_errors=True)
            os.replace(stage, dest)
        finally:
            shutil.rmtree(stage, ignore_errors=True)
            tar.unlink(missing_ok=True)
        man.pop(DIR, None)  # a repaired folder is recorded afresh
    pin_or_verify(man, DIR, dest, {"url": URL}, {n: h for n, (_, h) in files.items()})


def ensure_runtime(mdir: Path, find=None, run=None, pylib=None, bundled: bool | None = None, req: Path | None = None) -> bool:
    """The sherpa-onnx runtime, same pins as the speaker pack: packaged app -> models/speaker/pylib, else pip with hashes
    unless it already imports. False = not installed (the model files stay; run setup again)."""
    from . import downloader as dl

    if bundled is None:
        bundled = os.environ.get("TLWU_BUNDLED") == "1" or getattr(sys, "frozen", False)
    if bundled:
        (pylib or dl.get_speaker_pylib)(Path(mdir))
        return True
    if (find or importlib.util.find_spec)("sherpa_onnx") is not None:
        return True
    req = req or dl.ROOT / "requirements" / "requirements-speaker.txt"
    cmd = [sys.executable, "-m", "pip", "install", "--only-binary=:all:", "--require-hashes", "-r", str(req)]
    if req.is_file() and (run or subprocess.call)(cmd) == 0:
        return True
    print(f"tlwu-setup: could not install sherpa-onnx, which GigaAM needs. Run: {' '.join(cmd)}", file=sys.stderr)
    return False
