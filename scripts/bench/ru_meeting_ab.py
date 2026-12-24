#!/usr/bin/env python3
"""#2220: public, reproducible ru technical-meeting A/B set (parent #2218): does feeding the session's scenario terms
to Whisper as hotwords change ASR WER and the ru -> zh-TW translation of a technical meeting?

Dev tool (not part of the offline runtime). The owner's field numbers (#2218) come from a private recording, so this
set is a stand-in anyone can rebuild: MEETING below is one made-up ru engineering sync written for tinglongwu, every
technical term taken from the built-in tech tables (src/core/tinglongwu/data/terms/*.tsv, by row id), spoken by the
Piper ru voice. Synthetic speech: the numbers are a reproducible A/B, not a field result.

  <tts-venv>/bin/python scripts/bench/ru_meeting_ab.py synth --voice DIR --data DATA     # Piper ru (GPL: own venv)
  TLWU_HYMT_TEMP=0 python scripts/bench/ru_meeting_ab.py run --data DATA --out A --hotwords-mode off
  TLWU_HYMT_TEMP=0 python scripts/bench/ru_meeting_ab.py run --data DATA --out B --hotwords-mode scenario
  python scripts/bench/ru_meeting_ab.py report A B
  python scripts/bench/ru_meeting_ab.py breakdown A                                     # #2251: missed / extra by cause
  python scripts/bench/ru_meeting_ab.py breakdown --ref REF.txt --hyp segments.jsonl     # any run, e.g. a private one

`run` builds the session glossary the way `tlwu --builtin-glossary --lang ru --to zh --zh-variant tw` does (tech
tables + built-in ru list + default ru hotwords); `scenario` adds `--asr-scenario-terms` (#2221: scenario terms heard
in earlier lines become Whisper hotwords). Lines are decoded in meeting order on one recognizer, so the previous-text
prompt and heard terms carry over as in a live session; each line is translated without MT history.

`report A B` prints the WER of each run (all lines, words lower-cased, punctuation dropped, ё = е) and how the zh
lines of B differ from A: changed lines, better / worse / neutral, where better / worse = more / fewer of the line's
reference terms (zh-TW spelling from the term table) present in the translation.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SAMPLE_RATE = 16000
SCENARIO = "tech"

# (sentence, term-table row ids spoken in it). Written for tinglongwu; no copied or private text.
MEETING = [
    ("Коллеги, начинаем дейли, у нас пятнадцать минут.", ["pm.standup"]),
    ("Сначала пройдёмся по повестке, потом обсудим релиз.", ["pm.agenda"]),
    ("Вчера я сделал коммит с исправлением загрузчика ОС.", ["sw.code_commit", "ops.bootloader"]),
    ("Мерж-реквест висит уже два дня, посмотрите, пожалуйста.", ["sw.merge_request"]),
    ("После ребейза появился конфликт слияния в драйвере.", ["sw.rebase", "sw.merge_conflict"]),
    ("Пайплайн снова упал на этапе тестов.", ["sw.pipeline"]),
    ("Красная сборка у нас третий день подряд.", ["sw.broken_build"]),
    ("Раннер не успевает, нужно добавить кэш сборки.", ["sw.runner", "sw.build_cache"]),
    ("Артефакт сборки весит почти два гигабайта.", ["sw.build_artifact"]),
    ("Я сделаю бэкпорт, а релизная ветка останется как есть.", ["sw.backport", "sw.release_branch"]),
    ("Фриз кода начинается в пятницу вечером.", ["sw.code_freeze"]),
    ("На новой плате стоит микроконтроллер с двумя ядрами.", ["hw.microcontroller"]),
    ("Даташит на этот чипсет пока не опубликован.", ["hw.datasheet", "hw.chipset"]),
    ("Тейпаут перенесли на конец квартала.", ["hw.tape_out"]),
    ("Эррата для этой ревизии кристалла уже вышла.", ["hw.errata", "hw.silicon_revision"]),
    ("Логику управления мы сначала проверили на ПЛИС.", ["hw.fpga"]),
    ("Цифровой сигнальный процессор берёт на себя фильтрацию звука.", ["hw.dsp"]),
    ("Нейропроцессор пока не используется в прошивке.", ["hw.npu"]),
    ("Конечный автомат зависает после сброса питания.", ["hw.state_machine"]),
    ("Проблема похожа на метастабильность, там другой тактовый домен.", ["hw.metastability", "hw.clock_domain"]),
    ("Драйвер устройства падает при выгрузке модуля ядра.", ["ops.device_driver", "ops.kernel_module"]),
    ("В логах видна паника ядра сразу после загрузки.", ["ops.kernel_panic"]),
    ("Я снял дамп памяти и отправил его в чат.", ["ops.core_dump"]),
    ("Похоже на утечку памяти в демоне мониторинга.", ["ops.memory_leak", "ops.daemon"]),
    ("Системный вызов возвращает ошибку только на этой плате.", ["ops.system_call"]),
    ("Обработчик прерываний работает слишком долго.", ["ops.interrupt_handler"]),
    ("Дочерний процесс остаётся зомби-процессом после остановки сервиса.", ["ops.child_process", "ops.zombie_process"]),
    ("Виртуальная память заканчивается через час работы.", ["ops.virtual_memory"]),
    ("Устройство получает адрес через шлюз по умолчанию.", ["net.default_gateway"]),
    ("Маска подсети в конфиге указана неправильно.", ["net.subnet_mask"]),
    ("Пинг до сервера проходит, но потеря пакетов около пяти процентов.", ["net.ping", "net.packet_loss"]),
    ("Латентность выросла после обновления прошивки.", ["net.latency"]),
    ("Джиттер мешает передаче голоса.", ["net.jitter"]),
    ("Пропускная способность канала упирается в сто мегабит.", ["net.throughput"]),
    ("Трассировка маршрута показывает лишний переход.", ["net.traceroute"]),
    ("Мультикаст на этом коммутаторе выключен.", ["net.multicast"]),
    ("Шифрование трафика включено на всех узлах.", ["sec.encryption"]),
    ("Закрытый ключ хранится в отдельном модуле.", ["sec.private_key"]),
    ("Ротация ключей должна происходить раз в месяц.", ["sec.key_rotation"]),
    ("Хеш-функция для подписи прошивки уже выбрана.", ["sec.hash_function"]),
    ("Обмен ключами занимает почти секунду на этом процессоре.", ["sec.key_exchange"]),
    ("После релиза проведём постмортем по вчерашней аварии.", ["pm.postmortem"]),
    ("Экшн-айтемы я запишу в протокол встречи.", ["pm.action_items", "pm.meeting_minutes"]),
    ("Ретро переносим на следующую неделю, спасибо всем.", ["pm.retrospective"]),
]


# ---------- the set (pure; synth / tests) ----------

def term_rows(ids) -> dict:
    """Row id -> {"ru": [spellings], "zh": [zh-TW spellings]} from the built-in term tables."""
    sys.path.insert(0, str(REPO / "src" / "core"))
    from tinglongwu.glossary import spellings, term_tables

    want, out = set(ids), {}
    for tb in term_tables():
        for r in tb.rows:
            rid = r.get("id")
            if rid in want:
                out[rid] = {"ru": spellings(r.get("ru", ""), source=True), "zh": spellings(r.get("zh-TW", ""))}
    return out


def lines() -> list[dict]:
    """Every line of the set: id, written reference text, its terms with their zh-TW spellings."""
    info = term_rows({t for _, ids in MEETING for t in ids})
    return [{"id": f"line-{i:02d}", "ref_text": s, "terms": [{"id": t, "zh": info[t]["zh"]} for t in ids]}
            for i, (s, ids) in enumerate(MEETING)]


# ---------- scoring (pure) ----------

def words(text: str) -> list[str]:
    return re.findall(r"\w+", (text or "").lower().replace("ё", "е"))


def edit_distance(a: list[str], b: list[str]) -> int:
    prev = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        cur = [i]
        for j, y in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (x != y)))
        prev = cur
    return prev[-1]


def wer(rows: list[dict]) -> float:
    """Corpus WER: word edits over all reference words."""
    ref = sum(len(words(r["ref_text"])) for r in rows)
    err = sum(edit_distance(words(r["ref_text"]), words(r.get("asr", ""))) for r in rows)
    return round(err / ref, 4) if ref else 0.0


def term_hits(row: dict, zh: str) -> int:
    """How many of the line's reference terms have one of their zh-TW spellings in the translation."""
    low = (zh or "").lower()
    return sum(any(z.lower() in low for z in t["zh"]) for t in row.get("terms", []))


