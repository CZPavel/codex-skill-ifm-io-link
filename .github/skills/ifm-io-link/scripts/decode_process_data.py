#!/usr/bin/env python3
"""Decode IO-Link process data from a schema 1.0/1.1 device profile."""

from __future__ import annotations

import argparse
import json
import math
import re
import struct
import sys
from pathlib import Path
from typing import Any

from common import ToolError, emit, envelope, fail

INTEGER_TYPES = {"Integer", "IntegerT"}
UNSIGNED_TYPES = {"UInteger", "UIntegerT"}
BOOLEAN_TYPES = {"Boolean", "BooleanT"}
FLOAT_TYPES = {"Float", "Float32T", "Float64T"}
STRING_TYPES = {"String", "StringT"}
OCTET_TYPES = {"OctetString", "OctetStringT"}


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


def parse_mode_values(values: list[str] | None) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for item in values or []:
        if "=" not in item:
            raise ToolError(f"Mode value must use VARIABLE=VALUE syntax: {item}")
        key, text = item.split("=", 1)
        key = key.strip()
        text = text.strip()
        if not key or not text:
            raise ToolError(f"Mode value must use VARIABLE=VALUE syntax: {item}")
        try:
            value: Any = int(text, 0)
        except ValueError:
            value = text
        if key in result and result[key] != value:
            raise ToolError(f"Conflicting values supplied for mode variable {key}")
        result[key] = value
    return result


def _condition_matches(condition: dict[str, Any] | None, mode_values: dict[str, Any]) -> bool:
    if not condition:
        return not mode_values
    variable_id = condition.get("variable_id")
    if variable_id not in mode_values:
        return False
    return mode_values[variable_id] == condition.get("equals")


def select_process(
    profile: dict[str, Any],
    direction: str,
    process_id: str | None,
    mode_values: dict[str, Any] | None = None,
) -> dict[str, Any]:
    candidates = [
        item for item in profile.get("process_data", []) if item.get("direction") == direction
    ]
    if process_id:
        candidates = [item for item in candidates if item.get("id") == process_id]
    elif mode_values:
        candidates = [
            item for item in candidates if _condition_matches(item.get("condition"), mode_values)
        ]
    if len(candidates) != 1:
        conditions = []
        for item in candidates:
            condition = item.get("condition")
            conditions.append({"process_id": item.get("id"), "condition": condition})
        if not candidates:
            conditions = [
                {"process_id": item.get("id"), "condition": item.get("condition")}
                for item in profile.get("process_data", [])
                if item.get("direction") == direction
            ]
        required_reads = []
        seen = set()
        for item in conditions:
            condition = item.get("condition") or {}
            key = (
                condition.get("variable_id"),
                condition.get("index"),
                condition.get("subindex", 0),
            )
            if key[0] and key not in seen:
                seen.add(key)
                required_reads.append(
                    {
                        "variable_id": key[0],
                        "index": key[1],
                        "subindex": key[2],
                    }
                )
        raise ToolError(
            "Process-data selection is ambiguous or missing. Supply an exact "
            "--process-id or read the listed ISDU selector and pass --mode-value.",
            diagnostics={
                "direction": direction,
                "process_id": process_id,
                "mode_values": mode_values or {},
                "candidates": conditions,
                "required_isdu_reads": required_reads,
            },
        )
    return candidates[0]


def _bits(record: int, offset: int, length: int) -> int:
    return (record >> offset) & ((1 << length) - 1)


def _signed(unsigned: int, bits: int) -> int:
    sign_bit = 1 << (bits - 1)
    return unsigned - (1 << bits) if unsigned & sign_bit else unsigned


def _lookup(mapping: dict[str, Any], raw: Any, unsigned: int, bits: int) -> Any:
    keys = [str(raw), str(unsigned), f"0x{unsigned:0{(bits + 3) // 4}X}"]
    for key in keys:
        if key in mapping:
            return mapping[key]
    return None


