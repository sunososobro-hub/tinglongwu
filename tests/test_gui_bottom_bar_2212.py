"""#2212 PR 4: plain silence hint (no raw device names) and the Freeze button names its Esc key."""
from tinglongwu.gui.core import strip_silent_hint
from tinglongwu.i18n import MESSAGES, t


def test_silent_hint_has_no_device_slot_and_still_strips():
    for lang, m in MESSAGES.items():
        hint = m["listen_silent"]
        assert "{names}" not in hint, lang
        shown = hint.format(names="Realtek HD Audio")
        assert "Realtek" not in shown
        assert strip_silent_hint("keep\n" + shown) == "keep"


def test_freeze_button_shows_esc_in_every_language():
    for lang, m in MESSAGES.items():
        if "gui_pause_s" in m:
            assert m["gui_pause_s"].endswith("Esc"), lang
    assert t("gui_pause_s").endswith("Esc")
