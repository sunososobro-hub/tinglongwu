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

Pure functions are unit-tested (tests/test_macos_verdict_2167.py).
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys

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


def live_jobs() -> list[dict]:
    repo, run, attempt = os.environ["GITHUB_REPOSITORY"], os.environ["GITHUB_RUN_ID"], os.environ.get("GITHUB_RUN_ATTEMPT", "1")
    out = subprocess.run(["gh", "api", f"repos/{repo}/actions/runs/{run}/attempts/{attempt}/jobs?per_page=100"],
                         check=True, capture_output=True, text=True).stdout
    return json.loads(out).get("jobs", [])


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--jobs", help="saved jobs JSON (dry run); default: this run's jobs via gh api")
    ap.add_argument("--self-name", default=SELF)
    a = ap.parse_args(argv)
    if a.jobs:
        with open(a.jobs, encoding="utf-8") as f:
            data = json.load(f)
        jobs = data.get("jobs", []) if isinstance(data, dict) else data
    else:
        jobs = live_jobs()
    code, lines = verdict(jobs, a.self_name)
    print("\n".join(lines))
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as f:
            f.write("\n".join(f"- {line}" for line in lines) + "\n")
    return code


if __name__ == "__main__":
    sys.exit(main())
