from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
from datetime import timedelta
from pathlib import Path

import pytest

from common import EXIT_SAFETY, ToolError
from ifm_connector.mcp_server import MCPServer
from ifm_connector.service import ConnectorService, load_config
from ifm_connector.simulator import Simulator

ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / ".github" / "skills" / "ifm-io-link" / "scripts" / "ifmctl.py"


def write_config(tmp_path, config):
    path = tmp_path / "targets.json"
    path.write_text(json.dumps(config), encoding="utf-8")
    return path


def run_cli(tmp_path, *arguments):
    return subprocess.run([sys.executable, str(CLI), *arguments], cwd=tmp_path, capture_output=True, text=True, timeout=20)


def test_offline_cli_from_unrelated_directory_and_closed_inputs(tmp_path):
    result = run_cli(tmp_path, "--json", "decode", "--selector", "O1D110", "--hex", "01F40000004B0001")
    assert result.returncode == 0, result.stderr
    payload = json.loads(result.stdout)
    assert payload["data"]["decoded"]["fields"][0]["value"] == 500
    assert payload["source"] == "offline"
    bad = run_cli(tmp_path, "--json", "decode", "--args", '{"selector":"O1D110","hex":"00","base_url":"http://example.invalid"}')
    assert bad.returncode == 2
    assert "Unknown arguments field" in json.loads(bad.stdout)["error"]["message"]


def test_named_configuration_paths_are_relative_to_config(tmp_path, monkeypatch):
    config_dir = tmp_path / "settings"
    config_dir.mkdir()
    path = write_config(config_dir, {"mcp": {"read_roots": ["inputs"], "write_roots": ["outputs"]},
                                   "targets": {"read-only": {"backend": "iot", "base_url": "http://example.invalid", "profile": "profiles.json"}}})
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("IFM_CONFIG", str(path))
    config = load_config()
    assert config["targets"]["read-only"]["profile"] == str(config_dir / "profiles.json")
    assert config["mcp"]["read_roots"] == [str(config_dir / "inputs")]
    assert config["mcp"]["write_roots"] == [str(config_dir / "outputs")]
    assert config["targets"]["read-only"].get("permissions", {}).get("write", False) is False
    with pytest.raises(ToolError, match="Select a configured target"):
        ConnectorService(config).execute("identity", "missing")


def test_permission_rejected_before_backend_and_target_override():
    config = {"targets": {"master": {"backend": "iot", "base_url": "http://example.invalid", "port": 1}}}
    service = ConnectorService(config)
    with pytest.raises(ToolError) as error:
        service.execute("isdu-write", "master", {"index": 580, "value": "02", "apply": True})
    assert error.value.exit_code == EXIT_SAFETY
    with pytest.raises(ToolError, match="configured target"):
        service.execute("pdin", "master", {"port": 2})
    with pytest.raises(ToolError, match="exactly one"):
        service.execute("isdu-write", "master", {"index": 580})
    with pytest.raises(ToolError, match="must be integer"):
        service.execute("monitor", "master", {"count": True})


def test_iot_mac_pin_cannot_replace_verified_serial(monkeypatch):
    target = {"backend": "iot", "base_url": "http://example.invalid", "permissions": {
        "write": True, "model": "AL1304", "mac": "02:00:00:00:00:01", "operations": ["isdu-write"]}}
    service = ConnectorService({"targets": {"master": target}})
    monkeypatch.setattr(service, "adapter", lambda _: pytest.fail("Rejected target must never reach the transport"))
    with pytest.raises(ToolError, match="master serial identity pin") as error:
        service.execute("isdu-write", "master", {"index": 580, "value": "02", "apply": True})
    assert error.value.exit_code == EXIT_SAFETY


