"""#2103: the speak side's ASR backend (--speak-device), so meeting mode can put each side on its own backend.

--speak-device not given: today's path, faster-whisper on the --compute device (never Vulkan).
cpu / cuda: faster-whisper there (cuda that cannot load -> CPU with the usual warning, device.resolve_device).
auto: the listen side's order (cli.live_recognizer): cuda > whisper.cpp Vulkan when the pack has the whisper.cpp build
and the ggml model for --whisper is downloaded (and the speed check did not pick the CPU) > cpu.
vulkan: whisper.cpp Vulkan when the Vulkan pack and loader are there, like TLWU_DEVICE=vulkan; a Vulkan init failure or a
missing ggml model falls back to the CPU with one line (asr_vulkan.select_recognizer), never an error.
shared (#2116): one whisper.cpp Vulkan model for both meeting sides behind one priority queue (asr_shared); a failed
load -> the CPU for both sides with one line."""
from __future__ import annotations

import os
import sys

CHOICES = ("auto", "cpu", "vulkan", "cuda", "shared")


def speak_recognizer(a, mdir, dev: str, live: bool, *, env=None, cuda=None, vulkan=None, ready=None, allowed=None,
                     select=None, cpu_factory=None, vulkan_factory=None, say=None, shared_load=None):
    """Build the speak side's recognizer. Returns (recognizer, backend used: "cpu" | "cuda" | "vulkan")."""
    env = os.environ if env is None else env
    say = say or (lambda m: print(m, file=sys.stderr, flush=True))
    fast = live and env.get("TLWU_CPU_FAST", "1") != "0"
    if cpu_factory is None:
        from ..asr import FasterWhisperRecognizer

        def cpu_factory(device):
            return FasterWhisperRecognizer(mdir, a.whisper, a.src, device, fast=fast, live=live)
    choice = getattr(a, "speak_device", None)
    if choice is None:  # flag not given: unchanged
        rec = cpu_factory(dev)
        return rec, getattr(rec, "device", dev)
    if choice == "cpu":
        return cpu_factory("cpu"), "cpu"
    if choice == "shared":  # #2116: the listen side (--device shared) gets the same model
        from .. import asr_shared

        return asr_shared.side_recognizer("speak", mdir, a.whisper, a.src, cpu_factory=cpu_factory, say=say,
                                          load=shared_load, live=live)
    from .. import asr_vulkan, mt_backend, vulkan_probe

    if cuda is None:
        from ..device import resolve_device

        cuda = lambda: resolve_device("cuda" if choice == "cuda" else "auto", warn=say) == "cuda"  # noqa: E731
    has_cuda = bool(cuda())
    if choice == "cuda":
        rec = cpu_factory("cuda" if has_cuda else "cpu")
        return rec, getattr(rec, "device", "cuda" if has_cuda else "cpu")
    vulkan = vulkan or mt_backend.vulkan_available
    ready = ready or asr_vulkan.vulkan_ready
    allowed = allowed or (lambda: vulkan_probe.vulkan_allowed(env))
    vk = bool(vulkan())
    if choice == "vulkan":
        use_vk, env = vk, dict(env, TLWU_DEVICE="vulkan")  # this side only: the process env is left as it is
        if not vk:
            from ..vulkan_hint import fallback_line

            say(fallback_line(mt_backend.forced_vulkan_unavailable(
                mt_backend.vulkan_pack_dir(warn=lambda m: None), env=env) or "no_loader", use="ASR"))
    else:
        use_vk = vk and bool(ready(mdir, a.whisper)) and bool(allowed())
    if vulkan_factory is None:
        def vulkan_factory():
            return asr_vulkan.WhisperCppVulkanRecognizer(mdir, a.whisper, a.src, live=live)
    rec, backend = (select or asr_vulkan.select_recognizer)(
        mdir, a.whisper, a.src, cuda=has_cuda, vulkan=use_vk, env=env, warn=say,
        cpu_factory=cpu_factory, vulkan_factory=vulkan_factory)
    if backend != "vulkan":
        backend = getattr(rec, "device", backend)  # a CUDA load may have fallen back to the CPU
    return rec, backend
