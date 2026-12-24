"""#2363: the "better Russian" switch: GigaAM v3 instead of Whisper for Russian speech, offered only while the source
language is Russian. Off by default. No tkinter here (the GUI passes `ask` / `start`); the switch only adds
`--asr-engine gigaam` to the listen command, and the CLI goes on with Whisper when the add-on is missing."""
from __future__ import annotations

from pathlib import Path

LANG = "ru"
PACK = "gigaam"  # name of the pack_done event
SETTING = "ru_asr"
MODEL_MB = 170  # download; tinglongwu_setup.gigaam.ARCHIVE_BYTES


def shown(lang: str) -> bool:
    return lang == LANG


def model_installed(mdir) -> bool:
    """A file check only: sherpa-onnx is not imported."""
    from ..asr_gigaam import FILES, MODEL_DIR

    return all((Path(mdir) / MODEL_DIR / n).is_file() for n in FILES)


def runtime_missing(mdir) -> bool:
    from .speaker_pack import import_ok, pkg_installed

    return not (pkg_installed(mdir) and import_ok(mdir))


def argv(s: dict) -> list[str]:
    return ["--asr-engine", "gigaam"] if s.get(SETTING) is True and s.get("lang") == LANG else []


def size_mb(mdir, no_model: bool, no_runtime: bool) -> int:
    from .speaker_pack import CORE_BYTES, WHEEL_DEFAULT

    return MODEL_MB * no_model + round((CORE_BYTES + WHEEL_DEFAULT) / 1_000_000) * no_runtime


def on_toggle(want: bool, mdir, ask, start, model_ok=model_installed, no_runtime=runtime_missing) -> str:
    """The switch was clicked: "off" (off / declined), "on" (installed) or "downloading" (`start()` was called).
    `ask(text) -> bool`."""
    from ..i18n import t

    if not want:
        return "off"
    no_model, no_rt = not model_ok(mdir), no_runtime(mdir)
    if not (no_model or no_rt):
        return "on"
    if not ask(t("gui_ru_asr_ask", mb=size_mb(mdir, no_model, no_rt))):
        return "off"
    start()
    return "downloading"


def download_cmd(mdir=None, bundled: bool | None = None) -> list[str]:
    from .core import download_cmd as whisper_cmd

    cmd = whisper_cmd("small", mdir, bundled)
    i = cmd.index("--whisper")
    return [*cmd[:i], "--gigaam-ru", *cmd[i + 2:]]


def run_download(put, mdir, runner=None) -> int:
    """Worker thread: the setup child fetches the model and its runtime; ends with ("pack_done", PACK, rc)."""
    from .core import run_pack_download

    return (runner or run_pack_download)(PACK, put, cmd=download_cmd(mdir))
