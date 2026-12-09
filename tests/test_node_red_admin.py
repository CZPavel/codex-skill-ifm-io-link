"""Offline Admin API v2 contract and concurrency tests; no IFM traffic."""
from copy import deepcopy
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import shutil
import ssl
import subprocess
import threading
import urllib.error

import pytest

from common import ToolError
from ifm_connector.node_red import NodeRedClient, generate_synthetic_flow, validate_flow
from conftest import ROOT


@contextmanager
def runtime():
    state = {"rev": "r1", "flows": [{"id": "other", "type": "tab", "label": "Keep"},
                                   {"id": "config", "type": "mqtt-broker", "broker": "broker.invalid"}]}
    calls = []
    controls = {}
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def reply(self, status, value):
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(value).encode())

        def do_GET(self):
            calls.append(("GET", self.path, dict(self.headers)))
            if self.path == "/admin/flows":
                self.reply(200, state)
            elif self.path == "/admin/settings":
                self.reply(200, {"version": "test-only"})
            elif self.path == "/admin/nodes":
                self.reply(200, [{"name": "node-red", "version": "test-only", "nodes": [
                    {"id": "core", "enabled": True, "types": ["http in", "function", "http response"]}]}])
            else:
                self.reply(404, {})

        def do_POST(self):
            data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            calls.append(("POST", self.path, dict(self.headers), data))
            if controls.get("conflict"):
                state["rev"] = "concurrent"
            if data.get("rev") != state["rev"]:
                self.reply(409, {"error": "version_mismatch"})
                return
            assert "credentials" not in data
            state.update(rev="r" + str(len(calls)), flows=data["flows"])
            self.reply(200, {"rev": state["rev"]})
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    client = NodeRedClient(f"http://127.0.0.1:{server.server_port}/admin", allow_isolated_http=True)
    try:
        yield client, state, calls, controls
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


TYPES = ["http in", "function", "http response"]
GATE = {"dry_run": False, "approved": True, "runtime_reviewed": True}


def test_deploy_merge_verify_and_rollback_preserve_concurrent_config():
    with runtime() as (client, state, calls, _):
        before = deepcopy(state["flows"])
        plan = client.plan("demo", TYPES)
        state["flows"][0]["label"] = "Concurrent edit"
        state["rev"] = "other-rev"
        dry = client.deploy(plan)
        assert dry["outcome"] == "planned"
        assert not any(c[0] == "POST" for c in calls)
        receipt = client.deploy(plan, **GATE)
        assert receipt["verification"]["configuration_verified"]
        assert not receipt["verification"]["application_execution_verified"]
        state["flows"].append({"id": "new-foreign", "type": "tab"})
        state["rev"] = "later"
        restored = client.rollback(receipt, **GATE)
        assert restored["configuration_verified"]
        assert state["flows"] == [{**before[0], "label": "Concurrent edit"}, before[1],
                                   {"id": "new-foreign", "type": "tab"}]
        posts = [c for c in calls if c[0] == "POST"]
        assert [p[3]["rev"] for p in posts] == ["other-rev", "later"]
        assert all(p[2]["Node-Red-Deployment-Type"] == "nodes" for p in posts)
        assert all(p[2]["Node-Red-Api-Version"] == "v2" for p in posts)


def test_conflict_409_refreshes_only_no_force_or_replay():
    with runtime() as (client, _, calls, controls):
        plan = client.plan("demo", TYPES)
        controls["conflict"] = True
        with pytest.raises(ToolError) as error:
            client.deploy(plan, **GATE)
        assert error.value.diagnostics["http_status"] == 409
        assert error.value.diagnostics["current_rev"] == "concurrent"
        assert len([c for c in calls if c[0] == "POST"]) == 1
        assert calls[-1][0] == "GET"


@pytest.mark.parametrize("action", ["deploy", "rollback"])
def test_overlapping_changes_rejected(action):
    with runtime() as (client, state, calls, _):
        plan = client.plan("demo", TYPES)
        if action == "rollback":
            receipt = client.deploy(plan, **GATE)
            state["flows"][-1]["name"] = "Human edit"
            request = lambda: client.rollback(receipt, **GATE)
        else:
            state["flows"] += generate_synthetic_flow("demo")
            request = lambda: client.deploy(plan, **GATE)
        prior = len([c for c in calls if c[0] == "POST"])
        with pytest.raises(ToolError):
            request()
        assert len([c for c in calls if c[0] == "POST"]) == prior


def test_foreign_references_and_route_collisions_rejected():
    with runtime() as (client, state, _, _):
        state["flows"].append({"id": "foreign-http", "type": "http in", "url": "/ifm-lab/demo/synthetic"})
        with pytest.raises(ToolError, match="route"):
            client.plan("demo", TYPES)
        state["flows"][-1] = {"id": "foreign", "type": "link out", "links": ["ifm_lab_demo_input"]}
        with pytest.raises(ToolError, match="reference"):
            client.plan("demo", TYPES)


def test_read_inventory_not_full_backup():
    with runtime() as (client, _, _, _):
        info = client.inspect()
        assert not info["credentials_backup"] and not info["context_backup"]
        assert info["runtime_settings"]["version"] == "test-only"


def test_unknown_namespace_and_unsafe_template_rejected():
    with runtime() as (client, state, _, _):
        state["flows"].append({"id": "ifm_lab_demo_exec", "type": "exec"})
        with pytest.raises(ToolError, match="namespace"):
            client.plan("demo", TYPES)
    flow = generate_synthetic_flow("demo")
    flow[2]["func"] = "require('fs').writeFileSync('bad','bad');"
    with pytest.raises(ToolError, match="exact"):
        validate_flow(flow, "demo", TYPES)
    with pytest.raises(ToolError, match="palette"):
        validate_flow(generate_synthetic_flow("demo"), "demo", ["function"])


