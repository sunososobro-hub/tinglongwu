"""#1737: scripts/mt_first_line.py turns the hw-tests Vulkan runs into `passes in N of M runs`."""
import json
import subprocess
import sys
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "mt_first_line.py"


def _run(folder: Path, k: int, mts, engine="hymt2 on vulkan (requested)"):
    (folder / f"run_{k}.jsonl").write_text("".join(json.dumps({"mt": v, "text": "x"}) + "\n" for v in mts), "utf-8")
    (folder / f"run_{k}.log").write_text(f"tlwu: translation engine = {engine}\nready\n", "utf-8")


def _report(folder: Path) -> list[str]:
    p = subprocess.run([sys.executable, str(SCRIPT), str(folder)], capture_output=True, text=True, check=False)
    assert p.returncode == 0, p.stderr  # report only: never fails the step
    return p.stdout.splitlines()


def test_counts_passes_and_skips_non_vulkan_runs(tmp_path):
    _run(tmp_path, 1, [0.30, 0.26, 0.27, 0.25])  # warm: first within 2x
    _run(tmp_path, 2, [2.141, 0.266, 0.27, 0.25])  # cold first line (#802)
    _run(tmp_path, 3, [0.3, 0.3, 0.3], engine="hymt2 on cpu")  # pack fell back: not a Vulkan number
    _run(tmp_path, 10, [0.2, 0.2])  # too few lines; sorts after run_3, not after run_1
    out = _report(tmp_path)
    assert [x.split(":")[0] for x in out[:4]] == ["run_1", "run_2", "run_3", "run_10"]
    assert out[0].startswith("run_1: pass: first mt 300 ms, p50 265 ms")
    assert out[1].startswith("run_2: fail: first mt 2141 ms")
    assert out[2] == "run_3: skip: MT backend cpu, not vulkan"
    assert out[3].startswith("run_10: skip: 2 lines")
    assert out[-1].startswith("passes in 1 of 2 runs")


def test_missing_log_or_bad_rows_do_not_crash(tmp_path):
    (tmp_path / "run_1.jsonl").write_text('not json\n{"mt": 0.1}\n', "utf-8")
    out = _report(tmp_path)
    assert out[0] == "run_1: skip: MT backend unknown, not vulkan"
    assert out[-1].startswith("passes in 0 of 0 runs")