def rtf_stats(rows: list[dict]) -> dict:
    """#2258: total decode seconds, total audio seconds and real-time factor = sum(asr_s) / sum(audio_s), 3 decimals.
    A run without `asr_s` / `audio_s` on every line (or with no audio) gives None for all three (shown as n/a)."""
    if not rows or any(r.get("asr_s") is None or r.get("audio_s") is None for r in rows):
        return {"asr_s": None, "audio_s": None, "rtf": None}
    asr_s, audio_s = sum(r["asr_s"] for r in rows), sum(r["audio_s"] for r in rows)
    return {"asr_s": round(asr_s, 3), "audio_s": round(audio_s, 3),
            "rtf": round(asr_s / audio_s, 3) if audio_s else None}


def compare(a_rows: list[dict], b_rows: list[dict]) -> dict:
    """WER of each run and the zh lines B changed against A (better / worse = term hits up / down)."""
    a = {r["id"]: r for r in a_rows}
    b = {r["id"]: r for r in b_rows}
    both = [i for i in a if i in b]
    out = {"lines": len(both), "wer_a": wer([a[i] for i in both]), "wer_b": wer([b[i] for i in both]),
           "asr_changed": 0, "mt_changed": 0, "mt_better": 0, "mt_worse": 0, "mt_neutral": 0,
           "term_hits_a": 0, "term_hits_b": 0, "terms": sum(len(a[i].get("terms", [])) for i in both)}
    for k, v in rtf_stats([a[i] for i in both]).items():
        out[f"{k}_a"] = v
    for k, v in rtf_stats([b[i] for i in both]).items():
        out[f"{k}_b"] = v
    for i in both:
        ra, rb = a[i], b[i]
        ha, hb = term_hits(ra, ra.get("zh", "")), term_hits(ra, rb.get("zh", ""))
        out["term_hits_a"] += ha
        out["term_hits_b"] += hb
        out["asr_changed"] += (ra.get("asr", "").strip() != rb.get("asr", "").strip())
        if ra.get("zh", "").strip() == rb.get("zh", "").strip():
            continue
        out["mt_changed"] += 1
        key = "mt_better" if hb > ha else "mt_worse" if hb < ha else "mt_neutral"
        out[key] += 1
    return out


