"""#349: positioning FAQ entry stays short, has a small table, and is linked from README."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FAQ = ROOT / "docs" / "faq.md"
ENTRY = "How is this different from Chrome's built-in captions or browser extensions?"


def _entry() -> str:
    body = FAQ.read_text("utf-8").split("## " + ENTRY, 1)[1]
    return re.split(r"^## ", body, flags=re.M)[0]


def test_entry_at_most_150_words():
    text = re.sub(r"\|[-| ]+\|", " ", _entry())
    assert len(re.findall(r"[^\s|]+", text)) <= 150


def test_table_has_at_most_6_data_rows():
    rows = [l for l in _entry().splitlines() if l.startswith("|")]
    assert 2 <= len(rows) - 2 <= 6  # minus header and separator


def test_readme_links_faq_in_one_line():
    lines = [l for l in (ROOT / "docs" / "details.md").read_text("utf-8").splitlines() if "(faq.md)" in l]  # #347: README links details.md
    assert len(lines) == 1


def test_faq_lag_dot_numbers_match_lag_py():
    """#2297: the FAQ's Lag dot paragraph quotes the real thresholds and hint delay from gui/lag.py."""
    from tinglongwu.gui.lag import RED_AT, RED_HINT_S, YELLOW_AT
    from tinglongwu.i18n import MESSAGES

    text = FAQ.read_text("utf-8")
    para = next(p for p in text.split("\n\n") if "Lag dot" in p)
    assert f"0-{YELLOW_AT - 1} s" in para and f"{YELLOW_AT}-{RED_AT - 1} s" in para and f"{RED_AT} s or more" in para
    assert f"{int(RED_HINT_S)} s" in para
    assert MESSAGES["en"]["gui_lag_hint"] in para
