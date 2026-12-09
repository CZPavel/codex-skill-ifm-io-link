import hashlib
import json
import shutil
import ssl
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

import al1590_onboard
from common import EXIT_DEVICE, EXIT_SAFETY, EXIT_TRANSPORT, ToolError
from ifm_connector.al1590 import AL1590, IDENTITY, OBSERVED
from ifm_iot_core_client import IoTCoreClient


@pytest.fixture(scope="module")
def tls_server(tmp_path_factory):
    openssl = shutil.which("openssl")
    if not openssl:
        pytest.skip("OpenSSL command is required to generate a loopback test certificate")
    path = tmp_path_factory.mktemp("tls-local")
    cert, key = path / "local.pem", path / "local-key.pem"
    subprocess.run(
        [openssl, "req", "-x509", "-nodes", "-newkey", "rsa:2048", "-keyout", str(key),
         "-out", str(cert), "-subj", "/CN=fixture.test", "-days", "1",
         "-addext", "subjectAltName=DNS:fixture.test"],
        capture_output=True, check=True,
    )
    requests = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            requests.append((self.path, self.headers.get("Authorization")))
            if self.path == "/getidentity":
                result = {"code": 200, "data": {"security": {"passwordstatus": "must_change"}}}
            else:
                result = {"code": 401, "data": {"msg": "Access denied"}}
            raw = json.dumps(result).encode()
            self.send_response(200)
            self.end_headers()
            self.wfile.write(raw)

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(cert, key)
        server.socket = context.wrap_socket(server.socket, server_side=True)
        thread = threading.Thread(target=server.serve_forever)
        thread.start()
        try:
            yield server.server_port, cert, requests
        finally:
            server.shutdown()
            thread.join()


def test_tls_pinned_name_preserves_verification(tls_server, monkeypatch):
    port, cert, requests = tls_server
    finger = hashlib.sha256(ssl.PEM_cert_to_DER_cert(cert.read_text())).hexdigest()
    monkeypatch.setenv("FIXTURE_TOKEN", "test-token")
    options = dict(ca_file=cert, tls_leaf_sha256=finger, connect_address="127.0.0.1",
                   auth_mode="bearer", auth_env={"token": "FIXTURE_TOKEN"})
    client = IoTCoreClient(f"https://fixture.test:{port}/api", **options)
    auth_status = client.direct_get("/getidentity", public_identity=True)["data"]["security"]
    assert auth_status["passwordstatus"] == "must_change"
    assert requests[-1] == ("/getidentity", None)
    with pytest.raises(ToolError) as failed:
        client.direct_get("/gettree")
    assert failed.value.exit_code == EXIT_DEVICE
    assert failed.value.diagnostics["iot_code"] == 401
    for host, settings in [
        ("wrong.test", options),
        ("fixture.test", {"connect_address": "127.0.0.1"}),
    ]:
        before = len(requests)
        with pytest.raises(ToolError, match="Transport failure") as failed:
            IoTCoreClient(f"https://{host}:{port}", **settings).direct_get("/getidentity")
        assert failed.value.diagnostics["stage"] == "tls_verification"
        assert len(requests) == before
    with pytest.raises(ToolError, match="does not match"):
        IoTCoreClient(f"https://fixture.test:{port}", **{**options, "tls_leaf_sha256": "0"*64})


def test_post_distinguishes_password_change_and_accepted_mutation(monkeypatch):
    client = IoTCoreClient("http://127.0.0.1", code_format="string")
    monkeypatch.setattr(client, "_send", lambda request: {"code": 902})
    with pytest.raises(ToolError) as failed:
        client.call("/getidentity")
    assert failed.value.diagnostics["password_change_required"] is True
    for code in (230, 232):
        monkeypatch.setattr(client, "_send", lambda request: {"code": code})
        assert client._call_once("/devicetag/applicationtag/setdata", {}, "request")["code"] == code
        with pytest.raises(ToolError):
            client._call_once("/getidentity", None, "request")


def test_ifm_json_credentials_are_named_per_target(monkeypatch):
    monkeypatch.setenv("IFM_IOT_PASSWORD", "generic")
    monkeypatch.setenv("LOCAL_USER", "own-user")
    monkeypatch.setenv("LOCAL_PASSWORD", "own-secret")
    client = IoTCoreClient("https://fixture.test", auth_mode="ifm-json",
                           auth_env={"username": "LOCAL_USER", "password": "LOCAL_PASSWORD"})
    assert client._body("/gettree", None, "request")["auth"] == {
        "user": "b3duLXVzZXI=", "passwd": "b3duLXNlY3JldA==",
    }
    with pytest.raises(ToolError, match="environment is incomplete"):
        IoTCoreClient("https://fixture.test", auth_mode="ifm-json", auth_env={"username": "LOCAL_USER"})


