"""#2212 PR 4: plain silence hint (no raw device names) and the Freeze button names its Esc key."""
from tinglongwu.gui.core import strip_silent_hint
from tinglongwu.i18n import MESSAGES


def test_silent_hint_has_no_device_slot_and_still_strips():
    for lang, m in MESSAGES.items():
        hint = m["listen_silent"]
        assert "{names}" not in hint, lang
        shown = hint.format(names="Realtek HD Audio")
        assert "Realtek" not in shown
        assert strip_silent_hint("keep\n" + shown) == "keep"


def test_freeze_button_shows_esc_in_zh():
    # English stays "Freeze": 5 px more and the 560 px bar of test_subtitle_layout_1605 breaks
    assert MESSAGES["zh-TW"]["gui_pause_s"] == "凍結 Esc"
    assert MESSAGES["en"]["gui_pause_s"] == "Freeze"
