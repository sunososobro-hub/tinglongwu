# Speak mode: command-line flags

Speak mode (`python -m tinglongwu.reverse.proto`) turns your Chinese speech into spoken Russian / English / Japanese. This page lists the flags that no other doc covers. Run it with `--help` for every flag and the exact text; the source is `src/flow/tinglongwu/reverse/args.py`. For the Linux virtual microphone see [linux-reverse.md](linux-reverse.md).

## Input

| Flag | What it does |
| --- | --- |
| `--input` | Directory of 16 kHz mono zh wavs, or one wav (not needed with `--mic`). |
| `--list-mics` | Print input device names and exit. |
| `--allow-monitor` | Linux: accept "Monitor of <real sound card>" as the mic, to measure latency without speaking. |
| `--max-seg` | Force-cut a sentence after this many seconds if no pause is heard (default 6; lower = less delay). |

## Text cleanup and translation

| Flag | What it does |
| --- | --- |
| `--clean-disfluency` | Remove stutters, repeated words, restarts and fillers before translating (`rules`, or `llm` for an extra Hy-MT2 pass). Off by default. |
| `--qwen` | Accepted and ignored (old launchers still pass it). |

## Voice and output

| Flag | What it does |
| --- | --- |
| `--voice` | Russian Vosk voice by gender (`male` / `female`), picked at startup by pitch. `--speaker N` wins when both are given. |
| `--vosk-python` | With `--to follow`: Python of the Russian voice venv (Vosk or Piper). |
| `--vosk-model` | With `--to follow`: Russian voice model dir (default: installed Piper ru voice). |
| `--follow-langs` | With `--to follow`: spoken languages to prepare, a subset of `en,ru,ja,de` (default `en,ru`). |
| `--follow-file` | With `--to follow`: state file written by `tlwu --lang-file` (default: `tlwu_follow_lang` in the runtime or temp dir). |
| `--out-sr` | Output sample rate (default 48000). |
| `--no-play` | Do not play the synthesized audio. |
| `--no-tts` | ASR + MT only (no TTS subprocess). |
| `--preview-device` | Also play the sent audio on this device (your headphones). Do not pick the device your meeting app plays to. |

## Sending a line

| Flag | What it does |
| --- | --- |
| `--send-mode` | `confirm` (default, y+Enter), `countdown` (auto-send after 2 s) or `auto`. Low-confidence lines always wait for y+Enter. |
| `--no-confirm` | Send automatically, no confirmation step. |
| `--enter-sends` | At the confirm prompt a bare Enter sends (env `TLWU_ENTER_SENDS=1`). |
| `--no-back` | Skip the back-translation shown while confirming (one MT pass less per sentence). |

## Combined window

| Flag | What it does |
| --- | --- |
| `--overlay` | With `--mic`: also show the subtitles in an always-on-top, draggable bar. |
| `--listen` | Listen and speak in one window; everything after it goes to the listen side. Must be the last option. |
| `--speak-device auto\|cpu\|vulkan\|cuda` | Speech recognition backend of the speak side only (#2103; translation stays shared). Not given = the `--compute` device, as before. With `--listen`, the listen side takes its own `--device auto\|cpu\|vulkan\|cuda`; each side's choice is logged as `tlwu: speak ASR = ...` / `tlwu: listen ASR = ...`. Linux menu key D cycles the meeting split. |
| `--no-leak-guard` | Meeting mode (`--listen`): turn off the guards that drop the other side's speech leaking from your headset into the mic (#2118). On by default: a segment whose Whisper language detection puts another language on top (p >= 0.5) is dropped as `other_language=<code>`, and while the other side talks a mic segment less than 6 dB above the measured leak level is dropped as `far_end`; each drop logs `speak gate: dropped 1 segment(s) (<reason>)`. |
