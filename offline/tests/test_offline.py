import asyncio
import os
import sys

import mido
import numpy as np
import pytest
import soundfile as sf
import studio
from test_export_safety import flp
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


@pytest.fixture()
def work(tmp_path, monkeypatch):
    monkeypatch.setenv("FL_WORK", str(tmp_path))
    exe = tmp_path / "FL64.exe"
    exe.touch()
    monkeypatch.setenv("FL_EXE", str(exe))
    (tmp_path / "曲 1.flp").write_bytes(flp())
    sf.write(tmp_path / "in.wav", np.sin(np.arange(96000) * 440 * 2 * np.pi / 48000) * 0.15, 48000)
    return tmp_path


def test_mcp(work):
    async def check():
        cfg = StdioServerParameters(
            command=sys.executable, args=[studio.__file__], env={"FL_WORK": str(work)}
        )
        async with stdio_client(cfg) as pipes, ClientSession(*pipes) as session:
            await session.initialize()
            assert {t.name for t in (await session.list_tools()).tools} == {"plugins","audio_check","vst3_inspect","vst3_render","fl_export","vst3_candidates","preset_search","level_preview","vst3_presets","vst3_preset","fl_batch"}
            result = await session.call_tool("audio_check", {"file": "in.wav"})
            assert not result.isError and "lufs_i" in str(result.content)

    asyncio.run(check())


def test_render(work, monkeypatch):
    def fake(exe, source, out, timeout):
        assert [p.name for p in source.iterdir()] == ["曲 1.flp"]
        assert "/Ewav" in studio.command_line(exe, "wav", source, out)
        (out / "曲 1.wav").write_bytes((work / "in.wav").read_bytes())

    monkeypatch.setattr(studio, "run_fl", fake)
    assert studio.fl_export("曲 1.flp")["seconds"] == 2
    with pytest.raises(ValueError, match="Truncated"):
        studio.fl_export("曲 1.flp", min_seconds=3)
    monkeypatch.setattr(studio, "run_fl", lambda *args: None)
    with pytest.raises(RuntimeError, match="No fresh"):
        studio.fl_export("曲 1.flp")


def test_inputs(work):
    with pytest.raises(ValueError):
        studio.inside(__file__, {".py"})
    sf.write(work / "silent.wav", np.zeros(48000), 48000)
    with pytest.raises(ValueError, match="silent"):
        studio.audio_check("silent.wav")
    midi = mido.MidiFile()
    track = midi.add_track()
    track.append(mido.Message("note_on"))
    track.append(mido.MetaMessage("set_tempo", tempo=1000000, time=480))
    track.append(mido.Message("note_off", time=480))
    midi.save(work / "test.mid")
    events, seconds = studio.midi_events(work / "test.mid")
    assert seconds == 1.5 and events[-1][1] == 1.5


@pytest.mark.skipif("TEST_VST3" not in os.environ, reason="needs CHOWTapeModel")
def test_real(work, monkeypatch):
    import json

    monkeypatch.setenv("FL_PLUGINS", json.dumps({"tape": os.environ["TEST_VST3"]}))
    renders = []
    for v in (0.45, 0.85):
        r = studio.vst3_render("tape", "in.wav", {"input_gain": v}, tail=0)
        params = studio.vst3_inspect("tape", "input_gain", state=r["state"])
        assert abs(params["controls"]["input_gain"][0] - v) < 0.002
        renders.append(r["lufs_i"])
    assert abs(renders[0] - renders[1]) > 3


def test_configured_project(work, monkeypatch):
    monkeypatch.setenv("FL_AGENT_PROJECT", str(work / "曲 1.flp"))

    def fake(exe, source, out, timeout):
        assert timeout == 90
        (source / "曲 1.wav").write_bytes((work / "in.wav").read_bytes())

    monkeypatch.setattr(studio, "run_fl", fake)
    assert studio.fl_export("@agent", 90, 1)["seconds"] == 2
    assert not (work / "曲 1.wav").exists()

def test_preview(work):
    original = (work / "in.wav").read_bytes()
    report = studio.level_preview("in.wav")
    assert report["within_target"] and report["after"]["peak_dbtp"] <= -1
    assert (work / "in.wav").read_bytes() == original
    with pytest.raises(ValueError):
        studio.level_preview("in.wav", ceiling_dbtp=1)


def test_project_exclusions(work,monkeypatch):
    import json
    monkeypatch.setenv("FL_PLUGINS",json.dumps({"test":"synthv-sharp-plugin-x64.vst3"}))
    assert studio.plugins()==[]
    with pytest.raises(ValueError,match="not permitted"):
        studio.vst3_inspect("test")
    (work/"blocked.flp").write_bytes("Synthesizer V Sharp".encode("utf-16-le"))
    monkeypatch.setattr(studio,"run_fl",lambda *args:pytest.fail("should not launch"))
    with pytest.raises(ValueError,match="Excluded"):
        studio.fl_export("blocked.flp")


def test_resume_invalidates_changed_inputs(work, monkeypatch):
    calls=[]
    def fake(exe,source,out,timeout):
        calls.append(1)
        (out/"曲 1.wav").write_bytes((work/"in.wav").read_bytes())
    monkeypatch.setattr(studio,"run_fl",fake)
    a=studio.fl_batch(["曲 1.flp"])
    b=studio.fl_batch(["曲 1.flp"],resume=a["manifest"])
    assert b["takes"]["曲 1.flp"]["reused"] and len(calls)==1
    (work/"曲 1.flp").write_bytes(flp(name="other.wav"))
    c=studio.fl_batch(["曲 1.flp"],resume=b["manifest"])
    assert not c["takes"]["曲 1.flp"]["reused"] and len(calls)==2
