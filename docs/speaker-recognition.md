# Speaker recognition: survey and choice (#2234 child 1)

## What the repo does today
- Setting `speaker_id` (GUI "標示說話者", CLI `--speakers`): GUI default **on** since #2240 (gate below passed 10 of 10, eval-diarization run 48340273701); the toggle shows on only once the speaker pack is downloaded, and when off or missing, sherpa-onnx and the speaker model are never loaded (`src/core/tinglongwu/settings.py`). The CLI stays opt-in (`--speakers`).
- Model: 3D-Speaker CAM++ `3dspeaker_speech_campplus_sv_zh_en_16k-common_advanced.onnx` (Apache-2.0, 28.3 MB, zh + en training data), run by `sherpa-onnx` 2.0.1 (hash-pinned in `requirements/requirements-speaker.txt`, fetched by `tlwu-setup --speaker-model`; #219 / #220). CN-Celeb models are banned (non-commercial data).
- Per finished sentence, `speaker_embed.SpeakerLabeler` computes one embedding (1 thread) and `speakers.SpeakerClusterer` assigns it online by cosine to running centroids: `說話者1`, `說話者2`, ... or `?` for sentences under 1 s with no previous speaker. Short sentences (< 2 s) join at 0.40; clusters closer than 0.65 merge into the older label (#1256 sweep, numbers in `speakers.py`).
- Meeting mode: lines from the far side are labelled "◀ Them"; with speaker labels on, the label or the user-given name replaces "Them" (`fmt.py`, #384). The GUI shows labels as round avatars, renames are kept in a name book and saved into the transcript (#2212); `--save` files carry the labels and `scripts/eval_diarization.py --transcript` replays them.
- Evaluation: `scripts/eval_diarization.py` (accuracy with optimal 1:1 mapping, p50 seconds per sentence; owner targets 85 % / 0.05 s, #219) runs in `eval-diarization.yml` on LibriSpeech / VCTK readers; `bench-cpu-ab.yml` replays a 30 min multi-speaker FLEURS meeting with labels on (#1264).

So the parent's child 2 (opt-in flag, labels in the GUI avatar and the saved transcript) already exists on dev; what is missing is child 3 (a public synthetic two-speaker set + a default-on gate).

## Options measured
`python scripts/bench_speaker_options.py --tts-dir vits-vctk --model <onnx> ... --sids 0,10` synthesizes 16 meeting lines with public VCTK TTS voices (sherpa-onnx `tts-models/vits-vctk`, CC-BY-4.0; no private audio) and times each embedding at 1 thread, pinned to one core (`taskset -c 0`, Intel Xeon 2.3 GHz cloud vCPU, no GPU; the 4-core low-end baseline runs the embedding on one of its cores while ASR / MT use the rest). Accuracy uses the shipped clusterer defaults and the best point of the #1256 grid. Models are the sherpa-onnx `speaker-recongition-models` release.

2 voices (sids 0, 10), 16 lines, 14 scored (>= 1 s):

| model | MB | p50 ms | p95 ms | RTF | acc, shipped thresholds | labels | best grid acc |
|---|---|---|---|---|---|---|---|
| 3D-Speaker CAM++ zh_en (shipped) | 28.3 | 32.5 | 50.6 | 0.0132 | 100.0 | 2/2 | 100.0 |
| 3D-Speaker ERes2Net base zh-cn | 39.6 | 85.3 | 143.7 | 0.0365 | 100.0 | 2/2 | 100.0 |
| WeSpeaker ResNet34 VoxCeleb (en) | 26.5 | 78.3 | 143.3 | 0.0337 | 100.0 | 2/2 | 100.0 |
| NeMo TitaNet small (en) | 40.3 | 28.5 | 46.6 | 0.0115 | 100.0 | 2/2 | 100.0 |

4 voices planned (sids 0, 10, 40, 80), 3 had lines >= 1 s:

| model | p50 ms | p95 ms | acc, shipped thresholds | labels | best grid acc |
|---|---|---|---|---|---|
| CAM++ (shipped) | 30.6 | 45.6 | 100.0 | 3/3 | 100.0 |
| ERes2Net base | 82.5 | 123.9 | 78.57 | 2/3 | 100.0 |
| WeSpeaker ResNet34 | 68.2 | 105.5 | 100.0 | 3/3 | 100.0 |
| TitaNet small | 26.3 | 41.9 | 100.0 | 3/3 | 100.0 |

Clean TTS voices are an easy case, so these accuracies are an upper bound; the harder real-speech numbers stay the #1256 LibriSpeech / VCTK runs (99.00 with the shipped thresholds on 8 readers).

## Long sessions with 6-10 speakers (#2408, report only)
`scripts/bench/speaker_sessions.py` lays LibriSpeech readers out as 9-36 min meetings, cuts them with the listen Segmenter and labels every line (job `sessions` in `eval-diarization.yml`). Baseline with the shipped clustering, mean of 3 sessions, run 53276126534:

| condition | labels / speakers (6, 8, 10) | one-line labels | lines under a mixed label % | wrong-person lines % |
|---|---|---|---|---|
| clean sentences | 1.06, 1.04, 1.03 | 0.3, 0.3, 0.3 | 0, 0, 0 | 0, 0, 0 |
| + 30-60 s pauses | 1.06, 1.04, 1.03 | 0.3, 0.3, 0.3 | 0, 0, 0 | 0, 0, 0 |
| + level / band / noise changes | 1.28, 1.38, 1.30 | 0.7, 2.0, 2.3 | 0, 0, 0 | 0, 0, 0 |
| + short replies, interjections | 2.22, 2.42, 2.17 | 6.3, 10.3, 10.3 | 0.9, 0, 0.3 | 0.3, 0, 0.2 |
| quick turns (0.2-1 s apart) | 1.11, 1.25, 1.23 | 0.7, 1.7, 2.0 | 30.0, 13.5, 28.3 | 1.0, 0.7, 2.4 |
| all but quick turns | 2.72, 3.12, 3.87 | 7.3, 13.7, 24.3 | 1.2, 2.1, 3.6 | 0.5, 0.8, 1.1 |
| all | 1.83, 2.21, 2.30 | 4.0, 8.3, 11.0 | 28.0, 34.7, 57.4 | 2.4, 3.0, 4.6 |

Short replies cause most of the extra labels, changing audio adds to them, a pause by itself does nothing. People get mixed mainly when turns follow each other so closely that the Segmenter puts two people on one line. "Mixed" counts a whole label as soon as one line of it is somebody else's, so read it together with the wrong-person lines. Limits: English read speech, short replies cut from sentences, synthetic noise.

## Choice
Keep **CAM++ via sherpa-onnx** (already shipped). It is as fast as TitaNet small (about 31 ms per sentence, RTF 0.013 on one core, 2.5x cheaper than ERes2Net / ResNet34), the smallest file but one, Apache-2.0, trained on Chinese + English (the app's main languages; TitaNet and ResNet34 are English VoxCeleb), works with the shipped thresholds without retuning, and adds no new dependency.

Numbers child 3 must meet before `speaker_id` becomes default-on: label accuracy >= 85.00 with label count <= 1.5x the true speakers on the synthetic two-speaker set and on the existing LibriSpeech set (`eval-diarization.yml`), and embedding p50 <= 50 ms per sentence at 1 thread (#219 target 0.05 s) on the 4-vCPU CI runner, `passes in 9 of 10 runs` (rules section 20).
