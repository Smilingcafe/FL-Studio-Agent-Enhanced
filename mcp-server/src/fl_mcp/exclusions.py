"""Project exclusions. Match file names, scanner metadata, ASCII and UTF-16LE project references."""
import re
from pathlib import Path

def excluded(value: str | bytes) -> bool:
    raw = value if isinstance(value,bytes) else str(value).encode("utf-8")
    raw = raw.replace(b"\0",b"").lower()
    return bool(re.search(rb"(?:synth(?:esizer)?[ _-]*v[ _-]*sharp|(?:lib)?svsharp\.)",raw))

def blocked_preset(path: Path) -> bool:
    if excluded(str(path)):
        return True
    try:
        return excluded(path.with_suffix(".nfo").read_bytes()) or excluded(path.read_bytes())
    except OSError:
        return True
