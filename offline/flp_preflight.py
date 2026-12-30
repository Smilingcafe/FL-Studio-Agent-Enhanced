"""Read-only checks on FLdt framing and mixer references, before starting FL."""
from __future__ import annotations

import hashlib
import os
import struct
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath

from exclusions import excluded


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def events(raw):
    if len(raw) < 22 or raw[:4] != b"FLhd" or raw[14:18] != b"FLdt":
        raise ValueError("Expected a standard FLhd/FLdt project")
    if int.from_bytes(raw[4:8], "little") != 6 or int.from_bytes(raw[18:22], "little") != len(raw)-22:
        raise ValueError("Invalid FLP chunk length")
    pos = 22
    while pos < len(raw):
        event = raw[pos]
        pos += 1
        if event < 192:
            # FL 2026 writes event 172 as a single byte (flpkit 0.9).
            size = 1 if event == 172 else 1 << (event // 64)
        else:
            size = 0
            for shift in range(0, 35, 7):
                if pos >= len(raw):
                    raise ValueError("Truncated FLP event length")
                byte = raw[pos]
                pos += 1
                size |= (byte & 127) << shift
                if byte < 128:
                    break
            else:
                raise ValueError("Invalid FLP event length")
        if pos + size > len(raw):
            raise ValueError(f"Truncated FLP event {event}")
        yield event, raw[pos:pos+size]
        pos += size


def inspect(raw):
    if excluded(raw):
        raise ValueError("Excluded plugin reference in project. FL was not launched.")
    count = pending = None
    tracks = 0
    names = set()
    for event, data in events(raw):
        if event == 103:
            count = int.from_bytes(data, "little")
        elif event == 236:
            if pending:
                raise ValueError("Unterminated mixer slot")
            tracks += 1
        elif event == 212 and tracks and len(data) >= 8:
            pending = struct.unpack_from("<II", data)
        elif event == 98 and tracks and pending:
            slot = int.from_bytes(data, "little")
            if pending != (tracks-1, slot):
                raise ValueError(f"Mixer insert/slot mismatch: {pending}, expected {(tracks-1, slot)}")
            pending = None
        elif event == 196 and data:
            # Only resolve a project's own relative audio paths. Leave macros
            # and machine paths to FL, and flag them as untracked on resume.
            if b"\0" in data[:-1] and len(data) % 2 == 0:
                value = data.decode("utf-16le").rstrip("\0")
            else:
                value = data.rstrip(b"\0").decode("utf-8", errors="replace")
            if value:
                names.add(value)
    if pending or (count is not None and count != tracks):
        raise ValueError(f"Mixer record mismatch: declared {count}, found {tracks}")
    return tracks, sorted(names)


@dataclass
class Snapshot:
    raw: bytes
    project_hash: str
    tracks: int
    samples: dict
    external: int
    fingerprint: str


def snapshot(path):
    raw = path.read_bytes()
    tracks, names = inspect(raw)
    project_hash = hashlib.sha256(raw).hexdigest()
    key = hashlib.sha256(b"snapshot-v1\0"+bytes.fromhex(project_hash))
    parent = path.parent.resolve(strict=True)
    samples = {}
    external = 0
    for value in names:
        name = PureWindowsPath(value)
        if name.anchor or "%" in value or ".." in name.parts:
            external += 1
            continue
        if not name.parts or name.is_reserved() or any(":" in part or part.endswith((" ", ".")) for part in name.parts):
            raise ValueError("Invalid relative sample path")
        if name.suffix.lower() not in {".wav", ".flac", ".mp3", ".aif", ".aiff", ".ogg", ".wv", ".w64"}:
            external += 1
            continue
        relative = Path(*name.parts)
        source = parent / relative
        resolved = source.resolve(strict=False)
        if not resolved.is_relative_to(parent) or resolved != source:
            raise ValueError("Sample path redirects outside the project or uses a link")
        if not resolved.is_file():
            if len(name.parts) == 1:
                external += 1
                continue
            raise ValueError(f"Missing relative sample: {relative}")
        if excluded(str(resolved)):
            raise ValueError("Excluded relative sample")
        signature = digest(resolved)
        samples[relative] = (resolved, signature)
        key.update(os.fsencode(relative.as_posix()) + b"\0" + bytes.fromhex(signature))
    return Snapshot(raw, project_hash, tracks, samples, external, key.hexdigest())


def stage(info, path, directory):
    import shutil

    project = directory / path.name
    project.write_bytes(info.raw)
    for relative, (source, signature) in info.samples.items():
        dest = directory / relative
        dest.parent.mkdir(parents=True, exist_ok=True)
        if source.resolve(strict=True) != source:
            raise ValueError("Sample path changed during snapshot")
        shutil.copyfile(source, dest)
        if digest(dest) != signature:
            raise ValueError("Sample changed during snapshot")
    if digest(project) != info.project_hash or digest(path) != info.project_hash:
        raise ValueError("Project changed during snapshot")
    return project
