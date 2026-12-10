"""#2273: lag dot state machine (fake clock) and the strings."""
import pytest

from tinglongwu.gui.lag import LagIndicator, lag_state, DOT_TOKEN, RED_HINT_S
from tinglongwu.gui.theme import PAL
from tinglongwu.i18n import MESSAGES


@pytest.mark.parametrize("n,state", [(0, "green"), (1, "green"), (2, "yellow"), (4, "yellow"), (5, "red"), (30, "red"), (None, "green")])
def test_mapping(n, state):
    assert lag_state(n) == state


def test_hint_after_30s_red_and_clears():
    now = [100.0]
    lag = LagIndicator(clock=lambda: now[0])
    assert lag.update(6) == "red" and not lag.hint_due()
    now[0] += RED_HINT_S - 1
    assert lag.update(7) == "red" and not lag.hint_due()  # still red keeps the original start
    now[0] += 1
    assert lag.hint_due()
    assert lag.update(3) == "yellow" and not lag.hint_due()  # leaving red clears it
    now[0] += 100
    assert not lag.hint_due()
    lag.update(5)  # red again starts a fresh 30 s
    assert not lag.hint_due()


def test_reset_and_tokens():
    now = [0.0]
    lag = LagIndicator(clock=lambda: now[0])
    lag.update(9)
    now[0] = 99
    lag.reset()
    assert lag.state == "green" and not lag.hint_due()
    for mode in PAL.values():
        assert all(k in mode for k in DOT_TOKEN.values())


def test_strings_in_every_language():
    for lang, m in MESSAGES.items():
        assert m["gui_lag_hint"] and m["gui_lag_label"], lang
