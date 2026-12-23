"""Streaming drafts (Google-Live-Caption style): while a VAD segment is still running, re-transcribe the
growing buffer about once a second and show a dim DRAFT (source + quick translation) that the final line
replaces. Concept: LocalAgreement from the whisper_streaming paper (a prefix is confirmed once two
consecutive hypotheses agree); no code taken from that project."""
from __future__ import annotations

import contextlib
import os
import shutil
import sys
import threading
import time
import unicodedata

import numpy as np

from .capture.base import SAMPLE_RATE, AudioSource
from . import fmt  # noqa: F401  (registers the label_me/label_them strings)
from .hallucination import SILENCE_RMS, is_hallucination
from .i18n import t
from .langfollow import script_lang
from .translate import translate_checked

DRAFT_INTERVAL = 0.6  # min seconds between partial passes (ASR and MT alternate on one thread)
# #2126: at shutdown, wait this long for the draft thread to finish the pass it is in (one partial ASR or one draft MT
# call; the loop checks `stop` between them). An upper bound only: the join returns as soon as the thread ends.
DRAFT_JOIN_S = 15.0
TRANSLATE_MIN_CHARS = 8  # re-translate when the partial grew by >= this many chars ...
TRANSLATE_MIN_GAP = 1.0  # ... or when >= this many seconds passed since the last draft translation
DIM, RESET = "\x1b[2m", "\x1b[0m"
CLEAR_DOWN = "\x1b[J"
ELLIPSIS = "..."
CJK_LANGS = {"zh", "ja", "ko"}
MASK_K = 2  # #273 mask-k: the last k not-yet-confirmed source tokens are left out of the draft translation


def mask_tail(conf: str, tail: str, cjk: bool, k: int = MASK_K) -> str:
    """Source text for a draft translation: the confirmed prefix plus the unconfirmed tail without its last k
    tokens (they change most between partials and make the translation flicker). Nothing confirmed and the whole
    tail masked: the full text, so the first draft is not delayed."""
    toks = tokens(tail, cjk)
    kept = toks[:max(0, len(toks) - k)]
    if not conf and not kept:
        kept = toks
    return join_tokens([x for x in (conf, join_tokens(kept, cjk)) if x], cjk)


def _agreed_prefix(a: str, b: str, cjk: bool) -> str:
    """Longest common prefix of two draft answers, cut back to a whole word (non-CJK) and without trailing
    punctuation / spaces (a partial's answer often ends in a full stop the longer sentence does not have there)."""
    n = 0
    for x, y in zip(a, b):
        if x != y:
            break
        n += 1
    out = a[:n]
    if not cjk and out[-1:].isalnum() and any(x[n:n + 1].isalnum() for x in (a, b)):
        out = out[:max(out.rfind(" "), 0)]  # a word was cut in the middle: drop it
    return _strip_tail(out)


CLAUSE_MARKS = "，、；：,;:"  # #2127 policy "clause": a forced prefix ends only after one of these


def _strip_tail(s: str) -> str:
    while s and (s[-1].isspace() or unicodedata.category(s[-1]).startswith("P")):
        s = s[:-1]
    return s


def _roll_back(s: str, n: int, cjk: bool) -> str:
    """`s` without trailing punctuation / spaces, then without its last `n` characters (CJK target) or words."""
    s = _strip_tail(s)
    if n > 0:
        s = s[:-n] if cjk else " ".join(s.split(" ")[:-n])
    return _strip_tail(s)


def _to_clause(s: str) -> str:
    """`s` cut back to just after its last clause mark (comma, semicolon, colon); "" when it has none."""
    i = max(s.rfind(c) for c in CLAUSE_MARKS)
    return s[:i + 1] if i >= 0 else ""


INC_POLICIES = ("agree", "clause", "prev")


