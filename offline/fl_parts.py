# Adapted from Rtur2003/FL-MCP 6ff7b1c, audio.py and render.py. See FL-MCP-LICENSE.
import math
from pathlib import Path
from typing import Any

BANDS = (
    ("sub", 20, 60),
    ("bass", 60, 250),
    ("low_mid", 250, 500),
    ("mid", 500, 2000),
    ("high_mid", 2000, 6000),
    ("high", 6000, 12000),
    ("air", 12000, 20000),
)
FLOOR_DB = -120.0
STREAMING_LUFS = -14.0  # what the big streaming services turn a track to


def _libs() -> tuple[Any, Any, Any]:
    try:
        import numpy
        import soundfile
        from scipy import signal
    except ImportError:
        raise ValueError(
            "audio analysis needs numpy, scipy and soundfile: install fl-mcp with the audio "
            "extra (uv tool install 'fl-mcp[audio]')"
        ) from None
    return numpy, signal, soundfile


def _db(x: float) -> float:
    return round(20 * math.log10(max(x, 1e-6)), 2)


def _lufs(energy: float) -> float:
    return FLOOR_DB if energy <= 0 else max(FLOOR_DB, -0.691 + 10 * math.log10(energy))


def k_filters(fs: int) -> list[tuple[list[float], list[float]]]:
    """The two BS.1770 pre-filters (head-related shelf, then the revised low-cut) at any rate."""
    f0, gain, q = 1681.9744509555319, 3.999843853973347, 0.7071752369554196
    k = math.tan(math.pi * f0 / fs)
    vh = 10 ** (gain / 20)
    vb = vh**0.4996667741545416
    a0 = 1 + k / q + k * k
    shelf = (
        [(vh + vb * k / q + k * k) / a0, 2 * (k * k - vh) / a0, (vh - vb * k / q + k * k) / a0],
        [1.0, 2 * (k * k - 1) / a0, (1 - k / q + k * k) / a0],
    )
    f0, q = 38.13547087613982, 0.5003270373253953
    k = math.tan(math.pi * f0 / fs)
    a0 = 1 + k / q + k * k
    low_cut = ([1.0, -2.0, 1.0], [1.0, 2 * (k * k - 1) / a0, (1 - k / q + k * k) / a0])
    return [shelf, low_cut]


def _windows(np: Any, sq: Any, size: int, hop: int) -> Any:
    """Mean square of every window of `size` frames, `hop` apart: shape (windows, channels)."""
    csum = np.concatenate([np.zeros((1, sq.shape[1])), np.cumsum(sq, axis=0)])
    starts = np.arange(0, sq.shape[0] - size + 1, hop)
    if len(starts) == 0:
        return np.zeros((0, sq.shape[1]))
    return (csum[starts + size] - csum[starts]) / size


def loudness(x: Any, fs: int) -> dict[str, float | None]:
    """Integrated, short-term and momentary loudness (LUFS) and loudness range (LU)."""
    np, signal, _ = _libs()
    y = np.empty(x.shape, dtype="float64")
    for c in range(x.shape[1]):
        v = x[:, c].astype("float64")
        for b, a in k_filters(fs):
            v = signal.lfilter(b, a, v)
        y[:, c] = v
    sq = y * y
    weights = np.array([1.0] * x.shape[1])
    momentary = _windows(np, sq, round(0.4 * fs), round(0.1 * fs)) @ weights
    short = _windows(np, sq, round(3.0 * fs), round(1.0 * fs)) @ weights
    return _summary(np, momentary, short)


def _summary(np, momentary, short):
    out: dict[str, float | None] = {
        "lufs_i": None,
        "lufs_s_max": None,
        "lufs_m_max": None,
        "lra": None,
    }
    if len(momentary):
        block = np.array([_lufs(e) for e in momentary])
        out["lufs_m_max"] = round(float(block.max()), 1)
        above = block > -70.0
        if above.any():
            gate = _lufs(float(momentary[above].mean())) - 10.0
            kept = momentary[block > max(-70.0, gate)]
            out["lufs_i"] = round(_lufs(float(kept.mean())), 1) if len(kept) else None
    if len(short):
        st = np.array([_lufs(e) for e in short])
        out["lufs_s_max"] = round(float(st.max()), 1)
        above = st > -70.0
        if above.sum() >= 2:
            rel = _lufs(float(short[above].mean())) - 20.0
            kept = st[st > max(-70.0, rel)]
            if len(kept) >= 2:
                out["lra"] = round(float(np.percentile(kept, 95) - np.percentile(kept, 10)), 1)
    return out


def true_peak(x: Any) -> float:
    """Highest level between the samples (4x oversampled), in dBTP."""
    np, signal, _ = _libs()
    best = 0.0
    for c in range(x.shape[1]):
        best = max(best, float(np.max(np.abs(signal.resample_poly(x[:, c].astype("float64"), 4, 1)))))
    return _db(best)


def command_line(exe: Path, fmt: str, source: Path, out: Path) -> str:
    """FL's documented batch render: /R renders, /E<fmt> or /M (MIDI) or /Z (zipped package)."""
    if fmt == "mid":
        mode = "/M"
    elif fmt == "zip":
        mode = "/Z"
    else:
        mode = f"/E{fmt}"
    return f'"{exe}" /R {mode} /F"{source}" /O"{out}"'

def stream_meter(reader, block_size=131072):
    """Meter consecutive blocks with K filter state, exact windows and FIR overlap."""
    np, signal, _ = _libs()
    fs, channels = reader.samplerate, reader.channels
    filters = k_filters(fs)
    states = [np.zeros((2, channels)) for _ in filters]
    windows = [(round(.4*fs), round(.1*fs)), (3*fs, fs)]
    carry = [np.empty(0), np.empty(0)]
    levels = [[], []]
    count, peak = 0, 0.
    # scipy's default 4x resampling FIR extends 10 input frames on each side.
    margin = 16
    overlap = np.empty((0, channels))
    for x in reader.blocks(blocksize=block_size, always_2d=True, dtype="float32"):
        if not np.isfinite(x).all():
            raise ValueError("Invalid non-finite audio")
        count += len(x)
        joined = np.concatenate((overlap, x))
        peak = max(peak, float(np.max(np.abs(x))))
        left = margin if len(overlap) else 0
        stop = len(joined) if count == reader.frames else len(joined) - margin
        for channel in joined.T:
            y = signal.resample_poly(channel, 4, 1)
            peak = max(peak, float(np.max(np.abs(y[4*left:4*stop]))))
        overlap = joined[-2*margin:].copy()
        y = x.astype("float64")
        for i, (b, a) in enumerate(filters):
            y, states[i] = signal.lfilter(b, a, y, axis=0, zi=states[i])
        energy = np.sum(y*y, axis=1)
        for i, (size, step) in enumerate(windows):
            data = np.concatenate((carry[i], energy))
            result = _windows(np, data[:, None], size, step)[:, 0]
            levels[i].append(result)
            carry[i] = data[len(result)*step:].copy()
    if count != reader.frames or not count or peak < 1e-8:
        raise ValueError("Invalid, incomplete or silent audio")
    return dict(peak_dbtp=_db(peak), **_summary(np, *(np.concatenate(v) for v in levels)))
