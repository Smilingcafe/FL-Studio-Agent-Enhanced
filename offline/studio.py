"""Offline companion. No MCP argument selects an executable or an arbitrary plugin path."""

import json
import math
import os
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

from fl_parts import command_line, stream_meter
from flp_preflight import digest, snapshot, stage
from exclusions import excluded
from mcp.server.fastmcp import FastMCP

app = FastMCP("FL offline")
lock = threading.Lock()


def root():
    return Path(os.environ["FL_WORK"]).resolve(strict=True)


def inside(name, suffixes):
    path = (root() / name).resolve(strict=True)
    if not path.is_relative_to(root()) or not path.is_file() or path.suffix.lower() not in suffixes:
        raise ValueError("Expected an existing workspace file of type " + str(suffixes))
    return path


def folder():
    return Path(tempfile.mkdtemp(prefix="take-", dir=root()))


def measure(path):
    import soundfile as sf

    with sf.SoundFile(path) as reader:
        sr = reader.samplerate
        duration = reader.frames / sr
        if reader.channels not in (1, 2) or not 0 < duration <= 900 or not 8000 <= sr <= 192000:
            raise ValueError("Expected nonempty mono/stereo up to 15 minutes at 8..192 kHz")
        return dict(file=str(path.relative_to(root())), seconds=duration, rate=sr,
                    channels=reader.channels, **stream_meter(reader))


@app.tool()
def audio_check(file: str) -> dict:
    """Measure a workspace WAV or FLAC with FL-MCP loudness and true peak algorithms."""
    return measure(inside(file, {".wav", ".flac"}))


@app.tool()
def level_preview(file: str, target_lufs: float = -14, ceiling_dbtp: float = -1.0) -> dict:
    """Write a separate gain-only preview, then measure it again. Never modifies the FLP or source."""
    if not -36 <= target_lufs <= -8 or not -9 <= ceiling_dbtp <= -0.5:
        raise ValueError("Target -36..-8 LUFS, ceiling -9..-0.5 dBTP")
    source = inside(file, {".wav", ".flac"})
    return _make_preview(source, measure(source), target_lufs, ceiling_dbtp)


def _make_preview(source, before, target_lufs, ceiling_dbtp):
    import soundfile as sf

    if before["lufs_i"] is None:
        raise ValueError("No integrated loudness")
    out = folder()
    preview = out / "preview.wav"
    gain = min(target_lufs-before["lufs_i"], ceiling_dbtp-before["peak_dbtp"], 18.0)
    with sf.SoundFile(source) as audio, sf.SoundFile(
        preview, "w", audio.samplerate, audio.channels, subtype="PCM_24"
    ) as output:
        for block in audio.blocks(blocksize=131072, always_2d=True):
            output.write(block * 10**(gain/20))
    after = measure(preview)
    report = dict(before=before, after=after, gain_db=gain, target_lufs=target_lufs,
                  ceiling_dbtp=ceiling_dbtp, within_target=abs(after["lufs_i"]-target_lufs)<=0.2
                  and after["peak_dbtp"]<=ceiling_dbtp+0.01)
    (out/"result.json").write_text(json.dumps(report))
    return report


@app.tool()
def plugins() -> list[str]:
    """List explicitly permitted VST3 aliases."""
    return sorted(k for k,v in json.loads(os.environ.get("FL_PLUGINS", "{}")).items()
                  if not excluded(k) and not excluded(v))


def midi_events(path):
    import mido

    events = []
    t = 0
    for msg in mido.MidiFile(path):
        t += msg.time
        if not msg.is_meta:
            if msg.type == "sysex":
                raise ValueError("SysEx unsupported")
            events.append((bytes(msg.bytes()), t))
    return events, t


