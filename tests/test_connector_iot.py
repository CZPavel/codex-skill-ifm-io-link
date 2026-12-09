from __future__ import annotations

import json
import threading
from contextlib import contextmanager

import pytest
from common import EXIT_SAFETY, ToolError
from ifm_connector.iot import IoTAdapter
from ifm_connector.iot_simulator import create_server


@contextmanager
def simulator(scenario="normal"):
    server = create_server(scenario=scenario)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    config = {"base_url": f"http://127.0.0.1:{server.server_port}", "selector": "O1D110", "provenance": "simulator"}
    try:
        yield server, config
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def approvals(backup):
    return {"index": 580, "value": "02", "apply": True,
            "expected_master_serial": "SIM-AL1304-001", "expected_vendor_id": 310,
            "expected_device_id": 1547, "expected_product": "O1D110", "confirm_product": "O1D110",
            "backup_file": str(backup), "confirm_maintenance_window": True, "confirm_no_fieldbus_owner": True}


def test_exact_profile_and_stateful_reading(capsys):
    with simulator() as (server, config):
        adapter = IoTAdapter(config)
        assert adapter.identity() == {"vendor_id": 310, "device_id": 1547, "product_id": "O1D110"}
        assert adapter.execute("master-identity")["identity"]["product_id"] == "AL1304"
        first = adapter.execute("pdin")
        second = adapter.execute("pdin")
        assert len(first["raw_hex"]) == 16
        assert first["decoded"]["bit_length"] == 64
        assert first["decoded"]["fields"][0]["value"] == 501
        assert second["counter"] > first["counter"]
        assert second["provenance"] == "simulator"
        assert adapter.execute("isdu-read", {"index": 580})["data"]["data"]["value"] == "01"
        assert capsys.readouterr().out == ""


def test_guarded_change_and_restore(tmp_path):
    with simulator() as (server, config):
        config["permissions"] = {"write": True, "model": "AL1304", "serial": "SIM-AL1304-001",
                                 "operations": ["isdu-write", "restore"]}
        adapter = IoTAdapter(config)
        backup = tmp_path / "before.json"
        result = adapter.execute("isdu-write", approvals(backup))
        assert result["data"]["verified_hex"] == "02"
        assert server.state.parameters[(580, 0)] == "02"
        assert json.loads(backup.read_text())["verified"] is True
        restored = adapter.execute("restore", {**approvals(tmp_path / "restore.json"), "restore_file": str(backup)})
        assert restored["data"]["verified_hex"] == "01"
        assert server.state.parameters[(580, 0)] == "01"
        with pytest.raises(ToolError, match="already exists"):
            adapter.execute("isdu-write", approvals(backup))


def test_readonly_and_identity_guards(tmp_path):
    with simulator() as (server, config):
        adapter = IoTAdapter(config)
        with pytest.raises(ToolError, match="read-only"):
            adapter.execute("isdu-write", approvals(tmp_path / "ro.json"))
        assert server.state.parameters[(580, 0)] == "01"
        config["permissions"] = {"write": True, "serial": "OTHER", "operations": ["isdu-write"]}
        with pytest.raises(ToolError, match="serial"):
            IoTAdapter(config).execute("isdu-write", approvals(tmp_path / "bad.json"))
        with pytest.raises(ToolError, match="configuration"):
            adapter.execute("isdu-read", {"index": 580, "base_url": "http://127.0.0.1:1"})
        with pytest.raises(ToolError) as error:
            adapter.execute("call", {"address": "/x/setdata"})
        assert error.value.exit_code == EXIT_SAFETY


def test_plan_has_no_requests(tmp_path):
    with simulator() as (server, config):
        result = IoTAdapter(config).execute("isdu-write", {**approvals(tmp_path / "unused.json"), "apply": False})
        assert result["data"]["dry_run"] is True
        assert server.state.requests == []


@pytest.mark.parametrize("scenario", ["invalid", "stale"])
def test_invalid_and_stale_are_marked(scenario):
    with simulator(scenario) as (_, config):
        result = IoTAdapter(config).execute("watch", {"count": 2, "interval": 0})
        assert all(sample["data"]["valid"] is False for sample in result["samples"])
        if scenario == "stale":
            assert result["samples"][0]["data"]["counter"] == result["samples"][1]["data"]["counter"]