class IncrementalDraft:
    """#2127 incremental draft MT (default off: --draft-incremental or TLWU_DRAFT_INCREMENTAL=1). Wait-k style on
    the committed source prefix: while the committed source only grows, a target prefix is forced as the start of
    the next answer, so the engine only generates the new tail. When the committed source changed (not an
    extension) or nothing is committed, the next draft is a full translation.
    Policies (TLWU_DRAFT_INC_POLICY, #2127 r2, picked by scripts/bench/draft_inc_bench.py data):
      agree  - the target prefix two consecutive drafts agree on (from the 3rd committed draft on);
      clause - the common prefix of the last two drafts cut back to its last clause mark (fewer locked-in guesses);
      prev   - the previous draft minus its last `rollback` characters / words (from the 2nd committed draft on).
    `rollback` also trims the agree prefix (not clause)."""

    def __init__(self, policy: str = "agree", rollback: int = 0):
        if policy not in INC_POLICIES:
            raise ValueError(f"draft-incremental policy {policy!r}: one of {', '.join(INC_POLICIES)}")
        self.policy, self.rollback = policy, max(0, int(rollback))
        self.reset()

    def reset(self) -> None:
        self.src = ""  # committed source the last draft was made with
        self.raw = ""  # that draft's raw answer
        self.prefix = ""  # raw target prefix forced into the next draft

    def prefix_for(self, committed: str) -> str:
        if not committed or (self.src and not committed.startswith(self.src)):
            self.reset()  # committed source changed: full translation
            return ""
        return self.prefix

    def _candidate(self, raw: str, cjk_tgt: bool) -> str | None:
        if self.policy == "prev":
            return _roll_back(raw, self.rollback, cjk_tgt)
        if not self.raw:
            return None  # agreement needs two drafts
        if self.policy == "clause":  # on the raw common prefix: a clause mark at its end counts
            return _to_clause(os.path.commonprefix([self.raw, raw]))
        return _roll_back(_agreed_prefix(self.raw, raw, cjk_tgt), self.rollback, cjk_tgt)

    def done(self, committed: str, raw: str | None, cjk_tgt: bool) -> None:
        if raw is None or not committed:
            self.reset()  # engine cannot continue a prefix, or nothing committed: stay on full translations
            return
        cand = self._candidate(raw, cjk_tgt)
        if cand is not None:
            self.prefix = cand if len(cand) >= len(self.prefix) or not raw.startswith(self.prefix) else self.prefix
        self.src, self.raw = committed, raw


def incremental_default() -> bool:
    return os.environ.get("TLWU_DRAFT_INCREMENTAL", "").strip().lower() in ("1", "true", "yes", "on")


def incremental_from_env() -> IncrementalDraft:
    """TLWU_DRAFT_INC_POLICY = agree (default) | clause | prev, optionally `:<rollback>` (e.g. prev:2); a bad
    value falls back to agree."""
    spec = os.environ.get("TLWU_DRAFT_INC_POLICY", "").strip().lower() or "agree"
    policy, _, n = spec.partition(":")
    try:
        return IncrementalDraft(policy, int(n or 0))
    except ValueError:
        return IncrementalDraft()


def enable_vt() -> bool:
    """Turn on ANSI escape processing in the Windows console (no-op elsewhere)."""
    if sys.platform != "win32":
        return True
    try:
        import ctypes

        k = ctypes.windll.kernel32
        h = k.GetStdHandle(-11)
        mode = ctypes.c_uint32()
        if not k.GetConsoleMode(h, ctypes.byref(mode)):
            if sys.stdout is not None and sys.__stdout__ is not None:  # pythonw: no console; os.system would spawn one
                os.system("")  # fallback trick: makes conhost enable VT
            return True
        return bool(k.SetConsoleMode(h, mode.value | 0x0004))  # ENABLE_VIRTUAL_TERMINAL_PROCESSING
    except Exception:  # noqa: BLE001
        if sys.stdout is not None and sys.__stdout__ is not None:  # pythonw: no console; os.system would spawn one
            os.system("")
        return True


