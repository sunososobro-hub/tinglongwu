# Linux reverse mode (experimental; speak is covered by the Linux e2e job)

> Written on Windows; the Linux speak path is tested in CI (e2e), but real audio hardware is not verified. Expect rough edges.

Reverse mode (you speak Chinese, Russian speech goes into Meet/Zoom) on a CPU-only Linux laptop, e.g. AMD Ryzen 7040:

```
sudo apt install pulseaudio-utils            # pactl (PipeWire: pipewire-pulse already provides it)
pip install llama-cpp-python --only-binary=:all: --extra-index-url https://abetlen.github.io/llama-cpp-python/whl/cpu
tlwu-setup --whisper small --hymt                 # one-time, needs network (Hy-MT2 GGUF, about 1.1 GB)
python -m tinglongwu.reverse.proto --list-mics
python -m tinglongwu.reverse.proto --mic "<your mic substring>" --compute cpu --tts-engine vosk --tts-python /path/to/tts-vosk/bin/python --tts-model /path/to/vosk-model-tts-ru-0.7-multi
```

- On Linux the program creates a virtual microphone automatically (`pactl load-module module-null-sink sink_name=tlwu_sink` + `module-remap-source ... source_name=tlwu_mic`), plays the Russian audio to `tlwu_sink`, and unloads both modules on exit. In Meet/Zoom choose the microphone `tlwu_mic`. `--no-vmic` disables this (then pass `--device <sink substring>`); `--list-speakers` lists output devices. Windows keeps VB-CABLE.
- Voice-over (#2104): `--original-voice N` (0-100, default 0 = off) also loads `pactl load-module module-loopback source=<your --mic> sink=tlwu_sink latency_msec=30` and sets that sink input to N% volume, so Meet/Zoom listeners hear your own voice quietly under the translation. It is unloaded on exit (also Ctrl+C). The listen side records the default speaker's monitor, never `tlwu_sink`, so the loopback does not reach it. Linux virtual mic only: with `--no-vmic`, `--device`, on Windows or macOS it prints one line and is ignored. In `scripts/linux_menu.sh` press V to switch it off / 25% (remembered).
- Your gender for Russian (#2107): `--my-gender male|female|unset` (default `unset` = the translator guesses, as before). With `male` / `female` the speak-side Hy-MT2 prompt gets one line saying the speaker's gender (the model card's contextual form), so first-person past tense matches (`я понял` / `я поняла`); only targets with gendered first-person forms (ru, uk, pl, ...) get the line. `scripts/linux_menu.sh` asks it once the first time speak or meeting mode starts with Russian, shows it in the header and S changes it. `python -m tlwu_eval.gender` (workflow `eval-gender`) measures it.
- Translation is always Hy-MT2 direct (zh -> ru / en / ja / de and back, no pivot through English); it is the only engine. It needs `llama-cpp-python` in the main venv and `tlwu-setup --hymt`; if either is missing the program stops with the install command instead of switching engines. Hy-MT2 runs on CUDA when CUDA is in use (`--compute auto` found a usable GPU, or `--compute cuda`) and the GPU has 2 GB free; otherwise on the CPU.
- CPU expectations: Hy-MT2 takes about 1-1.5 s per sentence on a laptop CPU (0.93 s on an i5-13500, #66), so speech comes out about 4 s after you stop talking (#186); the program prints this at startup. Whisper defaults to `small` without CUDA. `--pause` (= `--end-silence`, 0.3-2.0 s) sets the silence that ends a sentence (lower = audio starts sooner).
- The Russian voice model is **optional and opt-in** (no upstream license): no installer or default setup fetches it. Get it with `tlwu-setup --vosk-tts-ru` (or the menu prompt, y/N, default N, which first prints "Russian voice model license is not stated upstream; download at your own responsibility"). Without it, speaking Russian shows subtitles only and prints how to enable it.
- Speech uses fixed built-in voices on CPU: Vosk-TTS for Russian (`--tts-engine vosk`, voice ids 0-4 via `--speaker`) and Kokoro for English/Japanese (`--tts-engine kokoro`), each in its own venv. There is no reference-audio voice cloning.
