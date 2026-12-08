"""#2167: a macOS job that never got a runner passes macos-verdict; a real macOS failure fails it."""
import json
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import macos_verdict as mv  # noqa: E402
import release_notes as rn  # noqa: E402

# shapes of the real jobs API: run 46920890682 (e2e, dev e68deb4) macos job = not acquired
NOT_ACQUIRED = {"name": "macos", "status": "completed", "conclusion": "cancelled", "runner_name": "", "steps": []}
RAN_OK = {"name": "macos", "status": "completed", "conclusion": "success", "runner_name": "GitHub Actions 1",
          "steps": [{"name": "Set up job", "conclusion": "success"}, {"name": "doctor", "conclusion": "success"}]}
RAN_FAILED = {"name": "macos", "status": "completed", "conclusion": "failure", "runner_name": "GitHub Actions 2",
              "steps": [{"name": "Set up job", "conclusion": "success"}, {"name": "doctor", "conclusion": "failure"}]}
LINUX = {"name": "linux", "status": "completed", "conclusion": "success", "runner_name": "GitHub Actions 3", "steps": []}
SELF = {"name": "macos-verdict", "status": "in_progress", "conclusion": None, "runner_name": "GitHub Actions 4", "steps": []}


def test_no_runner_acquired_passes_with_summary_line():
    code, lines = mv.verdict([LINUX, NOT_ACQUIRED, SELF])
    assert code == 0
    assert lines[0].startswith("macos: no runner acquired")


def test_real_macos_failure_fails():
    code, lines = mv.verdict([LINUX, RAN_FAILED, SELF])
    assert code == 1 and "FAILED" in lines[0]


def test_failed_step_fails_even_if_job_reports_success():
    masked = dict(RAN_FAILED, conclusion="success")   # job-level continue-on-error may report the job as success
    assert mv.verdict([masked])[0] == 1


def test_cancelled_after_a_runner_took_it_is_a_failure():
    timed_out = dict(RAN_OK, conclusion="cancelled", steps=[{"name": "Set up job", "conclusion": "success"},
                                                             {"name": "e2e", "conclusion": "cancelled"}])
    assert mv.verdict([timed_out])[0] == 1
    assert mv.verdict([dict(NOT_ACQUIRED, runner_name="GitHub Actions 9")])[0] == 1


def test_passed_and_matrix_name_and_missing_job():
    assert mv.verdict([RAN_OK, LINUX]) == (0, ["macos: passed (macos)"])
    ttfs = dict(NOT_ACQUIRED, name="ttfs (macos, macos-latest)")
    assert mv.verdict([dict(LINUX, name="ttfs (linux, ubuntu-24.04)"), ttfs])[0] == 0
    assert mv.verdict([dict(RAN_FAILED, name="ttfs (macos, macos-latest)")])[0] == 1
    assert mv.verdict([LINUX, SELF])[0] == 1   # no macOS job at all: misconfigured, stay red


@pytest.mark.parametrize("jobs,code", [([NOT_ACQUIRED], 0), ([RAN_FAILED], 1)])
def test_cli_writes_step_summary(tmp_path, jobs, code):
    f = tmp_path / "jobs.json"
    f.write_text(json.dumps({"total_count": len(jobs), "jobs": jobs}))
    summary = tmp_path / "summary.md"
    r = subprocess.run([sys.executable, str(ROOT / "scripts" / "macos_verdict.py"), "--jobs", str(f)],
                       capture_output=True, text=True, env={"GITHUB_STEP_SUMMARY": str(summary), "PATH": ""})
    assert r.returncode == code
    assert ("macos: no runner acquired" in summary.read_text()) == (code == 0)


def test_verdict_job_counts_as_macos_for_the_release_lanes():
    # a red macos-verdict must not block the Windows release (#1596) and keeps the mac marker from moving
    assert rn.job_platform("macos-verdict") == "mac"


@pytest.mark.parametrize("wf,needs", [("e2e", "macos"), ("install-test", "macos"), ("install-clean", "ttfs")])
def test_workflows_wire_the_verdict(wf, needs):
    jobs = yaml.safe_load((ROOT / ".github" / "workflows" / f"{wf}.yml").read_text())["jobs"]
    v = jobs["macos-verdict"]
    assert v["needs"] == needs and "!cancelled()" in v["if"] and v["permissions"]["actions"] == "read"
    assert any("macos_verdict.py" in s.get("run", "") for s in v["steps"])
    coe = jobs[needs]["continue-on-error"]
    assert coe is True or coe == "${{ matrix.os == 'macos' }}"
