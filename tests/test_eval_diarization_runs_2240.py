"""#2240: eval-diarization.yml repeats its job N times on one workflow_dispatch (runs=N), so the rules section 20
baseline (10 runs of the current build) comes from one dispatch instead of ten that cancel each other in the
workflow's per-ref concurrency group.

The `plan` job's bash step is executed here with the input values (no grep of the YAML text for the behaviour)."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

yaml = pytest.importorskip("yaml")
ROOT = Path(__file__).resolve().parent.parent
WF = ROOT / ".github/workflows/eval-diarization.yml"
BASH = shutil.which("bash") or "bash"


def _wf():
    return yaml.safe_load(WF.read_text(encoding="utf-8"))


def _plan(tmp_path, runs: str | None) -> tuple[int, list[int] | None]:
    """Run the plan step with RUNS=`runs` (None = unset, as on pull_request) -> (exit code, matrix list)."""
    step = next(s for s in _wf()["jobs"]["plan"]["steps"] if s.get("id") == "runs")
    out = tmp_path / "out"
    out.write_text("")
    env = {"PATH": os.environ["PATH"], "GITHUB_OUTPUT": str(out)}
    if runs is not None:
        env["RUNS"] = runs
    p = subprocess.run([BASH, "-e", "-c", step["run"]], env=env, capture_output=True, text=True)
    lines = [ln for ln in out.read_text().splitlines() if ln.startswith("runs=")]
    return p.returncode, (json.loads(lines[-1][5:]) if lines else None)


@pytest.mark.parametrize("runs,want", [(None, [1]), ("", [1]), ("1", [1]), ("3", [1, 2, 3]),
                                       ("10", list(range(1, 11))), ("08", list(range(1, 9)))])
def test_plan_matrix(tmp_path, runs, want):
    assert _plan(tmp_path, runs) == (0, want)


@pytest.mark.parametrize("runs", ["0", "11", "abc", "-1", "2; echo x"])
def test_plan_rejects_bad_input(tmp_path, runs):
    code, got = _plan(tmp_path, runs)
    assert code != 0 and got is None


def test_labels_job_uses_plan_matrix_and_unique_artifacts():
    wf = _wf()
    job = wf["jobs"]["labels"]
    assert job["needs"] == "plan"
    assert job["strategy"]["matrix"]["run"] == "${{ fromJSON(needs.plan.outputs.runs) }}"
    assert job["strategy"]["fail-fast"] is False
    upload = next(s for s in job["steps"] if str(s.get("uses", "")).startswith("actions/upload-artifact"))
    assert "${{ matrix.run }}" in upload["with"]["name"]
    on = wf.get("on", wf.get(True))
    assert on["workflow_dispatch"]["inputs"]["runs"]["default"] == "1"
