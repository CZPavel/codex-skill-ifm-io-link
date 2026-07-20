from __future__ import annotations

import pytest

from common import ToolError
from opd_profile_frames import (
    FRAME_COUNT,
    TYPE_LIVE_X,
    TYPE_LIVE_Z,
    classify_frame,
    decode_profiles,
    main,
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


def test_classifies_opd101_pdin_and_only_derives_opd100_style_marker():
    pdin = classify_frame("005A0000005F000001F4FB00FF06FB00007DFB02", device_id=1261)
    assert pdin["classification"] == "opd101_pdin"
    assert pdin["accepted_as_opd101_pdin"] is True

    captured = classify_frame(
        "6DB66D526CEB6C826C196BA96B3A6ACF6A686A0069996916689E682B67B70346",
        device_id=1261,
    )
    assert captured["classification"] == "possible_opd100_style_frame"
    assert captured["frame_type"] == 2
    assert captured["frame_number"] == 6
    assert captured["accepted_as_opd101_pdin"] is False
    assert captured["evidence"] == "derived"


def test_opd100_decoder_refuses_device_1261(tmp_path, capsys):
    frame_file = tmp_path / "frames.json"
    frame_file.write_text("[]", encoding="utf-8")
    code = main(
        [
            "decode",
            "--device-id",
            "1261",
            "--x-frames",
            str(frame_file),
            "--z-frames",
            str(frame_file),
        ]
    )
    assert code == 5
    assert "must not use it" in capsys.readouterr().out
