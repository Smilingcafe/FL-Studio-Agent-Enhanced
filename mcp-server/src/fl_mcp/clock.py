"""The one source of wall-clock time. A leaf module with no internal deps.

Every timestamp in the codebase (action-log entries, shadow refs, spool
responses) comes from ``now()`` so time has a single origin - and so a future
change to an injectable clock has exactly one place to touch instead of six
copies of ``datetime.now(timezone.utc)``.
"""

from __future__ import annotations

import sys
from datetime import datetime, timedelta, timezone

if sys.platform == "win32" and sys.version_info < (3, 13):
    import ctypes

    _precise_time = ctypes.WinDLL("kernel32").GetSystemTimePreciseAsFileTime
    _precise_time.argtypes = [ctypes.POINTER(ctypes.c_uint64)]
    _precise_time.restype = None
    _epoch = datetime(1601, 1, 1, tzinfo=timezone.utc)
else:
    _precise_time = None


def now() -> datetime:
    """The current instant, timezone-aware in UTC."""
    # Older CPython on Windows can give a save and a later write the same
    # 15 ms tick. Use the precise UTC clock to order FL acknowledgements.
    if _precise_time is not None:
        stamp = ctypes.c_uint64()
        _precise_time(ctypes.byref(stamp))
        return _epoch + timedelta(microseconds=stamp.value // 10)
    return datetime.now(timezone.utc)
