"""No DAW or vendor plugins needed. The project streams below are synthetic."""
import json
import struct
import subprocess

import numpy as np
import pytest
import soundfile as sf

import fl_parts
import studio
from flp_preflight import inspect


def flp(count=1, insert=0, slot=0, name=None):
    events = (b"\x67" + struct.pack("<H", count) + b"\xec\x0c" + bytes(12)
              + b"\xd4\x08" + struct.pack("<II", insert, slot) + b"\x62\0\0")
    if name:
        raw = (name + "\0").encode("utf-16le")
        events += bytes([196, len(raw)]) + raw
    return b"FLhd" + struct.pack("<IHHH", 6, 0, 0, 960) + b"FLdt" + struct.pack("<I", len(events)) + events


@pytest.fixture
def project(tmp_path, monkeypatch):
    monkeypatch.setenv("FL_WORK", str(tmp_path))
    exe = tmp_path / "FL64.exe"
    exe.touch()
    monkeypatch.setenv("FL_EXE", str(exe))
    (tmp_path / "a.flp").write_bytes(flp(name=r"Samples\音.wav"))
    (tmp_path / "Samples").mkdir()
    sf.write(tmp_path / "Samples/音.wav", np.sin(np.arange(48000)*.13)*.11, 48000)
    calls = []

    def fake(exe, source, out, timeout):
        calls.append(1)
        assert (source / "a.flp").read_bytes() == (tmp_path / "a.flp").read_bytes()
        (out / "a.wav").write_bytes((source / "Samples/音.wav").read_bytes())
    monkeypatch.setattr(studio, "run_fl", fake)
    return tmp_path, calls


@pytest.mark.parametrize("bad", [flp(count=2), flp(insert=1), flp(slot=3), flp()[:-2], b"broken"])
def test_reject_before_launch(project, bad):
    root, calls = project
    (root / "b.flp").write_bytes(bad)
    with pytest.raises(ValueError):
        studio.fl_export("b.flp")
    assert not calls and not list(root.glob("take-*"))


def test_resume_depends_on_samples_and_preview(project):
    root, calls = project
    def batch(last="", **options):
        result = studio.fl_batch(["a.flp"], resume=last, **options)
        return result["manifest"], result["takes"]["a.flp"]
    log, a = batch()
    original = list(root.rglob("*.wav"))
    log, b = batch(log)
    assert b["reused"] and b["preview_reused"] and len(calls)==1
    assert set(root.rglob("*.wav")) == set(original)
    assert not list(root.glob("take-*/input*"))
    log, c = batch(log, target_lufs=-17)
    assert c["reused"] and not c["preview_reused"]
    (root / c["preview"]["after"]["file"]).write_bytes(b"bad")
    log, d = batch(log, target_lufs=-17)
    assert d["reused"] and not d["preview_reused"]
    sf.write(root / "Samples/音.wav", np.sin(np.arange(48000)*.1)*.2, 48000)
    log, e = batch(log, preview=False)
    assert not e["reused"] and "preview" not in e and len(calls)==2
    (root / e["render"]["file"]).write_bytes(b"bad")
    log, f = batch(log)
    assert not f["reused"] and len(calls)==3


def test_bad_item_does_not_block_next(project):
    root, calls = project
    (root/"bad.flp").write_bytes(flp(slot=3))
    report = studio.fl_batch(["bad.flp", "a.flp"], preview=False)
    assert "slot" in report["takes"]["bad.flp"]["error"]
    assert report["takes"]["a.flp"]["render"]["sample_count"] == 1
    assert json.loads((root/report["manifest"]).read_text()) == report


def test_no_traversal_or_missing_samples(project, monkeypatch):
    root, calls = project
    (root/"Samples/音.wav").unlink()
    with pytest.raises(ValueError, match="Missing"):
        studio.fl_export("a.flp")
    assert not calls
    (root/"a.flp").write_bytes(flp(name=r"..\out.wav"))
    info = studio.snapshot(root/"a.flp")
    assert not info.samples and info.external == 1


