"""Fixed SDK operations for Windows. No code, shell, arbitrary file paths or network."""
from threading import Lock
from typing import Literal
from mcp.server.mcpserver import Context
from fl_mcp.sdk import connect
from fl_mcp.session.controls import _live_read
from fl_mcp.fl.paths import fl_user_data_dir
from fl_mcp.exclusions import blocked_preset

_lock = Lock()


def installed_vst3(query: str = "") -> list[str]:
    """Find FL scanner presets. Returns paths usable by live_action and Channel.load."""
    db = fl_user_data_dir() / "FL Studio/Presets/Plugin database/Installed"
    return sorted(f"Plugin presets/VST3/{role}/{p.name}"
                  for role in ("Generators","Effects")
                  for p in (db/role/"VST3").glob("*.fst")
                  if query.casefold() in p.name.casefold() and not blocked_preset(p))


def live_action(ctx: Context, operation: Literal["scene","params","patch","presets","preset","add","load",
                "tempo","route","levels","notes","replace","new_pattern","place","save","render","automate"],
                channel: int = 0, pattern: int = 1, mixer: int = 0, slot: int = -1, name: str = "",
                value: float = 0.0, bar: int = 1, bars: int = 1, solo: bool = False,
                changes: list[dict] | None = None, confirm_pattern: str = "") -> dict:
    """Operate the active Agent project. For edits pass exact confirm_pattern name of pattern.
    params/patch target channel, or mixer & slot. patch changes = [{index,name,value}].
    load/add use exact installed_vst3 path in name. levels sets channel volume. tempo uses BPM.
    replace changes = [{key,start,length,velocity}], automate = [{position,value}] channel volume.
    render returns an engine render of the selected bars. No Python execution."""
    with _lock:
        session=ctx.request_context.lifespan_context["session"]
        fl=connect(session)
        if operation=="scene":
            return dict(tempo=fl.tempo,channels=[c.model_dump() for c in fl.channels],
                        patterns=[p.model_dump() for p in fl.patterns],
                        playlist=[c.model_dump() for c in fl.playlist])
        if operation=="params":
            target=fl.channel(channel) if slot<0 else fl.mixer[mixer].effect(slot)
            return dict(rows=[p.model_dump() for p in target.params(query=name or None,limit=128)])
        if operation=="presets":
            return dict(names=[n for n in fl.channel(channel).presets() if name.casefold() in n.casefold()])
        if operation=="notes":
            return dict(notes=[n.model_dump() for n in fl.pattern(pattern).track(channel).notes()])
        if (not confirm_pattern or _live_read(session,"patterns.getPatternName",[pattern])!=confirm_pattern
                or session.doctor().status!="ok"):
            raise ValueError("Check active project, live pattern name and Bridge before editing")
        if operation=="patch":
            target=fl.channel(channel) if slot<0 else fl.mixer[mixer].effect(slot)
            rows=changes or []
            if (len({r["index"] for r in rows}) != len(rows)
                    or any(not row['name'] or not 0<=row['index']<8192 for row in rows)):
                raise ValueError("Each parameter needs a label and valid index")
            return target.patch_verified({r["index"]:r["value"] for r in rows},
                                         expected={r["index"]:r["name"] for r in rows})
        if operation in ("add","load"):
            if name not in installed_vst3(name.rsplit("/",1)[-1]): raise ValueError("Select an installed VST3")
            return (fl.channels.add(name) if operation=="add" else fl.channel(channel).load(name)).model_dump()
        if operation=="preset": return fl.channel(channel).set_preset(name).model_dump()
        if operation=="tempo": return dict(bpm=fl.set_tempo(value))
        if operation=="route": return fl.channel(channel).route(mixer).model_dump()
        if operation=="levels": return fl.channel(channel).set_levels(volume=value).model_dump()
        if operation=="new_pattern": return fl.new_pattern(name).model_dump()
        if operation=="replace":
            if changes is None: raise ValueError("Specify notes or []")
            return fl.pattern(pattern).track(channel).write(changes,mode="replace").model_dump()
        if operation=="place": return dict(clips=[x.model_dump() for x in fl.pattern(pattern).place(bar)])
        if operation=="automate":
            return fl.pattern(pattern).automate(changes or [],bar=bar,channel=channel).model_dump()
        if operation=="save":
            fl.save()
            return dict(saved=str(session.project), playlist=[c.model_dump() for c in fl.playlist])
        if operation=="render":
            from fl_mcp.fl.paths import app_data_root
            import uuid
            path=app_data_root()/("mix-"+uuid.uuid4().hex+".wav")
            r=fl.render(path,bars=bars,start_bar=bar,solo=[channel] if solo else [])
            return dict(file=str(r),silent=r.silent)
        raise ValueError("Unknown operation")
