"""#2210: every workflow snapshot_plan can ask for is dispatched by release-pr.yml's dispatch step.

Runs the step's real shell script with a stub `gh` on PATH: the v0.5.16 case (windows-build cancelled on the dev
push) must dispatch windows-build.yml instead of exiting with "unknown workflow".
"""
import importlib.util
import os
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github" / "workflows" / "release-pr.yml"

pytestmark = pytest.mark.skipif(shutil.which("bash") is None, reason="needs bash")


def _rn():
    spec = importlib.util.spec_from_file_location("release_notes_2210", ROOT / "scripts" / "release_notes.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _dispatch_script() -> str:
    wf = yaml.safe_load(WORKFLOW.read_text("utf-8"))
    for job in wf["jobs"].values():
        for step in job.get("steps", []):
            if str(step.get("name", "")).startswith("Run the required checks on the snapshot ref"):
                return step["run"]
    raise AssertionError("dispatch step not found")


def _run(tmp_path: Path, dispatch: str):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    log = tmp_path / "gh.log"
    gh = bin_dir / "gh"
    gh.write_text(f'#!/bin/sh\necho "$@" >> "{log}"\n')
    gh.chmod(0o755)
    env = {"PATH": f"{bin_dir}{os.pathsep}/usr/bin:/bin", "DISPATCH": dispatch, "BRANCH": "release/v0.5.16",
           "GITHUB_STEP_SUMMARY": str(tmp_path / "summary.txt")}
    r = subprocess.run(["bash", "-e", "-c", _dispatch_script()], env=env, capture_output=True, text=True)
    return r, (log.read_text().splitlines() if log.exists() else [])


def test_windows_build_redispatch_from_snapshot_plan_is_dispatched(tmp_path):
    rn = _rn()
    runs = [{"id": 1, "name": "windows-build", "status": "completed", "conclusion": "cancelled"}]
    out = rn.snapshot_plan("0.5.16", {"v0.5.15": "1" * 40}, "c" * 40, 3, {}, [], "sunososobro-hub/tinglongwu",
                           lambda h: runs)
    assert "windows-build" in out["dispatch"]
    r, calls = _run(tmp_path, " ".join(out["dispatch"]))
    assert r.returncode == 0, r.stdout + r.stderr
    assert calls == [f"workflow run {rn.WORKFLOW_FILES[w]} --ref release/v0.5.16" for w in out["dispatch"]]


def test_unknown_workflow_is_still_refused(tmp_path):
    r, calls = _run(tmp_path, "release")
    assert r.returncode != 0 and "unknown workflow" in r.stdout + r.stderr and calls == []
