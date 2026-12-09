"""Loopback transport tests exercise the production adapter and stateful server."""
import base64
import struct
import time
import xmlrpc.client

import pytest

from ifm_connector.vision import O2DAdapter, PCICConnection, decode_image, decode_result
from ifm_connector.vision_simulator import VisionSimulator
from ifm_connector.vision_simulator import _archive


@pytest.fixture
def camera(tmp_path):
    with VisionSimulator() as simulator:
        config = simulator.config()
        config["backup_dir"] = str(tmp_path / "prechanges")
        yield simulator, O2DAdapter(config)


def test_real_transports_identity_fragmented_trigger_image_and_async(camera):
    simulator, adapter = camera
    assert adapter.identity()["serial"] == "SIM-O2D542-001"
    result = adapter.execute("trigger", {"apply": True, "image": True})
    assert result["valid"] and result["completed"]
    assert result["counter"] == 1 and result["decoded"]["frame_count"] == 1
    assert result["ok"] is True
    assert result["image_matches_counter"] is True
    image = result["images"][0]
    assert image["format"] == "mono8" and image["bytes"] == 48
    assert len(base64.b64decode(image["data_base64"])) == 48
    assert result["async_messages"]
    assert adapter.execute("result")["fresh"] is False
    assert adapter.execute("image")["fresh"] is False
    results = adapter.execute("monitor", {"apply": True, "count": 3, "interval": 0})
    assert [item["counter"] for item in results["results"]] == [2, 3, 4]
    assert results["results"][1]["ok"] is False
    assert simulator.state.count == 4


def test_image_bracket_proves_freshness_in_separate_counter_domain(camera):
    simulator, adapter = camera
    adapter.execute("trigger", {"apply": True, "image": True})
    # Image frame counters can have a different origin from S? statistics.
    original = simulator.state.pcic

    def offset_image_counter(command):
        value = original(command)
        if command in {b"I01?", b"I02?"} and value != b"!":
            value = bytearray(value)
            count = struct.unpack_from("<I", value, 9 + 32)[0]
            struct.pack_into("<I", value, 9 + 32, count + 100)
            value = bytes(value)
        return value

    simulator.state.pcic = offset_image_counter
    result = adapter.execute("trigger", {"apply": True, "image": True})
    assert result["counter_delta"] == 1 and result["valid"] is True
    assert result["image_matches_counter"] is False
    assert result["image_fresh"] is True and result["image_correlated"] is True


def test_image_failure_preserves_completed_trigger_and_raw_result(camera):
    simulator, adapter = camera
    original = simulator.state.pcic

    def unavailable_image(command):
        return b"!" if command.startswith(b"I") else original(command)

    simulator.state.pcic = unavailable_image
    result = adapter.execute("trigger", {"apply": True, "image": True})
    assert result["valid"] is True and result["completed"] is True
    assert result["decoded"]["frame_count"] == 1
    assert result["image_error"]["type"] == "RuntimeError"
    assert result["image_correlated"] is False


def test_multi_acquisition_counter_delta_does_not_claim_correlated_result(camera):
    simulator, adapter = camera
    original = simulator.state.pcic

    def competing_trigger(command):
        if command == b"T?":
            original(command)
        return original(command)

    simulator.state.pcic = competing_trigger
    result = adapter.execute("trigger", {"apply": True})
    assert result["accepted"] is True and result["counter_delta"] == 2
    assert result["valid"] is False and result["ok"] is None


def test_plan_read_only_and_exact_identity_permissions(camera):
    simulator, adapter = camera
    config = adapter.config.copy()
    config["permissions"] = {}
    readonly = O2DAdapter(config)
    assert readonly.execute("trigger")["apply"] is False
    with pytest.raises(PermissionError):
        readonly.execute("trigger", {"apply": True})
    config["permissions"] = dict(adapter.config["permissions"], serial="OTHER")
    with pytest.raises(PermissionError, match="serial"):
        O2DAdapter(config).execute("trigger", {"apply": True})
    config["permissions"] = dict(adapter.config["permissions"], model="O2D500")
    with pytest.raises(PermissionError):
        O2DAdapter(config).execute("trigger", {"apply": True})
    assert simulator.state.count == 0


def test_hardware_mac_pin_when_main_object_has_no_serial_or_mac(camera):
    simulator, adapter = camera
    simulator.state.parameters.pop("SerialNumber")
    simulator.state.parameters.pop("MACAddress")
    permissions = adapter.config["permissions"]
    permissions.pop("serial")
    permissions["mac"] = "02-00-00-00-05-42"
    assert adapter.identity()["serial"] == ""
    assert adapter.execute("trigger", {"apply": True})["valid"] is True
    permissions["mac"] = "02-00-00-00-05-43"
    with pytest.raises(PermissionError, match="MAC"):
        adapter.execute("trigger", {"apply": True})