def _render_effect(fx, samples, rate, tail):
    """Use the tested stereo bus for ZH-EQuart. Keep other plugin layouts intact."""
    import numpy as np

    if not len(samples) or not np.isfinite(samples).all():
        raise ValueError("Expected finite nonempty audio")
    stereo_bus = fx.name.casefold() == "zh-equart"
    channels = 2 if stereo_bus else samples.shape[1]
    block = np.zeros((channels, len(samples) + round(tail * rate)), dtype="float32")
    block[:, :len(samples)] = samples.T
    if stereo_bus:
        return fx(block, rate, buffer_size=512)
    return fx(block, rate)


def worker(job):
    started = time.monotonic()
    import numpy as np
    import pedalboard
    import soundfile as sf

    alias = job["alias"]
    if alias not in plugins():
        raise ValueError("Plugin is not permitted")
    path = Path(json.loads(os.environ["FL_PLUGINS"])[alias]).resolve(strict=True)
    if excluded(str(path)) or path.suffix.lower() != ".vst3":
        raise ValueError("Expected VST3")
    binary = path / "Contents" / "x86_64-win" / path.name
    if binary.is_file() and excluded(str(binary.resolve())):
        raise ValueError("Plugin is excluded")
    out = Path(job["dir"])
    changes = {}
    state = None
    if job.get("state"):
        state = inside(job["state"], {".state"})
        meta = json.loads(state.with_suffix(".json").read_text())
        if meta["plugin"][0] != str(path) or meta["sha256"] != digest(state):
            raise ValueError("State belongs to a different plugin")
        changes.update(meta["overrides"])
    changes.update(job.get("values") or {})
    try:
        fx = pedalboard.load_plugin(str(binary if sys.platform == "win32" and binary.is_file() else path))
    except ValueError as error:
        if "does not support 2-channel output" not in str(error):
            raise
        from host_ext import multi_bus
        if state and (meta.get("backend") != "dawdreamer" or meta["plugin"][1] != path.stem):
            raise ValueError("Wrong state format")
        if job.get("preset") or job.get("save_as"):
            raise ValueError("Multi-bus instruments use named host snapshots")
        src = None if job["inspect"] else inside(job["source"], {".mid", ".midi"})
        duration = midi_events(src)[1] if src else 0
        return multi_bus(path, job, src, duration, state, changes, measure, root(), started)
    if state:
        if meta["plugin"][1] != fx.name or meta.get("backend","pedalboard") != "pedalboard":
            raise ValueError("Wrong plugin state")
        fx.raw_state = state.read_bytes()
    if job.get("preset"):
        from host_ext import catalog
        choice = next(((r,p) for r,p in catalog(root()) if r["id"]==job["preset"]), None)
        if not choice or choice[0]["uid"] != fx.preset_data[8:40].decode().upper():
            raise ValueError("Missing preset or VST3 class mismatch")
        preset = choice[1]
        fx.load_preset(str(preset))
        if preset.parent == root()/"presets" and preset.with_suffix(".json").is_file():
            info = json.loads(preset.with_suffix(".json").read_text())
            if info["sha256"] != digest(preset) or info["plugin"] != [str(path),fx.name]:
                raise ValueError("Preset metadata mismatch")
            changes = {**info["overrides"], **changes}
    params = fx.parameters
    for k, v in changes.items():
        if k not in params or not 0 <= v <= 1:
            raise ValueError(f"Invalid parameter {k}")
        params[k].raw_value = v
    params = fx.parameters
    actual = {k: float(params[k].raw_value) for k in changes}
    if any(not math.isfinite(actual[k]) or abs(actual[k] - v) > 0.002 for k, v in changes.items()):
        raise ValueError(f"Quantized or rejected, actual values {actual}")
    result = dict(plugin=fx.name, instrument=fx.is_instrument, applied=actual)
    if job.get("save_as"):
        import uuid
        from host_ext import class_id
        directory = root()/"presets"
        directory.mkdir(exist_ok=True)
        if directory.resolve() != directory:
            raise ValueError("Expected local preset folder")
        dest = directory/(job["save_as"]+"-"+uuid.uuid4().hex[:10]+".vstpreset")
        with dest.open("xb") as f:
            f.write(fx.preset_data)
        result["preset_file"] = str(dest.relative_to(root()))
        result["uid"] = class_id(dest)
        dest.with_suffix(".json").write_text(json.dumps(dict(
            plugin=[str(path),fx.name],sha256=digest(dest),overrides=actual)))
    # Some processors reset automation during process(). Capture the pre-render state.
    raw = fx.raw_state
    if job["inspect"]:
        keys = [k for k in params if job["query"].lower() in k.lower()]
        start = job["start"]
        result.update(
            total=len(keys),
            controls={
                k: [float(params[k].raw_value), str(params[k].string_value)] for k in keys[start : start + 64]
            },
        )
    else:
        tail = job["tail"]
        if not 0 <= tail <= 15:
            raise ValueError("Tail must be 0..15 seconds")
        if fx.is_instrument:
            events, duration = midi_events(inside(job["source"], {".mid", ".midi"}))
            if not 0 < duration <= 900:
                raise ValueError("Invalid MIDI duration")
            sr = 48000
            audio = fx(events, duration + tail, sr, num_channels=2)
        else:
            source = inside(job["source"], {".wav", ".flac"})
            info = sf.info(source)
            if info.channels > 2 or info.duration > 900 or not 8000 <= info.samplerate <= 192000:
                raise ValueError("Invalid input format")
            x, sr = sf.read(source, dtype="float32", always_2d=True)
            audio = _render_effect(fx, x, sr, tail)
        wav = out / "render.wav"
        sf.write(wav, audio.T, sr, subtype="FLOAT")
        elapsed = time.monotonic() - started
        result.update(measure(wav))
        result.update(render_s=elapsed, speed=result["seconds"]/elapsed)
    state = out / "plugin.state"
    state.write_bytes(raw)
    state.with_suffix(".json").write_text(
        json.dumps(dict(plugin=[str(path), fx.name], sha256=digest(state), overrides=actual))
    )
    result["state"] = str(state.relative_to(root()))
    return result


