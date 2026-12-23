"""#1736 / #1525: the last check of the GPU pack download, on the tlwu-hw runner (hw-tests.yml, dev dispatch only).

A release tlwu.exe unpacked under RUNNER_TEMP with no gpu-pack: start the same `--gpu-pack` worker the app starts
(gpu_offer.gpu_pack_cmd, bundled), translate a clip on the CPU while it downloads, then `tlwu.exe --selftest` (device
auto, like the app) must report `mt: cuda`. The pack lands in <app>/gpu-pack: TLWU_GPU_PACK is removed from the
children's environment, so nothing outside the app folder changes.

    python scripts/hw_gpu_pack_check.py --app DIR/tlwu --clip WAV --models-dir D [--to en] [--log LOG]

Prints one `PASS` / `FAIL` line per check and `report:` lines; exit 0 only when every check passed.
"""
from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from pathlib import Path

EXE = "tlwu.exe"
PACK = "gpu-pack"  # == tinglongwu.gpu_pack.PACK_NAME
WORKER_TIMEOUT = 3600  # about 1.5 GB; the step's own timeout is the real limit
CHILD_TIMEOUT = 900
_MT = re.compile(r"\bmt: (\w+)")


def translated_lines(text: str, to: str) -> list[str]:
    """Target-language lines of the CLI's subtitle output (sink: `  → [EN] text` under each source line); source-only
    output (translation rejected or empty) gives []."""
    tag = re.escape(f"[{to.upper()}]")
    return [m.group(1) for m in re.finditer(rf"→ {tag} (\S.*)", text or "")]


def worker_cmd(exe: Path, mdir: Path) -> list[str]:
    """The app's own `--gpu-pack` command (gpu_offer.gpu_pack_cmd, bundled), with `exe` as the running tlwu.exe."""
    from tinglongwu.gui import gpu_offer

    old = sys.argv[0]
    sys.argv[0] = str(exe)
    try:
        return gpu_offer.gpu_pack_cmd(mdir, bundled=True)
    finally:
        sys.argv[0] = old


def child_env(env=None, download: bool = False) -> dict:
    """Children's environment: no TLWU_GPU_PACK (the pack goes next to the exe); the download child also loses the
    offline flags, exactly as the app's own download child (core.download_env)."""
    src = dict(os.environ if env is None else env)
    src.pop("TLWU_GPU_PACK", None)
    if not download:
        return src
    from tinglongwu.gui.core import download_env

    return download_env(src)


def selftest_backend(text: str) -> str:
    """The MT backend of the self-test's summary line (`... mt: cuda (total 3.1 s)`), '' when it has none."""
    found = _MT.findall(text or "")
    return found[-1] if found else ""


def check(app: Path, clip: Path, mdir: Path, to: str = "en", log: Path | None = None,
          popen=subprocess.Popen, run=subprocess.run) -> tuple[bool, list[str]]:
    """Run the three steps; (all passed, output lines)."""
    exe = app / EXE
    if not exe.is_file():
        return False, [f"FAIL #1736 no {EXE} in {app}"]
    if (app / PACK).exists():
        return False, [f"FAIL #1736 {app / PACK} already exists: not a start without the pack"]
    lines: list[str] = []
    ok = True
    log = log or (app.parent / "gpu_pack_worker.log")
    with open(log, "w", encoding="utf-8", errors="replace") as fh:
        worker = popen(worker_cmd(exe, mdir), stdout=fh, stderr=subprocess.STDOUT, env=child_env(download=True))
        try:
            cpu = run([str(exe), "--file", str(clip), "--to", to, "--device", "cpu", "--models-dir", str(mdir)],
                      capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=CHILD_TIMEOUT,
                      env=child_env())
            overlap = worker.poll() is None
            got = translated_lines(cpu.stdout, to)
            if cpu.returncode == 0 and got and overlap:
                lines.append(f"PASS #1736 CPU translated the clip ({len(got)} {to} lines) while the pack worker ran")
            elif cpu.returncode == 0 and got:
                ok = False  # the download ended first: this run proves nothing about CPU subtitles meanwhile
                lines.append("FAIL #1736 the pack worker ended before the CPU translation: no overlap shown")
            else:
                ok = False
                lines.append(f"FAIL #1736 CPU translation during the download (exit {cpu.returncode}, "
                             f"{len(got)} {to} lines): "
                             + ((cpu.stderr or cpu.stdout or "").strip().splitlines() or [""])[-1][:160])
            rc = worker.wait(timeout=WORKER_TIMEOUT)
        except BaseException:
            if worker.poll() is None:
                worker.kill()
            raise
    from tinglongwu.gui import gpu_offer

    out = Path(log).read_text(encoding="utf-8", errors="replace").splitlines()
    if not gpu_offer.install_ok(rc, out):
        lines.append(f"FAIL #1736 --gpu-pack worker (exit {rc}): {gpu_offer.fail_reason(out)}")
        return False, lines
    lines.append(f"PASS #1736 --gpu-pack worker installed {PACK} next to {EXE}")
    st = run([str(exe), "--selftest", "--model", "small", "--models-dir", str(mdir)], capture_output=True, text=True,
             encoding="utf-8", errors="replace", timeout=CHILD_TIMEOUT, env=child_env())
    got = selftest_backend((st.stdout or "") + "\n" + (st.stderr or ""))
    if st.returncode == 0 and got == "cuda":
        lines.append("PASS #1736 #1525 selftest after the install reports mt: cuda")
    else:
        ok = False
        lines.append(f"FAIL #1736 #1525 selftest after the install: exit {st.returncode}, mt: {got or 'none'} (want cuda)")
    return ok, lines


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--app", type=Path, required=True, help="unpacked release folder holding tlwu.exe")
    p.add_argument("--clip", type=Path, required=True)
    p.add_argument("--models-dir", type=Path, required=True)
    p.add_argument("--to", default="en")
    p.add_argument("--log", type=Path, default=None, help="worker output (default: next to the app folder)")
    a = p.parse_args(argv)
    ok, lines = check(a.app, a.clip, a.models_dir, a.to, a.log)
    print("\n".join(lines))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
