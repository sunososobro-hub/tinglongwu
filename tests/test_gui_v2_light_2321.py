"""#2321: the v2 palette exists in both themes; pills, key hints and history cards follow the resolved theme."""
import pytest

from tinglongwu.gui import history_page, pills, theme


def _lum(h):
    c = [int(h[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    c = [x / 12.92 if x <= 0.03928 else ((x + 0.055) / 1.055) ** 2.4 for x in c]
    return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]


def _ratio(a, b):
    hi, lo = sorted((_lum(a), _lum(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


@pytest.fixture(autouse=True)
def _reset():
    yield
    theme.set_v2_theme("dark")


def test_v2_sets_have_same_names_and_dark_is_unchanged():
    assert set(theme.V2_SETS["dark"]) == set(theme.V2_SETS["light"])
    assert theme.V2 is theme.V2_SETS["dark"] and theme.V2["bg"] == "#0a1020" and theme.V2["accent"] == "#4aa3ff"
    assert theme.v2_palette("light") is theme.V2_SETS["light"]
    assert theme.v2_palette() is theme.V2_SETS["dark"]


@pytest.mark.parametrize("name", ["dark", "light"])
@pytest.mark.parametrize("active,hover", [(False, False), (False, True), (True, False), (True, True)])
def test_pill_text_contrast(name, active, hover):
    fill, fg, _line = pills.pill_colors(active, hover, name)
    assert _ratio(fill, fg) >= 4.5


@pytest.mark.parametrize("name", ["dark", "light"])
def test_history_card_text_contrast(name):
    v2 = theme.v2_palette(name)
    for fill in (v2["card"], v2["card_hi"]):
        assert _ratio(fill, v2["text"]) >= 4.5 and _ratio(fill, v2["muted"]) >= 4.5
    assert _ratio(v2["bg"], v2["muted"]) >= 4.5


def test_switch_changes_colours_and_notifies():
    seen = []
    off = theme.on_v2_change(lambda: seen.append(theme.v2_palette()["bg"]))
    theme.set_v2_theme("light")
    theme.set_v2_theme("light")  # no change, no second call
    assert seen == [theme.V2_SETS["light"]["bg"]]
    assert pills.pill_colors(False, False)[0] == theme.V2_SETS["light"]["card"]
    off()
    theme.set_v2_theme("dark")
    assert len(seen) == 1


def test_pill_redraws_on_switch_and_matches_parent():
    tk = pytest.importorskip("tkinter")
    try:
        root = tk.Tk()
    except tk.TclError:
        pytest.skip("no display")
    try:
        holder = tk.Frame(root, bg="#123456")
        cv = pills.make_pill(holder, "Copy all")
        assert cv.cget("bg") == "#123456"  # corners take the parent colour
        before = [cv.itemcget(i, "fill") for i in cv.find_all()]
        theme.set_v2_theme("light")
        after = [cv.itemcget(i, "fill") for i in cv.find_all()]
        assert before != after and theme.V2_SETS["light"]["card"] in after
    finally:
        root.destroy()
