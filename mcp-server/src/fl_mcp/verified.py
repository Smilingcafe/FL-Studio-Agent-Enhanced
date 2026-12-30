"""Batch edits on FL-exposed generator or mixer controls."""

from math import isfinite


def patch_verified(target, changes: dict[int, float], *, expected: dict[int, str], tolerance: float = 0.002):
    """Require exact labels, read back the entire batch and restore on any mismatch."""
    if not changes or changes.keys() != expected.keys() or not 0 <= tolerance <= 0.05:
        raise ValueError("Supply an expected name for every index and tolerance in 0..0.05")
    for i, value in changes.items():
        if type(i) is not int or not 0 <= i < 8192 or type(value) not in (int, float) or not 0 <= value <= 1:
            raise ValueError("Expected integer indices 0..8191 and normalized values 0..1")

    def snapshot():
        rows = {p.index: p for p in target.params(limit=max(changes) + 1)}
        if any(i not in rows or rows[i].name != expected[i] for i in changes):
            raise ValueError("Parameter map changed. Inspect params() again.")
        return {i: rows[i].value for i in changes}

    before = snapshot()
    attempted = []
    try:
        for i, value in changes.items():
            attempted.append(i)
            target.set_param(i, float(value))
        after = snapshot()
        if any(not isfinite(after[i]) or abs(after[i] - v) > tolerance for i, v in changes.items()):
            raise ValueError(f"Plugin quantized or rejected controls: {after}")  # noqa: TRY301
        return {"before": before, "after": after}  # noqa: TRY300
    except Exception as cause:
        failures = []
        try:
            snapshot()
            for i in reversed(attempted):
                try:
                    target.set_param(i, before[i])
                except Exception as error:  # noqa: BLE001 - report all rollback failures
                    failures.append(str(error))
            restored = snapshot()
            failures.extend(str(i) for i in before if abs(restored[i] - before[i]) > tolerance)
        except Exception as error:  # noqa: BLE001 - report all rollback failures
            failures.append(str(error))
        if failures:
            raise RuntimeError(f"Rollback incomplete: {failures}; previous values: {before}") from cause
        raise
