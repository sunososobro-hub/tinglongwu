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


def compare(a_rows: list[dict], b_rows: list[dict]) -> dict:
    """WER of each run and the zh lines B changed against A (better / worse = term hits up / down)."""
    a = {r["id"]: r for r in a_rows}
    b = {r["id"]: r for r in b_rows}
    both = [i for i in a if i in b]
    out = {"lines": len(both), "wer_a": wer([a[i] for i in both]), "wer_b": wer([b[i] for i in both]),
           "asr_changed": 0, "mt_changed": 0, "mt_better": 0, "mt_worse": 0, "mt_neutral": 0,
           "term_hits_a": 0, "term_hits_b": 0, "terms": sum(len(a[i].get("terms", [])) for i in both)}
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

    return "\n".join([
        f"Lines: {s['lines']}, reference terms: {s['terms']}", "",
        f"| metric | {name_a} | {name_b} | change |", "|---|---|---|---|",
        f"| ASR WER | {pct(s['wer_a'])} | {pct(s['wer_b'])} | {100 * (s['wer_b'] - s['wer_a']):+.1f} pt |",
        f"| zh term hits | {s['term_hits_a']} | {s['term_hits_b']} | {s['term_hits_b'] - s['term_hits_a']:+d} |",
        "", f"ASR lines changed: {s['asr_changed']}",
        f"MT lines changed: {s['mt_changed']} (better {s['mt_better']}, worse {s['mt_worse']}, "
        f"neutral {s['mt_neutral']})",
    ])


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


def cmd_run(a) -> int:
    for p in ("core", "flow", "ui", "system"):
        sys.path.insert(0, str(REPO / "src" / p))
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from india_eval import load_audio
    from tinglongwu.asr import FasterWhisperRecognizer
    from tinglongwu.hymt import HyMtTranslator

    data, out = Path(a.data), Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    rows = [json.loads(x) for x in (data / "manifest.jsonl").read_text("utf-8").splitlines() if x.strip()]
    if a.limit:
        rows = rows[: a.limit]
    g = session_glossary(a.hotwords_mode)
    md = Path(a.models_dir)
    asr = FasterWhisperRecognizer(md, a.whisper, "ru", "cpu", glossary=g)
    tr = HyMtTranslator(md, "tw", "cpu")
    tr.glossary = g
    tr.preload()
    res = run_lines(rows, asr, tr, lambda r: load_audio(data / r["wav"]))
    with open(out / "meeting.jsonl", "w", encoding="utf-8", newline="\n") as f:
        for d in res:
            f.write(json.dumps(d, ensure_ascii=False) + "\n")
    meta = {"hotwords_mode": a.hotwords_mode, "whisper": a.whisper, "mt": "Hy-MT2-1.8B Q4_K_M CPU",
            "cpu": os.cpu_count(), "glossary_entries": len(g.entries)}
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
    r.add_argument("--models-dir", default=os.environ.get("TLWU_MODELS", ""))
    r.add_argument("--whisper", default="large-v3-turbo")
    r.add_argument("--limit", type=int, default=0, help="first N lines only (smoke)")
    p = sub.add_parser("report")
    p.add_argument("a", help="run A: folder with meeting.jsonl (or the file)")
    p.add_argument("b", help="run B")
    p.add_argument("--json", help="also write the numbers to this file")
    sub.add_parser("text", help="print the reference text")
    a = ap.parse_args(argv)
    if a.cmd == "text":
        print("\n".join(s for s, _ in MEETING))
        return 0
    return {"synth": cmd_synth, "run": cmd_run, "report": cmd_report}[a.cmd](a)


if __name__ == "__main__":
    raise SystemExit(main())