def dispatch(**job):
    if job.get("alias") not in plugins():
        raise ValueError("Plugin is not permitted")
    with lock:
        started = time.monotonic()
        out = folder()
        job["dir"] = str(out)
        control = out / "job.json"
        control.write_text(json.dumps(job))
        with (out / "diagnostic.log").open("w") as log:
            proc = subprocess.run(
                [sys.executable, str(Path(__file__).resolve()), "worker", str(control)],
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=log,
                timeout=300,
            )
        if proc.returncode:
            code = proc.returncode & 0xffffffff
            cause = "native access violation" if code == 0xC0000005 else "process failure"
            raise RuntimeError(f"VST3 worker {cause} (0x{code:08X}), see {out.name}/diagnostic.log")
        record = out / "result.json"
        result = json.loads(record.read_text())
        elapsed = time.monotonic() - started
        result.update(elapsed_s=elapsed)
        if "seconds" in result:
            result.update(end_to_end_speed=result["seconds"]/elapsed)
        record.write_text(json.dumps(result))
        return result


@app.tool()
def vst3_presets(query: str = "", uid: str = "", start: int = 0) -> dict:
    """Search local and installed .vstpreset headers by name or class ID, without loading plugins."""
    from host_ext import catalog
    rows=[r for r,_ in catalog(root()) if (not uid or r["uid"]==uid.upper())
          and query.casefold() in (r["group"]+"/"+r["name"]).casefold()]
    if start<0:
        raise ValueError("Negative offset")
    return dict(total=len(rows),items=sorted(rows,key=lambda x:x["name"])[start:start+64])


