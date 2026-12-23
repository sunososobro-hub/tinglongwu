"""#1384: acceptance-windows runs the two GUI follow tests, a skip there is a FAIL, and Tk gets its library paths."""
import importlib.util
import os
import subprocess
import sys
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("acceptance_needs_test", ROOT / "scripts" / "acceptance_needs_test.py")
acc = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(acc)


def fake_pytest(monkeypatch, last_line, rc=0):
    seen = {}

    def run(cmd, **kw):
        seen.update(cmd=cmd, env=kw.get("env"))
        return types.SimpleNamespace(returncode=rc, stdout=f"..s\n{last_line}\n", stderr="")

    monkeypatch.setattr(acc.subprocess, "run", run)
    return seen


def test_1384_targets_collect_exactly_the_two_follow_tests():
    targets = acc.CHECKS[1384][1]
    p = subprocess.run([sys.executable, "-m", "pytest", "--collect-only", "-q", "-p", "no:cacheprovider", *targets],
                       cwd=ROOT, capture_output=True, text=True,
                       env={k: v for k, v in os.environ.items() if k != "TLWU_SHARD"})
    ids = [ln for ln in p.stdout.splitlines() if "::" in ln]
    assert p.returncode == 0, p.stdout + p.stderr
    assert sorted(ids) == sorted(targets)


def test_a_skip_fails_1384_but_not_an_issue_without_the_rule(monkeypatch):
    fake_pytest(monkeypatch, "1 passed, 1 skipped in 0.5s")
    assert acc.run(1384)[0] is False
    assert acc.run(10)[0] is True  # older entries keep their platform skips
    fake_pytest(monkeypatch, "2 passed in 0.5s")
    assert acc.run(1384)[0] is True


def test_all_skipped_still_fails_everywhere(monkeypatch):
    fake_pytest(monkeypatch, "2 skipped in 0.1s")
    assert acc.run(10)[0] is False and acc.run(1384)[0] is False


def test_pytest_gets_tk_env_and_skip_reasons(monkeypatch):
    monkeypatch.setattr(acc, "tk_env", lambda env: {**env, "TCL_LIBRARY": "X"})
    seen = fake_pytest(monkeypatch, "2 passed in 0.5s")
    acc.run(1384)
    assert seen["env"]["TCL_LIBRARY"] == "X" and "-rs" in seen["cmd"]


def _python_tree(tmp_path):
    for d, f in (("tcl8.6", "init.tcl"), ("tk8.6", "tk.tcl"), ("tix8.4.3", "Tix.tcl")):
        (tmp_path / "tcl" / d).mkdir(parents=True)
        (tmp_path / "tcl" / d / f).write_text("#")
    return tmp_path


def test_tk_env_points_at_the_python_tcl_folders_on_windows(tmp_path):
    base = _python_tree(tmp_path)
    env = acc.tk_env({"PATH": "p"}, str(base), "win32")
    assert Path(env["TCL_LIBRARY"]) == base / "tcl" / "tcl8.6"
    assert Path(env["TK_LIBRARY"]) == base / "tcl" / "tk8.6"
    assert env["PATH"] == "p"


def test_tk_env_keeps_set_values_and_leaves_other_platforms_alone(tmp_path):
    base = _python_tree(tmp_path)
    assert acc.tk_env({"TCL_LIBRARY": "mine"}, str(base), "win32")["TCL_LIBRARY"] == "mine"
    assert "TCL_LIBRARY" not in acc.tk_env({}, str(base), "linux")
    assert acc.tk_env({}, str(tmp_path / "missing"), "win32") == {}
