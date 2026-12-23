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

`scripts/bench/simul_baseline.py` replays the pinned FLEURS ru and en smoke clips (`eval/ci_smoke.json`, CC-BY-4.0, no owner recordings) with `tlwu --file --paced --preset meeting --latency-jsonl`, 10 runs per variant, and pools p50 / p95 per stage. The `simul-baseline` workflow runs it on a GitHub CPU runner (4-thread budget, Whisper small + Hy-MT2 Q4) and posts the table on #2119; artifacts hold every run's JSONL. The same workflow runs the A/B replays of #2124 (`--clause-cut 12`) and #2126 (`TLWU_LA_COMMIT=1`) with `simul_baseline.py ab` and posts each table on its ticket; both arms alternate on one runner, because ru p50 differed by 2.7 s between runners.

| variant | speech end -> final p50 / p95 | vad | asr | merge | mt | speech start -> first draft p50 / p95 |
|---|---|---|---|---|---|---|
| ru, CPU, finals (70 lines) | **7.04 / 11.30** | 0.96 / 1.17 | 2.22 / 4.36 | 0.00 / 0.00 | 3.15 / 5.98 | - |
| ru, CPU, `--stream` (70 lines) | **8.09 / 13.85** | 0.96 / 1.18 | 4.86 / 9.34 | 0.00 / 0.00 | 3.07 / 3.57 | **4.86 / 5.10** (n = 20) |
| en, CPU, finals (60 lines) | **4.11 / 6.81** | 0.86 / 1.15 | 1.76 / 1.85 | 0.00 / 0.00 | 1.80 / 3.91 | - |
| ru, CPU, finals, after #2135 (60 lines) | **4.07 / 4.33** | 0.83 / 1.16 | 1.31 / 1.68 | 0.00 / 0.00 | 1.82 / 2.99 | - |
| ru, CPU, `--stream`, after #2135 (60 lines) | **4.53 / 6.15** | 0.83 / 1.17 | 1.74 / 3.21 | 0.00 / 0.00 | 1.87 / 3.04 | **2.07 / 7.67** (n = 37) |
| en, CPU, finals, after #2135 (60 lines) | **2.36 / 4.24** | 0.85 / 1.15 | 1.05 / 1.12 | 0.00 / 0.00 | 0.97 / 2.05 | - |
| ru / en, Vulkan iGPU | needs the owner's laptop: `python scripts/bench/simul_baseline.py run ... --device vulkan` (GitHub runners have no GPU) | | | | | |

