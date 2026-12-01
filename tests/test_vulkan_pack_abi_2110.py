"""#2110: a Vulkan pack is accepted by its ABI key (abi.txt), not by an exact app version, so a dev checkout one patch
ahead of the latest release keeps its iGPU pack; an incompatible pack is still refused with one line."""
from __future__ import annotations

import hashlib
import io
import json
import re
import urllib.error
import zipfile
from pathlib import Path

from tinglongwu import __version__, mt_backend
from tinglongwu_setup import resume, selfupdate, vulkan_pack

REPO = Path(__file__).resolve().parent.parent


def _pack(root: Path, version=None, abi=None) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / "libllama.so").write_bytes(b"x")
    if version is not None:
        (root / "version.txt").write_text(version + "\n")
    if abi is not None:
        (root / "abi.txt").write_text(abi + "\n")
    return root


def _minor_behind() -> str:
    major, minor, _ = __version__.split(".")[:3]
    return f"{major}.{int(minor) + 1}.0"


def test_same_abi_is_accepted_whatever_the_version(tmp_path):
    d = _pack(tmp_path / "p", "0.0.1", mt_backend.ABI)
    assert mt_backend.vulkan_pack_dir(d, warn=lambda m: (_ for _ in ()).throw(AssertionError(m))) == d.resolve()


def test_different_abi_is_refused_with_one_line_naming_both_keys(tmp_path):
    d = _pack(tmp_path / "p", __version__, "llama-cpp-python-0.0.1")
    lines = []
    assert mt_backend.vulkan_pack_dir(d, warn=lines.append) is None
    assert len(lines) == 1
    assert "llama-cpp-python-0.0.1" in lines[0] and mt_backend.ABI in lines[0] and "--vulkan-pack" in lines[0]


def test_old_pack_without_abi_is_accepted_on_the_same_major_minor(tmp_path):
    major, minor = __version__.split(".")[:2]
    d = _pack(tmp_path / "p", f"{major}.{minor}.0")  # a pack of an earlier patch release
    assert mt_backend.vulkan_pack_dir(d, warn=lambda m: (_ for _ in ()).throw(AssertionError(m))) == d.resolve()


def test_old_pack_without_abi_is_refused_on_another_minor(tmp_path):
    d = _pack(tmp_path / "p", _minor_behind())
    lines = []
    assert mt_backend.vulkan_pack_dir(d, warn=lines.append) is None
    assert len(lines) == 1 and _minor_behind() in lines[0] and __version__ in lines[0]


def test_abi_constant_is_the_llama_pin_the_pack_builder_writes():
    pin = re.search(r"^llama-cpp-python==([\w.]+)", (REPO / "requirements/requirements-llama-cpu.txt").read_text(), re.M)
    assert mt_backend.ABI == f"llama-cpp-python-{pin.group(1)}"


# --- tlwu-setup --vulkan-pack on a version with no release -------------------------------------------------------

ABI = "llama-cpp-python-9.9.9"


def _zip(path: Path, abi=None, version="0.5.11") -> bytes:
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("libllama.so", b"x")
        z.writestr("version.txt", version + "\n")
        if abi:
            z.writestr("abi.txt", abi + "\n")
    return path.read_bytes()


class Releases:
    def __init__(self, tmp_path, zips: dict[str, bytes]):
        self.zips, self.fetched = zips, []
        self.listing = [{"tag_name": f"v{v}", "prerelease": False, "draft": False, "assets": [
            {"name": f"tlwu-vulkan-pack-linux-{v}.zip", "browser_download_url": f"https://x.invalid/{v}.zip"},
            {"name": selfupdate.SUMS_NAME, "browser_download_url": f"https://x.invalid/{v}.sums"}]} for v in zips]

    def get(self, url, timeout=0):
        if url == vulkan_pack.API_RELEASES:
            return json.dumps(self.listing).encode()
        if url.startswith("https://api.github.com/"):
            raise urllib.error.HTTPError(url, 404, "Not Found", {}, None)
        v = url.rsplit("/", 1)[1].removesuffix(".sums")
        return f"{hashlib.sha256(self.zips[v]).hexdigest()}  tlwu-vulkan-pack-linux-{v}.zip\n".encode()

    def opener(self, url, start):
        self.fetched.append(url)
        data = self.zips[url.rsplit("/", 1)[1].removesuffix(".zip")]
        r = io.BytesIO(data[start:])
        r.status, r.headers = (206 if start else 200), {"Content-Length": str(len(data) - start)}
        return r

    def run(self, dest, abi=ABI, version="0.5.12"):
        out = []
        rc = vulkan_pack.run(dest, version, get=self.get, out=out.append, env={}, abi=abi,
                             fetch=lambda url, d, sha: resume.fetch(url, d, sha, opener=self.opener))
        return rc, out


def test_setup_installs_the_newest_release_pack_with_a_matching_abi(tmp_path, monkeypatch):
    monkeypatch.setattr(vulkan_pack, "HOST", "linux")
    rel = Releases(tmp_path, {"0.5.11": _zip(tmp_path / "a.zip", ABI), "0.5.10": _zip(tmp_path / "b.zip", ABI, "0.5.10")})
    dest = tmp_path / "app" / "vulkan-pack"
    rc, out = rel.run(dest)
    assert rc == 0 and rel.fetched == ["https://x.invalid/0.5.11.zip"]
    assert (dest / "abi.txt").read_text().strip() == ABI and "installed" in out[-1]


def test_setup_skips_a_release_with_another_abi_and_takes_the_next(tmp_path, monkeypatch):
    monkeypatch.setattr(vulkan_pack, "HOST", "linux")
    rel = Releases(tmp_path, {"0.5.11": _zip(tmp_path / "a.zip", "llama-cpp-python-1.0.0"),
                              "0.5.10": _zip(tmp_path / "b.zip", ABI, "0.5.10")})
    dest = tmp_path / "app" / "vulkan-pack"
    rc, _ = rel.run(dest)
    assert rc == 0 and len(rel.fetched) == 2 and (dest / "version.txt").read_text().strip() == "0.5.10"


def test_setup_without_a_matching_release_installs_nothing(tmp_path, monkeypatch):
    monkeypatch.setattr(vulkan_pack, "HOST", "linux")
    rel = Releases(tmp_path, {"0.5.11": _zip(tmp_path / "a.zip", "llama-cpp-python-1.0.0")})
    dest = tmp_path / "app" / "vulkan-pack"
    rc, out = rel.run(dest)
    assert rc == 0 and not dest.exists() and out[-1] == vulkan_pack.NO_PACK_NOTE