@pytest.mark.parametrize("scenario", ["empty-port", "error", "timeout", "disconnect"])
def test_faults_do_not_reuse_prior_data(scenario):
    with simulator() as (server, config):
        adapter = IoTAdapter({**config, "timeout": 0.02, "code_format": "string"})
        assert adapter.execute("pdin")["valid"] is True
        server.state.scenario = scenario
        result = adapter.execute("watch", {"count": 1})
        assert result["errors"] == 1
        assert result["samples"][0]["data"] is None
        assert result["samples"][0]["valid"] is False


def test_profile_mismatch_and_bounds(tmp_path):
    with simulator() as (_, config):
        with pytest.raises(ToolError, match="identity"):
            IoTAdapter({**config, "selector": "OPD101"}).execute("pdin")
        with pytest.raises(ToolError, match="count"):
            IoTAdapter(config).execute("watch", {"count": 1001})
        with pytest.raises(ToolError, match="length"):
            IoTAdapter(config).execute("isdu-write", {"index": 580, "value": "0001"})
        backup = tmp_path / "snapshot.json"
        result = IoTAdapter(config).execute("backup", {"backup_file": str(backup), "parameters": [{"index": 580, "subindex": 0}]})
        assert result["restore_verified"] is False
        assert json.loads(backup.read_text())["before"]["parameters"][0]["response"]["data"]["value"] == "01"



@pytest.mark.parametrize("pins", [{"model": "AL1304", "mac": "02-00-00-00-00-01"},
                                  {"model": "AL1304", "serial": ""},
                                  {"serial": "SIM-AL1304-001"}])
def test_adapter_requires_supported_master_identity_pins(tmp_path, pins):
    with simulator() as (server, config):
        config["permissions"] = {"write": True, "operations": ["isdu-write"], **pins}
        with pytest.raises(ToolError, match="configured master") as error:
            IoTAdapter(config).execute("isdu-write", approvals(tmp_path / "must-not-exist.json"))
        assert error.value.exit_code == EXIT_SAFETY
        assert server.state.requests == []
        assert server.state.parameters[(580, 0)] == "01"
        assert not (tmp_path / "must-not-exist.json").exists()


def test_direct_adapter_denies_missing_operation_allowlist(tmp_path):
    with simulator() as (server, config):
        config["permissions"] = {"write": True, "model": "AL1304", "serial": "SIM-AL1304-001"}
        with pytest.raises(ToolError, match="outside target permissions"):
            IoTAdapter(config).execute("isdu-write", approvals(tmp_path / "denied.json"))
        assert server.state.requests == []
        assert not (tmp_path / "denied.json").exists()


@pytest.mark.parametrize(("selector", "raw", "device_id"), [("DV2131", "0001", 1176), ("OPD101", "01", 1261)])
def test_pdout_restore_scope_rejects_conditional_maps_without_network(tmp_path, selector, raw, device_id):
    with simulator() as (server, config):
        config["selector"] = selector
        path = tmp_path / "pdout-backup.json"
        path.write_text(json.dumps({"operation": "pdout-write", "readable_original_state": True,
                                   "identity": {"port": 1, "master": {"serial_number": "SIM-AL1304-001"},
                                                "vendor_id": 310, "device_id": device_id, "product_id": selector},
                                   "before": {"code": 200, "data": {"value": raw}}}), encoding="utf-8")
        adapter = IoTAdapter(config)
        if selector == "DV2131":
            with pytest.raises(ToolError, match="Conditional PDOut restore is unsupported") as error:
                adapter.execute("restore", {"restore_file": str(path), "mode_value": ["V_OperatingMode=0"]})
            assert error.value.exit_code == EXIT_SAFETY
        else:
            result = adapter.execute("restore", {"restore_file": str(path)})
            assert result["data"]["dry_run"] is True
            assert result["data"]["request"]["data"]["newvalue"] == raw
        assert server.state.requests == []
