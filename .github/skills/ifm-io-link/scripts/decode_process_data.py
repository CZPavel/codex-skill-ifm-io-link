#!/usr/bin/env python3
"""Decode IO-Link process data from a machine-readable device profile."""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

from common import ToolError, emit, envelope, fail


def normalize_hex(value: str) -> str:
    cleaned = re.sub(r"[\s:_-]", "", value)
    if cleaned.lower().startswith("0x"):
        cleaned = cleaned[2:]
    if not cleaned or len(cleaned) % 2 or not re.fullmatch(r"[0-9a-fA-F]+", cleaned):
        raise ToolError("Process data must be a non-empty, even-length hexadecimal string")
    return cleaned.upper()


def profiles_from_document(document: Any) -> list[dict[str, Any]]:
    if isinstance(document, list):
        return document
    if isinstance(document, dict) and isinstance(document.get("profiles"), list):
        return document["profiles"]
    if isinstance(document, dict) and "identity" in document:
        return [document]
    raise ToolError("Unsupported profile document shape")


def select_profile(document: Any, selector: str) -> dict[str, Any]:
    selector_lower = selector.lower()
    for profile in profiles_from_document(document):
        identity = profile.get("identity", {})
        candidates = {
            str(identity.get("product_id", "")).lower(),
            str(identity.get("product_name", "")).lower(),
            str(identity.get("device_id", "")).lower(),
        }
        if selector_lower in candidates:
            return profile
    raise ToolError(f"No profile matches selector: {selector}")


def select_process(
    profile: dict[str, Any],
    direction: str,
    process_id: str | None,
) -> dict[str, Any]:
    candidates = [
        item
        for item in profile.get("process_data", [])
        if item.get("direction") == direction
    ]
    if process_id:
        candidates = [item for item in candidates if item.get("id") == process_id]
    if len(candidates) != 1:
        raise ToolError(
            "Process-data selection is ambiguous or missing",
            diagnostics={
                "direction": direction,
                "process_id": process_id,
                "candidates": [item.get("id") for item in candidates],
            },
        )
    return candidates[0]


def decode_field(record: int, field: dict[str, Any]) -> dict[str, Any]:
    offset = field.get("bit_offset")
    bits = field.get("bit_length")
    if not isinstance(offset, int) or not isinstance(bits, int) or bits < 1:
        raise ToolError(f"Field has invalid bit geometry: {field.get('id')}")
    mask = (1 << bits) - 1
    unsigned = (record >> offset) & mask
    raw = unsigned
    if field.get("signed") or field.get("type") == "IntegerT":
        sign_bit = 1 << (bits - 1)
        if unsigned & sign_bit:
            raw = unsigned - (1 << bits)
    if field.get("type") == "BooleanT":
        raw = bool(unsigned)

    special_values = field.get("special_values") or {}
    special = special_values.get(str(raw))
    if special is None:
        special = special_values.get(str(unsigned))
    if special is None:
        special = special_values.get(f"0x{unsigned:0{(bits + 3) // 4}X}")

    scale = field.get("scale", 1)
    offset_value = field.get("offset", 0)
    value: Any = raw
    if special is None and isinstance(raw, (int, float)) and not isinstance(raw, bool):
        value = raw * scale + offset_value
    if special is not None:
        value = None

    result = {
        "id": field.get("id"),
        "name": field.get("name"),
        "bit_offset": offset,
        "bit_length": bits,
        "type": field.get("type"),
        "raw_unsigned": unsigned,
        "raw": raw,
        "value": value,
    }
    if field.get("unit"):
        result["unit"] = field["unit"]
    enumerations = field.get("enumerations") or {}
    label = enumerations.get(str(raw))
    if label is None:
        label = enumerations.get(str(unsigned))
    if label is not None:
        result["label"] = label
    if special is not None:
        result["special"] = special
    return result


def decode(
    profile: dict[str, Any],
    raw_hex: str,
    *,
    direction: str = "in",
    process_id: str | None = None,
) -> dict[str, Any]:
    process = select_process(profile, direction, process_id)
    normalized = normalize_hex(raw_hex)
    expected_bits = process.get("bit_length")
    if not isinstance(expected_bits, int) or expected_bits < 1:
        raise ToolError("Selected process map has no valid bit_length")
    actual_bits = len(normalized) * 4
    if actual_bits != expected_bits:
        raise ToolError(
            f"Process-data length mismatch: expected {expected_bits} bits, got {actual_bits}",
            diagnostics={"expected_hex_chars": expected_bits // 4, "actual_hex_chars": len(normalized)},
        )
    record = int(normalized, 16)
    return {
        "process_id": process.get("id"),
        "direction": direction,
        "bit_length": expected_bits,
        "raw_hex": normalized,
        "fields": [decode_field(record, field) for field in process.get("fields", [])],
    }


def parser() -> argparse.ArgumentParser:
    result = argparse.ArgumentParser(description=__doc__)
    result.add_argument("profile", type=Path, help="Profile JSON or profile collection")
    result.add_argument("selector", help="Product ID, product name or numeric device ID")
    result.add_argument("hex", help="Raw process data in hexadecimal")
    result.add_argument("--direction", choices=("in", "out"), default="in")
    result.add_argument("--process-id", help="Required when the direction has multiple modes")
    return result


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    operation = "decode_process_data"
    try:
        document = json.loads(args.profile.read_text(encoding="utf-8"))
        profile = select_profile(document, args.selector)
        decoded = decode(
            profile,
            args.hex,
            direction=args.direction,
            process_id=args.process_id,
        )
        emit(
            envelope(
                ok=True,
                operation=operation,
                target={"profile": str(args.profile), "selector": args.selector},
                identity=profile.get("identity"),
                data=decoded,
                sources=profile.get("sources"),
            )
        )
        return 0
    except (OSError, json.JSONDecodeError) as exc:
        return fail(operation, ToolError(str(exc)), target=str(args.profile))
    except ToolError as exc:
        return fail(operation, exc, target=str(args.profile))


if __name__ == "__main__":
    sys.exit(main())
