from __future__ import annotations

import json
import zipfile
from pathlib import Path

import pytest

from common import ToolError
from decode_process_data import decode, select_profile
from inspect_iodd import build_profile, load_iodd

ROOT = Path(__file__).resolve().parents[1]
PROFILE_PATH = (
    ROOT
    / ".github"
    / "skills"
    / "ifm-io-link"
    / "references"
    / "device-profiles.json"
)
SYNTHETIC = ROOT / "tests" / "fixtures" / "synthetic-iodd.xml"


@pytest.fixture(scope="module")
def profiles():
    return json.loads(PROFILE_PATH.read_text(encoding="utf-8"))


def field_map(decoded):
    return {item["id"]: item for item in decoded["fields"]}


def test_inspect_synthetic_iodd():
    profile = build_profile(SYNTHETIC.read_bytes(), SYNTHETIC.name)
    assert profile["identity"] == {
        "vendor_id": 999,
        "vendor_name": "Fixture Vendor",
        "device_id": 123,
        "product_id": "SYNTH-1",
        "product_name": "SYNTH-1",
    }
    process = profile["process_data"][0]
    assert process["bit_length"] == 12
    assert process["fields"][0]["special_values"] == {"-128": "NoData"}
    assert process["fields"][1]["enumerations"] == {"0": "OK", "1": "Warning"}
    assert profile["events"][0]["code"] == 4660


def test_zip_selects_nonlocalized_iodd(tmp_path):
    archive_path = tmp_path / "iodd.zip"
    with zipfile.ZipFile(archive_path, "w") as archive:
        archive.writestr("IODD1.1/Fixture-20260101-IODD1.1.xml", SYNTHETIC.read_bytes())
        archive.writestr("IODD1.1/Fixture-20260101-IODD1.1-de.xml", b"<de/>")
    data, name = load_iodd(archive_path)
    assert name.endswith("-IODD1.1.xml")
    assert build_profile(data, name)["identity"]["product_id"] == "SYNTH-1"


def test_o1d110_golden_vector(profiles):
    profile = select_profile(profiles, "O1D110")
    values = field_map(decode(profile, "0320000000390001"))
    assert values["distance"]["value"] == 800
    assert values["reflectivity"]["value"] == 57
    assert values["device_status"]["label"] == "Device is OK"
    assert values["out2"]["value"] is False
    assert values["out1"]["value"] is True


def test_o1d110_special_values(profiles):
    profile = select_profile(profiles, "1547")
    values = field_map(decode(profile, "7FFC000080080042"))
    assert values["distance"]["value"] is None
    assert values["distance"]["special"] == "NoData"
    assert values["reflectivity"]["special"] == "underload"
    assert values["device_status"]["raw"] == 4


def test_opd101_signed_and_scaled_fields(profiles):
    profile = select_profile(profiles, "OPD101")
    record = (
        (90 << 144)
        | (95 << 112)
        | (500 << 80)
        | ((-250 & 0xFFFF) << 48)
        | ((-100 & 0xFFFF) << 16)
        | 0b0011
    )
    values = field_map(decode(profile, f"{record:040X}"))
    assert values["matching_value"]["value"] == 90
    assert values["object_height"]["value"] == 5
    assert values["displacement_x"]["value"] == -2.5
    assert values["displacement_z"]["value"] == -1
    assert values["profile_ready"]["value"] is True
    assert values["s1"]["value"] is True


def test_dv2131_requires_mode_and_decodes_both(profiles):
    profile = select_profile(profiles, "DV2131")
    with pytest.raises(ToolError):
        decode(profile, "0101")
    on_off = field_map(decode(profile, "0101", process_id="OnOffModeIn"))
    rgb = field_map(decode(profile, "0101", process_id="RGBModeIn"))
    assert on_off["button"]["value"] is True
    assert on_off["status1"]["value"] is True
    assert rgb["button"]["value"] is True


@pytest.mark.parametrize("raw", ["", "123", "GG", "00"])
def test_invalid_or_wrong_length_fails(profiles, raw):
    profile = select_profile(profiles, "O1D110")
    with pytest.raises(ToolError):
        decode(profile, raw)


def test_non_byte_aligned_signed_field():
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
                    }
                ],
            }
        ]
    }
    raw_value = (-2) & 0xFFF
    decoded = decode(profile, f"{raw_value << 3:04X}")
    assert decoded["fields"][0]["raw"] == -2
