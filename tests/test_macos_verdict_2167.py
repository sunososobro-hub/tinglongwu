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
    v_needs = [v["needs"]] if isinstance(v["needs"], str) else v["needs"]
    assert needs in v_needs and "!cancelled()" in v["if"] and v["permissions"]["actions"] == "read"
    assert any("macos_verdict.py" in s.get("run", "") for s in v["steps"])
    coe = jobs[needs]["continue-on-error"]
    assert coe is True or coe == "${{ matrix.os == 'macos' }}"


def _macos_jobs(jobs):
    """Jobs that can start a macOS runner: `runs-on` names macos, or a matrix value used by `runs-on` does."""
    out = set()
    for name, job in jobs.items():
        runs_on = str(job.get("runs-on", ""))
        matrix = (job.get("strategy") or {}).get("matrix") or {}
        values = [str(x) for vals in matrix.values() if isinstance(vals, list) for x in vals]
        if "macos" in runs_on or ("matrix." in runs_on and any("macos" in x for x in values)):
            out.add(name)
    return out


def _needs_closure(jobs, name):
    seen, todo = set(), [name]
    while todo:
        n = jobs[todo.pop()].get("needs") or []
        for d in [n] if isinstance(n, str) else n:
            if d not in seen:
                seen.add(d)
                todo.append(d)
    return seen


@pytest.mark.parametrize("wf", ["e2e", "install-test", "install-clean"])
def test_verdict_waits_for_every_macos_job(wf):
    # #2386: install-test's verdict ran while `release-assets (macos-latest)` was still queued and judged it FAILED
    jobs = yaml.safe_load((ROOT / ".github" / "workflows" / f"{wf}.yml").read_text())["jobs"]
    mac = _macos_jobs(jobs) - {"macos-verdict"}
    assert mac, wf
    assert mac <= _needs_closure(jobs, "macos-verdict"), sorted(mac - _needs_closure(jobs, "macos-verdict"))


# --- r2: continue-on-error does not cover a never-acquired job (run 46965735046 concluded failure), so re-run it ---
VERDICT_OK = dict(SELF, status="completed", conclusion="success")
RUN = {"id": 46965735046, "name": "install-test", "conclusion": "failure", "run_attempt": 1, "workflow_id": 7,
       "head_branch": "dev", "event": "push"}
REAL_SHAPE = [dict(LINUX, name="windows"), NOT_ACQUIRED, LINUX, dict(LINUX, name="release-assets", conclusion="skipped"),
              VERDICT_OK]   # jobs of run 46965735046 as the API returned them


def test_rerun_when_only_a_never_acquired_macos_job_failed():
    go, reason = mv.rerun_decision(RUN, REAL_SHAPE, newer_run=False)
    assert go and reason.startswith("macos: no runner acquired") and "attempt 2 of 3" in reason
    ttfs = [dict(LINUX, name="ttfs (linux, ubuntu-24.04)"), dict(NOT_ACQUIRED, name="ttfs (macos, macos-latest)"), VERDICT_OK]
    assert mv.rerun_decision(dict(RUN, name="install-clean", run_attempt=2), ttfs, newer_run=False)[0]


@pytest.mark.parametrize("run,jobs,newer", [
    (RUN, [LINUX, RAN_FAILED, VERDICT_OK], False),                                  # real macOS failure stays red
    (RUN, [dict(LINUX, conclusion="failure"), NOT_ACQUIRED, VERDICT_OK], False),    # another red job: no re-run
    (RUN, [LINUX, NOT_ACQUIRED, dict(VERDICT_OK, conclusion="failure")], False),    # verdict red: no re-run
    (dict(RUN, run_attempt=3), REAL_SHAPE, False),                                  # attempt cap reached
    (RUN, REAL_SHAPE, True),                                                        # newer run would be cancelled
    (dict(RUN, conclusion="success"), [LINUX, RAN_OK], False),
    (dict(RUN, conclusion="cancelled"), REAL_SHAPE, False),                         # concurrency cancel, not capacity
])
def test_no_rerun(run, jobs, newer):
    assert mv.rerun_decision(run, jobs, newer_run=newer)[0] is False