def is_cjk_text(text: str, lang: str | None = None) -> bool:
    if lang in CJK_LANGS:
        return True
    letters = [c for c in text if not c.isspace()]
    n = sum("぀" <= c <= "鿿" or "가" <= c <= "힯" for c in letters)
    return bool(letters) and n * 2 > len(letters)


def tokens(text: str, cjk: bool) -> list[str]:
    """Words, or single characters for CJK (no spaces). Whitespace is not significant."""
    return [c for c in text if not c.isspace()] if cjk else text.split()


def join_tokens(toks: list[str], cjk: bool) -> str:
    return "".join(toks) if cjk else " ".join(toks)


class LocalAgreement:
    """Confirmed prefix = longest common prefix of two consecutive hypotheses (grows monotonically unless
    a later hypothesis contradicts it, then it shrinks to what still agrees)."""

    def __init__(self):
        self.prev: list[str] = []
        self.confirmed: list[str] = []

    def update(self, text: str, cjk: bool = False) -> tuple[str, str]:
        """Feed a new hypothesis; returns (confirmed_text, unconfirmed_tail_text)."""
        cur = tokens(text, cjk)
        n = 0
        for a, b in zip(self.prev, cur):
            if a != b:
                break
            n += 1
        c = self.confirmed
        self.confirmed = cur[:max(n, len(c))] if cur[:len(c)] == c else cur[:n]
        self.prev = cur
        return join_tokens(self.confirmed, cjk), join_tokens(cur[len(self.confirmed):], cjk)


class AgreementCommit:
    """#2126 LocalAgreement-2 commit (spike, TLWU_LA_COMMIT=1): after the committed prefix, the words two consecutive
    partial decodes agree on are committed. The committed prefix never shrinks: a hypothesis that contradicts it
    commits nothing (and the next one is compared with that hypothesis)."""

    def __init__(self):
        self.prev: list[str] = []
        self.committed: list[str] = []

    def update(self, text: str, cjk: bool = False) -> str:
        """Feed the next partial hypothesis; returns the committed text."""
        cur, c = tokens(text, cjk), self.committed
        if self.prev[:len(c)] == c and cur[:len(c)] == c:
            n = len(c)
            for a, b in zip(self.prev[n:], cur[n:]):
                if a != b:
                    break
                n += 1
            self.committed = cur[:n]
        self.prev = cur
        return join_tokens(self.committed, cjk)


def la_commit_default() -> bool:
    return os.environ.get("TLWU_LA_COMMIT", "").strip().lower() in ("1", "true", "yes", "on")


def display_width(s: str) -> int:
    return sum(2 if unicodedata.east_asian_width(c) in "WF" else 1 for c in s)


def fit_tail(s: str, width: int) -> tuple[str, int]:
    """Keep the end of s that fits in `width` columns. Returns (text, chars_cut_from_front)."""
    if display_width(s) <= width:
        return s, 0
    kept, w = [], len(ELLIPSIS)
    for c in reversed(s):
        cw = display_width(c)
        if w + cw > width:
            break
        kept.append(c)
        w += cw
    return ELLIPSIS + "".join(reversed(kept)), len(s) - len(kept)