@pytest.mark.parametrize("expected,reported", [
    ("---", ""),
    ("02:00:00:00:05:42", ""),
    ("02:00:00:00:05:42", "---"),
    ("02:00:00:00:05:42junk", "02:00:00:00:05:42"),
])
def test_invalid_or_missing_mac_cannot_authorize_write(camera, expected, reported):
    simulator, adapter = camera
    adapter.config["permissions"].pop("serial")
    adapter.config["permissions"]["mac"] = expected
    adapter.identity = lambda: {"model": "O2D542", "serial": "", "mac": reported}
    with pytest.raises(PermissionError, match="six-byte MAC"):
        adapter.execute("trigger", {"apply": True})
    assert simulator.state.count == 0


def test_backup_copy_edit_persistence_import_delete_and_restore(camera, tmp_path):
    simulator, adapter = camera
    backup = adapter.execute("backup", {"path": str(tmp_path / "original")})
    assert len(backup["manifest"]["files"]) == 2
    assert (tmp_path / "original/device.o2d5xxcfg").read_bytes().startswith(b"PK")
    copied = adapter.execute("application-copy", {"apply": True, "index": 1, "name": "Test copy"})
    index = copied["index"]
    assert index == 2
    changed = adapter.execute("application-set", {"apply": True, "index": index,
                             "imager_index": 1, "parameters": {"ExposureTime": 2000}})
    assert changed["after"]["ExposureTime"] == "2000"
    assert O2DAdapter(adapter.config).application_read(index)["details"]["imagers"]["1"]["ExposureTime"] == "2000"
    adapter.execute("application-activate", {"apply": True, "index": index})
    assert simulator.state.active == 2
    imported = adapter.execute("application-import", {"apply": True,
                               "path": str(tmp_path / "original/application-01.o2d5xxapp")})
    assert imported["index"] == 3
    adapter.execute("application-delete", {"apply": True, "index": 3})
    assert set(simulator.state.applications) == {1, 2}
    restored = adapter.execute("restore", {"apply": True, "path": str(tmp_path / "original/device.o2d5xxcfg")})
    assert restored["import_completed"] is True and restored["behavior_verified"] is False
    assert simulator.state.active == 1 and set(simulator.state.applications) == {1}
    assert adapter.execute("trigger", {"apply": True})["valid"] is True
    assert simulator.state.session is None and simulator.state.editing is None


def test_rpc_failure_cleans_session_and_unsaved_edit(camera):
    simulator, adapter = camera
    with pytest.raises(Exception, match="outside limits"):
        adapter.execute("application-set", {"apply": True, "index": 1, "imager_index": 1,
                        "parameters": {"ExposureTime": 0}})
    assert simulator.state.session is None
    assert simulator.state.parameters["OperatingMode"] == "0"
    assert adapter.application_read(1)["details"]["imagers"]["1"]["ExposureTime"] == "1000"


def test_all_reported_numeric_limits_checked_before_first_setter(camera):
    simulator, adapter = camera
    original = simulator.state.rpc
    setters = []

    def observe_setters(path, method, args):
        if method == "setParameter":
            setters.append(args)
        return original(path, method, args)

    simulator.state.rpc = observe_setters
    with pytest.raises(ValueError, match="outside limits"):
        adapter.execute("application-set", {"apply": True, "index": 1, "imager_index": 1,
                        "parameters": {"Name": "Must not be applied", "ExposureTime": 100001}})
    assert setters == []
    assert simulator.state.session is None
    assert adapter.application_read(1)["details"]["imagers"]["1"]["Name"] == "Synthetic imager"


def test_saved_parameter_readback_mismatch_is_an_error_and_releases_session(camera):
    simulator, adapter = camera
    original = simulator.state.rpc
    saves = []

    def clamp_value(path, method, args):
        result = original(path, method, args)
        if method == "setParameter" and args[0] == "ExposureTime":
            simulator.state.shadow["imagers"][1]["ExposureTime"] = "1999"
        if method == "save":
            saves.append(method)
        return result

    simulator.state.rpc = clamp_value
    with pytest.raises(RuntimeError, match="readback differs"):
        adapter.execute("application-set", {"apply": True, "index": 1, "imager_index": 1,
                        "parameters": {"ExposureTime": 2000}})
    assert saves == ["save"]
    assert simulator.state.session is None and simulator.state.editing is None


