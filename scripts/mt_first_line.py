"""#1737: report-only check that the MT warm-up hides the first-line cost on a real Vulkan GPU.

Reads the runs of one hw-tests step: `<dir>/run_<k>.jsonl` (tlwu `--latency-jsonl`, one record per final line) and
`<dir>/run_<k>.log` (that run's stderr). A run counts only when its log says the translation engine ran on vulkan
(software Vulkan on hosted runners never gets here; a pack that fell back to the CPU is "not vulkan"). A run passes
when its first line's `mt` is within FACTOR x the run's median `mt`. Prints one line per run and
`passes in N of M runs`; always exits 0 (rules section 20: report only until a baseline exists).

    python scripts/mt_first_line.py <dir>
"""
from __future__ import annotations

import json
import re
import statistics
import sys
from pathlib import Path

FACTOR = 2.0  # #1737 Acceptance: "within 2x of the session p50"
MIN_LINES = 3  # fewer finished lines give no meaningful median
_ENGINE = re.compile(r"translation engine = \S+ on (\w+)")


def mt_values(lines: list[str]) -> list[float]:
    out = []
    for raw in lines:
        try:
            v = json.loads(raw).get("mt")
        except (ValueError, AttributeError):
            continue
        if isinstance(v, (int, float)):
            out.append(float(v))
    return out


def backend(log: str) -> str:
    m = _ENGINE.findall(log)
    return m[-1] if m else "unknown"


def judge(mts: list[float], be: str) -> tuple[bool | None, str]:
    """(passed, text): passed None = the run does not count (not vulkan, too few lines)."""
    if be != "vulkan":
        return None, f"skip: MT backend {be}, not vulkan"
    if len(mts) < MIN_LINES:
        return None, f"skip: {len(mts)} lines (< {MIN_LINES})"
    first, p50 = mts[0], statistics.median(mts)
    ok = first <= FACTOR * p50
    return ok, f"{'pass' if ok else 'fail'}: first mt {first * 1000:.0f} ms, p50 {p50 * 1000:.0f} ms, {len(mts)} lines"


def report(folder: Path) -> list[str]:
    out, passed, counted = [], 0, 0
    runs = sorted(folder.glob("run_*.jsonl"), key=lambda p: int(re.sub(r"\D", "", p.stem) or 0))
    for j in runs:
        log = j.with_suffix(".log")
        be = backend(log.read_text("utf-8", errors="replace") if log.exists() else "")
        ok, text = judge(mt_values(j.read_text("utf-8", errors="replace").splitlines()), be)
        out.append(f"{j.stem}: {text}")
        if ok is not None:
            counted += 1
            passed += ok
    out.append(f"passes in {passed} of {counted} runs (first-line mt <= {FACTOR:g}x p50; {len(runs) - counted} not counted)")
    return out


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 1:
        print(__doc__.strip().splitlines()[-1].strip(), file=sys.stderr)
        return 2
    print("\n".join(report(Path(args[0]))))
    return 0


if __name__ == "__main__":
    sys.exit(main())