class DraftRenderer:
    """Overwrites a small block (source line + translation line) in place; final lines print normally.
    Lines are truncated to the terminal width so one draft line is exactly one row."""

    def __init__(self, stream=None, columns=None, enabled: bool = True):
        out = stream or sys.stdout
        con = getattr(out, "draft_console", None)  # #2123: stdout is guarded (meeting mode): draw on the real one
        self.stream = out if con is None else con.raw
        self.columns = columns or (lambda: shutil.get_terminal_size((100, 24)).columns)
        self.enabled = enabled
        self.rows = 0  # rows drawn; the cursor sits at the end of the last one
        self.lock = threading.RLock()
        self.lines: list[str] = []  # the rows on screen now
        self.parked: list[str] | None = None  # #2123: draft hidden by another writer; redrawn when its line ends
        self.line_open = False  # #2123: another writer left the cursor mid-line: drafts wait for its newline
        if con is not None:
            con.renderer = self

    def _erase(self) -> str:
        if not self.rows:
            return ""
        up = f"\x1b[{self.rows - 1}A" if self.rows > 1 else ""
        return f"{up}\r{CLEAR_DOWN}"

    def clear(self) -> None:
        with self.lock:
            self.parked = None
            if self.enabled and self.rows:
                self.stream.write(self._erase())
                self.stream.flush()
                self.rows = 0

    def draw(self, src_tag: str, confirmed: str, tail: str, tgt_tag: str = "", translation: str = "",
             show_src: bool = True) -> None:
        if not self.enabled:
            return
        width = max(20, self.columns() - 1)
        label = t("label_them")  # same ◀ Them / → labels as the final lines (fmt.block); draft is the listen side
        head = f"{label} [{src_tag}] "
        tail_s = (" " + tail if confirmed and tail and " " in (confirmed + tail) else tail)
        full = confirmed + tail_s
        text, cut = fit_tail(full, width - display_width(head))
        pre = ELLIPSIS if cut else ""
        conf_vis = confirmed[cut:]
        tail_vis = tail_s[max(0, cut - len(confirmed)):]
        lines = [f"{head}{pre}{conf_vis}{DIM}{tail_vis}{RESET}"] if show_src else []
        if translation:
            tgt_head = f"→ [{tgt_tag}] "
            tr, _ = fit_tail(translation, width - display_width(tgt_head))
            lines.append(f"{DIM}{tgt_head}{tr}{RESET}")
        if not lines:
            return  # translation-only mode and nothing translated yet: show nothing
        with self.lock:
            if self.line_open:
                self.parked = lines
                return
            self.stream.write(self._erase() + "\n".join(lines))
            self.stream.flush()
            self.rows, self.lines = len(lines), lines

    def foreign_write(self, out, s: str) -> int:
        """#2123: another thread writes `s` to `out` (the same terminal): the draft block steps aside first, so the
        text never lands inside it and the next redraw never erases it; the draft comes back below once that
        writer's line is complete."""
        with self.lock:
            if not self.enabled:
                return out.write(s)
            if self.rows:
                self.stream.write(self._erase())
                self.stream.flush()
                self.parked, self.rows = self.lines, 0
            n = out.write(s)
            if s:
                self.line_open = not s.endswith("\n")
            if not self.line_open and self.parked:
                out.flush()
                lines, self.parked = self.parked, None
                self.stream.write("\n".join(lines))
                self.stream.flush()
                self.rows, self.lines = len(lines), lines
            return n


class DraftConsole:
    """#2123: the process's terminal while the meeting listen side draws drafts. raw = the real stdout; renderer =
    the DraftRenderer built on it (set by DraftRenderer itself, None until --stream starts drawing)."""

    def __init__(self, raw):
        self.raw = raw
        self.renderer: DraftRenderer | None = None


class GuardedStream:
    """#2123: sys.stdout / sys.stderr in meeting mode with listen drafts: every write by the speak side (▶ lines,
    prompts, stderr notes) goes through DraftRenderer.foreign_write. Everything else is the wrapped stream's."""

    def __init__(self, raw, console: DraftConsole):
        self._raw, self.draft_console = raw, console

    def write(self, s: str) -> int:
        r = self.draft_console.renderer
        return self._raw.write(s) if r is None else r.foreign_write(self._raw, s)

    def flush(self) -> None:
        self._raw.flush()

    def __getattr__(self, name):
        return getattr(self._raw, name)


def guard_console():
    """#2123: wrap sys.stdout and sys.stderr in GuardedStream (a DraftRenderer created afterwards draws on the real
    stdout and registers itself). Returns restore(), which puts the original streams back."""
    out, err = sys.stdout, sys.stderr
    if out is None:  # pythonw: no console, nothing to guard
        return lambda: None
    con = DraftConsole(out)
    g_out = sys.stdout = GuardedStream(out, con)
    g_err = None
    if err is not None:
        g_err = sys.stderr = GuardedStream(err, con)

    def restore() -> None:
        if sys.stdout is g_out:
            sys.stdout = out
        if g_err is not None and sys.stderr is g_err:
            sys.stderr = err

    return restore


