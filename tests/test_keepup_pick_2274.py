"""#2274: picking a bigger recognizer shows the keep-up verdict (fake check function, no model is loaded)."""
import pytest

from tinglongwu.gui import core


def _mk(tmp_path, *sizes):
    for s in sizes:
        (tmp_path / f"whisper-{s}").mkdir()


@pytest.mark.parametrize("verdict,rtf,word", [("keeps-up", 0.31, "Keeps up"), ("borderline", 0.8, "Borderline"),
                                               ("too-slow", 2.4, "Too slow")])
def test_three_verdicts_show_the_measured_rtf(tmp_path, verdict, rtf, word):
    _mk(tmp_path, "medium")
    seen = []
    line = core.keepup_line("medium", tmp_path, check=lambda m, d: seen.append(m) or (verdict, rtf))
    assert seen == ["medium"] and line.startswith(word) and f"{rtf:.2f}x" in line


def test_too_slow_still_allows_the_choice(tmp_path):
    assert "after the meeting" in core.keepup_text("too-slow", 3.0)


def test_not_installed_shows_size_and_runs_no_check(tmp_path):
    def boom(m, d):
        raise AssertionError("must not time a missing model")
    line = core.keepup_line("Best, after meeting", tmp_path, check=boom)
    assert "about" in line and "after the download" in line


def test_only_a_bigger_model_is_checked():
    assert core.keepup_wanted("Balanced", "Fast") and core.keepup_wanted(core._MARK_OK + "medium", "small")
    assert not core.keepup_wanted("Fast", "Balanced") and not core.keepup_wanted("small", "small")


def test_run_keepup_puts_the_line_and_swallows_errors(tmp_path):
    _mk(tmp_path, "small")
    out = []
    core.run_keepup("small", out.append, tmp_path, check=lambda m, d: ("keeps-up", 0.2))
    assert out == [("keepup", "small", "Keeps up: 0.20x real time on this PC.")]

    def bad(m, d):
        raise RuntimeError("x")
    core.run_keepup("small", out.append, tmp_path, check=bad)
    assert out[-1] == ("keepup", "small", "")
