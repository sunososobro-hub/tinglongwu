"""#2158: every Piper voice the setup manifest can download is named in THIRD_PARTY_NOTICES.md."""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MANIFEST = ROOT / "src" / "system" / "tinglongwu_setup" / "manifest.json"
NOTICES = ROOT / "docs" / "THIRD_PARTY_NOTICES.md"


def _voices(manifest):
    return sorted(k[len("piper-"):] for k in manifest if k.startswith("piper-"))


def _missing(manifest, notices_text):
    return [v for v in _voices(manifest) if v not in notices_text]


def test_every_manifest_piper_voice_has_notice():
    manifest = json.loads(MANIFEST.read_text("utf-8"))["models"]
    assert _voices(manifest), "manifest lists no piper voices"
    assert _missing(manifest, NOTICES.read_text("utf-8")) == []


def test_missing_voice_is_detected():
    assert _missing({"piper-xx_XX-nobody-medium": {}}, "no voices here") == ["xx_XX-nobody-medium"]
