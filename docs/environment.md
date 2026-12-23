# Environment variables

Every `TLWU_*` variable the code under `src/` reads. Set one in the shell before starting tinglongWu, e.g. `TLWU_DEVICE=cpu tlwu ...` (Linux / macOS) or `$env:TLWU_DEVICE="cpu"` (PowerShell). A command-line flag, when there is one, wins over the variable. `tests/test_environment_doc.py` fails when a variable in `src/` is missing from this page.

## User-facing

### Hardware and threads

| Name | What it changes | Default | Example |
|---|---|---|---|
| `TLWU_DEVICE` | Forces the compute backend for ASR and MT: `cpu`, `cuda` or `vulkan`. `cpu` also skips the Vulkan speed check. | auto: cuda, then vulkan, then cpu | `TLWU_DEVICE=cpu` |
| `TLWU_CPU_THREADS` | CPU thread budget (positive integer). In listen+speak mode it is split between the ASR, MT and TTS parts. | logical CPU count | `TLWU_CPU_THREADS=6` |
| `TLWU_TTS_THREADS` | onnxruntime threads for the Kokoro voice. Set by the app in listen+speak mode; set it yourself to override. | computed from the thread budget | `TLWU_TTS_THREADS=2` |
| `TLWU_CPU_FAST` | Speak mode on CPU: `0` turns off the fast live decode settings. | `1` | `TLWU_CPU_FAST=0` |
| `TLWU_ASR_COMPUTE` | Forces the faster-whisper compute type (for example `int8`, `float16`). | chosen from the device | `TLWU_ASR_COMPUTE=int8` |
| `TLWU_GPU_PACK` | Folder of the installed CUDA GPU pack. | `gpu-pack/` next to the app | `TLWU_GPU_PACK=D:\packs\gpu` |
| `TLWU_VULKAN_PACK` | Folder of the installed Vulkan llama.cpp / whisper.cpp pack. | `vulkan-pack/` next to the app | `TLWU_VULKAN_PACK=/opt/tlwu/vulkan` |

### Files, language and offline mode

| Name | What it changes | Default | Example |
|---|---|---|---|
| `TLWU_MODELS` | Models folder. | per-user models folder (installed app) or `<repo>/models` | `TLWU_MODELS=/data/models` |
| `TLWU_CONFIG_DIR` | Folder of the config file. | per-user config folder | `TLWU_CONFIG_DIR=/tmp/tlwu-cfg` |
| `TLWU_LOG_DIR` | Folder of the log files. | per-user log folder | `TLWU_LOG_DIR=/tmp/tlwu-log` |
| `TLWU_UI_LANG` | Interface language: `en`, `ru`, `zh-TW`, `ja`. Wins over the config key `ui_lang`. | config, then OS locale, then `en` | `TLWU_UI_LANG=ja` |
| `TLWU_OFFLINE` | `1`: no network at all (no update check, no downloads, `tlwu-setup` refuses unless `--online`). | unset (online) | `TLWU_OFFLINE=1` |
| `TLWU_NO_SPLASH` | Any non-empty value hides the startup splash. | unset (splash shown) | `TLWU_NO_SPLASH=1` |
| `TLWU_LISTEN_TIMING` | `0` hides the timing line under each listen-mode line. | `1` (shown) | `TLWU_LISTEN_TIMING=0` |
| `TLWU_PACKS` | Comma list of language packs `tlwu-setup` installs without asking. | ask | `TLWU_PACKS=en,ja` |
| `TLWU_YES` | `1`: `tlwu-setup` answers its questions with the locale default. | unset | `TLWU_YES=1` |

### Listening (meeting) mode