def test_stale_reply_is_invalid_and_error_is_failure(camera):
    simulator, adapter = camera
    adapter.execute("trigger", {"apply": True})
    simulator.state.scenario = "stale"
    result = adapter.execute("trigger", {"apply": True})
    assert result["completed"] is False and result["valid"] is False
    simulator.state.scenario = "error"
    with pytest.raises(RuntimeError, match="rejected"):
        adapter.execute("trigger", {"apply": True})


def test_disconnection_and_timeout_do_not_return_old_results(camera):
    simulator, adapter = camera
    adapter.execute("trigger", {"apply": True})
    simulator.state.scenario = "disconnect"
    with pytest.raises(ConnectionError):
        adapter.execute("trigger", {"apply": True})
    simulator.state.scenario = "normal"
    # PCIC-only deadline isolates the timeout test from RPC identity preflight.
    with PCICConnection(adapter.host, adapter.pcic_port, 0.05) as pcic:
        simulator.state.scenario = "timeout"
        with pytest.raises(TimeoutError):
            pcic.command("S?")
    simulator.state.scenario = "normal"


def test_image_length_and_chunk_validation():
    with pytest.raises(ValueError):
        decode_image(b"000000064short")
    header = struct.pack("<12I", 251, 64, 64, 3, 8, 6, 0, 0, 1, 0, 0, 0) + b"\0" * 16
    with pytest.raises(ValueError, match="pixel length"):
        decode_image(b"000000064" + header)


def test_v2_header_has_48_bytes_and_documented_metadata_offsets():
    # Synthetic stand-in exercises the documented v2 layout without publishing
    # a camera image. Timestamp and frame count differ intentionally.
    pixels = b"\xff\xd8synthetic JPEG payload\xff\xd9"
    header = struct.pack("<12I", 260, 48 + len(pixels), 48, 2, 1280, 960,
                         0, 0, 12345, 0, 946600000, 123000000)
    chunk = header + pixels
    image = decode_image(f"{len(chunk):09d}".encode() + chunk)[0]
    assert image["header_version"] == 2 and image["frame_count"] == 12345
    assert image["device_seconds"] == 946600000
    assert image["device_nanoseconds"] == 123000000
    assert base64.b64decode(image["data_base64"]) == pixels


def test_schema_bound_ascii_result_prefix_and_opaque_model_tail():
    import json
    schema = {"format": {"dataencoding": "ascii"}, "elements": [
        {"id": "start_string", "type": "string", "value": "star"},
        {"id": "delimiter", "type": "string", "value": ";"},
        {"id": "ApplicationDecodingResult", "type": "int16"},
        {"id": "delimiter", "type": "string", "value": ";"},
        {"id": "Models", "type": "records", "elements": []},
        {"id": "end_string", "type": "string", "value": "stop"}]}
    wire = json.dumps(schema).encode()
    wire = f"{len(wire):09d}".encode() + wire
    decoded = decode_result(b"star;0;001;00100;stop", wire)
    assert decoded["ApplicationDecodingResult"] == 0
    assert decoded["remaining_fields"] == ["001", "00100"]
    with pytest.raises(ValueError, match="start/end"):
        decode_result(b"start;0;stop", wire)
    with pytest.raises(ValueError, match="int16"):
        decode_result(b"star;32768;stop", wire)
    assert decode_result(b"star;0;stop", b'{"format":{"dataencoding":"binary"}}') is None


def test_native_export_binary_bytes_and_string_preserve_valid_archive(camera):
    _, adapter = camera
    native = _archive({"synthetic": True})
    assert adapter._export_bytes(native) == native
    assert adapter._export_bytes(xmlrpc.client.Binary(native)) == native
    assert adapter._export_bytes(native.decode("latin-1")) == native
    with pytest.raises(ValueError, match="ZIP archive"):
        adapter._export_bytes("<Binary response>")


def test_import_timeout_is_not_replayed_and_session_released(camera, tmp_path):
    simulator, adapter = camera
    adapter.backup(tmp_path / "original")
    adapter.timeout = 0.1
    simulator.state.scenario = "uncertain-import"
    with pytest.raises(TimeoutError):
        adapter.execute("application-import", {"apply": True,
                        "path": str(tmp_path / "original/application-01.o2d5xxapp")})
    time.sleep(1.05)
    assert set(simulator.state.applications) == {1, 2}
    assert simulator.state.session is None
