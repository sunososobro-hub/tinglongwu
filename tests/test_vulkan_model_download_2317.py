"""#2317: on a Vulkan recognizer PC a bigger model downloads its whisper.cpp ggml file; CPU / NVIDIA PCs are unchanged."""
from tinglongwu import cli
from tinglongwu.gui import core


def _ggml(tmp_path, size):
    d = tmp_path / "whisper-cpp"
    d.mkdir(exist_ok=True)
    (d / f"ggml-{size}.bin").write_bytes(b"x")


def _cpu_model(tmp_path, size):
    d = tmp_path / f"whisper-{size}"
    d.mkdir()
    (d / "model.bin").write_bytes(b"x")


def test_uses_vulkan_asr_cases():
    ok = dict(cuda=False, vulkan=True, pack_whisper=True, allowed=True)
    assert core.uses_vulkan_asr(**ok)
    assert not core.uses_vulkan_asr(**{**ok, "cuda": True})  # NVIDIA PC
    assert not core.uses_vulkan_asr(**{**ok, "vulkan": False})  # CPU-only PC
    assert not core.uses_vulkan_asr(**{**ok, "pack_whisper": False})
    assert not core.uses_vulkan_asr(**{**ok, "allowed": False})  # the speed check chose the CPU


def test_vulkan_pc_without_and_with_ggml(tmp_path):
    run = {"quality": "manual", "model": "medium"}
    _cpu_model(tmp_path, "medium")  # the CPU folder alone does not satisfy the Vulkan recognizer
    assert core.missing_start_model(run, tmp_path, vulkan=True) == "medium"
    _ggml(tmp_path, "medium")
    assert core.missing_start_model(run, tmp_path, vulkan=True) is None
    acc = {"quality": "quality"}
    assert core.missing_start_model(acc, tmp_path, want="large-v3", vulkan=True) == "large-v3"


def test_cpu_and_nvidia_pc_unchanged(tmp_path):
    run = {"quality": "manual", "model": "medium"}
    _ggml(tmp_path, "medium")  # a ggml file alone is not a CPU model
    assert core.missing_start_model(run, tmp_path, vulkan=False) == "medium"
    _cpu_model(tmp_path, "medium")
    assert core.missing_start_model(run, tmp_path, vulkan=False) is None
    assert core.missing_start_model({"quality": "fast"}, tmp_path, vulkan=True) is None
    assert core.download_cmd("medium", tmp_path, False)[-4:-2] == ["--whisper", "medium"]


def test_download_child_and_size(tmp_path):
    cmd = core.download_cmd("medium", tmp_path, False, vulkan=True)
    assert cmd[cmd.index("--whisper-cpp") + 1] == "medium" and "--whisper" not in cmd
    assert core.download_size_text("medium", True) == "1.5 GB"
    assert core.download_size_text("small", True) == "488 MB"
    assert "1.5 GB" in core.model_download_note("medium", tmp_path, vulkan=True)
    _ggml(tmp_path, "medium")
    assert core.model_download_note("medium", tmp_path, vulkan=True) == ""
    seen = []

    class P:
        stdout = iter([])

        def wait(self):
            return 0

    core.run_download("medium", lambda ev: None, tmp_path, popen=lambda c, **k: seen.append(c) or P(), bundled=False, vulkan=True)
    assert "--whisper-cpp" in seen[0]


def test_vulkan_failure_falls_back_to_best_installed_cpu_model(tmp_path):
    _cpu_model(tmp_path, "small")
    lines = []
    assert cli._cpu_fallback_model("medium", tmp_path, True, lines.append) == "small"
    assert len(lines) == 1 and "medium" in lines[0] and "small" in lines[0]
    assert cli._cpu_fallback_model("medium", tmp_path, False, lines.append) == "medium"  # not a Vulkan session
    assert cli._cpu_fallback_model("small", tmp_path, True, lines.append) == "small"  # CPU model is there
    assert len(lines) == 1
