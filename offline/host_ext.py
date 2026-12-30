"""Optional multi-bus VST3 instrument backend and native preset index."""
import hashlib
import json
import os
from pathlib import Path
import re
import time


def token(label):
    return re.sub(r"[^a-z0-9]+","_",label.casefold()).strip("_")


def multi_bus(path, job, source, duration, state, overrides, measure, root, started):
    import dawdreamer as daw
    import soundfile as sf

    out = Path(job["dir"])
    sr = 48000
    engine = daw.RenderEngine(sr, 512)
    inst = engine.make_plugin_processor("instrument", str(path))
    inst.disable_nonmain_buses()
    if inst.get_num_input_channels() or inst.get_num_output_channels() != 2:
        raise ValueError("Expected stereo instrument after disabling auxiliary buses")
    if state:
        inst.load_state(str(state))
    controls = {}
    for row in inst.get_parameters_description():
        key = token(row["name"])
        index = row["index"]
        if not key or key in controls:
            key = f"{key}_index_{index}"
        controls[key] = index
    for k, v in overrides.items():
        if k not in controls or not 0 <= v <= 1:
            raise ValueError(f"Invalid control: {k}")
        inst.set_parameter(controls[k], v)
    actual = {k:float(inst.get_parameter(controls[k])) for k in overrides}
    if any(not abs(actual[k]-v)<=.002 for k,v in overrides.items()):
        raise ValueError(f"Control readback failed {actual}")
    snapshot = out/"plugin.state"
    inst.save_state(str(snapshot))
    if not snapshot.stat().st_size:
        raise ValueError("No state returned")
    snapshot.with_suffix(".json").write_text(json.dumps(dict(
        plugin=[str(path),path.stem],backend="dawdreamer",
        sha256=hashlib.sha256(snapshot.read_bytes()).hexdigest(),overrides=actual)))
    result=dict(plugin=path.stem,backend="dawdreamer",instrument=True,applied=actual,
                state=str(snapshot.relative_to(root)))
    if job["inspect"]:
        keys=[k for k in controls if job["query"].casefold() in k]
        start=job["start"]
        result.update(total=len(keys),controls={
            k:[inst.get_parameter(controls[k]),inst.get_parameter_text(controls[k])]
            for k in keys[start:start+64]})
    else:
        if not 0<duration<=900 or not 0<=job["tail"]<=15:
            raise ValueError("Invalid duration or tail")
        if not inst.load_midi(str(source), beats=False, all_events=True):
            raise RuntimeError("Failed to load MIDI")
        engine.load_graph([(inst,[])])
        engine.render(duration+job["tail"])
        wav=out/"render.wav"
        sf.write(wav,engine.get_audio().T,sr,subtype="FLOAT")
        elapsed=time.monotonic()-started
        result.update(measure(wav))
        result.update(render_s=elapsed,speed=result["seconds"]/elapsed)
    return result


def class_id(path):
    with path.open("rb") as f:
        h=f.read(48)
    if len(h)!=48 or h[:4]!=b"VST3" or not re.fullmatch(b"[A-Fa-f0-9]{32}",h[8:40]):
        raise ValueError("Invalid VST3 preset header")
    return h[8:40].decode().upper()


def catalog(root):
    from exclusions import excluded
    roots=[root/"presets"]
    if os.name=="nt":
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER,r"Software\Microsoft\Windows\CurrentVersion\Explorer\Shell Folders") as k:
                docs=Path(winreg.QueryValueEx(k,"Personal")[0])
            roots.append(docs/"VST3 Presets")
        except OSError:
            pass
        if os.environ.get("PROGRAMDATA"):
            roots.append(Path(os.environ["PROGRAMDATA"])/"VST3 Presets")
    for folder in roots:
        if not folder.is_dir():
            continue
        for p in folder.rglob("*.vstpreset"):
            try:
                if excluded(str(p)) or not p.resolve().is_relative_to(folder.resolve()) or p.stat().st_size>64*1024**2:
                    continue
                uid=hashlib.sha256(str(p.resolve()).encode()).hexdigest()[:24]
                yield dict(id=uid,name=p.stem,group=p.parent.name,uid=class_id(p)),p
            except (ValueError,OSError):
                continue