def table(s: dict, name_a: str = "A", name_b: str = "B") -> str:
    def pct(v):
        return f"{100 * v:.1f}%"

    def num(v):
        return "n/a" if v is None else f"{v:.3f}"

    return "\n".join([
        f"Lines: {s['lines']}, reference terms: {s['terms']}", "",
        f"| metric | {name_a} | {name_b} | change |", "|---|---|---|---|",
        f"| ASR WER | {pct(s['wer_a'])} | {pct(s['wer_b'])} | {100 * (s['wer_b'] - s['wer_a']):+.1f} pt |",
        f"| zh term hits | {s['term_hits_a']} | {s['term_hits_b']} | {s['term_hits_b'] - s['term_hits_a']:+d} |",
        f"| total asr_s | {num(s.get('asr_s_a'))} | {num(s.get('asr_s_b'))} | |",
        f"| total audio_s | {num(s.get('audio_s_a'))} | {num(s.get('audio_s_b'))} | |",
        f"| RTF (asr_s / audio_s) | {num(s.get('rtf_a'))} | {num(s.get('rtf_b'))} | |",
        "", f"ASR lines changed: {s['asr_changed']}",
        f"MT lines changed: {s['mt_changed']} (better {s['mt_better']}, worse {s['mt_worse']}, "
        f"neutral {s['mt_neutral']})",
    ])


# ---------- breakdown (pure): where missed and extra words come from (#2251) ----------

EDGE_CAUSES = ("dropped_line", "segment_edge", "inner")
EXTRA_CAUSES = ("hallucinated_line", "repeat_seam", "repeat_loop", "segment_edge", "inner")
MAX_REPEAT_N = 4  # longest repeated n-gram (words) counted as a repeat


