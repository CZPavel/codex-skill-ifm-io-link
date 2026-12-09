import asyncio
import base64
import copy
import json
import struct
import sys
import zlib
from datetime import timedelta
from pathlib import Path

import pytest

from ifm_connector.mcp_server import image_content, present_result
from ifm_connector.simulator import Simulator


def frame():
    return {"format": "mono8", "width": 2, "height": 2,
            "data_base64": base64.b64encode(bytes([0, 64, 128, 255])).decode()}


@pytest.mark.parametrize("correlation", [False, None, "true", "false"])
@pytest.mark.parametrize("ok", [True, False])
def test_image_requires_strict_correlation_and_preserves_fresh_nok(correlation, ok):
    payload = {"ok": True, "data": {"valid": True, "completed": True, "ok": ok,
               "image_correlated": correlation, "image_matches_counter": True, "images": [frame()]}}
    result = present_result(payload, "trigger")
    assert [item["type"] for item in result["content"]] == ["text"]
    assert result["structuredContent"]["data"]["ok"] is ok
    assert result["structuredContent"]["data"]["image_warning"]
    assert "data_base64" not in json.dumps(result)


@pytest.mark.parametrize("field", ["valid", "completed"])
def test_invalid_or_incomplete_result_has_no_inspection_image(field):
    record = {"valid": True, "completed": True, "image_correlated": True, "images": [frame()]}
    record[field] = False
    result = present_result({"ok": True, "data": record}, "trigger")
    assert len(result["content"]) == 1


def test_native_png_content_once_and_original_cli_payload_preserved():
    payload = {"ok": True, "data": {"valid": True, "completed": True, "ok": False,
               "image_correlated": True, "image_matches_counter": False, "images": [frame()],
               "raw_base64": "large wire value", "raw_text": "large text value"}}
    original = copy.deepcopy(payload)
    result = present_result(payload, "trigger")
    assert payload == original
    assert result["content"][1]["type"] == "image"
    assert result["content"][1]["mimeType"] == "image/png"
    png = base64.b64decode(result["content"][1]["data"])
    assert png[:8] == b"\x89PNG\r\n\x1a\n"
    assert struct.unpack_from(">II", png, 16) == (2, 2)
    size = struct.unpack_from(">I", png, 33)[0]
    assert zlib.decompress(png[41:41 + size]) == b"\0\0\x40\0\x80\xff"
    text = json.loads(result["content"][0]["text"])
    assert text == result["structuredContent"]
    assert "data_base64" not in json.dumps(text)
    assert "raw_base64" not in json.dumps(text)


def test_missing_image_preserves_valid_result_with_warning():
    result = present_result({"ok": True, "data": {"valid": True, "completed": True,
                            "ok": True, "image_correlated": True}}, "trigger")
    assert len(result["content"]) == 1
    assert result["structuredContent"]["data"]["image_warning"]


def test_native_jpeg_removes_only_bounded_trailing_alignment_zeros():
    jpeg = b"\xff\xd8synthetic JPEG payload\xff\xd9"
    padded = jpeg + b"\x00" * 5
    result = image_content({"format": "jpeg", "data_base64": base64.b64encode(padded)})
    assert result["mimeType"] == "image/jpeg"
    assert base64.b64decode(result["data"]) == jpeg
    for malformed in (jpeg[:-1], jpeg + b"\x01", jpeg + b"\x00" * 16):
        with pytest.raises(ValueError, match="Invalid JPEG"):
            image_content({"format": "jpeg", "data_base64": base64.b64encode(malformed)})


def test_monitor_and_standalone_image_presentation():
    record = {"valid": True, "completed": True, "image_correlated": True, "images": [frame()]}
    result = present_result({"ok": True, "data": {"results": [record, {**record, "image_correlated": False}]}}, "monitor")
    assert len(result["content"]) == 2
    assert "data_base64" not in json.dumps(result["structuredContent"])
    standalone = present_result({"ok": True, "data": {"images": [frame()], "fresh": False}}, "image")
    assert [item["type"] for item in standalone["content"]] == ["text", "image"]
    assert standalone["structuredContent"]["data"]["fresh"] is False
    assert standalone["structuredContent"]["data"]["image_correlated"] is False
    assert standalone["structuredContent"]["data"]["image_role"] == "last_image"


def test_trigger_without_image_request_has_no_image_warning():
    payload = {"ok": True, "data": {"valid": True, "completed": True, "ok": False}}
    result = present_result(payload, "trigger", image_requested=False)
    assert "image_warning" not in result["structuredContent"]["data"]


def test_real_official_mcp_client_receives_decodable_image_once(tmp_path):
    pytest.importorskip("mcp")
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    cli = Path(__file__).resolve().parents[1] / ".github/skills/ifm-io-link/scripts/ifmctl.py"

    async def run(path):
        parameters = StdioServerParameters(command=sys.executable, args=[str(cli), "--config", str(path), "mcp"])
        async with stdio_client(parameters) as (read, write):
            async with ClientSession(read, write, read_timeout_seconds=timedelta(seconds=5)) as session:
                await session.initialize()
                first = await session.call_tool("ifm_trigger", {"target": "sim-camera", "apply": True, "image": True})
                assert first.isError is False
                assert all(item.type != "image" for item in first.content)
                second = await session.call_tool("ifm_trigger", {"target": "sim-camera", "apply": True, "image": True})
                assert second.isError is False
                native = [item for item in second.content if item.type == "image"]
                assert len(native) == 1
                assert native[0].mimeType == "image/png"
                assert base64.b64decode(native[0].data).startswith(b"\x89PNG")
                assert "data_base64" not in json.dumps(second.structuredContent)
                assert second.structuredContent["data"]["image_correlated"] is True
                assert second.structuredContent["data"]["identity"]["model"] == "O2D542"
                assert second.structuredContent["data"]["application"]["index"] == "1"
                last = await session.call_tool("ifm_image", {"target": "sim-camera"})
                assert last.structuredContent["data"]["image_role"] == "last_image"
                assert last.structuredContent["data"]["image_correlated"] is False
                assert [item.type for item in last.content] == ["text", "image"]
                assert simulator.vision.state.count == 2

    with Simulator() as simulator:
        path = tmp_path / "targets.json"
        path.write_text(json.dumps(simulator.config()), encoding="utf-8")
        asyncio.run(run(path))