@app.tool()
def vst3_preset(alias: str, values: dict[str,float], preset: str = "", state: str = "",
                save_as: str = "", query: str = "") -> dict:
    """Recall a catalog ID or snapshot, patch and verify, optionally save a new named .vstpreset.
    The accompanying JSON preserves explicit values for processors with stale native state."""
    import re
    if (preset and state) or (save_as and not re.fullmatch(r"[\w -]{1,64}",save_as)):
        raise ValueError("Use one source and a short name without punctuation")
    return dispatch(alias=alias,values=values,preset=preset,state=state,save_as=save_as,
                    query=query,start=0,inspect=True)


@app.tool()
def vst3_inspect(alias: str, query: str = "", start: int = 0, state: str = "") -> dict:
    """List 64 external-host controls per page, normalized value and display string. Returns state."""
    if start < 0:
        raise ValueError("Negative offset")
    return dispatch(alias=alias, query=query, start=start, state=state, inspect=True)


@app.tool()
def vst3_render(
    alias: str, source: str, values: dict[str, float], state: str = "", tail: float = 1.0
) -> dict:
    """External, isolated VST3 render. MIDI for instruments or WAV/FLAC for FX. Does not edit FL."""
    return dispatch(alias=alias, source=source, values=values, state=state, tail=tail, inspect=False)


@app.tool()
def vst3_candidates(alias: str, source: str, candidates: list[dict[str, float]],
                    state: str = "", tail: float = 1.0) -> dict:
    """Render up to eight independent parameter variants. Keep partial progress on a failed candidate."""
    if not 1 <= len(candidates) <= 8:
        raise ValueError("Expected 1..8 candidates")
    manifest = folder() / "batch.json"
    report = {"manifest": str(manifest.relative_to(root())), "takes": []}
    for values in candidates:
        try:
            take = vst3_render(alias, source, values, state, tail)
        except (RuntimeError, ValueError, subprocess.TimeoutExpired) as exc:
            take = {"error": str(exc)}
        report["takes"].append({"values": values, "result": take})
        tmp = manifest.with_suffix(".tmp")
        tmp.write_text(json.dumps(report, allow_nan=False))
        tmp.replace(manifest)
    return report


@app.tool()
def preset_search(alias: str, query: str = "") -> list[dict]:
    """Search saved host snapshots by alias and parameter text. Only verified plugin.state pairs."""
    path = str(Path(json.loads(os.environ["FL_PLUGINS"])[alias]).resolve(strict=True))
    hits = []
    for meta in root().glob("take-*/plugin.json"):
        try:
            doc = json.loads(inside(str(meta), {".json"}).read_text())
            state = inside(str(meta.with_suffix(".state")), {".state"})
            if (doc["plugin"][0] == path and doc["sha256"] == digest(state) and
                    query.casefold() in json.dumps(doc["overrides"]).casefold()):
                hits.append(dict(state=str(state.relative_to(root())), values=doc["overrides"]))
        except (KeyError, IndexError, ValueError, OSError, TypeError):
            continue
    return hits


def _still_running(pid):
    """Only ignore a process after Windows confirms the process handle is signaled."""
    import ctypes
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    kernel.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    handle = kernel.OpenProcess(0x00100000, False, pid)  # SYNCHRONIZE only
    if not handle:
        return ctypes.get_last_error() != 87  # invalid PID, already gone
    try:
        return kernel.WaitForSingleObject(handle, 0) != 0
    finally:
        kernel.CloseHandle(handle)


def active_fl_pids(output):
    import csv

    pids = []
    for row in csv.reader(output.decode("ascii", errors="replace").splitlines()):
        if row and row[0].lower() == "fl64.exe":
            if len(row) < 2 or not row[1].isdigit():
                raise RuntimeError("Could not determine FL64 process state")
            if _still_running(int(row[1])):
                pids.append(int(row[1]))
    return pids


