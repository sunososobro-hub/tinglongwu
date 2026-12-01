# Listen side vs. a human simultaneous interpreter (#2119)

A human simultaneous interpreter speaks about **2-3 s** behind the speaker. In meeting mode (`--preset meeting`, the default) our listen side shows the Chinese line about **5-8 s** after the other side starts a sentence (owner, Linux + AMD 760M iGPU, ru -> zh). This note shows where the seconds go and ranks the ways to close the gap. It changes no code or default.

**Target** (owner's class of hardware: 4-12 core laptop, AMD / Intel iGPU, no NVIDIA): from speech end to readable Chinese (draft or final line), **p50 <= 3 s, p95 <= 5 s**.

## Where the seconds go (one long ru sentence, meeting preset, CPU)

```mermaid
gantt
    title One 6 s ru sentence today (meeting preset, CPU, code defaults; not measured)
    dateFormat ss.SSS
    axisFormat %S s
    section Speaker
    speaks the sentence             :a1, 00.000, 6s
    section tlwu today
    nothing readable (no drafts)    :crit, 00.000, 6s
    vad: 0.6 s silence + 0.25 step  :b1, 06.000, 0.85s
    asr: whole segment, CPU         :b2, after b1, 1.5s
    merge: punctuation / max_wait   :b3, after b2, 0.3s
    mt: Hy-MT2 1.8B CPU             :b4, after b3, 1.8s
    section Interpreter
    starts speaking (~2-3 s lag)    :c1, 02.500, 6s
```

| stage | where (code) | default today | measured so far |
|---|---|---|---|
| no drafts in the meeting listener | `reverse/listen_side.py:21` rejects `--stream`; `TextSink` has no `write_partial` | the whole sentence passes before anything shows | - |
| vad (end of speech -> cut) | `segment.py:36, 104`; chunk 8 s forces a cut (`:113`) | 0.6 s silence, 0.25 s step | - |
| asr (cut -> text) | `pipeline.py:578`: one decode per whole segment | Whisper small, beam 5, CPU budget max(4 s, 3x audio) | - |
| merge (sentence wait) | `merge.py`; `cli.py:18` | meeting `max_wait` 6 s, pause send 0.8 s | - |
| mt (release -> line) | `hymt.py`, one full completion per line | Hy-MT2 1.8B Q4 | CPU median 1.79 s, p90 2.70 s per sentence (`benchmarks.md`) |
| total, speech end -> line | `pipeline._record` | - | CPU 4 vCPU p50 4.96 s ru -> zh, 4.64 s en -> zh (`benchmarks.md`); RTX 3050 meeting 2.46 s ru, 2.90 s en (n = 3, `latency.md`) |

"Speech end -> line" hides the length of the sentence: the first word of a 6 s sentence waits 6 s **plus** that number. A human interpreter starts after a few words, so the real gap is mostly the missing draft and the sentence-level unit, not the per-stage speed.

## Baseline (rules section 20)

`scripts/bench/simul_baseline.py` replays the pinned FLEURS ru and en smoke clips (`eval/ci_smoke.json`, CC-BY-4.0, no owner recordings) with `tlwu --file --paced --preset meeting --latency-jsonl`, 10 runs per variant, and pools p50 / p95 per stage. The `simul-baseline` workflow runs it on a GitHub CPU runner (4-thread budget, Whisper small + Hy-MT2 Q4) and posts the table on #2119; artifacts hold every run's JSONL.

| variant | speech end -> final p50 / p95 | vad | asr | merge | mt | speech start -> first draft p50 / p95 |
|---|---|---|---|---|---|---|
| ru, CPU, finals | pending: first `simul-baseline` run | | | | | - |
| ru, CPU, `--stream` | pending | | | | | pending |
| en, CPU, finals | pending | | | | | - |
| ru / en, Vulkan iGPU | needs the owner's laptop: `python scripts/bench/simul_baseline.py run ... --device vulkan` (GitHub runners have no GPU) | | | | | |

## Options, ranked by expected gain vs. risk

Gains are estimates from the defaults above; each child ticket must prove its number with the baseline script before any default changes.

| # | option | expected gain | risk | ticket |
|---|---|---|---|---|
| 1 | `--stream` drafts in the meeting listener (the GUI already has them) | readable text during the sentence: from "speech end + 4-5 s" to a draft about 1-2 s after speech start | low; on CPU drafts share cores with finals | #2123 |
| 2 | earlier final commit: clause cut for ru (`, ; :`, conjunctions) once the buffer has enough words, shorter meeting `max_wait` | 1-3 s off long sentences | medium: fragment quality; A/B with `fragment_rate.py` + chrF | #2124 |
| 3 | incremental streaming ASR: commit the words two partial decodes agree on (LocalAgreement-2) | 0.5-1.5 s (ASR off the critical path, no wait for 0.6 s silence) | high: CPU cost of repeated decodes, threading | #2126 |
| 4 | incremental MT of the committed prefix (wait-k style, target prefix forced, only the tail generated) | draft MT per pass 1.8 s -> well under 1 s on CPU | medium-high: draft quality, llama.cpp prompt reuse | #2127 |
| 5 | anticipation (guess the rest of the sentence) | none we can bank on | **rejected**: a 1.8B model guessing content shows wrong meaning in a meeting; ru and zh are both mostly SVO, so waiting for a verb is rarely the bottleneck | - |

Order of work: 1 first (largest perceived gain, no default change), then 2 (needs only A/B data), then 3 and 4 as flagged spikes. Out of scope: cloud offload (tlwu stays offline).

### Option 4 status (#2127)
`tlwu --stream --draft-incremental` (or `TLWU_DRAFT_INCREMENTAL=1`, which the GUI drafts also read) turns on incremental draft MT; default off. While the committed source prefix (LocalAgreement) only grows, the raw target prefix that two consecutive drafts agree on is forced as the start of the Hy-MT2 answer (the GGUF chat template is rendered and the prefix appended), so each pass only generates the new tail; a committed source that changed, or nothing committed yet, gives a full translation. Final lines are always translated in full. `scripts/bench/draft_inc_bench.py` (workflow `draft-inc-bench`, report only, table posted on #2127) compares draft MT ms per pass and chrF of the last draft vs. the final line, incremental vs. full.
