"""#2411: name speakers from the terminal (/name, /last) in listen and meeting mode, with a fake stdin."""
from __future__ import annotations

import json
import queue
import sys
import threading
import time
from types import SimpleNamespace

import numpy as np
import pytest

import tinglongwu.asr as asr
import tinglongwu.cli as cli
import tinglongwu.console_input as ci
import tinglongwu.device as device
import tinglongwu.pipeline as pipeline
import tinglongwu.speaker_embed as speaker_embed
from tinglongwu.reverse.confirm import ConfirmSession, Utterance
from tinglongwu.reverse.listen_side import ListenSide
from tinglongwu.sink import Result, TextSink

S1, S2, S3 = "說話者1", "說話者2", "說話者3"


class FakeStdin:
    encoding = "utf-8"

    def __init__(self, tty=True):
        self.q: queue.Queue = queue.Queue()
        self.tty = tty
        self.buffer = self

    def isatty(self):
        return self.tty

    def fileno(self):
        raise OSError("fake")

    def readline(self):
        return self.q.get()

    def type(self, line):
        self.q.put((line + "\n").encode("utf-8"))


@pytest.fixture
def stdin(monkeypatch):
    fake = FakeStdin()
    monkeypatch.setattr(sys, "stdin", fake)
    monkeypatch.setattr(ci, "_owner", None)
    yield fake
    fake.q.put(b"")  # end the reader thread


def wait(cond):
    end = time.monotonic() + 5
    while not cond():
        assert time.monotonic() < end, "timed out"
        time.sleep(0.01)


def line(text, who):
    return Result("en", text, None, "譯" + text, speaker=who)


def listen(monkeypatch, tmp_path, argv, script, edges=()):
    """run_session with the models and capture faked; script(sink) plays the pipeline."""
    monkeypatch.setattr(device, "cuda_device_count", lambda: 0)
    monkeypatch.setattr(device, "driver_version", lambda: None)
    monkeypatch.setattr(asr, "FasterWhisperRecognizer", lambda *a, **k: SimpleNamespace(device="cpu"))
    monkeypatch.setattr(cli, "make_translator", lambda *a, **k: SimpleNamespace(preload=lambda *x: None))
    monkeypatch.setattr(cli, "select_backend", lambda *a, **k: object())
    monkeypatch.setattr(cli, "listen_segmenter", lambda a: object())
    labeler = SimpleNamespace(clusterer=SimpleNamespace(merge_edges=lambda: list(edges)))
    monkeypatch.setattr(speaker_embed, "make_labeler", lambda mdir: labeler)
    monkeypatch.setattr(pipeline, "run", lambda *args, **kw: script(args[4]))
    a = cli.parse_args(["--models-dir", str(tmp_path), "--model", "small", "--lang", "en", "--no-adapt",
                        "--device", "cpu", *argv])
    cli.run_session(a)


def test_listen_names_a_label_and_the_last_speaker(monkeypatch, tmp_path, stdin, capsys):
    path = tmp_path / "t.jsonl"
    err: list[str] = []

    def script(sink):
        def typed(text, reply):
            stdin.type(text)
            wait(lambda: reply in "".join(err) + err_now())

        def err_now():
            got = capsys.readouterr()
            err.append(got.err)
            out.append(got.out)
            return "".join(err)

        out: list[str] = []
        sink.write(line("one", S1))
        sink.write(line("two", S2))
        typed("/name 1 Alice Chen", "說話者1 is now Alice Chen")
        sink.write(line("three", S1))  # the next line shows the name
        typed("／last Bob", "說話者1 is now Bob")  # full-width slash (Chinese IME)
        sink.write(line("four", S2))
        typed("/last Carol", "說話者2 is now Carol")
        typed("/name 9 Nobody", "no 說話者9 yet")
        typed("/nmae 1 typo", "/last NAME")
        sink.write(line("five", S1))
        sink.write(line("six", S2))
        err_now()
        text = "".join(out)
        assert "◀ Alice Chen" in text.split("three")[0].split("two")[-1]
        assert "◀ Bob" in text and "◀ Carol" in text

    listen(monkeypatch, tmp_path, ["--speakers", "--save", str(path)], script)
    rows = [json.loads(x) for x in path.read_text("utf-8").splitlines()]
    assert [r["fix"] for r in rows if "fix" in r] == [
        {"rename": S1, "name": "Alice Chen"}, {"rename": S1, "name": "Bob"}, {"rename": S2, "name": "Carol"}]
    assert rows[0]["speaker"] == S1  # lines keep the auto label; names are only in the fix lines


