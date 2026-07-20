#!/usr/bin/env python3
"""Decode captured OPD100 profile frames without contacting or writing a device."""

from __future__ import annotations

import argparse
import json
import math
import struct
import sys
from pathlib import Path
from typing import Any

from common import EXIT_SAFETY, ToolError, emit, envelope, fail

FRAME_BYTES = 32
FRAME_COUNT = 24
SUPPORTED_DEVICE_IDS = {1260, 1276}
TYPE_LIVE_X = 1
TYPE_LIVE_Z = 2
TYPE_REFERENCE_X = 3
TYPE_REFERENCE_Z = 4
SCALE = 0.00244
X_OFFSET = -79.93318
SOURCE_URL = "https://github.com/ifm/python-opd100-example"


def load_frames(path: Path) -> list[bytes]:
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ToolError(f"Cannot read frame file {path}: {exc}") from exc
    if not isinstance(document, list):
        raise ToolError(f"Frame file must contain a JSON array: {path}")
    frames: list[bytes] = []
    for index, value in enumerate(document, start=1):
        if not isinstance(value, str):
            raise ToolError(f"Frame {index} in {path} is not a hexadecimal string")
        try:
            frame = bytes.fromhex(value)
        except ValueError as exc:
            raise ToolError(f"Frame {index} in {path} is invalid hex") from exc
        if len(frame) != FRAME_BYTES:
            raise ToolError(
                f"Frame {index} in {path} has {len(frame)} bytes; expected {FRAME_BYTES}"
            )
        frames.append(frame)
    if len(frames) != FRAME_COUNT:
        raise ToolError(f"{path} has {len(frames)} frames; expected {FRAME_COUNT}")
    return frames


def validate_sequence(frames: list[bytes], expected_type: int) -> None:
    for expected_number, frame in enumerate(frames, start=1):
        actual_number = frame[31] & 0x1F
        actual_type = frame[31] >> 5
        if actual_number != expected_number or actual_type != expected_type:
            raise ToolError(
                "OPD frame sequence/type mismatch",
                diagnostics={
                    "expected_frame": expected_number,
                    "actual_frame": actual_number,
                    "expected_type": expected_type,
                    "actual_type": actual_type,
                },
            )


def extract_payload(frames: list[bytes]) -> bytes:
    output = bytearray()
    for index, frame in enumerate(frames):
        start = 14 if index == FRAME_COUNT - 1 else 0
        end_inclusive = 27 if index == 0 else 29
        output.extend(reversed(frame[start : end_inclusive + 1]))
    return bytes(output)


def convert_points(payload: bytes, *, x_axis: bool) -> list[float | None]:
    if len(payload) % 2:
        raise ToolError("Extracted OPD payload is not aligned to uint16 values")
    result: list[float | None] = []
    for offset in range(0, len(payload), 2):
        raw = struct.unpack("<H", payload[offset : offset + 2])[0]
        if raw > 65519:
            result.append(None)
        elif x_axis:
            result.append(raw * SCALE + X_OFFSET)
        else:
            result.append(raw * SCALE)
    return result


def decode_profiles(
    x_frames: list[bytes],
    z_frames: list[bytes],
    *,
    reference: bool,
) -> dict[str, Any]:
    x_type = TYPE_REFERENCE_X if reference else TYPE_LIVE_X
    z_type = TYPE_REFERENCE_Z if reference else TYPE_LIVE_Z
    validate_sequence(x_frames, x_type)
    validate_sequence(z_frames, z_type)
    match_byte = x_frames[0][29]
    return {
        "mode": "reference" if reference else "live",
        "matched": bool(match_byte >> 7),
        "matching_value": match_byte & 0x7F,
        "x": convert_points(extract_payload(x_frames), x_axis=True),
        "z": convert_points(extract_payload(z_frames), x_axis=False),
        "unit": "mm",
    }


def parser() -> argparse.ArgumentParser:
    result = argparse.ArgumentParser(description=__doc__)
    commands = result.add_subparsers(dest="command", required=True)
    decode = commands.add_parser("decode")
    decode.add_argument("--device-id", type=int, required=True)
    decode.add_argument("--x-frames", type=Path, required=True)
    decode.add_argument("--z-frames", type=Path, required=True)
    decode.add_argument("--reference", action="store_true")
    return result


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    operation = "decode_opd_profile_frames"
    target = {"device_id": args.device_id}
    try:
        if args.device_id not in SUPPORTED_DEVICE_IDS:
            raise ToolError(
                "This frame protocol is verified only for OPD100 example device IDs "
                "1260 and 1276. OPD101 device ID 1261 must not use it without the "
                "separate verified protocol.",
                EXIT_SAFETY,
            )
        data = decode_profiles(
            load_frames(args.x_frames),
            load_frames(args.z_frames),
            reference=args.reference,
        )
        emit(
            envelope(
                ok=True,
                operation=operation,
                target=target,
                identity={"vendor_id": 310, "device_id": args.device_id},
                data=data,
                diagnostics=[
                    "Offline decoder only; it never sends PDOut or System Commands."
                ],
                sources=[SOURCE_URL],
            )
        )
        return 0
    except ToolError as exc:
        return fail(operation, exc, target=target)


if __name__ == "__main__":
    sys.exit(main())