def align(ref: list[str], hyp: list[str]) -> list[tuple]:
    """Minimum word edit alignment: list of (op, ref index | None, hyp index | None), op in eq / sub / del / ins.
    Ties prefer eq / sub, then del, then ins, so a looped block is marked on its later copy."""
    n, m = len(ref), len(hyp)
    d = [list(range(m + 1))]
    for i in range(1, n + 1):
        row, prev, x = [i], d[-1], ref[i - 1]
        for j in range(1, m + 1):
            row.append(min(prev[j] + 1, row[j - 1] + 1, prev[j - 1] + (x != hyp[j - 1])))
        d.append(row)
    ops, i, j = [], n, m
    while i or j:
        if i and j and d[i][j] == d[i - 1][j - 1] + (ref[i - 1] != hyp[j - 1]):
            ops.append(("eq" if ref[i - 1] == hyp[j - 1] else "sub", i - 1, j - 1))
            i, j = i - 1, j - 1
        elif i and d[i][j] == d[i - 1][j] + 1:
            ops.append(("del", i - 1, None))
            i -= 1
        else:
            ops.append(("ins", None, j - 1))
            j -= 1
    return ops[::-1]


def _stream(texts: list[str]) -> tuple[list[str], list[int]]:
    """All words of `texts` in order, and for each word the index of the text (ref line / hyp segment) it is in."""
    ws, owner = [], []
    for k, t in enumerate(texts):
        w = words(t)
        ws += w
        owner += [k] * len(w)
    return ws, owner


def _repeat_kind(hyp: list[str], seg: list[int], h: int) -> str | None:
    """'repeat_seam' / 'repeat_loop' when hyp word h is inside an n-gram (n <= MAX_REPEAT_N) said twice in a row:
    seam = the two copies straddle a segment boundary (overlap decoded twice), loop = both in one segment; a word
    that is part of both kinds counts as seam."""
    kind = None
    for n in range(1, MAX_REPEAT_N + 1):
        for s in range(max(0, h - 2 * n + 1), h + 1):
            if s + 2 * n <= len(hyp) and hyp[s:s + n] == hyp[s + n:s + 2 * n]:
                if seg[s] != seg[s + 2 * n - 1]:
                    return "repeat_seam"
                kind = "repeat_loop"
    return kind


def breakdown(ref_lines: list[str], hyp_segments: list[str], is_halluc=None) -> dict:
    """Align all reference words against all hypothesis words (one stream each, so it works whether or not the
    hypothesis segments line up with the reference lines) and count every missed (deleted) and extra (inserted)
    word by cause. Numbers only, no text.

    missed:  dropped_line  every word of its reference line is missed
             segment_edge  the missed run sits at a hypothesis segment boundary (before a segment's first word,
                           after its last, or between two segments): the segmenter cut it away
             inner         missed inside a decoded segment
    extra:   hallucinated_line  its segment matches no reference word, or is_halluc(segment text) is true
             repeat_seam   an n-gram said twice in a row across a segment boundary (overlap decoded twice)
             repeat_loop   an n-gram said twice in a row inside one segment
             segment_edge  before the first / after the last reference-matched word of its segment
             inner         anything else"""
    ref, ref_line = _stream(ref_lines)
    hyp, seg = _stream(hyp_segments)
    ops = align(ref, hyp)
    matched_ref = {r for op, r, _ in ops if op in ("eq", "sub")}
    seg_hit = {}  # segment -> (first, last) hyp index aligned to a reference word
    for op, _, h in ops:
        if op in ("eq", "sub"):
            lo, hi = seg_hit.get(seg[h], (h, h))
            seg_hit[seg[h]] = (min(lo, h), max(hi, h))
    line_hit = {ref_line[r] for r in matched_ref}
    hall = {k for k, t in enumerate(hyp_segments) if words(t) and (k not in seg_hit or (is_halluc and is_halluc(t)))}

    out = {"ref_words": len(ref), "hyp_words": len(hyp), "ref_lines": len(ref_lines), "hyp_segments":
           sum(1 for t in hyp_segments if words(t)), "sub": sum(op == "sub" for op, _, _ in ops)}
    missed = dict.fromkeys(EDGE_CAUSES, 0)
    extra = dict.fromkeys(EXTRA_CAUSES, 0)
    for k, (op, r, h) in enumerate(ops):
        if op == "del":
            if ref_line[r] not in line_hit:
                missed["dropped_line"] += 1
                continue
            before = next((ops[i][2] for i in range(k - 1, -1, -1) if ops[i][2] is not None), None)
            after = next((ops[i][2] for i in range(k + 1, len(ops)) if ops[i][2] is not None), None)
            cut = (before is None or after is None or seg[before] != seg[after])
            missed["segment_edge" if cut else "inner"] += 1
        elif op == "ins":
            rep = _repeat_kind(hyp, seg, h)
            lo, hi = seg_hit.get(seg[h], (h, h))
            cause = ("hallucinated_line" if seg[h] in hall else rep if rep
                     else "segment_edge" if h < lo or h > hi else "inner")
            extra[cause] += 1
    out["missed"], out["extra"] = sum(missed.values()), sum(extra.values())
    out["missed_by"], out["extra_by"] = missed, extra
    out["wer"] = round((out["sub"] + out["missed"] + out["extra"]) / len(ref), 4) if ref else 0.0
    return out


