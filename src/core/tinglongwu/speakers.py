"""Online speaker clustering (pure logic, no IO / model / network).

Feed one sentence embedding + its duration; get back a speaker label
("說話者1", "說話者2", ...) or "?" when it cannot be decided yet.
"""
from __future__ import annotations

import math
from collections.abc import Sequence

UNKNOWN = "?"
LABEL_PREFIX = "說話者"
# #1256 numbers, measured with the shipped CAM++ model on 240 VCTK-voice sentences from 12 speakers (PR for #1256):
# 1-2 s sentences sit at cosine p10 0.73 to their own speaker but up to 0.64 to another speaker; from 2 s on, own >= 0.83.
# Speaker centroids reach at most 0.633 to each other, so a merge threshold above that merges only clusters closer
# than any two real speakers.
# #1256 CI sweep (eval-diarization run 44338020129, CAM++ on 8 LibriSpeech test-clean readers, 100 sentences of 1-8 s):
# threshold/short/merge 0.60/0.50/0.70 -> 15 labels (1.88x), accuracy 93.00; 0.60/0.40/0.65 -> 9 labels (1.12x), 99.00;
# merge <= 0.50 -> 8 labels, 100.00 but below the 0.633 VCTK cross-speaker ceiling. 0.40/0.65 is the best setting
# that keeps merge above that ceiling.
SHORT_SECONDS = 2.0
SHORT_THRESHOLD = 0.4
MERGE_THRESHOLD = 0.65
# #2409: both off. 5.0 / 0.6 with late labelling give 1.03-1.25 labels per speaker on the #2408 sessions (1.83-3.87
# off) and 100% right-speaker lines on the eval-diarization clip (81% as first shown, target 85%), but mixed-label
# lines stay at or below today's only while a guessed "N?" line is not counted as a label (counted: 10-28% against
# 1-4% without quick turns), and a new voice gets no label until it says 5 s (eval-diarization run 53330627411).
# GUESS_FLOOR: a guess below this cosine was right a few % of the time, at or above it 56-81% (run 53300595146).
NEW_SECONDS = 0.0
FOLD_THRESHOLD = None
GUESS_FLOOR = 0.25
SOLID_LINES = 3
FOLD_AFTER = 5
MAX_PENDING = 60  # #2409 late labelling: guessed lines kept in memory to be checked again
GUESS_MARK = "?"  # #2409: "<label>?" = probably that speaker; the line joined no cluster


def split_guess(label: str | None) -> tuple[str | None, str]:
    """#2409: (the speaker label, "?" when it is only a guess else ""). UNKNOWN stays itself."""
    if label and label != UNKNOWN and label.endswith(GUESS_MARK):
        return label[:-len(GUESS_MARK)], GUESS_MARK
    return label, ""


def cosine(a: Sequence[float], b: Sequence[float]) -> float:
    """Cosine similarity; 0.0 if either vector has zero length/norm."""
    if len(a) != len(b):
        raise ValueError("embedding dimension mismatch")
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0.0 or nb == 0.0:
        return 0.0
    return sum(x * y for x, y in zip(a, b)) / (na * nb)