class FixtureMaster:
    base_url = "https://fixture.test"
    name = "ifm-AL1590-000001"

    def __init__(self):
        self.tag = None
        self.writes = []
        self.drop_write_reply = True
        self.endpoints = set(IDENTITY.values()) | set(OBSERVED.values())
        self.fields = dict(zip(IDENTITY.values(), ("AL1590", "000001", "02:00:00:00:00:01", "1.7.0.2")))

    def tree(self):
        tag = OBSERVED["application_tag"]
        return {"data": {"identifier": self.name, "type": "device", "subs": [
            {"type": "service", "adr": f"{self.name}/{path}/getdata"} for path in self.endpoints
        ] + [{"type": "service", "adr": f"{self.name}/{tag}/setdata"}]}}

    def call(self, full_path, data=None, *, mutation=False, _authorization=None):
        if full_path == "gettree":
            return self.tree()
        path, method = full_path.removeprefix(self.name + "/").rsplit("/", 1)
        if mutation:
            assert path == OBSERVED["application_tag"] and method == "setdata" and _authorization
            self.tag = data["value"]
            self.writes.append(self.tag)
            if self.drop_write_reply:
                raise ToolError("Simulated timeout after write", EXIT_TRANSPORT)
            return {"code": 232}
        return {"code": 200, "data": {"value": self.fields.get(path, self.tag)}}


def test_health_uses_discovered_reads_and_preserves_per_item_device_status(monkeypatch):
    mock = FixtureMaster()
    voltage = "processdatamaster/voltage"
    pdin = "iolinkmaster/port[1]/iolinkdevice/pdin"
    absent = "processdatamaster/current"
    mock.endpoints.update((voltage, pdin))
    read = mock.call

    def call(address, data=None):
        if address == "/getdatamulti":
            assert data["datatosend"] == [f"{mock.name}/{path}" for path in (voltage, pdin)]
            return {"data": {
                f"{mock.name}/{voltage}": {"code": 200, "data": 24250, "timestamp": 1700000000000},
                f"{mock.name}/{pdin}": {"code": 503, "data": "Unavailable"},
            }}
        return read(address, data)

    monkeypatch.setattr(mock, "call", call)
    sample = AL1590(mock, {}).health_snapshot()
    assert sample["samples"][voltage]["value"] == 24250
    assert sample["samples"][voltage]["device_timestamp"] == 1700000000000
    assert sample["samples"][voltage]["host_received_at"].endswith("+00:00")
    assert sample["samples"][pdin]["iot_code"] == 503
    assert sample["samples"][pdin]["value"] is None
    assert absent in sample["not_advertised"]
    assert sample["read_errors"] == [] and mock.writes == []


def test_master_tag_timeout_readback_preserves_restore_and_does_not_retry(tmp_path):
    mock = FixtureMaster()
    config = {"permissions": {"write": True, "operations": ["master-config-set", "master-config-restore"],
                              "model": "AL1590", "serial": "000001", "mac": "02:00:00:00:00:01"}}
    master = AL1590(mock, config)
    args = {"backup_file": str(tmp_path / "backup.json"), "value": "test", "confirm_maintenance_window": True}
    assert master.execute("master-config-set", args)["dry_run"]
    assert mock.writes == []
    result = master.execute("master-config-set", {**args, "apply": True})
    assert result["verified"] and result["reply_missing"] and mock.writes == ["test"]
    mock.tag = "another change"
    with pytest.raises(ToolError, match="changed since"):
        master.execute("master-config-restore", {**args, "apply": True})
    assert mock.writes == ["test"]
    mock.tag = "test"
    assert master.execute("master-config-restore", {**args, "apply": True})["verified"]
    assert mock.writes == ["test", None]


def test_master_writes_check_exact_permissions(tmp_path):
    mock = FixtureMaster()
    master = AL1590(mock, {"permissions": {"write": True, "operations": ["isdu-write"]}})
    with pytest.raises(ToolError) as denied:
        master.execute("master-config-set", {"value": "test", "backup_file": str(tmp_path / "new.json"),
                                            "apply": True, "confirm_maintenance_window": True})
    assert denied.value.exit_code == EXIT_SAFETY and mock.writes == []


@pytest.mark.parametrize("lost_reply", [False, True])
def test_onboarding_checks_initial_state_and_sends_once(monkeypatch, lost_reply):
    class BootstrapMaster(FixtureMaster):
        state = "must_change"

        def direct_get(self, address, *, public_identity):
            assert address == "/getidentity" and public_identity
            return {"data": {"security": {"passwordstatus": self.state}}}

        def tree(self):
            result = super().tree()
            result["data"]["subs"].append({"type": "service", "adr": f"{self.name}/security/password/setdata"})
            return result

        def _call_once(self, address, payload, code):
            assert address == f"{self.name}/security/password/setdata" and code == "request"
            self.writes.append(payload)
            self.state = "required"
            if lost_reply:
                raise ToolError("Simulated timeout", EXIT_TRANSPORT)
            return {"code": 200}

    fixture = BootstrapMaster()
    monkeypatch.setattr(al1590_onboard, "IoTAdapter", lambda _: type("Adapter", (), {"client": fixture})())
    monkeypatch.setenv("FIXTURE_NEW_PASSWORD", "Lab-only-Mock2")
    config = {"backend": "iot", "auth_mode": "ifm-json", "code_format": "string", "tls_leaf_sha256": "0"*64,
              "permissions": {"model": "AL1590", "serial": "000001", "mac": "02:00:00:00:00:01", "firmware": "1.7.0.2"}}
    assert "Dry-run" in al1590_onboard.onboard(config)
    assert fixture.writes == []
    outcome = al1590_onboard.onboard(config, apply=True, confirm_enrollment=True,
                                     new_password_env="FIXTURE_NEW_PASSWORD")
    assert outcome.endswith(f"received={not lost_reply}.")
    with pytest.raises(ToolError, match="outside the initial"):
        al1590_onboard.onboard(config, apply=True, confirm_enrollment=True, new_password_env="FIXTURE_NEW_PASSWORD")
    assert len(fixture.writes) == 1