@pytest.mark.parametrize("run_id", ["../escape", "x';process.exit()", "", "UPPER", "a" * 33, None])
def test_invalid_run_id(run_id):
    with pytest.raises(ToolError):
        generate_synthetic_flow(run_id)


def test_explicit_gate_and_plan_target_binding():
    with runtime() as (client, _, _, _):
        plan = client.plan("demo", TYPES)
        with pytest.raises(ToolError, match="approval"):
            client.deploy(plan, dry_run=False)
        with pytest.raises(ToolError, match="approval"):
            client.deploy(plan, dry_run=False, approved=True)
        plan["target"] = "https://elsewhere.invalid"
        with pytest.raises(ToolError, match="target"):
            client.deploy(plan, **GATE)


def test_timeout_after_server_acceptance_has_unknown_outcome_no_retry():
    with runtime() as (client, state, calls, _):
        plan = client.plan("demo", TYPES)
        original = client._opener.open
        def accepted_then_timeout(request, **kwargs):
            response = original(request, **kwargs)
            if request.method == "POST":
                response.close()
                raise TimeoutError("secret must not appear")
            return response
        client._opener.open = accepted_then_timeout
        with pytest.raises(ToolError) as error:
            client.deploy(plan, **GATE)
        assert error.value.diagnostics["outcome"] == "unknown"
        assert "secret" not in str(error.value)
        assert len([c for c in calls if c[0] == "POST"]) == 1
        assert len(state["flows"]) == 6
        assert len(client.export()["flows"]) == 6


@pytest.mark.parametrize("url", ["http://example.invalid", "https://user:pass@example.invalid",
                                "https://example.invalid?token=secret", "https://example.invalid/../x"])
def test_url_security(url):
    with pytest.raises(ToolError):
        NodeRedClient(url)


def test_tls_context_and_http_secret_rejection():
    context = ssl.create_default_context()
    context.check_hostname = False
    with pytest.raises(ToolError, match="verification"):
        NodeRedClient("https://example.invalid", ssl_context=context)
    with pytest.raises(ToolError, match="authentication"):
        NodeRedClient("http://example.invalid", allow_isolated_http=True, bearer_token="secret")
    with pytest.raises(ToolError):
        NodeRedClient("https://example.invalid", bearer_token="secret\r\nX-Leak: yes")


def test_redirect_does_not_forward_bearer_or_retry():
    from ifm_connector.node_red import _NoRedirect
    request = __import__("urllib.request", fromlist=["Request"]).Request(
        "https://example.invalid/admin/flows", headers={"Authorization": "Bearer secret"})
    with pytest.raises(ToolError, match="redirect"):
        _NoRedirect().redirect_request(request, None, 302, "Found", {}, "http://attacker.invalid")


def test_export_requires_v2_and_no_credential_material():
    client = NodeRedClient("https://example.invalid")
    for data in [[], {"rev": "r", "flows": [], "credentials": {"$": "encrypted"}},
                 {"rev": "r", "flows": [{"id": "x", "credentials": {"password": "secret"}}]},
                 {"rev": "r", "flows": [{"id": "x"}, {"id": "x"}]}]:
        client._request = lambda *a: data
        with pytest.raises(ToolError):
            client.export()


def test_http_never_sends_explicit_credential_fields():
    with runtime() as (client, state, calls, _):
        state["flows"][1]["password"] = "private"
        plan = client.plan("demo", TYPES)
        with pytest.raises(ToolError, match="Credential fields"):
            client.deploy(plan, **GATE)
        assert not any(c[0] == "POST" for c in calls)


def test_readback_failure_returns_real_receipt_and_dry_run_cannot_rollback():
    with runtime() as (client, _, _, _):
        plan = client.plan("demo", TYPES)
        with pytest.raises(ToolError, match="boolean"):
            client.deploy(plan, dry_run="false", approved=True, runtime_reviewed=True)
        preview = client.deploy(plan)
        with pytest.raises(ToolError, match="real deploy"):
            client.rollback(preview, **GATE)
        client.verify = lambda receipt: (_ for _ in ()).throw(ToolError("Read failed"))
        receipt = client.deploy(plan, **GATE)
        assert receipt["outcome"] == "accepted" and receipt["changed"]
        assert receipt["verification"]["outcome"] == "read_failed"
        assert client.rollback(receipt, **GATE)["configuration_verified"]


def test_verify_detects_owned_edit_and_noop_is_write_free():
    with runtime() as (client, state, calls, _):
        receipt = client.deploy(client.plan("demo", TYPES), **GATE)
        prior = len([c for c in calls if c[0] == "POST"])
        repeated = client.deploy(client.plan("demo", TYPES), **GATE)
        assert repeated["outcome"] == "unchanged"
        assert len([c for c in calls if c[0] == "POST"]) == prior
        state["flows"][-1]["name"] = "Changed after deploy"
        assert not client.verify(receipt)["configuration_verified"]


def test_shipped_flow_and_deterministic_function():
    path = ROOT / "examples/node-red/al1590-synthetic-v1.json"
    flow = json.loads(path.read_text(encoding="utf-8"))
    assert flow == generate_synthetic_flow("demo")
    assert validate_flow(flow, "demo", TYPES)["valid"]
    node = shutil.which("node")
    if node:
        code = "const f=new Function('msg',JSON.parse(process.argv[1])[2].func); console.log(JSON.stringify(f({payload:'untrusted'}).payload));"
        result = subprocess.run([node, "-e", code, json.dumps(flow)], capture_output=True,
                                text=True, timeout=10, check=True)
        assert json.loads(result.stdout) == {"synthetic": True, "run_id": "demo", "sequence": 1,
                                            "input": 21, "value": 42, "quality": "synthetic"}
