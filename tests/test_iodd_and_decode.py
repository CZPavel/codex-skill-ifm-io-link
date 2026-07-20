from __future__ import annotations

import json
import struct
import zipfile
from pathlib import Path

import pytest

from common import EXIT_VALIDATION, ToolError
from decode_process_data import decode, parse_mode_values, select_profile
from inspect_iodd import build_profile, build_profiles, load_candidates, load_iodd, main

ROOT = Path(__file__).resolve().parents[1]
PROFILE_PATH = (
    ROOT / ".github" / "skills" / "ifm-io-link" / "references" / "device-profiles.json"
)
SYNTHETIC = ROOT / "tests" / "fixtures" / "synthetic-iodd.xml"
SYNTHETIC_DE = ROOT / "tests" / "fixtures" / "synthetic-iodd-de.xml"
SYNTHETIC_MDC = ROOT / "tests" / "fixtures" / "synthetic-mdc-iodd.xml"


@pytest.fixture(scope="module")
def profiles():
    return json.loads(PROFILE_PATH.read_text(encoding="utf-8"))


def field_map(decoded):
    return {item["id"]: item for item in decoded["fields"]}


def test_inspect_resolves_conditions_references_records_variants_and_localization():
    parsed = build_profiles(
        SYNTHETIC.read_bytes(),
        SYNTHETIC.name,
        localized=(SYNTHETIC_DE.name, SYNTHETIC_DE.read_bytes()),
    )
    assert [item["identity"]["product_id"] for item in parsed] == ["SYNTH-1", "SYNTH-2"]
    profile = parsed[0]
    assert profile["iodd_revision"]["language"] == "de"
    assert profile["identity"]["product_name"] == "SYNTH-1-DE"
    assert [item["condition"]["equals"] for item in profile["process_data"]] == [0, 1]
    assert profile["process_data"][0]["condition"]["index"] == 100
    value = profile["process_data"][0]["fields"][0]
    assert value["engineering"]["gradient"] == 0.5
    assert value["engineering"]["unit_code"] == 1013
    assert value["special_values"] == {"-128": "NoData"}
    record = next(item for item in profile["variables"] if item["index"] == 200)
    assert record["members"][0]["members"][0]["type"] == "UIntegerT"
    assert record["members"][1]["type"] == "VendorOpaqueT"
    assert profile["system_commands"][0]["value"] == 130
    assert profile["system_commands"][0]["risk_class"] == "destructive"


def test_zip_with_multiple_main_iodds_requires_selection(tmp_path, capsys):
    archive_path = tmp_path / "iodd.zip"
    with zipfile.ZipFile(archive_path, "w") as archive:
        archive.writestr("a/A-IODD1.1.xml", SYNTHETIC.read_bytes())
        archive.writestr("b/B-IODD1.1.xml", SYNTHETIC.read_bytes())
    assert len(load_candidates(archive_path)) == 2
    with pytest.raises(ToolError):
        load_iodd(archive_path)
    code = main([str(archive_path)])
    payload = json.loads(capsys.readouterr().out)
    assert code == EXIT_VALIDATION
    assert payload["ok"] is False
    assert "Multiple main IODDs" in payload["diagnostics"][0]["message"]


def test_localization_xml_finds_sibling_or_fails_clearly(tmp_path):
    main_path = tmp_path / "Fixture-IODD1.1.xml"
    loc_path = tmp_path / "Fixture-IODD1.1-de.xml"
    main_path.write_bytes(SYNTHETIC.read_bytes())
    loc_path.write_bytes(SYNTHETIC_DE.read_bytes())
    candidate = load_candidates(loc_path)[0]
    assert candidate.name == main_path.name
    main_path.unlink()
    with pytest.raises(ToolError, match="requires sibling main IODD"):
        load_candidates(loc_path)


def test_o1d110_golden_vector(profiles):
    profile = select_profile(profiles, "O1D110")
    values = field_map(decode(profile, "0320000000390001"))
    assert values["distance"]["value"] == 800
    assert values["distance"]["unit_code"] == 1013
    assert values["distance"]["interpretation_status"] == "resolved"
    assert values["reflectivity"]["value"] == 57
    assert values["device_status"]["label"] == "Device is OK"
    assert values["device_status"]["interpretation_status"] == "enum"
    assert values["out2"]["value"] is False
    assert values["out1"]["value"] is True


