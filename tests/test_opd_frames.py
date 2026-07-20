from __future__ import annotations

import pytest

from common import ToolError
from opd_profile_frames import (
    FRAME_COUNT,
    TYPE_LIVE_X,
    TYPE_LIVE_Z,
    decode_profiles,
)


def frames(data_type):
    result = []
    for number in range(1, FRAME_COUNT + 1):
        frame = bytearray(32)
        frame[31] = (data_type << 5) | number
        result.append(bytes(frame))
    return result


def test_decodes_352_synthetic_points():
    x = frames(TYPE_LIVE_X)
    z = frames(TYPE_LIVE_Z)
    data = decode_profiles(x, z, reference=False)
    assert len(data["x"]) == 352
    assert len(data["z"]) == 352
    assert data["x"][0] == pytest.approx(-79.93318)
    assert data["z"][0] == 0


def test_rejects_sequence_mismatch():
    x = frames(TYPE_LIVE_X)
    z = frames(TYPE_LIVE_Z)
    broken = bytearray(x[2])
    broken[31] = (TYPE_LIVE_X << 5) | 8
    x[2] = bytes(broken)
    with pytest.raises(ToolError):
        decode_profiles(x, z, reference=False)
