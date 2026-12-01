"""#2116: meeting mode option D, both sides on ONE whisper.cpp Vulkan model behind one priority queue. No hardware:
the backend is a fake with a fixed per-call cost; the queue is driven with step() where order matters."""
from __future__ import annotations

import threading
import time
from pathlib import Path

import numpy as np
import pytest

from tinglongwu import asr_shared, cli
from tinglongwu.reverse.args import build_parser
from tinglongwu.reverse.speak_asr import speak_recognizer

AUDIO = np.zeros(1600, dtype=np.float32)


class FakeBackend:
    """whisper.cpp call shape; every call costs `cost` seconds and records (language, start, end)."""

    def __init__(self, cost=0.0):
        self.cost = cost
        self.calls = []
        self.busy = 0
        self.overlap = False
        self.loads = 0

    def transcribe(self, audio, language):
        self.busy += 1
        self.overlap = self.overlap or self.busy > 1
        t0 = time.perf_counter()
        if self.cost:
            time.sleep(self.cost)
        self.busy -= 1
        self.calls.append((language, t0, time.perf_counter()))
        return (f"text-{language}", language or "en", 0.0, -0.1)


@pytest.fixture(autouse=True)
def _fresh():
    asr_shared.reset()
    yield
    asr_shared.reset()


def _drain(shared):
    out = []
    while (r := shared.step()) is not None:
        out.append(r)
    return out


def test_shared_asr_final_goes_before_a_draft():
    q = asr_shared.SharedASR(FakeBackend(), start=False)
    q.enqueue("speak", AUDIO, "zh", final=False)
    q.enqueue("listen", AUDIO, "en", final=True)  # the other side's speaker just stopped
    assert [(r.side, r.final) for r in _drain(q)] == [("listen", True), ("speak", False)]


def test_shared_asr_fifo_within_a_side_and_no_starvation_either_way():
    q = asr_shared.SharedASR(FakeBackend(), start=False)
    sent = {"speak": [q.enqueue("speak", AUDIO, "zh") for _ in range(4)],
            "listen": [q.enqueue("listen", AUDIO, "en") for _ in range(4)]}
    got = _drain(q)
    sides = [r.side for r in got]
    assert sides == ["speak", "listen"] * 4  # never two of one side while the other waits
    for side in ("speak", "listen"):
        assert [r for r in got if r.side == side] == sent[side]


def test_shared_asr_drafts_never_starve_behind_finals():
    q = asr_shared.SharedASR(FakeBackend(), start=False)
    q.enqueue("listen", AUDIO, "en", final=False)
    for _ in range(3):
        q.enqueue("speak", AUDIO, "zh", final=True)
    sides = [r.side for r in _drain(q)]
    assert sides[:2] == ["speak", "listen"]  # the draft waits behind exactly one speak segment


def test_shared_asr_both_sides_at_once_wait_at_most_one_other_request():
    cost = 0.1
    be = FakeBackend(cost)
    q = asr_shared.SharedASR(be)
    waits = {"speak": [], "listen": []}
    barrier = threading.Barrier(2)

    def side(name, lang):
        barrier.wait()
        for _ in range(4):
            t = time.perf_counter()
            assert q.submit(name, AUDIO, lang)[0] == f"text-{lang}"
            waits[name].append(time.perf_counter() - t - cost)  # time not spent on its own decode

    ts = [threading.Thread(target=side, args=a) for a in (("speak", "zh"), ("listen", "en"))]
    for t in ts:
        t.start()
    for t in ts:
        t.join(10)
    q.close()
    assert not be.overlap  # one decode at a time on the shared model
    assert len(be.calls) == 8
    assert max(w for ws in waits.values() for w in ws) < cost * 1.6  # one other request, plus scheduling slack


def test_shared_asr_per_side_settings_reach_the_recognizer_and_model_loads_once():
    be = FakeBackend()
    loads, said = [], []

    def load(mdir, size):
        loads.append(size)
        return be

    cpu = lambda device: pytest.fail("no CPU fallback expected")  # noqa: E731
    sp, b1 = asr_shared.side_recognizer("speak", Path("/m"), "small", "zh", cpu_factory=cpu, load=load,
                                        say=said.append)
    li, b2 = asr_shared.side_recognizer("listen", Path("/m"), "small", "auto", cpu_factory=cpu, load=load,
                                        say=said.append, candidates=["en", "ja"])
    assert (b1, b2) == ("vulkan", "vulkan")
    assert loads == ["small"] and said == [asr_shared.SHARED_LINE]
    assert sp.transcribe(AUDIO).text == "text-zh"
    assert li.transcribe(AUDIO).text == "text-None"  # auto + candidates: whisper.cpp detects, per request
    assert sp.partial(AUDIO).text == "text-zh"
    assert [c[0] for c in be.calls] == ["zh", None, "zh"]


def test_shared_asr_failed_load_is_cpu_for_both_with_one_warning():
    said, built = [], []

    def load(mdir, size):
        raise RuntimeError("no ICD")

    def cpu(device):
        built.append(device)
        return object()

    for side in ("speak", "listen"):
        _, backend = asr_shared.side_recognizer(side, Path("/m"), "small", "zh", cpu_factory=cpu, load=load,
                                                say=said.append)
        assert backend == "cpu"
    assert built == ["cpu", "cpu"]
    assert len(said) == 1 and "using CPU for ASR" in said[0]


def test_shared_asr_flags_route_both_sides_to_the_one_model():
    be = FakeBackend()
    loads = []

    def load(mdir, size):
        loads.append(size)
        return be

    a = build_parser().parse_args(["--mic", "--to", "ru", "--speak-device", "shared"])
    a.whisper = "small"
    _, sb = speak_recognizer(a, Path("/m"), "cpu", True, env={}, say=lambda m: None, shared_load=load,
                             cpu_factory=lambda d: pytest.fail("cpu"))
    la = cli.parse_args(["--device", "shared"])
    la.model = "small"
    lrec, lb = cli.live_recognizer(la, Path("/m"), "cpu", say=lambda m: None, shared_load=load)
    assert (sb, lb) == ("vulkan", "vulkan") and loads == ["small"]
    assert cli.vulkan_ladder(la, Path("/m"), None, None, lb) == {"installed": []}  # never swapped mid-meeting