def test_o1d110_special_values_are_checked_before_scaling(profiles):
    profile = select_profile(profiles, "1547")
    values = field_map(decode(profile, "7FFC000080080042"))
    assert values["distance"]["value"] is None
    assert values["distance"]["special"] == "NoData"
    assert values["distance"]["interpretation_status"] == "special_value"
    assert values["reflectivity"]["special"] == "underload"
    assert values["device_status"]["raw"] == 4


def test_opd101_official_layout_vector_and_signed_decimal_exponents(profiles):
    profile = select_profile(profiles, "OPD101")
    values = field_map(
        decode(profile, "005A0000005F000001F4FB00FF06FB00007DFB02")
    )
    assert values["matching_value"]["value"] == 90
    assert values["matching_value"]["scale_exponent"] == 0
    assert values["matching_value"]["option_status_raw"] == 0
    assert values["profile_condition"]["value"] == 95
    assert values["object_height"]["value"] == pytest.approx(5.0)
    assert values["object_height"]["unit"] == "mm"
    assert values["object_height"]["scale_exponent"] == -5
    assert values["displacement_x"]["raw_signed"] == -250
    assert values["displacement_x"]["value"] == pytest.approx(-2.5)
    assert values["displacement_z"]["value"] == pytest.approx(1.25)
    assert values["displacement_z"]["option_status_raw"] == 2
    assert values["profile_ready"]["value"] is True
    assert values["s1"]["value"] is False


def test_parser_created_mdc_profile_decodes_same_engineering_model():
    profile = build_profile(SYNTHETIC_MDC.read_bytes(), SYNTHETIC_MDC.name)
    values = field_map(
        decode(profile, "005A0000005F000001F4FB00FF06FB00007DFB02")
    )
    assert values["subindex_1"]["value"] == 90
    assert values["subindex_3"]["value"] == pytest.approx(5.0)
    assert values["subindex_4"]["value"] == pytest.approx(-2.5)
    assert values["subindex_5"]["value"] == pytest.approx(1.25)
    assert values["subindex_3"]["evidence"]["level"] == "derived"


def test_opd101_no_data_and_unknown_status(profiles):
    profile = select_profile(profiles, "OPD101")
    record = (0x7FFC << 80) | (0xF << 4)
    values = field_map(decode(profile, f"{record:040X}"))
    assert values["object_height"]["special"] == "NoData"
    assert values["object_height"]["value"] is None
    assert values["device_status"]["raw"] == 15
    assert values["device_status"]["interpretation_status"] == "unmapped_enum"


@pytest.mark.parametrize(
    ("x_raw", "z_raw", "x_expected", "z_expected"),
    [
        (250, -250, 2.5, -2.5),
        (-250, 250, -2.5, 2.5),
    ],
)
def test_opd101_positive_and_negative_x_z(profiles, x_raw, z_raw, x_expected, z_expected):
    profile = select_profile(profiles, "OPD101")
    record = (
        ((x_raw & 0xFFFF) << 48)
        | (0xFB << 40)
        | ((z_raw & 0xFFFF) << 16)
        | (0xFB << 8)
    )
    values = field_map(decode(profile, f"{record:040X}"))
    assert values["displacement_x"]["value"] == pytest.approx(x_expected)
    assert values["displacement_z"]["value"] == pytest.approx(z_expected)


def test_opd101_option_bytes_are_exposed_as_raw_not_reserved(profiles):
    profile = select_profile(profiles, "OPD101")
    raw = bytearray.fromhex("005A0000005F000001F4FB00FF06FB00007DFB02")
    for index in (3, 7, 11, 15):
        raw[index] = 0xFF
    values = field_map(decode(profile, raw.hex()))
    assert values["matching_value"]["option_status_raw"] == 0xFF
    assert values["profile_condition"]["option_status_raw"] == 0xFF
    assert values["object_height"]["option_status_raw"] == 0xFF
    assert values["displacement_x"]["option_status_raw"] == 0xFF
    assert values["object_height"]["value"] == pytest.approx(5.0)