def test_mcp_file_scope_blocks_each_path_override_before_backend(tmp_path, monkeypatch):
    allowed = tmp_path / "allowed"
    allowed.mkdir()
    outside = tmp_path / "outside"
    target = {"backend": "o2d", "host": "example.invalid", "backup_dir": str(allowed), "permissions": {
        "write": True, "model": "O2D542", "serial": "SIM-O2D542-001", "operations": ["restore", "application-set"]}}
    service = ConnectorService({"targets": {"camera": target}})
    monkeypatch.setattr(service, "adapter", lambda _: pytest.fail("Rejected path must never reach the transport"))
    for operation, arguments in (
        ("backup", {"path": str(outside)}),
        ("restore", {"path": str(outside)}),
        ("restore", {"path": str(allowed / "backup.cfg"), "backup_file": str(outside)}),
        ("application-set", {"index": 1, "parameters": {"Name": "test"}, "backup_dir": str(outside)}),
        ("backup", {"path": "../outside"}),
        ("pdin", {"profile": str(outside)}),
    ):
        with pytest.raises(ToolError, match="outside the configured") as error:
            service.execute(operation, "camera", arguments, mcp=True)
        assert error.value.exit_code == EXIT_SAFETY
    with pytest.raises(ToolError, match="outside the configured"):
        service.execute("iodd", arguments={"path": str(outside)}, mcp=True)


def test_mcp_file_scope_resolves_symlink_escape(tmp_path):
    allowed, outside = tmp_path / "allowed", tmp_path / "outside"
    allowed.mkdir()
    outside.mkdir()
    try:
        (allowed / "escape").symlink_to(outside, target_is_directory=True)
    except OSError:
        pytest.skip("Host does not permit creating directory symlinks")
    service = ConnectorService({"targets": {"camera": {"backend": "o2d", "host": "example.invalid", "backup_dir": str(allowed)}}})
    with pytest.raises(ToolError, match="outside the configured"):
        service.execute("backup", "camera", {"path": str(allowed / "escape" / "new")}, mcp=True)


def test_mcp_scoped_backup_uses_config_root_and_closed_tool_arguments(tmp_path):
    with Simulator() as simulator:
        config = simulator.config()
        config["targets"]["sim-camera"]["backup_dir"] = str(tmp_path / "backups")
        server = MCPServer(ConnectorService(config))
        server.handle({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}})
        response = server.handle({"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {
            "name": "ifm_backup", "arguments": {"target": "sim-camera", "path": "first"}}})
        assert response["result"]["isError"] is False
        assert (tmp_path / "backups" / "first" / "manifest.json").is_file()
        denied = server.handle({"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {
            "name": "ifm_backup", "arguments": {"target": "sim-camera", "path": str(tmp_path / "escape")}}})
        assert denied["result"]["isError"] is True
        assert denied["result"]["structuredContent"]["error"]["exit_code"] == 5
        assert not (tmp_path / "escape").exists()


def test_same_service_routes_both_real_transports_and_dry_run(tmp_path):
    with Simulator() as simulator:
        config = simulator.config()
        permissions = config["targets"]["sim-camera"]["permissions"]
        permissions.pop("serial")
        permissions["mac"] = "02:00:00:00:05:42"
        service = ConnectorService(config)
        process = service.execute("pdin", "sim-master")
        assert process["data"]["decoded"]["bit_length"] == 64
        assert process["data"]["valid"] is True
        assert process["source"] == "simulator"
        identity = service.execute("identity", "sim-camera")
        assert identity["data"]["serial"] == "SIM-O2D542-001"
        count = simulator.vision.state.count
        plan = service.execute("trigger", "sim-camera")
        assert plan["data"]["apply"] is False
        assert simulator.vision.state.count == count
        result = service.execute("trigger", "sim-camera", {"apply": True, "image": True})
        assert result["data"]["valid"] is True
        assert result["data"]["counter"] > count
        assert result["data"]["image_matches_counter"] is True
        path = write_config(tmp_path, simulator.config())
        cli = run_cli(tmp_path, "--json", "--config", str(path), "--target", "sim-camera", "trigger", "--image", "--apply")
        assert cli.returncode == 0, cli.stderr
        assert json.loads(cli.stdout)["data"]["valid"] is True


def test_iot_write_arguments_preserve_guards_and_restore(tmp_path):
    with Simulator() as simulator:
        service = ConnectorService(simulator.config())
        backup = tmp_path / "before.json"
        arguments = {"index": 580, "value": "02", "apply": True,
                     "expected_master_serial": "SIM-AL1304-001", "expected_vendor_id": 310,
                     "expected_device_id": 1547, "expected_product": "O1D110", "confirm_product": "O1D110",
                     "backup_file": str(backup), "confirm_maintenance_window": True, "confirm_no_fieldbus_owner": True}
        result = service.execute("isdu-write", "sim-master", arguments)
        assert result["data"]["data"]["verified_hex"] == "02"
        restored = service.execute("restore", "sim-master", {"path": str(backup), "apply": True,
                                   "backup_file": str(tmp_path / "restore.json"),
                                   "confirm_maintenance_window": True, "confirm_no_fieldbus_owner": True})
        assert restored["data"]["data"]["verified_hex"] == "01"
        snapshot = service.execute("backup", "sim-master", {"path": str(tmp_path / "snapshot.json"), "index": 580})
        assert snapshot["data"]["scope"] == ["identity", "pdin", "requested parameters"]


