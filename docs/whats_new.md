# What's new

The release notes' **What's new** comes from this file (#589). The bump PR (`release: bump __version__ to X.Y.Z`)
adds a `## vX.Y.Z` section on top with at most 3 plain-language bullets about what users notice (no PR or issue
numbers, no `TODO`). `auto-release.yml` does not merge the release PR until the section for `__version__` exists,
and a release without it stays a draft.

<!-- newest first; example:
## v1.2.3
- Subtitles appear faster on laptops without an NVIDIA card.
-->

## v0.5.22
- GigaAM keeps common English tech words and spelled-out acronyms in Russian speech.
- The speed tag on the live page now matches the speed check's verdict.

## v0.5.21
- Optional GigaAM v3 recognizer for clearer Russian, with a switch in the window when the source is Russian.
- Refreshed window: one language control, an offline badge, the version next to the name and icons on the main buttons.
- The live page shows speed and live tags.

## v0.5.20
- Seam cut off by default on the live path.

## v0.5.19
- Run the keep-up check when a bigger recognizer is picked.
- Linux menu says where models were looked for.
- Plain-language recognizer choice.

## v0.5.18
- Segment seam trimming on by default.
- Ru_meeting_ab --device vulkan and RTF report.
- Opt-in overlap-free segment seams (TLWU_SEAM_CUT=1).

## v0.5.17
- Ru meeting ASR breakdown: missed / extra words by cause (child 1 tool).
- A completed newer run no longer blocks the macOS no-runner re-run.
- Speaker_id default-on after the gate passed 10 of 10.

## v0.5.16
- MacOS no-runner cancels no longer turn e2e / install-test / install-clean red.
- Run_pwsh retries a pwsh abort.
- Hy-MT2 sends zh-source term lines for any target (zh->en reproduce).

## v0.5.15
- Speak mode can now translate into German, with a German voice (install it with tlwu-setup --piper-de).
- Coughs are no longer picked up and translated in speak mode.
- Live draft subtitles (--stream) no longer slow down the final subtitle lines.

## v0.5.14
- Meeting mode no longer translates the other side's voice when it leaks from your headset into your mic (turn off with --no-leak-guard).
- Meeting mode can now show live draft subtitles for the other side with --stream.

## v0.5.13
- Meeting mode lets you pick the speech-recognition engine for each side, and both sides can share one GPU model.
- On Linux, --original-voice keeps your own voice quietly under the translation on the virtual mic.
- Russian first-person phrases now match the speaker's gender with --my-gender.

## v0.5.12
- Russian-to-English translation quality is now checked automatically before each release.

## v0.5.11
- Speak mode can now clean up filler words (um, uh, repeats) before translating, with --clean-disfluency (off by default).
- Auto mode no longer stalls later lines while waiting for you to confirm a low-confidence line.
- English speech says engineering acronyms correctly, and --voice never picks up its own voice output.

## v0.5.10
- Release notices on fixed issues are posted more reliably and stop cleanly when time runs out.

## v0.5.9
- Assert draft on/off latency with a margin from 11 baseline runs.
- Close tts_worker dup-ed stdout file at exit.
- Busy starts load processes with a spawn context.

## v0.5.8
- Collision ledger counts touch-up pushes, not commits.
- Ledger ticket-supply line and independent tickets in s-split / rules.
- Per-folder OWNERS files read by merge gate and triage.

## v0.5.7
- Cleaner main window: one toolbar, a one-row bottom bar and settings in plain words, with technical details behind a switch.
- The phone downloads its base models by itself instead of showing "Models missing".
- Clearer GPU / Vulkan offers that skip NVIDIA cards and wait while other downloads run.

## v0.5.6
- Background download of the GPU pack, and a clearer GPU speed check that names a missing Vulkan driver.
- Russian speech: better translation using the previous line as context and built-in tech term tables.
- Fixed a stale draft subtitle line staying on screen after a correction.

## v0.5.5
- GUI update check on Linux and git-checkout macOS.
- Live sessions use the whisper.cpp Vulkan ASR engine on AMD / Intel GPUs.
- Credit outside reporters lewis0731 and chengchihchen3-art in README.

## v0.5.4
- Updating on Windows no longer fails when cleaning up old log files after a good update.
- Korean speech accuracy is now measured by character error rate, a fairer score for Korean.
- The README now links the guide for using a glossary with AI translation.

## v0.5.3
- Meeting notes can now pop out into their own movable window.
- Mac: the app gets a Launchpad launcher and a menu item to open the window.
- Installer safety update: a vulnerable setup tool version was replaced.

## v0.5.2
- Upgrading the app now works reliably: the update no longer fails halfway when swapping the app files, and old program folders are cleaned up.
- If the GPU speech model fails while listening, the app falls back to CPU instead of stopping.
- Linux: the installer adds a desktop shortcut and ends on the app window.

## v0.5.1
- Phones: when a translation comes back in the wrong writing system, the app now retries it automatically instead of showing the garbled line.
- The phone app now shows the same version number as the desktop app.

## v0.5.0
- New "Use GPU: Auto / Off" setting under Advanced: the app picks GPU or CPU by itself, and if the GPU check fails on first start it switches to CPU and tells you in one line.
- A last word said after a short pause now joins its sentence instead of showing up as a line of its own.
- Phones: language packs can now be downloaded with one tap inside the app.

## v0.4.11
- While listening, the line you heard now shows up right away in its place, and its translation fills in a moment later.
- The listen window shows which audio source it is using and tells you when the microphone hears only silence.
- Faster PCs: the app now offers a one-click GPU speed-up pack, and Windows shortcuts no longer open an extra Terminal tab.

## v0.4.10
- Live listening now warms up speech recognition before it says "ready", so the first subtitles of a session no longer arrive late.
- Two-way mode on phones is less sensitive: quiet, short background speech no longer turns into chat bubbles.
- Downloading the Whisper speech model now works behind company proxies that block Hugging Face's file listing.

## v0.4.9
- Long talks: subtitles keep up better, with no stretch of more than 10 seconds without a subtitle while speech is still being processed.
- Phone two-way mode: short filler-only sounds (like "um") no longer show up as lines, while short yes-words such as ага, угу, ええ and 어 are kept.

## v0.4.8
- Uninstalling with --purge now removes only tinglongWu's own model files; other apps' files in the same models folder are kept.
- For people working on the source code: opening it with Claude Code no longer writes anything to your computer's settings; if an older version left changes behind, it tells you how to undo them.

## v0.4.7
- Russian meetings: more word forms of common tech terms (past, future, reflexive and plural forms) now get the right translation.
- For people working on the source code: opening it with Claude Code no longer changes your computer-wide git settings, and it undoes what an earlier version changed.

## v0.4.6
- On a fresh install, Start now just listens: it no longer asks you to set up a virtual microphone first.
- Subtitles in the original language show up right after installing, while the translation model finishes downloading in the background.
- Long listening sessions no longer fall further and further behind on a busy computer.

## v0.4.5
- Quiet speech is no longer thrown away before recognition (only true digital silence is skipped), and the words right after a pause are no longer cut off.
- Fewer dropped words on computers where tlwu may only use a few CPU cores: it now plans its work for the cores it is actually allowed to use.
- Installing on a Mac is faster: the translation engine now builds in the background while the models download.

## v0.4.4
- Live subtitles no longer lose words when speech recognition falls behind: the audio keeps being captured, the status shows how many seconds behind it is, and translation waits so recognition can catch up.
- A new subtitle history keeps past sessions on this computer only and deletes them after 30 days.
- Face-to-face mode keeps one speaker label across short, noisy sentences, reads aloud in one voice for the other person's language, and its language sheet shows which language packs are installed.

## v0.4.3
- CPU mode is much faster on laptops without a graphics card: speech recognition and translation no longer fight over the same cores, so a line no longer takes 7–8 seconds while you keep listening.
- Face-to-face mode: each person's speech is now translated into the other person's language automatically.

## v0.4.1
- Translate to now also offers 日本語, 한국어, Español, Français, Deutsch, ไทย, Tiếng Việt and Bahasa Indonesia, and Hindi can be picked as an experimental source language.
- The 情境 (scenario) row is now a single dropdown.

## v0.4.0
- Listen to sound in the room, not only what the computer plays: pick a microphone (Advanced > Microphone (room sound)) to get live subtitles for a lecture or an in-person meeting.
- The settings window keeps its taller size in the one-column layout, so no setting is cut off when you make it narrow.
- In the Windows menu, pressing Enter at the microphone question now just keeps the default instead of printing a usage line.

## v0.3.8
- Subtitles can label who is speaking (a small add-on pack downloads only when you turn it on), and a new 情境 row lets you pick meeting or video.
- The mic now follows your Windows default device, and speak mode holds back more background noise.
- The setup wizard and app speak 繁體中文, 简体中文, 日本語 and Русский, and the settings window can be resized and wraps to one column when narrow.

## v0.3.7
- New chat-style main window: the other side on the left, you on the right, with the original words in small text under each line; one big Start button.
- A mic on/off button (like mute in Meet), and one click shows the subtitles floating over a video.
- Settings now use plain words, with the technical options folded away under Advanced. Speak on Windows is still experimental.

## v0.3.6
- Speak mode no longer sends keyboard or background noise as made-up sentences: unclear lines are held back and shown greyed.
- A "Wrong translation" button on each subtitle line and a "Copy AI prompt" entry in the Help menu make reporting a problem one click.
- Updates are quieter (asked at most once a day, installed at the next launch), and names in the app show as languages, not codes.

## v0.3.5
- The first screen now just asks Listen or Speak and the other side's language; everything else sits under Advanced and a File / Settings / Help menu.
- Speak mode waits for your OK before sending by default, and speak setup can install the virtual audio cable in one click.
- On computers without an NVIDIA card, the app picks lighter settings automatically and marks models that are too heavy; setup progress now shows real download sizes live.

## v0.3.4
- Setup now pre-selects the English and Chinese language packs, and Korean is on the language page, so the first run works without picking packs by hand.
- Language pack downloads resume after an interruption instead of starting over, and each file is checked before use.
- Speak mode no longer offers a made-up subtitle-credit line when the room is silent.
