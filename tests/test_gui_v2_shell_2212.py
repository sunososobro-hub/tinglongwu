"""#2212 PR 1: GUI v2 shell constants, rounded-rect helper and the sidebar nav."""
import re

from tinglongwu import i18n
from tinglongwu.gui import theme


def test_v2_palette_matches_owner_look():
    assert theme.V2 == {"bg": "#0a1020", "sidebar": "#0d1526", "card": "#111a2e", "card_hi": "#16233f",
                        "border": "#1d2a47", "text": "#e8eefc", "muted": "#8fa0c4", "accent": "#4aa3ff",
                        "primary": "#2f7fe6"}
    assert all(re.fullmatch(r"#[0-9a-f]{6}", v) for v in theme.V2.values())


def test_round_rect_points_corners_and_cap():
    pts = theme.round_rect_points(0, 0, 100, 40, 10)
    assert len(pts) == 24 and pts[0:2] == (10, 0) and pts[-2:] == (0, 0)
    assert all(0 <= v <= 100 for v in pts)
    capped = theme.round_rect_points(0, 0, 100, 20, 50)  # radius cannot exceed half the short side
    assert capped[0] == 10 and capped[1] == 0
    assert theme.round_rect_points(0, 0, 10, 10, -3)[0] == 0


def test_v2_text_contrast_on_sidebar():
    def lum(h):
        c = [int(h[i:i + 2], 16) / 255 for i in (1, 3, 5)]
        c = [v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4 for v in c]
        return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]
    for fg in ("text", "muted"):
        hi, lo = sorted((lum(theme.V2[fg]), lum(theme.V2["sidebar"])), reverse=True)
        assert (hi + 0.05) / (lo + 0.05) >= 4.5


def test_sidebar_labels_exist_in_every_ui_language():
    for lang in ("en", "ru", "zh-TW", "ja"):
        for key in ("gui_menu_captions", "gui_menu_history", "gui_menu_settings", "gui_menu_about", "gui_side_tagline"):
            assert i18n.MESSAGES[lang][key].strip(), (lang, key)
    assert i18n.MESSAGES["zh-TW"]["gui_menu_captions"] == "字幕"
    assert i18n.MESSAGES["zh-TW"]["gui_menu_history"] == "歷史"


def test_brand_keeps_the_1020_name():
    assert theme.BRAND[0] == "聽攏有" and "聽龍" not in theme.BRAND
