from types import SimpleNamespace

import pytest

from fl_mcp.sdk import Channel, Effect


class Target:
    def __init__(self):
        self.v = [0.1, 0.3]

    def params(self, limit):
        return [SimpleNamespace(index=i, name=str(i), value=v) for i, v in enumerate(self.v[:limit])]

    def set_param(self, i, v):
        self.v[i] = round(v, 1)
        if v == 0.9:
            raise ValueError("readback failed")


@pytest.mark.parametrize("parent", [Channel, Effect])
def test_batch(parent):
    t = Target()
    expected = {0: "0", 1: "1"}
    for val in (0.9, 0.31):
        with pytest.raises(ValueError):
            parent.patch_verified(t, {0: 0.4, 1: val}, expected=expected)
        assert t.v == [0.1, 0.3]
    with pytest.raises(ValueError):
        parent.patch_verified(t, {1: 0.5}, expected={1: "other"})
    assert t.v == [0.1, 0.3]
    result = parent.patch_verified(t, {0: 0.2, 1: 0.4}, expected=expected)
    assert result == {"before": {0: 0.1, 1: 0.3}, "after": {0: 0.2, 1: 0.4}}