FAKE_GH = """#!/bin/sh
echo "$*" >> "$GH_LOG"
case "$*" in
  *rerun-failed-jobs*) exit 0 ;;
  *attempts/*/jobs*) cat "$JOBS_JSON" ;;
  *workflows/*/runs*) cat "$OTHERS_JSON" ;;
  *) cat "$RUN_JSON" ;;
esac
"""


@pytest.mark.parametrize("jobs,others,posted", [
    (REAL_SHAPE, [{"id": RUN["id"]}], True),
    (REAL_SHAPE, [{"id": RUN["id"] + 5, "status": "in_progress"}, {"id": RUN["id"]}], False),
    # #2249: a newer run that already completed does not keep this run red (dev pushes often; e2e 48348494989)
    (REAL_SHAPE, [{"id": RUN["id"] + 5, "status": "completed"}, {"id": RUN["id"], "status": "completed"}], True),
    ([LINUX, RAN_FAILED, VERDICT_OK], [{"id": RUN["id"]}], False),
])
def test_cli_rerun_posts_only_for_a_no_runner_failure(tmp_path, jobs, others, posted):
    gh = tmp_path / "bin" / "gh"
    gh.parent.mkdir()
    gh.write_text(FAKE_GH)
    gh.chmod(0o755)
    for name, data in (("run.json", RUN), ("jobs.json", {"jobs": jobs}), ("others.json", {"workflow_runs": others})):
        (tmp_path / name).write_text(json.dumps(data))
    log, summary = tmp_path / "gh.log", tmp_path / "summary.md"
    env = {"PATH": f"{gh.parent}:/usr/bin:/bin", "GH_LOG": str(log), "RUN_JSON": str(tmp_path / "run.json"),
           "JOBS_JSON": str(tmp_path / "jobs.json"), "OTHERS_JSON": str(tmp_path / "others.json"),
           "GITHUB_REPOSITORY": "o/r", "GITHUB_STEP_SUMMARY": str(summary)}
    r = subprocess.run([sys.executable, str(ROOT / "scripts" / "macos_verdict.py"), "--rerun", str(RUN["id"])],
                       capture_output=True, text=True, env=env)
    assert r.returncode == 0, r.stderr
    assert ("-X POST repos/o/r/actions/runs/46965735046/rerun-failed-jobs" in log.read_text()) == posted
    assert "install-test run 46965735046" in summary.read_text()


def _job(status, conclusion):
    return {"name": "macos", "status": status, "conclusion": conclusion, "runner_name": "r", "steps": []}


def test_settled_jobs_rereads_until_macos_job_completes_2284():
    reads = [[_job("in_progress", None)], [_job("completed", "success")]]
    sleeps = []
    jobs = mv.settled_jobs(lambda: reads.pop(0), sleep=sleeps.append)
    assert reads == [] and sleeps == [mv.REREAD_DELAY]
    assert mv.verdict(jobs)[0] == 0


def test_settled_jobs_gives_up_after_last_reread_2284():
    n = []

    def read():
        n.append(1)
        return [_job("in_progress", None)]

    jobs = mv.settled_jobs(read, sleep=lambda _s: None)
    assert len(n) == 1 + mv.REREADS
    code, lines = mv.verdict(jobs)
    assert code == 1 and "macos: FAILED (macos: in_progress/None)" in lines[0]


def test_settled_jobs_single_read_when_completed_or_no_macos_2284():
    n = []

    def read():
        n.append(1)
        return [_job("completed", "success"), {"name": "linux", "status": "in_progress"}]

    mv.settled_jobs(read, sleep=lambda _s: pytest.fail("must not sleep"))
    assert len(n) == 1
