#!/usr/bin/env python3
"""Inspect IODD 1.1 XML/ZIP inputs and emit evidence-aware device profiles."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import sys
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

from common import EXIT_VALIDATION, ToolError, emit, envelope, fail

SCHEMA_VERSION = "1.1.0"
XML_LANG = "{http://www.w3.org/XML/1998/namespace}lang"

# A deliberately bounded set. Unknown codes remain numeric and unresolved.
UNIT_CODES: dict[int, dict[str, Any]] = {
    1010: {"symbol": "m", "base_unit_code": 1010, "to_base": 1.0},
    1013: {"symbol": "mm", "base_unit_code": 1010, "base_unit": "m", "to_base": 0.001},
    1054: {"symbol": "s", "base_unit_code": 1054, "to_base": 1.0},
    1059: {"symbol": "h", "base_unit_code": 1054, "base_unit": "s", "to_base": 3600.0},
    1077: {"symbol": "Hz", "base_unit_code": 1077, "to_base": 1.0},
    1342: {"symbol": "%", "base_unit_code": 1342, "to_base": 1.0},
}
NUMERIC_TYPES = {"IntegerT", "UIntegerT", "Float32T", "Float64T", "FloatT"}
SPECIAL_PATTERN = re.compile(
    r"(^UL$|^OL$|no.?data|invalid|out.?of.?range|underload|overload)",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class XMLCandidate:
    name: str
    content: bytes
    localized: dict[str, tuple[str, bytes]]


def local_name(tag: str) -> str:
    return tag.split("}", 1)[-1]


def children(element: ET.Element, name: str) -> Iterable[ET.Element]:
    return (item for item in list(element) if local_name(item.tag) == name)


def first_child(element: ET.Element | None, *names: str) -> ET.Element | None:
    if element is None:
        return None
    wanted = set(names)
    return next((item for item in list(element) if local_name(item.tag) in wanted), None)


def descendants(element: ET.Element, name: str) -> Iterable[ET.Element]:
    return (item for item in element.iter() if local_name(item.tag) == name)


def xsi_type(element: ET.Element | None) -> str | None:
    if element is None:
        return None
    for key, value in element.attrib.items():
        if local_name(key) == "type":
            return value.split(":")[-1]
    return None


def parse_number(value: str | None) -> Any:
    if value is None:
        return None
    text = value.strip()
    if text.lower() == "true":
        return True
    if text.lower() == "false":
        return False
    try:
        return int(text, 0)
    except ValueError:
        try:
            return float(text)
        except ValueError:
            return value


def parse_xml(xml_bytes: bytes, *, expected: str | None = None) -> ET.Element:
    try:
        root = ET.fromstring(xml_bytes)
    except ET.ParseError as exc:
        raise ToolError(f"Invalid IODD XML: {exc}") from exc
    if expected and local_name(root.tag) != expected:
        raise ToolError(
            f"Unexpected root element: {local_name(root.tag)}; expected {expected}"
        )
    return root


def build_text_map(*roots: ET.Element | None) -> dict[str, str]:
    result: dict[str, str] = {}
    for root in roots:
        if root is None:
            continue
        for item in root.iter():
            if local_name(item.tag) != "Text" or not item.attrib.get("id"):
                continue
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
    fixed = parse_number(element.attrib.get("fixedLength"))
    if bits is None and kind == "BooleanT":
        bits = 1
    if bits is None and kind in {"StringT", "OctetStringT"} and isinstance(fixed, int):
        bits = fixed * 8
    if kind == "FloatT" and bits == 32:
        kind = "Float32T"
    elif kind == "FloatT" and bits == 64:
        kind = "Float64T"
    return {
        "type": kind,
        "bit_length": bits,
        "signed": kind in {"IntegerT", "Float32T", "Float64T"},
        "encoding": element.attrib.get("encoding"),
        **({"fixed_length": fixed} if isinstance(fixed, int) else {}),
    }


def value_labels(
    datatype: ET.Element | None,
    texts: dict[str, str],
) -> dict[str, str]:
    result: dict[str, str] = {}
    if datatype is None:
        return result
    for item in descendants(datatype, "SingleValue"):
        raw_value = item.attrib.get("value")
        if raw_value is None:
            continue
        parsed = parse_number(raw_value)
        if isinstance(parsed, bool):
            key = "1" if parsed else "0"
        else:
            key = str(parsed)
        name = resolve_text(first_child(item, "Name"), texts)
        result[key] = name or "unlabelled"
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


def split_values(labels: dict[str, str]) -> tuple[dict[str, str], dict[str, str]]:
    special = {
        key: label for key, label in labels.items() if SPECIAL_PATTERN.search(label)
    }
    enumerations = {key: label for key, label in labels.items() if key not in special}
    return special, enumerations


def engineering_candidate(attributes: dict[str, str]) -> dict[str, Any] | None:
    relevant = {
        key: attributes.get(key)
        for key in ("gradient", "offset", "unitCode", "displayFormat")
        if attributes.get(key) is not None
    }
    if not relevant:
        return None
    unit_code = parse_number(relevant.get("unitCode"))
    unit = UNIT_CODES.get(unit_code) if isinstance(unit_code, int) else None
    return {
        "gradient": parse_number(relevant.get("gradient")),
        "offset": parse_number(relevant.get("offset")),
        "unit_code": unit_code,
        "unit": unit.get("symbol") if unit else None,
        "display_format": relevant.get("displayFormat"),
        "evidence_level": "official",
        "source": "iodd_reference",
    }


def reference_metadata(root: ET.Element) -> dict[tuple[str, int], list[dict[str, Any]]]:
    result: dict[tuple[str, int], list[dict[str, Any]]] = {}
    for item in root.iter():
        if local_name(item.tag) != "RecordItemRef":
            continue
        variable_id = item.attrib.get("variableId")
        subindex = parse_number(item.attrib.get("subindex"))
        if not variable_id or not isinstance(subindex, int):
            continue
        candidate = engineering_candidate(item.attrib)
        if candidate is None:
            continue
        bucket = result.setdefault((variable_id, subindex), [])
        signature = json.dumps(candidate, sort_keys=True)
        if signature not in {json.dumps(value, sort_keys=True) for value in bucket}:
            bucket.append(candidate)
    return result


def select_engineering(
    candidates: list[dict[str, Any]],
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    if not candidates:
        return (
            {
                "model": "unresolved",
                "status": "unresolved_scale",
                "gradient": None,
                "offset": None,
                "unit_code": None,
                "unit": None,
                "display_format": None,
                "evidence_level": "unverified",
                "source_ids": [],
            },
            [],
        )
    unique = {
        (
            item.get("gradient"),
            item.get("offset"),
            item.get("unit_code"),
            item.get("unit"),
        )
        for item in candidates
    }
    selected = dict(candidates[0])
    selected["model"] = "linear"
    selected["source_ids"] = ["IODD-REFERENCE-METADATA"]
    if len(unique) == 1:
        selected["status"] = (
            "resolved"
            if selected.get("gradient") is not None and selected.get("unit") is not None
            else "unresolved_unit"
        )
    else:
        selected.update(
            {
                "status": "unresolved_scale",
                "gradient": None,
                "offset": None,
                "unit_code": None,
                "unit": None,
                "evidence_level": "unverified",
            }
        )
    return selected, candidates


def has_mdc_profile(root: ET.Element) -> bool:
    features = next(descendants(root, "Features"), None)
    if features is None:
        return False
    characteristic = features.attrib.get("profileCharacteristic", "")
    values = {parse_number(value) for value in characteristic.split()}
    return 0x800A in values


def add_decimal_exponent_model(
    field: dict[str, Any],
    engineering: dict[str, Any],
) -> None:
    bit_offset = field.get("bit_offset")
    gradient = engineering.get("gradient")
    unit_code = engineering.get("unit_code")
    unit = UNIT_CODES.get(unit_code) if isinstance(unit_code, int) else None
    if (
        not isinstance(bit_offset, int)
        or bit_offset < 8
        or bit_offset % 32 != 16
        or not isinstance(gradient, (int, float))
        or gradient <= 0
        or not unit
    ):
        return
    base_factor = float(gradient) * float(unit["to_base"])
    exponent = round(math.log10(base_factor))
    if not math.isclose(base_factor, 10**exponent, rel_tol=1e-9, abs_tol=1e-15):
        return
    engineering.update(
        {
            "model": "decimal_exponent",
            "scale_exponent": {
                "bit_offset": bit_offset - 8,
                "bit_length": 8,
                "signed": True,
                "expected": exponent,
            },
            "option_status": {
                "bit_offset": bit_offset - 16,
                "bit_length": 8,
            },
            "base_unit_code": unit["base_unit_code"],
            "base_unit": unit.get("base_unit", unit["symbol"]),
            "display_to_base": unit["to_base"],
            "evidence_level": "derived",
            "source_ids": [
                "IODD-REFERENCE-METADATA",
                "IO-LINK-SMART-SENSOR-PROFILE-1.2.1",
            ],
        }
    )


def build_record_members(
    datatype: ET.Element | None,
    definitions: dict[str, ET.Element],
    texts: dict[str, str],
) -> list[dict[str, Any]]:
    if datatype is None:
        return []
    members: list[dict[str, Any]] = []
    for record in children(datatype, "RecordItem"):
        record_datatype = resolve_datatype(record, definitions)
        labels = value_labels(record_datatype, texts)
        special, enumerations = split_values(labels)
        member: dict[str, Any] = {
            "subindex": parse_number(record.attrib.get("subindex")),
            "bit_offset": parse_number(record.attrib.get("bitOffset")),
            "access": record.attrib.get("accessRightRestriction"),
            "name": resolve_text(first_child(record, "Name"), texts),
            **datatype_info(record_datatype),
        }
        if special:
            member["special_values"] = special
        if enumerations:
            member["enumerations"] = enumerations
        valid_ranges = ranges(record_datatype)
        if valid_ranges:
            member["valid_ranges"] = valid_ranges
        nested = build_record_members(record_datatype, definitions, texts)
        if nested:
            member["members"] = nested
        members.append(member)
    return members


def variable_contracts(
    root: ET.Element,
    definitions: dict[str, ET.Element],
    texts: dict[str, str],
) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]]]:
    result: list[dict[str, Any]] = []
    by_id: dict[str, dict[str, Any]] = {}
    referenced_ids = {
        item.attrib.get("variableId")
        for item in descendants(root, "VariableRef")
        if item.attrib.get("variableId")
    }
    for item in descendants(root, "Variable"):
        datatype = resolve_datatype(item, definitions)
        labels = value_labels(datatype, texts)
        special, enumerations = split_values(labels)
        variable: dict[str, Any] = {
            "id": item.attrib.get("id"),
            "name": resolve_text(first_child(item, "Name"), texts),
            "description": resolve_text(first_child(item, "Description"), texts),
            "index": parse_number(item.attrib.get("index")),
            "subindex": 0,
            "access": item.attrib.get("accessRights"),
            "default": parse_number(item.attrib.get("defaultValue")),
            **datatype_info(datatype),
        }
        members = build_record_members(datatype, definitions, texts)
        if members:
            variable["members"] = members
        if special:
            variable["special_values"] = special
        if enumerations:
            variable["enumerations"] = enumerations
        valid_ranges = ranges(datatype)
        if valid_ranges:
            variable["valid_ranges"] = valid_ranges
        if variable.get("id") in referenced_ids:
            variable["ui_references"] = ["VariableRef"]
        result.append(variable)
        if variable.get("id"):
            by_id[str(variable["id"])] = variable
    return result, by_id


def condition_contract(
    process_container: ET.Element | None,
    variables_by_id: dict[str, dict[str, Any]],
) -> dict[str, Any] | None:
    condition = first_child(process_container, "Condition")
    if condition is None:
        return None
    variable_id = condition.attrib.get("variableId")
    variable = variables_by_id.get(variable_id or "", {})
    return {
        "variable_id": variable_id,
        "index": variable.get("index"),
        "subindex": variable.get("subindex", 0),
        "equals": parse_number(condition.attrib.get("value")),
        "evidence": "official",
    }


def process_block(
    element: ET.Element,
    direction: str,
    definitions: dict[str, ET.Element],
    texts: dict[str, str],
    references: dict[tuple[str, int], list[dict[str, Any]]],
    variables_by_id: dict[str, dict[str, Any]],
    parent_map: dict[ET.Element, ET.Element],
    *,
    mdc_profile: bool,
) -> dict[str, Any]:
    datatype = resolve_datatype(element, definitions)
    fields: list[dict[str, Any]] = []
    reference_variable = "V_ProcessDataInput" if direction == "in" else "V_ProcessDataOutput"
    if datatype is not None:
        for record in children(datatype, "RecordItem"):
            field_datatype = resolve_datatype(record, definitions)
            info = datatype_info(field_datatype)
            subindex = parse_number(record.attrib.get("subindex"))
            field: dict[str, Any] = {
                "id": f"subindex_{subindex if subindex is not None else len(fields) + 1}",
                "name": resolve_text(first_child(record, "Name"), texts),
                "description": resolve_text(first_child(record, "Description"), texts),
                "subindex": subindex,
                "bit_offset": parse_number(record.attrib.get("bitOffset")),
                "access": record.attrib.get("accessRightRestriction"),
                **info,
            }
            labels = value_labels(field_datatype, texts)
            special, enumerations = split_values(labels)
            if special:
                field["special_values"] = special
            if enumerations:
                field["enumerations"] = enumerations
            valid_ranges = ranges(field_datatype)
            if valid_ranges:
                field["valid_ranges"] = valid_ranges
            candidates = references.get((reference_variable, subindex), [])
            engineering, all_candidates = select_engineering(candidates)
            if mdc_profile and info["type"] in NUMERIC_TYPES:
                add_decimal_exponent_model(field, engineering)
            field["engineering"] = engineering
            if len(all_candidates) > 1:
                field["engineering_candidates"] = all_candidates
            fields.append(field)
    parent = parent_map.get(element)
    return {
        "id": element.attrib.get("id"),
        "direction": direction,
        "bit_length": parse_number(element.attrib.get("bitLength")),
        "name": resolve_text(first_child(element, "Name"), texts),
        "condition": condition_contract(parent, variables_by_id),
        "fields": fields,
    }


def command_risk(name: str | None) -> str:
    text = (name or "").lower()
    if any(word in text for word in ("factory", "delete", "reset statistic")):
        return "destructive"
    if any(word in text for word in ("teach", "store", "download", "upload")):
        return "persistent"
    return "transient"


def system_commands(
    root: ET.Element,
    variables: list[dict[str, Any]],
    texts: dict[str, str],
) -> list[dict[str, Any]]:
    command_variable = next(
        (item for item in variables if item.get("index") == 2 and item.get("subindex") == 0),
        None,
    )
    labels = (command_variable or {}).get("enumerations") or {}
    for reference in descendants(root, "StdVariableRef"):
        if reference.attrib.get("id") != "V_SystemCommand":
            continue
        labels.update(value_labels(reference, texts))
    return [
        {
            "value": parse_number(value),
            "meaning": label,
            "index": 2,
            "subindex": 0,
            "access": "wo",
            "risk_class": command_risk(label),
            "backup_parameters": [],
            "evidence": "official",
        }
        for value, label in sorted(labels.items(), key=lambda pair: int(pair[0]))
    ]


def source_contract(
    xml_bytes: bytes,
    source_name: str,
    localized: tuple[str, bytes] | None,
) -> list[dict[str, Any]]:
    sources = [
        {
            "id": "IODD-MAIN",
            "type": "official_local",
            "name": source_name,
            "sha256": hashlib.sha256(xml_bytes).hexdigest(),
            "evidence": "official",
            "redistribution": "not_assessed",
        }
    ]
    if localized:
        sources.append(
            {
                "id": "IODD-LOCALIZATION",
                "type": "official_local",
                "name": localized[0],
                "sha256": hashlib.sha256(localized[1]).hexdigest(),
                "evidence": "official",
                "redistribution": "not_assessed",
            }
        )
    return sources


def build_profiles(
    xml_bytes: bytes,
    source_name: str,
    *,
    localized: tuple[str, bytes] | None = None,
) -> list[dict[str, Any]]:
    root = parse_xml(xml_bytes, expected="IODevice")
    localized_root = parse_xml(localized[1]) if localized else None
    if localized_root is not None and local_name(localized_root.tag) != "ExternalTextDocument":
        raise ToolError("Localization XML must contain ExternalTextDocument")
    texts = build_text_map(root, localized_root)
    definitions = datatype_definitions(root)
    document = next(descendants(root, "DocumentInfo"), None)
    identity_element = next(descendants(root, "DeviceIdentity"), None)
    if identity_element is None:
        raise ToolError("IODD does not contain DeviceIdentity")
    variants = list(descendants(identity_element, "DeviceVariant"))
    if not variants:
        variants = [identity_element]

    variables, variables_by_id = variable_contracts(root, definitions, texts)
    references = reference_metadata(root)
    parent_map = {child: parent for parent in root.iter() for child in list(parent)}
    mdc_profile = has_mdc_profile(root)
    process_data: list[dict[str, Any]] = []
    for item in root.iter():
        name = local_name(item.tag)
        if name == "ProcessDataIn":
            process_data.append(
                process_block(
                    item,
                    "in",
                    definitions,
                    texts,
                    references,
                    variables_by_id,
                    parent_map,
                    mdc_profile=mdc_profile,
                )
            )
        elif name == "ProcessDataOut":
            process_data.append(
                process_block(
                    item,
                    "out",
                    definitions,
                    texts,
                    references,
                    variables_by_id,
                    parent_map,
                    mdc_profile=mdc_profile,
                )
            )

    events = [
        {
            "code": parse_number(item.attrib.get("code")),
            "type": item.attrib.get("type"),
            "name": resolve_text(first_child(item, "Name"), texts),
            "evidence": "official",
        }
        for item in descendants(root, "Event")
    ]
    sources = source_contract(xml_bytes, source_name, localized)
    profiles: list[dict[str, Any]] = []
    for variant in variants:
        product_id = variant.attrib.get("productId")
        product_name = resolve_text(first_child(variant, "Name"), texts)
        if variant is identity_element:
            product_id = product_id or identity_element.attrib.get("productId") or "unresolved"
        identity = {
            "vendor_id": parse_number(identity_element.attrib.get("vendorId")),
            "vendor_name": identity_element.attrib.get("vendorName"),
            "device_id": parse_number(identity_element.attrib.get("deviceId")),
            "product_id": product_id or product_name or "unresolved",
            "product_name": product_name,
        }
        profiles.append(
            {
                "schema_version": SCHEMA_VERSION,
                "identity": identity,
                "iodd_revision": {
                    "profile_revision": "1.1",
                    "document_version": (
                        document.attrib.get("version") if document is not None else None
                    ),
                    "release_date": (
                        document.attrib.get("releaseDate") if document is not None else None
                    ),
                    "language": (
                        language_of(localized_root)
                        if localized_root is not None
                        else "primary"
                    ),
                },
                "process_data": json.loads(json.dumps(process_data)),
                "variables": json.loads(json.dumps(variables)),
                "system_commands": system_commands(root, variables, texts),
                "events": json.loads(json.dumps(events)),
                "special_values": {},
                "sources": json.loads(json.dumps(sources)),
            }
        )
    return profiles


def build_profile(
    xml_bytes: bytes,
    source_name: str,
    localized_xml: bytes | None = None,
) -> dict[str, Any]:
    localized = ("localized.xml", localized_xml) if localized_xml else None
    profiles = build_profiles(xml_bytes, source_name, localized=localized)
    if not profiles:
        raise ToolError("IODD produced no device profile")
    return profiles[0]


def language_of(root: ET.Element) -> str | None:
    language = next(descendants(root, "Language"), None)
    return language.attrib.get(XML_LANG) if language is not None else None


def load_candidates(path: Path) -> list[XMLCandidate]:
    if not path.is_file():
        raise ToolError(f"IODD input does not exist: {path}")
    if path.suffix.lower() == ".xml":
        raw = path.read_bytes()
        root = parse_xml(raw)
        if local_name(root.tag) == "IODevice":
            return [XMLCandidate(path.name, raw, {})]
        if local_name(root.tag) != "ExternalTextDocument":
            raise ToolError(f"Unexpected root element: {local_name(root.tag)}")
        match = re.match(r"^(.*)-([a-z]{2}(?:-[A-Z]{2})?)\.xml$", path.name)
        if not match:
            raise ToolError("Cannot derive main IODD name from localization XML")
        main = path.with_name(f"{match.group(1)}.xml")
        if not main.is_file():
            raise ToolError(f"Localization XML requires sibling main IODD: {main.name}")
        language = language_of(root) or match.group(2)
        return [
            XMLCandidate(
                main.name,
                main.read_bytes(),
                {language: (path.name, raw)},
            )
        ]
    if path.suffix.lower() != ".zip":
        raise ToolError("Input must be an IODD XML or ZIP file")
    try:
        with zipfile.ZipFile(path) as archive:
            mains: list[tuple[str, bytes]] = []
            localizations: list[tuple[str, str, bytes]] = []
            for name in archive.namelist():
                if not name.lower().endswith(".xml"):
                    continue
                raw = archive.read(name)
                try:
                    root = parse_xml(raw)
                except ToolError:
                    continue
                kind = local_name(root.tag)
                if kind == "IODevice":
                    mains.append((name, raw))
                elif kind == "ExternalTextDocument":
                    language = language_of(root)
                    if language:
                        localizations.append((name, language, raw))
            if not mains:
                raise ToolError("ZIP does not contain a main IODevice XML")
            result: list[XMLCandidate] = []
            for name, raw in sorted(mains):
                stem = re.sub(r"\.xml$", "", Path(name).name, flags=re.IGNORECASE)
                localized: dict[str, tuple[str, bytes]] = {}
                for loc_name, language, loc_raw in localizations:
                    loc_stem = re.sub(
                        r"-[a-z]{2}(?:-[A-Z]{2})?\.xml$",
                        "",
                        Path(loc_name).name,
                        flags=re.IGNORECASE,
                    )
                    if loc_stem == stem:
                        localized[language] = (loc_name, loc_raw)
                result.append(XMLCandidate(name, raw, localized))
            return result
    except zipfile.BadZipFile as exc:
        raise ToolError(f"Invalid ZIP archive: {exc}") from exc


def load_iodd(path: Path) -> tuple[bytes, str]:
    """Backward-compatible single-candidate loader."""
    candidates = load_candidates(path)
    if len(candidates) != 1:
        raise ToolError(
            "IODD input is ambiguous; choose an entry",
            diagnostics={"candidates": [item.name for item in candidates]},
        )
    return candidates[0].content, candidates[0].name


def parser() -> argparse.ArgumentParser:
    result = argparse.ArgumentParser(description=__doc__)
    result.add_argument("input", type=Path, help="IODD XML or ZIP package")
    result.add_argument("--output", type=Path, help="Write profile JSON")
    result.add_argument("--entry", help="Exact main XML entry inside a ZIP")
    result.add_argument("--product-id", help="Select an exact DeviceVariant productId")
    result.add_argument("--language", help="Merge a matching localization, such as de")
    result.add_argument(
        "--all",
        action="store_true",
        help="Emit all main IODDs and device variants as a collection",
    )
    return result


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    operation = "inspect_iodd"
    try:
        candidates = load_candidates(args.input)
        if args.entry:
            candidates = [item for item in candidates if item.name == args.entry]
            if not candidates:
                raise ToolError(f"No ZIP entry matches --entry {args.entry!r}")
        if len(candidates) > 1 and not args.all and not args.product_id:
            raise ToolError(
                "Multiple main IODDs require --entry, --product-id, or --all",
                diagnostics={"candidates": [item.name for item in candidates]},
            )
        profiles: list[dict[str, Any]] = []
        diagnostics: list[Any] = []
        for candidate in candidates:
            localized = None
            if args.language:
                localized = candidate.localized.get(args.language)
                if localized is None:
                    diagnostics.append(
                        {
                            "message": "Requested localization is unavailable; primary text used",
                            "entry": candidate.name,
                            "language": args.language,
                        }
                    )
            profiles.extend(
                build_profiles(candidate.content, candidate.name, localized=localized)
            )
        if args.product_id:
            profiles = [
                profile
                for profile in profiles
                if profile.get("identity", {}).get("product_id") == args.product_id
            ]
            if not profiles:
                raise ToolError(f"No profile matches --product-id {args.product_id!r}")
        if len(profiles) > 1 and not args.all and not args.product_id:
            raise ToolError(
                "Multiple device variants require --product-id or --all",
                diagnostics={
                    "products": [
                        profile.get("identity", {}).get("product_id") for profile in profiles
                    ]
                },
            )
        document: dict[str, Any]
        if args.all or len(profiles) > 1:
            document = {"schema_version": SCHEMA_VERSION, "profiles": profiles}
            identity: Any = None
        else:
            document = profiles[0]
            identity = document["identity"]
        if args.output:
            args.output.write_text(
                json.dumps(document, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
        emit(
            envelope(
                ok=True,
                operation=operation,
                target=str(args.input),
                identity=identity,
                data=(
                    {"output": str(args.output), "profile": document}
                    if args.output
                    else document
                ),
                diagnostics=diagnostics,
                sources=[
                    source
                    for profile in profiles
                    for source in profile.get("sources", [])
                ],
            )
        )
        return 0
    except ToolError as exc:
        return fail(operation, exc, target=str(args.input))
    except (OSError, IndexError) as exc:
        return fail(
            operation,
            ToolError(str(exc), EXIT_VALIDATION),
            target=str(args.input),
        )


if __name__ == "__main__":
    sys.exit(main())
