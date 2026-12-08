# Listen in English, read Chinese aloud (for people who cannot see): feasibility

Issue #1932. Owner (2026-11-25, phone): the app should listen to English and read the Chinese translation aloud. This is a written report only; no app code or model is changed, and no child issue is opened (the product window opens them).

**Status of this report.** Section 2 is measured from the repo (the command below prints the counts). Section 3 is a design plus a proposed budget, nothing measured on a phone. Section 1 was completed by #1950 (licences and sizes quoted, pick made).

## 1. Chinese voice for the phone

What exists: the phone reads aloud through sherpa-onnx `OfflineTts` (`mobile/lib/services/tts_worker.dart`, sherpa_onnx 2.0.1 in `mobile/pubspec.yaml`) and plays through `TtsPlayer` (Android AudioTrack). Voice packs today: `tlwu-voice-en` (vits-ljs, 118 MB) and `tlwu-voice-ru` (Supertonic, 145 MB) (`mobile/README.md`). The worker already has a VITS path, so a VITS-format Chinese model needs a new pack layout and no new engine.

Candidates. Archive sizes are GitHub release asset metadata (bytes) of [k2-fsa/sherpa-onnx `tts-models`](https://github.com/k2-fsa/sherpa-onnx/releases/tag/tts-models); rate and speakers come from the [sherpa-onnx VITS model list](https://k2-fsa.github.io/sherpa/onnx/tts/pretrained_models/vits.html). Licences were checked 2026-12-08 on the linked pages; nothing was downloaded or run.

| model | archive size | rate Hz | speakers | licence as published | redistribute in our release pack? |
|---|---|---|---|---|---|
| **vits-melo-tts-zh_en** (zh + en) | 167,006,755 B (167 MB) | 44100 | 1 | `mit` ([model card](https://huggingface.co/myshell-ai/MeloTTS-Chinese)): "This library is under MIT License, which means it is free for both commercial and non-commercial use." The [converted repo](https://huggingface.co/csukuangfj/vits-melo-tts-zh_en/blob/main/LICENSE) ships the MIT LICENSE, "Copyright (c) 2024 MyShell.ai". | **Yes**, keep the copyright and permission notice in the pack |
| sherpa-onnx-vits-zh-ll (zh) | 118,810,709 B (119 MB) | 16000 | 5 | **None**: no licence tag and no LICENSE file ([repo](https://huggingface.co/csukuangfj/sherpa-onnx-vits-zh-ll)); "contributed by the community and trained using [VITS-fast-fine-tuning](https://github.com/Plachtaa/VITS-fast-fine-tuning)" | **No** |
| kokoro multi-lang v1_1 (zh + en), [sherpa package](https://huggingface.co/csukuangfj/kokoro-int8-multi-lang-v1_1/tree/main) | int8 147,052,523 B (147 MB); full 364,855,331 B | not read | many | `apache-2.0` ([model card](https://huggingface.co/hexgrad/Kokoro-82M-v1.1-zh)) | Model yes, but the package bundles `espeak-ng-data` and [espeak-ng](https://github.com/espeak-ng/espeak-ng) is GPL-3.0 |

Pick (owner decision 2026-12-09, issue #1950): **vits-melo-tts-zh_en**. Reasons: explicit MIT licence with redistribution rights; one model reads Chinese and the English words inside Chinese sentences; 44.1 kHz is the clearest of the list; the VITS config path already exists in the worker; no espeak-ng data in the package. Costs: 167 MB is the largest voice pack (the converted repo also has `model.int8.onnx`, 53.5 MB, so a smaller pack may be possible; quality is untested), and English words only work if they are in its lexicon. **The training data and voice source are not published** (no dataset or speaker statement on the model card or the [MeloTTS repo](https://github.com/myshell-ai/MeloTTS)); the MIT licence covers what MyShell published, not the origin of the audio.

Fallback if documented voice data is required: `vits-piper-zh_CN-chaowen-medium` (60,443,846 B; dataset licence CC0 per its [model card](https://huggingface.co/rhasspy/piper-voices/blob/main/zh/zh_CN/chaowen/medium/MODEL_CARD); Chinese only; not tested with our sherpa_onnx 2.0.1). Avoid the Baker-based models (card: "Non-commercial use") and `zh_CN-huayan` (dataset licence "Unknown").

How to finish: C1 below.

## 2. Screen reader (TalkBack)

`grep` counts per screen (run from the repo root; "interactive" is a rough count of tappable widget constructors, "semantics" counts `Semantics(` / `semanticLabel`, "tooltip" counts `tooltip:`; Flutter's `Tooltip` / `tooltip:` gives TalkBack a spoken label, but a bare `GestureDetector` has no button role):

    for f in mobile/lib/ui/*.dart; do printf '%-45s interactive=%s semantics=%s tooltip=%s\n' "$f" "$(grep -cE 'IconButton\(|ElevatedButton|FilledButton|OutlinedButton|TextButton|InkWell\(|GestureDetector\(|SwitchListTile|Switch\(|SegmentedButton|PopupMenuButton|ListTile\(' "$f")" "$(grep -cE 'Semantics\(|semanticsLabel|semanticLabel' "$f")" "$(grep -c 'tooltip:' "$f")"; done

Output at the time of writing:

    mobile/lib/ui/advanced_screen.dart            interactive=3 semantics=0 tooltip=0
    mobile/lib/ui/conversation_sheet.dart         interactive=2 semantics=0 tooltip=0
    mobile/lib/ui/download_screen.dart            interactive=3 semantics=0 tooltip=0
    mobile/lib/ui/history_screen.dart             interactive=5 semantics=0 tooltip=1
    mobile/lib/ui/import_screen.dart              interactive=5 semantics=0 tooltip=0
    mobile/lib/ui/licences_screen.dart            interactive=1 semantics=0 tooltip=0
    mobile/lib/ui/message_screen.dart             interactive=4 semantics=0 tooltip=0
    mobile/lib/ui/pack_install_screen.dart        interactive=5 semantics=0 tooltip=0
    mobile/lib/ui/subtitle_bubble.dart            interactive=0 semantics=0 tooltip=0
    mobile/lib/ui/subtitle_screen.dart            interactive=20 semantics=0 tooltip=5
    mobile/lib/ui/version_label.dart              interactive=0 semantics=0 tooltip=0

No file in `mobile/lib` has a `Semantics` widget or `semanticLabel`. The 5 most important to fix for the listen -> speak path:

1. Start / stop button: `subtitle_screen.dart` `GestureDetector key micButton` (round mic, in a `Tooltip`). Needs `Semantics(button: true, label, onTap)` and a spoken state change ("listening" / "stopped").
2. Mode choice: `SegmentedButton<SubtitleMode>` and the 切換翻譯方式 `PopupMenuButton` in `subtitle_screen.dart`. Selected state must be announced.
3. First-use download: `download_screen.dart` (status text, 重試, 改用行動數據下載) and `message_screen.dart`. Progress and errors are plain `Text`; needs a live region so progress is spoken.
4. Permission line: the pre-dialog line proposed in #1928 (not built yet); it must be a focusable, spoken message with the retry / open-settings buttons labelled.
5. Settings: the 字幕顯示設定 `IconButton` and its `SwitchListTile`s (`subtitle_screen.dart`, `advanced_screen.dart`), plus the live subtitle text itself (new subtitle lines are not announced).

## 3. Overlap and delay

Problem: the English audio keeps playing while the Chinese voice speaks. Options:

- **Earphone-only**: read the translation only when a headset is connected; the original plays on the speaker or in the video. Simplest, hard to confuse, but not for phone-speaker use.
- **Duck the video**: request transient audio focus with "may duck" so the other app lowers its volume while the voice speaks (Android `AudioManager.requestAudioFocus`; the app does not request audio focus today, `TtsPlayer.kt`/AudioTrack only). Works for most players; some apps ignore ducking.
- **Between sentences**: queue a sentence and speak it in the next VAD silence, never over speech; delay grows with long sentences.

Proposal: earphone-only by default, duck when no headset, and queue so one sentence never overlaps another (`TtsPlayer.play` today replaces what is still playing, so a long Chinese sentence is cut by the next one; a queue is needed).

Existing latency, `docs/latency.md` (desktop PC with RTX 3050, 2026-11-12, smoke runs n=3 to 6, indicative only): end of speech -> subtitle shown 1.69 to 2.90 s for English listen; speak path 2.34 s with first TTS audio 0.41 s. These are not phone numbers.

Proposed budget (a proposal, not a measurement): end of speech -> start of Chinese speech at most **3.0 s at p50 and 4.5 s at p90** on a mid-range phone. How to measure on a phone: play a clip with known end-of-speech times (a WAV with a click marker) into the mic, log timestamps in the app at VAD end, translation done and `TtsPlayer.play` started, run at least 30 utterances (rules section 20: at least 10 baseline runs before it becomes acceptance), report p50 / p90.

## Child issues (not opened)

- C1 Why: licence and size of the zh voice are unverified. Goal: pick the zh TTS model. Acceptance: licence text and archive size of the 3 candidates quoted with links, one pick, redistribution OK. Verify: links open.
- C2 Why: no zh voice on the phone. Goal: `tlwu-voice-zh` pack (manifest, layout, download) using the VITS path. Acceptance: pack imports, a zh sentence plays on a phone. Verify: `cd mobile && flutter test` plus a device check.
- C3 Why: TalkBack cannot operate the start button. Goal: Semantics on the 5 controls in section 2. Acceptance: the grep command shows semantics > 0 on those screens and a widget test finds the labels. Verify: `flutter test`, TalkBack on a phone.
- C4 Why: translations overlap the original audio. Goal: headset detection, audio-focus ducking and a speech queue in `TtsPlayer`. Acceptance: two sentences never play at once (unit test); the video volume drops while speaking. Verify: device check.
- C5 Why: the new listen -> speak mode needs a latency budget. Goal: add the phone latency log and measure. Acceptance: p50 / p90 over at least 30 utterances against the 3.0 / 4.5 s proposal. Verify: the log in the PR.
