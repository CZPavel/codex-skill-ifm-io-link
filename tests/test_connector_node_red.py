"""Shared service, CLI and real stdio process checks against offline fixtures."""
from copy import deepcopy
import json
import os
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace

import pytest

from common import ToolError
from conftest import SCRIPTS
from ifm_connector.mcp_server import MCPServer
from ifm_connector.node_red import NodeRedClient
from ifm_connector.service import ConnectorService, argument_schema, error_result, load_config
from test_node_red_admin import runtime

IDENTITY = {"product_id": "AL1590", "serial_number": "SIM-AL1590-001", "mac": "02:00:00:00:00:01", "firmware": "synthetic"}
APPLY = {"apply": True, "confirm_runtime_reviewed": True}


def config(tmp_path, admin_url):
    return {"targets": {"lab": {"backend": "iot", "base_url": "https://master.example.invalid",
        "source": "simulator", "backup_dir": str(tmp_path / "private"),
        "permissions": {"write": True, "model": "AL1590", "serial": IDENTITY["serial_number"],
                        "mac": IDENTITY["mac"], "operations": ["node-red-deploy", "node-red-rollback"]},
        "node_red": {"admin_url": admin_url, "allow_isolated_http": True,
                     "runtime_state": "running", "backup_restore_reviewed": True}}}}


def service_fixture(tmp_path, client, monkeypatch):
    service = ConnectorService(config(tmp_path, client.base_url))
    adapter = SimpleNamespace(client=SimpleNamespace(_opener=None),
                              master_identity_al1590=lambda: deepcopy(IDENTITY))
    monkeypatch.setattr(service, "adapter", lambda _: adapter)
    return service


def test_palette_accepts_flat_node_red_414_sets_and_grouped_modules():
    modules = [
        {"id": "node-red/httpin", "types": ["http in", "http response"], "enabled": True},
        {"id": "node-red/function", "types": ["function"], "enabled": True},
        {"id": "node-red/exec", "types": ["exec"], "enabled": False},
        {"name": "grouped", "nodes": [{"types": ["debug"], "enabled": True}]},
        {"name": "disabled", "enabled": False, "nodes": [{"types": ["inject"], "enabled": True}]},
    ]
    assert ConnectorService._node_red_types({"modules": modules}) == ["debug", "function", "http in", "http response"]


def test_service_plan_deploy_verify_rollback_with_private_artifacts(tmp_path, monkeypatch):
    with runtime() as (client, state, _, _):
        service = service_fixture(tmp_path, client, monkeypatch)
        service.execute("node-red-plan", "lab", {"run_id": "demo", "path": "plan.json"})
        plan = tmp_path / "private/plan.json"
        assert json.loads(plan.read_text())["identity"] == IDENTITY
        preview = service.execute("node-red-deploy", "lab", {"plan_file": "plan.json", "receipt_file": "receipt.json"})
        assert preview["data"]["apply"] is False
        assert not (tmp_path / "private/receipt.json").exists()
        applied = service.execute("node-red-deploy", "lab", {"plan_file": "plan.json", "receipt_file": "receipt.json", **APPLY})
        assert applied["data"]["verification"]["configuration_verified"]
        assert "flows" not in applied["data"]
        verified = service.execute("node-red-verify", "lab", {"receipt_file": "receipt.json"})
        assert verified["data"]["configuration_verified"]
        state["flows"][0]["label"] = "Concurrent label"
        state["rev"] = "concurrent"
        restored = service.execute("node-red-rollback", "lab", {"receipt_file": "receipt.json", "path": "rollback.json", **APPLY})
        assert restored["data"]["verification"]["configuration_verified"]
        assert len(state["flows"]) == 2 and state["flows"][0]["label"] == "Concurrent label"
        assert json.loads((tmp_path / "private/receipt.json").read_text())["format"] == "ifm-node-red-receipt-v1"


def test_permissions_and_private_scopes_reject_before_network(tmp_path, monkeypatch):
    service = ConnectorService(config(tmp_path, "http://example.invalid/admin"))
    monkeypatch.setattr(service, "adapter", lambda _: pytest.fail("must reject before network"))
    target = service.config["targets"]["lab"]
    target["permissions"]["write"] = False
    with pytest.raises(ToolError, match="not authorized"):
        service.execute("node-red-deploy", "lab", {"plan_file": "p.json", "receipt_file": "r.json", **APPLY})
    for operation, args in [("node-red-plan", {"run_id": "demo", "path": "../escape.json"}),
                            ("node-red-export", {"path": str(tmp_path / "outside.json")}),
                            ("node-red-verify", {"receipt_file": "../escape.json"})]:
        with pytest.raises(ToolError, match="private target backup_dir"):
            service.execute(operation, "lab", args)
    with pytest.raises(ToolError, match="Unknown arguments"):
        service.execute("node-red-validate", "lab", {"run_id": "demo", "admin_url": "https://evil.invalid"})