def test_preview_failure_preserves_render(project, monkeypatch):
    root, calls = project
    def failed(*args):
        raise ValueError("no loudness")
    monkeypatch.setattr(studio, "_make_preview", failed)
    a = studio.fl_batch(["a.flp"])
    assert a["takes"]["a.flp"]["error"] == "no loudness"
    b = studio.fl_batch(["a.flp"], resume=a["manifest"], preview=False)
    assert b["takes"]["a.flp"]["reused"] and len(calls)==1


def test_timeout_cleans_stage(project, monkeypatch):
    root, _ = project
    def timeout(*args):
        raise subprocess.TimeoutExpired("FL64", 20)
    monkeypatch.setattr(studio, "run_fl", timeout)
    with pytest.raises(subprocess.TimeoutExpired):
        studio.fl_export("a.flp")
    assert not list(root.glob("take-*"))
    assert (root/"Samples/音.wav").exists()


def test_only_exited_process_is_ignored(monkeypatch):
    monkeypatch.setattr(studio, "_still_running", lambda pid: pid != 34)
    assert studio.active_fl_pids(b'"FL64.exe","34"\r\n"FL64.exe","55"\r\n') == [55]
    with pytest.raises(RuntimeError):
        studio.active_fl_pids(b'"FL64.exe","?"')


@pytest.mark.parametrize("sr,ch", [(8000,1),(44100,2),(48000,1),(96000,2)])
def test_meter_matches_whole_file_at_seams(tmp_path,sr,ch):
    x = np.random.default_rng(7).normal(0,.06,(sr*6+953,ch)).astype("float32")
    x[9999:10001,0] = .74
    x[-1] = .82
    path = tmp_path/"audio.wav"
    sf.write(path,x,sr,subtype="FLOAT")
    with sf.SoundFile(path) as reader:
        result = fl_parts.stream_meter(reader, block_size=10000)
    assert result == dict(peak_dbtp=fl_parts.true_peak(x), **fl_parts.loudness(x,sr))


def test_2026_one_byte_event_and_unicode():
    data = flp(name="Samples/琴.wav")
    events = bytes([172, 7]) + data[22:]
    header = data[:18] + struct.pack("<I", len(events))
    assert inspect(header+events) == (1, ["Samples/琴.wav"])


def test_cannot_treat_an_input_sample_as_output(project, monkeypatch):
    root, calls = project
    (root/"a.flp").write_bytes(flp(name="a.wav"))
    (root/"a.wav").write_bytes((root/"Samples/音.wav").read_bytes())
    monkeypatch.setattr(studio, "run_fl", lambda *args: None)
    with pytest.raises(RuntimeError, match="No fresh"):
        studio.fl_export("a.flp")
    assert not list(root.glob("take-*"))


def test_short_attempt_does_not_leave_audio(project):
    root, _ = project
    with pytest.raises(ValueError, match="Truncated"):
        studio.fl_export("a.flp", min_seconds=5)
    assert not list(root.glob("take-*"))


def test_unfinished_wave_rejected_even_without_min_seconds(project, monkeypatch):
    root, _ = project
    def incomplete(exe, source, out, timeout):
        data = (source/"Samples/音.wav").read_bytes()
        (out/"a.wav").write_bytes(data[:-128])
    monkeypatch.setattr(studio, "run_fl", incomplete)
    with pytest.raises(ValueError, match="unfinished RIFF"):
        studio.fl_export("a.flp")
    assert not list(root.glob("take-*"))


@pytest.mark.parametrize("channels", [1, 2])
@pytest.mark.parametrize("plugin", ["ZH-EQuart", "Other"])
def test_effect_layout_and_buffer(plugin, channels):
    samples = np.random.default_rng(7).normal(size=(123, channels)).astype("float32")

    class FakeEffect:
        name = plugin

        def __call__(self, x, rate, **kwargs):
            assert x.flags.c_contiguous and rate == 48000
            assert kwargs == ({"buffer_size": 512} if plugin == "ZH-EQuart" else {})
            return x

    rendered = studio._render_effect(FakeEffect(), samples, 48000, .01)
    assert rendered.shape == (2 if plugin == "ZH-EQuart" else channels, 603)
    np.testing.assert_array_equal(rendered[0, :123], samples[:, 0])
    np.testing.assert_array_equal(rendered[-1, :123], samples[:, -1])
    assert not rendered[:, 123:].any()