def run_fl(exe, source, out, timeout):
    if sys.platform != "win32":
        raise RuntimeError("FL project export requires Windows")
    tasks = Path(os.environ["SystemRoot"]) / "System32" / "tasklist.exe"
    running = subprocess.check_output([str(tasks), "/FI", "IMAGENAME eq FL64.exe", "/FO", "CSV", "/NH"],
                                      timeout=12, creationflags=subprocess.CREATE_NO_WINDOW)
    if active_fl_pids(running):
        raise RuntimeError("FL64 is already open. Save and close it before starting an unattended render.")
    subprocess.run(command_line(exe, "wav", source, out), executable=str(exe), check=True, timeout=timeout,
                   stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                   creationflags=subprocess.CREATE_NO_WINDOW)


@app.tool()
def fl_export(project: str, timeout: int = 900, min_seconds: float = 0) -> dict:
    """Render one saved FLP using FL64 on Windows. Use @agent for the configured project. Save first. Local relative samples are staged automatically."""
    if not 10 <= timeout <= 7200 or not 0 <= min_seconds <= 900:
        raise ValueError("Invalid limits")
    with lock:
        if project == "@agent":
            path = Path(os.environ["FL_AGENT_PROJECT"]).resolve(strict=True)
            if not path.is_file() or path.suffix.lower() != ".flp":
                raise ValueError("FL_AGENT_PROJECT must be a saved .flp")
        else:
            path = inside(project, {".flp"})
        exe = Path(os.environ["FL_EXE"]).resolve(strict=True)
        if exe.name.lower() != "fl64.exe" or not exe.is_file():
            raise ValueError("Configure FL_EXE")
        info = snapshot(path)
        out = folder()
        started = time.monotonic()
        try:
            with tempfile.TemporaryDirectory(prefix="input-", dir=out) as staging:
                source = Path(staging) / "source"
                source.mkdir()
                copy = stage(info, path, source)
                destination = Path(staging) / "output"
                destination.mkdir()
                run_fl(exe, source, destination, timeout)
                render_s = max(time.monotonic() - started, 1e-9)
                wav = destination / (path.stem + ".wav")
                fallback = copy.with_suffix(".wav")
                if not wav.is_file() and fallback.is_file() and fallback.relative_to(source) not in info.samples:
                    wav = fallback
                if not wav.is_file() or wav.resolve() != wav:
                    raise RuntimeError("No fresh WAV. Check FL dialogs, authorization and concurrent instances.")
                # libsndfile can shorten its frame count to a damaged file's
                # actual length. Check FL's declared length independently.
                with wav.open("rb") as stream:
                    header = stream.read(12)
                if header[:4] == b"RIFF" and int.from_bytes(header[4:8], "little") + 8 > wav.stat().st_size:
                    raise ValueError("Truncated output: unfinished RIFF file")
                result = measure(wav)
                if result["seconds"] < min_seconds:
                    raise ValueError("Truncated output")
                final = out / wav.name
                wav.replace(final)
                result["file"] = str(final.relative_to(root()))
            result.update(snapshot_sha256=info.project_hash, inputs_sha256=info.fingerprint,
                          sample_count=len(info.samples), external_references=info.external,
                          elapsed_s=round(time.monotonic()-started, 3), render_s=render_s,
                          speed=result["seconds"]/render_s)
            (out / "result.json").write_text(json.dumps(result, allow_nan=False))
            return result
        finally:
            try:
                out.rmdir()  # only empty failed attempts
            except OSError:
                pass


def _same_file(name, sha):
    try:
        return digest(inside(name, {".wav"})) == sha
    except (ValueError, TypeError, OSError):
        return False


def _batch_preview(row, previous, target):
    old = previous.get("preview")
    if not isinstance(old, dict) or not isinstance(old.get("after"), dict):
        old = {}
    path = old.get("after", {}).get("file")
    if (row["reused"] and old.get("target_lufs") == target and old.get("ceiling_dbtp") == -1.0
            and _same_file(path, previous.get("preview_sha256"))):
        row.update(preview=old, preview_sha256=previous["preview_sha256"], preview_reused=True)
        return
    audio = inside(row["render"]["file"], {".wav"})
    levels = _make_preview(audio, row["render"], target, -1.0)
    row.update(preview=levels, preview_sha256=digest(inside(levels["after"]["file"], {".wav"})),
               preview_reused=False)


