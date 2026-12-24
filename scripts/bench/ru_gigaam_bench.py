#!/usr/bin/env python3
"""#2362: GigaAM v3 against the shipped Whisper on the public ru meeting set, and on lines with Latin-script terms.

Dev tool, numbers only (parent #2359). The meeting lines and the scoring are ru_meeting_ab.py's; this script adds:
- the time each recognizer needs while Hy-MT2 translates at the same time, as in a live session;
- WER on the lines without a number: GigaAM writes "15" where the reference says "пятнадцать", which is no error;
- MIXED: lines whose terms are written in Latin script. Piper speaks them from a Cyrillic respelling, the way a Russian
  speaker says them. It is synthetic speech, so it shows what happens to the terms, not how often in a real meeting.
- the acronym_eval.py lines (#2384): one spelled acronym per line (API said "эй-пи-ай") plus distractor lines without
  one; and, with a gigaam-greedy run in the table, how many meeting lines the shipped beam search makes worse.

  <tts-venv>/bin/python scripts/bench/ru_gigaam_bench.py synth --voice DIR --data TAKE       # Piper ru (GPL: own venv)
  python scripts/bench/ru_gigaam_bench.py run --engine gigaam --gigaam-dir DIR --data TAKE TAKE --out gigaam.json
  python scripts/bench/ru_gigaam_bench.py run --engine small --data TAKE TAKE --out small.json
  python scripts/bench/ru_gigaam_bench.py table small.json large-v3-turbo.json gigaam.json
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import threading
import time
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import acronym_eval as acr  # noqa: E402
import ru_meeting_ab as mab  # noqa: E402

LIVE_RTF = 0.7  # as #2261 (ru_meeting_pool.LIVE_RTF): headroom a live session needs
# gigaam = as shipped; raw = without the term fixes (#2381); greedy = as shipped before the acronym hotwords (#2384);
# p8 = as shipped with 8 beam paths instead of sherpa-onnx's 4 (#2384: does a wider beam stop dropping words?)
ENGINES = ("small", "large-v3-turbo", "gigaam", "gigaam-raw", "gigaam-greedy", "gigaam-p8")
WIDE_BEAM = 8

# (written reference, what Piper says, {Latin term: Cyrillic stem that also counts as heard}). Written for tinglongwu.
MIXED = [
    ("Я открыл merge request вчера вечером.", "Я открыл мёрдж реквест вчера вечером.", {"merge request": "мерд?ж.?реквест"}),
    ("Сборка в Jenkins снова упала.", "Сборка в дженкинс снова упала.", {"jenkins": "дженкинс"}),
    ("Нам нужен новый Docker контейнер для тестов.", "Нам нужен новый докер контейнер для тестов.", {"docker": "докер"}),
    ("После обновления пропал Wi-Fi на втором этаже.", "После обновления пропал вай-фай на втором этаже.", {"wi-fi": "вай.?фай"}),
    ("Роутер не отвечает на DHCP запрос.", "Роутер не отвечает на ди эйч си пи запрос.", {"dhcp": "ди.?эйч.?си.?пи"}),
    ("Посмотри, есть ли kernel panic в логе.", "Посмотри, есть ли кернел паник в логе.", {"kernel panic": "кернел.?паник"}),
    ("Мы переносим сервис в Kubernetes.", "Мы переносим сервис в кубернетис.", {"kubernetes": "кубернет"}),
    ("Этот код написан на Python.", "Этот код написан на пайтон.", {"python": "пайтон|питон"}),
    ("Нужно обновить Linux на сервере.", "Нужно обновить линукс на сервере.", {"linux": "линукс"}),
    ("Ошибка появляется только в Bluetooth стеке.", "Ошибка появляется только в блютус стеке.", {"bluetooth": "блютус|блютуз"}),
    ("Отправь мне ссылку на GitHub.", "Отправь мне ссылку на гитхаб.", {"github": "гит.?хаб"}),
    ("Проверь USB порт на новой плате.", "Проверь ю эс би порт на новой плате.", {"usb": "ю.?эс.?би"}),
    ("Клиент просит поддержку VLAN в прошивке.", "Клиент просит поддержку ви лан в прошивке.", {"vlan": "ви.?лан"}),
    ("Тест на Android проходит нормально.", "Тест на андроид проходит нормально.", {"android": "андроид"}),
    ("Запрос к API занимает две секунды.", "Запрос к эй пи ай занимает две секунды.", {"api": "эй.?пи.?ай|апи"}),
    ("Мы нашли memory leak в драйвере.", "Мы нашли мемори лик в драйвере.", {"memory leak": "мемори.?лик"}),
    ("Нужен code review до конца дня.", "Нужен код ревью до конца дня.", {"code review": "код.?ревью"}),
    ("Обновление firmware занимает пять минут.", "Обновление фёрмвер занимает пять минут.", {"firmware": "ф[её]рмв"}),
]

NUMBER = re.compile(r"\d|\b(один|одна|два|две|три|четыре|пять|пяти|шесть|семь|восемь|девять|десять|\w*надцать|сто|"
                    r"двести|тысяч\w*|третий)\b", re.IGNORECASE)


# ---------- scoring (pure) ----------

def norm(text: str) -> str:
    return (text or "").lower().replace("ё", "е")


def term_script(asr: str, latin: str, cyrillic: str) -> str:
    """How a Latin-script term came out: "latin" (as written), "cyrillic" (heard, other script) or "missed"."""
    t = norm(asr)
    if re.search(r"[\s-]?".join(map(re.escape, re.split(r"[\s-]", latin))), t):
        return "latin"
    return "cyrillic" if re.search(cyrillic, t) else "missed"


def split_sets(rows: list[dict]) -> tuple[list[dict], list[dict]]:
    """(meeting lines, MIXED lines); the acronym lines are in neither."""
    rows = [r for r in rows if "acronym" not in r]
    return [r for r in rows if not r.get("mixed")], [r for r in rows if r.get("mixed")]


def acronym_counts(rows: list[dict]) -> dict:
    """Spelled acronyms written as the acronym, and acronyms that appear where none was said (distractor lines, and
    meeting lines beyond those in the reference)."""
    said = [r for r in rows if r.get("acronym")]
    meeting, _ = split_sets(rows)
    added = [r for r in rows if "acronym" in r and not r["acronym"]]
    return {"acr_hits": sum(acr.asr_hit(r["acronym"], r["asr"]) for r in said), "acr_said": len(said),
            "acr_false": sum(bool(acr.inserted(r["asr"])) for r in added), "acr_quiet": len(added),
            "acr_false_meeting": sum(len(acr.inserted(r["asr"])) > len(acr.inserted(r["ref_text"])) for r in meeting)}


def worse_lines(run: dict, base: dict) -> list[int]:
    """Per meeting line found in both runs: how many more word edits `run` has than `base` (greedy), worst first."""
    edits = {}
    for r in split_sets(base["rows"])[0]:
        edits[(r["take"], r["id"])] = mab.edit_distance(mab.words(r["ref_text"]), mab.words(r.get("asr", "")))
    out = [mab.edit_distance(mab.words(r["ref_text"]), mab.words(r.get("asr", ""))) - edits[(r["take"], r["id"])]
           for r in split_sets(run["rows"])[0] if (r["take"], r["id"]) in edits]
    return sorted(out, reverse=True)


def lost_words(ref: str, base: str, hyp: str) -> int:
    """Reference words `base` (greedy) wrote that `hyp` no longer writes (#2384 "no line loses more than one word").
    An inserted word or a changed ending is an edit but not a lost word; counted per word, order ignored."""
    r, b, h = (Counter(mab.words(t)) for t in (ref, base, hyp))
    return sum(max(0, min(n, b[w]) - min(n, h[w])) for w, n in r.items())


def lost_lines(run: dict, base: dict) -> list[int]:
    """Per meeting line found in both runs: words greedy got right that `run` loses, worst first."""
    base_rows = {(r["take"], r["id"]): r for r in split_sets(base["rows"])[0]}
    out = [lost_words(r["ref_text"], base_rows[(r["take"], r["id"])].get("asr", ""), r.get("asr", ""))
           for r in split_sets(run["rows"])[0] if (r["take"], r["id"]) in base_rows]
    return sorted(out, reverse=True)


def worse_detail(run: dict, base: dict, limit: int = 6) -> list[str]:
    """Markdown rows for the meeting lines where `run` has more than one word edit more than `base` (greedy), worst
    first: the reference and both texts, so a dropped or changed word can be read off the table (#2384)."""
    base_rows = {(r["take"], r["id"]): r for r in split_sets(base["rows"])[0]}

    def edits(r):
        return mab.edit_distance(mab.words(r["ref_text"]), mab.words(r.get("asr", "")))

    found = []
    for r in split_sets(run["rows"])[0]:
        b = base_rows.get((r["take"], r["id"]))
        if b is not None and edits(r) - edits(b) > 1:
            found.append((edits(r) - edits(b), r, b))
    found.sort(key=lambda x: (-x[0], x[1]["take"], x[1]["id"]))

    def cell(t):
        return (t or "").replace("|", "/").replace("\n", " ")[:120]

    return [f"| {run['engine']} | {r['take']} | {r['id']} | +{d} | {cell(r['ref_text'])} | {cell(b.get('asr'))} | "
            f"{cell(r.get('asr'))} |" for d, r, b in found[:limit]]


def summary(run: dict) -> dict:
    meeting, mixed = split_sets(run["rows"])
    plain = [r for r in meeting if not NUMBER.search(r["ref_text"])]
    scripts = [term_script(r["asr"], la, cy) for r in mixed for la, cy in r["mixed"].items()]
    return {"engine": run["engine"], "takes": run["takes"], "wer": mab.wer(meeting), "wer_plain": mab.wer(plain),
            "per_take": [mab.wer([r for r in meeting if r["take"] == t]) for t in range(run["takes"])],
            "rtf": mab.rtf_stats(run["rows"])["rtf"],
            "rtf_mt": mab.rtf_stats([dict(r, asr_s=r.get("asr_mt_s")) for r in run["rows"]])["rtf"],
            "hits": sum(mab.term_hits(r, r["zh"]) for r in meeting), "terms": sum(len(r["terms"]) for r in meeting),
            **{k: scripts.count(k) for k in ("latin", "cyrillic", "missed")}, "mixed_terms": len(scripts),
            "zh_latin": sum(term_script(r["zh"], la, "(?!)") == "latin" for r in mixed for la in r["mixed"]),
            **acronym_counts(run["rows"])}


def verdict(s: dict) -> str:
    rtf = s["rtf_mt"] if s["rtf_mt"] is not None else s["rtf"]
    return "n/a (no timing)" if rtf is None else "usable live" if rtf <= LIVE_RTF else "offline only"


def tables(runs: list[dict]) -> str:
    def pct(v):
        return f"{100 * v:.1f}%"

    def num(v):
        return "n/a" if v is None else f"{v:.2f}"

    ss = [summary(r) for r in runs]
    out = ["| recognizer | takes | WER | WER per take | WER, lines without numbers | RTF alone | RTF while translating | "
           "zh term hits | verdict |", "|---|---|---|---|---|---|---|---|---|"]
    out += [f"| {s['engine']} | {s['takes']} | {pct(s['wer'])} | {' / '.join(f'{100 * w:.1f}' for w in s['per_take'])} | "
            f"{pct(s['wer_plain'])} | {num(s['rtf'])} | {num(s['rtf_mt'])} | {s['hits']} of {s['terms']} | {verdict(s)} |"
            for s in ss]
    out += ["", f"Latin-script terms ({len(MIXED)} lines per take, spoken from a Cyrillic respelling):", "",
            "| recognizer | terms | written in Latin | written in Cyrillic | not recognized | Latin in the zh translation |",
            "|---|---|---|---|---|---|"]
    out += [f"| {s['engine']} | {s['mixed_terms']} | {s['latin']} | {s['cyrillic']} | {s['missed']} | {s['zh_latin']} |"
            for s in ss]
    greedy = next((r for r in runs if r["engine"] == "gigaam-greedy"), None)
    out += ["", "Spelled acronyms (acronym_eval.py lines; #2384 needs >= 28 of 76 and no acronym where none was said):", "",
            "| recognizer | acronyms right | distractor lines with an acronym | meeting lines with an extra acronym | "
            "meeting lines worse than greedy (>1 word) | most words worse on one line | "
            "meeting lines losing >1 word vs greedy | most words lost on one line |", "|---|---|---|---|---|---|---|---|"]
    for r, s in zip(runs, ss, strict=True):
        worse = worse_lines(r, greedy) if greedy is not None and r is not greedy and r["engine"].startswith("gigaam") else []
        lost = lost_lines(r, greedy) if worse else []
        vs = (f"{sum(w > 1 for w in worse)} of {len(worse)} | {worse[0]} | {sum(n > 1 for n in lost)} of {len(lost)} | "
              f"{lost[0]}" if worse else "n/a | n/a | n/a | n/a")
        out.append(f"| {s['engine']} | {s['acr_hits']} of {s['acr_said']} | {s['acr_false']} of {s['acr_quiet']} | "
                   f"{s['acr_false_meeting']} | {vs} |")
    detail = [row for r in runs if greedy is not None and r is not greedy and r["engine"].startswith("gigaam")
              for row in worse_detail(r, greedy)]
    if detail:
        out += ["", "Meeting lines worse than greedy by more than one word (take, line, extra edits):", "",
                "| recognizer | take | line | edits | reference | greedy | this recognizer |",
                "|---|---|---|---|---|---|---|", *detail]
    return "\n".join(out)


# ---------- synth (Piper ru, run with the TTS venv's python) ----------

def all_lines() -> list[dict]:
    rows = [dict(r, say=r["ref_text"]) for r in mab.lines()]
    rows += [{"id": f"mixed-{i:02d}", "ref_text": ref, "say": say, "terms": [], "mixed": terms}
             for i, (ref, say, terms) in enumerate(MIXED)]
    return rows + [{"id": f"acr-{c['id']}", "ref_text": c["ref_text"], "say": c["say"], "terms": [], "acronym": c["term"]}
                   for c in acr.clips()]


def cmd_synth(a) -> int:
    import numpy as np
    from piper import PiperVoice
    from term_eval import write_wav

    onnx = next((f for f in sorted(Path(a.voice).rglob("*.onnx")) if Path(str(f) + ".json").exists()), None)
    if onnx is None:
        sys.exit(f"ru_gigaam_bench: no Piper voice (*.onnx + .onnx.json) under {a.voice}")
    voice, data = PiperVoice.load(str(onnx), use_cuda=False), Path(a.data)
    (data / "wav").mkdir(parents=True, exist_ok=True)
    with open(data / "manifest.jsonl", "w", encoding="utf-8", newline="\n") as f:
        for r in all_lines():
            chunks = list(voice.synthesize(r["say"]))
            r["wav"] = f"wav/{r['id']}.wav"
            write_wav(data / r["wav"], np.concatenate([np.asarray(c.audio_float_array, np.float32).reshape(-1) for c in chunks]),
                      int(chunks[0].sample_rate))
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    return 0


# ---------- run (offline) ----------

class NoMT:
    def translate(self, text, src, tgt):
        return type("T", (), {"text": ""})()


def timed_while_translating(rows, asr, tr, load_audio, clock=time.perf_counter) -> list[dict]:
    """The same lines decoded again while `tr` translates without a break. Raises when the translator dies: a time
    without its load would look too good."""
    stop, started, failed = threading.Event(), threading.Event(), []

    def loop():
        i = 0
        while not stop.is_set():
            try:
                started.set()
                tr.translate(rows[i % len(rows)]["ref_text"], "ru", "zh")
            except Exception as e:  # noqa: BLE001 - reported to the caller below
                failed.append(e)
                return
            i += 1

    th = threading.Thread(target=loop, daemon=True)
    th.start()
    started.wait(60)
    try:
        out = mab.run_lines(rows, asr, NoMT(), load_audio, clock)
    finally:
        stop.set()
        th.join(timeout=120)
    if failed:
        raise RuntimeError(f"the translator stopped during the timing: {failed[0]}")
    return out


def measure(engine: str, takes: list[tuple[list[dict], object]], make_asr, tr) -> dict:
    """takes: [(rows, load_audio)]. A fresh recognizer per pass, so no text context leaks from one into the next."""
    rows = []
    for t, (lines, load) in enumerate(takes):
        asr = make_asr()
        asr.warm_up() if hasattr(asr, "warm_up") else None
        done = mab.run_lines(lines, asr, tr, load)
        asr = make_asr()
        asr.warm_up() if hasattr(asr, "warm_up") else None
        busy = timed_while_translating(lines, asr, tr, load)
        rows += [dict(d, take=t, asr_mt_s=b["asr_s"]) for d, b in zip(done, busy, strict=True)]
    return {"engine": engine, "takes": len(takes), "rows": rows}


def cmd_run(a) -> int:
    for p in ("src/core", "src/flow", "src/ui", "src/system", "eval"):
        sys.path.insert(0, str(mab.REPO / p))
    from india_eval import load_audio
    from tinglongwu.hymt import HyMtTranslator

    g, md, cpu = mab.session_glossary("off"), Path(a.models_dir), mab.live_cpu_settings()
    if a.engine.startswith("gigaam"):
        from tinglongwu import asr_gigaam
        from tinglongwu.asr_gigaam import GigaAMRecognizer
        from tlwu_eval.gigaam import check_dir

        check_dir(a.gigaam_dir)

        def make_asr():
            hw = None if a.engine == "gigaam-greedy" else asr_gigaam.HOTWORDS
            paths = WIDE_BEAM if a.engine == "gigaam-p8" else asr_gigaam.BEAM_PATHS
            asr = GigaAMRecognizer(a.gigaam_dir, threads=cpu["threads"], glossary=g, model_dir="", hotwords=hw,
                                   beam_paths=paths)
            if a.engine == "gigaam-raw":
                asr.fix_terms = str
            return asr
    else:
        def make_asr():
            return mab.make_recognizer("cpu", md, a.engine, g, cpu_settings=cpu)
    tr = HyMtTranslator(md, "tw", "cpu")
    tr.glossary = g
    tr.preload()
    takes = []
    for d in map(Path, a.data):
        lines = [json.loads(x) for x in (d / "manifest.jsonl").read_text("utf-8").splitlines() if x.strip()]
        takes.append((lines, lambda r, d=d: load_audio(d / r["wav"])))
    out = measure(a.engine, takes, make_asr, tr)
    Path(a.out).write_text(json.dumps(out, ensure_ascii=False), "utf-8")
    print(tables([out]))
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("synth")
    s.add_argument("--voice", required=True)
    s.add_argument("--data", required=True)
    r = sub.add_parser("run")
    r.add_argument("--engine", choices=ENGINES, required=True)
    r.add_argument("--data", nargs="+", required=True)
    r.add_argument("--gigaam-dir")
    r.add_argument("--models-dir", default=os.environ.get("TLWU_MODELS", ""))
    r.add_argument("--out", required=True)
    t = sub.add_parser("table")
    t.add_argument("runs", nargs="+")
    a = ap.parse_args(argv)
    if a.cmd == "table":
        print(tables([json.loads(Path(p).read_text("utf-8")) for p in a.runs]))
        return 0
    return {"synth": cmd_synth, "run": cmd_run}[a.cmd](a)


if __name__ == "__main__":
    raise SystemExit(main())