def _binary_value(unsigned: int, bits: int, datatype: str) -> tuple[Any, str | None]:
    if datatype in BOOLEAN_TYPES:
        if bits != 1:
            return unsigned, "unsupported_datatype"
        return bool(unsigned), None
    if datatype in INTEGER_TYPES:
        return _signed(unsigned, bits), None
    if datatype in UNSIGNED_TYPES:
        return unsigned, None
    if datatype in FLOAT_TYPES:
        if bits not in {32, 64}:
            return unsigned, "unsupported_datatype"
        fmt = ">f" if bits == 32 else ">d"
        value = struct.unpack(fmt, unsigned.to_bytes(bits // 8, "big"))[0]
        return value, None
    if datatype in STRING_TYPES | OCTET_TYPES:
        if bits % 8:
            return unsigned, "unsupported_datatype"
        raw_bytes = unsigned.to_bytes(bits // 8, "big")
        if datatype in OCTET_TYPES:
            return raw_bytes.hex().upper(), None
        try:
            return raw_bytes.rstrip(b"\x00").decode("utf-8"), None
        except UnicodeDecodeError:
            return raw_bytes.hex().upper(), "unsupported_datatype"
    return f"0x{unsigned:0{(bits + 3) // 4}X}", "unsupported_datatype"


def _engineering_value(
    raw: Any,
    engineering: dict[str, Any],
    *,
    record: int,
) -> tuple[Any, str, int | None]:
    evidence_status = engineering.get("evidence_level") or engineering.get("status")
    unit = engineering.get("unit")
    unit_code = engineering.get("unit_code")
    if evidence_status in {"unresolved", "unverified"}:
        return None, "unresolved_scale", None
    if unit_code is not None and not unit:
        return None, "unresolved_unit", None
    if not isinstance(raw, (int, float)) or isinstance(raw, bool):
        return raw, "raw_only", None

    model = engineering.get("model")
    if model == "linear":
        gradient = engineering.get("gradient")
        offset = engineering.get("offset", 0)
        if not isinstance(gradient, (int, float)) or not isinstance(offset, (int, float)):
            return None, "unresolved_scale", None
        return raw * gradient + offset, "resolved", None

    if model == "decimal_exponent":
        exponent_spec = engineering.get("scale_exponent")
        if not isinstance(exponent_spec, dict):
            return None, "unresolved_scale", None
        bit_offset = exponent_spec.get("bit_offset")
        bit_length = exponent_spec.get("bit_length", 8)
        if not isinstance(bit_offset, int) or not isinstance(bit_length, int) or bit_length < 1:
            return None, "unresolved_scale", None
        exponent = _signed(_bits(record, bit_offset, bit_length), bit_length)
        base_value = raw * math.pow(10, exponent)
        display_to_base = engineering.get("display_to_base", 1)
        offset = engineering.get("offset", 0)
        if not isinstance(display_to_base, (int, float)) or display_to_base == 0:
            return None, "unresolved_unit", exponent
        if not isinstance(offset, (int, float)):
            return None, "unresolved_scale", exponent
        return base_value / display_to_base + offset, "resolved", exponent

    return None, "unresolved_scale", None


def decode_field(record: int, field: dict[str, Any]) -> dict[str, Any]:
    offset = field.get("bit_offset")
    bits = field.get("bit_length")
    if not isinstance(offset, int) or not isinstance(bits, int) or bits < 1:
        raise ToolError(f"Field has invalid bit geometry: {field.get('id')}")
    unsigned = _bits(record, offset, bits)
    signed = _signed(unsigned, bits)
    datatype = str(field.get("type", ""))
    raw, datatype_error = _binary_value(unsigned, bits, datatype)

    special_values = field.get("special_values") or {}
    special = _lookup(special_values, raw, unsigned, bits)
    enumerations = field.get("enumerations") or {}
    label = _lookup(enumerations, raw, unsigned, bits)

    engineering = field.get("engineering")
    if engineering is None and "scale" in field:
        engineering = {
            "model": "linear",
            "gradient": field["scale"],
            "offset": field.get("offset", 0),
            "unit": field.get("unit"),
            "evidence_level": "legacy_profile",
            "source_ids": [],
        }

    scale_exponent = None
    option_status_raw = None
    option_spec = (engineering or {}).get("option_status")
    if isinstance(option_spec, dict):
        option_bit_offset = option_spec.get("bit_offset")
        option_bit_length = option_spec.get("bit_length", 8)
        if isinstance(option_bit_offset, int) and isinstance(option_bit_length, int):
            option_status_raw = _bits(record, option_bit_offset, option_bit_length)
    if special is not None:
        value = None
        status = "special_value"
    elif datatype_error:
        value = None if isinstance(raw, (int, float)) else raw
        status = datatype_error
    elif label is not None:
        value = raw
        status = "enum"
    elif enumerations:
        value = raw
        status = "unmapped_enum"
    elif datatype in BOOLEAN_TYPES:
        value = raw
        status = "resolved"
    elif datatype in FLOAT_TYPES | STRING_TYPES | OCTET_TYPES:
        value = raw
        status = "raw_only" if engineering is None else "resolved"
    elif engineering is not None:
        value, status, scale_exponent = _engineering_value(
            raw, engineering, record=record
        )
    else:
        value = None
        status = "raw_only"

    result = {
        "id": field.get("id"),
        "name": field.get("name"),
        "bit_offset": offset,
        "bit_length": bits,
        "type": datatype,
        "raw_unsigned": unsigned,
        "raw_signed": signed,
        "raw": raw,
        "value": value,
        "unit": (engineering or {}).get("unit") or field.get("unit"),
        "unit_code": (engineering or {}).get("unit_code"),
        "gradient": (engineering or {}).get("gradient"),
        "offset": (engineering or {}).get("offset"),
        "scale_exponent": scale_exponent,
        "option_status_raw": option_status_raw,
        "special": special,
        "label": label,
        "interpretation_status": status,
        "evidence": {
            "level": (engineering or {}).get("evidence_level")
            or (engineering or {}).get("status"),
            "source_ids": (engineering or {}).get("source_ids", []),
        },
    }
    return result


def decode(
    profile: dict[str, Any],
    raw_hex: str,
    *,
    direction: str = "in",
    process_id: str | None = None,
    mode_values: dict[str, Any] | None = None,
) -> dict[str, Any]:
    process = select_process(profile, direction, process_id, mode_values)
    normalized = normalize_hex(raw_hex)
    expected_bits = process.get("bit_length")
    if not isinstance(expected_bits, int) or expected_bits < 1:
        raise ToolError("Selected process map has no valid bit_length")
    actual_bits = len(normalized) * 4
    if actual_bits != expected_bits:
        diagnostics: dict[str, Any] = {
            "expected_hex_chars": (expected_bits + 3) // 4,
            "actual_hex_chars": len(normalized),
        }
        if profile.get("identity", {}).get("device_id") == 1261 and actual_bits == 256:
            marker = int(normalized[-2:], 16)
            diagnostics["frame_classification"] = {
                "classification": "possible_opd100_style_frame",
                "frame_type": marker >> 5,
                "frame_number": marker & 0x1F,
                "evidence": "derived",
                "accepted_as_opd101_pdin": False,
            }
        raise ToolError(
            f"Process-data length mismatch: expected {expected_bits} bits, got {actual_bits}",
            diagnostics=diagnostics,
        )
    record = int(normalized, 16)
    return {
        "process_id": process.get("id"),
        "direction": direction,
        "condition": process.get("condition"),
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
    result.add_argument("--process-id", help="Exact process-data map ID")
    result.add_argument(
        "--mode-value",
        action="append",
        default=[],
        metavar="VARIABLE=VALUE",
        help="Resolved ISDU selector; repeat for multiple conditions",
    )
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
            mode_values=parse_mode_values(args.mode_value),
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
