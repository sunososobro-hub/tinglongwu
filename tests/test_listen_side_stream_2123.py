"""#2123: meeting mode draws --stream drafts on the listen side; the speak side's lines step around them."""
import io
import sys
import threading

import numpy as np
import pytest

from tinglongwu import cli
from tinglongwu.asr import Recognizer, Transcript
from tinglongwu.capture.base import SAMPLE_RATE
from tinglongwu.reverse import proto
from tinglongwu.sink import Result, TextSink
from tinglongwu.stream import DraftConsole, DraftRenderer, GuardedStream
from tinglongwu.translate import Translation, Translator

ERASE = "\r\x1b[J"


class Tty(io.StringIO):
    def isatty(self):
        return True


class FakeASR(Recognizer):
    lang = "ru"

    def partial(self, audio):
        return Transcript("привет как дела", "ru")

    def transcribe(self, audio):
        return Transcript("привет как дела.", "ru")


class FakeMT(Translator):
    def translate(self, text, src, tgt):
        return Translation(None, "你好")

    def draft(self, text, src, tgt):
        return Translation(None, "草稿你好")


class Seg:
    live = (0, (0.3 * np.ones(SAMPLE_RATE)).astype(np.float32))


def test_listen_side_accepts_stream_and_still_rejects_terminal_redraw_options():
    side = proto.ListenSide(["--lang", "ru", "--stream"], run=lambda a, stop, **k: None)
    assert side.args.stream
    with pytest.raises(ValueError, match="--gui is not available"):
        proto.ListenSide(["--lang", "ru", "--gui"])


def test_meeting_stream_flag_no_longer_exits(monkeypatch, capsys):
    made = []
    real = proto.ListenSide

    def side(argv, **k):
        made.append(real(argv, run=lambda a, stop, **kw: None, **k))
        raise RuntimeError("built")  # the flag passed ListenSide; stop before devices / models

    monkeypatch.setattr(proto, "ListenSide", side)
    with pytest.raises(RuntimeError, match="built"):
        proto._main(["--mic", "--listen", "--lang", "ru", "--stream"], [])
    assert made and made[0].args.stream
    assert "not available" not in capsys.readouterr().err


def test_listen_drafts_drawn_then_wiped_by_final_and_speak_lines_step_around(monkeypatch):
    tty = Tty()
    monkeypatch.setattr(sys, "stdout", tty)
    step, done, log = threading.Event(), threading.Event(), {}

    def fake_run(a, stop, sink=None, **k):  # what run_session does with --stream, minus the models
        eng = cli.make_draft(FakeASR(), FakeMT(), Seg(), "zh", show_src=a.stream_src)
        log["eng"] = eng
        assert eng.tick() and eng.translate_pending()  # draft on screen
        step.set()
        done.wait(5)
        eng.final_written(0)
        TextSink(sys.stdout).write(Result("ru", "привет как дела.", None, "你好", "zh"))

    side = proto.ListenSide(["--lang", "ru", "--stream"], run=fake_run)
    side.saver = None
    side.bar_q = None
    side.start()
    assert isinstance(sys.stdout, GuardedStream) and isinstance(sys.stderr, GuardedStream)
    assert step.wait(5)
    eng = log["eng"]
    assert eng.renderer.stream is tty and eng.renderer.rows == 1
    first = tty.getvalue()
    assert "草稿你好" in first
    print("▶ Me 我說的話", flush=True)  # the speak side's final line, from another thread
    after = tty.getvalue()[len(first):]
    assert after.startswith(ERASE), "the draft must step aside before a ▶ line"
    assert after.index("▶ Me 我說的話\n") < after.rindex("草稿你好"), "the draft comes back below the ▶ line"
    assert eng.renderer.rows == 1
    done.set()
    side.thread.join(5)
    tail = tty.getvalue()[len(first) + len(after):]
    assert tail.startswith(ERASE) and "你好" in tail and "草稿" not in tail  # final line replaced the draft
    assert eng.renderer.rows == 0
    side.close()
    assert sys.stdout is tty and not isinstance(sys.stderr, GuardedStream)


def test_open_line_holds_drafts_until_its_newline():
    tty = Tty()
    con_out = DraftConsole(tty)
    g = GuardedStream(tty, con_out)
    r = DraftRenderer(g, columns=lambda: 80)
    assert r.stream is tty and con_out.renderer is r
    r.draw("RU", "", "", "ZH", "一", show_src=False)
    g.write("send? [y/n] ")  # a prompt leaves the cursor mid-line
    mark = len(tty.getvalue())
    r.draw("RU", "", "", "ZH", "二", show_src=False)
    assert tty.getvalue()[mark:] == "", "no draft drawn into an open line"
    g.write("y\n")
    assert tty.getvalue()[mark:].endswith("y\n" + "\x1b[2m→ [ZH] 二\x1b[0m")


def test_without_stream_nothing_is_guarded():
    out, err = sys.stdout, sys.stderr
    side = proto.ListenSide(["--lang", "ru"], run=lambda a, stop, **k: None).start()
    assert sys.stdout is out and sys.stderr is err
    side.close()