def breakdown_table(b: dict) -> str:
    rows = [f"Reference: {b['ref_words']} words in {b['ref_lines']} lines; hypothesis: {b['hyp_words']} words in "
            f"{b['hyp_segments']} segments", "",
            f"WER {100 * b['wer']:.1f}% = substituted {b['sub']} + missed {b['missed']} + extra {b['extra']}", "",
            "| kind | cause | words |", "|---|---|---|"]
    rows += [f"| missed | {c} | {b['missed_by'][c]} |" for c in EDGE_CAUSES]
    rows += [f"| extra | {c} | {b['extra_by'][c]} |" for c in EXTRA_CAUSES]
    return "\n".join(rows)


def _hallucination_check():
    """The app's own credit / sign-off filter (tinglongwu.hallucination), or None when it cannot be imported."""
    sys.path.insert(0, str(REPO / "src" / "core"))
    try:
        from tinglongwu.hallucination import is_hallucination
    except ImportError:
        return None
    return lambda t: is_hallucination(t)


TEXT_KEYS = ("text", "source", "asr")  # JSONL text field: plain, `--record` segments.jsonl, a `run` row


def _read_texts(p: Path) -> list[str]:
    """Lines of a .txt file (one reference line / hypothesis segment each), or the text field of each JSONL row."""
    raw = [x for x in p.read_text("utf-8").splitlines() if x.strip()]
    if p.suffix == ".jsonl":
        rows = [json.loads(x) for x in raw]
        return [next((str(r[k]) for k in TEXT_KEYS if r.get(k)), "") for r in rows]
    return raw


def cmd_breakdown(a) -> int:
    if a.run:
        rows = read_run(Path(a.run))
        ref, hyp = [r["ref_text"] for r in rows], [r.get("asr", "") for r in rows]
    elif a.ref and a.hyp:
        ref, hyp = _read_texts(Path(a.ref)), _read_texts(Path(a.hyp))
    else:
        sys.exit("ru_meeting_ab: breakdown needs RUN, or --ref and --hyp")
    b = breakdown(ref, hyp, _hallucination_check())
    if a.json:
        Path(a.json).write_text(json.dumps(b, indent=1), "utf-8")
    print(breakdown_table(b))
    return 0


# ---------- synth (Piper ru, run with the TTS venv's python) ----------

