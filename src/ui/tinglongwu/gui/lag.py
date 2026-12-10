"""#2273: the live lag dot. ASR backlog seconds (`on_backlog`, #1259) -> green / yellow / red, plus a one-line hint
after RED_HINT_S seconds of unbroken red. Pure state machine with an injectable clock; the GUI only draws it."""
import time

YELLOW_AT, RED_AT = 2, 5  # backlog seconds: 0-1 green, 2-4 yellow, >= 5 red
RED_HINT_S = 30.0  # red this long in a row -> suggest a faster recognizer (the app never switches by itself)
DOT_TOKEN = {"green": "ok", "yellow": "warn", "red": "err"}  # GUI palette keys (theme.PAL)


def lag_state(backlog_s) -> str:
    n = backlog_s or 0
    return "red" if n >= RED_AT else "yellow" if n >= YELLOW_AT else "green"


class LagIndicator:
    def __init__(self, clock=time.monotonic):
        self._clock = clock
        self.state = "green"
        self._red_since = None

    def update(self, backlog_s) -> str:
        """Feed one backlog reading; returns the dot state."""
        self.state = lag_state(backlog_s)
        if self.state == "red":
            if self._red_since is None:
                self._red_since = self._clock()
        else:
            self._red_since = None
        return self.state

    def hint_due(self) -> bool:
        """True while red has lasted >= RED_HINT_S; clears as soon as the dot leaves red."""
        return self._red_since is not None and self._clock() - self._red_since >= RED_HINT_S

    def reset(self):
        self.state, self._red_since = "green", None