class SpeakerClusterer:
    """Online clustering by cosine similarity to running cluster centroids.

    threshold:    cosine >= threshold means "same speaker".
    min_seconds:  sentences shorter than this never create/update a cluster;
                  they reuse the previous speaker, or "?" if there is none.
    #1256 (one person split into many labels after short pauses):
    short_seconds / short_threshold: a sentence shorter than short_seconds has a noisy embedding, so it joins its
                  best cluster at the lower short_threshold instead of opening a new speaker.
    merge_threshold: after a cluster is updated, any other cluster whose centroid is at least this similar is merged
                  into the older one; later lines of either get the older label (merged maps old label -> kept one).
    #2409 (labels that stay on one line):
    new_seconds:  a line shorter than this that matches nobody opens no new speaker: it gets the nearest one marked
                  as a guess ("<label>?"), or "?" when even that one is below GUESS_FLOOR, and changes no cluster
                  (the first speaker of a session is still opened). 0 = off.
    fold_threshold / solid_lines / fold_after: a cluster with fewer than solid_lines lines that got no line for
                  fold_after lines is compared again and folded into the most similar cluster that has at least
                  solid_lines lines, if their cosine is >= fold_threshold. None = off.
    late labelling: a guessed or "?" line assigned with on_late is compared again after later lines; on_late(label)
                  is called when another cluster is now the nearest, i.e. with a better guess (it stays marked and
                  joins no cluster). Embeddings stay in memory, the newest MAX_PENDING lines only.
    """

    def __init__(self, threshold: float = 0.6, min_seconds: float = 1.0, short_seconds: float = SHORT_SECONDS,
                 short_threshold: float = SHORT_THRESHOLD, merge_threshold: float = MERGE_THRESHOLD,
                 new_seconds: float = NEW_SECONDS, fold_threshold: float | None = FOLD_THRESHOLD,
                 solid_lines: int = SOLID_LINES, fold_after: int = FOLD_AFTER):
        self.threshold = threshold
        self.min_seconds = min_seconds
        self.short_seconds = short_seconds
        self.short_threshold = min(short_threshold, threshold)
        self.merge_threshold = merge_threshold
        self.new_seconds = new_seconds
        self.fold_threshold = fold_threshold
        self.solid_lines = solid_lines
        self.fold_after = fold_after
        self._pending: list[list] = []  # [unit embedding, label shown, on_late callbacks], oldest first
        self._open: list | None = None  # the pending line whose answer shorter lines are repeating
        self._n: dict[int, int] = {}  # #2409: lines per live cluster
        self._seen: dict[int, int] = {}  # #2409: line counter when the cluster last got a line
        self._line = 0
        self._sums: list[list[float] | None] = []  # per-cluster sum of unit vectors; None = merged away
        self._into: dict[int, int] = {}  # merged cluster index -> the index it was merged into
        self.merged: dict[str, str] = {}  # #1256: merged label -> kept label (callers may alias past lines)
        self._edges: list[tuple[str, str]] = []  # #1256: (retired label, kept label) per merge, in merge order
        self._last: str = UNKNOWN
        import threading

        self._lock = threading.Lock()  # one clusterer is shared by successive labelers (live toggle)

    @property
    def count(self) -> int:
        """Distinct speakers now (clusters merged into another are not counted)."""
        return sum(1 for s in self._sums if s is not None)

    def assign(self, embedding: Sequence[float], seconds: float, on_late=None) -> str:
        with self._lock:
            label = self._assign(embedding, seconds, on_late)
            fired = self._relabel_pending()
        for callback, late in fired:  # outside the lock: a callback may call back in
            callback(late)
        return label

    def _relabel_pending(self) -> list[tuple]:
        fired: list[tuple] = []
        live = [(i, s) for i, s in enumerate(self._sums) if s is not None] if self._pending else []
        for line in self._pending:
            unit, shown, callbacks = line
            sim, i = max(((cosine(unit, s), i) for i, s in live), default=(-2.0, -1))
            if sim < GUESS_FLOOR:
                continue
            new = self._label(i) + GUESS_MARK
            if new != shown:
                line[1] = new
                if self._open is line:
                    self._last = new
                fired += [(callback, new) for callback in callbacks]
        return fired

    def kept(self, label: str | None) -> str | None:
        """#1256: the label a merged speaker now has (any thread; the GUI resolves past lines through it)."""
        label, mark = split_guess(label)
        with self._lock:
            return self.merged.get(label, label) + mark if label else label

    def merge_edges(self) -> list[tuple[str, str]]:
        """#1256: the merges in the order they happened, as (retired label, kept label) (any thread). Replaying them in
        order through SpeakerBook.merge keeps names along a chain (3 -> 2, then 2 -> 1)."""
        with self._lock:
            return list(self._edges)

    def merges(self) -> dict[str, str]:
        """#1256: a snapshot of merged label -> kept label (any thread)."""
        with self._lock:
            return dict(self.merged)

    def _label(self, i: int) -> str:
        return f"{LABEL_PREFIX}{i + 1}"

    def _assign(self, embedding: Sequence[float], seconds: float, on_late=None) -> str:
        norm = math.sqrt(sum(x * x for x in embedding)) if seconds >= self.min_seconds else 0.0
        if norm == 0.0:  # too short (or empty) to embed: repeat the last answer, and follow it when it changes
            if on_late is not None and self._open is not None and self._open in self._pending:
                self._open[2].append(on_late)
            return self._last
        unit = [x / norm for x in embedding]
        best, best_sim = -1, -2.0
        for i, s in enumerate(self._sums):
            if s is None:
                continue
            sim = cosine(unit, s)
            if sim > best_sim:
                best, best_sim = i, sim
        need = self.short_threshold if seconds < self.short_seconds else self.threshold
        self._line += 1
        guess = False
        if best >= 0 and best_sim >= need:
            self._sums[best] = [a + b for a, b in zip(self._sums[best], unit)]
            self._n[best] = self._n.get(best, 0) + 1
            best = self._merge_near(best)
        elif best >= 0 and seconds < self.new_seconds:
            guess = True  # #2409: too short to tell a new person from a noisy line of a known one
        else:
            self._sums.append(unit)
            best = len(self._sums) - 1
            self._n[best] = 1
        if not guess:
            self._seen[best] = self._line
        if self.fold_threshold is not None:
            self._fold_small(-1 if guess else best)
        while best in self._into:  # a fold may have moved the guessed cluster
            best = self._into[best]
        self._last = self._label(best) + (GUESS_MARK if guess else "")
        if guess and best_sim < GUESS_FLOOR:
            self._last = UNKNOWN
        self._open = None
        if guess and on_late is not None:
            self._open = [unit, self._last, [on_late]]
            self._pending = [*self._pending, self._open][-MAX_PENDING:]
        return self._last

    def _fold_small(self, current: int) -> None:
        """#2409: compare idle small clusters again and fold each into the most similar solid one."""
        live = [i for i, s in enumerate(self._sums) if s is not None]
        solid = [j for j in live if self._n.get(j, 0) >= self.solid_lines]
        for i in live:
            if (i == current or self._n.get(i, 0) >= self.solid_lines
                    or self._line - self._seen.get(i, 0) < self.fold_after):
                continue
            sim, j = max(((cosine(self._sums[i], self._sums[j]), j) for j in solid), default=(-2.0, -1))
            if j >= 0 and sim >= self.fold_threshold:
                self._join(j, i)

    def _join(self, keep: int, gone: int) -> None:
        """Move cluster `gone` into cluster `keep` and record the merge."""
        self._sums[keep] = [a + b for a, b in zip(self._sums[keep], self._sums[gone])]
        self._sums[gone] = None
        self._n[keep] = self._n.get(keep, 0) + self._n.pop(gone, 0)
        self._seen[keep] = max(self._seen.get(keep, 0), self._seen.pop(gone, 0))
        self._into[gone] = keep
        for k, v in list(self.merged.items()):
            if v == self._label(gone):
                self.merged[k] = self._label(keep)
        self.merged[self._label(gone)] = self._label(keep)
        self._edges.append((self._label(gone), self._label(keep)))

    def _merge_near(self, i: int) -> int:
        """Merge every live cluster whose centroid is >= merge_threshold similar to cluster i; returns the kept index
        (the oldest of the merged ones, so the label a person had first is the one kept)."""
        while True:
            s = self._sums[i]
            near = [j for j, t in enumerate(self._sums)
                    if j != i and t is not None and cosine(s, t) >= self.merge_threshold]
            if not near:
                return i
            j = near[0]
            keep, gone = min(i, j), max(i, j)
            self._join(keep, gone)
            i = keep


