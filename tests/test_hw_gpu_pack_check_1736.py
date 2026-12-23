"""#1736: scripts/hw_gpu_pack_check.py (the hw-tests step) with a fake worker and fake tlwu.exe runs."""
from __future__ import annotations

import importlib.util
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

_SPEC = importlib.util.spec_from_file_location(
    "hw_gpu_pack_check", Path(__file__).resolve().parents[1] / "scripts" / "hw_gpu_pack_check.py")
H = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(H)


class FakeWorker:
    """Popen stand-in: writes `out` to the log, installs the pack on wait(), still running until then."""

    def __init__(self, app: Path, rc: int, out: str, install: bool):
        self.app, self.rc, self.out, self.install, self.done, self.killed = app, rc, out, install, False, False

    def __call__(self, cmd, stdout=None, stderr=None, env=None):
        self.cmd, self.env = cmd, env
        stdout.write(self.out)
        stdout.flush()
        return self

    def poll(self):
        return self.rc if self.done else None

    def wait(self, timeout=None):
        if self.install:
            (self.app / H.PACK).mkdir()
        self.done = True
        return self.rc

    def kill(self):
        self.killed = True


def _app(tmp_path: Path) -> Path:
    app = tmp_path / "tlwu"
    app.mkdir()
    (app / H.EXE).write_bytes(b"")
    return app


def _runs(cpu_rc=0, cpu_out="12:00 你好\n    → [EN] Hello\n\n", st_rc=0, st_out="selftest OK asr: cuda mt: cuda (total 3.1 s)"):
    calls = []

    def run(cmd, **kw):
        calls.append((cmd, kw))
        if "--selftest" in cmd:
            return SimpleNamespace(returncode=st_rc, stdout=st_out, stderr="")
        return SimpleNamespace(returncode=cpu_rc, stdout=cpu_out, stderr="boom" if cpu_rc else "")
    return run, calls


def test_selftest_backend():
    assert H.selftest_backend("selftest OK mt: cpu (total 1 s)\n... mt: cuda (total 2 s)") == "cuda"
    assert H.selftest_backend("selftest OK (total 1 s)") == ""


def test_worker_cmd_is_the_apps_bundled_gpu_pack_command(tmp_path):
    exe = tmp_path / H.EXE
    cmd = H.worker_cmd(exe, tmp_path / "models")
    assert cmd[:3] == [str(exe.resolve()), "--run-setup", "--gpu-pack"]
    assert cmd[cmd.index("--models-dir") + 1] == str(tmp_path / "models")


def test_child_env_drops_pack_override_and_offline_for_download():
    env = {"TLWU_GPU_PACK": "C:/elsewhere", "HF_HUB_OFFLINE": "1", "KEEP": "x"}
    assert "TLWU_GPU_PACK" not in H.child_env(env)
    assert H.child_env(env)["HF_HUB_OFFLINE"] == "1"
    dl = H.child_env(env, download=True)
    assert "TLWU_GPU_PACK" not in dl and "HF_HUB_OFFLINE" not in dl and dl["KEEP"] == "x"


def test_all_pass_cpu_runs_while_download_is_running(tmp_path):
    app = _app(tmp_path)
    worker = FakeWorker(app, 0, "gpu pack: installed\n", install=True)
    run, calls = _runs()
    ok, lines = H.check(app, tmp_path / "zh.wav", tmp_path / "m", popen=worker, run=run)
    assert ok, lines
    assert lines[0].startswith("PASS #1736 CPU translated the clip (1 en lines)")
    cpu_cmd = calls[0][0]
    assert cpu_cmd[cpu_cmd.index("--device") + 1] == "cpu"
    assert "--gpu-pack" in worker.cmd and "TLWU_GPU_PACK" not in worker.env


def test_selftest_on_cpu_after_install_fails(tmp_path):
    app = _app(tmp_path)
    run, _ = _runs(st_out="selftest OK mt: cpu (total 3 s)")
    ok, lines = H.check(app, tmp_path / "zh.wav", tmp_path / "m", popen=FakeWorker(app, 0, "", True), run=run)
    assert not ok and lines[-1].startswith("FAIL") and "mt: cpu" in lines[-1]


def test_release_without_pack_is_a_fail_and_skips_selftest(tmp_path):
    app = _app(tmp_path)
    run, calls = _runs()
    note = "gpu pack: this release has no GPU pack (tinglongwu-gpu-pack.zip); skipped, the CPU path stays in use.\n"
    ok, lines = H.check(app, tmp_path / "zh.wav", tmp_path / "m", popen=FakeWorker(app, 0, note, False), run=run)
    assert not ok and "no GPU pack" in lines[-1]
    assert not any("--selftest" in c for c, _ in calls)


def test_failed_cpu_translation_fails(tmp_path):
    app = _app(tmp_path)
    run, _ = _runs(cpu_rc=1, cpu_out="")
    ok, lines = H.check(app, tmp_path / "zh.wav", tmp_path / "m", popen=FakeWorker(app, 0, "", True), run=run)
    assert not ok and any(ln.startswith("FAIL #1736 CPU translation") for ln in lines)


def test_existing_pack_is_not_a_clean_start(tmp_path):
    app = _app(tmp_path)
    (app / H.PACK).mkdir()
    ok, lines = H.check(app, tmp_path / "zh.wav", tmp_path / "m", popen=None, run=None)
    assert not ok and "already exists" in lines[0]


def test_worker_killed_when_cpu_run_raises(tmp_path):
    app = _app(tmp_path)
    worker = FakeWorker(app, 0, "", True)

    def run(cmd, **kw):
        raise subprocess.TimeoutExpired(cmd, 1)
    with pytest.raises(subprocess.TimeoutExpired):
        H.check(app, tmp_path / "zh.wav", tmp_path / "m", popen=worker, run=run)
    assert worker.killed


def test_translated_lines():
    out = "12:00 你好\n    → [EN] Hello\n\n12:01 再见\n\n"
    assert H.translated_lines(out, "en") == ["Hello"]
    assert H.translated_lines(out, "ru") == []


def test_source_only_output_is_not_a_translation(tmp_path):
    app = _app(tmp_path)
    run, _ = _runs(cpu_out="12:00 你好\n\n")
    ok, lines = H.check(app, tmp_path / "zh.wav", tmp_path / "m", popen=FakeWorker(app, 0, "", True), run=run)
    assert not ok and lines[0].startswith("FAIL #1736 CPU translation") and "0 en lines" in lines[0]


def test_download_finished_before_cpu_translation_is_no_proof(tmp_path):
    app = _app(tmp_path)
    worker = FakeWorker(app, 0, "", True)
    worker.done = True  # poll() says exited before the CPU run ended
    run, _ = _runs()
    ok, lines = H.check(app, tmp_path / "zh.wav", tmp_path / "m", popen=worker, run=run)
    assert not ok and "no overlap shown" in lines[0]