| Name | What it changes | Default | Example |
|---|---|---|---|
| `TLWU_END_SILENCE` | Seconds of silence that end a segment (same as `--end-silence`). Lower = text appears sooner. | 0.6 on CUDA, 0.5 on CPU | `TLWU_END_SILENCE=0.4` |
| `TLWU_PAUSE_SEND` | Pause (seconds) after which a partial sentence is sent on (same as `--pause-send`). | 0.8 (ja 0.5) | `TLWU_PAUSE_SEND=0.6` |
| `TLWU_SEAM_CUT` | `0` / `1` forces the seam cut on or off. | `1` for file input, `0` for live input | `TLWU_SEAM_CUT=0` |
| `TLWU_SPEC_ASR` | `1` starts recognizing during a pause, before the cut (#2319 spike): the result is used when the speaker really stopped, otherwise discarded; `--debug-latency` logs `spec-asr started N used M`. Not with `--stream`. | off | `TLWU_SPEC_ASR=1` |
| `TLWU_DEFAULT_HOTWORDS` | `1`: use the built-in hotword list for every language that has one; `0`: off. | per language | `TLWU_DEFAULT_HOTWORDS=1` |
| `TLWU_HYMT_TEMP` | Sampling temperature of the HY-MT translator; `0` gives repeatable terminology. | the model's sampling default | `TLWU_HYMT_TEMP=0` |

### Speak mode

| Name | What it changes | Default | Example |
|---|---|---|---|
| `TLWU_VAD_PAD` | Seconds of padding around detected speech (>= 0). Lower = audio starts sooner. | 0.1 on CPU, library default 0.4 on CUDA | `TLWU_VAD_PAD=0.2` |
| `TLWU_ENTER_SENDS` | `1`: Enter sends the pending line, anything else discards it (same as `--enter-sends`). | unset: only `y` sends | `TLWU_ENTER_SENDS=1` |
| `TLWU_SEND_COUNTDOWN` | Seconds a line is shown before countdown mode sends it. | 2.0 | `TLWU_SEND_COUNTDOWN=3` |
| `TLWU_AUTO_CONFIRM_TIMEOUT` | Seconds a low-confidence line waits for `y` in auto mode before it is dropped. | 5.0 | `TLWU_AUTO_CONFIRM_TIMEOUT=8` |
| `TLWU_CONFIRM_MAX_PENDING` | Most lines waiting for confirmation at once. | 3 | `TLWU_CONFIRM_MAX_PENDING=5` |
| `TLWU_CONFIRM_MAX_AGE` | Seconds a pending line stays valid. | 30.0 | `TLWU_CONFIRM_MAX_AGE=60` |
| `TLWU_LOW_LOGPROB` | A line whose Whisper average log-probability is below this counts as low confidence. | -1.0 | `TLWU_LOW_LOGPROB=-1.2` |
| `TLWU_LOW_BACK_SCORE` | A back-translation similarity below this counts as low confidence. | 0.35 | `TLWU_LOW_BACK_SCORE=0.3` |

### Speak-mode noise gate (`TLWU_GATE_` prefix)

Each gate limit is read from `TLWU_GATE_<NAME>` every time a segment is checked.

| Name | What it changes | Default | Example |
|---|---|---|---|
| `TLWU_GATE_MIN_DUR` | Shortest segment kept (seconds). | 0.25 | `TLWU_GATE_MIN_DUR=0.4` |
| `TLWU_GATE_MIN_RMS` | Quietest segment kept (RMS). | 0.001 | `TLWU_GATE_MIN_RMS=0.002` |
| `TLWU_GATE_NO_SPEECH` | Highest Whisper no-speech probability kept. | 0.6 | `TLWU_GATE_NO_SPEECH=0.5` |
| `TLWU_GATE_LOGPROB` | Lowest average log-probability kept. | -1.0 | `TLWU_GATE_LOGPROB=-0.8` |
| `TLWU_GATE_COMPRESSION` | Highest compression ratio kept (repetition filter). | 2.4 | `TLWU_GATE_COMPRESSION=2.0` |
| `TLWU_GATE_MIN_CHARS` | Fewest characters kept. | 2 | `TLWU_GATE_MIN_CHARS=3` |

### Ollama engine (`--engine ollama`)

| Name | What it changes | Default | Example |
|---|---|---|---|
| `TLWU_OLLAMA_URL` | Ollama server URL. | `http://127.0.0.1:11434` | `TLWU_OLLAMA_URL=http://192.168.1.5:11434` |
| `TLWU_OLLAMA_MODEL` | Ollama model name (same as `--ollama-model`). | first model installed in Ollama | `TLWU_OLLAMA_MODEL=qwen2.5:7b` |

## Internal, experimental or test-only

Not meant for normal use; behaviour can change without notice.

| Name | What it does | Default |
|---|---|---|
| `TLWU_ALLOW_NET` | `1` disables the offline network guard (tests, debugging). | off |
| `TLWU_ARGS` | Only the placeholder name in `--listen TLWU_ARGS` help text; not read. | n/a |
| `TLWU_ASR_BUDGET_FACTOR` | Per-sentence ASR time budget = factor x audio length. | 3.0 |
| `TLWU_ASR_BUDGET_MIN` | Lower bound of that budget, seconds. | 4.0 |
| `TLWU_ASR_FIT` | `1`: on CPU, the faster-whisper engine encodes a window just longer than the segment instead of a full 30 s. Accuracy effect not measured yet. | off |
| `TLWU_ASR_FIT_MARGIN` | Seconds of silence kept after the speech in that window. | 2.0 |
| `TLWU_ASR_TEMP_PASSES` | Live temperature passes per decode (1..3). | 1 |
| `TLWU_ASR_TOKENS_PER_S` | `max_new_tokens` per second of audio in live mode. | 12 |
| `TLWU_ASR_FIT` | `1`: Vulkan speech recognition encodes only the segment plus 2 s (5 to 30 s) instead of a fixed 30 s window; live use also decodes each segment once, with a token cap. Accuracy not measured yet (#2314). | off |
| `TLWU_ASR_SPLIT` | Label shown in the latency summary for A/B runs. | `-` |
| `TLWU_BOTH` | `1` while listen+speak runs, so the CPU thread budget is split. Set by the app. | unset |
| `TLWU_BUNDLED` | `1` in the packaged app (set by the launcher). | unset |
| `TLWU_MODE` | Process role used by the offline guard (`worker`, ...). Set by the app. | `unknown` |
| `TLWU_INSTANCE_DIR` | Folder for the single-instance lock files. | per-user temp folder |
| `TLWU_DRAFT_INCREMENTAL` | `1` turns on incremental draft translation (#2127, same as `--draft-incremental`). | off |
| `TLWU_DRAFT_INC_POLICY` | Draft policy: `agree`, `clause` or `prev`, optionally `:<rollback>`. | `agree` |
| `TLWU_LA_COMMIT` | `1` turns on the LocalAgreement-2 commit spike (#2126). | off |
| `TLWU_UPDATE_COUNTER` | Base URL of the download counter used by the updater. | none |
| `TLWU_SUMS_SIGNING_KEY` | Release signing key name used by `release.yml`; `selfupdate` verifies against the built-in public key. | n/a |
| `TLWU_WHISPER_ABI` | ABI number inside `tlwu_whisper.cpp`; the Python side keeps `WHISPER_ABI` equal to it. | 1 |
