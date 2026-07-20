#!/usr/bin/env python3
"""Inspect an IO-Link IODD 1.1 XML or ZIP package and emit a device profile."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from typing import Any, Iterable

from common import EXIT_VALIDATION, ToolError, emit, envelope, fail

SCHEMA_VERSION = "1.0.0"


def local_name(tag: str) -> str:
    return tag.split("}", 1)[-1]


def children(element: ET.Element, name: str) -> Iterable[ET.Element]:
    return (item for item in list(element) if local_name(item.tag) == name)


def first_child(element: ET.Element, *names: str) -> ET.Element | None:
    wanted = set(names)
    return next((item for item in list(element) if local_name(item.tag) in wanted), None)


def descendants(element: ET.Element, name: str) -> Iterable[ET.Element]:
    return (item for item in element.iter() if local_name(item.tag) == name)


def xsi_type(element: ET.Element | None) -> str | None:
    if element is None:
        return None
    for key, value in element.attrib.items():
        if local_name(key) == "type":
            return value
    return None


def load_iodd(path: Path) -> tuple[bytes, str]:
    if not path.is_file():
        raise ToolError(f"IODD input does not exist: {path}")
    if path.suffix.lower() == ".xml":
        return path.read_bytes(), path.name
    if path.suffix.lower() != ".zip":
        raise ToolError("Input must be an IODD XML or ZIP file")
    try:
        with zipfile.ZipFile(path) as archive:
            candidates = [
                name
                for name in archive.namelist()
                if re.search(r"-IODD1(?:\.1)?\.xml$", name, re.IGNORECASE)
                and not re.search(r"-[a-z]{2}\.xml$", name, re.IGNORECASE)
            ]
            if not candidates:
                candidates = [
                    name
                    for name in archive.namelist()
                    if name.lower().endswith(".xml")
                    and "iodd" in Path(name).name.lower()
                    and not re.search(r"-[a-z]{2}\.xml$", name, re.IGNORECASE)
                ]
            if len(candidates) != 1:
                raise ToolError(
                    "ZIP must contain exactly one non-localized IODD XML",
                    diagnostics={"candidates": sorted(candidates)},
                )
            return archive.read(candidates[0]), candidates[0]
    except zipfile.BadZipFile as exc:
        raise ToolError(f"Invalid ZIP archive: {exc}") from exc


def parse_number(value: str | None) -> Any:
    if value is None:
        return None
    try:
        return int(value, 0)
    except ValueError:
        try:
            return float(value)
        except ValueError:
            return value


def build_text_map(root: ET.Element) -> dict[str, str]:
    result: dict[str, str] = {}
    for item in root.iter():
        if local_name(item.tag) == "Text" and item.attrib.get("id"):
            value = item.attrib.get("value")
            if value is None:
                value = (item.text or "").strip()
            result[item.attrib["id"]] = value
    return result


def resolve_text(element: ET.Element | None, texts: dict[str, str]) -> str | None:
    if element is None:
        return None
    text_id = element.attrib.get("textId")
    if text_id:
        return texts.get(text_id, text_id)
    return element.attrib.get("value") or (element.text or "").strip() or None


def datatype_definitions(root: ET.Element) -> dict[str, ET.Element]:
    return {
        item.attrib["id"]: item
        for item in root.iter()
        if local_name(item.tag) == "Datatype" and item.attrib.get("id")
    }


def resolve_datatype(
    container: ET.Element,
    definitions: dict[str, ET.Element],
) -> ET.Element | None:
    direct = first_child(container, "Datatype", "SimpleDatatype")
    if direct is not None:
        reference = first_child(direct, "DatatypeRef")
        if reference is not None:
            return definitions.get(reference.attrib.get("datatypeId", ""))
        return direct
    reference = first_child(container, "DatatypeRef")
    if reference is not None:
        return definitions.get(reference.attrib.get("datatypeId", ""))
    return None


def datatype_info(element: ET.Element | None) -> dict[str, Any]:
    if element is None:
        return {"type": "unknown", "bit_length": None, "signed": False}
    kind = xsi_type(element) or local_name(element.tag)
    bits = parse_number(element.attrib.get("bitLength"))
    if bits is None and kind == "BooleanT":
        bits = 1
    if bits is None and kind == "StringT":
        fixed = parse_number(element.attrib.get("fixedLength"))
        bits = fixed * 8 if isinstance(fixed, int) else None
    return {
        "type": kind,
        "bit_length": bits,
        "signed": kind == "IntegerT",
        "encoding": element.attrib.get("encoding"),
    }


def single_values(
    datatype: ET.Element | None,
    texts: dict[str, str],
) -> dict[str, str]:
    result: dict[str, str] = {}
    if datatype is None:
        return result
    for item in descendants(datatype, "SingleValue"):
        value = item.attrib.get("value")
        if value is None:
            continue
        name = resolve_text(first_child(item, "Name"), texts)
        result[str(value)] = name or "special"
    return result


def ranges(datatype: ET.Element | None) -> list[dict[str, Any]]:
    if datatype is None:
        return []
    return [
        {
            "lower": parse_number(item.attrib.get("lowerValue")),
            "upper": parse_number(item.attrib.get("upperValue")),
        }
        for item in descendants(datatype, "ValueRange")
    ]


def scale_metadata(container: ET.Element) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for name, key in (("Gradient", "scale"), ("Offset", "offset")):
        item = next(descendants(container, name), None)
        if item is not None:
            value = (
                item.attrib.get("value")
                or item.attrib.get("gradient")
                or item.attrib.get("offset")
                or (item.text or "").strip()
            )
            if value:
                result[key] = parse_number(value)
    return result


def process_block(
    element: ET.Element,
    direction: str,
    definitions: dict[str, ET.Element],
    texts: dict[str, str],
) -> dict[str, Any]:
    datatype = resolve_datatype(element, definitions)
    fields: list[dict[str, Any]] = []
    if datatype is not None:
        for record in descendants(datatype, "RecordItem"):
            field_datatype = resolve_datatype(record, definitions)
            info = datatype_info(field_datatype)
            field: dict[str, Any] = {
                "id": f"subindex_{record.attrib.get('subindex', len(fields) + 1)}",
                "name": resolve_text(first_child(record, "Name"), texts),
                "subindex": parse_number(record.attrib.get("subindex")),
                "bit_offset": parse_number(record.attrib.get("bitOffset")),
                **info,
            }
            field.update(scale_metadata(record))
            values = single_values(field_datatype, texts)
            if values:
                special = {
                    key: value
                    for key, value in values.items()
                    if re.search(
                        r"(^UL$|^OL$|no.?data|invalid|out.?of.?range|underload|overload)",
                        value,
                        re.IGNORECASE,
                    )
                }
                enumerations = {
                    key: value for key, value in values.items() if key not in special
                }
                if special:
                    field["special_values"] = special
                if enumerations:
                    field["enumerations"] = enumerations
            valid_ranges = ranges(field_datatype)
            if valid_ranges:
                field["valid_ranges"] = valid_ranges
            fields.append(field)
    condition = first_child(element.getparent(), "Condition") if hasattr(element, "getparent") else None
    return {
        "id": element.attrib.get("id"),
        "direction": direction,
        "bit_length": parse_number(element.attrib.get("bitLength")),
        "name": resolve_text(first_child(element, "Name"), texts),
        "condition": condition.attrib if condition is not None else None,
        "fields": fields,
    }


def build_profile(xml_bytes: bytes, source_name: str) -> dict[str, Any]:
    try:
        root = ET.fromstring(xml_bytes)
    except ET.ParseError as exc:
        raise ToolError(f"Invalid IODD XML: {exc}") from exc
    if local_name(root.tag) != "IODevice":
        raise ToolError(f"Unexpected root element: {local_name(root.tag)}")

    texts = build_text_map(root)
    definitions = datatype_definitions(root)
    document = next(descendants(root, "DocumentInfo"), None)
    identity_element = next(descendants(root, "DeviceIdentity"), None)
    variant = next(descendants(root, "DeviceVariant"), None)
    if identity_element is None:
        raise ToolError("IODD does not contain DeviceIdentity")

    identity = {
        "vendor_id": parse_number(identity_element.attrib.get("vendorId")),
        "vendor_name": identity_element.attrib.get("vendorName"),
        "device_id": parse_number(identity_element.attrib.get("deviceId")),
        "product_id": variant.attrib.get("productId") if variant is not None else None,
        "product_name": resolve_text(
            first_child(variant, "Name") if variant is not None else None,
            texts,
        ),
    }
    process_data: list[dict[str, Any]] = []
    for item in root.iter():
        name = local_name(item.tag)
        if name == "ProcessDataIn":
            process_data.append(process_block(item, "in", definitions, texts))
        elif name == "ProcessDataOut":
            process_data.append(process_block(item, "out", definitions, texts))

    variables: list[dict[str, Any]] = []
    for item in descendants(root, "Variable"):
        datatype = resolve_datatype(item, definitions)
        variables.append(
            {
                "id": item.attrib.get("id"),
                "name": resolve_text(first_child(item, "Name"), texts),
                "index": parse_number(item.attrib.get("index")),
                "access": item.attrib.get("accessRights"),
                "default": parse_number(item.attrib.get("defaultValue")),
                **datatype_info(datatype),
            }
        )

    events = [
        {
            "code": parse_number(item.attrib.get("code")),
            "type": item.attrib.get("type"),
            "name": resolve_text(first_child(item, "Name"), texts),
        }
        for item in descendants(root, "Event")
    ]

    return {
        "schema_version": SCHEMA_VERSION,
        "identity": identity,
        "iodd_revision": {
            "profile_revision": "1.1",
            "document_version": document.attrib.get("version") if document is not None else None,
            "release_date": document.attrib.get("releaseDate") if document is not None else None,
        },
        "process_data": process_data,
        "variables": variables,
        "events": events,
        "special_values": {},
        "sources": [
            {
                "type": "local_iodd",
                "name": source_name,
                "sha256": hashlib.sha256(xml_bytes).hexdigest(),
                "redistribution": "not_assessed",
            }
        ],
    }


def parser() -> argparse.ArgumentParser:
    result = argparse.ArgumentParser(description=__doc__)
    result.add_argument("input", type=Path, help="IODD XML or ZIP package")
    result.add_argument("--output", type=Path, help="Write the profile JSON")
    return result


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    operation = "inspect_iodd"
    try:
        xml_bytes, source_name = load_iodd(args.input)
        profile = build_profile(xml_bytes, source_name)
        result = envelope(
            ok=True,
            operation=operation,
            target=str(args.input),
            identity=profile["identity"],
            data=profile,
            sources=profile["sources"],
        )
        if args.output:
            args.output.write_text(
                json.dumps(profile, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
            result["data"] = {"output": str(args.output), "profile": profile}
        emit(result)
        return 0
    except ToolError as exc:
        return fail(operation, exc, target=str(args.input))
    except OSError as exc:
        return fail(
            operation,
            ToolError(str(exc), EXIT_VALIDATION),
            target=str(args.input),
        )


if __name__ == "__main__":
    sys.exit(main())