class SpeakerBook:
    """#384: session-only speaker names and corrections (nothing is persisted; no voiceprint is kept).

    add() one line's auto label (None if unknown) per final line, in order. Names and merges apply to past and
    future lines through display(); relabel() changes one line only. apply() replays a saved correction event."""

    def __init__(self):
        self.names: dict[str, str] = {}  # label -> user-given name
        self.alias: dict[str, str] = {}  # merged label -> the label it was merged into
        self.lines: list[list] = []  # [auto label, corrected label] per line

    def add(self, label: str | None) -> int:
        self.lines.append([label, label])
        return len(self.lines) - 1

    def resolve(self, label: str | None) -> str | None:
        label, mark = split_guess(label)
        while label in self.alias:  # merge() only links roots to other roots: no cycles
            label = self.alias[label]
        return label + mark if mark else label

    def display(self, label: str | None) -> str | None:
        label, mark = split_guess(self.resolve(label))
        return self.names.get(label, label) + mark if label else label

    def new_label(self) -> str:
        used = {lab for line in self.lines for lab in line if lab} | set(self.alias)
        n = 1
        while f"{LABEL_PREFIX}{n}" in used:
            n += 1
        return f"{LABEL_PREFIX}{n}"

    def rename(self, label: str, name: str) -> None:
        label = split_guess(self.resolve(label))[0]
        if name.strip():
            self.names[label] = name.strip()
        else:
            self.names.pop(label, None)

    def relabel(self, index: int, label: str) -> None:
        self.lines[index][1] = label

    def merge(self, src: str, dst: str, auto: bool = False) -> None:
        """auto (#2409): a merge the clusterer made, not the user: it never drops one of two different names."""
        src, dst = self.resolve(src), self.resolve(dst)
        if auto and self.names.get(src) and self.names.get(dst) and self.names[src] != self.names[dst]:
            return
        if src != dst:
            self.alias[src] = dst
            name = self.names.pop(src, None)
            if name and dst not in self.names:  # keep a name the user gave only to the merged-away speaker
                self.names[dst] = name

    def corrected(self, index: int) -> str | None:
        return self.resolve(self.lines[index][1])

    def apply(self, event: dict) -> None:
        """{"rename": label, "name": str} | {"relabel": index, "speaker": label} | {"merge": label, "into": label}"""
        if "rename" in event:
            self.rename(event["rename"], event.get("name", ""))
        elif "relabel" in event:
            i = int(event["relabel"])
            if not event.get("auto"):
                self.relabel(i, event["speaker"])
            elif self.lines[i][0] == self.lines[i][1]:  # #2409: a late guess; it never replaces a user's correction
                self.lines[i] = [event["speaker"]] * 2
        elif "merge" in event:
            self.merge(event["merge"], event["into"])
        else:
            raise ValueError(f"unknown speaker correction: {event!r}")