def cmd_synth(a) -> int:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import numpy as np
    from piper import PiperVoice
    from term_eval import write_wav

    onnx = next((f for f in sorted(Path(a.voice).rglob("*.onnx")) if Path(str(f) + ".json").exists()), None)
    if onnx is None:
        sys.exit(f"ru_meeting_ab: no Piper voice (*.onnx + .onnx.json) under {a.voice}")
    voice = PiperVoice.load(str(onnx), use_cuda=False)
    data = Path(a.data)
    (data / "wav").mkdir(parents=True, exist_ok=True)
    rows = lines()
    with open(data / "manifest.jsonl", "w", encoding="utf-8", newline="\n") as f:
        for r in rows:
            parts, sr = [], 22050
            for ch in voice.synthesize(r["ref_text"]):
                parts.append(np.asarray(ch.audio_float_array, dtype=np.float32).reshape(-1))
                sr = int(ch.sample_rate)
            r["wav"] = f"wav/{r['id']}.wav"
            write_wav(data / r["wav"], np.concatenate(parts) if parts else np.zeros(sr // 2, np.float32), sr)
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    (data / "voice.json").write_text(json.dumps({"voice": onnx.name}), "utf-8")
    print(f"ru_meeting_ab: {len(rows)} lines ({onnx.name}) -> {data}")
    return 0


# ---------- run (offline: tinglongwu ASR + MT on the CPU) ----------

def session_glossary(mode: str):
    """The glossary of `tlwu --builtin-glossary --lang ru --to zh --zh-variant tw` (+ `--asr-scenario-terms` for
    `scenario`), plus the default ru hotwords, built by the CLI's own code."""
    from tinglongwu.cli import merge_builtin_terms
    from tinglongwu.glossary import Entry, with_default_hotwords

    if mode == "scenario" and "recent_hint" not in getattr(Entry, "__dataclass_fields__", {}):
        sys.exit("ru_meeting_ab: --hotwords-mode scenario needs --asr-scenario-terms (#2221), not on this build")
    a = argparse.Namespace(builtin_glossary=True, lang="ru", to="zh", zh_variant="tw", term_scenario=SCENARIO,
                           face_to_face=None, asr_scenario_terms=mode == "scenario")
    return with_default_hotwords(merge_builtin_terms(None, a), "ru")


def run_lines(rows: list[dict], asr, tr, load_audio, clock=time.perf_counter) -> list[dict]:
    """Decode the lines in meeting order on one recognizer (previous text and heard terms carry over, as live);
    translate each ASR line ru -> zh with no MT history."""
    out = []
    for r in rows:
        x = load_audio(r)
        t0 = clock()
        t = asr.transcribe(x)
        d = dict(r, audio_s=round(len(x) / SAMPLE_RATE, 3), asr=(t.text if t else "").strip())
        d["asr_s"] = round(clock() - t0, 3)
        g = getattr(asr, "glossary", None)
        d["hotwords"] = g.hotwords() if g is not None else None
        if hasattr(tr, "history"):
            tr.history.clear()
        d["zh"] = tr.translate(d["asr"], "ru", "zh").text.strip() if d["asr"] else ""
        out.append(d)
    return out


def live_cpu_settings() -> dict:
    """#2261: the beam and thread count a live CPU session uses on this machine (hwprobe.cpu_mode_settings, as
    cli.apply_cpu_mode; the other half of the threads belongs to the MT engine)."""
    from tinglongwu.hwprobe import cpu_mode_settings, ram_mib
    from tinglongwu.threads import cpu_count

    mib = ram_mib()
    st = cpu_mode_settings(cpu_count(), mib / 1024 if mib else 16.0)
    return {"beam": st.beam, "threads": st.threads}


def make_recognizer(device: str, models_dir: Path, whisper: str, glossary, cpu_cls=None, vulkan_cls=None,
                    cpu_settings: dict | None = None):
    """#2258: the ru recognizer for `--device`: cpu = faster-whisper (default), vulkan = whisper.cpp Vulkan; same
    model name, language and glossary. The classes are injectable for tests (no model, no GPU).
    cpu_settings (#2261, cpu only): beam / threads of live CPU mode; None = the recognizer's own (beam 5)."""
    if device == "vulkan":
        if vulkan_cls is None:
            from tinglongwu.asr_vulkan import WhisperCppVulkanRecognizer as vulkan_cls
        return vulkan_cls(models_dir, whisper, "ru", glossary=glossary)
    if cpu_cls is None:
        from tinglongwu.asr import FasterWhisperRecognizer as cpu_cls
    return cpu_cls(models_dir, whisper, "ru", "cpu", glossary=glossary, **(cpu_settings or {}))


def cmd_run(a) -> int:
    for p in ("core", "flow", "ui", "system"):
        sys.path.insert(0, str(REPO / "src" / p))
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from india_eval import load_audio
    from tinglongwu.hymt import HyMtTranslator

    data, out = Path(a.data), Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    rows = [json.loads(x) for x in (data / "manifest.jsonl").read_text("utf-8").splitlines() if x.strip()]
    if a.limit:
        rows = rows[: a.limit]
    g = session_glossary(a.hotwords_mode)
    md = Path(a.models_dir)
    cpu = live_cpu_settings() if a.live_cpu and a.device == "cpu" else None
    asr = make_recognizer(a.device, md, a.whisper, g, cpu_settings=cpu)
    tr = HyMtTranslator(md, "tw", "cpu")
    tr.glossary = g
    tr.preload()
    res = run_lines(rows, asr, tr, lambda r: load_audio(data / r["wav"]))
    with open(out / "meeting.jsonl", "w", encoding="utf-8", newline="\n") as f:
        for d in res:
            f.write(json.dumps(d, ensure_ascii=False) + "\n")
    meta = {"hotwords_mode": a.hotwords_mode, "device": a.device, "whisper": a.whisper, "mt": "Hy-MT2-1.8B Q4_K_M CPU",
            "cpu": os.cpu_count(), "glossary_entries": len(g.entries), "live_cpu": cpu}
    voice = data / "voice.json"
    if voice.exists():
        meta.update(json.loads(voice.read_text("utf-8")))
    (out / "run.json").write_text(json.dumps(meta, ensure_ascii=False), "utf-8")
    print(f"ru_meeting_ab: {len(res)} lines ({a.hotwords_mode}) -> {out}")
    return 0


# ---------- report ----------

def read_run(d: Path) -> list[dict]:
    p = d / "meeting.jsonl" if d.is_dir() else d
    return [json.loads(x) for x in p.read_text("utf-8").splitlines() if x.strip()]


def cmd_report(a) -> int:
    s = compare(read_run(Path(a.a)), read_run(Path(a.b)))
    if a.json:
        Path(a.json).write_text(json.dumps(s, indent=1), "utf-8")
    print(table(s, Path(a.a).name, Path(a.b).name))
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("synth")
    s.add_argument("--voice", required=True, help="folder with a Piper ru voice (*.onnx + *.onnx.json)")
    s.add_argument("--data", required=True)
    r = sub.add_parser("run")
    r.add_argument("--data", required=True)
    r.add_argument("--out", required=True)
    r.add_argument("--hotwords-mode", choices=("off", "scenario"), default="off")
    r.add_argument("--device", choices=("cpu", "vulkan"), default="cpu",
                   help="ASR backend: cpu = faster-whisper (default), vulkan = whisper.cpp Vulkan (#2258)")
    r.add_argument("--models-dir", default=os.environ.get("TLWU_MODELS", ""))
    r.add_argument("--whisper", default="large-v3-turbo")
    r.add_argument("--live-cpu", action="store_true",
                   help="#2261: decode with live CPU mode's beam / threads for this machine (default: beam 5)")
    r.add_argument("--limit", type=int, default=0, help="first N lines only (smoke)")
    p = sub.add_parser("report")
    p.add_argument("a", help="run A: folder with meeting.jsonl (or the file)")
    p.add_argument("b", help="run B")
    p.add_argument("--json", help="also write the numbers to this file")
    k = sub.add_parser("breakdown", help="missed / extra words by cause (#2251); prints numbers only")
    k.add_argument("run", nargs="?", help="a run folder with meeting.jsonl (or the file)")
    k.add_argument("--ref", help="reference: .txt (one line each) or .jsonl (text / source field); use with --hyp")
    k.add_argument("--hyp", help="hypothesis: .txt (one segment each) or .jsonl (text / source, e.g. --record segments.jsonl)")
    k.add_argument("--json", help="also write the numbers to this file")
    sub.add_parser("text", help="print the reference text")
    a = ap.parse_args(argv)
    if a.cmd == "text":
        print("\n".join(s for s, _ in MEETING))
        return 0
    return {"synth": cmd_synth, "run": cmd_run, "report": cmd_report, "breakdown": cmd_breakdown}[a.cmd](a)


if __name__ == "__main__":
    raise SystemExit(main())
