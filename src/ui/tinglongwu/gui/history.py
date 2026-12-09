"""#2212 PR 5: the history page's data layer. Saved transcripts (JSONL written by sink.JsonlSaveSink) become cards.
Pure functions, no Tk: real saved sessions only (an empty or unreadable file is skipped, never a placeholder row)."""
import datetime
import json
from dataclasses import dataclass
from pathlib import Path

TITLE_MAX = 40  # chars of the first source line used as the card title
FILTERS = ("all", "today", "highlights", "done")  # "done" = the saver wrote its `{"done": true}` end marker (sink.JsonlSaveSink.finish); pill filters; "highlights" = a non-empty `<transcript>.topics.md` sits next to it (topics.notes_path)


@dataclass(frozen=True)
class Session:
    path: Path
    title: str
    lang: str  # source language code of the first line ("" when unknown)
    minutes: int
    lines: int
    when: datetime.datetime
    text: str  # all source + translation text, lower-cased, for the search box
    done: bool = False  # the session ended normally (end marker row)
    has_notes: bool = False  # a non-empty `<stem>.topics.md` exists next to the transcript


def summarize(path, now_tz=None):
    """Session for one transcript file, or None when it holds no saved line. `fix` rows (speaker renames) are not lines."""
    path = Path(path)
    rows, done = [], False
    try:
        with open(path, encoding="utf-8") as f:
            for raw in f:
                try:
                    row = json.loads(raw)
                except ValueError:
                    continue  # a half-written last line must not hide the session
                if isinstance(row, dict) and "src" in row:
                    rows.append(row)
                elif isinstance(row, dict) and row.get("done") is True:
                    done = True
        mtime = path.stat().st_mtime
    except OSError:
        return None
    if not rows:
        return None
    first = " ".join(str(rows[0]["src"]).split())
    title = first if len(first) <= TITLE_MAX else first[:TITLE_MAX - 1] + "…"
    secs = max((float(r.get("t") or 0) for r in rows), default=0.0)
    wall = rows[0].get("wall")
    try:
        when = datetime.datetime.fromisoformat(wall) if wall else None
    except ValueError:
        when = None
    when = when or datetime.datetime.fromtimestamp(mtime, now_tz)
    text = " ".join(f"{r.get('src', '')} {r.get('dst', '')}" for r in rows).lower()
    notes = path.with_name(path.stem + ".topics.md")  # same name as topics.notes_path (kept here: no Tk / flow import)
    try:
        has_notes = notes.stat().st_size > 0
    except OSError:
        has_notes = False
    return Session(path, title, str(rows[0].get("lang") or ""), max(1, round(secs / 60)), len(rows), when, text, has_notes=has_notes, done=done)


def scan(folder):
    """All sessions in `folder` (*.jsonl, not the rec-* recording folders), newest first."""
    folder = Path(folder)
    if not folder.is_dir():
        return []
    found = [s for s in (summarize(p) for p in folder.glob("*.jsonl")) if s is not None]
    return sorted(found, key=lambda s: s.when.timestamp(), reverse=True)


def select(sessions, mode="all", query="", now=None):
    """Filter by pill (`all` / `today` / `highlights` / `done`) and by search text (case-insensitive, matches title and every line)."""
    now = now or datetime.datetime.now().astimezone()
    q = query.strip().lower()
    out = []
    for s in sessions:
        if mode == "today" and s.when.astimezone(now.tzinfo).date() != now.date():
            continue
        if mode == "highlights" and not s.has_notes:
            continue
        if mode == "done" and not s.done:
            continue
        if q and q not in s.text:
            continue
        out.append(s)
    return out


def subtitle(s):
    """Plain one-liner under the card title: source language, minutes, number of lines."""
    return f"{s.lang or '?'} · {s.minutes} min · {s.lines}"
