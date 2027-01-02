"""#2411: name speakers from the terminal. One reader owns stdin: a line starting with "/" is a command, every other
line goes to whoever calls readline() (meeting mode's confirm prompt, reverse/confirm.py).

Only used with --speakers when stdin is a terminal; otherwise nothing here reads stdin."""
from __future__ import annotations

import queue
import sys
import threading

from .sink import TextSink
from .speakers import LABEL_PREFIX, UNKNOWN, SpeakerBook, split_guess

USAGE = (f"tlwu: to name speakers type  /name N NAME  ({LABEL_PREFIX}N)  or  /last NAME  (who spoke last), "
         "then Enter")
PREFIXES = ("/", "／")  # a Chinese IME types the full-width slash
_owner: StdinRouter | None = None


def stdin_is_terminal(stream=None) -> bool:
    stream = sys.stdin if stream is None else stream
    try:
        return bool(stream.isatty())
    except (AttributeError, OSError, ValueError):  # no stdin (pythonw) or closed
        return False


def _read_stdin() -> str:
    """One line, "" at end of input. Reads below the buffered layer: a daemon thread left blocked here at exit holds
    no lock."""
    raw = getattr(sys.stdin.buffer, "raw", sys.stdin.buffer)
    return (raw.readline() or b"").decode(sys.stdin.encoding or "utf-8", "replace")


class StdinRouter:
    def __init__(self, read=None, out=None):
        self.read = read or _read_stdin
        self.out = out or (lambda m: print(m, file=sys.stderr, flush=True))
        self.on_command = None  # (line) -> reply text
        self._lines: queue.Queue = queue.Queue()  # answers; None = end of input
        self._thread: threading.Thread | None = None

    def start(self) -> StdinRouter:
        if self._thread is None:
            self._thread = threading.Thread(target=self._run, name="tlwu-stdin", daemon=True)
            self._thread.start()
        return self

    def _run(self) -> None:
        try:
            while line := self.read():
                line = line.rstrip("\r\n")
                if line.lstrip().startswith(PREFIXES):  # never an answer: it cannot send a spoken line
                    self._command(line.strip())
                else:
                    self._lines.put(line)
        except (OSError, ValueError) as e:
            self.out(f"tlwu: keyboard input stopped: {e}")
        finally:
            self._lines.put(None)

    def _command(self, line: str) -> None:
        if self.on_command is None:
            self.out("tlwu: speaker names are not ready yet")
            return
        try:
            self.out(self.on_command(line))
        except Exception as e:  # noqa: BLE001 - a command must never end the only stdin reader
            self.out(f"tlwu: speaker name not applied: {e}")

    def readline(self) -> str:
        """The next line that is not a command; EOFError once input has ended."""
        while True:
            try:
                line = self._lines.get(timeout=0.25)  # timeout: Ctrl+C-able on Windows
            except queue.Empty:
                continue
            if line is None:
                self._lines.put(None)
                raise EOFError
            return line

    def flush(self) -> None:
        """#248: drop the lines entered ahead of a prompt. A line still being typed stays in the terminal: flushing it
        would cut a command in two, and its tail ("...y") could answer the prompt."""
        while True:
            try:
                if self._lines.get_nowait() is None:
                    self._lines.put(None)
                    return
            except queue.Empty:
                return


def owner() -> StdinRouter | None:
    """The router that reads stdin in this process, if any: other code must then not read stdin itself."""
    return _owner


def claim_stdin(read=None, out=None) -> StdinRouter:
    global _owner
    if _owner is None:
        _owner = StdinRouter(read, out).start()
    return _owner


def claim_for(args) -> StdinRouter | None:
    """Claim stdin when a session with `args` takes name commands. Meeting mode calls this before its listen thread
    starts, so the confirm prompt never opens a second reader."""
    if not getattr(args, "speakers", False) or getattr(args, "transcript_only", False):
        return None
    return _owner or (claim_stdin() if stdin_is_terminal() else None)


class SpeakerNamer:
    """The console sink's `names`: /name and /last change it, the next line shows the result."""

    def __init__(self, merges=None, save=None):
        self.book = SpeakerBook()
        self.merges = merges  # () -> [(retired label, kept label)] (SpeakerClusterer.merge_edges)
        self.save = save  # JsonlSaveSink.write_fix
        self.seen: set[str] = set()
        self.last: str | None = None  # label of the newest line on screen
        self._lock = threading.Lock()  # sink threads vs the stdin thread

    def _sync(self) -> None:
        for old, kept in self.merges() if self.merges else ():  # #1256: a name follows a merged speaker
            self.book.merge(old, kept)

    def shown(self, label: str | None) -> None:
        with self._lock:
            self.last = None if label == UNKNOWN else label
            if self.last:
                self.seen.add(self.last)

    def display(self, label: str | None) -> str | None:
        with self._lock:
            self._sync()
            return self.book.display(label)

    def command(self, line: str) -> str:
        words = line[1:].split()
        cmd = words[0].lower() if words else ""
        with self._lock:
            if cmd == "name" and len(words) >= 3 and words[1].isdecimal():
                label = f"{LABEL_PREFIX}{int(words[1])}"
                if label not in self.seen:
                    return f"tlwu: no {label} yet"
                name = " ".join(words[2:])
            elif cmd == "last" and len(words) >= 2:
                label = self.last
                if label is None:
                    return "tlwu: the last line has no speaker label; use  /name N NAME"
                name = " ".join(words[1:])
            else:
                return USAGE
            self._sync()
            label = split_guess(self.book.resolve(label))[0]  # #2409: "/last" after a "N?" line names N
            self.book.rename(label, name)
            if self.save is not None:  # the same "fix" line as a GUI rename (#2212)
                self.save({"rename": label, "name": name})
        return f"tlwu: {label} is now {name}"


def attach_speaker_names(args, sink, console, labeler) -> SpeakerNamer | None:
    """Listen session with --speakers: `console` (the TextSink inside `sink`) shows the names and typed commands set
    them. None, and no change, when the labels are not on screen or stdin is not a terminal."""
    router = claim_for(args) if isinstance(console, TextSink) else None
    if router is None:
        return None
    save, s = None, sink
    while s is not None and save is None:
        save, s = getattr(s, "write_fix", None), getattr(s, "inner", None)
    clusterer = getattr(labeler, "clusterer", None)
    namer = SpeakerNamer(getattr(clusterer, "merge_edges", None), save)
    console.names = namer
    router.on_command = namer.command
    router.out(USAGE)
    return namer