@app.tool()
def fl_batch(projects: list[str], min_seconds: float = 0, target_lufs: float = -14,
             timeout: int = 900, resume: str = "", preview: bool = True) -> dict:
    """Sequential saved-FLP exports, measurement and gain previews. Resume verifies source and WAV hashes.
    Each path is relative to FL_WORK. Disable preview for measurement-only batches.
    Resume checks local audio dependencies. Untracked external references disable reuse."""
    if not 1 <= len(projects) <= 16 or len(set(projects)) != len(projects):
        raise ValueError("Specify 1 to 16 unique projects")
    if not -36<=target_lufs<=-8 or not 10<=timeout<=7200 or not 0<=min_seconds<=900:
        raise ValueError("Invalid batch limits")
    old = {}
    if resume:
        saved = inside(resume, {".json"})
        if saved.name != "fl-batch.json":
            raise ValueError("Expected a batch manifest")
        saved_doc = json.loads(saved.read_text())
        old = saved_doc.get("takes") if isinstance(saved_doc, dict) else None
        if not isinstance(old, dict):
            raise ValueError("Invalid batch manifest")
    log = folder()/"fl-batch.json"
    report = dict(manifest=str(log.relative_to(root())),takes={})
    for name in projects:
        row = {}
        try:
            previous = old.get(name, {})
            if not isinstance(previous, dict) or not isinstance(previous.get("render"), dict):
                previous = {}
            info = snapshot(inside(name, {".flp"}))
            cached = previous.get("render", {})
            reuse = (not info.external and cached.get("inputs_sha256") == info.fingerprint
                     and cached.get("snapshot_sha256") == info.project_hash
                     and _same_file(cached.get("file"), previous.get("sha256")))
            if reuse:
                audio = inside(cached["file"], {".wav"})
                measured = measure(audio)
                reuse = measured["seconds"] >= min_seconds
            if reuse:
                result = dict(cached, **measured)
            else:
                result = fl_export(name, timeout, min_seconds)
            if result["inputs_sha256"] != info.fingerprint:
                raise RuntimeError("Project or sample changed during batch")
            audio = inside(result["file"], {".wav"})
            row = dict(render=result, sha256=previous["sha256"] if reuse else digest(audio), reused=reuse)
            if preview:
                _batch_preview(row, previous, target_lufs)
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError,
                KeyError, TypeError, AttributeError) as exc:
            row["error"] = str(exc)
        report["takes"][name]=row
        tmp=log.with_suffix(".tmp")
        tmp.write_text(json.dumps(report,allow_nan=False))
        tmp.replace(log)
    return report


if __name__ == "__main__":
    if sys.platform == "win32" and sys.argv[1:2] != ["worker"]:
        # Initialize native numerical DLLs on the main thread before starting stdio.
        import soundfile
        from scipy import signal

    if sys.argv[1:2] == ["--config"]:
        config = json.loads(Path(sys.argv[2]).read_text(encoding="utf-8-sig"))
        os.environ.update(
            FL_WORK=config["work"],
            FL_EXE=config["exe"],
            FL_AGENT_PROJECT=config["project"],
            FL_PLUGINS=json.dumps(config["plugins"]),
        )
        app.run()
    elif sys.argv[1:2] == ["worker"]:
        import faulthandler
        faulthandler.enable()
        faulthandler.dump_traceback_later(45)
        file = Path(sys.argv[2])
        file.with_name("result.json").write_text(
            json.dumps(worker(json.loads(file.read_text())), allow_nan=False)
        )
    else:
        app.run()