def test_opd101_rejects_32_byte_frame_with_derived_diagnostic(profiles):
    profile = select_profile(profiles, "OPD101")
    value = "6DB66D526CEB6C826C196BA96B3A6ACF6A686A0069996916689E682B67B70346"
    with pytest.raises(ToolError) as error:
        decode(profile, value)
    diagnostic = error.value.diagnostics["frame_classification"]
    assert diagnostic["classification"] == "possible_opd100_style_frame"
    assert diagnostic["frame_type"] == 2
    assert diagnostic["frame_number"] == 6
    assert diagnostic["accepted_as_opd101_pdin"] is False


def test_dv2131_modes_use_iodd_values_zero_and_one(profiles):
    profile = select_profile(profiles, "DV2131")
    with pytest.raises(ToolError) as error:
        decode(profile, "0101")
    assert error.value.diagnostics["required_isdu_reads"] == [
        {"variable_id": "V_OperatingMode", "index": 684, "subindex": 0}
    ]
    on_off = field_map(
        decode(profile, "0101", mode_values={"V_OperatingMode": 0})
    )
    rgb = field_map(decode(profile, "0101", mode_values={"V_OperatingMode": 1}))
    assert on_off["button"]["value"] is True
    assert on_off["status1"]["value"] is True
    assert rgb["button"]["value"] is True
    assert parse_mode_values(["V_OperatingMode=0"]) == {"V_OperatingMode": 0}


@pytest.mark.parametrize("raw", ["", "123", "GG", "00"])
def test_invalid_or_wrong_length_fails(profiles, raw):
    profile = select_profile(profiles, "O1D110")
    with pytest.raises(ToolError):
        decode(profile, raw)


def test_non_byte_aligned_signed_and_unresolved_scale():
    profile = {
        "process_data": [
            {
                "id": "p",
                "direction": "in",
                "bit_length": 16,
                "fields": [
                    {
                        "id": "signed12",
                        "bit_offset": 3,
                        "bit_length": 12,
                        "type": "IntegerT",
                        "signed": True,
                        "engineering": {
                            "model": "unresolved",
                            "status": "unresolved_scale",
                            "evidence_level": "unverified",
                        },
                    }
                ],
            }
        ]
    }
    raw_value = (-2) & 0xFFF
    field = decode(profile, f"{raw_value << 3:04X}")["fields"][0]
    assert field["raw"] == -2
    assert field["value"] is None
    assert field["interpretation_status"] == "unresolved_scale"


def test_float_string_octet_string_unknown_and_boolean_decoding():
    raw = struct.pack(">f", 1.5) + b"OK" + b"\xAA\x55" + b"\x7F" + b"\x01"
    profile = {
        "process_data": [
            {
                "id": "types",
                "direction": "in",
                "bit_length": 80,
                "fields": [
                    {"id": "float", "bit_offset": 48, "bit_length": 32, "type": "Float32T"},
                    {"id": "string", "bit_offset": 32, "bit_length": 16, "type": "StringT"},
                    {"id": "octets", "bit_offset": 16, "bit_length": 16, "type": "OctetStringT"},
                    {"id": "unknown", "bit_offset": 8, "bit_length": 8, "type": "VendorT"},
                    {"id": "boolean", "bit_offset": 0, "bit_length": 1, "type": "BooleanT"},
                ],
            }
        ]
    }
    values = field_map(decode(profile, raw.hex()))
    assert values["float"]["value"] == pytest.approx(1.5)
    assert values["string"]["value"] == "OK"
    assert values["octets"]["value"] == "AA55"
    assert values["unknown"]["raw"] == "0x7F"
    assert values["unknown"]["interpretation_status"] == "unsupported_datatype"
    assert values["boolean"]["value"] is True


def test_schema_1_0_flat_scale_remains_compatible():
    profile = {
        "schema_version": "1.0.0",
        "process_data": [
            {
                "id": "legacy",
                "direction": "in",
                "bit_length": 8,
                "fields": [
                    {
                        "id": "value",
                        "bit_offset": 0,
                        "bit_length": 8,
                        "type": "UIntegerT",
                        "scale": 0.5,
                        "offset": 1,
                        "unit": "mm",
                    }
                ],
            }
        ],
    }
    value = decode(profile, "0A")["fields"][0]
    assert value["value"] == 6
    assert value["interpretation_status"] == "resolved"
