"""#2438: the nightly scan starts an evaluation for every change since the last scan that worked, and hands low-end-cpu that commit as its base."""
import os
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
FLOWS = ROOT / ".github" / "workflows"
pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="runs the bash step of a Linux job")

GH = """#!/bin/bash
echo "$*" >> "$CALLS"
case "$*" in
  *eval-changed.yml/runs*) echo "$LAST" ;;
esac
"""


def scan(tmp_path, last):
    """Two changes on dev: a product one on 1 January 10:00, a docs one on 2 January 10:00. Returns (commits oldest first, gh calls)."""
    repo, bins, calls = tmp_path / "repo", tmp_path / "bin", tmp_path / "calls"
    repo.mkdir()
    bins.mkdir()
    (bins / "gh").write_text(GH)
    (bins / "gh").chmod(0o755)
    env = {**os.environ, "PATH": f"{bins}:{os.environ['PATH']}", "CALLS": str(calls), "LAST": last, "R": "repos/o/r", "TITLE": "t",
           "GITHUB_STEP_SUMMARY": str(tmp_path / "summary"), "GIT_CONFIG_GLOBAL": "/dev/null"}

    def git(*args, **extra):
        cmd = ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args]
        return subprocess.run(cmd, cwd=repo, env={**env, **extra}, check=True, capture_output=True, text=True).stdout.strip()

    git("init", "-q")
    shas = []
    for name, day in (("README.md", "2020-01-01T00:00:00Z"), ("src/core/tinglongwu/hymt.py", "2026-01-01T10:00:00Z"), ("docs/a.md", "2026-01-02T10:00:00Z")):
        path = repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("x")
        git("add", ".")
        git("commit", "-qm", name, GIT_COMMITTER_DATE=day, GIT_AUTHOR_DATE=day)
        shas.append(git("rev-parse", "HEAD"))
    step = yaml.safe_load((FLOWS / "eval-changed.yml").read_text())["jobs"]["start"]["steps"][-1]
    subprocess.run(["bash", "-eo", "pipefail", "-c", step["run"]], cwd=repo, env=env, check=True, capture_output=True, text=True)
    return shas, calls.read_text().splitlines()


def started(calls):
    return [c for c in calls if "/dispatches" in c]


def test_a_change_before_a_docs_commit_is_measured_against_the_last_scan(tmp_path):
    shas, calls = scan(tmp_path, "2025-12-31T18:07:00Z")  # the scan of 1 January was dropped
    runs = started(calls)
    assert [c.split("/workflows/")[1].split("/")[0] for c in runs] == ["eval.yml", "eval-fragments.yml", "eval-gender.yml"]
    assert f"inputs[base]={shas[0]}" in runs[0]
    assert not any("inputs[base]" in c for c in runs[1:])


def test_what_the_last_scan_saw_is_not_started_again(tmp_path):
    _, calls = scan(tmp_path, "2026-01-01T18:07:00Z")
    assert started(calls) == []


def test_eval_takes_the_base():
    flow = yaml.safe_load((FLOWS / "eval.yml").read_text())
    assert "base" in flow[True]["workflow_dispatch"]["inputs"]
    step = next(s for s in flow["jobs"]["low-end-cpu"]["steps"] if "BASE_SHA" in s.get("env", {}))
    assert '"${BASE_SHA:-HEAD^1}"' in step["run"]