All cells p50 / p95 in seconds, 10 paced runs each, build `0aad8f8`, GitHub CPU runner (4 cores, 4-thread budget): [run 46625949138](https://github.com/sunososobro-hub/tinglongwu/actions/runs/46625949138) (per-run JSONL in its artifacts; table also on #2119). The "after #2135" rows (separate ASR / MT model locks, so drafts no longer hold the lock finals need) are build `9548381` on the #2135 branch, same runner class: [run 46637307615](https://github.com/sunososobro-hub/tinglongwu/actions/runs/46637307615) (table also on #2119). Stage columns are "speech end -> cut" (vad), "cut -> text incl. queue" (asr), sentence wait (merge) and "release -> line shown" (mt).

```mermaid
xychart-beta
    title "Speech end -> final line, CPU p50 (s): bars 0aad8f8, line after #2135"
    x-axis ["ru finals", "ru --stream", "en finals", "target"]
    y-axis "seconds" 0 --> 9
    bar [7.04, 8.09, 4.11, 3.0]
    line [4.07, 4.53, 2.36, 3.0]
```

What the numbers say after #2135 (separate ASR / MT locks):
- **en meets the target on CPU for final lines**: p50 2.36 s (<= 3), p95 4.24 s (<= 5). **ru is 1.1 s off at p50** (4.07 s) and meets p95 (4.33 s). ASR and MT now overlap across lines, so ru p50 fell 42 % (7.04 -> 4.07 s) and p95 62 % (11.30 -> 4.33 s); part of that may be runner variance (one run each, 60 vs 70 lines).
- **Drafts still cost finals, less than before**: ru `--stream` finals are +11 % at p50 (4.07 -> 4.53 s) and +42 % at p95 (4.33 -> 6.15 s), down from +15 % / +23 % on a 1.7x higher base. The p95 tail is what pushes ru `--stream` over 5 s.
- **First draft 2.07 s after speech start** (p50, n = 37, was 4.86 s): a human interpreter's lag, but p95 7.67 s, so long sentences still get their first draft late. Option 3 (commit agreed words) and option 4 (incremental MT, #2127) target that tail.
- Remaining gap for ru: asr p50 1.31 s + mt 1.82 s after a 0.83 s vad cut. Option 2 (#2124, earlier clause cut) is the one that attacks the ru p50 directly.

What the first numbers said (build `0aad8f8`, before #2135):
- **We are 2-4x off the target on CPU.** ru p50 7.0 s vs <= 3 s; even en (shorter sentences, faster MT) is 4.1 s. merge adds nothing on these clips (each clip ends in a sentence), so the gap is asr + mt.
- **ASR queueing is the largest single stage once drafts are on.** With `--stream`, ru asr p50 more than doubles (2.22 -> 4.86 s, p95 4.36 -> 9.34 s): draft decodes and final decodes share the same 4 cores, so finals wait behind drafts. Final lines get **15 % slower at p50, 23 % at p95**, outside the +10 % bound of #2123. Drafts must not delay finals (priority / cancel stale draft decodes) before option 1 can count as done.
- **The first draft arrives 4.9 s after speech start** (p50, n = 20), about as late as the final line on short sentences, for the same reason. On CPU, drafts only help sentences longer than about 5 s until option 3 or a draft-yields-to-final rule lands.
- **ru MT p95 is 6 s** (finals) for long sentences; option 4 (incremental MT) and option 2 (shorter units) both target this.

## Options, ranked by expected gain vs. risk

Gains are estimates from the defaults above; each child ticket must prove its number with the baseline script before any default changes.

| # | option | expected gain | risk | ticket |
|---|---|---|---|---|
| 1 | `--stream` drafts in the meeting listener (the GUI already has them) | readable text during the sentence: from "speech end + 4-5 s" to a draft about 1-2 s after speech start | low; on CPU drafts share cores with finals (measured: finals +15 % p50, first draft 4.9 s after speech start) | #2123 |
| 2 | earlier final commit: clause cut for ru (`, ; :`, conjunctions) once the buffer has enough words, shorter meeting `max_wait` | 1-3 s off long sentences | medium: fragment quality; A/B with `fragment_rate.py` + chrF | #2124 |
| 3 | incremental streaming ASR: commit the words two partial decodes agree on (LocalAgreement-2) | 0.5-1.5 s (ASR off the critical path, no wait for 0.6 s silence) | high: CPU cost of repeated decodes, threading | #2126 |
| 4 | incremental MT of the committed prefix (wait-k style, target prefix forced, only the tail generated) | draft MT per pass 1.8 s -> well under 1 s on CPU | medium-high: draft quality, llama.cpp prompt reuse | #2127 |
| 5 | anticipation (guess the rest of the sentence) | none we can bank on | **rejected**: a 1.8B model guessing content shows wrong meaning in a meeting; ru and zh are both mostly SVO, so waiting for a verb is rarely the bottleneck | - |

Order of work: 1 first (largest perceived gain, no default change), then 2 (needs only A/B data), then 3 and 4 as flagged spikes. Out of scope: cloud offload (tlwu stays offline).

### Option 4 status (#2127)
`tlwu --stream --draft-incremental` (or `TLWU_DRAFT_INCREMENTAL=1`, which the GUI drafts also read) turns on incremental draft MT; default off. While the committed source prefix (LocalAgreement) only grows, the raw target prefix that two consecutive drafts agree on is forced as the start of the Hy-MT2 answer (the GGUF chat template is rendered and the prefix appended), so each pass only generates the new tail; a committed source that changed, or nothing committed yet, gives a full translation. Final lines are always translated in full. `scripts/bench/draft_inc_bench.py` (workflow `draft-inc-bench`, report only, table posted on #2127) compares draft MT ms per pass and chrF of the last draft vs. the final line, incremental vs. full.

r2 (first bench, run 46630470772: only 21-29 % faster, chrF -7.7 / -8.4, both outside the Acceptance): `TLWU_DRAFT_INC_POLICY` picks how the forced prefix is chosen: `agree` (default, the r1 behaviour), `clause` (the two drafts' common prefix cut back to its last `，；：`, so fewer early guesses get locked in) or `prev` (the previous draft minus its last N characters, `prev:2`, so prefixes start one pass earlier). The bench compares all of them on the 5 smoke + 20 FLORES-200 devtest sentences per language and the policy that meets both bounds (if any) becomes the default of the flag.
