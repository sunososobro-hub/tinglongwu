#!/usr/bin/env python3
"""#2167: a macOS job that never gets a GitHub-hosted runner must not turn e2e / install-test / install-clean red.

GitHub sometimes cancels a `macos-latest` job with "The job was not acquired by Runner of type hosted even after
multiple attempts" (macOS arm64 capacity): 0 steps, no runner name, conclusion `cancelled`, and the whole run then
concludes `failure` although no code ran. The macOS jobs therefore carry `continue-on-error: true`, and a
`macos-verdict` job (ubuntu, `needs` the macOS job) decides with this script from the run's own job list:

  passed     every macOS job concluded success / skipped (no step failed)          -> exit 0
  no runner  a macOS job ended without a runner and without steps                  -> exit 0, summary
             "macos: no runner acquired"
  failed     a macOS job ran (runner or steps) and did not succeed, or a step failed -> exit 1 (the run is red)

The release gate is unchanged: scripts/release_notes.py still sees the macOS job as `cancelled`, so the mac marker
tag does not move for that release (#1596 per-platform lanes); `macos-verdict` maps to the macOS platform by name.

    python scripts/macos_verdict.py                     live: this run's jobs via `gh api` (GH_TOKEN, actions: read)
    python scripts/macos_verdict.py --jobs JOBS.json    dry run on a saved `.../jobs` response
    python scripts/macos_verdict.py --rerun RUN_ID      macos-rerun.yml: re-run the failed jobs of a completed run
                                                        when its only failure is a never-acquired macOS job; else
                                                        the newest older such run of the branch (#2249 r2)

#2167 r2: job-level `continue-on-error` does not cover a job GitHub cancels before it starts (run 46965735046
concluded `failure` with `macos` cancelled / no runner while `macos-verdict` passed). So `macos-rerun.yml`
(workflow_run) re-runs such a run's failed jobs, up to MAX_ATTEMPTS attempts; the newest attempt is what the run's
conclusion, the release gate and the patrol read. A real failure, or any other red job, is never re-run.

Pure functions are unit-tested (tests/test_macos_verdict_2167.py).
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time

SELF = "macos-verdict"
PASS = ("success", "skipped", "neutral")
STEP_BAD = ("failure", "timed_out", "cancelled")
NO_RUNNER_LINE = "macos: no runner acquired"


def is_macos(name: str, self_name: str = SELF) -> bool:
    """e2e / install-test `macos`, install-clean `ttfs (macos, macos-latest)`; never the verdict job itself."""
    if (name or "").startswith(self_name):
        return False
    return "macos" in re.split(r"[^a-z0-9]+", (name or "").lower())


def classify(job: dict) -> str:
    """One job -> passed / no-runner / failed."""
    steps = job.get("steps") or []
    if any(s.get("conclusion") in STEP_BAD for s in steps):
        return "failed"   # a job-level continue-on-error can still report the job itself as success
    if job.get("status") == "completed" and job.get("conclusion") in PASS:
        return "passed"
    if job.get("status") == "completed" and not job.get("runner_name") and not steps:
        return "no-runner"
    return "failed"


def verdict(jobs: list[dict], self_name: str = SELF) -> tuple[int, list[str]]:
    """(exit code, summary lines) for every macOS job of the run."""
    mine = [j for j in jobs if is_macos(j.get("name", ""), self_name)]
    if not mine:
        return 1, ["macos: no macOS job found in this run"]
    lines, code = [], 0
    for j in mine:
        state = classify(j)
        name = j.get("name", "?")
        if state == "passed":
            lines.append(f"macos: passed ({name})")
        elif state == "no-runner":
            lines.append(f"{NO_RUNNER_LINE} ({name}: GitHub capacity, not a code failure; "
                         "the release still treats macOS as not verified)")
        else:
            code = 1
            lines.append(f"macos: FAILED ({name}: {j.get('status')}/{j.get('conclusion')}) {j.get('html_url', '')}".rstrip())
    return code, lines


MAX_ATTEMPTS = 3   # attempt 1 + 2 re-runs; GitHub capacity cancels have been isolated (one run at a time)


def rerun_decision(run: dict, jobs: list[dict], newer_run: bool,
                   max_attempts: int = MAX_ATTEMPTS, self_name: str = SELF) -> tuple[bool, str]:
    """(re-run?, reason) for one completed run and the jobs of its newest attempt."""
    attempt = int(run.get("run_attempt") or 1)
    if run.get("conclusion") != "failure":
        return False, f"run concluded {run.get('conclusion')}: nothing to re-run"
    bad = [j for j in jobs if not (j.get("status") == "completed" and j.get("conclusion") in PASS)]
    if not bad:
        return False, "no failed job in this attempt"
    if not all(is_macos(j.get("name", ""), self_name) and classify(j) == "no-runner" for j in bad):
        names = ", ".join(sorted(j.get("name", "?") for j in bad))
        return False, f"not only a never-acquired macOS job failed ({names}): no re-run"
    if newer_run:
        # a re-run joins the workflow's concurrency group and would cancel the newer run, which tests macOS anyway
        return False, f"{NO_RUNNER_LINE}; a newer run of this workflow is still running and a re-run would cancel it: no re-run"
    if attempt >= max_attempts:
        return False, f"{NO_RUNNER_LINE} on attempt {attempt} of {max_attempts}: no more re-runs"
    return True, f"{NO_RUNNER_LINE} on attempt {attempt}: re-running the failed jobs (attempt {attempt + 1} of {max_attempts})"


def newer_run_active(others: list[dict], run_id: str | int) -> bool:
    """#2249: only a newer run that is still queued / running blocks a re-run (the re-run would join its concurrency
    group and cancel it). A newer run that already completed leaves this run red forever unless it is re-run."""
    return any(int(r.get("id", 0)) > int(run_id) and r.get("status") != "completed" for r in others)


SWEEP_N = 5   # #2249 r2: older red runs of the workflow on the branch checked per trigger (dev runs: a few per hour)


def older_rerun(run_id: str | int, others: list[dict], jobs_of, max_check: int = SWEEP_N,
                repo: str | None = None) -> tuple[dict | None, str]:
    """#2249 r2: (older run to re-run or None, reason). A run left red because a newer run was still active when it
    completed is never looked at again by its own trigger, so every later completion of the workflow on the branch
    re-checks the older runs: when no run is active, the newest older run whose only failure is a never-acquired macOS
    job is re-run, one per trigger (two re-runs would cancel each other in the concurrency group); its completion
    triggers the next check. `jobs_of(run)` returns the jobs of that run's newest attempt.
    #2249 r3: the triggering run counts as active too (a new attempt of it may have started before this handler ran,
    and a re-run of an older run would cancel it in the concurrency group); with `repo` set, only runs whose head
    repository is `repo` are re-run (a fork run that shares the branch name is never touched)."""
    if any(r.get("status") != "completed" for r in others):
        return None, "a run of this workflow is still active: older runs are checked when it completes"
    older = sorted((r for r in others if int(r.get("id", 0)) < int(run_id) and r.get("status") == "completed"
                    and r.get("conclusion") == "failure"
                    and (repo is None or ((r.get("head_repository") or {}).get("full_name") == repo))),
                   key=lambda r: -int(r["id"]))[:max_check]
    for r in older:
        go, reason = rerun_decision(r, jobs_of(r), newer_run=False)
        if go:
            return r, f"older run {r['id']}: {reason}"
    return None, "no older run is red only for a never-acquired macOS job"


def _gh(*args: str) -> str:
    return subprocess.run(["gh", "api", *args], check=True, capture_output=True, text=True).stdout


def live_rerun(run_id: str) -> tuple[int, list[str]]:
    repo = os.environ["GITHUB_REPOSITORY"]
    run = json.loads(_gh(f"repos/{repo}/actions/runs/{run_id}"))
    attempt = run.get("run_attempt") or 1
    jobs = json.loads(_gh(f"repos/{repo}/actions/runs/{run_id}/attempts/{attempt}/jobs?per_page=100")).get("jobs", [])
    others = json.loads(_gh("-X", "GET", f"repos/{repo}/actions/workflows/{run['workflow_id']}/runs",
                            "-f", f"branch={run.get('head_branch') or ''}", "-f", f"event={run.get('event') or ''}",
                            "-f", f"per_page={SWEEP_N + 5}")).get("workflow_runs", [])
    newer = newer_run_active(others, run_id)
    go, reason = rerun_decision(run, jobs, newer)
    lines = [f"{run.get('name')} run {run_id}: {reason}"]
    if go:
        _gh("-X", "POST", f"repos/{repo}/actions/runs/{run_id}/rerun-failed-jobs")
        return 0, lines

    def jobs_of(r: dict) -> list[dict]:
        url = f"repos/{repo}/actions/runs/{r['id']}/attempts/{r.get('run_attempt') or 1}/jobs?per_page=100"
        return json.loads(_gh(url)).get("jobs", [])

    old, why = older_rerun(run_id, others, jobs_of, repo=repo)
    lines.append(f"{run.get('name')}: {why}")
    if old is not None:
        _gh("-X", "POST", f"repos/{repo}/actions/runs/{old['id']}/rerun-failed-jobs")
    return 0, lines


REREADS = 6        # #2284: the jobs API can lag a finished job; re-read up to 6 times
REREAD_DELAY = 10  # seconds between reads


def settled_jobs(read, self_name: str = SELF, rereads: int = REREADS, delay: float = REREAD_DELAY,
                 sleep=time.sleep) -> list[dict]:
    """#2284: read the jobs; while any macOS job is not `completed`, re-read (up to `rereads` times, `delay` s apart)."""
    jobs = read()
    for _ in range(rereads):
        if all(j.get("status") == "completed" for j in jobs if is_macos(j.get("name", ""), self_name)):
            break
        sleep(delay)
        jobs = read()
    return jobs


