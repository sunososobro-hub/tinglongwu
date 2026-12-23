"""#2249 r2: install-test dev runs 48570528340, 51335818070 and 51338200393 stayed red only because no macOS runner was
acquired: each completed while a newer run was active, so its own re-run was skipped and nothing looked at it again.
Every later completion of the workflow on the branch now re-runs the newest such older run when no run is active."""
import json
import subprocess
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import macos_verdict as mv  # noqa: E402

from test_macos_verdict_2167 import FAKE_GH, LINUX, RAN_FAILED, REAL_SHAPE, RUN, VERDICT_OK  # noqa: E402

CUR = 51338200393


def _old(i, conclusion="failure", status="completed", attempt=1):
    return {"id": i, "name": "install-test", "status": status, "conclusion": conclusion, "run_attempt": attempt,
            "head_repository": {"full_name": "o/r"}}


def test_sweep_reruns_the_newest_older_run_red_only_for_no_runner():
    others = [{"id": CUR, "status": "completed"}, _old(51335818070), _old(48570528340)]
    got, why = mv.older_rerun(CUR, others, lambda r: REAL_SHAPE)
    assert got["id"] == 51335818070 and why.startswith("older run 51335818070: macos: no runner acquired")


def test_sweep_skips_real_failures_capped_attempts_and_green_runs():
    jobs = {1: [LINUX, RAN_FAILED, VERDICT_OK], 2: REAL_SHAPE, 3: REAL_SHAPE, 4: [LINUX]}
    others = [{"id": CUR, "status": "completed"}, _old(4, "success"), _old(3, attempt=3), _old(2), _old(1)]
    got, _ = mv.older_rerun(CUR, others, lambda r: jobs[r["id"]])
    assert got["id"] == 2  # 4 is green, 3 used its 3 attempts, 2 is the newest left
    others = [{"id": CUR, "status": "completed"}, _old(1)]
    assert mv.older_rerun(CUR, others, lambda r: jobs[r["id"]])[0] is None  # a real macOS failure stays red


def test_sweep_waits_while_any_run_is_active():
    for active in (_old(CUR + 1, None, "in_progress"), _old(5, None, "queued")):
        others = [{"id": CUR, "status": "completed"}, active, _old(1)]
        got, why = mv.older_rerun(CUR, others, lambda r: REAL_SHAPE)
        assert got is None and "still active" in why


def test_sweep_waits_while_a_new_attempt_of_the_triggering_run_is_active():
    # r3: a re-run attempt of the triggering run itself is in progress -> an older re-run would cancel it
    others = [_old(CUR, None, "in_progress"), _old(51335818070)]
    got, why = mv.older_rerun(CUR, others, lambda r: REAL_SHAPE)
    assert got is None and "still active" in why


def test_sweep_never_reruns_a_run_from_another_head_repository():
    fork = dict(_old(51335818070), head_repository={"full_name": "someone/fork"})
    others = [_old(CUR, "success"), fork, _old(48570528340)]
    got, _ = mv.older_rerun(CUR, others, lambda r: REAL_SHAPE, repo="o/r")
    assert got["id"] == 48570528340  # the fork run is skipped, the same-repo one below it is re-run
    assert mv.older_rerun(CUR, [_old(CUR, "success"), fork], lambda r: REAL_SHAPE, repo="o/r")[0] is None


def test_sweep_checks_at_most_sweep_n_older_runs():
    seen = []
    others = [_old(i, attempt=3) for i in range(1, 20)]
    mv.older_rerun(CUR, others, lambda r: seen.append(r["id"]) or REAL_SHAPE)
    assert len(seen) == mv.SWEEP_N


def _cli(tmp_path, run, jobs, others):
    gh = tmp_path / "bin" / "gh"
    gh.parent.mkdir()
    gh.write_text(FAKE_GH)
    gh.chmod(0o755)
    for name, data in (("run.json", run), ("jobs.json", {"jobs": jobs}), ("others.json", {"workflow_runs": others})):
        (tmp_path / name).write_text(json.dumps(data))
    log, summary = tmp_path / "gh.log", tmp_path / "summary.md"
    env = {"PATH": f"{gh.parent}:/usr/bin:/bin", "GH_LOG": str(log), "RUN_JSON": str(tmp_path / "run.json"),
           "JOBS_JSON": str(tmp_path / "jobs.json"), "OTHERS_JSON": str(tmp_path / "others.json"),
           "GITHUB_REPOSITORY": "o/r", "GITHUB_STEP_SUMMARY": str(summary)}
    r = subprocess.run([sys.executable, str(ROOT / "scripts" / "macos_verdict.py"), "--rerun", str(run["id"])],
                       capture_output=True, text=True, env=env)
    assert r.returncode == 0, r.stderr
    return [line for line in log.read_text().splitlines() if "rerun-failed-jobs" in line], summary.read_text()


def test_cli_green_completion_reruns_the_older_red_run(tmp_path):
    run = dict(RUN, id=CUR, conclusion="success")
    posted, summary = _cli(tmp_path, run, REAL_SHAPE, [dict(_old(CUR, "success")), _old(51335818070)])
    assert posted == ["api -X POST repos/o/r/actions/runs/51335818070/rerun-failed-jobs"]
    assert "older run 51335818070" in summary


def test_cli_reruns_only_the_triggering_run_when_it_qualifies(tmp_path):
    posted, _ = _cli(tmp_path, RUN, REAL_SHAPE, [{"id": RUN["id"], "status": "completed"}, _old(RUN["id"] - 9)])
    assert posted == [f"api -X POST repos/o/r/actions/runs/{RUN['id']}/rerun-failed-jobs"]  # one re-run per trigger


def test_cli_lists_runs_by_branch_only_not_by_event(tmp_path):
    # #2349: a running workflow_dispatch run on the same ref must block the sweep, so the list has no event filter
    _cli(tmp_path, dict(RUN, id=CUR, conclusion="success", event="push"), REAL_SHAPE, [_old(CUR, "success")])
    listing = [line for line in (tmp_path / "gh.log").read_text().splitlines() if "/runs" in line and "workflows/" in line]
    assert listing and all("branch=" in line and "event=" not in line for line in listing)


def test_workflow_runs_after_every_completion_of_the_three_workflows():
    wf = yaml.safe_load((ROOT / ".github/workflows/macos-rerun.yml").read_text(encoding="utf-8"))
    on = wf.get("on", wf.get(True))
    assert sorted(on["workflow_run"]["workflows"]) == ["e2e", "install-clean", "install-test"]
    cond = wf["jobs"]["rerun"]["if"]
    assert "conclusion" not in cond and "head_repository.full_name == github.repository" in cond