class DraftEngine:
    """Core of --stream, thread-free so it is testable. One worker thread alternates tick() (Whisper partial
    of the live buffer) and translate_pending() (Hy-MT2/OPUS draft of the WHOLE current partial hypothesis), so
    neither starves the other and the Chinese appears right after each partial. The confirmed prefix
    (LocalAgreement) only drives the source line's bright/dim split; translation re-runs when the partial grew
    >= TRANSLATE_MIN_CHARS or >= TRANSLATE_MIN_GAP s passed. By default only the target-language line is shown."""

    def __init__(self, asr, translator, renderer: DraftRenderer, live, tgt: str,
                 interval: float = DRAFT_INTERVAL, clock=time.monotonic, show_src: bool = False,
                 min_chars: int = TRANSLATE_MIN_CHARS, min_gap: float = TRANSLATE_MIN_GAP, log=None,
                 mask_k: int = MASK_K, incremental: bool | None = None, la_commit: bool | None = None):
        self.asr, self.translator, self.renderer, self.live, self.tgt = asr, translator, renderer, live, tgt
        self.interval, self.clock, self.show_src = interval, clock, show_src
        self.min_chars, self.min_gap, self.log = min_chars, min_gap, log  # log(str) = --debug-latency sink
        # one lock per model (#2123): final ASR and final MT run in parallel as without --stream; a final only ever
        # waits for a draft pass of its own model, and drafts skip while that model is busy
        self.asr_lock = threading.Lock()
        self.mt_lock = threading.Lock()
        self.lock = self.asr_lock  # older name (ASR model)
        self.final_waiting = 0  # finals queued on the lock: drafts step aside so they cannot starve a final
        self._fw_lock = threading.Lock()
        # #2123 diagnosis (measures only, changes no timing): wall seconds each draft model pass ran, so a final can
        # tell waiting on the draft's lock apart from CPU contention with the other model's draft running meanwhile
        self.wall = time.monotonic
        self._busy_lock = threading.Lock()
        self._busy_acc = {"asr": 0.0, "mt": 0.0}
        self._busy_since: dict[str, float | None] = {"asr": None, "mt": None}
        self.last_final: dict[str, dict] = {}  # kind -> {"wait", "held", "other_draft"} of the newest final section
        self.agree = LocalAgreement()
        self.epoch: int | None = None
        self.shown: tuple | None = None
        self.translation = ""
        self.dropped = 0  # stale translation requests discarded
        self.starts: dict[int, float] = {}  # epoch -> estimated segment audio start (clock time)
        self.first_zh: list[float] = []  # seconds from segment audio start to first translated draft shown
        self.finals: list[float] = []  # seconds from segment audio start to final line printed
        self._first_done: set[int] = set()
        self._first_by_epoch: dict[int, float] = {}  # epoch -> its first-draft delay, until its final is written
        self.last_first_draft: float | None = None  # #511: first-draft delay of the line final_written() just wrote
        self._seen: tuple = (None, 0)
        self._next = 0.0
        self._slot: tuple | None = None  # newest request; a newer one replaces (drops) an older one
        self._slot_lock = threading.Lock()
        self._translated = ""  # hypothesis text last translated
        self._t_translated = -1e9
        self.mask_k = mask_k
        # #2127: forced-prefix drafts (flag, default off); finals are never affected
        self.inc = incremental_from_env() if (incremental_default() if incremental is None else incremental) else None
        # #2126: LocalAgreement-2 committed source per segment epoch, forced into its final ASR (flag, default off)
        self.commit = AgreementCommit() if (la_commit_default() if la_commit is None else la_commit) else None
        self.commits: dict[int, tuple[str, str]] = {}  # epoch -> (committed text, lang)
        # #2126 diagnosis: epoch -> partial hypotheses with text fed to the commit; last_partials = that count for the
        # epoch committed_for() was last asked about (a commit needs two agreeing partials of one segment)
        self.partials: dict[int, int] = {}
        self.last_partials = 0
        self._thread: threading.Thread | None = None
        # held() -> (text, lang): ASR text the sentence merger still holds (set by pipeline.run). The draft translates
        # it together with the live partial, so it stays on screen until the whole-sentence final replaces it (#273)
        self.held = None
        self.n_drafts = 0  # draft translations shown
        self.rewrites = 0  # ... of which changed characters already shown (not a pure extension): flicker

    def current_epoch(self) -> int | None:
        cur = self.live()
        return cur[0] if cur else None

    @contextlib.contextmanager
    def final_section(self, kind: str = "asr"):
        """Final ASR (`kind` "asr") or MT ("mt") path: wait for that model, and make drafts yield meanwhile. Final ASR
        and final MT hold different locks, so the ASR of the next segment never queues behind the MT of the last
        one (#2123: one shared lock made ru finals 15 % slower at p50 with --stream on CPU)."""
        with self._fw_lock:
            self.final_waiting += 1
        other = "asr" if kind == "mt" else "mt"
        try:
            t0 = self.wall()
            with (self.mt_lock if kind == "mt" else self.asr_lock):
                t1 = self.wall()
                b0 = self.draft_busy(other)
                try:
                    yield
                finally:
                    # #2123 diagnosis: wait = blocked on a draft pass of this model; other_draft = seconds the other
                    # model's draft ran while this final held its model (CPU contention, no lock involved)
                    self.last_final[kind] = {"wait": t1 - t0, "held": self.wall() - t1,
                                             "other_draft": self.draft_busy(other) - b0}
        finally:
            with self._fw_lock:
                self.final_waiting -= 1

    @contextlib.contextmanager
    def _draft_pass(self, kind: str):
        """#2123 diagnosis: count the wall time of one draft pass of model `kind` ("asr" / "mt")."""
        with self._busy_lock:
            self._busy_since[kind] = self.wall()
        try:
            yield
        finally:
            with self._busy_lock:
                since, self._busy_since[kind] = self._busy_since[kind], None
                if since is not None:
                    self._busy_acc[kind] += self.wall() - since

    def draft_busy(self, kind: str) -> float:
        """#2123 diagnosis: total wall seconds draft passes of model `kind` have run so far, including a running one."""
        with self._busy_lock:
            since = self._busy_since[kind]
            return self._busy_acc[kind] + (self.wall() - since if since is not None else 0.0)

    def can_translate(self, lang: str) -> bool:
        return self.translator is not None and lang != self.tgt

    def tick(self) -> bool:
        """One partial pass if due and there is new audio. True if a Whisper partial ran."""
        now = self.clock()
        if now < self._next or self.final_waiting:
            return False
        cur = self.live()
        if not cur or (cur[0], len(cur[1])) == self._seen:
            return False
        epoch, audio = cur
        rms = float(np.sqrt(np.mean(np.square(audio))))
        if rms < SILENCE_RMS:
            return False
        if not self.asr_lock.acquire(blocking=False):
            return False  # final ASR is busy: skip, never delay it
        try:
            self._next = now + self.interval
            self._seen = (epoch, len(audio))
            if epoch != self.epoch:
                self.epoch, self.agree, self.translation, self._translated, self.shown = epoch, LocalAgreement(), "", "", None
                self._t_translated = -1e9
                if getattr(self, "inc", None) is not None:
                    self.inc.reset()
                if getattr(self, "commit", None) is not None:
                    self.commit = AgreementCommit()
            self.starts.setdefault(epoch, now - len(audio) / SAMPLE_RATE)
            with self._draft_pass("asr"):
                t = self.asr.partial(np.asarray(audio))
        finally:
            self.asr_lock.release()
        if t is not None and is_hallucination(t.text, rms, t.no_speech):
            t = None  # stock subtitle-credit line on music/silence: never draft it
        if t is None or not t.text.strip() or self.current_epoch() != epoch:
            return True  # nothing heard, or the segment ended meanwhile (the final line owns the display)
        t.lang = script_lang(t.text, t.lang)  # kana labelled zh is Japanese (#86)
        cjk = is_cjk_text(t.text, t.lang)
        conf, tail = self.agree.update(t.text, cjk)
        if getattr(self, "commit", None) is not None:
            self.partials[epoch] = self.partials.get(epoch, 0) + 1
            done = self.commit.update(t.text, cjk)
            if done:
                self.commits[epoch] = (done, t.lang)
        text = self._with_held(mask_tail(conf, tail, cjk, self.mask_k), t.lang, cjk)
        if self.can_translate(t.lang) and text != self._translated and self._due(text):
            with self._slot_lock:
                if self._slot is not None:
                    self.dropped += 1
                committed = self._with_held(conf, t.lang, cjk) if conf else ""
                self._slot = (epoch, text, t.lang, committed)
        self._render((epoch, conf, tail, t.lang))
        return True

    def committed_for(self, epoch: int | None) -> tuple[str, str] | None:
        """#2126: (committed text, lang) of segment `epoch` for its final ASR, or None. Taken once; older epochs
        are dropped with it."""
        if epoch is None or getattr(self, "commit", None) is None:
            return None
        got = self.commits.pop(epoch, None)
        self.last_partials = self.partials.pop(epoch, 0)
        for d in (self.commits, self.partials):
            for e in [e for e in d if e < epoch]:
                del d[e]
        return got

    def _with_held(self, text: str, lang: str, cjk: bool) -> str:
        """Prefix the merger's held text (same language), minus the words the new segment repeats (VAD overlap)."""
        held = self.held() if self.held is not None else None
        if not held or not held[0] or held[1] != lang:
            return text
        from .merge import dedupe_overlap

        rest = dedupe_overlap(held[0].split()[-10:], text)
        return held[0] + ("" if cjk else " ") + rest if rest else held[0]

    def flicker_line(self) -> str:
        """--debug-latency summary: average rewrites of already-shown draft characters per draft (#273)."""
        n = self.n_drafts
        return f"draft rewrites {self.rewrites / n if n else 0:.2f} per draft ({n} drafts, mask-k {self.mask_k})"

    def _due(self, text: str) -> bool:
        if not self.translation:
            return True  # nothing shown yet: translate immediately
        grown = abs(len(text) - len(self._translated)) >= self.min_chars
        return grown or self.clock() - self._t_translated >= self.min_gap

    def _render(self, shown: tuple) -> None:
        epoch, conf, tail, lang = shown
        with self.renderer.lock:
            if self.current_epoch() != epoch:
                return
            self.shown = shown
            if self.translation and epoch not in self._first_done and epoch in self.starts:
                self._first_done.add(epoch)
                dt = self.clock() - self.starts[epoch]
                self.first_zh.append(dt)
                self._first_by_epoch[epoch] = dt
                self._log(f"first {self.tgt} draft epoch={epoch} {dt:.2f}s after segment audio start")
            self.renderer.draw(lang.upper(), conf, tail, self.tgt.upper(), self.translation,
                               show_src=self.show_src or not self.can_translate(lang))

    def _log(self, msg: str) -> None:
        if self.log:
            with self.renderer.lock:
                self.renderer.clear()  # the draft block must not share a row with the stderr line
                self.log("latency: " + msg)

    def translate_pending(self) -> bool:
        """Translate the newest queued hypothesis (one at a time). True if a request was taken."""
        if self.final_waiting:
            return False
        behind = getattr(self, "asr_behind", None)  # #1253: set by pipeline.run while MT yields to a lagging ASR
        if behind is not None and behind():
            return False  # the request stays queued; a newer hypothesis may replace it meanwhile
        with self._slot_lock:
            req, self._slot = self._slot, None
        if req is None:
            return False
        epoch, text, lang, *rest = req
        committed = rest[0] if rest else ""
        inc = getattr(self, "inc", None)
        if self.current_epoch() != epoch:
            self.dropped += 1
            return True
        if not self.mt_lock.acquire(blocking=False):
            with self._slot_lock:  # final MT is busy: put it back (unless a newer one arrived), try later
                if self._slot is None:
                    self._slot = req
            return False
        try:
            if self.current_epoch() != epoch:
                self.dropped += 1
                return True
            try:
                prefix = inc.prefix_for(committed) if inc is not None else ""
                with self._draft_pass("mt"):
                    tr = translate_checked(self.translator, text, lang, self.tgt, draft=True, prefix=prefix or None)
            except Exception:  # noqa: BLE001 - a failed draft must never break the pipeline
                return True
            if tr is None:
                return True  # untranslated Japanese left in the draft (#86): keep the previous draft line
            out = tr.text
        finally:
            self.mt_lock.release()
        if self.current_epoch() != epoch or epoch != self.epoch:
            self.dropped += 1
            return True
        if inc is not None:
            inc.done(committed, getattr(tr, "raw", None), self.tgt in CJK_LANGS)
        self.n_drafts += 1
        if self.translation and not out.startswith(self.translation):
            self.rewrites += 1
        self._translated, self.translation, self._t_translated = text, out, self.clock()
        if self.shown and self.shown[0] == epoch:
            self._render(self.shown)
        return True

    def final_written(self, epoch: int | None = None) -> None:
        """Call right before a final line is printed: wipe the draft block; log latency of segment `epoch`."""
        self.renderer.clear()
        self.shown = None
        if epoch is not None:
            t0 = None
            for e in sorted(self._first_by_epoch):
                if e <= epoch:
                    d = self._first_by_epoch.pop(e)
                    if self.last_first_draft is None:
                        self.last_first_draft = d  # earliest segment of a merged line
            for e in [e for e in self.starts if e <= epoch]:
                v = self.starts.pop(e)
                t0 = v if t0 is None else min(t0, v)
                self._first_done.discard(e)
            if t0 is not None:
                dt = self.clock() - t0
                self.finals.append(dt)
                self._log(f"final epoch={epoch} {dt:.2f}s after segment audio start")

    def start(self, stop: threading.Event) -> None:
        def loop():  # ASR partial then MT draft, alternating: no starvation either way
            while not stop.is_set():
                try:
                    a = self.tick()
                    b = False if stop.is_set() else self.translate_pending()
                    if not (a or b):
                        stop.wait(0.05)
                except Exception:  # noqa: BLE001
                    stop.wait(0.5)

        self._thread = threading.Thread(target=loop, daemon=True)
        self._thread.start()

    def join(self, timeout: float = DRAFT_JOIN_S) -> bool:
        """Wait for the draft thread after `stop` was set; True when it ended. #2126: a daemon thread still inside a
        CTranslate2 call when the interpreter exits is killed by Python's finalization with a forced unwind through
        C++ frames: "terminate called without an active exception", exit code 134, in about half the --stream replays
        on the 4-core runner (run 51400660287), so the A/B lost every pair."""
        t = self._thread
        if t is None or t is threading.current_thread():
            return True
        t.join(timeout)
        return not t.is_alive()


class PacedSource(AudioSource):
    """Wraps a file source and releases frames in real time (so --stream --file behaves like live audio)."""

    def __init__(self, inner: AudioSource, clock=time.monotonic, sleep=time.sleep):
        self.inner, self.clock, self.sleep = inner, clock, sleep

    def frames(self):
        t0, played = self.clock(), 0.0
        for f in self.inner.frames():
            played += len(f) / SAMPLE_RATE
            while (wait := t0 + played - self.clock()) > 0:
                self.sleep(min(wait, 0.25))  # short slices keep Ctrl+C responsive
            yield f

    def close(self) -> None:
        self.inner.close()
