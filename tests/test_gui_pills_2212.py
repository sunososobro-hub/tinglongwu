"""#2212 PR 2: pill sizing / colours are pure functions (no Tk needed)."""
import pytest

from tinglongwu.gui import pills, theme


@pytest.mark.parametrize("w", [10, 80, 400])
def test_pill_width_follows_label(w):
    pw, ph = pills.pill_size(w, 16)
    assert pw == w + 2 * pills.PAD_X and ph == 16 + 2 * pills.PAD_Y


def test_check_pill_reserves_tick_room():
    assert pills.pill_size(50, 16, check=True)[0] > pills.pill_size(50, 16)[0]


def test_pill_colors_use_v2_palette():
    assert pills.pill_colors(True, False)[0] == theme.v2_palette()["accent"]
    assert pills.pill_colors(False, False)[0] == theme.v2_palette()["card"]
    assert pills.pill_colors(False, True)[0] == theme.v2_palette()["card_hi"]


def test_label_tick_only_when_on():
    assert pills.label_text("save", True, True) == "✓ save"
    assert pills.label_text("save", False, True) == "save"
    assert pills.label_text("copy", True, False) == "copy"