@pytest.mark.parametrize("pin,value", [("serial", "OTHER"), ("mac", "02:00:00:00:00:02"), ("model", "AL1304")])
def test_identity_pins_reject_mutation(tmp_path, monkeypatch, pin, value):
    with runtime() as (client, _, calls, _):
        service = service_fixture(tmp_path, client, monkeypatch)
        service.config["targets"]["lab"]["permissions"][pin] = value
        with pytest.raises(ToolError, match="identity"):
            service.execute("node-red-deploy", "lab", {"plan_file": "p.json", "receipt_file": "r.json", **APPLY})
        assert not calls


def test_stopped_runtime_blocks_apply_and_no_mac_is_not_accepted(tmp_path, monkeypatch):
    with runtime() as (client, _, calls, _):
        service = service_fixture(tmp_path, client, monkeypatch)
        service.execute("node-red-plan", "lab", {"run_id": "demo", "path": "p.json"})
        target = service.config["targets"]["lab"]
        target["node_red"]["runtime_state"] = "stopped"
        with pytest.raises(ToolError, match="running runtime"):
            service.execute("node-red-deploy", "lab", {"plan_file": "p.json", "receipt_file": "r.json", **APPLY})
        target["permissions"].pop("mac")
        with pytest.raises(ToolError, match="serial and MAC"):
            service.execute("node-red-deploy", "lab", {"plan_file": "p.json", "receipt_file": "r.json", **APPLY})
        assert not any(c[0] == "POST" for c in calls)


def test_unknown_outcome_preserves_fsynced_recovery_and_prevents_replay(tmp_path, monkeypatch):
    with runtime() as (client, state, calls, _):
        service = service_fixture(tmp_path, client, monkeypatch)
        service.execute("node-red-plan", "lab", {"run_id": "demo", "path": "p.json"})
        original = NodeRedClient._post
        recovery_path = tmp_path / "private/r.json"
        def accepted_timeout(self, current, merged):
            assert json.loads(recovery_path.read_text())["outcome"] == "prepared"
            original(self, current, merged)
            raise ToolError("Transport outcome unknown", diagnostics={"outcome": "unknown", "automatic_retry": False})
        monkeypatch.setattr(NodeRedClient, "_post", accepted_timeout)
        args = {"plan_file": "p.json", "receipt_file": "r.json", **APPLY}
        with pytest.raises(ToolError) as error:
            service.execute("node-red-deploy", "lab", args)
        stored = json.loads(recovery_path.read_text())
        assert stored["outcome"] == "unknown" and stored["pre_write"]["rev"]
        assert stored["artifact"]["plan"]["desired"]
        assert len(state["flows"]) == 6
        payload, _ = error_result("node-red-deploy", error.value)
        assert payload["error"]["diagnostics"]["recovery_file"] == str(recovery_path)
        with pytest.raises(FileExistsError):
            service.execute("node-red-deploy", "lab", args)
        assert len([c for c in calls if c[0] == "POST"]) == 1


def test_mcp_private_paths_and_sanitized_read_inventory(tmp_path, monkeypatch):
    with runtime() as (client, _, _, _):
        service = service_fixture(tmp_path, client, monkeypatch)
        server = MCPServer(service)
        server.handle({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-11-25"}})
        listing = server.handle({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})["result"]["tools"]
        definitions = {t["name"]: t for t in listing}
        assert "ifm_node_red_rollback" in definitions
        assert not definitions["ifm_node_red_plan"]["annotations"]["readOnlyHint"]
        result = server.handle({"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {
            "name": "ifm_node_red_inspect", "arguments": {"target": "lab"}}})["result"]
        data = result["structuredContent"]["data"]
        assert not result["isError"] and data["version"] == "test-only"
        assert "flows" not in data and "runtime_settings" not in data
        bad = server.handle({"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {
            "name": "ifm_node_red_export", "arguments": {"target": "lab", "path": "../escape.json"}}})["result"]
        assert bad["isError"]


def test_config_closed_node_red_and_relative_ca(tmp_path):
    settings = config(tmp_path, "https://node-red.example.invalid/admin")
    settings["targets"]["lab"]["node_red"]["ca_file"] = "ca.pem"
    path = tmp_path / "config.json"
    path.write_text(json.dumps(settings))
    assert load_config(path)["targets"]["lab"]["node_red"]["ca_file"] == str(tmp_path / "ca.pem")
    settings["targets"]["lab"]["node_red"]["password"] = "forbidden"
    path.write_text(json.dumps(settings))
    with pytest.raises(ToolError, match="Unknown"):
        load_config(path)


