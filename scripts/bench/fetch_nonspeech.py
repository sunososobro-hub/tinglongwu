#!/usr/bin/env python3
"""Dev tool (#1608): download the pinned public non-speech clips for silence_floor_ab.py into DATA/nonspeech.

  python scripts/bench/fetch_nonspeech.py --out DATA

Every file is fetched from a fixed commit and checked against its sha256; a mismatch stops the run. Nothing is committed:
- noise: MS-SNSD (https://github.com/microsoft/MS-SNSD): Office / LivingRoom are DEMAND recordings (its README lists the
  licence), AirConditioner are freesound clips (CC0).
- music, instrumental only: the librosa example recordings (https://github.com/librosa/data, same sha256 as librosa's own
  registry): Kevin MacLeod "Vibe Ace" and "Dance of the Sugar Plum Fairy" (CC-BY 3.0), Brahms "Hungarian Dance no. 5" by
  US Army Strings (public domain).
Does not import tinglongwu: that would install the offline network guard."""
from __future__ import annotations

import argparse
import hashlib
import urllib.parse
import urllib.request
from pathlib import Path

SNSD = "https://raw.githubusercontent.com/microsoft/MS-SNSD/fe61c4ba0d9ac8dd7e23d719cc79f8947e1dc742/"
LIBROSA = "https://raw.githubusercontent.com/librosa/data/d151e0470d92f6bd3c8822e0f255e4376bdf6184/audio/"
# (local name, kind, base URL, path, sha256)
CLIPS = (
    ("office.wav", "noise", SNSD, "noise_train/Office_1.wav",
     "ae8f63a93aafbde6d71db78990a5414ecab6ef2f57d318530e321dad12703791"),
    ("livingroom.wav", "noise", SNSD, "noise_train/LivingRoom_1.wav",
     "489f32e04f16d6a11686ee77950031908bff199e3d528e37fc15753f6678a3e7"),
    ("aircon1.wav", "noise", SNSD, "noise_test/AirConditioner_1.wav",
     "3fe55d7035d7ef2599841738f818dc4463f5ef983eb4b5fefeee153d8caa2110"),
    ("aircon2.wav", "noise", SNSD, "noise_test/AirConditioner_2.wav",
     "82f0e0b3ff00871d5f81466478a953a1164221762779177147750cc3a99c3a7a"),
    ("vibe-ace.ogg", "music", LIBROSA, "Kevin_MacLeod_-_Vibe_Ace.ogg",
     "6c23aed3dd5aa57f2b1652ecab68d15d9b82ad257f54e639eb2880ca09bc118a"),
    ("sugar-plum.ogg", "music", LIBROSA, "Kevin_MacLeod_-_P_I_Tchaikovsky_Dance_of_the_Sugar_Plum_Fairy.ogg",
     "b5c1a3e26310e6618d3c124f458654cd235650fcb9db7d711302644566600484"),
    ("brahms.ogg", "music", LIBROSA, "Hungarian_Dance_number_5_-_Allegro_in_F_sharp_minor_(string_orchestra).ogg",
     "919b48aa4cc66a0357d2cd5728664c5ab8f15c4b3469460df4b59470d35d3e49"),
)


def http_get(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "tlwu-bench/0.1"})
    with urllib.request.urlopen(req, timeout=120) as r:
        return r.read()


def fetch(out: Path, get=http_get, clips=CLIPS) -> Path:
    d = Path(out) / "nonspeech"
    d.mkdir(parents=True, exist_ok=True)
    for name, _kind, base, path, sha in clips:
        dest = d / name
        if dest.exists() and hashlib.sha256(dest.read_bytes()).hexdigest() == sha:
            continue
        data = get(base + urllib.parse.quote(path))
        got = hashlib.sha256(data).hexdigest()
        if got != sha:
            raise SystemExit(f"{name}: sha256 {got} differs from the pin {sha}")
        dest.write_bytes(data)
    return d


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--out", required=True)
    print(fetch(Path(ap.parse_args(argv).out)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