def test_mcp_stdio_process_initialization_list_call_and_errors(tmp_path):
    requests = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "integration-test", "version": "1"}}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
        {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "ifm_decode", "arguments": {"selector": "O1D110", "hex": "01F40000004B0001"}}},
        {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "ifm_identity", "arguments": {"target": "missing", "rpc": "setParameter"}}},
        {"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": []}},
    ]
    result = subprocess.run([sys.executable, str(CLI), "mcp"], input="".join(json.dumps(item) + "\n" for item in requests), cwd=tmp_path, text=True, capture_output=True, timeout=15)
    assert result.returncode == 0, result.stderr
    responses = [json.loads(line) for line in result.stdout.splitlines()]
    assert len(responses) == 5
    assert responses[0]["result"]["protocolVersion"] == "2025-06-18"
    names = {item["name"] for item in responses[1]["result"]["tools"]}
    assert {"ifm_identity", "ifm_capabilities", "ifm_trigger", "ifm_restore"} <= names
    assert "ifm_call" not in names
    assert responses[2]["result"]["isError"] is False
    assert responses[3]["result"]["isError"] is True
    assert responses[4]["error"]["code"] == -32602


def test_mcp_uses_actual_sdk_client_and_simulator_transports(tmp_path):
    pytest.importorskip("mcp")
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    async def exercise(path):
        parameters = StdioServerParameters(command=sys.executable, args=[str(CLI), "--config", str(path), "mcp"])
        async with stdio_client(parameters) as (read, write):
            async with ClientSession(read, write, read_timeout_seconds=timedelta(seconds=5)) as session:
                initialized = await session.initialize()
                assert initialized.serverInfo.name == "ifm-connector"
                listed = await session.list_tools()
                assert any(item.name == "ifm_trigger" for item in listed.tools)
                read_result = await session.call_tool("ifm_pdin", {"target": "sim-master"})
                assert read_result.isError is False
                assert read_result.structuredContent["data"]["decoded"]["bit_length"] == 64
                trigger = await session.call_tool("ifm_trigger", {"target": "sim-camera", "apply": True, "image": True})
                assert trigger.isError is False
                assert trigger.structuredContent["data"]["valid"] is True
                denied = await session.call_tool("ifm_trigger", {"target": "read-only-camera", "apply": True})
                assert denied.isError is True
                assert denied.structuredContent["error"]["exit_code"] == 5
                invalid = await session.call_tool("ifm_monitor", {"target": "sim-camera", "count": 1001, "apply": True})
                assert invalid.isError is True
                timeout = await session.call_tool("ifm_identity", {"target": "timeout-camera"})
                assert timeout.isError is True
                assert timeout.structuredContent["data"] is None
                # The same client remains usable after an adapter timeout.
                ping = await session.call_tool("ifm_identity", {"target": "sim-camera"})
                assert ping.isError is False

    with Simulator() as simulator, Simulator(vision_scenario="timeout") as slow:
        config = simulator.config()
        config["targets"]["read-only-camera"] = {**config["targets"]["sim-camera"], "permissions": {"write": False}}
        config["targets"]["timeout-camera"] = {**slow.vision.config(), "timeout": 0.05}
        asyncio.run(exercise(write_config(tmp_path, config)))


def test_simulator_standalone_configuration_and_clean_exit(tmp_path):
    config_path = tmp_path / "sim.json"
    result = run_cli(tmp_path, "simulator", "--config-out", str(config_path), "--duration", "0.1")
    assert result.returncode == 0, result.stderr
    response = json.loads(result.stdout)
    assert response["source"] == "simulator"
    assert load_config(config_path)["targets"]["sim-master"]["selector"] == "O1D110"
    assert response["config"]["targets"]["sim-camera"]["permissions"]["serial"].startswith("SIM-")