def test_cli_and_stdio_process_share_routes_offline(tmp_path):
    # Actual CLI/stdin protocol processes; identity is explicitly a synthetic stub.
    # Admin HTTP requests go only to the local fixture, never industrial hardware.
    with runtime() as (client, _, _, _):
        path = tmp_path / "config.json"
        path.write_text(json.dumps(config(tmp_path, client.base_url)))
        bootstrap = ("from types import SimpleNamespace; from ifm_connector.service import ConnectorService; "
                     "ConnectorService.adapter=staticmethod(lambda c: SimpleNamespace(client=SimpleNamespace(_opener=None),"
                     f"master_identity_al1590=lambda: {IDENTITY!r})); ")
        env = {**os.environ, "PYTHONPATH": str(SCRIPTS), "PYTHONIOENCODING": "utf-8"}
        result = subprocess.run([sys.executable, "-X", "utf8", "-c", bootstrap +
                                 "from ifm_connector.cli import main; raise SystemExit(main())",
                                 "--config", str(path), "--target", "lab", "--json", "node-red-plan",
                                 "--run-id", "demo", "--path", "cli-plan.json"], env=env,
                                 capture_output=True, text=True, timeout=15)
        assert result.returncode == 0, result.stderr
        assert json.loads(result.stdout)["data"]["apply"] is False
        requests = [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-11-25"}},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
            {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "ifm_node_red_inspect", "arguments": {"target": "lab"}}},
            {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "ifm_node_red_deploy", "arguments": {"target": "lab", "plan_file": "cli-plan.json", "receipt_file": "stdio-receipt.json"}}},
            {"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "ifm_node_red_inspect", "arguments": {"target": "missing"}}},
            {"jsonrpc": "2.0", "id": 6, "method": "tools/call", "params": {"name": "ifm_node_red_deploy", "arguments": {"target": "lab", "plan_file": "cli-plan.json", "receipt_file": "stdio-receipt.json", **APPLY}}},
            {"jsonrpc": "2.0", "id": 7, "method": "tools/call", "params": {"name": "ifm_node_red_rollback", "arguments": {"target": "lab", "receipt_file": "stdio-receipt.json", "path": "stdio-rollback.json", **APPLY}}},
        ]
        result = subprocess.run([sys.executable, "-X", "utf8", "-c", bootstrap +
                                 "from ifm_connector.mcp_server import serve; raise SystemExit(serve(config_path=" + repr(str(path)) + "))"],
                                 input="".join(json.dumps(r) + "\n" for r in requests), env=env,
                                 capture_output=True, text=True, timeout=20)
        assert result.returncode == 0, result.stderr
        responses = [json.loads(line) for line in result.stdout.splitlines()]
        assert len(responses) == 7
        assert responses[2]["result"]["structuredContent"]["ok"]
        assert responses[3]["result"]["structuredContent"]["data"]["apply"] is False
        assert responses[4]["result"]["isError"]
        assert responses[5]["result"]["structuredContent"]["data"]["verification"]["configuration_verified"]
        assert responses[6]["result"]["structuredContent"]["data"]["verification"]["configuration_verified"]


def test_master_config_operations_keep_specific_closed_schemas():
    assert set(argument_schema("master-config-set")["properties"]) == {
        "value", "backup_file", "confirm_maintenance_window", "apply", "backup_dir"}
    assert argument_schema("master-config-restore")["required"] == ["backup_file"]


def test_o2d_service_routes_share_permissions_and_scoped_paths(tmp_path, monkeypatch):
    from ifm_connector.o2d_service import O2DService
    target = {"backend": "o2d", "host": "camera.example.invalid", "backup_dir": str(tmp_path / "private"),
              "permissions": {"write": True, "model": "O2D542", "mac": "02:00:00:00:00:01",
                              "operations": ["service-profinet-disable"], "firmware": "1.33.30"}}
    service = ConnectorService({"targets": {"camera": target}})
    monkeypatch.setattr(service, "adapter", lambda c: SimpleNamespace(config=c))
    calls = []
    def execute(self, operation, arguments):
        calls.append((operation, arguments))
        return {"apply": arguments.get("apply", False), "network_access": False}
    monkeypatch.setattr(O2DService, "execute", execute)
    result = service.execute("service-profinet-disable", "camera", {})
    assert not result["data"]["apply"]
    result = service.execute("service-profinet-disable", "camera", {"apply": True,
        "journal": "j.jsonl", "exclusive_operator_confirmed": True, "rollback_plan": "Restore native backup"}, mcp=True)
    assert result["data"]["apply"]
    assert calls[-1][1]["journal"] == str(tmp_path / "private/j.jsonl")
    assert calls[-1][1]["backup_dir"] == str(tmp_path / "private")
    with pytest.raises(ToolError, match="not authorized"):
        service.execute("service-factory-reset", "camera", {"apply": True})
    with pytest.raises(ToolError, match="outside the configured"):
        service.execute("service-profinet-disable", "camera", {"journal": "../escape"}, mcp=True)
