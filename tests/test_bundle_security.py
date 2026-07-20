from __future__ import annotations

import json
import re
from pathlib import Path

import jsonschema

ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / ".github" / "skills" / "ifm-io-link"


def test_no_vendor_binaries_in_skill():
    forbidden = {".pdf", ".zip", ".png", ".bmp", ".pptx", ".xlsm"}
    files = [path for path in SKILL.rglob("*") if path.is_file()]
    assert not [path for path in files if path.suffix.lower() in forbidden]


def test_no_private_ipv4_or_embedded_secret():
    private = re.compile(
        r"\b(?:10\.\d{1,3}\.\d{1,3}\.\d{1,3}|"
        r"192\.168\.\d{1,3}\.\d{1,3}|"
        r"172\.(?:1[6-9]|2\d|3[01])\.\d{1,3}\.\d{1,3})\b"
    )
    text_suffixes = {".md", ".json", ".yaml", ".yml", ".py"}
    for path in [
        p for p in SKILL.rglob("*") if p.is_file() and p.suffix.lower() in text_suffixes
    ]:
        text = path.read_text(encoding="utf-8")
        assert not private.search(text), path
        assert "gho_" not in text
        assert "Bearer eyJ" not in text


def test_profiles_have_required_contract():
    document = json.loads(
        (SKILL / "references" / "device-profiles.json").read_text(encoding="utf-8")
    )
    for profile in document["profiles"]:
        assert {
            "schema_version",
            "identity",
            "iodd_revision",
            "process_data",
            "variables",
            "events",
            "special_values",
            "sources",
        } <= profile.keys()


def test_all_published_profiles_validate_against_json_schema():
    schema = json.loads(
        (SKILL / "references" / "device-profile.schema.json").read_text(encoding="utf-8")
    )
    document = json.loads(
        (SKILL / "references" / "device-profiles.json").read_text(encoding="utf-8")
    )
    jsonschema.Draft202012Validator.check_schema(schema)
    jsonschema.Draft202012Validator(schema).validate(document)


def test_bundled_profiles_and_opd101_index_contract_are_precise():
    document = json.loads(
        (SKILL / "references" / "device-profiles.json").read_text(encoding="utf-8")
    )
    products = {item["identity"]["product_id"]: item for item in document["profiles"]}
    assert set(products) == {"O1D110", "OPD101", "DV2131"}
    opd = products["OPD101"]
    indices = {item["index"] for item in opd["variables"]}
    assert {49, 684, 2201, 2202, 2203, 2204, 2207, 2208, 2209} <= indices
    assert set(range(2220, 2230)) <= indices
    assert 2205 not in indices
    assert 2206 not in indices


def test_gitignore_protects_local_corpus_and_codex_state():
    text = (ROOT / ".gitignore").read_text(encoding="utf-8")
    for required in (
        "/AL1306/",
        "/DV2131/",
        "/IFM_O1D110/",
        "/OPD101/",
        "auth.json",
        "models_cache.json",
        "/tmp/",
    ):
        assert required in text
