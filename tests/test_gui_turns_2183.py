"""#2183: the heading shows once per turn, and the other side's translation has no grey box."""
from test_gui_visual_hierarchy import app_1644  # noqa: F401 - fixture


def test_heading_once_per_turn(app_1644):  # noqa: F811
    a = app_1644
    a.state.apply(("final", "first", "第一句"))
    a.state.apply(("final", "second", "第二句"))
    a.state.apply(("final_side", "🎤 mine", "🎤 我的"))
    a.state.apply(("final", "third", "第三句"))
    a.render_log()
    assert len(a.log_text.tag_ranges("other_head")) == 4  # two turns of the other side, one range each
    assert len(a.log_text.tag_ranges("cont")) == 2  # only the second line of the first turn
    assert a.log_text.tag_cget("other_final", "background") == a.log_text.cget("bg")


def test_narrow_window_cuts_neither_dropdown_nor_start(app_1644):  # noqa: F811
    a = app_1644
    for size in ("380x480", "560x640", "900x640"):
        a.root.geometry(size)
        for _ in range(5):
            a.root.update()
        for w in (a.scene_combo, a.btn):
            assert w.winfo_width() >= w.winfo_reqwidth(), (size, str(w))