def _read_live_jobs() -> list[dict]:
    repo, run, attempt = os.environ["GITHUB_REPOSITORY"], os.environ["GITHUB_RUN_ID"], os.environ.get("GITHUB_RUN_ATTEMPT", "1")
    out = subprocess.run(["gh", "api", f"repos/{repo}/actions/runs/{run}/attempts/{attempt}/jobs?per_page=100"],
                         check=True, capture_output=True, text=True).stdout
    return json.loads(out).get("jobs", [])


def live_jobs(self_name: str = SELF) -> list[dict]:
    return settled_jobs(_read_live_jobs, self_name)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--jobs", help="saved jobs JSON (dry run); default: this run's jobs via gh api")
    ap.add_argument("--self-name", default=SELF)
    ap.add_argument("--rerun", metavar="RUN_ID", help="re-run a completed run whose only failure is a never-acquired macOS job")
    a = ap.parse_args(argv)
    if a.rerun:
        code, lines = live_rerun(a.rerun)
        print("\n".join(lines))
        _summary(lines)
        return code
    if a.jobs:
        with open(a.jobs, encoding="utf-8") as f:
            data = json.load(f)
        jobs = data.get("jobs", []) if isinstance(data, dict) else data
    else:
        jobs = live_jobs(a.self_name)
    code, lines = verdict(jobs, a.self_name)
    print("\n".join(lines))
    _summary(lines)
    return code


def _summary(lines: list[str]) -> None:
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as f:
            f.write("\n".join(f"- {line}" for line in lines) + "\n")


if __name__ == "__main__":
    sys.exit(main())