def test_name_follows_a_merged_speaker(stdin):
    edges: list = []
    sink = TextSink(stream=SimpleNamespace(write=lambda s: None, flush=lambda: None))
    args = SimpleNamespace(speakers=True, transcript_only=False)
    labeler = SimpleNamespace(clusterer=SimpleNamespace(merge_edges=lambda: list(edges)))
    namer = ci.attach_speaker_names(args, sink, sink, labeler)
    sink.write(line("one", S3))
    assert namer.command("/name 3 Dana") == "tlwu: 說話者3 is now Dana"
    edges.append((S3, S1))
    assert namer.display(S1) == "Dana"


@pytest.mark.parametrize("argv, tty", [(["--speakers"], False), ([], True)])
def test_no_change_without_a_terminal_or_speakers(monkeypatch, tmp_path, stdin, capsys, argv, tty):
    stdin.tty = tty
    seen = []
    listen(monkeypatch, tmp_path, argv, lambda sink: seen.append(sink.names))
    assert seen == [None] and ci.owner() is None and "/last" not in capsys.readouterr().err
    got: list = []
    sess = ConfirmSession(lambda ru: None, lambda a, sr: None, out=got.append)
    assert sess.flush.__module__ == "tinglongwu.reverse.confirm"  # its own reader, as before


def test_help_names_both_commands(capsys):
    with pytest.raises(SystemExit):
        cli.parse_args(["--help"])
    text = " ".join(capsys.readouterr().out.split())
    assert "/name N NAME" in text and "/last NAME" in text


class Meeting:
    """The listen side in its thread (as `--listen "--speakers"`) and a confirm session waiting on the speak side."""

    def __init__(self, stdin, **kw):
        self.stdin, self.out, self.sent, self.named = stdin, [], [], []
        ready = threading.Event()
        self.sink = TextSink(stream=SimpleNamespace(write=self.out.append, flush=lambda: None))

        def run(args, stop=None, **_):
            namer = ci.attach_speaker_names(args, self.sink, self.sink, object())
            namer.save = self.named.append
            ready.set()

        parse = lambda argv: SimpleNamespace(speakers=True, transcript_only=False, save=None, stream=False)  # noqa: E731
        ListenSide(["--speakers"], run=run, parse=parse).start()
        assert ci.owner() is not None  # claimed before the speak side could open its own reader
        assert ready.wait(5)
        self.sess = ConfirmSession(lambda ru: (np.ones(4, dtype=np.float32), 16000),
                                   lambda a, sr: self.sent.append(1), out=self.out.append, require_back=False, **kw)

    def prompt(self):
        """Submit one spoken line and wait for its prompt."""
        self.u = Utterance(1, "好", "ok", "ok")
        self.sess.submit(self.u)
        self.sess.finish()
        self.thread = threading.Thread(target=self.sess.run, daemon=True)
        self.thread.start()
        wait(lambda: any("[Enter]" in x or "sending in" in x for x in self.out))

    def command(self):
        self.sink.write(line("hello", S2))  # subtitles keep coming while the prompt waits
        self.stdin.type("/name 2 Lucy")
        wait(lambda: self.named)
        time.sleep(0.1)
        assert self.thread.is_alive() and not self.sent and self.u.decision == ""
        self.sink.write(line("again", S2))
        assert "◀ Lucy" in "".join(self.out)

    def answer(self, key):
        self.stdin.type(key)
        self.thread.join(5)
        assert not self.thread.is_alive()
        return len(self.sent)


@pytest.mark.parametrize("kw, key, sends", [
    ({}, "y", 1), ({}, "", 0), ({"enter_sends": True}, "", 1), ({"enter_sends": True}, "n", 0),
    ({"mode": "countdown", "countdown_s": 60.0}, "x", 0)])
def test_meeting_command_never_answers_the_prompt(stdin, kw, key, sends):
    m = Meeting(stdin, **kw)
    m.prompt()
    m.command()
    assert m.named == [{"rename": S2, "name": "Lucy"}]
    assert m.answer(key) == sends  # the next ordinary line is still the answer


def test_meeting_lines_entered_ahead_of_a_prompt_are_dropped(stdin):
    m = Meeting(stdin)
    stdin.type("y")  # entered while nothing was waiting: #248, it must not send the next line
    wait(lambda: not ci.owner()._lines.empty())
    m.prompt()
    time.sleep(0.1)
    assert m.thread.is_alive() and not m.sent
    assert m.answer("") == 0


def test_meeting_end_of_input_discards(stdin):
    m = Meeting(stdin)
    m.prompt()
    stdin.q.put(b"")
    m.thread.join(5)
    assert not m.thread.is_alive() and not m.sent and m.u.decision == "discarded"
