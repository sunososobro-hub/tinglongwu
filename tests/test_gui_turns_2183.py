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


def test_reading_column_centered_and_capped_2212():
    from tinglongwu.gui.core_subtitles import READING_COLUMN_PX, reading_column

    side, col = reading_column(1800)
    assert col == READING_COLUMN_PX and side == (1800 - READING_COLUMN_PX) // 2  # equal margins both sides
    assert reading_column(500) == (62, 375)  # narrow window: ~75 % of the width, 10 px minimum margin kept
    assert reading_column(100)[0] >= 10


def test_ten_lines_one_speaker_one_header_2212(app_1644):  # noqa: F811
    a = app_1644
    for i in range(10):
        a.state.apply(("final", f"line {i}", f"第{i}句"))
    a.root.geometry("1280x720")
    a.root.update()
    a.render_log()
    assert len(a.log_text.tag_ranges("other_head")) == 2  # one range: start + end index
    assert len(a.log_text.tag_ranges("cont")) == 2 * 9


def test_avatar_is_a_round_canvas_with_the_number_2212(app_1644):  # noqa: F811
    from tinglongwu.gui.pills import AVATAR_PX, avatar_box

    a = app_1644
    a.log_text.configure(state="normal")
    a._insert_avatar("other", "說話者1", "#E69F00")
    cv = a.log_text.window_names()
    a.log_text.configure(state="disabled")
    assert len(cv) == 1
    w = a.root.nametowidget(cv[0])
    assert w.winfo_class() == "Canvas" and int(w.cget("width")) == AVATAR_PX
    assert [w.type(i) for i in w.find_all()] == ["oval", "text"]
    assert w.itemcget(w.find_all()[1], "text") == "1"  # the speaker number
    x0, y0, x1, y1 = avatar_box()
    assert x1 - x0 == y1 - y0  # a circle, not an ellipse


def test_rename_reaches_the_saved_transcript_2212(app_1644, tmp_path, monkeypatch):  # noqa: F811
    import json
    from tkinter import simpledialog

    from tinglongwu.sink import JsonlSaveSink, TextSink
    from tinglongwu.speakers import SpeakerBook

    a = app_1644
    path = tmp_path / "t.jsonl"
    sink = JsonlSaveSink(TextSink(), path)
    a._set_save_sink(sink)
    monkeypatch.setattr(simpledialog, "askstring", lambda *args, **kw: "  Anna ")
    a._rename_speaker("說話者2")
    sink.f.close()
    fixes = [json.loads(ln)["fix"] for ln in path.read_text(encoding="utf-8").splitlines()]
    assert fixes == [{"rename": "說話者2", "name": "Anna"}]
    book = SpeakerBook()  # the saved fix line replays to the same name
    book.apply(fixes[0])
    assert book.display("說話者2") == "Anna" and a.spk_book.display("說話者2") == "Anna"


def test_avatar_box_is_square_and_inside_2212():
    from tinglongwu.gui.pills import AVATAR_PX, avatar_box

    x0, y0, x1, y1 = avatar_box()
    assert (x1 - x0) == (y1 - y0) and 0 <= x0 and x1 <= AVATAR_PX and 0 <= y0 and y1 <= AVATAR_PX
